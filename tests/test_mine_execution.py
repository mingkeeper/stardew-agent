"""Exercise the live action boundary using deliberately coalesced and missing polling frames."""

from copy import deepcopy
from dataclasses import replace
from random import Random
from types import SimpleNamespace

import pytest

from stardew_agent.season.contracts import SeasonPlan
from test_mine_supervisor_renewal_stdio import LadderFloors
from test_season_mine_long_budget import GOALS, LIMITS
from test_season_mine_descent import stack, tile


class SessionWorld(LadderFloors):
    def __init__(self, fault=""):
        super().__init__()
        self.fault = fault
        self.calls = []
        self.state["seq"] = 1
        self.execution = dict(authorization_id="a" * 32, serial=0, last=None, ready=True, control_epoch=0,
                              visit_id="visit-80")
        self.state["mine_survival"].update(
            execution=self.execution, clearance_supported=True, state="watching", reason=None,
            interrupted_operation_id=None, recovered_epoch=None, min_health=35,
        )
        self.delay = 0
        self.reads = 0

    async def call(self, name, args):
        state, ex = self.state, self.execution
        watch = state["mine_survival"]
        if name == "observe":
            self.reads += 1
            if self.fault == "missed_reads" and self.reads % 13 in {1, 2}:
                return {"ok": False, "reason": "new_sensor_fault"}
            if self.fault == "incomplete" and self.reads % 9 == 1:
                return {"ok": True, "backend": "live", "capabilities": {"bridge_build": "test"}, "observation": None}
            reply = await super().call(name, args)
            if self.delay:
                self.delay -= 1
                reply["observation"]["mine_survival"]["execution"]["ready"] = False
            return reply
        assert not self.delay and ex["ready"]
        assert args["control_epoch"] == state["control_epoch"]
        self.calls.append((name, args))
        assert len(self.calls) <= 70
        target = args.get("target")
        receipt = {**{k: args[k] for k in ("session_id", "operation_id", "control_epoch")},
                   "schema": 1, "target": target, "route": [], "before": None, "after": None}
        floor = state["mining"]["floor"]
        invoked = True
        if self.fault == "stalled" or self.fault == "transient" and len(self.calls) == 1:
            receipt.update(status="failed", reason="new_geometry_reason")
            invoked = False
        elif name == "mine_survival":
            assert args["mode"] == "renew"
            watch["remaining_ms"] = 120000
            receipt.update(status="succeeded", reason="mine_survival_renewed",
                           after={"enabled": True, "remaining_ms": 120000})
        elif name == "mine_transition":
            assert args["destination_level"] == floor + 1
            receipt["before"] = {"visit_id": ex["visit_id"], "floor": floor, "target_id": args["target_id"]}
            self.reenter(floor + 1)
            ex["visit_id"] = state["mining"]["visit_id"]
            receipt.update(status="succeeded", reason="mine_arrived",
                           after={"visit_id": ex["visit_id"], "floor": floor + 1})
            watch["remaining_ms"] -= 10_000
            self.delay = 2
            if self.fault == "mixed":
                state["control_epoch"] += 6
                ex["control_epoch"] = watch["recovered_epoch"] = state["control_epoch"]
                self.gain("(O)382", 1)
        else:
            raise AssertionError(name)
        ex["serial"] += 1
        ex["last"] = {"tool": name, "request_epoch": args["control_epoch"], "invoked": invoked, "hits": 0,
                      "receipt": deepcopy(receipt)}
        if self.fault == "takeover":
            watch.update(enabled=False, reason="player_takeover")
        if self.fault == "replaced":
            ex["authorization_id"] = "b" * 32
        if self.fault == "foreign":
            ex["last"]["receipt"]["operation_id"] = "foreign"
        if self.fault == "gap":
            ex["serial"] += 1
        if self.fault == "wrong_receipt":
            receipt["after"]["floor"] += 1
        if self.fault == "debit":
            state["inventory"]["items"].pop()
        if self.fault == "bad_epoch":
            state["control_epoch"] += 1
            ex["control_epoch"] = state["control_epoch"]
        if self.fault == "missing":
            ex["last"] = None
        if self.fault in {"disconnect", "missing"} and len(self.calls) == 1:
            raise ConnectionError("link dropped after the native command")
        if self.fault == "empty_reply" and len(self.calls) == 1:
            return SimpleNamespace(structuredContent=None)
        return {"backend": "live", **receipt}


