"""Persistent synthetic MCP process for exercising the installed fishing policy."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_season_m2_fishing import EXITS, FarmFishingWorld, date  # noqa: E402
from test_season_spring_planting import OLD_CROP, row_at  # noqa: E402


async def serve(path: Path, day: int, case: str) -> None:
    if case == "story":
        EXITS["Town"] = {"map_id": "Town", "x": 0, "y": 54}
    world = FarmFishingWorld(outing_day=day, jobs=False, case="full")
    world.day = day
    world.state["game_date"] = date(day)
    world.state["game_time"] = 1850 if case.startswith("late") else 940
    world.original.update(watered=case != "farm", crop={**world.original["crop"], "fully_grown": day == 5})
    if case == "shipping":
        world.bin_items["(O)388", 0] = 1
    breaks = {}
    if path.exists():
        saved = json.loads(path.read_text())
        world.state, world.day, world.farm["tiles"] = saved["state"], saved["day"], saved["fields"]
        world.writes, world.catches, world.shipping_income = saved["writes"], saved["catches"], saved["shipping_income"]
        world.bin_items = {(item, quality): count for item, quality, count in saved["bin"]}
        world.original = row_at(world.farm, OLD_CROP)
        if world.state["map_id"] == "Farm":
            world.state["tiles"] = world.farm["tiles"]
        breaks = saved["breaks"]

    def save():
        path.write_text(json.dumps({
            "state": world.state, "day": world.day, "writes": world.writes, "fields": world.farm["tiles"],
            "catches": world.catches, "shipping_income": world.shipping_income, "breaks": breaks,
            "bin": [[item, quality, count] for (item, quality), count in world.bin_items.items()],
        }))

    server = Server("stardew-mcp")

    @server.list_tools()
    async def list_tools():
        return [Tool(name=name, inputSchema={"type": "object"}) for name in (
            "observe", "travel_to", "move_to", "farm_water", "farm_harvest", "fish_once",
            "farm_details", "farm_ship", "farm_sleep", "farm_settle",
        )]

    @server.call_tool()
    async def call(tool, args):
        if tool == "observe":
            pending = next((key for key, value in breaks.items() if value == "pending"), None)
            if pending:
                breaks[pending] = "lost"
                save()
                os._exit(0)  # The action receipt was returned before the observation was lost.
            if case in {"story", "late_story"}:
                world.state["storage"] = {"is_host": True}
                world.state["social"]["progression"].update(
                    community_center_intro_seen=breaks.get("intro") == "completed",
                    community_center_available=breaks.get("intro") in {"active", "completed"},
                    community_center_town_raining=False,
                )
            if case == "story" and world.state["map_id"] == "BusStop":
                for exit in world.state["exits"]:
                    if exit["destination"] == EXITS["Town"]:
                        exit["kind"] = "warp"
        if case == "story" and tool == "event_choose":
            assert args["page_id"] == "community-center" and breaks.get("intro") == "active"
            world.writes.append((world.day, tool, args))
            breaks["intro"] = "completed"
            world.state.update(menu=None, menu_state=None)
            world.state["social"]["event_state"].update(active=False, controllable=True, event_id=None)
            reply = {"status": "succeeded", "reason": "event_finished", "operation_id": args["operation_id"]}
        else:
            reply = await world.call(tool, args)
        if case == "story" and tool == "travel_to" and args["target"] == EXITS["Town"]:
            breaks["intro"] = "active"
            world.state.update(menu="DialogueBox", menu_state={"id": "community-center"})
            world.state["social"]["event_state"].update(active=True, controllable=False, event_id="611439",
                                                          page_id="community-center", options=[{"id": "continue", "available": True}])
        if tool == "fish_once" and case == "bad_catch":
            reply["after"]["items"][0]["quantity"] += 1
        if tool == "fish_once" and case == "double":
            item = reply["after"]["items"][0]
            stack = next(row for row in world.state["inventory"]["items"] if row["item_id"] == item["item_id"]
                         and row.get("quality") == item["quality"])
            stack["quantity"] += 1
            item["quantity"] = 2
        if case == "shipping" and tool in {"fish_once", "farm_ship"} and tool not in breaks:
            breaks[tool] = "pending"
        save()
        return reply

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]))
