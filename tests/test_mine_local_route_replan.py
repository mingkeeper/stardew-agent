"""Replan only after two controlled observations agree on newly available work."""

from dataclasses import replace

import pytest

from test_mine_compact_ladder_route import FarLadder
from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", [
    "cleared", "defended_then_cleared", "oscillating", "takeover", "menu", "unknown_marker", "revoked",
])
async def test_nearby_threat_wait_replans_only_a_stable_new_route(tmp_path, case):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    state["control_epoch"] = 6
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=6,
                 interrupted_operation_id=None, reason=None)
    blocker = {"id": "nearby", "health": 80, "target": tile(82, 2, 0)}
    other = {"id": "distant", "health": 80, "target": tile(82, 17, 0)}
    state["mining"].update(monsters=[blocker, other], engagement_node_routes=[])
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe" and not world.writes:
            reads += 1
            cleared = (reads >= 2 if case not in {"oscillating", "revoked"}
                       else reads % 2 == 0 if case == "oscillating" else reads in {2, 3, 4})
            if case == "defended_then_cleared":
                cleared = reads >= 5
                if reads == 2:
                    state["control_epoch"] = 7
                    watch.update(state="defending", reason="approaching_threat")
                if reads == 3:
                    state["control_epoch"] = 8
                    watch.update(state="watching", reason=None, recovered_epoch=8)
            blocker["target"] = tile(82, 20 if cleared else 2, 0)
            if reads == 2 and case == "takeover":
                state["control_epoch"] = 7
            if reads == 2 and case == "menu":
                state["menu"] = "DialogueBox"
            if reads == 2 and case == "unknown_marker":
                watch["interrupted_operation_id"] = "unknown-write"
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "clearance.sqlite", replace(LIMITS, start_floor=82, finish_floor=83))
    result = await loop.run(GOALS)
    if case in {"cleared", "defended_then_cleared"}:
        assert result["status"] == "completed", result
        after_native = case == "defended_then_cleared"
        assert reads == (9 if after_native else 6) and len(world.writes) == 2
        resumed = [row["evidence"] for row in loop.records() if row["evidence"].get("verified_by") == "mine_survival"]
        assert [row["after"]["seq"] for row in resumed] == ([3, 6] if after_native else [3])
        assert all(args["control_epoch"] == (8 if after_native else 6) for _, _, args in world.writes)
    else:
        assert result["status"] == "paused", result
        assert not world.writes
        assert all(row["operation_id"] is None for row in loop.records())
        if case == "oscillating":
            assert reads == 17
        if case == "revoked":
            assert reads == 5  # Selection was still fenced before recording an intent.


@pytest.mark.anyio
async def test_same_epoch_wait_accepts_new_compact_ladder_proof(tmp_path):
    world = FarLadder()
    state = world.state
    watch = state["mine_survival"]
    watch.update(min_health=35, recovered_epoch=None, interrupted_operation_id=None, reason=None)
    compact = state["mining"]["ladder_routes"]
    state["mining"]["ladder_routes"] = []
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe" and not world.writes:
            reads += 1
            if reads == 2:
                state["mining"]["ladder_routes"] = compact
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "route.sqlite", replace(LIMITS, start_floor=82, finish_floor=83))
    result = await loop.run(GOALS)
    assert result["status"] == "completed", result
    assert reads == 6
    assert [tool for _, tool, _ in world.writes] == ["mine_transition"]
