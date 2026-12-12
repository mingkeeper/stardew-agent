"""Project observed spring acquisitions into inputs for the read-only closeout."""

from collections import defaultdict
from collections.abc import Sequence

from .contracts import TileRef
from .host_economy import _mapping, _newer, _number, _quantity, _rows
from .season.contracts import date_order
from .season.shopping_progress import journal_snapshot
from .season_closeout import _target
from .season_fishing import _verified_fish
from .season_loop import COMPLETED_ACTION_STATUSES, Data, SeasonPaused, _observed_effect, tile_at
from .season_spring_harvest import MARKER, spring_crop_harvest_evidence
from .season_spring_onion import SPRING_ONION, spring_onion_harvest_quantity

_TOOLS = {"farm_harvest", "fish_once", "farm_clear", "chest_place"}


def _foraged(before: Data, after: Data, target: Data, receipt: Data) -> str | None:
    old_tile, new_tile = tile_at(before, target), tile_at(after, target)
    effect = _mapping(receipt.get("after"))
    picked = _mapping(effect.get("picked_up"))
    # Normalized tiles describe the forage obstacle. The receipt identifies the item.
    if (old_tile.get("in_bounds") is not True or old_tile.get("obstacle") != "forage"
            or new_tile.get("in_bounds") is not True or new_tile.get("obstacle") is not None
            or _mapping(receipt.get("before")).get("obstacle") != "forage"
            or effect.get("cleared") is not True or len(picked) != 1):
        return None
    item, quantity = next(iter(picked.items()))
    inventory = _mapping(after.get("inventory"))
    if not any(row.get("item_id") == item and row.get("category") == "forage"
               for row in _rows(inventory.get("items")) or ()):
        return None
    old = _quantity(before.get("inventory"), item)
    new = _quantity(inventory, item)
    return item if _number(quantity) and old is not None and new is not None and new - old == quantity else None


def derive_spring_closeout_inputs(
    records: Sequence[Data], *, run_id: str, save_id: str, farmer_id: str,
) -> Data:
    """Derive item IDs and placed chest TileRefs from one Spring Year 1 journal.

    Pass retain_item_ids and known_chests to read_spring_closeout. Placement
    references are historical evidence. Current storage and wallet still need
    the closeout observation of the same save and farmer.
    """
    scope = (run_id, save_id, farmer_id)
    if not all(isinstance(value, str) and value.strip() for value in scope):
        raise ValueError("春末留存证据需要运行、存档和农夫标识")

    operations: dict[str, list[Data]] = defaultdict(list)
    for row in records:
        operation, date = row.get("operation_id"), row.get("game_date")
        if ((row.get("run_id"), row.get("save_id"), row.get("farmer_id")) != scope
                or not isinstance(operation, str) or not operation or not isinstance(date, str)):
            continue
        try:
            if date_order(date)[:2] == (1, 0):
                operations[operation].append(row)
        except ValueError:
            continue

    retained: dict[str, list[Data]] = defaultdict(list)
    placements = []
    chests: set[TileRef] = set()
    for operation, rows in operations.items():
        intents = [row for row in rows if row.get("status") == "intent"]
        outcomes = [row for row in rows if row.get("status") in COMPLETED_ACTION_STATUSES]
        if len(intents) != 1 or len(outcomes) != 1:
            continue
        intent, outcome = intents[0], outcomes[0]
        details, proof = _mapping(intent.get("evidence")), _mapping(outcome.get("evidence"))
        tool = details.get("tool")
        if (not isinstance(tool, str) or tool not in _TOOLS or tool != proof.get("tool") or intent["game_date"] != outcome["game_date"]
                or intent.get("mode") != outcome.get("mode")):
            continue
        args = _mapping(details.get("arguments"))
        target = _target(args.get("target"))
        if target is None:
            continue
        try:
            before, after = journal_snapshot(intent, "before"), journal_snapshot(outcome, "after")
            if (not _newer(before, after) or before.get("map_id") != target.map_id or after.get("map_id") != target.map_id
                    or (args.get("operation_id"), args.get("session_id"), args.get("control_epoch"))
                    != (operation, before["session_id"], before["control_epoch"])):
                continue
            trace = {"operation_id": operation, "game_date": intent["game_date"], "tool": tool,
                     "intent_ref": details["ref"], "after_ref": proof["ref"]}
            if tool == "chest_place":
                if (args.get("item_id") == "(BC)130" and proof.get("verified_by") == "observation"
                        and _observed_effect(intent, after)):
                    chests.add(target)
                    placements.append({**trace, "target": target.to_dict()})
                continue

            if tool == "farm_harvest" and target.map_id != "Forest":
                if proof.get("verified_by") != "observation":
                    continue
                if MARKER in _mapping(intent.get("metadata")):
                    harvest = spring_crop_harvest_evidence(intent, after)
                    if harvest is None or harvest[MARKER] != proof.get(MARKER):
                        continue
                    item = harvest[MARKER]["item_id"]
                elif _mapping(intent.get("metadata")).get("harvest_item_id") == "(O)24" and _observed_effect(intent, after):
                    item = "(O)24"
                else:
                    continue
            else:
                receipts = [row for row in rows if row.get("status") == "receipt"
                            and row["game_date"] == intent["game_date"] and row.get("mode") == intent.get("mode")]
                if len(receipts) != 1:
                    continue
                receipt_row = _mapping(receipts[0].get("evidence"))
                receipt = _mapping(receipt_row.get("receipt"))
                receipt_ref = receipt_row.get("ref")
                if (not isinstance(receipt_ref, str) or not receipt_ref.strip() or receipt.get("status") != "succeeded"
                        or not all(receipt.get(key) == args[key] for key in ("operation_id", "session_id", "control_epoch"))):
                    continue
                trace["receipt_ref"] = receipt_ref
                if tool == "fish_once":
                    if not _verified_fish(intent, after, receipt):
                        continue
                    item = receipt["after"]["items"][0]["item_id"]
                elif tool == "farm_harvest":
                    item = SPRING_ONION if spring_onion_harvest_quantity(intent, after, receipt) else None
                elif args.get("obstacle") == "forage" and proof.get("verified_by") == "observation":
                    item = _foraged(before, after, args["target"], receipt)
                else:
                    continue

            if isinstance(item, str) and item.startswith("(O)") and not any(
                row.get("item_id") == item and row.get("category") == "seeds"
                for row in _rows(_mapping(after.get("inventory")).get("items")) or ()
            ):
                retained[item].append(trace)
        except (AttributeError, KeyError, TypeError, ValueError, SeasonPaused):
            continue

    return {
        "retain_item_ids": sorted(retained),
        "known_chests": sorted(chests, key=lambda tile: (tile.map_id, tile.x, tile.y)),
        "retention_evidence": dict(retained),
        "chest_evidence": placements,
    }
