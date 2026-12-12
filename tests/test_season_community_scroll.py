"""Exercise the scroll and wizard-letter observations through MCP stdio."""

import asyncio
import json
from uuid import uuid4

import pytest

from stardew_agent.season_community_scroll import decide_community_center_scroll
from stardew_agent.season_loop import SeasonLoop, SeasonPaused

from test_mcp_server import anyio_backend, connect

pytestmark = pytest.mark.anyio

TOWN = {"map_id": "Town", "x": 52, "y": 20}
CENTER = {"map_id": "CommunityCenter", "x": 32, "y": 23}
DOOR = {"target": TOWN, "destination": CENTER, "kind": "door", "available": True}
SCROLL = {"map_id": "CommunityCenter", "x": 14, "y": 23}
NOTE = {"id": "bundle_note:14:23", "target": SCROLL, "kind": "bundle_note", "available": True}
PLAN = {
    "source_text": "调查社区中心卷轴，确认巫师来信", "start_date": None, "end_date": None,
    "constraints": [], "unrecognized": [],
    "goals": [{"id": "scroll", "deadline": None, "priority": 1, "prerequisites": [], "alternatives": [],
               "success": [{"metric": "community_center_scroll_completed", "operator": "eq", "value": True}]}],
}


def snapshot(progress):
    return {"map_id": "Town", "exits": [DOOR], "social": {
        "event_state": {"active": False, "controllable": True},
        "progression": {"community_center_available": True,
                        "community_center_scroll_seen": False, "community_center_wizard_letter": "none", **progress},
    }}


@pytest.mark.parametrize(("progress", "reason"), [
    ({"community_center_available": False}, "center_unavailable"),
    ({"route": "joja"}, "route_unavailable"),
    ({"community_center_scroll_seen": True}, "invitation_unverified"),
    ({"community_center_wizard_letter": "scheduled"}, "invitation_unverified"),
    ({"community_center_wizard_letter": None}, "progress_unknown"),
    ({"community_center_scroll_seen": None}, "progress_unknown"),
])
async def test_incomplete_or_conflicting_observations_do_not_start_entry(progress, reason):
    with pytest.raises(SeasonPaused, match=f"^community_center_scroll_{reason}$"):
        decide_community_center_scroll(snapshot(progress))


async def test_uses_only_the_observed_native_door_and_first_scroll():
    state = snapshot({})
    state["exits"] = [{**DOOR, "available": False}]
    with pytest.raises(SeasonPaused, match="scroll_exit_unavailable"):
        decide_community_center_scroll(state)
    state.update(map_id="CommunityCenter", interactions=[{
        **NOTE, "id": "bundle_note:14:5", "target": {**SCROLL, "y": 5},
    }])
    with pytest.raises(SeasonPaused, match="scroll_note_unavailable"):
        decide_community_center_scroll(state)


