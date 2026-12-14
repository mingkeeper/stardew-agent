"""Compact ladder observations and writes over offline native-shaped frames."""

from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from stardew_agent.mcp_server import MINING_TOOLS
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _choose
from stardew_agent.skills.farming import action_request

from test_season_mine_descent import GOALS, LIMITS, TOOLS, DescentWorld, host, terrain, tile


def limits(mode):
    return replace(LIMITS, start_floor=82, finish_floor=83, objective=mode)


class FarLadder(DescentWorld):
    def __init__(self, kind=None):
        super().__init__()
        self.reenter(82)
        self.kind = kind
        self.state["mine_survival"].update(clearance_supported=True, ladder_defense_supported=True)
        mine = self.state["mining"]
        mine["transitions"] = [{"id": "far-ladder", "kind": "ladder_down", "target": tile(82, 29, 0),
                                "destination_level": 83}]
        mine["nodes"] = []
        if kind == "stone":
            self.node("first-stone", "(O)56", 24, 4)
            mine["nodes"][-1]["target"] = tile(82, 24, 0)
        elif kind == "weed":
            self.weed(24, 0)
        self.refresh()

    def refresh(self):
        mine = self.state["mining"]
        ladder = mine["transitions"][0]
        actor = self.state["player"]
        path = [tile(82, x, 0) for x in range(actor["x"] + 1, 29)]
        proof = {
            "visit_id": mine["visit_id"], "control_epoch": self.state["control_epoch"],
            "start": tile(82, actor["x"], 0), "target_id": ladder["id"], "target": ladder["target"],
            "destination_level": 83, "status": "clear", "path": path, "blocker_ids": [],
        }
        blocker = next(iter(mine["nodes"] if self.kind == "stone" else mine["weeds"]), None)
        if blocker is not None:
            proof.update(status="clearance", clearance={
                "kind": self.kind, "target_id": blocker["id"], "target": blocker["target"],
                "stand": tile(82, 23, 0), "path": [step for step in path if step["x"] < 24],
            })
        mine["ladder_routes"] = [proof]

    async def call(self, tool, args):
        if tool == "observe" and args.get("targets"):
            for target in args["targets"]:
                if target == tile(82, 24, 0) and not any(row["x"] == 24 for row in self.state["tiles"]):
                    self.state["tiles"].append(terrain(82, 24, 0, "w" if self.kind == "weed" else "n"))
        if tool == "mine_node":
            assert args["ladder_route"] == self.state["mining"]["ladder_routes"][0]
            assert args["max_hits"] == 1
            self.writes.append((82, tool, deepcopy(args)))
            mine = self.state["mining"]
            source = mine["nodes"][0]
            durability = source["remaining_durability"]
            needs_more = durability > 3
            before = {"floor": 82, "visit_id": mine["visit_id"], "target_id": source["id"],
                      "hits": 0, "node_present": True, "remaining_durability": durability,
                      "stamina": self.state["player"]["energy"]}
            if needs_more:
                source["remaining_durability"] -= 3
            else:
                mine["nodes"].remove(source)
                self.state["tiles"] = [row for row in self.state["tiles"] if row["x"] != 24]
            self.state["player"]["energy"] -= 2
            self.state["player"].update(tile(82, 23, 0))
            self.refresh()
            return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                    "status": "partial" if needs_more else "succeeded",
                    "reason": "hit_limit" if needs_more else "node_broken",
                    "before": before, "after": {**before, "hits": 1, "node_present": needs_more,
                    "remaining_durability": source["remaining_durability"] if needs_more else None,
                    "stamina": self.state["player"]["energy"], "picked_up": [], "inventory_gains": [], "pickup_batches": []}}
        if tool in {"mine_transition", "mine_scythe"}:
            assert args["ladder_route"] == self.state["mining"]["ladder_routes"][0]
        result = await super().call(tool, args)
        if tool == "mine_scythe":
            self.refresh()
        return result


def choose(world, mode="depth", *, actions=6, hits=2):
    return _choose(world.state, limits(mode), TOOLS | {"mine_survival"}, actions_left=actions, hits_left=hits,
                   tried=set(), interruption_threats=set(), avoided=set())


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["ore", "depth"])
@pytest.mark.parametrize("kind", [None, "stone", "weed"])
async def test_far_ladder_single_run_replans_after_each_clearance(tmp_path, mode, kind):
    world = FarLadder(kind)
    loop = host(world, tmp_path / "ladder.sqlite", limits(mode))
    result = await loop.run(GOALS)
    assert result["status"] == "completed", result
    actions = [(tool, args) for _, tool, args in world.writes]
    expected = {"stone": ["mine_node", "mine_node"], "weed": ["mine_scythe"], None: []}
    assert [tool for tool, _ in actions] == [*expected[kind], "mine_transition"]
    assert len({args["operation_id"] for _, args in actions}) == len(actions)
    assert sum(row["status"] == "observed" for row in loop.records()) == len(actions)


