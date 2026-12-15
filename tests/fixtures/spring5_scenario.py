"""Add a sunny Spring 5 and the lakeside and mine routes to the opening farm."""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_season_first_mine import ENTRANCE, FLOOR1, LOBBY
from test_season_fishing import FISH, STAND, WATER, full_power_observation

MOUNTAIN = STAND.to_dict()
FARM = {"map_id": "Farm", "x": 1, "y": 2}
HOUSE = {"map_id": "FarmHouse", "x": 7, "y": 4}
BUS = {"map_id": "BusStop", "x": 1, "y": 2}
TOWN = {"map_id": "Town", "x": 0, "y": 54}
SHOP = {"map_id": "SeedShop", "x": 1, "y": 2}
BEACH = {"map_id": "Beach", "x": 1, "y": 2}
BACKWOODS = {"map_id": "Backwoods", "x": 20, "y": 20}
EXIT = {"id": "exit:0", "kind": "exit", "destination_level": 0, "target": FLOOR1}
DAY5 = "Spring 5, Year 1"
OFFERS = {"potato": ("(O)475", 60), "cauliflower": ("(O)474", 80), "bean": ("(O)473", 60)}
COAL_NODE = {"id": "d" * 32, "item_id": "(O)668", "target": {**FLOOR1, "x": FLOOR1["x"] + 1},
             "remaining_durability": 1}


