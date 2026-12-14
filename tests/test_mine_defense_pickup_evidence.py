"""Keep a settled node's receipt separate from proved post-combat pickups."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_mine_descent import _ledger
from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, stack, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["matched", "disconnect", "missing", "wrong_quantity", "node_source", "unrelated_debit", "food", "takeover"])
async def test_post_defense_pickups_separate_unattributed_gains_and_reject_conflicts(tmp_path, case):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    state["mining"]["nodes"][0]["remaining_durability"] = 4
    cheese = stack("(O)424", 2, slot=11)
    state["inventory"]["items"].append(cheese)
    food = {"food_allowlist": [{"item_id": "(O)424", "reserve": 0}], "consumption": [], "pending": None}
    watch = state["mine_survival"]
    watch.update(min_health=35, reason=None, interrupted_operation_id=None, food=food)
    keeps, picked = "a" * 32, "b" * 32
    native = world.call
    operation = None
    reads = 0

    async def call(tool, args):
        nonlocal operation, reads
        if tool == "observe" and state["control_epoch"] == 1:
            reads += 1
            if reads == 2 and case != "missing":
                state["pickups"] = [
                    {**stack("(O)771", 1), "id": identity, "target": tile(82, x, 0), "mine_level": 82,
                     "source_operation_id": operation if case == "node_source" and identity == picked else None}
                    for identity, x in ((keeps, 3), (picked, 4))
                ]
            if reads == 3 and case == "disconnect":
                raise ConnectionError("lost the stream after seeing both batches")
            if reads >= 3:
                state["control_epoch"] = 3 if case == "takeover" else 2
                watch.update(state="watching", reason=None, recovered_epoch=2, remaining_ms=58_000)
                state["pickups"] = [row for row in state["pickups"] if row["id"] != picked]
                world.gain("(O)771", 2 if case == "wrong_quantity" else 1)
                if case in {"unrelated_debit", "food"}:
                    cheese["quantity"] = 1
                if case == "food":
                    food["consumption"] = [{
                        "id": "extra-serving", "session_id": state["session_id"], "farmer_id": state["player"]["farmer_id"],
                        "control_epoch": 1, "visit_id": "visit-82", "slot": 11, "item_id": "(O)424", "quality": 0,
                        "quantity": 1, "slot_before": 2, "slot_after": 1, "inventory_before": 2, "inventory_after": 1,
                        "debit_verified": True, "status": "succeeded", "reason": "food_consumed",
                    }]
        result = await native(tool, args)
        if tool == "mine_node" and args["target_id"] == "nearest":
            operation = args["operation_id"]
            world.gain("(O)384", 1)
            ore = {"item_id": "(O)384", "quality": 0, "quantity": 1}
            result["before"].update(hits=0, node_present=True)
            result["after"].update(picked_up=[ore], inventory_gains=[ore], pickup_batches=[{**ore, "drop_id": "c" * 32}])
            state["control_epoch"] = 1
            watch.update(state="defending", remaining_ms=59_000)
        return result

    world.call = call
    journal = tmp_path / "defense-pickups.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if case == "disconnect":
        assert result["reason"] == "disconnected" and len(world.writes) == 1
        assert any(row["evidence"].get("reason") == "mine_descent_defense_pickup_sample" for row in loop.records())
        loop = host(world, journal, limits)
        result = await loop.run(GOALS)
    rows = loop.records()
    settled = [row for row in rows if row["operation_id"] == operation and row["status"] == "observed"]
    if case not in {"matched", "disconnect", "missing"}:
        assert result["reason"] == "mine_descent_defense_unverified"
        assert result["operation_id"] == operation and not settled and len(world.writes) == 1
        return

    assert result["status"] == "completed"
    outcome, = settled
    evidence = outcome["evidence"]
    assert evidence["non_action_inventory_gains"] == [{"item_id": "(O)771", "quality": 0, "quantity": 1}]
    if case != "missing":
        sample, = evidence["defense_pickup_samples"]
        assert [row["id"] for row in sample["pickups"]] == [keeps, picked]
        assert [row["id"] for row in evidence["after"]["pickups"]] == [keeps]
    receipt = next(row["evidence"]["receipt"] for row in rows if row["status"] == "receipt" and row["operation_id"] == operation)
    assert receipt["after"]["inventory_gains"] == [{"item_id": "(O)384", "quality": 0, "quantity": 1}]
    assert _ledger(evidence["after"], rows[:rows.index(outcome) + 1], {"limits": limits.document()})[:2] == (1, 2)
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert len(world.writes) == 2