async def drive(tmp_path, world, *, target=120, renewals=5):
    from stardew_agent.season_mine_session import MineSession
    limits = replace(LIMITS, finish_floor=target, objective="depth")
    session = MineSession(world.call, tmp_path / "session.sqlite", run_id="test", mode="live", observe_interval=0)
    if not session.records():
        session.start(world.state, SeasonPlan.model_validate(GOALS), limits, renewals)
    return await session.drive(limits)


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["different_floor", "wait_then_free", "occupied", "arrived_peer", "missing_peer_data"])
async def test_coop_uses_floor_occupancy_even_when_other_players_move(tmp_path, case):
    class CoopWorld(SessionWorld):
        async def call(self, name, args):
            if name == "observe":
                watch = self.state["mine_survival"]
                coop = watch["coop"]
                if case == "arrived_peer" and self.calls:
                    coop.update(block="mine_coop_floor_occupied", occupied_floors=[81])
                    watch.update(enabled=False, state="disabled")
                elif case == "wait_then_free" and self.reads >= 4:
                    coop["occupied_floors"] = [2, 5, 60, 115]
                elif case == "missing_peer_data":
                    coop.pop("occupied_floors", None)
                elif case == "different_floor":
                    coop["occupied_floors"] = [1, 3 + self.reads % 4, 55, 110]
            elif name == "mine_transition":
                assert args["destination_level"] not in self.state["mine_survival"]["coop"]["occupied_floors"]
            return await super().call(name, args)

    world = CoopWorld()
    world.state["mine_survival"]["coop"] = dict(block=None, occupied_floors=[81] if case in {"occupied", "wait_then_free"} else [])
    result = await drive(tmp_path, world, target=85)
    if case in {"wait_then_free", "different_floor"}:
        assert result["status"] == "completed"
        assert [args["destination_level"] for name, args in world.calls if name == "mine_transition"] == list(range(81, 86))
    else:
        assert result["status"] == "paused"
        assert result["reason"] == {"occupied": "mine_coop_destination_occupied", "arrived_peer": "mine_coop_floor_occupied",
                                    "missing_peer_data": "mine_coop_peer_unknown"}[case]
        assert len(world.calls) == (1 if case == "arrived_peer" else 0)


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["mixed", "transient", "disconnect", "missed_reads", "incomplete", "empty_reply"])
async def test_single_command_runs_forty_floors_across_fades_rejections_and_unsampled_waves(tmp_path, case):
    world = SessionWorld(case)
    if case == "disconnect":
        with pytest.raises(ConnectionError):
            await drive(tmp_path, world)
    result = await drive(tmp_path, world)
    assert result["status"] == "completed" and result["floor"] == 120, result
    calls = [args for tool, args in world.calls if tool == "mine_transition"]
    assert [item["destination_level"] for item in calls] == ([81] if case == "transient" else []) + list(range(81, 121))
    assert len({args["operation_id"] for _, args in world.calls}) == len(world.calls)
    assert 3 <= len(world.calls) - len(calls) <= 5
    before = len(world.calls)
    assert (await drive(tmp_path, world))["status"] == "completed"
    assert len(world.calls) == before


@pytest.mark.anyio
@pytest.mark.parametrize("seed", range(4))
async def test_mixed_faults_converge_without_repeating_a_landed_transition(tmp_path, seed):
    rng = Random(seed)
    refused, arrivals = set(), []

    class MixedWorld(SessionWorld):
        missed = False

        async def call(self, name, args):
            if name == "observe":
                self.missed = not self.missed and rng.random() < 0.16
                if self.missed:
                    return {"ok": False, "reason": "future_read_fault"}
                return await super().call(name, args)
            floor = self.state["mining"]["floor"]
            if name == "mine_transition" and floor not in refused and rng.random() < 0.22:
                self.fault = "stalled"
                refused.add(floor)
            else:
                self.fault = "mixed" if rng.random() < 0.6 else ""
            reply = await super().call(name, args)
            if reply["reason"] == "mine_arrived":
                arrivals.append(self.state["mining"]["floor"])
                self.delay = rng.randrange(6)
            # Drop responses only after committing the effect on the game side.
            return SimpleNamespace(structuredContent=None) if rng.random() < 0.18 else reply

    world = MixedWorld()
    assert (await drive(tmp_path, world))["status"] == "completed"
    assert arrivals == list(range(81, 121))
    assert len({args["operation_id"] for _, args in world.calls}) == len(world.calls)


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["takeover", "replaced", "foreign", "gap", "wrong_receipt", "debit", "bad_epoch", "missing"])
async def test_mine_session_never_repeats_an_unproved_effect(tmp_path, case):
    world = SessionWorld(case)
    if case == "missing":
        with pytest.raises(ConnectionError):
            await drive(tmp_path, world)
    for _ in range(2):
        assert (await drive(tmp_path, world))["status"] == "paused"
    assert len(world.calls) == 1


