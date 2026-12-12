from collections import Counter
from copy import deepcopy

import pytest

from stardew_agent.contracts import InventoryItem
from stardew_agent.season.contracts import SPRING_5, SPRING_5_HARVEST_METRIC
from stardew_agent.season_fishing_settlement import reconcile_fishing_settlement
from stardew_agent.season_loop import SeasonLoop, quantity
from stardew_agent.season_m1_willy import WILLY_ROD_METRIC, make_m1_willy_shopping_decider
from stardew_agent.season_m2_fishing import make_m2_fishing_decider
from stardew_agent.season_m2_host import make_m2_farm_decider

from test_season_farm_plots import POTATO, point
from test_season_fishing import FISH, STAND, full_power_observation
from test_season_fishing_outing import BACKWOODS
from test_season_fishing_shipping import BIN, ShippingFarm
from test_season_m1_shopping import SPRING_2, make_plan
from test_season_m2_purchased_crops import PLANTING, add_goal
from test_season_spring_planting import OLD_CROP, row_at, scenario

RUN = "farm-fishing"
OUTING = "mountain-fishing"
HOUSE = point(4, 5, "FarmHouse")
BED = point(5, 5, "FarmHouse")
COUNTER = {"id": "pierre", "kind": "counter", "available": True, "target": point(6, 5, "SeedShop")}
EXITS = {
    "Farm": point(1, 2), "FarmHouse": HOUSE, "BusStop": point(0, 1, "BusStop"),
    "Town": point(2, 1, "Town"), "Beach": point(3, 1, "Beach"), "SeedShop": point(4, 1, "SeedShop"),
    "Backwoods": BACKWOODS.to_dict(), "Mountain": STAND.to_dict(),
}
ROUTES = {
    "Farm": ("FarmHouse", "BusStop", "Backwoods"), "FarmHouse": ("Farm",), "BusStop": ("Town", "Farm"),
    "Town": ("Beach", "SeedShop", "BusStop", "Mountain"), "Beach": ("Town",), "SeedShop": ("Town",),
    "Backwoods": ("Mountain", "Farm"), "Mountain": ("Backwoods", "Town"),
}


