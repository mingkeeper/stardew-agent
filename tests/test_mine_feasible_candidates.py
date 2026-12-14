"""Select a feasible mine candidate before committing to its route."""

from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _choose
from stardew_agent.season_mine_recovery import route_target

from test_mine_compact_ladder_route import FarLadder, limits
from test_mine_compact_target_routes import remote_world
from test_mine_terminal_rewards import RewardFloor
from test_season_mine_descent import TOOLS, stack, tile


def choose(world, mode="ore", *, actions=8, hits=4, avoided=(), finish=83, tools=TOOLS):
    return _choose(world.state, replace(limits(mode), finish_floor=finish), tools,
                   actions_left=actions, hits_left=hits, tried=set(),
                   interruption_threats=set(), avoided=set(avoided))


def two_ores():
    world = FarLadder()
    world.node("near", "(O)764", 1, 9)
    world.node("farther", "(O)764", 4, 3)
    return world


@pytest.mark.parametrize("failure", ["hits", "stamina"])
def test_ore_skips_closer_unaffordable_node(failure):
    world = two_ores()
    if failure == "stamina":
        world.state["player"]["energy"] = limits("ore").stamina_reserve + 2
    action = choose(world, hits=1 if failure == "hits" else 4)
    assert action.tool == "mine_node" and action.arguments["target_id"] == "farther"


@pytest.mark.parametrize("mode", ["ore", "depth"])
def test_unaffordable_local_stone_does_not_hide_verified_remote_ore(mode):
    world, proof = remote_world()
    world.state["mining"].update(transitions=[], ladder_routes=[])
    world.node("near", "(O)764", 1, 9)
    action = choose(world, mode, hits=1)
    assert action.arguments["target_route"] == proof and action.arguments["target_id"] == "remote"


@pytest.mark.parametrize("alternative", ["other_drop", "ore", "ladder", "none"])
def test_optional_pickup_that_does_not_fit_leaves_other_candidates(alternative):
    world = FarLadder()
    state = world.state
    state["inventory"]["items"].append(stack("(O)386", 998, slot=3))
    state["inventory"]["capacity"] = 4
    state["pickups"] = [stack("(O)384", id="a" * 32, target=tile(82, 1, 1), mine_level=82)]
    if alternative == "other_drop":
        state["pickups"].append(stack("(O)386", id="b" * 32, target=tile(82, 4, 1), mine_level=82))
        expected = ("mine_pickup", "b" * 32)
    elif alternative == "ore":
        world.node("gold", "(O)764", 2, 3)
        expected = ("mine_node", "gold")
    else:
        expected = ("mine_transition", "far-ladder")
    if alternative == "none":
        state["mining"].update(transitions=[], ladder_routes=[])
        with pytest.raises(SeasonPaused, match="^mine_descent_inventory_unavailable$"):
            choose(world)
    else:
        action = choose(world)
        assert (action.tool, action.arguments["target_id"]) == expected


def two_ladders():
    world = FarLadder("stone")
    mine = world.state["mining"]
    alternate = {"id": "other-ladder", "kind": "ladder_down", "target": tile(82, 29, 3), "destination_level": 83}
    mine["transitions"].insert(0, alternate)
    threat = {**mine["ladder_routes"][0], "status": "threat_blocked", "target_id": alternate["id"],
              "target": alternate["target"], "clearance": None, "blocker_ids": ["actor"],
              "path": [tile(82, 0, y) for y in (1, 2, 3)] + [tile(82, x, 3) for x in range(1, 29)]}
    mine["ladder_routes"].insert(0, threat)
    mine["monsters"] = [{"id": "actor", "health": 5, "target": tile(82, 23, 3)}]
    return world


@pytest.mark.parametrize("mode", ["ore", "depth"])
def test_ladder_blocked_by_monster_does_not_hide_verified_clearance(mode):
    world = two_ladders()
    action = choose(world, mode)
    assert action.tool == "mine_node" and action.arguments["max_hits"] == 1
    assert action.arguments["ladder_route"]["target_id"] == "far-ladder"


@pytest.mark.parametrize("mode", ["ore", "depth"])
def test_excluded_ladder_prefix_cannot_be_replaced_by_unrelated_stone(mode):
    world = FarLadder("stone")
    world.node("ordinary", "(O)56", 1, 3)
    mine = world.state["mining"]
    first = mine["ladder_routes"][0]["clearance"]
    with pytest.raises(SeasonPaused, match="^mine_descent_no_alternative_route$"):
        choose(world, mode, avoided={route_target("mine_node", first)})


@pytest.mark.parametrize("mode", ["ore", "depth"])
def test_ladder_prefix_does_not_strike_toward_a_later_excluded_blocker(mode):
    world = FarLadder("stone")
    world.node("second", "(O)56", 26, 3)
    second = world.state["mining"]["nodes"][-1]
    second["target"] = tile(82, 26, 0)
    with pytest.raises(SeasonPaused, match="^mine_descent_no_alternative_route$"):
        choose(world, mode, avoided={route_target("mine_node", {"target_id": second["id"], "target": second["target"]})})


@pytest.mark.parametrize("mode", ["ore", "depth"])
def test_mandatory_reward_cannot_be_skipped_for_a_ladder(mode):
    world = RewardFloor(100)
    world.ladder()
    with pytest.raises(SeasonPaused, match="^mine_descent_reward_capability_unavailable$"):
        choose(world, mode, finish=101, tools=TOOLS - {"mine_reward"})


@pytest.mark.parametrize("failure,reason", [
    ("hits", "mine_descent_hit_budget"), ("stamina", "mine_descent_stamina_limit"),
    ("tool", "mine_descent_tool_unavailable"), ("actions", "mine_descent_action_budget"),
])
def test_all_unaffordable_nodes_keep_the_specific_pause(failure, reason):
    world = two_ores()
    world.state["mining"].update(transitions=[], ladder_routes=[])
    if failure == "stamina":
        world.state["player"]["energy"] = limits("ore").stamina_reserve
    with pytest.raises(SeasonPaused, match=f"^{reason}$"):
        choose(world, hits=0 if failure == "hits" else 4, actions=0 if failure == "actions" else 8,
               tools=TOOLS - {"mine_node"} if failure == "tool" else TOOLS)
