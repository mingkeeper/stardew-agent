"""Exercise separate outings and consecutive settlements in one real SeasonLoop journal."""

from collections import Counter

import pytest

from stardew_agent.season_fishing_settlement import reconcile_fishing_settlement
from stardew_agent.season_loop import quantity
from stardew_agent.season_m1_willy import make_m1_willy_shopping_decider
from stardew_agent.season_m2_fishing import FishingOuting, make_m2_fishing_itinerary_decider

from test_season_fishing import FISH
from test_season_m2_fishing import RUN, date, prepare
from test_season_spring_planting import OLD_CROP


@pytest.fixture
def anyio_backend():
    return "asyncio"


def outing(day, *, operation_id=None, target=1, **kwargs):
    return FishingOuting(
        operation_id=operation_id or f"lake-{day}", outing_date=date(day), target_catches=target,
        return_by=2400, return_reserve_minutes=240, finish_by=2400, **kwargs,
    )


def combined(outings):
    def make(opening, **_):
        return make_m2_fishing_itinerary_decider(opening, outings=outings)

    return make


@pytest.mark.anyio
async def test_three_days_reconcile_before_new_care_and_keep_each_round_separate(tmp_path):
    outings = [outing(4, ship_surplus=True), outing(2, target=2, ship_surplus=True), outing(3)]
    plan, farm, loop = prepare(tmp_path, jobs=True, case="restart", compose=combined(outings))
    stock = farm.state["inventory"]["items"]
    stock[:] = [item for item in stock if item["item_id"] != FISH]
    farm.catches = [(FISH, 1, 0), (FISH, 0, 1), (FISH, 1, 0), (FISH, 1, 0)]

    native_call = farm.call

    async def call(tool, args):
        if tool in {"fish_once", "farm_ship"}:
            farm.outing_day = farm.day
        return await native_call(tool, args)

    farm.call = call
    for day in range(2, 5):
        runner = loop()
        outcome = await runner.run(plan)
        assert outcome["status"] == "paused" and outcome["reason"] == "disconnected"
        assert farm.day == day + 1
        assert reconcile_fishing_settlement(runner.records(), operation_id=f"lake-{day}") is None

    runner = loop()
    assert (await runner.run(plan)) == {"status": "completed", "game_date": date(5)}
    records = runner.records()
    assert Counter(day for day, tool, _ in farm.writes if tool == "fish_once") == {2: 2, 3: 1, 4: 1}
    assert Counter(day for day, tool, _ in farm.writes if tool == "farm_ship") == {2: 1, 4: 1}
    assert Counter(day for day, tool, _ in farm.writes if tool == "farm_sleep") == {2: 1, 3: 1, 4: 1}
    assert [day for day, tool, _ in farm.writes if tool == "farm_settle"] == [3, 5]
    assert sum(tool == "shop_buy" for _, tool, _ in farm.writes) == 1
    assert [day for day, tool, args in farm.writes if tool == "farm_water" and args["target"] == OLD_CROP] == [2, 3, 4]
    for day in (2, 3, 4):
        tools = [tool for action_day, tool, _ in farm.writes if action_day == day]
        assert tools.index("farm_water") < tools.index("fish_once") < tools.index("farm_sleep")
        if day == 2:
            assert tools.index("event_choose") < tools.index("shop_buy") < tools.index("farm_plant") < tools.index("fish_once")
    assert next(tool for day, tool, _ in farm.writes if day == 3) == "farm_settle"
    assert next(tool for day, tool, _ in farm.writes if day == 5) == "farm_settle"
    assert [(args["item_id"], args["quality"], args["quantity"]) for _, tool, args in farm.writes if tool == "farm_ship"] == [
        (FISH, 0, 1), (FISH, 1, 1),
    ]
    assert quantity(stock, FISH) == 2 and farm.state["wallet"] == 500 - 120 + 110 + 110
    sales = [reconcile_fishing_settlement(records, operation_id=f"lake-{day}") for day in (2, 3, 4)]
    assert sales[1] is None
    assert [
        (sale["shipping_date"], sale["settlement_date"], sale["wallet_before"], sale["wallet_after"], sale["fish_income"])
        for sale in (sales[0], sales[2])
    ] == [(date(2), date(3), 380, 490, None), (date(4), date(5), 490, 600, None)]
    assert sales[0]["settlement_id"] != sales[2]["settlement_id"]
    before = len(farm.writes)
    assert (await loop().run(plan))["status"] == "completed" and len(farm.writes) == before


@pytest.mark.parametrize("case", ["date", "id", "outside"])
def test_itinerary_rejects_ambiguous_scope(case):
    pair = {
        "date": (outing(2), outing(2, operation_id="different")),
        "id": (outing(2), outing(3, operation_id="lake-2")),
        "outside": (outing(2), outing(5)),
    }[case]
    with pytest.raises(ValueError):
        make_m2_fishing_itinerary_decider(make_m1_willy_shopping_decider(RUN), outings=pair)
