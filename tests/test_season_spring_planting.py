from collections import Counter
from copy import deepcopy

import pytest

from stardew_agent.season_loop import SeasonLoop, SeasonPaused, ref
from stardew_agent.season_spring_planting import decide_spring_planting

from test_season_farm_plots import BEAN, CAULIFLOWER, POTATO, farm, point, tile
from test_season_loop import World


BATCH = "purchased-spring-seeds"
DATE = "Spring 2, Year 1"
WANTED = {BEAN: 1, CAULIFLOWER: 1, POTATO: 1}
TRELLIS = point(3, 3)
FIELD = point(2, 2)
WATER = point(4, 2)
OLD_CROP = point(1, 3)


def scenario():
    state = World().state
    state.update(farm([
        tile(1, 2), tile(2, 2, tillable=True), tile(3, 2),
        tile(4, 2, kind="water", walkable=False, water_source=True),
        tile(3, 3, kind="soil", has_hoe_dirt=True, watered=False),
        tile(1, 1, tillable=True),
        tile(1, 3, kind="soil", has_hoe_dirt=True, watered=False, crop={"crop_id": CAULIFLOWER}),
        tile(4, 0, kind="water", walkable=False, water_source=True),
    ]))
    state["player"].update(farmer_id="Farmer", watering_can_water=1)
    state.update(game_date=DATE, menu=None, menu_state=None)
    state["inventory"]["items"] = [{"slot": i, "item_id": seed, "quantity": 1}
                                   for i, seed in enumerate(WANTED)]
    return state


def row_at(state, target):
    return next(row for row in state["tiles"] if ref(row) == ref(target))


def decide(state, records=(), wanted=WANTED):
    return decide_spring_planting(state, records, batch_id=BATCH, quantities=wanted)


def plant_records(state, *, status="observed", verified_by="observation"):
    plan = decide(state)
    row = {"operation_id": "plant-bean", "game_date": DATE, "save_id": state["save_key"],
           "farmer_id": state["player"]["farmer_id"], "metadata": plan.metadata}
    return [
        {**row, "status": "intent", "evidence": {"tool": plan.tool, "arguments": plan.arguments}},
        {**row, "status": status, "evidence": {"tool": plan.tool, "verified_by": verified_by}},
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [False, True])
async def test_one_batch_reuses_executor_verification_and_resume_without_planting_twice(tmp_path, disconnect):
    state = scenario()
    writes = []
    lost_reply = False

    async def call(tool, arguments):
        nonlocal lost_reply
        if tool == "observe":
            state["seq"] += 1
            return {"ok": True, "observation": deepcopy(state)}
        target = arguments["target"]
        writes.append((tool, target))
        row = row_at(state, target)
        if tool == "farm_till":
            assert row["crop"] is None and row["has_hoe_dirt"] is False
            row.update(has_hoe_dirt=True, watered=False, kind="soil")
        elif tool == "farm_plant":
            assert row["crop"] is None and row["has_hoe_dirt"] is True
            seed = arguments["seed_id"]
            item = next(item for item in state["inventory"]["items"] if item["item_id"] == seed)
            assert item["quantity"] == 1
            item["quantity"] -= 1
            row["crop"] = {"crop_id": seed.removeprefix("(O)"), "dead": False}
            if seed == BEAN:
                assert target == TRELLIS
                row["walkable"] = False
                if disconnect and not lost_reply:
                    lost_reply = True
                    raise ConnectionError("lost reply after native plant")
        elif tool == "farm_water":
            assert row["crop"] is not None and row["watered"] is False and target != OLD_CROP
            assert state["player"]["watering_can_water"] > 0
            state["player"]["watering_can_water"] -= 1
            row["watered"] = True
        elif tool == "farm_fill":
            assert target == WATER and state["player"]["watering_can_water"] == 0
            state["player"]["watering_can_water"] = 40
        else:
            pytest.fail(f"Unexpected tool {tool}")
        return {"status": "succeeded", "operation_id": arguments["operation_id"]}

    async def policy(observation, plan, records, read):
        return decide(observation, records)

    journal = tmp_path / "spring.sqlite"
    plan = {"source_text": "播浇购买的三种春种", "start_date": DATE, "end_date": DATE,
            "goals": [{"id": "plant_batch", "deadline": DATE, "priority": 1, "prerequisites": [],
                       "alternatives": [], "success": [{"metric": "spring_seed_plots_watered",
                                                         "operator": "eq", "value": 3}]}],
            "constraints": [], "unrecognized": []}
    loop = SeasonLoop(call, journal, run_id="planting", decide=policy, observe_interval=0)
    result = await loop.run(plan)
    if disconnect:
        assert result["reason"] == "disconnected"
        loop = SeasonLoop(call, journal, run_id="planting", decide=policy, observe_interval=0)
        result = await loop.run(plan)
    assert result == {"status": "completed", "game_date": DATE}
    assert Counter(tool for tool, _ in writes) == {"farm_till": 2, "farm_plant": 3, "farm_water": 3, "farm_fill": 1}
    assert sum(tool == "farm_plant" and target == TRELLIS for tool, target in writes) == 1
    assert row_at(state, OLD_CROP)["watered"] is False
    assert all(item["quantity"] == 0 for item in state["inventory"]["items"])
    assert all(row_at(state, target)["watered"] is True for tool, target in writes if tool == "farm_plant")


