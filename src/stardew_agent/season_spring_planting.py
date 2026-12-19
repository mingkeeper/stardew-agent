"""One observed action at a time for a purchased spring-seed batch."""

from collections import Counter
from collections.abc import Mapping, Sequence

from .contracts import TileRef
from .host_economy import _inventory
from .season.contracts import date_order
from .season.layout import FIELDS
from .season_farm_plots import (
    _access_blockers, _farm_reachability, _validate_quantities, _workable, allocate_spring_seed_plots,
)
from .season_loop import (
    COMPLETED_ACTION_STATUSES, Data, PlannedAction, SeasonPaused, _equivalent_item, ref,
)

_BATCH = "spring_planting_batch"


def _planting_journal(
    state: Data, records: Sequence[Data], batch_id: str, wanted: Mapping[str, int],
) -> tuple[list[Data], dict[TileRef, str]]:
    metadata = {_BATCH: batch_id, "spring_planting_quantities": wanted}
    batch = [row for row in records if row.get("metadata", {}).get(_BATCH) == batch_id]
    if any(row["metadata"] != metadata for row in batch):
        raise SeasonPaused("spring_planting_batch_changed")
    if any((row["save_id"], row["farmer_id"]) != (state["save_key"], state["player"]["farmer_id"])
           for row in batch):
        raise SeasonPaused("spring_planting_save_changed")

    settled = {row["operation_id"] for row in batch
               if row["status"] in COMPLETED_ACTION_STATUSES | {"blocked", "deferred"}}
    completed = {row["operation_id"]: row["evidence"] for row in batch if row["status"] in COMPLETED_ACTION_STATUSES}
    planted: dict[TileRef, str] = {}
    for row in batch:
        if row["status"] != "intent":
            continue
        operation = row["operation_id"]
        if operation not in settled:
            raise SeasonPaused("spring_planting_action_pending")
        evidence = row["evidence"]
        if evidence["tool"] == "farm_plant" and operation in completed:
            if completed[operation].get("verified_by") != "observation":
                raise SeasonPaused("spring_planting_effect_unverified")
            args = evidence["arguments"]
            target, seed = ref(args["target"]), args["seed_id"]
            if target in planted or seed not in wanted:
                raise SeasonPaused("spring_planting_batch_changed")
            planted[target] = seed

    count = Counter(planted.values())
    if any(count[seed] > wanted[seed] for seed in count):
        raise SeasonPaused("spring_planting_batch_changed")
    return batch, planted


def decide_spring_planting(
    state: Data, records: Sequence[Data], *, batch_id: str, quantities: Mapping[str, int],
    goal_id: str | None = None, water: bool = True, standard_layout: bool = False,
) -> PlannedAction | None:
    """Return one Farm action, or None once every requested crop is planted and wet.

    Pass a stable batch ID, fixed planting quantities (not a seed stock target)
    and the SeasonLoop journal. Supply one fresh Farm frame covering the intended
    plots, their approaches and any refill source. Route to the Farm separately.
    """
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise ValueError("春种需要稳定的批次 ID")
    _validate_quantities(quantities)
    wanted = {seed: count for seed, count in quantities.items() if count}
    metadata = {_BATCH: batch_id, "spring_planting_quantities": wanted}
    date = state.get("game_date")
    try:
        _, season, _ = date_order(date if isinstance(date, str) else "")
    except ValueError as error:
        raise SeasonPaused("invalid_game_date") from error
    if season != 0:
        raise SeasonPaused("outside_spring_planting_dates")
    if state.get("menu") is not None or state.get("menu_state") or state.get("fishing"):
        raise SeasonPaused("spring_planting_player_busy")

    batch, planted = _planting_journal(state, records, batch_id, wanted)
    count = Counter(planted.values())

    def action(tool: str, target: TileRef, **arguments: str) -> PlannedAction:
        return PlannedAction(goal_id, tool, {"target": target.to_dict(), **arguments}, metadata=metadata)

    if not wanted:
        return None

    tiles, reachable = _farm_reachability(state)
    if not reachable:
        raise SeasonPaused("farm_observation_unverified")
    occupied = _access_blockers(state)
    dry: list[TileRef] = []
    for target, seed in planted.items():
        point = (target.x, target.y)
        tile = tiles.get(point, {}) if target.map_id == "Farm" else {}
        crop = tile.get("crop") or {}
        if (tile.get("in_bounds") is not True or tile.get("has_hoe_dirt") is not True
                or not _equivalent_item(crop.get("crop_id"), seed) or crop.get("dead") is True
                or point in occupied or tile.get("kind") in {"obstacle", "water"} or tile.get("obstacle")):
            raise SeasonPaused("spring_planted_plot_unverified")
        if not water:
            continue
        watered = tile.get("watered")
        if type(watered) is not bool:
            raise SeasonPaused("spring_plot_water_unknown")
        if not watered:
            if not _workable(point, reachable):
                raise SeasonPaused("spring_plot_unreachable")
            dry.append(target)

    remaining = {seed: requested - count[seed] for seed, requested in wanted.items() if requested > count[seed]}
    if not dry and not remaining:
        return None

    blocked = {(row["evidence"]["tool"], ref(row["evidence"]["target"])) for row in batch
               if row["status"] == "blocked" and row["game_date"] == date}
    if dry:
        next_action = action("farm_water", dry[0])
        needs_water = True
    else:
        inventory = _inventory(state.get("inventory"))
        if inventory is None:
            raise SeasonPaused("spring_seed_stock_unknown")
        available: dict[str, int] = {}
        for seed, needed in remaining.items():
            stock = inventory.quantity_of(seed)
            if stock is None:
                raise SeasonPaused("spring_seed_stock_unknown")
            if stock:
                available[seed] = min(stock, needed)
        if not available:
            raise SeasonPaused("spring_seeds_unavailable")
        excluded = {target for tool, target in blocked if tool == "farm_till"}
        if standard_layout:
            excluded.update({TileRef("Farm", *point) for point in tiles} - FIELDS)
        preview = allocate_spring_seed_plots(state, available, excluded=excluded)
        next_plot = next(((seed, group[0]) for seed, group in preview["plots"].items() if group), None)
        if next_plot is None:
            raise SeasonPaused("insufficient_safe_plots")
        seed, plot = next_plot
        target = ref(plot["target"])
        next_action = (action("farm_till", target) if plot["needs_till"]
                       else action("farm_plant", target, seed_id=seed))
        needs_water = water and tiles[(target.x, target.y)].get("watered") is not True

    left = state["player"].get("watering_can_water")
    if needs_water and (type(left) is not int or left < 0):
        raise SeasonPaused("spring_watering_can_unknown")
    if needs_water and left == 0:
        source = next((TileRef("Farm", *point) for point, tile in sorted(tiles.items())
                       if tile.get("in_bounds") is True and tile.get("water_source") is True
                       and _workable(point, reachable) and ("farm_fill", TileRef("Farm", *point)) not in blocked), None)
        if source is None:
            raise SeasonPaused("water_source_not_observed")
        return action("farm_fill", source)
    return next_action
