"""Native engagement routes outrank ordinary targets and spend one strike at a time."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _choose
from stardew_agent.skills.farming import action_request
from stardew_agent.contracts import TileRef
from test_agentcontrol_observe import _backend, _response, _tile
from test_season_mine_descent import GOALS, LIMITS, TOOLS, DescentWorld, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("objective", ["ore", "depth"])
@pytest.mark.parametrize("case", [
    "battle", "wrong_monster", "wrong_visit", "missing_tile", "empty_proof",
    "low_hits", "low_stamina", "moves", "moves_while_waiting", "takeover", "interrupted", "interrupted_then_clear",
    "unknown_history", "cost_next_float32",
])
async def test_certified_mine_engagement(tmp_path, objective, case):
    world = DescentWorld()
    world.reenter(82)
    state, watch, mine = world.state, world.state["mine_survival"], world.state["mining"]
    state["control_epoch"] = 4
    watch.update(clearance_supported=True, remaining_ms=60_000, min_health=35, recovered_epoch=4,
                 interrupted_operation_id=None, reason=None)
    if case == "unknown_history":
        watch["interrupted_operation_id"] = "unknown-interruption"
    state["player"].update(tile(82, 4, 6))
    if case == "low_stamina":
        state["player"]["energy"] = LIMITS.stamina_reserve + 3
    if case == "cost_next_float32":
        state["player"]["energy"] = 20
    state["tiles"] = [terrain(82, 4, y, "n" if y == 8 else ".") for y in range(6, 12)]
    state["tiles"] += [terrain(82, 5, 6, "n"), *(terrain(82, x, 6, ".") for x in range(6, 10))]
    mine["nodes"] = [
        {"id": "blocker", "item_id": "(O)760", "target": tile(82, 4, 8), "remaining_durability": 4},
        {"id": "nearest", "item_id": "(O)764", "target": tile(82, 5, 6), "remaining_durability": 3},
    ]
    mine["monsters"] = [{"id": "brute", "health": 160, "target": tile(82, 4, 12)}]
    if case == "missing_tile":
        del state["tiles"][1]["route_passable"]
        state["tiles"][1]["walkable"] = True
    mine["engagement_node_routes"] = []
    if case == "empty_proof":
        mine["isolated_node_routes"] = [{
            "target_id": "nearest", "target": tile(82, 5, 6), "visit_id": "visit-82", "control_epoch": 4,
            "start": tile(82, 4, 6), "stand": tile(82, 4, 6), "path": [], "monster_ids": ["brute"],
        }]
    native = world.call
    reads = active_reads = 0
    original = None

    async def call(tool, args):
        nonlocal reads, active_reads, original
        if tool == "observe":
            reads += 1
            watch["remaining_ms"] -= 100
            if watch["state"] == "defending":
                active_reads += 1
                if active_reads == 2:
                    state["control_epoch"] += 1
                    watch.update(state="watching", recovered_epoch=state["control_epoch"], reason=None)
                    if case != "interrupted_then_clear" or state["control_epoch"] == 8:
                        mine["monsters"].clear()
            if (case == "moves" and reads == 5) or (case == "moves_while_waiting" and reads == 2):
                mine["monsters"][0]["target"] = tile(82, 15, 15)
            mine["engagement_node_routes"] = []
            blocker = next((node for node in mine["nodes"] if node["id"] == "blocker"), None)
            if blocker and mine["monsters"] and 1 < reads and case != "empty_proof" and not (case == "moves" and reads >= 5):
                at_start = state["player"]["y"] == 6
                mine["engagement_node_routes"] = [{
                    "target_id": "blocker", "target": blocker["target"], "visit_id": "wrong" if case == "wrong_visit" else "visit-82",
                    "control_epoch": state["control_epoch"], "start": tile(82, 4, 6 if at_start else 7), "stand": tile(82, 4, 7),
                    "path": [tile(82, 4, 7)] if at_start else [],
                    "monster_id": "other" if case == "wrong_monster" else "brute",
                    "engagement_stand": tile(82, 4, 11), "engagement_path": [
                        tile(82, 4, y) for y in range(7 if at_start else 8, 12)
                    ], "required_hits": (blocker["remaining_durability"] + 2) // 3, "hit_stamina": 2,
                }]
            return await native(tool, args)
        if "engagement_route" not in args:
            receipt = await native(tool, args)
            if args.get("target_id") == "nearest":
                mine["transitions"][0]["target"] = tile(82, 7, 7)
                state["tiles"][len(range(6, 12))]["route_passable"] = True
            return receipt
        assert tool == "mine_node" and args["target_id"] == "blocker" and args["max_hits"] == 1
        assert action_request(tool, args).action_args["engagement_route"] == args["engagement_route"]
        assert not any(request["operation_id"] == args["operation_id"] for _, _, request in world.writes)
        world.writes.append((82, tool, deepcopy(args)))
        original = original or args["operation_id"]
        node = mine["nodes"][0]
        shared = {"floor": 82, "visit_id": "visit-82", "target_id": "blocker", "hits": 0, "node_present": True,
                  "position": tile(82, 4, 7), "remaining_durability": node["remaining_durability"],
                  "stamina": state["player"]["energy"], "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        state["player"].update(tile(82, 4, 7))
        if case in {"interrupted", "interrupted_then_clear"} and len(world.writes) == 1:
            state["control_epoch"] = 5
            watch.update(state="defending", interrupted_operation_id=original, reason="approaching_threat")
            status, reason = "unknown", "mine_survival_interrupted"
            after = {**shared, "node_strike": "not_invoked"}
        else:
            state["player"]["energy"] -= 2
            node["remaining_durability"] -= 3
            broken = node["remaining_durability"] <= 0
            status, reason = ("succeeded", "node_broken") if broken else ("partial", "hit_limit")
            after = {**shared, "hits": 1, "node_present": not broken,
                     "remaining_durability": None if broken else node["remaining_durability"], "stamina": state["player"]["energy"]}
            if case == "cost_next_float32":
                after["stamina"] = 17.999998
            if broken:
                mine["nodes"].remove(node)
                state["tiles"][2]["route_passable"] = True
                state["control_epoch"] += 1
                active_reads = 0
                watch.update(state="defending", reason="approaching_threat", interrupted_operation_id=None)
            if case == "takeover":
                state["control_epoch"] = 5
                watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
        return {**{key: args[key] for key in ("session_id", "control_epoch", "operation_id", "target")},
                "status": status, "reason": reason, "before": shared, "after": after}

    world.call = call
    loop = host(world, tmp_path / "mine.sqlite", replace(LIMITS, start_floor=82, finish_floor=83,
                max_hits=1 if case == "low_hits" else LIMITS.max_hits, objective=objective))
    result = await loop.run(GOALS)
    requests = [args for _, _, args in world.writes if "engagement_route" in args]
    observed = [row for row in loop.records() if row["evidence"].get("verified_by") == "mine_engagement_strike"]
    if case in {"battle", "interrupted_then_clear"}:
        assert result["status"] == "completed", result
        prior_interruption = int(case == "interrupted_then_clear")
        assert len(observed) == 2 and len(requests) == 2 + prior_interruption
        assert [args["engagement_route"]["required_hits"] for args in requests[prior_interruption:]] == [2, 1]
        assert observed[-1]["evidence"]["after"]["mine_survival"]["state"] == "defending"
        subsequent = world.writes[len(requests)][2]
        assert subsequent["control_epoch"] == 6 + 2 * prior_interruption and subsequent["target_id"] == "nearest"
    elif case == "interrupted":
        assert len(requests) == 1 and not observed
        assert any(row["status"] == "deferred" and row["operation_id"] == original for row in loop.records())
    elif case in {"takeover", "cost_next_float32"}:
        assert len(requests) == 1 and not observed and result["status"] == "paused"
        if case == "cost_next_float32":
            assert result["reason"] == "mine_descent_engagement_strike_unverified"
    else:
        assert not requests and not observed
        if case == "moves_while_waiting":
            assert world.writes[0][2]["target_id"] == "nearest"
        elif case != "moves":
            assert not world.writes


def test_engagement_prices_all_blockers_and_replans_after_the_first():
    world = DescentWorld()
    world.reenter(82)
    state, mine = world.state, world.state["mining"]
    state["control_epoch"] = 4
    state["player"].update(tile(82, 4, 6))
    state["mine_survival"].update(clearance_supported=True, recovered_epoch=4, interrupted_operation_id=None, reason=None)
    rocks = {"front": ((4, 8), 4), "second": ((4, 9), 4), "long": ((5, 6), 3)}
    mine["nodes"] = [{"id": name, "target": tile(82, *point), "remaining_durability": durability, "item_id": "(O)760"}
                     for name, (point, durability) in rocks.items()]
    mine["monsters"] = [{"id": "brute", "health": 160, "target": tile(82, 4, 12)}]
    state["tiles"] = [terrain(82, x, y, "n" if (x, y) in {point for point, _ in rocks.values()} else ".")
                      for x in (4, 5) for y in range(6, 12)]

    def proof(points, names):
        blockers = [{"target_id": name, "target": tile(82, *rocks[name][0]),
                     "required_hits": (rocks[name][1] + 2) // 3, "hit_stamina": 2} for name in names]
        path = [tile(82, *point) for point in points]
        walk = path[:path.index(blockers[0]["target"])]
        return {**blockers[0], "blockers": blockers, "path": walk, "start": tile(82, 4, 6),
                "stand": walk[-1] if walk else tile(82, 4, 6),
                "engagement_stand": path[-1], "engagement_path": path, "monster_id": "brute",
                "visit_id": "visit-82", "control_epoch": 4}

    direct = proof([(4, y) for y in range(7, 12)], ["front", "second"])
    longer = proof([(5, y) for y in range(6, 12)] + [(4, 11)], ["long"])
    mine["engagement_node_routes"] = [direct, longer]

    def choose(budget=6, avoided=()):
        return _choose(state, replace(LIMITS, start_floor=82, finish_floor=83), TOOLS, actions_left=budget,
                       hits_left=budget, tried=set(), interruption_threats=set(), avoided=set(avoided)).arguments

    # Seven steps and one strike beat five steps and four strikes.
    assert choose()["target_id"] == choose(1)["target_id"] == "long"
    mine["engagement_node_routes"] = [direct]
    with pytest.raises(SeasonPaused, match="mine_descent_engagement_budget"):
        choose(3)
    assert choose()["target_id"] == "front" and choose()["max_hits"] == 1
    with pytest.raises(SeasonPaused, match="mine_descent_threat_route_unverified"):
        choose(avoided=[("mine_node", "second", (4, 9))])

    # The stale itinerary cannot select the second rock after the first breaks.
    mine["nodes"].pop(0)
    next(row for row in state["tiles"] if (row["x"], row["y"]) == (4, 8))["route_passable"] = True
    with pytest.raises(SeasonPaused, match="mine_descent_threat_route_unverified"):
        choose()
    mine["engagement_node_routes"] = [proof([(4, y) for y in range(7, 12)], ["second"])]
    assert choose()["target_id"] == "second"


def test_targeted_observation_preserves_native_unknown_collision():
    location = "UndergroundMine82"
    payload = _response(map_id=location, x=4, y=6, tiles=[_tile(6, 5, map_id=location, kind="obstacle")])
    payload["mining"] = {"engagement_node_routes": []}
    backend, transport = _backend([payload])
    observation = backend.observe([TileRef(location, 6, 5)])
    assert transport.requests[0]["targets"] == [[6, 5]]
    assert observation.mining["engagement_node_routes"] == []
    assert observation.tiles[0].walkable is True and observation.tiles[0].route_passable is None
