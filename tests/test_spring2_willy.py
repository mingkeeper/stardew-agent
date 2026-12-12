"""Offline Spring 2 letter and original Bamboo Pole event over MCP stdio."""

import asyncio
import json

import pytest

from stardew_agent import season_willy
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_willy import decide_willy_intro, decide_willy_intro_with_wait

from test_mcp_server import anyio_backend, connect

pytestmark = pytest.mark.anyio

LETTER = "spring_2_1"
EVENT = "739330"
ROD = "(T)BambooPole"


@pytest.mark.parametrize("scenario", [
    "unread_letter", "host_mail", "already_has_rod", "seen_without_rod",
    "full_before_entry", "overflow_menu", "legacy_observation", "mail_unavailable", "after_hours",
])
async def test_spring2_willy_letter_event_and_rod(scenario):
    beach = {"map_id": "Beach", "x": 38, "y": 0}
    farm = {"map_id": "Farm", "x": 67, "y": 16}
    town = {"map_id": "Town", "x": 54, "y": 109}
    mailbox = {"id": "mail:68:16", "kind": "mail", "available": True,
               "target": {**farm, "x": 68}}
    local_mail = scenario not in {"unread_letter", "host_mail", "full_before_entry", "mail_unavailable"}
    host_mail = scenario == "host_mail"
    seen = scenario == "seen_without_rod"
    inventory = [
        {"slot": slot, "item_id": "(O)388", "quantity": 1}
        for slot in range(12 if scenario in {"full_before_entry", "overflow_menu"} else 1)
    ]
    if scenario == "already_has_rod":
        inventory.append({"slot": 1, "item_id": ROD, "quantity": 1})
    position = beach if scenario == "overflow_menu" else (
        town if scenario in {"unread_letter", "host_mail"} else farm
    )
    page = 1 if scenario == "overflow_menu" else 0
    menu = "overflow" if scenario == "overflow_menu" else None
    game_time = 1720 if scenario == "after_hours" else 900
    operations = []

    async def bridge(reader, writer):
        nonlocal local_mail, seen, position, page, menu
        try:
            request = json.loads(await reader.readline())
            command = request["op"]
            operations.append(command)
            if command == "observe":
                active = page > 0
                event_page = f"willy:{page}" if active and menu != "overflow" else None
                progression = {"route": "undecided"}
                if scenario != "legacy_observation":
                    progression.update(willy_intro_mail_received=local_mail or host_mail, willy_intro_seen=seen)
                menu_state = None
                if menu == "letter":
                    menu_state = {"id": menu, "kind": "LetterViewerMenu", "closable": True, "letter": {
                        "mail_id": LETTER, "registered": True, "attachments": False, "ready": True,
                    }}
                elif menu == "overflow":
                    menu_state = {"id": menu, "kind": "container", "container": None}
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1,
                    "extra_actions": ["event_choose", "special_open", "special_close"],
                    "save_key": "spring2-fixture", "session_id": "spring2", "control_epoch": 0,
                    "seq": len(operations), "inventory_capacity": 12,
                    "game_date": {"year": 1, "season": "spring", "day": 2}, "game_time": game_time,
                    "player": {**position, "farmer_id": "Fixture"}, "inventory": inventory, "tiles": [],
                    "exits": [{"target": {**town, "y": 110}, "destination": beach, "available": True}]
                    if position == town else [],
                    "menu_state": menu_state,
                    "special": {
                        "next_mail_id": None if local_mail or host_mail or scenario == "mail_unavailable" else LETTER,
                        "entries": [mailbox] if position == farm else [], "menu": menu_state,
                    },
                    "social": {"progression": progression, "event_state": {
                        "active": active, "event_id": EVENT if active else None, "page_id": event_page,
                        "options": [{"id": "continue", "available": True}] if event_page else [],
                        "controllable": not active and menu is None,
                    }},
                }
            else:
                if command == "special_open":
                    assert request["target"] == mailbox["target"] and request["action_args"]["entry_id"] == mailbox["id"]
                    local_mail, menu = True, "letter"
                    reason, after = "letter_opened", {"mail_id": LETTER, "registered": True}
                elif command == "special_close":
                    assert request["action_args"]["menu_id"] == menu == "letter"
                    menu = None
                    reason, after = "menu_closed", None
                elif command == "travel_to":
                    assert request["target"] == beach and not seen and (local_mail or host_mail)
                    position, page = beach, 1
                    reason, after = "player_busy", None
                else:
                    assert command == "event_choose" and request["action_args"] == {
                        "page_id": f"willy:{page}", "choice_id": "continue",
                    }
                    if page == 1:
                        page = 2
                        reason = "event_page_changed"
                    else:
                        inventory.append({"slot": 1, "item_id": ROD, "quantity": 1})
                        page, seen = 0, True
                        position = {"map_id": "Beach", "x": 42, "y": 36}
                        reason = "event_finished"
                    after = {"event_id": EVENT if page else None}
                reply = {
                    "schema": 1, "operation_id": request["operation_id"], "position": position,
                    "status": "failed" if reason == "player_busy" else "succeeded", "reason": reason, "after": after,
                }
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1])}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            async def observe():
                return (await client.call_tool("observe")).structuredContent["observation"]

            async def action(decision):
                assert decision.goal_id == "willy"
                result = await client.call_tool(decision.tool, {
                    "session_id": "spring2", "control_epoch": 0,
                    "operation_id": f"{decision.tool}-{len(operations)}", **decision.arguments,
                })
                return result.structuredContent

            route = None
            if scenario == "unread_letter":
                route = await observe()
                assert route["map_id"] == "Town"
                position = farm  # Set up the mailbox after recording an available Town exit.
            start = await observe()
            assert start["game_date"] == "Spring 2, Year 1"

            def decide(state):
                return decide_willy_intro(state, goal_id="willy", beach_route_observation=route)

            if start["special"]["next_mail_id"] == LETTER:
                opened = await action(decide(start))
                assert opened["reason"] == "letter_opened" and opened["after"] == {"mail_id": LETTER, "registered": True}
                assert (await action(decide(await observe())))["reason"] == "menu_closed"
                start = await observe()
                assert start["social"]["progression"]["willy_intro_mail_received"]
                assert start["special"]["next_mail_id"] is None

            pauses = {
                "seen_without_rod": "willy_rod_missing_after_event", "full_before_entry": "willy_inventory_full",
                "overflow_menu": "willy_reward_overflow", "legacy_observation": "willy_progress_unknown",
                "mail_unavailable": "willy_letter_unavailable", "after_hours": "willy_beach_time_unavailable",
            }
            if scenario in pauses or scenario == "already_has_rod":
                if scenario in pauses:
                    with pytest.raises(SeasonPaused, match=pauses[scenario]):
                        decide(start)
                else:
                    assert decide(start) is None
                assert operations == (["observe", "special_open", "observe", "special_close", "observe"]
                                      if scenario == "full_before_entry" else ["observe"])
                return

            assert (await action(decide(start)))["reason"] == "player_busy"
            for reason in ("event_page_changed", "event_finished"):
                assert (await action(decide(await observe())))["reason"] == reason
            final = await observe()
            assert decide(final) is None
            assert [(row["slot"], row["quantity"]) for row in final["inventory"]["items"] if row["item_id"] == ROD] == [(1, 1)]
            assert operations.count("travel_to") == 1


