"""Offline regressions for read-only waits during native mine defense."""

from copy import deepcopy
from dataclasses import replace

import pytest

import stardew_agent.season_mine_descent as descent
from stardew_agent.season_loop import SeasonPaused

from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, tile


def setup_combat():
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    state["player"].update(tile(82, 5, 5))
    state["mine_survival"].update(
        clearance_supported=True, min_health=35, reason=None, recovered_epoch=None,
        interrupted_operation_id=None, combat={"confirmed_hits": 0},
    )
    state["mining"]["monsters"] = [
        {"id": "bat", "health": 80, "target": tile(82, 5, 1)},
        {"id": "shaman", "health": 80, "target": tile(82, 5, 0)},
    ]
    return world


@pytest.mark.anyio
async def test_native_damage_and_kills_extend_wait_and_resume_in_same_journal(tmp_path, monkeypatch):
    world = setup_combat()
    state = world.state
    watch = state["mine_survival"]
    monsters = state["mining"]["monsters"]
    native = world.call
    reads = 0
    elapsed = 0

    def damage(victim, health, hits):
        old = victim["health"]
        victim["health"] = health
        if not health:
            monsters.remove(victim)
        watch["combat"] = {"confirmed_hits": hits, "last_swing": {
            "floor": 82, "visit_id": "visit-82", "state": "native_damage_frame", "native_damage_frames": 1,
            "hits": [{"target_id": victim["id"], "health_before": old, "health_after": health}],
        }}

    async def call(tool, args):
        nonlocal reads, elapsed
        if tool == "observe":
            reads += 1
            if reads > 1:
                elapsed += 0.5
                watch["remaining_ms"] -= 500
            if reads == 2:
                watch.update(state="defending", reason="approaching_threat")
                state["control_epoch"] = 1
            if reads == 9:
                state["player"]["y"] = 4
            if reads == 15:
                damage(monsters[0], 3, 1)
            if reads == 27:
                damage(monsters[0], 0, 2)
            if reads == 38:
                damage(monsters[0], 0, 3)
            if reads == 44:
                state["player"].update(tile(82, 0, 0))
                watch.update(state="watching", reason=None, recovered_epoch=2)
                state["control_epoch"] = 2
        return await native(tool, args)

    world.call = call
    monkeypatch.setattr(descent, "monotonic", lambda: elapsed)
    journal = tmp_path / "combat.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    assert result["status"] == "completed", (reads, result)
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
    assert all(args["control_epoch"] == 2 for _, _, args in world.writes)
    recovered = [row for row in loop.records() if row["evidence"].get("verified_by") == "mine_survival"]
    assert len(recovered) == 1 and recovered[0]["evidence"]["after"]["seq"] == 44
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert len(world.writes) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("case,expected_reads,expected_reason", [
    ("empty_swings", 16, None),
    ("disappearance", 16, None),
    ("oscillation", 24, None),
    ("damage_stops", 30, None),
    ("hard_limit", 48, None),
    ("lease", 10, None),
    ("takeover", 3, descent._CLEARANCE_UNVERIFIED),
    ("retreat", 3, descent._CLEARANCE_RETREAT),
    ("interrupted_operation", 3, descent._CLEARANCE_UNVERIFIED),
    ("bad_visit", 3, descent._CLEARANCE_UNVERIFIED),
    ("contradictory_kill", 3, descent._CLEARANCE_UNVERIFIED),
])
async def test_clearance_wait_respects_progress_and_safety_bounds(tmp_path, monkeypatch, case, expected_reads, expected_reason):
    world = setup_combat()
    state = world.state
    watch = state["mine_survival"]
    watch.update(state="defending", reason="approaching_threat")
    state["control_epoch"] = 1
    if case == "lease":
        watch["remaining_ms"] = 5000
    before = deepcopy(state)
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        assert tool == "observe"
        reads += 1
        watch["remaining_ms"] -= 500
        monsters = state["mining"]["monsters"]
        if case in {"hard_limit", "lease"} or (case not in {"empty_swings", "disappearance", "oscillation"} and reads == 1):
            monsters[0]["health"] -= 1
        if case == "damage_stops" and reads == 14:
            monsters[0]["health"] -= 1
        if case == "oscillation":
            state["player"]["y"] = 4 if reads % 2 else 5
        if case == "empty_swings":
            watch["combat"].update(swing_requests=reads, native_damage_frames=reads)
            state["mining"]["monsters"][0]["target"]["y"] = 1 + reads % 2
        if case == "disappearance" and reads == 2:
            monsters.pop(0)
        if reads == 3:
            if case == "takeover":
                state["control_epoch"] = 2
                watch.update(state="disabled", reason="manual_input")
            if case == "retreat":
                watch.update(state="retreating", reason="combat_stalled")
            if case == "interrupted_operation":
                watch["interrupted_operation_id"] = "unsettled"
            if case == "bad_visit":
                state["mining"]["visit_id"] = "another-visit"
            if case == "contradictory_kill":
                watch["combat"].update(confirmed_hits=1, last_swing={
                    "floor": 82, "visit_id": "visit-82", "state": "finished", "native_damage_frames": 1,
                    "hits": [{"target_id": "bat", "health_before": 79, "health_after": 0}],
                })
        return await native(tool, args)

    world.call = call
    monkeypatch.setattr(descent, "monotonic", lambda: reads * 0.5)
    loop = host(world, tmp_path / "read-only.sqlite")
    if expected_reason:
        with pytest.raises(SeasonPaused, match=expected_reason):
            await loop._wait_for_local_clearance(before, after_threat_pause=True)
    else:
        assert await loop._wait_for_local_clearance(before, after_threat_pause=True) is None
    assert reads == expected_reads
    assert not world.writes