def test_rereads_tilled_plot_occupancy_and_stock_before_planting():
    state = scenario()
    wanted = {POTATO: 1}
    row_at(state, TRELLIS).update(has_hoe_dirt=False, watered=None, tillable=False)
    planned = decide(state, wanted=wanted)
    assert planned.tool == "farm_till"
    target = planned.arguments["target"]
    row_at(state, target).update(has_hoe_dirt=True, watered=False)
    assert decide(state, wanted=wanted).tool == "farm_plant"
    row_at(state, target)["crop"] = {"crop_id": POTATO}
    replacement = decide(state, wanted=wanted)
    assert replacement.tool == "farm_till" and replacement.arguments["target"] != target
    next(item for item in state["inventory"]["items"] if item["item_id"] == POTATO)["quantity"] = 0
    with pytest.raises(SeasonPaused, match="spring_seeds_unavailable"):
        decide(state, wanted=wanted)


@pytest.mark.parametrize(("change", "reason"), [
    ("unreachable", "spring_plot_unreachable"),
    ("wrong_crop", "spring_planted_plot_unverified"),
    ("missing_crop", "spring_planted_plot_unverified"),
    ("occupied", "spring_planted_plot_unverified"),
    ("stale", "spring_planted_plot_unverified"),
    ("unknown_water", "spring_plot_water_unknown"),
    ("pending", "spring_planting_action_pending"),
    ("receipt_only", "spring_planting_effect_unverified"),
])
def test_never_replants_when_the_original_target_loses_evidence(change, reason):
    state = scenario()
    records = plant_records(state)
    row = row_at(state, TRELLIS)
    row.update(crop={"crop_id": "473", "dead": False}, walkable=False)
    if change == "unreachable":
        row_at(state, FIELD)["walkable"] = False
    elif change == "wrong_crop":
        row["crop"] = {"crop_id": "474"}
    elif change == "missing_crop":
        row["crop"] = None
    elif change == "occupied":
        state["interactions"] = [{"kind": "chest", "target": TRELLIS}]
    elif change == "stale":
        row["same_frame"] = False
    elif change == "unknown_water":
        row["watered"] = None
    elif change == "pending":
        records.pop()
    elif change == "receipt_only":
        records[1]["evidence"]["verified_by"] = "receipt"
    with pytest.raises(SeasonPaused, match=reason):
        decide(state, records)


def test_blocked_till_replans_and_refill_requires_a_reachable_same_frame_shore():
    state = scenario()
    wanted = {POTATO: 1}
    row_at(state, TRELLIS).update(has_hoe_dirt=False, watered=None)
    first = decide(state, wanted=wanted)
    assert first.tool == "farm_till"
    blocked = {"status": "blocked", "operation_id": "blocked-till", "game_date": DATE,
               "save_id": state["save_key"], "farmer_id": state["player"]["farmer_id"],
               "metadata": first.metadata, "evidence": {"tool": first.tool, **first.arguments}}
    assert decide(state, [blocked], wanted=wanted).arguments["target"] != first.arguments["target"]
    state["player"]["watering_can_water"] = 0
    row_at(state, WATER)["same_frame"] = False
    with pytest.raises(SeasonPaused, match="water_source_not_observed"):
        decide(state, wanted=wanted)


def test_same_batch_cannot_change_quantities_or_save_identity():
    state = scenario()
    records = plant_records(state)
    with pytest.raises(SeasonPaused, match="spring_planting_batch_changed"):
        decide(state, records, wanted={**WANTED, BEAN: 2})
    state["save_key"] = "different-save"
    with pytest.raises(SeasonPaused, match="spring_planting_save_changed"):
        decide(state, records)


def test_cannot_till_with_unknown_seed_stock():
    state = scenario()
    state["inventory"]["items"][2]["quantity"] = None
    with pytest.raises(SeasonPaused, match="spring_seed_stock_unknown"):
        decide(state, wanted={POTATO: 1})


def test_planting_a_wet_tilled_plot_does_not_require_a_refill():
    state = scenario()
    row_at(state, TRELLIS)["watered"] = True
    state["player"]["watering_can_water"] = 0
    row_at(state, WATER)["same_frame"] = False
    planned = decide(state, wanted={BEAN: 1})
    assert planned.tool == "farm_plant" and planned.arguments["target"] == TRELLIS
