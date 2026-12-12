"""One explicitly authorized Spring 1 spring onion outing."""

from collections.abc import Sequence
from dataclasses import replace
from math import isfinite

from .contracts import TileRef
from .host_economy import _inventory, _mapping, _newer, _number, _quantity, _rows
from .season.shopping_progress import journal_snapshot
from .season_fishing import _OUTING_ACTION_MINUTES, _clock_minutes, _observed_route
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, tile_at

SPRING_ONION = "(O)399"
_DATE = "Spring 1, Year 1"
_OUTBOUND = {"FarmHouse": ("Farm",), "Farm": ("Forest",)}
_HOMEWARD = {"Forest": ("Farm",)}
_TRAVEL_MINUTES = _OUTING_ACTION_MINUTES["travel_to"]
_PICK_MINUTES = _OUTING_ACTION_MINUTES["move_to"]


def _is_onion(tile: Data) -> bool:
    crop = _mapping(tile.get("crop"))
    return (tile.get("map_id") == "Forest" and tile.get("same_frame") is True and tile.get("in_bounds") is True
            and crop.get("forage_crop_id") == "1" and crop.get("dead") is False and crop.get("fully_grown") is True)


def spring_onion_harvest_quantity(intent: Data, after: Data, receipt: Data) -> int | None:
    """Verify the native hand pick from the same operation and its net bag gain."""
    evidence = intent["evidence"]
    args = evidence["arguments"]
    target = args["target"]
    before = journal_snapshot(intent, "before")
    if (evidence.get("tool") != "farm_harvest" or intent.get("game_date") != _DATE
            or not _newer(before, after) or any(frame.get("map_id") != "Forest" for frame in (before, after))
            or not _is_onion(tile_at(before, target))
            or receipt.get("status") != "succeeded" or receipt.get("reason") != "completed"
            or any(receipt.get(key) != args.get(key) for key in ("operation_id", "session_id", "control_epoch"))
            or (args.get("operation_id"), args.get("session_id"), args.get("control_epoch"))
            != (intent["operation_id"], before["session_id"], before["control_epoch"])):
        return None
    remaining = tile_at(after, target)
    if remaining.get("in_bounds") is not True or "crop" not in remaining or remaining["crop"] is not None:
        return None
    old = _quantity(before.get("inventory"), SPRING_ONION)
    new = _quantity(after.get("inventory"), SPRING_ONION)
    if old is None or new is None or new - old != 1:
        return None
    for field, count, mature in (("before", old, True), ("after", new, False)):
        report = _mapping(receipt.get(field))
        if (report.get("item_id") != SPRING_ONION or _number(report.get("quantity")) != count
                or report.get("mature") is not mature):
            return None
    return new - old


def _picked(intent: Data, records: Sequence[Data]) -> int:
    rows = [row for row in records if row["operation_id"] == intent["operation_id"]]
    receipts = [row["evidence"]["receipt"] for row in rows if row["status"] == "receipt"]
    outcomes = [row for row in rows if row["status"] in COMPLETED_ACTION_STATUSES]
    if len(receipts) == len(outcomes) == 1:
        quantity = spring_onion_harvest_quantity(intent, journal_snapshot(outcomes[0], "after"), receipts[0])
        if quantity is not None:
            return quantity
    raise SeasonPaused("spring_onion_harvest_unverified")


def _stop_reason(state: Data, time_needed: int, deadline: int, stamina_reserve: int) -> str | None:
    clock = _clock_minutes(state.get("game_time"))
    if clock is None:
        return "spring_onion_time_unknown"
    if clock + time_needed > deadline:
        return "spring_onion_time_reserved"
    energy = _mapping(state.get("player")).get("energy")
    if type(energy) not in {int, float} or not isfinite(energy):
        return "spring_onion_stamina_unknown"
    if energy < stamina_reserve:
        return "spring_onion_stamina_low"
    inventory = _inventory(state.get("inventory"))
    if inventory is None or not inventory.capacity:
        return "spring_onion_inventory_unknown"
    slots = {item.slot for item in inventory.items}
    if len(slots) != len(inventory.items) or any(slot is None or slot >= inventory.capacity for slot in slots):
        return "spring_onion_inventory_unknown"
    # Native forage quality can differ from every stack already in the bag.
    if len(slots) == inventory.capacity:
        return "spring_onion_backpack_full"
    return None


