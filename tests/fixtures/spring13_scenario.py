"""Carry the existing synthetic farm into the native-shaped Egg Festival."""

import json
import os

from spring5_scenario import HOUSE, Spring5
from test_season_egg_festival import BUS, DAY, FARM, SEED, TOWN, EggFestival


class Spring13(Spring5):
    exits = {**Spring5.exits, "Temp": []}

    def __init__(self, world, path, *, problem=""):
        super().__init__(world, path, daily=True)
        self.late = problem.startswith("_late")
        self.last_day = 28 if self.late else 13
        self.maturity[SEED] = {22, 26}
        self.problem = problem

    def egg(self):
        world = self.world
        game = EggFestival()
        game.position, game.money = world["position"], world["wallet"]
        game.clock = world.get("festival_clock", 900)
        game.egg = world.get("at_festival", False)
        game.menu = world["menu"]
        game.seeds, game.price = world["pack"].get(SEED, 0), 100
        game.cached = world.get("festival_receipt")
        game.lost = "missing" if self.problem == "_missing" else "recover"
        if self.problem == "_wrong_return":
            game.exit_point = {**FARM, "x": 63}
        return game

    def observe(self, state, targets=()):
        state = super().observe(state, targets)
        if state["game_date"].startswith("Summer "):
            state["game_time"] = 600
            return state
        if self.late:
            for slot, item in enumerate(state["inventory"]["items"]):
                item["slot"] = slot
        if self.late and int(state["game_date"].split()[1].rstrip(",")) >= 14:
            if state["map_id"] == "FarmHouse":
                state["exits"] = [{"available": True, "target": state["player"], "destination": FARM}]
            return state
        if state["game_date"] != DAY:
            return state
        world = self.world
        if "entry_observations" in world:
            world["entry_observations"] += 1
            lost = world["entry_observations"] == 2
            if lost:
                del world["entry_observations"]
            self.path.write_text(json.dumps(world), encoding="utf-8")
            if lost:
                os._exit(0)  # The adapted entry receipt is durable, but its post-action read is lost.
        game = self.egg()
        visible = game.frame(targets)
        state["game_time"] = game.clock
        state["special"] = visible["special"]
        if state["map_id"] == "FarmHouse":
            state["exits"] = [{"available": True, "target": world["position"], "destination": FARM}]
        if state["map_id"] in {"Farm", "BusStop", "Temp"}:
            state["exits"] = visible["exits"]
        if game.egg:
            state["menu_state"] = visible["menu_state"]
            state["tiles"] = visible["tiles"]
        if state["map_id"] == "Farm":
            for exit in state["exits"]:
                exit["target"] = {**FARM, "x": 65}
            if self.late:
                state["exits"].append({"available": True, "target": {**FARM, "y": 14}, "destination": HOUSE})
            state["inventory"]["items"].extend({"item_id": item, "slot": slot, "quantity": 1, "quality": 0}
                                                for slot, item in enumerate(("(T)Hoe", "(T)WateringCan"),
                                                                            len(state["inventory"]["items"]) if self.late else 15))
        return state

    async def call(self, tool, args):
        world = self.world
        if world["date"] != DAY:
            day = int(world["date"].split()[1].rstrip(","))
            target = args.get("target")
            if world["date"] == "Summer 1, Year 1":
                raise AssertionError(f"unexpected Summer 1 call {tool}")
            if day == 28 and tool == "farm_sleep" and self.problem.startswith("_late_summer"):
                assert world["position"]["map_id"] == "FarmHouse" and target == HOUSE and args["day"] == 27
                assert world["menu"] is None
                receipt = self.effect(tool, args, target=target, reason="sleep_started", before={"day": 27}, after={"day": 27})
                world["date"] = "Summer 1, Year 1"
                world["disconnect_next_observe"] = self.problem == "_late_summer"
                self.path.write_text(json.dumps(world), encoding="utf-8")
                if self.problem == "_late_summer_missing":
                    os._exit(0)
                return receipt
            if self.late and day >= 14 and tool == "farm_harvest" and target["x"] in {63, 64}:
                tile = next(tile for tile in world["fields"] if (tile["x"], tile["y"]) == (target["x"], target["y"]))
                assert tile["crop"]["crop_id"] == SEED and tile["crop"]["fully_grown"]
                tile["crop"]["fully_grown"] = False
                count = 3 if day == 22 else 1
                world["pack"]["(O)400"] = world["pack"].get("(O)400", 0) + count
                receipt = self.effect(tool, args)
                if not world.get("berry_harvest_started"):
                    world["berry_harvest_started"] = True
                    self.path.write_text(json.dumps(world), encoding="utf-8")
                    os._exit(0)
                return receipt
            if self.late and day == 26 and tool == "farm_settle" and self.problem.endswith("_short"):
                tile = next(tile for tile in world["fields"] if (tile["x"], tile["y"]) == (63, 16))
                tile["crop"]["fully_grown"] = False
            if self.late and day >= 14 and tool == "move_to":
                world["position"] = target
                return self.effect(tool, args)
            response = await super().call(tool, args)
            if self.late and day == 28 and tool == "farm_details":
                response["data"].update(wallet=world["wallet"], items=[])
            return response
        if "festival_plots" not in world:
            world["fields"].extend({**FARM, "x": x, "y": y, "in_bounds": True, "kind": "soil",
                                    "same_frame": True, "walkable": True, "has_hoe_dirt": False, "crop": None,
                                    "tillable": (x, y) in {(63, 16), (64, 16)}, "watered": None}
                                   for x in range(62, 66) for y in range(14, 18))
            world["festival_plots"] = True
            if self.late:
                world["pack"]["(O)400"] = 8  # Stock from outside this batch must not count as harvest.
        target = args.get("target")
        if tool == "farm_plant" and args.get("seed_id") == SEED:
            tile = next(tile for tile in world["fields"] if (tile["x"], tile["y"]) == (target["x"], target["y"]))
            assert world["pack"][SEED] and tile["has_hoe_dirt"] and tile["crop"] is None
            world["pack"][SEED] -= 1
            tile["crop"] = {"crop_id": SEED, "dead": False}
            first = not world.get("festival_plant_started")
            world["festival_plant_started"] = True
            receipt = self.effect(tool, args)
            if first:
                os._exit(0)
            return receipt
        if tool in {"travel_to", "move_to"} and target["map_id"] == "Farm":
            world["position"] = target
            return self.effect(tool, args)
        game = self.egg()
        if tool in {"shop_buy", "shop_buy_receipt", "special_open", "special_close", "special_choose"} or (
                tool in {"travel_to", "move_to"} and (target == BUS or game.egg or game.position == BUS)):
            result = None
            try:
                result = await game.call(tool, args)
            except ConnectionError:
                pass
            world.update(position=game.position, wallet=game.money, festival_clock=game.clock,
                         at_festival=game.egg, festival_receipt=game.cached, menu=game.menu)
            if tool == "travel_to" and target == TOWN and not self.problem:
                world["entry_observations"] = 0
            world["pack"][SEED] = game.seeds
            world["writes"].extend([name, DAY] for name, _ in game.writes)
            world.setdefault("festival_queries", []).extend(query["operation_id"] for query in game.queries)
            self.path.write_text(json.dumps(world), encoding="utf-8")
            if result is None:
                os._exit(0)
            return result
        return await super().call(tool, args)
