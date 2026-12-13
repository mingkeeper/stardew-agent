"""Offline fixtures for shell pickaxe admission and native hit accounting."""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.mine_shell_pickaxe import ShellPickaxeLimits, shell_pickaxe_hits
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _ledger, make_mine_descent_policy
from stardew_agent.season_mine_supervisor import _check_protection, _renewal_ceiling

from test_mcp_server import anyio_backend, connect
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, tile

CONFIG = {"max_hits": 2, "stamina_reserve": 10}
SHELL_LIMITS = replace(LIMITS, start_floor=82, finish_floor=83, max_hits=4,
                       shell_pickaxe=ShellPickaxeLimits(**CONFIG))
AUTH = "a" * 32


def native_authorization():
    return {"enabled": True, "authorization_id": AUTH, **CONFIG, "hits_used": 0, "strikes": []}


def strike(index=1, *, cost=2, before=12, epoch=0, visit="visit-82"):
    return {"id": f"{index:032x}", "target_id": f"{index + 10:032x}", "control_epoch": epoch, "visit_id": visit,
            "native_invoked": True, "status": "succeeded", "reason": "shell_pickaxe_hit",
            "shell_before": 3, "shell_after": 2, "stamina_before": before, "stamina_after": before - cost,
            "stamina_cost": cost}


