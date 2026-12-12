"""Independent decision for the wizard invitation and original deciphering event."""

import asyncio
from collections.abc import Mapping
from typing import Any

from .host_economy import _mapping, _newer, _number, _rows
from .season_fishing import _clock_minutes, _observed_route
from .season_loop import Data, PlannedAction, ReadTool, SeasonPaused

_EVENT = "112"
_LETTER = "wizardJunimoNote"
_FOREST = "Forest"
_HOUSE = "WizardHouse"
_WIZARD_MAPS = {_FOREST, _HOUSE}
_WIZARD_DOOR = {"map_id": _HOUSE, "x": 8, "y": 24}
_TO_FARM = {"FarmHouse": ("Farm",), _FOREST: ("Farm",), "Town": ("BusStop",), "BusStop": ("Farm",),
            "CommunityCenter": ("Town",), "Beach": ("Town",), "SeedShop": ("Town",)}
_TO_FOREST = {**_TO_FARM, "Farm": (_FOREST,)}
_WAIT_SECONDS = 15
_POLL_SECONDS = 0.5
_WAIT_REASONS = {"wizard_intro_waiting", "wizard_letter_waiting"}


def _event(state: Data) -> Mapping[str, Any]:
    return _mapping(_mapping(state.get("social")).get("event_state"))


def _our_event(state: Data) -> bool:
    event = _event(state)
    return event.get("active") is True and event.get("event_id") == _EVENT and state.get("map_id") in _WIZARD_MAPS


def _letter(state: Data) -> Mapping[str, Any]:
    return _mapping(_mapping(_mapping(state.get("special")).get("menu")).get("letter"))


