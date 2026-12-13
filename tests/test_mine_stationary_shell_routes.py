"""A stationary shell needs both scoped native attestations before mining."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _choose
from stardew_agent.season_mine_descent_evidence import stationary_shell_routes
from stardew_agent.skills.farming import action_request
from test_season_mine_descent import GOALS, LIMITS, TOOLS, host, isolated_world, terrain, tile


def stationary_world():
    world = isolated_world()
    state = world.state
    state["mining"]["engagement_node_routes"] = []
    state["mine_survival"]["engagement_probe"] = {
        "visit_id": "visit-81", "control_epoch": 6, "reason": "stationary_shell",
        "target": {"id": "ground", "shell_state": "stationary_guarded", "shell_health": 5},
    }
    return world


@pytest.mark.parametrize("fault", [
    "probe", "epoch", "visit", "target", "shell", "exposed", "moving", "no_route", "bad_engagement", "other_monster",
])
def test_only_the_certified_stationary_shell_is_covered(fault):
    state = stationary_world().state
    watch, mine = state["mine_survival"], state["mining"]
    probe = watch["engagement_probe"]
    if fault == "probe":
        del watch["engagement_probe"]
    if fault == "epoch":
        probe["control_epoch"] = 4
    if fault == "visit":
        probe["visit_id"] = "other"
    if fault == "target":
        probe["target"]["id"] = "other"
    if fault == "shell":
        probe["target"]["shell_health"] = 4
    if fault in {"exposed", "moving"}:
        probe["target"]["shell_state"] = "exposed" if fault == "exposed" else "guarded"
    if fault == "no_route":
        mine["isolated_node_routes"] = []
    if fault == "bad_engagement":
        mine["engagement_node_routes"] = None
    if fault == "other_monster":
        mine["monsters"].append({"id": "other", "health": 150, "target": tile(81, 16, 11)})
        mine["isolated_node_routes"][0]["monster_ids"].append("other")
    assert stationary_shell_routes(state) == {}


@pytest.mark.anyio
@pytest.mark.parametrize("objective", ["ore", "depth"])
@pytest.mark.parametrize("case", ["arrives_in_wait", "exposed_before_write", "unverified"])
async def test_shell_certificate_rechecked_in_a_single_run(tmp_path, objective, case):
    world = stationary_world()
    native = world.call
    state, mine = world.state, world.state["mining"]
    watch = state["mine_survival"]
    probe = deepcopy(watch["engagement_probe"])
    west = deepcopy(mine["isolated_node_routes"][0])
    reads = 0
    requests = []

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            watch["remaining_ms"] -= 100
            watch["engagement_probe"] = deepcopy(probe)
            mine["isolated_node_routes"] = [west] if reads > 1 and any(row["id"] == "west" for row in mine["nodes"]) else []
            if reads == 1 or case == "unverified":
                watch["engagement_probe"]["reason"] = "ground_state_unverified"
            if case == "exposed_before_write" and reads >= 5:
                watch["engagement_probe"]["target"]["shell_state"] = "exposed"
        else:
            requests.append((tool, args))
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "mine.sqlite", replace(LIMITS, start_floor=81, finish_floor=82, objective=objective))
    result = await loop.run(GOALS)
    if case == "arrives_in_wait":
        (tool, args), = requests
        assert tool == "mine_node" and args["isolated_route"] == west
        assert action_request(tool, args).action_args["isolated_route"] == west
        assert args["target_id"] == "west" and "engagement_route" not in args
        assert sum(row["status"] == "observed" and row["operation_id"] == args["operation_id"]
                   for row in loop.records()) == 1
    else:
        assert not requests
    assert result["status"] == "paused"


def test_native_engagement_never_yields_to_shell_isolation():
    world = stationary_world()
    state = world.state
    mine = state["mining"]
    state["tiles"].append(terrain(81, 14, 10, "."))
    assert stationary_shell_routes(state)
    mine["engagement_node_routes"] = [{
        "visit_id": "visit-81", "control_epoch": 6, "start": tile(81, 12, 11), "stand": tile(81, 13, 11),
        "target": tile(81, 14, 11), "target_id": "east", "path": [tile(81, 13, 11)], "monster_id": "ground",
        "engagement_stand": tile(81, 14, 10), "engagement_path": [tile(81, 13, 11), tile(81, 14, 11), tile(81, 14, 10)],
        "required_hits": 1, "hit_stamina": 2,
    }]

    def decide(hits):
        return _choose(state, replace(LIMITS, start_floor=81, finish_floor=82), TOOLS, actions_left=4, hits_left=hits,
                       tried=set(), interruption_threats=set(), avoided=set())

    action = decide(4)
    assert action.arguments["target_id"] == "east" and action.arguments["max_hits"] == 1
    assert "engagement_route" in action.arguments and "isolated_route" not in action.arguments
    with pytest.raises(SeasonPaused, match="mine_descent_engagement_budget"):
        decide(0)
