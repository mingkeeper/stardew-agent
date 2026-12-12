"""Persist a synthetic rainy Spring 5 and the next morning across MCP processes."""

import asyncio
import json
import os
import sys
from collections import Counter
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
BACKWOODS = {"map_id": "Backwoods", "x": 26, "y": 18}
MOUNTAIN = {"map_id": "Mountain", "x": 51, "y": 10}
LOBBY = {"map_id": "Mine", "x": 18, "y": 13}
LEVEL1 = {"map_id": "UndergroundMine1", "x": 9, "y": 6}
MINE_IN = {"id": "entrance:1", "kind": "entrance", "destination_level": 1, "target": {**LOBBY, "y": 14}}
MINE_OUT = {"id": "exit:0", "kind": "exit", "destination_level": 0, "target": LEVEL1}
PARSNIP = {**FARM, "x": 3}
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
    mine = case.startswith("mine_")
    materials = case.startswith("mine_materials")
    sunny = case == "mine_materials_sunny"
    invitation = sunny or case == "mine_invitation"
    rainy_mine = case in {"mine_rain", "mine_rain_daily"}
    wizard = case.startswith("wizard_") or rainy_mine or invitation
    if materials:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from test_season_mine_materials import STONE, tile
        from test_season_mine_shortcut import BLOCKER, Corridor
        corridor = Corridor()
        if "corridor" in world:
            corridor.__dict__.update(world["corridor"])
            corridor.stock = Counter(corridor.stock)
        elif invitation:
            corridor.nodes.append({"id": STONE, "item_id": "(O)668", "target": tile(10), "remaining_durability": 2})
        corridor.pickaxe["stamina_per_hit_upper_bound"] = 0
        corridor.mode = "only_blocker_changed"
    routes = ROUTES if not wizard else {
        **ROUTES, "Farm": [HOUSE, BUS, FOREST], "BusStop": [TOWN, FARM], "Town": [CENTER, BUS],
        "CommunityCenter": [TOWN], "Forest": [TOWER], "WizardHouse": [FOREST],
    }
    if mine:
        routes = {**routes, "Farm": [*routes["Farm"], BACKWOODS], "Backwoods": [MOUNTAIN, FARM],
                  "Mountain": [LOBBY, BACKWOODS], "Mine": [MOUNTAIN], "UndergroundMine1": [], "UndergroundMine2": []}
        flags = state["social"]["progression"]
        flags.setdefault("mine_entrance_open", True)
        flags.setdefault("mine_intro_seen", False)
        if sunny:
            routes["Town"].append(MOUNTAIN)
            flags["community_center_town_raining"] = False
        if not path.exists() and rainy_mine:
            state["tiles"] = [{**PARSNIP, "in_bounds": True, "same_frame": True,
                               "crop": {"crop_id": "(O)472", "fully_grown": True, "dead": False}}]
    if wizard:
        state.setdefault("special", {})
        flags = state["social"]["progression"]
        flags.setdefault("community_center_scroll_seen", False)
        flags.setdefault("community_center_wizard_letter", "none")
        flags.setdefault("community_center_wizard_intro_seen", False)
        flags.setdefault("community_center_scroll_deciphered", False)
        if case in {"wizard_only", "mine_invitation"} and not path.exists():
            state.update(game_date=DAY6 if case == "wizard_only" else DAY5, game_time=1100)
            flags.update(community_center_available=True, community_center_intro_seen=True,
                         community_center_scroll_seen=True, community_center_wizard_letter="scheduled")
    event = state["social"]["event_state"]
    flags = state["social"]["progression"]

    def save():
        if materials:
            world["corridor"] = {name: getattr(corridor, name) for name in ("nodes", "drops", "stock", "energy")}
        path.write_text(json.dumps(world))

    server = Server("stardew-mcp")

    @server.list_tools()
    async def list_tools():
        return [Tool(name=name, inputSchema={"type": "object"}) for name in (
            "observe", "travel_to", "farm_details", "farm_sleep", "farm_settle", "event_choose",
            "interact", "menu_close", "special_open", "letter_page", "special_close", "mine_transition", "farm_harvest",
            "mine_node", "mine_pickup",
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
                               "kind": "warp" if destination in (TOWN, LOBBY) else "door"} for destination in routes[location]]
            if wizard and location == "CommunityCenter":
                state["interactions"] = [{"id": "bundle_note:14:23", "kind": "bundle_note",
                                          "target": NOTE, "available": True}]
            if wizard and location == "Farm":
                state["special"]["entries"] = [{"id": "mail:68:16", "kind": "mail",
                                                "available": True, "target": {**FARM, "x": 68}}]
            if materials:
                state["player"]["energy"] = corridor.energy
                state["inventory"]["items"] = [row for row in state["inventory"]["items"]
                                               if row["slot"] < 10 and row["slot"] != corridor.pickaxe["slot"]]
                state["inventory"]["items"].extend(
                    {"item_id": item, "quantity": quantity, "quality": 0, "slot": slot}
                    for slot, (item, quantity) in enumerate(corridor.stock.items(), start=10)
                )
                if location == LEVEL1["map_id"]:
                    frame = (await corridor.call("observe", {}))["observation"]
                    state["tiles"] = frame["tiles"]
                    state["player"].update({axis: frame["player"][axis] for axis in ("x", "y")})
                    state["pickups"] = frame["pickups"]
                    state["mining"].update({name: frame["mining"][name] for name in ("nodes", "pickaxe")})
                    state["inventory"]["items"].append({"item_id": corridor.pickaxe["item_id"], "slot": corridor.pickaxe["slot"],
                                                         "quantity": 1, "quality": 0})
            save()
            return {"ok": True, "backend": "fake", "observation": state}
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            shipping = state["menu"] == "ShippingMenu"
            return {"ok": True, "section": "shipping", "map_id": location, "day": int(state["game_date"].split()[1].rstrip(",")) - 1,
                    "menu_id": "ship" if shipping else None,
                    "data": {"bed": BED, "pending_settlement": shipping, "settlement_ready": shipping}}

        world["writes"].append([tool, state["game_date"], state["game_time"]])
        receipt = {"status": "succeeded", "operation_id": args["operation_id"]}
        if materials and tool in {"mine_node", "mine_pickup"}:
            native = await corridor.call(tool, args)
            if args["target_id"] == BLOCKER:
                world["drop_mail_observation"] = True
            if case == "mine_materials_missing_receipt" and tool == "mine_pickup":
                save()
                os._exit(0)
            save()
            return native
        if tool == "travel_to":
            target = args["target"]
            assert target in routes[location]
            opening = target == TOWN and location == "BusStop" and not flags["community_center_intro_seen"]
            state.update(map_id=target["map_id"])
            state["player"].update(target)
            if target == LOBBY:
                state["mining"] = {"floor": 0, "visit_id": "lobby-first", "transitions": [MINE_IN]}
                event.update(active=True, controllable=False, event_id="100162", page_id="marlon",
                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "marlon", "kind": "dialogue"})
            elif location == "Mine" and target == MOUNTAIN:
                state.pop("mining")
            if opening:
                assert (morning or sunny) and 800 <= state["game_time"] <= 1300
                event.update(active=True, controllable=False, event_id="611439", page_id="opening",
                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "opening", "kind": "dialogue"})
            elif target == TOWER:
                assert state["game_date"] == (DAY6 if invitation else DAY7)
                assert flags["community_center_wizard_letter"] == "read"
                event.update(active=True, controllable=False, event_id="112", page_id="wizard",
                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "wizard", "kind": "dialogue"})
        elif tool == "farm_harvest":
            tile, = state["tiles"]
            assert state["game_date"] == DAY5 and args["target"] == PARSNIP and tile["crop"]["fully_grown"]
            tile["crop"] = None
            state["inventory"]["items"].append({"item_id": "(O)24", "slot": 0, "quantity": 1, "quality": 0})
        elif tool == "mine_transition":
            assert args["visit_id"] == state["mining"]["visit_id"]
            first = args["destination_level"] == 1
            assert args["target_id"] == (MINE_IN if first else MINE_OUT)["id"]
            target = LEVEL1 if first else LOBBY
            wrong_floor = first and case == "mine_wrong_floor"
            if wrong_floor:
                target = {**LEVEL1, "map_id": "UndergroundMine2"}
            state.update(map_id=target["map_id"], mining={
                "floor": 2 if wrong_floor else 1 if first else 0,
                "visit_id": args["visit_id"] if first and case == "mine_stale_visit" else (
                    corridor.visit if first and materials else "floor1" if first else "lobby-return"
                ),
                "transitions": [MINE_OUT if first else MINE_IN],
            })
            state["player"].update(target)
            receipt.update(reason="mine_arrived", target=args["target"],
                           session_id=args["session_id"], control_epoch=args["control_epoch"],
                           after={"floor": args["destination_level"], "visit_id": state["mining"]["visit_id"]})
            if first and case == "mine_restart":
                world["drop_mail_observation"] = True
            if first and case == "mine_lost_receipt":
                save()
                os._exit(0)
        elif tool == "farm_sleep":
            assert location == "FarmHouse" and args["target"] == BED
            assert args["day"] == (5 if morning else 4)
            state.update(game_date=DAY7 if morning else DAY6, game_time=600,
                         menu="ShippingMenu", menu_state={"id": "ship"})
            flags["community_center_town_raining"] = False
            if morning or invitation:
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
            elif args["page_id"] == "marlon":
                assert event["event_id"] == "100162"
                flags["mine_intro_seen"] = True
                state["inventory"]["items"].append({"item_id": "(W)0", "quantity": 1, "quality": 0, "slot": 6})
            else:
                assert args["page_id"] == "wizard" and event["event_id"] == "112"
                flags.update(community_center_wizard_intro_seen=True, community_center_scroll_deciphered=True)
            event.update(active=False, controllable=True, event_id=None, page_id=None, options=[])
            state.update(menu=None, menu_state=None)
        save()
        return receipt

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1]), sys.argv[2]))
