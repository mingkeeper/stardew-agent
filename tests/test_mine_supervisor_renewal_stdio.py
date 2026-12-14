"""Exercise explicit mine lease renewals over isolated MCP stdio subprocesses."""

import asyncio
import json
import os
import sqlite3
import sys
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
from mcp import StdioServerParameters, types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from stardew_agent import season_mine_supervisor as supervisor
from test_mcp_server import anyio_backend
from test_mine_supervisor_stdio import recorded, waits
from test_season_mine_descent import DescentWorld, stack, tile
from test_season_mine_long_budget import FortyFloors, GOALS, LIMITS


class LadderFloors(FortyFloors):
    def reenter(self, floor):
        super().reenter(floor)
        self.state["mining"]["nodes"] = []
        self.state["pickups"] = []


async def serve_fixture(root, fault):
    server = Server("synthetic-mine-lease")
    snapshot = root / "game.json"
    trace = root / "calls.jsonl"
    generation = 1 + sum(row[0] == "start" for row in recorded(trace))
    world = LadderFloors()
    if snapshot.exists():
        world.state = json.loads(snapshot.read_text())
    else:
        world.state["mine_survival"].update(
            remaining_ms=28_000 if fault in {"disconnect", "budget", "pending_mine"} else 25_000, reason=None,
            min_health=35, clearance_supported=True, interrupted_operation_id=None, recovered_epoch=None,
            food={"food_allowlist": [{"item_id": "(O)424", "reserve": 2}], "food_stamina_threshold": 10},
        )
        if fault.startswith("defense_"):
            world.state["mine_survival"]["food"]["consumption"] = []
            world.state["inventory"]["items"].append(stack("(O)424", 3, slot=3))
    watch = world.state["mine_survival"]

    def note(tool, args=None):
        with trace.open("a") as stream:
            stream.write(json.dumps([tool, generation, args]) + "\n")

    def persist():
        snapshot.write_text(json.dumps(world.state))

    note("start")

    @server.list_tools()
    async def tools():
        return [types.Tool(name=name, inputSchema={"type": "object"})
                for name in ("observe", "mine_survival", "mine_transition")]

    renewed = False
    reads = 0

    @server.call_tool()
    async def call(tool, args):
        nonlocal renewed, reads
        note(tool, args)
        if tool == "observe":
            reads += 1
            if generation == 2 and fault.startswith("defense_") and not renewed:
                food = watch["food"]
                if reads == 1:
                    world.state["control_epoch"] = 1
                    watch.update(state="defending", reason="approaching_threat", remaining_ms=24_000)
                    if fault == "defense_missing":
                        world.state["control_epoch"] = 2
                        watch.update(state="watching", reason=None, recovered_epoch=2)
                    if fault == "defense_seq_gap":
                        world.state["seq"] += 1
                    if fault in {"defense_food", "defense_bad_food"}:
                        food["pending"] = {
                            "id": "serving", "session_id": world.state["session_id"], "visit_id": world.state["mining"]["visit_id"],
                            "farmer_id": world.state["player"]["farmer_id"], "control_epoch": 1, "slot": 3,
                            "item_id": "(O)424", "quality": 0, "slot_before": 3, "inventory_before": 3,
                            "slot_after": None, "inventory_after": None, "status": "pending", "debit_verified": False,
                            "health_before": 40, "trigger": "health",
                        }
                elif fault != "defense_stalled":
                    if fault == "defense_lost_while_waiting":
                        os._exit(24)
                    world.state["control_epoch"] = 2
                    watch.update(state="watching", reason=None, recovered_epoch=2, remaining_ms=23_000)
                    if fault == "defense_takeover":
                        watch.update(enabled=False, state="disabled", reason="player_takeover")
                    if fault == "defense_expired":
                        watch.update(enabled=False, state="disabled", remaining_ms=0)
                    if fault in {"defense_food", "defense_bad_food"}:
                        food["consumption"] = [{
                            **food["pending"], "status": "succeeded", "reason": "food_consumed", "quantity": 1,
                            "slot_after": 2, "inventory_after": 2, "health_after": 100,
                            "debit_verified": fault == "defense_food",
                        }]
                        food["pending"] = None
                        world.state["inventory"]["items"][-1]["quantity"] = 2
            if renewed and fault == "defense_lost_after_receipt":
                os._exit(25)
            if fault == "disconnect" and (generation == 1 or renewed):
                os._exit(21)
            if generation == 2 and fault == "expired":
                watch.update(enabled=False, remaining_ms=0, state="disabled", reason="mine_survival_lease_expired")
            if generation == 2 and fault == "takeover":
                world.state["control_epoch"] += 1
            if generation == 2 and fault == "unproved_growth":
                watch["remaining_ms"] = 120_000
            if renewed and fault == "post_epoch":
                world.state["control_epoch"] += 1
            if renewed and fault == "post_food":
                watch["food"]["food_allowlist"][0]["reserve"] += 1
            if renewed and fault == "post_lease":
                watch["remaining_ms"] += 1_000
            reply = await DescentWorld.call(world, tool, args)
            persist()
            return {**reply, "backend": "live", "capabilities": {"bridge_build": "fixture"}}
        if tool == "mine_survival":
            assert args["mode"] == "renew" and args["lease_seconds"] == 120
            assert (args["session_id"], args["control_epoch"]) == (world.state["session_id"], world.state["control_epoch"])
            assert 0 < watch["remaining_ms"] < 26_000
            renewed = True
            watch["remaining_ms"] = args["lease_seconds"] * 1000
            persist()
            if fault == "lost_renewal_receipt":
                os._exit(22)
            reply = {
                "backend": "live", "schema": 1, "operation_id": args["operation_id"],
                "session_id": args["session_id"], "control_epoch": args["control_epoch"],
                "status": "succeeded", "reason": "mine_survival_renewed",
                "position": tile(world.state["mining"]["floor"], 0, 0), "after": deepcopy(watch),
            }
            if fault == "wrong_operation":
                reply["operation_id"] = "another-renew-request"
            if fault == "wrong_session":
                reply["session_id"] = "another-session"
            if fault == "missing_native":
                del reply["schema"]
            if fault == "unknown_renewal_receipt":
                reply["status"] = "unknown"
            return reply
        if fault == "pending_mine":
            os._exit(23)
        reply = await DescentWorld.call(world, tool, args)
        watch["remaining_ms"] -= 1_000
        persist()
        return reply

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


