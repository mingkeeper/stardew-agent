"""Native mine weeds at zero durability still take one real sweep."""

from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from stardew_agent.mcp_server import MINING_TOOLS
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent_evidence import compact_ladder_routes, compact_target_routes
from stardew_agent.skills.farming import action_request

from test_mine_compact_ladder_route import FarLadder, choose, limits
from test_mine_compact_target_routes import remote_world
from test_season_mine_descent import GOALS, host, terrain, tile


def assert_one_sweep(action, proof, field):
    assert action.tool == "mine_scythe"
    assert action.arguments["tool_slot"] == 2 and action.arguments["tool_item_id"] == "(W)47"
    assert action.arguments[field] == proof
    args = {**action.arguments, "session_id": "fixture", "operation_id": "one", "control_epoch": 0}
    schema = next(tool.inputSchema for tool in MINING_TOOLS if tool.name == action.tool)
    Draft202012Validator(schema).validate(args)
    assert action_request(action.tool, args).action_args[field] == proof


def test_near_ladder_counts_zero_durability_weed_as_one_sweep():
    world = FarLadder()
    mine = world.state["mining"]
    mine["transitions"] = [{"id": "near", "kind": "ladder_down", "target": tile(82, 6, 0), "destination_level": 83}]
    mine["ladder_routes"] = []
    world.weed(3, 0, durability=0)
    world.state["tiles"][3] = terrain(82, 3, 0, "w")
    action = choose(world, actions=2)
    assert action.tool == "mine_scythe"
    assert action.metadata["expected_swings"] == 1
    assert action.arguments["target"] == tile(82, 3, 0)


@pytest.mark.parametrize("value", [0, None, -1, False, True])
def test_far_ladder_distinguishes_zero_weed_from_invalid_durability(value):
    world = FarLadder("weed")
    mine = world.state["mining"]
    mine["weeds"][0]["remaining_durability"] = value
    route = mine["ladder_routes"][0]
    if type(value) is int and value == 0:
        assert compact_ladder_routes(world.state) == {"far-ladder": route}
        assert_one_sweep(choose(world, actions=2), route, "ladder_route")
    else:
        assert not compact_ladder_routes(world.state)


def test_ladder_counts_native_weeds_later_in_the_path():
    world = FarLadder("stone")
    world.weed(26, 0, durability=0)
    world.state["tiles"].append(terrain(82, 26, 0, "w"))
    route = world.state["mining"]["ladder_routes"][0]
    assert compact_ladder_routes(world.state) == {"far-ladder": route}
    assert choose(world).arguments["target_id"] == "first-stone"
    world.state["mining"]["weeds"][0]["remaining_durability"] = False
    assert not compact_ladder_routes(world.state)


def test_later_malformed_weed_outside_tile_window_is_not_cleared_implicitly():
    world = FarLadder("stone")
    world.weed(26, 0, durability=False)
    assert not compact_ladder_routes(world.state)


@pytest.mark.parametrize("distance", ["near", "far"])
def test_zero_durability_stone_is_not_a_clearance_candidate(distance):
    world = FarLadder("stone")
    mine = world.state["mining"]
    if distance == "near":
        mine["ladder_routes"] = []
        mine["transitions"][0]["target"] = tile(82, 6, 0)
        mine["nodes"][0]["target"] = tile(82, 3, 0)
        world.state["tiles"][3] = terrain(82, 3, 0, "n")
    mine["nodes"][0]["remaining_durability"] = 0
    with pytest.raises(SeasonPaused, match="^mine_descent_ladder_route_unverified$"):
        choose(world)


@pytest.mark.parametrize("obstacles", [((12, "weed", 0), (23, "stone", 3)),
                                        ((12, "stone", 3), (23, "weed", 0))])
def test_remote_reward_prices_zero_weed_at_one_sweep_at_any_position(obstacles):
    world, proof = remote_world("coal_bag", obstacles=obstacles)
    proof["cost"] += 5  # The fixture builder otherwise prices zero as no action.
    validated = compact_target_routes(world.state)[("coal_bag", "remote")]
    assert validated == (proof, 1, 1)
    action = choose(world, actions=3)
    if proof["clearance"]["kind"] == "weed":
        assert_one_sweep(action, proof, "target_route")
    else:
        assert action.tool == "mine_node" and action.arguments["target_route"] == proof
        assert action.arguments["max_hits"] == 1
    assert choose(world, actions=2).tool == "mine_transition"
    proof["cost"] -= 5
    assert not compact_target_routes(world.state)


@pytest.mark.parametrize("bad", [None, -1, False, True, "0"])
def test_compact_target_rejects_invalid_reported_weed_durability(bad):
    world, proof = remote_world("coal_bag", obstacles=((12, "weed", 0),))
    proof["cost"] += 5
    assert compact_target_routes(world.state)
    original = deepcopy(proof["clearance"])
    proof["clearance"]["remaining_durability"] = bad
    assert not compact_target_routes(world.state)
    proof["clearance"] = {**original, "target_id": "wrong-weed"}
    assert not compact_target_routes(world.state)


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["ore", "depth"])
@pytest.mark.parametrize("bad_receipt", [None, "before", "after", "missing", "tool"])
async def test_far_ladder_rechecks_zero_weed_clearance_before_descending(tmp_path, mode, bad_receipt):
    world = FarLadder("weed")
    world.state["mining"]["weeds"][0]["remaining_durability"] = 0
    native = world.call

    async def call(tool, args):
        receipt = await native(tool, args)
        if tool == "mine_scythe":
            if bad_receipt in {"before", "after"}:
                receipt[bad_receipt]["remaining_durability"] = False
            elif bad_receipt == "missing":
                del receipt["after"]["remaining_durability"]
            elif bad_receipt == "tool":
                receipt["before"]["tool_slot"] += 1
        return receipt

    world.call = call
    outcome = await host(world, tmp_path / "zero-weed.sqlite", limits(mode)).run(GOALS)
    if bad_receipt:
        assert outcome["status"] == "paused" and outcome["reason"] == "mine_descent_clearance_unverified"
        assert [tool for _, tool, _ in world.writes] == ["mine_scythe"]
    else:
        assert outcome["status"] == "completed", outcome
        (first_floor, first, args), (_, next_tool, next_args) = world.writes
        assert first_floor == 82 and (first, next_tool) == ("mine_scythe", "mine_transition")
        assert args["ladder_route"]["status"] == "clearance" and next_args["ladder_route"]["status"] == "clear"
        assert args["operation_id"] != next_args["operation_id"]
