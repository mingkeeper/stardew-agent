"""Foreground supervisor for a caller-authorized mine descent over MCP stdio."""

from asyncio import sleep, timeout
from collections import Counter
import json
import re
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED

from .host_economy import _mapping, _number, _rows
from .mine_shell_pickaxe import shell_pickaxe_hits
from .season.contracts import SeasonPlan
from .season_loop import TRANSPORT_ERRORS, Data, SeasonPaused
from .season_mine_descent import (
    MineDescentLimits, MineDescentLoop, _COMBAT_CLEARANCE_SECONDS, _SPECIAL_REWARDS, _ledger, _special_reward_claimed,
    make_mine_descent_policy,
)
from .season_mine_descent_evidence import (
    _bag_gains, mine_interrupted_work_phase, mine_defense_phase, mine_food_same_serving, mine_interrupt_observations,
    mine_ladder_arrived_during_defense, mine_ladder_recovery,
)
from .season_mine_materials import _site
from .season_mine_session import SESSION, MineSession, completed_session

_BACKOFF = (1, 2, 4)
_CONTROL_OWNER = "STARDEW_MCP_CONTROL_OWNER"
_LEASE_SHORT = "mine_survival_lease_short"
_RENEW_INTENT = "mine_supervisor_renewal_intent"
_RENEW_RECEIPT = "mine_supervisor_renewal_receipt"
_RENEW_VERIFIED = "native_mine_lease_renewal"
_RENEW_UNVERIFIED = "mine_supervisor_renewal_unverified"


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
    return sum(row["status"] not in {"paused", "resumed"} or row["evidence"].get("verified_by") == _RENEW_VERIFIED
               for row in records)


def _check_task(records: list[Data], goals: SeasonPlan, run_id: str, mode: str, limits: MineDescentLimits) -> None:
    if not records:
        return
    opening = records[0]
    if (opening["status"] != "started" or opening["run_id"] != run_id or opening["mode"] != mode
            or opening["evidence"]["goals"] != goals.model_dump(mode="json")
            or opening["evidence"].get("objective", "ore") != limits.objective
            or opening["evidence"].get("shell_pickaxe") != limits.document().get("shell_pickaxe")):
        raise SeasonPaused("mine_supervisor_task_changed")
    for row in records:
        if row["status"] != "intent":
            continue
        saved = _mapping(_mapping(row["metadata"].get("mine_descent")).get("limits"))
        if {"objective": "ore", **saved} != limits.document():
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


def _same_lease_settings(left: Data, right: Data) -> bool:
    old_food, food = (_mapping(watch.get("food")) for watch in (left, right))
    return (left.get("min_health") == right.get("min_health")
            and all(old_food.get(key) == food.get(key) for key in ("food_allowlist", "food_stamina_threshold")))


def _check_protection(current: Data, limits: MineDescentLimits, anchor: Data | None, *,
                      renewal_ceiling: int | None = None) -> None:
    watch = _mapping(current.get("mine_survival"))
    lease = _number(watch.get("remaining_ms"))
    if (watch.get("state") == "retreating"
            or watch.get("reason") in {"combat_stalled_exit_unreachable", "mine_exit_unreachable", "player_takeover"}):
        raise SeasonPaused("mine_supervisor_control_released")
    if (watch.get("enabled") is not True or not lease
            or (_number(watch.get("min_health")) or 0) < limits.min_health):
        raise SeasonPaused("mine_supervisor_lease_unverified")
    shell_pickaxe_hits(current, limits.document().get("shell_pickaxe"), anchor)
    if anchor is not None:
        if anchor["session_id"] != current["session_id"]:
            raise SeasonPaused("session_changed")
        MineDescentLoop._guard(anchor, current, resume=True)
        old = _mapping(anchor.get("mine_survival"))
        ceiling = renewal_ceiling if renewal_ceiling is not None else _number(old.get("remaining_ms")) or 0
        if lease > ceiling or not _same_lease_settings(old, watch):
            raise SeasonPaused("mine_supervisor_lease_changed")


def _check_observation(current: Data, checkpoint: Data | None, intent: Data | None, receipt: Data | None,
                       limits: MineDescentLimits, *, mode: str, records=()) -> bool:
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
        if intent and receipt and (mode != "live" or (receipt.get("backend"), _number(receipt.get("schema"))) == ("live", 1)):
            samples = mine_interrupt_observations(records, intent["operation_id"])
            tool = intent["evidence"]["tool"]
            if tool == "mine_transition":
                phase = mine_ladder_recovery(intent, receipt, current, samples)
            elif tool in {"move_to", "mine_node", "mine_scythe", "mine_reward"} and receipt.get("reason") == "mine_survival_interrupted":
                phase = mine_interrupted_work_phase(intent, receipt, current, samples)
            else:
                phase = None
            if phase in {"active", "recovered"}:
                return True
        raise SeasonPaused("control_changed")
    return False