async def run(root, fault, *, renew=None, budget=40, owner="1" * 32):
    server = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).resolve()), str(root), fault],
        env={"STARDEW_MCP_CONTROL_OWNER": owner},
    )
    return await supervisor.supervise_mine_descent(
        server, root / "mine.sqlite", GOALS, replace(LIMITS, max_actions=budget), run_id="lease-descent",
        observe_interval=0, renew_lease_seconds=renew,
    )


def calls(root, name):
    return [(generation, args) for tool, generation, args in recorded(root / "calls.jsonl") if tool == name]


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [
    "defense_normal", "defense_food", "defense_lost_after_receipt", "defense_missing", "defense_seq_gap",
    "defense_stalled", "defense_takeover", "defense_expired", "defense_bad_food", "defense_lost_while_waiting",
])
async def test_lease_short_during_natural_defense_requires_its_own_continuous_reads(tmp_path, waits, fault):
    assert (await run(tmp_path, fault))["reason"] == "mine_survival_lease_short"
    journal = tmp_path / "mine.sqlite"
    prefix = supervisor._journal_records(journal)
    result = await run(tmp_path, fault, renew=120)
    rows = supervisor._journal_records(journal)
    assert rows[:len(prefix)] == prefix
    renewals = calls(tmp_path, "mine_survival")
    if fault in {"defense_normal", "defense_food", "defense_lost_after_receipt"}:
        assert result["status"] == "completed", result
        (_, renewed), = renewals
        assert renewed["control_epoch"] == 2
        intent, = [row["evidence"] for row in rows if row["evidence"].get("reason") == "mine_supervisor_renewal_intent"]
        active, = intent["defense_observations"]
        assert active["control_epoch"] == 1 and active["seq"] + 1 == intent["before"]["seq"]
        anchor, = [row["evidence"] for row in rows if row["evidence"].get("verified_by") == "native_mine_lease_renewal"]
        assert renewed["operation_id"] == anchor["receipt"]["operation_id"]
        if fault == "defense_food":
            assert anchor["before"]["inventory"]["items"][-1]["quantity"] == 2
        assert (await run(tmp_path, fault, renew=120))["status"] == "completed"
        assert calls(tmp_path, "mine_survival") == renewals
    else:
        assert result["status"] == "paused" and not renewals
        assert not any(row["evidence"].get("reason") == "mine_supervisor_renewal_intent" for row in rows)


