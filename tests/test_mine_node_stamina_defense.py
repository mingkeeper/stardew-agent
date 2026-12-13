"""Verify the original node and native auto-food on the same journal."""

import asyncio
from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent import season_mine_descent
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _ledger
from stardew_agent.season_mine_descent_evidence import mine_node_after_defense

from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, stack


@pytest.mark.anyio
@pytest.mark.parametrize("case", [
    "debit_in_first_frame", "pending_then_debit", "disconnect", "missing_inflight_frame", "receipt_lost",
    "wrong_batch", "wrong_farmer", "wrong_epoch", "wrong_stamina", "wrong_native_stamina",
    "missing_stone", "extra_food_debit", "takeover", "unknown_food", "no_native_evidence",
    "fractional", "fractional_disconnect", "fractional_unknown", "adjacent_float32", "pending_timeout",
])
async def test_completed_node_during_native_stamina_serving(tmp_path, monkeypatch, case):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    state["mining"]["nodes"][0]["remaining_durability"] = 4
    fractional = case.startswith("fractional") or case == "adjacent_float32"
    opening, depleted, refilled = ((10.299934387207031, 6.499934673309326, 131.49993896484375)
                                    if fractional else (14, 10, 135))
    native_opening, native_depleted, native_refilled = (10.299934, 6.4999347, 131.49994) if fractional else (14, 10, 135)
    disconnect = case in {"disconnect", "fractional_disconnect"}
    if case == "pending_timeout":
        monkeypatch.setattr(season_mine_descent, "_CLEARANCE_INITIAL_SECONDS", 0.02)
    state["player"]["energy"] = opening
    state["inventory"]["items"].append(stack("(O)424", 10, slot=5))
    cheese = state["inventory"]["items"][-1]
    state["control_epoch"] = 2
    food = {"food_allowlist": [{"item_id": "(O)424", "reserve": 0}], "food_stamina_threshold": 10,
            "pending": None, "consumption": []}
    watch = state["mine_survival"]
    watch.update(min_health=35, recovered_epoch=2, interrupted_operation_id="older-operation", food=food)
    serving = {
        "id": "serving-83", "session_id": state["session_id"], "farmer_id": state["player"]["farmer_id"],
        "visit_id": "visit-82", "control_epoch": 3, "slot": 5, "item_id": "(O)424", "quality": 0,
        "trigger": "stamina", "status": "pending", "reason": None, "stamina_before": native_depleted,
        "stamina_after": None, "native_stamina_before": None, "native_stamina_after": None,
        "health_before": 100, "debit_verified": True, "quantity": 1,
        "slot_before": 10, "slot_after": 9, "inventory_before": 10, "inventory_after": 9,
    }
    native = world.call
    pending_reads = 0

    def settle():
        state["control_epoch"] = 5 if case == "takeover" else 4
        state["player"]["energy"] = refilled
        cheese["quantity"] = 8 if case == "extra_food_debit" else 9
        terminal = {
            **serving, "status": "succeeded", "reason": "food_consumed", "stamina_after": native_refilled,
            "native_stamina_before": native_depleted, "native_stamina_after": native_refilled,
        }
        changes = {
            "wrong_batch": {"id": "substitute"},
            "wrong_farmer": {"farmer_id": "different-farmer"},
            "wrong_epoch": {"control_epoch": 4},
            "wrong_stamina": {"stamina_before": 9},
            "wrong_native_stamina": {"native_stamina_before": 9},
            "unknown_food": {"status": "unknown", "reason": "food_effect_unverified"},
            "fractional_unknown": {"status": "unknown", "reason": "food_effect_unverified",
                                   "stamina_after": native_depleted, "native_stamina_before": None,
                                   "native_stamina_after": None},
            "adjacent_float32": {"native_stamina_before": 6.4999352},
        }
        terminal.update(changes.get(case, {}))
        food.update(pending=None, consumption=[] if case == "no_native_evidence" else [terminal])
        watch.update(state="watching", reason=None, recovered_epoch=state["control_epoch"], remaining_ms=57_000)

    async def call(tool, args):
        nonlocal pending_reads
        if tool == "observe" and state["control_epoch"] == 3:
            pending_reads += 1
            if case == "pending_timeout" and pending_reads == 2:
                await asyncio.Event().wait()
            if disconnect and pending_reads == 2:
                raise ConnectionError("lost the observe reply")
            if case == "pending_then_debit" and pending_reads == 2:
                cheese["quantity"] = 9
                # An effect can land while the native serving is still marked pending.
                state["player"]["energy"] = 135
                food["pending"] = deepcopy(serving)
            elif case == "missing_inflight_frame" or pending_reads >= (3 if disconnect or case == "pending_then_debit" else 2):
                settle()
        result = await native(tool, args)
        if tool == "mine_node" and args["target_id"] == "nearest":
            stone = {"item_id": "(O)390", "quantity": 1, "quality": 0}
            if case != "missing_stone":
                world.gain("(O)390", 1)
            result["before"].update(stamina=native_opening, hits=0, node_present=True)
            result["after"].update(stamina=native_depleted, picked_up=[stone], inventory_gains=[stone],
                                   pickup_batches=[{**stone, "drop_id": "a" * 32}])
            state["player"]["energy"] = depleted
            state["control_epoch"] = 3
            watch.update(state="recovering", reason="mine_survival_food", remaining_ms=59_000, interrupted_operation_id=None)
            food["pending"] = deepcopy(serving)
            if case == "pending_then_debit":
                food["pending"].update(debit_verified=False, quantity=None, slot_after=None, inventory_after=None)
            else:
                cheese["quantity"] = 9
            if case == "receipt_lost":
                settle()
                raise ConnectionError("lost the native node receipt")
        return result

    world.call = call
    journal = tmp_path / "node-after-food.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83, stamina_reserve=1)
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if case == "receipt_lost":
        assert result["reason"] == "disconnected" and len(world.writes) == 1
        resumed = await host(world, journal, limits).run(GOALS)
        assert resumed["status"] == "paused" and resumed["operation_id"] == result["operation_id"]
        assert len(world.writes) == 1
        return
    if disconnect:
        assert result["reason"] == "disconnected" and len(world.writes) == 1
        operation = world.writes[0][2]["operation_id"]
        saved = [row["evidence"]["observed"] for row in loop.records() if row["operation_id"] == operation
                 and row["evidence"].get("reason") == "mine_descent_defense_pending"]
        assert len(saved) == 1 and saved[0]["mine_survival"]["food"]["pending"]["debit_verified"]
        loop = host(world, journal, limits)
        result = await loop.run(GOALS)

    operation = world.writes[0][2]["operation_id"]
    rows = loop.records()
    resolved = [row for row in rows if row["operation_id"] == operation and row["status"] == "observed"]
    if not disconnect and case not in {"debit_in_first_frame", "pending_then_debit", "missing_inflight_frame", "fractional"}:
        if case == "pending_timeout":
            assert result["reason"] == "mine_descent_defense_pending"
        else:
            assert result["reason"] in {"mine_descent_defense_unverified", "mine_materials_gain_unverified"}
        if case == "fractional_unknown":
            assert any(row["evidence"].get("observed", {}).get("mine_survival", {}).get("food", {}).get("consumption")
                       == food["consumption"] for row in rows if row["status"] == "paused")
        assert result["operation_id"] == operation and len(world.writes) == 1 and not resolved
        return

    assert result["status"] == "completed", result
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
    assert len(resolved) == 1 and resolved[0]["evidence"]["after"]["player"]["energy"] == refilled
    after = resolved[0]["evidence"]["after"]
    assert next(row["quantity"] for row in after["inventory"]["items"] if row["slot"] == 5) == 9
    assert len(after["mine_survival"]["food"]["consumption"]) == 1
    if case == "missing_inflight_frame":
        assert "defense_observed" not in resolved[0]["evidence"]
        assert resolved[0]["evidence"]["verified_by"] == "native_stamina_food"
    else:
        sample = resolved[0]["evidence"]["defense_observed"]
        assert sample["control_epoch"] == 3
        assert sample["mine_survival"]["food"]["pending"]["id"] == serving["id"]
    if case == "pending_then_debit":
        paid = [row["evidence"]["observed"]["mine_survival"]["food"]["pending"]["debit_verified"]
                for row in rows if row["operation_id"] == operation
                and row["evidence"].get("reason") == "mine_descent_defense_pending"]
        assert paid == [False, True]
    intent, receipt = (next(row for row in rows if row["operation_id"] == operation and row["status"] == status)
                       for status in ("intent", "receipt"))
    assert _ledger(after, rows[:rows.index(resolved[0]) + 1], intent["metadata"]["mine_descent"])[:2] == (1, 2)
    if case == "missing_inflight_frame":
        forged = deepcopy(after)
        forged["mine_survival"]["food"]["consumption"][0]["farmer_id"] = "another-player"
        with pytest.raises(SeasonPaused, match="mine_descent_defense_unverified"):
            mine_node_after_defense(intent, receipt["evidence"]["receipt"], forged, None)
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert len(world.writes) == 2
