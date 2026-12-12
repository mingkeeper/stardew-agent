"""Verify native first-mine decisions using the actual MCP SDK and SeasonLoop."""

import asyncio
import json
from uuid import uuid4

import pytest

from stardew_agent import season_first_mine
from stardew_agent.season_first_mine import decide_first_mine_entry
from stardew_agent.season_loop import SeasonLoop, SeasonPaused

from test_mcp_server import anyio_backend, connect
from test_season_community_center import PLAN

pytestmark = pytest.mark.anyio

MOUNTAIN = {"map_id": "Mountain", "x": 51, "y": 10}
LOBBY = {"map_id": "Mine", "x": 18, "y": 13}
FLOOR1 = {"map_id": "UndergroundMine1", "x": 9, "y": 6}
FLOOR2 = {**FLOOR1, "map_id": "UndergroundMine2"}
WARP = {"target": {"map_id": "Mountain", "x": 54, "y": 4}, "destination": LOBBY,
        "kind": "warp", "available": True}
ENTRANCE = {"id": "entrance:fixture", "kind": "entrance", "destination_level": 1, "target": {**LOBBY, "y": 14}}
EVENT = "100162"
DAY = "Spring 5, Year 1"
GOALS = {**PLAN, "source_text": "看完矿井初次剧情并进入首层", "goals": [
    {**PLAN["goals"][0], "id": "mine", "success": [
        {"metric": "mine_first_floor_entered", "operator": "eq", "value": True},
    ]},
]}


@pytest.mark.parametrize("scenario", [
    "natural", "blocked", "old_bridge", "lobby_restart", "floor_restart", "lost_entry_receipt",
    "wrong_floor", "stale_visit", "missing_sword", "not_triggered",
])
async def test_first_mine_flow_over_stdio(tmp_path, scenario, monkeypatch):
    monkeypatch.setattr(season_first_mine, "_POLL_SECONDS", 0)
    position = {"lobby_restart": LOBBY, "floor_restart": FLOOR1}.get(scenario, MOUNTAIN)
    seen = scenario in {"lobby_restart", "floor_restart"}
    sword = seen
    page = 0
    first_page_reads = 0
    seq = 0
    calls = []
    errors = []

    async def bridge(reader, writer):
        nonlocal position, seen, sword, page, first_page_reads, seq
        try:
            request = json.loads(await reader.readline())
            tool = request["op"]
            calls.append(tool)
            seq += 1
            if tool == "observe":
                first_page_reads += int(page == 1)
                active = page in (1, 2)
                ready = page == 2 or page == 1 and first_page_reads >= 5
                menu_id = f"marlon:{page}" if ready else None
                floor = {"Mine": 0, "UndergroundMine1": 1, "UndergroundMine2": 2}.get(position["map_id"])
                visit = "lobby-visit" if floor == 0 or scenario == "stale_visit" else f"floor-{floor}-visit"
                flags = {} if scenario == "old_bridge" else {
                    "mine_entrance_open": scenario != "blocked", "mine_intro_seen": seen,
                }
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1, "extra_actions": ["event_choose", "mine_transition"],
                    "session_id": "mine-session", "control_epoch": 0, "seq": seq, "save_key": "fixture",
                    "game_date": {"year": 1, "season": "spring", "day": 5}, "game_time": 900,
                    "player": {**position, "farmer_id": "Fixture"},
                    "inventory": [{"item_id": "(W)0", "slot": 0, "quantity": 1}] if sword else [],
                    "exits": [WARP] if position == MOUNTAIN else [],
                    "tiles": [{"map_id": position["map_id"], "x": x, "y": y, "in_bounds": True}
                              for x, y in request.get("targets", [])],
                    "menu": "DialogueBox" if ready else None,
                    "menu_state": {"id": menu_id, "kind": "dialogue"} if ready else None,
                    "mining": {"floor": floor, "visit_id": visit, "transitions": [ENTRANCE] if floor == 0 else []}
                    if floor is not None else None,
                    "social": {
                        "event_state": {"active": active, "event_id": EVENT if active else None,
                                        "page_id": menu_id, "controllable": not active,
                                        "options": [{"id": "continue", "available": True}] if ready else []},
                        "progression": flags,
                    },
                }
            else:
                assert not request["poll"]
                status, reason = "succeeded", "arrived"
                after = None
                if tool == "travel_to":
                    assert position == MOUNTAIN and request["target"] == LOBBY
                    position = LOBBY
                    if scenario != "not_triggered":
                        page, status, reason = 1, "failed", "player_busy"
                elif tool == "event_choose":
                    assert page in (1, 2) and position == LOBBY
                    assert request["action_args"] == {"page_id": f"marlon:{page}", "choice_id": "continue"}
                    page += 1
                    if page == 3:
                        seen = True
                        sword = scenario != "missing_sword"
                        reason = "event_finished"
                    else:
                        reason = "event_page_changed"
                else:
                    assert tool == "mine_transition" and seen and sword and position == LOBBY
                    assert request["target"] == ENTRANCE["target"]
                    assert request["action_args"] == {
                        "visit_id": "lobby-visit", "target_id": ENTRANCE["id"], "destination_level": 1,
                    }
                    position = FLOOR2 if scenario == "wrong_floor" else FLOOR1
                    reason, after = "mine_arrived", {"floor": 1}
                reply = {"schema": 1, "session_id": "mine-session", "control_epoch": 0,
                         "operation_id": request["operation_id"], "status": status, "reason": reason,
                         "position": position, "after": after}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except Exception as error:
            errors.append(error)
            writer.write(b'{"schema": 1, "ok": false, "error": "fixture_failure"}\n')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def decide(state, plan, records, read):
        return await decide_first_mine_entry(state, records, read, goal_id=plan.goals[0].id)

    path = tmp_path / "first-mine.sqlite"
    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
               "STARDEW_MCP_CONTROL_OWNER": uuid4().hex}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            async def call(tool, arguments):
                result = await client.call_tool(tool, arguments)
                if tool == "mine_transition" and scenario == "lost_entry_receipt":
                    assert result.structuredContent["reason"] == "mine_arrived"
                    raise ConnectionError("first-floor arrival receipt lost by host")
                return result

            loop = SeasonLoop(call, path, run_id="first-mine", decide=decide, observe_interval=0)
            result = await loop.run(GOALS)
        if scenario == "lost_entry_receipt":
            assert result["reason"] == "disconnected"
            assert loop.records()[-2]["status"] == "intent"
        assert not errors, errors
        if scenario in {"natural", "lobby_restart", "floor_restart", "lost_entry_receipt", "wrong_floor", "stale_visit"}:
            count = len(calls)
            async with connect("--bridge", "agentcontrol", env=env) as client:
                loop = SeasonLoop(client.call_tool, path, run_id="first-mine", decide=decide, observe_interval=0)
                resumed = await loop.run(GOALS)
            assert calls[count:] and set(calls[count:]) == {"observe"}
            if scenario == "lost_entry_receipt":
                assert resumed["reason"] == "effect_unverified"
            else:
                assert resumed == result

    assert not errors, errors
    writes = [tool for tool in calls if tool != "observe"]
    if scenario in {"natural", "lost_entry_receipt", "wrong_floor", "stale_visit"}:
        assert writes == ["travel_to", "event_choose", "event_choose", "mine_transition"], (result, writes)
    else:
        assert writes == {
            "lobby_restart": ["mine_transition"], "missing_sword": ["travel_to", "event_choose", "event_choose"],
            "not_triggered": ["travel_to"],
        }.get(scenario, [])
    if scenario in {"natural", "lobby_restart", "floor_restart"}:
        assert result == {"status": "completed", "game_date": DAY}
        final = loop.records()[-1]["evidence"]["after"]
        assert final["map_id"] == FLOOR1["map_id"] and final["mining"]["floor"] == 1
        assert final["mining"]["visit_id"] == "floor-1-visit"
        assert [item["item_id"] for item in final["inventory"]["items"]] == ["(W)0"]
    elif scenario != "lost_entry_receipt":
        assert result["reason"] == {
            "blocked": "mine_entrance_blocked", "old_bridge": "mine_intro_unknown", "wrong_floor": "mine_entry_unverified",
            "stale_visit": "mine_entry_unverified", "missing_sword": "mine_intro_sword_unverified",
            "not_triggered": "mine_intro_not_triggered",
        }[scenario]


