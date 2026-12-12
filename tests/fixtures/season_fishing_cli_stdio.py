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

from test_season_m2_fishing import EXITS, ROUTES, FarmFishingWorld, date  # noqa: E402
from test_season_fishing import FISH  # noqa: E402
from test_season_first_mine import ENTRANCE, FLOOR1, LOBBY  # noqa: E402
from test_season_spring_planting import OLD_CROP, row_at  # noqa: E402

EXIT = {"id": "exit:0", "kind": "exit", "destination_level": 0, "target": FLOOR1}


async def serve(path: Path, day: int, case: str) -> None:
    itinerary = case.startswith("itinerary")
    income = case.startswith("income_")
    story = case == "story" or itinerary
    if story:
        EXITS["Town"] = {"map_id": "Town", "x": 0, "y": 54}
    world = FarmFishingWorld(outing_day=day, jobs=False, case="full")
    world.day = day
    world.state["game_date"] = date(day)
    world.state["game_time"] = 1850 if case.startswith("late") else 940
    world.original.update(watered=case != "farm", crop={**world.original["crop"], "fully_grown": day == 5})
    if case == "shipping":
        world.bin_items["(O)388", 0] = 1
    if income:
        world.catches = [(FISH, 1, 0)] * 3
        world.state["inventory"]["items"] = [item for item in world.state["inventory"]["items"] if item["item_id"] != FISH]
        if case == "income_mixed":
            world.bin_items[FISH, 1] = 1
        if case == "income_mixed_attributed":
            world.bin_items[FISH, 0] = 1
    if itinerary:
        EXITS.update(Mine=LOBBY, UndergroundMine1=FLOOR1)
        ROUTES.update(Mountain=(*ROUTES["Mountain"], "Mine"), Mine=("Mountain",), UndergroundMine1=())
        world.catches = [(FISH, 1, 0), (FISH, 1, 1), (FISH, 1, 2)]
        world.state["inventory"]["items"] = [item for item in world.state["inventory"]["items"] if item["item_id"] != FISH]
        world.original["watered"] = False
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
            "event_choose", "mine_transition",
        )]

    @server.call_tool()
    async def call(tool, args):
        if tool == "observe":
            pending = next((key for key, value in breaks.items() if value == "pending"), None)
            if pending:
                breaks[pending] = "lost"
                save()
                os._exit(0)  # The action receipt was returned before the observation was lost.
            if story or case == "late_story":
                world.state["storage"] = {"is_host": True}
                world.state["social"]["progression"].update(
                    community_center_intro_seen=breaks.get("intro") == "completed",
                    community_center_available=breaks.get("intro") in {"active", "completed"},
                    community_center_town_raining=False,
                )
            if story and world.state["map_id"] == "BusStop":
                for exit in world.state["exits"]:
                    if exit["destination"] == EXITS["Town"]:
                        exit["kind"] = "warp"
            if itinerary:
                world.state["social"]["progression"].update(mine_entrance_open=world.day == 5,
                                                             mine_intro_seen=breaks.get("marlon") == "completed")
                for exit in world.state["exits"]:
                    if exit["destination"] == LOBBY:
                        exit["kind"] = "warp"
        if itinerary and tool in {"fish_once", "farm_ship"}:
            world.outing_day = world.day
        if income and tool == "farm_sleep" and world.bin_items:
            breaks["income_items"] = [{"item_id": item, "quality": quality, "quantity": count, "amount": count * 110}
                                      for (item, quality), count in world.bin_items.items()]
        if story and tool == "event_choose":
            world.writes.append((world.day, tool, args))
            if itinerary and args["page_id"] == "marlon":
                assert breaks["marlon"] == "active"
                breaks["marlon"] = "completed"
                world.state["inventory"]["items"].append({"item_id": "(W)0", "slot": 23, "quality": 0, "quantity": 1})
            else:
                assert args["page_id"] == "community-center" and breaks.get("intro") == "active"
                breaks["intro"] = "completed"
            world.state.update(menu=None, menu_state=None)
            world.state["social"]["event_state"].update(active=False, controllable=True, event_id=None)
            reply = {"status": "succeeded", "reason": "event_finished", "operation_id": args["operation_id"]}
        elif itinerary and tool == "mine_transition":
            first = args["destination_level"] == 1
            assert args["target_id"] == (ENTRANCE if first else EXIT)["id"]
            assert args["visit_id"] == world.state["mining"]["visit_id"]
            world.writes.append((world.day, tool, args))
            world.location("UndergroundMine1" if first else "Mine")
            visit = "first:2" if first else "lobby:3"
            world.state["mining"] = {"floor": args["destination_level"], "visit_id": visit,
                                     "transitions": [EXIT if first else ENTRANCE]}
            reply = {"status": "succeeded", "reason": "mine_arrived", "target": args["target"],
                     "after": {"floor": args["destination_level"], "visit_id": visit},
                     **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")}}
        else:
            reply = await world.call(tool, args)
        if income and tool == "farm_details" and world.state.get("menu") == "ShippingMenu" and case != "income_no_items":
            reply["data"]["settlement_items"] = breaks["income_items"]
        if (case == "itinerary_unsettled" and tool == "farm_details" and world.day == 5
                and world.state.get("menu") == "ShippingMenu"):
            reply["data"]["shipping_income"] = None
        if story and world.day == 5 and tool == "travel_to" and args["target"] == EXITS["Town"]:
            breaks["intro"] = "active"
            world.state.update(menu="DialogueBox", menu_state={"id": "community-center"})
            world.state["social"]["event_state"].update(active=True, controllable=False, event_id="611439",
                                                          page_id="community-center", options=[{"id": "continue", "available": True}])
        if itinerary and tool == "travel_to" and args["target"] == LOBBY:
            world.state["mining"] = {"floor": 0, "visit_id": "lobby:1", "transitions": [ENTRANCE]}
            breaks["marlon"] = "active"
            world.state.update(menu="DialogueBox", menu_state={"id": "marlon"})
            world.state["social"]["event_state"].update(active=True, controllable=False, event_id="100162",
                                                          page_id="marlon", options=[{"id": "continue", "available": True}])
        if tool == "fish_once" and case == "bad_catch":
            reply["after"]["items"][0]["quantity"] += 1
        if tool == "fish_once" and (case == "double" or itinerary and world.day == 2):
            item = reply["after"]["items"][0]
            stack = next(row for row in world.state["inventory"]["items"] if row["item_id"] == item["item_id"]
                         and row.get("quality") == item["quality"])
            stack["quantity"] += 1
            item["quantity"] = 2
        if tool == "fish_once" and world.day == 3:
            if case == "itinerary_partial":
                world.state["game_time"] = 1800
            if case == "itinerary_missing_receipt":
                save()
                os._exit(0)
        if itinerary and tool == "farm_harvest":
            world.state["game_time"] = 840
        if case == "shipping" and tool in {"fish_once", "farm_ship"} and tool not in breaks:
            breaks[tool] = "pending"
        if case == "income_recover" and tool in {"farm_ship", "farm_settle"} and tool not in breaks:
            breaks[tool] = "pending"
        if itinerary and tool == "farm_sleep" and world.day == 3 and "overnight" not in breaks:
            breaks["overnight"] = "pending"
        save()
        return reply

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]))
