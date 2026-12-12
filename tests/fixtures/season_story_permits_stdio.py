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
    event = state["social"]["event_state"]
    flags = state["social"]["progression"]

    def save():
        path.write_text(json.dumps(world))

    server = Server("stardew-mcp")

    @server.list_tools()
    async def list_tools():
        return [Tool(name=name, inputSchema={"type": "object"}) for name in (
            "observe", "travel_to", "farm_details", "farm_sleep", "farm_settle", "event_choose",
        )]

    @server.call_tool()
    async def call(tool, args):
        location = state["map_id"]
        morning = state["game_date"] == DAY6
        if tool == "observe":
            state["seq"] += 1
            if morning and state["menu"] is None and location == "FarmHouse":
                world["morning_reads"] += 1
                if case != "frozen":
                    state["game_time"] = (800 if world["morning_reads"] >= 3
                                          else 700 if world["morning_reads"] == 2 else 600)
            source = {**state["player"], "x": 0}
            state["exits"] = [{"target": source, "destination": destination, "available": True,
                               "kind": "warp" if destination == TOWN else "door"} for destination in ROUTES[location]]
            save()
            return {"ok": True, "backend": "fake", "observation": state}
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            shipping = state["menu"] == "ShippingMenu"
            return {"ok": True, "section": "shipping", "map_id": location, "day": 5 if morning else 4,
                    "menu_id": "ship" if shipping else None,
                    "data": {"bed": BED, "pending_settlement": shipping, "settlement_ready": shipping}}

        world["writes"].append([tool, state["game_date"], state["game_time"]])
        if tool == "travel_to":
            target = args["target"]
            assert target in ROUTES[location]
            state.update(map_id=target["map_id"])
            state["player"].update(target)
            if target == TOWN:
                assert morning and state["game_time"] >= 800
                event.update(active=True, controllable=False, event_id="611439", page_id="opening",
                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "opening", "kind": "dialogue"})
        elif tool == "farm_sleep":
            assert location == "FarmHouse" and not morning and args["target"] == BED and args["day"] == 4
            state.update(game_date=DAY6, game_time=600, menu="ShippingMenu", menu_state={"id": "ship"})
            flags["community_center_town_raining"] = False
            if case == "restart":
                save()
                os._exit(0)  # The next morning landed before the sleep reply.
        elif tool == "farm_settle":
            assert location == "FarmHouse" and morning and args["menu_id"] == "ship" and args["day"] == 5
            state.update(menu=None, menu_state=None)
        else:
            assert tool == "event_choose" and args["page_id"] == "opening"
            event.update(active=False, controllable=True, event_id=None, page_id=None, options=[])
            state.update(menu=None, menu_state=None)
            flags.update(community_center_available=True, community_center_intro_seen=True)
        save()
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1]), sys.argv[2]))
