import json
import sqlite3
from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan, SpringShopping
from stardew_agent.season_loop import SeasonLoop, SeasonPaused, quantity
from stardew_agent.season_spring_harvest import MARKER, spring_crop_harvest_evidence
from stardew_agent.season_strawberry_care import make_strawberry_care_decider, strawberry_harvest_progress
from stardew_agent.season_strawberry_farm import decide_strawberry_planting

from test_season_farm_plots import POTATO, point
from test_season_m2_purchased_crops import PLANTING, add_goal
from test_season_strawberry_farm import SEED, enact, farm, grid, pack, prepare, purchase

PRODUCE = "(O)400"
ORIGINAL = point(5, 2)
UNSCOPED = point(5, 1)


def date(day):
    return f"Spring {day}, Year 1"


def fixture(*, count=2, planted_limit=None):
    state, records = farm(wet=True)
    records[0].update(mode="synthetic", operation_id=None, goal_id=None)
    _, manifest = prepare(state, records)
    purchase(state, records, count=count)
    for _ in range(10):
        action = decide_strawberry_planting(state, records, prepared=manifest, purchase_operation_id="egg-buy")
        if action is None:
            break
        before = deepcopy(state)
        enact(state, records, action)
        state["seq"] += 1
        records[-2]["evidence"].update(before=before, ref=f"test#{len(records) - 1}")
        records[-1]["evidence"].update(after=deepcopy(state), ref=f"test#{len(records)}")
        if action.tool == "farm_plant" and planted_limit is not None:
            planted_limit -= 1
            if planted_limit == 0:
                break
    else:
        pytest.fail("seed routine did not finish")
    records[0]["game_date"] = date(1)
    state["game_date"] = date(14)
    state["game_time"] = 600
    state["inventory"]["items"].append(pack(PRODUCE, 8))
    # Different bridge session on a later day; the Spring 13 evidence remains scoped.
    state.update(session_id="after-reload", seq=1)
    for tile in manifest["plots"]:
        crop = grid(state, tile)["crop"]
        if crop:
            crop["fully_grown"] = False
    grid(state, UNSCOPED).update(crop={"crop_id": SEED, "dead": False, "fully_grown": True}, watered=False)
    plan = SeasonPlan.model_validate({"source_text": "春末照料草莓", "start_date": date(1), "end_date": date(28),
                                      "goals": [], "constraints": [], "unrecognized": ["春末日程由宿主安排"]})
    records[0]["evidence"] = {"goals": plan.model_dump(mode="json")}
    return state, plan, records, manifest


async def no_reads(tool, args):
    pytest.fail(f"unexpected read {tool} {args}")


def results(state, records, manifest):
    return strawberry_harvest_progress(state, records, prepared=manifest, purchase_operation_id="egg-buy")


def harvested(state, records, action, *, effect="valid"):
    operation = f"round:{len(records)}"
    before = deepcopy(state)
    target = action.arguments["target"]
    row = {**records[0], "operation_id": operation, "game_date": state["game_date"],
           "metadata": action.metadata, "goal_id": None, "status": "intent"}
    intent = {**row, "evidence": {"before": before, "tool": "farm_harvest",
                                "arguments": {**action.arguments, "operation_id": operation}, "ref": operation}}
    records.append(intent)
    state["seq"] += 1
    if effect != "still_mature":
        grid(state, UNSCOPED if effect == "wrong_plot" else target)["crop"]["fully_grown"] = False
    if effect != "no_gain":
        state["inventory"]["items"].append(pack(PRODUCE))
    proof = spring_crop_harvest_evidence(intent, state)
    if proof:
        records.append({**row, "status": "observed", "evidence": {
            "ref": f"{operation}:after", "tool": "farm_harvest", "verified_by": "observation",
            "after": deepcopy(state), **proof,
        }})
    return proof


