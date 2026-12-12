"""Opt-in handoff from the Spring 5 harvest to the Community Center story."""

from .host_economy import _mapping
from .season.contracts import M1_METRICS, SeasonPlan, spring5_harvest_check
from .season.harvest_progress import spring5_harvest_evidence
from .season.shopping_progress import journal_snapshot
from .season.willy_progress import willy_check
from .season_community_center import _confirmed_open, decide_community_center_intro
from .season_community_scroll import decide_community_center_scroll
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index

INTRO_METRIC = "community_center_intro_completed"
SCROLL_METRIC = "community_center_scroll_completed"
INTRO_OBSERVATION_ADVANCED = "community_center_intro_observation_advanced"
STORY_METRICS = frozenset({INTRO_METRIC, SCROLL_METRIC})
_SPRING_2 = day_index("Spring 2, Year 1")


def _early_phase_requested(state: Data, plan: SeasonPlan, records: list[Data], today: int) -> bool:
    if today > _SPRING_2 or (plan.start_date and today < day_index(plan.start_date)):
        return False
    for goal in plan.goals:
        if goal.deadline is not None and today > day_index(goal.deadline):
            continue
        if any(
            (check.metric in M1_METRICS and type(check.value) is M1_METRICS[check.metric][0])
            or (today == _SPRING_2 and willy_check(check))
            for check in goal.success
        ):
            return True
    shopping_deadline = plan.shopping_deadline
    if today == _SPRING_2 and shopping_deadline is not None and today <= day_index(shopping_deadline):
        return True
    return state.get("menu") == "ShippingMenu" and any(
        row["status"] in COMPLETED_ACTION_STATUSES and row["game_date"] == state["game_date"]
        and (row.get("evidence") or {}).get("tool") == "farm_sleep" for row in records
    )


def _opening_observed_by(records: list[Data], deadline: int) -> bool:
    for row in reversed(records):
        if row["status"] not in COMPLETED_ACTION_STATUSES | {"started", "resumed", "completed"}:
            continue
        try:
            snapshot = journal_snapshot(row, "after")
            if day_index(snapshot["game_date"]) <= deadline and _confirmed_open(dict(snapshot)):
                return True
        except SeasonPaused:
            continue
    return False


def make_community_center_decider(farm: Decide) -> Decide:
    """Wrap the farm decider for an explicitly requested introduction and/or scroll.

    Run this policy before SeasonLoop records completion of the farm phase. A defer
    reason leaves the plan in the journal for the caller's next scheduling decision.
    """
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        goals = [goal for goal in plan.goals if any(check.metric in STORY_METRICS for check in goal.success)]
        if not goals:
            return await farm(state, plan, records, read)

        if any(check.metric not in STORY_METRICS or check.operator != "eq" or check.value is not True
               for goal in goals for check in goal.success):
            raise SeasonPaused("community_center_goal_unsupported")

        today = day_index(state["game_date"])
        run_id = records[0].get("run_id") if records else None
        scoped = [row for row in records if run_id and row.get("run_id") == run_id
                  and row.get("save_id") == state.get("save_key")
                  and row.get("farmer_id") == _mapping(state.get("player")).get("farmer_id")]
        harvest_requested = any(spring5_harvest_check(check) for goal in plan.goals for check in goal.success)
        scheduled_fishing = bool(plan.fishing_bookings or plan.authorized_fishing_income)
        if scheduled_fishing:
            story_ids = {goal.id for goal in goals}
            farm_pending = not any(row["status"] == "intent" and row.get("goal_id") in story_ids for row in scoped)
        else:
            farm_pending = not harvest_requested and _early_phase_requested(state, plan, scoped, today)
        if farm_pending:
            action = await farm(state, plan, records, read)
            if action is not None:
                return action

        social = _mapping(state.get("social"))
        event = _mapping(social.get("event_state"))
        progress = _mapping(social.get("progression"))
        opening_known = (progress.get("community_center_intro_seen") is True
                         and progress.get("community_center_available") is True)
        for goal in goals:
            if goal.deadline is None or today <= (deadline := day_index(goal.deadline)):
                continue
            if (not opening_known or any(check.metric != INTRO_METRIC for check in goal.success)
                    or not _opening_observed_by(scoped, deadline)):
                raise SeasonPaused("community_center_goal_deadline_passed")
        intro = next((goal for goal in goals if any(check.metric == INTRO_METRIC for check in goal.success)), None)
        scroll = next((goal for goal in goals if any(check.metric == SCROLL_METRIC for check in goal.success)), None)

        if harvest_requested and spring5_harvest_evidence(scoped) is None:
            action = None if scheduled_fishing else await farm(state, plan, records, read)
            if action is None:
                raise SeasonPaused("community_center_harvest_unverified")
            return action

        ready_for_scroll = scroll is not None and event.get("active") is False and opening_known
        if intro is not None and not ready_for_scroll:
            initial_state = state

            async def read_intro(tool: str, arguments: Data) -> Data:
                nonlocal state
                reply = await read(tool, arguments)
                observation = reply.get("observation")
                if isinstance(observation, dict):
                    state = observation
                return reply

            action = await decide_community_center_intro(state, read_intro, goal_id=intro.id)
            if action is not None:
                return action
            if scroll is None and state is not initial_state:
                # SeasonLoop still holds the original event frame. Resume on the same day
                # so the terminal record is written with a freshly observed playable frame.
                raise SeasonPaused(INTRO_OBSERVATION_ADVANCED)

        if scroll is not None:
            return decide_community_center_scroll(state, goal_id=scroll.id)
        return None

    return decide
