"""Derive bought-seed planting progress from the purchase and plot observations."""

from collections import Counter
from collections.abc import Sequence

from ..host_economy import _mapping
from ..season_loop import (
    COMPLETED_ACTION_STATUSES, Data, SeasonLoop, SeasonPaused, _equivalent_item, _observed_effect, ref, tile_at,
)
from ..season_purchase import _checkpoint
from ..season_purchased_crops import net_purchased_seeds
from .contracts import PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC, SpringShopping
from .shopping_progress import journal_snapshot


def purchased_crop_evidence(
    shopping: SpringShopping, checkout: Data, records: Sequence[Data], goal_id: str, *, water: bool = True,
) -> Data | None:
    proof = checkout["evidence"]
    if not proof["operation_ids"] or checkout.get("metadata", {}).get("purchase_departure") != proof["round_id"]:
        return None
    try:
        first_buy = next(row for row in records
                         if row["status"] == "intent" and row["operation_id"] == proof["operation_ids"][0]
                         and row["evidence"].get("tool") == "shop_buy"
                         and _mapping(row["metadata"].get("purchase_round")).get("operation_id") == proof["round_id"])
        _, opening = _checkpoint(journal_snapshot(first_buy, "before"))
        _, closing = _checkpoint(journal_snapshot(checkout, "after"))
        wanted = net_purchased_seeds(opening, closing, shopping.targets)
        if not wanted:
            return None
        batch = {"spring_planting_batch": f"{proof['round_id']}:purchased-crops", "spring_planting_quantities": wanted}
        past_checkout = False
        intents: dict[str, Data] = {}
        plants = {}
        plant_proofs = {}
        outcome_ids = set()
        final = None
        snapshot = None
        for row in records:
            operation = row["operation_id"]
            status = row["status"]
            if operation == checkout["operation_id"] and status == checkout["status"]:
                past_checkout = True
                continue
            if not past_checkout or row["game_date"] != checkout["game_date"] or row.get("goal_id") != goal_id:
                continue
            metadata = _mapping(row.get("metadata"))
            if metadata.get("spring_planting_batch") != batch["spring_planting_batch"]:
                continue
            if metadata != batch or row.get("mode") != checkout.get("mode"):
                return None
            if status == "intent":
                if not operation or operation in intents:
                    return None
                intents[operation] = row
            elif status in COMPLETED_ACTION_STATUSES:
                intent = intents.get(operation)
                evidence = row["evidence"]
                tool = evidence["tool"]
                if (not intent or operation in outcome_ids or intent["evidence"]["tool"] != tool
                        or evidence.get("verified_by") != "observation"):
                    return None
                before, after = journal_snapshot(intent, "before"), journal_snapshot(row, "after")
                args = intent["evidence"]["arguments"]
                SeasonLoop._guard(before, after, resume=True)
                if (tool not in {"farm_till", "farm_fill", "farm_plant", "farm_water"}
                        or args.get("operation_id") != operation or args.get("session_id") != before["session_id"]
                        or args.get("control_epoch") != before["control_epoch"]
                        or before["map_id"] != "Farm" or after["map_id"] != "Farm"
                        or not _observed_effect(intent, after)):
                    return None
                outcome_ids.add(operation)
                if tool == "farm_plant":
                    target, seed = ref(args["target"]), args["seed_id"]
                    if target in plants or seed not in wanted:
                        return None
                    plants[target] = seed
                    plant_proofs[target] = {"operation_id": operation, "ref": evidence["ref"]}
                final, snapshot = row, after
        if final is None or Counter(plants.values()) != wanted:
            return None
        _, remaining = _checkpoint(snapshot)
        if any(remaining[seed, quality] < count for (seed, quality), count in opening.items() if seed in wanted):
            return None
        for target, seed in plants.items():
            tile = tile_at(snapshot, target.to_dict())
            crop = tile.get("crop") or {}
            if (water and tile.get("watered") is not True or crop.get("dead") is True
                    or not _equivalent_item(crop.get("crop_id"), seed)):
                return None
    except (StopIteration, SeasonPaused, KeyError, TypeError, ValueError, AttributeError):
        return None
    metrics = {PURCHASED_PLANTING_METRIC: True}
    if water:
        metrics[PURCHASED_CROPS_METRIC] = True
    return {**final, "evidence": {
        **final["evidence"], "metrics": metrics, "round_id": proof["round_id"],
        "checkout_ref": proof["ref"], "planting_quantities": wanted,
        "plots": [{**target.to_dict(), "seed_id": seed, **plant_proofs[target]} for target, seed in plants.items()],
    }}
