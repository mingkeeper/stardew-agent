"""Exercise the Egg Festival policy with native-shaped replies and SeasonLoop's journal."""

from copy import deepcopy

import pytest

from stardew_agent.season.egg_festival import make_spring13_festival_policy, spring13_festival_handoff
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_strawberry_farm import decide_strawberry_planting, prepare_strawberry_farm

from test_mcp_server import anyio_backend
from test_season_community_center import PLAN

pytestmark = pytest.mark.anyio

DAY = "Spring 13, Year 1"
SEED = "(O)745"
EVENT = "festival_spring13"
ROUND = "spring13:seeds"
GOALS = {**PLAN, "source_text": "彩蛋节买当晚能播浇的草莓种子",
         "start_date": DAY, "end_date": DAY, "goals": [
             {**PLAN["goals"][0], "id": "egg_festival", "deadline": DAY, "success": [
                 {"metric": "strawberry_seeds_purchased", "operator": "gte", "value": 1},
             ]}]}


def tile(map_id, x, y):
    return {"map_id": map_id, "x": x, "y": y}


FARM = tile("Farm", 64, 15)
BUS = tile("BusStop", 0, 23)
TOWN = tile("Town", 0, 54)
FESTIVAL = tile("Temp", 12, 54)
SHOP = {"id": f"festival_shop:{EVENT}:1:20:53", "kind": "festival_shop", "target": tile("Temp", 20, 53),
        "available": True}
EXIT = {"id": f"festival_exit:{EVENT}:1:9:54", "kind": "festival_exit", "target": tile("Temp", 9, 54),
        "available": True}


