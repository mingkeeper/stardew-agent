"""Offline decisions and receipts for targets beyond the tile radius."""

from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from stardew_agent.mcp_server import MINING_TOOLS
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _choose
from stardew_agent.skills.farming import action_request

from test_mine_compact_ladder_route import FarLadder, limits
from test_season_mine_descent import DescentWorld, GOALS, TOOLS, host, terrain, tile


def remote_world(kind="node", *, item_id="(O)764", obstacles=()):
    world = FarLadder()
    mine = world.state["mining"]
    target = tile(82, 25, 1)
    if kind == "node":
        world.node("remote", item_id, 25, 3)
    else:
        mine["rewards"] = [{"id": "remote", "kind": kind, "target": target,
                            "approach": tile(82, 25, 0), "state": "available"}]
    path = [tile(82, x, 0) for x in range(1, 26)]
    proof = {"visit_id": mine["visit_id"], "control_epoch": world.state["control_epoch"],
             "start": tile(82, 0, 0), "target": target, "target_id": "remote", "target_kind": kind,
             "stand": path[-1], "path": path, "status": "clear", "cost": len(path), "clearance": None}
    if kind == "node":
        proof.update(item_id=item_id, remaining_durability=3)
    else:
        proof.update(item_id=None, remaining_durability=None)
    for x, obstacle_kind, durability in obstacles:
        if obstacle_kind == "stone":
            world.node(f"stone-{x}", "(O)56", x, durability)
            source = mine["nodes"][-1]
            source["target"] = tile(82, x, 0)
            hits = (durability + 2) // 3
        else:
            world.weed(x, 0, durability=durability)
            source = mine["weeds"][-1]
            hits = durability
        proof.update(status="clearance", cost=proof["cost"] + 5 * hits)
        if proof["clearance"] is None:
            proof["clearance"] = {"kind": obstacle_kind, "target_id": source["id"], "target": source["target"],
                                  "item_id": source["item_id"], "remaining_durability": durability,
                                  "stand": tile(82, x - 1, 0), "path": path[:x - 1]}
    mine["target_routes"] = [proof]
    return world, proof


def choose(world, objective="depth", *, actions=8, hits=8, tried=()):
    return _choose(world.state, limits(objective), TOOLS, actions_left=actions, hits_left=hits,
                   tried=set(tried), interruption_threats=set(), avoided=set())


@pytest.mark.parametrize("objective", ["ore", "depth"])
@pytest.mark.parametrize("kind", ["coal_bag", "chest", "node"])
def test_remote_reward_and_ore_priority(kind, objective):
    world, proof = remote_world(kind)
    action = choose(world, objective)
    if kind != "node":
        assert (action.tool, action.arguments["target_id"]) == ("mine_reward", "remote")
    elif objective == "ore":
        assert (action.tool, action.arguments["target_id"]) == ("mine_node", "remote")
    else:
        assert action.tool == "mine_transition"
        assert "target_route" not in action.arguments
        return
    assert action.arguments["target_route"] == proof
    arguments = {**action.arguments, "session_id": "session", "operation_id": "op", "control_epoch": 0}
    schema = next(tool.inputSchema for tool in MINING_TOOLS if tool.name == action.tool)
    Draft202012Validator(schema).validate(arguments)
    assert action_request(action.tool, arguments).action_args["target_route"] == proof


def test_depth_without_ladder_searches_remote_after_near_stones():
    world, proof = remote_world(item_id="(O)56")
    mine = world.state["mining"]
    mine.update(transitions=[], ladder_routes=[])
    world.node("near", "(O)56", 1, 3)
    assert choose(world).arguments["target_id"] == "near"
    action = choose(world, tried={(mine["visit_id"], "near")})
    assert action.arguments["target_route"] == proof and action.arguments["target_id"] == "remote"


def test_depth_compares_remote_walking_and_actual_target_hits():
    world, proof = remote_world(item_id="(O)56")
    mine = world.state["mining"]
    mine.update(transitions=[], ladder_routes=[])
    mine["nodes"][0]["remaining_durability"] = proof["remaining_durability"] = 12
    world.node("farther", "(O)56", 29, 3)
    further_path = [tile(82, x, 0) for x in range(1, 30)]
    mine["target_routes"].append({**proof, "target": tile(82, 29, 1), "target_id": "farther",
                                  "path": further_path, "stand": further_path[-1],
                                  "remaining_durability": 3, "cost": len(further_path)})
    action = choose(world)
    assert (action.arguments["target_id"], action.arguments["max_hits"]) == ("farther", 1)


@pytest.mark.parametrize("case", ["wrong_cost", "wrong_epoch", "wrong_start", "wrong_visit", "wrong_stand",
                                 "wrong_target", "missing", "jump", "wall", "actor", "hidden_blocker",
                                 "later_cost", "wrong_prefix", "wrong_blocker"])
