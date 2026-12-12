"""Authorized spring income and minimum seed purchase in one SeasonLoop journal."""

from collections import Counter

import pytest

from stardew_agent.season_fishing_income import read_fishing_income_progress
from stardew_agent.season_fishing_settlement import reconcile_fishing_settlement
from stardew_agent.season_loop import quantity
from stardew_agent.season_m2_fishing import FishingIncomeOuting, FishingOuting, make_m2_fishing_itinerary_decider

from test_season_fishing import FISH
from test_season_fishing_shipping import OTHER_FISH
from test_season_m2_fishing import OUTING, date, prepare
from test_season_spring_planting import OLD_CROP


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize(("case", "expected", "status"), [
    ("positive", 110, "achieved"), ("short", 110, "unmet"), ("mixed", None, "unknown"),
    ("no_surplus", None, "pending"), ("bad_wallet", None, "unknown"),
])
async def test_income_settlement_hands_back_to_spring_five_farm_work(tmp_path, case, expected, status):
    def combined(opening, **_):
        income = FishingIncomeOuting(
            operation_id=OUTING, outing_date=date(2), location="Mountain", start_at=900, return_by=2400,
            return_reserve_minutes=240, finish_by=2400, max_casts=2 if case == "no_surplus" else 3,
            ship_surplus=True, minimum_gold=111 if case == "short" else None,
        )
        fixed = FishingOuting(operation_id="fixed-lake-3", outing_date=date(3), target_catches=1,
                              return_by=2400, return_reserve_minutes=240, finish_by=2400)
        return make_m2_fishing_itinerary_decider(opening, outings=(income, fixed))

    plan, farm, runner = prepare(tmp_path, jobs=True, compose=combined, minimum_shopping=True)
    pack = farm.state["inventory"]["items"]
    pack[:] = [item for item in pack if item["item_id"] != FISH]
    farm.catches = [(FISH, 1, 0), (OTHER_FISH, 0, 1), (FISH, 1, 0), (FISH, 1, 0)]
    if case == "mixed":
        farm.bin_items[FISH, 1] = 1
    prices = {seed: price for seed, price, _, _ in farm.offers.values()}
    native_call = farm.call
    pending = None
    breaks = {"farm_ship", "farm_settle"} if case != "no_surplus" else set()
    if case == "positive":
        breaks.add("farm_sleep")
    items = []

    async def call(tool, args):
        nonlocal pending, items
        if tool == "observe" and pending:
            pending = None
            raise ConnectionError("host disconnected after shipment receipt")
        if tool in {"fish_once", "farm_ship"}:
            farm.outing_day = farm.day
        if tool == "farm_sleep":
            items = [{"item_id": item, "quality": quality, "quantity": count, "amount": 110 * count}
                     for (item, quality), count in farm.bin_items.items()]
        reply = await native_call(tool, args)
        if tool == "farm_sleep" and case == "bad_wallet":
            farm.state["wallet"] -= 1
        if tool == "farm_details" and farm.state["menu"] == "ShippingMenu":
            reply["data"]["settlement_items"] = items
        if tool in breaks:
            breaks.remove(tool)
            if tool == "farm_ship":
                pending = tool
            else:
                raise ConnectionError("native effect completed before its receipt")
        return reply

    farm.call = call
    paused = 0
    for _ in range(4):
        loop = runner()
        result = await loop.run(plan)
        if result.get("reason") != "disconnected":
            break
        paused += 1
        assert read_fishing_income_progress(loop.records(), operation_id=OUTING)["fish_income"] is None

    assert paused == {"no_surplus": 0, "positive": 3}.get(case, 2)
    rows = loop.records()
    report = read_fishing_income_progress(rows, operation_id=OUTING)
    assert report["status"] == status and report["fish_income"] == expected
    assert report["attempted_casts"] == (2 if case == "no_surplus" else 3)
    if case == "bad_wallet":
        assert result["reason"] == "fishing_settlement_wallet_unverified" and result["game_date"] == date(3)
        assert [tool for day, tool, _ in farm.writes if day == 3] == ["farm_settle"]
        count = len(farm.writes)
        assert (await runner().run(plan))["reason"] == result["reason"]
        assert len(farm.writes) == count
        return
    assert result == {"status": "completed", "game_date": date(5)}
    assert Counter(day for day, tool, _ in farm.writes if tool == "farm_sleep") == {2: 1, 3: 1, 4: 1}
    assert Counter(day for day, tool, _ in farm.writes if tool == "farm_ship") == ({} if case == "no_surplus" else {2: 1})
    assert Counter(day for day, tool, _ in farm.writes if tool == "farm_settle") == ({} if case == "no_surplus" else {3: 1})
    assert Counter(day for day, tool, _ in farm.writes if tool == "fish_once") == {2: report["attempted_casts"], 3: 1}
    assert quantity(farm.state["inventory"]["items"], FISH) >= 1
    assert quantity(farm.state["inventory"]["items"], OTHER_FISH) == 1
    if case == "no_surplus":
        assert report["return_reason"] == "fishing_cast_budget_exhausted"
    else:
        payment = reconcile_fishing_settlement(rows, operation_id=OUTING)
        assert report["settlement_id"] == payment["settlement_id"]
        assert next(tool for day, tool, _ in farm.writes if day == 3) == "farm_settle"

    buys = [args for day, tool, args in farm.writes if day == 2 and tool == "shop_buy"]
    assert sorted((args["quantity"], args["expected_unit_price"]) for args in buys) == [(1, 60), (1, 60), (1, 80)]
    purchase = next(row["metadata"]["purchase_round"] for row in rows
                    if row["status"] == "intent" and row["evidence"]["tool"] == "shop_buy")
    assert purchase["minimum_mode"] == "buy" and purchase["budget"] == 200
    assert set(prices) == {args["seed_id"] for day, tool, args in farm.writes if day == 2 and tool == "farm_plant"}
    planted = [args["target"] for day, tool, args in farm.writes if day == 2 and tool == "farm_plant"]
    assert Counter(day for day, tool, args in farm.writes if tool == "farm_water" and args["target"] in planted) == {
        day: 3 for day in (2, 3, 4, 5)
    }
    day_two = [tool for day, tool, _ in farm.writes if day == 2]
    assert day_two.index("event_choose") < day_two.index("shop_buy") < day_two.index("farm_plant")
    last_plant = max(index for index, tool in enumerate(day_two) if tool == "farm_plant")
    first_cast = day_two.index("fish_once")
    assert last_plant < first_cast and day_two[:first_cast].count("farm_water") == 4
    assert [day for day, tool, args in farm.writes if tool == "farm_water" and args["target"] == OLD_CROP] == [2, 3, 4]
    assert [args["target"] for day, tool, args in farm.writes if day == 5 and tool == "farm_harvest"] == [OLD_CROP]

    count = len(farm.writes)
    assert (await runner().run(plan)) == result
    assert len(farm.writes) == count and read_fishing_income_progress(runner().records(), operation_id=OUTING) == report
