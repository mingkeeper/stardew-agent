"""Offline regressions for mine retry, no-effect receipts and path avoidance."""

from copy import deepcopy
from dataclasses import replace

import pytest

import stardew_agent.season_mine_descent as descent
from stardew_agent.season_mine_recovery import ROUTE_REJECTED

from test_season_loop import GOALS
from test_season_mine_descent import DescentWorld, LIMITS, host, stack, terrain, tile

LIMITS = replace(LIMITS, start_floor=82, finish_floor=83)


class PreflightWorld(DescentWorld):
    def __init__(self, *, changes, missing=False, takeover=False):
        super().__init__()
        self.reenter(82)
        self.changes = changes
        self.missing = missing
        self.takeover = takeover
        self.reads = 0

    async def call(self, tool, args):
        if tool != "observe":
            return await super().call(tool, args)
        self.reads += 1
        if self.missing and self.reads == 1:
            if self.missing == "incomplete":
                return {"ok": True, "observation": None}
            return {"ok": False, "reason": self.missing}
        if self.takeover and self.reads == 2:
            self.state["control_epoch"] += 1
        reply = await super().call(tool, args)
        if self.state["mining"]["floor"] == 82 and self.reads % 2 == 0 and self.changes:
            self.changes -= 1
            reply["observation"]["mining"]["nodes"].pop(0)
        return reply


@pytest.fixture
def waits(monkeypatch):
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(descent.asyncio, "sleep", sleep)
    return delays


@pytest.mark.anyio
@pytest.mark.parametrize(("changes", "missing"), [(1, False), (0, "incomplete"), (0, "sample_timeout")])
async def test_read_retry_clears_the_transient_before_saving_any_intent(tmp_path, waits, changes, missing):
    world = PreflightWorld(changes=changes, missing=missing)
    loop = host(world, tmp_path / "mine.sqlite", LIMITS)
    assert (await loop.run(GOALS))["status"] == "completed"
    assert waits == [0.2]
    rows = loop.records()
    assert all(row["operation_id"] is None for row in rows if row["status"] == "paused")
    intents = [row for row in rows if row["status"] == "intent"]
    assert [row["operation_id"] for row in intents] == [args["operation_id"] for _, _, args in world.writes]
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]


@pytest.mark.anyio
async def test_new_sequence_without_effective_progress_never_refreshes_retry_budget(tmp_path, waits):
    world = PreflightWorld(changes=8)
    loop = host(world, tmp_path / "mine.sqlite", LIMITS)
    result = await loop.run(GOALS)
    assert result["reason"] == "mine_descent_no_progress"
    assert waits == [0.2, 0.5, 1] and world.reads == 8 and world.writes == []
    assert all(row["operation_id"] is None for row in loop.records())


@pytest.mark.anyio
async def test_takeover_during_preflight_is_neither_a_retry_nor_an_orphan(tmp_path, waits):
    world = PreflightWorld(changes=0, takeover=True)
    loop = host(world, tmp_path / "mine.sqlite", LIMITS)
    assert (await loop.run(GOALS))["reason"] == "control_changed"
    assert waits == [] and not world.writes
    assert all(row["operation_id"] is None for row in loop.records())


class UnreachableWorld(DescentWorld):
    def __init__(self, *, alternate=True, bad_proof=None, pickup=False):
        super().__init__()
        self.reenter(82)
        self.failed_id = "nearest"
        self.failures = 2
        self.bad_proof = bad_proof
        self.unavailable = False
        if not alternate:
            self.state["mining"]["nodes"].pop()
        if pickup:
            self.failed_id = "a" * 32
            self.state["pickups"] = [stack("(O)384", id=self.failed_id, target=tile(82, 1, 1), mine_level=82)]

    async def call(self, tool, args):
        if tool == "observe" and self.unavailable:
            return {"ok": False, "reason": "observation_unavailable"}
        if tool in {"mine_node", "mine_pickup"} and args["target_id"] == self.failed_id and self.failures:
            self.failures -= 1
            self.writes.append((82, tool, deepcopy(args)))
            frame = {"floor": 82, "visit_id": "visit-82", "target_id": self.failed_id, "hits": 0,
                     "position": tile(82, 0, 0), "picked_up": [], "inventory_gains": [], "pickup_batches": [],
                     "node_present" if tool == "mine_node" else "drop_present": True}
            after = dict(frame)
            if self.bad_proof == "receipt":
                after.pop("hits")
            if self.bad_proof == "backpack":
                self.gain("(O)384", 1)
            return {"status": "failed", "reason": "unreachable", "before": frame, "after": after,
                    **{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")}}
        result = await super().call(tool, args)
        if tool == "mine_node" and args["target_id"] == "farther":
            self.ladder()
        return result


@pytest.mark.anyio
@pytest.mark.parametrize("pickup", [False, True])
async def test_two_proven_failures_choose_another_safe_target_without_replay(tmp_path, waits, pickup):
    world = UnreachableWorld(pickup=pickup)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, LIMITS)
    assert (await loop.run(GOALS))["status"] == "completed"
    operations = [args["operation_id"] for _, _, args in world.writes]
    assert len(operations) == len(set(operations)) == 4
    failed = [row for row in loop.records() if row["status"] == "deferred"]
    assert [(row["operation_id"], row["evidence"]["reason"]) for row in failed] == [
        (operation, ROUTE_REJECTED) for operation in operations[:2]
    ]
    assert all(args["target_id"] == world.failed_id for _, _, args in world.writes[:2])
    assert world.writes[2][2]["target_id"] != world.failed_id
    assert waits == []
    assert (await host(world, journal, LIMITS).run(GOALS))["status"] == "completed"
    assert len(world.writes) == 4


@pytest.mark.anyio
@pytest.mark.parametrize("budget", [2, 5])
async def test_no_alternate_stops_and_only_new_topology_can_clear_avoidance(tmp_path, waits, budget):
    world = UnreachableWorld(alternate=False)
    limits = replace(LIMITS, max_actions=budget)
    journal = tmp_path / "mine.sqlite"
    result = await host(world, journal, limits).run(GOALS)
    reason = "mine_descent_action_budget" if budget == 2 else "mine_descent_no_alternative_route"
    assert result["reason"] == reason and result["operation_id"] is None
    assert (await host(world, journal, limits).run(GOALS))["reason"] == reason
    assert len(world.writes) == 2

    world.state["tiles"].append(terrain(82, 0, 1, "."))
    if budget == 2:
        assert (await host(world, journal, limits).run(GOALS))["reason"] == reason
        assert len(world.writes) == 2
    else:
        assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
        assert len(world.writes) == 4
    assert waits == []


@pytest.mark.anyio
@pytest.mark.parametrize("bad_proof", ["receipt", "backpack"])
async def test_unproven_no_effect_keeps_the_original_intent_pending(tmp_path, waits, bad_proof):
    world = UnreachableWorld(bad_proof=bad_proof)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, LIMITS)
    first = await loop.run(GOALS)
    assert first["reason"] == "effect_unverified" and first["operation_id"]
    assert not any(row["status"] == "deferred" for row in loop.records())
    world.unavailable = True
    assert (await host(world, journal, LIMITS).run(GOALS))["reason"] == "observation_unavailable"
    world.unavailable = False
    assert (await host(world, journal, LIMITS).run(GOALS)) == first
    assert len(world.writes) == 1 and waits == []