def _step(state: Data, goal_id: str | None) -> PlannedAction | None:
    progress = _mapping(_mapping(state.get("social")).get("progression"))
    seen = progress.get("community_center_wizard_intro_seen")
    deciphered = progress.get("community_center_scroll_deciphered")
    if progress.get("route") == "joja" or progress.get("joja_member") is True:
        raise SeasonPaused("wizard_route_unavailable")
    if type(seen) is not bool or type(deciphered) is not bool:
        raise SeasonPaused("wizard_deciphering_unknown")

    event = _event(state)
    if event.get("active") is True:
        if not _our_event(state):
            raise SeasonPaused("wizard_other_event")
        options = [row.get("id") for row in _rows(event.get("options")) or () if row.get("available") is True]
        if state.get("menu") not in (None, "DialogueBox") or any(option != "continue" for option in options):
            raise SeasonPaused("wizard_event_menu_unavailable")
        page = event.get("page_id")
        if state.get("map_id") == _HOUSE and isinstance(page, str) and page and options == ["continue"]:
            return PlannedAction(goal_id, "event_choose", {"page_id": page, "choice_id": "continue"})
        raise SeasonPaused("wizard_intro_waiting")
    if event.get("active") is not False:
        raise SeasonPaused("wizard_control_unavailable")

    menu = _mapping(state.get("menu_state"))
    special = _mapping(state.get("special"))
    special_menu = _mapping(special.get("menu"))
    invitation = progress.get("community_center_wizard_letter")
    if menu or special_menu or state.get("menu") is not None:
        letter = _letter(state)
        menu_id = menu.get("id")
        if (state.get("map_id") != "Farm" or menu.get("kind") != "LetterViewerMenu"
                or not isinstance(menu_id, str) or not menu_id or special_menu.get("id") != menu_id
                or letter.get("mail_id") != _LETTER or letter.get("attachments") is not False):
            raise SeasonPaused("wizard_letter_menu_unavailable")
        if letter.get("registered") is not True or invitation != "read":
            raise SeasonPaused("wizard_invitation_unverified")
        page, count = _number(letter.get("page")), _number(letter.get("total_pages"))
        if page is None or not count or page >= count:
            raise SeasonPaused("wizard_letter_page_unverified")
        if letter.get("ready") is not True:
            raise SeasonPaused("wizard_letter_waiting")
        if page + 1 < count:
            return PlannedAction(goal_id, "letter_page", {"menu_id": menu_id, "direction": "next"})
        if menu.get("closable") is True:
            return PlannedAction(goal_id, "special_close", {"menu_id": menu_id})
        raise SeasonPaused("wizard_letter_menu_unavailable")

    if event.get("controllable") is not True:
        raise SeasonPaused("wizard_control_unavailable")
    if seen and deciphered:
        return None
    if seen or deciphered:
        raise SeasonPaused("wizard_deciphering_unverified")
    if progress.get("community_center_scroll_seen") is not True:
        raise SeasonPaused("wizard_scroll_unverified")

    if invitation == "scheduled":
        raise SeasonPaused("wizard_invitation_pending")
    if invitation == "mailbox":
        first = special.get("next_mail_id")
        if not isinstance(first, str) or not first:
            raise SeasonPaused("wizard_invitation_order_unknown")
        if first != _LETTER:
            raise SeasonPaused("wizard_invitation_not_first")
        if state.get("map_id") != "Farm":
            return _observed_route(state, _TO_FARM, reason="wizard_mailbox_route_unavailable")
        for entry in _rows(special.get("entries")) or ():
            target, entry_id = _mapping(entry.get("target")), entry.get("id")
            if (entry.get("kind") == "mail" and entry.get("available") is True and target.get("map_id") == "Farm"
                    and isinstance(entry_id, str) and entry_id
                    and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
                return PlannedAction(goal_id, "special_open", {"target": dict(target), "entry_id": entry_id})
        raise SeasonPaused("wizard_mailbox_unavailable")
    if invitation != "read":
        raise SeasonPaused("wizard_invitation_unverified")

    time = _clock_minutes(state.get("game_time"))
    if time is None or not 6 * 60 <= time < 23 * 60:
        raise SeasonPaused("wizard_visit_time_unavailable")
    if state.get("map_id") == _HOUSE:
        raise SeasonPaused("wizard_event_not_triggered")
    if state.get("map_id") == _FOREST:
        if any(row.get("kind") == "door" and row.get("available") is True and row.get("destination") == _WIZARD_DOOR
               and _mapping(row.get("target")).get("map_id") == _FOREST for row in _rows(state.get("exits")) or ()):
            return PlannedAction(goal_id, "travel_to", {"target": dict(_WIZARD_DOOR)})
        raise SeasonPaused("wizard_door_unavailable")
    return _observed_route(state, _TO_FOREST, reason="wizard_visit_route_unavailable")


async def decide_community_center_wizard(
    state: Data, read: ReadTool, *, goal_id: str | None = None,
) -> PlannedAction | None:
    """Handle the invitation and event; None confirms deciphering on the supplied frame."""
    clock = asyncio.get_running_loop().time
    deadline = clock() + _WAIT_SECONDS
    while True:
        try:
            return _step(state, goal_id)
        except SeasonPaused as error:
            reason = str(error)
            if reason not in _WAIT_REASONS:
                raise
        await asyncio.sleep(min(_POLL_SECONDS, max(0, deadline - clock())))
        if clock() >= deadline:
            raise SeasonPaused(reason)
        reply = await read("observe", {})
        if clock() >= deadline:
            raise SeasonPaused(reason)
        fresh = reply.get("observation") if reply.get("ok") is True else None
        if not isinstance(fresh, dict) or not _newer(state, fresh):
            raise SeasonPaused("wizard_wait_context_changed")
        if reason == "wizard_intro_waiting" and not _our_event(fresh):
            if _step(fresh, goal_id) is None:
                # The journal still holds the previous active-event frame.
                raise SeasonPaused("wizard_intro_observation_advanced")
            raise SeasonPaused("wizard_event_changed")
        if reason == "wizard_letter_waiting" and _letter(fresh).get("mail_id") != _LETTER:
            raise SeasonPaused("wizard_letter_changed")
        state = fresh
