"""Read-only proof of a completed spring shopping round."""

from collections.abc import Mapping
from typing import Any

from ..host_economy import _context, _mapping, _newer, _number, _rows
from ..season_loop import SeasonPaused
from ..season_purchase import _checkpoint, _purchase_terms, _restore_round
from .contracts import SeasonPlan, date_order

# Exact legacy names emitted before the plan prompt had a canonical shopping check.
_SEED_METRICS = {
    "unsupported_inventory_bean_starters": "(O)473",
    "unsupported_inventory_cauliflower_seeds": "(O)474",
    "unsupported_inventory_potato_seeds": "(O)475",
}
SHOPPING_METRIC_TYPES = {
    "shopping_targets_met": bool,
    "unsupported_pierre_shopping_completed": bool,
    "unsupported_shopping_gold_spent": int,
    "unsupported_gold_after_shopping": int,
    **dict.fromkeys(_SEED_METRICS, int),
}


def journal_snapshot(row: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    evidence = _mapping(row.get("evidence"))
    snapshot = _mapping(evidence.get(key))
    identity = (row.get("save_id"), row.get("farmer_id"), row.get("game_date"))
    context = _context(snapshot)
    if (context[:3] != identity or not isinstance(context[3], str) or not context[3]
            or _number(context[4]) is None or not _number(snapshot.get("seq"))
            or not isinstance(evidence.get("ref"), str) or not evidence["ref"].strip()):
        raise SeasonPaused("journal_snapshot_unverified")
    return snapshot


def _verify_window(intent: Mapping[str, Any], proof: Mapping[str, Any], final: Mapping[str, Any]) -> None:
    before, after = journal_snapshot(intent, "before"), journal_snapshot(proof, "after")
    evidence = proof["evidence"]
    args = _mapping(intent["evidence"].get("arguments"))
    menu = _mapping(before.get("menu_state"))
    shop = _mapping(menu.get("shop"))
    quote = next((row for row in _rows(shop.get("entries")) or () if row.get("id") == args.get("offer_id")), {})
    if (evidence.get("verified_by") != "observation" or not _newer(before, after)
            or _context(after) != _context(final) or after["seq"] > final["seq"]
            or args.get("operation_id") != intent["operation_id"]
            or args.get("session_id") != before["session_id"] or args.get("control_epoch") != before["control_epoch"]
            or not args.get("menu_id") or menu.get("id") != args["menu_id"]
            or shop.get("currency") != 0 or not args.get("offer_id") or quote.get("trade_item")
            or _number(quote.get("price")) is None or quote["price"] != args.get("expected_unit_price")
            or before.get("map_id") != "SeedShop" or after.get("map_id") != "SeedShop"):
        raise SeasonPaused("shopping_transaction_unverified")


def shopping_evidence(
    plan: SeasonPlan, records: list[Mapping[str, Any]], game_date: str | None,
) -> dict[str, Any] | None:
    """Return derived evidence from a scoped journal ending in a verified stock result."""
    shopping, deadline = plan.shopping, plan.shopping_deadline
    if shopping is None or deadline is None or not records:
        return None
    try:
        # progress can be queried at an earlier date than the latest entry in the journal.
        cutoff = min(date_order(deadline), date_order(game_date)) if game_date is not None else date_order(deadline)
        start = date_order(plan.start_date) if plan.start_date is not None else (0, 0, 0)
        records = [row for row in records if start <= date_order(row["game_date"]) <= cutoff]
        checkout = next((row for row in reversed(records)
                         if row["status"] in ("observed", "verified")
                         and isinstance(row.get("operation_id"), str) and row["operation_id"].strip()
                         and _mapping(row.get("evidence")).get("tool") == "menu_close"
                         and _mapping(row.get("evidence")).get("verified_by") == "observation"
                         and _mapping(row.get("metadata")).get("purchase_departure")
                         == f"{row['run_id']}:shopping:{shopping.goal_id}"), None)
        completion = checkout or next((row for row in reversed(records) if row["status"] == "completed"), None)
        if completion is None:
            return None
        final = journal_snapshot(completion, "after")
        wallet, stock = _checkpoint(final)
        counts = {seed: sum(count for (item, _), count in stock.items() if item == seed)
                  for seed in shopping.targets.keys() | _SEED_METRICS.values()}
        if wallet < (shopping.reserve_gold or 0) or any(counts[seed] < target for seed, target in shopping.targets.items()):
            return None
        round_id = f"{completion['run_id']}:shopping:{shopping.goal_id}"
        phases: dict[str, dict[str, Mapping[str, Any]]] = {"intent": {}, "verified": {}}
        for row in records:
            status = row["status"]
            evidence = _mapping(row.get("evidence"))
            round_data = _mapping(_mapping(row.get("metadata")).get("purchase_round"))
            if status not in phases or evidence.get("tool") != "shop_buy":
                continue
            if row.get("goal_id") != shopping.goal_id and round_data.get("operation_id") != round_id:
                continue
            operation_id = row.get("operation_id")
            if (row.get("goal_id") != shopping.goal_id or round_data.get("operation_id") != round_id
                    or not isinstance(operation_id, str) or not operation_id.strip() or row.get("mode") != completion.get("mode")):
                return None
            previous = phases[status].setdefault(operation_id, row)
            if {**previous, "evidence": {**previous["evidence"], "ref": evidence.get("ref")}} != row:
                return None
        intents, verified = phases["intent"], phases["verified"]
        if intents.keys() != verified.keys():
            return None
        if intents:
            ordered = list(intents.values())
            first = ordered[0]
            opening = _number(first["metadata"]["purchase_round"].get("opening_wallet"))
            if opening is None:
                return None
            round_data = {"operation_id": round_id, "targets": shopping.targets, "budget": shopping.budget,
                          "reserve_gold": shopping.reserve_gold, "opening_wallet": opening}
            if shopping.minimum_mode is not None:
                round_data = _purchase_terms(journal_snapshot(first, "before"), shopping.targets, operation_id=round_id,
                                             budget=shopping.budget, reserve_gold=shopping.reserve_gold,
                                             minimum_mode=shopping.minimum_mode)
                if any(counts[seed] < target for seed, target in round_data["targets"].items()):
                    return None
            for operation_id, intent in intents.items():
                _verify_window(intent, verified[operation_id], final)
            _restore_round(final, list(verified.values()), ordered, round_data, shopping.goal_id)
        else:
            if shopping.minimum_mode == "buy":
                return None
            # Existing stock must be evidenced before the run and still present at completion.
            first = records[0]
            if (first.get("status") != "started" or first.get("mode") != completion.get("mode")
                    or first["evidence"].get("goals") != plan.model_dump(mode="json")):
                return None
            opening, old_stock = _checkpoint(journal_snapshot(first, "after"))
            if opening != wallet or any(sum(count for (item, _), count in old_stock.items() if item == seed) < target
                                        for seed, target in shopping.targets.items()):
                return None
    except (KeyError, TypeError, ValueError, SeasonPaused):
        return None

    return {
        **completion,
        "goal_id": shopping.goal_id,
        "evidence": {
            **completion["evidence"],
            "round_id": round_id,
            "operation_ids": list(intents),
            "purchase_refs": [row["evidence"].get("ref") for row in verified.values()],
            "metrics": {
                "shopping_targets_met": True,
                "unsupported_pierre_shopping_completed": bool(intents),
                "unsupported_shopping_gold_spent": opening - wallet,
                "unsupported_gold_after_shopping": wallet,
                **{metric: counts[seed] for metric, seed in _SEED_METRICS.items()},
            },
        },
    }
