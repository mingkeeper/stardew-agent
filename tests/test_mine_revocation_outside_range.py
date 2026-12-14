"""A refused approach can settle when the original actor remains visible outside range."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_mine_descent import _ledger
from stardew_agent.season_mine_recovery import route_target
from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", [
    "outside", "bounded", "nearby_other", "missing_actor", "bad_position", "takeover", "missing_proof",
    "seq_gap", "one_clear_frame",
])
async def test_revoked_approach_outside_range_still_needs_native_proof(tmp_path, case):
    world = DescentWorld()
    world.reenter(81)
    frame, mine = world.state, world.state["mining"]
    frame["player"].update(tile(81, 10, 4))
    start, stopped = tile(81, 10, 4), tile(81, 8, 4)
    watch = frame["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=None, interrupted_operation_id=None,
                 reason=None, engagement_probe={"reason": "clearance_route", "visit_id": "visit-81", "control_epoch": 0,
                                               "target": {"id": "brute", "ground_eligible": True,
                                                          "flying": False, "charging": False}})
    actor = {"id": "brute", "health": 160, "target": tile(81, 13, 8)}
    stone = {"id": "stone", "item_id": "(O)760", "target": tile(81, 12, 8), "remaining_durability": 4}
    mine.update(nodes=[stone], monsters=[actor], transitions=[], weeds=[])
    path = [tile(81, x, y) for x, y in [(9, 4), (8, 4), (8, 5), (8, 6), (8, 7), (9, 7), (9, 8), (10, 8), (11, 8)]]
    frame["tiles"] = [terrain(81, cell["x"], cell["y"], ".") for cell in [start, *path]]
    frame["tiles"].append(terrain(81, 12, 8, "n"))
    route = {"visit_id": "visit-81", "control_epoch": 0, "start": start, "stand": path[-1],
             "target": stone["target"], "target_id": stone["id"], "path": path, "monster_id": "brute",
             "engagement_stand": stone["target"], "engagement_path": [*path, stone["target"]],
             "required_hits": 2, "hit_stamina": 2, "guarded_approach": [path[-1]]}
    mine["engagement_node_routes"] = [route]
    if case == "outside":
        mine["nodes"].append({"id": "gold", "item_id": "(O)764", "target": tile(81, 7, 4), "remaining_durability": 3})
        frame["tiles"].append(terrain(81, 7, 4, "n"))
    native = world.call
    attempts = []
    polls = 0

    async def call(tool, args):
        nonlocal polls
        if tool == "observe":
            if attempts and not mine["engagement_node_routes"]:
                polls += 1
                if case == "seq_gap":
                    frame["seq"] += 1
                if polls == 3 and case == "one_clear_frame":
                    actor["target"] = tile(81, 13, 7)
                if polls == 2 and case == "takeover":
                    frame["control_epoch"] += 1
                    watch.update(state="disabled", enabled=False, reason="player_takeover")
            return await native(tool, args)
        if tool != "mine_node" or args.get("target_id") != stone["id"]:
            return await native(tool, args)
        assert "engagement_route" in args and len(attempts) < 2
        attempts.append(args["operation_id"])
        world.writes.append((81, tool, deepcopy(args)))
        polls = 0
        origin = {key: frame["player"][key] for key in ("map_id", "x", "y")}
        frame["player"].update(stopped)
        mine["engagement_node_routes"] = []
        watch["engagement_probe"]["reason"] = "no_nearby_monster"
        actor["target"] = tile(81, 13, 8)
        if case == "nearby_other":
            mine["monsters"].append({"id": "other", "health": 100, "target": tile(81, 8, 10)})
        if case == "missing_actor":
            mine["monsters"].clear()
        if case == "bad_position":
            actor["target"].pop("x")
        bound = {"floor": 81, "visit_id": "visit-81", "target_id": stone["id"], "hits": 0,
                 "node_present": True, "remaining_durability": 4, "picked_up": [], "pickup_batches": [],
                 "inventory_gains": [], "ground": []}
        after = {**bound, "position": stopped}
        if case != "missing_proof":
            after["node_strike"] = "not_invoked"
        return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                "status": "failed", "reason": "mine_engagement_route_unverified",
                "before": {**bound, "position": origin}, "after": after}

    world.call = call
    limits = replace(LIMITS, start_floor=81, finish_floor=81 if case == "outside" else 82)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if case == "bounded":
        for _ in range(2):
            assert result["status"] == "paused" and result["operation_id"] is None, result
            actor["target"] = tile(81, 13, 7)
            mine["engagement_node_routes"] = [{**route, "start": stopped, "path": path[2:],
                                               "engagement_path": [*path[2:], stone["target"]], "guarded_approach": []}]
            loop = host(world, journal, limits)
            result = await loop.run(GOALS)
    rows = loop.records()
    settlements = [row for row in rows if row["status"] == "deferred"]
    if case in {"outside", "bounded"}:
        assert [row["operation_id"] for row in settlements] == attempts
        assert all(row["evidence"]["reason"] == "mine_descent_cancelled_no_hit" for row in settlements)
        last = settlements[-1]
        prefix = rows[:rows.index(last) + 1]
        assert _ledger(last["evidence"]["after"], prefix, {"limits": limits.document()})[:2] == (len(attempts), 0)
        if case == "bounded":
            assert len(attempts) == len(set(attempts)) == 2
            assert route_target("mine_node", {"target_id": stone["id"], "target": stone["target"]}) in (
                _ledger(last["evidence"]["after"], prefix, {"limits": limits.document()})[4]
            )
        else:
            assert result["status"] == "completed" and len(attempts) == 1
            assert world.writes[-1][2]["target_id"] == "gold" and world.writes[-1][2]["operation_id"] != attempts[0]
    else:
        assert result["status"] == "paused" and result["operation_id"] == attempts[0], result
        assert not settlements and len(attempts) == 1