@pytest.mark.anyio
async def test_no_progress_and_renewal_limits_hold_across_reopen(tmp_path):
    world = SessionWorld("stalled")
    for _ in range(2):
        assert (await drive(tmp_path, world))["status"] == "paused"
    assert len(world.calls) == 2
    other = tmp_path / "limited"
    other.mkdir()
    world = SessionWorld()
    for _ in range(2):
        assert (await drive(other, world, renewals=1))["status"] == "paused"
    assert sum(tool == "mine_survival" for tool, _ in world.calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("drop_at", [0, 87])
async def test_production_supervisor_uses_one_live_mine_session_on_stdio(tmp_path, drop_at):
    import sys
    from pathlib import Path
    from mcp import StdioServerParameters
    from stardew_agent.season_mine_session import MineSession
    from stardew_agent.season_mine_supervisor import supervise_mine_descent

    world = SessionWorld("mixed")
    plan = SeasonPlan.model_validate(GOALS)
    limits = replace(LIMITS, objective="depth")
    journal = tmp_path / "session.sqlite"
    host = MineSession(world.call, journal, run_id="test", mode="live")
    host.start(world.state, plan, limits, 5)
    server = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).resolve()), str(tmp_path), str(drop_at)],
                                   env={"STARDEW_MCP_CONTROL_OWNER": "a" * 32})
    for _ in range(2):
        result = await supervise_mine_descent(server, journal, plan, limits, run_id="test", observe_interval=0)
        assert result["status"] == "completed" and result["floor"] == 120, result
    records = host.records()
    assert sum(row["status"] == "intent" and row["evidence"]["tool"] == "mine_transition" for row in records) == 40
    assert sum(row["evidence"].get("recovered") is True for row in records) == bool(drop_at)
    floors = (tmp_path / "ladders").read_text().splitlines()
    assert list(map(int, floors)) == list(range(81, 121))


@pytest.mark.parametrize("tool,invoked,status,outcome", [
    ("mine_node", False, "unknown", "not_invoked"), ("mine_scythe", False, "cancelled", "not_invoked"),
    ("mine_transition", False, "failed", "not_invoked"), ("mine_reward", False, "unknown", "not_invoked"),
    ("mine_node", True, "unknown", "damaged"), ("mine_node", True, "partial", "damaged"),
    ("mine_scythe", True, "unknown", "cleared"), ("mine_pickup", True, "succeeded", "collected"),
    ("mine_pickup", False, "failed", "gone"), ("mine_pickup", False, "unknown", "unchanged"),
    ("move_to", True, "unknown", "moved"),
])
def test_recovery_depends_on_action_phase_not_the_text_of_the_fault(tool, invoked, status, outcome):
    from stardew_agent.season_mine_session import _resolve

    world = SessionWorld()
    before = world.state
    target = tile(80, 2, 1)
    args = {"operation_id": "barrier", "session_id": before["session_id"], "control_epoch": 0, "target": target,
            "visit_id": "visit-80", "target_id": "item", "max_hits": 1}
    row = {"id": "item", "target": target, "remaining_durability": 4, "item_id": "(O)760"}
    if tool == "mine_node":
        before["mining"]["nodes"] = [row]
    if tool == "mine_scythe":
        before["mining"]["weeds"] = [{**row, "item_id": "(O)316"}]
    if tool == "mine_pickup":
        before["pickups"] = [{**row, "item_id": "(O)382", "quantity": 1, "quality": 0}]
    after = deepcopy(before)
    after.update(seq=28, control_epoch=4)
    after["mine_survival"].update(recovered_epoch=4)
    world.state = after
    if outcome != "unchanged":
        world.gain("(O)382", 1)
    world.gain("(O)390", 1)
    if outcome != "unchanged":
        after["pickups"] = []
    after["player"]["x"] = 1
    hits = int(tool == "mine_node" and invoked)
    if hits:
        after["mining"]["nodes"][0]["remaining_durability"] = 1
    if tool == "mine_scythe" and invoked:
        after["mining"]["weeds"] = []
    native = {k: args[k] for k in ("operation_id", "session_id", "control_epoch", "target")}
    native.update(status=status, reason="engine_added_a_new_reason", schema=1,
                  after={"floor": 80, "visit_id": "visit-80", "target_id": "item", "hits": hits})
    if tool == "mine_pickup":
        native["after"]["pickup_batches"] = [{"drop_id": "item" if outcome == "collected" else "other",
                                                "quantity": 1, "item_id": "(O)382", "quality": 0}]
    after["mine_survival"]["execution"].update(serial=1, control_epoch=4, last={
        "invoked": invoked, "tool": tool, "request_epoch": 0, "hits": hits, "receipt": native,
    })
    intent = {"operation_id": "barrier", "evidence": {"tool": tool, "before": before, "arguments": args}}
    assert _resolve(intent, {"backend": "live", **native}, after, LIMITS)[1:] == (outcome, hits)


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["vanished", "takeover", "foreign_backend"])
async def test_persistent_read_failure_has_a_bound_and_never_authorizes_a_write(tmp_path, fault):
    world = SessionWorld()

    async def lost_read(tool, args):
        assert tool == "observe"
        world.reads += 1
        if fault == "foreign_backend":
            return {"ok": True, "backend": "fake", "observation": {}}
        return {"ok": False, "reason": "player_takeover" if fault == "takeover" else "new_sensor_fault"}

    world.call = lost_read
    assert (await drive(tmp_path, world))["status"] == "paused"
    assert world.reads == (4 if fault == "vanished" else 1)


