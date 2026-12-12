"""Opt-in spring crop care and parsnip harvest through Spring 5."""

from collections.abc import AsyncIterator

from .contracts import TileRef
from .season.contracts import PURCHASED_CROPS_METRIC, SeasonPlan, purchased_crops_check
from .season_loop import (
    COMPLETED_ACTION_STATUSES, Data, PlannedAction, ReadTool, SeasonLoop, SeasonPaused, _equivalent_item, _mature_parsnip,
    crop_targets, day_index, ref, tile_at,
)
from .season_farm_plots import _access_blockers, _neighbors
from .season_m1 import _menu_action, _parsnip, _travel, _water_source, decide_m1
from .season_purchased_crops import purchased_crop_targets


_SPRING_1 = day_index("Spring 1, Year 1")
_SPRING_2 = _SPRING_1 + 1
_SPRING_5 = _SPRING_1 + 4
_PHASE = "m2_farm_phase"


async def _refill(state: Data, records: list[Data], read: ReadTool) -> Data:
    blocked = {("farm_fill", ref(row["evidence"]["target"])) for row in records
               if row["status"] == "blocked" and row["game_date"] == state["game_date"]
               and row["evidence"]["tool"] == "farm_fill"}
    source = next((tile for tile in state["tiles"] if tile.get("same_frame") is True
                   and tile.get("water_source") is True and ("farm_fill", ref(tile)) not in blocked), None)
    if source is None:
        source = await _water_source(read, state, blocked)
    if source is None:
        raise SeasonPaused("water_source_not_observed")
    return ref(source).to_dict()


async def _purchased_observe(state: Data, targets: list[TileRef], read: ReadTool) -> Data:
    latest = (await read("observe", {"targets": [target.to_dict() for target in targets]}))["observation"]
    SeasonLoop._guard(state, latest)
    if latest["map_id"] != "Farm":
        raise SeasonPaused("map_changed")
    if latest.get("menu") is not None or latest.get("menu_state"):
        raise SeasonPaused("spring_planting_player_busy")
    return latest


async def _purchased_approach(state: Data, target: TileRef, blocked: set[TileRef], read: ReadTool) -> TileRef:
    neighbors = [TileRef("Farm", x, y) for x, y in _neighbors((target.x, target.y)) if x >= 0 and y >= 0]
    latest = await _purchased_observe(state, neighbors, read)
    protected = _access_blockers(latest)
    for stand in neighbors:
        tile = tile_at(latest, stand.to_dict())
        passable = tile.get("route_passable", tile.get("walkable"))
        if (passable is True and tile.get("in_bounds") is True and (stand.x, stand.y) not in protected
                and not tile.get("crop") and not tile.get("obstacle") and tile.get("kind") not in {"obstacle", "water"}
                and stand not in blocked and stand != ref(latest["player"])):
            return stand
    raise SeasonPaused("spring_plot_unreachable")


async def _purchased_tiles(
    state: Data, targets: dict[TileRef, str], read: ReadTool,
) -> AsyncIterator[tuple[Data, TileRef, Data]]:
    pending = list(targets)
    while pending:
        visible = [target for target in pending if tile_at(state, target.to_dict())]
        if not visible:
            visible = pending[:16]
            state = await _purchased_observe(state, visible, read)
        for target in visible:
            tile = tile_at(state, target.to_dict())
            if tile.get("in_bounds") is not True or "crop" not in tile:
                raise SeasonPaused("spring_purchased_crop_not_observed")
            yield state, target, tile
        pending = [target for target in pending if target not in visible]


async def _purchased_water(state: Data, targets: dict[TileRef, str], records: list[Data], read: ReadTool) -> PlannedAction | None:
    initial_tiles = {ref(tile) for tile in state["tiles"] if tile.get("same_frame") is True}
    blocked = {(row["evidence"]["tool"], ref(row["evidence"]["target"])) for row in records
               if row["status"] == "blocked" and row["game_date"] == state["game_date"]
               and row["evidence"]["tool"] in {"farm_water", "move_to"}}
    blocked_dry = False
    async for state, target, tile in _purchased_tiles(state, targets, read):
        crop = tile["crop"] or {}
        if (not _equivalent_item(crop.get("crop_id"), targets[target])
                or crop.get("dead") is True or crop.get("fully_grown") is True):
            continue
        if tile.get("watered") is True:
            continue
        if tile.get("watered") is not False:
            raise SeasonPaused("spring_plot_water_unknown")
        if ("farm_water", target) in blocked:
            blocked_dry = True
            continue
        left = state["player"].get("watering_can_water")
        if type(left) is not int or left < 0:
            raise SeasonPaused("spring_watering_can_unknown")
        if not left:
            tool, destination = "farm_fill", await _refill(state, records, read)
        elif target not in initial_tiles:
            # Put the crop in the normal observation radius before the executor's preflight.
            stand = await _purchased_approach(state, target, {spot for tool, spot in blocked if tool == "move_to"}, read)
            tool, destination = "move_to", stand.to_dict()
        else:
            tool, destination = "farm_water", target.to_dict()
        return PlannedAction(None, tool, {"target": destination}, metadata={_PHASE: "purchased_care"})
    if blocked_dry:
        raise SeasonPaused("spring_plot_unreachable")
    return None