class EggFestival:
    def __init__(self):
        self.position = FARM
        self.day, self.clock, self.seq = DAY, 1000, 0
        self.egg = False
        self.menu = None
        self.money, self.seeds, self.price = 1200, 4, 125
        self.capacity, self.fill = 12, False
        self.lost = None
        self.cached = None
        self.writes, self.queries = [], []
        self.exit_point, self.exit_time = FARM, 2200
        self.redirect = "festival_redirected"
        self.hide_special = False
        self.approach_available = True
        self.valid_redirect_id = True
        self.lost_exit = False
        self.change_quote_at_preflight = False
        self.shop_reads = 0

    def frame(self, targets):
        self.seq += 1
        if self.menu == "shop":
            self.shop_reads += 1
            if self.change_quote_at_preflight and self.shop_reads >= 3:
                self.price = 250
        paths = {"Farm": BUS, "BusStop": TOWN}
        on_map = self.position["map_id"]
        menu = {}
        special_menu = None
        if self.menu == "shop":
            menu = {
                "id": "egg-shop", "kind": "shop", "object_id": SHOP["id"], "closable": True,
                "shop": {"currency": 0, "balance": self.money, "entries": [
                    {"id": "seeds", "item_id": SEED, "available": True, "supported": True, "price": self.price,
                     "stock": 50, "quality": 0, "trade_item": None, "infinite": False},
                ]},
            }
        elif self.menu == "exit":
            menu = {"id": "egg-exit", "kind": "ConfirmationDialog", "object_id": EXIT["id"], "options": []}
            special_menu = {**menu, "options": [{"id": "confirm", "available": True}]}
        inventory = [{"item_id": SEED, "slot": 0, "quantity": self.seeds, "quality": 0, "max_stack": 999}]
        if self.fill:
            inventory += [{"item_id": "(O)390", "slot": index, "quantity": 1, "quality": 0, "max_stack": 999}
                          for index in range(1, self.capacity)]
        return {
            "session_id": "festival-session", "control_epoch": 3, "save_key": "synthetic-egg", "seq": self.seq,
            "game_date": self.day, "game_time": self.clock, "map_id": on_map, "wallet": self.money,
            "player": {**self.position, "farmer_id": "fixture-farmer"}, "menu": self.menu, "menu_state": menu or None,
            "inventory": {"capacity": self.capacity, "items": inventory},
            "tiles": [{**row, "same_frame": True, "in_bounds": True, "kind": "path", "walkable": self.approach_available}
                      for row in targets if row["map_id"] == on_map],
            "exits": [{"available": True, "target": self.position, "destination": paths[on_map]}]
            if on_map in paths else [],
            **({} if self.hide_special else {"special": {
                "position": {"target": self.position, "ready": not self.egg, "festival_id": EVENT if self.egg else None},
                "festival": {"id": EVENT, "activity": "eggFestival", "minigame": None} if self.egg else None,
                "menu": special_menu, "entries": [SHOP, EXIT] if self.egg else [],
            }}),
        }

    async def call(self, tool, args):
        if tool == "observe":
            return {"ok": True, "observation": deepcopy(self.frame(args.get("targets", ())))}
        identity = {key: args[key] for key in ("operation_id", "session_id", "control_epoch")}
        result = {**identity, "status": "succeeded", "reason": "finished"}
        if tool == "shop_buy_receipt":
            self.queries.append(dict(args))
            return (self.cached if self.cached and self.lost != "missing" else
                    {**identity, "status": "unknown", "reason": "operation_missing"})

        self.writes.append((tool, dict(args)))
        if tool == "travel_to":
            target = args["target"]
            if target == TOWN:
                self.position, self.egg = FESTIVAL, True
                result.update(status="failed", reason=self.redirect, target=target, position=TOWN,
                              route=[{"destination": TOWN}], after={
                                  "position": TOWN, "festival_id": EVENT if self.valid_redirect_id else "other",
                              })
            else:
                assert target == BUS
                self.position = target
        elif tool == "move_to":
            self.position = args["target"]
        elif tool == "special_open":
            target = args["target"]
            assert abs(target["x"] - self.position["x"]) + abs(target["y"] - self.position["y"]) <= 1
            self.menu = "shop" if args["entry_id"] == SHOP["id"] else "exit"
            result["reason"] = "menu_opened"
        elif tool == "shop_buy":
            assert self.menu == "shop" and args["expected_unit_price"] == self.price
            assert self.cached is None
            before = {"wallet": self.money, "inventory": self.seeds}
            count, total = args["quantity"], self.price * args["quantity"]
            self.money -= total
            self.seeds += count
            after = {"wallet": self.money, "inventory": self.seeds, "quantity": count, "unit_price": self.price,
                     "total": total}
            self.cached = dict(result, reason="purchased", before=before, after=after)
            if self.lost:
                raise ConnectionError("lost outcome after native payment")
            return self.cached
        elif tool == "special_close":
            assert self.menu == "shop" and args["menu_id"] == "egg-shop"
            self.menu = None
            result["reason"] = "menu_closed"
        else:
            assert tool == "special_choose" and self.menu == "exit" and args["option_id"] == "confirm"
            self.menu, self.egg, self.position, self.clock = None, False, self.exit_point, self.exit_time
            result.update(reason="festival_exited", after={"position": {
                "target": self.position, "ready": True, "festival_id": None,
            }})
            if self.lost_exit:
                raise ConnectionError("lost native exit receipt")
        return result

    async def run(self, path, plan=GOALS, **opts):
        decide, call, report = make_spring13_festival_policy(
            self.call, round_id=ROUND, goal_id="egg_festival", return_entry=FARM,
            **{"plant_capacity": 3, "budget": 600, "reserve_gold": 350, **opts},
        )
        loop = SeasonLoop(call, path, run_id="egg", decide=decide, observe_interval=0)
        result = report(await loop.run(plan), loop.records())
        return result, loop.records()


