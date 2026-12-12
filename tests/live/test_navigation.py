"""P4 end-to-end checks. Enable only after loading a dedicated vanilla test farm."""

import asyncio
import json
import os
import sysconfig
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


pytestmark = [pytest.mark.live, pytest.mark.anyio]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def _client(env=None):
    command = str(Path(sysconfig.get_path("scripts")) / "stardew-mcp")
    server = StdioServerParameters(command=command, args=["--bridge", "agentcontrol"], env={**os.environ, **(env or {})})
    async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        yield client


@pytest.mark.parametrize("shop_open", [True, False], ids=["open-counter-round-trip", "closed-door"])
async def test_pierre_round_trip(shop_open):
    if os.environ.get("STARDEW_P4_LIVE") != ("open" if shop_open else "closed"):
        pytest.skip("专用室外农场就绪后，设置 STARDEW_P4_LIVE=open 或 closed")
    async with _client() as client:
        async def observe():
            result = await client.call_tool("observe", {})
            assert not result.isError, result.structuredContent
            return result.structuredContent["observation"]

        async def action(name, **args):
            return (await asyncio.wait_for(client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": uuid4().hex, **args,
            }), 130)).structuredContent

        start = await observe()
        assert start["map_id"] == "Farm"
        shop = {"map_id": "SeedShop", "x": 6, "y": 29}
        invalid_target = await action("travel_to", target={**shop, "x": -1})
        assert invalid_target["reason"] == "out_of_bounds", invalid_target
        assert invalid_target["position"] == {key: start["player"][key] for key in ("map_id", "x", "y")}
        arrival = await action("travel_to", target=shop)
        if not shop_open:
            assert arrival["reason"] == "exit_closed", arrival
            assert arrival["position"]["map_id"] == "Town", arrival
            assert arrival["after"]["destination"]["map_id"] == "SeedShop", arrival
            print("P4 closed", json.dumps({
                "position": arrival["position"], "exit": arrival["after"], "route": arrival["route"],
            }, ensure_ascii=False))
            return

        assert arrival["status"] == "succeeded", json.dumps(arrival, ensure_ascii=False)
        assert arrival["position"] == shop
        assert [exit["destination"]["map_id"] for exit in arrival["route"]] == ["BusStop", "Town", "SeedShop"]
        inside = await observe()
        counters = [obj for obj in inside["interactions"] if obj["kind"] == "counter" and obj["available"]]
        assert len(counters) >= 2 and len({obj["id"] for obj in counters}) == len(counters)
        counter = counters[0]
        blocked = await action("travel_to", target=counter["target"])
        assert blocked["reason"] == "unreachable" and blocked["position"] == shop, blocked
        opened = await action("interact", target=counter["target"], object_id=counter["id"])
        assert opened["status"] == "succeeded", opened
        current = await observe()
        menu = current["menu_state"]
        assert menu["kind"] == "shop", menu
        invalid = await action("menu_choose", menu_id=menu["id"], option_id="buy")
        assert invalid["reason"] == "invalid_option", invalid
        unchanged = await observe()
        assert unchanged["menu_state"]["id"] == menu["id"]
        assert unchanged["inventory"] == current["inventory"]
        closed = await action("menu_close", menu_id=menu["id"])
        assert closed["status"] == "succeeded", closed
        assert (await observe())["menu_state"] is None

        prompt = next(obj for obj in inside["interactions"] if obj["kind"] == "prompt" and obj["available"])
        opened_prompt = await action("interact", target=prompt["target"], object_id=prompt["id"])
        assert opened_prompt["status"] == "succeeded", opened_prompt
        async with asyncio.timeout(6):
            while True:
                question = (await observe())["menu_state"]
                assert question["kind"] == "dialogue" and question["object_id"] == prompt["id"]
                cancel = next((option for option in question["options"]
                               if option["key"] == "Not" and option["available"]), None)
                if cancel is not None:
                    break
                await asyncio.sleep(0.1)
        direct_close = await action("menu_close", menu_id=question["id"])
        assert direct_close["reason"] == "menu_not_ready", direct_close
        stale = await action("menu_choose", menu_id=menu["id"], option_id=cancel["id"])
        assert stale["reason"] == "stale_menu", stale
        rejected_upgrade = await action("menu_choose", menu_id=question["id"], option_id=cancel["id"])
        assert rejected_upgrade["reason"] == "menu_closed", rejected_upgrade
        assert (await observe())["inventory"] == current["inventory"]

        home = {field: start["player"][field] for field in ("map_id", "x", "y")}
        returned = await action("travel_to", target=home)
        assert returned["status"] == "succeeded", returned
        assert returned["position"] == home
        assert [exit["destination"]["map_id"] for exit in returned["route"]] == ["Town", "BusStop", "Farm"]
        final = await observe()
        assert final["save_key"] == start["save_key"] and final["session_id"] == start["session_id"]
        assert final["seq"] > start["seq"]
        print("P4 open", json.dumps({
            "start": home, "arrival": arrival["position"], "counter": counter["target"],
            "outbound": [exit["destination"]["map_id"] for exit in arrival["route"]],
            "return": [exit["destination"]["map_id"] for exit in returned["route"]],
            "range": [start["seq"], final["seq"]], "times": [start["game_time"], final["game_time"]],
            "menu_closed": True, "invalid_option": invalid["reason"],
            "blocked": blocked["reason"], "stale_option": stale["reason"],
        }, ensure_ascii=False))

        task = asyncio.create_task(action("travel_to", target=shop))
        async with asyncio.timeout(8):
            while True:
                in_motion = await observe()
                if (in_motion["player"]["x"], in_motion["player"]["y"]) != (home["x"], home["y"]):
                    break
                await asyncio.sleep(0.1)
        stopped = await action("stop")
        cancelled = await task
        assert stopped["status"] == "succeeded", stopped
        assert cancelled["status"] == "cancelled" and cancelled["reason"] == "stopped", cancelled
        assert cancelled["position"]["map_id"] == "Farm", cancelled
        await asyncio.sleep(0.3)
        rest = await observe()
        assert {key: rest["player"][key] for key in ("map_id", "x", "y")} == cancelled["position"]
        assert rest["control_epoch"] > start["control_epoch"]
        print("P4 interrupted", json.dumps({"position": cancelled["position"], "reason": cancelled["reason"]}))