@pytest.mark.anyio
@pytest.mark.parametrize("visit", ["visit-81", "visit-80", "foreign"])
async def test_landing_food_debit_is_verified_only_on_the_confirmed_destination(tmp_path, visit):
    world = SessionWorld()
    world.state["mine_survival"]["food"] = {
        "food_allowlist": [{"item_id": "(O)424", "reserve": 0}], "consumption": [], "pending": None,
    }
    cheese = stack("(O)424", 2, slot=5)
    world.state["inventory"]["items"].append(cheese)
    original = world.call

    async def serve_at_destination(tool, args):
        receipt = await original(tool, args)
        if tool == "mine_transition":
            cheese["quantity"] -= 1
            world.state["control_epoch"] = world.execution["control_epoch"] = 2
            world.state["mine_survival"]["recovered_epoch"] = 2
            world.state["mine_survival"]["food"]["consumption"].append({
                "id": "landing", "quantity": 1, "status": "succeeded", "reason": "food_consumed",
                "trigger": "health", "health_before": 42, "health_after": 98, "debit_verified": True,
                "slot": 5, "item_id": "(O)424", "quality": 0, "control_epoch": 1, "visit_id": visit,
                "slot_before": 2, "slot_after": 1, "inventory_before": 2, "inventory_after": 1,
                "session_id": world.state["session_id"], "farmer_id": world.state["player"]["farmer_id"],
            })
        return receipt

    world.call = serve_at_destination
    result = await drive(tmp_path, world, target=81)
    assert result["status"] == ("completed" if visit == "visit-81" else "paused"), result
    assert len(world.calls) == 1


@pytest.mark.parametrize("state", ["cleared", "blocked", "ended", "foreign", "wall", "cycle", "new_visit"])
def test_staging_retains_the_destination_across_multiple_groups_without_rearming(state):
    from stardew_agent.season_loop import SeasonPaused
    from stardew_agent.season_mine_session import _Journey
    from test_mine_compact_ladder_route import FarLadder, limits
    from test_season_mine_descent import terrain

    world = FarLadder()
    frame = world.state
    mine, watch = frame["mining"], frame["mine_survival"]
    proof = mine["ladder_routes"][0]
    proof.update(status="threat_blocked", blocker_ids=["lead", "next"])
    mine["monsters"] = [{"id": name, "health": 50, "target": tile(82, x, 0)}
                        for name, x in (("lead", 19), ("next", 27))]
    frame["tiles"] = [terrain(82, x, 0, ".") for x in range(12)]
    watch.update(remaining_ms=50000, state="watching", enabled=True, reason=None, ladder_defense={
        "visit_id": mine["visit_id"], "target_id": proof["target_id"], "target": proof["target"],
        "state": state if state in {"blocked", "cleared"} else "ended", "reason": "ladder_context_changed",
    })
    trip = _Journey(limits("depth"), frame, 2, defended=True)
    if state == "foreign":
        watch["ladder_defense"]["target_id"] = "other-ladder"
    if state == "wall":
        frame["tiles"][1]["route_passable"] = False
    if state == "cycle":
        trip.steps[1, 0, 0, 0] += 1
    if state == "new_visit":
        proof["visit_id"] = "other-visit"
    if state in {"foreign", "wall", "cycle", "new_visit"}:
        with pytest.raises(SeasonPaused):
            trip.decision(frame)
    else:
        action = trip.decision(frame)
        assert action.tool == "move_to" and action.arguments["target"] == tile(82, 1, 0)


