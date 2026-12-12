import json
import sqlite3
from collections import Counter
from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SPRING_5, SPRING_5_HARVEST_METRIC, SeasonGoal
from stardew_agent.season_loop import SeasonLoop, SeasonPaused, ref
from stardew_agent.season_m2_farm import _purchased_water
from stardew_agent.season_m2_host import make_m2_farm_decider
from stardew_agent.season_purchased_crops import purchased_crop_targets

from test_season_farm_plots import BEAN, CAULIFLOWER, POTATO, point, tile
from test_season_purchased_crops import ENTRIES, departed
from test_season_spring_planting import OLD_CROP, row_at, scenario


PLANTING = "purchased_spring_crops_planted_and_watered"


def add_goal(plan, goal_id, metric, deadline, value=True):
    plan.goals.append(SeasonGoal.model_validate({
        "id": goal_id, "deadline": deadline, "priority": 1, "prerequisites": [], "alternatives": [],
        "success": [{"metric": metric, "operator": "eq", "value": value}],
    }))


async def no_action(state, plan, records, read):
    return None


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["explicit", "inventory_only", "false_marker", "no_shopping"])
async def test_only_explicit_purchased_crop_goal_uses_the_purchase_return(case):
    town, plan, records = departed()
    plan.source_text = "购买春种后播种浇水"
    add_goal(plan, "harvest", SPRING_5_HARVEST_METRIC, SPRING_5)
    if case != "inventory_only":
        add_goal(plan, "grow", PLANTING, town["game_date"], case != "false_marker")
    if case == "no_shopping":
        plan.shopping = None
    records[0]["evidence"]["goals"] = plan.model_dump(mode="json")

    action = await make_m2_farm_decider(no_action)(town, plan, deepcopy(records), no_action)
    assert action.tool == "travel_to" and action.arguments["target"]["map_id"] == "BusStop"
    if case == "explicit":
        assert action.metadata == {"spring_purchase_return": "r:shopping:purchase"}
    else:
        assert action.metadata == {"m2_farm_phase": "return"}


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["explicit", "inventory_only", "lost_return", "lost_plant", "lost_water", "rain", "changed_crop", "distant"])
async def test_purchased_crop_phase_resumes_and_then_cares_for_original_parsnip_until_spring5(tmp_path, case):
    town, plan, records = departed()
    day_two = town["game_date"]
    plan.source_text = "购买春种后播种浇水，并照料第一批防风草至春五"
    add_goal(plan, "harvest", SPRING_5_HARVEST_METRIC, SPRING_5)
    if case != "inventory_only":
        add_goal(plan, "grow", PLANTING, day_two)
    records[0]["evidence"]["goals"] = plan.model_dump(mode="json")
    original = {**records[0], "operation_id": "spring1-parsnip"}
    records[1:1] = [
        {**original, "status": "intent",
         "evidence": {"tool": "farm_plant", "arguments": {"target": OLD_CROP, "seed_id": "(O)472"}}},
        {**original, "status": "observed", "evidence": {"tool": "farm_plant", "verified_by": "observation"}},
    ]

    if case == "distant":
        # Keep the 16 early preflight targets full after the original parsnip.
        for index in range(15):
            till = {**records[0], "operation_id": f"old-till:{index}"}
            records[3:3] = [
                {**till, "status": "intent",
                 "evidence": {"tool": "farm_till", "arguments": {"target": point(20 + index, 0)}}},
                {**till, "status": "observed", "evidence": {"tool": "farm_till", "verified_by": "observation"}},
            ]

    state = deepcopy(town)
    state.update(game_time=900, tiles=[], menu=None, menu_state=None, interactions=[])
    state["player"]["watering_can_water"] = 20 if case == "distant" else 10
    pack = state["inventory"]["items"]
    for slot, item in enumerate(pack):
        item["slot"] = slot
    farm = scenario()
    row_at(farm, OLD_CROP).update(crop={"crop_id": "472", "dead": False, "fully_grown": False}, watered=True)
    row_at(farm, point(2, 1)).update(tile(2, 1, tillable=True))
    fields = farm["tiles"]
    house, bed = point(2, 4, "FarmHouse"), point(3, 4, "FarmHouse")
    entries = {**ENTRIES, "FarmHouse": house}
    routes = {"Town": "BusStop", "BusStop": "Farm", "Farm": "FarmHouse", "FarmHouse": "Farm"}
    actions = []
    opening_calls = []
    interrupted = False
    changed = set()
    day = 2

    async def m1(observation, plan, records, read):
        opening_calls.append(observation["map_id"])
        assert observation["map_id"] == "Town", "shopping policy ran again after handing off"
        return None

    async def call(tool, args):
        nonlocal day, interrupted
        if tool == "observe":
            state["seq"] += 1
            snapshot = deepcopy(state)
            if case == "distant" and day > 2 and snapshot["map_id"] == "Farm":
                player = snapshot["player"]
                requested = {ref(target) for target in args.get("targets", ())}
                snapshot["tiles"] = [row for row in snapshot["tiles"] if ref(row) in requested
                                     or max(abs(row[axis] - player[axis]) for axis in ("x", "y")) <= 1]
            return {"ok": True, "observation": snapshot}
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            return {"ok": True, "data": {"bed": bed}, "day": day - 1}

        actions.append((day, tool, deepcopy(args)))
        target = args["target"]
        if tool == "travel_to":
            old = state["map_id"]
            destination = routes[old]
            assert target == entries[destination]
            state["player"].update(target)
            state.update(map_id=destination, exits=[{
                "available": True, "target": point(0, 0, destination), "destination": entries[routes[destination]],
            }], tiles=fields if destination == "Farm" else [])
            if case == "lost_return" and old == "Town" and not interrupted:
                interrupted = True
                raise ConnectionError("return arrived before the reply")
        elif tool == "farm_sleep":
            assert state["map_id"] == "FarmHouse" and target == bed and 2 <= day < 5
            assert all(row["watered"] is True for row in fields if row.get("crop") and not row["crop"].get("dead")
                       and (row["x"], row["y"]) not in changed)
            assert row_at(farm, OLD_CROP)["watered"] is True
            day += 1
            if case == "distant" and day == 3:
                entries["Farm"] = point(8, 8)
                state["exits"][0]["destination"] = entries["Farm"]
            state.update(game_date=f"Spring {day}, Year 1", game_time=600)
            for row in fields:
                if row.get("crop"):
                    row["watered"] = case == "rain" and day == 4
                    if case == "changed_crop" and day == 4:
                        if row["crop"]["crop_id"] == BEAN:
                            row["crop"]["dead"] = True
                        elif row["crop"]["crop_id"] == CAULIFLOWER:
                            row["crop"] = {"crop_id": "472", "dead": False}
                        else:
                            continue
                        changed.add((row["x"], row["y"]))
            row_at(farm, OLD_CROP)["crop"]["fully_grown"] = day == 5
        elif tool == "move_to":
            assert case == "distant" and state["map_id"] == "Farm"
            state["player"].update(target)
        else:
            assert state["map_id"] == "Farm"
            field = row_at(farm, target)
            if tool == "farm_till":
                assert field["crop"] is None
                field.update(kind="soil", has_hoe_dirt=True, watered=False)
            elif tool == "farm_plant":
                assert day == 2 and target != OLD_CROP and field["crop"] is None
                seed = args["seed_id"]
                next(item for item in pack if item["item_id"] == seed and item["quantity"])["quantity"] -= 1
                field["crop"] = {"crop_id": seed, "dead": False}
                field["walkable"] = seed != BEAN
                if case == "lost_plant" and not interrupted:
                    interrupted = True
                    raise ConnectionError("plant took effect before the reply")
            elif tool == "farm_water":
                assert field["crop"] is not None and field["watered"] is False
                field["watered"] = True
                state["player"]["watering_can_water"] -= 1
                if case == "lost_water" and day == 3 and target != OLD_CROP and not interrupted:
                    interrupted = True
                    raise ConnectionError("purchased crop became wet before the reply")
            elif tool == "farm_fill":
                assert field.get("water_source") and state["player"]["watering_can_water"] == 0
                state["player"]["watering_can_water"] = 15
            elif tool == "farm_harvest":
                assert day == 5 and target == OLD_CROP and field["crop"]["fully_grown"]
                field["crop"] = None
                pack.append({"item_id": "(O)24", "quality": 0, "quantity": 1, "slot": len(pack)})
            else:
                pytest.fail(f"unexpected write {tool}")
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    path = tmp_path / "m2.sqlite"
    loop = SeasonLoop(call, path, run_id="r", decide=make_m2_farm_decider(m1), observe_interval=0)
    with sqlite3.connect(path) as db:
        db.executemany("INSERT INTO journal (record) VALUES (?)", [(json.dumps(row),) for row in records])
    result = await loop.run(plan)
    if case.startswith("lost_"):
        assert result["reason"] == "disconnected"
        loop = SeasonLoop(call, path, run_id="r", decide=make_m2_farm_decider(m1), observe_interval=0)
        result = await loop.run(plan)

    assert result == {"status": "completed", "game_date": SPRING_5}
    assert opening_calls == ["Town"]
    if case == "distant":
        assert any(day == 3 and tool == "move_to" for day, tool, _ in actions)
    assert [day for day, tool, args in actions if tool == "farm_water" and args["target"] == OLD_CROP] == ([3] if case == "rain" else [3, 4])
    assert [args["target"] for _, tool, args in actions if tool == "farm_harvest"] == [OLD_CROP]
    plants = [(day, args) for day, tool, args in actions if tool == "farm_plant"]
    if case == "inventory_only":
        assert not plants
        assert {item["item_id"]: item["quantity"] for item in pack if item["item_id"] != "(O)24"} == {
            BEAN: 1, CAULIFLOWER: 1, POTATO: 2,
        }
        return
    assert Counter(args["seed_id"] for _, args in plants) == {BEAN: 1, CAULIFLOWER: 1, POTATO: 2}
    assert len({(args["target"]["x"], args["target"]["y"]) for _, args in plants}) == len(plants)
    assert all(day == 2 for day, _ in plants)
    assert Counter((day, args["target"]["x"], args["target"]["y"])
                   for day, tool, args in actions if tool == "farm_water" and args["target"] != OLD_CROP) == Counter(
        (day, args["target"]["x"], args["target"]["y"]) for day in (2, 3, 4, 5) for _, args in plants
        if not (day == 4 and case == "rain")
        and (day < 4 or (args["target"]["x"], args["target"]["y"]) not in changed)
    )
    followup = [row for row in loop.records() if row.get("metadata", {}).get("m2_farm_phase") == "purchased_care"]
    assert followup and all(row["goal_id"] is None for row in followup)

    evidence = [row for row in loop.records() if row.get("goal_id") == "grow" and row["status"] == "verified"]
    assert Counter(row["evidence"]["tool"] for row in evidence) >= Counter(farm_plant=4, farm_water=4)
    assert all(row["evidence"]["verified_by"] == "observation" for row in evidence)

