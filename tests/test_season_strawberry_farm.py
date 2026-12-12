from copy import deepcopy

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_strawberry_farm import decide_strawberry_planting, prepare_strawberry_farm

from test_season_farm_plots import point, tile
from test_season_loop import World

DAY = "Spring 13, Year 1"
SEED = "(O)745"
ENTRY = point(1, 1)
OPTIONS = {"round_id": "egg-market", "return_entry": ENTRY, "prepare_by": 900, "return_by": 2200, "finish_by": 2340}


def pack(item_id, amount=1):
    return {"item_id": item_id, "quantity": amount, "quality": 0}


def farm(*, tilled=True, wet=False):
    state = World().state
    state.update(game_date=DAY, game_time=630, tiles=[], interactions=[
        {"kind": "chest", "target": point(4, 3), "approach": point(4, 2)},
    ], exits=[{"target": point(1, 3), "approach": point(1, 2), "available": True}])
    state["player"].update(ENTRY, energy=40, watering_can_water=10)
    state["inventory"]["items"] = [pack("(T)Hoe"), pack("(T)WateringCan"), pack(SEED, 2)]
    for y in range(1, 5):
        for x in range(1, 6):
            intended = y == 2
            state["tiles"].append(tile(x, y, has_hoe_dirt=tilled and intended, tillable=not tilled and intended,
                                       watered=wet if tilled and intended else None))
    grid(state, point(5, 2))["crop"] = {"crop_id": "(O)472", "dead": False}
    grid(state, point(4, 3)).update(kind="obstacle", route_passable=False)
    started = {"status": "started", "run_id": "spring", "save_id": state["save_key"],
               "farmer_id": state["player"]["farmer_id"], "game_date": DAY}
    return state, [started]


def grid(state, target):
    return next(tile for tile in state["tiles"] if all(tile[axis] == target[axis] for axis in ("map_id", "x", "y")))


def prepare(state, records, **params):
    return prepare_strawberry_farm(state, records, **(OPTIONS | params))


def purchase(state, records, *, count=1, mode="verified"):
    menu = {"id": "egg", "shop": {"currency": 0, "entries": [{"id": "strawberries", "item_id": SEED}]}}
    before = deepcopy(state)
    before.update(game_time=1100, menu="ShopMenu", menu_state=menu, map_id="Town", seq=3,
                  special={"festival": {"id": "festival_spring13"}})
    args = {"operation_id": "egg-buy", "session_id": before["session_id"], "control_epoch": before["control_epoch"],
            "offer_id": "strawberries", "menu_id": "egg", "quantity": count, "expected_unit_price": 100}
    after = deepcopy(before)
    stack(after)["quantity"] += count
    after["wallet"] -= count * 100
    after["seq"] += 1
    common = {**records[0], "operation_id": "egg-buy"}
    records.append({**common, "status": "intent", "evidence": {"tool": "shop_buy", "before": before, "arguments": args}})
    if mode != "no_receipt":
        records.append({**common, "status": "receipt", "evidence": {"receipt": {
            "operation_id": "egg-buy", "session_id": before["session_id"], "control_epoch": before["control_epoch"],
            "status": "succeeded", "reason": "purchased", "after": {"quantity": count},
        }}})
    records.append({**common, "status": "verified", "evidence": {
        "tool": "shop_buy", "verified_by": "observation", "after": after,
    }})
    if mode == "wrong_delta":
        after["wallet"] += 10
    if mode == "wrong_scope":
        before["save_key"] = after["save_key"] = "other"
    state.update(game_time=2200, seq=5)
    stack(state)["quantity"] += count


def stack(state):
    return next(item for item in state["inventory"]["items"] if item["item_id"] == SEED)


def enact(state, records, action):
    target = action.arguments["target"]
    row = {**records[0], "operation_id": f"farm:{len(records)}", "metadata": action.metadata}
    records.append({**row, "status": "intent", "evidence": {"tool": action.tool, "arguments": action.arguments}})
    if action.tool == "move_to":
        state["player"].update(target)
    elif action.tool == "farm_plant":
        assert action.arguments["seed_id"] == SEED and grid(state, target)["crop"] is None
        grid(state, target)["crop"] = {"crop_id": SEED, "dead": False}
        stack(state)["quantity"] -= 1
    elif action.tool == "farm_water":
        assert grid(state, target)["crop"]["crop_id"] == SEED
        grid(state, target)["watered"] = True
    else:
        assert action.tool == "farm_till" and grid(state, target)["crop"] is None
        grid(state, target).update(has_hoe_dirt=True, watered=False, tillable=False)
    records.append({**row, "status": "observed", "evidence": {
        "tool": action.tool, "verified_by": "observation",
    }})


def test_capacity_follows_time_water_energy_and_preserves_existing_fields():
    state, records = farm()
    action, manifest = prepare(state, records)
    assert action is None and manifest["capacity"] == 2
    assert set(plot["x"] for plot in manifest["plots"]) == {2, 3}
    assert prepare(state, records, finish_by=2220)[1]["capacity"] == 0
    state["player"]["watering_can_water"] = 1
    assert prepare(state, records)[1]["capacity"] == 1
    state["player"]["energy"] = 1
    assert prepare(state, records)[1]["capacity"] == 0
    state["player"]["energy"] = 40
    state["inventory"]["items"].remove(pack("(T)WateringCan"))
    assert prepare(state, records)[1]["capacity"] == 0
    for x in (2, 3):
        grid(state, point(x, 2))["watered"] = True
    assert prepare(state, records)[1]["capacity"] == 2