@pytest.mark.anyio
@pytest.mark.parametrize("fault,budget", [("disconnect", 40), ("budget", 4)])
async def test_lease_short_renewal_keeps_long_mine_budget_and_survives_stdio_break(tmp_path, waits, fault, budget):
    first = await run(tmp_path, fault, budget=budget)
    assert first["reason"] == "mine_survival_lease_short", first
    journal = tmp_path / "mine.sqlite"
    prefix = supervisor._journal_records(journal)
    before_count = len(calls(tmp_path, "mine_transition"))
    assert 0 < before_count < budget
    assert not calls(tmp_path, "mine_survival")
    if fault == "disconnect":
        assert waits == [1]
    result = await run(tmp_path, fault, renew=120, budget=budget)
    if fault == "disconnect":
        assert result["status"] == "completed", result
        # The first read-only outage already consumed a reconnect opportunity.
        assert waits == [1, 2]
    else:
        assert result["reason"] == "mine_descent_action_budget", result
        assert waits == []
    renewals = calls(tmp_path, "mine_survival")
    mining = calls(tmp_path, "mine_transition")
    assert len(renewals) == 1 and len({args["operation_id"] for _, args in renewals + mining}) == budget + 1
    assert [args["destination_level"] for _, args in mining] == list(range(81, 81 + budget))
    if fault == "disconnect":
        assert before_count < sum(generation > renewals[0][0] for generation, _ in mining)
    rows = supervisor._journal_records(journal)
    assert rows[:len(prefix)] == prefix
    anchor, = [row["evidence"] for row in rows if row["evidence"].get("verified_by") == "native_mine_lease_renewal"]
    assert anchor["before"]["mine_survival"]["remaining_ms"] < 26_000
    assert anchor["after"]["mine_survival"]["remaining_ms"] == 120_000
    assert anchor["receipt"]["operation_id"] == renewals[0][1]["operation_id"]
    assert len([row for row in rows if row["status"] == "intent"]) == budget
    with closing(sqlite3.connect(tmp_path / "mine.sqlite.supervisor")) as db:
        assert db.execute("SELECT attempts FROM supervision").fetchone() == (len(waits),)
    repeated = await run(tmp_path, fault, renew=120, budget=budget)
    assert repeated.get("reason") == (None if fault == "disconnect" else "mine_supervisor_renewal_not_authorized")
    assert calls(tmp_path, "mine_survival") == renewals
    assert calls(tmp_path, "mine_transition") == mining


