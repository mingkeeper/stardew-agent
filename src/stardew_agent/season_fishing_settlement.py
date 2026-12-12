"""Reconcile overnight fishing shipments using the native settlement menu and wallet."""

import json
from collections import Counter
from collections.abc import Sequence

from .host_economy import _mapping, _newer, _number, _rows
from .season_fishing import _observed_route, _require_fishing_control
from .season_fishing_shipping import _restore, _stock
from .season_loop import COMPLETED_ACTION_STATUSES, Data, PlannedAction, ReadTool, SeasonPaused, day_index


def _stage(records: Sequence[Data], operation_id: str, tool: str) -> Data | None:
    matches = [row for row in records if row["status"] == "intent" and row["evidence"]["tool"] == tool
               and _mapping(row.get("metadata")).get("fishing_settlement") == operation_id]
    if len(matches) > 1:
        raise SeasonPaused("fishing_settlement_journal_mismatch")
    return matches[0] if matches else None


def _finished(records: Sequence[Data], intent: Data) -> Data | None:
    return next((row["evidence"]["after"] for row in records if row["operation_id"] == intent["operation_id"]
                 and row["status"] in COMPLETED_ACTION_STATUSES), None)


def _shipped_fish(
    state: Data, records: Sequence[Data], operation_id: str,
) -> tuple[Counter[tuple[str, int]], dict[tuple[str, int], int]]:
    shipments = [row["evidence"]["arguments"] for row in records if row["status"] == "intent"
                 and row["evidence"]["tool"] == "farm_ship"
                 and _mapping(row.get("metadata")).get("fishing_shipping") == operation_id]
    fish: Counter[tuple[str, int]] = Counter()
    if not shipments:
        return fish, {}
    species, _, expected, bin_counts = _restore(state, records, operation_id)
    if _stock(state, species) != expected:
        raise SeasonPaused("fishing_shipping_inventory_changed")
    for args in shipments:
        fish[args["item_id"], args["quality"]] += args["quantity"]
    return fish, bin_counts


def _manifest(rows: object) -> Counter[tuple[str, int]]:
    items = _rows(rows)
    if items is None:
        raise SeasonPaused("fishing_settlement_manifest_unknown")
    result: Counter[tuple[str, int]] = Counter()
    for row in items:
        item, quality, quantity = row.get("item_id"), _number(row.get("quality")), _number(row.get("quantity"))
        if not isinstance(item, str) or not item or quality is None or quality > 4 or not quantity:
            raise SeasonPaused("fishing_settlement_manifest_unknown")
        result[item, quality] += quantity
    return result


def _attribute_fish_income(
    rows: object, *, total: int, evening: Counter[tuple[str, int]], shipped: Counter[tuple[str, int]],
) -> tuple[int | None, str]:
    try:
        settled = _manifest(rows)
        if not settled or evening - settled:
            return None, "settlement_items_unverified"
        amounts: Counter[tuple[str, int]] = Counter()
        for row in _rows(rows):
            amount = _number(row.get("amount"))
            if amount is None:
                return None, "settlement_items_unverified"
            amounts[row["item_id"], row["quality"]] += amount
        if sum(amounts.values()) != total:
            return None, "settlement_items_unverified"
    except (KeyError, TypeError, ValueError, SeasonPaused):
        return None, "settlement_items_unverified"
    # The native menu consolidates stacks. If it includes more of a variant
    # than this outing shipped, those units no longer have separate origins.
    if any(evening[key] != count or settled[key] != count for key, count in shipped.items()):
        return None, "shipping_source_ambiguous"
    return sum(amounts[key] for key in shipped), "native_settlement_items"


def _morning(records: Sequence[Data], sleep: Data) -> Data:
    before = sleep["evidence"]["before"]
    after = _finished(records, sleep)
    if after is None:
        raise SeasonPaused("fishing_settlement_pending")
    if (day_index(after["game_date"]) != day_index(before["game_date"]) + 1
            or not _newer(before, {**after, "game_date": before["game_date"]})):
        raise SeasonPaused("fishing_settlement_night_unverified")
    return after