@pytest.mark.parametrize("scenario", ["new_scroll", "after_receipt", "already_read", "letter_not_first", "old_bridge"])
async def test_scroll_policy_over_stdio(tmp_path, scenario):
    seen = scenario in {"already_read", "letter_not_first"}
    letter = {"already_read": "read", "letter_not_first": "mailbox"}.get(scenario, "none")
    position = TOWN
    current_menu = False
    restarted = False
    day = 6 if seen else 5
    calls = []
    errors = []

    async def bridge(reader, writer):
        nonlocal position, current_menu, seen, letter
        try:
            request = json.loads(await reader.readline())
            tool = request["op"]
            calls.append(tool)
            if tool == "observe":
                if scenario == "after_receipt" and seen and not restarted:
                    reply = {"schema": 1, "ok": False, "error": "sample_timeout"}
                else:
                    page = {"page_id": "scroll-page", "bundle_id": None, "can_donate": False} if current_menu else None
                    menu = {"id": "scroll-page", "kind": "JunimoNoteMenu", "object_id": NOTE["id"], "closable": True}
                    progress = {"community_center_available": True, "route": "undecided", "bundle_page": page}
                    if scenario != "old_bridge":
                        progress.update(community_center_scroll_seen=seen, community_center_wizard_letter=letter)
                    reply = {
                        "schema": 1, "ok": True, "action_protocol": 1, "extra_actions": ["bundle_donate"],
                        "save_key": "scroll-fixture", "session_id": "spring5", "control_epoch": 0, "seq": len(calls),
                        "game_date": {"year": 1, "season": "spring", "day": day}, "player": {**position, "farmer_id": "Fixture"},
                        "inventory": [], "exits": [DOOR] if position == TOWN else [],
                        "interactions": [NOTE] if position == CENTER else [],
                        "tiles": [{"map_id": position["map_id"], "x": x, "y": y, "in_bounds": True}
                                  for x, y in request.get("targets", [])],
                        "menu": "JunimoNoteMenu" if current_menu else None, "menu_state": menu if current_menu else None,
                        "special": {"next_mail_id": "otherMail"},
                        "social": {"event_state": {"active": False, "controllable": not current_menu},
                                   "progression": progress},
                    }
            else:
                assert not request["poll"]
                if tool == "travel_to":
                    assert not seen and position == TOWN and request["target"] == CENTER
                    position, reason = CENTER, "arrived"
                elif tool == "interact":
                    assert position == CENTER and not current_menu and not seen and letter == "none"
                    assert request["target"] == SCROLL and request["object_id"] == NOTE["id"]
                    current_menu, seen, letter, reason = True, True, "scheduled", "menu_opened"
                else:
                    assert tool == "menu_close" and current_menu and request["menu_id"] == "scroll-page"
                    current_menu, reason = False, "menu_closed"
                reply = {"schema": 1, "operation_id": request["operation_id"], "session_id": "spring5",
                         "control_epoch": 0, "status": "succeeded", "reason": reason, "position": position}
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
        return decide_community_center_scroll(state, goal_id=plan.goals[0].id)

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
               "STARDEW_MCP_CONTROL_OWNER": uuid4().hex}
        path = tmp_path / "scroll.sqlite"
        async with connect("--bridge", "agentcontrol", env=env) as first:
            loop = SeasonLoop(first.call_tool, path, run_id="scroll", decide=decide, observe_interval=0)
            result = await loop.run(PLAN)
        if scenario == "old_bridge":
            assert not errors, errors
            assert result["reason"] == "community_center_scroll_progress_unknown"
            assert set(calls) == {"observe"}
            return

        assert not errors, errors
        if scenario == "after_receipt":
            assert result["reason"] == "sample_timeout" and loop.records()[-2]["status"] == "receipt"
        else:
            assert result == {"status": "completed", "game_date": f"Spring {day}, Year 1"}

        before_restart = len(calls)
        restarted = True
        async with connect("--bridge", "agentcontrol", env=env) as second:
            loop = SeasonLoop(second.call_tool, path, run_id="scroll", decide=decide, observe_interval=0)
            assert await loop.run(PLAN) == {"status": "completed", "game_date": f"Spring {day}, Year 1"}
            # Replan from the game observation alone, without trusting the old journal's completion.
            state = (await second.call_tool("observe")).structuredContent["observation"]
            assert decide_community_center_scroll(state, goal_id="scroll") is None

    assert not errors, errors
    assert [tool for tool in calls[before_restart:] if tool != "observe"] == (
        ["menu_close"] if scenario == "after_receipt" else []
    )
    final = loop.records()[-1]["evidence"]["after"]
    observed = final["social"]["progression"]
    assert final["special"]["next_mail_id"] == "otherMail"
    assert observed["community_center_scroll_seen"] is True
    assert observed["community_center_wizard_letter"] == letter
    writes = [tool for tool in calls if tool != "observe"]
    if scenario in {"new_scroll", "after_receipt"}:
        assert writes == ["travel_to", "interact", "menu_close"]
        assert letter == "scheduled"
        intents = [row for row in loop.records() if row["status"] == "intent"]
        assert all(row["goal_id"] == "scroll" for row in intents)
        assert intents[-1]["evidence"]["before"]["social"]["progression"]["bundle_page"]["can_donate"] is False
    else:
        assert writes == []