def _require_free_player(state: Data) -> None:
    event = _mapping(_mapping(state.get("social")).get("event_state"))
    if (state.get("menu") is not None or state.get("menu_state") or state.get("fishing")
            or event.get("active") is True):
        raise SeasonPaused("spring_onion_player_busy")
    if event.get("controllable") is False:
        # SeasonLoop re-observes while the native hand-pick animation releases movement.
        raise SeasonPaused("menu_not_ready")


def make_spring_onion_decider(
    *, operation_id: str, target_count: int, return_by: int, return_reserve_minutes: int,
    stamina_reserve: int, survey_tiles: Sequence[TileRef] = (), goal_id: str | None = None,
) -> Decide:
    """Build a SeasonLoop policy for Spring 1 and reuse its arguments on resume.

    The count authorizes net new onions. Supply an HHMM deadline, a return
    allowance in game minutes and up to 16 optional Forest coordinates to read
    when the default observation has no mature onion. Completion requires the
    target and an on-time return to Farm. The journal records individual picks.
    """
    deadline = _clock_minutes(return_by)
    if (not isinstance(operation_id, str) or not operation_id.strip() or not _number(target_count)
            or deadline is None or not _number(return_reserve_minutes) or _number(stamina_reserve) is None):
        raise ValueError("大葱行程需要操作编号、正数采集量、返场时刻和回程分钟，以及非负体力留量")
    if len(survey_tiles) > 16 or any(tile.map_id != "Forest" for tile in survey_tiles):
        raise ValueError("大葱定点观测最多接受 16 个煤矿森林格")
    survey = [tile.to_dict() for tile in dict.fromkeys(survey_tiles)]
    reserve = max(return_reserve_minutes, _TRAVEL_MINUTES)
    marker = {"spring_onion_outing": operation_id}

    async def decide(state: Data, _plan: object, records: list[Data], read: ReadTool) -> PlannedAction | None:
        if state.get("game_date") != _DATE:
            raise SeasonPaused("spring_onion_wrong_date")
        _require_free_player(state)
        intents = [row for row in records if row["status"] == "intent" and row["game_date"] == _DATE
                   and _mapping(row.get("metadata")).get("spring_onion_outing") == operation_id]
        picked = sum(_picked(row, records) for row in intents if row["evidence"].get("tool") == "farm_harvest")
        returning = next((row["metadata"]["return_reason"] for row in intents
                          if "return_reason" in row["metadata"]), None)
        location = state.get("map_id")
        if picked >= target_count:
            returning = "target_met"

        if returning is None and location in _OUTBOUND:
            legs = 2 if location == "FarmHouse" else 1
            reason = _stop_reason(state, reserve + legs * _TRAVEL_MINUTES + _PICK_MINUTES, deadline, stamina_reserve)
            if reason:
                raise SeasonPaused(reason)
            return replace(_observed_route(state, _OUTBOUND, reason="spring_onion_route_unavailable"),
                           goal_id=goal_id, metadata=marker)

        if returning is None and location == "Forest":
            returning = _stop_reason(state, reserve + _PICK_MINUTES, deadline, stamina_reserve)
            if returning is None:
                tiles = [row for row in _rows(state.get("tiles")) or () if _is_onion(row)]
                if not tiles and survey:
                    reply = await read("observe", {"targets": survey})
                    fresh = _mapping(reply.get("observation"))
                    player, observed_player = (_mapping(frame.get("player")) for frame in (state, fresh))
                    if (not _newer(state, fresh) or fresh.get("map_id") != location
                            or any(player.get(axis) != observed_player.get(axis) for axis in ("x", "y"))):
                        raise SeasonPaused("spring_onion_survey_unverified")
                    _require_free_player(fresh)
                    state = fresh
                    returning = _stop_reason(state, reserve + _PICK_MINUTES, deadline, stamina_reserve)
                    tiles = [row for row in _rows(state.get("tiles")) or () if _is_onion(row)]
                if returning is None and tiles:
                    target = {key: tiles[0][key] for key in ("map_id", "x", "y")}
                    return PlannedAction(goal_id, "farm_harvest", {"target": target}, metadata=marker)
                returning = returning or "spring_onion_not_observed"

        if location == "Forest":
            homeward = _observed_route(state, _HOMEWARD, reason="spring_onion_return_route_unavailable")
            return replace(homeward, goal_id=goal_id, metadata={**marker, "return_reason": returning})
        if location == "Farm" and returning == "target_met":
            clock = _clock_minutes(state.get("game_time"))
            if clock is None or clock > deadline:
                raise SeasonPaused("spring_onion_return_unverified")
            return None
        raise SeasonPaused(returning or "spring_onion_route_unavailable")

    return decide
