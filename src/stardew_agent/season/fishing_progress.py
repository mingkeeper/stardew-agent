"""Prove a scheduled catch target and keep shipping totals separate."""

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ..host_economy import _mapping
from ..season_fishing import _verified_fish
from ..season_fishing_settlement import reconcile_fishing_settlement
from ..season_loop import COMPLETED_ACTION_STATUSES, SeasonPaused, day_index
from .contracts import MOUNTAIN_FISH_METRIC, MountainFishing, SeasonGoal
from .shopping_progress import journal_snapshot


def fishing_operation_id(run_id: str, goal_id: str, outing_date: str | None = None) -> str:
    operation = f"{run_id}:mountain_fishing:{goal_id}"
    return f"{operation}:{day_index(outing_date)}" if outing_date else operation


def catch_proof(
    records: Sequence[Mapping[str, Any]], booking: MountainFishing, operation_id: str,
) -> list[dict[str, Any]]:
    day = [row for row in records if row["game_date"] == booking.outing_date]
    intents = [row for row in day if row.get("status") == "intent"
               and row.get("goal_id") == booking.goal_id
               and _mapping(row.get("metadata")).get("mountain_outing") == operation_id
               and _mapping(row.get("evidence")).get("tool") == "fish_once"]
    counts = Counter(row.get("operation_id") for row in intents)
    proven = []
    for intent in intents:
        operation = intent.get("operation_id")
        if not isinstance(operation, str) or not operation or counts[operation] != 1:
            continue
        paired = [row for row in day if row.get("operation_id") == operation and row.get("mode") == intent.get("mode")]
        receipts = [row for row in paired if row["status"] == "receipt"]
        outcomes = [row for row in paired if row["status"] in COMPLETED_ACTION_STATUSES]
        if len(receipts) != 1 or len(outcomes) != 1:
            continue
        outcome = outcomes[0]
        try:
            before = journal_snapshot(intent, "before")
            after = journal_snapshot(outcome, "after")
            receipt = receipts[0]["evidence"]["receipt"]
            args = intent["evidence"]["arguments"]
            if (args.get("operation_id") != operation or args["target"].get("map_id") != "Mountain"
                    or before["map_id"] != "Mountain" or after["map_id"] != "Mountain"
                    or outcome.get("goal_id") != booking.goal_id or outcome["evidence"].get("tool") != "fish_once"
                    or not _verified_fish(intent, after, receipt)):
                continue
            item = receipt["after"]["items"][0]
        except (KeyError, TypeError, ValueError, SeasonPaused):
            continue
        proven.append({**item, "operation_id": operation, "receipt_ref": receipts[0]["evidence"].get("ref"),
                       "after_ref": outcome["evidence"]["ref"], "outcome": outcome})
    return proven


def fishing_progress(
    records: Sequence[Mapping[str, Any]], booking: MountainFishing, goal: SeasonGoal, run_id: str | None,
    *, itinerary: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    operation = fishing_operation_id(run_id, goal.id, booking.outing_date if itinerary else None) if run_id else None
    catches = catch_proof(records, booking, operation) if operation else []
    count = sum(row["quantity"] for row in catches)
    target = goal.success[0].value
    evidence = None
    if count and goal.success[0].matches(count):
        last = catches[-1]["outcome"]
        evidence = {**last, "evidence": {**last["evidence"], "metrics": {MOUNTAIN_FISH_METRIC: count},
                                         "catch_operation_ids": [row["operation_id"] for row in catches]}}
    settlement = None
    if booking.ship_surplus and operation is not None:
        scheduled = day_index(booking.outing_date)
        window = [row for row in records if scheduled <= day_index(row["game_date"]) <= scheduled + 1]
        try:
            settlement = reconcile_fishing_settlement(window, operation_id=operation)
        except (KeyError, TypeError, ValueError, SeasonPaused):
            pass
    return {"goal_id": goal.id, "outing_date": booking.outing_date, "operation_id": operation,
            "target_catches": target, "verified_catches": count,
            "catch_evidence": [{key: value for key, value in row.items() if key != "outcome"} for row in catches],
            "settlement": settlement}, evidence
