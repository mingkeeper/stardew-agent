"""Reconcile the two read-only economy comparisons at the season boundary."""

from collections import Counter

from ..host_economy import _mapping, _newer, _number, _rows
from ..season_closeout import _shipping
from ..season_loop import Data

SETTLEMENT_OBSERVATION = "summer1_shipping_observed"


def backpack(state: Data) -> Counter[tuple[str, int]] | None:
    items = _rows(_mapping(state.get("inventory")).get("items"))
    if items is None:
        return None
    counts: Counter[tuple[str, int]] = Counter()
    for item in items:
        identifier, quality, quantity = item.get("item_id"), _number(item.get("quality")), _number(item.get("quantity"))
        if not isinstance(identifier, str) or not identifier or quality is None or not quantity:
            return None
        counts[identifier, quality] += quantity
    return counts


def economy_state(state: Data) -> tuple[int | None, Counter[tuple[str, int]] | None]:
    return _number(state.get("wallet")), backpack(state)


def shipping_credit(spring: Data, morning: Data, evidence: Data) -> int | None:
    """Bind native shipping details to a stable, old-session Summer 1 wallet."""
    before = _mapping(evidence.get("before"))
    after = _mapping(evidence.get("after"))
    details = _mapping(evidence.get("details"))
    if (not _newer(morning, before) or not _newer(before, after)
            or before.get("map_id") != "FarmHouse" or after.get("map_id") != "FarmHouse"
            or economy_state(before) != economy_state(morning) or economy_state(after) != economy_state(morning)
            or _mapping(after.get("menu_state")).get("id") is None
            or _mapping(details.get("data")).get("settlement_ready") is not True):
        return None
    shipping = _shipping(before, after, details)
    start, end = _number(spring.get("wallet")), _number(morning.get("wallet"))
    if (shipping["pending_settlement"] is True and start is not None and end is not None
            and end > start and shipping["menu_total"] == end - start):
        return end - start
    return None


def compare_economy(before: Data, after: Data, *, settlement: Data | None = None) -> Data:
    start, old_items = economy_state(before)
    end, new_items = economy_state(after)
    wallet = {"before": start, "after": end, "delta": None, "status": "unknown"}
    if start is not None and end is not None:
        wallet.update(delta=end - start, status="matched" if start == end else "unexplained")
        if settlement is not None:
            wallet.update(status="settled", settlement=settlement)
    bag = {"status": "unknown", "changes": None}
    if old_items is not None and new_items is not None:
        changes = [
            {"item_id": item, "quality": quality, "before": old_items[item, quality], "after": new_items[item, quality]}
            for item, quality in sorted(old_items.keys() | new_items.keys())
            if old_items[item, quality] != new_items[item, quality]
        ]
        bag = {"status": "unexplained" if changes else "matched", "changes": changes}
    return {"wallet": wallet, "backpack": bag}


def economy_reason(overnight: Data, reload: Data) -> str | None:
    for phase, comparison in (("overnight", overnight), ("reload", reload)):
        statuses = {field["status"] for field in comparison.values()}
        if "unexplained" in statuses:
            return f"{phase}_economy_mismatch"
        if "unknown" in statuses:
            return f"{phase}_economy_unknown"
    return None
