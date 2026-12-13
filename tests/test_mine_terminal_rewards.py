"""Terminal mine floors use native reward evidence, including effects outside the bag."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonLoop

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, stack, tile


class RewardFloor(DescentWorld):
    def __init__(self, floor, *, fault=None):
        super().__init__()
        self.reenter(floor)
        self.fault = fault
        self.special = {100: "stardrop", 120: "skull_key"}.get(floor)
        self.item = {90: "(W)8", 100: "(O)434", 110: "(B)514", 120: "(O)4"}[floor]
        self.pending_reads = 0
        self.state["player"]["max_energy"] = 270
        self.state["mining"]["rewards"] = [] if fault in {"missing", "already", "key_only"} else [
            {"id": "chest-floor", "kind": "chest", "target": tile(floor, 0, 1),
             "approach": tile(floor, 0, 0), "state": "available"}
        ]
        self.state["player"].update(tile(floor, 0, 0))
        if fault == "unreachable":
            self.state["mining"]["rewards"][0]["approach"] = None
        if self.special and fault != "old_bridge":
            self.state["mining"]["special_reward"] = self.evidence(fault == "already")
        if fault == "key_only":
            self.state["mining"]["special_reward"]["received"] = True
        if self.special and self.state["mining"]["rewards"]:
            self.state["mining"]["rewards"][0]["native_reward"] = self.special

    def evidence(self, received):
        proof = {"kind": self.special, "chest_consumed": received, "received": received}
        if self.special == "stardrop":
            proof["base_max_stamina"] = 304 if received else 270
        return proof

    async def call(self, tool, args):
        if tool == "observe" and self.pending_reads:
            self.pending_reads -= 1
            if not self.pending_reads:
                self.state["mining"]["special_reward"] = self.evidence(True)
        if tool != "mine_reward":
            return await super().call(tool, args)
        if not self.special:
            receipt = await super().call(tool, args)
            # Use the actual ordinary floor prize in both inventory and receipt.
            self.state["inventory"]["items"][-1]["item_id"] = self.item
            receipt["after"]["picked_up"] = [stack(self.item)]
            return receipt
        mining = self.state["mining"]
        floor, visit = mining["floor"], mining["visit_id"]
        self.writes.append((floor, tool, args))
        reward, = mining["rewards"]
        assert reward["target"] == args["target"] and reward["id"] == args["target_id"]
        before = {"floor": floor, "visit_id": visit, "target_id": reward["id"], "target": reward["target"],
                  "reward_kind": "chest", "reward_state": "available", "special_reward": self.evidence(False)}
        reward["state"] = "consumed"
        mining["special_reward"] = self.evidence(True)
        if self.special == "stardrop":
            self.state["player"].update(energy=304, max_energy=304)
        after = {**before, "reward_state": "consumed", "picked_up": [], "inventory_gain": 0,
                 "native_reward": self.special, "special_reward": self.evidence(True)}
        if self.fault == "no_native_receipt":
            after["native_reward"] = None
        if self.fault == "wrong_receipt_visit":
            after["visit_id"] = "wrong-visit"
        if self.fault == "wrong_stamina":
            mining["special_reward"]["base_max_stamina"] = after["special_reward"]["base_max_stamina"] = 303
        if self.fault == "no_observed_effect":
            mining["special_reward"]["received"] = False
        if self.fault == "delayed_effect":
            mining["special_reward"]["received"] = False
            self.pending_reads = 2
        if self.fault == "unknown_menu":
            self.state.update(menu="DialogueBox", menu_state={"kind": "unknown"})
        if self.fault == "exit_before_settlement":
            self.state["social"]["event_state"]["controllable"] = False
        if self.fault == "disconnect":
            self.lose_observation = True
        return {**{key: args[key] for key in ("session_id", "control_epoch", "operation_id", "target")},
                "status": "succeeded", "reason": "mine_reward_collected", "before": before, "after": after}


@pytest.mark.anyio
@pytest.mark.parametrize("floor", [90, 100, 110, 120])
async def test_terminal_reward_is_collected_before_completion_and_not_repeated(tmp_path, floor):
    world = RewardFloor(floor)
    settings = replace(LIMITS, start_floor=floor, finish_floor=floor)
    journal = tmp_path / "reward.sqlite"
    assert (await host(world, journal, settings).run(GOALS))["status"] == "completed"
    assert (await host(world, journal, settings).run(GOALS))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_reward"]
    assert (world.item in {row["item_id"] for row in world.state["inventory"]["items"]}) == (not world.special)


@pytest.mark.anyio
@pytest.mark.parametrize("floor", [100, 120])
async def test_arrival_at_terminal_floor_does_not_end_before_native_reward(tmp_path, floor):
    world = RewardFloor(floor)
    rewards = deepcopy(world.state["mining"])
    world.reenter(floor - 1)
    world.ladder()
    base_call = world.call

    async def call(tool, args):
        receipt = await base_call(tool, args)
        if tool == "mine_transition":
            world.state["mining"] = rewards
        return receipt

    world.call = call
    settings = replace(LIMITS, start_floor=floor - 1, finish_floor=floor)
    result = await host(world, tmp_path / "arrival.sqlite", settings).run(GOALS)
    assert result["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_transition", "mine_reward"]


@pytest.mark.anyio
async def test_first_stardrop_claim_allows_subsequent_descent_in_same_journal(tmp_path):
    world = RewardFloor(100)
    world.ladder()
    settings = replace(LIMITS, start_floor=100, finish_floor=101)
    journal = tmp_path / "descent-after-reward.sqlite"
    assert (await host(world, journal, settings).run(GOALS))["status"] == "completed"
    assert (await host(world, journal, settings).run(GOALS))["status"] == "completed"
    assert [(floor, tool) for floor, tool, _ in world.writes] == [(100, "mine_reward"), (100, "mine_transition")]


@pytest.mark.anyio
@pytest.mark.parametrize("floor", [100, 120])
@pytest.mark.parametrize("fault", ["missing", "old_bridge", "unreachable", "no_native_receipt", "wrong_receipt_visit",
                                   "no_observed_effect", "exit_before_settlement", "unknown_menu"])
async def test_terminal_special_reward_missing_or_conflicting_evidence_pauses(tmp_path, floor, fault):
    world = RewardFloor(floor, fault=fault)
    settings = replace(LIMITS, start_floor=floor, finish_floor=floor)
    journal = tmp_path / "reward.sqlite"
    assert (await host(world, journal, settings).run(GOALS))["status"] == "paused"
    writes = len(world.writes)
    assert writes == int(fault not in {"missing", "old_bridge", "unreachable"})
    assert (await host(world, journal, settings).run(GOALS))["status"] == "paused"
    assert len(world.writes) == writes


@pytest.mark.anyio
@pytest.mark.parametrize("floor", [100, 120])
async def test_previously_claimed_special_reward_with_native_record_needs_no_new_chest(tmp_path, floor):
    world = RewardFloor(floor, fault="already")
    settings = replace(LIMITS, start_floor=floor, finish_floor=floor)
    assert (await host(world, tmp_path / "reward.sqlite", settings).run(GOALS))["status"] == "completed"
    assert not world.writes


@pytest.mark.anyio
async def test_existing_terminal_key_without_chest_history_and_delayed_new_key(tmp_path):
    settings = replace(LIMITS, start_floor=120, finish_floor=120)
    for fault, expected_writes in (("key_only", 0), ("delayed_effect", 1)):
        world = RewardFloor(120, fault=fault)
        assert (await host(world, tmp_path / f"{fault}.sqlite", settings).run(GOALS))["status"] == "completed"
        assert len(world.writes) == expected_writes


@pytest.mark.anyio
async def test_stardrop_requires_the_exact_native_base_stamina_gain(tmp_path):
    world = RewardFloor(100, fault="wrong_stamina")
    settings = replace(LIMITS, start_floor=100, finish_floor=100)
    result = await host(world, tmp_path / "stamina.sqlite", settings).run(GOALS)
    assert (result["status"], result["reason"]) == ("paused", "mine_descent_reward_unverified")
    assert len(world.writes) == 1


@pytest.mark.anyio
async def test_legacy_terminal_completion_without_native_key_stays_unverified(tmp_path):
    world = RewardFloor(120, fault="missing")
    settings = replace(LIMITS, start_floor=120, finish_floor=120)
    journal = tmp_path / "old-completion.sqlite"

    async def old_decision(*_):
        return None

    old = SeasonLoop(world.call, journal, run_id="descent", decide=old_decision, observe_interval=0)
    assert (await old.run(GOALS))["status"] == "completed"
    result = await host(world, journal, settings).run(GOALS)
    assert (result["status"], result["reason"]) == ("paused", "mine_descent_reward_unverified")
    assert not world.writes


@pytest.mark.anyio
@pytest.mark.parametrize("changed", [None, "save", "visit", "control"])
async def test_special_reward_receipt_resumes_without_repeating_action(tmp_path, changed):
    world = RewardFloor(120, fault="disconnect")
    settings = replace(LIMITS, start_floor=120, finish_floor=120)
    journal = tmp_path / "reward.sqlite"
    assert (await host(world, journal, settings).run(GOALS))["status"] == "paused"
    if changed == "save":
        world.state["save_key"] = "different-save"
    if changed == "visit":
        world.state["mining"]["visit_id"] = "new-visit"
    if changed == "control":
        world.state["control_epoch"] += 1
    result = await host(world, journal, settings).run(GOALS)
    assert result["status"] == ("completed" if changed is None else "paused")
    assert [tool for _, tool, _ in world.writes] == ["mine_reward"]
