"""Exercise the in-run recovery of an uninvoked ladder through two local incidents."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_supervisor import _check_observation

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, stack, tile


@pytest.mark.anyio
@pytest.mark.parametrize("scenario", ["progressing", "with_food", "without_food", "observed_calm", "no_intermediate", "no_attestation",
                                      "takeover", "bad_terminal", "unknown_pickup", "lost_transport",
                                      "takeover_after_disconnect", "bounded"])
async def test_uninvoked_ladder_uses_observed_incidents_then_replans_on_same_visit(tmp_path, scenario):
    world = DescentWorld()
    world.reenter(82)
    world.state["mining"]["nodes"] = []
    world.ladder()
    state = world.state
    state["control_epoch"] = 2
    watch = state["mine_survival"]
    watch.update(min_health=35, clearance_supported=True, recovered_epoch=2, interrupted_operation_id=None, reason=None)
    world.gain("(O)424", 4)
    food = {"food_allowlist": [{"item_id": "(O)424", "reserve": 1}], "pending": None, "consumption": []}
    watch["food"] = food
    ordinary = world.call
    original = None
    generated = []
    read_count = 0

    def generate_frames(args):
        initial = deepcopy(state)
        first = deepcopy(initial)
        first["control_epoch"] = 3
        first["mine_survival"].update(state="defending", reason="approaching_threat", interrupted_operation_id=args["operation_id"])
        first["mining"]["monsters"] = [{"id": "first", "health": 160, "target": tile(82, 0, 6)},
                                      {"id": "second", "health": 205, "target": tile(82, 6, 6)}]
        drop = stack("(O)334", id="a" * 32, target=tile(82, 1, 0), mine_level=82)
        first_loot = deepcopy(first)
        first_loot["pickups"] = [drop]
        first_loot["mining"]["monsters"].pop(0)
        second = deepcopy(first_loot)
        second["control_epoch"] = 5
        second["mine_survival"].update(state="defending", recovered_epoch=4, interrupted_operation_id=None)
        second["pickups"] = []
        second["inventory"]["items"].append(stack("(O)334", slot=4))
        recovered = deepcopy(second)
        recovered["control_epoch"] = 6
        recovered["mine_survival"].update(state="watching", recovered_epoch=6, reason=None)
        recovered["mining"]["monsters"] = []
        if scenario == "unknown_pickup":
            recovered["inventory"]["items"].append(stack("(O)766", slot=5))
        if scenario == "takeover":
            second["mine_survival"]["recovered_epoch"] = None
        if scenario == "bounded":
            return [first] * 25

        frames = [first, first_loot]
        if scenario == "observed_calm":
            calm = deepcopy(first_loot)
            calm["control_epoch"] = 4
            calm["mine_survival"].update(state="watching", recovered_epoch=4, reason=None)
            frames.append(calm)
        if scenario != "no_intermediate":
            frames.append(second)
        if scenario in {"with_food", "bad_terminal", "lost_transport", "takeover_after_disconnect"}:
            pending = deepcopy(second)
            pending["mine_survival"].update(state="recovering", reason="mine_survival_food")
            pending["mining"]["monsters"] = []
            serving = {
                "id": "serving", "session_id": state["session_id"], "visit_id": "visit-82",
                "farmer_id": state["player"]["farmer_id"], "control_epoch": 5, "item_id": "(O)424", "quality": 0,
                "slot": 3, "slot_before": 4, "slot_after": 3, "inventory_before": 4, "inventory_after": 3,
                "health_before": 52, "status": "pending", "debit_verified": True, "quantity": 1,
            }
            pending["mine_survival"]["food"]["pending"] = serving
            pending["inventory"]["items"][3]["quantity"] = 3
            pending["pickups"] = [stack("(O)766", id="b" * 32, target=tile(82, 2, 0), mine_level=82)]
            collected = deepcopy(pending)
            collected["pickups"] = []
            collected["inventory"]["items"].append(stack("(O)766", slot=5))
            recovered["inventory"]["items"] = deepcopy(collected["inventory"]["items"])
            recovered["mine_survival"]["food"]["consumption"] = [
                {**serving, "status": "succeeded", "reason": "food_consumed",
                 "id": "unrelated-serving" if scenario == "bad_terminal" else serving["id"]},
            ]
            frames.extend([pending, collected])
        if scenario == "progressing":
            for health in range(200, 80, -5):
                fighting = deepcopy(second)
                fighting["mining"]["monsters"][0]["health"] = health
                frames.append(fighting)
        frames.append(recovered)
        for index, reading in enumerate(frames, 1):
            # Each sample is an independent snapshot with monotonically expiring protection.
            reading["mine_survival"]["remaining_ms"] = 60_000 - index * 100
        return frames

    async def call(tool, args):
        nonlocal original, read_count
        if tool == "observe":
            if generated:
                if scenario in {"lost_transport", "takeover_after_disconnect"} and read_count == 4:
                    read_count += 1
                    raise ConnectionError("lost a read while food was pending")
                now = generated.pop(0)
                now["seq"] = state["seq"]
                state.update(now)
                read_count += 1
            return await ordinary(tool, args)
        if original is not None:
            assert args["operation_id"] != original and args["control_epoch"] == 6
            return await ordinary(tool, args)
        assert tool == "mine_transition"
        original = args["operation_id"]
        world.writes.append((82, tool, deepcopy(args)))
        generated.extend(generate_frames(args))
        native = {"floor": 82, "visit_id": args["visit_id"], "target_id": args["target_id"], "hits": 0,
                  "position": tile(82, 0, 0), "picked_up": [], "pickup_batches": [], "inventory_gains": []}
        outcome = {**native, "destination_level": 83}
        if scenario != "no_attestation":
            outcome["ladder_transition"] = "not_invoked"
        return {**{key: args[key] for key in ("session_id", "control_epoch", "operation_id", "target")},
                "status": "unknown", "reason": "mine_survival_interrupted", "before": native, "after": outcome}

    world.call = call
    journal = tmp_path / "ladder.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if scenario in {"lost_transport", "takeover_after_disconnect"}:
        assert result["reason"] == "disconnected" and result["operation_id"] == original
        if scenario == "takeover_after_disconnect":
            generated[0]["control_epoch"] = 6
            generated[0]["mine_survival"].update(state="watching", reason=None, recovered_epoch=None,
                                                  interrupted_operation_id=None, enabled=True)
        loop = host(world, journal, limits)
        result = await loop.run(GOALS, resume_control=scenario == "takeover_after_disconnect")
    original_records = [row for row in loop.records() if row["operation_id"] == original]
    deferred = [row for row in original_records if row["status"] == "deferred"]
    if scenario in {"progressing", "with_food", "without_food", "observed_calm", "lost_transport"}:
        assert result["status"] == "completed"
        assert len(deferred) == 1 and deferred[0]["evidence"]["reason"] == "mine_descent_cancelled_no_transition"
        assert len(world.writes) == 2 and world.writes[-1][2]["operation_id"] != original
        if scenario == "progressing":
            intent, proof = original_records[:2]
            current = deferred[0]["evidence"]["after"]
            receipt = proof["evidence"]["receipt"]
            assert _check_observation(current, proof, intent, receipt, limits, mode="synthetic", records=original_records)
            with pytest.raises(SeasonPaused, match="control_changed"):
                _check_observation(current, proof, intent, receipt, limits, mode="synthetic")
            changed = deepcopy(current)
            changed["mine_survival"]["recovered_epoch"] = None
            with pytest.raises(SeasonPaused, match="control_changed"):
                _check_observation(changed, proof, intent, receipt, limits, mode="synthetic", records=original_records)
        assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
        assert len(world.writes) == 2
    else:
        expected = "mine_survival_interrupted" if scenario == "bounded" else "mine_descent_transition_unverified"
        assert result["reason"] == expected and result["operation_id"] == original and len(world.writes) == 1
        assert not deferred
        if scenario == "bounded":
            assert read_count == 25
    assert len([row for row in original_records if row["status"] == "intent"]) == 1
