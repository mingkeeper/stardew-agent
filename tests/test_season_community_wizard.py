"""Run the wizard letter and original 112 event through MCP stdio and SeasonLoop."""

import asyncio
import json
from copy import deepcopy
from uuid import uuid4

import pytest

from stardew_agent import season_community_wizard
from stardew_agent.season_community_wizard import decide_community_center_wizard
from stardew_agent.season_loop import SeasonLoop, SeasonPaused

from test_mcp_server import anyio_backend, connect
from test_season_community_center import PLAN

pytestmark = pytest.mark.anyio

FARM = {"map_id": "Farm", "x": 67, "y": 16}
FOREST = {"map_id": "Forest", "x": 35, "y": 19}
HOUSE = {"map_id": "WizardHouse", "x": 8, "y": 24}
DOOR = {"target": {"map_id": "Forest", "x": 10, "y": 19}, "destination": HOUSE, "kind": "door", "available": True}
MAIL = {"id": "mail:68:16", "target": {**FARM, "x": 68}, "kind": "mail", "available": True}
LETTER = "wizardJunimoNote"
DAY = "Spring 6, Year 1"
GOAL_PLAN = {**PLAN, "source_text": "读巫师邀请，原版到访并确认能解读卷轴", "start_date": None, "goals": [
    {**PLAN["goals"][0], "id": "wizard", "success": [{"metric": "community_center_wizard_intro_completed",
                                                      "operator": "eq", "value": True}]},
]}


