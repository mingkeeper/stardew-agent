"""Host-scheduled care and harvest of the proven Spring 2 purchase batch."""

from .contracts import TileRef
from .season.contracts import SeasonPlan, date_order
from .season_fishing import _observed_route
from .season_loop import COMPLETED_ACTION_STATUSES, Data, PlannedAction, ReadTool, SeasonPaused, _equivalent_item, ref
from .season_m2_farm import _purchased_approach, _purchased_tiles, _purchased_water
from .season_purchased_crops import purchased_crop_targets
from .season_spring_harvest import MARKER as _HARVEST, _CROPS as _PRODUCE

_STRAWBERRY_BATCH = "strawberry_care_batch"


def _harvested_today(state: Data, records: list[Data], targets: dict[TileRef, str]) -> set[TileRef]:
    date = state["game_date"]
    scope = (records[0]["run_id"], state["save_key"], state["player"]["farmer_id"])
    outcomes = {}
    intents = []
    for row in records:
        if ((row.get("run_id"), row.get("save_id"), row.get("farmer_id")) != scope
                or _HARVEST not in row.get("metadata", {})
                or _STRAWBERRY_BATCH in row["metadata"]):
            continue
        if row["status"] == "intent":
            intents.append(row)
        elif row["status"] in COMPLETED_ACTION_STATUSES | {"blocked", "deferred"}:
            outcomes[row["operation_id"]] = row

    harvested = set()
    for intent in intents:
        done = outcomes.get(intent["operation_id"])
        if done is None:
            raise SeasonPaused("spring_crop_harvest_pending")
        if intent["game_date"] != date or done["status"] == "deferred":
            continue
        target = ref(intent["evidence"]["arguments"]["target"])
        seed = targets.get(target)
        evidence = done["evidence"]
        proof = evidence.get(_HARVEST) or {}
        if (done["status"] not in COMPLETED_ACTION_STATUSES or done["game_date"] != date
                or evidence.get("tool") != "farm_harvest" or evidence.get("verified_by") != "observation"
                or seed is None or proof.get("seed_id") != seed or proof.get("item_id") != _PRODUCE[seed]
                or intent["metadata"][_HARVEST] != {"seed_id": seed, "item_id": _PRODUCE[seed]}
                or type(proof.get("quantity")) is not int or proof["quantity"] <= 0):
            raise SeasonPaused("spring_crop_harvest_unverified")
        harvested.add(target)
    return harvested


async def decide_spring_crop_day(
    state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool,
) -> PlannedAction | None:
    """Use as a scheduled Decide on Spring 6–12. None hands the same day back.

    The host reconciles marked harvest intents using the exact target and pack
    delta before calling again. This phase emits one action and leaves day
    transitions and terminal season records to the host.
    """
    date = state["game_date"]
    today = date_order(date)
    if (not (1, 0, 6) <= today <= (1, 0, 12)
            or plan.start_date and today < date_order(plan.start_date)
            or plan.end_date and today > date_order(plan.end_date)):
        raise SeasonPaused("spring_crop_day_outside_schedule")
    targets = purchased_crop_targets(state, plan, records)
    if not targets:
        return None
    harvested = _harvested_today(state, records, targets)
    return await _decide_crop_targets(state, records, read, targets, harvested)


async def _decide_crop_targets(
    state: Data, records: list[Data], read: ReadTool, targets: dict[TileRef, str], harvested: set[TileRef],
    *, strawberry_batch: str | None = None,
) -> PlannedAction | None:
    if not targets:
        return None
    date = state["game_date"]
    if state.get("menu") is not None or state.get("menu_state") or state.get("fishing"):
        raise SeasonPaused("spring_planting_player_busy")
    if state["map_id"] == "FarmHouse":
        return _observed_route(state, {"FarmHouse": ("Farm",)}, reason="spring_crop_farm_exit_unavailable")
    if state["map_id"] != "Farm":
        raise SeasonPaused("spring_crop_farm_required")

    initial_tiles = {ref(tile) for tile in state["tiles"] if tile.get("same_frame") is True}
    async for sampled, target, tile in _purchased_tiles(state, targets, read):
        seed = targets[target]
        crop = tile["crop"]
        strawberry = strawberry_batch is not None and seed == "(O)745"
        if crop is None:
            if strawberry:
                raise SeasonPaused("strawberry_care_plot_changed")
            continue
        if not isinstance(crop, dict) or not isinstance(crop.get("crop_id"), str) or not crop["crop_id"]:
            raise SeasonPaused("spring_crop_identity_unknown")
        if not _equivalent_item(crop["crop_id"], seed) or crop.get("dead") is True:
            if strawberry:
                raise SeasonPaused("strawberry_care_plot_changed")
            continue
        mature = crop.get("fully_grown")
        if crop.get("dead") is not False or type(mature) is not bool:
            raise SeasonPaused("spring_crop_maturity_unknown")
        if not mature:
            continue
        if target in harvested:
            raise SeasonPaused("spring_crop_harvest_state_changed")
        if target not in initial_tiles:
            blocked = {ref(row["evidence"]["target"]) for row in records
                       if row["status"] == "blocked" and row["game_date"] == date
                       and row["evidence"]["tool"] == "move_to"}
            stand = await _purchased_approach(sampled, target, blocked, read)
            return PlannedAction(None, "move_to", {"target": stand.to_dict()})
        metadata = {_HARVEST: {"seed_id": seed, "item_id": _PRODUCE[seed]}}
        if strawberry:
            metadata[_STRAWBERRY_BATCH] = strawberry_batch
        return PlannedAction(None, "farm_harvest", {"target": target.to_dict()}, metadata=metadata)
    return await _purchased_water(state, targets, records, read)