@pytest.mark.anyio
@pytest.mark.parametrize("wet", [True, False], ids=["rain", "dry"])
async def test_daily_care_uses_bound_plants_and_current_wetness(wet):
    state, plan, records, manifest = fixture(count=1)
    target = manifest["plots"][0]
    grid(state, target)["watered"] = wet
    decide = make_strawberry_care_decider(prepared=manifest, purchase_operation_id="egg-buy")
    action = await decide(state, plan, records, no_reads)
    if wet:
        assert action is None
    else:
        assert action.tool == "farm_water" and action.arguments == {"target": target}
    assert grid(state, UNSCOPED)["crop"]["fully_grown"] is True
    assert results(state, records, manifest)["quantity"] == 0


@pytest.mark.anyio
async def test_purchased_quantity_alone_does_not_authorize_an_unsown_plot():
    state, plan, records, manifest = fixture(planted_limit=1)
    planted, unplanted = manifest["plots"]
    grid(state, unplanted).update(crop={"crop_id": SEED, "dead": False, "fully_grown": True}, watered=False)
    decide = make_strawberry_care_decider(prepared=manifest, purchase_operation_id="egg-buy")
    assert await decide(state, plan, records, no_reads) is None
    assert results(state, records, manifest)["plots"] == [{"target": planted, "rounds": 0}]


@pytest.mark.anyio
@pytest.mark.parametrize("crop", [None, {"crop_id": POTATO, "dead": False, "fully_grown": True}])
async def test_changed_strawberry_plot_pauses_without_tending_replacement(crop):
    state, plan, records, manifest = fixture(count=1)
    grid(state, manifest["plots"][0])["crop"] = crop
    decide = make_strawberry_care_decider(prepared=manifest, purchase_operation_id="egg-buy")
    with pytest.raises(SeasonPaused, match="strawberry_care_plot_changed"):
        await decide(state, plan, records, no_reads)


@pytest.mark.anyio
async def test_two_rounds_follow_actual_readiness_and_keep_old_stock_out_of_progress():
    state, plan, records, manifest = fixture()
    decide = make_strawberry_care_decider(prepared=manifest, purchase_operation_id="egg-buy")
    for day, targets, complete in [(18, manifest["plots"][:1], 0), (20, manifest["plots"][1:], 1),
                                   (23, manifest["plots"], 2)]:
        state["game_date"] = date(day)
        for target in targets:
            grid(state, target)["crop"]["fully_grown"] = True
        for target in targets:
            action = await decide(state, plan, records, no_reads)
            assert action.tool == "farm_harvest" and action.arguments == {"target": target}
            assert harvested(state, records, action)[MARKER] == {"seed_id": SEED, "item_id": PRODUCE, "quantity": 1}
        assert await decide(state, plan, records, no_reads) is None
        assert results(state, records, manifest)["rounds"] == complete
    state["game_date"] = date(28)
    for target in manifest["plots"]:
        grid(state, target)["crop"]["fully_grown"] = True
    assert await decide(state, plan, records, no_reads) is None
    assert results(state, records, manifest)["quantity"] == 4
    assert quantity(state["inventory"]["items"], PRODUCE) == 12


@pytest.mark.anyio
@pytest.mark.parametrize("effect", ["no_gain", "wrong_plot", "still_mature"])
async def test_bag_or_wrong_plot_alone_never_settles_harvest(effect):
    state, plan, records, manifest = fixture(count=1)
    grid(state, manifest["plots"][0])["crop"]["fully_grown"] = True
    decide = make_strawberry_care_decider(prepared=manifest, purchase_operation_id="egg-buy")
    action = await decide(state, plan, records, no_reads)
    assert harvested(state, records, action, effect=effect) is None
    with pytest.raises(SeasonPaused, match="spring_crop_harvest_pending"):
        await decide(state, plan, records, no_reads)