@pytest.mark.parametrize("unlocked", [False, True], ids=["locked", "unlocked"])
async def test_fish_shop_back_room_is_a_navigation_exit(unlocked):
    setting = "boat-open" if unlocked else "boat-closed"
    if os.environ.get("STARDEW_P4_LIVE") != setting:
        pytest.skip(f"在专用存档中进入鱼店并准备邀请函状态后，设置 STARDEW_P4_LIVE={setting}")

    async with _client() as client:
        observed = await client.call_tool("observe", {})
        assert not observed.isError, observed.structuredContent
        start = observed.structuredContent["observation"]
        assert start["map_id"] == "FishShop" and start["menu_state"] is None
        assert start["social"]["progression"]["island"]["back_room_open"] is unlocked

        destination = {"map_id": "BoatTunnel", "x": 6, "y": 12}
        door = next(exit for exit in start["exits"] if exit["destination"] == destination)
        assert door["kind"] == "door" and door["available"] is unlocked
        interaction = next(obj for obj in start["interactions"] if obj["kind"] == "WarpBoatTunnel")
        assert interaction["id"] == f"site:{door['target']['x']}:{door['target']['y']}"
        assert interaction["target"] == door["target"] and interaction["available"] is unlocked

        result = await client.call_tool("travel_to", {
            "session_id": start["session_id"], "control_epoch": start["control_epoch"],
            "operation_id": uuid4().hex, "target": destination,
        })
        receipt = result.structuredContent
        after = (await client.call_tool("observe", {})).structuredContent["observation"]
        if unlocked:
            assert not result.isError and receipt["reason"] == "arrived", receipt
            assert receipt["position"] == destination
            assert [exit["destination"] for exit in receipt["route"]] == [destination]
            assert after["map_id"] == "BoatTunnel"
        else:
            assert result.isError and receipt["reason"] == "exit_closed", receipt
            assert receipt["after"]["id"] == door["id"] and receipt["after"]["available"] is False
            assert after["map_id"] == "FishShop"
            position, target = receipt["position"], door["target"]
            assert abs(position["x"] - target["x"]) + abs(position["y"] - target["y"]) == 1


async def test_native_dialogue_expires_old_page():
    if os.environ.get("STARDEW_P4_LIVE") != "pages":
        pytest.skip("在专用存档打开至少两页的原版对话后，设置 STARDEW_P4_LIVE=pages")
    async with _client() as client:
        async def observe():
            result = await client.call_tool("observe", {})
            assert not result.isError, result.structuredContent
            return result.structuredContent["observation"]

        async def ready_page():
            async with asyncio.timeout(6):
                while True:
                    state = await observe()
                    menu = state["menu_state"]
                    if menu and any(option["id"] == "continue" and option["available"] for option in menu["options"]):
                        return state
                    await asyncio.sleep(0.1)

        first = await ready_page()
        assert first["menu_state"]["kind"] == "dialogue", first["menu_state"]

        async def action(command, page, **args):
            return (await client.call_tool(command, {
                "session_id": first["session_id"], "control_epoch": first["control_epoch"],
                "operation_id": uuid4().hex, "menu_id": page["menu_state"]["id"], **args,
            })).structuredContent

        advanced = await action("menu_choose", first, option_id="continue")
        assert advanced["reason"] == "menu_changed", advanced
        second = await ready_page()
        assert second["menu_state"]["id"] != first["menu_state"]["id"]
        stale = await action("menu_choose", first, option_id="continue")
        assert stale["reason"] == "stale_menu", stale
        closed = await action("menu_close", second)
        assert closed["reason"] == "menu_closed", closed
        assert (await observe())["menu_state"] is None
        print("P4 dialogue", json.dumps({"page_change": advanced["reason"], "old_page": stale["reason"],
                                          "cancelled": closed["reason"]}))


async def test_navigation_pauses_during_cutscene():
    if os.environ.get("STARDEW_P4_LIVE") != "cutscene":
        pytest.skip("在专用存档的过场暂停段中设置 STARDEW_P4_LIVE=cutscene")
    async with _client() as client:
        observed = await client.call_tool("observe", {})
        assert not observed.isError, observed.structuredContent
        state = observed.structuredContent["observation"]
        assert state["menu_state"] is None, "用无菜单的过场暂停段验证"
        target = {key: state["player"][key] for key in ("map_id", "x", "y")}
        result = await client.call_tool("travel_to", {
            "session_id": state["session_id"], "control_epoch": state["control_epoch"],
            "operation_id": uuid4().hex, "target": target,
        })
        receipt = result.structuredContent
        assert result.isError and receipt["reason"] == "player_busy", receipt
        assert receipt["position"] == target
        print("P4 cutscene", json.dumps({"position": target, "reason": receipt["reason"]}))