@pytest.mark.parametrize("event", ["combat", "motion", "clock", "damage", "supply"])
def test_only_effective_local_work_keeps_a_preempted_target_eligible(event):
    from stardew_agent.season_mine_session import _Journey

    state = SessionWorld().state
    state["mine_survival"]["combat"] = {"confirmed_hits": 2}
    state["mine_survival"]["food"] = {"consumption": []}
    target = tile(80, 2, 1)
    state["mining"]["rewards"] = [{"id": "coal", "target": target, "approach": tile(80, 2, 0),
                                    "state": "available", "kind": "coal_bag"}]
    trip = _Journey(replace(LIMITS, objective="depth"), state, 1)
    for _ in range(2):
        action = trip.decision(state)
        assert action.tool == "mine_reward"
        intent = {"evidence": {"before": state, "arguments": action.arguments, "tool": action.tool}}
        after = deepcopy(state)
        after["seq"] += 1
        if event == "combat":
            after["mine_survival"]["combat"]["confirmed_hits"] += 1
        elif event == "motion":
            after["player"]["x"] ^= 1
        elif event == "clock":
            after["game_time"] += 10
        elif event == "damage":
            after["player"]["health"] -= 1
        else:
            after["mine_survival"]["food"]["consumption"].append({"id": str(after["seq"])})
        trip.note(intent, {}, after, "not_invoked", 0)
        state = after
    expected = "mine_reward" if event in {"combat", "supply"} else "mine_transition"
    assert trip.decision(state).tool == expected
    assert trip.actions == 2 and trip.hits == 0


@pytest.mark.anyio
async def test_unchanged_survival_refusals_do_not_consume_the_entire_run(tmp_path):
    world = SessionWorld("stalled")
    world.state["mine_survival"]["remaining_ms"] = 12000
    result = await drive(tmp_path, world)
    assert result["status"] == "paused" and len(world.calls) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("max_actions", [1, 10])
async def test_arrival_at_the_goal_never_spends_a_new_action_or_lease(tmp_path, max_actions):
    from stardew_agent.season_mine_session import MineSession
    world = SessionWorld()
    world.state["mine_survival"]["remaining_ms"] = 30000
    limits = replace(LIMITS, objective="depth", finish_floor=81, max_actions=max_actions)
    session = MineSession(world.call, tmp_path / "goal.sqlite", run_id="goal", mode="live", observe_interval=0)
    session.start(world.state, SeasonPlan.model_validate(GOALS), limits, 0)
    assert (await session.drive(limits))["status"] == "completed"
    assert [tool for tool, args in world.calls] == ["mine_transition"]


@pytest.mark.anyio
async def test_restart_reads_new_geometry_and_does_not_cache_entire_floor_maps(tmp_path):
    from stardew_agent.season_mine_session import MineSession
    world = SessionWorld("disconnect")
    with pytest.raises(ConnectionError):
        await drive(tmp_path, world, target=82)
    assert (await drive(tmp_path, world, target=82))["status"] == "completed"
    records = MineSession(world.call, tmp_path / "session.sqlite", run_id="test", mode="live").records()
    anchors = [row["evidence"][field] for row in records for field in ("after", "before") if field in row["evidence"]]
    assert anchors and all("tiles" not in frame for frame in anchors)
    assert all("execution" in frame["mine_survival"] and frame["inventory"] and frame["mining"] for frame in anchors)
    assert [args["destination_level"] for tool, args in world.calls] == [81, 82]