@pytest.fixture
def ready_to_visit():
    return {
        "map_id": "Town", "seq": 8, "save_key": "save", "session_id": "spring2", "control_epoch": 0,
        "game_date": "Spring 2, Year 1", "game_time": 900, "player": {"farmer_id": "farmer"},
        "inventory": {"capacity": 12, "items": []},
        "social": {"event_state": {"active": False, "controllable": True}, "progression": {
            "willy_intro_mail_received": True, "willy_intro_seen": False,
        }},
    }


def test_willy_uses_observed_beach_coordinates(ready_to_visit):
    target = {"map_id": "Beach", "x": 71, "y": 3}
    ready_to_visit["exits"] = [
        {"target": {"map_id": "Town", "x": 73, "y": 19}, "destination": target, "available": True},
    ]
    assert decide_willy_intro(ready_to_visit).arguments == {"target": target}


@pytest.mark.parametrize("bad_route", ["absent", "stale_session", "wrong_owner", "future", "blocked"])
def test_willy_pauses_without_valid_beach_exit(ready_to_visit, bad_route):
    target = {"map_id": "Beach", "x": 71, "y": 3}
    route = {**ready_to_visit, "seq": 7, "exits": [
        {"target": {"map_id": "Town", "x": 73, "y": 19}, "destination": target, "available": bad_route != "blocked"},
    ]}
    if bad_route == "stale_session":
        route["session_id"] = "old"
    elif bad_route == "wrong_owner":
        route["player"] = {"farmer_id": "different"}
    elif bad_route == "future":
        route["seq"] = 9
    state = {**ready_to_visit, "map_id": "Farm"}
    with pytest.raises(SeasonPaused, match="willy_beach_route_unavailable"):
        decide_willy_intro(state, beach_route_observation=None if bad_route == "absent" else route)


def test_willy_does_not_leave_and_reenter_beach(ready_to_visit):
    with pytest.raises(SeasonPaused, match="willy_event_not_triggered"):
        decide_willy_intro({**ready_to_visit, "map_id": "Beach"})


