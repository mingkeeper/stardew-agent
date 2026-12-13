"""Foreground supervisor for a caller-authorized mine descent over MCP stdio."""

from asyncio import sleep
import json
import re
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from typing import Literal

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED

from .host_economy import _mapping, _number
from .season.contracts import SeasonPlan
from .season_loop import TRANSPORT_ERRORS, Data, SeasonPaused
from .season_mine_descent import (
    MineDescentLimits, MineDescentLoop, _SPECIAL_REWARDS, _ledger, _special_reward_claimed, make_mine_descent_policy,
)
from .season_mine_descent_evidence import mine_defense_phase, mine_ladder_arrived_during_defense
from .season_mine_materials import _site

_BACKOFF = (1, 2, 4)
_CONTROL_OWNER = "STARDEW_MCP_CONTROL_OWNER"


def _paused(reason: str, row: Data | None = None) -> Data:
    row = row or {}
    return {"status": "paused", "reason": reason, "game_date": row.get("game_date"),
            "operation_id": row.get("operation_id") if row.get("status") in {"intent", "receipt"} else None}


def _journal_records(journal: Path) -> list[Data]:
    if not journal.exists():
        return []
    with closing(sqlite3.connect(journal, timeout=0)) as db, db:
        # Test that the business journal accepts a writer before spawning a child.
        # The supervisor lock stays held while the loop opens its own transactions.
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT record FROM journal ORDER BY seq").fetchall()
    return [json.loads(record) for (record,) in rows]


def _checkpoint(records: list[Data]) -> Data | None:
    return next((row for row in reversed(records) if row["status"] != "paused"), None)


def _progress(records: list[Data]) -> int:
    # Pure reads and resume markers are not new evidence for a stuck checkpoint.
    return sum(row["status"] not in {"paused", "resumed"} for row in records)


def _check_task(records: list[Data], goals: SeasonPlan, run_id: str, mode: str, limits: MineDescentLimits) -> None:
    if not records:
        return
    opening = records[0]
    if (opening["status"] != "started" or opening["run_id"] != run_id or opening["mode"] != mode
            or opening["evidence"]["goals"] != goals.model_dump(mode="json")
            or opening["evidence"].get("objective", "ore") != limits.objective):
        raise SeasonPaused("mine_supervisor_task_changed")
    for row in records:
        if row["status"] != "intent":
            continue
        saved = _mapping(_mapping(row["metadata"].get("mine_descent")).get("limits"))
        if {"objective": "ore", **saved} != asdict(limits):
            raise SeasonPaused("mine_supervisor_task_changed")


def _pending(records: list[Data], checkpoint: Data | None) -> tuple[Data | None, Data | None]:
    if checkpoint is None or checkpoint["status"] not in {"intent", "receipt"}:
        return None, None
    intent = next(row for row in reversed(records) if row["status"] == "intent"
                  and row["operation_id"] == checkpoint["operation_id"])
    return intent, checkpoint["evidence"].get("receipt")


def _landing_matches(intent: Data, receipt: Data, current: Data) -> bool:
    plan = intent["evidence"]
    args, before = plan["arguments"], plan["before"]
    origin, visit = _site(before)
    destination, landed_visit = _site(current)
    native = _mapping(receipt.get("after"))
    return (plan["tool"] == "mine_transition"
            and (receipt.get("status"), receipt.get("reason")) == ("succeeded", "mine_arrived")
            and receipt.get("target") == args.get("target") and args.get("visit_id") == visit
            and all(receipt.get(key) == args.get(key) for key in ("operation_id", "session_id", "control_epoch"))
            and args.get("operation_id") == intent["operation_id"] and args.get("session_id") == current["session_id"]
            and args.get("control_epoch") == before["control_epoch"] == current["control_epoch"]
            and destination == origin + 1 == args.get("destination_level") == native.get("floor")
            and landed_visit != visit and landed_visit == native.get("visit_id"))


def _check_protection(current: Data, limits: MineDescentLimits, anchor: Data | None) -> None:
    watch = _mapping(current.get("mine_survival"))
    lease = _number(watch.get("remaining_ms"))
    if (watch.get("state") == "retreating"
            or watch.get("reason") in {"combat_stalled_exit_unreachable", "mine_exit_unreachable", "player_takeover"}):
        raise SeasonPaused("mine_supervisor_control_released")
    if (watch.get("enabled") is not True or not lease
            or (_number(watch.get("min_health")) or 0) < limits.min_health):
        raise SeasonPaused("mine_supervisor_lease_unverified")
    if anchor is not None:
        if anchor["session_id"] != current["session_id"]:
            raise SeasonPaused("session_changed")
        MineDescentLoop._guard(anchor, current, resume=True)
        old = _mapping(anchor.get("mine_survival"))
        old_food, food = (_mapping(snapshot.get("food")) for snapshot in (old, watch))
        if (lease > (_number(old.get("remaining_ms")) or 0) or watch.get("min_health") != old.get("min_health")
                or any(old_food.get(key) != food.get(key) for key in ("food_allowlist", "food_stamina_threshold"))):
            raise SeasonPaused("mine_supervisor_lease_changed")


