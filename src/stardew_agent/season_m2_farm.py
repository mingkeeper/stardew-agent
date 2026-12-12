"""Opt-in parsnip care and harvest through Spring 5 in the same SeasonLoop journal."""

from .season.contracts import SeasonPlan
from .season_loop import (
    COMPLETED_ACTION_STATUSES, Data, PlannedAction, ReadTool, SeasonPaused, _mature_parsnip,
    crop_targets, day_index, ref, tile_at,
)
from .season_m1 import _menu_action, _parsnip, _travel, _water_source, decide_m1


_SPRING_1 = day_index("Spring 1, Year 1")
_SPRING_2 = _SPRING_1 + 1
_SPRING_5 = _SPRING_1 + 4
_PHASE = "m2_farm_phase"


async def decide_m2_farm(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
    """Return the next farm action, or None once the original Spring 5 harvest is verified.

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
    if not targets:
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
    if today == _SPRING_5:
        mature = next((tile for tile in crops if _mature_parsnip(tile)), None)
        if not mature:
            raise SeasonPaused("parsnip_harvest_not_ready")
        return PlannedAction(None, "farm_harvest", {"target": ref(mature).to_dict()},
                             metadata={_PHASE: "care", "harvest_item_id": "(O)24"})

    growing = [tile for tile in crops if not _mature_parsnip(tile)]
    dry = next((tile for tile in growing if tile.get("watered") is False), None)
    if dry:
        if state["player"].get("watering_can_water") == 0:
            blocked = {("farm_fill", ref(row["evidence"]["target"])) for row in records
                       if row["status"] == "blocked" and row["game_date"] == date and row["evidence"]["tool"] == "farm_fill"}
            source = next((tile for tile in state["tiles"] if tile.get("same_frame") is True
                           and tile.get("water_source") is True and ("farm_fill", ref(tile)) not in blocked), None)
            if source is None:
                source = await _water_source(read, state, blocked)
            if source is None:
                raise SeasonPaused("water_source_not_observed")
            return farm_action("farm_fill", {"target": ref(source).to_dict()})
        return farm_action("farm_water", {"target": ref(dry).to_dict()})
    if any(tile.get("watered") is not True for tile in growing):
        raise SeasonPaused("parsnip_water_state_unknown")
    return farm_action("travel_to", _travel(state, "FarmHouse", None).arguments, phase="bedtime")