@pytest.mark.parametrize("capacity,slots", [(None, []), (12, [None]), (12, [0, 0])])
def test_willy_requires_proof_of_a_free_inventory_slot(ready_to_visit, capacity, slots):
    ready_to_visit["inventory"] = {"capacity": capacity, "items": [
        {"slot": slot, "item_id": "(O)388", "quantity": 1} for slot in slots
    ]}
    with pytest.raises(SeasonPaused, match="willy_inventory_unknown"):
        decide_willy_intro(ready_to_visit)


@pytest.mark.parametrize(("menu", "slots", "options", "reason"), [
    ("ItemGrabMenu", 1, [{"id": "continue", "available": True}], "willy_reward_overflow"),
    ("DialogueBox", 12, [{"id": "continue", "available": True}], "willy_inventory_full"),
    ("DialogueBox", 1, [{"id": "continue", "available": False}], "willy_event_waiting"),
    ("DialogueBox", 1, [{"id": "response:0", "available": True}], "willy_event_waiting"),
])
def test_willy_pauses_without_safe_event_step(ready_to_visit, menu, slots, options, reason):
    ready_to_visit.update(map_id="Beach", menu=menu)
    ready_to_visit["inventory"]["items"] = [
        {"slot": slot, "item_id": "(O)388", "quantity": 1} for slot in range(slots)
    ]
    ready_to_visit["social"]["event_state"] = {
        "active": True, "event_id": EVENT, "page_id": "willy", "options": options,
    }
    with pytest.raises(SeasonPaused, match=reason):
        decide_willy_intro(ready_to_visit)


def test_willy_keeps_advancing_after_rod_fills_last_slot(ready_to_visit):
    ready_to_visit.update(map_id="Beach", menu="DialogueBox")
    ready_to_visit["inventory"] = {"capacity": 1, "items": [{"slot": 0, "item_id": ROD, "quantity": 1}]}
    ready_to_visit["social"]["event_state"] = {
        "active": True, "event_id": EVENT, "page_id": "willy:end", "options": [{"id": "continue", "available": True}],
    }
    action = decide_willy_intro(ready_to_visit)
    assert (action.tool, action.arguments) == ("event_choose", {"page_id": "willy:end", "choice_id": "continue"})


@pytest.fixture
def waiting_for_willy(ready_to_visit, monkeypatch):
    monkeypatch.setattr(season_willy, "_PAGE_POLL_SECONDS", 0)
    ready_to_visit["map_id"] = "Beach"
    ready_to_visit["social"]["event_state"] = {"active": True, "event_id": EVENT, "options": []}
    return ready_to_visit


@pytest.mark.parametrize(("change", "reason"), [
    ({"control_epoch": 1}, "willy_wait_context_changed"),
    ({"session_id": "reload"}, "willy_wait_context_changed"),
    ({"seq": 8}, "willy_wait_context_changed"),
    ({"map_id": "Town"}, "willy_wait_event_changed"),
    ({"social": {"event_state": {"active": True, "event_id": "another-event"}}}, "willy_wait_event_changed"),
    ({"social": {"event_state": {"active": False}}}, "willy_wait_event_changed"),
    ({"menu": "ItemGrabMenu"}, "willy_reward_overflow"),
])
async def test_willy_wait_pauses_if_observation_changes(waiting_for_willy, change, reason):
    calls = []

    async def read(tool, arguments):
        calls.append((tool, arguments))
        return {"ok": True, "observation": {**waiting_for_willy, "seq": 9, **change}}

    with pytest.raises(SeasonPaused, match=reason):
        await decide_willy_intro_with_wait(waiting_for_willy, read)
    assert calls == [("observe", {})]


async def test_willy_wait_has_a_deadline_even_if_sampling_hangs(waiting_for_willy, monkeypatch):
    monkeypatch.setattr(season_willy, "_PAGE_WAIT_SECONDS", 0.02)
    calls = []

    async def read(tool, arguments):
        calls.append((tool, arguments))
        await asyncio.Future()

    with pytest.raises(SeasonPaused, match="willy_event_waiting"):
        await decide_willy_intro_with_wait(waiting_for_willy, read)
    assert calls == [("observe", {})]


async def test_willy_wait_preserves_an_unrecognized_choice(waiting_for_willy):
    waiting_for_willy["menu"] = "DialogueBox"
    waiting_for_willy["social"]["event_state"]["options"] = [{"id": "response:0", "available": True}]

    async def read(tool, arguments):
        pytest.fail(f"Unexpected read of {tool}")

    with pytest.raises(SeasonPaused, match="willy_event_waiting"):
        await decide_willy_intro_with_wait(waiting_for_willy, read)
