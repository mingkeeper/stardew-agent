"""Prepare and use a bounded set of farm plots for the Egg Festival purchase."""

from collections import deque
from math import isfinite

from .contracts import TileRef
from .host_economy import _mapping, _number, verify_purchase
from .season.festival import _STRAWBERRY_SEED
from .season_farm_plots import _farm_reachability, _neighbors, _point
from .season_fishing import _clock_minutes
from .season_loop import COMPLETED_ACTION_STATUSES, Data, PlannedAction, SeasonPaused, _equivalent_item, quantity, ref
from .season_spring_planting import _planting_journal

_DAY = "Spring 13, Year 1"
_PREPARE = "strawberry_farm_prepare"
_ACTION_MINUTES = 10
_STEP_MINUTES = 1
_SWING_ENERGY = 2


def _scope(state: Data, records: list[Data]) -> Data:
    if state["game_date"] != _DAY or state["map_id"] != "Farm":
        raise SeasonPaused("strawberry_farm_wrong_location_or_date")
    if state.get("menu") is not None or state.get("menu_state") or state.get("fishing"):
        raise SeasonPaused("strawberry_farm_player_busy")
    started = records[0] if records else {}
    scope = {"run_id": started.get("run_id"), "save_id": state["save_key"], "farmer_id": state["player"]["farmer_id"]}
    if (started.get("status") != "started" or not scope["run_id"]
            or any(started.get(key) != value for key, value in scope.items())):
        raise SeasonPaused("strawberry_farm_journal_unverified")
    return scope


def _stock(state: Data) -> int:
    stock = quantity(state["inventory"]["items"], _STRAWBERRY_SEED)
    if stock is None:
        raise SeasonPaused("strawberry_seed_stock_unknown")
    return stock


def _resources(state: Data) -> tuple[float, bool, int, int]:
    player = state["player"]
    energy = player.get("energy")
    now = _clock_minutes(state.get("game_time"))
    if type(energy) not in (int, float) or not isfinite(energy) or now is None:
        raise SeasonPaused("strawberry_farm_resources_unknown")
    tools = {name for item in state["inventory"]["items"] if (item.get("quantity") or 0) > 0
             and isinstance(name := item.get("item_id"), str) and name.startswith("(T)")}
    water = _number(player.get("watering_can_water")) if any(name.endswith("WateringCan") for name in tools) else 0
    if water is None:
        raise SeasonPaused("spring_watering_can_unknown")
    return energy, any(name.endswith("Hoe") for name in tools), water, now


def _land(state: Data):
    # Prefer the actual farmer collision observation when the bridge has it.
    sample = {**state, "tiles": [{**tile, "walkable": tile.get("route_passable", tile.get("walkable"))}
                                for tile in state["tiles"]]}
    tiles, reachable = _farm_reachability(sample)
    if not reachable:
        raise SeasonPaused("farm_observation_unverified")
    reserved = {_point(state["player"])}
    for group in ("exits", "interactions"):
        for row in state.get(group) or ():
            reserved.update(_point(row.get(key)) for key in ("target", "approach"))
    return tiles, reachable, reserved


def _distance(start, reachable):
    distances = {start: 0}
    frontier = deque([start])
    while frontier:
        point = frontier.popleft()
        for step in _neighbors(point):
            if step in reachable and step not in distances:
                distances[step] = distances[point] + 1
                frontier.append(step)
    return distances


def _available(tile: Data) -> bool:
    return (tile.get("in_bounds") is True and tile.get("kind") not in {"water", "obstacle"}
            and not tile.get("obstacle") and tile.get("water_source") is not True)


def _action(tool: str, target: dict, stand: dict, state: Data, metadata: Data) -> PlannedAction:
    if ref(state["player"]) != ref(stand):
        return PlannedAction(None, "move_to", {"target": stand}, metadata=metadata)
    args = {"target": target}
    if tool == "farm_plant":
        args["seed_id"] = _STRAWBERRY_SEED
    return PlannedAction(None, tool, args, metadata=metadata)


