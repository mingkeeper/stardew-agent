"""Project a Bamboo Pole reward from the original Willy event and backpack snapshots."""

from collections.abc import Mapping
from typing import Any

from ..host_economy import _context, _mapping, _newer, _quantity
from ..season_loop import SeasonPaused
from ..season_m1_willy import WILLY_ROD_METRIC
from ..season_m2_farm import _PHASE as _M2_FARM_PHASE
from ..season_willy import _EVENT, _ROD
from .contracts import GoalCheck
from .shopping_progress import journal_snapshot


def willy_check(check: GoalCheck) -> bool:
    return check.metric == WILLY_ROD_METRIC and check.operator == "eq" and check.value is True


def _event(state: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(_mapping(state.get("social")).get("event_state"))


def _has_control(state: Mapping[str, Any]) -> bool:
    event = _event(state)
    return event.get("active") is False and event.get("controllable") is True and state.get("menu") is None


def _rod_count(state: Mapping[str, Any]) -> int | None:
    return _quantity(state.get("inventory"), _ROD)


def willy_evidence(goal_id: str, records: list[Mapping[str, Any]]) -> tuple[bool, dict[str, Any]] | None:
    """Return event receipt proof or independently observed pre-existing possession."""
    intents = {}
    rewards = []
    pages = []
    for row in records:
        evidence = _mapping(row.get("evidence"))
        operation = row.get("operation_id")
        if row.get("goal_id") != goal_id or evidence.get("tool") != "event_choose" or not isinstance(operation, str) or not operation:
            continue
        if row.get("status") == "intent":
            intents[operation] = row
        elif row.get("status") == "verified" and operation in intents:
            try:
                intent = intents[operation]
                before, after = journal_snapshot(intent, "before"), journal_snapshot(row, "after")
                event = _event(before)
                args = _mapping(intent["evidence"].get("arguments"))
                if (intent.get("mode") == row.get("mode") and before.get("map_id") == after.get("map_id") == "Beach"
                        and event.get("active") is True and event.get("event_id") == _EVENT
                        and args.get("choice_id") == "continue" and args.get("page_id") and args["page_id"] == event.get("page_id")
                        and args.get("operation_id") == operation and args.get("session_id") == before["session_id"]
                        and args.get("control_epoch") == before["control_epoch"] and _newer(before, after)):
                    pages.append(row)
                    if _rod_count(before) == 0 and (_rod_count(after) or 0) > 0:
                        rewards.append((row, after))
            except SeasonPaused:
                continue

    completed = next((row for row in reversed(records) if row.get("status") == "completed"), None)
    for reward, after in rewards:
        # Keep the reward on its original day even after the farm phase advances the calendar.
        day = reward["game_date"]
        checkpoint = completed if completed and completed["game_date"] == day else next((
            row for row in reversed(records)
            if row["game_date"] == day and row["status"] in {"observed", "verified"}
            and (row.get("metadata") or {}).get(_M2_FARM_PHASE)
        ), pages[-1])
        try:
            final = journal_snapshot(checkpoint, "after")
        except SeasonPaused:
            continue
        progression = _mapping(_mapping(final.get("social")).get("progression"))
        count = _rod_count(final)
        if (checkpoint.get("mode") == reward.get("mode") and _context(after) == _context(final)
                and final["seq"] >= after["seq"] and _has_control(final) and progression.get("willy_intro_seen") is True
                and count is not None and count > 0):
            return True, {**checkpoint, "goal_id": goal_id, "evidence": {
                **checkpoint["evidence"], "metrics": {WILLY_ROD_METRIC: True},
                "reward_operation_id": reward["operation_id"], "reward_ref": reward["evidence"]["ref"],
            }}

    if completed is not None and records[0].get("status") == "started":
        try:
            initial, final = journal_snapshot(records[0], "after"), journal_snapshot(completed, "after")
        except SeasonPaused:
            return None
        if (records[0].get("mode") == completed.get("mode") and _has_control(final)
                and (_rod_count(initial) or 0) > 0 and (_rod_count(final) or 0) > 0):
            return False, {**completed, "goal_id": goal_id}
    return None
