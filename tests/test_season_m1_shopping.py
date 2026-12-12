from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_m1_shopping import make_m1_shopping_decider


POTATO = "(O)475"
SPRING_2 = "Spring 2, Year 1"
FARM = {"map_id": "Farm", "x": 58, "y": 18}
BUS = {"map_id": "BusStop", "x": 0, "y": 23}
SHOP = {"map_id": "SeedShop", "x": 6, "y": 29}


def make_plan(*, targets=None, deadline=SPRING_2, explicit_null=False):
    def goal(goal_id, metric, value, due):
        return {"id": goal_id, "deadline": due, "priority": 1, "prerequisites": [], "alternatives": [],
                "success": [{"metric": metric, "operator": "gte", "value": value}]}

    fields = {"source_text": "春 2 先浇水，再采购", "start_date": None, "end_date": None, "constraints": [],
              "unrecognized": [], "goals": [goal("water", "spring_2_parsnip_tiles_watered", 1, SPRING_2),
                                            goal("buy", "potato_seeds_in_backpack", 2, deadline)]}
    if targets is not None:
        fields["shopping"] = {"targets": targets, "budget": 120, "reserve_gold": 350, "goal_id": "buy"}
    elif explicit_null:
        fields["shopping"] = None
    return SeasonPlan.model_validate(fields)


def farm_state(*, watered=False):
    return {"save_key": "save", "game_date": SPRING_2, "map_id": "Farm", "wallet": 500,
            "player": {"farmer_id": "farmer", **FARM, "watering_can_water": 5},
            "inventory": {"items": [], "capacity": 12}, "menu": None,
            "tiles": [{**FARM, "same_frame": True, "in_bounds": True,
                       "crop": {"crop_id": "(O)472"}, "watered": watered}],
            "exits": [{"destination": BUS, "available": True}]}


def crop_records(*, watered=False):
    return [
        {"status": "intent", "operation_id": "plant", "game_date": "Spring 1, Year 1",
         "evidence": {"tool": "farm_plant", "arguments": {"target": FARM}}},
        {"status": "verified", "operation_id": "plant", "evidence": {"tool": "farm_plant"}},
    ] + ([
        {"status": "intent", "operation_id": "water", "game_date": SPRING_2,
         "evidence": {"tool": "farm_water", "arguments": {"target": FARM}}},
        {"status": "receipt", "operation_id": "water", "evidence": {"receipt": {"status": "succeeded"}}},
        {"status": "verified", "operation_id": "water", "game_date": SPRING_2,
         "evidence": {"tool": "farm_water", "verified_by": "observation", "after": farm_state(watered=True),
                      "metrics": {"spring_2_parsnip_tiles_watered": 1}}},
    ] if watered else [])


async def no_read(name, args):
    pytest.fail(f"unexpected read: {name}")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_waters_before_shopping_and_resumes_its_phase_at_the_closed_gate():
    policy = make_m1_shopping_decider("spring-run")
    plan = make_plan(targets={POTATO: 2})
    action = await policy(farm_state(), plan, crop_records(), no_read)
    assert action.tool == "farm_water"

    records = crop_records(watered=True)
    outbound = await policy(farm_state(watered=True), plan, records, no_read)
    assert (outbound.tool, outbound.arguments) == ("travel_to", {"target": BUS})
    records.append({"status": "observed", "operation_id": "outbound", "metadata": outbound.metadata,
                    "run_id": "spring-run", "save_id": "save", "farmer_id": "farmer", "game_date": SPRING_2,
                    "evidence": {"tool": "travel_to"}})
    at_gate = farm_state(watered=True)
    at_gate.update(map_id="Town", tiles=[], exits=[{"destination": SHOP, "available": False}])

    resumed = make_m1_shopping_decider("spring-run")
    with pytest.raises(SeasonPaused, match="purchase_shop_closed"):
        await resumed(at_gate, plan, deepcopy(records), no_read)

    at_gate["exits"][0]["available"] = True
    entering = await resumed(at_gate, plan, deepcopy(records), no_read)
    assert (entering.tool, entering.arguments) == ("travel_to", {"target": SHOP})
    assert entering.metadata == outbound.metadata

    inside = deepcopy(at_gate)
    inside.update(map_id="SeedShop", interactions=[{"id": "counter:8:17", "kind": "counter", "available": True}],
                  menu="ShopMenu", menu_state={"id": "shop", "kind": "shop", "object_id": "counter:8:17",
                  "shop": {"currency": 0, "balance": 500, "entries": [
                      {"id": "quote", "item_id": POTATO, "price": 60, "quality": 0, "stock": 20,
                       "available": True, "supported": True},
                  ]}})
    purchase = await resumed(inside, plan, records, no_read)
    assert purchase.tool == "shop_buy" and purchase.arguments["quantity"] == 2
    assert purchase.goal_id == "buy"
    assert purchase.metadata["purchase_round"]["operation_id"] == outbound.metadata["m1_shopping"]


@pytest.mark.anyio
@pytest.mark.parametrize("explicit_null", [False, True], ids=["legacy", "explicit-null"])
async def test_legacy_or_unspecified_purchase_keeps_m1_decisions(explicit_null):
    policy = make_m1_shopping_decider("spring-run")
    plan = make_plan(explicit_null=explicit_null)

    assert (await policy(farm_state(), plan, crop_records(), no_read)).tool == "farm_water"
    assert await policy(farm_state(watered=True), plan, crop_records(watered=True), no_read) is None


@pytest.mark.anyio
async def test_deadline_and_run_identifier_are_taken_from_the_selected_shopping_goal():
    state = farm_state(watered=True)
    records = crop_records(watered=True)
    past_due = make_plan(targets={POTATO: 2}, deadline="Spring 1, Year 1")
    with pytest.raises(SeasonPaused, match="purchase_deadline_passed"):
        await make_m1_shopping_decider("spring-run")(state, past_due, records, no_read)
    no_deadline = make_plan(targets={POTATO: 2})
    no_deadline.goals[1].deadline = None
    with pytest.raises(SeasonPaused, match="shopping_deadline_missing"):
        await make_m1_shopping_decider("spring-run")(state, no_deadline, records, no_read)

    plan = make_plan(targets={POTATO: 2})
    first = await make_m1_shopping_decider("spring-run")(state, plan, records, no_read)
    other = await make_m1_shopping_decider("other-run")(state, plan, records, no_read)
    assert first.metadata != other.metadata

    plan.shopping.goal_id = "unknown"
    with pytest.raises(SeasonPaused, match="shopping_goal_missing"):
        await make_m1_shopping_decider("spring-run")(state, plan, records, no_read)