class Spring5:
    exits = {
        "FarmHouse": [FARM], "Farm": [HOUSE, BUS, BACKWOODS], "Backwoods": [MOUNTAIN, FARM],
        "Mountain": [LOBBY, BACKWOODS, TOWN], "Mine": [MOUNTAIN], "UndergroundMine1": [],
        "BusStop": [TOWN, FARM], "Town": [SHOP, BEACH, BUS, MOUNTAIN], "SeedShop": [TOWN], "Beach": [TOWN],
    }

    def __init__(self, world, path, *, daily=False, optional=None):
        self.world = world
        self.path = path
        self.daily = daily
        self.optional = optional
        self.last_day = 12
        self.maturity = {"(O)473": {6, 9, 12}, "(O)474": {12}, "(O)475": {8}}
        if "elapsed" not in world:
            world.update(elapsed=0, story_seen=False, mine_seen=False, event=None)
            if optional is not None:
                world["pack"]["(T)Pickaxe"] = 1
                world["pack"]["(O)382"] = 7
            world["fields"].extend({**FARM, "x": x, "y": y, "in_bounds": True, "same_frame": True,
                                    "walkable": True, "tillable": True, "has_hoe_dirt": False,
                                    "crop": None, "watered": None}
                                   for y in (1, 3, 4) for x in range(1, 19))

    def observe(self, state, targets=()):
        world = self.world
        if world.pop("disconnect_next_observe", False):
            self.path.write_text(json.dumps(world), encoding="utf-8")
            os._exit(0)
        location = state["map_id"]
        event = world["event"]
        town = state["social"]["progression"]
        town.update(community_center_town_raining=False, community_center_intro_seen=world["story_seen"],
                    community_center_available=world["story_seen"],
                    mine_entrance_open=state["game_date"] == DAY5 and self.optional != "closed", mine_intro_seen=world["mine_seen"])
        state["storage"] = {"is_host": True}
        if self.daily:
            state["pickups"] = world.get("wood_drops", [])
            state["wood_pickups"] = {"dropped_through": 0, "events": world.get("wood_events", [])}
        state["player"]["energy"] = 100
        if state["game_date"] == DAY5:
            minutes = 360 + world["elapsed"]
            state["game_time"] = minutes // 60 * 100 + minutes % 60
        else:
            state["game_time"] = 900
        for row in state["exits"]:
            if row["destination"] in (TOWN, LOBBY):
                row["kind"] = "warp"
        if location == "Mountain":
            snapshot = full_power_observation()
            state["tiles"] = snapshot["tiles"]
            for item in state["inventory"]["items"]:
                if item["item_id"] == "(T)BambooPole":
                    item["fishing_rod"] = snapshot["inventory"]["items"][0]["fishing_rod"]
        if state["game_date"] == "Spring 2, Year 1":
            town["willy_intro_mail_received"] = bool(world.get("willy_read"))
            state["special"] = {"next_mail_id": None if world.get("willy_read") else "spring_2_1",
                                "entries": [{"kind": "mail", "id": "willy-mail", "available": True, "target": FARM}]}
        if state["menu"] == "LetterViewerMenu":
            state["menu_state"] = {"id": "willy-letter", "kind": "LetterViewerMenu", "closable": True}
            state["special"]["menu"] = {**state["menu_state"], "letter": {
                "mail_id": "spring_2_1", "registered": True, "attachments": False, "ready": True,
            }}
            state["social"]["event_state"]["controllable"] = False
        if event:
            state["social"]["event_state"] = {"active": True, "controllable": False, "event_id": event,
                                               "page_id": event, "options": [{"id": "continue", "available": True}]}
            state["menu_state"] = {"id": event, "kind": "dialogue"}
        elif state["menu"] == "ShopMenu":
            state["menu_state"]["shop"]["entries"] = [
                {"id": offer, "item_id": item, "price": price, "available": True, "supported": True,
                 "quality": 0, "stock": 20} for offer, (item, price) in OFFERS.items()
            ]
        if location in {"Mine", "UndergroundMine1"}:
            in_lobby = location == "Mine"
            state["mining"] = {"floor": 0 if in_lobby else 1,
                               "visit_id": world["mine_visit"], "transitions": [ENTRANCE if in_lobby else EXIT]}
            if self.optional is not None and not in_lobby:
                pickaxe = next(row for row in state["inventory"]["items"] if row["item_id"] == "(T)Pickaxe")
                nodes = [COAL_NODE] if self.optional == "collected" and not world.get("coal_mined") else []
                state["mining"].update(nodes=nodes, pickaxe={"item_id": pickaxe["item_id"], "slot": pickaxe["slot"],
                                                           "hit_damage": 1, "stamina_per_hit_upper_bound": 2})
                state["pickups"] = []
        return state

    def effect(self, tool, args, **values):
        world = self.world
        world["writes"].append([tool, world["date"]])
        self.path.write_text(json.dumps(world), encoding="utf-8")
        return {"status": "succeeded", "operation_id": args["operation_id"], "session_id": args["session_id"],
                "control_epoch": args["control_epoch"], **values}

    async def call(self, tool, args):
        world = self.world
        pack = world["pack"]
        target = args.get("target")
        if world["date"] == DAY5:
            world["elapsed"] += {"travel_to": 60, "farm_harvest": 10, "farm_water": 10, "mine_transition": 20}.get(tool, 0)
        if tool == "farm_details":
            details = {"bed": HOUSE, "settlement_ready": True, "pending_settlement": world["menu"] == "ShippingMenu"}
            return {"ok": True, "section": "shipping", "map_id": world["position"]["map_id"],
                    "day": int(world["date"].split()[1].rstrip(",")) - 1,
                    "menu_id": "shipping" if details["pending_settlement"] else None, "data": details}
        day = int(world["date"].split()[1].rstrip(","))
        if self.daily and tool == "farm_clear":
            tile = next(tile for tile in world["fields"] if (tile["x"], tile["y"]) == (target["x"], target["y"]))
            assert tile["obstacle"] == "tree"
            tile.update(obstacle=None, walkable=True)
            world["wood_drops"] = [{"id": "daily-wood", "target": target, "item_id": "(O)388", "quantity": 52,
                                    "quality": 0, "source_target": target, "source_operation_id": args["operation_id"],
                                    "origin": "tree"}]
            return self.effect(tool, args, target=target)
        if self.daily and tool == "move_to":
            drop, = world["wood_drops"]
            assert target == drop["target"]
            world["position"] = target
            world["wood_drops"] = []
            world["wood_events"] = [{**{key: value for key, value in drop.items() if key not in {"id", "target"}},
                                    "event_id": 1, "drop_id": drop["id"], "farmer_id": "fixture-farmer"}]
            pack["(O)388"] = drop["quantity"]
            return self.effect(tool, args, reason="arrived", target=target, position=target)
        if self.daily and day >= 5 and tool == "farm_sleep":
            assert world["position"]["map_id"] == "FarmHouse" and target == HOUSE and args["day"] == day - 1
            assert world["menu"] is None and day < self.last_day
            world["writes"].append([tool, world["date"]])
            world.update(date=f"Spring {day + 1}, Year 1", menu="ShippingMenu", water=40)
            if self.optional is not None and day == 5:
                world["disconnect_next_observe"] = True
            for tile in world["fields"]:
                if tile["crop"]:
                    tile["watered"] = False
                    tile["crop"]["fully_grown"] = day + 1 in self.maturity[tile["crop"]["crop_id"]]
            self.path.write_text(json.dumps(world), encoding="utf-8")
            return {"status": "succeeded", "operation_id": args["operation_id"]}
        if self.daily and day >= 6 and tool == "farm_harvest":
            tile = next(tile for tile in world["fields"] if (tile["x"], tile["y"]) == (target["x"], target["y"]))
            assert tile["crop"]["fully_grown"] is True
            seed = tile["crop"]["crop_id"]
            item = {"(O)473": "(O)188", "(O)474": "(O)190", "(O)475": "(O)192"}[seed]
            pack[item] = pack.get(item, 0) + 1
            if seed == "(O)473":
                tile["crop"]["fully_grown"] = False
            else:
                tile["crop"] = None
            receipt = self.effect(tool, args)
            if day == 6:
                os._exit(0)
            return receipt
        if tool == "travel_to":
            previous = world["position"]["map_id"]
            if target == BUS and previous == "Farm" and world["date"] == DAY5 and not world["story_seen"]:
                world["disconnect_next_observe"] = True
            if target == TOWN and previous == "BusStop" and world["date"] == DAY5 and not world["story_seen"]:
                if 360 + world["elapsed"] <= 13 * 60:
                    world.update(event="611439", menu="DialogueBox")
            if target == LOBBY and not world["mine_seen"]:
                world.update(event="100162", menu="DialogueBox", mine_visit="lobby:1")
            if target == MOUNTAIN and world["date"] != DAY5:
                target = STAND.to_dict()
            world["position"] = target
            if target == BEACH and world["willy_page"] == 0:
                world.update(willy_page=1, menu="DialogueBox")
            return self.effect(tool, args)
        if tool == "event_choose" and world["event"]:
            event = world["event"]
            assert args["page_id"] == event
            if event == "611439":
                world["story_seen"] = True
            else:
                assert event == "100162"
                world["mine_seen"] = True
                pack["(W)0"] = 1
            world.update(event=None, menu=None)
            return self.effect(tool, args, reason="event_finished")
        if tool == "special_open":
            assert args["entry_id"] == "willy-mail" and not world.get("willy_read")
            world.update(willy_read=True, menu="LetterViewerMenu")
            return self.effect(tool, args, reason="letter_opened")
        if tool == "special_close":
            assert args["menu_id"] == "willy-letter"
            world["menu"] = None
            return self.effect(tool, args, reason="menu_closed")
        if tool == "shop_buy":
            item, price = OFFERS[args["offer_id"]]
            assert world["menu"] == "ShopMenu" and args["expected_unit_price"] == price
            count = args["quantity"]
            before = {"wallet": world["wallet"], "inventory": pack.get(item, 0)}
            world["wallet"] -= price * count
            pack[item] = pack.get(item, 0) + count
            after = {"wallet": world["wallet"], "inventory": pack[item], "quantity": count,
                     "unit_price": price, "total": price * count}
            world["purchases"].append(args)
            world["last_receipt"] = self.effect(tool, args, before=before, after=after)
            self.path.write_text(json.dumps(world), encoding="utf-8")
            if len(world["purchases"]) == 1:
                os._exit(0)
            return world["last_receipt"]
        if tool == "fish_once":
            assert world["position"] == STAND.to_dict() and target == WATER.to_dict() and pack.get("(T)BambooPole")
            pack[FISH] = pack.get(FISH, 0) + 1
            return self.effect(tool, args, reason="fish_caught", after={
                "catch_kind": "fish", "items": [{"item_id": FISH, "quality": 0, "quantity": 1}], "landed": target,
            })
        if tool == "mine_transition":
            first = args["destination_level"] == 1
            assert args["target_id"] == (ENTRANCE if first else EXIT)["id"]
            assert args["visit_id"] == world["mine_visit"]
            world.update(position=FLOOR1 if first else LOBBY, mine_visit="first:2" if first else "lobby:3")
            if first:
                world["disconnect_next_observe"] = True
            return self.effect(tool, args, reason="mine_arrived", target=target,
                               after={"floor": 1 if first else 0, "visit_id": world["mine_visit"]})
        if tool == "mine_node" and self.optional == "collected":
            assert args["target_id"] == COAL_NODE["id"] and target == COAL_NODE["target"] and args["max_hits"] == 1
            world["coal_mined"] = True
            world["disconnect_next_observe"] = True
            pack["(O)382"] += 1
            proof = {"visit_id": world["mine_visit"], "floor": 1, "target_id": COAL_NODE["id"]}
            material = {"item_id": "(O)382", "quality": 0, "quantity": 1}
            return self.effect(tool, args, reason="node_broken", target=target, before=proof, after={
                **proof, "hits": 1, "node_present": False, "picked_up": [material], "inventory_gains": [material],
                "pickup_batches": [{**material, "drop_id": "b" * 32}],
            })
        return None
