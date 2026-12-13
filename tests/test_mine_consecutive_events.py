"""One mine host invocation can negotiate consecutive local interventions."""

from dataclasses import replace

import pytest

from stardew_agent import season_mine_descent as descent

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, stack, terrain, tile


class ConsecutiveEvents(DescentWorld):
    def __init__(self, outcome="recovered"):
        super().__init__()
        self.reenter(82)
        self.ladder()
        self.state["mining"]["nodes"] = []
        self.node("nearest" if outcome == "native_overlap" else "gold", "(O)764", 1, 4 if outcome == "native_overlap" else 3)
        self.node("gem", "(O)765", 4, 3)
        self.state["tiles"] += [terrain(82, x, 1, "n") for x in (1, 4, 6)]
        self.state["player"]["energy"] = 14 if outcome == "native_overlap" else 12
        self.cheese = stack("(O)424", 2, slot=5)
        self.state["inventory"]["items"].append(self.cheese)
        self.state["mine_survival"].update(
            clearance_supported=True, min_health=35, reason=None, recovered_epoch=None, interrupted_operation_id=None,
            food={"food_stamina_threshold": 10, "food_allowlist": [{"item_id": "(O)424", "reserve": 0}],
                  "reason": None, "consumption": [], "pending": None},
        )
        self.stage = -1
        self.outcome = outcome

    async def call(self, tool, args):
        if tool != "observe":
            result = await super().call(tool, args)
            if len(self.writes) == 1:
                if self.outcome == "native_overlap":
                    # Match the native overlapping break and first-frame debit in #193.
                    self.gain("(O)390", 1)
                    stone = {"item_id": "(O)390", "quantity": 1, "quality": 0}
                    result["before"].update(stamina=14, hits=0, node_present=True)
                    result["after"].update(stamina=10, picked_up=[stone], inventory_gains=[stone],
                                           pickup_batches=[{**stone, "drop_id": "a" * 32}])
                    self.stage = 1
                else:
                    self.stage = 0
            return result
        if self.stage < 0:
            return await super().call(tool, args)
        state = self.state
        watch = state["mine_survival"]
        food = watch["food"]
        if self.stage == 1:
            state["control_epoch"] = 1
            watch.update(state="recovering", reason="mine_survival_food", remaining_ms=59_000)
            self.cheese["quantity"] = 1
            food["pending"] = {
                "id": "serving", "session_id": state["session_id"], "visit_id": "visit-82",
                "farmer_id": state["player"]["farmer_id"], "control_epoch": 1, "item_id": "(O)424", "quality": 0,
                "slot": 5, "status": "pending", "reason": None, "quantity": 1, "debit_verified": True,
                "slot_before": 2, "slot_after": 1, "inventory_before": 2, "inventory_after": 1,
                "trigger": "stamina", "health_before": 100, "health_after": None,
                "stamina_before": 10, "stamina_after": None, "native_stamina_before": None, "native_stamina_after": None,
            }
        elif self.stage == 2:
            state["control_epoch"] = 2
            state["player"]["energy"] = 135
            watch.update(state="watching", reason=None, recovered_epoch=2, remaining_ms=58_000)
            food["consumption"] = [{**food["pending"], "status": "succeeded", "reason": "food_consumed",
                                    "health_after": 100, "stamina_after": 135,
                                    "native_stamina_before": 10, "native_stamina_after": 135}]
            food["pending"] = None
        elif self.stage == 3:
            state["control_epoch"] = 3
            if self.outcome == "takeover":
                watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0, recovered_epoch=None)
            else:
                watch.update(state="defending", reason="approaching_threat", remaining_ms=57_000)
            state["mining"]["monsters"] = [{"id": "brute", "health": 160, "target": tile(82, 4, 0)}]
        elif self.stage == 4:
            if self.outcome == "disconnected":
                raise ConnectionError("next native fight frame was not observed")
            state["control_epoch"] = 4
            watch.update(state="watching", reason=None, recovered_epoch=4, remaining_ms=56_000)
            state["mining"]["monsters"][0]["health"] = 110
            state["mining"]["monsters"][0]["target"] = tile(82, 20, 0)
        elif self.stage == 5 and self.outcome == "third":
            state["control_epoch"] = 5
            watch.update(state="defending", reason="approaching_threat", remaining_ms=55_000)
            state["mining"]["monsters"].append({"id": "second", "health": 160, "target": tile(82, 5, 0)})
        elif self.stage == 6 and self.outcome == "third":
            state["control_epoch"] = 6
            watch.update(state="watching", reason=None, recovered_epoch=6, remaining_ms=54_000)
            state["mining"]["monsters"][-1].update(health=100, target=tile(82, 22, 0))
        self.stage += 1
        return await super().call(tool, args)