@pytest.mark.parametrize("case", ["verified", "save", "farmer", "run", "batch", "receipt", "goal", "seed"])
def test_later_care_requires_scoped_observed_sowing(case):
    state, plan, records = departed()
    add_goal(plan, "grow", PLANTING, state["game_date"])
    spot = point(2, 1)
    sowed = {**records[0], "game_date": state["game_date"], "goal_id": "grow", "operation_id": "planted",
             "metadata": {"spring_planting_batch": "r:shopping:purchase:purchased-crops"}}
    intent = {**sowed, "status": "intent", "evidence": {"tool": "farm_plant", "arguments": {
        "target": spot, "seed_id": "(O)472" if case == "seed" else BEAN,
    }}}
    outcome = {**sowed, "status": "verified", "evidence": {
        "tool": "farm_plant", "verified_by": "receipt" if case == "receipt" else "observation",
    }}
    if case in {"save", "farmer", "run", "goal"}:
        field = {"save": "save_id", "farmer": "farmer_id", "run": "run_id", "goal": "goal_id"}[case]
        outcome[field] = "other"
    if case == "batch":
        intent["metadata"] = {"spring_planting_batch": "different"}
    state["game_date"] = "Spring 4, Year 1"
    targets = purchased_crop_targets(state, plan, [*records, intent, outcome])
    assert targets == ({ref(spot): BEAN} if case == "verified" else {})


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["dry", "wet", "stale", "missing"])
async def test_later_care_reobserves_planted_tiles_outside_radius(case):
    pulled = []
    state, _, _ = departed()
    state.update(map_id="Farm", tiles=[], game_date="Spring 4, Year 1")
    state["player"]["watering_can_water"] = 3
    spot, stand = point(8, 8), point(8, 7)
    crop = tile(8, 8, crop={"crop_id": BEAN, "dead": False}, watered=case == "wet")

    async def read(tool, args):
        assert tool == "observe"
        pulled.append(args)
        after = {**state, "seq": state["seq"] + (0 if case == "stale" else len(pulled)), "tiles": []}
        if len(pulled) == 1:
            assert args == {"targets": [spot]}
            if case != "missing":
                after["tiles"] = [crop]
        else:
            assert case == "dry" and stand in args["targets"]
            after["tiles"] = [tile(8, 7)]
        return {"observation": after}

    if case in {"stale", "missing"}:
        with pytest.raises(SeasonPaused, match="stale_observation" if case == "stale" else "spring_purchased_crop_not_observed"):
            await _purchased_water(state, {ref(spot): BEAN}, [], read)
    else:
        action = await _purchased_water(state, {ref(spot): BEAN}, [], read)
        if case == "wet":
            assert action is None
        else:
            assert action.tool == "move_to" and action.arguments == {"target": stand}
            state["player"].update(stand)
            state["tiles"] = [crop]
            action = await _purchased_water(state, {ref(spot): BEAN}, [], read)
            assert action.tool == "farm_water" and action.arguments == {"target": spot}
    assert len(pulled) == (2 if case == "dry" else 1)