@pytest.mark.parametrize(("limits", "money", "seeds", "filled", "quantity"), [
    ({}, 1200, 4, False, 3),
    ({"plant_capacity": 9, "budget": 260}, 1200, 4, False, 2),
    ({"plant_capacity": 9, "reserve_gold": 850}, 1010, 4, False, 1),
    ({"plant_capacity": 9}, 1200, 998, True, 1),
    ({"plant_capacity": 3, "budget": 124}, 1200, 4, False, 0),
    ({"plant_capacity": 3}, 1200, 999, True, 0),
])
async def test_festival_buys_once_with_live_capacity_price_and_wallet_limits(tmp_path, limits, money, seeds, filled, quantity):
    game, path = EggFestival(), tmp_path / "egg.sqlite"
    game.money, game.seeds, game.fill = money, seeds, filled
    report, rows = await game.run(path, **limits)
    assert report["status"] == ("completed" if quantity else "paused"), report
    assert report["quantity"] == quantity and report["return_entry"] == FARM and report["returned_at"] == 2200
    assert game.money == money - quantity * game.price and game.seeds == seeds + quantity
    assert sum(tool == "shop_buy" for tool, _ in game.writes) == int(quantity > 0)
    assert all(tool != "farm_sleep" for tool, _ in game.writes)
    if quantity:
        intent = next(row for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == "shop_buy")
        assert report["purchase_operation_id"] == intent["operation_id"]
    else:
        assert report["reason"] == "festival_no_purchase" and report["purchase_operation_id"] is None
    adapted = next(row["evidence"]["receipt"] for row in rows if row["status"] == "receipt"
                   and row["evidence"]["receipt"]["reason"] == "festival_entered")
    assert adapted["native_receipt"]["reason"] == "festival_redirected"
    writes = len(game.writes)
    resumed, _ = await game.run(path, **limits)
    assert resumed == report and len(game.writes) == writes
    assert spring13_festival_handoff(game.frame(()), rows, round_id=ROUND)["quantity"] == quantity


@pytest.mark.parametrize("lost", ["recover", "missing"])
async def test_festival_restart_uses_query_only_and_refuses_missing_receipt(tmp_path, lost):
    game, path = EggFestival(), tmp_path / "lost.sqlite"
    game.lost = lost
    report, rows = await game.run(path)
    assert report["reason"] == "disconnected" and game.money == 825 and game.seeds == 7
    intended = next(row["evidence"]["arguments"] for row in rows if row["status"] == "intent"
                    and row["evidence"]["tool"] == "shop_buy")
    assert not game.queries
    resumed, rows = await game.run(path)
    assert game.queries == [intended] and sum(tool == "shop_buy" for tool, _ in game.writes) == 1
    if lost == "recover":
        assert resumed["status"] == "completed" and resumed["quantity"] == 3
        assert resumed["purchase_operation_id"] == intended["operation_id"]
        assert any(row["status"] == "receipt" and row["evidence"].get("source") == "shop_buy_receipt" for row in rows)
    else:
        assert resumed["reason"] == "effect_unverified" and "quantity" not in resumed
        assert game.egg and game.menu == "shop"


@pytest.mark.parametrize(("mode", "reason"), [
    ("early", "festival_entry_not_open"),
    ("missed", "festival_entry_missed"),
    ("capacity", "festival_capacity_insufficient"),
    ("old_bridge", "festival_observation_unavailable"),
])
async def test_festival_skips_early_missed_unobserved_or_unprepared_departures(tmp_path, mode, reason):
    game = EggFestival()
    if mode == "early":
        game.clock = 850
    elif mode == "missed":
        game.clock = 1400
    elif mode == "old_bridge":
        game.hide_special = True
    report, _ = await game.run(tmp_path / "before.sqlite", plant_capacity=0 if mode == "capacity" else 3)
    assert report["reason"] == reason, report
    assert game.writes == []


async def test_festival_respects_the_explicit_goal_deadline(tmp_path):
    game = EggFestival()
    previous = "Spring 12, Year 1"
    plan = {**GOALS, "start_date": previous, "goals": [{**GOALS["goals"][0], "deadline": previous}]}
    report, _ = await game.run(tmp_path / "expired.sqlite", plan=plan)
    assert report["reason"] == "festival_goal_outside_dates" and game.writes == []


@pytest.mark.parametrize(("point", "time"), [(tile("Farm", 63, 15), 2200), (FARM, 2150), (FARM, 2400)])
async def test_festival_rejects_wrong_position_or_return_clock(tmp_path, point, time):
    game = EggFestival()
    game.exit_point, game.exit_time = point, time
    report, _ = await game.run(tmp_path / "invalid-return.sqlite")
    assert report["status"] == "paused" and report["reason"] == "festival_return_unverified"
    assert "purchase_operation_id" not in report and not game.egg


