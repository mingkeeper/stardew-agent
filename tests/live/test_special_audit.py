"""End-to-end special gameplay on the disposable P10Test save."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend

pytestmark = [pytest.mark.live, pytest.mark.anyio]


@pytest.fixture(autouse=True)
def isolated_p10():
    if os.getenv("STARDEW_P10_LIVE") != "1" or not os.getenv("STARDEW_P10_FIXTURE_REQUEST"):
        pytest.skip("requires the isolated P10Test save and fixture request path")
    if os.getenv("STARDEW_BRIDGE_PORT") in (None, "10783", "29887"):
        pytest.fail("set the isolated P10 bridge port")


async def prepare(scenario):
    request = Path(os.environ["STARDEW_P10_FIXTURE_REQUEST"])
    temporary = request.with_suffix(".new")
    temporary.write_text(scenario + "\n")
    temporary.replace(request)
    async with asyncio.timeout(8):
        while request.exists():
            await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)


async def observe(client):
    result = await client.call_tool("observe")
    assert not result.isError, result.structuredContent
    state = result.structuredContent["observation"]
    assert state["player"]["farmer_id"] == "P10Test"
    return state


async def until(client, predicate):
    state = None
    try:
        async with asyncio.timeout(12):
            while True:
                state = await observe(client)
                if predicate(state):
                    return state
                await asyncio.sleep(0.15)
    except TimeoutError:
        context = {key: state["special"][key] for key in ("position", "menu", "festival", "arcade")} if state else None
        pytest.fail(f"Timed out waiting for game state: {context}")


async def call(client, state, tool, operation_id=None, **args):
    result = await client.call_tool(tool, {
        "session_id": state["session_id"], "control_epoch": state["control_epoch"],
        "operation_id": operation_id or uuid4().hex, **args,
    })
    assert result.structuredContent is not None, result.content
    return result.structuredContent


async def success(client, state, tool, operation_id=None, **args):
    result = await call(client, state, tool, operation_id, **args)
    assert result["status"] == "succeeded", result
    return result


def entry(state, kind):
    return next(row for row in state["special"]["entries"] if row["kind"] == kind)


async def open_entry(client, state, kind):
    row = entry(state, kind)
    return await success(client, state, "special_open", target=row["target"], entry_id=row["id"])


async def stand_near(client, state, kind, dx=0, dy=1):
    target = entry(state, kind)["target"]
    await prepare(f"stand {target['x'] + dx} {target['y'] + dy}")
    return await observe(client)


async def question(client, key):
    state = await until(client, lambda s: any(
        row["key"] == key and row["available"] for row in (s["special"]["menu"] or {}).get("options", [])
    ))
    menu = state["special"]["menu"]
    option = next(row for row in menu["options"] if row["key"] == key)
    return state, {"menu_id": menu["id"], "option_id": option["id"]}


def tile(map_id, x, y):
    return {"map_id": map_id, "x": x, "y": y}


def count(state, item_id):
    return sum(item["quantity"] for item in state["inventory"]["items"] if item["item_id"] == item_id)


def evidence(scenario, **data):
    if path := os.getenv("STARDEW_P10_EVIDENCE"):
        def scrub(value):
            if isinstance(value, list):
                return [scrub(row) for row in value]
            if isinstance(value, dict):
                return {key: scrub(row) for key, row in value.items()
                        if key not in {"session_id", "operation_id", "text", "label"}}
            return value

        with Path(path).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"scenario": scenario, **scrub(data)}, ensure_ascii=False) + "\n")


async def test_furniture_placement_rotation_pickup_and_floor():
    async with _client() as client:
        await prepare("house")
        state = await until(client, lambda s: s["map_id"] == "FarmHouse" and s["special"]["position"]["ready"])
        target = tile("FarmHouse", 5, 7)
        operation_id = uuid4().hex
        arguments = {"target": target, "slot": 0, "item_id": "(F)0", "rotation": 1}
        placed = await success(client, state, "furniture_place", operation_id, **arguments)
        assert placed["after"]["quantity"] == 0
        assert placed["after"]["furniture"]["rotation"] == 1
        assert await call(client, state, "furniture_place", operation_id, **arguments) == placed
        assert (await call(client, state, "furniture_place", operation_id, **{**arguments, "rotation": 2}))[
            "reason"] == "operation_conflict"
        occupied = await call(client, state, "furniture_place", **{**arguments, "slot": 1})
        assert occupied["reason"] == "placement_blocked"
        current = await observe(client)
        assert count(current, "(F)0") == count(state, "(F)0") - 1
        identity = {"target": target, "furniture_id": placed["after"]["furniture"]["id"]}
        rotated = await success(client, current, "furniture_rotate", **identity)
        assert rotated["after"]["rotation"] == 2
        picked = await success(client, current, "furniture_pickup", **identity)
        picked_state = await observe(client)
        assert count(picked_state, "(F)0") == count(state, "(F)0")
        assert not any(row["id"] == identity["furniture_id"] for row in picked_state["special"]["furniture"])
        floor = await success(client, picked_state, "furniture_place", target=target, slot=2, item_id="(FL)77", rotation=0)
        assert floor["after"]["applied"] == "77"
        wall = next(site for area in picked_state["special"]["decor"]["walls"] for site in area["targets"]
                    if site["x"] >= 6 and all(row["target"] != site for row in picked_state["special"]["furniture"]))
        wallpaper = await success(client, picked_state, "furniture_place", target=wall, slot=3, item_id="(WP)20", rotation=0)
        assert wallpaper["after"]["applied"] == "20"
        hanging = await success(client, picked_state, "furniture_place", target=wall, slot=4, item_id="(F)1602", rotation=0)
        assert hanging["after"]["furniture"]["target"] == wall
        evidence("furniture", before_seq=state["seq"], after_seq=picked_state["seq"], placed=placed,
                 occupied=occupied, rotated=rotated, picked=picked, floor=floor, wallpaper=wallpaper, hanging=hanging)


async def test_tv_channel_and_mail_registration():
    async with _client() as client:
        await prepare("house")
        house = await until(client, lambda s: s["map_id"] == "FarmHouse" and s["special"]["position"]["ready"])
        await open_entry(client, house, "tv")
        state, choice = await question(client, "Weather")
        watched = await success(client, state, "special_choose", **choice)
        assert watched["after"]["menu"]["kind"] == "dialogue"
        assert watched["after"]["menu"]["id"] != choice["menu_id"]
        await prepare("farm")
        await prepare("mail")
        state = await until(client, lambda s: s["map_id"] == "Farm" and s["special"]["next_mail_id"] == "spring_2_1" and s["special"]["position"]["ready"])
        mail = await open_entry(client, state, "mail")
        assert mail["after"]["mail_id"] == "spring_2_1" and mail["after"]["registered"]
        read = await observe(client)
        assert read["special"]["next_mail_id"] is None
        assert read["special"]["menu"]["letter"]["text"]
        await success(client, read, "special_close", menu_id=read["special"]["menu"]["id"])
        await prepare("mail_pages")
        await open_entry(client, await observe(client), "mail")
        first = await until(client, lambda s: (s["special"]["menu"]["letter"] or {}).get("ready"))
        first_id = first["special"]["menu"]["id"]
        second = await success(client, first, "letter_page", menu_id=first_id, direction="next")
        assert second["after"]["page"] == 1 and second["after"]["total_pages"] > 1
        stale = await call(client, first, "letter_page", menu_id=first_id, direction="next")
        assert stale["reason"] == "stale_menu"
        last = await observe(client)
        previous = await success(client, last, "letter_page", menu_id=last["special"]["menu"]["id"], direction="previous")
        assert previous["after"]["page"] == 0
        current = await observe(client)
        await success(client, current, "special_close", menu_id=current["special"]["menu"]["id"])
        evidence("tv_mail", tv=watched, mail=mail, second_page=second, previous_page=previous, after_seq=read["seq"])


async def test_museum_donation_move_and_collection():
    async with _client() as client:
        await prepare("museum")
        state = await until(client, lambda s: s["map_id"] == "ArchaeologyHouse" and s["special"]["position"]["ready"])
        missing = await success(client, state, "collection_check", item_id="(O)60")
        assert missing["reason"] == "not_registered"
        await open_entry(client, state, "museum")
        state, choice = await question(client, "Donate")
        await success(client, state, "special_choose", **choice)
        state = await until(client, lambda s: len(s["special"]["museum"]["sites"]) >= 2)
        first, second = state["special"]["museum"]["sites"][:2]
        menu_id = state["special"]["menu"]["id"]
        donated = await success(client, state, "museum_donate", target=first, slot=0, item_id="(O)60", menu_id=menu_id)
        assert donated["after"]["quantity"] == 1
        ready = await until(client, lambda s: second in s["special"]["museum"]["sites"])
        denied = await call(client, ready, "museum_donate", target=first, slot=1, item_id="(O)62", menu_id=menu_id)
        assert denied["reason"] == "display_blocked"
        assert count(await observe(client), "(O)62") == 2
        moved = await success(client, ready, "museum_move", source=first, target=second, item_id="(O)60", menu_id=menu_id)
        final = await until(client, lambda s: first in s["special"]["museum"]["sites"])
        assert final["special"]["museum"]["pieces"] == [{"item_id": "(O)60", "target": second}]
        registered = await success(client, final, "collection_check", item_id="(O)60")
        assert registered["after"]["museum"] and registered["reason"] == "registered"
        await success(client, final, "special_close", menu_id=menu_id)
        evidence("museum", before_seq=state["seq"], after_seq=final["seq"], donated=donated, denied=denied,
                 moved=moved, registered=registered)


async def test_forge_cost_and_weapon_attributes():
    async with _client() as client:
        await prepare("forge")
        state = await until(client, lambda s: s["map_id"] == "Caldera" and s["special"]["position"]["ready"])
        await open_entry(client, state, "forge")
        opened = await observe(client)
        arguments = {"menu_id": opened["special"]["menu"]["id"], "equipment_slot": 0, "equipment_id": "(W)4",
                     "material_slot": 1, "material_id": "(O)64"}
        denied = await call(client, opened, "forge_apply", **arguments)
        assert denied["reason"] == "materials_insufficient"
        assert count(await observe(client), "(O)64") == 2
        await prepare("shards")
        forged = await success(client, opened, "forge_apply", **arguments)
        assert forged["before"]["shards"] - forged["after"]["shards"] == 10
        assert forged["after"]["equipment"]["weapon"]["max_damage"] > forged["before"]["equipment"]["weapon"]["max_damage"]
        assert forged["after"]["material"]["quantity"] == 1
        final = await observe(client)
        assert count(final, "(W)4") == 1
        await success(client, final, "special_close", menu_id=arguments["menu_id"])
        evidence("forge", denied=denied, forged=forged, before_seq=opened["seq"], after_seq=final["seq"])


async def test_arcade_start_hold_pause_exit_and_f8():
    async with _client() as client:
        await prepare("saloon")
        state = await until(client, lambda s: s["map_id"] == "Saloon" and s["special"]["position"]["ready"])
        kart = entry(state, "junimo_kart")
        locked = await call(client, state, "special_open", target=kart["target"], entry_id=kart["id"])
        assert locked["reason"] == "not_unlocked"
        state = await stand_near(client, state, "prairie_king")
        opened = await open_entry(client, state, "prairie_king")
        prairie = opened["after"]["arcade"]
        assert prairie["machine"] == entry(state, "prairie_king")["id"]

        async def arcade(state, action, milliseconds=0, arcade_id=prairie["id"]):
            return await success(client, state, "arcade_input", arcade_id=arcade_id, action=action, milliseconds=milliseconds)

        await arcade(state, "start")
        moved = await arcade(state, "right", 600)
        assert moved["after"]["arcade"]["x"] > moved["before"]["arcade"]["x"]
        fired = await arcade(state, "fire_up", 300)
        assert fired["after"]["arcade"]["bullets"] > fired["before"]["arcade"]["bullets"]
        paused = await arcade(state, "pause")
        assert paused["after"]["arcade"]["paused"]
        await arcade(state, "resume")
        pending = asyncio.create_task(call(client, state, "arcade_input", arcade_id=prairie["id"], action="left", milliseconds=3000))
        await asyncio.sleep(0.35)
        await prepare("takeover")
        interrupted = await pending
        assert interrupted["reason"] == "player_takeover"
        takeover = await observe(client)
        assert takeover["control_epoch"] > state["control_epoch"]
        await asyncio.sleep(0.4)
        assert (await observe(client))["special"]["arcade"]["x"] == takeover["special"]["arcade"]["x"]
        exited = await arcade(takeover, "exit")
        assert exited["after"]["position"]["ready"] and exited["after"]["position"]["target"]["map_id"] == "Saloon"
        await prepare("skull_key")
        opened = await stand_near(client, await observe(client), "junimo_kart")
        await open_entry(client, opened, "junimo_kart")
        progress, arguments = await question(client, "Progress")
        started = await success(client, progress, "special_choose", **arguments)
        active = started["after"]["arcade"]
        assert active["game"] == "junimo_kart" and active["machine"] == kart["id"]
        ready = await until(client, lambda s: s["special"]["arcade"]["input_ready"])
        await arcade(ready, "start", 200, active["id"])
        ready = await until(client, lambda s: s["special"]["arcade"]["state"] in {"Map", "Ingame"}
                            and s["special"]["arcade"]["input_ready"])
        if ready["special"]["arcade"]["state"] == "Map":
            await arcade(ready, "jump", 200, active["id"])
        jumped = await until(client, lambda s: s["special"]["arcade"]["state"] == "Ingame"
                             and s["special"]["arcade"]["input_ready"])
        kart_hold = await arcade(jumped, "jump", 350, active["id"])
        assert kart_hold["after"]["arcade"]["x"] > kart_hold["before"]["arcade"]["x"]
        kart_pause = await arcade(jumped, "pause", arcade_id=active["id"])
        assert kart_pause["after"]["arcade"]["paused"]
        await arcade(jumped, "resume", arcade_id=active["id"])
        kart_exit = await arcade(jumped, "exit", arcade_id=active["id"])
        assert kart_exit["after"]["position"]["ready"]
        evidence("arcade", prairie=moved, fired=fired, interrupted=interrupted, exited=exited, kart_hold=kart_hold,
                 kart_pause=kart_pause, kart_exit=kart_exit)


async def test_horse_and_bus_ticket_cancellation():
    async with _client() as client:
        await prepare("farm")
        await until(client, lambda s: s["map_id"] == "Farm" and s["special"]["position"]["ready"])
        await prepare("horse")
        farm = await observe(client)
        mounted = await open_entry(client, farm, "horse")
        horse_id = mounted["after"]["position"]["horse_id"]
        assert horse_id is not None
        dismounted = await success(client, farm, "horse_dismount", horse_id=horse_id)
        assert dismounted["after"]["position"]["horse_id"] is None
        await prepare("bus")
        bus = await until(client, lambda s: s["map_id"] == "BusStop" and s["special"]["position"]["ready"])
        ticket = entry(bus, "bus")
        locked = await call(client, bus, "special_open", target=ticket["target"], entry_id=ticket["id"])
        assert locked["reason"] == "not_unlocked"
        await prepare("bus_unlocked")
        board = await stand_near(client, await observe(client), "bus", dx=1, dy=0)
        await open_entry(client, board, "bus")
        cancel_state, cancel = await question(client, "No")
        cancelled = await success(client, cancel_state, "special_choose", **cancel)
        assert cancelled["reason"] == "choice_cancelled" and cancelled["after"]["position"]["money"] == 2000
        await prepare("bus_no_driver")
        await open_entry(client, await observe(client), "bus")
        absent, buy = await question(client, "Yes")
        rejected = await call(client, absent, "special_choose", **buy)
        assert rejected["reason"] == "boarding_rejected" and rejected["after"]["position"]["money"] == 2000
        next_page, continue_option = await question(client, None)
        await success(client, next_page, "special_choose", **continue_option)
        await prepare("bus_unlocked")
        await open_entry(client, await observe(client), "bus")
        ticket_state, yes = await question(client, "Yes")
        arrived = await success(client, ticket_state, "special_choose", **yes)
        assert arrived["after"]["position"]["target"]["map_id"] == "Desert" and arrived["after"]["fee"] == 500
        evidence("horse_bus", mounted=mounted, dismounted=dismounted, locked=locked,
                 cancelled=cancelled, rejected=rejected, arrived=arrived)


async def test_minecart_and_boat_arrival():
    async with _client() as client:
        await prepare("bus")
        await prepare("minecart_unlocked")
        stop = await until(client, lambda s: s["map_id"] == "BusStop" and s["special"]["position"]["ready"])
        await open_entry(client, await stand_near(client, stop, "minecart"), "minecart")
        state, choice = await question(client, "Town")
        cart = await success(client, state, "special_choose", **choice)
        assert cart["after"]["position"]["target"]["map_id"] == "Town" and cart["after"]["fee"] == 0
        await prepare("boat")
        boat = await until(client, lambda s: s["map_id"] == "BoatTunnel" and s["special"]["position"]["ready"])
        await open_entry(client, await stand_near(client, boat, "boat"), "boat")
        state, choice = await question(client, "Yes")
        sailed = await success(client, state, "special_choose", **choice)
        assert sailed["after"]["position"]["target"]["map_id"] == "IslandSouth" and sailed["after"]["fee"] == 1000
        evidence("minecart_boat", cart=cart, sailed=sailed)


async def test_fair_round_trip_shop_and_slingshot_result():
    async with _client() as client:
        await prepare("fair")
        await until(client, lambda s: s["map_id"] == "Town" or s["special"]["festival"] is not None)
        await prepare("fair_start")
        fair = await until(client, lambda s: s["special"]["festival"] is not None and
                           any(row["kind"] == "festival_slingshot" for row in s["special"]["entries"]))
        await prepare("fair_tokens")

        async def open_fair_entry(row, stand=None):
            target = row["target"]
            x, y = stand or (target["x"], target["y"] + 1)
            await prepare(f"stand {x} {y}")
            current = await observe(client)
            return await success(client, current, "special_open", target=target, entry_id=row["id"])

        shop = await open_fair_entry(entry(fair, "festival_shop"))
        if shop["after"]["menu"]["kind"] == "dialogue":
            selling, confirm = await question(client, "Yes")
            shop = await success(client, selling, "special_choose", **confirm)
        assert shop["after"]["menu"]["kind"] == "shop"
        shopping = await observe(client)
        offer = next(row for row in shopping["menu_state"]["shop"]["entries"] if row["item_id"] == "(F)1307")
        bought = await success(client, shopping, "shop_buy", menu_id=shopping["special"]["menu"]["id"],
                              offer_id=offer["id"], expected_unit_price=100, quantity=1)
        bought_state = await observe(client)
        assert bought_state["special"]["festival"]["score"] == 100
        assert count(bought_state, "(F)1307") == count(shopping, "(F)1307") + 1
        await success(client, shopping, "special_close", menu_id=shopping["special"]["menu"]["id"])
        stall = entry(fair, "festival_slingshot")
        activity = await open_fair_entry(stall)
        assert activity["after"]["menu"]["kind"] == "dialogue"
        asking, choice = await question(client, "Play")
        started = await success(client, asking, "special_choose", **choice)
        assert started["reason"] == "minigame_started"
        active = await until(client, lambda s: s["special"]["festival"]["game"] is not None)
        result = await success(client, active, "festival_game_end", activity_id=active["special"]["festival"]["game"]["id"])
        assert result["after"]["score"] >= 0 and result["after"]["tokens_awarded"] >= 0
        back = await observe(client)
        exit_row = entry(back, "festival_exit")
        exit_tile = exit_row["target"]
        await open_fair_entry(exit_row, stand=(exit_tile["x"] + 1, exit_tile["y"]))
        current = await observe(client)
        menu = current["special"]["menu"]
        left = await success(client, current, "special_choose", menu_id=menu["id"], option_id="confirm")
        assert left["after"]["position"]["ready"] and left["after"]["position"]["festival_id"] is None
        evidence("fair", shop=shop, bought=bought, started=started, result=result, left=left)


async def test_egg_festival_registration_and_pickup():
    async with _client() as client:
        await prepare("egg_festival")
        await until(client, lambda s: s["map_id"] == "Town" or s["special"]["festival"] is not None)
        await prepare("egg_start")
        active = await until(client, lambda s: (s["special"]["festival"] or {}).get("activity") == "eggFestival")
        host = next(row for row in active["special"]["entries"] if row["id"].endswith(":Lewis"))
        await prepare(f"stand {host['target']['x']} {host['target']['y'] + 1}")
        current = await observe(client)
        await success(client, current, "special_open", target=host["target"], entry_id=host["id"])
        for _ in range(3):
            page = await until(client, lambda s: any(row["available"]
                               for row in (s["special"]["menu"] or {}).get("options", [])))
            menu = page["special"]["menu"]
            option = next(row for row in menu["options"] if row["available"])
            registration = await success(client, page, "special_choose", menu_id=menu["id"], option_id=option["id"])
            if option["id"] != "continue":
                break
        async with asyncio.timeout(25):
            while True:
                hunt = await observe(client)
                if (hunt["special"]["festival"] or {}).get("activity") == "eggHunt":
                    break
                menu = hunt["special"]["menu"] or {}
                if any(row["id"] == "continue" and row["available"] for row in menu.get("options", [])):
                    await success(client, hunt, "special_choose", menu_id=menu["id"], option_id="continue")
                await asyncio.sleep(0.15)
        egg = entry(hunt, "festival_egg")
        await prepare(f"stand {egg['target']['x']} {egg['target']['y'] + 1}")
        picked = await success(client, hunt, "special_open", target=egg["target"], entry_id=egg["id"])
        assert picked["reason"] == "festival_egg_collected"
        assert picked["after"]["position"]["score"] == picked["before"]["position"]["score"] + 1
        evidence("egg_hunt", registration=registration, picked=picked)
