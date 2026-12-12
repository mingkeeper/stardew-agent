"""Derive attributed farm wood from native pickup windows in a run journal."""

from collections import defaultdict
from collections.abc import Mapping

from ..host_economy import _context, _inventory, _mapping, _newer, _number
from ..season_loop import (
    COMPLETED_ACTION_STATUSES, WOOD_PICKUP_MISSED, Data, SeasonPaused,
    _chest_craft_evidence, _incidental_wood_evidence, _wood_candidate, _wood_clearance_observed,
    _wood_drop_id, _wood_move_evidence, _wood_pickup_events, _wood_pickup_origin,
)
from .contracts import GoalCheck, date_order
from .shopping_progress import journal_snapshot

WOOD_METRIC = "unsupported_wood_gathered_with_axe_from_farm_trees_and_branches"
_WOOD = "(O)388"
_SOURCE_FIELDS = ("drop_id", "origin", "source_operation_id", "source_target", "event_ids")


def wood_check(check: GoalCheck) -> bool:
    return check.metric == WOOD_METRIC and check.operator == "gte" and type(check.value) is int and check.value > 0


def _one(rows: list[Data], *statuses: str) -> Data:
    [row] = [row for row in rows if row["status"] in statuses]
    return row


def _receipt(rows: list[Data], before: Mapping, args: Mapping) -> Data:
    row = _one(rows, "receipt")
    if (rows.index(row) <= rows.index(_one(rows, "intent")) or row["game_date"] != before["game_date"]
            or not row["evidence"].get("ref")):
        raise ValueError("receipt does not match the date")
    receipt = row["evidence"]["receipt"]
    if any(receipt.get(key) != args[key] for key in ("operation_id", "session_id", "control_epoch")):
        raise ValueError("receipt does not match the operation")
    if (args["session_id"], args["control_epoch"]) != (before["session_id"], before["control_epoch"]):
        raise ValueError("operation does not match the frame")
    return receipt


def _declared(proof: Mapping, expected: Mapping) -> bool:
    return all(proof.get(key) == expected.get(key) for key in _SOURCE_FIELDS)