async def test_mine_opening_unknown_does_not_trust_a_visible_warp():
    state = {"map_id": "Mountain", "game_time": 900, "exits": [WARP], "social": {
        "event_state": {"active": False, "controllable": True}, "progression": {"mine_intro_seen": False},
    }}

    async def no_read(name, arguments):
        pytest.fail(f"unexpected read: {name}")

    with pytest.raises(SeasonPaused, match="^mine_entrance_unknown$"):
        await decide_first_mine_entry(state, [], no_read)


async def test_uses_observed_mountain_route_and_rejects_quarry_warp():
    town = {"map_id": "Town", "x": 81, "y": 0}
    state = {"map_id": "Town", "game_time": 900, "exits": [{"target": town, "destination": MOUNTAIN, "available": True}],
             "social": {"event_state": {"active": False, "controllable": True},
                        "progression": {"mine_entrance_open": True, "mine_intro_seen": False}}}

    async def no_read(name, arguments):
        pytest.fail(f"unexpected read: {name}")

    action = await decide_first_mine_entry(state, [], no_read, goal_id="mine")
    assert action.tool == "travel_to" and action.goal_id == "mine" and action.arguments == {"target": MOUNTAIN}
    state.update(map_id="Mountain", exits=[{**WARP, "destination": {"map_id": "Mine", "x": 67, "y": 17}}])
    with pytest.raises(SeasonPaused, match="^mine_mountain_entrance_unavailable$"):
        await decide_first_mine_entry(state, [], no_read)