def _check_observation(current: Data, checkpoint: Data | None, intent: Data | None, receipt: Data | None,
                       limits: MineDescentLimits, *, mode: str) -> bool:
    site = _site(current)
    if checkpoint is None:
        _check_protection(current, limits, None)
        if site[0] != limits.start_floor:
            raise SeasonPaused("mine_supervisor_visit_changed")
        return False
    anchor = intent["evidence"]["before"] if intent else checkpoint["evidence"]["after"]
    _check_protection(current, limits, anchor)
    if intent is not None and not receipt:
        raise SeasonPaused("mine_supervisor_receipt_missing")
    if site != _site(anchor):
        if intent is not None and receipt is not None:
            native = mode != "live" or (receipt.get("backend"), _number(receipt.get("schema"))) == ("live", 1)
            if native and mine_ladder_arrived_during_defense(intent, receipt, current):
                return True
            if native and _landing_matches(intent, receipt, current):
                return False
        raise SeasonPaused("mine_supervisor_visit_changed")
    if current["control_epoch"] != anchor["control_epoch"] and mine_defense_phase(anchor, current) is None:
        raise SeasonPaused("control_changed")
    return False


async def _mcp_request(awaitable):
    try:
        return await awaitable
    except McpError as error:
        if error.error.code == CONNECTION_CLOSED:
            raise ConnectionError("mine MCP connection closed") from error
        reason = "mine_supervisor_unresponsive" if error.error.code == 408 else "mine_supervisor_mcp_error"
        raise SeasonPaused(reason) from error


async def _attempt(server, journal, run_id, mode, limits, goals, records, checkpoint, observe_interval):
    entered = ready = False
    try:
        async with stdio_client(server) as (reader, writer):
            entered = True
            try:
                async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=35)) as client:
                    previous = opening_response = None
                    keep_arrival = False
                    try:
                        await _mcp_request(client.initialize())
                        intent, receipt = _pending(records, checkpoint)

                        async def call(tool, arguments):
                            nonlocal previous, opening_response, keep_arrival
                            if keep_arrival and tool == "observe" and not arguments:
                                # The existing finisher must see the exact +1 arrival frame
                                # that the read-only gate verified before combat can end.
                                keep_arrival = False
                                return opening_response
                            if intent and tool != "observe" and arguments.get("operation_id") == intent["operation_id"]:
                                raise SeasonPaused("mine_supervisor_pending_write")
                            if tool == "mine_survival" and arguments.get("mode") != "defend_ladder":
                                raise SeasonPaused("mine_supervisor_control_write")
                            response = await _mcp_request(client.call_tool(tool, arguments))
                            payload = _mapping(response.structuredContent)
                            frame = _mapping(payload.get("observation"))
                            if tool == "observe" and payload.get("ok") is True and frame:
                                if ready:
                                    _check_protection(frame, limits, previous)
                                    previous = frame
                                else:
                                    opening_response = response
                            return response

                        decide, fenced_call = make_mine_descent_policy(call, limits)
                        loop = MineDescentLoop(fenced_call, journal, run_id=run_id, mode=mode,
                                               decide=decide, observe_interval=observe_interval)
                        current = await loop._observe()
                        keep_arrival = _check_observation(current, checkpoint, intent, receipt, limits, mode=mode)
                        previous, ready = current, True
                        result = await loop.run(goals, resume_control=False)
                    except TRANSPORT_ERRORS:
                        result = _paused("disconnected", checkpoint)
                    except SeasonPaused as error:
                        result = _paused(str(error), checkpoint)
            except TRANSPORT_ERRORS:
                result = _paused("disconnected", checkpoint)
    except (OSError, ExceptionGroup) as error:
        # Only normal stdio teardown confirms the old child stopped. A missing
        # executable is a separate case where no child was created.
        absent = not entered and isinstance(error, FileNotFoundError)
        result = _paused("mine_supervisor_spawn_failed" if absent else "mine_supervisor_previous_process_unverified",
                         checkpoint)
        return result, absent, ready
    return result, True, ready


