"""Exercise authorization, observed capacity, and the purchase receipt in one festival journal."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from stardew_agent.season.contracts import SPRING_13_STRAWBERRY_METRIC, SeasonPlan, Spring13Festival
from stardew_agent.season.spring13_host import (
    make_capacity_based_spring13_host, spring13_farm_handoff, spring13_round_id,
)
from stardew_agent.season_loop import SeasonLoop

from test_mcp_server import anyio_backend
from test_season_egg_festival import DAY, FARM, GOALS, SEED, EggFestival, tile

pytestmark = pytest.mark.anyio

GUIDE = (Path(__file__).parent / "fixtures" / "spring5_original_guide.txt").read_text(encoding="utf-8")
CLAUSE = "春13：参加彩蛋节，在当晚能播浇的范围内买尽量多的草莓种子，返回农场后当晚全部播种并浇水"
GOAL = "egg_festival"
RAW = {**GOALS, "source_text": GUIDE, "start_date": "Spring 1, Year 1", "spring_daily_until": "Spring 12, Year 1",
       "goals": [{**GOALS["goals"][0], "success": [{"metric": SPRING_13_STRAWBERRY_METRIC,
                                                "operator": "eq", "value": True}]}]}
PLAN = SeasonPlan.model_validate(RAW)


class CapacityFarm(EggFestival):
    def __init__(self):
        super().__init__()
        self.land = {(63, 15), (65, 15)}
        self.planted = set()
        self.wet = set()
        self.water, self.energy = 2, 20
        self.post_return_energy = None
        self.shop_wallet = None

    def frame(self, targets):
        if self.menu == "shop" and self.shop_wallet is not None:
            self.money, self.shop_wallet = self.shop_wallet, None
        state = super().frame(targets)
        state["inventory"]["items"] = [row for row in state["inventory"]["items"] if row["slot"] not in {1, 2}]
        state["inventory"]["items"].extend(
            {"slot": slot, "item_id": name, "quantity": 1, "quality": 0, "max_stack": 1}
            for slot, name in ((1, "(T)Hoe"), (2, "(T)WateringCan"))
        )
        if state["map_id"] == "Farm":
            energy = self.post_return_energy if self.clock >= 2200 and self.post_return_energy is not None else self.energy
            state["player"].update(energy=energy, watering_can_water=self.water)
            state["exits"][0]["target"] = tile("Farm", 78, 16)
            state["tiles"] = [
                {**tile("Farm", x, y), "same_frame": True, "in_bounds": True, "route_passable": True, "kind": "soil",
                 "tillable": (x, y) in self.land, "has_hoe_dirt": (x, y) in self.land,
                 "crop": {"crop_id": SEED, "dead": False} if (x, y) in self.planted else None,
                 "watered": (x, y) in self.wet}
                for x in range(63, 66) for y in (15, 16)
            ]
        return state

    async def call(self, tool, args):
        if tool not in {"farm_plant", "farm_water"}:
            return await super().call(tool, args)
        assert self.position["map_id"] == "Farm" and self.clock >= 2200
        point = (args["target"]["x"], args["target"]["y"])
        assert point in self.land
        if tool == "farm_plant":
            assert args["seed_id"] == SEED and point not in self.planted
            self.planted.add(point)
            self.seeds -= 1
        else:
            assert point in self.planted and self.water > 0
            self.wet.add(point)
            self.water -= 1
            self.energy -= 2
        self.writes.append((tool, dict(args)))
        return {"status": "succeeded", "reason": "finished", "operation_id": args["operation_id"]}


def host(game, path, *, reserve=350, budget=None, clause=CLAUSE):
    decide, call = make_capacity_based_spring13_host(
        game.call, run_id="capacity", goal_id=GOAL, source_clause=clause, reserve_gold=reserve, budget=budget,
    )
    return SeasonLoop(call, path, run_id="capacity", decide=decide, observe_interval=0)


def buys(game):
    return [args for tool, args in game.writes if tool == "shop_buy"]


def test_original_host_booking_still_requires_explicit_budget():
    with pytest.raises(ValidationError, match="budget"):
        Spring13Festival(goal_id=GOAL, reserve_gold=350)


@pytest.mark.parametrize(("case", "expected"), [
    ("capacity", 2), ("tight_wallet", 1), ("below_reserve", 0), ("explicit_cap", 1),
    ("inventory", 1), ("low_energy", 1), ("empty_land", 0),
])
async def test_original_capacity_authorization_respects_live_bounds(tmp_path, case, expected):
    game, path = CapacityFarm(), tmp_path / "capacity.sqlite"
    budget = None
    if case in {"tight_wallet", "below_reserve"}:
        game.shop_wallet = 525 if case == "tight_wallet" else 340
    elif case == "explicit_cap":
        budget = 160
    elif case == "inventory":
        game.seeds, game.fill = 998, True
    elif case == "low_energy":
        game.energy = 3
    elif case == "empty_land":
        game.land.clear()
    original_seeds = game.seeds
    loop = host(game, path, budget=budget)
    result = await loop.run(PLAN)
    if expected:
        assert result["status"] == "completed", result
        [purchase] = buys(game)
        assert purchase["quantity"] == expected
        handoff = spring13_farm_handoff(game.frame(()), loop.records(), round_id=spring13_round_id("capacity", GOAL))
        assert handoff["handoff"]["quantity"] == expected
        assert handoff["handoff"]["purchase_operation_id"] == purchase["operation_id"]
        assert len(game.planted) == len(game.wet) == expected and game.seeds == original_seeds
        assert game.money >= 350 and (budget is None or 1200 - game.money <= budget)
    else:
        assert result["reason"] == ("festival_capacity_insufficient" if case == "empty_land" else "festival_no_purchase"), result
        assert not buys(game) and not game.planted and not game.wet
        if case == "empty_land":
            assert game.writes == []


@pytest.mark.parametrize(("mode", "reason"), [
    ("price_changed", "festival_quote_changed"),
    ("late", "festival_return_unverified"),
    ("depleted", "strawberry_planting_capacity_shortfall"),
])
async def test_quote_drift_or_unusable_return_never_reissues_a_payment(tmp_path, mode, reason):
    game, path = CapacityFarm(), tmp_path / "drift.sqlite"
    if mode == "price_changed":
        game.change_quote_at_preflight = True
    elif mode == "late":
        game.exit_time = 2340
    else:
        game.exit_time, game.post_return_energy = 2330, 0
    result = await host(game, path).run(PLAN)
    assert result["reason"] == reason and not game.planted, result
    assert len(buys(game)) == int(mode != "price_changed")
    assert game.money == (950 if mode != "price_changed" else 1200)
    await host(game, path).run(PLAN)
    assert len(buys(game)) == int(mode != "price_changed") and not game.planted


@pytest.mark.parametrize("receipt", ["recover", "missing"])
async def test_receipt_resume_uses_original_quote_and_same_prepared_manifest(tmp_path, receipt):
    game, path = CapacityFarm(), tmp_path / "receipt.sqlite"
    game.lost, game.exit_time = receipt, 2330
    initial = host(game, path)
    assert (await initial.run(PLAN))["reason"] == "disconnected"
    [paid] = buys(game)
    result = await host(game, path).run(PLAN)
    assert buys(game) == [paid] and game.queries == [paid] and game.money == 950
    if receipt == "missing":
        assert result["reason"] == "effect_unverified" and not game.planted
    else:
        assert result["status"] == "completed" and len(game.planted) == len(game.wet) == 2


async def test_budget_omission_does_not_authorize_unknown_reserve_or_other_source(tmp_path):
    game = CapacityFarm()
    with pytest.raises(ValueError, match="留款"):
        host(game, tmp_path / "reserve.sqlite", reserve=None)
    for index, plan in enumerate((
        {**RAW, "source_text": "春13不要购买草莓种子。"},
        {**RAW, "source_text": GUIDE + "\n春13彩蛋节买种最多花100金。"},
        {**RAW, "spring13_festival": {"goal_id": GOAL, "budget": 100, "reserve_gold": 350}},
    )):
        result = await host(game, tmp_path / f"excluded{index}.sqlite").run(SeasonPlan.model_validate(plan))
        assert result["reason"] == "festival_capacity_spending_not_authorized", result
    assert game.writes == []