@pytest.mark.parametrize("kind", ["walk", "corner", "stone", "weed", "stale", "cycle", "blocked"])
def test_a_visible_destination_only_authorizes_one_verified_local_step(kind):
    from stardew_agent.season_mine_session import _Journey
    from test_season_mine_descent import terrain

    state = SessionWorld().state
    mine = state["mining"]
    mine["rewards"] = [{"id": "coal", "target": tile(80, 44, 41), "approach": None,
                        "state": "available", "kind": "coal_bag"}]
    state["player"].update(tile(80, 3, 0))
    state["tiles"] = [terrain(80, x, 0, ".") for x in range(4)]
    mine["transitions"][0]["target"] = tile(80, 1, 1)
    state["tiles"] += [terrain(80, 3, y, ".") for y in range(1, 7)]
    if kind == "corner":
        state["tiles"].pop(4)
        state["tiles"] += [terrain(80, 2, y, ".") for y in range(1, 5)]
    if kind in {"stone", "weed", "blocked", "stale"}:
        state["tiles"][4].update(route_passable=False)
    if kind == "stone":
        mine["nodes"].append({"id": "rock", "item_id": "(O)760", "remaining_durability": 4,
                              "target": tile(80, 3, 1)})
    if kind == "weed":
        mine["weeds"].append({"id": "grass", "item_id": "(O)316", "remaining_durability": 0,
                              "target": tile(80, 3, 1)})
    if kind == "stale":
        state["tiles"][4].update(same_frame=False, route_passable=True)
    trip = _Journey(replace(LIMITS, objective="depth"), state, 1)
    if kind == "cycle":
        trip.steps[3, 1, 3, 0] += 1
    action = trip.decision(state)
    if kind in {"blocked", "stale", "cycle"}:
        assert action.tool == "mine_transition"
    else:
        assert action.tool == {"stone": "mine_node", "weed": "mine_scythe"}.get(kind, "move_to")
        assert action.arguments["target"] == (tile(80, 2, 0) if kind == "corner" else tile(80, 3, 1))
        if kind == "stone":
            assert action.arguments["max_hits"] == 1


@pytest.mark.anyio
async def test_short_lease_after_stop_time_cannot_issue_a_new_control_command(tmp_path):
    world = SessionWorld()
    world.state["mine_survival"]["remaining_ms"] = 9000
    world.state["game_time"] = LIMITS.finish_by
    result = await drive(tmp_path, world)
    assert result["status"] == "paused" and not world.calls


def test_a_remote_ladder_with_no_full_plan_keeps_only_the_verified_first_step():
    from stardew_agent.season_mine_session import _Journey

    state = SessionWorld().state
    state["mining"]["transitions"][0]["target"] = tile(80, 85, 7)
    trip = _Journey(replace(LIMITS, objective="depth"), state, 1)
    action = trip.decision(state)
    assert action.tool == "move_to" and action.arguments == {"target": tile(80, 1, 0)}


if __name__ == "__main__":
    import asyncio
    import json
    import os
    import sys
    from pathlib import Path
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    async def serve():
        world = SessionWorld("mixed")
        folder, drop_at = Path(sys.argv[1]), int(sys.argv[2])
        saved = folder / "live-state.json"
        if saved.exists():
            world.state = json.loads(saved.read_text())
            world.execution = world.state["mine_survival"]["execution"]
        server = Server("mine-session-fixture")

        @server.list_tools()
        async def tools():
            return [types.Tool(name=name, inputSchema={"type": "object"})
                    for name in ("observe", "mine_transition", "mine_survival")]

        @server.call_tool()
        async def call(name, args):
            response = await world.call(name, args)
            if name == "mine_transition":
                with (folder / "ladders").open("a") as stream:
                    print(args["destination_level"], file=stream)
                if args["destination_level"] == drop_at and not saved.exists():
                    saved.write_text(json.dumps(world.state))
                    os._exit(23)  # The game committed the action before the MCP reply.
            return response

        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())

    asyncio.run(serve())


