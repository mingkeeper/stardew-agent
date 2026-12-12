"""Host-authorized overnight deferral of a missed Community Center introduction."""

import asyncio
from collections.abc import Callable

from .host_economy import _mapping, _newer, _number
from .season.contracts import SeasonPlan
from .season_community_center_flow import STORY_METRICS
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_fishing import _clock_minutes, _observed_route
from .season_m2_host import _RETURN_ROUTE

_NIGHT = "community_center_defer_night"
_OPEN_MINUTES = 8 * 60
_MORNING_WAIT_SECONDS = 100
_CLOCK_IDLE_SECONDS = 18
_MORNING_POLL_SECONDS = 2
_DayPermission = Callable[[Data, SeasonPlan, list[Data]], bool]
_HOME_ROUTE = {origin: (target,) for origin, target in {**_RETURN_ROUTE, "Farm": "FarmHouse"}.items()}


async def _shipping_details(state: Data, read: ReadTool) -> Data:
    details = await read("farm_details", {"section": "shipping"})
    day = day_index(state["game_date"]) - 1
    if (details.get("section") != "shipping" or details.get("map_id") != state["map_id"]
            or _number(details.get("day")) != day):
        raise SeasonPaused("community_center_defer_shipping_unverified")
    return details


def _night_checkpoint(state: Data, records: list[Data], marker: str = _NIGHT) -> Data | None:
    if not records:
        return None
    identity = (records[0].get("run_id"), state.get("save_key"), _mapping(state.get("player")).get("farmer_id"))
    return next((row for row in reversed(records)
                 if (row.get("run_id"), row.get("save_id"), row.get("farmer_id")) == identity
                 and row["game_date"] == state["game_date"] and row["status"] in COMPLETED_ACTION_STATUSES
                 and (row.get("metadata") or {}).get(marker)), None)


async def _wait_for_opening(
    state: Data, minutes: int, plan: SeasonPlan, records: list[Data], read: ReadTool, can_wait: _DayPermission,
) -> Data:
    clock = asyncio.get_running_loop().time
    deadline = clock() + _MORNING_WAIT_SECONDS
    idle_deadline = clock() + _CLOCK_IDLE_SECONDS
    player = _mapping(state.get("player"))
    while (remaining := min(deadline, idle_deadline) - clock()) > 0:
        await asyncio.sleep(min(_MORNING_POLL_SECONDS, remaining))
        if clock() >= min(deadline, idle_deadline):
            break
        # Finish this bounded transport read before letting the host close stdio.
        reply = await read("observe", {})
        if clock() >= min(deadline, idle_deadline):
            break
        current = reply.get("observation") if reply.get("ok") is True else None
        if not isinstance(current, dict) or not _newer(state, current):
            raise SeasonPaused("community_center_wait_context_changed")
        social = _mapping(current.get("social"))
        event = _mapping(social.get("event_state"))
        next_minutes = _clock_minutes(current.get("game_time"))
        if (current.get("map_id") != state.get("map_id") or next_minutes is None or next_minutes < minutes
                or any(_mapping(current.get("player")).get(axis) != player.get(axis) for axis in ("x", "y"))
                or event.get("active") is not False or event.get("controllable") is not True
                or _mapping(current.get("storage")).get("is_host") is not True
                or current.get("menu") is not None or current.get("menu_state")):
            raise SeasonPaused("community_center_wait_context_changed")
        if _mapping(social.get("progression")).get("community_center_town_raining") is not False:
            raise SeasonPaused("community_center_wait_weather_changed")
        if can_wait(current, plan, records) is not True:
            raise SeasonPaused("community_center_wait_not_authorized")
        if next_minutes >= _OPEN_MINUTES:
            return current
        if next_minutes > minutes:
            idle_deadline = clock() + _CLOCK_IDLE_SECONDS
        state, minutes = current, next_minutes
    raise SeasonPaused("community_center_wait_timeout" if deadline <= idle_deadline else "community_center_wait_clock_frozen")