def prepare_strawberry_farm(
    state: Data, records: list[Data], *, round_id: str, return_entry: Data, return_by: int,
    prepare_by: int, finish_by: int,
) -> tuple[PlannedAction | None, Data]:
    """Prepare one tile. Only a None action yields the manifest to use for buying.

    The host supplies a reachable Farm return tile and HHMM time bounds.
    Capacity budgets each planned single-tile action as ten game minutes,
    walking at one minute per tile and each till/water swing at two stamina.
    Per-plot return walks go via the entry for a conservative comparison.
    Finish-by is an exclusive cutoff.
    """
    scope = _scope(state, records)
    entry = _point(return_entry)
    prepare, arrival, finish = map(_clock_minutes, (prepare_by, return_by, finish_by))
    if (not isinstance(round_id, str) or not round_id.strip() or entry is None
            or None in (prepare, arrival, finish) or not prepare < arrival < finish):
        raise ValueError("草莓准备需要批次、返场入口及有序的退场、返场和播浇时刻")
    energy, hoe, water, now = _resources(state)
    tiles, reachable, reserved = _land(state)
    if entry not in reachable:
        raise SeasonPaused("strawberry_return_entry_unverified")
    blocked = {ref(row["evidence"]["target"]) for row in records if row["status"] == "blocked"
               and row["game_date"] == _DAY and row.get("metadata", {}).get(_PREPARE) == round_id}
    prep_distance = _distance(_point(state["player"]), reachable)
    return_distance = _distance(entry, reachable)
    candidates = []
    for point in reachable - reserved - {entry}:
        tile = tiles[point]
        target = TileRef("Farm", *point)
        if ("crop" not in tile or tile["crop"] is not None or target in blocked or not _available(tile)):
            continue
        tilled = tile.get("has_hoe_dirt") is True
        if not tilled and (not hoe or tile.get("has_hoe_dirt") is not False or tile.get("tillable") is not True):
            continue
        if tilled and type(tile.get("watered")) is not bool:
            continue
        stands = [stand for stand in _neighbors(point) if stand in reachable and TileRef("Farm", *stand) not in blocked]
        if not stands:
            continue
        stand = min(stands, key=lambda point: (return_distance[point], prep_distance[point], point))
        dry = tile.get("watered") is not True
        night_minutes = 2 * _STEP_MINUTES * return_distance[stand] + _ACTION_MINUTES * (1 + dry)
        candidates.append((not tilled, night_minutes, prep_distance[stand], point, stand, dry))

    plots = []
    minutes = finish - arrival
    action = None
    for untilled, night_minutes, steps, point, stand, dry in sorted(candidates):
        stamina = _SWING_ENERGY * (int(dry) + int(untilled))
        if minutes <= night_minutes or energy < stamina or water < int(dry):
            continue
        target, standing = (TileRef("Farm", *position).to_dict() for position in (point, stand))
        if untilled:
            if now + steps * _STEP_MINUTES + _ACTION_MINUTES <= prepare:
                action = _action("farm_till", target, standing, state, {_PREPARE: round_id})
                break
            continue
        plots.append(target)
        minutes -= night_minutes
        energy -= stamina
        water -= int(dry)
    return action, {**scope, "round_id": round_id, "game_date": _DAY, "finish_by": finish_by,
                    "session_id": state["session_id"], "seq": state["seq"], "plots": plots, "capacity": len(plots)}


def _verified_purchase(records: list[Data], operation: str, prepared: Data, state: Data) -> tuple[int, int]:
    rows = [row for row in records if row.get("operation_id") == operation and row["game_date"] == _DAY]
    intent = next((row for row in rows if row["status"] == "intent" and row["evidence"].get("tool") == "shop_buy"), None)
    done = next((row for row in rows if row["status"] in COMPLETED_ACTION_STATUSES
                 and row["evidence"].get("tool") == "shop_buy" and row["evidence"].get("verified_by") == "observation"), None)
    receipt = next((row["evidence"].get("receipt") for row in rows if row["status"] == "receipt"), None)
    if not intent or not done or not receipt:
        raise SeasonPaused("strawberry_purchase_unverified")
    details = intent["evidence"]
    before, args = details["before"], details["arguments"]
    after = done["evidence"]["after"]
    order = [_number(frame.get("seq")) for frame in (prepared, before, after, state)]
    festival = _mapping(_mapping(before.get("special")).get("festival"))
    menu = _mapping(before.get("menu_state"))
    shop = _mapping(menu.get("shop"))
    offer = next((row for row in shop.get("entries", ()) if row["id"] == args.get("offer_id")), {})
    count = args.get("quantity")
    if (any(seq is None for seq in order) or not order[0] < order[1] < order[2] < order[3]
            or any(frame.get("session_id") != state["session_id"] for frame in (prepared, before, after))
            or before.get("save_key") != state["save_key"] or before.get("game_date") != _DAY
            or _mapping(before.get("player")).get("farmer_id") != state["player"]["farmer_id"]
            or festival.get("id") != "festival_spring13" or offer.get("item_id") != _STRAWBERRY_SEED
            or not args.get("menu_id") or menu.get("id") != args["menu_id"] or shop.get("currency") != 0
            or receipt.get("status") != "succeeded" or receipt.get("reason") != "purchased"
            or receipt.get("operation_id") != operation or args.get("operation_id") != operation
            or any(receipt.get(key) != before.get(key) or args.get(key) != before.get(key)
                   for key in ("session_id", "control_epoch"))
            or _mapping(receipt.get("after")).get("quantity") != count
            or verify_purchase(before, after, _STRAWBERRY_SEED, args) is not True):
        raise SeasonPaused("strawberry_purchase_unverified")
    return count, _stock(before)


