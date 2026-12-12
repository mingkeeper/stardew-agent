"""Exercise the original Community Center entry and event over MCP stdio."""

import asyncio
import json
from uuid import uuid4

import pytest

from stardew_agent import season_community_center
from stardew_agent.season_community_center import decide_community_center_intro
from stardew_agent.season_loop import SeasonLoop, SeasonPaused

from test_mcp_server import anyio_backend, connect

pytestmark = pytest.mark.anyio

DAY = "Spring 5, Year 1"
BUS = {"map_id": "BusStop", "x": 44, "y": 23}
TOWN = {"map_id": "Town", "x": 0, "y": 54}
INTERIOR = {"map_id": "CommunityCenter", "x": 32, "y": 22}
END = {"map_id": "Town", "x": 52, "y": 20}
ENTRY = {"target": BUS, "destination": TOWN, "kind": "warp", "available": True}
PLAN = {
    "source_text": "春五以后看完社区中心开场并确认开放", "start_date": DAY, "end_date": None,
    "constraints": [], "unrecognized": [],
    "goals": [{"id": "center", "deadline": None, "priority": 1, "prerequisites": [], "alternatives": [],
               "success": [{"metric": "community_center_intro_completed", "operator": "eq", "value": True}]}],
}


def initial_state():
    return {
        "game_date": DAY, "game_time": 900, "map_id": "BusStop", "exits": [ENTRY],
        "storage": {"is_host": True},
        "social": {
            "event_state": {"active": False, "controllable": True},
            "progression": {"community_center_available": False, "community_center_intro_seen": False,
                            "community_center_town_raining": False, "route": "undecided"},
        },
    }


async def unexpected_read(name, arguments):
    pytest.fail(f"unexpected read: {name}")


@pytest.mark.parametrize(("date", "time"), [(DAY, 800), (DAY, 1300), ("Spring 6, Year 1", 1000)])
async def test_entry_is_read_from_the_native_bus_stop_warp(date, time):
    state = {**initial_state(), "game_date": date, "game_time": time}
    action = await decide_community_center_intro(state, unexpected_read, goal_id="center")
    assert (action.goal_id, action.tool, action.arguments) == ("center", "travel_to", {"target": TOWN})


async def test_farm_approach_uses_only_the_observed_exit():
    farm = {"map_id": "Farm", "x": 68, "y": 23}
    state = {**initial_state(), "map_id": "Farm",
             "exits": [{"available": True, "target": farm, "destination": BUS}]}
    action = await decide_community_center_intro(state, unexpected_read)
    assert action.tool == "travel_to" and action.arguments == {"target": BUS}


async def test_already_seen_and_open_completes_without_reentry():
    state = {**initial_state(), "map_id": "Town", "game_time": 1500}
    state["social"]["progression"].update(
        community_center_intro_seen=True, community_center_available=True, community_center_town_raining=True,
    )
    assert await decide_community_center_intro(state, unexpected_read) is None


@pytest.mark.parametrize(("overrides", "progress", "reason"), [
    ({"game_date": "Spring 4, Year 1"}, {}, "defer_before_spring_5"),
    ({"game_time": 750}, {}, "defer_outside_window"),
    ({"game_time": 1310}, {}, "defer_outside_window"),
    ({"game_time": None}, {}, "time_unknown"),
    ({}, {"community_center_town_raining": True}, "defer_rain"),
    ({}, {"community_center_town_raining": None}, "weather_unknown"),
    ({}, {"community_center_intro_seen": None}, "progress_unknown"),
    ({}, {"community_center_intro_seen": True}, "opening_unverified"),
    ({}, {"community_center_available": True}, "opening_unverified"),
    ({}, {"route": "joja"}, "route_unavailable"),
    ({"storage": {}}, {}, "host_unverified"),
    ({"storage": {"is_host": False}}, {}, "host_unverified"),
    ({"exits": [{**ENTRY, "available": False}]}, {}, "bus_stop_route_unavailable"),
    ({"exits": [{**ENTRY, "destination": {**TOWN, "y": 55}}]}, {}, "bus_stop_route_unavailable"),
    ({"exits": [{**ENTRY, "target": {**BUS, "map_id": "Farm"}}]}, {}, "bus_stop_route_unavailable"),
])
async def test_unmet_conditions_send_no_action(overrides, progress, reason):
    state = {**initial_state(), **overrides}
    state["social"]["progression"].update(progress)
    with pytest.raises(SeasonPaused, match=f"^community_center_{reason}$"):
        await decide_community_center_intro(state, unexpected_read)


