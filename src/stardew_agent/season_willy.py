"""A single-step host decision for Willy's original Bamboo Pole event."""

import asyncio

from .contracts import Inventory
from .host_economy import _inventory, _mapping, _newer, _number, _rows
from .season_loop import Data, PlannedAction, ReadTool, SeasonPaused, ref

_LETTER = "spring_2_1"
_EVENT = "739330"
_ROD = "(T)BambooPole"
_PAGE_WAIT_SECONDS = 10
_PAGE_POLL_SECONDS = 0.25


def _require_free_slot(inventory: Inventory) -> None:
    occupied = {item.slot for item in inventory.items}
    capacity = inventory.capacity
    if not capacity or len(occupied) != len(inventory.items) or any(
        slot is None or slot >= capacity for slot in occupied
    ):
        raise SeasonPaused("willy_inventory_unknown")
    if len(occupied) == capacity:
        raise SeasonPaused("willy_inventory_full")


def _exit(state: Data, destination: str) -> Data | None:
    location = state.get("map_id")
    if not isinstance(location, str) or not location:
        return None
    for row in _rows(state.get("exits")) or ():
        origin = _mapping(row.get("target"))
        target = _mapping(row.get("destination"))
        if (row.get("available") is True and origin.get("map_id") == location
                and target.get("map_id") == destination
                and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
            return ref(dict(target)).to_dict()
    return None


def decide_willy_intro(
    state: Data, *, goal_id: str | None = None, beach_route_observation: Data | None = None,
) -> PlannedAction | None:
    """Propose one action from a fresh MCP snapshot, or raise SeasonPaused if blocked.

    For cross-map travel, a caller can supply a same-context observation of an available
    exit into Beach. Reobserve after each action, including travel interrupted by an event.
    None means the rod is in the inventory and the farmer is free to act.
    """
    inventory = _inventory(state.get("inventory"))
    count = inventory.quantity_of(_ROD) if inventory is not None else None
    if inventory is None or count is None:
        raise SeasonPaused("willy_inventory_unknown")

    social = _mapping(state.get("social"))
    event = _mapping(social.get("event_state"))
    special = _mapping(state.get("special"))
    menu = _mapping(state.get("menu_state"))
    special_menu = _mapping(special.get("menu"))
    if event.get("active") is True:
        if event.get("event_id") != _EVENT or state.get("map_id") != "Beach":
            raise SeasonPaused("willy_other_event")
        if state.get("menu") == "ItemGrabMenu" or any(
            current.get("kind") == "container" for current in (menu, special_menu)
        ):
            raise SeasonPaused("willy_reward_overflow")
        if not count:
            _require_free_slot(inventory)
        page_id = event.get("page_id")
        if not isinstance(page_id, str) or not page_id or not any(
            option.get("id") == "continue" and option.get("available") is True
            for option in _rows(event.get("options")) or ()
        ):
            raise SeasonPaused("willy_event_waiting")
        return PlannedAction(goal_id, "event_choose", {"page_id": page_id, "choice_id": "continue"})

    if menu or special_menu or state.get("menu") is not None:
        letter = _mapping(special_menu.get("letter"))
        menu_id = special_menu.get("id")
        if (event.get("active") is False and special_menu.get("kind") == "LetterViewerMenu"
                and letter.get("mail_id") == _LETTER
                and letter.get("registered") is True and letter.get("attachments") is False
                and letter.get("ready") is True and isinstance(menu_id, str) and menu_id
                and menu.get("id") == menu_id and menu.get("closable") is True):
            return PlannedAction(goal_id, "special_close", {"menu_id": menu_id})
        raise SeasonPaused("willy_menu_unavailable")
    if event.get("active") is not False or event.get("controllable") is not True:
        raise SeasonPaused("willy_control_unavailable")
    if count:
        return None

    progression = _mapping(social.get("progression"))
    seen, mailed = progression.get("willy_intro_seen"), progression.get("willy_intro_mail_received")
    if seen is True:
        raise SeasonPaused("willy_rod_missing_after_event")
    if seen is not False or type(mailed) is not bool:
        raise SeasonPaused("willy_progress_unknown")

    if not mailed:
        if special.get("next_mail_id") != _LETTER:
            raise SeasonPaused("willy_letter_unavailable")
        farm = _exit(state, "Farm") if state.get("map_id") != "Farm" else None
        if farm is not None:
            return PlannedAction(goal_id, "travel_to", {"target": farm})
        for entry in _rows(special.get("entries")) or ():
            target = _mapping(entry.get("target"))
            entry_id = entry.get("id")
            if (entry.get("kind") == "mail" and entry.get("available") is True
                    and state.get("map_id") == target.get("map_id") == "Farm"
                    and all(_number(target.get(axis)) is not None for axis in ("x", "y"))
                    and isinstance(entry_id, str) and entry_id):
                return PlannedAction(goal_id, "special_open", {"target": ref(dict(target)).to_dict(), "entry_id": entry_id})
        raise SeasonPaused("willy_mailbox_unavailable")

    _require_free_slot(inventory)
    time = _number(state.get("game_time"))
    if time is None or not 600 <= time <= 1710:
        raise SeasonPaused("willy_beach_time_unavailable")
    if state.get("map_id") == "Beach":
        raise SeasonPaused("willy_event_not_triggered")
    target = _exit(state, "Beach")
    if target is None and beach_route_observation is not None and _newer(beach_route_observation, state):
        target = _exit(beach_route_observation, "Beach")
    if target is None:
        raise SeasonPaused("willy_beach_route_unavailable")
    return PlannedAction(goal_id, "travel_to", {"target": target})


async def decide_willy_intro_with_wait(
    state: Data, read: ReadTool, *, goal_id: str | None = None,
    beach_route_observation: Data | None = None,
) -> PlannedAction | None:
    """Allow a native Willy animation to settle using read-only observations."""
    try:
        async with asyncio.timeout(_PAGE_WAIT_SECONDS):
            while True:
                try:
                    return decide_willy_intro(state, goal_id=goal_id, beach_route_observation=beach_route_observation)
                except SeasonPaused as error:
                    event = _mapping(_mapping(state.get("social")).get("event_state"))
                    if (str(error) != "willy_event_waiting" or state.get("menu") not in (None, "DialogueBox")
                            or any(option.get("id") != "continue" and option.get("available") is True
                                   for option in _rows(event.get("options")) or ())):
                        raise

                await asyncio.sleep(_PAGE_POLL_SECONDS)
                reply = await read("observe", {})
                refreshed = reply.get("observation") if reply.get("ok") is True else None
                if not isinstance(refreshed, dict) or not _newer(state, refreshed):
                    raise SeasonPaused("willy_wait_context_changed")
                event = _mapping(_mapping(refreshed.get("social")).get("event_state"))
                if refreshed.get("map_id") != "Beach" or event.get("active") is not True or event.get("event_id") != _EVENT:
                    raise SeasonPaused("willy_wait_event_changed")
                state = refreshed
    except TimeoutError as error:
        raise SeasonPaused("willy_event_waiting") from error