@pytest.mark.anyio
async def test_same_day_second_ready_and_unverified_planting_are_blocked():
    state, plan, records, manifest = fixture(count=1)
    target = manifest["plots"][0]
    grid(state, target)["crop"]["fully_grown"] = True
    decide = make_strawberry_care_decider(prepared=manifest, purchase_operation_id="egg-buy")
    action = await decide(state, plan, records, no_reads)
    planted = next(row for row in records if row["status"] == "observed" and row["evidence"]["tool"] == "farm_plant")
    corrupt = deepcopy(records)
    row = next(row for row in corrupt if row["operation_id"] == planted["operation_id"] and row["status"] == "observed")
    grid(row["evidence"]["after"], target)["crop"] = None
    with pytest.raises(SeasonPaused, match="strawberry_planting_effect_unverified"):
        await decide(state, plan, corrupt, no_reads)
    assert harvested(state, records, action)
    grid(state, target)["crop"]["fully_grown"] = True
    with pytest.raises(SeasonPaused, match="spring_crop_harvest_state_changed"):
        await decide(state, plan, records, no_reads)


@pytest.mark.anyio
async def test_spring_two_crop_continues_in_late_spring_with_or_without_strawberries():
    state, plan, records, manifest = fixture(count=1)
    scope = records[0]
    plan.shopping = SpringShopping(goal_id="old_stock", targets={POTATO: 1}, budget=100, reserve_gold=0)
    add_goal(plan, "old_stock", "shopping_targets_met", date(2))
    add_goal(plan, "old_planting", PLANTING, date(2))
    common = {**scope, "operation_id": "old-potato", "goal_id": "old_planting", "game_date": date(2),
              "metadata": {"spring_planting_batch": f"{scope['run_id']}:shopping:old_stock:purchased-crops"}}
    records[1:1] = [
        {**common, "status": "intent", "evidence": {"tool": "farm_plant", "arguments": {"target": ORIGINAL, "seed_id": POTATO}}},
        {**common, "status": "verified", "evidence": {"tool": "farm_plant", "verified_by": "observation"}},
    ]
    grid(state, ORIGINAL).update(
        crop={"crop_id": POTATO, "dead": False, "fully_grown": False}, watered=False, has_hoe_dirt=True,
    )
    for options in ({}, {"prepared": manifest, "purchase_operation_id": "egg-buy"}):
        decide = make_strawberry_care_decider(**options)
        action = await decide(state, plan, records, no_reads)
        assert action.tool == "farm_water" and action.arguments == {"target": ORIGINAL}


@pytest.mark.anyio
@pytest.mark.parametrize("received", [True, False])
async def test_actual_season_loop_reconciles_lost_harvest_once(tmp_path, received):
    state, plan, records, manifest = fixture(count=1)
    target = manifest["plots"][0]
    grid(state, target)["crop"]["fully_grown"] = True
    operations = []

    async def call(tool, args):
        if tool == "observe":
            state["seq"] += 1
            return {"ok": True, "observation": deepcopy(state)}
        assert tool == "farm_harvest" and args["target"] == target
        operations.append(args["operation_id"])
        grid(state, target)["crop"]["fully_grown"] = False
        if received:
            state["inventory"]["items"].append(pack(PRODUCE))
        raise ConnectionError("native harvest outcome reached the farm before disconnect")

    journal = tmp_path / "run.sqlite"
    decide = make_strawberry_care_decider(prepared=manifest, purchase_operation_id="egg-buy")

    def host():
        return SeasonLoop(call, journal, run_id=records[0]["run_id"], decide=decide, observe_interval=0)

    with sqlite3.connect(host().path) as db:
        db.executemany("INSERT INTO journal(record) VALUES (?)", [(json.dumps(row),) for row in records])
    initial = host()
    initial._append(records, state, "resumed", after=state)
    assert (await initial.run(plan))["reason"] == "disconnected"
    resume = host()
    result = await resume.run(plan)
    assert len(operations) == 1
    if received:
        assert result["status"] == "completed"
        assert results(state, resume.records(), manifest)["quantity"] == 1
    else:
        assert result["reason"] == "effect_unverified" and result["operation_id"] == operations[0]
