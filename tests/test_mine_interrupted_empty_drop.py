"""An interrupted, removed stone can prove hits without proving its drops."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _ledger
from stardew_agent.season_mine_descent_evidence import mine_interrupted_node

from test_season_mine_descent import DescentWorld, GOALS, LIMITS, floor_82_interruption, host, stack


@pytest.mark.parametrize("with_active_sample", [False, True])
def test_observed_break_without_native_drops_credits_only_hits(with_active_sample):
    before, current, args, receipt = floor_82_interruption()
    receipt["after"].update(hits=2, node_present=False)
    current["mining"]["nodes"] = []
    active = deepcopy(current)
    active.update(seq=current["seq"] - 1, control_epoch=1)
    active["mine_survival"].update(state="defending", recovered_epoch=None, remaining_ms=59_000)
    current["inventory"]["items"].append(stack("(O)767", slot=3))
    intent = {"operation_id": args["operation_id"], "evidence": {
        "tool": "mine_node", "before": before, "arguments": args,
    }}

    assert mine_interrupted_node(intent, receipt, current, [active] if with_active_sample else []) == {
        "reason": "mine_descent_interrupted_node_broken", "hits": 2, "pickup_batches": [], "pickup_status": "unknown",
    }


@pytest.mark.parametrize("fault", ["takeover", "later_takeover", "reappeared", "missing_ground", "unbound_hit", "unknown_gain"])
def test_break_without_drop_data_still_requires_a_scoped_receipt_and_control_chain(fault):
    before, current, args, receipt = floor_82_interruption()
    receipt["after"].update(hits=2, node_present=False)
    current["mining"]["nodes"] = []
    if fault == "takeover":
        current["mine_survival"].update(recovered_epoch=None, interrupted_operation_id=None)
    elif fault == "later_takeover":
        current.update(control_epoch=4)
        current["mine_survival"].update(recovered_epoch=4, interrupted_operation_id=None)
    elif fault == "reappeared":
        current["mining"]["nodes"].append({**before["mining"]["nodes"][0], "id": "replacement"})
    elif fault == "missing_ground":
        receipt["after"].pop("ground")
    elif fault == "unbound_hit":
        receipt["after"]["target_id"] = "different"
    elif fault == "unknown_gain":
        receipt["after"]["inventory_gains"] = [stack("(O)767")]
    intent = {"operation_id": args["operation_id"], "evidence": {
        "tool": "mine_node", "before": before, "arguments": args,
    }}
    with pytest.raises(SeasonPaused, match="mine_descent_interrupted_node_unverified"):
        mine_interrupted_node(intent, receipt, current, [])


class InterruptedBreak(DescentWorld):
    def __init__(self):
        super().__init__()
        self.reenter(82)
        self.state["mining"]["nodes"] = []
        self.node("stone", "(O)44", 4, 4)
        self.state["mine_survival"].update(min_health=55, interrupted_operation_id=None, recovered_epoch=None, reason=None)

    async def call(self, tool, args):
        if tool == "observe":
            return await super().call(tool, args)
        assert tool == "mine_node" and not self.writes
        assert args["max_hits"] == 2
        self.writes.append((82, tool, dict(args)))
        self.state["mining"]["nodes"] = []
        self.state["player"]["energy"] -= 4
        self.state["control_epoch"] = 1
        self.state["mine_survival"].update(state="defending", interrupted_operation_id=args["operation_id"])
        native = {"floor": 82, "visit_id": "visit-82", "target_id": "stone", "node_present": True,
                  "hits": 0, "ground": [], "picked_up": [], "pickup_batches": [], "inventory_gains": []}
        return {**args, "status": "unknown", "reason": "mine_survival_interrupted", "before": native,
                "after": {**native, "hits": 2, "node_present": False}}


@pytest.mark.anyio
async def test_new_journal_recovers_original_intent_and_books_two_hits_once(tmp_path):
    world = InterruptedBreak()
    journal = tmp_path / "mine.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=82, max_hits=2)
    interrupted = await host(world, journal, limits).run(GOALS)
    assert interrupted["reason"] == "mine_survival_interrupted"

    world.state["control_epoch"] = 2
    world.state["mine_survival"].update(state="watching", recovered_epoch=2, remaining_ms=55_000)
    world.gain("(O)767", 1)
    resumed = host(world, journal, limits)
    assert (await resumed.run(GOALS, resume_control=True))["status"] == "completed"
    records = resumed.records()
    [intent] = [row for row in records if row["status"] == "intent"]
    [settled] = [row for row in records if row["status"] == "deferred"]
    assert settled["operation_id"] == intent["operation_id"] == interrupted["operation_id"]
    assert settled["evidence"]["hits"] == 2
    assert settled["evidence"]["pickup_batches"] == [] and settled["evidence"]["pickup_status"] == "unknown"
    assert _ledger(world.state, records, intent["metadata"]["mine_descent"])[:2] == (1, 2)
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert len(world.writes) == 1 and resumed.records() == records
