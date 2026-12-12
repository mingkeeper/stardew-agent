"""Prove a first-floor visit from the run's own observed mine states."""

from collections.abc import Mapping, Sequence
from typing import Any

from ..host_economy import _mapping, _newer, _number, _quantity, _rows
from ..season_first_mine import _ENTRY_MARKER, _FIRST_FLOOR, _LOBBY, _SWORD
from ..season_loop import COMPLETED_ACTION_STATUSES, SeasonPaused
from .contracts import SeasonGoal, date_order
from .shopping_progress import journal_snapshot

MINE_METRIC = "mine_first_floor_entered"


def first_mine_goal(goal: SeasonGoal) -> bool:
    return all(check.metric == MINE_METRIC and check.operator == "eq" and check.value is True for check in goal.success)


def _first_floor(state: Mapping[str, Any]) -> bool:
    social = _mapping(state.get("social"))
    event = _mapping(social.get("event_state"))
    mining = _mapping(state.get("mining"))
    player = _mapping(state.get("player"))
    visit = mining.get("visit_id")
    return (state.get("map_id") == player.get("map_id") == _FIRST_FLOOR
            and _number(mining.get("floor")) == 1 and isinstance(visit, str) and bool(visit.strip())
            and all(_number(player.get(axis)) is not None for axis in ("x", "y"))
            and _mapping(social.get("progression")).get("mine_intro_seen") is True
            and event.get("active") is False and event.get("controllable") is True
            and not state.get("menu_state") and state.get("menu") is None
            and bool(_quantity(state.get("inventory"), _SWORD)))


def first_mine_evidence(records: Sequence[Mapping[str, Any]], goal_ids: set[str]) -> dict[str, Any] | None:
    intents = {}
    receipts = {}
    candidates = []
    for row in records:
        status, operation = row.get("status"), row.get("operation_id")
        evidence = _mapping(row.get("evidence"))
        entry = (row.get("goal_id") in goal_ids and evidence.get("tool") == "mine_transition"
                 and _mapping(row.get("metadata")).get(_ENTRY_MARKER) is True)
        if status == "intent" and entry and operation:
            intents[operation] = row
        if status == "receipt" and operation in intents:
            receipts[operation] = row
        if status not in COMPLETED_ACTION_STATUSES | {"started", "resumed", "completed"}:
            continue
        try:
            after = journal_snapshot(row, "after")
            if not _first_floor(after):
                continue
            if intents:
                if not entry or operation not in intents or operation not in receipts:
                    continue
                intent, receipt = intents[operation], receipts[operation]
                before = journal_snapshot(intent, "before")
                args = _mapping(intent["evidence"].get("arguments"))
                ticket = _mapping(receipt["evidence"].get("receipt"))
                mine = _mapping(before.get("mining"))
                landed = _mapping(ticket.get("after"))
                visit = mine.get("visit_id")
                if (any(proof.get("mode") != row.get("mode") for proof in (intent, receipt))
                        or before.get("map_id") != _LOBBY or _number(mine.get("floor")) != 0
                        or not isinstance(visit, str) or not visit.strip() or visit != args.get("visit_id")
                        or visit == after["mining"]["visit_id"] or args.get("destination_level") != 1
                        or args.get("operation_id") != operation or args.get("session_id") != before["session_id"]
                        or args.get("control_epoch") != before["control_epoch"] or not _newer(before, after)
                        or not any(portal.get("kind") == "entrance" and portal.get("id") == args.get("target_id")
                                   and portal.get("target") == args.get("target")
                                   and _number(portal.get("destination_level")) == 1
                                   for portal in _rows(mine.get("transitions")) or ())
                        or ticket.get("status") != "succeeded" or ticket.get("reason") != "mine_arrived"
                        or _number(landed.get("floor")) != 1
                        or (landed.get("visit_id") is not None and landed["visit_id"] != after["mining"]["visit_id"])
                        or not all(ticket.get(key) == args.get(key)
                                   for key in ("operation_id", "session_id", "control_epoch"))):
                    continue
        except (KeyError, TypeError, ValueError, SeasonPaused):
            continue
        candidates.append({**row, "evidence": {**evidence, "metrics": {MINE_METRIC: True}}})
    return min(candidates, key=lambda row: date_order(row["game_date"]), default=None)
