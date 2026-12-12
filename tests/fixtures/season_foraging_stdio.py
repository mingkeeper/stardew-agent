"""Persist a synthetic wizard and crafts room across actual MCP subprocesses."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_season_wizard_foraging_flow import CENTER, WizardToCraftsRoom, tile

SPRING_5 = "Spring 5, Year 1"
SPRING_6 = "Spring 6, Year 1"
BED = tile("FarmHouse")


class ScheduledCraftsRoom(WizardToCraftsRoom):
    async def call(self, tool, args):
        if tool == "farm_details":
            return {"ok": True, "section": "shipping", "day": 5 if self.day == SPRING_6 else 4,
                    "map_id": self.place, "menu_id": None,
                    "data": {"bed": BED, "pending_settlement": False}}
        if tool == "farm_sleep":
            assert self.day == SPRING_5 and self.place == "FarmHouse" and args["target"] == BED
            assert all(self.flags) and not self.menu
            self.writes.append((tool, dict(args)))
            self.day = SPRING_6
            return {"status": "succeeded", "operation_id": args["operation_id"]}
        reply = await super().call(tool, args)
        if tool == "observe":
            state = reply["observation"]
            state["social"]["progression"]["community_center_intro_seen"] = True
            if self.day == SPRING_6:
                state["game_time"] = 600
            if self.wizard and all(self.flags) and not self.menu:
                route = {CENTER: "Town", "Town": "BusStop", "BusStop": "Farm", "Farm": "FarmHouse"}
                if self.place in route:
                    state["exits"] = [{"available": True, "target": tile(self.place), "destination": tile(route[self.place])}]
        return reply


async def serve(path, scenario):
    world = ScheduledCraftsRoom()
    if path.exists():
        world.__dict__.update(json.loads(path.read_text()))
        world.bag = {int(slot): item for slot, item in world.bag.items()}
    else:
        world.day = SPRING_5
        if scenario == "missing":
            world.bag[0]["quantity"] = 1
        if scenario in {"observe", "receipt"}:
            world.disconnect = scenario
        if scenario == "close":
            world.disconnect_close = True
        if scenario == "no_unlock":
            world.wizard, world.deciphered = True, False
    server = Server("synthetic-foraging")

    @server.list_tools()
    async def list_tools():
        return [Tool(name=name, inputSchema={"type": "object"}) for name in
                ("observe", "travel_to", "event_choose", "interact", "bundle_donate", "menu_close", "farm_details", "farm_sleep")]

    @server.call_tool()
    async def call_tool(name, arguments):
        try:
            response = await world.call(name, arguments)
        except ConnectionError:
            path.write_text(json.dumps(world.__dict__))
            os._exit(0)
        path.write_text(json.dumps(world.__dict__))
        return response

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1]), sys.argv[2]))