def _window(row: Data, history: dict[str, list[Data]]) -> tuple[Mapping, list[Data], str] | None:
    status, detail = row["status"], row["evidence"]
    operation = row["operation_id"]
    claim = _mapping(detail.get("craft_wood_pickup", detail))
    tool = detail.get("tool")
    natural = status == "wood_pickup_observed"
    blocked = status == "blocked" and tool == "move_to" and detail.get("reason") == "unreachable"
    if natural:
        if operation is not None:
            return None
        before = journal_snapshot(row, "before")
        intent = None
    elif blocked or status in COMPLETED_ACTION_STATUSES and detail.get("verified_by") == "observation" and (
        tool == "move_to" and detail.get("event_ids") or tool == "farm_craft" and detail.get("craft_wood_pickup")
    ):
        intent = _one(history[operation], "intent")
        args = intent["evidence"]["arguments"]
        before = journal_snapshot(intent, "before")
        if (intent["evidence"].get("tool") != tool or args.get("operation_id") != operation
                or (args.get("session_id"), args.get("control_epoch")) != (before["session_id"], before["control_epoch"])):
            return None
    else:
        return None

    after = journal_snapshot(row, "after")
    if not _newer(before, after) or before.get("map_id") != "Farm" or after.get("map_id") != "Farm":
        return None
    events = _wood_pickup_events(before, after)
    if not events or any(event.get("farmer_id") != row["farmer_id"] for event in events):
        return None
    source_rows = history[events[0]["source_operation_id"]]
    clearance = _one(source_rows, "intent")
    source_start = journal_snapshot(clearance, "before")
    source_end = journal_snapshot(_one(source_rows, *COMPLETED_ACTION_STATUSES), "after")
    source_args = clearance["evidence"]["arguments"]
    source_receipt = _receipt(source_rows, source_start, source_args)
    if (clearance["operation_id"] != source_args.get("operation_id") or _context(source_start) != _context(before)
            or _context(source_end) != _context(before) or source_receipt.get("target") != source_args.get("target")
            or not _wood_clearance_observed(source_rows, before, events[0], events)):
        return None

    if not natural and tool == "farm_craft":
        receipt = _receipt(history[operation], before, args)
        expected = _chest_craft_evidence(source_rows, intent, after, receipt)
        if not expected or claim != expected["craft_wood_pickup"]:
            return None
        kind = "craft"
    elif natural and "incidental_move_operation_id" in detail:
        movement = history[detail["incidental_move_operation_id"]]
        move = _one(movement, "intent")
        missed = _one(movement, WOOD_PICKUP_MISSED)["evidence"]
        if move["evidence"].get("tool") != "move_to":
            return None
        args = move["evidence"]["arguments"]
        receipt = _receipt(movement, before, args)
        expected = _incidental_wood_evidence(source_rows, move, after, receipt)
        if (not expected or any(missed.get(key) != value for key, value in expected[0].items())
                or any(detail.get(key) != value for key, value in expected[1].items())):
            return None
        kind = "incidental"
    else:
        if natural:
            target = _mapping(detail.get("target"))
            if target.get("map_id") != "Farm" or any(_number(target.get(axis)) is None for axis in ("x", "y")):
                return None
            candidate = _wood_candidate(before, detail.get("drop_id"), target)
            old, new = (_inventory(frame["inventory"]) for frame in (before, after))
            if candidate is None or old is None or new is None:
                return None
            old_wood, new_wood = old.quantity_of(_WOOD), new.quantity_of(_WOOD)
            if old_wood is None or new_wood is None or new_wood <= old_wood:
                return None
            expected = {"drop_id": candidate["id"], **_wood_pickup_origin(
                source_rows, before, after, candidate, events, new_wood - old_wood,
            )}
            kind = "natural"
        else:
            expected = _wood_move_evidence(source_rows, intent, after)
            kind = "blocked_move" if blocked else "move"
            if blocked:
                receipt = _receipt(history[operation], before, args)
                if (receipt.get("status") != "failed" or receipt.get("reason") != "unreachable"
                        or receipt.get("target") != args.get("target") or detail.get("target") != args.get("target")
                        or _wood_drop_id(intent) is None):
                    return None
        if not expected or not expected.get("source_operation_id") or not (blocked or _declared(claim, expected)):
            return None

    quality = events[0]["quality"]
    if _number(quality) is None:
        return None
    stock = [_inventory(frame.get("inventory")) for frame in (before, after)]
    if any(inventory is None for inventory in stock):
        return None
    amount = sum(event["quantity"] for event in events)
    net = amount - (50 if kind == "craft" else 0)
    for grade in (None, quality):
        old, new = (inventory.quantity_of(_WOOD, quality=grade) for inventory in stock)
        if old is None or new != old + net:
            return None
    return after, events, kind


def wood_gathered_evidence(records: list[Data], *, start_date: str | None, game_date: str | None) -> list[Data]:
    """Return cumulative proof after each verifiable pickup window, in journal order."""
    if not records or records[0].get("status") != "started":
        return []
    scope = tuple(records[0].get(key) for key in ("run_id", "save_id", "farmer_id", "mode"))
    if not all(scope) or scope[-1] not in {"live", "synthetic"}:
        return []
    earliest = date_order(start_date) if start_date else None
    latest = date_order(game_date) if game_date else None
    history = defaultdict(list)
    cursors = {}
    proofs = []
    windows = []
    total = 0
    for row in records:
        if tuple(row.get(key) for key in ("run_id", "save_id", "farmer_id", "mode")) != scope:
            continue
        operation = row.get("operation_id")
        if isinstance(operation, str) and operation:
            history[operation].append(row)
        try:
            day = date_order(row["game_date"])
            if (earliest and day < earliest) or (latest and day > latest):
                continue
            window = _window(row, history)
        except (AttributeError, KeyError, TypeError, ValueError, SeasonPaused):
            continue
        if window is None:
            continue
        after, events, kind = window
        session = after["session_id"]
        event_ids = [event["event_id"] for event in events]
        last_seq, last_event = cursors.get(session, (0, 0))
        if after["seq"] <= last_seq or event_ids[0] <= last_event:
            continue
        cursors[session] = after["seq"], event_ids[-1]
        amount = sum(event["quantity"] for event in events)
        total += amount
        windows.append({
            "ref": row["evidence"]["ref"], "session_id": session, "event_ids": event_ids,
            "quantity": amount, "kind": kind, "source_operation_id": events[0]["source_operation_id"],
        })
        proofs.append({**row, "evidence": {**row["evidence"], "metrics": {WOOD_METRIC: total},
                                          "wood_pickup_windows": list(windows)}})
    return proofs
