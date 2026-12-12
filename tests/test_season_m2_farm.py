from collections import Counter
from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonLoop, quantity, ref, tile_at
from stardew_agent.season_m2_farm import decide_m2_farm

from test_season_loop import World


DATES = {day: f"Spring {day}, Year 1" for day in range(1, 6)}
BED = {"map_id": "FarmHouse", "x": 8, "y": 4}
GIFT = {**BED, "x": 7}
ENTRY = {"map_id": "Farm", "x": 2, "y": 2}
ORIGINALS = [{**ENTRY, "x": x, "y": y} for x, y in ((3, 2), (3, 3), (4, 2))]
OTHER = {**ENTRY, "x": 3, "y": 4}
SOURCE = {**ENTRY, "y": 1}
SEED, PARSNIP = "(O)472", "(O)24"


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["harvest", "restart", "dropped", "wrong_item", "missing_tile", "immature"])
async def test_m2_tends_original_tiles_until_spring5_and_verifies_harvest(tmp_path, case):
    def goal(goal_id, day, metric):
        return {"id": goal_id, "deadline": DATES[day], "priority": day, "prerequisites": [], "alternatives": [],
                "success": [{"metric": metric, "operator": "eq", "value": 3}]}

    plan = SeasonPlan.model_validate({
        "source_text": "春1种三格防风草，春2浇水，继续照料原格到春5并收获", "start_date": DATES[1],
        "end_date": DATES[5], "goals": [goal("plant", 1, "parsnip_tiles_planted"),
                                      goal("water", 2, "spring_2_parsnip_tiles_watered")],
        "constraints": [], "unrecognized": [],
    })
    state = World().state
    fields = [{**target, "same_frame": True, "in_bounds": True, "tillable": True, "walkable": True,
               "has_hoe_dirt": False, "crop": None, "watered": None} for target in ORIGINALS]
    growth = {ref(target): 0 for target in ORIGINALS}
    other = {**fields[0], **OTHER, "tillable": False, "has_hoe_dirt": True, "watered": False,
             "crop": {"crop_id": SEED, "dead": False, "fully_grown": True}}
    water = {**SOURCE, "water_source": True, "same_frame": True, "in_bounds": True, "tillable": False}
    pack = [{"slot": 1, "item_id": PARSNIP, "quantity": 2, "quality": 0}]
    state["inventory"]["items"] = pack
    state["player"].update(BED, watering_can_water=6)
    state.update(map_id="FarmHouse", exits=[{"available": True, "destination": ENTRY}],
                 interactions=[{"id": "starter_gift:7:4", "kind": "starter_gift", "available": True, "target": GIFT}])
    writes = []
    day = 1
    disconnected = False

    async def call(tool, args):
        nonlocal day, disconnected
        if tool == "observe":
            state["seq"] += 1
            snapshot = deepcopy(state)
            if state["map_id"] == "Farm":
                farm_tiles = fields + [water] + ([other] if day >= 3 else [])
                if case == "missing_tile" and day == 4:
                    farm_tiles = farm_tiles[1:]
                requested = [ref(target) for target in args.get("targets", [])]
                snapshot["tiles"] = deepcopy([tile for tile in farm_tiles
                                               if day == 1 or tile is fields[0] or ref(tile) in requested
                                               or tile in (other, water)])
            else:
                snapshot["tiles"] = []
            return {"ok": True, "observation": snapshot}
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            return {"ok": True, "day": day - 1, "menu_id": "shipping" if state["menu"] else None,
                    "data": {"bed": BED, "settlement_ready": True}}
        writes.append((day, tool, deepcopy(args)))
        if tool == "interact":
            assert args["target"] == GIFT
            state["interactions"] = []
            pack.append({"slot": 0, "item_id": SEED, "quantity": 15})
        elif tool == "travel_to":
            target = args["target"]
            state["player"].update(target)
            state.update(map_id=target["map_id"], exits=[{"available": True,
                         "destination": BED if target == ENTRY else ENTRY}])
        elif tool == "farm_sleep":
            assert state["map_id"] == "FarmHouse" and args["target"] == BED and args["day"] == day - 1 and day < 5
            for tile in fields:
                assert tile["watered"] is True
                growth[ref(tile)] += 1
                tile["crop"]["fully_grown"] = growth[ref(tile)] == 4 and not (tile is fields[-1] and case == "immature")
                tile["watered"] = day + 1 == 3
            day += 1
            state.update(game_date=DATES[day], game_time=600, menu="ShippingMenu", menu_state={"id": "shipping"})
        elif tool == "farm_settle":
            assert state["menu"] == "ShippingMenu" and args["day"] == day - 1 and args["menu_id"] == "shipping"
            state.update(menu=None, menu_state=None)
        elif tool == "farm_fill":
            assert args["target"] == SOURCE
            state["player"]["watering_can_water"] = 40
        else:
            tile = next(tile for tile in fields if ref(tile) == ref(args["target"]))
            if tool == "farm_till":
                tile.update(has_hoe_dirt=True, watered=False)
            elif tool == "farm_plant":
                next(item for item in pack if item["item_id"] == SEED)["quantity"] -= 1
                tile["crop"] = {"crop_id": SEED, "dead": False, "fully_grown": False}
            elif tool == "farm_water":
                assert tile["watered"] is False
                tile["watered"] = True
                state["player"]["watering_can_water"] -= 1
            elif tool == "farm_harvest":
                assert state["map_id"] == "Farm" and day == 5 and tile["crop"]["fully_grown"] is True
                tile["crop"] = None
                if case != "dropped":
                    pack.append({"slot": len(pack), "item_id": "(O)188" if case == "wrong_item" else PARSNIP,
                                 "quantity": 1, "quality": 2})
                if case == "restart" and not disconnected:
                    disconnected = True
                    raise ConnectionError("lost the first harvest reply after it reached the backpack")
            else:
                pytest.fail(f"unexpected action {tool}")
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    journal = tmp_path / "m2.sqlite"
    loop = SeasonLoop(call, journal, run_id="m2", decide=decide_m2_farm, observe_interval=0)
    result = await loop.run(plan)
    if case == "restart":
        assert result["status"] == "paused" and result["reason"] == "disconnected"
        loop = SeasonLoop(call, journal, run_id="m2", decide=decide_m2_farm, observe_interval=0)
        result = await loop.run(plan)

    counts = Counter((date, tool) for date, tool, _ in writes)
    assert [counts[date, "farm_water"] for date in (1, 2, 3)] == [3, 3, 0]
    assert other["crop"]["fully_grown"] is True
    rows = loop.records()
    if case == "missing_tile":
        assert result["reason"] == "m2_original_parsnips_not_observed" and day == 4
        assert counts[4, "farm_sleep"] == counts[4, "farm_water"] == 0
        return
    assert [counts[date, "farm_sleep"] for date in range(1, 6)] == [1, 1, 1, 1, 0]
    assert [counts[date, "farm_settle"] for date in range(2, 6)] == [1, 1, 1, 1]
    assert counts[4, "farm_fill"] == 1 and counts[4, "farm_water"] == 3
    assert all(written_day == 5 for written_day, tool, _ in writes if tool == "farm_harvest")
    if case in {"dropped", "wrong_item"}:
        assert result["status"] == "paused" and result["reason"] == "effect_unverified"
        assert counts[5, "farm_harvest"] == 1 and quantity(pack, PARSNIP) == 2
        assert not any(row["status"] == "observed" and row["evidence"].get("tool") == "farm_harvest" for row in rows)
        return
    if case == "immature":
        assert result["status"] == "paused" and result["reason"] == "parsnip_harvest_not_ready"
        assert counts[5, "farm_harvest"] == 2 and quantity(pack, PARSNIP) == 4
        return
    assert result == {"status": "completed", "game_date": DATES[5]}
    harvests = [args for _, tool, args in writes if tool == "farm_harvest"]
    assert len(harvests) == 3 and {ref(args["target"]) for args in harvests} == {ref(target) for target in ORIGINALS}
    assert quantity(pack, PARSNIP) == 5
    for arg, total in zip(harvests, (3, 4, 5)):
        intent, = (row for row in rows if row["status"] == "intent" and row["operation_id"] == arg["operation_id"])
        outcome, = (row for row in rows if row["status"] == "observed" and row["operation_id"] == arg["operation_id"])
        before, after = intent["evidence"]["before"], outcome["evidence"]["after"]
        assert outcome["evidence"]["verified_by"] == "observation"
        assert tile_at(before, arg["target"])["crop"]["fully_grown"] is True
        assert tile_at(after, arg["target"])["crop"] is None
        assert quantity(before["inventory"]["items"], PARSNIP) == total - 1
        assert quantity(after["inventory"]["items"], PARSNIP) == total
