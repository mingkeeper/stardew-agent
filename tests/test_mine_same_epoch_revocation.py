"""Keep same-generation engagement revocation distinct from native handoff."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _ledger
from test_mcp_server import anyio_backend
from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", [
    "retry", "reopen", "oscillating", "changed_stone", "changed_inventory",
    "manual", "false_calmed", "preflight",
])
async def test_same_epoch_revocation_waits_for_two_fresh_witnesses(tmp_path, case):
    world = DescentWorld()
    world.reenter(82)
    frame, mine = world.state, world.state["mining"]
    watch = frame["mine_survival"]
    frame["player"].update(tile(82, 4, 6))
    frame["tiles"] = [terrain(82, 4, y, "n" if y == 8 else ".") for y in range(6, 12)]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=None,
                 interrupted_operation_id=None, reason=None)
    mine["monsters"] = [{"id": "slime", "health": 205, "target": tile(82, 4, 12)}]
    stone = {"id": "stone", "item_id": "(O)760", "target": tile(82, 4, 8), "remaining_durability": 4}
    mine["nodes"] = [stone]
    route = {"visit_id": "visit-82", "control_epoch": 0, "start": tile(82, 4, 6), "stand": tile(82, 4, 7),
             "target": stone["target"], "target_id": stone["id"], "path": [tile(82, 4, 7)], "monster_id": "slime",
             "engagement_stand": tile(82, 4, 11), "engagement_path": [tile(82, 4, y) for y in range(7, 12)],
             "required_hits": 2, "hit_stamina": 2}
    mine["engagement_node_routes"] = [route]
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            if world.writes:
                reads += 1
                watch["remaining_ms"] -= 100
                if case == "reopen" and len(world.writes) == 1 and reads == 3:
                    raise ConnectionError("lose stream after the first ready frame")
                if case == "oscillating":
                    ready = reads >= 2 and reads % 2 == 0
                elif case == "preflight":
                    ready = 2 <= reads <= 3
                else:
                    ready = reads >= 2
                mine["engagement_node_routes"] = [route] if ready else []
                if reads == 2:
                    if case == "changed_stone":
                        stone["remaining_durability"] -= 1
                    elif case == "changed_inventory":
                        world.gain("(O)390", 1)
                    elif case == "manual":
                        frame["control_epoch"] += 1
                        watch.update(enabled=False, state="disabled", reason="player_takeover")
                    elif case == "false_calmed":
                        frame["control_epoch"] += 2
            return await native(tool, args)
        assert tool == "mine_node" and args["engagement_route"] == route
        assert len(world.writes) < 2
        world.writes.append((82, tool, deepcopy(args)))
        reads = 0
        mine["engagement_node_routes"] = []
        world.gain("(O)390", 1)
        position = tile(82, 4, 6)
        bound = {"floor": 82, "visit_id": "visit-82", "target_id": "stone", "hits": 0,
                 "node_present": True, "remaining_durability": 4, "position": position,
                 "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        after = {**bound, "node_strike": "not_invoked",
                 "inventory_gains": [{"item_id": "(O)390", "quality": 0, "quantity": 1}]}
        return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                "status": "failed", "reason": "mine_engagement_route_unverified", "before": bound, "after": after}

    world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_actions=8)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if case == "reopen":
        assert result["reason"] == "disconnected" and len(world.writes) == 1
        loop = host(world, journal, limits)
        result = await loop.run(GOALS)
    rows = loop.records()
    deferred = [row for row in rows if row["status"] == "deferred"]
    operations = [args["operation_id"] for _, _, args in world.writes]
    if case in {"retry", "reopen"}:
        assert result["status"] == "paused" and result["operation_id"] is None
        assert len(operations) == len(set(operations)) == 2
        assert [row["operation_id"] for row in deferred] == operations
        assert all(args["control_epoch"] == 0 for _, _, args in world.writes)
        last = deferred[-1]["evidence"]["after"]
        terms = {"limits": limits.document()}
        assert _ledger(last, rows, terms)[:2] == (2, 0)
        forged = deepcopy(rows)
        last_deferred = next(row for row in reversed(forged) if row["status"] == "deferred")
        last_deferred["evidence"]["same_epoch_route_sample"]["mining"]["engagement_node_routes"] = []
        with pytest.raises(SeasonPaused, match="engagement_strike_unverified"):
            _ledger(last, forged, terms)
        assert (await host(world, journal, limits).run(GOALS))["operation_id"] is None
        assert len(world.writes) == 2
    elif case == "preflight":
        deferred_row, = deferred
        assert deferred_row["operation_id"] == operations[0]
        assert len(operations) == 1
    else:
        assert not deferred and len(operations) == 1
        assert result["operation_id"] == operations[0]
        if case == "oscillating":
            assert result["reason"] == "mine_descent_local_clearance_timeout" and reads == 17
