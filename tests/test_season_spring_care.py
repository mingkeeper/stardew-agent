from copy import deepcopy

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_spring_care import decide_spring_crop_day

from test_season_farm_plots import BEAN, CAULIFLOWER, POTATO, point, tile
from test_season_m2_purchased_crops import PLANTING, add_goal
from test_season_purchased_crops import departed


DAY = "Spring 9, Year 1"
HANDOFF = "spring_crop_harvest"
BEAN_TILE, CAULIFLOWER_TILE, POTATO_TILE = (point(x, 2) for x in (2, 3, 4))
OUTSIDE = point(1, 2)
CROPS = [(BEAN_TILE, BEAN, "(O)188"), (CAULIFLOWER_TILE, CAULIFLOWER, "(O)190"), (POTATO_TILE, POTATO, "(O)192")]


def crop_field(target, seed, *, mature=False, wet=False):
    return tile(target["x"], target["y"], crop={"crop_id": seed, "fully_grown": mature, "dead": False},
                has_hoe_dirt=True, watered=wet, kind="soil")


def context(*, explicit=True, mature=False, wet=False):
    state, plan, records = departed()
    planting_date = state["game_date"]
    plan.end_date = "Spring 12, Year 1"
    if explicit:
        add_goal(plan, "grow", PLANTING, planting_date)
    records[0]["evidence"]["goals"] = plan.model_dump(mode="json")
    state.update(map_id="Farm", game_date=DAY, menu=None, menu_state=None)
    state["player"].update(point(1, 1), watering_can_water=3)
    state["inventory"]["items"] = []
    state["tiles"] = [crop_field(target, seed, mature=mature, wet=wet) for target, seed, _ in CROPS]
    state["tiles"].append(crop_field(OUTSIDE, BEAN, mature=True))
    for index, (target, seed, _) in enumerate(CROPS):
        recorded = {
            **records[0], "operation_id": f"plant:{index}", "goal_id": "grow", "game_date": planting_date,
            "metadata": {"spring_planting_batch": "r:shopping:purchase:purchased-crops"},
        }
        records.extend([
            {**recorded, "status": "intent", "evidence": {
                "tool": "farm_plant", "arguments": {"target": target, "seed_id": seed},
            }},
            {**recorded, "status": "verified", "evidence": {"tool": "farm_plant", "verified_by": "observation"}},
        ])
    return state, plan, records


async def unexpected_read(tool, args):
    pytest.fail(f"unexpected read {tool} {args}")


def record_intent(state, records, action, operation):
    intent = {
        **records[0], "game_date": state["game_date"], "operation_id": operation, "status": "intent",
        "metadata": action.metadata, "goal_id": action.goal_id, "evidence": {
            "tool": action.tool, "arguments": {**action.arguments, "operation_id": operation}, "before": deepcopy(state),
        },
    }
    records.append(intent)
    return intent


def record_verified(state, records, intent, proof):
    records.append({
        **intent, "status": "observed", "evidence": {
            "tool": "farm_harvest", "verified_by": "observation", HANDOFF: proof, "after": deepcopy(state),
        },
    })


@pytest.mark.anyio
@pytest.mark.parametrize("rain", [False, True])
async def test_single_day_tends_only_immature_sown_crops_and_hands_back(rain):
    state, plan, records = context(wet=rain)
    state["tiles"][1]["crop"] = {"crop_id": "(O)472", "fully_grown": False, "dead": False}
    state["tiles"][2]["crop"]["dead"] = True
    action = await decide_spring_crop_day(state, plan, records, unexpected_read)
    if rain:
        assert action is None
    else:
        assert action.tool == "farm_water" and action.arguments == {"target": BEAN_TILE}
        state["tiles"][0]["watered"] = True
        assert await decide_spring_crop_day(state, plan, records, unexpected_read) is None
    assert state["game_date"] == DAY