def _pause_reason(row: Data | None) -> str | None:
    return row["evidence"].get("reason") if row is not None and row["status"] == "paused" else None


def _check_renewal_idle(frame: Data, before: Data, limits: MineDescentLimits, *, ceiling: int | None = None) -> None:
    _check_protection(frame, limits, before, renewal_ceiling=ceiling)
    watch, old = (_mapping(state.get("mine_survival")) for state in (frame, before))
    health = _number(_mapping(frame.get("player")).get("health"))
    event = _mapping(_mapping(frame.get("social")).get("event_state"))
    if (frame["control_epoch"] != before["control_epoch"] or _site(frame) != _site(before)
            or watch.get("state") != "watching" or watch.get("reason") is not None
            or _mapping(watch.get("food")).get("pending") is not None
            or _mapping(watch.get("ladder_defense")).get("state") in {"armed", "engaging"}
            or any(watch.get(key) != old.get(key) for key in ("interrupted_operation_id", "recovered_epoch"))
            or health is None or health <= watch["min_health"]
            or frame.get("menu") is not None or frame.get("menu_state")
            or event.get("active") is not False or event.get("controllable") is not True):
        raise SeasonPaused(_RENEW_UNVERIFIED)


def _renewal_ceiling(before: Data, args: Data, receipt: Data) -> int:
    old, reported = _mapping(before.get("mine_survival")), _mapping(receipt.get("after"))
    prior = _number(old.get("remaining_ms"))
    ceiling = _number(reported.get("remaining_ms"))
    seconds = _number(args.get("lease_seconds"))
    if ((receipt.get("backend"), _number(receipt.get("schema")), receipt.get("status"), receipt.get("reason"))
            != ("live", 1, "succeeded", "mine_survival_renewed")
            or not isinstance(args.get("operation_id"), str) or not args["operation_id"]
            or any(receipt.get(key) != args.get(key) for key in ("operation_id", "session_id", "control_epoch"))
            or args.get("session_id") != before.get("session_id")
            or _number(receipt.get("control_epoch")) != _number(args.get("control_epoch"))
            or _number(args.get("control_epoch")) != before.get("control_epoch")
            or args.get("mode") != "renew" or seconds is None or not 26 <= seconds <= 120
            or not prior or prior >= 26_000 or ceiling is None or not prior < ceiling <= seconds * 1000
            or _mapping(receipt.get("position")).get("map_id") != before.get("map_id")
            or reported.get("enabled") is not True or reported.get("state") != "watching"
            or reported.get("reason") is not None or _mapping(reported.get("food")).get("pending") is not None
            or any(reported.get(key) != old.get(key) for key in ("interrupted_operation_id", "recovered_epoch"))
            or not _same_lease_settings(old, reported)
            or old.get("shell_pickaxe") != reported.get("shell_pickaxe")):
        raise SeasonPaused(_RENEW_UNVERIFIED)
    return ceiling


def _short_lease_frame(row: Data | None) -> Data:
    if _pause_reason(row) != _LEASE_SHORT or row["operation_id"] is not None:
        raise SeasonPaused("mine_supervisor_renewal_not_authorized")
    short = _mapping(row["evidence"].get("observed"))
    prior = _number(_mapping(short.get("mine_survival")).get("remaining_ms"))
    if prior is None or not 0 < prior < 26_000:
        raise SeasonPaused("mine_supervisor_renewal_not_authorized")
    return short