async def decide_m2_farm(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
    """Return the next farm action until the Spring 5 harvest and that day's care are complete.

    A combined policy should continue with its next required phase before returning None to SeasonLoop.
    """
    date = state["game_date"]
    today = day_index(date)
    if (not _SPRING_1 <= today <= _SPRING_5 or plan.start_date and today < day_index(plan.start_date)
            or plan.end_date and day_index(plan.end_date) < _SPRING_5):
        raise SeasonPaused("outside_m2_farm_dates")
    if today <= _SPRING_2 and not any(row["metadata"].get(_PHASE) for row in records if row["status"] == "intent"):
        action = await decide_m1(state, plan, records, read)
        if action is not None or today < _SPRING_2:
            return action

    def farm_action(tool: str, args: Data, *, phase: str = "care") -> PlannedAction:
        return PlannedAction(None, tool, args, metadata={_PHASE: phase})

    targets = {ref(target): target for target in crop_targets(records, planted_only=True)}
    if not targets:
        raise SeasonPaused("m2_original_parsnips_not_observed")
    verified_harvests = {row["operation_id"] for row in records if row["status"] in COMPLETED_ACTION_STATUSES
                         and row["evidence"].get("tool") == "farm_harvest"
                         and row["evidence"].get("verified_by") == "observation"}
    for row in records:
        if row["status"] == "intent" and row["operation_id"] in verified_harvests:
            targets.pop(ref(row["evidence"]["arguments"]["target"]), None)
    purchases = (purchased_crop_targets(state, plan, records) if today > _SPRING_2
                 and any(check.metric == PURCHASED_CROPS_METRIC and purchased_crops_check(check)
                         for goal in plan.goals for check in goal.success) else {})
    if not targets and not purchases:
        return None

    if state.get("menu") == "ShippingMenu":
        shipping = await read("farm_details", {"section": "shipping"})
        if not shipping["data"].get("settlement_ready") or not shipping.get("menu_id"):
            raise SeasonPaused("settlement_not_ready")
        return farm_action("farm_settle", {"day": shipping["day"], "menu_id": shipping["menu_id"]})
    if state.get("menu_state"):
        action = _menu_action(state["menu_state"], None)
        return farm_action(action.tool, action.arguments)
    if state["map_id"] == "FarmHouse" and today < _SPRING_5 and any(
        row["status"] in COMPLETED_ACTION_STATUSES and row["game_date"] == date
        and row["metadata"].get(_PHASE) == "bedtime" for row in records
    ):
        shipping = await read("farm_details", {"section": "shipping"})
        bed = shipping["data"].get("bed")
        if not bed:
            raise SeasonPaused("bed_not_observed")
        return farm_action("farm_sleep", {"target": bed, "day": shipping["day"]})
    if state["map_id"] != "Farm":
        return farm_action("travel_to", _travel(state, "Farm", None).arguments)

    crops = [tile_at(state, target) for target in targets.values()]
    if not all(_parsnip(tile) for tile in crops):
        raise SeasonPaused("m2_original_parsnips_not_observed")
    mature = None
    if today == _SPRING_5:
        mature = next((tile for tile in crops if _mature_parsnip(tile)), None)
    else:
        growing = [tile for tile in crops if not _mature_parsnip(tile)]
        dry = next((tile for tile in growing if tile.get("watered") is False), None)
        if dry:
            if state["player"].get("watering_can_water") == 0:
                return farm_action("farm_fill", {"target": await _refill(state, records, read)})
            return farm_action("farm_water", {"target": ref(dry).to_dict()})
        if any(tile.get("watered") is not True for tile in growing):
            raise SeasonPaused("parsnip_water_state_unknown")
    # The story and mine hosts may take over as soon as the last harvest is verified.
    if purchases and (mature is None or len(targets) == 1):
        water = await _purchased_water(state, purchases, records, read)
        if water:
            return water
    if today == _SPRING_5:
        if mature:
            return PlannedAction(None, "farm_harvest", {"target": ref(mature).to_dict()},
                                 metadata={_PHASE: "care", "harvest_item_id": "(O)24"})
        if targets:
            raise SeasonPaused("parsnip_harvest_not_ready")
        return None
    return farm_action("travel_to", _travel(state, "FarmHouse", None).arguments, phase="bedtime")
