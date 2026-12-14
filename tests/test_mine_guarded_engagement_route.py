"""Two-tile engagement is restricted to a fresh native proof behind the first stone."""

from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from stardew_agent.mcp_server import MINING_TOOLS
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _choose
from stardew_agent.season_mine_descent_evidence import engagement_node_routes
from stardew_agent.skills.farming import action_request

from test_season_mine_descent import DescentWorld, GOALS, LIMITS, TOOLS, host, terrain, tile


def mine_setup():
    world = DescentWorld()
    world.reenter(82)
    state, mine = world.state, world.state["mining"]
    state["player"].update(tile(82, 4, 5))
    state["mine_survival"].update(clearance_supported=True, min_health=35, recovered_epoch=None,
                                 interrupted_operation_id=None, reason=None)
    first, second = tile(82, 3, 7), tile(82, 2, 9)
    mine["nodes"] = [{"id": name, "target": ref, "item_id": "(O)760", "remaining_durability": 4}
                     for name, ref in (("first", first), ("second", second))]
    mine["monsters"] = [{"id": "bound", "health": 160, "target": tile(82, 2, 10)}]
    steps = [(4, 5), (4, 6), (4, 7), (3, 7), (3, 8), (2, 8), (2, 9), (1, 8)]
    state["tiles"] = [terrain(82, x, y, "n" if (x, y) in {(3, 7), (2, 9), (1, 8)} else ".") for x, y in steps]
    return world


