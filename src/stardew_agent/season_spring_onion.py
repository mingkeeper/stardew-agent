"""One explicitly authorized Spring 1 spring onion outing."""

from collections.abc import Iterator, Sequence
from dataclasses import replace
from math import isfinite

from .contracts import TileRef
from .host_economy import _inventory, _mapping, _newer, _number, _quantity, _rows
from .season.shopping_progress import journal_snapshot
from .season_fishing import _DIRECTIONS, _OUTING_ACTION_MINUTES, _clock_minutes, _observed_route, _reachable_stands
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, tile_at

SPRING_ONION = "(O)399"
_DATE = "Spring 1, Year 1"
_OUTBOUND = {"FarmHouse": ("Farm",), "Farm": ("Forest",)}
_HOMEWARD = {"Forest": ("Farm",)}
_TRAVEL_MINUTES = _OUTING_ACTION_MINUTES["travel_to"]
_PICK_MINUTES = _OUTING_ACTION_MINUTES["move_to"]
_MAX_SEARCH_MOVES = 24
# Forest.DayUpdate samples clump origins east of x=69 and south of y=67.
_SPAWN_MIN_X, _SPAWN_MIN_Y = 70, 68
_Point = tuple[int, int]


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


def _point(row: Data) -> _Point:
    return row["x"], row["y"]


def _neighbors(point: _Point) -> Iterator[_Point]:
    x, y = point
    return ((x + dx, y + dy) for dx, dy in _DIRECTIONS)


def _walkable(tile: Data) -> bool:
    return (tile.get("map_id") == "Forest" and tile.get("same_frame") is True and tile.get("in_bounds") is True
            and tile.get("walkable") is True and tile.get("kind") != "obstacle")


def spring_onion_search_source_matches(action: PlannedAction, state: Data) -> bool:
    """Guard the original tile and clock again immediately before a search write."""
    source = action.metadata["spring_onion_search_source"]
    if (state.get("map_id") != "Forest" or state.get("game_date") != _DATE
            or list(_point(state["player"])) != source["origin"]
            or _stop_reason(state, source["time_needed"], source["deadline"], source["stamina_reserve"])):
        return False
    _require_free_player(state)
    target = action.arguments["target"]
    tile = tile_at(state, target)
    if action.tool == "farm_harvest":
        return _is_onion(tile) and _point(target) in _neighbors(_point(state["player"]))
    return _walkable(tile)


def _forest_tiles(state: Data) -> dict[_Point, Data]:
    return {_point(tile): tile for tile in _rows(state.get("tiles")) or ()
            if tile.get("map_id") == "Forest" and tile.get("same_frame") is True
            and all(_number(tile.get(axis)) is not None for axis in ("x", "y"))}


def _search_step(state: Data, visited: set[_Point]) -> tuple[str, _Point] | None:
    origin = _point(state["player"])
    tiles = _forest_tiles(state)
    reachable = _reachable_stands(origin, {point: tile for point, tile in tiles.items() if _walkable(tile)})
    stands = [(reachable[stand], onion, stand) for onion, tile in tiles.items() if _is_onion(tile)
              for stand in _neighbors(onion) if stand in reachable and (stand == origin or stand not in visited)]
    if stands:
        _, onion, stand = min(stands)
        return ("farm_harvest", onion) if stand == origin else ("move_to", stand)

    def rank(point: _Point) -> tuple[int, int, int, _Point]:
        x, y = point
        gap = max(_SPAWN_MIN_X - x, 0) + max(_SPAWN_MIN_Y - y, 0)
        if origin[1] >= _SPAWN_MIN_Y + 12:
            distance_from_explored = min(abs(x - vx) + abs(y - vy) for vx, vy in visited)
            return gap, -distance_from_explored, -x, point
        return gap, abs(x - _SPAWN_MIN_X), -reachable[point], point

    frontier = (point for point in reachable.keys() - visited
                if any(min(neighbor) >= 0 and neighbor not in tiles for neighbor in _neighbors(point)))
    target = min(frontier, key=rank, default=None)
    return ("move_to", target) if target is not None else None


async def _search_frame(state: Data, read: ReadTool) -> Data:
    x, y = _point(state["player"])
    tiles = _forest_tiles(state)
    # Extend the visible cross by at most 16 tiles. The bridge returns the
    # default neighborhood and all requested tiles in one frame.
    probes = [(x + dx * step, y + dy * step) for step in range(1, 9) for dx, dy in _DIRECTIONS]
    targets = [TileRef("Forest", *point).to_dict() for point in probes if min(point) >= 0 and point not in tiles][:16]
    if not targets:
        return state
    fresh = _mapping((await read("observe", {"targets": targets})).get("observation"))
    if not _newer(state, fresh) or fresh.get("map_id") != "Forest" or _point(fresh["player"]) != (x, y):
        raise SeasonPaused("spring_onion_survey_unverified")
    _require_free_player(fresh)
    return fresh


def make_spring_onion_decider(
    *, operation_id: str, target_count: int, return_by: int, return_reserve_minutes: int,
    stamina_reserve: int, survey_tiles: Sequence[TileRef] = (), goal_id: str | None = None,
) -> Decide:
    """Build a SeasonLoop policy for Spring 1 and reuse its arguments on resume.

    The count authorizes net new onions. Supply an HHMM deadline, a return
    allowance in game minutes and up to 16 optional Forest coordinates to read
    when the default observation has no mature onion. Omit coordinates to
    search from the observed Forest entry and walk only confirmed paths.
    Completion requires the target and an on-time return to Farm.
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
            _observed_route(state, _HOMEWARD, reason="spring_onion_return_route_unavailable")
            returning = _stop_reason(state, reserve + _PICK_MINUTES, deadline, stamina_reserve)
            if returning is None and not survey:
                moves = [row for row in intents if row["evidence"]["tool"] == "move_to"]
                origin = _point(state["player"])
                visited = {origin, *(_point(row["evidence"]["arguments"]["target"]) for row in moves),
                           *(tuple(row["metadata"]["spring_onion_search_source"]["origin"]) for row in moves)}
                action = _search_step(state, visited)
                if action is None or action[0] == "move_to":
                    state = await _search_frame(state, read)
                    _observed_route(state, _HOMEWARD, reason="spring_onion_return_route_unavailable")
                    action = _search_step(state, visited)
                if action is not None and (action[0] != "move_to" or len(moves) < _MAX_SEARCH_MOVES):
                    tool, target = action
                    time_needed = reserve + _PICK_MINUTES * (2 if tool == "move_to" else 1)
                    returning = _stop_reason(state, time_needed, deadline, stamina_reserve)
                    if returning is None:
                        source = {"origin": list(origin), "time_needed": time_needed,
                                  "deadline": deadline, "stamina_reserve": stamina_reserve}
                        return PlannedAction(goal_id, tool, {"target": TileRef("Forest", *target).to_dict()},
                                             metadata={**marker, "spring_onion_search_source": source})
                returning = returning or _stop_reason(state, reserve + _PICK_MINUTES, deadline, stamina_reserve)
                returning = returning or "spring_onion_search_exhausted"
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
