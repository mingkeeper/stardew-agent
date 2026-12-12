"""Host decision for the native Community Center introduction."""

import asyncio

from .host_economy import _mapping, _newer, _number, _rows
from .season_loop import Data, PlannedAction, ReadTool, SeasonPaused, day_index, ref

_EVENT = "611439"
_EVENT_MAPS = {"Town", "CommunityCenter"}
_FIRST_DAY = day_index("Spring 5, Year 1")
_TOWN_TRIGGER = {"map_id": "Town", "x": 0, "y": 54}
_ROUTE = {"FarmHouse": "Farm", "Farm": "BusStop", "BusStop": "Town"}
_PAGE_WAIT_SECONDS = 15
_PAGE_POLL_SECONDS = 0.5


def _confirmed_open(state: Data) -> bool:
    social = _mapping(state.get("social"))
    event = _mapping(social.get("event_state"))
    progress = _mapping(social.get("progression"))
    return (event.get("active") is False and event.get("controllable") is True
            and state.get("menu") is None and not state.get("menu_state")
            and progress.get("community_center_intro_seen") is True
            and progress.get("community_center_available") is True)


async def _continue_intro(state: Data, read: ReadTool, goal_id: str | None) -> PlannedAction | None:
    clock = asyncio.get_running_loop().time
    deadline = clock() + _PAGE_WAIT_SECONDS
    while (remaining := deadline - clock()) > 0:
        event = _mapping(_mapping(state.get("social")).get("event_state"))
        if event.get("active") is not True or event.get("event_id") != _EVENT or state.get("map_id") not in _EVENT_MAPS:
            if _confirmed_open(state):
                return None
            raise SeasonPaused("community_center_event_changed")
        available = [option.get("id") for option in _rows(event.get("options")) or ()
                     if option.get("available") is True]
        if state.get("menu") not in (None, "DialogueBox") or any(option != "continue" for option in available):
            raise SeasonPaused("community_center_event_menu_unavailable")
        page = event.get("page_id")
        if isinstance(page, str) and page and available == ["continue"]:
            return PlannedAction(goal_id, "event_choose", {"page_id": page, "choice_id": "continue"})

        await asyncio.sleep(min(_PAGE_POLL_SECONDS, remaining))
        if clock() >= deadline:
            break
        # Let the transport finish its bounded read before the stdio client can close.
        reply = await read("observe", {})
        if clock() >= deadline:
            break
        refreshed = reply.get("observation") if reply.get("ok") is True else None
        if not isinstance(refreshed, dict) or not _newer(state, refreshed):
            raise SeasonPaused("community_center_wait_context_changed")
        state = refreshed
    raise SeasonPaused("community_center_event_waiting")


async def decide_community_center_intro(
    state: Data, read: ReadTool, *, goal_id: str | None = None,
) -> PlannedAction | None:
    """Return one action, or None once the original introduction and opening are verified.

    Defer reasons let a caller retry with a fresh observation on a suitable day or time.
    Start on the farm approach to Town or resume during the original event.
    """
    social = _mapping(state.get("social"))
    event = _mapping(social.get("event_state"))
    progress = _mapping(social.get("progression"))
    if event.get("active") is True:
        return await _continue_intro(state, read, goal_id)
    if event.get("active") is not False or event.get("controllable") is not True:
        raise SeasonPaused("community_center_control_unavailable")
    if state.get("menu") is not None or state.get("menu_state"):
        raise SeasonPaused("community_center_menu_unavailable")
    if _confirmed_open(state):
        return None
    if progress.get("joja_member") is True or progress.get("route") == "joja":
        raise SeasonPaused("community_center_route_unavailable")

    seen, opened = progress.get("community_center_intro_seen"), progress.get("community_center_available")
    if seen is True or opened is True:
        raise SeasonPaused("community_center_opening_unverified")
    if seen is not False or opened is not False:
        raise SeasonPaused("community_center_progress_unknown")
    if day_index(state["game_date"]) < _FIRST_DAY:
        raise SeasonPaused("community_center_defer_before_spring_5")
    if _mapping(state.get("storage")).get("is_host") is not True:
        raise SeasonPaused("community_center_host_unverified")
    raining = progress.get("community_center_town_raining")
    if raining is True:
        raise SeasonPaused("community_center_defer_rain")
    if raining is not False:
        raise SeasonPaused("community_center_weather_unknown")
    time = _number(state.get("game_time"))
    if time is None:
        raise SeasonPaused("community_center_time_unknown")
    if not 800 <= time <= 1300:
        raise SeasonPaused("community_center_defer_outside_window")

    location = state.get("map_id")
    if location == "Town":
        raise SeasonPaused("community_center_entry_not_triggered")
    destination = _ROUTE.get(location)
    for row in _rows(state.get("exits")) or ():
        target = _mapping(row.get("destination"))
        if (destination is not None and row.get("available") is True
                and _mapping(row.get("target")).get("map_id") == location
                and target.get("map_id") == destination
                and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
            observed = ref(dict(target)).to_dict()
            if destination != "Town" or (row.get("kind") == "warp" and observed == _TOWN_TRIGGER):
                return PlannedAction(goal_id, "travel_to", {"target": observed})
    raise SeasonPaused("community_center_bus_stop_route_unavailable")
