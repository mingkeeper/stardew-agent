"""Host decision for the original mine introduction and first-floor entry."""

import asyncio
from dataclasses import replace

from .host_economy import _mapping, _newer, _number, _quantity, _rows
from .season_fishing import _clock_minutes, _observed_route
from .season_loop import Data, PlannedAction, ReadTool, SeasonPaused

_EVENT = "100162"
_SWORD = "(W)0"
_LOBBY = "Mine"
_FIRST_FLOOR = "UndergroundMine1"
_LOBBY_TARGET = {"map_id": _LOBBY, "x": 18, "y": 13}
_ROUTE = {"FarmHouse": ("Farm",), "Farm": ("Backwoods", "BusStop"), "Backwoods": ("Mountain",),
          "BusStop": ("Town",), "Town": ("Mountain",), "CommunityCenter": ("Town",),
          "Beach": ("Town",), "SeedShop": ("Town",), "Forest": ("Farm",), "WizardHouse": ("Forest",)}
_ENTRY_MARKER = "first_mine_entry"
_WAIT_SECONDS = 15
_POLL_SECONDS = 0.5


def _entry_intent(state: Data, records: list[Data], goal_id: str | None) -> Data | None:
    run_id = records[0].get("run_id") if records else None
    return next((row for row in reversed(records)
                 if run_id and row.get("run_id") == run_id and row.get("save_id") == state.get("save_key")
                 and row.get("farmer_id") == _mapping(state.get("player")).get("farmer_id")
                 and row.get("goal_id") == goal_id and row["status"] == "intent"
                 and (row.get("metadata") or {}).get(_ENTRY_MARKER) is True
                 and (row.get("evidence") or {}).get("tool") == "mine_transition"), None)


def _step(state: Data, records: list[Data], goal_id: str | None) -> PlannedAction | None:
    social = _mapping(state.get("social"))
    event = _mapping(social.get("event_state"))
    progress = _mapping(social.get("progression"))
    mining = _mapping(state.get("mining"))
    floor, visit = _number(mining.get("floor")), mining.get("visit_id")
    location = state.get("map_id")
    if event.get("active") is True:
        if event.get("event_id") != _EVENT or location != _LOBBY or floor != 0:
            raise SeasonPaused("mine_other_event")
        available = [row.get("id") for row in _rows(event.get("options")) or () if row.get("available") is True]
        if state.get("menu") not in (None, "DialogueBox") or any(option != "continue" for option in available):
            raise SeasonPaused("mine_intro_menu_unavailable")
        page = event.get("page_id")
        if isinstance(page, str) and page and available == ["continue"]:
            return PlannedAction(goal_id, "event_choose", {"page_id": page, "choice_id": "continue"})
        raise SeasonPaused("mine_intro_waiting")

    if state.get("menu") is not None or state.get("menu_state"):
        raise SeasonPaused("mine_menu_unavailable")
    if event.get("active") is not False or event.get("controllable") is not True:
        raise SeasonPaused("mine_control_unavailable")

    seen = progress.get("mine_intro_seen")
    if type(seen) is not bool:
        raise SeasonPaused("mine_intro_unknown")
    player = _mapping(state.get("player"))
    at_first_floor = (floor == 1 and location == player.get("map_id") == _FIRST_FLOOR
                      and isinstance(visit, str) and bool(visit)
                      and all(_number(player.get(axis)) is not None for axis in ("x", "y")))
    prior = _entry_intent(state, records, goal_id)
    if prior is not None and (not at_first_floor or visit == prior["evidence"]["arguments"].get("visit_id")):
        raise SeasonPaused("mine_entry_unverified")

    if location in {_LOBBY, _FIRST_FLOOR}:
        if not seen:
            raise SeasonPaused("mine_intro_not_triggered")
        if not _quantity(state.get("inventory"), _SWORD):
            raise SeasonPaused("mine_intro_sword_unverified")
        if at_first_floor:
            return None
        if location != _LOBBY or floor != 0 or not isinstance(visit, str) or not visit:
            raise SeasonPaused("mine_entry_unverified")
        for portal in _rows(mining.get("transitions")) or ():
            target = _mapping(portal.get("target"))
            portal_id = portal.get("id")
            if (portal.get("kind") == "entrance" and _number(portal.get("destination_level")) == 1
                    and isinstance(portal_id, str) and portal_id and target.get("map_id") == _LOBBY
                    and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
                return PlannedAction(goal_id, "mine_transition", {
                    "visit_id": visit, "target_id": portal_id, "target": dict(target), "destination_level": 1,
                }, metadata={_ENTRY_MARKER: True})
        raise SeasonPaused("mine_lobby_entrance_unavailable")

    opened = progress.get("mine_entrance_open")
    if opened is False:
        raise SeasonPaused("mine_entrance_blocked")
    if opened is not True:
        raise SeasonPaused("mine_entrance_unknown")
    if not seen and _clock_minutes(state.get("game_time")) is None:
        raise SeasonPaused("mine_intro_time_unavailable")
    if location == "Mountain":
        if any(row.get("kind") == "warp" and row.get("available") is True
               and _mapping(row.get("target")).get("map_id") == "Mountain" and row.get("destination") == _LOBBY_TARGET
               for row in _rows(state.get("exits")) or ()):
            return PlannedAction(goal_id, "travel_to", {"target": dict(_LOBBY_TARGET)})
        raise SeasonPaused("mine_mountain_entrance_unavailable")
    route = _observed_route(state, _ROUTE, reason="mine_mountain_route_unavailable")
    return replace(route, goal_id=goal_id)


async def decide_first_mine_entry(
    state: Data, records: list[Data], read: ReadTool, *, goal_id: str | None = None,
) -> PlannedAction | None:
    """Plan the next step, or finish when floor 1 and the original introduction are verified."""
    clock = asyncio.get_running_loop().time
    deadline = clock() + _WAIT_SECONDS
    initial = state
    while True:
        try:
            action = _step(state, records, goal_id)
        except SeasonPaused as error:
            if str(error) != "mine_intro_waiting":
                raise
        else:
            if action is None and state is not initial:
                raise SeasonPaused("mine_intro_observation_advanced")
            return action
        await asyncio.sleep(min(_POLL_SECONDS, max(0, deadline - clock())))
        if clock() >= deadline:
            raise SeasonPaused("mine_intro_waiting")
        reply = await read("observe", {})
        if clock() >= deadline:
            raise SeasonPaused("mine_intro_waiting")
        fresh = reply.get("observation") if reply.get("ok") is True else None
        if not isinstance(fresh, dict) or not _newer(state, fresh):
            raise SeasonPaused("mine_intro_context_changed")
        if fresh.get("map_id") != _LOBBY:
            raise SeasonPaused("mine_intro_context_changed")
        state = fresh
