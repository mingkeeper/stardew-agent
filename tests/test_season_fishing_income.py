"""A fixed catch count and a verified fishing income are different outcomes."""

from copy import deepcopy

import pytest

from stardew_agent.season_fishing_day import make_fishing_day_decider
from stardew_agent.season_loop import SeasonLoop

from test_season_fishing_outing import PLAN
from test_season_fishing_settlement import FISH, OTHER_FISH, SettlementFarm, shipments, start_on_farm

DAY = "Spring 2, Year 1"
OUTING = "spring2-income"
SETTINGS = {"operation_id": OUTING, "outing_date": DAY, "return_by": 2400,
            "return_reserve_minutes": 240, "finish_by": 2400, "ship_surplus": True}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class IncomeFarm(SettlementFarm):
    def __init__(self, catches, *, mixed=False, lost=None):
        super().__init__()
        start_on_farm(self)
        self.catches = list(catches)
        self.state["inventory"]["items"] = self.state["inventory"]["items"][:1]
        self.lost = lost
        self.sale_value = 110
        self.late = False
        if mixed:
            self.bin_items[FISH, 1] = 1

    async def call(self, tool, args):
        if tool == "farm_sleep":
            self.settlement_items = [
                {"item_id": item, "quality": quality, "quantity": count, "amount": self.sale_value * count}
                for (item, quality), count in self.bin_items.items()
            ]
            self.total = self.actual_income = sum(row["amount"] for row in self.settlement_items)
        reply = await super().call(tool, args)
        if tool == "fish_once" and self.late and len(self.catches) == 2:
            self.state["game_time"] = 2010
        if self.lost == tool:
            self.lost = None
            raise ConnectionError("synthetic transport closed after the native effect")
        return reply


def host(farm, journal, decide):
    return SeasonLoop(farm.call, journal, run_id="income", decide=decide, observe_interval=0)


@pytest.mark.anyio
async def test_fixed_two_catches_can_leave_no_surplus(tmp_path):
    farm = IncomeFarm([(FISH, 1, 0), (OTHER_FISH, 0, 1)])
    loop = host(farm, tmp_path / "fixed.sqlite", make_fishing_day_decider(**SETTINGS, target_catches=2))
    assert (await loop.run(PLAN))["status"] == "completed"
    assert [tool for tool, _ in farm.actions].count("fish_once") == 2
    assert not shipments(farm) and farm.state["wallet"] == 500
    assert {item["item_id"] for item in farm.state["inventory"]["items"]} >= {FISH, OTHER_FISH}


@pytest.mark.anyio
@pytest.mark.parametrize(("case", "budget", "minimum", "actual", "status", "reason", "casts"), [
    ("positive", 4, None, 110, "achieved", None, 3),
    ("minimum_met", 4, 200, 220, "achieved", None, 4),
    ("minimum_short", 4, 221, 220, "unmet", "fishing_income_target_unmet", 4),
    ("zero_payment", 4, None, 0, "unmet", "fishing_income_target_unmet", 3),
    ("no_surplus", 2, None, None, "pending", "fishing_cast_budget_exhausted", 2),
    ("late_return", 4, None, None, "pending", "fishing_return_time_reserved", 2),
    ("mixed", 4, None, None, "unknown", "fishing_income_unverified", 3),
    ("lost_sleep", 4, None, 110, "achieved", None, 3),
    ("lost_ship", 4, None, None, "pending", "effect_unverified", 3),
])
async def test_income_booking_uses_current_surplus_and_native_payment_once(
    tmp_path, case, budget, minimum, actual, status, reason, casts,
):
    from stardew_agent.season_fishing_income import make_fishing_income_decider, read_fishing_income_progress

    farm = IncomeFarm([(FISH, 1, 0), (OTHER_FISH, 0, 1), (FISH, 1, 0), (FISH, 1, 0)],
                      mixed=case == "mixed", lost={"lost_sleep": "farm_sleep", "lost_ship": "farm_ship"}.get(case))
    farm.late = case == "late_return"
    if case == "zero_payment":
        farm.sale_value = 0
    path = tmp_path / "income.sqlite"

    def runner():
        return host(farm, path, make_fishing_income_decider(
            **SETTINGS, location="Mountain", start_at=600, max_casts=budget, minimum_gold=minimum,
        ))

    loop = runner()
    result = await loop.run(PLAN)
    if case.startswith("lost"):
        assert result["reason"] == "disconnected"
        assert read_fishing_income_progress(loop.records(), operation_id=OUTING)["fish_income"] is None
        loop = runner()
        result = await loop.run(PLAN)
    assert result["status"] == ("paused" if reason else "completed")
    assert result.get("reason") == reason
    report = read_fishing_income_progress(loop.records(), operation_id=OUTING)
    assert report["fish_income"] == actual and report["status"] == status
    assert report["attempted_casts"] == report["verified_catches"] == casts
    tools = [tool for tool, _ in farm.actions]
    assert tools.count("fish_once") == casts
    assert tools.count("farm_settle") == (case not in {"no_surplus", "late_return", "lost_ship"})
    assert tools.count("farm_sleep") == tools.count("farm_settle")
    assert tools.count("farm_ship") == (case not in {"no_surplus", "late_return"})
    if case in {"no_surplus", "late_return"}:
        assert farm.state["map_id"] == "Farm"
        assert report["return_reason"] == reason
    if actual is not None:
        assert farm.state["wallet"] == 500 + actual
    writes = deepcopy(farm.actions)
    assert (await runner().run(PLAN))["status"] == result["status"]
    assert read_fishing_income_progress(runner().records(), operation_id=OUTING) == report
    assert farm.actions == writes


@pytest.mark.anyio
@pytest.mark.parametrize(("ship_surplus", "start_at", "reason"), [
    (False, 600, "fishing_income_shipping_not_authorized"),
    (True, 1500, "fishing_income_window_not_open"),
])
async def test_income_outing_requires_authorized_sale_and_open_window(tmp_path, ship_surplus, start_at, reason):
    from stardew_agent.season_fishing_income import make_fishing_income_decider

    farm = IncomeFarm([])
    loop = host(farm, tmp_path / "closed.sqlite", make_fishing_income_decider(
        **{**SETTINGS, "ship_surplus": ship_surplus}, location="Mountain", start_at=start_at, max_casts=2,
    ))
    assert (await loop.run(PLAN))["reason"] == reason
    assert not farm.actions
