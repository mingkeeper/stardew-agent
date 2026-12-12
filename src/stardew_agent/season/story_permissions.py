"""CLI permissions for deferring the Community Center around the rest of a plan."""

from ..host_economy import _mapping
from ..season_community_center_flow import INTRO_METRIC
from ..season_loop import COMPLETED_ACTION_STATUSES, WOOD_PICKUP_MISSED, Data, day_index
from .community_center_progress import community_center_check
from .contracts import SeasonPlan
from .fishing_progress import fishing_operation_id
from .progress import summarize_progress

# A missed pickup ends the move for replanning without proving the requested pickup.
# The executor treats no_progress as a hard stop, so it cannot authorize day changes.
_RESOLVED = COMPLETED_ACTION_STATUSES | {"blocked", "deferred", WOOD_PICKUP_MISSED}
_ACHIEVED = {"achieved", "achieved_late"}


def _day_available(state: Data, plan: SeasonPlan, records: list[Data], *, close_day: bool) -> bool:
    if not records:
        return False
    run_id = records[0].get("run_id")
    save_id = state["save_key"]
    farmer_id = state["player"]["farmer_id"]
    scope = (run_id, save_id, farmer_id)
    if (not all(scope) or records[0]["status"] != "started"
            or any((row.get("run_id"), row.get("save_id"), row.get("farmer_id")) != scope for row in records)):
        return False

    unsettled = set()
    for row in records:
        status, operation = row["status"], row.get("operation_id")
        if status in {"intent", "receipt"}:
            if not operation:
                return False
            unsettled.add(operation)
        elif status in _RESOLVED:
            unsettled.discard(operation)
    if unsettled:
        return False

    current = state["game_date"]
    today = day_index(current)
    if plan.start_date is not None and today < day_index(plan.start_date):
        return False
    boundary = today + int(close_day)
    story_goals = {goal.id for goal in plan.goals if all(map(community_center_check, goal.success))}
    intro_goals = {goal.id for goal in plan.goals if goal.id in story_goals
                   and any(check.metric == INTRO_METRIC for check in goal.success)}
    if not intro_goals:
        return False
    story_deadlines = [goal.deadline for goal in plan.goals if goal.id in story_goals and goal.deadline]
    if plan.end_date is not None:
        story_deadlines.append(plan.end_date)
    if not story_deadlines or any(day_index(deadline) < boundary for deadline in story_deadlines):
        return False

    progress = summarize_progress(plan, records, run_id=run_id, save_id=save_id,
                                  farmer_id=farmer_id, game_date=current)
    if not any(row["status"] == "pending" and row["id"] in intro_goals
               for row in progress["goals"]):
        return False
    shopping = progress.get("shopping")
    if shopping is not None and shopping["status"] != "achieved":
        return False

    fishing = plan.fishing
    if fishing is not None and day_index(fishing.outing_date) <= today:
        outing = progress["fishing"]
        operation = fishing_operation_id(run_id, fishing.goal_id)
        shipped = any(row["status"] == "intent" and _mapping(row.get("metadata")).get("fishing_shipping") == operation
                      for row in records)
        if outing["verified_catches"] < outing["target_catches"] or (shipped and outing["settlement"] is None):
            return False

    for row in progress["goals"]:
        if row["id"] in story_goals or row["status"] in _ACHIEVED:
            continue
        if fishing is not None and row["id"] == fishing.goal_id and day_index(fishing.outing_date) > today:
            continue
        deadline = row["deadline"]
        wholly_unsupported = row["status"] == "unsupported" and all(
            check["metric"] in row["unsupported_metrics"] for check in row["success"]
        )
        if not wholly_unsupported or deadline is None or day_index(deadline) <= boundary:
            return False
    return True


def can_close_day(state: Data, plan: SeasonPlan, records: list[Data]) -> bool:
    return _day_available(state, plan, records, close_day=True)


def can_wait_for_intro(state: Data, plan: SeasonPlan, records: list[Data]) -> bool:
    return _day_available(state, plan, records, close_day=False)