async def test_festival_refuses_changed_price_before_paying(tmp_path):
    game = EggFestival()
    game.change_quote_at_preflight = True
    report, _ = await game.run(tmp_path / "reprice.sqlite")
    assert report["reason"] == "festival_quote_changed", report
    assert game.money == 1200 and all(tool != "shop_buy" for tool, _ in game.writes)


async def test_exact_town_landing_may_return_busy_while_observation_proves_the_egg_event(tmp_path):
    game = EggFestival()
    game.redirect = "player_busy"
    report, rows = await game.run(tmp_path / "busy.sqlite")
    assert report["status"] == "completed" and report["quantity"] == 3
    ticket = next(row["evidence"]["receipt"] for row in rows if row["status"] == "receipt"
                  and row["evidence"]["receipt"]["reason"] == "festival_entered")
    assert ticket["native_receipt"]["reason"] == "player_busy"


async def test_festival_conflicting_redirect_is_not_adopted_or_reentered(tmp_path):
    game, path = EggFestival(), tmp_path / "redirect.sqlite"
    game.valid_redirect_id = False
    for _ in range(2):
        report, _ = await game.run(path)
        assert report["reason"] == "effect_unverified"
    assert [tool for tool, _ in game.writes] == ["travel_to", "travel_to"]


async def test_farm_position_without_the_exit_receipt_does_not_unlock_handoff(tmp_path):
    game, path = EggFestival(), tmp_path / "lost-exit.sqlite"
    game.lost_exit = True
    report, _ = await game.run(path)
    assert report["reason"] == "disconnected" and game.position == FARM and game.clock == 2200
    report, _ = await game.run(path)
    assert report["reason"] == "effect_unverified" and "purchase_operation_id" not in report
    assert [tool for tool, _ in game.writes].count("special_choose") == 1


async def test_farm_manifest_and_original_purchase_id_share_the_season_journal(tmp_path):
    class PreparedFarm(EggFestival):
        def frame(self, targets):
            state = super().frame(targets)
            state["inventory"]["items"].extend([
                {"slot": 1, "item_id": "(T)Hoe", "quantity": 1, "quality": 0, "max_stack": 1},
                {"slot": 2, "item_id": "(T)WateringCan", "quantity": 1, "quality": 0, "max_stack": 1},
            ])
            if state["map_id"] == "Farm":
                state["player"].update(energy=100, watering_can_water=2)
                state["exits"][0]["target"] = tile("Farm", 78, 16)
                for x, y in ((64, 15), (63, 15), (63, 16), (64, 16), (65, 16)):
                    state["tiles"].append({**tile("Farm", x, y), "in_bounds": True, "same_frame": True,
                                           "route_passable": True, "walkable": True, "tillable": True,
                                           "has_hoe_dirt": (x, y) in ((63, 16), (65, 16)), "crop": None,
                                           "kind": "soil", "watered": False})
            return state

    game = PreparedFarm()
    festival = manifest = planting = None

    async def call(tool, args):
        return await (festival[1] if festival else game.call)(tool, args)

    async def decide(state, plan, records, read):
        nonlocal festival, manifest, planting
        if festival is None:
            step, manifest = prepare_strawberry_farm(
                state, records, round_id=ROUND, return_entry=FARM, return_by=2230, prepare_by=1200, finish_by=2500,
            )
            assert step is None and manifest["capacity"] == 2
            festival = make_spring13_festival_policy(
                game.call, round_id=ROUND, goal_id="egg_festival", plant_capacity=manifest["capacity"],
                return_entry=FARM, budget=900, reserve_gold=350, return_by=2230,
            )
        step = await festival[0](state, plan, records, read)
        if step is None:
            handoff = spring13_festival_handoff(state, records, round_id=manifest["round_id"])
            assert handoff["quantity"] == manifest["capacity"]
            planting = decide_strawberry_planting(
                state, records, prepared=manifest, purchase_operation_id=handoff["purchase_operation_id"],
            )
        return step

    loop = SeasonLoop(call, tmp_path / "farm-handoff.sqlite", run_id="egg", decide=decide)
    result = await loop.run(GOALS)
    assert result["status"] == "completed", result
    assert festival[2](result, loop.records())["quantity"] == 2
    assert planting is not None and planting.tool in {"move_to", "farm_plant"}