@pytest.mark.parametrize("bad", ["old_bridge", "start", "destination_level", "target", "visit_id", "control_epoch", "jump",
                                 "wall", "unknown_monster", "near_monster", "prefix", "invalid_kind"])
def test_rejects_unbound_or_contradicted_routes(bad):
    world = FarLadder("stone" if bad in {"prefix", "invalid_kind"} else None)
    state = world.state
    mine = state["mining"]
    proof = mine["ladder_routes"][0]
    if bad == "old_bridge":
        del mine["ladder_routes"]
    elif bad == "jump":
        del proof["path"][5]
    elif bad == "wall":
        state["tiles"][4]["route_passable"] = False
    elif bad in {"unknown_monster", "near_monster"}:
        mine["monsters"] = [{"id": "actor", "health": 8,
                             "target": tile(81 if bad == "unknown_monster" else 82, 4, 0)}]
    elif bad == "prefix":
        proof["clearance"]["path"] = proof["clearance"]["path"][:-1]
    elif bad == "invalid_kind":
        proof["clearance"]["kind"] = []
    else:
        proof[bad] = {"start": tile(82, 0, 1), "destination_level": 84, "target": tile(82, 29, 1),
                      "visit_id": "other", "control_epoch": state["control_epoch"] + 1}[bad]
    with pytest.raises(SeasonPaused, match="ladder_route_unverified|risk_unverified|threat_route_unverified"):
        choose(world)


def test_near_route_actor_only_arms_local_ladder_defense():
    world = FarLadder("stone")
    mine = world.state["mining"]
    mine["monsters"] = [{"id": "actor", "health": 8, "target": tile(82, 24, 2)}]
    with pytest.raises(SeasonPaused, match="ladder_route_unverified"):
        choose(world)
    world.state["tiles"].append(terrain(82, 24, 0, "n"))
    proof = mine["ladder_routes"][0]
    del proof["clearance"]
    proof.update(status="threat_blocked", blocker_ids=["actor"])
    action = choose(world)
    assert action.tool == "mine_survival"
    assert action.arguments["mode"] == "defend_ladder"
    assert "ladder_route" not in action.arguments
    world.state["mine_survival"]["ladder_defense"] = {"visit_id": mine["visit_id"]}
    with pytest.raises(SeasonPaused, match="ladder_threat_blocked"):
        choose(world)
    proof["blocker_ids"] = ["missing"]
    with pytest.raises(SeasonPaused, match="ladder_route_unverified"):
        choose(world)


@pytest.mark.parametrize("actions,hits", [(2, 2), (3, 1)])
def test_clearance_reserves_first_blocker_and_descent_budget(actions, hits):
    with pytest.raises(SeasonPaused, match="ladder_route_unverified"):
        choose(FarLadder("stone"), actions=actions, hits=hits)


@pytest.mark.parametrize("kind", [None, "stone", "weed"])
def test_mcp_preserves_compact_proof(kind):
    action = choose(FarLadder(kind))
    args = {**action.arguments, "session_id": "session", "operation_id": "operation", "control_epoch": 0}
    schema = next(tool.inputSchema for tool in MINING_TOOLS if tool.name == action.tool)
    Draft202012Validator(schema).validate(args)
    request = action_request(action.tool, args)
    assert request.action_args["ladder_route"] == action.arguments["ladder_route"]


@pytest.mark.anyio
async def test_does_not_write_when_proof_disappears_at_preflight(tmp_path):
    world = FarLadder()
    underlying_call = world.call
    read_count = 0

    async def call(tool, args):
        nonlocal read_count
        if tool == "observe":
            read_count += 1
            if read_count == 2:
                del world.state["mining"]["ladder_routes"]
        return await underlying_call(tool, args)

    world.call = call
    result = await host(world, tmp_path / "revoked.sqlite", limits("depth")).run(GOALS)
    assert (result["status"], result["reason"]) == ("paused", "mine_descent_ladder_route_unverified")
    assert not world.writes and read_count < 10