@pytest.mark.parametrize("fault", ["ok", "lost_reply", "not_expired", "foreign", "unbound", "gap", "takeover", "conflict"])
def test_an_expired_command_is_distinct_from_losing_the_mine_lease(fault):
    from stardew_agent.season_loop import SeasonPaused
    from stardew_agent.season_mine_session import _resolve

    world = SessionWorld()
    before = world.state
    target = tile(80, 2, 1)
    world.node("rock", "(O)760", 2, 6)
    before["mining"]["nodes"][0]["target"] = target
    args = {"operation_id": "timeout", "session_id": before["session_id"], "control_epoch": 0, "target": target,
            "visit_id": "visit-80", "target_id": "rock", "max_hits": 2}
    intent = {"operation_id": "timeout", "evidence": {"tool": "mine_node", "arguments": args, "before": before}}
    native = {key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")}
    native.update(schema=1, status="unknown", reason="control_expired", after={
        "hits": 2, "target_id": "rock", "visit_id": "visit-80", "node_present": False, "remaining_durability": 0,
    })
    after = deepcopy(before)
    after.update(seq=17, control_epoch=1)
    after["mining"]["nodes"] = []
    after["player"]["energy"] -= 4
    guard = after["mine_survival"]
    guard["execution"].update(serial=1, control_epoch=1, last={
        "tool": "mine_node", "request_epoch": 0, "receipt": native, "invoked": True, "hits": 2,
    })
    wire = dict(backend="live", operation_id="timeout", status="unknown", reason="action_timeout")
    if fault == "lost_reply":
        wire = None
    if fault == "not_expired":
        native.update(reason="player_takeover")
    if fault == "foreign":
        wire.update(operation_id="another")
    if fault == "unbound":
        native.update(control_epoch=1)
    if fault == "gap":
        guard["execution"].update(serial=2)
    if fault == "takeover":
        guard.update(enabled=False)
    if fault == "conflict":
        wire.update(schema=1, after={"hits": 0})
    if fault in {"ok", "lost_reply"}:
        receipt, outcome, hits = _resolve(intent, wire, after, LIMITS)
        assert (receipt["reason"], outcome, hits) == ("control_expired", "cleared", 2)
    else:
        with pytest.raises(SeasonPaused):
            _resolve(intent, wire, after, LIMITS)


@pytest.mark.parametrize("tool", ["mine_node", "mine_reward", "mine_transition", "mine_scythe"])
@pytest.mark.parametrize("positions,confirmed,failures", [
    ([7, 6], True, 0), ([7, 8, 7], True, 2), ([7, 7, 6], True, 0), ([7, 6], False, 2),
])
def test_approach_credits_only_verified_new_best_distance(tool, positions, confirmed, failures):
    from stardew_agent.season_mine_session import _Journey, _work_key

    frame = SessionWorld().state
    frame["player"].update(tile(80, 7, 8))
    args = {"target_id": "blocked", "target": tile(80, 8, 6)}
    trip = _Journey(LIMITS, frame, 1)
    for y in positions:
        intent = {"evidence": {"before": frame, "arguments": args, "tool": tool}}
        after = deepcopy(frame)
        after["seq"] += 1
        after["player"]["y"] = y
        receipt = {"position": tile(80 if confirmed else 79, 7, y)}
        trip.note(intent, receipt, after, "not_invoked", 0)
        frame = after
    assert trip.failures[_work_key(tool, args)] == failures
    assert trip.actions == len(positions) and trip.hits == 0


@pytest.mark.parametrize("case", [
    "backtrack", "reward", "stone", "spent", "changed", "old_visit", "epoch", "missing_cell",
    "different_rock", "wrong_start", "another_goal", "not_adjacent", "unproven",
])
def test_verified_first_step_can_leave_a_pocket_without_replaying_a_route(case):
    from stardew_agent.season_loop import SeasonPaused
    from stardew_agent.season_mine_session import _Journey
    from test_season_mine_descent import terrain

    state = SessionWorld().state
    mine = state["mining"]
    state["player"].update(tile(80, 7, 9))
    target = tile(80, 7, 42)
    goal = mine["transitions"][0]
    goal["target"] = target
    if case == "reward":
        goal = {"id": "coal", "target": target, "approach": None, "state": "available", "kind": "coal_bag"}
        mine.update(rewards=[goal], transitions=[])
    step = tile(80, 7, 8)
    rock = case in {"stone", "different_rock"}
    state["tiles"] = [terrain(80, 7, 9, "."), terrain(80, 7, 8, "n" if rock else ".")]
    if rock:
        mine["nodes"] = [{"id": "rock", "target": step, "remaining_durability": 4, "item_id": "(O)760"}]
    hint = {"start": tile(80, 7, 9), "goal": target, "goal_id": goal["id"], "next": step,
            "obstacle_id": "rock" if rock else None, "cost": 144}
    window = state["mine_survival"]["execution"]
    window["goal_steps"] = [hint]
    trip = _Journey(replace(LIMITS, objective="depth"), state, 1)
    trip.steps[7, 8, 7, 9] += 1
    if case == "spent":
        trip.steps[7, 9, 7, 8] += 2
    if case == "changed":
        state["tiles"][1]["route_passable"] = False
    if case == "old_visit":
        window["visit_id"] = "old"
    if case == "epoch":
        window["control_epoch"] += 1
    if case == "missing_cell":
        state["tiles"][1]["same_frame"] = False
    if case == "different_rock":
        hint["obstacle_id"] = "old"
    if case == "wrong_start":
        hint["start"] = tile(80, 7, 7)
    if case == "another_goal":
        hint["goal_id"] = "other"
    if case == "not_adjacent":
        hint["next"] = tile(80, 7, 7)
    if case == "unproven":
        window["goal_steps"] = []
    if case not in {"backtrack", "reward", "stone"}:
        with pytest.raises(SeasonPaused):
            trip.decision(state)
        return
    action = trip.decision(state)
    if rock:
        assert action.tool == "mine_node" and action.arguments["max_hits"] == 1
    else:
        assert action.tool == "move_to" and action.arguments == {"target": step}


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["returns", "never", "takeover", "stale_probe", "duplicate", "frozen"])
async def test_replan_waits_for_a_live_local_threat_and_requires_two_fresh_reads(tmp_path, case):
    world = SessionWorld()
    real = world.call
    first = None

    async def call(tool, args):
        nonlocal first
        if tool != "observe":
            assert world.reads >= (3 if case == "duplicate" else 49), "premature command"
            return await real(tool, args)
        response = await real(tool, args)
        if world.calls:
            return response
        if case in {"duplicate", "frozen"}:
            first = first or response
            if world.reads == 2 or case == "frozen":
                return first
            return response
        state = response["observation"]
        if case == "takeover" and world.reads == 40:
            state["mine_survival"].update(enabled=False, reason="player_takeover")
        if case != "returns" or world.reads <= 47:
            state["mining"].update(monsters=[{"id": "local", "target": tile(80, 1, 1), "health": 20}],
                                   engagement_node_routes=[])
            state["mine_survival"]["engagement_probe"] = {
                "target": {"id": "local"}, "control_epoch": state["control_epoch"],
                "visit_id": "other" if case == "stale_probe" else state["mining"]["visit_id"],
            }
        return response

    world.call = call
    result = await drive(tmp_path, world, target=81)
    if case in {"returns", "duplicate"}:
        assert result["status"] == "completed"
        assert len(world.calls) == 1
    else:
        assert result["status"] == "paused" and not world.calls
        assert world.reads == {"takeover": 40, "never": 192, "stale_probe": 32, "frozen": 5}[case]