def decide_strawberry_planting(
    state: Data, records: list[Data], *, prepared: Data, purchase_operation_id: str,
) -> PlannedAction | None:
    """Enter on the Farm after verified festival checkout; retain the same manifest and purchase ID."""
    scope = _scope(state, records)
    if (any(prepared.get(key) != value for key, value in scope.items()) or prepared.get("game_date") != _DAY
            or not isinstance(prepared.get("plots"), list) or not isinstance(prepared.get("round_id"), str)
            or not prepared["round_id"].strip() or prepared.get("session_id") != state["session_id"]):
        raise SeasonPaused("strawberry_farm_manifest_changed")
    points = [_point(target) for target in prepared["plots"]]
    finish = _clock_minutes(prepared.get("finish_by"))
    if finish is None or None in points or len(set(points)) != len(points) or _number(prepared.get("capacity")) != len(points):
        raise SeasonPaused("strawberry_farm_manifest_changed")
    scoped = [row for row in records if all(row.get(key) == value for key, value in scope.items())]
    count, reserve = _verified_purchase(scoped, purchase_operation_id, prepared, state)
    if count > len(points):
        raise SeasonPaused("strawberry_purchase_exceeds_prepared_capacity")

    batch_id = f"{prepared['round_id']}:strawberries:{purchase_operation_id}"
    wanted = {_STRAWBERRY_SEED: count}
    batch, planted = _planting_journal(state, scoped, batch_id, wanted)
    if (_stock(state) != reserve + count - len(planted)
            or any((target.x, target.y) not in points or target.map_id != "Farm" for target in planted)):
        raise SeasonPaused("strawberry_planting_batch_changed")
    tiles, reachable, reserved = _land(state)
    energy, _, water, now = _resources(state)
    distances = _distance(_point(state["player"]), reachable)
    metadata = {"spring_planting_batch": batch_id, "spring_planting_quantities": wanted}
    blocked = {(row["evidence"]["tool"], ref(row["evidence"]["target"])) for row in batch
               if row["status"] == "blocked" and row["game_date"] == _DAY}
    work = []
    for point in points:
        tile = tiles.get(point, {})
        target = TileRef("Farm", *point)
        crop = tile.get("crop")
        if target in planted:
            if (not _available(tile) or tile.get("has_hoe_dirt") is not True
                    or not _equivalent_item(_mapping(crop).get("crop_id"), _STRAWBERRY_SEED)
                    or _mapping(crop).get("dead") is not False or type(tile.get("watered")) is not bool):
                raise SeasonPaused("strawberry_planted_plot_unverified")
            if tile["watered"] is False:
                work.append((0, "farm_water", target, point, True))
        elif (len(planted) < count and point not in reserved and _available(tile)
              and tile.get("has_hoe_dirt") is True and "crop" in tile and crop is None
              and type(tile.get("watered")) is bool):
            work.append((1, "farm_plant", target, point, not tile["watered"]))

    if not work and len(planted) == count:
        return None
    first_priority = min((candidate[0] for candidate in work), default=None)
    for priority, tool, target, point, dry in work:
        if priority != first_priority:
            continue
        stands = [stand for stand in _neighbors(point) if stand in distances
                  and ("move_to", TileRef("Farm", *stand)) not in blocked]
        if not stands or (tool, target) in blocked or (dry and (water < 1 or energy < _SWING_ENERGY)):
            continue
        stand = min(stands, key=lambda spot: (distances[spot], spot))
        cost = _STEP_MINUTES * distances[stand] + _ACTION_MINUTES * (1 + (tool == "farm_plant" and dry))
        if now + cost < finish:
            return _action(tool, target.to_dict(), TileRef("Farm", *stand).to_dict(), state, metadata)
    raise SeasonPaused("strawberry_planting_capacity_shortfall")
