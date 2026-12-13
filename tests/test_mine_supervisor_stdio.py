"""Crash a real MCP stdio child while keeping synthetic game and journal state."""

import asyncio
import json
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from mcp import StdioServerParameters, types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from stardew_agent import season_mine_supervisor as supervisor

from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, tile


def recorded(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def fixture_parameters(root, fault):
    server = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).resolve()), str(root), fault],
        env={"STARDEW_MCP_CONTROL_OWNER": "1" * 32},
    )
    return server, root / "mine.sqlite"


async def serve_fixture(root, fault):
    server = Server("synthetic-mine-supervisor")
    trace = root / "calls.jsonl"
    snapshot = root / "game.json"
    journal = root / "mine.sqlite"
    generation = 1 + sum(row[0] == "start" for row in recorded(trace))
    world = DescentWorld()
    world.reenter(83 if fault.startswith("ladder_") else 82)
    world.state["mine_survival"].update(min_health=35, clearance_supported=True, reason=None,
                                       recovered_epoch=None, interrupted_operation_id=None)
    if snapshot.exists():
        world.state = json.loads(snapshot.read_text())
    if generation == 2:
        if fault == "takeover":
            world.state["control_epoch"] += 1
            world.state["mine_survival"].update(enabled=False, reason="player_takeover")
        if fault == "expired":
            world.state["mine_survival"].update(remaining_ms=0)
        if fault == "changed_lease":
            world.state["mine_survival"]["remaining_ms"] += 1
        if fault == "changed_food":
            world.state["mine_survival"]["food"] = {"food_stamina_threshold": 8}
        if fault == "changed_visit":
            world.state["mining"]["visit_id"] = "unexpected-visit"
        if fault == "changed_session":
            world.state["session_id"] = "another-session"
        if fault == "changed_save":
            world.state["save_key"] = "another-save"
        if fault == "changed_farmer":
            world.state["player"]["farmer_id"] = "another-farmer"
        if fault == "changed_date":
            world.state["game_date"] = "Spring 2, Year 1"

    def note(*row):
        with trace.open("a") as stream:
            stream.write(json.dumps(row) + "\n")

    note("start", generation, os.getpid())

    @server.list_tools()
    async def tools():
        return [types.Tool(name=name, inputSchema={"type": "object"})
                for name in ("observe", "mine_node", "mine_transition")]

    reads = 0

    def journal_status():
        with closing(sqlite3.connect(journal)) as db:
            record = db.execute("SELECT record FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
        return json.loads(record[0])["status"] if record else None

    @server.call_tool()
    async def call(tool, args):
        nonlocal reads
        note(tool, generation, args.get("operation_id"))
        if tool == "observe":
            reads += 1
            if fault == "gate" and reads == 1:
                (root / "reading").touch()
                while not (root / "release").exists():
                    await asyncio.sleep(0.01)
            if fault == "always_read" or fault == "stalled" and reads == 2:
                os._exit(21)
            if generation == 1 and (
                fault == "read" or (fault == "recorded_after" and journal_status() == "observed")
                or ((fault.startswith("ladder_") or fault in {
                    "receipt", "budget", "takeover", "expired", "changed_lease", "changed_food",
                    "changed_visit", "changed_session", "changed_save", "changed_farmer", "changed_date",
                }) and journal_status() == "receipt")
            ):
                os._exit(21)
            if generation == 2 and fault == "ladder_fight" and reads == 3:
                world.state["control_epoch"] = 2
                world.state["mining"]["monsters"] = []
                world.state["mine_survival"].update(state="watching", reason=None, recovered_epoch=2,
                                                   remaining_ms=58_000)
        elif generation == 1 and fault == "intent":
            assert journal_status() == "intent"
            os._exit(22)
        reply = await world.call(tool, args)
        if tool == "mine_transition" and fault.startswith("ladder_fight"):
            reply["before"]["position"] = tile(83, 0, 0)
            reply["after"].update(position=tile(84, 0, 0),
                                  target_id="incorrect-target" if fault == "ladder_fight_bad" else args["target_id"])
            world.state["control_epoch"] = 2 if fault == "ladder_fight_uncaptured" else 1
            world.state["mine_survival"].update(state="defending", reason="approaching_threat", remaining_ms=59_000)
            world.state["mining"]["monsters"] = [{"id": "bat", "health": 80, "target": tile(84, 3, 0)}]
            if fault == "ladder_fight_uncaptured":
                world.state["mine_survival"].update(state="watching", reason=None, recovered_epoch=2)
                world.state["mining"]["monsters"] = []
        snapshot.write_text(json.dumps(world.state))
        if (fault.startswith("ladder_fight") or fault in {"ladder_live", "ladder_non_native"}) and tool == "observe":
            reply.update(backend="live", capabilities={"bridge_build": "fixture"})
        if tool != "observe":
            note("effect", generation, args["operation_id"])
            if fault == "ladder_live" or fault.startswith("ladder_fight"):
                reply.update(backend="live", schema=1)
            if generation == 1 and fault == "lost_receipt":
                os._exit(23)
            if fault == "ladder_bad":
                reply["after"]["visit_id"] = "forged-visit"
        return reply

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


@pytest.fixture
def waits(monkeypatch):
    delays = []

    async def sleep(seconds):
        delays.append(seconds)
        await asyncio.sleep(0)

    monkeypatch.setattr(supervisor, "sleep", sleep)
    return delays


async def run(root, fault, *, max_actions=20):
    server, journal = fixture_parameters(root, fault)
    start = 83 if fault.startswith("ladder_") else 82
    limits = replace(LIMITS, start_floor=start, finish_floor=start + 1, max_actions=max_actions)
    return await supervisor.supervise_mine_descent(
        server, journal, GOALS, limits, run_id="synthetic-descent",
        mode="live" if fault.startswith("ladder_fight") or fault in {"ladder_live", "ladder_non_native"} else "synthetic",
        observe_interval=0,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("fault,reason,count", [
    ("read", None, 2),
    ("intent", "mine_supervisor_receipt_missing", 0),
    ("lost_receipt", "mine_supervisor_receipt_missing", 1),
    ("receipt", None, 2),
    ("recorded_after", None, 2),
    ("budget", "mine_descent_action_budget", 1),
    ("ladder_ok", None, 1),
    ("ladder_bad", "mine_supervisor_visit_changed", 1),
    ("ladder_live", None, 1),
    ("ladder_non_native", "mine_supervisor_visit_changed", 1),
    ("ladder_fight", None, 1),
    ("ladder_fight_bad", "mine_supervisor_visit_changed", 1),
    ("ladder_fight_uncaptured", "mine_supervisor_visit_changed", 1),
    ("takeover", "mine_supervisor_control_released", 1),
    ("expired", "mine_supervisor_lease_unverified", 1),
    ("changed_lease", "mine_supervisor_lease_changed", 1),
    ("changed_food", "mine_supervisor_lease_changed", 1),
    ("changed_visit", "mine_supervisor_visit_changed", 1),
    ("changed_session", "session_changed", 1),
    ("changed_save", "save_mismatch", 1),
    ("changed_farmer", "save_mismatch", 1),
    ("changed_date", "date_mismatch", 1),
])
async def test_restart_real_stdio_child_at_each_journal_boundary(tmp_path, waits, fault, reason, count):
    result = await run(tmp_path, fault, max_actions=1 if fault == "budget" else 20)
    assert result["status"] == ("paused" if reason else "completed"), result
    assert result.get("reason") == reason, result
    calls = recorded(tmp_path / "calls.jsonl")
    assert waits == [1]
    pids = [pid for tool, _, pid in calls if tool == "start"]
    assert len(pids) == len(set(pids)) == 2
    if os.name == "posix":
        for pid in pids:
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
    effects = [operation for tool, _, operation in calls if tool == "effect"]
    assert len(effects) == len(set(effects)) == count
    sent = [operation for tool, _, operation in calls if tool in {"mine_node", "mine_transition"}]
    assert len(sent) == len(set(sent))
    restarted = [tool for tool, generation, _ in calls if generation == 2]
    assert restarted[:2] == ["start", "observe"]
    if reason:
        assert set(restarted) <= {"start", "observe"}
    if fault == "ladder_fight":
        rows = supervisor._journal_records(tmp_path / "mine.sqlite")
        observed = [row["evidence"] for row in rows if row["status"] == "observed"]
        assert len(observed) == 1 and observed[0]["verified_by"] == "mine_arrival_before_defense"
        assert observed[0]["after"]["control_epoch"] == 1
        assert rows[-1]["evidence"]["after"]["control_epoch"] == 2
    if not reason:
        assert (await run(tmp_path, fault))["status"] == "completed"
        assert recorded(tmp_path / "calls.jsonl") == calls


@pytest.mark.anyio
@pytest.mark.parametrize("fault,reason,delays", [
    ("always_read", "mine_supervisor_retry_exhausted", [1, 2, 4]),
    ("stalled", "mine_supervisor_no_progress", [1]),
])
async def test_reconnect_cap_and_no_progress_persist_on_new_invocation(tmp_path, waits, fault, reason, delays):
    assert (await run(tmp_path, fault))["reason"] == reason
    trace = tmp_path / "calls.jsonl"
    calls = recorded(trace)
    assert sum(tool == "start" for tool, _, _ in calls) == len(delays) + 1
    assert waits == delays
    assert (await run(tmp_path, fault))["reason"] == reason
    assert recorded(trace) == calls and waits == delays


@pytest.mark.anyio
@pytest.mark.parametrize("locked", ["mine.sqlite", "mine.sqlite.supervisor-lock"])
async def test_active_journal_writer_prevents_spawn(tmp_path, locked):
    with closing(sqlite3.connect(tmp_path / locked)) as db:
        db.execute("BEGIN IMMEDIATE")
        assert (await run(tmp_path, "read"))["reason"] == "mine_supervisor_journal_busy"
    assert not (tmp_path / "calls.jsonl").exists()


@pytest.mark.anyio
async def test_previous_process_without_confirmed_shutdown_blocks_new_child(tmp_path, waits):
    assert (await run(tmp_path, "always_read"))["reason"] == "mine_supervisor_retry_exhausted"
    trace = recorded(tmp_path / "calls.jsonl")
    with closing(sqlite3.connect(tmp_path / "mine.sqlite.supervisor")) as db, db:
        db.execute("UPDATE supervision SET active = 1")
    assert (await run(tmp_path, "always_read"))["reason"] == "mine_supervisor_previous_process_unverified"
    assert recorded(tmp_path / "calls.jsonl") == trace


@pytest.mark.anyio
async def test_two_foreground_calls_never_spawn_concurrent_children(tmp_path):
    first = asyncio.create_task(run(tmp_path, "gate"))
    try:
        async with asyncio.timeout(10):
            while not (tmp_path / "reading").exists():
                await asyncio.sleep(0.01)
        assert (await run(tmp_path, "gate"))["reason"] == "mine_supervisor_journal_busy"
    finally:
        (tmp_path / "release").touch()
        result = await first
    assert result["status"] == "completed"
    assert sum(tool == "start" for tool, _, _ in recorded(tmp_path / "calls.jsonl")) == 1


@pytest.mark.anyio
async def test_wrong_connection_cannot_replace_persisted_owner(tmp_path, waits):
    assert (await run(tmp_path, "always_read"))["reason"] == "mine_supervisor_retry_exhausted"
    trace = recorded(tmp_path / "calls.jsonl")
    server, journal = fixture_parameters(tmp_path, "always_read")
    server.env["STARDEW_MCP_CONTROL_OWNER"] = "2" * 32
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_actions=20)
    result = await supervisor.supervise_mine_descent(
        server, journal, GOALS, limits, run_id="synthetic-descent", mode="synthetic",
    )
    assert result["reason"] == "mine_supervisor_task_changed"
    assert recorded(tmp_path / "calls.jsonl") == trace
    assert "1" * 32 not in (tmp_path / "mine.sqlite.supervisor").read_bytes().decode(errors="ignore")


if __name__ == "__main__":
    asyncio.run(serve_fixture(Path(sys.argv[1]), sys.argv[2]))