@pytest.mark.parametrize("scenario", [
    "natural", "letter_restart", "entry_restart", "already_done", "nonfirst", "scheduled",
    "after_hours", "legacy", "missing_unlock",
])
async def test_wizard_route_recovers_through_stdio(tmp_path, monkeypatch, scenario):
    monkeypatch.setattr(season_community_wizard, "_POLL_SECONDS", 0)
    position = FOREST if scenario in {"already_done", "after_hours"} else FARM
    invitation = {"already_done": "read", "after_hours": "read", "scheduled": "scheduled"}.get(scenario, "mailbox")
    seen = deciphered = scenario == "already_done"
    letter_page = None
    event_page = 0
    reads = 0
    event_frames = 0
    lost = False
    resumed = False
    calls = []
    errors = []

    async def bridge(reader, writer):
        nonlocal position, invitation, seen, deciphered, letter_page, event_page, reads, event_frames, lost
        try:
            request = json.loads(await reader.readline())
            tool = request["op"]
            calls.append(tool)
            if tool == "observe":
                reads += 1
                event_frames += int(event_page == 1)
                active = event_page in (1, 2)
                ready = active and (event_page == 2 or event_frames >= 5)
                page = f"wizard:{event_page}" if ready else None
                menu = {"id": page, "kind": "dialogue"} if ready else None
                menu_name = "DialogueBox" if ready else None
                special_menu = None
                if letter_page is not None:
                    menu_name = "LetterViewerMenu"
                    menu = {"id": f"letter:{letter_page}", "kind": menu_name, "closable": True}
                    special_menu = {**menu, "letter": {"mail_id": LETTER, "page": letter_page, "total_pages": 2,
                                                      "registered": True, "attachments": False, "ready": True}}
                progress = {"community_center_available": True, "community_center_scroll_seen": True,
                            "community_center_wizard_letter": invitation, "bundle_page": None}
                if scenario != "legacy":
                    progress.update(community_center_wizard_intro_seen=seen, community_center_scroll_deciphered=deciphered)
                first_mail = "otherMail" if scenario == "nonfirst" else LETTER if invitation == "mailbox" else None
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1,
                    "extra_actions": ["special_open", "letter_page", "special_close", "event_choose"],
                    "session_id": "wizard", "control_epoch": 0, "seq": reads, "save_key": "fixture",
                    "game_date": {"year": 1, "season": "spring", "day": 6},
                    "game_time": 2300 if scenario == "after_hours" else 900,
                    "player": {**position, "farmer_id": "Fixture"}, "inventory": [],
                    "tiles": [{"map_id": position["map_id"], "x": x, "y": y, "in_bounds": True}
                              for x, y in request.get("targets", [])],
                    "exits": ([{"target": FARM, "destination": FOREST, "kind": "warp", "available": True}]
                              if position == FARM else [DOOR] if position == FOREST else []),
                    "menu": menu_name, "menu_state": menu,
                    "special": {"next_mail_id": first_mail, "menu": special_menu,
                                "entries": [MAIL] if position == FARM else []},
                    "social": {
                        "event_state": {"active": active, "event_id": "112" if active else None,
                                        "controllable": not active and menu is None, "page_id": page,
                                        "options": [{"id": "continue", "available": True}] if ready else []},
                        "progression": progress,
                    },
                }
                if lost and not resumed:
                    reply = {"schema": 1, "ok": False, "error": "sample_timeout"}
            else:
                assert not request["poll"]
                status, reason = "succeeded", "applied"
                if tool == "special_open":
                    assert invitation == "mailbox" and position == FARM and letter_page is None
                    assert request["target"] == MAIL["target"] and request["action_args"]["entry_id"] == MAIL["id"]
                    invitation, letter_page, reason = "read", 0, "letter_opened"
                    lost = scenario == "letter_restart"
                elif tool == "letter_page":
                    assert request["menu_id"] == "letter:0" and request["action_args"]["direction"] == "next"
                    assert letter_page == 0
                    letter_page, reason = 1, "letter_page_changed"
                elif tool == "special_close":
                    assert request["menu_id"] == "letter:1" and letter_page == 1
                    letter_page, reason = None, "menu_closed"
                elif tool == "travel_to":
                    assert invitation == "read" and letter_page is None
                    target = request["target"]
                    if position == FARM:
                        assert target == FOREST
                    else:
                        assert position == FOREST and target == HOUSE and not seen
                        event_page, status, reason = 1, "failed", "player_busy"
                        lost = scenario == "entry_restart"
                    position = target
                else:
                    assert tool == "event_choose" and position == HOUSE and event_page in {1, 2}
                    assert request["action_args"] == {"page_id": f"wizard:{event_page}", "choice_id": "continue"}
                    if event_page == 1:
                        event_page, reason = 2, "event_page_changed"
                        deciphered = scenario != "missing_unlock"
                    else:
                        event_page, seen, position, reason = 3, True, FOREST, "event_finished"
                reply = {"schema": 1, "operation_id": request["operation_id"], "session_id": "wizard",
                         "control_epoch": 0, "position": position, "status": status, "reason": reason}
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
        return await decide_community_center_wizard(state, read, goal_id=plan.goals[0].id)

    path = tmp_path / "wizard.sqlite"
    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
               "STARDEW_MCP_CONTROL_OWNER": uuid4().hex}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            loop = SeasonLoop(client.call_tool, path, run_id="wizard", decide=decide, observe_interval=0)
            result = await loop.run(GOAL_PLAN)
        assert not errors, errors
        if scenario in {"letter_restart", "entry_restart"}:
            assert result["reason"] == "sample_timeout"
            assert loop.records()[-2]["status"] == "receipt"
            resumed = True
            async with connect("--bridge", "agentcontrol", env=env) as client:
                loop = SeasonLoop(client.call_tool, path, run_id="wizard", decide=decide, observe_interval=0)
                result = await loop.run(GOAL_PLAN)

        if scenario in {"natural", "letter_restart", "entry_restart", "already_done"}:
            assert result == {"status": "completed", "game_date": DAY}, (result, calls)
            count = len(calls)
            async with connect("--bridge", "agentcontrol", env=env) as client:
                loop = SeasonLoop(client.call_tool, path, run_id="wizard", decide=decide, observe_interval=0)
                assert await loop.run(GOAL_PLAN) == result
            assert calls[count:] and set(calls[count:]) == {"observe"}

    assert not errors, errors
    writes = [tool for tool in calls if tool != "observe"]
    if scenario in {"natural", "letter_restart", "entry_restart", "missing_unlock"}:
        assert writes == ["special_open", "letter_page", "special_close", "travel_to", "travel_to",
                          "event_choose", "event_choose"], (result, writes)
        assert seen and invitation == "read"
        intents = [row for row in loop.records() if row["status"] == "intent"]
        first_page = next(row for row in intents if row["evidence"]["tool"] == "event_choose")
        assert first_page["evidence"]["before"]["social"]["progression"]["community_center_wizard_intro_seen"] is False
        if scenario != "missing_unlock":
            final = loop.records()[-1]["evidence"]["after"]
            assert final["social"]["event_state"]["controllable"] is True
            assert final["social"]["progression"]["community_center_scroll_deciphered"] is True
            assert final["social"]["progression"]["bundle_page"] is None
    else:
        assert writes == []
    if scenario in {"nonfirst", "scheduled", "legacy", "after_hours", "missing_unlock"}:
        assert result["reason"] == {
            "nonfirst": "wizard_invitation_not_first", "scheduled": "wizard_invitation_pending",
            "legacy": "wizard_deciphering_unknown", "after_hours": "wizard_visit_time_unavailable",
            "missing_unlock": "wizard_deciphering_unverified",
        }[scenario]


