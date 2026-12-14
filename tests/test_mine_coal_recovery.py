"""A coal bag can already be open when a local combat wave takes control."""
from copy import deepcopy
from dataclasses import replace

import pytest

from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, stack, terrain, tile

IDS = [str(i) * 32 for i in range(1, 7)]
COAL = "(O)382"


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["clean", "all_in", "ground_only", "disconnect", "takeover", "other_visit",
                                   "reused_id", "not_open", "debit", "unmatched", "wrong_quality", "missing"])
async def test_interrupted_coal_bag_tracks_only_its_own_remaining_drops(tmp_path, fault):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    mine, watch = state["mining"], state["mine_survival"]
    watch.update(enabled=True, min_health=35, clearance_supported=True, recovered_epoch=None,
                 interrupted_operation_id=None, reason=None)
    mine["nodes"] = []
    world.ladder()
    mine["rewards"] = [{"kind": "coal_bag", "state": "available", "target": tile(82, 2, 1),
                        "approach": tile(82, 2, 0), "id": "bag"}]
    state["tiles"].append(terrain(82, 2, 1, "."))
    state["inventory"]["items"].append(stack("(O)424", 2, slot=3))
    original = world.call
    received = 6 if fault == "all_in" else 0 if fault == "ground_only" else 4
    posted = reads = 0

    async def call(tool, args):
        nonlocal posted, reads
        if tool == "observe" and posted:
            reads += 1
            if reads == 2 and fault == "disconnect":
                raise ConnectionError("while fighting")
            if reads >= 2:
                watch.update(state="watching", reason=None, recovered_epoch=2)
                state["control_epoch"] = 2 if fault != "takeover" else 3
        if tool != "mine_reward":
            return await original(tool, args)
        assert not posted
        posted = 1
        world.writes.append((82, tool, deepcopy(args)))
        mine["rewards"][0]["state"] = "available" if fault == "not_open" else "consumed"
        watch.update(state="defending", interrupted_operation_id=args["operation_id"], reason="approaching_threat")
        state["control_epoch"] = 1
        if received:
            world.gain(COAL, received)
        if fault == "debit":
            next(row for row in state["inventory"]["items"] if row["item_id"] == "(O)424")["quantity"] -= 1
        if fault == "other_visit":
            mine["visit_id"] = "other"
        state["pickups"] = [stack(COAL, id=guid, target=tile(82, 2, 1), mine_level=82, chunk_count=1)
                            for guid in IDS[received:]]
        if fault == "wrong_quality":
            state["pickups"][0]["quality"] = 1
        if fault == "missing":
            state["pickups"].pop()
        expected = dict(item_id=COAL, quality=0, quantity=6)
        before = dict(floor=82, visit_id=args["visit_id"], target_id="bag", target=args["target"],
                      reward_kind="coal_bag", reward_state="available", picked_up=[], inventory_gain=0,
                      expected=expected, drop_ids=[])
        after = dict(before, reward_state="consumed", inventory_gain=received,
                     picked_up=[dict(expected, quantity=received)] if received else [],
                     drop_ids=IDS if fault != "reused_id" else [IDS[0]] * 6)
        if fault == "unmatched":
            after["target_id"] = "different-bag"
        return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                "status": "unknown", "reason": "mine_survival_interrupted", "before": before, "after": after}

    world.call = call
    journal = tmp_path / "coal.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective="depth")
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if fault == "disconnect":
        assert result["reason"] == "disconnected"
        loop = host(world, journal, limits)
        result = await loop.run(GOALS)
    if fault not in {"clean", "all_in", "ground_only", "disconnect"}:
        assert result["status"] == "paused" and len(world.writes) == 1
        assert not any(row["status"] == "observed" for row in loop.records())
        return
    assert result["status"] == "completed", result
    assert [tool for _, tool, _ in world.writes] == ["mine_reward", *(["mine_pickup"] * (6 - received)), "mine_transition"]
    assert {args["target_id"] for _, tool, args in world.writes if tool == "mine_pickup"} == set(IDS[received:])
    assert sum(item["quantity"] for item in state["inventory"]["items"] if item["item_id"] == COAL) == 6
    assert len({args["operation_id"] for _, _, args in world.writes}) == len(world.writes)
    count = len(world.writes)
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert count == len(world.writes)
