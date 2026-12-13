"""The native first path decides whether an unknown tile matters after defense."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_mine_descent import _native_route_avoids_threats
from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, terrain, tile


def test_an_unknown_shortcut_still_prevents_a_route_proof():
    tiles = {(x, y): {"route_passable": False} for x in range(8) for y in range(8)}
    for cell in [(2, 2), (2, 1), (3, 1), (4, 1), (4, 2)]:
        tiles[cell] = {"route_passable": True}
    tiles[(3, 2)] = {}
    tiles[(5, 1)] = {"route_passable": False}
    assert not _native_route_avoids_threats((2, 2), (5, 2), tiles, set())
    tiles[(3, 2)] = {"route_passable": False}
    assert _native_route_avoids_threats((2, 2), (5, 2), tiles, set())


def test_an_unknown_equal_cost_path_wins_when_native_order_puts_it_first():
    tiles = {(x, y): {"route_passable": False} for x in range(8) for y in range(8)}
    for cell in [(2, 3), (2, 4), (3, 4), (4, 2), (4, 3)]:
        tiles[cell] = {"route_passable": True}
    tiles[(3, 2)] = {}
    assert not _native_route_avoids_threats((2, 2), (4, 4), tiles, set())
    tiles[(3, 2)] = {"route_passable": False}
    assert _native_route_avoids_threats((2, 2), (4, 4), tiles, set())


@pytest.mark.anyio
@pytest.mark.parametrize("objective", ["depth", "ore"])
@pytest.mark.parametrize("case", ["alternative", "unknown_first_path", "no_alternative", "second_interruption"])
async def test_replans_after_crossing_the_six_tile_boundary(tmp_path, objective, case):
    world = DescentWorld()
    world.reenter(82)
    frame, mine = world.state, world.state["mining"]
    watch = frame["mine_survival"]
    frame["player"].update(tile(82, 9, 10))
    watch.update(clearance_supported=True, min_health=30, recovered_epoch=None, interrupted_operation_id=None, reason=None)
    mine["engagement_node_routes"] = []
    mine["monsters"] = [{"id": "south", "health": 205, "target": tile(82, 10, 16)},
                        {"id": "north", "health": 205, "target": tile(82, 16, 3)}]
    positions = {"original": (11, 10), "alternate": (11, 8), "farther": (13, 9)}
    open_tiles = {(9, 10), (10, 10), (9, 9), (9, 8), (10, 8),
                  (10, 9), (11, 9), (12, 9)}
    frame["tiles"] = [terrain(82, x, y, "." if (x, y) in open_tiles else "n")
                      for x in range(6, 16) for y in range(5, 15)]
    for row in frame["tiles"]:
        if (row["x"], row["y"]) == (10, 11) or case == "unknown_first_path" and (row["x"], row["y"]) == (10, 8):
            del row["route_passable"]
    if case == "no_alternative":
        names = ["original"]
    elif case == "second_interruption":
        names = ["original", "alternate", "farther"]
    else:
        names = ["original", "alternate"]
    mine["nodes"] = [{"id": name, "item_id": "(O)764", "target": tile(82, *positions[name]),
                      "remaining_durability": 4} for name in names]
    native = world.call
    interrupted = []

    async def call(tool, args):
        if tool == "observe":
            watch["remaining_ms"] -= 25
            result = await native(tool, args)
            if watch["state"] == "rechecking":
                frame["control_epoch"] += 1
                watch.update(state="watching", recovered_epoch=frame["control_epoch"], reason=None)
            return result
        must_interrupt = tool == "mine_node" and (
            not interrupted or case == "second_interruption" and len(interrupted) == 1
        )
        if not must_interrupt:
            return await native(tool, args)
        first = not interrupted
        stopped = tile(82, 10, 10 if first else 8)
        interrupted.append(args["operation_id"])
        world.writes.append((82, tool, deepcopy(args)))
        if not first:
            mine["monsters"][1]["target"] = tile(82, 10, 2)
        frame["control_epoch"] += 1
        watch.update(state="rechecking", interrupted_operation_id=args["operation_id"], reason="waiting_for_clearance")
        evidence = {"floor": 82, "visit_id": args["visit_id"], "target_id": args["target_id"], "node_present": True,
                    "hits": 0, "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                "status": "unknown", "reason": "mine_survival_interrupted",
                "before": {**evidence, "position": tile(82, 9, 10)},
                "after": {**evidence, "position": stopped, "node_strike": "not_invoked"}}

    world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective=objective)
    loop = host(world, tmp_path / "mine.sqlite", limits)
    result = await loop.run(GOALS)
    expected = {
        "alternative": ["original", "alternate"],
        "second_interruption": ["original", "alternate", "farther"],
    }.get(case, ["original"])
    assert [args["target_id"] for _, _, args in world.writes] == expected, result
    assert [args["control_epoch"] for _, _, args in world.writes] == list(range(0, 2 * len(expected), 2))
    assert len({args["operation_id"] for _, _, args in world.writes}) == len(expected)
    if case in {"unknown_first_path", "no_alternative"}:
        assert result["status"] == "paused" and result["reason"] == "mine_descent_local_clearance_timeout"
    settled = [row for row in loop.records() if row["status"] == "deferred"]
    assert [row["operation_id"] for row in settled] == interrupted
    assert all(row["evidence"]["reason"] == "mine_descent_cancelled_no_hit" for row in settled)
