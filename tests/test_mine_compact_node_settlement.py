"""Settle only certified compact mine-node route rejections."""

from copy import deepcopy

import pytest

from stardew_agent.season_mine_descent import _ledger
from stardew_agent.season_loop import SeasonPaused
from test_mcp_server import anyio_backend
from test_mine_compact_ladder_route import FarLadder, limits
from test_mine_compact_target_routes import remote_world
from test_season_mine_descent import DescentWorld, GOALS, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ladder", "target_clearance", "target_direct"])
@pytest.mark.parametrize("fault", [None, "disconnect"])
async def test_compact_rejection_settles_once_and_avoids_the_blocker(tmp_path, kind, fault):
    await run_rejection(tmp_path, kind, fault)


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [
    "marker", "epoch", "visit", "stone", "tool", "position", "unbalanced", "partial", "unknown", "wrong_reason", "hit",
])
async def test_compact_rejection_requires_native_proof(tmp_path, fault):
    await run_rejection(tmp_path, "target_clearance", fault)


@pytest.mark.anyio
async def test_compact_rejection_replans_to_another_target(tmp_path):
    await run_rejection(tmp_path, "target_direct", "alternate")


async def run_rejection(tmp_path, kind, fault):
    if kind == "ladder":
        world = FarLadder("stone")
    else:
        obstacles = [(24, "stone", 4)] if kind == "target_clearance" else []
        world, _ = remote_world(obstacles=obstacles)
        world.state["mining"]["transitions"] = []
        world.state["mining"]["ladder_routes"] = []
    state = world.state
    mine = state["mining"]
    native = world.call
    attempts = 0

    async def call(tool, args):
        nonlocal attempts
        if tool == "mine_transition" and fault == "alternate":
            return await DescentWorld.call(world, tool, args)
        if tool != "mine_node":
            return await native(tool, args)
        attempts += 1
        assert attempts <= 2
        world.writes.append((82, tool, deepcopy(args)))
        route_key = "ladder_route" if kind == "ladder" else "target_route"
        proof = args[route_key]
        source = next(node for node in mine["nodes"] if node["id"] == args["target_id"])
        start = state["player"]["x"]
        energy = state["player"]["energy"]
        original = {
            "floor": 82, "visit_id": "visit-82", "target_id": args["target_id"],
            "position": tile(82, start, 0), "node_present": True, "hits": 0,
            "health": state["player"]["health"], "stamina": energy,
            "remaining_durability": source["remaining_durability"],
            "picked_up": [], "pickup_batches": [], "ground": [], "inventory_gains": [],
        }
        end = 1
        state["player"].update(tile(82, end, 0))
        if start != end:
            state["tiles"].append(terrain(82, 50, 0, "."))
        if kind == "ladder":
            world.refresh()
        elif start != end:
            refreshed = deepcopy(proof)
            refreshed.update(start=tile(82, end, 0), path=proof["path"][1:], cost=proof["cost"] - 1)
            if refreshed["clearance"]:
                refreshed["clearance"]["path"] = proof["clearance"]["path"][1:]
            mine["target_routes"] = [refreshed]
        gain = {"item_id": "(O)751", "quality": 0, "quantity": 1}
        if fault != "unbalanced":
            world.gain("(O)751", 1)
        result = {**original, "position": tile(82, end, 0), "node_strike": "not_invoked", "inventory_gains": [gain]}
        if fault == "marker":
            del result["node_strike"]
        if fault == "epoch":
            state["control_epoch"] += 1
        if fault == "visit":
            mine["visit_id"] = "another-visit"
        if fault == "stone":
            source["remaining_durability"] -= 1
        if fault == "tool":
            mine["pickaxe"]["slot"] = 2
        if fault == "position":
            result["position"]["x"] += 1
        if fault == "hit":
            result["hits"] = 1
        if fault == "disconnect" and attempts == 1:
            world.lose_observation = True
        if fault == "alternate" and attempts == 2:
            world.ladder()
        reference = {key: args[key] for key in ("session_id", "operation_id", "control_epoch", "target")}
        reason = "mine_ladder_route_unverified" if kind == "ladder" or fault == "wrong_reason" else "mine_target_route_unverified"
        return {**reference, "status": fault if fault in {"partial", "unknown"} else "failed", "reason": reason,
                "before": original, "after": result, "position": result["position"],
                "route": [{"x": end, "y": 0}] if start != end else []}

    world.call = call
    journal = tmp_path / "mine.sqlite"
    settings = limits("ore")
    loop = host(world, journal, settings)
    result = await loop.run(GOALS)
    first = world.writes[0][2]["operation_id"]
    if fault == "disconnect":
        assert attempts == 1 and result["reason"] == "disconnected"
        loop = host(world, journal, settings)
        result = await loop.run(GOALS)
    rows = loop.records()
    deferred = [row for row in rows if row["status"] == "deferred"]
    if fault not in {None, "disconnect", "alternate"}:
        assert result["status"] == "paused" and result["operation_id"] == first
        assert not deferred and attempts == 1
        return
    if fault == "alternate":
        assert result["status"] == "completed"
        assert world.writes[-1][1] == "mine_transition"
    else:
        assert result["status"] == "paused" and result["operation_id"] is None, result
    assert attempts == 2
    assert len(deferred) == 2
    assert [row["operation_id"] for row in deferred] == [args["operation_id"] for _, _, args in world.writes[:2]]
    assert len({row["operation_id"] for row in deferred}) == 2
    assert deferred[0]["evidence"]["after"]["player"]["x"] == 1
    assert deferred[0]["evidence"]["independent_inventory_gains"] == [{"item_id": "(O)751", "quality": 0, "quantity": 1}]
    settled_rows = rows[:rows.index(deferred[-1]) + 1]
    settled_frame = deferred[-1]["evidence"]["after"]
    terms = {"limits": settings.document()}
    assert _ledger(settled_frame, settled_rows, terms)[:2] == (2, 0)
    forged = deepcopy(settled_rows)
    forged[-1]["evidence"]["independent_inventory_gains"][0]["quantity"] = 2
    with pytest.raises(SeasonPaused, match="effect_unverified"):
        _ledger(settled_frame, forged, terms)
    reopened = await host(world, journal, settings).run(GOALS)
    assert reopened.get("operation_id") is None and attempts == 2