def test_preparation_rechecks_actual_tilling_and_stops_before_departure():
    state, records = farm(tilled=False)
    action, manifest = prepare(state, records)
    assert action.tool == "move_to" and not manifest["plots"]
    enact(state, records, action)
    action, manifest = prepare(state, records)
    assert action.tool == "farm_till" and not manifest["plots"]
    enact(state, records, action)
    state["game_time"] = 900
    action, manifest = prepare(state, records)
    assert action is None and manifest["plots"] == [point(2, 2)]

    state, records = farm(tilled=False)
    state["inventory"]["items"].remove(pack("(T)Hoe"))
    assert prepare(state, records)[1]["capacity"] == 0
    state["inventory"]["items"].append(pack("(T)Hoe"))
    state["player"]["energy"] = 2
    assert prepare(state, records)[1]["capacity"] == 0


def test_purchase_only_uses_ready_plots_and_preserves_old_seeds():
    state, records = farm()
    _, prepared = prepare(state, records)
    purchase(state, records, count=2)
    actions = []
    for _ in range(12):
        action = decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy")
        if action is None:
            break
        if action.tool != "move_to":
            actions.append((action.tool, action.arguments["target"]))
        enact(state, records, action)
    else:
        pytest.fail("planting did not finish")
    assert [tool for tool, _ in actions] == ["farm_plant", "farm_water"] * 2
    assert {tuple(target.values()) for _, target in actions} == {tuple(target.values()) for target in prepared["plots"]}
    assert stack(state)["quantity"] == 2
    assert grid(state, point(5, 2))["crop"]["crop_id"] == "(O)472"


@pytest.mark.parametrize("mode", ["no_receipt", "wrong_delta", "wrong_scope"])
def test_purchase_must_have_verified_money_and_seed_effect(mode):
    state, records = farm()
    _, prepared = prepare(state, records)
    purchase(state, records, mode=mode)
    with pytest.raises(SeasonPaused, match="strawberry_purchase_unverified"):
        decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy")


@pytest.mark.parametrize("case", ["occupied", "late", "empty_can", "missing_tile", "unreachable"])
def test_return_pauses_without_planting_when_capacity_is_lost(case):
    state, records = farm()
    _, prepared = prepare(state, records, finish_by=2230)
    assert prepared["capacity"] == 1
    purchase(state, records)
    target = prepared["plots"][0]
    if case == "occupied":
        grid(state, target)["crop"] = {"crop_id": "(O)472", "dead": False}
    elif case == "late":
        # Even only planting and watering from the adjacent stance ends at the cutoff.
        state["player"].update(point(target["x"], target["y"] - 1))
        state["game_time"] = 2210
    elif case == "empty_can":
        state["player"]["watering_can_water"] = 0
    elif case == "missing_tile":
        state["tiles"].remove(grid(state, target))
    else:
        grid(state, target)["route_passable"] = False
        for xy in (point(2, 1), point(1, 2), point(2, 3), point(3, 2)):
            grid(state, xy)["route_passable"] = False
    with pytest.raises(SeasonPaused, match="strawberry_planting_capacity_shortfall"):
        decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy")


def test_pending_intent_and_oversized_purchase_do_not_generate_new_actions():
    state, records = farm(wet=True)
    _, prepared = prepare(state, records)
    purchase(state, records, count=3)
    with pytest.raises(SeasonPaused, match="strawberry_purchase_exceeds_prepared_capacity"):
        decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy")

    state, records = farm(wet=True)
    _, prepared = prepare(state, records)
    purchase(state, records)
    action = decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy")
    if action.tool == "move_to":
        enact(state, records, action)
        action = decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy")
    assert action.tool == "farm_plant"
    enact(state, records, action)
    proof = records.pop()
    with pytest.raises(SeasonPaused, match="spring_planting_action_pending"):
        decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy")
    records.append(proof)
    assert decide_strawberry_planting(state, records, prepared=prepared, purchase_operation_id="egg-buy") is None


def test_manifest_is_scoped_to_observed_session_save_day_and_farmer():
    state, records = farm()
    _, prepared = prepare(state, records)
    purchase(state, records)
    other = deepcopy(state)
    other["save_key"] = "elsewhere"
    with pytest.raises(SeasonPaused, match="strawberry_farm_journal_unverified"):
        decide_strawberry_planting(other, records, prepared=prepared, purchase_operation_id="egg-buy")
    other = deepcopy(state)
    other["session_id"] = "reloaded"
    with pytest.raises(SeasonPaused, match="strawberry_farm_manifest_changed"):
        decide_strawberry_planting(other, records, prepared=prepared, purchase_operation_id="egg-buy")
    other = deepcopy(state)
    other["game_date"] = "Spring 14, Year 1"
    with pytest.raises(SeasonPaused, match="strawberry_farm_wrong_location_or_date"):
        decide_strawberry_planting(other, records, prepared=prepared, purchase_operation_id="egg-buy")
