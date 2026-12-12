from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season.progress import summarize_progress
from stardew_agent.season_loop import SeasonLoop

from test_season_loop import World


DAY1, DAY2 = "Spring 1, Year 1", "Spring 2, Year 1"
METRIC = "spring_2_parsnip_tiles_watered"
ENTRY = {"map_id": "Farm", "x": 1, "y": 2}
BED = {"map_id": "FarmHouse", "x": 8, "y": 4}
GIFT = {**BED, "x": 7}
SEED = "(O)472"


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["dry", "repeat", "restart", "rain_actions", "rain_wet", "missing", "rain_during_action"])
async def test_spring2_all_fifteen_original_parsnips(tmp_path, case):
    count_actions = case not in {"rain_wet", "missing"}
    goal = {"priority": 1, "prerequisites": [], "alternatives": []}
    goals = [{**goal, "id": "plant", "deadline": DAY1,
              "success": [{"metric": "parsnip_tiles_planted", "operator": "eq", "value": 15}]}]
    if count_actions:
        goals.append({**goal, "id": "water", "deadline": DAY2,
                      "success": [{"metric": METRIC, "operator": "eq", "value": 15}]})
    plan = SeasonPlan.model_validate({
        "source_text": "春1种15格防风草，春2浇完这15格" if count_actions else "春1种15格防风草，春2保持原格湿润",
        "goals": goals, "start_date": DAY1, "end_date": DAY2, "constraints": [], "unrecognized": [],
    })
    world = World()
    state = world.state
    targets = [{**ENTRY, "x": x} for x in range(2, 17)]
    fields = [{**target, "same_frame": True, "in_bounds": True, "tillable": True, "walkable": True,
               "has_hoe_dirt": False, "crop": None, "watered": None} for target in targets]
    state["player"].update(BED)
    state.update(map_id="FarmHouse", tiles=[], exits=[{"available": True, "destination": ENTRY}],
                 interactions=[{"id": "starter_gift:7:4", "kind": "starter_gift", "available": True, "target": GIFT}])
    writes = []

    async def call(tool, args):
        if tool == "observe":
            payload = await world.call(tool, args)
            if case == "missing" and state["game_date"] == DAY2 and state["map_id"] == "Farm":
                payload["observation"]["tiles"].pop()
            return payload
        if tool == "farm_details":
            return {"ok": True, "day": 0, "data": {"bed": BED}}
        target = args.get("target")
        receipt = {"status": "succeeded", "operation_id": args["operation_id"]}
        if tool == "interact":
            assert args["target"] == GIFT
            state["interactions"] = []
            state["inventory"]["items"] = [{"slot": 0, "item_id": SEED, "quantity": 15}]
        elif tool == "travel_to":
            state["player"].update(target)
            on_farm = target == ENTRY
            state.update(map_id=target["map_id"], tiles=fields if on_farm else [],
                         exits=[{"available": True, "destination": BED if on_farm else ENTRY}])
        elif tool == "farm_sleep":
            assert all(tile["crop"] is not None for tile in fields)
            state.update(game_date=DAY2, game_time=600)
            for tile in fields:
                tile["watered"] = case in {"rain_actions", "rain_wet", "missing"}
        else:
            tile = next(tile for coordinate, tile in zip(targets, fields) if coordinate == target)
            if tool == "farm_till":
                tile.update(has_hoe_dirt=True, watered=False)
            elif tool == "farm_plant":
                state["inventory"]["items"][0]["quantity"] -= 1
                tile["crop"] = {"crop_id": SEED, "dead": False}
            elif tool == "farm_water":
                assert tile["watered"] is False
                if state["game_date"] == DAY2:
                    writes.append(deepcopy(args))
                    if case == "rain_during_action":
                        for field in fields:
                            field["watered"] = True
                        return {**receipt, "reason": "already_satisfied"}
                    if case == "repeat" and len(writes) == 2:
                        fields[0]["watered"] = False
                tile["watered"] = True
                state["player"]["watering_can_water"] -= 1
                if case == "restart" and len(writes) == 7:
                    raise ConnectionError("reply lost after watering the seventh tile")
            else:
                pytest.fail(f"unexpected action {tool}")
        return receipt

    path = tmp_path / "spring.sqlite"
    loop = SeasonLoop(call, path, run_id="spring-water", observe_interval=0)
    result = await loop.run(plan)
    if case == "restart":
        assert result["status"] == "paused" and result["reason"] == "disconnected"
        assert len(writes) == 7
        loop = SeasonLoop(call, path, run_id="spring-water", observe_interval=0)
        result = await loop.run(plan)

    records = loop.records()
    credited = [row["evidence"]["metrics"][METRIC] for row in records if row["status"] == "verified"
                and METRIC in row["evidence"].get("metrics", {})]
    if case in {"rain_actions", "rain_during_action", "missing"}:
        assert result["status"] == "paused"
        assert result["reason"] == ("parsnip_tiles_not_observed" if case == "missing" else "spring_2_watering_not_observed")
        assert not credited and not any(row["status"] == "completed" for row in records)
        assert len(writes) == int(case == "rain_during_action")
        if case == "rain_during_action":
            matching = [row for row in records if row["operation_id"] == writes[0]["operation_id"]]
            assert [row["status"] for row in matching] == ["intent", "receipt", "observed"]
        return
    assert result == {"status": "completed", "game_date": DAY2}
    assert all(tile["watered"] is True for tile in fields)
    assert len(writes) == (16 if case == "repeat" else 15 if count_actions else 0)
    if not count_actions:
        assert not credited
        return
    assert all(any(args["target"] == target for args in writes) for target in targets)
    assert credited == [*range(1, 16), *([15] if case == "repeat" else [])]
    assert len({args["operation_id"] for args in writes}) == len(writes)
    summary = summarize_progress(plan, records, run_id="spring-water", save_id="save", farmer_id="farmer", game_date=DAY2)
    assert next(goal for goal in summary["goals"] if goal["id"] == "water")["status"] == "achieved"
