"""Read the first Community Center scroll and verify the wizard invitation."""

from .host_economy import _mapping, _number, _rows
from .season_loop import Data, PlannedAction, SeasonPaused, ref

_CENTER = "CommunityCenter"
_FIRST_SCROLL = {"map_id": _CENTER, "x": 14, "y": 23}
_FIRST_SCROLL_ID = "bundle_note:14:23"
_ROUTE = {"FarmHouse": "Farm", "Farm": "BusStop", "BusStop": "Town", "Town": _CENTER}
_CONFIRMED_LETTER = {"scheduled", "mailbox", "read"}


def decide_community_center_scroll(state: Data, *, goal_id: str | None = None) -> PlannedAction | None:
    """Propose one action, or finish once the scroll and wizard invitation are observed.

    The caller can defer the wizard visit while the invitation is scheduled or still
    in the mailbox. Completion here concerns the scroll, irrespective of donation access.
    """
    social = _mapping(state.get("social"))
    progress = _mapping(social.get("progression"))
    event = _mapping(social.get("event_state"))
    if progress.get("route") == "joja" or progress.get("joja_member") is True:
        raise SeasonPaused("community_center_scroll_route_unavailable")
    if progress.get("community_center_available") is not True:
        raise SeasonPaused("community_center_scroll_center_unavailable")
    if event.get("active") is not False:
        raise SeasonPaused("community_center_scroll_control_unavailable")

    seen = progress.get("community_center_scroll_seen")
    letter = progress.get("community_center_wizard_letter")
    if type(seen) is not bool or not isinstance(letter, str) or letter not in _CONFIRMED_LETTER | {"none"}:
        raise SeasonPaused("community_center_scroll_progress_unknown")
    confirmed = seen and letter in _CONFIRMED_LETTER
    if not confirmed and (seen or letter != "none"):
        raise SeasonPaused("community_center_scroll_invitation_unverified")

    location = state.get("map_id")
    menu = _mapping(state.get("menu_state"))
    if menu or state.get("menu") is not None:
        page = _mapping(progress.get("bundle_page"))
        menu_id = menu.get("id")
        if (confirmed and location == _CENTER and menu.get("kind") == "JunimoNoteMenu"
                and menu.get("object_id") == _FIRST_SCROLL_ID and menu.get("closable") is True
                and isinstance(menu_id, str) and menu_id and page.get("page_id") == menu_id
                and "bundle_id" in page and page["bundle_id"] is None):
            return PlannedAction(goal_id, "menu_close", {"menu_id": menu_id})
        raise SeasonPaused("community_center_scroll_menu_unavailable")
    if event.get("controllable") is not True:
        raise SeasonPaused("community_center_scroll_control_unavailable")
    if confirmed:
        return None

    if location == _CENTER:
        for row in _rows(state.get("interactions")) or ():
            if (row.get("kind") == "bundle_note" and row.get("id") == _FIRST_SCROLL_ID
                    and row.get("target") == _FIRST_SCROLL and row.get("available") is True):
                return PlannedAction(goal_id, "interact", {"target": dict(_FIRST_SCROLL), "object_id": _FIRST_SCROLL_ID})
        raise SeasonPaused("community_center_scroll_note_unavailable")

    destination = _ROUTE.get(location)
    for row in _rows(state.get("exits")) or ():
        target = _mapping(row.get("destination"))
        if (destination is not None and target.get("map_id") == destination and row.get("available") is True
                and _mapping(row.get("target")).get("map_id") == location
                and (destination != _CENTER or row.get("kind") == "door")
                and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
            return PlannedAction(goal_id, "travel_to", {"target": ref(dict(target)).to_dict()})
    raise SeasonPaused("community_center_scroll_exit_unavailable")
