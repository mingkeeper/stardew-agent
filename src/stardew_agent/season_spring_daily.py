"""Compose an explicit daily schedule with the existing opening policy."""

from collections.abc import Callable, Mapping
from dataclasses import asdict, replace

from .host_economy import _mapping
from .season.contracts import SPRING_13, SeasonPlan
from .season.mine_host import _return_from_mine
from .season.progress import summarize_progress
from .season.story_permissions import _ACHIEVED, _RESOLVED
from .season_community_center_defer import (
    _NIGHT as _INTRO_NIGHT, _night_checkpoint, _plan_night_settlement, _plan_night_sleep, _shipping_details,
)
from .season_community_wizard_flow import _NIGHT as _WIZARD_NIGHT
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_optional_mining import OptionalMineNight


_FIRST = day_index("Spring 6, Year 1")
_FESTIVAL_DAY = day_index(SPRING_13)
_LAST = day_index("Spring 28, Year 1")
_NIGHT = "spring_daily_night"
_RETURN = "spring_daily_return"
_STORY_RETURN = "spring_daily_story_return"


def _require_due_work(
    state: Data, plan: SeasonPlan, records: list[Data], *, active_goal_id: str | None = None,
    closed_mine_goal_id: str | None = None,
) -> None:
    run_id = records[0].get("run_id") if records and records[0]["status"] == "started" else None
    save_id, farmer = state["save_key"], state["player"]["farmer_id"]
    if not run_id or any((row.get("run_id"), row.get("save_id"), row.get("farmer_id")) != (run_id, save_id, farmer)
                         for row in records):
        raise SeasonPaused("spring_daily_journal_unverified")

    pending = set()
    for row in records:
        status, operation = row["status"], row["operation_id"]
        if status in {"intent", "receipt"}:
            if not operation:
                raise SeasonPaused("spring_daily_journal_unverified")
            pending.add(operation)
        elif status in _RESOLVED:
            pending.discard(operation)
    if pending:
        raise SeasonPaused("spring_daily_operation_pending")
    today = day_index(state["game_date"])
    progress = summarize_progress(plan, records, run_id=run_id, save_id=save_id, farmer_id=farmer,
                                  game_date=state["game_date"])
    exempt = {active_goal_id, closed_mine_goal_id} - {None}
    if any(goal["status"] not in _ACHIEVED and (not exempt or goal["id"] not in exempt)
           and (goal["deadline"] is None or day_index(goal["deadline"]) <= today)
           for goal in progress["goals"]):
        raise SeasonPaused("spring_daily_work_pending")
    outings = progress.get("fishing_itinerary", [progress["fishing"]] if "fishing" in progress else [])
    for outing in outings:
        if day_index(outing["outing_date"]) > today:
            continue
        operation = outing["operation_id"]
        shipped = any(row["status"] == "intent" and row["metadata"].get("fishing_shipping") == operation
                      for row in records)
        if outing["verified_catches"] < outing["target_catches"] or shipped and outing["settlement"] is None:
            raise SeasonPaused("spring_daily_work_pending")


