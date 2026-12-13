"""Native actor centers can leave the tile map without changing write coordinates."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _interruption_threat_positions, _native_route_avoids_threats
from stardew_agent.season_mine_descent_evidence import isolated_node_routes
from stardew_agent.season_mine_recovery import progress_signature, route_origin

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, isolated_world, terrain, tile


def monster(point):
    return {"id": "bat", "health": 80, "name": "Lava Bat", "target": point}


def world_with_ladder():
    world = DescentWorld()
    world.reenter(82)
    world.ladder()
    world.state["mine_survival"].update(
        clearance_supported=True, min_health=35, recovered_epoch=None, interrupted_operation_id=None, reason=None,
    )
    return world


@pytest.mark.anyio
@pytest.mark.parametrize("objective", ["ore", "depth"])
@pytest.mark.parametrize("rechecking", [False, True])
async def test_distant_signed_monster_does_not_stop_either_objective(tmp_path, objective, rechecking):
    world = world_with_ladder()
    frame = world.state
    watch = frame["mine_survival"]
    read = world.call
    count = 0
    frame["mining"]["monsters"] = [monster(tile(82, 4, -1) if rechecking else tile(82, 42, -2))]
    if rechecking:
        # An intervening fight makes the host wait for natural recovery before replanning.
        async def call(tool, args):
            nonlocal count
            if tool == "observe":
                count += 1
                if count == 2:
                    frame["control_epoch"] = 1
                    watch.update(state="defending", remaining_ms=59_000)
                if count == 3:
                    frame["control_epoch"] = 2
                    watch.update(state="watching", recovered_epoch=2, remaining_ms=58_000)
                    frame["mining"]["monsters"] = [monster(tile(82, 42, -2))]
            return await read(tool, args)
        world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective=objective)
    loop = host(world, tmp_path / "signed.sqlite", limits)
    assert (await loop.run(GOALS))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_transition"]
    assert world.writes[0][2]["control_epoch"] == (2 if rechecking else 0)
    if rechecking:
        assert any(row["evidence"].get("verified_by") == "mine_survival" for row in loop.records())


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["missing", "other_map", "float", "bool", "player", "target", "near", "closing"])
async def test_invalid_positions_and_near_edge_monsters_stop_before_a_write(tmp_path, fault):
    world = world_with_ladder()
    state = world.state
    point = tile(82, 42, -2)
    if fault == "missing":
        del point["y"]
    elif fault == "other_map":
        point["map_id"] = "UndergroundMine81"
    elif fault == "float":
        point["y"] = -2.0
    elif fault == "bool":
        point["y"] = False
    elif fault == "player":
        state["player"]["y"] = -2
    elif fault == "target":
        state["mining"]["transitions"][0]["target"]["y"] = -1
        state["mining"]["nodes"] = []
    elif fault == "near":
        point = tile(82, 0, -2)
    state["mining"]["monsters"] = [monster(point)]
    if fault == "closing":
        read = world.call
        reads = 0

        async def call(tool, args):
            nonlocal reads
            if tool == "observe":
                reads += 1
                if reads == 2:
                    state["mining"]["monsters"] = [monster(tile(82, 3, -2))]
            return await read(tool, args)
        world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective="depth")
    loop = host(world, tmp_path / "paused.sqlite", limits)
    result = await loop.run(GOALS)
    assert result["reason"] == {
        "player": "mine_descent_control_unverified",
        "target": "mine_descent_ladder_route_unverified",
        "near": "mine_descent_local_clearance_timeout",
        "closing": "mine_descent_local_clearance_timeout",
    }.get(fault, "mine_descent_risk_unverified")
    assert not world.writes and not any(row["status"] == "intent" for row in loop.records())


def test_signed_centers_are_tracked_in_routes_and_relative_movement():
    world = world_with_ladder()
    first = world.state
    first["mining"]["monsters"] = [monster(tile(82, 5, -2))]
    last = deepcopy(first)
    last["mining"]["monsters"][0]["target"]["x"] = 6
    stopped, target = tile(82, 5, 1), tile(82, 6, 1)
    receipt = {"after": {"position": stopped}}
    threats = _interruption_threat_positions(last, receipt, first, target)
    assert threats == {(5, -2), (6, -2)}
    assert progress_signature(first) != progress_signature(last)
    assert route_origin(first) != route_origin(last)
    tiles = {(x, y): terrain(82, x, y, ".") for x in range(10) for y in range(5)}
    assert not _native_route_avoids_threats((0, 0), (6, 1), tiles, threats)
    last["mining"]["monsters"][0]["target"]["map_id"] = "UndergroundMine81"
    with pytest.raises(SeasonPaused, match="mine_descent_threat_route_unverified"):
        _interruption_threat_positions(last, receipt, first, target)


def test_far_edge_monster_does_not_veto_isolation_but_near_edge_monster_cannot_be_certified():
    frame = isolated_world().state
    mining = frame["mining"]
    mining["monsters"].append(monster(tile(81, 42, -2)))
    assert set(isolated_node_routes(frame)) == {"west"}

    # This route moves away from the bat, which is still within six tiles.
    # Even matching IDs and a stationary observation are insufficient.
    frame["player"].update(tile(81, 12, 1))
    mining["monsters"] = [monster(tile(81, 16, -1))]
    node = mining["nodes"][0]
    node["target"] = tile(81, 10, 1)
    proof = mining["isolated_node_routes"][0]
    proof.update(start=tile(81, 12, 1), stand=tile(81, 11, 1), path=[tile(81, 11, 1)],
                 target=node["target"], monster_ids=["bat"])
    mining["isolated_node_routes"] = [proof]
    frame["tiles"] = [terrain(81, 11, 1, ".")]
    assert not isolated_node_routes(frame)
