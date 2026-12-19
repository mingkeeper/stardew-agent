"""Offline replay of the blocked mine visit and bounded descent."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.mcp_server import MINING_TOOLS
from stardew_agent.route_cost import Clearance, compare_route, neighbors
from stardew_agent.season_mine_descent import (
    MineDescentLimits, MineDescentLoop, _interruption_threat_positions, _native_route_avoids_threats, make_mine_descent_policy,
)
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent_evidence import (
    _bag_gains, isolated_node_routes, mine_hit_cancelled, mine_interrupted_break, mine_interrupted_node,
)
from stardew_agent.skills.farming import action_request

from test_mcp_server import anyio_backend
from test_season_loop import GOALS, World

LIMITS = MineDescentLimits(80, 85, 2400, 26, 14, 35, 10)
TOOLS = frozenset({"mine_node", "mine_pickup", "mine_transition", "mine_reward", "mine_scythe"})


# Same-frame route plane from the 20x20 floor 81 observation. No save, farmer,
# session, visit or native target identifiers are retained.
FLOOR_81 = (
    "......########......",
    "..###############...",
    ".################...",
    ".##################.",
    ".#######..S.#######.",
    ".###n.www..n..n#####",
    ".#n..wwww.n...w..###",
    ".#...ww#w.....ww.###",
    ".#...nwwn.wn.w.w.w.#",
    ".##....w..ww.wwwn.##",
    "..#..nw##.wwnwn.w###",
    "..##.www.wnww..w.###",
    "..##..nwww.w.n...###",
    "..##..ww.ww.w.#..###",
    "..##...w..nnw....L.#",
    "..###.........wwn..#",
    "..##.........w....n#",
    "....##....###......#",
    "......#..#...#..###.",
    ".......###....##....",
)


def test_floor_81_needs_clearance_to_reach_the_ladder():
    cells = {(x, y): kind for y, row in enumerate(FLOOR_81) for x, kind in enumerate(row)}
    passable = {point for point, kind in cells.items() if kind in ".SL"}
    stones = {point: Clearance(1.5, 4) for point, kind in cells.items() if kind == "n"}
    weeds = {point: Clearance(1.2, 0) for point, kind in cells.items() if kind == "w"}
    start, stands = (10, 4), set(neighbors((17, 14)))
    assert compare_route(start, stands, passable, stones, energy_budget=270, allow_blocked_route=True).shortcut is None
    route = compare_route(start, stands, passable, stones | weeds, energy_budget=270, allow_blocked_route=True)
    assert route.around is None and any(point in weeds for point in route.shortcut.clears)


def tile(floor, x, y):
    return {"map_id": f"UndergroundMine{floor}", "x": x, "y": y}


def terrain(floor, x, y, kind):
    return {**tile(floor, x, y), "same_frame": True, "in_bounds": True,
            "route_passable": kind in ".SL", "obstacle": "weed" if kind == "w" else None}


def stack(item, count=1, **fields):
    return {"item_id": item, "quantity": count, "quality": 0, "max_stack": 999, **fields}


class DescentWorld(World):
    def __init__(self):
        super().__init__()
        self.writes = []
        self.state["player"].update(energy=270, health=100)
        self.state["inventory"]["items"] = [stack("(T)SteelPickaxe", slot=0), stack("(W)4", slot=1), stack("(W)47", slot=2)]
        self.state["social"] = {"event_state": {"active": False, "controllable": True}}
        self.state["mine_survival"] = {"enabled": True, "state": "watching", "remaining_ms": 60000}
        self.break_on = None
        self.lose_observation = False
        self.respond_on_83 = False
        self.interrupt_hit = False
        self.blocked_after_sweep = False
        self.omit_reward_item = False
        self.reenter(80)

    def reenter(self, floor):
        origin = tile(floor, 0, 0)
        self.state["player"].update(origin)
        self.state.update(map_id=origin["map_id"], pickups=[], tiles=[terrain(floor, x, 0, ".") for x in range(7)])
        self.state["mining"] = {"floor": floor, "visit_id": f"visit-{floor}", "monsters": [], "nodes": [],
                                "pickaxe": {"slot": 0, "item_id": "(T)SteelPickaxe", "hit_damage": 3,
                                            "stamina_per_hit_upper_bound": 2}, "transitions": [], "rewards": [], "weeds": [],
                                "scythe": {"slot": 2, "item_id": "(W)47", "hit_damage": 1,
                                           "stamina_per_hit_upper_bound": 0}}
        if floor < 85 and floor != 82:
            self.ladder()
        if floor == 80:
            self.state["mining"]["rewards"] = [
                {"id": kind, "kind": kind, "target": tile(floor, x, 1), "approach": tile(floor, x, 0), "state": "available"}
                for x, kind in enumerate(("chest", "coal_bag"), 1)
            ]
            self.state["pickups"] = [stack("(O)384", 2, id="a" * 32, target=tile(floor, 3, 1), mine_level=floor, chunk_count=2)]
            self.node("gold", "(O)764", 4, 3)
            self.node("unneeded", "(O)760", 5, 3)
        if floor == 81:
            self.state["tiles"][3] = terrain(floor, 3, 0, "w")
            self.weed(3, 0)
        if floor == 82:
            self.node("nearest", "(O)762", 1, 3)
            self.node("farther", "(O)38", 4, 3)
        if floor == 83 and self.respond_on_83:
            self.state["mine_survival"]["state"] = "responding"

    def ladder(self):
        floor = self.state["mining"]["floor"]
        self.state["mining"]["transitions"] = [{"id": "ladder", "kind": "ladder_down", "target": tile(floor, 6, 1),
                                                "destination_level": floor + 1}]

    def node(self, name, item, x, durability):
        floor = self.state["mining"]["floor"]
        self.state["mining"]["nodes"].append({"id": name, "item_id": item, "target": tile(floor, x, 1),
                                             "remaining_durability": durability})

    def weed(self, x, y, *, durability=1):
        mine = self.state["mining"]
        mine["weeds"].append({"id": f"weed-{x}-{y}", "item_id": "(O)316", "target": tile(mine["floor"], x, y),
                              "remaining_durability": durability})

    def gain(self, item, count):
        items = self.state["inventory"]["items"]
        current = next((row for row in items if row["item_id"] == item), None)
        if current is None:
            items.append(stack(item, count, slot=len(items)))
        else:
            current["quantity"] += count

    async def call(self, tool, args):
        if tool == "observe":
            if self.lose_observation:
                self.lose_observation = False
                raise ConnectionError("native action result persisted before transport closed")
            return await super().call(tool, args)
        state, mine = self.state, self.state["mining"]
        floor, visit = mine["floor"], mine["visit_id"]
        self.writes.append((floor, tool, deepcopy(args)))
        before = {"floor": floor, "visit_id": visit, "target_id": args.get("target_id")}
        ticket = {key: args[key] for key in ("session_id", "control_epoch", "operation_id", "target")}
        ticket.update(status="succeeded", before=before)
        if tool == "mine_transition":
            assert args["visit_id"] == visit and args["destination_level"] == floor + 1
            if floor == 81:
                points = {(row["x"], row["y"]) for row in state["tiles"] if row["route_passable"]}
                player = state["player"]
                assert compare_route((player["x"], player["y"]), set(neighbors((args["target"]["x"], args["target"]["y"]))),
                                     points, {}, energy_budget=0).around is not None
            self.reenter(floor + 1)
            ticket.update(reason="mine_arrived", after={"floor": floor + 1, "visit_id": f"visit-{floor + 1}"})
        elif tool == "mine_scythe":
            assert args["tool_slot"] == 2 and args["tool_item_id"] == "(W)47" and args["visit_id"] == visit
            weed = next(row for row in mine["weeds"] if row["id"] == args["target_id"] and row["target"] == args["target"])
            x, y = weed["target"]["x"], weed["target"]["y"]
            swept = [weed["target"], tile(floor, x + 1, y)]
            source = {"tool_slot": 2, "tool_item_id": "(W)47", **before}
            ticket["before"] = {**source, "item_id": weed["item_id"], "remaining_durability": weed["remaining_durability"]}
            changed = [row for row in mine["weeds"] if row["target"] in swept]
            for row in changed:
                row["remaining_durability"] -= 1
            cleared = [row for row in changed if row["remaining_durability"] <= 0]
            mine["weeds"] = [row for row in mine["weeds"] if row not in cleared]
            places = [row["target"] for row in cleared]
            changed_tiles = [row["target"] for row in changed]
            for row in state["tiles"]:
                target = {axis: row[axis] for axis in ("map_id", "x", "y")}
                if target in places:
                    row.update(obstacle=None, route_passable=not self.blocked_after_sweep)
            removed = weed in cleared
            ticket.update(status="succeeded" if removed else "partial", reason="weed_cleared" if removed else "weed_damaged",
                          after={**source, "same_visit": True, "target_cleared": removed, "swings": 1, "swept_tiles": swept,
                                 "remaining_durability": None if removed else weed["remaining_durability"],
                                 "cleared": places, "changed_tiles": changed_tiles,
                                 "outside_target": [point for point in changed_tiles if point != weed["target"]]})
        elif tool == "mine_reward":
            reward = next(row for row in mine["rewards"] if row["id"] == args["target_id"] and row["state"] == "available")
            assert args["target"] == reward["target"] and args["visit_id"] == visit
            reward["state"] = "consumed"
            state["player"].update(reward["approach"])
            item = "(O)382" if reward["kind"] == "coal_bag" else "(O)74"
            if not self.omit_reward_item:
                self.gain(item, 1)
            ticket.update(reason="reward_collected", after={"reward_state": "consumed", "picked_up": [stack(item)]})
        else:
            rows = mine["nodes"] if tool == "mine_node" else state["pickups"]
            source = next(row for row in rows if row["id"] == args["target_id"])
            if self.interrupt_hit and tool == "mine_node":
                status = self.interrupt_hit if isinstance(self.interrupt_hit, str) else "unknown"
                self.interrupt_hit = False
                proof = {**before, "hits": 0, "node_present": True, "picked_up": [], "pickup_batches": [], "inventory_gains": []}
                state["control_epoch"] += 1
                state["mine_survival"].update(state="defending", interrupted_operation_id=args["operation_id"])
                if status == "not_invoked":
                    return {**ticket, "status": "unknown", "reason": "mine_survival_interrupted", "before": proof,
                            "after": {**proof, "node_strike": "not_invoked"}}
                return {**ticket, "status": status, "reason": "mine_survival_interrupted", "before": proof, "after": proof}
            rows.remove(source)
            gains = []
            if tool == "mine_pickup" or source["id"] == "gold":
                item = "(O)384" if tool == "mine_node" else source["item_id"]
                count = source.get("quantity", 1)
                self.gain(item, count)
                gains.append({"item_id": item, "quality": 0, "quantity": count})
            ticket["after"] = {**before, "picked_up": gains, "inventory_gains": gains,
                               "pickup_batches": [{**row, "drop_id": source["id"] if tool == "mine_pickup" else "b" * 32}
                                                  for row in gains]}
            if tool == "mine_node":
                state["player"]["energy"] -= 2 * args["max_hits"]
                ticket["after"].update(hits=args["max_hits"], node_present=False)
                ticket["reason"] = "node_broken"
                if source["id"] == "nearest":
                    self.ladder()
            else:
                ticket["after"]["drop_present"] = False
                ticket["reason"] = "picked_up"
        if self.break_on == (floor, tool):
            self.break_on = None
            self.lose_observation = True
        return ticket


def host(world, journal, limits=LIMITS, tools=TOOLS):
    decide, call = make_mine_descent_policy(world.call, limits, tools=tools)
    return MineDescentLoop(call, journal, run_id="descent", decide=decide, observe_interval=0)


@pytest.mark.anyio
async def test_80_to_85_prioritizes_loot_and_refreshes_after_every_action(tmp_path):
    world = DescentWorld()
    journal = tmp_path / "journal.sqlite"
    world.break_on = (80, "mine_pickup")
    first = await host(world, journal).run(GOALS)
    assert first["reason"] == "disconnected"
    assert (await host(world, journal).run(GOALS))["status"] == "completed"
    assert world.state["mining"]["floor"] == 85
    assert [(floor, tool) for floor, tool, _ in world.writes] == [
        (80, "mine_reward"), (80, "mine_reward"), (80, "mine_pickup"), (80, "mine_node"),
        (80, "mine_transition"), (81, "mine_scythe"), (81, "mine_transition"), (82, "mine_node"),
        (82, "mine_transition"), (83, "mine_transition"), (84, "mine_transition"),
    ]
    assert [args["target_id"] for _, tool, args in world.writes if tool == "mine_node"] == ["gold", "nearest"]
    assert [args["target_id"] for _, tool, args in world.writes if tool == "mine_reward"] == ["chest", "coal_bag"]
    assert sum(args["operation_id"] == first["operation_id"] for _, _, args in world.writes) == 1
    intents = [row for row in host(world, journal).records() if row["status"] == "intent"]
    seqs = [row["evidence"]["before"]["seq"] for row in intents]
    assert all(left < right for left, right in zip(seqs, seqs[1:]))


@pytest.mark.anyio
@pytest.mark.parametrize("missing", ["tool", "scythe", "same_slot", "native_source", "damage"])
async def test_observed_floor_81_never_sends_a_ladder_attempt_without_weed_capability(tmp_path, missing):
    world = replay_floor_81()
    tools = TOOLS
    if missing == "tool":
        tools -= {"mine_scythe"}
    elif missing == "scythe":
        world.state["mining"].pop("scythe")
    elif missing == "same_slot":
        world.state["mining"]["scythe"]["slot"] = 1  # Observed sword is not the scythe.
    elif missing == "native_source":
        world.state["mining"].pop("weeds")
    else:
        for weed in world.state["mining"]["weeds"]:
            weed.pop("remaining_durability")
    journal, limits = tmp_path / "blocked.sqlite", replace(LIMITS, start_floor=81)
    for _ in range(2):
        result = await host(world, journal, limits, tools).run(GOALS)
        assert result["reason"] == "mine_descent_weed_clearance_unavailable"
    assert not world.writes


def replay_floor_81():
    world = DescentWorld()
    world.reenter(81)
    world.state["player"].update(tile(81, 10, 4))
    world.state["tiles"] = [terrain(81, x, y, kind) for y, row in enumerate(FLOOR_81) for x, kind in enumerate(row)]
    world.state["mining"]["weeds"] = []
    for y, row in enumerate(FLOOR_81):
        for x, kind in enumerate(row):
            if kind == "n":
                world.state["mining"]["nodes"].append({"id": f"node-{x}-{y}", "item_id": "(O)760",
                                                          "target": tile(81, x, y), "remaining_durability": 4})
            if kind == "w":
                world.weed(x, y, durability=2)
    world.state["mining"]["transitions"][0]["target"] = tile(81, 17, 14)
    return world


@pytest.mark.anyio
async def test_floor_81_rechecks_original_geometry_after_each_native_sweep(tmp_path):
    world = replay_floor_81()
    journal, limits = tmp_path / "clearance.sqlite", replace(LIMITS, start_floor=81, finish_floor=82)
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert world.writes[-1][1] == "mine_transition"
    assert {tool for _, tool, _ in world.writes[:-1]} == {"mine_scythe"}
    assert len({args["operation_id"] for _, _, args in world.writes}) == len(world.writes)
    rows = host(world, journal, limits).records()
    assert any(row["status"] == "receipt" and row["evidence"]["receipt"]["reason"] == "weed_damaged" for row in rows)
    intents = [row for row in rows if row["status"] == "intent"]
    for prior, later in zip(intents, intents[1:]):
        proof = next(row for row in rows if row["status"] == "observed" and row["operation_id"] == prior["operation_id"])
        assert proof["evidence"]["after"]["seq"] <= later["evidence"]["before"]["seq"]


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [None, "legacy", "swing_started", "wrong_receipt_target", "wrong_visit",
                                  "weed_changed", "tool_changed", "bag_changed", "takeover", "budget", "walk_pickup"])
async def test_floor_81_scythe_interruption_resumes_only_with_native_no_swing_proof(tmp_path, fault):
    world = DescentWorld()
    world.reenter(81)
    state = world.state
    mine = state["mining"]
    state["player"].update(tile(81, 4, 0))
    state["tiles"] = [terrain(81, x, 0, "w" if x == 7 else ".") for x in range(12)]
    mine["weeds"].clear()
    world.weed(7, 0, durability=0)
    mine["transitions"][0]["target"] = tile(81, 10, 1)
    mine["monsters"] = [{"id": "same-sludge", "health": 205, "target": tile(81, 9, 5)}]
    watch = state["mine_survival"]
    watch.update(min_health=55, interrupted_operation_id=None, recovered_epoch=None, reason=None)
    native_call = world.call
    calls = []

    async def call(tool, args):
        calls.append(tool)
        if tool != "mine_scythe" or world.writes:
            return await native_call(tool, args)
        world.writes.append((81, tool, deepcopy(args)))
        state["control_epoch"] = 1
        watch.update(state="defending", interrupted_operation_id=args["operation_id"], remaining_ms=59_500)
        state["player"].update(tile(81, 6, 0))
        shared = {"floor": 81, "visit_id": args["visit_id"], "target_id": args["target_id"],
                  "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        after = {**shared, "position": tile(81, 6, 0)}
        if fault != "legacy":
            after["scythe_swing"] = "invoked" if fault == "swing_started" else "not_invoked"
        if fault == "wrong_receipt_target":
            after["target_id"] = "another-weed"
        if fault == "walk_pickup":
            world.gain("(O)771", 1)
            after["inventory_gains"] = [stack("(O)771")]
        return {"operation_id": args["operation_id"], "session_id": args["session_id"], "control_epoch": 0,
                "target": args["target"], "status": "unknown", "reason": "mine_survival_interrupted",
                "before": {**shared, "position": tile(81, 4, 0)}, "after": after}

    world.call = call
    journal = tmp_path / "scythe-interrupted.sqlite"
    limits = replace(LIMITS, start_floor=81, finish_floor=82, max_actions=2 if fault == "budget" else 4, max_hits=1)
    loop = host(world, journal, limits)
    first = await loop.run(GOALS)
    operation = first["operation_id"]
    assert world.writes[0][1] == "mine_scythe" and operation == world.writes[0][2]["operation_id"]
    reason = "mine_descent_scythe_unverified"
    assert first["reason"] == (reason if fault in {"legacy", "swing_started"} else "mine_survival_interrupted")
    if fault in {None, "walk_pickup"}:
        active = await host(world, journal, limits).run(GOALS, resume_control=True)
        assert active["reason"] == "mine_survival_interrupted" and active["operation_id"] == operation

    state["control_epoch"] = 2
    state["player"].update(tile(81, 4, 0))
    watch.update(state="watching", recovered_epoch=None if fault == "takeover" else 2, remaining_ms=58_000)
    mine["monsters"][0]["target"] = tile(81, 10, 5)
    world.node("safe-ore", "(O)764", 4, 1)
    if fault == "wrong_visit":
        mine["visit_id"] = "revisited-81"
    if fault == "weed_changed":
        mine["weeds"][0]["remaining_durability"] = 1
    if fault == "tool_changed":
        mine["scythe"]["slot"] = 1
    if fault == "bag_changed":
        world.gain("(O)771", 1)
    count = len(calls)
    resumed = await host(world, journal, limits).run(GOALS, resume_control=True)
    original = [row for row in loop.records() if row["operation_id"] == operation]
    if fault not in {None, "budget", "walk_pickup"}:
        assert resumed["reason"] == reason and resumed["operation_id"] == operation
        assert calls[count:] == ["observe"] and len(world.writes) == 1
        assert not any(row["status"] == "deferred" for row in original)
        return

    assert resumed["reason"] == "mine_descent_threat_route_unverified"
    assert [tool for _, tool, _ in world.writes] == ["mine_scythe", "mine_node"]
    assert world.writes[-1][2]["target_id"] == "safe-ore"
    assert mine["weeds"][0]["id"] == "weed-7-0" and mine["weeds"][0]["remaining_durability"] == 0
    assert [row["evidence"]["reason"] for row in original if row["status"] == "deferred"] == ["mine_descent_cancelled_no_swing"]
    assert not any(row["status"] in {"observed", "verified"} for row in original)
    mine["monsters"][0]["target"] = tile(81, 18, 9)
    final = await host(world, journal, limits).run(GOALS)
    if fault == "budget":
        assert final["status"] == "paused" and len(world.writes) == 2
    else:
        assert final["status"] == "completed"
        assert [tool for _, tool, _ in world.writes] == ["mine_scythe", "mine_node", "mine_scythe", "mine_transition"]
        assert all(args["operation_id"] != operation and args["control_epoch"] == 2 for _, _, args in world.writes[1:])


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [None, "budget", "ready", "walk_pickup", "independent_pickup", "legacy", "invoked",
                                  "cancelled", "wrong_destination", "changed_ladder", "wrong_visit", "takeover",
                                  "unknown_pickup", "bad_active_lease"])
async def test_lower_ladder_can_settle_without_repeating_the_unsafe_approach(tmp_path, fault):
    world = DescentWorld()
    world.reenter(83)
    state = world.state
    mine = state["mining"]
    state["player"].update(tile(83, 1, 0))
    state["tiles"] = [terrain(83, x, 0, ".") for x in range(13)]
    ladder = mine["transitions"][0]
    ladder["target"] = tile(83, 9, 1)
    mine["monsters"] = [{"id": "shaman", "health": 80, "target": tile(83, 7, 5)}]
    watch = state["mine_survival"]
    watch.update(min_health=55, interrupted_operation_id=None, recovered_epoch=None, reason=None)
    native_call = world.call
    calls = []

    async def call(tool, args):
        calls.append(tool)
        if tool == "observe" or world.writes:
            return await native_call(tool, args)
        assert tool == "mine_transition" and args["destination_level"] == 84
        world.writes.append((83, tool, deepcopy(args)))
        state["control_epoch"] = 2 if fault == "ready" else 1
        watch.update(state="watching" if fault == "ready" else "evading", interrupted_operation_id=args["operation_id"],
                     recovered_epoch=2 if fault == "ready" else None, remaining_ms=61_000 if fault == "bad_active_lease" else 59_000)
        state["player"].update(tile(83, 4, 0))
        base = {"floor": 83, "visit_id": args["visit_id"], "target_id": args["target_id"], "hits": 0,
                "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        after = {**base, "position": tile(83, 4, 0), "destination_level": 85 if fault == "wrong_destination" else 84}
        if fault != "legacy":
            after["ladder_transition"] = "invoked" if fault == "invoked" else "not_invoked"
        if fault == "walk_pickup":
            world.gain("(O)771", 1)
            after["inventory_gains"] = [stack("(O)771")]
        if fault == "independent_pickup":
            state["pickups"] = [stack("(O)767", id="c" * 32, target=tile(83, 2, 0), mine_level=83, chunk_count=1)]
        return {"operation_id": args["operation_id"], "session_id": args["session_id"], "control_epoch": 0,
                "target": args["target"], "status": "cancelled" if fault == "cancelled" else "unknown",
                "reason": "mine_survival_interrupted", "before": {**base, "position": tile(83, 1, 0)}, "after": after}

    world.call = call
    journal = tmp_path / "ladder-interruption.sqlite"
    limits = replace(LIMITS, start_floor=83, finish_floor=84, max_actions=2 if fault == "budget" else 3, max_hits=1)
    loop = host(world, journal, limits)
    original = await loop.run(GOALS)
    operation = original["operation_id"]
    unverified = "mine_descent_transition_unverified"
    immediate = {"legacy", "invoked", "cancelled", "wrong_destination", "bad_active_lease"}
    assert original["reason"] == ("mine_descent_transition_resume_ready" if fault == "ready" else
                                  unverified if fault in immediate else "mine_survival_interrupted")
    if fault in {None, "walk_pickup", "independent_pickup"}:
        assert (await loop.run(GOALS, resume_control=True))["reason"] == "mine_survival_interrupted"
    if fault == "bad_active_lease":
        watch["remaining_ms"] = 59_000
        assert (await loop.run(GOALS, resume_control=True))["reason"] == unverified
    state["control_epoch"] = 2
    watch.update(state="watching", recovered_epoch=None if fault == "takeover" else 2, remaining_ms=58_000)
    state["player"].update(tile(83, 1, 0))
    mine["monsters"][0]["target"] = tile(83, 8, 5)
    # Even a calm watcher faces the same shaman near the old ladder approach.
    world.node("safe-ore", "(O)764", 1, 1)
    if fault == "changed_ladder":
        ladder["id"] = "replacement-ladder"
    if fault == "wrong_visit":
        mine["visit_id"] = "revisited-83"
    if fault in {"independent_pickup", "unknown_pickup"}:
        state["pickups"] = []
        world.gain("(O)767", 1)
    count = len(calls)
    result = await host(world, journal, limits).run(GOALS, resume_control=True)
    records = [row for row in loop.records() if row["operation_id"] == operation]
    settled = [row["evidence"]["reason"] for row in records if row["status"] == "deferred"]
    if fault in immediate | {"changed_ladder", "wrong_visit", "takeover", "unknown_pickup"}:
        assert result["reason"] == unverified and result["operation_id"] == operation
        assert calls[count:] == ["observe"] and len(world.writes) == 1 and not settled
        return

    assert result["reason"] == "mine_descent_threat_route_unverified" and result["operation_id"] is None
    assert settled == ["mine_descent_cancelled_no_transition"]
    assert not any(row["status"] in {"observed", "verified"} for row in records)
    assert [tool for _, tool, _ in world.writes] == ["mine_transition", "mine_node"]
    assert world.writes[1][2]["target_id"] == "safe-ore" and state["mining"]["floor"] == 83
    mine["monsters"][0]["target"] = tile(83, 19, 9)
    result = await host(world, journal, limits).run(GOALS)
    if fault == "budget":
        assert result["reason"] == "mine_descent_action_budget" and len(world.writes) == 2
    else:
        assert result["status"] == "completed" and state["mining"]["floor"] == 84
        _, tool, args = world.writes[-1]
        assert tool == "mine_transition" and args["control_epoch"] == 2 and args["operation_id"] != operation


@pytest.mark.anyio
async def test_sweep_can_clear_the_source_without_proving_the_ladder_route(tmp_path):
    world = DescentWorld()
    world.reenter(81)
    world.blocked_after_sweep = True
    world.state["tiles"][4] = terrain(81, 4, 0, "w")
    world.weed(4, 0)
    journal, limits = tmp_path / "blocked-after.sqlite", replace(LIMITS, start_floor=81, finish_floor=82)
    for _ in range(2):
        result = await host(world, journal, limits).run(GOALS)
        assert result["reason"] == "mine_descent_ladder_route_unverified"
    assert [tool for _, tool, _ in world.writes] == ["mine_scythe"]
    rows = host(world, journal, limits).records()
    sweep = next(row["evidence"]["receipt"]["after"] for row in rows if row["status"] == "receipt")
    assert sweep["outside_target"] == [tile(81, 4, 0)]


@pytest.mark.anyio
@pytest.mark.parametrize(("limits", "reason", "action_count"), [
    (replace(LIMITS, max_actions=2), "mine_descent_action_budget", 2),
    (replace(LIMITS, max_hits=0), "mine_descent_hit_budget", 3),
    (replace(LIMITS, stamina_reserve=270), "mine_descent_stamina_limit", 3),
    (replace(LIMITS, finish_by=630), "mine_descent_time_limit", 0),
])
async def test_budgets_are_checked_before_another_native_action(tmp_path, limits, reason, action_count):
    world = DescentWorld()
    assert (await host(world, tmp_path / "budget.sqlite", limits).run(GOALS))["reason"] == reason
    assert len(world.writes) == action_count


@pytest.mark.anyio
async def test_risk_between_operations_resumes_across_new_control_epoch(tmp_path):
    world = DescentWorld()
    world.respond_on_83 = True
    journal = tmp_path / "risk.sqlite"
    assert (await host(world, journal).run(GOALS))["reason"] == "mine_survival_interrupted"
    assert world.state["mining"]["floor"] == 83
    n = len(world.writes)
    assert (await host(world, journal).run(GOALS))["reason"] == "mine_survival_interrupted" and len(world.writes) == n
    world.state["control_epoch"] += 1
    world.state["mine_survival"]["state"] = "watching"
    assert (await host(world, journal).run(GOALS, resume_control=True))["status"] == "completed"
    assert [(floor, tool) for floor, tool, _ in world.writes[n:]] == [(83, "mine_transition"), (84, "mine_transition")]


@pytest.mark.anyio
@pytest.mark.parametrize("change", [None, "disconnect", "still_defending", "takeover", "skipped_epoch", "no_defense",
                                    "fresh_lease", "wrong_operation", "wrong_visit", "lobby", "unknown",
                                    "wrong_stone_batch", "extra_stone", "late_unrelated_gain", "node_reappeared"])
async def test_finished_floor_82_node_waits_for_defense_and_never_replays(tmp_path, change):
    world = DescentWorld()
    world.reenter(82)
    world.state["mining"]["nodes"][0]["remaining_durability"] = 4
    world.state["mine_survival"].update(min_health=40, reason=None)
    journal = tmp_path / "defense.sqlite"
    limits = replace(LIMITS, start_floor=82)
    native_call = world.call
    samples = []

    async def call(tool, args):
        state = world.state
        if tool == "observe" and state["control_epoch"] == 1:
            index = len(samples)
            if change == "disconnect" and index == 1:
                samples.append(("disconnected", len(world.writes)))
                raise ConnectionError("observation disconnected during protection")
            phase = "defending" if change == "still_defending" else (
                "watching" if change == "no_defense" else ("defending", "rechecking", "watching")[index])
            samples.append((phase, len(world.writes)))
            state["mine_survival"].update(state=phase, reason="combat_timeout" if phase == "rechecking" else None,
                                          remaining_ms=59000 - len(samples))
            if phase == "watching":
                state["control_epoch"] += 2 if change == "skipped_epoch" else 1
                if change != "takeover":
                    state["mine_survival"]["recovered_epoch"] = state["control_epoch"]
                if change == "fresh_lease":
                    state["mine_survival"]["remaining_ms"] = 60001
                if change == "wrong_visit":
                    state["mining"]["visit_id"] = "a-new-visit"
                if change == "lobby":
                    state.update(map_id="Mine", mining={"floor": 0, "visit_id": "lobby"})
                    state["player"]["map_id"] = "Mine"
                if change == "late_unrelated_gain":
                    world.gain("(O)771", 1)
                if change == "node_reappeared":
                    world.node("replacement", "(O)762", 1, 1)
            if change == "wrong_operation":
                state["mine_survival"]["interrupted_operation_id"] = "some-other-operation"
        result = await native_call(tool, args)
        if tool == "mine_node" and args["target_id"] == "nearest":
            world.gain("(O)390", 2 if change == "extra_stone" else 1)
            stone = {"item_id": "(O)390", "quantity": 1, "quality": 0}
            result["after"].update(picked_up=[stone], inventory_gains=[stone],
                                   pickup_batches=[{**stone, "drop_id": "invalid" if change == "wrong_stone_batch" else "f" * 32}])
            result["before"].update(hits=0, node_present=True)
            if change == "unknown":
                result["status"] = "unknown"
            state["control_epoch"] += 1
            state["mine_survival"].update(state="defending", interrupted_operation_id=None)
        return result

    world.call = call
    loop = host(world, journal, limits)
    outcome = await loop.run(GOALS)
    if change == "disconnect":
        assert outcome["reason"] == "disconnected"
        loop = host(world, journal, limits)
        outcome = await loop.run(GOALS)
    operation = world.writes[0][2]["operation_id"]
    observed = [row for row in loop.records() if row["operation_id"] == operation and row["status"] == "observed"]
    if change in (None, "disconnect", "extra_stone", "late_unrelated_gain"):
        assert outcome["status"] == "completed"
        assert samples == [("defending", 1), ("disconnected" if change == "disconnect" else "rechecking", 1), ("watching", 1)]
        assert world.state["mining"]["floor"] == 85
        assert sum(args["operation_id"] == operation for _, _, args in world.writes) == 1
        assert len(observed) == 1 and observed[0]["evidence"]["after"]["control_epoch"] == 2
        receipt = next(row["evidence"]["receipt"] for row in loop.records()
                       if row["operation_id"] == operation and row["status"] == "receipt")
        assert receipt["after"]["hits"] == 2
        if change in {"extra_stone", "late_unrelated_gain"}:
            assert receipt["after"]["picked_up"] == [{"item_id": "(O)390", "quantity": 1, "quality": 0}]
            extra = "(O)390" if change == "extra_stone" else "(O)771"
            assert observed[0]["evidence"]["non_action_inventory_gains"] == [
                {"item_id": extra, "quality": 0, "quantity": 1}
            ]
    else:
        assert outcome["status"] == "paused" and outcome["operation_id"] == operation
        assert len(world.writes) == 1 and not observed
        if change == "still_defending":
            assert outcome["reason"] == "mine_descent_defense_pending" and len(samples) == 25


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [None, "unknown", "missing_receipt", "simulated_receipt", "native_outcome",
                                   "wrong_epoch", "wrong_target", "wrong_receipt_map", "wrong_session_receipt", "takeover",
                                   "later_recovery", "wrong_visit", "wrong_save", "wrong_farmer", "wrong_date",
                                   "wrong_session", "fresh_lease", "interrupted_operation"])
async def test_floor_82_stale_control_replans_only_after_matching_natural_recovery(tmp_path, fault):
    world = DescentWorld()
    world.reenter(82)
    watch = world.state["mine_survival"]
    watch.update(min_health=55, reason=None, interrupted_operation_id=None, recovered_epoch=None)
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_actions=4, max_hits=1)
    journal = tmp_path / "stale.sqlite"
    native_call = world.call
    rejected = {}

    async def call(tool, args):
        if tool == "observe" or world.writes:
            return await native_call(tool, args)
        assert tool == "mine_node" and args["target_id"] == "nearest" and args["control_epoch"] == 0
        world.writes.append((82, tool, deepcopy(args)))
        world.state["control_epoch"] = 1
        watch.update(state="defending", remaining_ms=59_000)
        if fault == "missing_receipt":
            raise ConnectionError("receipt lost")
        rejected.update(backend="live", schema=1, operation_id=args["operation_id"], session_id=args["session_id"],
                        target=args["target"], status="failed", reason="stale_control", control_epoch=1,
                        position=tile(82, 0, 0), before=None, after=None, route=None)
        rejected.update({"unknown": {"status": "unknown"}, "native_outcome": {"after": {"hits": 0}},
                         "simulated_receipt": {"backend": "fake"}, "wrong_epoch": {"control_epoch": 0},
                         "wrong_target": {"target": tile(82, 2, 1)},
                         "wrong_receipt_map": {"position": tile(81, 0, 0)},
                         "wrong_session_receipt": {"session_id": "other"}}.get(fault, {}))
        return rejected

    world.call = call
    first = await host(world, journal, limits).run(GOALS)
    operation = world.writes[0][2]["operation_id"]
    assert first["operation_id"] == operation
    assert first["reason"] == ("disconnected" if fault == "missing_receipt" else "control_changed")
    active = await host(world, journal, limits).run(GOALS, resume_control=True)
    assert active["reason"] == "effect_unverified" and active["operation_id"] == operation
    assert len(world.writes) == 1

    world.state["control_epoch"] = 3 if fault == "later_recovery" else 2
    watch.update(state="watching", recovered_epoch=None if fault == "takeover" else world.state["control_epoch"],
                 remaining_ms=61_000 if fault == "fresh_lease" else 55_000,
                 interrupted_operation_id="another-operation" if fault == "interrupted_operation" else None)
    world.state.update({"wrong_save": {"save_key": "other"}, "wrong_session": {"session_id": "other"},
                        "wrong_date": {"game_date": "Spring 2, Year 1"}}.get(fault, {}))
    if fault == "wrong_farmer":
        world.state["player"]["farmer_id"] = "other"
    if fault == "wrong_visit":
        world.state["mining"]["visit_id"] = "different-82"
    # A newly visible valuable drop changes the next decision after recovery.
    world.state["pickups"].append(stack("(O)384", id="a" * 32, target=tile(82, 2, 1), mine_level=82, chunk_count=1))
    loop = host(world, journal, limits)
    if fault is None:
        assert (await loop.run(GOALS))["reason"] == "control_changed" and len(world.writes) == 1
    outcome = await loop.run(GOALS, resume_control=True)
    records = [row for row in loop.records() if row["operation_id"] == operation]
    deferred = [row for row in records if row["status"] == "deferred"]
    if fault is None:
        assert outcome["status"] == "completed"
        assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_pickup", "mine_node", "mine_transition"]
        assert all(args["operation_id"] != operation and args["control_epoch"] == 2 for _, _, args in world.writes[1:])
        settlement, = deferred
        assert settlement["evidence"]["reason"] == "mine_descent_stale_control_rejected"
        assert not any(row["status"] in {"observed", "verified"} for row in records)
        assert [row["evidence"]["receipt"] for row in records if row["status"] == "receipt"] == [rejected]
    else:
        reason = {"wrong_save": "save_mismatch", "wrong_farmer": "save_mismatch", "wrong_date": "date_mismatch"}
        assert outcome["reason"] == reason.get(fault, "effect_unverified") and outcome["operation_id"] == operation
        assert len(world.writes) == 1 and not deferred


@pytest.mark.anyio
async def test_unknown_effect_after_risk_interruption_is_never_replayed(tmp_path):
    world = DescentWorld()
    world.interrupt_hit = True
    journal = tmp_path / "interrupted.sqlite"
    loop = host(world, journal)
    first = await loop.run(GOALS)
    assert first["status"] == "paused" and first["operation_id"]
    receipt = next(row["evidence"]["receipt"] for row in loop.records()
                   if row["operation_id"] == first["operation_id"] and row["status"] == "receipt")
    assert receipt["reason"] == "mine_survival_interrupted" and receipt["status"] == "unknown"
    count = len(world.writes)
    world.state["mine_survival"]["state"] = "watching"
    result = await host(world, journal).run(GOALS, resume_control=True)
    assert result["status"] == "paused" and result["operation_id"] == first["operation_id"] and len(world.writes) == count


@pytest.mark.anyio
@pytest.mark.parametrize("change", [None, "one_recovery", "hit_budget", "missing_marker", "takeover",
                                    "later_lease_after_takeover", "wrong_visit", "different_session",
                                    "reappeared_node", "bad_batch", "unverified_gain", "excess_hits",
                                    "picked_only", "picked_and_ground"])
async def test_floor_83_interrupted_broken_node_credits_only_verified_batches(tmp_path, change):
    world = DescentWorld()
    world.reenter(83)
    world.ladder()
    world.node("route-stone", "(O)38", 4, 4)
    world.state["mining"]["transitions"].clear()
    watch = world.state["mine_survival"]
    watch.update(min_health=40, interrupted_operation_id=None, recovered_epoch=8)
    world.state["control_epoch"] = 8
    limits = replace(LIMITS, start_floor=83, max_hits=2)
    journal = tmp_path / "broken.sqlite"
    native = world.call
    reads = 0
    stone = stack("(O)390", id="f" * 32, mine_level=83, target=tile(83, 4, 0))
    diamond = {"item_id": "(O)72", "quality": 0, "quantity": 1}
    batch = {**diamond, "drop_id": "e" * 32}
    picked = change in {"picked_only", "picked_and_ground"}

    async def call(tool, args):
        nonlocal reads
        reads += tool == "observe"
        result = await native(tool, args)
        if tool == "mine_node":
            world.ladder()
            world.state["control_epoch"] = 9
            watch.update(state="defending", interrupted_operation_id=args["operation_id"], remaining_ms=59000)
            result.update(status="unknown", reason="mine_survival_interrupted")
            result["before"].update(hits=0, node_present=True, ground=[], picked_up=[], pickup_batches=[],
                                    inventory_gains=[])
            result["after"].update(ground=[stone])
            if picked:
                world.gain("(O)72", 1)
                result["after"].update(picked_up=[diamond], pickup_batches=[batch], inventory_gains=[diamond])
                if change == "picked_only":
                    result["after"]["ground"] = []
            if change == "bad_batch":
                result["after"]["ground"] = [{**stone, "id": "invalid"}]
            if change == "unverified_gain":
                result["after"]["inventory_gains"] = [stone]
            if change == "excess_hits":
                result["after"]["hits"] = 3
        return result

    world.call = call
    loop = host(world, journal, limits)
    first = await loop.run(GOALS)
    operation = first["operation_id"]
    if change == "hit_budget":
        world.node("second-ore", "(O)764", 5, 2)
    world.gain("(O)767" if picked else "(O)390", 2 if picked else 1)
    if change == "one_recovery" or picked:
        world.state["control_epoch"] = 10
        watch.update(state="watching", recovered_epoch=10, remaining_ms=57000)
    else:
        world.state["control_epoch"] = 11
        watch.update(state="defending", interrupted_operation_id=None,
                     recovered_epoch=None if change == "missing_marker" else 10, remaining_ms=58000)
        assert (await loop.run(GOALS, resume_control=True))["status"] == "paused"
        world.state["control_epoch"] = 14 if change == "later_lease_after_takeover" else 12
        watch.update(state="watching", recovered_epoch=None if change == "takeover" else world.state["control_epoch"],
                     remaining_ms=57000)
    if change == "wrong_visit":
        world.state["mining"]["visit_id"] = "new-visit"
    if change == "different_session":
        world.state["session_id"] = "new-session"
    if change == "reappeared_node":
        world.node("replacement", "(O)38", 4, 4)
    before_reads = reads
    result = await host(world, journal, limits).run(GOALS, resume_control=True)
    rows = [row for row in loop.records() if row["operation_id"] == operation]
    assert [row["evidence"]["receipt"]["status"] for row in rows if row["status"] == "receipt"] == ["unknown"]
    resolved = [row["evidence"] for row in rows if row["status"] == "deferred"]
    if change in (None, "one_recovery", "hit_budget") or picked:
        outcome, = resolved
        assert outcome["hits"] == 2 and outcome["pickup_status"] == ("verified" if picked else "unknown")
        assert outcome["pickup_batches"] == ([batch] if picked else [])
        if change == "hit_budget":
            assert result["reason"] == "mine_descent_hit_budget" and len(world.writes) == 1
        else:
            assert result["status"] == "completed", result
            assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition", "mine_transition"]
    else:
        assert not resolved and result["reason"] == "mine_descent_interrupted_node_unverified"
        assert result["operation_id"] == operation and len(world.writes) == 1 and reads == before_reads + 1
        assert (await host(world, journal, limits).run(GOALS, resume_control=True))["reason"] == result["reason"]
        assert len(world.writes) == 1 and reads == before_reads + 2


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [None, "hit_budget", "durability", "changed_midway", "wrong_node", "tool", "tool_slot",
                                  "receipt", "missing_position", "pickup", "takeover", "epoch_jump", "renewed_lease",
                                  "wrong_visit", "wrong_save"])
async def test_interrupted_partial_hit_replans_from_exact_remaining_durability(tmp_path, fault):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    mine = state["mining"]
    source = mine["nodes"][0]
    source.update(remaining_durability=4, item_id="(O)764")
    watch = state["mine_survival"]
    watch.update(min_health=55, reason=None, interrupted_operation_id=None, recovered_epoch=None)
    native_call = world.call
    calls = []

    async def call(tool, args):
        calls.append(tool)
        if tool == "observe" or world.writes:
            return await native_call(tool, args)
        assert tool == "mine_node" and args["target_id"] == "nearest" and args["max_hits"] == 2
        world.writes.append((82, tool, deepcopy(args)))
        source["remaining_durability"] = 2 if fault in {"durability", "changed_midway"} else 1
        state["player"]["energy"] -= 2
        state["control_epoch"] = 1
        watch.update(state="defending", interrupted_operation_id=args["operation_id"], remaining_ms=59_500)
        frame = {"floor": 82, "visit_id": args["visit_id"], "target_id": args["target_id"], "node_present": True,
                 "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        after = {**frame, "hits": 1, "position": tile(82, 0, 0)}
        if fault == "receipt":
            after["node_strike"] = "not_invoked"
        if fault == "missing_position":
            after.pop("position")
        if fault == "pickup":
            after["picked_up"] = [stack("(O)767", 2)]
        return {"operation_id": args["operation_id"], "session_id": args["session_id"], "control_epoch": 0,
                "target": args["target"], "status": "unknown", "reason": "mine_survival_interrupted",
                "before": {**frame, "hits": 0}, "after": after}

    world.call = call
    journal = tmp_path / "partial-node.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_hits=2)
    loop = host(world, journal, limits)
    first = await loop.run(GOALS)
    operation = first["operation_id"]
    assert first["reason"] == "mine_survival_interrupted"
    assert (await loop.run(GOALS, resume_control=True))["reason"] == "mine_survival_interrupted"

    state["control_epoch"] = 4 if fault == "epoch_jump" else 2
    watch.update(state="watching", recovered_epoch=None if fault == "takeover" else state["control_epoch"],
                 remaining_ms=61_000 if fault == "renewed_lease" else 58_000)
    world.gain("(O)767", 2)
    if fault == "changed_midway":
        source["remaining_durability"] = 1
    if fault == "wrong_node":
        source["id"] = "replacement"
    if fault == "tool":
        mine["pickaxe"]["hit_damage"] = 2
    if fault == "tool_slot":
        mine["pickaxe"]["slot"] = 1
    if fault == "wrong_visit":
        mine["visit_id"] = "different-visit"
    if fault == "wrong_save":
        state["save_key"] = "another-save"
    if fault == "hit_budget":
        world.node("extra-ore", "(O)764", 4, 1)
    n = len(calls)
    result = await host(world, journal, limits).run(GOALS, resume_control=True)
    original = [row for row in loop.records() if row["operation_id"] == operation]
    settled = [row["evidence"] for row in original if row["status"] == "deferred"]
    if fault not in {None, "hit_budget"}:
        assert result["reason"] == ("save_mismatch" if fault == "wrong_save" else "mine_descent_interrupted_node_unverified")
        assert result["operation_id"] == operation and calls[n:] == ["observe"] and not settled
        return

    evidence, = settled
    assert evidence["reason"] == "mine_descent_interrupted_node_damaged"
    assert evidence["hits"] == evidence["remaining_durability"] == 1 and evidence["pickup_batches"] == []
    assert [row["evidence"]["receipt"]["status"] for row in original if row["status"] == "receipt"] == ["unknown"]
    _, tool, args = world.writes[1]
    assert tool == "mine_node" and args["target_id"] == "nearest" and args["max_hits"] == 1
    assert args["operation_id"] != operation and args["control_epoch"] == 2
    if fault == "hit_budget":
        assert result["reason"] == "mine_descent_hit_budget" and len(world.writes) == 2
    else:
        assert result["status"] == "completed" and world.writes[-1][1] == "mine_transition"


@pytest.mark.parametrize("change", [None, "pre_tick", "node_not_bound", "unknown", "inventory", "hit",
                                    "durability", "epoch", "visit", "session", "target", "takeover", "tool"])
def test_floor_82_native_snapshots_distinguish_unknown_from_proven_cancellation(change):
    # Anonymized line 109 and surrounding observations. Only the asserted fields are retained.
    world = DescentWorld()
    world.reenter(82)
    world.state["mining"]["nodes"] = []
    world.node("gold", "(O)764", 25, 8)
    before = deepcopy(world.state)
    target = tile(82, 25, 21)
    before["mining"]["nodes"][0]["target"] = target
    before["player"].update(tile(82, 12, 19), energy=246)
    before.update(seq=98, control_epoch=3)
    before["mine_survival"].update(min_health=55, interrupted_operation_id=None, recovered_epoch=3, reason=None)
    current = deepcopy(before)
    current.update(seq=99, control_epoch=5)
    current["player"].update(tile(82, 24, 23))
    current["mine_survival"].update(interrupted_operation_id="original", recovered_epoch=5, remaining_ms=58_000)
    args = {"operation_id": "original", "session_id": before["session_id"], "control_epoch": 3, "visit_id": "visit-82",
            "target_id": "gold", "target": target, "max_hits": 6}
    native = {"floor": 82, "visit_id": "visit-82", "target_id": "gold", "node_present": True,
              "hits": 0, "picked_up": [], "pickup_batches": [], "inventory_gains": []}
    receipt = {**args, "status": "cancelled", "reason": "mine_survival_interrupted", "before": native, "after": dict(native)}
    if change == "pre_tick":
        receipt.update(before=None, after=None)
    if change == "node_not_bound":
        receipt["before"]["node_present"] = None
    if change in {"unknown", "inventory"}:
        current["inventory"]["items"].append(stack("(O)766", slot=8))
    if change == "unknown":
        receipt["status"] = "unknown"
    if change == "hit":
        receipt["after"]["hits"] = 1
    if change == "durability":
        current["mining"]["nodes"][0]["remaining_durability"] = 7
    if change == "epoch":
        current["control_epoch"] = 3
    if change == "visit":
        current["mining"]["visit_id"] = "later-visit"
    if change == "session":
        current["session_id"] = "later-session"
    if change == "target":
        receipt["after"]["target_id"] = "other-node"
    if change == "takeover":
        current["mine_survival"].update(recovered_epoch=None, interrupted_operation_id=None)
    if change == "tool":
        current["mining"]["pickaxe"]["slot"] = 1
    assert mine_hit_cancelled(before, current, args, receipt) is (change in {None, "pre_tick", "node_not_bound"})


def floor_82_interruption():
    world = DescentWorld()
    world.reenter(82)
    world.state["mining"]["nodes"] = []
    world.node("gold", "(O)44", 4, 4)
    before = deepcopy(world.state)
    target = tile(82, 4, 10)
    before["mining"]["nodes"][0]["target"] = target
    before.update(seq=22, control_epoch=0, game_time=620)
    before["mine_survival"].update(min_health=55, interrupted_operation_id=None, recovered_epoch=None, reason=None)
    current = deepcopy(before)
    current.update(seq=27, control_epoch=2)
    current["mine_survival"].update(interrupted_operation_id="interrupted", recovered_epoch=2, remaining_ms=58_000)
    args = {"operation_id": "interrupted", "session_id": before["session_id"], "control_epoch": 0,
            "visit_id": "visit-82", "target_id": "gold", "target": target, "max_hits": 2}
    native = {"floor": 82, "visit_id": "visit-82", "target_id": "gold", "node_present": True, "hits": 0,
              "ground": [], "picked_up": [], "pickup_batches": [], "inventory_gains": []}
    receipt = {**args, "status": "unknown", "reason": "mine_survival_interrupted", "before": native, "after": dict(native)}
    return before, current, args, receipt


def test_floor_82_bridge_attestation_is_distinct_from_zero_hits():
    before, current, args, receipt = floor_82_interruption()
    assert not mine_hit_cancelled(before, current, args, receipt)
    receipt["after"]["node_strike"] = "not_invoked"
    assert mine_hit_cancelled(before, current, args, receipt)


@pytest.mark.parametrize("fault", [None, "observed_drop", "mixed", "no_attestation", "no_native_frames", "monster_alive",
                                  "wrong_kill_visit", "wrong_target", "wrong_visit", "takeover", "attributed_drop",
                                  "different_durability", "ground_claim", "duplicate_food_debit"])
def test_no_strike_keeps_unwitnessed_combat_inventory_out_of_mining_credit(fault):
    before, current, args, receipt = floor_82_interruption()
    intent = {"operation_id": args["operation_id"], "evidence": {"tool": "mine_node", "before": before, "arguments": args}}
    if fault != "no_attestation":
        receipt["after"]["node_strike"] = "not_invoked"
    monster = {"id": "sludge", "health": 256, "target": tile(82, 8, 10)}
    before["mining"]["monsters"] = [monster]
    combat = {"confirmed_hits": 4, "native_damage_frames": 0 if fault == "no_native_frames" else 28,
              "last_swing": {"floor": 82, "visit_id": "wrong-visit" if fault == "wrong_kill_visit" else "visit-82",
                             "state": "finished", "native_damage_frames": 7, "target_id": "sludge",
                             "hits": [{"target_id": "sludge", "health_before": 44, "health_after": 0}]}}
    before["mine_survival"]["combat"] = {"confirmed_hits": 0, "native_damage_frames": 0}
    current["mine_survival"]["combat"] = combat
    sap, slime = stack("(O)92", slot=3), stack("(O)766", slot=4)
    current["inventory"]["items"].extend((sap, slime))
    drop = {**sap, "id": "e" * 32, "target": tile(82, 8, 10), "mine_level": 82}
    samples = []
    if fault == "observed_drop":
        current["inventory"]["items"].remove(slime)
    if fault in {"observed_drop", "mixed"}:
        seen = deepcopy(before)
        seen.update(seq=current["seq"] - 1, control_epoch=1, pickups=[drop])
        seen["mine_survival"].update(state="rechecking", interrupted_operation_id=args["operation_id"], remaining_ms=59_000)
        samples.append(seen)
    if fault == "monster_alive":
        current["mining"]["monsters"] = [monster]
    if fault == "wrong_target":
        receipt["after"]["target_id"] = "other-node"
    if fault == "wrong_visit":
        current["mining"]["visit_id"] = "other-visit"
    if fault == "takeover":
        current["mine_survival"].update(interrupted_operation_id=None, recovered_epoch=None)
    if fault == "attributed_drop":
        current["pickups"] = [{**drop, "source_operation_id": args["operation_id"]}]
    if fault == "different_durability":
        current["mining"]["nodes"][0]["remaining_durability"] = 3
    if fault == "ground_claim":
        receipt["after"]["ground"] = [drop]
    if fault == "duplicate_food_debit":
        food = {"food_allowlist": [{"item_id": "(O)194", "reserve": 1}], "consumption": []}
        before["mine_survival"]["food"] = dict(food)
        current["mine_survival"]["food"] = {**food, "consumption": [{"id": "same-serving"}] * 2}

    if fault not in {None, "observed_drop", "mixed"}:
        with pytest.raises(SeasonPaused, match="mine_descent_interrupted_node_unverified"):
            mine_interrupted_node(intent, receipt, current, samples)
        return
    result = mine_interrupted_node(intent, receipt, current, samples)
    assert result["reason"] == "mine_descent_cancelled_no_hit"
    assert not ({"hits", "pickup_batches", "metrics"} & result.keys())

    def compact(item):
        return {key: item[key] for key in ("item_id", "quality", "quantity")}

    if fault == "observed_drop":
        assert result == {"reason": "mine_descent_cancelled_no_hit"}
    else:
        assert result["independent_inventory_gains"] == ([compact(sap)] if fault == "mixed" else [])
        assert result["unattributed_inventory_gains"] == ([compact(slime)] if fault == "mixed" else [compact(slime), compact(sap)])


@pytest.mark.parametrize("fault", [None, "missing_batch", "bad_guid", "duplicate_guid", "reported_item", "reported_quality",
                                  "reported_quantity", "native_gain", "missing_backpack_gain", "wrong_backpack_quality",
                                  "excess_backpack_gain", "late_gain", "preexisting_guid", "still_grounded", "takeover"])
def test_interrupted_pickup_rejects_unverified_native_or_backpack_evidence(fault):
    before, current, args, receipt = floor_82_interruption()
    watch = before["mine_survival"]
    watch.update(min_health=55, interrupted_operation_id=None, recovered_epoch=None, reason=None)
    current.update(control_epoch=2)
    current["mine_survival"].update(watch, recovered_epoch=2, interrupted_operation_id=args["operation_id"], remaining_ms=55_000)
    current["mining"]["nodes"] = []
    diamond = {"item_id": "(O)72", "quality": 0, "quantity": 1}
    batch = {**diamond, "drop_id": "e" * 32}
    receipt["after"].update(hits=2, node_present=False, picked_up=[dict(diamond)], pickup_batches=[batch],
                            inventory_gains=[dict(diamond)])
    current["inventory"]["items"].append({**diamond, "slot": 5})
    active = deepcopy(current)
    active.update(seq=current["seq"] - 1, control_epoch=1)
    active["mine_survival"].update(state="defending", recovered_epoch=None, remaining_ms=58_000)
    ground = {**diamond, "id": batch["drop_id"], "mine_level": 82, "target": args["target"]}
    if fault == "missing_batch":
        receipt["after"]["pickup_batches"] = []
    elif fault == "bad_guid":
        batch["drop_id"] = "invalid"
    elif fault == "duplicate_guid":
        receipt["after"]["pickup_batches"].append(dict(batch))
        receipt["after"]["picked_up"][0]["quantity"] = 2
        receipt["after"]["inventory_gains"][0]["quantity"] = 2
        for frame in (active, current):
            frame["inventory"]["items"][-1]["quantity"] = 2
    elif fault == "reported_item":
        receipt["after"]["picked_up"][0]["item_id"] = "(O)767"
    elif fault == "reported_quality":
        receipt["after"]["picked_up"][0]["quality"] = 1
    elif fault == "reported_quantity":
        receipt["after"]["picked_up"][0]["quantity"] = 2
    elif fault == "native_gain":
        receipt["after"]["inventory_gains"] = []
    elif fault == "missing_backpack_gain":
        current["inventory"]["items"].pop()
    elif fault == "wrong_backpack_quality":
        current["inventory"]["items"][-1]["quality"] = 1
    elif fault == "excess_backpack_gain":
        current["inventory"]["items"][-1]["quantity"] = 2
    elif fault == "late_gain":
        active["inventory"]["items"].pop()
    elif fault == "preexisting_guid":
        before["pickups"] = [ground]
    elif fault == "still_grounded":
        current["pickups"] = [ground]
    elif fault == "takeover":
        current["mine_survival"]["recovered_epoch"] = None
    intent = {"operation_id": args["operation_id"], "evidence": {"before": before, "arguments": args}}
    if fault is None:
        assert mine_interrupted_break(intent, receipt, current, [active]) == (2, [batch])
    else:
        with pytest.raises(SeasonPaused, match="mine_descent_interrupted_node_unverified"):
            mine_interrupted_break(intent, receipt, current, [active])


def test_no_strike_receipt_can_explain_exact_incidental_gains_before_the_first_new_epoch():
    before, current, args, receipt = floor_82_interruption()
    receipt["after"].update(node_strike="not_invoked", inventory_gains=[stack("(O)771")])
    current["inventory"]["items"].append(stack("(O)771", slot=8))
    assert mine_hit_cancelled(before, current, args, receipt)
    intermediate = deepcopy(current)
    intermediate.update(seq=current["seq"] - 1, control_epoch=1)
    intermediate["mine_survival"].update(state="defending", recovered_epoch=None)
    intermediate["inventory"]["items"].pop()
    assert not mine_hit_cancelled(before, current, args, receipt, samples=[intermediate])
    current["inventory"]["items"][-1]["quantity"] = 2
    assert not mine_hit_cancelled(before, current, args, receipt)


@pytest.mark.parametrize("change", [None, "missing_sample", "changed_quantity", "moved_slot", "old_source", "wrong_visit",
                                     "old_batch", "unexplained_copper", "strike_invoked"])
def test_attested_no_strike_only_accepts_observed_independent_floor_82_pickups(change):
    before, current, args, receipt = floor_82_interruption()
    receipt["after"]["node_strike"] = "not_invoked"
    # Line 36 observes the first drop, line 38 its gain and the second drop,
    # and line 41 the second gain. The final sample is the resumed watch.
    drop = stack("(O)771", id="a" * 32, target=tile(82, 8, 12), mine_level=82, chunk_count=1)
    first = deepcopy(current)
    first.update(seq=30, control_epoch=1, pickups=[drop])
    first["mine_survival"].update(state="defending", recovered_epoch=None)
    second = deepcopy(first)
    second.update(seq=32,
                  pickups=[stack("(O)92", id="b" * 32, target=tile(82, 5, 13), mine_level=82, chunk_count=1)])
    second["inventory"]["items"].append(stack("(O)771", slot=8))
    current = deepcopy(second)
    current.update(seq=36, control_epoch=2, pickups=[])
    current["mine_survival"].update(state="watching", recovered_epoch=2)
    current["inventory"]["items"].append(stack("(O)92", slot=9))
    samples = [first, second]
    if change == "missing_sample":
        samples = [second]
    elif change == "changed_quantity":
        current["inventory"]["items"][-1]["quantity"] = 2
    elif change == "moved_slot":
        current["inventory"]["items"][0]["slot"] = 11
    elif change == "old_source":
        drop["source_operation_id"] = args["operation_id"]
    elif change == "wrong_visit":
        first["mining"]["visit_id"] = "different-visit"
    elif change == "old_batch":
        receipt["after"]["pickup_batches"] = [stack("(O)771", drop_id=drop["id"])]
    elif change == "unexplained_copper":
        current["inventory"]["items"].append(stack("(O)378", slot=10))
    elif change == "strike_invoked":
        receipt["after"]["node_strike"] = "invoked"
    assert mine_hit_cancelled(before, current, args, receipt, samples=samples) is (change is None)


@pytest.mark.anyio
async def test_proven_no_strike_replans_after_a_separately_observed_pickup(tmp_path):
    world = DescentWorld()
    world.reenter(82)
    world.interrupt_hit = "not_invoked"
    watch = world.state["mine_survival"]
    watch.update(min_health=40, interrupted_operation_id=None, recovered_epoch=None, reason=None)
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_actions=2, max_hits=1)
    journal = tmp_path / "attested-replan.sqlite"
    result = await host(world, journal, limits).run(GOALS)
    operation = result["operation_id"]
    assert result["reason"] == "mine_survival_interrupted"
    world.state["pickups"].append(stack("(O)771", id="a" * 32, target=tile(82, 2, 1), mine_level=82, chunk_count=1))
    assert (await host(world, journal, limits).run(GOALS, resume_control=True))["reason"] == "mine_survival_interrupted"
    world.state["control_epoch"] = 2
    watch.update(state="watching", recovered_epoch=2, remaining_ms=58_000)
    world.state["pickups"].clear()
    world.gain("(O)771", 1)
    world.ladder()
    assert (await host(world, journal, limits).run(GOALS, resume_control=True))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
    assert world.writes[-1][2]["operation_id"] != operation and world.writes[-1][2]["control_epoch"] == 2
    rows = host(world, journal, limits).records()
    deferred, = [row for row in rows if row["status"] == "deferred" and row["operation_id"] == operation]
    assert "metrics" not in deferred["evidence"]


@pytest.mark.anyio
async def test_verified_no_hit_replans_after_resuming_with_new_epoch(tmp_path):
    world = DescentWorld()
    world.reenter(82)
    world.interrupt_hit = "cancelled"
    watch = world.state["mine_survival"]
    watch.update(min_health=40, interrupted_operation_id=None, recovered_epoch=None, reason=None)
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_actions=4, max_hits=1)
    journal = tmp_path / "replan.sqlite"
    first = await host(world, journal, limits).run(GOALS)
    assert first["reason"] == "mine_survival_interrupted"
    assert (await host(world, journal, limits).run(GOALS, resume_control=True))["reason"] == "mine_survival_interrupted"
    world.state["control_epoch"] = 2
    watch.update(state="watching", recovered_epoch=2, remaining_ms=58_000)
    world.state["pickups"].append(stack("(O)384", id="a" * 32, target=tile(82, 2, 1), mine_level=82, chunk_count=1))
    assert (await host(world, journal, limits).run(GOALS, resume_control=True))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_pickup", "mine_node", "mine_transition"]
    assert sum(args["operation_id"] == first["operation_id"] for _, _, args in world.writes) == 1
    assert all(args["control_epoch"] == 2 for _, _, args in world.writes[1:])
    assert [row["status"] for row in host(world, journal, limits).records() if row["operation_id"] == first["operation_id"]] == [
        "intent", "receipt", "paused", "paused", "deferred", "resumed",
    ]


def test_recovery_uses_native_route_instead_of_an_imagined_safe_detour():
    start, target, threat = (4, 4), (14, 4), (9, 8)
    tiles = {(x, y): terrain(82, x, y, ".") for x in range(26) for y in range(26)}
    # A safe northern detour exists, but the bridge would take the shorter route.
    assert not _native_route_avoids_threats(start, target, tiles, {threat})
    for y in range(2, 26):
        tiles[5, y]["route_passable"] = False
    assert _native_route_avoids_threats(start, target, tiles, {threat})
    del tiles[5, 1]
    assert not _native_route_avoids_threats(start, target, tiles, {threat})


def test_same_shaman_one_tile_away_does_not_clear_the_original_gold_approach():
    world = DescentWorld()
    world.reenter(81)
    recovered = world.state
    recovered["mining"]["monsters"] = [{"id": "shaman", "target": tile(81, 10, 9)}]
    current = deepcopy(recovered)
    current["mining"]["monsters"][0]["target"] = tile(81, 11, 9)
    receipt = {"after": {"position": tile(81, 5, 10)}}
    threats = _interruption_threat_positions(current, receipt, recovered, tile(81, 5, 11), approach_from=recovered)
    assert threats == {(10, 9), (11, 9)}
    tiles = {(x, y): terrain(81, x, y, ".") for x in range(3, 8) for y in range(8, 14)}
    assert _native_route_avoids_threats((4, 10), (5, 11), tiles, {(11, 9)})
    assert not _native_route_avoids_threats((4, 10), (5, 11), tiles, threats)
    current["mining"]["monsters"].clear()
    assert not _interruption_threat_positions(current, receipt, recovered, tile(81, 5, 11), approach_from=recovered)


@pytest.mark.anyio
@pytest.mark.parametrize("change", [None, "still_watching", "no_recovery_marker", "takeover", "retreat", "bad_visit",
                                    "heals", "bad_debit", "blocked_retreat"])
async def test_local_clearance_wait_is_bounded_and_uses_only_fresh_natural_recovery(tmp_path, change):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, min_health=55, recovered_epoch=None, interrupted_operation_id=None, reason=None)
    state["mining"]["monsters"] = [{"id": "blocker", "health": 80, "target": tile(82, 5, 0)}]
    if change in {"heals", "bad_debit"}:
        state["player"]["health"] = 60
        world.gain("(O)194", 2)
        watch["food"] = {"food_allowlist": [{"item_id": "(O)194", "reserve": 1}], "consumption": [], "pending": None}
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            if reads == 2 and change != "still_watching":
                state["control_epoch"] = 1
                watch.update(state="recovering" if change in {"heals", "bad_debit"} else "defending", remaining_ms=59_000)
                if change == "retreat":
                    watch.update(state="retreating")
                    state["player"]["health"] = 55
                if change == "blocked_retreat":
                    watch.update(state="blocked", reason="combat_stalled_exit_unreachable")
                if change == "bad_visit":
                    state["mining"]["visit_id"] = "new-visit"
            if reads == 3 and change != "still_watching":
                state["control_epoch"] = 3 if change == "takeover" else 2
                watch.update(state="watching", recovered_epoch=None if change == "no_recovery_marker" else 2,
                             remaining_ms=58_000)
                state["mining"]["monsters"].clear()
                if change in {"heals", "bad_debit"}:
                    state["player"]["health"] = 85
                    state["inventory"]["items"][-1]["quantity"] = 1
                    watch["food"]["consumption"] = [{
                        "id": "food-once", "session_id": state["session_id"], "control_epoch": 1,
                        "farmer_id": state["player"]["farmer_id"], "visit_id": "visit-82", "slot": 3,
                        "item_id": "(O)194", "quality": 0, "quantity": 1, "slot_before": 2, "slot_after": 1,
                        "inventory_before": 2, "inventory_after": 1,
                        "debit_verified": change == "heals", "status": "succeeded", "reason": "food_consumed",
                    }]
            if reads == 3 and change == "still_watching":
                state["mining"]["monsters"][0]["target"] = tile(82, 7, 0)
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "clearance.sqlite", replace(LIMITS, start_floor=82, finish_floor=83))
    result = await loop.run(GOALS)
    if change in {None, "heals"}:
        assert result["status"] == "completed"
        assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
        assert all(args["control_epoch"] == 2 for _, _, args in world.writes)
        assert any(row["evidence"].get("verified_by") == "mine_survival" for row in loop.records())
    else:
        reason = {"still_watching": "mine_descent_local_clearance_timeout", "retreat": "mine_descent_health_limit",
                  "blocked_retreat": "mine_descent_local_clearance_retreat"}
        assert result["reason"] == reason.get(change, "mine_descent_local_clearance_unverified") and not world.writes
        if change == "still_watching":
            assert reads == 17


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["gone", "one_empty_frame", "stationary", "moving", "unknown", "no_marker",
                                    "takeover", "new_threat_at_preflight"])
async def test_mine_recovers_only_after_repeated_empty_monster_reads_in_recovered_epoch(tmp_path, change):
    world = DescentWorld()
    world.reenter(82)
    state = world.state
    state["control_epoch"] = 6
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=None if change == "no_marker" else 6,
                 interrupted_operation_id=None, reason=None)
    monster = {"id": "surviving-sludge", "health": 205, "target": tile(82, 5, 1)}
    state["mining"]["monsters"] = [monster]
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            if reads == 2:
                if change == "moving":
                    monster["target"] = tile(82, 7, 1)
                elif change == "unknown":
                    del state["mining"]["monsters"]
                elif change != "stationary":
                    state["mining"]["monsters"] = []
            if reads == 3:
                if change == "one_empty_frame":
                    state["mining"]["monsters"] = [monster]
                if change == "takeover":
                    state["control_epoch"] = 7
            if reads == 5 and change == "new_threat_at_preflight":
                state["mining"]["monsters"] = [monster]
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "post-combat.sqlite", replace(LIMITS, start_floor=82, finish_floor=83))
    result = await loop.run(GOALS)
    if change == "gone":
        assert result["status"] == "completed"
        assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
        assert all(args["control_epoch"] == 6 for _, _, args in world.writes)
        resumed = next(row["evidence"] for row in loop.records() if row["status"] == "resumed")
        assert resumed["after"]["seq"] == resumed["before"]["seq"] + 2
    else:
        assert not world.writes
        if change in {"stationary", "one_empty_frame", "moving", "unknown", "no_marker"}:
            assert result["reason"] == "mine_descent_local_clearance_timeout"
            assert reads == 17
        elif change == "takeover":
            assert result["reason"] == "mine_descent_local_clearance_unverified"
        else:
            assert result["reason"] == "mine_descent_threat_route_unverified"


def isolated_world():
    world = DescentWorld()
    world.reenter(81)
    frame = world.state
    frame["control_epoch"] = 6
    frame["player"].update(tile(81, 12, 11))
    frame["mine_survival"].update(clearance_supported=True, recovered_epoch=6, interrupted_operation_id=None,
                                  reason=None, min_health=35)
    mining = frame["mining"]
    mining["monsters"] = [{"id": "ground", "health": 205, "target": tile(81, 15, 10)}]
    mining["nodes"] = [
        {"id": "west", "item_id": "(O)58", "target": tile(81, 8, 13), "remaining_durability": 4},
        {"id": "east", "item_id": "(O)764", "target": tile(81, 14, 11), "remaining_durability": 1},
    ]
    west_path = [(11, 11), (11, 12), (11, 13), (10, 13), (9, 13)]
    east_path = [(13, 11)]
    frame["tiles"] = [terrain(81, x, y, ".") for x, y in [(12, 11), *west_path, *east_path]]
    frame["tiles"] += [terrain(81, x, y, "n") for x, y in ((8, 13), (14, 11))]
    mining["isolated_node_routes"] = [
        {"visit_id": "visit-81", "control_epoch": 6, "start": tile(81, 12, 11), "target_id": node["id"],
         "target": node["target"], "stand": tile(81, *path[-1]), "path": [tile(81, *point) for point in path],
         "monster_ids": ["ground"]}
        for node, path in zip(mining["nodes"], (west_path, east_path))
    ]
    return world


@pytest.mark.parametrize("fault", [None, "old_bridge", "wrong_visit", "wrong_epoch", "wrong_start", "wrong_stand", "wrong_node",
                                  "missing_monster", "additional_monster", "duplicate", "flying_unproved", "blocked_path",
                                  "unobserved_path", "jump", "wrong_floor", "no_recovery", "unproved_removal", "close"])
def test_isolation_proofs_require_exact_actor_coverage_and_nonapproaching_native_route(fault):
    frame = isolated_world().state
    mining = frame["mining"]
    west = mining["isolated_node_routes"][0]
    if fault == "old_bridge":
        del mining["isolated_node_routes"]
    elif fault == "wrong_visit":
        west["visit_id"] = "stale"
    elif fault == "wrong_epoch":
        west["control_epoch"] = 5
    elif fault == "wrong_start":
        west["start"] = tile(81, 11, 11)
    elif fault == "wrong_stand":
        west["stand"] = tile(81, 9, 12)
    elif fault == "wrong_node":
        west["target_id"] = "other"
    elif fault == "missing_monster":
        west["monster_ids"] = []
    elif fault == "additional_monster":
        # This monster is outside six tiles of the start but near the route.
        mining["monsters"].append({"id": "late-threat", "health": 80, "target": tile(81, 5, 14)})
    elif fault == "duplicate":
        mining["isolated_node_routes"].append(west)
    elif fault in {"flying_unproved", "unproved_removal"}:
        # The bridge leaves out the affected target, irrespective of the display name or geometry.
        mining["isolated_node_routes"].remove(west)
    elif fault == "blocked_path":
        frame["tiles"][1]["route_passable"] = False
    elif fault == "unobserved_path":
        frame["tiles"][1]["same_frame"] = False
    elif fault == "jump":
        west["path"].pop(0)
    elif fault == "wrong_floor":
        west["path"][0]["map_id"] = "UndergroundMine80"
    elif fault == "no_recovery":
        frame["mine_survival"]["recovered_epoch"] = 4
    elif fault == "close":
        mining["monsters"][0]["target"] = tile(81, 14, 10)
    assert isolated_node_routes(frame) == ({"west": west} if fault is None else {})


@pytest.mark.anyio
@pytest.mark.parametrize("scenario", ["stable", "appears_in_wait", "lost_before_write", "replaced_before_write", "native_rejects"])
async def test_descent_submits_only_independently_rechecked_isolated_node(tmp_path, scenario):
    world = isolated_world()
    state = world.state
    mining = state["mining"]
    routes = deepcopy(mining["isolated_node_routes"])
    native = world.call
    reads = 0
    writes = []

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            if scenario == "appears_in_wait":
                mining["isolated_node_routes"] = routes if reads >= 3 else []
            elif reads >= 2 and scenario == "lost_before_write":
                mining["isolated_node_routes"] = []
            elif reads >= 2 and scenario == "replaced_before_write":
                mining["monsters"][0]["id"] = "replacement"
            return await native(tool, args)
        writes.append(args)
        if scenario == "native_rejects":
            return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                    "status": "failed", "reason": "mine_isolated_route_unverified"}
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "isolated.sqlite", replace(LIMITS, start_floor=81, finish_floor=82))
    result = await loop.run(GOALS)
    expected_write = scenario in {"stable", "appears_in_wait", "native_rejects"}
    assert [args["isolated_route"] for args in writes] == ([routes[0]] if expected_write else [])
    assert [row["evidence"]["arguments"]["target_id"] for row in loop.records() if row["status"] == "intent"] == (
        ["west"] if expected_write else [])
    if scenario == "native_rejects":
        assert result["operation_id"] == writes[0]["operation_id"]
    elif scenario == "appears_in_wait":
        assert result["reason"] == "mine_descent_threat_route_unverified"
    else:
        assert result["reason"] == "mine_descent_local_clearance_timeout"
    if scenario == "appears_in_wait":
        assert any(row["evidence"].get("verified_by") == "mine_survival" for row in loop.records())


def test_isolated_route_argument_is_optional_and_forwarded_unchanged():
    frame = isolated_world().state
    proof = isolated_node_routes(frame)["west"]
    args = {"session_id": "session", "operation_id": "mine-1", "control_epoch": 6,
            "target": proof["target"], "target_id": "west", "visit_id": "visit-81", "max_hits": 2}
    schema = next(tool.inputSchema for tool in MINING_TOOLS if tool.name == "mine_node")
    assert "isolated_route" in schema["properties"] and "isolated_route" not in schema["required"]
    assert "isolated_route" not in action_request("mine_node", args).action_args
    assert action_request("mine_node", {**args, "isolated_route": proof}).action_args["isolated_route"] == proof


@pytest.mark.parametrize("fault", [None, "unknown_healing", "no_debit", "unapproved", "reserve", "wrong_slot", "wrong_farmer",
                                  "wrong_visit", "different_epoch", "wrong_total", "duplicate"])
def test_native_food_debit_does_not_count_as_mining_inventory_gain(fault):
    world = DescentWorld()
    world.reenter(82)
    before = world.state
    world.gain("(O)194", 3)
    allowed = [{"item_id": "(O)194", "reserve": 3 if fault == "reserve" else 2}]
    before["mine_survival"]["food"] = {"food_allowlist": [] if fault == "unapproved" else allowed, "consumption": []}
    after = deepcopy(before)
    after["inventory"]["items"][-1]["quantity"] = 2
    after["inventory"]["items"].append(stack("(O)384", slot=4))
    event = {"id": "food-once", "session_id": before["session_id"], "control_epoch": 3 if fault == "different_epoch" else 0,
             "farmer_id": "stranger" if fault == "wrong_farmer" else before["player"]["farmer_id"],
             "visit_id": "another-visit" if fault == "wrong_visit" else "visit-82", "slot": 1 if fault == "wrong_slot" else 3,
             "item_id": "(O)194", "quality": 0, "quantity": 1, "slot_before": 3, "slot_after": 2,
             "inventory_before": 4 if fault == "wrong_total" else 3, "inventory_after": 2,
             "debit_verified": fault != "no_debit", "status": "unknown" if fault == "unknown_healing" else "succeeded",
             "reason": "food_effect_unverified" if fault == "unknown_healing" else "food_consumed"}
    after["mine_survival"]["food"]["consumption"] = [event, event] if fault == "duplicate" else [event]
    assert _bag_gains(before, after) == ({("(O)384", 0): 1} if fault in {None, "unknown_healing"} else None)


@pytest.mark.anyio
@pytest.mark.parametrize("has_alternative", [False, True])
async def test_no_strike_avoids_same_threat_until_its_approach_clears(tmp_path, has_alternative):
    world = DescentWorld()
    world.reenter(82)
    world.state["player"].update(tile(82, 6, 3))
    world.state["tiles"] = [terrain(82, x, y, ".") for x in range(18) for y in range(18)]
    mine = world.state["mining"]
    mine["nodes"] = [{"id": "nearest", "item_id": "(O)764", "target": tile(82, 6, 8), "remaining_durability": 1}]
    mine["monsters"] = [{"id": "same-sludge", "target": tile(82, 4, 9), "health": 205}]
    world.interrupt_hit = "not_invoked"
    watch = world.state["mine_survival"]
    watch.update(min_health=40, interrupted_operation_id=None, recovered_epoch=None)
    native = world.call

    async def call(tool, args):
        receipt = await native(tool, args)
        if receipt.get("reason") == "mine_survival_interrupted":
            receipt["after"]["position"] = tile(82, 6, 5)
            watch.update(state="evading", remaining_ms=59_500)
        return receipt

    world.call = call
    journal = tmp_path / "threat.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_hits=1 + has_alternative)
    first = await host(world, journal, limits).run(GOALS)
    assert first["reason"] == "mine_survival_interrupted"
    world.state["control_epoch"] = 2
    watch.update(state="watching", recovered_epoch=2, remaining_ms=58_000)
    if has_alternative:
        mine["nodes"].append({"id": "alternative", "item_id": "(O)760", "target": tile(82, 6, 2), "remaining_durability": 1})
        mine["transitions"] = [{"id": "unsafe-ladder", "kind": "ladder_down", "target": tile(82, 6, 9),
                                "destination_level": 83}]
    loop = host(world, journal, limits)
    resumed = await loop.run(GOALS, resume_control=True)
    assert resumed["reason"] == "mine_descent_threat_route_unverified"
    assert [args["target_id"] for _, _, args in world.writes] == (["nearest", "alternative"] if has_alternative else ["nearest"])
    assert mine["nodes"][0]["id"] == "nearest" and mine["nodes"][0]["remaining_durability"] == 1
    assert [row["status"] for row in loop.records() if row["operation_id"] == first["operation_id"]] == [
        "intent", "receipt", "paused", "deferred", "resumed",
    ]
    # Same monster, now far enough from the interrupted approach.
    mine["monsters"][0]["target"] = tile(82, 15, 15)
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    _, tool, args = world.writes[-2]
    assert tool == "mine_node" and args["target_id"] == "nearest" and args["operation_id"] != first["operation_id"]
    assert world.writes[-1][1] == "mine_transition" and world.state["mining"]["floor"] == 83


@pytest.mark.anyio
@pytest.mark.parametrize(("protection", "reward", "reason"), [
    ({"enabled": False}, True, "mine_survival_required"),
    ({"enabled": True, "state": "watching", "remaining_ms": 25_000}, True, "mine_survival_lease_short"),
    ({"enabled": True, "state": "watching", "remaining_ms": 60_000, "min_health": 34}, True,
     "mine_survival_threshold_unverified"),
    ({"enabled": True, "state": "watching", "remaining_ms": 60_000, "min_health": 35}, False,
     "mine_descent_reward_capability_unavailable"),
])
async def test_live_shaped_observation_fails_closed_without_protection_or_reward_reader(tmp_path, protection, reward, reason):
    world = DescentWorld()
    world.state["mine_survival"] = protection
    if not reward:
        world.state["mining"].pop("rewards")

    async def simulated_live(tool, args):
        assert tool == "observe"
        return {**await world.call(tool, args), "backend": "live", "capabilities": {"bridge_build": "synthetic-fixture"}}

    decide, fence = make_mine_descent_policy(simulated_live, LIMITS, tools=TOOLS)
    loop = MineDescentLoop(fence, tmp_path / "lease.sqlite", run_id="lease", decide=decide, observe_interval=0, mode="live")
    assert (await loop.run(GOALS))["reason"] == reason
    assert not world.writes


@pytest.mark.anyio
async def test_consumed_reward_without_backpack_gain_cannot_close_or_replay(tmp_path):
    world = DescentWorld()
    world.omit_reward_item = True
    journal = tmp_path / "reward-proof.sqlite"
    for _ in range(2):
        result = await host(world, journal).run(GOALS)
        assert result["reason"] == "mine_descent_reward_unverified"
    assert [tool for _, tool, _ in world.writes] == ["mine_reward"]


@pytest.mark.anyio
async def test_mine_intent_is_visible_to_another_writer_and_conflict_stops_run(tmp_path):
    journal = tmp_path / "concurrent.sqlite"
    other = host(DescentWorld(), journal)

    class ConcurrentWorld(DescentWorld):
        async def call(self, tool, args):
            if tool != "observe":
                rows = other.records()
                assert rows[-1]["status"] == "intent"
                assert rows[-1]["operation_id"] == args["operation_id"]
                other._append(rows, self.state, "paused", reason="other_writer")
            return await super().call(tool, args)

    world = ConcurrentWorld()
    loop = host(world, journal)
    result = await loop.run(GOALS)
    assert result["reason"] == "journal_changed"
    assert len(world.writes) == 1
    assert loop.records()[-1]["evidence"]["reason"] == "other_writer"
