"""Opt-in handoff from the Spring 5 harvest to the Community Center story."""

from .host_economy import _mapping
from .season.contracts import SeasonPlan, spring5_harvest_check
from .season.harvest_progress import spring5_harvest_evidence
from .season_community_center import decide_community_center_intro
from .season_community_scroll import decide_community_center_scroll
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index

INTRO_METRIC = "community_center_intro_completed"
SCROLL_METRIC = "community_center_scroll_completed"
_STORY_METRICS = {INTRO_METRIC, SCROLL_METRIC}


def make_community_center_decider(farm: Decide) -> Decide:
    """Wrap the farm decider for an explicitly requested introduction and/or scroll.

    Run this policy before SeasonLoop records completion of the farm phase. A defer
    reason leaves the plan in the journal for the caller's next scheduling decision.
    """
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        goals = [goal for goal in plan.goals if any(check.metric in _STORY_METRICS for check in goal.success)]
        if not goals:
            return await farm(state, plan, records, read)

        today = day_index(state["game_date"])
        for goal in goals:
            if any(check.metric not in _STORY_METRICS or check.operator != "eq" or check.value is not True
                   for check in goal.success):
                raise SeasonPaused("community_center_goal_unsupported")
            if goal.deadline is not None and today > day_index(goal.deadline):
                raise SeasonPaused("community_center_goal_deadline_passed")
        intro = next((goal for goal in goals if any(check.metric == INTRO_METRIC for check in goal.success)), None)
        scroll = next((goal for goal in goals if any(check.metric == SCROLL_METRIC for check in goal.success)), None)

        if any(spring5_harvest_check(check) for goal in plan.goals for check in goal.success):
            run_id = records[0].get("run_id") if records else None
            scoped = [row for row in records if run_id and row.get("run_id") == run_id
                      and row.get("save_id") == state.get("save_key")
                      and row.get("farmer_id") == _mapping(state.get("player")).get("farmer_id")]
            if spring5_harvest_evidence(scoped) is None:
                action = await farm(state, plan, records, read)
                if action is None:
                    raise SeasonPaused("community_center_harvest_unverified")
                return action

        social = _mapping(state.get("social"))
        event = _mapping(social.get("event_state"))
        progress = _mapping(social.get("progression"))
        ready_for_scroll = (scroll is not None and event.get("active") is False
                            and progress.get("community_center_intro_seen") is True
                            and progress.get("community_center_available") is True)
        if intro is not None and not ready_for_scroll:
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

        if scroll is not None:
            return decide_community_center_scroll(state, goal_id=scroll.id)
        return None

    return decide
