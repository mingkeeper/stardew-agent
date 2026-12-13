"""The requested objective stays bound to a whole descent and its journal."""

import json
import sqlite3
from dataclasses import replace

import pytest

from stardew_agent.season_mine_descent import make_mine_descent_policy

from test_mine_terminal_rewards import RewardFloor
from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, stack, terrain, tile


def choices():
    world = DescentWorld()
    world.reenter(82)
    world.ladder()
    world.state["mining"]["nodes"] = []
    world.node("gold", "(O)764", 2, 3)
    world.state["pickups"] = [stack("(O)384", id="a" * 32, target=tile(82, 1, 1), mine_level=82, chunk_count=1)]
    return world


@pytest.mark.anyio
@pytest.mark.parametrize("stop_here", [False, True])
@pytest.mark.parametrize("objective", ["ore", "depth"])
async def test_same_map_selects_by_objective_and_stops_on_finish_floor(tmp_path, objective, stop_here):
    world = choices()
    limits = replace(LIMITS, start_floor=82, finish_floor=82 if stop_here else 83, objective=objective)
    loop = host(world, tmp_path / "objective.sqlite", limits)
    assert (await loop.run(GOALS))["status"] == "completed"
    tools = ["mine_pickup", "mine_node"] if objective == "ore" else []
    if not stop_here:
        tools.append("mine_transition")
    assert [tool for _, tool, _ in world.writes] == tools
    assert world.state["mining"]["floor"] == limits.finish_floor


@pytest.mark.anyio
async def test_depth_claims_special_reward_before_stopping_without_mining(tmp_path):
    world = RewardFloor(100)
    world.node("gold", "(O)764", 2, 3)
    world.ladder()
    limits = replace(LIMITS, start_floor=100, finish_floor=100, objective="depth")
    assert (await host(world, tmp_path / "reward.sqlite", limits).run(GOALS))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_reward"]
    assert world.state["mining"]["special_reward"]["received"] is True


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["walk_plus_strikes", "tie", "hit_budget"])
async def test_depth_without_ladder_compares_verified_paths_and_target_strikes(tmp_path, case):
    world = DescentWorld()
    world.reenter(82)
    mine = world.state["mining"]
    mine["nodes"] = []
    if case == "tie":
        world.node("aaa-ordinary", "(O)762", 1, 3)
        world.node("zzz-ore", "(O)764", 0, 3)
        mine["nodes"][-1]["target"] = tile(82, 0, 2)
        world.state["tiles"].append(terrain(82, 0, 1, "."))
    else:
        world.node("aaa-ordinary", "(O)762", 0, 12 if case == "walk_plus_strikes" else 6)
        world.node("zzz-ore", "(O)764", 2 if case == "walk_plus_strikes" else 4, 3)
    observe = world.call

    async def call(tool, args):
        if tool == "observe":
            return await observe(tool, args)
        world.writes.append((82, tool, args))
        raise ConnectionError("capture first plan without returning an effect")

    world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective="depth",
                     max_hits=1 if case == "hit_budget" else LIMITS.max_hits)
    result = await host(world, tmp_path / "search.sqlite", limits).run(GOALS)
    assert result["reason"] == "disconnected"
    _, tool, args = world.writes[0]
    assert (tool, args["target_id"], args["max_hits"]) == ("mine_node", "zzz-ore", 1)


@pytest.mark.anyio
async def test_depth_uses_reachable_ladder_when_another_has_no_verified_route(tmp_path):
    world = choices()
    world.state["mining"]["transitions"].insert(
        0, {"id": "unreachable", "kind": "ladder_down", "target": tile(82, 18, 10), "destination_level": 83},
    )
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective="depth")
    assert (await host(world, tmp_path / "alternate.sqlite", limits).run(GOALS))["status"] == "completed"
    assert [(tool, args["target_id"]) for _, tool, args in world.writes] == [("mine_transition", "ladder")]


@pytest.mark.anyio
async def test_objective_cannot_change_before_first_write_or_during_takeover(tmp_path):
    world = choices()
    watch = world.state["mine_survival"]
    watch["state"] = "defending"
    journal = tmp_path / "takeover.sqlite"
    depth = replace(LIMITS, start_floor=82, finish_floor=83, objective="depth")
    loop = host(world, journal, depth)
    assert (await loop.run(GOALS))["reason"] == "mine_survival_interrupted"
    records = loop.records()
    assert [row["status"] for row in records] == ["started", "paused"]
    assert records[0]["evidence"]["objective"] == "depth"
    world.state["control_epoch"] += 1
    watch["state"] = "watching"
    seq = world.state["seq"]
    ore = replace(depth, objective="ore")
    assert (await host(world, journal, ore).run(GOALS, resume_control=True))["reason"] == "mine_descent_objective_changed"
    assert world.state["seq"] == seq and loop.records() == records and not world.writes
    assert (await loop.run(GOALS))["reason"] == "control_changed"
    assert (await loop.run(GOALS, resume_control=True))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_transition"]
    assert (await host(world, journal, ore).run(GOALS))["reason"] == "mine_descent_objective_changed"


@pytest.mark.anyio
async def test_pre_objective_journal_resumes_as_ore_and_rejects_depth_with_pending_receipt(tmp_path):
    world = choices()
    world.break_on = (82, "mine_pickup")
    journal = tmp_path / "legacy.sqlite"
    ore = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, journal, ore)
    assert (await loop.run(GOALS))["reason"] == "disconnected"
    with sqlite3.connect(journal) as db:
        for seq, raw in db.execute("SELECT seq, record FROM journal"):
            row = json.loads(raw)
            row["evidence"].pop("objective", None)
            if "mine_descent" in row["metadata"]:
                row["metadata"]["mine_descent"]["limits"].pop("objective")
            db.execute("UPDATE journal SET record = ? WHERE seq = ?", (json.dumps(row), seq))
    records = loop.records()
    assert records[-2]["status"] == "receipt"
    assert (await host(world, journal, replace(ore, objective="depth")).run(
        GOALS, resume_control=True,
    ))["reason"] == "mine_descent_objective_changed"
    assert loop.records() == records and len(world.writes) == 1
    assert (await loop.run(GOALS))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_pickup", "mine_node", "mine_transition"]


def test_objective_defaults_to_ore_and_rejects_unknown_values():
    assert LIMITS.objective == "ore"
    with pytest.raises(ValueError, match="invalid mine descent limits"):
        make_mine_descent_policy(DescentWorld().call, replace(LIMITS, objective="deep"))
