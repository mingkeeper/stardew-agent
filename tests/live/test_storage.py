"""Run each write scenario from the corresponding disposable storage fixture."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from stardew_agent.backends import create_backend
from stardew_agent.contracts import ActionRequest, TileRef

from .test_navigation import _client, anyio_backend
from .test_fishing import action as fishing_action, cast_args, fixture_request, observe, prepare

pytestmark = [pytest.mark.live, pytest.mark.anyio]
AREA = {"map_id": "Farm", "x1": 62, "x2": 64, "y1": 18, "y2": 19}


async def call(client, name, **args):
    reply = await client.call_tool(name, args)
    assert reply.structuredContent is not None, reply.content
    return reply.structuredContent


async def start(client, area=AREA, keep=()):
    state = (await call(client, "observe"))["observation"]
    context = {key: state[key] for key in ("session_id", "control_epoch")}
    if area is not None or keep:
        result = await call(client, "storage_configure", **context, operation_id=uuid4().hex, area=area, keep=list(keep))
        assert result["status"] == "succeeded", result
    return context


def qty(items, item_id):
    return sum(item["quantity"] for item in items if item["item_id"] == item_id)


async def test_storage_sort_and_backpack_deficit():
    if os.environ.get("STARDEW_STORAGE_LIVE") != "sort":
        pytest.skip("在专用存档执行 storage_fixture sort")
    async with _client() as client:
        context = await start(client, keep=["(O)685"])
        sorted_ = await call(client, "storage_sort", **context, operation_id=uuid4().hex)
        assert sorted_["status"] == "succeeded" and not sorted_["differences"], json.dumps(sorted_, ensure_ascii=False)
        arguments = dict(**context, operation_id=uuid4().hex, keep=["(T)IridiumRod"], empty_slots=4,
                         carry=[{"item_id": "(O)685", "quality": 0, "quantity": 20}])
        prepared = await call(client, "backpack_prepare", **arguments)
        assert prepared["status"] == "succeeded" and not prepared["missing"], prepared
        assert prepared["empty_slots"] >= 4 and qty(prepared["items"], "(O)685") == 20
        assert sum(receipt["after"]["quantity"] for receipt in prepared["receipts"]
                   if receipt["reason"] == "completed" and "quantity" in (receipt.get("after") or {})) == 13
        assert await call(client, "backpack_prepare", **arguments) == prepared
        again = await call(client, "backpack_prepare", **{**arguments, "operation_id": uuid4().hex})
        assert not any(receipt["reason"] == "completed" for receipt in again["receipts"])


async def test_storage_expand_reuses_the_new_chest():
    if os.environ.get("STARDEW_STORAGE_LIVE") != "expand":
        pytest.skip("在专用存档执行 storage_fixture expand")
    async with _client() as client:
        context = await start(client)
        arguments = dict(**context, operation_id=uuid4().hex, item_id="(O)145", quality=0, quantity=6, category="fish")
        expanded = await call(client, "storage_expand", **arguments)
        assert expanded["reason"] == "expanded", json.dumps(expanded)
        assert expanded["after"]["craft"]["consumed"] == {"388": 120, "334": 2}
        assert await call(client, "storage_expand", **arguments) == expanded
        again = await call(client, "storage_expand", **{**arguments, "operation_id": uuid4().hex})
        assert again["reason"] == "existing_capacity" and again["after"]["target"] == expanded["after"]["target"], again
        boxes = (await call(client, "storage_inspect"))["chests"]
        assert len(boxes) == 2 and all(box["icon_id"] == "(O)145" for box in boxes)
        target = again["after"]["target"]
        opened = await call(client, "interact", **context, operation_id=uuid4().hex, target=target,
                            object_id=f"chest:{target['x']}:{target['y']}")
        assert opened["status"] == "succeeded", opened
        state = (await call(client, "observe"))["observation"]
        menu = state["menu_state"]
        fish = next(item for item in state["inventory"]["items"] if item["item_id"] == "(O)145")
        stored = await call(client, "chest_transfer", **context, operation_id=uuid4().hex, target=target, menu_id=menu["id"],
                            source_slot=fish["slot"], item_id=fish["item_id"], quality=fish["quality"], quantity=6, direction="deposit")
        assert stored["after"]["quantity"] == 6
        assert qty((await call(client, "observe"))["observation"]["menu_state"]["container"]["items"], "(O)145") == 6
        assert (await call(client, "menu_close", **context, operation_id=uuid4().hex, menu_id=menu["id"]))["status"] == "succeeded"


async def test_sort_expands_for_fish_already_in_backpack():
    if os.environ.get("STARDEW_STORAGE_LIVE") != "sort_expand":
        pytest.skip("在专用存档执行 storage_fixture expand，再从 storage_sort 入库")
    async with _client() as client:
        context = await start(client)
        result = await call(client, "storage_sort", **context, operation_id=uuid4().hex)
        assert result["status"] == "succeeded" and result["reason"] == "completed", json.dumps(result)
        assert not result["differences"]
        assert sum(receipt["reason"] == "expanded" for receipt in result["receipts"]) == 1
        after = (await call(client, "observe"))["observation"]
        assert qty(after["inventory"]["items"], "(O)145") == 0


async def test_expansion_preserves_crafted_chest_when_tile_becomes_occupied():
    path = os.environ.get("STARDEW_STORAGE_FIXTURE_REQUEST")
    if os.environ.get("STARDEW_STORAGE_LIVE") != "blocked" or not path:
        pytest.skip("在专用存档执行 storage_fixture blocked，并设置夹具请求路径")
    async with _client() as client:
        context = await start(client)
        args = dict(**context, item_id="(O)145", quality=0, quantity=6, category="fish")
        blocked = await call(client, "storage_expand", **args, operation_id=uuid4().hex)
        assert blocked["reason"] == "placement_blocked", json.dumps(blocked)
        assert blocked["after"]["craft"]["consumed"] == {"388": 120, "334": 2}
        before_retry = (await call(client, "observe"))["observation"]
        assert qty(before_retry["inventory"]["items"], "(BC)BigChest") == 1
        request = Path(path)
        tmp = request.with_suffix(".tmp")
        tmp.write_text("clear_placement", encoding="utf-8")
        tmp.replace(request)
        async with asyncio.timeout(5):
            while request.exists():
                await asyncio.sleep(0.05)
        retried = await call(client, "storage_expand", **args, operation_id=uuid4().hex)
        assert retried["reason"] == "expanded" and retried["after"]["craft"] is None, json.dumps(retried)


async def test_full_backpack_only_replaces_sap_and_caches_receipt():
    mode = os.environ.get("STARDEW_STORAGE_LIVE")
    if mode not in {"pickup", "protected", "mine_pickup", "peer_pickup"}:
        pytest.skip("在专用存档准备对应的地面拾取夹具")
    protected = mode == "protected"
    async with _client() as client:
        context = await start(client, area=None, keep=["(O)92"] if protected else [])
        if not protected:
            await call(client, "storage_configure", **context, operation_id=uuid4().hex, area=None, keep=[])
        before = (await call(client, "observe"))["observation"]
        assert len(before["inventory"]["items"]) == before["inventory"]["capacity"]
        assert qty(before["inventory"]["items"], "(O)92") == 1
        target_drop = next(drop for drop in before["pickups"] if drop["item_id"] == "(O)72")
        if mode == "mine_pickup":
            assert target_drop["mine_level"] == 10
        target = target_drop["target"]
        arguments = dict(**context, operation_id=uuid4().hex, target=target)
        receipt = await call(client, "move_to", **arguments)
        assert receipt["status"] == "succeeded", json.dumps(receipt)
        assert await call(client, "move_to", **arguments) == receipt
        after = (await call(client, "observe"))["observation"]
        assert qty(after["inventory"]["items"], "(O)388") == 999
        assert qty(after["inventory"]["items"], "(O)74") == qty(before["inventory"]["items"], "(O)74")
        assert qty(after["inventory"]["items"], "(O)96") == 1
        if protected:
            assert receipt["after"]["replacements"] == [] and receipt["after"]["pending_items"], json.dumps(receipt)
            assert qty(after["inventory"]["items"], "(O)92") == 1
            assert after["wallet"] == before["wallet"]
        else:
            assert len(receipt["after"]["replacements"]) == 1, json.dumps(receipt)
            replacement = receipt["after"]["replacements"][0]
            assert replacement["obtained"] == {"item_id": "(O)72", "quantity": 1, "quality": 0}
            assert replacement["discarded"]["item_id"] == "(O)92"
            assert qty(after["inventory"]["items"], "(O)92") == 0
            assert after["wallet"] - before["wallet"] == replacement["refund"] == 1
            if mode == "peer_pickup" and (host_port := os.environ.get("STARDEW_STORAGE_HOST_PORT")):
                async with _client({"STARDEW_BRIDGE_PORT": host_port}) as host:
                    async with asyncio.timeout(5):
                        while any(drop["id"] == target_drop["id"] for drop in (await observe(host))["pickups"]):
                            await asyncio.sleep(0.1)


async def test_two_clients_share_the_last_five_bait():
    if os.environ.get("STARDEW_STORAGE_LIVE") != "peer_take":
        pytest.skip("在 LAN 专用存档为房主执行 storage_fixture peer_take，为帮手执行 storage_fixture peer_bag")
    guest_env = {"STARDEW_BRIDGE_PORT": os.environ["STARDEW_STORAGE_GUEST_PORT"]}
    async with _client() as host, _client(guest_env) as guest:
        host_context = await start(host)
        guest_state = None
        for _ in range(30):
            guest_state = (await call(guest, "observe"))["observation"]
            if guest_state["storage"]["area"] == AREA and guest_state["storage"]["chests"]:
                break
            await asyncio.sleep(0.1)
        assert guest_state["storage"]["area"] == AREA and guest_state["storage"]["chests"]
        guest_context = {key: guest_state[key] for key in host_context}
        assert guest_context["session_id"] != host_context["session_id"]

        async def prepare(client, context):
            return await call(client, "backpack_prepare", **context, operation_id=uuid4().hex, keep=[], empty_slots=4,
                              carry=[{"item_id": "(O)685", "quality": 0, "quantity": 5}])

        first, second = await asyncio.gather(prepare(host, host_context), prepare(guest, guest_context))
        assert first["status"] == second["status"] == "succeeded", (first, second)
        assert sum(qty(receipt["items"], "(O)685") for receipt in (first, second)) == 5
        target = (await call(host, "storage_inspect"))["chests"][0]["target"]
        opened = await call(host, "interact", **host_context, operation_id=uuid4().hex, target=target,
                            object_id=f"chest:{target['x']}:{target['y']}")
        assert opened["status"] == "succeeded", opened
        menu = (await call(host, "observe"))["observation"]["menu_state"]
        assert not menu["container"]["items"]
        assert (await call(host, "menu_close", **host_context, operation_id=uuid4().hex, menu_id=menu["id"]))["status"] == "succeeded"


async def test_two_clients_reuse_one_expansion():
    mode = os.environ.get("STARDEW_STORAGE_LIVE")
    if mode not in {"peer_expand", "peer_expand_distinct"}:
        pytest.skip("在 LAN 专用存档为房主执行 storage_fixture expand，为帮手执行 storage_fixture peer_expand_bag")
    distinct = mode == "peer_expand_distinct"
    guest_env = {"STARDEW_BRIDGE_PORT": os.environ["STARDEW_STORAGE_GUEST_PORT"]}
    async with _client() as host, _client(guest_env) as guest:
        host_context = await start(host)
        guest_state = None
        for _ in range(30):
            guest_state = (await call(guest, "observe"))["observation"]
            if guest_state["storage"]["area"] == AREA and guest_state["storage"]["chests"]:
                break
            await asyncio.sleep(0.1)
        assert guest_state["storage"]["area"] == AREA and guest_state["storage"]["chests"]
        guest_context = {key: guest_state[key] for key in host_context}

        async def expand(client, context, item_id, category):
            for _ in range(10):
                result = await call(client, "storage_expand", **context, operation_id=uuid4().hex,
                                    item_id=item_id, quality=0, quantity=6, category=category)
                if result["reason"] != "expansion_locked":
                    return result
                await asyncio.sleep(0.25)
            return result

        second_item = ("(O)378", "ore") if distinct else ("(O)145", "fish")
        first, second = await asyncio.gather(expand(host, host_context, "(O)145", "fish"), expand(guest, guest_context, *second_item))
        reasons = {"expanded"} if distinct else {"expanded", "existing_capacity"}
        assert {first["reason"], second["reason"]} == reasons, json.dumps([first, second])
        assert (first["after"]["target"] != second["after"]["target"]) == distinct
        expected_count = 3 if distinct else 2
        expected_icons = {"(O)145", "(O)378"} if distinct else {"(O)145"}
        for _ in range(30):
            states = await asyncio.gather(call(host, "observe"), call(guest, "observe"))
            states = [state["observation"] for state in states]
            if all(len(state["storage"]["chests"]) == expected_count for state in states):
                break
            await asyncio.sleep(0.1)
        assert sum(qty(state["inventory"]["items"], "(O)388") for state in states) == (0 if distinct else 120)
        assert sum(qty(state["inventory"]["items"], "(O)334") for state in states) == (0 if distinct else 2)
        assert all(len(state["storage"]["chests"]) == expected_count
                   and {chest["icon_id"] for chest in state["storage"]["chests"]} == expected_icons for state in states)
        if not distinct:
            target = first["after"]["target"]

            async def open_shared(client, context):
                for _ in range(20):
                    result = await call(client, "interact", **context, operation_id=uuid4().hex, target=target,
                                        object_id=f"chest:{target['x']}:{target['y']}")
                    if result["status"] == "succeeded":
                        return await observe(client)
                    assert result["reason"] == "container_locked", result
                    await asyncio.sleep(0.2)
                pytest.fail("未取得共用大箱的原版锁")

            async def deposit_fish(client, context):
                state = await open_shared(client, context)
                menu = state["menu_state"]["id"]
                fish = next(item for item in state["inventory"]["items"] if item["item_id"] == "(O)145")
                stored = await call(client, "chest_transfer", **context, operation_id=uuid4().hex,
                                    target=target, menu_id=menu, source_slot=fish["slot"], item_id="(O)145",
                                    quality=fish["quality"], quantity=6, direction="deposit")
                assert stored["status"] == "succeeded" and stored["after"]["quantity"] == 6, stored
                assert (await call(client, "menu_close", **context, operation_id=uuid4().hex,
                                   menu_id=menu))["status"] == "succeeded"

            await asyncio.gather(deposit_fish(host, host_context), deposit_fish(guest, guest_context))
            final = await open_shared(host, host_context)
            assert qty(final["menu_state"]["container"]["items"], "(O)145") == 12
            assert (await call(host, "menu_close", **host_context, operation_id=uuid4().hex,
                               menu_id=final["menu_state"]["id"]))["status"] == "succeeded"


async def test_fishing_treasure_replaces_a_single_sap_stack(fixture_request):
    if os.environ.get("STARDEW_STORAGE_LIVE") != "treasure":
        pytest.skip("需要在专用存档用原版钓鱼小游戏触发宝箱")
    async with _client() as client:
        await prepare(client, fixture_request)
        for _ in range(4):
            await fixture_request("fill_bag_with_sap")
            await fixture_request("treasure_next")
            before = await observe(client)
            operation_id = uuid4().hex
            args = cast_args(before)
            receipt = await fishing_action(client, before, "fish_once", operation_id, **args)
            if (receipt.get("after") or {}).get("treasure"):
                break
            if (receipt.get("after") or {}).get("menu") == "ItemGrabMenu":
                await fixture_request("dismiss_test_menu")
        assert receipt["status"] == "succeeded" and receipt["after"]["treasure"], json.dumps(receipt)
        replacements = receipt["after"]["pickup"]["replacements"]
        assert len(replacements) == 1 and replacements[0]["source"] == "fishing_treasure", json.dumps(receipt)
        replacement = replacements[0]
        assert replacement["discarded"]["item_id"] == "(O)92" and replacement["refund"] == 1
        assert await fishing_action(client, before, "fish_once", operation_id, **args) == receipt
        after = await observe(client)
        assert qty(after["inventory"]["items"], "(O)92") == 0
        assert qty(after["inventory"]["items"], "(O)388") == 999


async def test_ground_pickup_stops_after_user_cancels(fixture_request):
    mode = os.environ.get("STARDEW_STORAGE_LIVE")
    if mode not in {"takeover", "stop"}:
        pytest.skip("在隔离农场执行 storage_fixture takeover")
    async with _client() as client:
        before = await observe(client)
        target = next(drop["target"] for drop in before["pickups"] if drop["item_id"] == "(O)72")
        movement = asyncio.create_task(fishing_action(client, before, "move_to", target=target))
        async with asyncio.timeout(5):
            while (await observe(client))["player"]["x"] <= before["player"]["x"]:
                await asyncio.sleep(0.03)
        if mode == "takeover":
            await fixture_request("takeover")
        else:
            assert (await fishing_action(client, before, "stop"))["reason"] == "stopped"
        receipt = await movement
        assert receipt["reason"] == ("player_takeover" if mode == "takeover" else "stopped"), receipt
        assert not receipt["after"]["replacements"], receipt
        await fixture_request("ground_manual_step")
        after = await observe(client)
        assert after["control_epoch"] == before["control_epoch"] + 1
        assert after["player"]["x"] == target["x"] and qty(after["inventory"]["items"], "(O)92") == 1
        assert after["wallet"] == before["wallet"] and any(drop["item_id"] == "(O)72" for drop in after["pickups"])


async def test_ground_pickup_stops_when_control_expires():
    if os.environ.get("STARDEW_STORAGE_LIVE") != "expiry":
        pytest.skip("在专用存档执行 storage_fixture expiry")
    backend = create_backend("live", bridge="agentcontrol")
    async with _client() as client:
        before = await observe(client)
        target = next(drop["target"] for drop in before["pickups"] if drop["item_id"] == "(O)72")
        request = ActionRequest("move_to", before["session_id"], before["control_epoch"], uuid4().hex, TileRef(**target))
        assert (await asyncio.to_thread(backend.action, request))["status"] == "running"
        async with asyncio.timeout(6):
            while (await observe(client))["control_epoch"] == before["control_epoch"]:
                await asyncio.sleep(0.1)
        receipt = await asyncio.to_thread(backend.action, request, poll=True)
        assert receipt["reason"] == "control_expired" and not receipt["after"]["replacements"], receipt
        after = await observe(client)
        assert qty(after["inventory"]["items"], "(O)92") == 1 and after["wallet"] == before["wallet"]


async def test_guest_keeps_old_stack_when_host_picks_up_first():
    if os.environ.get("STARDEW_STORAGE_LIVE") != "pickup_race":
        pytest.skip("房主执行 storage_fixture peer_drop，帮手执行 storage_fixture peer_far_bag")
    guest_env = {"STARDEW_BRIDGE_PORT": os.environ["STARDEW_STORAGE_GUEST_PORT"]}
    async with _client() as host, _client(guest_env) as guest:
        host_before, guest_before = await asyncio.gather(observe(host), observe(guest))
        host_drop = next(drop for drop in host_before["pickups"] if drop["item_id"] == "(O)72")
        assert any(drop["id"] == host_drop["id"] for drop in guest_before["pickups"])
        target = host_drop["target"]
        host_move, guest_move = await asyncio.gather(
            fishing_action(host, host_before, "move_to", target=target),
            fishing_action(guest, guest_before, "move_to", target=target),
        )
        assert host_move["status"] == guest_move["status"] == "succeeded", json.dumps([host_move, guest_move])
        host_after, guest_after = await asyncio.gather(observe(host), observe(guest))
        assert qty(host_after["inventory"]["items"], "(O)72") == qty(host_before["inventory"]["items"], "(O)72") + 1
        assert qty(guest_after["inventory"]["items"], "(O)92") == 1 and guest_after["wallet"] == guest_before["wallet"]
        assert not guest_move["after"]["replacements"] and not guest_move["after"]["pending_items"]