def test_an_invalid_remote_route_never_becomes_a_write(case):
    world, proof = remote_world("coal_bag", obstacles=((12, "stone", 4), (21, "weed", 1))
                                if case in {"later_cost", "wrong_prefix", "wrong_blocker"} else ())
    mine = world.state["mining"]
    if case == "wrong_cost":
        proof["cost"] += 1
    elif case == "wrong_epoch":
        proof["control_epoch"] += 1
    elif case == "wrong_start":
        proof["start"] = tile(82, 0, 1)
    elif case == "wrong_visit":
        proof["visit_id"] = "other-visit"
    elif case == "wrong_stand":
        proof["stand"] = tile(82, 25, 2)
    elif case == "wrong_target":
        proof["target"] = tile(82, 24, 1)
    elif case == "missing":
        del mine["target_routes"]
    elif case == "jump":
        del proof["path"][7]
        proof["cost"] -= 1
    elif case == "wall":
        world.state["tiles"][5]["route_passable"] = False
    elif case == "actor":
        mine["monsters"] = [{"id": "actor", "health": 5, "target": tile(82, 20, 1)}]
    elif case == "hidden_blocker":
        world.weed(20, 0)
    elif case == "later_cost":
        mine["weeds"][0]["remaining_durability"] += 1
    elif case == "wrong_prefix":
        proof["clearance"]["path"].pop()
    elif case == "wrong_blocker":
        proof["clearance"]["item_id"] = "(O)765"
    if case in {"wall", "actor"}:
        with pytest.raises(SeasonPaused, match="ladder_route_unverified"):
            choose(world)
    else:
        assert choose(world).tool == "mine_transition"


@pytest.mark.parametrize("kind", ["stone", "weed"])
def test_only_first_obstacle_is_sent_and_remaining_budget_is_checked(kind):
    world, proof = remote_world("coal_bag", obstacles=((12, kind, 4), (23, "stone", 3)))
    action = choose(world)
    assert action.tool == ("mine_node" if kind == "stone" else "mine_scythe")
    assert action.arguments["target_route"] == proof
    assert action.arguments["target"] == tile(82, 12, 0)
    assert action.arguments.get("max_hits") == (1 if kind == "stone" else None)
    assert choose(world, actions=2).tool == "mine_transition"
    assert choose(world, hits=0).tool == "mine_transition"


@pytest.mark.anyio
async def test_a_fresh_route_is_required_between_each_strike_and_reward(tmp_path):
    world, proof = remote_world("coal_bag", obstacles=((12, "stone", 4),))
    state = world.state
    mine = state["mining"]
    reserve_proofs = deepcopy(mine["ladder_routes"])
    old_durabilities = []

    async def call(tool, args):
        if tool == "observe" and args.get("targets"):
            for target in args["targets"]:
                if target["map_id"] == state["map_id"] and not any(
                        (target["x"], target["y"]) == (row["x"], row["y"]) for row in state["tiles"]):
                    state["tiles"].append(terrain(82, target["x"], target["y"], "." if target["y"] == 0 else "n"))
            if mine["nodes"]:
                state["tiles"] = [row for row in state["tiles"] if row["x"] != 12]
        if tool == "mine_node":
            assert args["target_route"] == mine["target_routes"][0] and args["max_hits"] == 1
            world.writes.append((82, tool, deepcopy(args)))
            node = mine["nodes"][0]
            old = node["remaining_durability"]
            old_durabilities.append(old)
            before = {"floor": 82, "visit_id": mine["visit_id"], "target_id": node["id"], "hits": 0,
                      "node_present": True, "remaining_durability": old, "stamina": state["player"]["energy"]}
            state["player"]["energy"] -= 2
            state["player"].update(tile(82, 11, 0))
            remains = old > 3
            if remains:
                node["remaining_durability"] -= 3
            else:
                mine["nodes"].clear()
            updated = {**deepcopy(proof), "start": tile(82, 11, 0), "path": proof["path"][11:]}
            if remains:
                updated["cost"] = len(updated["path"]) + 5
                updated["clearance"].update(remaining_durability=1, path=[])
            else:
                updated.update(status="clear", cost=len(updated["path"]), clearance=None)
            mine["target_routes"] = [updated]
            return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                    "status": "partial" if remains else "succeeded",
                    "reason": "hit_limit" if remains else "node_broken",
                    "before": before, "after": {**before, "stamina": state["player"]["energy"], "hits": 1,
                    "node_present": remains, "remaining_durability": 1 if remains else None,
                    "picked_up": [], "inventory_gains": [], "pickup_batches": []}}
        if tool == "mine_reward":
            assert args["target_route"] == mine["target_routes"][0]
        result = await DescentWorld.call(world, tool, args)
        if tool == "mine_reward":
            # The example ladder is one certified segment from the reward stand.
            ladder = reserve_proofs[0]
            mine["ladder_routes"] = [{**ladder, "start": tile(82, 25, 0), "path": ladder["path"][25:]}]
        return result

    world.call = call
    result = await host(world, tmp_path / "remote.sqlite", limits("depth")).run(GOALS)
    assert result["status"] == "completed", result
    assert old_durabilities == [4, 1]
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_node", "mine_reward", "mine_transition"]
    assert len({args["operation_id"] for _, _, args in world.writes}) == 4