async def _plan_night_settlement(state: Data, read: ReadTool, night: Data, marker: str) -> PlannedAction:
    if (state["map_id"] != "FarmHouse" or night["evidence"].get("verified_by") != "observation"
            or day_index(night["metadata"][marker]) + 1 != day_index(state["game_date"])):
        raise SeasonPaused("community_center_defer_shipping_unverified")
    shipping = await _shipping_details(state, read)
    data = _mapping(shipping.get("data"))
    menu_id = shipping.get("menu_id")
    if (not menu_id or _mapping(state.get("menu_state")).get("id") != menu_id
            or data.get("pending_settlement") is not True):
        raise SeasonPaused("community_center_defer_shipping_unverified")
    if data.get("settlement_ready") is not True:
        raise SeasonPaused("settlement_not_ready")
    return PlannedAction(None, "farm_settle", {"day": shipping["day"], "menu_id": menu_id},
                         metadata={marker: night["metadata"][marker]})


async def _plan_night_sleep(
    state: Data, read: ReadTool, marker: str, *, routes: dict[str, tuple[str, ...]] = _HOME_ROUTE,
) -> PlannedAction:
    if state["map_id"] != "FarmHouse":
        return _observed_route(state, routes, reason="community_center_defer_home_unavailable")
    shipping = await _shipping_details(state, read)
    data = _mapping(shipping.get("data"))
    bed = _mapping(data.get("bed"))
    if (bed.get("map_id") != "FarmHouse" or any(_number(bed.get(axis)) is None for axis in ("x", "y"))
            or data.get("pending_settlement") is not False or shipping.get("menu_id") is not None):
        raise SeasonPaused("community_center_defer_bed_unverified")
    return PlannedAction(None, "farm_sleep", {"target": dict(bed), "day": shipping["day"]},
                         metadata={marker: state["game_date"]})


def make_community_center_defer_decider(
    story: Decide, *, can_close_day: _DayPermission, can_wait_for_intro: _DayPermission | None = None,
) -> Decide:
    """Wrap the story policy after the host has accounted for other work.

    The separate wait permission covers only the morning after a verified deferral.
    Returning True authorizes idle time after the host accounts for other morning work.
    """
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        if state.get("menu") == "ShippingMenu":
            night = _night_checkpoint(state, records)
            if night is not None and night["evidence"].get("tool") == "farm_sleep":
                return await _plan_night_settlement(state, read, night, _NIGHT)

        try:
            return await story(state, plan, records, read)
        except SeasonPaused as error:
            reason = str(error)
            minutes = _clock_minutes(state.get("game_time"))
            if (reason == "community_center_defer_outside_window" and minutes is not None and minutes < _OPEN_MINUTES
                    and can_wait_for_intro is not None):
                night = _night_checkpoint(state, records)
                if (night is not None and night["evidence"].get("tool") in {"farm_sleep", "farm_settle"}
                        and night["evidence"].get("verified_by") == "observation"
                        and day_index(night["metadata"][_NIGHT]) + 1 == day_index(state["game_date"])
                        and can_wait_for_intro(state, plan, records) is True):
                    fresh = await _wait_for_opening(state, minutes, plan, records, read, can_wait_for_intro)
                    return await story(fresh, plan, records, read)
            time = _number(state.get("game_time"))
            if reason != "community_center_defer_rain" and not (
                reason == "community_center_defer_outside_window" and time is not None and time > 1300
            ):
                raise
            goals = [goal for goal in plan.goals if any(check.metric in STORY_METRICS for check in goal.success)]
            if not goals:
                raise
            tomorrow = day_index(state["game_date"]) + 1
            deadlines = [goal.deadline for goal in goals if goal.deadline is not None]
            if plan.end_date is not None:
                deadlines.append(plan.end_date)
            if any(tomorrow > day_index(deadline) for deadline in deadlines):
                raise SeasonPaused("community_center_defer_deadline_passed") from error
            if can_close_day(state, plan, records) is not True:
                raise

        return await _plan_night_sleep(state, read, _NIGHT)

    return decide
