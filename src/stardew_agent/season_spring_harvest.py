"""Observation proof for harvesting a scheduled spring crop."""

from .host_economy import _mapping, _newer
from .season_loop import Data, PlannedAction, _equivalent_item, quantity, tile_at


_CROPS = {"(O)473": "(O)188", "(O)474": "(O)190", "(O)475": "(O)192", "(O)745": "(O)400"}
_REGROWING = {"(O)473", "(O)745"}
MARKER = "spring_crop_harvest"


def _source_matches(metadata: Data, target: Data, state: Data) -> bool:
    crop = _mapping(metadata.get(MARKER))
    seed, item = crop.get("seed_id"), crop.get("item_id")
    if not isinstance(seed, str) or seed not in _CROPS or _CROPS[seed] != item:
        return False
    if state["map_id"] != target.get("map_id") or state["map_id"] != "Farm":
        return False
    tile = tile_at(state, target)
    before = _mapping(tile.get("crop"))
    return (tile.get("in_bounds") is True and _equivalent_item(before.get("crop_id"), seed)
            and before.get("dead") is False and before.get("fully_grown") is True)


def spring_crop_harvest_source_matches(action: PlannedAction, state: Data) -> bool:
    return _source_matches(action.metadata, action.arguments["target"], state)


def spring_crop_harvest_evidence(intent: Data, after: Data) -> Data | None:
    details = intent["evidence"]
    before, target = details["before"], details["arguments"]["target"]
    if not _newer(before, after) or before["map_id"] != after["map_id"] or not _source_matches(intent["metadata"], target, before):
        return None
    seed = intent["metadata"][MARKER]["seed_id"]
    item = _CROPS[seed]
    after_tile = tile_at(after, target)
    crop = _mapping(after_tile.get("crop"))
    harvested = (_equivalent_item(crop.get("crop_id"), seed) and crop.get("dead") is False
                 and crop.get("fully_grown") is False) if seed in _REGROWING else (
                    "crop" in after_tile and after_tile["crop"] is None
                 )
    if after_tile.get("in_bounds") is not True or not harvested:
        return None
    old, new = (quantity(frame["inventory"]["items"], item) for frame in (before, after))
    if old is None or new is None or new <= old:
        return None
    return {MARKER: {"seed_id": seed, "item_id": item, "quantity": new - old}}
