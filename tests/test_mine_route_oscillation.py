"""The same visit keeps its proved route failures across read oscillations."""

from dataclasses import replace

import pytest

from test_season_mine_bounded_recovery import LIMITS, UnreachableWorld
from test_season_mine_descent import GOALS, host, tile


@pytest.mark.anyio
@pytest.mark.parametrize("interrupted", [False, True])
async def test_oscillating_monster_does_not_reopen_failed_routes(tmp_path, interrupted):
    world = UnreachableWorld()
    world.failures = 100
    frame = world.state
    mine = frame["mining"]
    monster = {"id": "distant", "health": 80, "target": tile(82, 20, 0)}
    mine["monsters"] = [monster]
    watch = frame["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=None, interrupted_operation_id=None, reason=None)
    native = world.call
    interrupted_reads = 0
    reads = 0

    async def call(tool, args):
        nonlocal interrupted_reads, reads
        if tool == "observe":
            reads += 1
            monster["target"] = tile(82, 20 + reads % 2, 0)
            if interrupted_reads:
                interrupted_reads += 1
                if interrupted_reads == 3:
                    frame["control_epoch"] += 1
                    watch.update(state="watching", reason=None, recovered_epoch=frame["control_epoch"])
                elif interrupted_reads == 4:
                    watch["interrupted_operation_id"] = None
                    interrupted_reads = 0
            return await native(tool, args)
        assert tool == "mine_node"
        world.failed_id = args["target_id"]
        receipt = await native(tool, args)
        if interrupted:
            interrupted_reads = 1
            frame["control_epoch"] += 1
            watch.update(state="defending", reason="approaching_threat", interrupted_operation_id=args["operation_id"])
            receipt.update(status="unknown", reason="mine_survival_interrupted")
            for native_frame in (receipt["before"], receipt["after"]):
                native_frame["ground"] = []
            receipt["after"]["node_strike"] = "not_invoked"
        return receipt

    world.call = call
    journal = tmp_path / "mine.sqlite"
    limits = replace(LIMITS, max_actions=12)
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    assert result["reason"] == "mine_descent_no_alternative_route", result
    assert [args["target_id"] for _, _, args in world.writes] == ["nearest", "nearest", "farther", "farther"]
    assert len({args["operation_id"] for _, _, args in world.writes}) == 4
    assert (await host(world, journal, limits).run(GOALS))["reason"] == result["reason"]
    assert len(world.writes) == 4

    monster["health"] = 60
    result = await host(world, journal, limits).run(GOALS)
    assert result["reason"] == "mine_descent_no_alternative_route", result
    assert len(world.writes) == 8

    monster["health"] = 80
    assert (await host(world, journal, limits).run(GOALS))["reason"] == result["reason"]
    monster["health"] = 60
    assert (await host(world, journal, limits).run(GOALS))["reason"] == result["reason"]
    assert len(world.writes) == 8
