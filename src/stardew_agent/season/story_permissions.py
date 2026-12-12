"""CLI permissions for deferring the Community Center around the rest of a plan."""

from ..host_economy import _mapping
from ..season_community_center_flow import INTRO_METRIC, STORY_METRICS
from ..season_community_wizard_flow import WIZARD_METRIC
from ..season_loop import COMPLETED_ACTION_STATUSES, WOOD_PICKUP_MISSED, Data, day_index
from .community_center_progress import community_center_check
from .contracts import SeasonPlan
from .progress import summarize_progress

# A missed pickup ends the move for replanning without proving the requested pickup.
# The executor treats no_progress as a hard stop, so it cannot authorize day changes.
_RESOLVED = COMPLETED_ACTION_STATUSES | {"blocked", "deferred", WOOD_PICKUP_MISSED}
_ACHIEVED = {"achieved", "achieved_late"}


def _day_available(state: Data, plan: SeasonPlan, records: list[Data], *, close_day: bool, wizard: bool = False) -> bool:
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
    story_goals = {goal.id for goal in plan.goals if all(
        check.metric in STORY_METRICS and community_center_check(check) for check in goal.success
    )}
    wizard_goals = {goal.id for goal in plan.goals if all(
        check.metric == WIZARD_METRIC and community_center_check(check) for check in goal.success
    )}
    stage_goals = wizard_goals if wizard else story_goals
    pending_ids = wizard_goals if wizard else {
        goal.id for goal in plan.goals if goal.id in story_goals
        and any(check.metric == INTRO_METRIC for check in goal.success)
    }
    if not pending_ids:
        return False
    deadlines = [goal.deadline for goal in plan.goals if goal.id in stage_goals and goal.deadline]
    if plan.end_date is not None:
        deadlines.append(plan.end_date)
    if (not deadlines and not wizard) or any(day_index(deadline) < boundary for deadline in deadlines):
        return False

    progress = summarize_progress(plan, records, run_id=run_id, save_id=save_id,
                                  farmer_id=farmer_id, game_date=current)
    if not any(row["status"] == "pending" and row["id"] in pending_ids for row in progress["goals"]):
        return False
    shopping = progress.get("shopping")
    if shopping is not None and shopping["status"] != "achieved":
        return False

    outings = progress.get("fishing_itinerary", [progress["fishing"]] if "fishing" in progress else [])
    future_outings = set()
    for outing in outings:
        if day_index(outing["outing_date"]) > today:
            future_outings.add(outing["goal_id"])
            continue
        operation = outing["operation_id"]
        shipped = any(row["status"] == "intent" and _mapping(row.get("metadata")).get("fishing_shipping") == operation
                      for row in records)
        if outing["verified_catches"] < outing["target_catches"] or (shipped and outing["settlement"] is None):
            return False
    for outing in progress.get("fishing_income", ()):
        if day_index(outing["outing_date"]) > today:
            future_outings.add(outing["goal_id"])
        elif outing["status"] != "achieved":
            return False

    for row in progress["goals"]:
        if row["id"] in stage_goals or row["status"] in _ACHIEVED:
            continue
        deadline = row["deadline"]
        if plan.spring_foraging_goal is not None and row["id"] == plan.spring_foraging_goal.id:
            # A prerequisite night can deliver the wizard letter before the bundle deadline.
            if close_day and deadline is not None and day_index(deadline) <= today:
                return False
            continue
        if not wizard and row["id"] in wizard_goals:
            # An opening night may leave future wizard work for later, but
            # must not move past an unfinished goal already due.
            if close_day and deadline is not None and day_index(deadline) <= today:
                return False
            continue
        if row["id"] in future_outings:
            continue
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



def can_close_day_for_wizard(state: Data, plan: SeasonPlan, records: list[Data]) -> bool:
    return _day_available(state, plan, records, close_day=True, wizard=True)
