"""A completed native sweep keeps its original intent through defense."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _ledger
from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, stack, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", [
    "normal", "pickup", "reopen", "wrong_target", "no_coverage", "bad_durability", "still_present",
    "missing_drop", "wrong_drop_owner", "missing_active", "takeover", "wrong_visit",
])
async def test_interrupted_sweep_keeps_its_effect_without_replay(tmp_path, case):
    world = DescentWorld()
    world.reenter(81)
    state = world.state
    mine, watch = state["mining"], state["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=None,
                 interrupted_operation_id=None, reason=None)
    mine["weeds"][0]["remaining_durability"] = 0
    source = deepcopy(mine["weeds"][0])
    world.weed(4, 0)
    state["tiles"][4] = terrain(81, 4, 0, "w")
    native = world.call
    operation = None
    polls = 0

    async def call(tool, args):
        nonlocal operation, polls
        if tool == "observe" and operation is not None and state["mining"]["floor"] == 81:
            polls += 1
            if polls == 2:
                if case == "reopen":
                    raise ConnectionError("stream ended after the active frame")
                if case in {"pickup", "wrong_drop_owner"}:
                    state["pickups"] = [stack("(O)766", id="d" * 32, target=tile(81, 1, 0), mine_level=81,
                                              source_operation_id=operation if case == "wrong_drop_owner" else None)]
            if polls >= 3:
                state["control_epoch"] = 3 if case == "takeover" else 2
                watch.update(state="watching", reason=None, recovered_epoch=2)
                if polls == 3 and case in {"pickup", "missing_drop", "wrong_drop_owner"}:
                    world.gain("(O)766", 1)
                    state["pickups"] = []
            return await native(tool, args)

        assert tool != "mine_scythe" or operation is None
        receipt = await native(tool, args)
        if tool == "mine_scythe":
            operation = args["operation_id"]
            assert receipt["after"]["swings"] == 1 and len(receipt["after"]["cleared"]) == 2
            receipt.update(status="unknown", reason="mine_survival_interrupted")
            state["control_epoch"] = 2 if case == "missing_active" else 1
            watch.update(state="watching" if case == "missing_active" else "defending",
                         reason=None if case == "missing_active" else "approaching_threat",
                         recovered_epoch=2 if case == "missing_active" else None, interrupted_operation_id=operation)
            if case == "wrong_target":
                receipt["after"]["target_id"] = "other-weed"
            if case == "no_coverage":
                receipt["after"]["swept_tiles"].remove(args["target"])
            if case == "bad_durability":
                receipt["before"]["remaining_durability"] += 1
            if case == "still_present":
                mine["weeds"].append(source)
            if case == "wrong_visit":
                mine["visit_id"] = "some-other-visit"
        return receipt

    world.call = call
    limits = replace(LIMITS, start_floor=81, finish_floor=82)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if case == "reopen":
        assert result["reason"] == "disconnected" and len(world.writes) == 1
        loop = host(world, journal, limits)
        result = await loop.run(GOALS)
    rows = loop.records()
    outcomes = [row for row in rows if row["status"] == "deferred" and row["operation_id"] == operation]
    if case not in {"normal", "pickup", "reopen"}:
        assert result["status"] == "paused" and result["operation_id"] == operation, result
        assert not outcomes and len(world.writes) == 1
        return

    assert result["status"] == "completed", result
    outcome, = outcomes
    assert outcome["evidence"]["swings"] == 1
    assert outcome["evidence"]["independent_inventory_gains"] == (
        [{"item_id": "(O)766", "quality": 0, "quantity": 1}] if case == "pickup" else []
    )
    assert [(tool, args["control_epoch"]) for _, tool, args in world.writes] == [("mine_scythe", 0), ("mine_transition", 2)]
    assert world.writes[-1][2]["operation_id"] != operation
    prefix = rows[:rows.index(outcome) + 1]
    after, terms = outcome["evidence"]["after"], {"limits": limits.document()}
    assert _ledger(after, prefix, terms)[:2] == (1, 0)
    edited = deepcopy(prefix)
    edited[-1]["evidence"]["swings"] = 0
    with pytest.raises(SeasonPaused, match="scythe_unverified"):
        _ledger(after, edited, terms)
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert len(world.writes) == 2
