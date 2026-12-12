"""Opt-in, journaled handoff from the Community Center scroll to the wizard."""

from dataclasses import replace

from .host_economy import _mapping
from .season.contracts import SeasonPlan
from .season_community_center_defer import _DayPermission, _night_checkpoint, _plan_night_settlement, _plan_night_sleep
from .season_community_scroll import decide_community_center_scroll
from .season_community_wizard import _TO_FARM, decide_community_center_wizard
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index

WIZARD_METRIC = "community_center_wizard_intro_completed"
_PHASE = "community_center_wizard_flow"
_NIGHT = "community_center_wizard_invitation_night"
_HOME_ROUTE = {**_TO_FARM, "Farm": ("FarmHouse",)}


def make_community_center_wizard_decider(story: Decide, *, can_close_day: _DayPermission) -> Decide:
    """Run the previous goals, then the explicitly requested wizard progression.

    The host authorizes closing the day after accounting for other work and keeps
    mailbox use serial. SeasonLoop handles reconciliation before calling this policy.
    """
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        goals = [goal for goal in plan.goals if any(check.metric == WIZARD_METRIC for check in goal.success)]
        if not goals:
            return await story(state, plan, records, read)

        today = day_index(state["game_date"])
        if any(check.metric != WIZARD_METRIC or check.operator != "eq" or check.value is not True
               for goal in goals for check in goal.success):
            raise SeasonPaused("wizard_goal_unsupported")
        deadlines = [goal.deadline for goal in goals if goal.deadline is not None]
        if plan.end_date is not None:
            deadlines.append(plan.end_date)
        last_day = min((day_index(deadline) for deadline in deadlines), default=None)

        run_id = records[0].get("run_id") if records else None
        identity = (run_id, state.get("save_key"), _mapping(state.get("player")).get("farmer_id"))
        steps = [row for row in records if run_id and (row.get("run_id"), row.get("save_id"), row.get("farmer_id"))
                 == identity and row["status"] in COMPLETED_ACTION_STATUSES | {"deferred"}
                 and (row.get("metadata") or {}).get(_PHASE) is True]
        if state.get("menu") == "ShippingMenu":
            night = _night_checkpoint(state, records, _NIGHT)
            if night is not None and night["evidence"].get("tool") == "farm_sleep":
                action = await _plan_night_settlement(state, read, night, _NIGHT)
                return replace(action, metadata={**action.metadata, _PHASE: True})

        if not steps and any(goal not in goals for goal in plan.goals):
            action = await story(state, plan, records, read)
            if action is not None:
                return action
        if last_day is not None and today > last_day:
            raise SeasonPaused("wizard_goal_deadline_passed")

        goal_id = goals[0].id
        try:
            if _mapping(state.get("menu_state")).get("kind") == "JunimoNoteMenu":
                action = decide_community_center_scroll(state, goal_id=goal_id)
            else:
                action = await decide_community_center_wizard(state, read, goal_id=goal_id)
        except SeasonPaused as error:
            if str(error) == "wizard_scroll_unverified":
                action = decide_community_center_scroll(state, goal_id=goal_id)
            elif str(error) == "wizard_invitation_pending":
                if any(row["evidence"].get("tool") == "farm_sleep" and row["metadata"].get(_NIGHT)
                       for row in steps if row["status"] in COMPLETED_ACTION_STATUSES):
                    raise SeasonPaused("wizard_invitation_delivery_unverified") from error
                if last_day is not None and today + 1 > last_day:
                    raise SeasonPaused("wizard_invitation_deadline_passed") from error
                if can_close_day(state, plan, records) is not True:
                    raise
                action = await _plan_night_sleep(state, read, _NIGHT, routes=_HOME_ROUTE)
            else:
                raise

        if action is None:
            return None
        return replace(action, metadata={**action.metadata, _PHASE: True})

    return decide
