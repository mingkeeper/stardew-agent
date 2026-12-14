"""Verified native interruptions settle and replan inside one run."""

from copy import deepcopy
from dataclasses import replace

import pytest

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize(("work", "fault"), [
    ("no_hit", None), ("partial", None), ("scythe", None), ("ladder", None),
    ("no_hit", "second_wave"), ("no_hit", "long_fight"), ("no_hit", "bounded"), ("no_hit", "retreat"),
    ("no_hit", "takeover"), ("no_hit", "wrong_operation"), ("no_hit", "wrong_visit"),
    ("no_hit", "missing_marker"), ("no_hit", "missing_receipt"), ("no_hit", "missing_attestation"),
    ("no_hit", "disconnect"),
    ("partial", "wrong_durability"), ("scythe", "invoked"),
])
async def test_interrupted_native_work_continues_without_resuming_or_replaying(tmp_path, work, fault):
    world = DescentWorld()
    floor = 81 if work == "scythe" else 82
    world.reenter(floor)
    state, mine = world.state, world.state["mining"]
    state["control_epoch"] = 2
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=2, interrupted_operation_id=None, reason=None)
    if work == "ladder":
        mine["nodes"].clear()
        world.ladder()
    elif work == "scythe":
        state["tiles"] = [terrain(floor, x, 0, "w" if x == 3 else ".") for x in range(9)]
    elif work == "partial":
        mine["nodes"][0]["remaining_durability"] = 4

    native = world.call
    original = None
    polls = 0

    async def call(tool, args):
        nonlocal original, polls
        if tool == "observe":
            if original is not None:
                polls += 1
                watch["remaining_ms"] -= 100
                if polls == 2:
                    if fault == "disconnect":
                        raise ConnectionError("offline read interrupted")
                    if fault == "retreat":
                        watch.update(state="retreating", reason="combat_stalled")
                    if fault == "takeover":
                        state["control_epoch"] = 4
                        watch.update(enabled=False, state="disabled", recovered_epoch=None)
                    if fault == "second_wave":
                        state["control_epoch"] = 5
                        watch.update(recovered_epoch=4, interrupted_operation_id=None)
                if fault == "long_fight" and polls < 55:
                    mine["monsters"] = [{"id": "enemy", "health": 200 - polls, "target": tile(82, 3, 0)}]
                if polls == (55 if fault == "long_fight" else 3) and fault not in {"bounded", "retreat", "takeover"}:
                    generation = 6 if fault == "second_wave" else 4
                    state["control_epoch"] = generation
                    watch.update(state="watching", reason=None,
                                 recovered_epoch=None if fault == "missing_marker" else generation)
                    mine["monsters"].clear()
            return await native(tool, args)
        if original is not None:
            assert args["operation_id"] != original
            return await native(tool, args)
        original = args["operation_id"]
        world.writes.append((floor, tool, deepcopy(args)))
        state["control_epoch"] = 3
        watch.update(state="defending", reason="approaching_threat",
                     interrupted_operation_id="wrong-operation" if fault == "wrong_operation" else original)
        if fault == "wrong_visit":
            mine["visit_id"] = "unexpected-visit"
        if fault == "missing_receipt":
            raise ConnectionError("no native receipt captured")
        assert tool == {"scythe": "mine_scythe", "ladder": "mine_transition"}.get(work, "mine_node")
        bound = {"floor": floor, "visit_id": args["visit_id"], "target_id": args["target_id"], "hits": 0,
                 "position": tile(floor, 0, 0), "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        effect = {"node_present": True}
        if work == "partial":
            bound["node_present"] = True
            effect["hits"] = 1
            mine["nodes"][0]["remaining_durability"] = 2 if fault == "wrong_durability" else 1
        elif work == "no_hit":
            bound["node_present"] = True
            if fault != "missing_attestation":
                effect["node_strike"] = "not_invoked"
        elif work == "scythe":
            effect = {"scythe_swing": "invoked" if fault == "invoked" else "not_invoked"}
        else:
            effect = {"ladder_transition": "not_invoked", "destination_level": floor + 1}
        return {**{key: args[key] for key in ("session_id", "control_epoch", "operation_id", "target")},
                "status": "unknown", "reason": "mine_survival_interrupted", "before": bound, "after": {**bound, **effect}}

    world.call = call
    limits = replace(LIMITS, start_floor=floor, finish_floor=floor + 1, max_hits=2)
    loop = host(world, tmp_path / "mine.sqlite", limits)
    result = await loop.run(GOALS)
    rows = [row for row in loop.records() if row["operation_id"] == original]
    assert sum(args["operation_id"] == original for _, _, args in world.writes) == 1
    assert sum(row["status"] == "intent" for row in rows) == 1
    settled = [row["evidence"] for row in rows if row["status"] == "deferred"]
    if fault in {None, "second_wave", "long_fight"}:
        assert result["status"] == "completed", result
        evidence, = settled
        assert evidence["reason"] == {
            "no_hit": "mine_descent_cancelled_no_hit", "partial": "mine_descent_interrupted_node_damaged",
            "scythe": "mine_descent_cancelled_no_swing", "ladder": "mine_descent_cancelled_no_transition",
        }[work]
        expected_epoch = 6 if fault == "second_wave" else 4
        assert all(args["control_epoch"] == expected_epoch for _, _, args in world.writes[1:])
        if work == "partial":
            assert evidence["hits"] == 1 and evidence["remaining_durability"] == 1
            assert world.writes[1][2]["max_hits"] == 1
    else:
        assert not settled and len(world.writes) == 1 and result["operation_id"] == original
        assert result["reason"] == {
            "bounded": "mine_survival_interrupted",
            "retreat": "mine_descent_local_clearance_retreat",
            "disconnect": "disconnected",
            "missing_receipt": "disconnected",
            "invoked": "mine_descent_scythe_unverified",
        }.get(fault, "mine_descent_interrupted_node_unverified")
        if fault == "bounded":
            assert polls == 17
        if fault in {"wrong_operation", "wrong_visit", "missing_attestation", "invoked"}:
            assert polls == 1
        if fault == "disconnect":
            assert any(row["status"] == "paused" and row["evidence"]["observed"]["control_epoch"] == 3
                       for row in rows)
        if fault == "takeover":
            state["control_epoch"] = 6
            watch.update(enabled=True, state="watching", reason=None, recovered_epoch=6, interrupted_operation_id=None)
            reopened = await loop.run(GOALS)
            assert reopened["reason"] == "mine_descent_interrupted_node_unverified"
            assert reopened["operation_id"] == original and len(world.writes) == 1