async def test_rain_defers_until_a_new_eligible_day():
    state = initial_state()
    progress = state["social"]["progression"]
    progress["community_center_town_raining"] = True
    with pytest.raises(SeasonPaused, match="^community_center_defer_rain$"):
        await decide_community_center_intro(state, unexpected_read)
    state["game_date"] = "Spring 6, Year 1"
    progress["community_center_town_raining"] = False
    assert (await decide_community_center_intro(state, unexpected_read)).arguments == {"target": TOWN}


@pytest.mark.parametrize("scenario", [
    "success", "not_triggered", "still_locked", "forced_menu", "epoch_changed", "timeout",
    "late_page_reply", "missing_page_reply",
])
async def test_native_entry_and_pages_through_season_loop(tmp_path, monkeypatch, scenario):
    monkeypatch.setattr(season_community_center, "_PAGE_POLL_SECONDS", 0.01)
    if scenario in {"timeout", "late_page_reply", "missing_page_reply"}:
        monkeypatch.setattr(season_community_center, "_PAGE_WAIT_SECONDS", 0.5)
    position = BUS
    page = 0
    observations = 0
    waits = []
    requests = []
    errors = []
    late_page_sent = asyncio.Event()
    unanswered_connection_closed = asyncio.Event()

    async def bridge(reader, writer):
        nonlocal position, page, observations
        try:
            request = json.loads(await reader.readline())
            command = request["op"]
            requests.append(command)
            late_page_reply = False
            if command == "observe":
                if waits and scenario == "missing_page_reply":
                    # A genuine AgentControl socket must close without receiving any bytes.
                    assert await reader.read() == b""
                    unanswered_connection_closed.set()
                    return
                late_page_reply = bool(waits) and scenario == "late_page_reply"
                if late_page_reply:
                    # The first planner read delivers a ready page after the policy deadline.
                    await asyncio.sleep(0.55)
                observations += int(page == 1)
                active = page in {1, 2}
                # Opening flag is set by the script before its first dialogue.
                opened = active or (page == 3 and scenario != "still_locked")
                ready = late_page_reply or page == 2 or (page == 1 and observations >= 5 and scenario != "timeout")
                dialogue = {"id": f"page-{page}", "kind": "dialogue"} if ready else None
                menu = "DialogueBox" if ready else ("ItemGrabMenu" if active and scenario == "forced_menu" else None)
                epoch = int(page == 1 and observations >= 4 and scenario == "epoch_changed")
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1, "extra_actions": ["event_choose"],
                    "save_key": "center-fixture", "session_id": "spring5", "control_epoch": epoch,
                    "seq": len(requests), "game_date": {"year": 1, "season": "spring", "day": 5},
                    "game_time": 900, "player": {**position, "farmer_id": "Fixture"},
                    "storage": {"is_host": True}, "exits": [ENTRY] if position == BUS else [],
                    "inventory": [],
                    "tiles": [{"map_id": position["map_id"], "x": x, "y": y, "in_bounds": True}
                              for x, y in request.get("targets", [])],
                    "menu": menu, "menu_state": dialogue,
                    "social": {
                        "event_state": {"active": active, "event_id": "611439" if active else None,
                                        "controllable": not active, "page_id": dialogue["id"] if dialogue else None,
                                        "options": [{"id": "continue", "available": True}] if ready else []},
                        "progression": {"community_center_intro_seen": page == 3,
                                        "community_center_town_raining": False, "community_center_available": opened},
                    },
                }
            else:
                assert not request["poll"]
                status, reason = "succeeded", "arrived"
                if command == "travel_to":
                    assert position == BUS and request["target"] == TOWN
                    position = TOWN
                    if scenario != "not_triggered":
                        page = 1
                        status, reason = "failed", "player_busy"
                else:
                    assert command == "event_choose" and page in {1, 2}
                    assert request["action_args"] == {"page_id": f"page-{page}", "choice_id": "continue"}
                    page += 1
                    position = INTERIOR if page == 2 else END
                    reason = "event_page_changed" if page == 2 else "event_finished"
                reply = {"schema": 1, "session_id": "spring5", "control_epoch": 0,
                         "operation_id": request["operation_id"], "status": status, "reason": reason,
                         "position": position}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
            if late_page_reply:
                late_page_sent.set()
        except Exception as error:
            errors.append(error)
            writer.write(b'{"schema": 1, "ok": false, "error": "fixture_failure"}\n')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def decide(state, plan, records, read):
        async def track_read(name, arguments):
            waits.append((name, arguments))
            return await read(name, arguments)

        return await decide_community_center_intro(state, track_read, goal_id=plan.goals[0].id)

    path = tmp_path / "center.sqlite"
    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
               "STARDEW_MCP_CONTROL_OWNER": uuid4().hex}
        async with connect("--bridge", "agentcontrol", env=env) as first:
            loop = SeasonLoop(first.call_tool, path, run_id="spring5", decide=decide, observe_interval=0)
            async with asyncio.timeout(15 if scenario == "missing_page_reply" else None):
                result = await loop.run(PLAN)
            reply_drained_at_pause = late_page_sent.is_set()
        if scenario == "success":
            assert result == {"status": "completed", "game_date": DAY}
            before_restart = len(requests)
            async with connect("--bridge", "agentcontrol", env=env) as second:
                loop = SeasonLoop(second.call_tool, path, run_id="spring5", decide=decide, observe_interval=0)
                assert await loop.run(PLAN) == result
            assert requests[before_restart:] and set(requests[before_restart:]) == {"observe"}

    assert not errors, errors
    writes = [command for command in requests if command != "observe"]
    if scenario in {"success", "still_locked"}:
        assert writes == ["travel_to", "event_choose", "event_choose"]
        assert waits and set(name for name, _ in waits) == {"observe"}
        records = loop.records()
        entry, = [row for row in records if row["status"] == "deferred"]
        assert entry["evidence"]["reason"] == "player_busy"
        assert entry["evidence"]["after"]["social"]["event_state"]["event_id"] == "611439"
        page_intents = [row for row in records if row["status"] == "intent" and row["evidence"]["tool"] == "event_choose"]
        assert [row["evidence"]["before"]["map_id"] for row in page_intents] == ["Town", "CommunityCenter"]
        assert all(row["goal_id"] == "center" for row in page_intents)
        if scenario == "success":
            after = records[-1]["evidence"]["after"]
            assert after["social"]["progression"]["community_center_available"] is True
            assert after["social"]["progression"]["community_center_intro_seen"] is True
            assert after["social"]["event_state"]["active"] is False
        else:
            assert result["reason"] == "community_center_opening_unverified"
    else:
        assert writes == ["travel_to"]
        assert result["reason"] == {
            "not_triggered": "community_center_entry_not_triggered",
            "forced_menu": "community_center_event_menu_unavailable",
            "epoch_changed": "community_center_wait_context_changed",
            "timeout": "community_center_event_waiting",
            "late_page_reply": "community_center_event_waiting",
            "missing_page_reply": "read_timeout",
        }[scenario]
        if scenario == "late_page_reply":
            assert reply_drained_at_pause
            assert waits == [("observe", {})]
        if scenario == "missing_page_reply":
            assert unanswered_connection_closed.is_set()
            assert waits == [("observe", {})]
