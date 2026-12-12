"""Prove a scheduled catch target and keep shipping totals separate."""

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ..host_economy import _mapping
from ..season_fishing import _verified_fish
from ..season_fishing_settlement import _manifest, _stage, reconcile_fishing_settlement
from ..season_fishing_shipping import _restore, _stock
from ..season_loop import COMPLETED_ACTION_STATUSES, SeasonPaused, day_index
from .contracts import MOUNTAIN_FISH_METRIC, MountainFishing, SeasonGoal
from .shopping_progress import journal_snapshot


def fishing_operation_id(run_id: str, goal_id: str, outing_date: str | None = None) -> str:
    operation = f"{run_id}:mountain_fishing:{goal_id}"
    return f"{operation}:{day_index(outing_date)}" if outing_date else operation


def catch_proof(
    records: Sequence[Mapping[str, Any]], booking: MountainFishing, operation_id: str,
) -> list[dict[str, Any]]:
    day = [row for row in records if row["game_date"] == booking.outing_date]
    intents = [row for row in day if row.get("status") == "intent"
               and row.get("goal_id") == booking.goal_id
               and _mapping(row.get("metadata")).get("mountain_outing") == operation_id
               and _mapping(row.get("evidence")).get("tool") == "fish_once"]
    counts = Counter(row.get("operation_id") for row in intents)
    proven = []
    for intent in intents:
        operation = intent.get("operation_id")
        if not isinstance(operation, str) or not operation or counts[operation] != 1:
            continue
        paired = [row for row in day if row.get("operation_id") == operation and row.get("mode") == intent.get("mode")]
        receipts = [row for row in paired if row["status"] == "receipt"]
        outcomes = [row for row in paired if row["status"] in COMPLETED_ACTION_STATUSES]
        if len(receipts) != 1 or len(outcomes) != 1:
            continue
        outcome = outcomes[0]
        try:
            before = journal_snapshot(intent, "before")
            after = journal_snapshot(outcome, "after")
            receipt = receipts[0]["evidence"]["receipt"]
            args = intent["evidence"]["arguments"]
            if (args.get("operation_id") != operation or args["target"].get("map_id") != "Mountain"
                    or before["map_id"] != "Mountain" or after["map_id"] != "Mountain"
                    or outcome.get("goal_id") != booking.goal_id or outcome["evidence"].get("tool") != "fish_once"
                    or not _verified_fish(intent, after, receipt)):
                continue
            item = receipt["after"]["items"][0]
        except (KeyError, TypeError, ValueError, SeasonPaused):
            continue
        proven.append({**item, "operation_id": operation, "receipt_ref": receipts[0]["evidence"].get("ref"),
                       "after_ref": outcome["evidence"]["ref"], "outcome": outcome})
    return proven


