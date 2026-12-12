import json
import sqlite3
from collections import Counter
from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SPRING_5, SPRING_5_HARVEST_METRIC, SeasonGoal
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_m2_host import make_m2_farm_decider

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
@pytest.mark.parametrize("case", ["explicit", "inventory_only", "lost_return", "lost_plant"])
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

    state = deepcopy(town)
    state.update(game_time=900, tiles=[], menu=None, menu_state=None, interactions=[])
    state["player"]["watering_can_water"] = 10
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
    day = 2

    async def m1(observation, plan, records, read):
        opening_calls.append(observation["map_id"])
        assert observation["map_id"] == "Town", "shopping policy ran again after handing off"
        return None

    async def call(tool, args):
        nonlocal day, interrupted
        if tool == "observe":
            state["seq"] += 1
            return {"ok": True, "observation": deepcopy(state)}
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
            assert row_at(farm, OLD_CROP)["watered"] is True
            day += 1
            state.update(game_date=f"Spring {day}, Year 1", game_time=600)
            for row in fields:
                if row.get("crop"):
                    row["watered"] = False
            row_at(farm, OLD_CROP)["crop"]["fully_grown"] = day == 5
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
    assert [day for day, tool, args in actions if tool == "farm_water" and args["target"] == OLD_CROP] == [3, 4]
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
    assert {tuple(args["target"][axis] for axis in ("x", "y"))
            for _, tool, args in actions if tool == "farm_water" and args["target"] != OLD_CROP} == {
        tuple(args["target"][axis] for axis in ("x", "y")) for _, args in plants
    }
    evidence = [row for row in loop.records() if row.get("goal_id") == "grow" and row["status"] == "verified"]
    assert Counter(row["evidence"]["tool"] for row in evidence) >= Counter(farm_plant=4, farm_water=4)
    assert all(row["evidence"]["verified_by"] == "observation" for row in evidence)
