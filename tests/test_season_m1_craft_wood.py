from copy import deepcopy

import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop, _chest_craft_evidence, _wood_accounting

from test_season_loop import GOALS, TILE, World


WOOD = "(O)388"
CHEST = "(BC)130"


@pytest.mark.anyio
@pytest.mark.parametrize("case", [
    "same_window", "before_consumption", "restart", "legacy", "gap", "evicted", "farmer", "epoch", "mixed_source",
    "no_source", "wrong_target", "wrong_consumption", "wrong_ingredient_count", "missing_chest", "wrong_balance",
    "missing_ledger", "no_receipt",
])
async def test_chest_craft_conserves_wood_across_native_pickup_and_restart(tmp_path, case):
    world = World()
    world.state["tiles"][0]["obstacle"] = "tree"
    world.state["pickups"] = []
    ledger = {"dropped_through": 52, "events": []}
    if case != "legacy":
        world.state["wood_pickups"] = ledger
    wood = {"item_id": WOOD, "quantity": 52, "slot": 0, "quality": 0}
    world.state["inventory"]["items"] = [wood]
    source = {}
    disconnected = False

    async def call(tool, args):
        nonlocal disconnected
        if tool == "observe":
            if case == "restart" and len(world.writes) == 2 and not disconnected:
                disconnected = True
                raise ConnectionError("lost connection after craft receipt")
            return await world.call(tool, args)
        received = await world.call(tool, args)
        received.update(session_id=args["session_id"], control_epoch=args["control_epoch"])
        if tool == "farm_clear":
            # Trees can drop wood while the obstacle is still standing.
            source.update(source_operation_id=args["operation_id"], source_target=TILE, origin="tree")
            wood["quantity"] = 53
            ledger["events"].append({"event_id": 53, "drop_id": "batch", "farmer_id": "farmer",
                                     "item_id": WOOD, "quality": 0, "quantity": 1, **source})
            received.update(status="partial", reason="obstacle_remains", target=TILE)
            return received
        assert tool == "farm_craft"
        wood["quantity"] = 3 if case == "legacy" else 4
        if case != "missing_chest":
            world.state["inventory"]["items"].append({"item_id": CHEST, "quantity": 1, "slot": 1, "quality": 0})
        ledger["events"].append({**ledger["events"][0], "event_id": 54})
        received.update(before={"ingredients": {"388": 53}}, after={
            "recipe": "Chest", "cooking": False, "consumed": {"388": 50}, "item_id": CHEST, "gained": 1,
        })
        event = ledger["events"][-1]
        if case == "before_consumption":
            received["before"]["ingredients"]["388"] = 54
        elif case == "gap":
            event["event_id"] = 55
        elif case == "evicted":
            ledger.update(dropped_through=54, events=[])
        elif case == "farmer":
            event["farmer_id"] = "different-farmer"
        elif case == "epoch":
            world.state["control_epoch"] = 1
        elif case == "mixed_source":
            event["quantity"] = 1
            ledger["events"].append({**event, "event_id": 55, "source_operation_id": "different-clear"})
            wood["quantity"] = 5
        elif case == "no_source":
            event.pop("source_operation_id")
        elif case == "wrong_target":
            event["source_target"] = {**TILE, "x": 9}
        elif case == "wrong_consumption":
            received["after"]["consumed"]["388"] = 49
        elif case == "wrong_ingredient_count":
            received["before"]["ingredients"]["388"] = 52
        elif case == "wrong_balance":
            wood["quantity"] = 5
        elif case == "missing_ledger":
            world.state.pop("wood_pickups")
        elif case == "no_receipt":
            raise ConnectionError("lost craft receipt")
        return received

    async def decide(state, plan, records, read):
        if not world.writes:
            return PlannedAction("wood", "farm_clear", {"target": TILE, "obstacle": "tree"})
        if len(world.writes) == 1:
            return PlannedAction("chest", "farm_craft", {"recipe": "Chest", "cooking": False}, "wood_chests_crafted")

    def host():
        return SeasonLoop(call, tmp_path / "craft.sqlite", run_id="craft", decide=decide, observe_interval=0)

    result = await host().run(GOALS)
    if case in {"restart", "no_receipt"}:
        assert result["reason"] == "disconnected"
        result = await host().run(GOALS)
    rows = host().records()
    if case not in {"same_window", "before_consumption", "restart", "legacy"}:
        assert result["reason"] == ("control_changed" if case == "epoch" else "effect_unverified")
        assert result["operation_id"] == world.writes[-1][1]["operation_id"]
        assert not any(row["evidence"].get("tool") == "farm_craft" and row["status"] == "verified" for row in rows)
    else:
        assert result["status"] == "completed"
        verified, = (row["evidence"] for row in rows if row["status"] == "verified"
                     and row["evidence"]["tool"] == "farm_craft")
        assert verified["metrics"] == {"wood_chests_crafted": 1}
        assert verified.get("craft_wood_pickup") == (None if case == "legacy" else {
            **source, "drop_id": "batch", "event_ids": [54], "quantity": 1,
        })
        assert (await host().run(GOALS))["status"] == "completed"
        assert host().records() == rows
        if case != "legacy":
            craft = next(row for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == "farm_craft")
            receipt = next(row["evidence"]["receipt"] for row in rows if row["operation_id"] == craft["operation_id"]
                           and row["status"] == "receipt")
            assert _chest_craft_evidence(rows, craft, verified["after"], receipt) is None
            placed = deepcopy(verified["after"])
            placed["seq"] += 2
            placed["menu_state"] = {"container": {"target": TILE, "items": []}}
            placed["inventory"]["items"].pop()
            placement = {**craft, "evidence": {"metric": "wood_chests_placed", "arguments": {"target": TILE}}}
            accounting = _wood_accounting([*rows, placement], placed)
            assert (accounting["wood_picked_up"], accounting["wood_spent_on_chest"],
                    accounting["wood_in_backpack"], accounting["unaccounted_wood"]) == (2, 50, 4, 0)
    assert [tool for tool, _ in world.writes] == ["farm_clear", "farm_craft"]