@pytest.mark.parametrize("goal", ["rock", "ore", "actor", "avoided", "no_tool", "unaffordable", "no_hint"])
def test_no_ladder_can_stage_toward_the_next_reachable_work(goal):
    from stardew_agent.season_loop import SeasonPaused
    from stardew_agent.season_mine_session import _Journey
    from test_season_mine_descent import terrain

    frame = SessionWorld().state
    mine = frame["mining"]
    frame["player"].update(tile(80, 15, 7))
    # A stone behind the wall is in range of the camera, not of a local path.
    frame["tiles"] = [terrain(80, x, 7, ".") for x in range(15, 22)]
    target = tile(80, 15, 18)
    mine.update(nodes=[], weeds=[], transitions=[], monsters=[])
    if goal == "actor":
        mine["monsters"] = [{"id": "work", "target": target, "health": 160}]
    else:
        mine["nodes"] = [{"id": "work", "item_id": "(O)764" if goal == "ore" else "(O)762",
                          "remaining_durability": 4, "target": target}]
    if goal == "no_tool":
        mine["pickaxe"] = None
    if goal == "unaffordable":
        frame["player"]["energy"] = LIMITS.stamina_reserve
    if goal != "no_hint":
        frame["mine_survival"]["execution"]["goal_steps"] = [{
            "start": tile(80, 15, 7), "goal": target, "goal_id": "work",
            "next": tile(80, 16, 7), "cost": 124, "obstacle_id": None,
        }]
    trip = _Journey(replace(LIMITS, objective="depth"), frame, 1)
    if goal == "avoided":
        trip.failures["mine_node", "work", (15, 18)] = 2
    if goal in {"avoided", "no_tool", "unaffordable", "no_hint"}:
        with pytest.raises(SeasonPaused):
            trip.decision(frame)
        return
    action = trip.decision(frame)
    assert action.tool == "move_to" and action.arguments == {"target": tile(80, 16, 7)}