async def supervise_mine_descent(
    server: StdioServerParameters,
    journal: Path,
    goals: SeasonPlan | Mapping,
    limits: MineDescentLimits,
    *,
    run_id: str,
    mode: Literal["live", "synthetic"] = "live",
    observe_interval: float = 0.5,
) -> Data:
    """Run a single foreground job with the caller's existing mine authorization."""
    if mode not in {"live", "synthetic"}:
        raise ValueError("invalid mine supervisor mode")
    server = server.model_copy(deep=True)
    owner = (server.env or {}).get(_CONTROL_OWNER, "")
    if mode == "live" and not re.fullmatch(r"[0-9a-f]{32}", owner):
        return _paused("mine_supervisor_owner_required")
    goals = goals.model_copy(deep=True) if isinstance(goals, SeasonPlan) else SeasonPlan.model_validate(goals)
    journal = journal.resolve()
    # Bind restarts to the original task and connection parameters without storing secrets.
    settings = (run_id, mode, goals.model_dump(mode="json"), asdict(limits), server.model_dump(mode="json"))
    binding = sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
    guard_path = journal.with_name(journal.name + ".supervisor-lock")
    metadata_path = journal.with_name(journal.name + ".supervisor")
    checkpoint = None
    try:
        with closing(sqlite3.connect(guard_path, timeout=0)) as guard:
            guard.execute("BEGIN IMMEDIATE")
            records = _journal_records(journal)
            _check_task(records, goals, run_id, mode, limits)
            checkpoint = _checkpoint(records)
            with closing(sqlite3.connect(metadata_path, timeout=0)) as metadata:
                with metadata:
                    metadata.execute(
                        "CREATE TABLE IF NOT EXISTS supervision (id INTEGER PRIMARY KEY CHECK (id = 1), "
                        "binding TEXT NOT NULL, attempts INTEGER NOT NULL, active INTEGER NOT NULL, "
                        "retry INTEGER NOT NULL, stalled INTEGER)"
                    )
                    metadata.execute("INSERT OR IGNORE INTO supervision VALUES (1, ?, 0, 0, 0, NULL)", (binding,))
                saved, attempts, active, retry, stalled = metadata.execute(
                    "SELECT binding, attempts, active, retry, stalled FROM supervision WHERE id = 1"
                ).fetchone()
                if saved != binding:
                    return _paused("mine_supervisor_task_changed")
                if active:
                    return _paused("mine_supervisor_previous_process_unverified")
                while True:
                    records = _journal_records(journal)
                    _check_task(records, goals, run_id, mode, limits)
                    checkpoint = _checkpoint(records)
                    if checkpoint and checkpoint["status"] == "completed":
                        final = checkpoint["evidence"]["after"]
                        floor, _ = _site(final)
                        if floor != limits.finish_floor:
                            return _paused("mine_supervisor_visit_changed", checkpoint)
                        _ledger(final, records, {"limits": asdict(limits)})
                        mining = final["mining"]
                        reward = _SPECIAL_REWARDS.get(floor)
                        if reward and _special_reward_claimed(mining.get("special_reward"), reward) is not True:
                            return _paused("mine_descent_reward_unverified", checkpoint)
                        return {"status": "completed", "game_date": checkpoint["game_date"]}
                    progress = _progress(records)
                    if stalled == progress:
                        return _paused("mine_supervisor_no_progress", checkpoint)
                    if retry:
                        if attempts >= len(_BACKOFF):
                            return _paused("mine_supervisor_retry_exhausted", checkpoint)
                        attempts += 1
                        with metadata:
                            metadata.execute("UPDATE supervision SET attempts = ? WHERE id = 1", (attempts,))
                        await sleep(_BACKOFF[attempts - 1])
                        # Recheck the journal writer lock and original checkpoint after sleeping.
                        if _journal_records(journal) != records:
                            return _paused("journal_changed", checkpoint)
                    with metadata:
                        metadata.execute("UPDATE supervision SET active = 1 WHERE id = 1")
                    result, closed, ready = await _attempt(
                        server, journal, run_id, mode, limits, goals, records, checkpoint, observe_interval,
                    )
                    if not closed:
                        return result
                    reconnecting = retry
                    retry = result.get("reason") == "disconnected"
                    with metadata:
                        metadata.execute("UPDATE supervision SET active = 0, retry = ? WHERE id = 1", (retry,))
                    if not retry:
                        return result
                    if reconnecting and ready and progress == _progress(_journal_records(journal)):
                        with metadata:
                            metadata.execute("UPDATE supervision SET stalled = ? WHERE id = 1", (progress,))
                        return {**result, "reason": "mine_supervisor_no_progress"}
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise
        return _paused("mine_supervisor_journal_busy", checkpoint)
    except SeasonPaused as error:
        return _paused(str(error), checkpoint)
