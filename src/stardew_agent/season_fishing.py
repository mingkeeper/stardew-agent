"""Observed Mountain Lake fishing and return to the farm with the original Bamboo Pole."""

from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from dataclasses import replace
from math import isfinite

from .contracts import TileRef
from .host_economy import _inventory, _mapping, _newer, _number, _rows
from .season_loop import COMPLETED_ACTION_STATUSES, Data, PlannedAction, ReadTool, SeasonPaused

_BAMBOO_POLE = "(T)BambooPole"
_ROUTE = {
    "FarmHouse": ("Farm",), "Farm": ("Backwoods", "BusStop"), "Backwoods": ("Mountain",),
    "BusStop": ("Town",), "Beach": ("Town",), "SeedShop": ("Town",), "Town": ("Mountain",),
}
_MIN_CAST_ENERGY = 8  # Level-zero cast cost, https://stardewvalleywiki.com/Fishing#Energy
_DIRECTIONS = ((0, -1), (1, 0), (0, 1), (-1, 0))
_TARGET_BATCH = 16
_SURVEY_STEP = 8
_MAX_SURVEY_RADIUS = 48
_MAX_SURVEY_MOVES = 24
_Point = tuple[int, int]


def _observed_route(
    state: Data, routes: dict[str, tuple[str, ...]] = _ROUTE, *, reason: str = "fishing_route_unavailable",
) -> PlannedAction:
    location = state.get("map_id")
    exits = _rows(state.get("exits")) or ()
    for destination in routes.get(location, ()):
        for row in exits:
            target = _mapping(row.get("destination"))
            if (row.get("available") is True and _mapping(row.get("target")).get("map_id") == location
                    and target.get("map_id") == destination
                    and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
                return PlannedAction(None, "travel_to", {"target": dict(target)})
    raise SeasonPaused(reason)


def _require_fishing_control(state: Data) -> None:
    event = _mapping(_mapping(state.get("social")).get("event_state"))
    if (state.get("menu") is not None or state.get("menu_state") or state.get("fishing")
            or event.get("active") is True or event.get("controllable") is False):
        raise SeasonPaused("fishing_player_busy")


def _require_rod_and_capacity(state: Data) -> int:
    inventory = _inventory(state.get("inventory"))
    if inventory is None:
        raise SeasonPaused("fishing_inventory_unknown")
    rod = inventory.find(_BAMBOO_POLE)
    if rod is None:
        raise SeasonPaused("fishing_rod_missing")
    slots = {item.slot for item in inventory.items}
    capacity = inventory.capacity
    if not capacity or len(slots) != len(inventory.items) or any(slot is None or slot >= capacity for slot in slots):
        raise SeasonPaused("fishing_inventory_unknown")
    if rod.slot is None or rod.slot > 255 or rod.quantity != 1:
        raise SeasonPaused("fishing_inventory_unknown")
    if len(slots) == capacity:
        raise SeasonPaused("fishing_inventory_full")
    energy = _mapping(state.get("player")).get("energy")
    if type(energy) not in {int, float} or not isfinite(energy):
        raise SeasonPaused("fishing_energy_unknown")
    if energy < _MIN_CAST_ENERGY:
        raise SeasonPaused("fishing_energy_low")
    return rod.slot


def _tile_observed(state: Data, point: TileRef, flag: str) -> bool:
    return any(all(row.get(key) == value for key, value in point.to_dict().items())
               and all(row.get(field) is True for field in ("same_frame", "in_bounds", flag))
               for row in _rows(state.get("tiles")) or ())


def _mountain_tiles(state: Data) -> dict[_Point, Data]:
    return {(row["x"], row["y"]): row for row in _rows(state.get("tiles")) or ()
            if row.get("map_id") == "Mountain" and row.get("same_frame") is True and row.get("in_bounds") is True
            and _number(row.get("x")) is not None and _number(row.get("y")) is not None}


def _reachable_stands(origin: _Point, tiles: dict[_Point, Data]) -> dict[_Point, int]:
    if tiles.get(origin, {}).get("walkable") is not True:
        return {}
    pending, distances = deque([origin]), {origin: 0}
    while pending:
        x, y = pending.popleft()
        for dx, dy in _DIRECTIONS:
            neighbor = (x + dx, y + dy)
            if neighbor not in distances and tiles.get(neighbor, {}).get("walkable") is True:
                distances[neighbor] = distances[x, y] + 1
                pending.append(neighbor)
    return distances


def _full_casts(state: Data, rod_slot: int, tiles: dict[_Point, Data]) -> Iterator[tuple[_Point, _Point]]:
    items = _rows(_mapping(state.get("inventory")).get("items")) or ()
    rod = next((item for item in items if item.get("slot") == rod_slot and item.get("item_id") == _BAMBOO_POLE), {})
    profile = _mapping(_mapping(rod.get("fishing_rod")).get("full_cast"))
    player = _mapping(state.get("player"))
    x, y = _number(player.get("x")), _number(player.get("y"))
    pixel_x, pixel_y = _number(profile.get("standing_x")), _number(profile.get("standing_y"))
    horizontal, vertical = _number(profile.get("horizontal_pixels")), _number(profile.get("vertical_pixels"))
    if (profile.get("game_version") != "1.6.15" or x is None or y is None or pixel_x is None or pixel_y is None
            or (pixel_x // 64, pixel_y // 64) != (x, y) or vertical not in range(192, 449, 64)
            or horizontal != vertical + 56):
        raise SeasonPaused("fishing_cast_basis_unknown")

    origin = (x, y)
    for sx, sy in _reachable_stands(origin, tiles):
        for dx, dy in _DIRECTIONS:
            if (sx, sy) == origin:
                landing = ((pixel_x + dx * horizontal) // 64, (pixel_y + dy * vertical) // 64)
            elif dx == 0:
                # Vertical full casts cover whole tiles even if the walking endpoint is off-center.
                landing = (sx, sy + dy * (vertical // 64))
            else:
                continue
            yield (sx, sy), landing


def _select_full_cast(state: Data, rod_slot: int) -> tuple[TileRef, TileRef, int]:
    tiles = _mountain_tiles(state)
    for stand, landing in _full_casts(state, rod_slot, tiles):
        if tiles.get(landing, {}).get("fishable") is True:
            return TileRef("Mountain", *stand), TileRef("Mountain", *landing), 100
    raise SeasonPaused("fishing_spot_unverified")


def _verified_fish(intent: Data, after: Data, receipt: Data) -> bool:
    before = intent["evidence"]["before"]
    args = intent["evidence"]["arguments"]
    details = _mapping(receipt.get("after"))
    caught = _rows(details.get("items"))
    landed = _mapping(details.get("landed"))
    if (receipt.get("status") != "succeeded" or receipt.get("reason") not in {"fish_caught", "treasure_caught"}
            or details.get("catch_kind") != "fish" or details.get("pending_items") not in (None, [])
            or not all(receipt.get(key) == args.get(key) for key in ("operation_id", "session_id", "control_epoch"))
            or not all(landed.get(axis) == args["target"][axis] for axis in ("x", "y"))
            or not _newer(before, after) or caught is None or len(caught) != 1):
        return False
    item = caught[0]
    item_id = item.get("item_id")
    quality = _number(item.get("quality"))
    quantity = _number(item.get("quantity"))
    old_bag = _inventory(before.get("inventory"))
    new_bag = _inventory(after.get("inventory"))
    if (not isinstance(item_id, str) or not item_id or quality is None or not quantity
            or old_bag is None or new_bag is None):
        return False
    old = old_bag.quantity_of(item_id, quality=quality)
    new = new_bag.quantity_of(item_id, quality=quality)
    return old is not None and new is not None and new - old == quantity


def _require_verified_catch(intent: Data, records: Sequence[Data]) -> int:
    op = intent["operation_id"]
    relevant = [row for row in records if row["operation_id"] == op]
    receipt = next((row["evidence"]["receipt"] for row in reversed(relevant) if row["status"] == "receipt"), {})
    done = next((row for row in reversed(relevant) if row["status"] in COMPLETED_ACTION_STATUSES), None)
    if done is None:
        raise SeasonPaused("fishing_cast_pending")
    if not _verified_fish(intent, done["evidence"]["after"], receipt):
        raise SeasonPaused("fishing_catch_unverified")
    return receipt["after"]["items"][0]["quantity"]


def decide_mountain_fishing(
    state: Data, records: Sequence[Data], *, operation_id: str,
    stand: TileRef | None = None, target: TileRef | None = None, cast_power: int | None = None,
    goal_id: str | None = None,
) -> PlannedAction | None:
    """Return one travel, stand or cast action, or finish once the fish is in the bag.

    With no explicit cast, choose a reachable stand and a native full-power landing
    from the same snapshot. An explicitly calibrated cast still requires both tiles
    in one observation. The bridge checks the actual landing. Reuse operation_id
    for this cast across resumes. This policy leaves any sale to its caller.
    """
    explicit = any(value is not None for value in (stand, target, cast_power))
    if not operation_id or (explicit and (
        stand is None or target is None or stand.map_id != "Mountain" or target.map_id != "Mountain" or stand == target
        or any(_number(value) is None for value in (stand.x, stand.y, target.x, target.y))
        or (stand.x != target.x and stand.y != target.y) or _number(cast_power) is None or not 10 <= cast_power <= 100
    )):
        raise ValueError("山湖抛竿需要同轴的山湖站位和水格、有效力度与单竿编号")

    intent = next((row for row in records if row["status"] == "intent"
                   and row["evidence"].get("tool") == "fish_once"
                   and _mapping(row.get("metadata")).get("mountain_cast") == operation_id), None)
    if intent is not None:
        args = intent["evidence"]["arguments"]
        if explicit and (args.get("target") != target.to_dict() or args.get("cast_power") != cast_power
                         or (args.get("stand_x"), args.get("stand_y")) != (stand.x, stand.y)):
            raise SeasonPaused("fishing_cast_changed")
        _require_verified_catch(intent, records)
        return None

    rod_slot = _require_rod_and_capacity(state)
    _require_fishing_control(state)
    if state.get("map_id") != "Mountain":
        return _observed_route(state)
    if not explicit:
        stand, target, cast_power = _select_full_cast(state, rod_slot)
    if not _tile_observed(state, stand, "walkable") or not _tile_observed(state, target, "fishable"):
        raise SeasonPaused("fishing_spot_unverified")
    player = _mapping(state.get("player"))
    if any(player.get(axis) != value for axis, value in stand.to_dict().items()):
        return PlannedAction(None, "move_to", {"target": stand.to_dict()})
    return PlannedAction(goal_id, "fish_once", {
        "stand_x": stand.x, "stand_y": stand.y, "target": target.to_dict(), "rod_slot": rod_slot,
        "rod_id": _BAMBOO_POLE, "cast_power": cast_power, "bite_timeout_seconds": 45,
    }, metadata={"mountain_cast": operation_id})


async def decide_mountain_fishing_with_search(
    state: Data, records: Sequence[Data], read: ReadTool, *,
    operation_id: str, goal_id: str | None = None,
) -> PlannedAction | None:
    """Find one full cast using targeted observations and journaled same-map moves.

    Only a fresh connected path authorizes a move. Distant water samples help
    choose where to explore, and each cast still needs its own same-frame proof.
    """
    def decide(frame: Data) -> PlannedAction | None:
        try:
            return decide_mountain_fishing(frame, records, operation_id=operation_id, goal_id=goal_id)
        except SeasonPaused as error:
            if str(error) != "fishing_spot_unverified":
                raise
            return None

    try:
        action = decide_mountain_fishing(state, records, operation_id=operation_id, goal_id=goal_id)
    except SeasonPaused as error:
        if str(error) != "fishing_spot_unverified":
            raise
        action = None
    else:
        if action is None or action.tool != "move_to":
            return action

    player = _mapping(state.get("player"))
    origin = (player["x"], player["y"])
    moves = [_mapping(row.get("metadata")) for row in records if row["status"] in COMPLETED_ACTION_STATUSES
             and _mapping(row.get("metadata")).get("mountain_search") == operation_id]
    visited = {origin, *(tuple(move["origin"]) for move in moves)}

    def movement(target: _Point, hint: _Point) -> PlannedAction:
        if len(moves) >= _MAX_SURVEY_MOVES or target in visited:
            raise SeasonPaused("fishing_search_exhausted")
        return PlannedAction(None, "move_to", {"target": TileRef("Mountain", *target).to_dict()},
                             metadata={"mountain_search": operation_id, "origin": list(origin), "water": list(hint)})

    def suggested_move(action: PlannedAction, frame: Data) -> PlannedAction:
        target = action.arguments["target"]
        _, landing, _ = _select_full_cast(frame, _require_rod_and_capacity(frame))
        return movement((target["x"], target["y"]), (landing.x, landing.y))

    if action is not None:
        return suggested_move(action, state)

    async def observe(points: list[_Point]) -> AsyncIterator[Data]:
        nonlocal state
        for start in range(0, len(points), _TARGET_BATCH):
            batch = [TileRef("Mountain", *point).to_dict() for point in points[start:start + _TARGET_BATCH]]
            sample = _mapping((await read("observe", {"targets": batch})).get("observation"))
            player = _mapping(sample.get("player"))
            if (not _newer(state, sample) or sample.get("map_id") != "Mountain"
                    or (player.get("x"), player.get("y")) != origin):
                raise SeasonPaused("fishing_search_context_changed")
            state = sample
            yield state

    def distance(point: _Point, reference: _Point) -> int:
        return abs(point[0] - reference[0]) + abs(point[1] - reference[1])

    def find_water(frame: Data) -> _Point | None:
        return min((point for point, tile in _mountain_tiles(frame).items() if tile.get("fishable") is True),
                   key=lambda point: (distance(point, origin), point), default=None)

    tiles = _mountain_tiles(state)
    landings = list(dict.fromkeys(landing for _, landing in
                                 _full_casts(state, _require_rod_and_capacity(state), tiles)
                                 if min(landing) >= 0 and landing not in tiles))
    if moves:
        water = tuple(moves[-1]["water"])
        if water not in landings:
            landings.insert(0, water)
    hint = find_water(state)
    async for sample in observe(landings):
        action = decide(sample)
        if action is not None:
            return suggested_move(action, sample) if action.tool == "move_to" else action
        if hint is None:
            hint = find_water(sample)

    if hint is None:
        x, y = origin
        for radius in range(_SURVEY_STEP, _MAX_SURVEY_RADIUS + 1, _SURVEY_STEP):
            ring = [(x + dx, y + dy) for dx in range(-radius, radius + 1, _SURVEY_STEP)
                    for dy in range(-radius, radius + 1, _SURVEY_STEP)
                    if max(abs(dx), abs(dy)) == radius and min(x + dx, y + dy) >= 0]
            async for sample in observe(ring):
                action = decide(sample)
                if action is not None:
                    return suggested_move(action, sample) if action.tool == "move_to" else action
                observed = find_water(sample)
                if observed is not None and (hint is None or distance(observed, origin) < distance(hint, origin)):
                    hint = observed
            if hint is not None:
                break
    if hint is None:
        raise SeasonPaused("fishing_water_unobserved")
    distances = _reachable_stands(origin, _mountain_tiles(state))
    target = min(distances.keys() - visited,
                 key=lambda point: (distance(point, hint), -distances[point], point), default=None)
    if target is None:
        raise SeasonPaused("fishing_search_exhausted")
    return movement(target, hint)


_HOMEWARD = {
    "Mountain": ("Backwoods", "Town"), "Backwoods": ("Farm",),
    "Town": ("BusStop",), "BusStop": ("Farm",), "Beach": ("Town",), "SeedShop": ("Town",),
}
# The bridge's 115s travel/cast and 25s movement limits, rounded up on the base game clock.
_OUTING_ACTION_MINUTES = {"fish_once": 180, "travel_to": 180, "move_to": 40}
_OUTING_STOP_REASONS = {
    "fishing_inventory_full", "fishing_energy_low", "fishing_search_exhausted", "fishing_water_unobserved",
    "fishing_return_time_reserved",
}


def _clock_minutes(value: object) -> int | None:
    time = _number(value)
    if time is None or not 600 <= time <= 2600 or time % 100 >= 60:
        return None
    return time // 100 * 60 + time % 100


async def decide_mountain_fishing_outing(
    state: Data, records: Sequence[Data], read: ReadTool, *, operation_id: str, target_catches: int,
    return_by: int, return_reserve_minutes: int, goal_id: str | None = None,
) -> PlannedAction | None:
    """Use as a SeasonLoop policy with the same journal and arguments across resumes.

    target_catches counts verified additions to the bag. return_by is an HHMM
    arrival deadline. Supply a return budget in game minutes covering the way
    home, including any alternate route. Reaching the target and returning on
    time completes the outing. An early return pauses at the farm with the
    reason in the journal. Selling fish belongs to the caller.
    """
    deadline = _clock_minutes(return_by)
    if (not operation_id or not _number(target_catches) or deadline is None
            or not _number(return_reserve_minutes)):
        raise ValueError("钓鱼行程需要操作编号、正数鱼获目标、返场时刻和正数回程分钟")

    return await _decide_mountain_fishing_outing(
        state, records, read, operation_id=operation_id, deadline=deadline,
        return_reserve_minutes=return_reserve_minutes, goal_id=goal_id,
        stop=lambda _frame, caught, _casts: "target_met" if caught >= target_catches else None,
    )


async def _decide_mountain_fishing_outing(
    state: Data, records: Sequence[Data], read: ReadTool, *, operation_id: str, deadline: int,
    return_reserve_minutes: int, goal_id: str | None, stop: Callable[[Data, int, int], str | None],
) -> PlannedAction | None:
    def remaining_minutes(frame: Data) -> int:
        clock = _clock_minutes(frame.get("game_time"))
        if clock is None:
            raise SeasonPaused("fishing_outing_time_unknown")
        return deadline - clock

    intents = [row for row in records if row["status"] == "intent"
               and _mapping(row.get("metadata")).get("mountain_outing") == operation_id]
    catches = [row for row in intents if row["evidence"]["tool"] == "fish_once"]
    caught = sum(_require_verified_catch(intent, records) for intent in catches)
    returning = next((_mapping(row.get("metadata"))["return_reason"] for row in intents
                      if "return_reason" in _mapping(row.get("metadata"))), None)

    returning = stop(state, caught, len(catches)) or returning
    if returning is None and remaining_minutes(state) <= return_reserve_minutes:
        returning = "fishing_return_time_reserved"

    if returning is None:
        async def read_latest(tool: str, args: Data) -> Data:
            nonlocal state
            reply = await read(tool, args)
            sample = _mapping(reply.get("observation"))
            current, observed = _mapping(state.get("player")), _mapping(sample.get("player"))
            if (_newer(state, sample) and sample.get("map_id") == state.get("map_id")
                    and all(current.get(axis) == observed.get(axis) for axis in ("x", "y"))):
                previous, remaining = remaining_minutes(state), remaining_minutes(sample)
                if remaining > previous:
                    raise SeasonPaused("game_time_rollback")
                state = sample
                if remaining <= return_reserve_minutes:
                    raise SeasonPaused("fishing_return_time_reserved")
            return reply

        try:
            action = await decide_mountain_fishing_with_search(
                state, records, read_latest, operation_id=f"{operation_id}:cast:{len(catches) + 1}", goal_id=goal_id,
            )
        except SeasonPaused as error:
            returning = str(error)
            if returning not in _OUTING_STOP_REASONS:
                raise
        else:
            if action is None:
                raise SeasonPaused("fishing_outing_journal_mismatch")
            time_needed = _OUTING_ACTION_MINUTES[action.tool]
            if action.tool == "travel_to":
                time_needed += _OUTING_ACTION_MINUTES["fish_once"]
            if remaining_minutes(state) >= return_reserve_minutes + time_needed:
                return replace(action, metadata={**action.metadata, "mountain_outing": operation_id})
            returning = "fishing_return_time_reserved"

    if state.get("map_id") in {"Farm", "FarmHouse"}:
        if remaining_minutes(state) < 0:
            raise SeasonPaused("fishing_return_late")
        if returning == "target_met":
            return None
        raise SeasonPaused(returning)

    _require_fishing_control(state)
    homeward = _observed_route(state, _HOMEWARD, reason="fishing_return_route_unavailable")
    return replace(homeward, metadata={"mountain_outing": operation_id, "return_reason": returning})