def forest_snapshot(game_time):
    return {
        "map_id": "Forest", "game_time": game_time, "exits": [DOOR], "save_key": "fixture",
        "game_date": DAY, "session_id": "wizard", "control_epoch": 0, "seq": 1,
        "player": {**FOREST, "farmer_id": "Fixture"},
        "social": {"event_state": {"active": False, "controllable": True}, "progression": {
            "community_center_scroll_seen": True, "community_center_wizard_letter": "read",
            "community_center_wizard_intro_seen": False, "community_center_scroll_deciphered": False,
        }},
    }


async def no_read(tool, arguments):
    pytest.fail(f"unexpected probe: {tool}")


@pytest.mark.parametrize("clock", [600, 2250])
async def test_native_door_requires_observation_within_its_opening_window(clock):
    state = forest_snapshot(clock)
    action = await decide_community_center_wizard(state, no_read)
    assert action.tool == "travel_to" and action.arguments == {"target": HOUSE}
    state["exits"] = [{**DOOR, "available": False}]
    with pytest.raises(SeasonPaused, match="^wizard_door_unavailable$"):
        await decide_community_center_wizard(state, no_read)


@pytest.mark.parametrize(("case", "reason"), [
    ("late", "wizard_intro_waiting"),
    ("context_changed", "wizard_wait_context_changed"),
    ("completed_between_frames", "wizard_intro_observation_advanced"),
])
async def test_animation_reads_can_only_advance_the_same_current_event(case, reason, monkeypatch):
    monkeypatch.setattr(season_community_wizard, "_WAIT_SECONDS", 0.04 if case == "late" else 0.5)
    monkeypatch.setattr(season_community_wizard, "_POLL_SECONDS", 0)
    state = forest_snapshot(1200)
    state.update(map_id="WizardHouse")
    state["player"].update(HOUSE)
    state["social"]["event_state"].update(active=True, event_id="112", controllable=False)
    state["social"]["progression"]["community_center_scroll_deciphered"] = True
    read_finished = False

    async def read(tool, arguments):
        nonlocal read_finished
        assert tool == "observe" and not arguments
        frame = deepcopy(state)
        frame["seq"] += 1
        after = frame["social"]["event_state"]
        if case == "completed_between_frames":
            frame.update(map_id="Forest")
            frame["player"].update(FOREST)
            after.update(active=False, event_id=None, controllable=True)
            frame["social"]["progression"]["community_center_wizard_intro_seen"] = True
        else:
            frame["menu"] = "DialogueBox"
            after.update(page_id="late-page", options=[{"id": "continue", "available": True}])
            if case == "late":
                await asyncio.sleep(0.07)
            else:
                frame["control_epoch"] += 1
        read_finished = True
        return {"ok": True, "observation": frame}

    with pytest.raises(SeasonPaused, match=f"^{reason}$"):
        await decide_community_center_wizard(state, read)
    assert read_finished