@pytest.mark.anyio
@pytest.mark.parametrize("outcome", ["recovered", "third", "takeover", "disconnected"])
async def test_food_then_combat_after_a_native_break_is_handled_in_one_call(tmp_path, outcome):
    world = ConsecutiveEvents(outcome)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, replace(LIMITS, start_floor=82, finish_floor=83))
    result = await loop.run(GOALS)
    assert result.get("reason") == {"recovered": None, "third": None, "takeover": "control_changed",
                                    "disconnected": "disconnected"}[outcome], result
    writes = world.writes
    assert [args["target_id"] for _, _, args in writes] == (
        ["gold", "gem", "ladder"] if outcome in {"recovered", "third"} else ["gold"]
    )
    assert len({args["operation_id"] for _, _, args in writes}) == len(writes)
    assert [args["control_epoch"] for _, _, args in writes] == {
        "recovered": [0, 4, 4], "third": [0, 6, 6],
    }.get(outcome, [0])
    records = loop.records()
    assert sum(row["status"] == "observed" and row["operation_id"] == writes[0][2]["operation_id"] for row in records) == 1
    assert [row["evidence"]["after"]["control_epoch"] for row in records
            if row["evidence"].get("verified_by") == "mine_survival"] == {
                "recovered": [2, 4], "third": [2, 4, 6],
            }.get(outcome, [2])


@pytest.mark.anyio
async def test_renewed_frames_and_round_trip_movement_do_not_extend_a_stall(tmp_path):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, interrupted_operation_id=None, recovered_epoch=0)
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        assert tool == "observe"
        reads += 1
        state["control_epoch"] = reads
        state["player"]["x"] = reads % 2
        watch["remaining_ms"] -= 100
        if reads % 2:
            watch.update(state="defending", reason="approaching_threat")
        else:
            watch.update(state="watching", reason=None, recovered_epoch=reads)
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "stalled.sqlite", replace(LIMITS, start_floor=82, finish_floor=83))
    assert (await loop.run(GOALS))["reason"] == "mine_descent_no_progress"
    assert reads == 4
    assert len([row for row in loop.records() if row["status"] == "resumed"]) == 1
    assert loop.records()[-1]["evidence"]["reason"] == "mine_descent_no_progress"


@pytest.mark.anyio
@pytest.mark.parametrize("limit", ["invocation", "journal"])
async def test_local_recovery_preserves_both_action_limits(tmp_path, monkeypatch, limit):
    world = ConsecutiveEvents()
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    if limit == "invocation":
        monkeypatch.setattr(descent, "_DESCENT_ROUNDS", 3)
    else:
        limits = replace(limits, max_actions=2)
    result = await host(world, tmp_path / "limited.sqlite", limits).run(GOALS)
    assert result["reason"] == ("action_limit" if limit == "invocation" else "mine_descent_action_budget")
    assert [args["target_id"] for _, _, args in world.writes] == ["gold", "gem"]


@pytest.mark.anyio
async def test_local_event_after_reopened_receipt_seals_old_operation_only_once(tmp_path):
    world = ConsecutiveEvents()
    world.stage = -1
    world.call = native = DescentWorld.call.__get__(world)
    world.state["player"]["energy"] = 200
    world.break_on = (82, "mine_node")
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    journal = tmp_path / "reopened.sqlite"
    result = await host(world, journal, limits).run(GOALS)
    assert result["reason"] == "disconnected"
    original = result["operation_id"]
    assert original == world.writes[0][2]["operation_id"]

    reads = 0
    state = world.state
    watch = state["mine_survival"]

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            if reads == 2:
                state["control_epoch"] = 1
                watch.update(state="defending", reason="approaching_threat", remaining_ms=59_000)
            elif reads == 3:
                state["control_epoch"] = 2
                watch.update(state="watching", reason=None, recovered_epoch=2, remaining_ms=58_000)
        return await native(tool, args)

    world.call = call
    loop = host(world, journal, limits)
    assert (await loop.run(GOALS))["status"] == "completed"
    assert [args["target_id"] for _, _, args in world.writes] == ["gold", "gem", "ladder"]
    assert sum(row["status"] == "observed" and row["operation_id"] == original for row in loop.records()) == 1


@pytest.mark.anyio
async def test_overlapping_node_and_stamina_debit_then_combat_need_no_second_run(tmp_path):
    world = ConsecutiveEvents("native_overlap")
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, tmp_path / "overlap.sqlite", limits)
    result = await loop.run(GOALS)
    assert result["status"] == "completed", result
    assert [args["target_id"] for _, _, args in world.writes] == ["nearest", "gem", "ladder"]
    original = world.writes[0][2]["operation_id"]
    rows = [row for row in loop.records() if row["operation_id"] == original]
    assert [row["status"] for row in rows].count("intent") == 1
    resolution, = [row["evidence"] for row in rows if row["status"] == "observed"]
    assert resolution["defense_observed"]["mine_survival"]["food"]["pending"]["debit_verified"]
    assert resolution["after"]["control_epoch"] == 2 and world.cheese["quantity"] == 1
    assert [args["control_epoch"] for _, _, args in world.writes] == [0, 4, 4]


@pytest.mark.anyio
async def test_reopen_can_use_the_observed_local_intervention_after_disconnect(tmp_path):
    world = ConsecutiveEvents("disconnected")
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    journal = tmp_path / "local-event.sqlite"
    loop = host(world, journal, limits)
    assert (await loop.run(GOALS))["reason"] == "disconnected"
    witness, = [row["evidence"]["observed"] for row in loop.records()
                if row["evidence"].get("reason") == "mine_descent_local_event_sample"]
    assert witness["control_epoch"] == 3
    world.outcome = "recovered"
    resumed = host(world, journal, limits)
    assert (await resumed.run(GOALS))["status"] == "completed"
    assert [args["target_id"] for _, _, args in world.writes] == ["gold", "gem", "ladder"]
