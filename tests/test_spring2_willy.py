"""Offline Spring 2 letter and original Bamboo Pole event over MCP stdio."""

import asyncio
import json

import pytest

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
    position = beach if scenario == "overflow_menu" else farm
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
                    menu_state = {"id": menu, "kind": "LetterViewerMenu"}
                elif menu == "overflow":
                    menu_state = {"id": menu, "kind": "container", "container": None}
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1,
                    "extra_actions": ["event_choose", "special_open", "special_close"],
                    "save_key": "spring2-fixture", "session_id": "spring2", "control_epoch": 0,
                    "seq": len(operations), "inventory_capacity": 12,
                    "game_date": {"year": 1, "season": "spring", "day": 2}, "game_time": game_time,
                    "player": {**position, "farmer_id": "Fixture"}, "inventory": inventory, "tiles": [],
                    "menu_state": menu_state,
                    "special": {
                        "next_mail_id": None if local_mail or host_mail or scenario == "mail_unavailable" else LETTER,
                        "entries": [mailbox], "menu": menu_state,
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

            async def action(name, **fields):
                result = await client.call_tool(name, {
                    "session_id": "spring2", "control_epoch": 0, "operation_id": f"{name}-{len(operations)}", **fields,
                })
                return result.structuredContent

            start = await observe()
            assert start["game_date"] == "Spring 2, Year 1"
            progress = start["social"]["progression"]
            if scenario == "legacy_observation":
                assert "willy_intro_seen" not in progress and "willy_intro_mail_received" not in progress
                assert operations == ["observe"]
                return
            assert progress["willy_intro_seen"] is seen
            assert progress["willy_intro_mail_received"] is (local_mail or host_mail)
            if start["special"]["next_mail_id"] == LETTER:
                opened = await action("special_open", target=mailbox["target"], entry_id=mailbox["id"])
                assert opened["reason"] == "letter_opened" and opened["after"] == {"mail_id": LETTER, "registered": True}
                letter = (await observe())["special"]["menu"]
                assert letter["kind"] == "LetterViewerMenu"
                assert (await action("special_close", menu_id=letter["id"]))["reason"] == "menu_closed"
                start = await observe()
                progress = start["social"]["progression"]
                assert progress["willy_intro_mail_received"] and start["special"]["next_mail_id"] is None

            before = start["inventory"]
            has_rod = any(row["item_id"] == ROD for row in before["items"])
            occupied = {row["slot"] for row in before["items"]}
            if (has_rod or progress["willy_intro_seen"] or not progress["willy_intro_mail_received"]
                    or len(occupied) >= before["capacity"]
                    or not 600 <= start["game_time"] <= 1710 or start["menu_state"] is not None):
                assert operations == (["observe", "special_open", "observe", "special_close", "observe"]
                                      if scenario == "full_before_entry" else ["observe"])
                assert has_rod is (scenario == "already_has_rod")
                assert start["social"]["event_state"]["active"] is (scenario == "overflow_menu")
                if scenario == "overflow_menu":
                    assert start["menu_state"]["kind"] == "container" and start["menu_state"]["container"] is None
                return

            assert progress["willy_intro_mail_received"]
            assert (await action("travel_to", target=beach))["reason"] == "player_busy"
            for reason in ("event_page_changed", "event_finished"):
                event = (await observe())["social"]["event_state"]
                assert event["event_id"] == EVENT
                option = next(row for row in event["options"] if row["available"])
                assert (await action("event_choose", page_id=event["page_id"], choice_id=option["id"]))["reason"] == reason
            final = await observe()
            assert final["social"]["event_state"]["controllable"]
            assert final["social"]["progression"]["willy_intro_seen"]
            assert [(row["slot"], row["quantity"]) for row in final["inventory"]["items"] if row["item_id"] == ROD] == [(1, 1)]
            assert operations.count("travel_to") == 1