def make_spring_daily_decider(
    earlier: Decide, *, schedule: Mapping[str, Decide],
    story_pending: Callable[[Data, SeasonPlan, list[Data]], bool] | None = None,
    optional_mine_night: OptionalMineNight | None = None,
) -> Decide:
    """Attach before the existing log is completed and reuse the schedule on restart.

    Each scheduled policy returns a daytime action or confirms its day's work
    by returning None. Uncertain or unfinished work must raise SeasonPaused.
    The Spring 13 policy also owns the festival and evening planting handoff.
    The wrapper owns return, sleep and next-morning settlement through Spring 28.
    """
    days = {day_index(date): decide for date, decide in schedule.items()}
    if not days:
        return earlier
    if max(days) > _LAST or set(days) != set(range(_FIRST, max(days) + 1)):
        raise ValueError("春季日程须从第一年春六起连续安排，最晚到春二十八")

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        today = day_index(state["game_date"])
        through = plan.late_spring_until or plan.spring_daily_until or plan.end_date
        if today < _FIRST - 1 or through is None or day_index(through) < _FIRST:
            action = await earlier(state, plan, records, read)
            if action is None and plan.spring_daily_until is not None:
                raise SeasonPaused("spring_daily_handoff_unreached")
            return action
        festival_date = _FESTIVAL_DAY if plan.spring13_festival is not None else None
        end = max(day_index(through), festival_date or 0)
        festival_today = today == festival_date
        if today > end or plan.start_date is not None and today < day_index(plan.start_date):
            raise SeasonPaused("spring_daily_outside_plan")
        if today >= _FIRST:
            if today not in days:
                raise SeasonPaused("spring_daily_unscheduled")
            night = _night_checkpoint(state, records, _NIGHT)
            story_night = today <= _FESTIVAL_DAY and story_pending is not None and any(
                _night_checkpoint(state, records, marker) for marker in (_INTRO_NIGHT, _WIZARD_NIGHT)
            )
            if (plan.spring_daily_until is not None or today > _FESTIVAL_DAY) and night is None and not story_night:
                raise SeasonPaused("spring_daily_handoff_unverified")
            if state.get("menu") == "ShippingMenu":
                if story_night:
                    action = await earlier(state, plan, records, read)
                    if action is None or action.tool != "farm_settle":
                        raise SeasonPaused("spring_daily_settlement_unverified")
                    return action
                if night is None or night["evidence"].get("tool") != "farm_sleep":
                    raise SeasonPaused("spring_daily_settlement_unverified")
                return await _plan_night_settlement(state, read, night, _NIGHT)
            if night is not None and night["evidence"].get("tool") == "farm_sleep":
                if (night["evidence"].get("verified_by") != "observation"
                        or day_index(night["metadata"][_NIGHT]) + 1 != today
                        or night["evidence"]["after"]["map_id"] != "FarmHouse"
                        or night["evidence"]["after"].get("menu") == "ShippingMenu"):
                    raise SeasonPaused("spring_daily_settlement_unverified")
                shipping = await _shipping_details(state, read)
                if _mapping(shipping.get("data")).get("pending_settlement") is not False or shipping.get("menu_id") is not None:
                    raise SeasonPaused("spring_daily_settlement_unverified")

        closure = optional_mine_night.closed(state, plan, records) if optional_mine_night is not None else None
        if closure is not None and closure.get("window") != asdict(optional_mine_night.window):
            raise SeasonPaused("mine_optional_night_context_changed")
        closed_goal = optional_mine_night.window.goal_id if closure is not None else None
        returning = _night_checkpoint(state, records, _RETURN)
        if returning is None:
            action = None
            if festival_today:
                _require_due_work(state, plan, records, active_goal_id=plan.spring13_festival.goal_id,
                                  closed_mine_goal_id=closed_goal)
                action = await days[today](state, plan, records, read)
            elif today < _FIRST or today < _FESTIVAL_DAY and story_pending and story_pending(state, plan, records):
                action = await earlier(state, plan, records, read)
                if action is not None and story_pending and today < end:
                    story_sleep = action.tool == "farm_sleep" and any(
                        action.metadata.get(marker) == state["game_date"] for marker in (_INTRO_NIGHT, _WIZARD_NIGHT)
                    )
                    if story_sleep and today < _FIRST:
                        return action
                    story_return = (action.tool == "travel_to" and state["map_id"] == "Farm"
                                    and _mapping(action.arguments.get("target")).get("map_id") == "FarmHouse")
                    if today >= _FIRST and (story_sleep or story_return):
                        cared = _night_checkpoint(state, records, _STORY_RETURN)
                        if cared is None:
                            care = await days[today](state, plan, records, read)
                            if care is not None:
                                return care
                        elif (cared["evidence"].get("tool") != "travel_to"
                              or cared["evidence"].get("verified_by") != "observation"
                              or state["map_id"] != "FarmHouse"):
                            raise SeasonPaused("spring_daily_return_unverified")
                        if story_sleep:
                            return action
                        return replace(action, metadata={**action.metadata, _STORY_RETURN: state["game_date"]})
            if action is None and today >= _FIRST and not festival_today:
                action = await days[today](state, plan, records, read)
            if action is not None:
                if action.tool == "farm_sleep" or today >= _FIRST and action.tool == "farm_settle":
                    raise SeasonPaused("spring_daily_unexpected_night_action")
                return action
        elif (returning["evidence"].get("tool") != "travel_to"
              or returning["evidence"].get("verified_by") != "observation"
              or returning["evidence"]["after"]["map_id"] != state["map_id"]):
            raise SeasonPaused("spring_daily_return_unverified")

        proof = None
        if (optional_mine_night is not None and not festival_today and today < end and today + 1 in days
                and state["game_date"] == optional_mine_night.window.game_date):
            proof = optional_mine_night.evidence(state, plan, records)
            if proof.get("window") != asdict(optional_mine_night.window):
                raise SeasonPaused("mine_optional_night_context_changed")
        _require_due_work(state, plan, records,
                          closed_mine_goal_id=optional_mine_night.window.goal_id
                          if proof is not None else closed_goal)
        if today == end:
            return None
        if today + 1 not in days:
            raise SeasonPaused("spring_daily_unscheduled")
        if state.get("menu") is not None or state.get("menu_state"):
            raise SeasonPaused("spring_daily_menu_open")
        mine_return = _return_from_mine(state) if proof is not None else None
        action = mine_return or await _plan_night_sleep(state, read, _NIGHT)
        if action.tool == "travel_to":
            action = replace(action, metadata={**action.metadata, _RETURN: state["game_date"]})
        if proof is not None:
            return optional_mine_night.protect(state, action, proof)
        if closure is not None:
            return replace(action, metadata={**action.metadata, "optional_mine_closure": closure})
        return action

    return decide