@pytest.mark.anyio
async def test_harvest_matches_each_seed_and_keeps_the_green_bean_for_regrowth():
    state, plan, records = context(mature=True, wet=True)
    for index, (target, seed, produce) in enumerate(CROPS):
        action = await decide_spring_crop_day(state, plan, records, unexpected_read)
        assert action.tool == "farm_harvest" and action.arguments == {"target": target}
        assert action.metadata == {HANDOFF: {"seed_id": seed, "item_id": produce}}
        intent = record_intent(state, records, action, f"harvest:{index}")
        if seed == BEAN:
            state["tiles"][index]["crop"]["fully_grown"] = False
        else:
            state["tiles"][index]["crop"] = None
        state["inventory"]["items"].append({"item_id": produce, "quantity": index + 1})
        record_verified(state, records, intent, {**action.metadata[HANDOFF], "quantity": index + 1})
    assert await decide_spring_crop_day(state, plan, records, unexpected_read) is None
    assert state["tiles"][0]["crop"]["crop_id"] == BEAN
    assert state["tiles"][-1]["crop"]["fully_grown"] is True


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["pending", "receipt_only", "zero_net", "wrong_product", "wrong_tile", "foreign_run"])
async def test_recovery_requires_observation_proof_for_the_same_operation(fault):
    state, plan, records = context()
    state["tiles"][0]["crop"]["fully_grown"] = True
    action = await decide_spring_crop_day(state, plan, records, unexpected_read)
    intent = record_intent(state, records, action, "interrupted-harvest")
    state["tiles"][0]["crop"]["fully_grown"] = False
    if fault != "pending":
        proof = {**action.metadata[HANDOFF], "quantity": 0 if fault == "zero_net" else 1}
        if fault == "wrong_product":
            proof["item_id"] = "(O)192"
        if fault == "wrong_tile":
            intent["evidence"]["arguments"]["target"] = OUTSIDE
        record_verified(state, records, intent, proof)
        if fault == "receipt_only":
            records[-1]["evidence"]["verified_by"] = "receipt"
        if fault == "foreign_run":
            records[-1]["run_id"] = "other"

    reason = "spring_crop_harvest_pending" if fault in {"pending", "foreign_run"} else "spring_crop_harvest_unverified"
    with pytest.raises(SeasonPaused, match=reason):
        await decide_spring_crop_day(state, plan, deepcopy(records), unexpected_read)


@pytest.mark.anyio
async def test_verified_resume_waters_regrowth_and_allows_only_a_later_harvest():
    state, plan, records = context(wet=True)
    bean = state["tiles"][0]
    bean["crop"]["fully_grown"] = True
    action = await decide_spring_crop_day(state, plan, records, unexpected_read)
    intent = record_intent(state, records, action, "bean-round-one")
    bean["crop"]["fully_grown"] = False
    bean["watered"] = False
    state["inventory"]["items"].append({"item_id": "(O)188", "quantity": 1})
    record_verified(state, records, intent, {**action.metadata[HANDOFF], "quantity": 1})
    resumed = await decide_spring_crop_day(deepcopy(state), plan, deepcopy(records), unexpected_read)
    assert resumed.tool == "farm_water" and resumed.arguments == {"target": BEAN_TILE}
    bean["watered"] = True
    assert await decide_spring_crop_day(state, plan, records, unexpected_read) is None
    bean["crop"]["fully_grown"] = True
    with pytest.raises(SeasonPaused, match="spring_crop_harvest_state_changed"):
        await decide_spring_crop_day(state, plan, records, unexpected_read)
    state["game_date"] = "Spring 12, Year 1"
    regrown = await decide_spring_crop_day(state, plan, records, unexpected_read)
    assert regrown == action


@pytest.mark.anyio
@pytest.mark.parametrize(("field", "reason"), [
    ("fully_grown", "spring_crop_maturity_unknown"),
    ("dead", "spring_crop_maturity_unknown"),
    ("crop_id", "spring_crop_identity_unknown"),
])
async def test_uncertain_crop_never_counts_as_done(field, reason):
    state, plan, records = context()
    state["tiles"][0]["crop"][field] = None
    with pytest.raises(SeasonPaused, match=reason):
        await decide_spring_crop_day(state, plan, records, unexpected_read)


@pytest.mark.anyio
async def test_old_plan_hands_back_without_work_and_spring13_is_outside():
    state, plan, records = context(explicit=False, mature=True)
    assert await decide_spring_crop_day(state, plan, records, unexpected_read) is None
    state["game_date"] = "Spring 13, Year 1"
    with pytest.raises(SeasonPaused, match="spring_crop_day_outside_schedule"):
        await decide_spring_crop_day(state, plan, records, unexpected_read)


@pytest.mark.anyio
async def test_distant_harvest_approaches_verified_adjacent_stand_first():
    state, plan, records = context(wet=True)
    bean = state["tiles"].pop(0)
    bean["crop"]["fully_grown"] = True
    origin = deepcopy(state)
    stand = tile(2, 1, route_passable=True)
    reads = []

    async def read(tool, args):
        assert tool == "observe"
        reads.append(args)
        fields = [bean] if len(reads) == 1 else [stand]
        return {"observation": {**origin, "tiles": fields, "seq": origin["seq"] + len(reads)}}

    action = await decide_spring_crop_day(state, plan, records, read)
    assert action.tool == "move_to" and action.arguments == {"target": point(2, 1)}
    assert reads[0]["targets"] == [BEAN_TILE]
    state["player"].update(point(2, 1))
    state["tiles"].append(bean)
    action = await decide_spring_crop_day(state, plan, records, unexpected_read)
    assert action.tool == "farm_harvest" and action.arguments == {"target": BEAN_TILE}