def reconcile_fishing_settlement(records: Sequence[Data], *, operation_id: str) -> Data | None:
    """Read one settled night from the journal. Upsert by settlement_id on replay.

    shipping_income is the verified overnight batch total. fish_income uses
    complete native menu lines when every shipped variant has a unique source.
    """
    settle = _stage(records, operation_id, "farm_settle")
    if settle is None or (after := _finished(records, settle)) is None:
        return None
    sleep = _stage(records, operation_id, "farm_sleep")
    if sleep is None:
        raise SeasonPaused("fishing_settlement_journal_mismatch")
    evening, before = sleep["evidence"]["before"], settle["evidence"]["before"]
    morning = _morning(records, sleep)
    args = settle["evidence"]["arguments"]
    night = sleep["metadata"]
    if (not _newer(morning, before) or not _newer(before, after) or before.get("menu") != "ShippingMenu"
            or _mapping(before.get("menu_state")).get("id") != args["menu_id"] or after.get("menu") is not None
            or args["day"] != sleep["evidence"]["arguments"]["day"] + 1):
        raise SeasonPaused("fishing_settlement_menu_unverified")

    opening = _number(night.get("opening_wallet"))
    total = _number(settle["metadata"].get("shipping_total"))
    closing = _number(after.get("wallet"))
    if (opening is None or total is None or closing is None or evening.get("wallet") != opening
            or closing - opening != total or before.get("wallet") != closing
            or (first_wallet := _number(morning.get("wallet"))) is None or not opening <= first_wallet <= closing):
        raise SeasonPaused("fishing_settlement_wallet_unverified")
    receipt = next((row["evidence"]["receipt"] for row in records if row["status"] == "receipt"
                    and row["operation_id"] == settle["operation_id"]), None)
    if receipt is not None:
        proof = {"day": args["day"], "wallet": closing}
        if (receipt.get("status") != "succeeded" or receipt.get("reason") != "settled"
                or receipt.get("before") != proof or receipt.get("after") != proof
                or not all(receipt.get(key) == args[key] for key in ("operation_id", "session_id", "control_epoch"))):
            raise SeasonPaused("fishing_settlement_wallet_unverified")

    fish, bin_counts = _shipped_fish(evening, records, operation_id)
    manifest = _manifest(night.get("shipping_items"))
    if not fish or any(manifest[item] != count for item, count in bin_counts.items()):
        raise SeasonPaused("fishing_settlement_manifest_unverified")
    key = json.dumps([evening["save_key"], evening["player"]["farmer_id"], evening["game_date"]],
                     ensure_ascii=False, separators=(",", ":"))
    report = {"settlement_id": key, "shipping_date": evening["game_date"], "settlement_date": after["game_date"],
              "wallet_before": opening, "wallet_after": closing, "shipping_income": total,
              "fish_income": None,
              "fish_shipped": [{"item_id": item, "quality": quality, "quantity": count}
                               for (item, quality), count in sorted(fish.items())]}
    if (itemized := settle["metadata"].get("settlement_items")) is not None:
        value, reason = _attribute_fish_income(itemized, total=total, evening=manifest, shipped=fish)
        report.update(fish_income=value, fish_income_reason=reason)
    return report


async def plan_fishing_settlement(
    state: Data, records: Sequence[Data], read: ReadTool, *, operation_id: str, goal_id: str | None = None,
) -> PlannedAction | None:
    """Use after fishing shipping in the same SeasonLoop, with the outing ID.

    The sleep and settle intents durably retain the inputs to the read-only
    settlement report. SeasonLoop handles interrupted actions before planning.
    """
    if not operation_id:
        raise ValueError("鱼获结算需要本轮钓鱼编号")
    if _stage(records, operation_id, "farm_settle") is not None:
        if reconcile_fishing_settlement(records, operation_id=operation_id) is None:
            raise SeasonPaused("fishing_settlement_pending")
        return None

    metadata = {"fishing_settlement": operation_id}
    sleep = _stage(records, operation_id, "farm_sleep")
    if sleep is not None:
        morning = _morning(records, sleep)
        if state["game_date"] != morning["game_date"]:
            raise SeasonPaused("fishing_settlement_night_unverified")
        if state.get("menu") is None:
            raise SeasonPaused("settlement_not_ready")
        if state.get("menu") != "ShippingMenu":
            raise SeasonPaused("fishing_settlement_menu_unverified")
    else:
        fish, bin_counts = _shipped_fish(state, records, operation_id)
        if not fish:
            return None
        _require_fishing_control(state)
        if state.get("map_id") != "FarmHouse":
            return _observed_route(state, {"Farm": ("FarmHouse",)})

    details = await read("farm_details", {"section": "shipping"})
    fresh = _mapping((await read("observe", {})).get("observation"))
    data = _mapping(details.get("data"))
    day, wallet = _number(details.get("day")), _number(data.get("wallet"))
    if (not _newer(state, fresh) or details.get("section") != "shipping" or details.get("map_id") != state.get("map_id")
            or fresh.get("map_id") != state.get("map_id") or day is None or wallet is None
            or fresh.get("wallet") != wallet):
        raise SeasonPaused("fishing_settlement_context_changed")

    if sleep is not None:
        menu, total = details.get("menu_id"), _number(data.get("shipping_income"))
        if (not _newer(morning, fresh) or fresh.get("menu") != "ShippingMenu"
                or not menu or menu != _mapping(fresh.get("menu_state")).get("id")
                or day != sleep["evidence"]["arguments"]["day"] + 1 or total is None
                or data.get("pending_settlement") is not True):
            raise SeasonPaused("fishing_settlement_menu_unverified")
        if data.get("settlement_ready") is not True:
            raise SeasonPaused("settlement_not_ready")
        metadata["shipping_total"] = total
        if data.get("settlement_items") is not None:
            metadata["settlement_items"] = data["settlement_items"]
        return PlannedAction(goal_id, "farm_settle", {"day": day, "menu_id": menu}, metadata=metadata)

    _require_fishing_control(fresh)
    bed = _mapping(data.get("bed"))
    manifest = _manifest(data.get("items"))
    if (data.get("pending_settlement") is not False or bed.get("map_id") != "FarmHouse"
            or any(_number(bed.get(axis)) is None for axis in ("x", "y"))
            or any(manifest[item] != count for item, count in bin_counts.items())):
        raise SeasonPaused("fishing_settlement_manifest_unverified")
    _shipped_fish(fresh, records, operation_id)
    return PlannedAction(goal_id, "farm_sleep", {"day": day, "target": dict(bed)},
                         metadata={**metadata, "opening_wallet": wallet, "shipping_items": data["items"]})
