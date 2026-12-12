"""Project income goal evidence from a booked outing's native settlement."""

from collections.abc import Sequence

from ..host_economy import _mapping
from ..season_fishing_income import _LIMITS, income_window_from_intent, read_fishing_income_progress
from ..season_fishing_settlement import _stage
from ..season_loop import COMPLETED_ACTION_STATUSES, Data, SeasonPaused, day_index
from .contracts import FISH_INCOME_METRIC, MountainFishingIncome, SeasonGoal
from .fishing_progress import fishing_operation_id
from .shopping_progress import journal_snapshot


def income_outing_settings(booking: MountainFishingIncome, goal: SeasonGoal, run_id: str) -> Data:
    check = goal.success[0]
    return {**booking.model_dump(), **{key: getattr(booking, key) for key in _LIMITS},
            "operation_id": fishing_operation_id(run_id, goal.id, booking.outing_date),
            "minimum_gold": check.value if check.metric == FISH_INCOME_METRIC else None}


def fishing_income_progress(
    records: Sequence[Data], booking: MountainFishingIncome, goal: SeasonGoal, run_id: str | None,
) -> tuple[Data, Data | None]:
    settings = income_outing_settings(booking, goal, run_id or "")
    operation = settings["operation_id"] if run_id is not None else None
    day = day_index(booking.outing_date)
    relevant = [row for row in records if day <= day_index(row["game_date"]) <= day + 1]
    report = {**read_fishing_income_progress((), operation_id=operation or ""),
              "operation_id": operation, "goal_id": goal.id, "outing_date": booking.outing_date, "settlement_date": None,
              "minimum_gold": settings["minimum_gold"]}
    if operation is None:
        return report, None
    try:
        bookings = [(row, terms) for row in relevant if row.get("status") == "intent"
                    and (terms := _mapping(_mapping(row.get("metadata")).get("fishing_day"))).get("operation_id") == operation]
        if bookings and any(settings[key] is None for key in _LIMITS):
            settings, basis = income_window_from_intent(settings, bookings[0][0])
            report["derived_window"] = {**basis, **{key: settings[key] for key in _LIMITS}}
        if any(any(terms.get(key) != value for key, value in settings.items())
               for _, terms in bookings):
            return {**report, "status": "unknown"}, None
        observed = read_fishing_income_progress(relevant, operation_id=operation)
        if observed["status"] == "pending":
            return {**report, **observed, "minimum_gold": settings["minimum_gold"]}, None
        settle = _stage(relevant, operation, "farm_settle")
        if settle is None:
            return {**report, **observed, "status": "unknown", "fish_income": None}, None
        [outcome] = [row for row in relevant if row.get("operation_id") == settle["operation_id"]
                     and row.get("status") in COMPLETED_ACTION_STATUSES]
        after = journal_snapshot(outcome, "after")
        if (day_index(after["game_date"]) != day + 1 or outcome.get("mode") != settle.get("mode")
                or not any(row.get("goal_id") == goal.id and row.get("mode") == settle.get("mode") for row, _ in bookings)):
            return {**report, **observed, "status": "unknown", "fish_income": None}, None
    except (KeyError, TypeError, ValueError, SeasonPaused):
        return {**report, "status": "unknown"}, None
    report.update(observed, settlement_date=after["game_date"])
    if observed["status"] != "achieved":
        return report, None
    metric = goal.success[0].metric
    amount = observed["fish_income"]
    return report, {**outcome, "goal_id": goal.id, "evidence": {
        **outcome["evidence"], "metrics": {metric: amount if metric == FISH_INCOME_METRIC else amount > 0},
        "fishing_income": report,
    }}