def date(day):
    return f"Spring {day}, Year 1"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FarmFishingWorld(ShippingFarm):
    def __init__(self, *, outing_day, jobs, case):
        super().__init__(catches=[(FISH, 1, 0), (FISH, 1, 2)] if case != "keep" else [(FISH, 1, 0)],
                         existing=case != "keep")
        self.rod = deepcopy(self.state["inventory"]["items"][0])
        if jobs:
            self.state["inventory"]["items"].remove(self.state["inventory"]["items"][0])
        self.farm = scenario()
        self.original = row_at(self.farm, OLD_CROP)
        self.original["crop"] = {"crop_id": "(O)472", "dead": False, "fully_grown": False}
        self.day, self.owns_rod, self.jobs = 2, not jobs, jobs
        self.case, self.outing_day = case, outing_day
        self.bin_items = {}
        self.shipping_income = None
        self.offers = {"potato": (POTATO, 60, 2, 6)}
        self.writes = []
        self.state["player"]["watering_can_water"] = 20
        self.state["game_time"] = 940
        self.location("Farm")

    def location(self, name):
        self.state["player"].update(EXITS[name])
        routes = [{"target": point(0, 0, name), "destination": EXITS[target], "available": True} for target in ROUTES[name]]
        tiles = self.farm["tiles"] if name == "Farm" else full_power_observation()["tiles"] if name == "Mountain" else []
        self.state.update(map_id=name, exits=routes, tiles=tiles, interactions=[COUNTER] if name == "SeedShop" else [])
        active = name == "Beach" and not self.owns_rod
        self.state["social"] = {"progression": {"willy_intro_seen": self.owns_rod, "willy_intro_mail_received": True},
                                "event_state": {"active": active, "controllable": not active,
                                                "event_id": "739330" if active else None, "page_id": "willy:gift",
                                                "options": [{"id": "continue", "available": True}]}}

    async def call(self, tool, args):
        state = self.state
        location = state["map_id"]
        stock = state["inventory"]["items"]
        if tool == "observe":
            return await super().call(tool, args)
        if tool == "farm_details":
            if self.case == "partial_late" and location == "Farm" and self.bin_items:
                state["game_time"] = 2330
            active = state["menu"] == "ShippingMenu"
            return {"ok": True, "section": "shipping", "map_id": location, "day": self.day - 1,
                    "menu_id": "settlement" if active else None,
                    "data": {"bed": BED if location == "FarmHouse" else None, "shipping_bin": BIN,
                             "wallet": state["wallet"], "pending_settlement": active, "settlement_ready": active,
                             "shipping_income": self.shipping_income if active else None,
                             "items": [{"item_id": item, "quality": quality, "quantity": count}
                                       for (item, quality), count in self.bin_items.items()]}}
        self.writes.append((self.day, tool, deepcopy(args)))
        if tool in {"fish_once", "farm_ship"}:
            assert self.day == self.outing_day and self.owns_rod
            return await super().call(tool, args)
        result = {"status": "succeeded", "reason": "completed",
                  **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")}}
        if tool == "travel_to":
            next_map = args["target"]["map_id"]
            assert next_map in ROUTES[location] and args["target"] == EXITS[next_map]
            self.location(next_map)
        elif tool == "event_choose":
            assert location == "Beach" and not self.owns_rod and args["page_id"] == "willy:gift"
            stock.append(self.rod)
            self.owns_rod = True
            self.location("Beach")
        elif tool == "interact":
            assert location == "SeedShop" and self.owns_rod and args["object_id"] == COUNTER["id"]
            state.update(menu="ShopMenu", menu_state={
                "id": "shop", "kind": "shop", "object_id": COUNTER["id"], "closable": True, "shop": {
                    "currency": 0, "balance": state["wallet"], "entries": [
                        {"id": offer, "item_id": seed, "price": price, "stock": 5, "quality": 0,
                         "available": True, "supported": True}
                        for offer, (seed, price, _, _) in self.offers.items()
                    ],
                },
            })
        elif tool == "shop_buy":
            seed, price, count, slot = self.offers[args["offer_id"]]
            assert self.jobs and self.owns_rod and args["quantity"] == count and args["expected_unit_price"] == price
            state["wallet"] -= price * count
            shop = state["menu_state"]["shop"]
            shop["balance"] -= price * count
            next(entry for entry in shop["entries"] if entry["id"] == args["offer_id"])["stock"] -= count
            stock.append(InventoryItem(seed, "", count, slot, 0).to_dict())
        elif tool == "menu_close":
            state.update(menu=None, menu_state=None)
        elif tool == "farm_sleep":
            assert location == "FarmHouse" and args["target"] == BED and state["menu"] is None
            assert self.original["watered"] is True or self.original["crop"] is None
            assert args["day"] == self.day - 1
            self.day += 1
            state.update(game_date=date(self.day), game_time=600)
            for row in self.farm["tiles"]:
                if row.get("crop"):
                    row["watered"] = False
            if self.original["crop"] is not None:
                self.original["crop"]["fully_grown"] = self.day == 5
            if self.bin_items:
                self.shipping_income = 110 * sum(self.bin_items.values())
                state["wallet"] += self.shipping_income
                self.bin_items.clear()
                state.update(menu="ShippingMenu", menu_state={"id": "settlement"})
            if self.case == "restart" and self.day == self.outing_day + 1:
                raise ConnectionError("native sleep accepted before bridge reply")
        elif tool == "farm_settle":
            assert args["day"] == self.day - 1 and state["menu"] == "ShippingMenu"
            state.update(menu=None, menu_state=None)
            evidence = {"day": self.day - 1, "wallet": state["wallet"]}
            result.update(reason="settled", before=evidence, after=evidence)
        else:
            assert location == "Farm"
            tile = row_at(self.farm, args["target"])
            if tool == "farm_till":
                tile.update(kind="soil", has_hoe_dirt=True, watered=False)
            elif tool == "farm_plant":
                seed = args["seed_id"]
                assert self.jobs and any(seed == offer[0] for offer in self.offers.values())
                next(item for item in stock if item["item_id"] == seed)["quantity"] -= 1
                tile["crop"] = {"crop_id": seed, "dead": False}
            elif tool == "farm_water":
                assert tile["watered"] is False and tile["crop"] is not None
                tile["watered"] = True
                state["player"]["watering_can_water"] -= 1
                if self.case == "late" and self.day == self.outing_day:
                    state["game_time"] = 1820
            else:
                assert tool == "farm_harvest" and self.day == 5 and args["target"] == OLD_CROP
                tile["crop"] = None
                stock.append(InventoryItem("(O)24", "", 1, 7, 0).to_dict())
        return result


def prepare(tmp_path, *, outing_day=2, jobs=False, case="full", compose=None, harvest=True, minimum_shopping=False):
    plan = make_plan(targets={POTATO: 2} if jobs else None)
    if not jobs:
        plan.goals = plan.goals[:1]
    if harvest:
        plan.end_date = SPRING_5
        add_goal(plan, "spring5", SPRING_5_HARVEST_METRIC, SPRING_5)
    if jobs:
        add_goal(plan, "willy", WILLY_ROD_METRIC, SPRING_2)
        add_goal(plan, "plant_purchases", PLANTING, SPRING_2)
    farm = FarmFishingWorld(outing_day=outing_day, jobs=jobs, case=case)
    if minimum_shopping:
        from test_season_farm_plots import BEAN, CAULIFLOWER

        farm.offers = {"potato": (POTATO, 60, 1, 6), "bean": (BEAN, 60, 1, 10),
                       "cauliflower": (CAULIFLOWER, 80, 1, 11)}
        plan.shopping = plan.shopping.model_copy(update={
            "targets": {key: count for key, _, count, _ in farm.offers.values()},
            "budget": None, "reserve_gold": None, "minimum_mode": "buy",
        })
        plan.goals[1].success[0].metric = "shopping_targets_met"
        plan.goals[1].success[0].operator = "eq"
        plan.goals[1].success[0].value = True
        plan.source_text = "春二领竿，三种春种各买一颗并播浇，按独立授权钓鱼赚钱，照料到春五。"
    path = tmp_path / "farm-fishing.sqlite"

    def loop():
        opening = make_m1_willy_shopping_decider(RUN)
        if compose is None:
            decider = make_m2_farm_decider(opening)
        else:
            decider = compose(
                opening, operation_id=OUTING, outing_date=date(outing_day), target_catches=1 if case == "keep" else 2,
                return_by=2400, return_reserve_minutes=240, finish_by=2400,
            )
        return SeasonLoop(farm.call, path, run_id=RUN, decide=decider, observe_interval=0)

    journal = loop()
    records = []
    current = deepcopy(farm.state)
    journal._append(records, current, "started", goals=plan.model_dump(mode="json"), after=current)
    spring1 = {**current, "game_date": date(1)}
    plant = journal._append(records, spring1, "intent", intent={"operation_id": "original-parsnip", "goal_id": None},
                            tool="farm_plant", arguments={"target": OLD_CROP, "seed_id": "(O)472"})
    journal._append(records, spring1, "observed", intent=plant, tool="farm_plant")
    journal._append(records, current, "resumed", after=current)
    return plan, farm, loop


@pytest.mark.anyio
async def test_original_farm_claims_bedtime_without_a_fishing_handoff(tmp_path):
    plan, farm, loop = prepare(tmp_path)
    assert (await loop().run(plan))["status"] == "completed"
    assert [(day, tool) for day, tool, _ in farm.writes if tool in {"farm_sleep", "fish_once"}] == [
        (2, "farm_sleep"), (3, "farm_sleep"), (4, "farm_sleep"),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(("outing_day", "jobs", "case"), [
    (2, True, "restart"), (3, False, "keep"), (4, False, "late"), (5, False, "full"),
    (3, False, "partial_late"),
])
async def test_requested_fishing_hands_back_to_original_crop_care(tmp_path, outing_day, jobs, case):
    plan, farm, loop = prepare(tmp_path, outing_day=outing_day, jobs=jobs, case=case, compose=make_m2_fishing_decider)
    runner = loop()
    result = await runner.run(plan)
    if case == "restart":
        assert result["status"] == "paused" and result["reason"] == "disconnected"
        assert reconcile_fishing_settlement(runner.records(), operation_id=OUTING) is None
        runner = loop()
        result = await runner.run(plan)
    assert result == {"status": "completed", "game_date": date(6 if outing_day == 5 else 5)}
    assert [day for day, tool, args in farm.writes if tool == "farm_water" and args["target"] == OLD_CROP] == [2, 3, 4]
    assert [args["target"] for day, tool, args in farm.writes if day == 5 and tool == "farm_harvest"] == [OLD_CROP]
    day_tools = [tool for day, tool, _ in farm.writes if day == outing_day]
    sales = reconcile_fishing_settlement(runner.records(), operation_id=OUTING)
    if case == "late":
        assert "fish_once" not in day_tools and sales is None
    else:
        assert day_tools.index("farm_harvest" if outing_day == 5 else "farm_water") < day_tools.index("fish_once")
        assert day_tools.index("fish_once") < day_tools.index("farm_sleep")
        if case == "keep":
            assert day_tools.count("fish_once") == 1 and "farm_ship" not in day_tools and sales is None
            assert quantity(farm.state["inventory"]["items"], FISH) == 1
        else:
            shipped = 1 if case == "partial_late" else 2
            assert day_tools.count("fish_once") == 2 and day_tools.count("farm_ship") == shipped
            assert sales["shipping_income"] == 110 * shipped and sales["fish_income"] is None
            if case == "partial_late":
                bedtime = next(row for row in runner.records() if row["status"] == "intent"
                               and row["game_date"] == date(outing_day) and row["evidence"]["tool"] == "farm_sleep")
                assert bedtime["metadata"]["m2_fishing_handoff"] == OUTING
                assert bedtime["metadata"]["m2_farm_phase"] == "care"
                assert bedtime["metadata"]["fishing_settlement"] == OUTING
    assert Counter(day for day, tool, _ in farm.writes if tool == "farm_sleep") == {
        day: 1 for day in range(2, 6 if outing_day == 5 else 5)
    }
    assert sum(tool == "shop_buy" for _, tool, _ in farm.writes) == jobs
    if jobs:
        assert day_tools.index("farm_water") < day_tools.index("event_choose") < day_tools.index("shop_buy")
        assert day_tools.index("shop_buy") < day_tools.index("farm_plant") < day_tools.index("fish_once")
        assert day_tools[day_tools.index("farm_plant"):day_tools.index("fish_once")].count("farm_water") == 2
        assert farm.state["wallet"] == 600
    before = len(farm.writes)
    assert (await loop().run(plan)) == result
    assert len(farm.writes) == before


@pytest.mark.anyio
@pytest.mark.parametrize("outing_day", [3, 5])
async def test_purchased_crops_are_wet_before_later_fishing_handoff(tmp_path, outing_day):
    plan, farm, loop = prepare(tmp_path, outing_day=outing_day, jobs=True, case="keep",
                               compose=make_m2_fishing_decider)
    result = await loop().run(plan)
    assert result == {"status": "completed", "game_date": date(5)}
    targets = [args["target"] for _, tool, args in farm.writes if tool == "farm_plant"]
    assert len(targets) == 2
    first_cast = next(index for index, (_, tool, _) in enumerate(farm.writes) if tool == "fish_once")
    assert [args["target"] for day, tool, args in farm.writes[:first_cast]
            if day == outing_day and tool == "farm_water" and args["target"] in targets] == targets
    assert Counter(day for day, tool, args in farm.writes if tool == "farm_water" and args["target"] in targets) == {
        day: 2 for day in (2, 3, 4, 5)
    }


@pytest.mark.anyio
async def test_later_booking_does_not_generate_unrequested_farm_days(tmp_path):
    plan, farm, loop = prepare(tmp_path, outing_day=3, harvest=False, compose=make_m2_fishing_decider)
    result = await loop().run(plan)
    assert result["status"] == "paused" and result["reason"] == "m2_fishing_day_unreachable"
    assert [(day, tool) for day, tool, _ in farm.writes] == [(2, "farm_water")]
