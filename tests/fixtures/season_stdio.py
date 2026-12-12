"""Synthetic opening farm that survives loss of the MCP stdio process."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool

DAY_ONE = "Spring 1, Year 1"
DAY_TWO = "Spring 2, Year 1"
GIFT = {"map_id": "FarmHouse", "x": 7, "y": 4}
FARM = {"map_id": "Farm", "x": 1, "y": 2}
BUS = {"map_id": "BusStop", "x": 1, "y": 2}
TOWN = {"map_id": "Town", "x": 1, "y": 2}
SHOP = {"map_id": "SeedShop", "x": 1, "y": 2}
BEACH = {"map_id": "Beach", "x": 1, "y": 2}
COUNTER = {**SHOP, "x": 4}
GIFT_ID = "starter_gift:7:4"
WOOD = "(O)388"
CHEST = "(BC)130"
SEED = "(O)472"
POTATO = "(O)475"
PRICE = 60


async def serve(path: Path, starting_potatoes: int = 0, interrupt_plant: bool = False, scenario_name: str = "") -> None:
    world = json.loads(path.read_text()) if path.exists() else {
        "seq": 0, "claims": [], "date": DAY_ONE, "position": GIFT, "pack": {POTATO: starting_potatoes} if starting_potatoes else {}, "menu": None,
        "fields": [{**FARM, "x": x, "in_bounds": True, "same_frame": True, "walkable": True,
                    "tillable": True, "has_hoe_dirt": False, "crop": None, "watered": None}
                   for x in range(2, 19)],
        "writes": [], "chest": None, "box": {}, "wallet": 500, "purchases": [], "receipt_queries": [], "willy_page": 0,
    }
    if world["seq"] == 0:
        world["fields"][-1].update(walkable=False, tillable=False, obstacle="tree")
        world["fields"].insert(0, {**FARM, "in_bounds": True, "same_frame": True, "walkable": True,
                                   "tillable": False, "has_hoe_dirt": False, "crop": None, "watered": None})

    if scenario_name.startswith("spring13"):
        from spring13_scenario import Spring13
        scenario = Spring13(world, path, problem=scenario_name.removeprefix("spring13"))
    elif scenario_name in {"spring5", "spring_daily"} or scenario_name.startswith(("minimum_", "optional_")):
        from spring5_scenario import Spring5
        optional = scenario_name.removeprefix("optional_") if scenario_name.startswith("optional_") else None
        scenario = Spring5(world, path, daily=scenario_name == "spring_daily" or optional is not None, optional=optional)
        if world["seq"] == 0 and scenario_name == "minimum_funds":
            world["wallet"] = 120
    else:
        scenario = None

    def items(stock):
        return [{"item_id": item, "name": item, "quantity": count, "slot": slot, "quality": 0, "max_stack": 999}
                for slot, (item, count) in enumerate(stock.items()) if count]

    def observe():
        position, menu, date = (world[key] for key in ("position", "menu", "date"))
        location = position["map_id"]
        farm = location == "Farm"
        interactions = []
        if farm and world["chest"]:
            interactions.append({"id": "chest", "kind": "chest", "target": world["chest"], "available": True})
        if location == "FarmHouse" and not world["claims"]:
            interactions.append({"id": GIFT_ID, "kind": "starter_gift", "target": GIFT, "available": True})
        if location == "SeedShop":
            interactions.append({"id": "counter", "kind": "counter", "target": COUNTER, "available": True})
        exits = {"FarmHouse": [FARM], "Farm": [GIFT, BUS], "BusStop": [TOWN, FARM], "Town": [SHOP, BEACH, BUS],
                 "SeedShop": [TOWN], "Beach": [TOWN]}
        if scenario:
            exits.update(scenario.exits)
        active = world["willy_page"] == 1
        menu_states = {
            "DialogueBox": {"id": "willy" if active else "intro", "kind": "dialogue",
                            "options": [{"id": "continue", "available": True}]},
            "ItemGrabMenu": {"id": "chest", "kind": "container", "closable": True,
                             "container": {"target": world["chest"], "items": items(world["box"])}},
            "ShippingMenu": {"id": "shipping"},
            "ShopMenu": {"id": "shop", "kind": "shop", "closable": True, "object_id": "counter",
                         "shop": {"currency": 0, "balance": world["wallet"], "entries": [
                             {"id": "potato", "item_id": POTATO, "quality": 0, "price": PRICE,
                              "available": True, "supported": True, "stock": 20 - world["pack"].get(POTATO, 0)},
                         ]}},
        }
        return {
            "save_key": world.get("save_key", "fixture-save"), "session_id": world.get("session_id", "fixture-session"),
            "control_epoch": 0, "seq": world["seq"],
            "game_date": date, "game_time": 600, "map_id": position["map_id"], "menu": menu,
            "menu_state": menu_states.get(menu), "wallet": world["wallet"],
            "player": {**position, "farmer_id": world.get("farmer_id", "fixture-farmer"), "watering_can_water": world.get("water", 40)},
            "tiles": world["fields"] if farm else [{**GIFT, "same_frame": True}],
            "inventory": {"items": items(world["pack"]), "capacity": 12}, "interactions": interactions,
            "exits": [{"available": True, "target": {**position, "x": 0} if farm else position, "destination": target}
                      for target in exits[location]],
            "social": {"event_state": {"active": active, "controllable": not active,
                                        "event_id": "739330" if active else None, "page_id": "willy" if active else None,
                                        "options": [{"id": "continue", "available": True}] if active else []},
                       "progression": {"willy_intro_seen": world["willy_page"] == 2, "willy_intro_mail_received": True}},
        }

    server = Server("stardew-mcp")

    @server.list_tools()
    async def list_tools():
        names = ("observe", "interact", "menu_choose", "menu_close", "travel_to", "farm_till", "farm_plant",
                 "farm_water", "farm_clear", "farm_craft", "chest_place", "chest_transfer", "farm_details",
                 "farm_sleep", "farm_settle", "farm_harvest", "shop_buy", "shop_buy_receipt", "event_choose")
        if scenario:
            names += ("mine_transition", "fish_once", "special_open", "special_close", "special_choose", "move_to")
        if scenario_name.startswith("optional_"):
            names += ("mine_node",)
        return [Tool(name=name, inputSchema={"type": "object"}) for name in names]

    @server.call_tool()
    async def call_tool(name, arguments):
        if name == "observe":
            world["seq"] += 1
            path.write_text(json.dumps(world))
            snapshot = observe()
            observed = scenario.observe(snapshot, arguments.get("targets", ())) if scenario else snapshot
            if scenario_name == "minimum_quote" and observed["menu"] == "ShopMenu":
                entries = observed["menu_state"]["shop"]["entries"]
                observed["menu_state"]["shop"]["entries"] = [row for row in entries if row["id"] != "cauliflower"]
            if scenario_name == "minimum_price" and observed["menu"] == "ShopMenu" and world["purchases"]:
                for offer in observed["menu_state"]["shop"]["entries"]:
                    if offer["id"] == "cauliflower":
                        offer["price"] += 1
            return {"ok": True, "backend": "fake", "observation": observed}
        if scenario and (result := await scenario.call(name, arguments)) is not None:
            return result
        if name == "farm_details":
            return {"ok": True, "day": int(world["date"].split()[1].rstrip(",")) - 1, "menu_id": "shipping",
                    "data": {"bed": GIFT, "settlement_ready": True}}
        if name == "shop_buy_receipt":
            assert arguments == world["purchases"][-1]
            world["receipt_queries"].append(arguments["operation_id"])
            path.write_text(json.dumps(world))
            if scenario_name == "minimum_receipt":
                return {**world["last_receipt"], "status": "unknown"}
            return world["last_receipt"]
        target, pack = arguments.get("target"), world["pack"]
        result = {"status": "succeeded", "operation_id": arguments["operation_id"], "session_id": "fixture-session"}
        world["writes"].append([name, world["date"]])
        if name == "interact" and arguments["object_id"] == GIFT_ID:
            world["claims"].append(arguments["operation_id"])
            pack[SEED] = 15
            world["menu"] = "DialogueBox"
            path.write_text(json.dumps(world))
            os._exit(0)  # Commit the game effect, then drop the response and transport.
        if name in {"menu_choose", "menu_close", "farm_settle"}:
            world["menu"] = None
        elif name == "travel_to":
            world["position"] = target
            if target == BEACH and world["willy_page"] == 0:
                world.update(willy_page=1, menu="DialogueBox")
        elif name == "event_choose":
            assert world["willy_page"] == 1 and arguments["page_id"] == "willy" and arguments["choice_id"] == "continue"
            pack["(T)BambooPole"] = 1
            world.update(willy_page=2, menu=None)
        elif name in {"farm_till", "farm_plant", "farm_water", "farm_clear"}:
            tile = next(tile for tile in world["fields"] if tile["x"] == target["x"] and tile["y"] == target["y"])
            if name == "farm_till":
                tile.update(has_hoe_dirt=True, watered=False)
            elif name == "farm_plant":
                seed = arguments["seed_id"]
                assert pack[seed] > 0 and tile["crop"] is None
                pack[seed] -= 1
                tile["crop"] = {"crop_id": seed, "dead": False}
                if seed == POTATO and interrupt_plant and not world.get("plant_interrupted"):
                    world["plant_interrupted"] = True
                    path.write_text(json.dumps(world))
                    os._exit(0)  # The seed was planted before the response was lost.
            elif name == "farm_water":
                assert tile["watered"] is False
                tile["watered"] = True
                world["water"] = world.get("water", 40) - 1
            else:
                assert tile["obstacle"] == "tree"
                tile.update(obstacle=None, walkable=True)
                pack[WOOD] = 52
        elif name == "farm_craft":
            assert arguments["recipe"] == "Chest" and pack[WOOD] >= 50
            pack[WOOD] -= 50
            pack[CHEST] = 1
            result["after"] = {"recipe": "Chest", "cooking": False, "item_id": CHEST,
                               "gained": 1, "consumed": {"388": 50}}
        elif name == "chest_place":
            assert pack[CHEST] == 1
            pack[CHEST] = 0
            world["chest"] = target
        elif name == "interact" and arguments["object_id"] == "counter":
            assert target == COUNTER and world["date"] == DAY_TWO
            world["menu"] = "ShopMenu"
        elif name == "interact":
            assert target == world["chest"]
            world["menu"] = "ItemGrabMenu"
        elif name == "chest_transfer":
            item, count = arguments["item_id"], arguments["quantity"]
            source, destination = (pack, world["box"]) if arguments["direction"] == "deposit" else (world["box"], pack)
            assert source[item] >= count
            source[item] -= count
            destination[item] = destination.get(item, 0) + count
        elif name == "farm_sleep":
            day = int(world["date"].split()[1].rstrip(","))
            assert day < 5 and all(tile["watered"] for tile in world["fields"]
                                   if tile["crop"] and (tile["crop"]["crop_id"] == SEED
                                                        or day <= 2 and scenario_name != "minimum_original"))
            world.update(date=f"Spring {day + 1}, Year 1", menu="ShippingMenu", water=40)
            for tile in world["fields"]:
                if tile["crop"]:
                    tile["watered"] = False
                    tile["crop"]["fully_grown"] = day == 4 and tile["crop"]["crop_id"] == SEED
            if day == 2:
                path.write_text(json.dumps(world))
                os._exit(0)  # The Spring 3 transition lands before its reply.
        elif name == "farm_harvest":
            tile = next(tile for tile in world["fields"] if tile["x"] == target["x"] and tile["y"] == target["y"])
            assert world["date"] == "Spring 5, Year 1" and tile["crop"]["fully_grown"]
            tile["crop"] = None
            pack["(O)24"] = pack.get("(O)24", 0) + 1
        elif name == "shop_buy":
            assert world["menu"] == "ShopMenu" and arguments["offer_id"] == "potato"
            assert arguments["expected_unit_price"] == PRICE and world["date"] == DAY_TWO
            count = arguments["quantity"]
            result["before"] = {"wallet": world["wallet"], "inventory": pack.get(POTATO, 0)}
            world["wallet"] -= count * PRICE
            pack[POTATO] = pack.get(POTATO, 0) + count
            result["after"] = {"wallet": world["wallet"], "inventory": pack[POTATO], "quantity": count,
                               "unit_price": PRICE, "total": count * PRICE}
            world["purchases"].append(arguments)
            world["last_receipt"] = {**result, "control_epoch": arguments["control_epoch"]}
            path.write_text(json.dumps(world))
            os._exit(0)  # The debit is durable before the connection drops.
        else:
            raise AssertionError(f"Unexpected tool {name}")
        path.write_text(json.dumps(world))
        return result

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    opening, interrupt = map(int, sys.argv[2:4]) if len(sys.argv) > 2 else (0, 0)
    asyncio.run(serve(Path(sys.argv[1]), opening, bool(interrupt), next(iter(sys.argv[4:]), "")))