def _renewal_defense_phase(short, previous, frame, limits):
    _check_protection(frame, limits, previous)
    phase = mine_defense_phase(short, frame)
    watch, old, prior = (_mapping(sample.get("mine_survival")) for sample in (frame, short, previous))
    health = _number(_mapping(frame.get("player")).get("health"))
    if (phase is None or (_number(watch.get("remaining_ms")) or 0) <= 0
            or frame["seq"] != previous["seq"] + 1 or frame["map_id"] != short["map_id"]
            or old.get("reason") is not None or old.get("clearance_supported") is not True
            or watch.get("clearance_supported") is not True or health is None or health <= watch["min_health"]
            or _mapping(watch.get("ladder_defense")).get("state") in {"armed", "engaging"}
            or (phase == "active" and watch.get("recovered_epoch") != old.get("recovered_epoch"))
            or (phase == "calm" and previous["control_epoch"] != short["control_epoch"] + 1)):
        raise SeasonPaused(_RENEW_UNVERIFIED)
    starting, past, current = (_mapping(sample.get("food")) for sample in (old, prior, watch))
    pending = _mapping(current.get("pending"))
    if (starting.get("pending") is not None or (phase == "calm" and current.get("pending") is not None)
            or _bag_gains(short, frame, pending_serving=phase == "active") != Counter()):
        raise SeasonPaused(_RENEW_UNVERIFIED)
    original, prior_events, events = [(_rows(food.get("consumption")) or []) for food in (starting, past, current)]
    if (events[:len(prior_events)] != prior_events
            or any((event.get("status"), event.get("reason"), event.get("control_epoch"))
                   != ("succeeded", "food_consumed", short["control_epoch"] + 1) for event in events[len(original):])
            or pending and pending.get("control_epoch") != short["control_epoch"] + 1):
        raise SeasonPaused(_RENEW_UNVERIFIED)
    old_pending = _mapping(past.get("pending"))
    if old_pending:
        if pending:
            if (not mine_food_same_serving(old_pending, pending)
                    or old_pending.get("debit_verified") is True and pending.get("debit_verified") is not True):
                raise SeasonPaused(_RENEW_UNVERIFIED)
        elif not events[len(prior_events):] or _bag_gains(previous, frame, pending_serving=True) != Counter():
            raise SeasonPaused(_RENEW_UNVERIFIED)
    return phase


async def _wait_to_renew(loop, short, current, limits, sample_started):
    expires = sample_started + current["mine_survival"]["remaining_ms"] / 1000
    deadline = sample_started + _COMBAT_CLEARANCE_SECONDS
    previous, samples = short, []
    try:
        for _ in range(2 * _COMBAT_CLEARANCE_SECONDS):
            phase = _renewal_defense_phase(short, previous, current, limits)
            expires = min(expires, sample_started + current["mine_survival"]["remaining_ms"] / 1000)
            remaining = min(expires, deadline) - monotonic()
            if remaining <= 0:
                break
            if phase == "calm":
                return current, samples, expires
            samples.append(current)
            previous = current
            async with timeout(remaining):
                await sleep(loop.observe_interval)
                sample_started = monotonic()
                current = await loop._observe()
    except TimeoutError:
        pass
    raise SeasonPaused(_RENEW_UNVERIFIED)


async def _renew_lease(client, loop, records, checkpoint, current, limits, seconds, sample_started):
    last = records[-1] if records else None
    reason = _pause_reason(last)
    if reason == _RENEW_INTENT:
        raise SeasonPaused(_RENEW_UNVERIFIED)
    if checkpoint is None or checkpoint["status"] in {"intent", "receipt"}:
        raise SeasonPaused("mine_supervisor_renewal_not_authorized")
    if reason == _RENEW_RECEIPT:
        if len(records) < 3 or _pause_reason(records[-2]) != _RENEW_INTENT:
            raise SeasonPaused(_RENEW_UNVERIFIED)
        intent, evidence = records[-2], last["evidence"]
        before, args = (intent["evidence"][key] for key in ("before", "arguments"))
        if (last["operation_id"] != intent["operation_id"] or args.get("operation_id") != intent["operation_id"]
                or evidence.get("mcp_error") is not False):
            raise SeasonPaused(_RENEW_UNVERIFIED)
        short = _short_lease_frame(records[-3])
        if "defense_observations" in intent["evidence"]:
            samples = _rows(intent["evidence"]["defense_observations"])
            if samples is None or not 0 < len(samples) < 2 * _COMBAT_CLEARANCE_SECONDS:
                raise SeasonPaused(_RENEW_UNVERIFIED)
            previous = short
            for frame in samples:
                if _renewal_defense_phase(short, previous, frame, limits) != "active":
                    raise SeasonPaused(_RENEW_UNVERIFIED)
                previous = frame
            if _renewal_defense_phase(short, previous, before, limits) != "calm":
                raise SeasonPaused(_RENEW_UNVERIFIED)
        else:
            _check_renewal_idle(before, short, limits)
        receipt = evidence["receipt"]
    else:
        short = _short_lease_frame(last)
        observations = {}
        if mine_defense_phase(short, current) == "active":
            current, samples, expires = await _wait_to_renew(loop, short, current, limits, sample_started)
            observations["defense_observations"] = samples
        else:
            _check_renewal_idle(current, short, limits)
            expires = sample_started + current["mine_survival"]["remaining_ms"] / 1000
        _ledger(current, records, {"limits": limits.document()})
        if monotonic() >= expires:
            raise SeasonPaused("mine_supervisor_lease_unverified")
        before = current
        args = {"mode": "renew", "lease_seconds": seconds, "operation_id": uuid4().hex,
                "session_id": before["session_id"], "control_epoch": before["control_epoch"]}
        intent = {"goal_id": None, "operation_id": args["operation_id"]}
        loop._append(records, before, "paused", intent=intent, reason=_RENEW_INTENT, before=before, arguments=args,
                     **observations)
        if monotonic() >= expires:
            loop._append(records, before, "paused", intent=intent, reason="mine_supervisor_renewal_not_sent")
            raise SeasonPaused("mine_supervisor_lease_unverified")
        response = await _mcp_request(client.call_tool("mine_survival", args))
        receipt = _mapping(response.structuredContent)
        loop._append(records, before, "paused", intent=intent, reason=_RENEW_RECEIPT,
                     receipt=receipt, mcp_error=response.isError)
        if response.isError is not False:
            raise SeasonPaused(_RENEW_UNVERIFIED)
    ceiling = _renewal_ceiling(before, args, receipt)
    if reason != _RENEW_RECEIPT:
        current = await loop._observe()
    _check_renewal_idle(current, before, limits, ceiling=ceiling)
    if current["mine_survival"]["remaining_ms"] <= before["mine_survival"]["remaining_ms"]:
        raise SeasonPaused(_RENEW_UNVERIFIED)
    loop._append(records, current, "resumed", before=before, after=current,
                 verified_by=_RENEW_VERIFIED, arguments=args, receipt=receipt)
    return current


