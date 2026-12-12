from copy import deepcopy

import pytest

from stardew_agent.backends.agentcontrol import _parse_tile
from stardew_agent.route_cost import Clearance, compare_route
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonLoop, ref
from stardew_agent.season_m1 import decide_m1
from stardew_agent.skills.farming import action_request
from test_season_loop import World
from test_season_m1_wood import PLAN


def tile(x, y, **fields):
    return {"map_id": "Farm", "x": x, "y": y, "in_bounds": True, "same_frame": True,
            "kind": "unknown", "route_passable": True, **fields}


def route_world(kind="weed", depth=3):
    world = World()
    start = tile(0, 0)
    tool = "(W)47" if kind == "weed" else "(T)Pickaxe"
    blocker = tile(1, 0, kind="obstacle", obstacle=kind, route_passable=False, route_clearance={
        "kind": kind, "item_id": tool, "energy": 0 if kind == "weed" else 2,
    })
    target = tile(4, 0, kind="obstacle", obstacle="twig", route_passable=False)
    around = [tile(x, depth) for x in range(4)] + [tile(x, y) for x in (0, 3) for y in range(1, depth)]
    world.state["tiles"] = [start, blocker, tile(2, 0), tile(3, 0), target, *around]
    world.state["player"].update(x=0, y=0, energy=10)
    world.state["inventory"]["items"] = [
        {"item_id": item_id, "quantity": 1, "quality": 0, "slot": slot}
        for slot, item_id in enumerate(("(T)Axe", tool))
    ]
    return world, blocker, target


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["weed", "stone"])
async def test_wood_clearance_is_one_guarded_action_with_no_wood_credit(kind):
    world, blocker, target = route_world(kind, depth=4)
    plan = SeasonPlan.model_validate(PLAN)
    action = await decide_m1(world.state, plan, [], world.call)
    assert action.tool == "farm_clear"
    assert action.arguments == {"target": ref(blocker).to_dict(), "obstacle": kind, "route_clearance": kind}
    assert action.metric is None and not action.metadata

    blocker.update(tile(1, 0), obstacle=None, route_clearance=None)
    after = await decide_m1(world.state, plan, [], world.call)
    assert after.arguments == {"target": ref(target).to_dict(), "obstacle": "twig"}


@pytest.mark.anyio
@pytest.mark.parametrize("condition", [
    "short-around", "missing-tool", "no-energy", "old-bridge", "other-frame", "grass",
    "crop", "exit", "already-passable",
])
async def test_keep_walking_when_clearance_is_unjustified(condition):
    world, blocker, target = route_world("stone" if condition == "no-energy" else "weed",
                                        depth=1 if condition == "short-around" else 4)
    if condition == "missing-tool":
        world.state["inventory"]["items"].pop()
    if condition == "no-energy":
        world.state["player"]["energy"] = 3
    if condition == "old-bridge":
        for spot in world.state["tiles"]:
            spot.pop("route_passable")
        blocker.pop("route_clearance")
    if condition == "other-frame":
        blocker["same_frame"] = False
    if condition == "grass":
        blocker.update(kind="grass", route_passable=True)
    if condition == "crop":
        blocker.update(crop={"crop_id": "472"}, has_hoe_dirt=True)
    if condition == "exit":
        world.state["exits"] = [{"target": ref(blocker).to_dict()}]
    if condition == "already-passable":
        blocker["route_passable"] = True
    action = await decide_m1(world.state, SeasonPlan.model_validate(PLAN), [], world.call)
    assert action.arguments == {"target": ref(target).to_dict(), "obstacle": "twig"}


@pytest.mark.anyio
async def test_known_near_branch_wins_and_pickup_still_has_priority():
    world, _, target = route_world("stone", depth=4)
    target["obstacle"] = "tree"
    branch = tile(0, 2, kind="obstacle", obstacle="twig", route_passable=False)
    world.state["tiles"].append(branch)
    plan = SeasonPlan.model_validate(PLAN)
    action = await decide_m1(world.state, plan, [], world.call)
    assert action.arguments == {"target": ref(branch).to_dict(), "obstacle": "twig"}

    world.state["pickups"] = [{"id": "wood-guid", "item_id": "(O)388", "quality": 0, "quantity": 2,
                               "chunk_count": 2, "target": ref(tile(0, 1)).to_dict()}]
    action = await decide_m1(world.state, plan, [], world.call)
    assert action.tool == "move_to" and action.metadata == {"native_wood_drop": "wood-guid"}


@pytest.mark.anyio
async def test_resume_after_clearance_with_lost_response_does_not_swing_twice(tmp_path):
    world, blocker, target = route_world()
    writes = []

    async def call(tool, args):
        if tool == "farm_clear":
            writes.append(args)
            assert len(writes) == 1 and args["target"] == ref(blocker).to_dict()
            blocker.update(tile(1, 0), obstacle=None, route_clearance=None)
            raise ConnectionError("lost after clearing")
        return await world.call(tool, args)

    async def decide(state, plan, records, read):
        action = await decide_m1(state, plan, records, read)
        if action.arguments["target"] == ref(target).to_dict():
            return None
        return action

    path = tmp_path / "route.sqlite"
    first = SeasonLoop(call, path, run_id="shortcuts", decide=decide, observe_interval=0)
    assert (await first.run(PLAN))["reason"] == "disconnected"
    resumed = SeasonLoop(call, path, run_id="shortcuts", decide=decide, observe_interval=0)
    assert (await resumed.run(PLAN))["status"] == "completed"
    assert len(writes) == 1
    verified = next(row for row in resumed.records() if row["status"] == "verified")
    assert verified["evidence"]["metrics"] == {}
    assert not any(row["status"] == "wood_pickup_observed" for row in resumed.records())
    assert verified["evidence"]["after"]["inventory"]["items"] == world.state["inventory"]["items"]


def test_route_comparison_limits_total_stamina_and_cannot_use_unknown_tiles():
    start = (0, 0)
    end = (4, 0)
    passable = {start, end, (2, 0)} | {(x, 5) for x in range(5)} | {
        (x, y) for x in (0, 4) for y in range(1, 5)
    }
    blockers = {(1, 0): Clearance(1, 2), (3, 0): Clearance(0.75, 0)}
    route = compare_route(start, {end}, passable, blockers, energy_budget=2)
    assert route.around.steps == 14
    assert route.shortcut.steps == 4 and route.shortcut.clears == ((1, 0), (3, 0))
    assert compare_route(start, {end}, passable, blockers, energy_budget=1).shortcut is None
    assert compare_route(start, {end}, passable - {(2, 5)}, blockers, energy_budget=2).shortcut is None


def test_optional_bridge_evidence_and_guard_preserve_legacy_contract():
    _, blocker, _ = route_world()
    raw = deepcopy(blocker)
    normalized = _parse_tile(raw).to_dict()
    assert normalized["route_passable"] is False
    assert normalized["route_clearance"] == raw["route_clearance"]
    raw.pop("route_clearance")
    raw.pop("route_passable")
    assert "route_passable" not in _parse_tile(raw).to_dict()
    args = {"session_id": "farm", "control_epoch": 0, "operation_id": "one",
            "target": ref(blocker).to_dict(), "obstacle": "weed"}
    assert action_request("farm_clear", args).action_args == {"obstacle": "weed"}
    assert action_request("farm_clear", {**args, "route_clearance": "weed"}).action_args == {
        "obstacle": "weed", "route_clearance": "weed",
    }