@pytest.mark.anyio
@pytest.mark.parametrize("fault,reason,submitted", [
    ("expired", "mine_supervisor_lease_unverified", False),
    ("takeover", "control_changed", False),
    ("unproved_growth", "mine_supervisor_lease_changed", False),
    ("wrong_operation", "mine_supervisor_renewal_unverified", True),
    ("wrong_session", "mine_supervisor_renewal_unverified", True),
    ("missing_native", "mine_supervisor_renewal_unverified", True),
    ("post_lease", "mine_supervisor_lease_changed", True),
    ("post_food", "mine_supervisor_lease_changed", True),
    ("post_epoch", "mine_supervisor_renewal_unverified", True),
    ("lost_renewal_receipt", "mine_supervisor_renewal_unverified", True),
    ("unknown_renewal_receipt", "mine_supervisor_renewal_unverified", True),
])
async def test_unbound_lease_is_never_adopted_or_replayed(tmp_path, waits, fault, reason, submitted):
    assert (await run(tmp_path, fault))["reason"] == "mine_survival_lease_short"
    assert (await run(tmp_path, fault, renew=120))["reason"] == reason
    assert len(calls(tmp_path, "mine_survival")) == int(submitted)
    assert not calls(tmp_path, "mine_transition")
    rows = supervisor._journal_records(tmp_path / "mine.sqlite")
    assert not any(row["evidence"].get("verified_by") == "native_mine_lease_renewal" for row in rows)
    if submitted:
        assert sum(row["evidence"].get("reason") == "mine_supervisor_renewal_intent" for row in rows) == 1
        await run(tmp_path, fault, renew=120)
        assert len(calls(tmp_path, "mine_survival")) == 1
    assert waits == ([1] if fault == "lost_renewal_receipt" else [])


@pytest.mark.anyio
async def test_normal_countdown_and_unproved_lease_increase(tmp_path):
    assert (await run(tmp_path, "normal"))["reason"] == "mine_survival_lease_short"
    snapshot = tmp_path / "game.json"
    for remaining, reason in [(24_000, "mine_survival_lease_short"), (120_000, "mine_supervisor_lease_changed")]:
        state = json.loads(snapshot.read_text())
        state["mine_survival"]["remaining_ms"] = remaining
        snapshot.write_text(json.dumps(state))
        assert (await run(tmp_path, "normal"))["reason"] == reason
    assert not calls(tmp_path, "mine_survival")


@pytest.mark.anyio
async def test_renewal_requires_a_lease_short_pause_no_pending_mine_write_and_original_binding(tmp_path, waits):
    assert (await run(tmp_path, "pending_mine", renew=120))["reason"] == "mine_supervisor_renewal_not_authorized"
    assert (await run(tmp_path, "pending_mine"))["reason"] == "mine_supervisor_receipt_missing"
    assert (await run(tmp_path, "pending_mine", renew=120))["reason"] == "mine_supervisor_receipt_missing"
    before = recorded(tmp_path / "calls.jsonl")
    assert (await run(tmp_path, "pending_mine", renew=120, owner="2" * 32))["reason"] == "mine_supervisor_task_changed"
    assert recorded(tmp_path / "calls.jsonl") == before
    assert len(calls(tmp_path, "mine_transition")) == 1 and not calls(tmp_path, "mine_survival")


@pytest.mark.anyio
async def test_expired_while_recording_renewal_does_not_discard_the_no_send_evidence(tmp_path, monkeypatch):
    assert (await run(tmp_path, "normal"))["reason"] == "mine_survival_lease_short"
    samples = iter((0, 0, 25))
    monkeypatch.setattr(supervisor, "monotonic", lambda: next(samples))
    assert (await run(tmp_path, "normal", renew=120))["reason"] == "mine_supervisor_lease_unverified"
    assert not calls(tmp_path, "mine_survival")
    rows = supervisor._journal_records(tmp_path / "mine.sqlite")
    assert rows[-1]["evidence"]["reason"] == "mine_supervisor_renewal_not_sent"
    assert rows[-1]["operation_id"] == rows[-2]["operation_id"]


if __name__ == "__main__":
    asyncio.run(serve_fixture(Path(sys.argv[1]), sys.argv[2]))