async def _mcp_request(awaitable):
    try:
        return await awaitable
    except McpError as error:
        if error.error.code == CONNECTION_CLOSED:
            raise ConnectionError("mine MCP connection closed") from error
        reason = "mine_supervisor_unresponsive" if error.error.code == 408 else "mine_supervisor_mcp_error"
        raise SeasonPaused(reason) from error


async def _attempt(server, journal, run_id, mode, limits, goals, records, checkpoint, observe_interval, renew_lease_seconds):
    entered = ready = False
    try:
        async with stdio_client(server) as (reader, writer):
            entered = True
            try:
                async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=35)) as client:
                    previous = opening_response = None
                    keep_opening = False
                    try:
                        await _mcp_request(client.initialize())
                        if records and records[0]["evidence"].get("runtime") == SESSION:
                            async def invoke(tool, arguments):
                                return await _mcp_request(client.call_tool(tool, arguments))

                            ready = True
                            runtime = MineSession(invoke, journal, run_id=run_id, mode=mode, observe_interval=observe_interval)
                            return await runtime.drive(limits), True, True
                        intent, receipt = _pending(records, checkpoint)

                        async def call(tool, arguments):
                            nonlocal previous, opening_response, keep_opening
                            if keep_opening and tool == "observe" and not arguments:
                                # Retain the exact arrival or recovered action frame
                                # verified before the next combat can start.
                                keep_opening = False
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
                        sample_started = monotonic()
                        current = await loop._observe()
                        last_reason = _pause_reason(records[-1]) if records else None
                        if last_reason not in {_RENEW_INTENT, _RENEW_RECEIPT}:
                            keep_opening = _check_observation(current, checkpoint, intent, receipt, limits, mode=mode, records=records)
                        if last_reason in {_RENEW_INTENT, _RENEW_RECEIPT} or renew_lease_seconds is not None:
                            current = await _renew_lease(
                                client, loop, records, checkpoint, current, limits, renew_lease_seconds, sample_started,
                            )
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
    renew_lease_seconds: int | None = None,
) -> Data:
    """Continue one job, optionally authorizing one renewal after a short-lease pause."""
    if mode not in {"live", "synthetic"}:
        raise ValueError("invalid mine supervisor mode")
    if renew_lease_seconds is not None and (mode != "live" or type(renew_lease_seconds) is not int
                                            or not 26 <= renew_lease_seconds <= 120):
        raise ValueError("mine lease renewal requires live mode and 26 to 120 seconds")
    server = server.model_copy(deep=True)
    owner = (server.env or {}).get(_CONTROL_OWNER, "")
    if mode == "live" and not re.fullmatch(r"[0-9a-f]{32}", owner):
        return _paused("mine_supervisor_owner_required")
    goals = goals.model_copy(deep=True) if isinstance(goals, SeasonPlan) else SeasonPlan.model_validate(goals)
    journal = journal.resolve()
    # Bind restarts to the original task and connection parameters without storing secrets.
    settings = (run_id, mode, goals.model_dump(mode="json"), limits.document(), server.model_dump(mode="json"))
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
                        if records[0]["evidence"].get("runtime") == SESSION:
                            return completed_session(records, limits)
                        final = checkpoint["evidence"]["after"]
                        floor, _ = _site(final)
                        if floor != limits.finish_floor:
                            return _paused("mine_supervisor_visit_changed", checkpoint)
                        _ledger(final, records, {"limits": limits.document()})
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
                        renew_lease_seconds,
                    )
                    renew_lease_seconds = None  # The caller authorizes at most one submission per invocation.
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
