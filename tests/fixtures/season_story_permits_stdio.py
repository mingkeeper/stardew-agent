"""Persist a synthetic rainy Spring 5 and the next morning across MCP processes."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool

FARM = {"map_id": "Farm", "x": 2, "y": 3}
HOUSE = {"map_id": "FarmHouse", "x": 4, "y": 5}
BED = {**HOUSE, "x": 6}
BUS = {"map_id": "BusStop", "x": 44, "y": 23}
TOWN = {"map_id": "Town", "x": 0, "y": 54}
DAY5 = "Spring 5, Year 1"
DAY6 = "Spring 6, Year 1"
DAY7 = "Spring 7, Year 1"
CENTER = {"map_id": "CommunityCenter", "x": 32, "y": 23}
NOTE = {"map_id": "CommunityCenter", "x": 14, "y": 23}
FOREST = {"map_id": "Forest", "x": 80, "y": 16}
TOWER = {"map_id": "WizardHouse", "x": 8, "y": 24}
MAIL = "wizardJunimoNote"
ROUTES = {"Farm": [HOUSE, BUS], "FarmHouse": [FARM], "BusStop": [TOWN], "Town": []}


async def serve(path: Path, case: str) -> None:
    if path.exists():
        world = json.loads(path.read_text())
    else:
        world = {"writes": [], "morning_reads": 0, "state": {
            "save_key": "permits-save", "session_id": "fixture-session", "control_epoch": 0, "seq": 0,
            "game_date": DAY5, "game_time": 1100, "map_id": "Farm", "menu": None, "menu_state": None,
            "player": {**FARM, "farmer_id": "permits-farmer", "watering_can_water": 30},
            "storage": {"is_host": True}, "inventory": {"items": [], "capacity": 12},
            "wallet": 500, "tiles": [], "social": {
                "event_state": {"active": False, "controllable": True},
                "progression": {"community_center_town_raining": True, "community_center_available": False,
                                "community_center_intro_seen": False, "route": "undecided"},
            },
        }}
    state = world["state"]
    wizard = case.startswith("wizard_")
    routes = ROUTES if not wizard else {
        **ROUTES, "Farm": [HOUSE, BUS, FOREST], "BusStop": [TOWN, FARM], "Town": [CENTER, BUS],
        "CommunityCenter": [TOWN], "Forest": [TOWER], "WizardHouse": [FOREST],
    }
    if wizard:
        state.setdefault("special", {})
        flags = state["social"]["progression"]
        flags.setdefault("community_center_scroll_seen", False)
        flags.setdefault("community_center_wizard_letter", "none")
        flags.setdefault("community_center_wizard_intro_seen", False)
        flags.setdefault("community_center_scroll_deciphered", False)
        if case == "wizard_only" and not path.exists():
            state.update(game_date=DAY6, game_time=1100)
            flags.update(community_center_available=True, community_center_intro_seen=True,
                         community_center_scroll_seen=True, community_center_wizard_letter="scheduled")
    event = state["social"]["event_state"]
    flags = state["social"]["progression"]

    def save():
        path.write_text(json.dumps(world))

    server = Server("stardew-mcp")

    @server.list_tools()
    async def list_tools():
        return [Tool(name=name, inputSchema={"type": "object"}) for name in (
            "observe", "travel_to", "farm_details", "farm_sleep", "farm_settle", "event_choose",
            "interact", "menu_close", "special_open", "letter_page", "special_close",
        )]

    @server.call_tool()
    async def call(tool, args):
        location = state["map_id"]
        morning = state["game_date"] == DAY6
        if tool == "observe":
            state["seq"] += 1
            if world.get("drop_mail_observation"):
                world["drop_mail_observation"] = False
                save()
                os._exit(0)
            if morning and state["game_time"] < 800 and state["menu"] is None and location == "FarmHouse":
                world["morning_reads"] += 1
                if case != "frozen":
                    state["game_time"] = (800 if world["morning_reads"] >= 3
                                          else 700 if world["morning_reads"] == 2 else 600)
            source = {**state["player"], "x": 0}
            state["exits"] = [{"target": source, "destination": destination, "available": True,
                               "kind": "warp" if destination == TOWN else "door"} for destination in routes[location]]
            if wizard and location == "CommunityCenter":
                state["interactions"] = [{"id": "bundle_note:14:23", "kind": "bundle_note",
                                          "target": NOTE, "available": True}]
            if wizard and location == "Farm":
                state["special"]["entries"] = [{"id": "mail:68:16", "kind": "mail",
                                                "available": True, "target": {**FARM, "x": 68}}]
            save()
            return {"ok": True, "backend": "fake", "observation": state}
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            shipping = state["menu"] == "ShippingMenu"
            return {"ok": True, "section": "shipping", "map_id": location, "day": int(state["game_date"].split()[1].rstrip(",")) - 1,
                    "menu_id": "ship" if shipping else None,
                    "data": {"bed": BED, "pending_settlement": shipping, "settlement_ready": shipping}}

        world["writes"].append([tool, state["game_date"], state["game_time"]])
        if tool == "travel_to":
            target = args["target"]
            assert target in routes[location]
            opening = target == TOWN and location == "BusStop" and not flags["community_center_intro_seen"]
            state.update(map_id=target["map_id"])
            state["player"].update(target)
            if opening:
                assert morning and state["game_time"] >= 800
                event.update(active=True, controllable=False, event_id="611439", page_id="opening",
                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "opening", "kind": "dialogue"})
            elif target == TOWER:
                assert state["game_date"] == DAY7 and flags["community_center_wizard_letter"] == "read"
                event.update(active=True, controllable=False, event_id="112", page_id="wizard",
                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "wizard", "kind": "dialogue"})
        elif tool == "farm_sleep":
            assert location == "FarmHouse" and args["target"] == BED
            assert args["day"] == (5 if morning else 4)
            state.update(game_date=DAY7 if morning else DAY6, game_time=600,
                         menu="ShippingMenu", menu_state={"id": "ship"})
            flags["community_center_town_raining"] = False
            if morning:
                assert wizard and flags["community_center_wizard_letter"] == "scheduled"
                flags["community_center_wizard_letter"] = "mailbox"
                state["special"]["next_mail_id"] = "earlierMail" if case == "wizard_nonfirst" else MAIL
            if case == "restart" or case == "wizard_restart" and morning:
                save()
                os._exit(0)  # The next morning landed before the sleep reply.
        elif tool == "farm_settle":
            assert location == "FarmHouse" and args["menu_id"] == "ship" and args["day"] == (5 if morning else 6)
            state.update(menu=None, menu_state=None)
        elif tool == "interact":
            assert args["target"] == NOTE and args["object_id"] == "bundle_note:14:23"
            flags.update(community_center_scroll_seen=True, community_center_wizard_letter="scheduled",
                         bundle_page={"page_id": "scroll", "bundle_id": None, "can_donate": False})
            state.update(menu="JunimoNoteMenu", menu_state={
                "id": "scroll", "kind": "JunimoNoteMenu", "object_id": "bundle_note:14:23", "closable": True,
            })
            event["controllable"] = False
        elif tool == "menu_close":
            assert args["menu_id"] == "scroll"
            state.update(menu=None, menu_state=None)
            event["controllable"] = True
        elif tool == "special_open":
            assert args["entry_id"] == "mail:68:16" and state["special"]["next_mail_id"] == MAIL
            flags["community_center_wizard_letter"] = "read"
            menu = {"id": "invite:0", "kind": "LetterViewerMenu", "closable": True}
            state.update(menu="LetterViewerMenu", menu_state=menu)
            state["special"].update(next_mail_id=None, menu={**menu, "letter": {
                "mail_id": MAIL, "page": 0, "total_pages": 2, "registered": True, "ready": True, "attachments": False,
            }})
            event["controllable"] = False
            if case == "wizard_restart":
                world["drop_mail_observation"] = True
        elif tool == "letter_page":
            assert args["menu_id"] == "invite:0" and args["direction"] == "next"
            state["menu_state"]["id"] = state["special"]["menu"]["id"] = "invite:1"
            state["special"]["menu"]["letter"]["page"] = 1
        elif tool == "special_close":
            assert args["menu_id"] == "invite:1" and state["special"]["menu"]["letter"]["page"] == 1
            state["special"]["menu"] = None
            state.update(menu=None, menu_state=None)
            event["controllable"] = True
        else:
            assert tool == "event_choose"
            if args["page_id"] == "opening":
                flags.update(community_center_available=True, community_center_intro_seen=True)
            else:
                assert args["page_id"] == "wizard" and event["event_id"] == "112"
                flags.update(community_center_wizard_intro_seen=True, community_center_scroll_deciphered=True)
            event.update(active=False, controllable=True, event_id=None, page_id=None, options=[])
            state.update(menu=None, menu_state=None)
        save()
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1]), sys.argv[2]))
