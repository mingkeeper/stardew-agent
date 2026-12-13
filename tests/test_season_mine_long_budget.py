"""Forty mine visits share one budget and journal across bounded host invocations."""

from collections import Counter
from dataclasses import replace
from uuid import uuid4

import pytest

from stardew_agent.season_mine_descent import MineDescentLimits, make_mine_descent_policy

from test_season_loop import GOALS
from test_season_mine_descent import DescentWorld, host, stack, terrain, tile

LIMITS = MineDescentLimits(80, 120, 2400, 240, 80, 35, 10)


class FortyFloors(DescentWorld):
    def __init__(self):
        super().__init__()
        self.state["mine_survival"].update(remaining_ms=120_000, min_health=35)
        self.renewals = 0

    def reenter(self, floor):
        super().reenter(floor)
        self.state["tiles"] = [terrain(floor, x, 0, ".") for x in range(7)]
        self.state["mining"].update(rewards=[], weeds=[], nodes=[])
        # This budget fixture revisits previously cleared milestones. Initial
        # special claims take an action and are covered by the reward fixture.
        if floor == 100:
            self.state["mining"]["special_reward"] = {
                "kind": "stardrop", "received": True, "chest_consumed": True, "base_max_stamina": 304,
            }
        elif floor == 120:
            self.state["mining"]["special_reward"] = {
                "kind": "skull_key", "received": True, "chest_consumed": True,
            }
        self.state["pickups"] = []
        if floor < 120:
            self.ladder()
            self.node("gold", "(O)764", 4, 3)
            self.node("gem", "(O)765", 5, 3)
            self.state["pickups"] = [
                stack("(O)384", id=f"{floor * 10 + x:032x}", target=tile(floor, x, 1), mine_level=floor, chunk_count=1)
                for x in range(1, 4)
            ]

    async def call(self, tool, args):
        if tool == "mine_survival":
            assert args["mode"] == "renew" and args["lease_seconds"] == 120
            assert args["session_id"] == self.state["session_id"] and args["control_epoch"] == self.state["control_epoch"]
            assert args["operation_id"]
            self.renewals += 1
            self.state["mine_survival"]["remaining_ms"] = 120_000
            return {"status": "succeeded", "reason": "mine_survival_renewed"}
        result = await super().call(tool, args)
        if tool == "observe":
            # Exercise the native lease guard using strictly local synthetic data.
            return {**result, "backend": "live", "capabilities": {"bridge_build": "synth-only"}}
        minutes = 6 * 60 + len(self.writes) * 3
        self.state["game_time"] = minutes // 60 * 100 + minutes % 60
        self.state["mine_survival"]["remaining_ms"] -= 490
        return result


@pytest.mark.anyio
@pytest.mark.parametrize("budget", [192, 205, 240])
async def test_forty_floor_budget_across_invocations_and_external_lease(tmp_path, budget):
    limits = replace(LIMITS, max_actions=budget)
    world = FortyFloors()
    journal = tmp_path / "descent.sqlite"
    first = host(world, journal, limits)
    assert (await first.run(GOALS))["reason"] == "action_limit"
    assert len(world.writes) == 192 and world.state["mining"]["floor"] == 112
    prefix = first.records()

    short_lease = host(world, journal, limits)
    assert (await short_lease.run(GOALS))["reason"] == "mine_survival_lease_short"
    assert len(world.writes) == 192
    renewal = {"mode": "renew", "lease_seconds": 120, "operation_id": uuid4().hex,
               "session_id": world.state["session_id"], "control_epoch": world.state["control_epoch"]}
    assert (await world.call("mine_survival", renewal))["reason"] == "mine_survival_renewed"

    resumed = host(world, journal, limits)
    result = await resumed.run(GOALS)
    assert len(world.writes) == budget and world.renewals == 1
    assert resumed.records()[:len(prefix)] == prefix
    if budget < 240:
        assert result["reason"] == "mine_descent_action_budget"
        changed = replace(limits, max_actions=budget + 1)
        assert (await host(world, journal, changed).run(GOALS))["reason"] == "mine_descent_limits_changed"
        assert (await host(world, journal, limits).run(GOALS))["reason"] == "mine_descent_action_budget"
        assert len(world.writes) == budget
        return

    assert result["status"] == "completed"
    assert world.state["mining"]["floor"] == 120
    assert [floor for floor, tool, _ in world.writes if tool == "mine_transition"] == list(range(80, 120))
    assert Counter(tool for _, tool, _ in world.writes) == {"mine_transition": 40, "mine_node": 80, "mine_pickup": 120}
    assert world.state["player"]["energy"] == 110
    records = resumed.records()
    intents = [row for row in records if row["status"] == "intent"]
    assert [row["operation_id"] for row in intents] == [args["operation_id"] for _, _, args in world.writes]
    assert len({row["operation_id"] for row in intents}) == budget
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert resumed.records() == records and len(world.writes) == budget


def test_explicit_long_descent_still_has_a_finite_admission_limit():
    world = FortyFloors()
    with pytest.raises(ValueError, match="invalid mine descent limits"):
        make_mine_descent_policy(world.call, replace(LIMITS, max_actions=513))


@pytest.mark.anyio
@pytest.mark.parametrize("floor", [100, 120])
async def test_prior_milestone_claim_without_native_evidence_does_not_continue(tmp_path, floor):
    world = FortyFloors()
    world.reenter(floor)
    del world.state["mining"]["special_reward"]
    limits = replace(LIMITS, start_floor=floor)
    result = await host(world, tmp_path / "milestone.sqlite", limits).run(GOALS)
    assert (result["status"], result["reason"]) == ("paused", "mine_descent_reward_unverified")
    assert not world.writes
