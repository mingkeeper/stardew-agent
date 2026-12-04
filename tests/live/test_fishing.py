"""P8 native game acceptance. Run only against the disposable P8Test save."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend


pytestmark = [pytest.mark.live, pytest.mark.anyio]


@pytest.fixture
def fixture_request():
    path = os.environ.get("STARDEW_P8_FIXTURE_REQUEST")
    if os.environ.get("STARDEW_P8_LIVE") != "1" or not path:
        pytest.skip("requires the isolated P8Test save and P8 fixture request path")

    async def request(command):
        destination = Path(path)
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(command, encoding="utf-8")
        temporary.replace(destination)
        async with asyncio.timeout(10):
            while destination.exists():
                await asyncio.sleep(0.05)

    return request


async def observe(client, *targets):
    reply = await client.call_tool("observe", {"targets": list(targets)})
    assert not reply.isError, reply.structuredContent
    return reply.structuredContent["observation"]


async def action(client, snapshot, name, operation_id=None, **args):
    reply = await client.call_tool(name, {
        "session_id": snapshot["session_id"], "control_epoch": snapshot["control_epoch"],
        "operation_id": operation_id or uuid4().hex, **args,
    })
    return reply.structuredContent


def tile_at(snapshot, dx=0, dy=0):
    return {
        "map_id": snapshot["map_id"],
        "x": snapshot["player"]["x"] + dx,
        "y": snapshot["player"]["y"] + dy,
    }


def tile_reading(snapshot, point):
    return next(tile for tile in snapshot["tiles"] if all(tile[k] == v for k, v in point.items()))


def item_at(snapshot, slot):
    return next(item for item in snapshot["inventory"]["items"] if item["slot"] == slot)


def source(snapshot, slot):
    item = item_at(snapshot, slot)
    return {"source_slot": slot, "item_id": item["item_id"], "quality": item["quality"]}


def count(snapshot, item_id, quality):
    return sum(item["quantity"] for item in snapshot["inventory"]["items"]
               if (item["item_id"], item["quality"]) == (item_id, quality))


def cast_args(snapshot, distance=6, power=100, wait=45):
    stand = snapshot["player"]
    return {
        "target": tile_at(snapshot, dy=distance), "stand_x": stand["x"], "stand_y": stand["y"],
        "rod_slot": 1, "rod_id": item_at(snapshot, 1)["item_id"],
        "cast_power": power, "bite_timeout_seconds": wait,
    }


async def prepare(client, request, command="shore"):
    await request(command)
    # The fixture first queues a native warp. The observation after the fade owns the new position.
    await asyncio.sleep(1.5)
    snapshot = await observe(client)
    assert snapshot["map_id"] == "Beach", snapshot["player"]
    return snapshot


async def test_fishing_rejects_stale_stand_missing_rod_and_wrong_landing(fixture_request):
    async with _client() as client:
        before = await prepare(client, fixture_request)
        args = cast_args(before)
        readings = await observe(client, args["target"])
        assert tile_reading(readings, tile_at(before))["walkable"]
        assert tile_reading(readings, args["target"])["fishable"]
        assert item_at(readings, 0)["fishing_rod"]["attachments"] == []
        assert (await action(client, before, "fish_once", **{**args, "rod_slot": 2}))["reason"] == "rod_missing"
        assert (await action(client, before, "fish_once", **{**args, "stand_x": args["stand_x"] + 1}))["reason"] == "invalid_stand"
        miss = await action(client, before, "fish_once", **cast_args(before, power=10))
        assert miss["reason"] == "wrong_landing", miss
        assert miss["after"]["landed"] != {k: args["target"][k] for k in ("x", "y")}
        assert miss["after"]["player_can_move"] and not miss["after"]["using_tool"], miss
        for _ in range(4):
            timeout = await action(client, before, "fish_once", **cast_args(before, wait=1))
            assert timeout["after"]["player_can_move"] and not timeout["after"]["using_tool"], timeout
            if timeout["reason"] == "bite_timeout":
                break
            assert timeout["reason"] in {"fish_caught", "junk_caught", "fish_escaped", "treasure_caught"}, timeout
        else:
            pytest.fail(f"Every native cast bit before the timeout: {timeout}")


async def test_fishing_bait_and_tackle_round_trip(fixture_request):
    async with _client() as client:
        before = await prepare(client, fixture_request)
        rod = {"rod_slot": 1, "rod_id": item_at(before, 1)["item_id"]}
        incompatible = await action(client, before, "fishing_attach", **rod, attachment_slot=1, **source(before, 2))
        assert incompatible["reason"] == "incompatible_attachment", incompatible
        for attachment_slot, source_slot, quantity in ((0, 2, 30), (1, 3, 1)):
            expected = source(before, source_slot)
            total = count(before, expected["item_id"], expected["quality"])
            operation_id = uuid4().hex
            added = await action(client, before, "fishing_attach", operation_id, **rod,
                                 attachment_slot=attachment_slot, **expected)
            assert added["reason"] == "attachment_added" and added["after"]["quantity"] == quantity, added
            assert await action(client, before, "fishing_attach", operation_id, **rod,
                                attachment_slot=attachment_slot, **expected) == added
            attached = await observe(client)
            actual = item_at(attached, 1)["fishing_rod"]["attachments"][attachment_slot]["item"]
            assert actual["item_id"] == expected["item_id"] and actual["quantity"] == quantity
            assert count(attached, expected["item_id"], expected["quality"]) == total - quantity
            detached = await action(client, attached, "fishing_detach", **rod,
                                    attachment_slot=attachment_slot, item_id=expected["item_id"])
            assert detached["reason"] == "attachment_removed" and detached["after"]["quantity"] == quantity, detached
            after = await observe(client)
            assert count(after, expected["item_id"], expected["quality"]) == total
            assert item_at(after, 1)["fishing_rod"]["attachments"][attachment_slot]["item"] is None


async def test_fish_once_puts_an_observed_fish_in_the_bag(fixture_request):
    async with _client() as client:
        await prepare(client, fixture_request)
        for _ in range(4):
            before = await observe(client)
            operation_id = uuid4().hex
            args = cast_args(before)
            caught = await action(client, before, "fish_once", operation_id, **args)
            assert caught["reason"] in {"fish_caught", "junk_caught", "fish_escaped"}, caught
            if caught["reason"] == "fish_caught":
                break
        else:
            pytest.fail(f"No native fish reached the bag: {caught}")
        assert caught["after"]["phases"] == ["charging", "casting", "waiting_for_bite", "hooking", "minigame", "landing"]
        assert caught["after"]["player_can_move"] and not caught["after"]["using_tool"], caught
        assert await action(client, before, "fish_once", operation_id, **args) == caught
        after = await observe(client)
        [item] = caught["after"]["items"]
        assert count(after, item["item_id"], item["quality"]) - count(before, item["item_id"], item["quality"]) == item["quantity"]
        if output := os.environ.get("STARDEW_P8_EVIDENCE"):
            Path(output).write_text(json.dumps(caught, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.parametrize("phase", ["waiting_for_bite", "minigame"])
async def test_fishing_takeover_releases_control(fixture_request, phase):
    async with _client() as client:
        for _ in range(3):
            before = await prepare(client, fixture_request)
            async with asyncio.TaskGroup() as tasks:
                cast = tasks.create_task(action(client, before, "fish_once", **cast_args(before)))
                async with asyncio.timeout(52):
                    while not cast.done():
                        latest = await observe(client)
                        if latest.get("fishing", {}).get("phase") == phase:
                            await fixture_request("takeover")
                            break
                        await asyncio.sleep(0.05)
            receipt = cast.result()
            if receipt["reason"] == "player_takeover":
                break
            assert phase == "minigame" and receipt["reason"] == "junk_caught", receipt
        else:
            pytest.fail(f"Could not interrupt {phase}: {receipt}")
        assert receipt["status"] == "cancelled" and receipt["control_epoch"] > before["control_epoch"], receipt
        assert receipt["after"]["phase"] == phase, receipt
        assert receipt["after"]["player_can_move"] and not receipt["after"]["using_tool"], receipt
        latest = await observe(client)
        assert not latest.get("fishing") and latest["menu"] is None, latest["menu"]
        moved = await action(client, latest, "move_to", target=tile_at(latest, dx=1))
        assert moved["reason"] == "arrived", moved


async def test_crab_pot_place_bait_and_collect(fixture_request):
    async with _client() as client:
        before = await prepare(client, fixture_request, "pot_site")
        target = tile_at(before, dy=1)
        placed = await action(client, before, "crab_pot_place", target=target, **source(before, 4))
        assert placed["reason"] == "crab_pot_placed", placed
        after_place = await observe(client, target)
        assert item_at(before, 4)["quantity"] - item_at(after_place, 4)["quantity"] == 1
        assert tile_reading(after_place, target)["crab_pot"] == {"ready": False, "held_item": None, "bait": None}
        early = await action(client, after_place, "crab_pot_collect", target=target)
        assert early["reason"] == "crab_pot_not_ready", early
        bait = await action(client, after_place, "crab_pot_bait", target=target, **source(after_place, 2))
        assert bait["reason"] == "crab_pot_baited", bait
        baited = await observe(client, target)
        assert item_at(after_place, 2)["quantity"] - item_at(baited, 2)["quantity"] == 1
        assert tile_reading(baited, target)["crab_pot"]["bait"]["item_id"] == source(after_place, 2)["item_id"]
        await fixture_request("pot_day")
        ready = await observe(client, target)
        pot = tile_reading(ready, target)["crab_pot"]
        assert pot["ready"] and pot["held_item"], pot
        operation_id = uuid4().hex
        collected = await action(client, ready, "crab_pot_collect", operation_id, target=target)
        assert collected["reason"] == "crab_pot_collected", collected
        assert await action(client, ready, "crab_pot_collect", operation_id, target=target) == collected
        end = await observe(client, target)
        item = pot["held_item"]
        assert count(end, item["item_id"], item["quality"]) - count(ready, item["item_id"], item["quality"]) == item["quantity"]
        assert tile_reading(end, target)["crab_pot"] == {"ready": False, "held_item": None, "bait": None}


async def test_fishing_reports_a_native_item_menu_when_the_bag_is_full(fixture_request):
    async with _client() as client:
        await prepare(client, fixture_request)
        await fixture_request("fill_bag")
        for _ in range(3):
            before = await observe(client)
            caught = await action(client, before, "fish_once", **cast_args(before), pickup={"keep": ["(O)388"], "carry": []})
            if caught["reason"] != "fish_escaped":
                break
        assert caught["status"] == "succeeded" and caught["reason"] == "items_pending", caught
        assert caught["after"]["menu"] == "ItemGrabMenu", caught
        assert not caught["after"]["items"] and caught["after"]["pending_items"], caught
        after = await observe(client)
        assert after["menu"] == "ItemGrabMenu" and not after.get("fishing")
        for item in caught["after"]["pending_items"]:
            assert count(after, item["item_id"], item["quality"]) == count(before, item["item_id"], item["quality"])


async def test_multiplayer_host_can_leave_farmhouse(fixture_request):
    if os.environ.get("STARDEW_MULTIPLAYER_LIVE") != "1":
        pytest.skip("requires the disposable P8Test save running as a co-op host")
    async with _client() as client:
        await fixture_request("host")
        await fixture_request("farmhouse")
        await asyncio.sleep(1.5)
        before = await observe(client)
        assert before["map_id"] == "FarmHouse", before["player"]
        doctor = await client.call_tool("doctor", {})
        commands = doctor.structuredContent["capabilities"]["commands"]
        assert commands["move_to"] == commands["travel_to"] == commands["fish_once"] == "available", commands
        assert commands["farm_sleep"] == commands["crab_pot_place"] == "missing", commands
        guarded = await action(client, before, "farm_till", target=tile_at(before))
        assert guarded["reason"] == "multiplayer_unsupported", guarded
        target = {"map_id": "Farm", "x": 64, "y": 15}
        assert any(exit["destination"] == target for exit in before["exits"]), before["exits"]
        exited = await action(client, before, "travel_to", target=target)
        assert exited["reason"] == "arrived", exited
        after = await observe(client, target)
        assert tile_at(after) == target
        assert before["player"]["farmer_id"] == after["player"]["farmer_id"]


@pytest.mark.parametrize("full_bag", [False, True], ids=["room-in-bag", "bag-full"])
async def test_fishing_treasure_is_collected_when_it_fits(fixture_request, full_bag):
    async with _client() as client:
        await prepare(client, fixture_request)
        if full_bag:
            await fixture_request("fill_bag")
        capacity = (await observe(client))["inventory"]
        assert (len(capacity["items"]) == capacity["capacity"]) == full_bag
        for _ in range(4):
            await fixture_request("treasure_next")
            before = await observe(client)
            operation_id = uuid4().hex
            args = cast_args(before)
            if full_bag:
                args["pickup"] = {"keep": ["(O)388"], "carry": []}
            caught = await action(client, before, "fish_once", operation_id, **args)
            if caught["after"]["treasure"]:
                break
            assert caught["reason"] in {"junk_caught", "fish_escaped", "items_pending"}, caught
            if caught["after"]["menu"] == "ItemGrabMenu":
                await fixture_request("dismiss_test_menu")
        else:
            pytest.fail(f"The vanilla treasure chest did not appear: {caught}")

        assert await action(client, before, "fish_once", operation_id, **args) == caught
        after = await observe(client)
        assert caught["status"] == "succeeded", caught
        if full_bag:
            assert caught["reason"] == "items_pending" and caught["after"]["pending_items"], caught
            assert after["menu"] == "ItemGrabMenu"
            for item in caught["after"]["pending_items"]:
                assert count(after, item["item_id"], item["quality"]) == count(before, item["item_id"], item["quality"])
        else:
            assert caught["reason"] == "treasure_caught", caught
            assert not caught["after"]["pending_items"] and caught["after"]["player_can_move"], caught
            assert after["menu"] is None
            assert caught["after"]["treasure_items"], caught
            for item in (*caught["after"]["items"], *caught["after"]["treasure_items"]):
                assert count(after, item["item_id"], item["quality"]) - count(before, item["item_id"], item["quality"]) == item["quantity"]
            recast = await action(client, after, "fish_once", **cast_args(after, wait=1))
            assert "waiting_for_bite" in (recast.get("after") or {}).get("phases", []), json.dumps(recast)
            assert recast["after"]["menu"] is None and recast["after"]["player_can_move"], recast