def _income_evidence(
    records: Sequence[Mapping[str, Any]], booking: MountainFishing, operation: str,
    catches: Sequence[Mapping[str, Any]], settlement: dict[str, Any] | None, settlement_failed: bool,
) -> dict[str, Any]:
    """Report stages independently using the outing's original journal."""
    authorized = booking.ship_surplus
    result = {
        "shipping_authorized": authorized,
        "retained": None, "retained_at_ref": None, "shipped": [], "shipment_refs": [],
        "shipment_status": "not_observed" if authorized else "not_authorized",
        "settlement_status": "not_applicable", "settlement_id": None,
        "fish_income": None, "attribution_reason": "no_verified_shipment",
    }
    intents = [row for row in records if row["status"] == "intent" and (
        _mapping(row.get("metadata")).get("fishing_shipping") == operation
        or (_mapping(row.get("metadata")).get("mountain_outing") == operation
            and _mapping(row.get("evidence")).get("tool") == "fish_once")
    )]
    if not intents:
        return result
    shipped = [row for row in intents if _mapping(row.get("metadata")).get("fishing_shipping") == operation]
    if shipped:
        result.update(shipment_status="unverified", shipped=None)
    if shipped and not authorized:
        result["attribution_reason"] = "shipping_not_authorized"
        return result

    ids = {row["operation_id"] for row in intents}
    paired = [row for row in records if row.get("operation_id") in ids]
    outcomes = [row for row in paired if row["status"] in COMPLETED_ACTION_STATUSES]
    casts = {row["operation_id"] for row in intents if row["evidence"].get("tool") == "fish_once"}
    tools = {row["operation_id"]: row["evidence"].get("tool") for row in intents}
    if (len(ids) != len(intents) or Counter(row["operation_id"] for row in outcomes) != Counter(ids)
            or Counter(row["operation_id"] for row in paired if row["status"] == "receipt") != Counter(ids)
            or len({row.get("mode") for row in paired}) != 1
            or any(_mapping(row["evidence"].get("arguments")).get("operation_id") != row["operation_id"]
                   for row in intents)
            or any(row["evidence"].get("tool") != tools[row["operation_id"]] for row in outcomes)
            or {row["operation_id"] for row in catches} != casts):
        return result

    # Last observed bag immediately after a catch or shipment, before any later
    # action could legitimately move those fish out of the bag.
    last = outcomes[-1]
    try:
        state = journal_snapshot(last, "after")
        species, _, expected, _ = _restore(state, records, operation)
        if not species or _stock(state, species) != expected:
            return result
    except (KeyError, TypeError, ValueError, SeasonPaused):
        return result
    retained = Counter()
    for (item, _, _), count in expected.items():
        retained[item] += count
    result.update(retained=[{"item_id": item, "quantity": retained[item]} for item in sorted(species)],
                  retained_at_ref=last["evidence"]["ref"])
    if not shipped:
        return result

    quantities = Counter()
    for row in shipped:
        args = row["evidence"]["arguments"]
        quantities[args["item_id"], args["quality"]] += args["quantity"]
    shipped_ids = {row["operation_id"] for row in shipped}
    result.update(
        shipment_status="verified",
        shipped=[{"item_id": item, "quality": quality, "quantity": count}
                 for (item, quality), count in sorted(quantities.items())],
        shipment_refs=[{"operation_id": row["operation_id"], "after_ref": row["evidence"]["ref"]}
                       for row in outcomes if row["operation_id"] in shipped_ids],
    )
    if settlement is None:
        result.update(settlement_status="unverified" if settlement_failed else "pending",
                      attribution_reason="no_verified_settlement")
        return result
    sleep = _stage(records, operation, "farm_sleep")
    manifest = _manifest(sleep["metadata"]["shipping_items"])
    legacy_reason = ("mixed_shipping_manifest" if manifest != quantities
                     else "complete_itemized_settlement_unavailable")
    result.update(settlement_status="verified", settlement_id=settlement["settlement_id"],
                  fish_income=settlement["fish_income"],
                  attribution_reason=settlement.get("fish_income_reason", legacy_reason))
    return result


def fishing_progress(
    records: Sequence[Mapping[str, Any]], booking: MountainFishing, goal: SeasonGoal, run_id: str | None,
    *, itinerary: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Read catch and income evidence from one run, save and farmer's journal."""
    operation = fishing_operation_id(run_id, goal.id, booking.outing_date if itinerary else None) if run_id else None
    catches = catch_proof(records, booking, operation) if operation else []
    count = sum(row["quantity"] for row in catches)
    target = goal.success[0].value
    evidence = None
    if count and goal.success[0].matches(count):
        last = catches[-1]["outcome"]
        evidence = {**last, "evidence": {**last["evidence"], "metrics": {MOUNTAIN_FISH_METRIC: count},
                                         "catch_operation_ids": [row["operation_id"] for row in catches]}}
    settlement, settlement_failed, income = None, False, None
    if operation is not None:
        scheduled = day_index(booking.outing_date)
        window = [row for row in records if scheduled <= day_index(row["game_date"]) <= scheduled + 1]
        if booking.ship_surplus:
            try:
                settlement = reconcile_fishing_settlement(window, operation_id=operation)
            except (KeyError, TypeError, ValueError, SeasonPaused):
                settlement_failed = True
        income = _income_evidence(window, booking, operation, catches, settlement, settlement_failed)
    return {"goal_id": goal.id, "outing_date": booking.outing_date, "operation_id": operation,
            "target_catches": target, "verified_catches": count,
            "catch_evidence": [{key: value for key, value in row.items() if key != "outcome"} for row in catches],
            "settlement": settlement, "income_evidence": income}, evidence