@pytest.mark.anyio
async def test_replans_a_changed_route_before_first_write(tmp_path):
    world = FarLadder()
    underlying_call = world.call
    path = world.state["mining"]["ladder_routes"][0]["path"]
    read_count = 0

    async def call(tool, args):
        nonlocal read_count
        if tool == "observe":
            read_count += 1
            if read_count == 2:
                path[23:24] = [tile(82, 23, 1), tile(82, 24, 1), tile(82, 24, 0)]
        return await underlying_call(tool, args)

    world.call = call
    result = await host(world, tmp_path / "changed.sqlite", limits("depth")).run(GOALS)
    assert result["status"] == "completed", result
    _, tool, args = world.writes[0]
    assert tool == "mine_transition" and args["ladder_route"]["path"] == path
    assert len(world.writes) == 1 and read_count < 12


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["cleared", "takeover", "arriving", "partial_approach"])
async def test_far_ladder_defense_approach_then_clearance(tmp_path, case):
    world = FarLadder("stone")
    state = world.state
    mine, watch = state["mining"], state["mine_survival"]
    watch.update(min_health=35, recovered_epoch=None, interrupted_operation_id=None, reason=None)
    mine["monsters"] = [{"id": "actor", "health": 8, "target": tile(82, 24, 2)}]
    proof = mine["ladder_routes"][0]
    del proof["clearance"]
    proof.update(status="threat_blocked", blocker_ids=["actor"])
    if case == "arriving":
        mine["ladder_routes"] = []
    native, polls = world.call, 0

    async def call(tool, args):
        nonlocal polls
        defense = watch.get("ladder_defense")
        if case == "arriving" and tool == "observe" and not defense and state["seq"] > 0:
            mine["ladder_routes"] = [proof]
        if tool == "observe" and defense and defense["state"] != "cleared" and polls < 51:
            polls += 1
            watch["remaining_ms"] -= 200
            if polls == 1:
                defense["state"] = "engaging"
            if case == "takeover" and polls == 2:
                state["control_epoch"] = 3
            if polls == 50:
                state["control_epoch"] = 1
                watch.update(state="defending", reason="approaching_threat")
                if case == "partial_approach":
                    state["player"]["x"] = 14
                    defense.update(state="blocked", reason="ladder_engagement_unreachable")
            if polls == 51:
                state["control_epoch"] = 2
                watch.update(state="watching", reason=None, recovered_epoch=2)
                if case != "partial_approach":
                    defense["state"] = "cleared"
                mine["monsters"] = []
                world.refresh()
        if tool != "mine_survival":
            return await native(tool, args)
        assert defense is None
        world.writes.append((82, tool, deepcopy(args)))
        binding = {key: args[key] for key in ("operation_id", "target_id", "target", "visit_id", "destination_level")}
        watch["ladder_defense"] = {**binding, "requested_epoch": 0, "state": "armed", "reason": None}
        return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch")},
                "status": "succeeded", "reason": "mine_ladder_defense_armed",
                "after": {"ladder_defense": deepcopy(watch["ladder_defense"])}}

    world.call = call
    loop = host(world, tmp_path / "far-defense.sqlite", limits("depth"), tools=TOOLS | {"mine_survival"})
    result = await loop.run(GOALS)
    if case == "takeover":
        assert result["reason"] == "mine_descent_ladder_defense_unverified"
        assert [tool for _, tool, _ in world.writes] == ["mine_survival"]
    else:
        assert result["status"] == "completed", result
        assert polls == 51
        assert [tool for _, tool, _ in world.writes] == ["mine_survival", "mine_node", "mine_node", "mine_transition"]
        assert [record["control_epoch"] for _, _, record in world.writes] == [0, 2, 2, 2]
        assert len({record["operation_id"] for _, _, record in world.writes}) == 4


def test_remote_ladder_blocked_by_several_groups_uses_local_stone_after_first_group():
    world = FarLadder()
    state = world.state
    mine = state["mining"]
    proof = mine["ladder_routes"][0]
    proof.update(status="threat_blocked", blocker_ids=["actor"])
    mine["monsters"] = [{"id": "actor", "health": 50, "target": tile(82, 11, 0)}]
    state["tiles"] = [terrain(82, x, 0, "n" if x in {11, 12} else ".") for x in range(16)]
    world.node("next-stone", "(O)760", 7, 3)
    mine["nodes"][-1]["target"] = tile(82, 7, 1)
    state["tiles"].append(terrain(82, 7, 1, "n"))
    assert choose(world).tool == "mine_survival"
    state["mine_survival"]["ladder_defense"] = {
        "visit_id": mine["visit_id"], "target_id": proof["target_id"], "target": proof["target"],
        "state": "blocked", "reason": "ladder_engagement_unreachable",
    }
    action = choose(world)
    assert action.tool == "mine_node" and action.arguments["target_id"] == "next-stone"
    with pytest.raises(SeasonPaused):
        choose(world, hits=0)
    state["tiles"][4]["route_passable"] = False
    with pytest.raises(SeasonPaused):
        choose(world)
