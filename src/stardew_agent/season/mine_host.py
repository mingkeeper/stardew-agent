"""Schedule the requested first mine entry around farm work and the opening window."""

from ..host_economy import _mapping, _number, _rows
from ..season_community_center import _EVENT as _COMMUNITY_INTRO_EVENT
from ..season_community_center import _ROUTE as _COMMUNITY_APPROACH
from ..season_community_center import _confirmed_open, decide_community_center_intro
from ..season_community_center_flow import INTRO_METRIC, INTRO_OBSERVATION_ADVANCED, _early_phase_requested
from ..season_first_mine import _FIRST_FLOOR, _LOBBY, decide_first_mine_entry
from ..season_fishing import _observed_route
from ..season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .community_center_progress import community_center_goal
from .contracts import SPRING_5, SeasonPlan
from .harvest_progress import spring5_harvest_evidence
from .mine_progress import MINE_METRIC, first_mine_evidence, first_mine_goal

_RETURN = {_LOBBY: ("Mountain",), "Mountain": ("Backwoods",), "Backwoods": ("Farm",)}


def _return_from_mine(state: Data) -> PlannedAction | None:
    location = state["map_id"]
    if location not in {*_RETURN, _FIRST_FLOOR}:
        return None
    event = _mapping(_mapping(state.get("social")).get("event_state"))
    if (state.get("menu") is not None or state.get("menu_state")
            or event.get("active") is not False or event.get("controllable") is not True):
        raise SeasonPaused("mine_return_control_unavailable")
    if location != _FIRST_FLOOR:
        return _observed_route(state, _RETURN, reason="mine_return_route_unavailable")
    mining = _mapping(state.get("mining"))
    visit = mining.get("visit_id")
    if _number(mining.get("floor")) != 1 or not isinstance(visit, str) or not visit.strip():
        raise SeasonPaused("mine_return_visit_unverified")
    for portal in _rows(mining.get("transitions")) or ():
        target = _mapping(portal.get("target"))
        portal_id = portal.get("id")
        if (portal.get("kind") == "exit" and _number(portal.get("destination_level")) == 0
                and target.get("map_id") == location and isinstance(portal_id, str) and portal_id
                and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
            return PlannedAction(None, "mine_transition", {"visit_id": visit, "target_id": portal_id,
                                                           "target": dict(target), "destination_level": 0})
    raise SeasonPaused("mine_return_route_unavailable")


def make_first_mine_decider(farm: Decide, followup: Decide | None, *, harvest: bool, outing: Decide | None = None) -> Decide:
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        goals = [goal for goal in plan.goals if any(check.metric == MINE_METRIC for check in goal.success)]
        if not goals or not all(map(first_mine_goal, goals)):
            raise SeasonPaused("mine_goal_unsupported")
        goal_ids = {goal.id for goal in goals}
        run_id = records[0]["run_id"]
        scoped = [row for row in records if (row.get("run_id"), row.get("save_id"), row.get("farmer_id"))
                  == (run_id, state["save_key"], state["player"]["farmer_id"])]
        today = day_index(state["game_date"])
        started = any(row["status"] == "intent" and row.get("goal_id") in goal_ids for row in scoped)
        intro_goals = [goal for goal in plan.goals
                       if community_center_goal(goal) and any(check.metric == INTRO_METRIC for check in goal.success)]
        intro_ids = {goal.id for goal in intro_goals}
        opening_started = any(row["status"] == "intent" and row.get("goal_id") in intro_ids for row in scoped)
        farm_pending = (not (started or opening_started) and (plan.fishing is not None
                        or harvest and spring5_harvest_evidence(scoped) is None
                        or _early_phase_requested(state, plan, scoped, today)))
        if first_mine_evidence(scoped, goal_ids) is not None:
            if outing is not None:
                action = await outing(state, plan, scoped, read)
                if action is not None:
                    return action
            if followup is None and not farm_pending:
                return None
            action = _return_from_mine(state)
            if action is not None:
                return action
            return await (followup or farm)(state, plan, records, read)

        deadlines = [day_index(goal.deadline) for goal in goals if goal.deadline]
        if (plan.start_date and today < day_index(plan.start_date)
                or plan.end_date and today > day_index(plan.end_date)
                or deadlines and today > min(deadlines)):
            raise SeasonPaused("mine_goal_outside_dates")
        if farm_pending:
            action = await farm(state, plan, records, read)
            if action is not None:
                if action.tool == "farm_sleep" and (today >= day_index(SPRING_5) or today in deadlines):
                    raise SeasonPaused("mine_work_pending_before_sleep")
                return action
        if (intro_goals and not started and followup is not None and today >= day_index(SPRING_5)
                and not _confirmed_open(state)):
            social = _mapping(state.get("social"))
            event = _mapping(social.get("event_state"))
            flags = _mapping(social.get("progression"))
            clock = _number(state.get("game_time"))
            open_now = (flags.get("community_center_town_raining") is False and clock is not None
                        and 800 <= clock <= 1300 and event.get("active") is False
                        and state.get("map_id") in _COMMUNITY_APPROACH)
            in_intro = event.get("active") is True and event.get("event_id") == _COMMUNITY_INTRO_EVENT
            if open_now or in_intro:
                for goal in intro_goals:
                    if goal.deadline is None or today <= day_index(goal.deadline):
                        action = await decide_community_center_intro(state, read, goal_id=goal.id)
                        if action is None:
                            raise SeasonPaused(INTRO_OBSERVATION_ADVANCED)
                        return action
        if outing is not None:
            return await outing(state, plan, scoped, read)
        action = await decide_first_mine_entry(state, records, read, goal_id=goals[0].id)
        if action is None:
            raise SeasonPaused("mine_completion_unverified")
        return action

    return decide