@pytest.mark.anyio
@pytest.mark.parametrize("echo", ["correct", "missing", "different", "unexpected", "legacy"])
async def test_mcp_stdio_passes_shell_budget_only_on_explicit_enable(echo):
    requests = []
    activity = {"enabled": True}
    if echo in {"correct", "different", "unexpected"}:
        activity["shell_pickaxe"] = native_authorization()
    if echo == "different":
        activity["shell_pickaxe"]["max_hits"] = 3

    async def bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            payload = {"schema": 1, "status": "succeeded", "reason": "mine_survival_enabled",
                       "operation_id": request["operation_id"], "after": activity}
            writer.write(json.dumps(payload).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    action = {"session_id": "mine-session", "control_epoch": 0, "operation_id": "shell-once",
              "mode": "enable", "lease_seconds": 120, "min_health": 35}
    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect(env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            for invalid in ({**CONFIG, "max_hits": 0}, {**CONFIG, "max_hits": 11}, {**CONFIG, "max_hits": 2.0},
                            {**CONFIG, "stamina_reserve": 271}, {**CONFIG, "unknown": True}, {"max_hits": 1}):
                assert (await client.call_tool("mine_survival", {**action, "shell_pickaxe": invalid})).isError
            for mode, extra in [("renew", {"lease_seconds": 120}), ("disable", {}),
                                ("defend_ladder", {"target": tile(82, 0, 0), "visit_id": "abc",
                                                   "target_id": "def", "destination_level": 83})]:
                assert (await client.call_tool("mine_survival", {
                    "mode": mode, **extra, "operation_id": "invalid", "session_id": "mine-session",
                    "control_epoch": 0, "shell_pickaxe": CONFIG,
                })).isError
            configured = echo not in {"unexpected", "legacy"}
            reply = await client.call_tool("mine_survival", {**action, **({"shell_pickaxe": CONFIG} if configured else {})})
            assert reply.isError == (echo not in {"correct", "legacy"})
            assert reply.structuredContent["reason"] == (
                "mine_survival_enabled" if echo in {"correct", "legacy"} else "shell_pickaxe_configuration_unverified"
            )
    assert len(requests) == 1
    assert requests[0]["action_args"] == {
        "mode": "enable", "lease_seconds": 120, "min_health": 35,
        **({"shell_pickaxe": CONFIG} if configured else {}),
    }


def world_at_shell_floor():
    world = DescentWorld()
    world.reenter(82)
    world.state["mine_survival"].update(min_health=35, shell_pickaxe=native_authorization())
    return world


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [False, True])
async def test_last_native_shell_hit_counts_once_after_reconnect_and_is_not_mine_income(tmp_path, disconnect):
    world = world_at_shell_floor()
    state = world.state
    state["mining"]["nodes"][0]["remaining_durability"] = 5
    state["player"]["energy"] = 16
    native = world.call

    async def call(tool, args):
        result = await native(tool, args)
        if tool == "mine_node":
            shell = state["mine_survival"]["shell_pickaxe"]
            shell.update(hits_used=2, strikes=[strike(), strike(2, cost=0, before=10)])
            state["player"]["energy"] = 10
            if disconnect:
                world.lose_observation = True
        return result

    world.call = call
    journal = tmp_path / "shell.sqlite"
    initial = deepcopy(state["inventory"])
    loop = host(world, journal, SHELL_LIMITS)
    result = await loop.run(GOALS)
    if disconnect:
        assert result["reason"] == "disconnected"
        assert len(world.writes) == 1
        loop = host(world, journal, SHELL_LIMITS)
        result = await loop.run(GOALS)
    assert result["status"] == "completed", result
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
    assert world.writes[0][2]["max_hits"] == 2
    assert state["inventory"] == initial
    assert state["mine_survival"]["shell_pickaxe"]["hits_used"] == 2
    assert _ledger(state, loop.records(), {"limits": SHELL_LIMITS.document()})[:2] == (2, 4)
    assert (await host(world, journal, SHELL_LIMITS).run(GOALS))["status"] == "completed"
    assert len(world.writes) == 2


@pytest.mark.anyio
async def test_regular_mining_cannot_borrow_reserved_shell_hits(tmp_path):
    world = world_at_shell_floor()
    world.state["mining"]["nodes"][0]["remaining_durability"] = 9
    world.state["mining"]["nodes"].pop()
    result = await host(world, tmp_path / "shell.sqlite", SHELL_LIMITS).run(GOALS)
    assert result["reason"] == "mine_descent_hit_budget"
    assert not world.writes
    with pytest.raises(ValueError, match="shell pickaxe limits"):
        make_mine_descent_policy(world.call, replace(SHELL_LIMITS, max_hits=1))
    with pytest.raises(ValueError, match="shell pickaxe limits"):
        make_mine_descent_policy(world.call, replace(SHELL_LIMITS, stamina_reserve=11))


@pytest.mark.anyio
async def test_default_host_refuses_a_native_authorization_it_did_not_reserve(tmp_path):
    world = world_at_shell_floor()
    result = await host(world, tmp_path / "legacy.sqlite", replace(SHELL_LIMITS, shell_pickaxe=None)).run(GOALS)
    assert result["reason"] == "mine_descent_shell_pickaxe_not_authorized"
    assert not world.writes


@pytest.mark.anyio
async def test_new_enable_cannot_replace_the_journal_authorization_before_the_first_strike(tmp_path):
    world = world_at_shell_floor()
    native = world.call
    observations = 0

    async def call(tool, args):
        nonlocal observations
        if tool == "observe":
            observations += 1
            if observations == 2:
                raise ConnectionError("lost the preflight frame")
        return await native(tool, args)

    world.call = call
    journal = tmp_path / "shell.sqlite"
    assert (await host(world, journal, SHELL_LIMITS).run(GOALS))["reason"] == "disconnected"
    assert not world.writes
    world.state["mine_survival"]["shell_pickaxe"]["authorization_id"] = "b" * 32
    restarted = await host(world, journal, SHELL_LIMITS).run(GOALS)
    assert restarted["reason"] == "mine_descent_shell_pickaxe_unverified"
    assert not world.writes


@pytest.mark.parametrize("case", [
    "duplicate", "duplicate_target", "wrong_visit", "future_epoch", "missing", "changed_auth", "changed_config", "lost_history",
    "stale_history", "unknown", "below_reserve", "cost_mismatch", "cost_next_float32",
    "shell_delta", "exhaustion_overrun",
])
def test_incomplete_native_shell_evidence_is_fenced(case):
    before = world_at_shell_floor().state
    before["seq"] = 3
    after = deepcopy(before)
    after["seq"] = 4
    shell = after["mine_survival"]["shell_pickaxe"]
    event = strike()
    shell.update(hits_used=1, strikes=[event])
    if case == "duplicate":
        shell.update(hits_used=2, strikes=[event, event.copy()])
    if case == "duplicate_target":
        shell.update(hits_used=2, strikes=[event, {**strike(2), "target_id": event["target_id"]}])
    if case == "wrong_visit":
        event["visit_id"] = "unobserved-floor"
    if case == "future_epoch":
        event["control_epoch"] = 1
    if case == "missing":
        shell["strikes"] = []
    if case == "changed_auth":
        shell["authorization_id"] = "b" * 32
    if case == "changed_config":
        shell["max_hits"] += 1
    if case == "lost_history":
        before["mine_survival"]["shell_pickaxe"].update(hits_used=2, strikes=[event, strike(2)])
    if case == "stale_history":
        after["seq"] = before["seq"]
    if case == "unknown":
        event.update(status="unknown", reason="shell_pickaxe_effect_unverified")
    if case == "below_reserve":
        event.update(stamina_before=11, stamina_after=9)
    if case == "cost_mismatch":
        event["stamina_cost"] = 0
    if case == "cost_next_float32":
        event["stamina_before"] = 12.000001
        event["stamina_after"] = 10.0  # one float32 step below the expected 10.000001
    if case == "shell_delta":
        event["shell_after"] = 1
    if case == "exhaustion_overrun":
        shell.update(hits_used=3, strikes=[event, strike(2), strike(3)])
    with pytest.raises(SeasonPaused, match="mine_descent_shell_pickaxe_unverified"):
        shell_pickaxe_hits(after, CONFIG, before)


def test_supervised_renewal_preserves_native_shell_authorization_and_spent_hits():
    before = world_at_shell_floor().state
    watch = before["mine_survival"]
    watch["remaining_ms"] = 24_000
    watch["shell_pickaxe"].update(hits_used=1, strikes=[strike()])
    args = {"operation_id": "renew-once", "control_epoch": 0, "session_id": before["session_id"],
            "mode": "renew", "lease_seconds": 120}
    receipt = {**args, "status": "succeeded", "reason": "mine_survival_renewed", "backend": "live", "schema": 1,
               "position": tile(82, 0, 0), "after": {**deepcopy(watch), "remaining_ms": 120_000}}
    after = {**deepcopy(before), "seq": before["seq"] + 1, "mine_survival": deepcopy(receipt["after"])}
    ceiling = _renewal_ceiling(before, args, receipt)
    assert ceiling == 120_000
    _check_protection(after, SHELL_LIMITS, before, renewal_ceiling=ceiling)
    receipt["after"]["shell_pickaxe"].update(hits_used=0, strikes=[])
    with pytest.raises(SeasonPaused, match="mine_supervisor_renewal_unverified"):
        _renewal_ceiling(before, args, receipt)
    after["mine_survival"]["shell_pickaxe"]["authorization_id"] = "b" * 32
    with pytest.raises(SeasonPaused, match="mine_descent_shell_pickaxe_unverified"):
        _check_protection(after, SHELL_LIMITS, before, renewal_ceiling=ceiling)


@pytest.mark.anyio
async def test_native_shell_hit_and_interrupted_mining_settle_in_the_same_call(tmp_path):
    world = world_at_shell_floor()
    state = world.state
    state["control_epoch"] = 2
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, recovered_epoch=2, interrupted_operation_id=None, reason=None)
    native = world.call
    original = None
    polls = 0

    async def call(tool, args):
        nonlocal original, polls
        if tool == "observe":
            if original is not None:
                polls += 1
                if polls == 1:
                    event = strike(epoch=3, before=270)
                    watch["shell_pickaxe"].update(hits_used=1, strikes=[event])
                    watch["remaining_ms"] -= 100
                    state["player"]["energy"] = 268
                if polls == 3:
                    state["control_epoch"] = 4
                    watch.update(state="watching", reason=None, recovered_epoch=4, remaining_ms=58_000)
            return await native(tool, args)
        if original is not None:
            assert args["operation_id"] != original and args["control_epoch"] == 4
            return await native(tool, args)
        assert tool == "mine_node"
        original = args["operation_id"]
        world.writes.append((82, tool, deepcopy(args)))
        state["control_epoch"] = 3
        watch.update(state="defending", reason="native_shell_pickaxe_requested", interrupted_operation_id=original)
        before = {"floor": 82, "visit_id": args["visit_id"], "target_id": args["target_id"], "hits": 0,
                  "position": tile(82, 0, 0), "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": [],
                  "node_present": True}
        return {**{key: args[key] for key in ("session_id", "control_epoch", "operation_id", "target")},
                "status": "unknown", "reason": "mine_survival_interrupted", "before": before,
                "after": {**before, "node_strike": "not_invoked"}}

    world.call = call
    loop = host(world, tmp_path / "inline.sqlite", SHELL_LIMITS)
    assert (await loop.run(GOALS))["status"] == "completed"
    entries = [row for row in loop.records() if row["operation_id"] == original]
    assert sum(row["status"] == "intent" for row in entries) == 1
    assert [row["evidence"]["reason"] for row in entries if row["status"] == "deferred"] == ["mine_descent_cancelled_no_hit"]
    assert _ledger(state, loop.records(), {"limits": SHELL_LIMITS.document()})[:2] == (3, 2)