def publish(world, *, certified=True):
    state, mine = world.state, world.state["mining"]
    watch = state["mine_survival"]
    rocks = [node for node in mine["nodes"] if node["id"] in {"first", "second"}]
    mine["engagement_node_routes"] = []
    if not rocks or watch["state"] != "watching":
        return
    itinerary = [tile(82, x, y) for x, y in [(4, 5), (4, 6), (4, 7), (3, 7), (3, 8), (2, 8), (2, 9)]]
    start = tile(82, state["player"]["x"], state["player"]["y"])
    path = itinerary[itinerary.index(start) + 1:]
    blockers = [{"target_id": node["id"], "target": node["target"],
                 "required_hits": (node["remaining_durability"] + 2) // 3, "hit_stamina": 2} for node in rocks]
    before_first = path[:path.index(blockers[0]["target"])]
    proof = {**blockers[0], "blockers": blockers, "start": start, "path": before_first,
             "stand": before_first[-1] if before_first else start, "monster_id": "bound",
             "engagement_stand": path[-1], "engagement_path": path, "visit_id": mine["visit_id"],
             "control_epoch": state["control_epoch"]}
    watch["engagement_probe"] = {"reason": "clearance_route", "visit_id": mine["visit_id"],
                                 "control_epoch": state["control_epoch"],
                                 "target": {"id": "bound", "ground_eligible": True, "flying": False, "charging": False}}
    if rocks[0]["id"] == "second" and certified:
        proof["guarded_approach"] = [tile(82, 2, 8)]
    mine["engagement_node_routes"] = [proof]


def open_first(world, position=(4, 7)):
    world.state["mining"]["nodes"].pop(0)
    world.state["player"].update(tile(82, *position))
    next(row for row in world.state["tiles"] if (row["x"], row["y"]) == (3, 7))["route_passable"] = True
    publish(world)
    return world.state["mining"]["engagement_node_routes"][0]


@pytest.mark.parametrize("fault", [
    "old_bridge", "extra", "wrong_tile", "missing_probe", "different_actor", "wrong_epoch", "wrong_visit",
    "flying", "charging", "ground_unknown", "other_close", "opened_rock", "diagonal", "contact",
])
def test_only_a_current_matching_guarded_approach_is_admitted(fault):
    world = mine_setup()
    proof = open_first(world)
    state, mine = world.state, world.state["mining"]
    watch = state["mine_survival"]
    probe = watch["engagement_probe"]
    assert engagement_node_routes(state) == [proof]
    if fault == "old_bridge":
        del proof["guarded_approach"]
    elif fault == "extra":
        proof["guarded_approach"].insert(0, proof["start"])
    elif fault == "wrong_tile":
        proof["guarded_approach"] = [tile(82, 2, 7)]
    elif fault == "missing_probe":
        del watch["engagement_probe"]
    elif fault == "different_actor":
        probe["target"]["id"] = "stranger"
    elif fault == "wrong_epoch":
        probe["control_epoch"] += 1
    elif fault == "wrong_visit":
        probe["visit_id"] = "different"
    elif fault == "flying":
        probe["target"]["flying"] = True
    elif fault == "charging":
        probe["target"]["charging"] = True
    elif fault == "ground_unknown":
        del probe["target"]["ground_eligible"]
    elif fault == "other_close":
        mine["monsters"].append({"id": "another", "health": 80, "target": tile(82, 7, 8)})
    elif fault == "opened_rock":
        next(row for row in state["tiles"] if (row["x"], row["y"]) == (2, 9))["route_passable"] = True
    else:
        start = tile(82, 3, 9) if fault == "diagonal" else tile(82, 2, 8)
        state["player"].update(start)
        state["tiles"].append(terrain(82, start["x"], start["y"], "."))
        proof.update(start=start, stand=start, path=[], engagement_path=[proof["target"]],
                     guarded_approach=[start])
        if fault == "contact":
            mine["monsters"][0]["target"] = tile(82, 2, 7)
    assert engagement_node_routes(state) == []


def test_old_bridge_cannot_authorize_a_second_strike_from_the_two_tile_stand():
    world = mine_setup()
    proof = open_first(world, (2, 8))
    assert proof["path"] == [] and proof["guarded_approach"] == [proof["start"]]
    del proof["guarded_approach"]
    with pytest.raises(SeasonPaused, match="^mine_descent_nearby_monster$"):
        _choose(world.state, replace(LIMITS, start_floor=82, finish_floor=83), TOOLS,
                actions_left=8, hits_left=8, tried=set(), interruption_threats=set(), avoided=set())


@pytest.mark.anyio
@pytest.mark.parametrize("objective", ["ore", "depth"])
@pytest.mark.parametrize("revoked", [False, True])
async def test_dual_stone_clearance_rechecks_the_stand_then_resumes_mining(tmp_path, objective, revoked):
    world = mine_setup()
    state, mine = world.state, world.state["mining"]
    watch = state["mine_survival"]
    ordinary_target = tile(82, 1, 8)
    mine["nodes"].append({"id": "gold", "target": ordinary_target, "item_id": "(O)764", "remaining_durability": 3})
    native = world.call
    battle_reads = 0
    saw_second_offer = False

    async def call(tool, args):
        nonlocal battle_reads, saw_second_offer
        if tool == "observe":
            watch["remaining_ms"] -= 50
            if watch["state"] == "defending":
                battle_reads += 1
                if battle_reads == 2:
                    mine["monsters"].clear()
                    state["control_epoch"] = 2
                    watch.update(state="watching", recovered_epoch=2, reason=None)
            if state["mining"] is mine:
                publish(world, certified=not (revoked and saw_second_offer))
            proofs = mine.get("engagement_node_routes", [])
            if proofs and proofs[0]["target_id"] == "second":
                saw_second_offer = True
            return await native(tool, args)
        if "engagement_route" not in args:
            receipt = await native(tool, args)
            if args.get("target_id") == "gold":
                mine["transitions"] = [{"id": "ladder", "kind": "ladder_down", "target": tile(82, 3, 8),
                                        "destination_level": 83}]
            return receipt

        proof = args["engagement_route"]
        assert args["max_hits"] == 1 and engagement_node_routes(state) == [proof]
        schema = next(tool.inputSchema for tool in MINING_TOOLS if tool.name == "mine_node")
        Draft202012Validator(schema).validate(args)
        assert action_request(tool, args).action_args["engagement_route"] == proof
        world.writes.append((82, tool, deepcopy(args)))
        node = mine["nodes"][0]
        assert args["target_id"] == node["id"]
        before = {"floor": 82, "visit_id": mine["visit_id"], "target_id": node["id"], "hits": 0,
                  "node_present": True, "position": proof["stand"], "remaining_durability": node["remaining_durability"],
                  "stamina": state["player"]["energy"], "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        state["player"].update(proof["stand"])
        state["player"]["energy"] -= 2
        node["remaining_durability"] -= 3
        broken = node["remaining_durability"] <= 0
        if broken:
            mine["nodes"].pop(0)
            target = node["target"]
            next(row for row in state["tiles"] if (row["x"], row["y"]) == (target["x"], target["y"]))["route_passable"] = True
            if node["id"] == "second":
                state["control_epoch"] = 1
                watch.update(state="defending", reason="approaching_threat")
        return {**{key: args[key] for key in ("session_id", "control_epoch", "operation_id", "target")},
                "status": "succeeded" if broken else "partial", "reason": "node_broken" if broken else "hit_limit",
                "before": before, "after": {**before, "hits": 1, "node_present": not broken,
                "remaining_durability": None if broken else node["remaining_durability"], "stamina": state["player"]["energy"]}}

    world.call = call
    loop = host(world, tmp_path / "guarded.sqlite", replace(LIMITS, start_floor=82, finish_floor=83, objective=objective))
    result = await loop.run(GOALS)
    args = [args for _, _, args in world.writes]
    if revoked:
        assert result["status"] == "paused"
        assert [action["target_id"] for action in args] == ["first", "first"]
    else:
        assert result["status"] == "completed", result
        assert [action["target_id"] for action in args] == ["first", "first", "second", "second", "gold", "ladder"]
        first, second = (action["engagement_route"] for action in args[2:4])
        assert first["path"][-1] == second["start"] and second["path"] == []
        assert first["guarded_approach"] == second["guarded_approach"] == [tile(82, 2, 8)]
        assert args[4]["control_epoch"] == 2 and "engagement_route" not in args[4]
    assert len({action["operation_id"] for action in args}) == len(args)


@pytest.mark.parametrize("objective", ["ore", "depth"])
@pytest.mark.parametrize("distance", [1, 2, 3, 4, 5, 6, 7])
def test_native_clearance_and_host_apply_one_consistent_distance_rule(objective, distance):
    world = mine_setup()
    proof = open_first(world, (2, 8))
    state = world.state
    state["mining"]["monsters"][0]["target"] = tile(82, 2, 8 + distance)
    if distance != 2:
        del proof["guarded_approach"]
    if distance == 1 or distance > 6:
        assert not engagement_node_routes(state)
        return
    assert engagement_node_routes(state) == [proof]
    action = _choose(state, replace(LIMITS, start_floor=82, finish_floor=83, objective=objective), TOOLS,
                     actions_left=8, hits_left=8, tried=set(), interruption_threats=set(), avoided=set())
    assert action.tool == "mine_node" and action.arguments["max_hits"] == 1
    assert action.arguments["target_id"] == "second" and action.arguments["engagement_route"] == proof


@pytest.mark.parametrize("fault", ["ok", "busy", "wrong_epoch", "wrong_visit", "missing_id"])
def test_a_new_lease_can_start_with_a_nonzero_control_epoch(fault):
    world = mine_setup()
    state = world.state
    state["control_epoch"] = 13
    proof = open_first(world, (2, 8))
    window = {"ready": True, "control_epoch": 13, "visit_id": proof["visit_id"], "authorization_id": "1" * 32, "serial": 0}
    state["mine_survival"]["execution"] = window
    if fault == "busy":
        window.update(ready=False)
    if fault == "wrong_epoch":
        window.update(control_epoch=11)
    if fault == "wrong_visit":
        window.update(visit_id="other")
    if fault == "missing_id":
        del window["authorization_id"]
    assert engagement_node_routes(state) == ([proof] if fault == "ok" else [])
