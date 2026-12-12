"""Read-only spring seed allocation over saved farm and shop observations."""

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from ..host_economy import _inventory, _mapping, _newer, _number, _purchase_space, _rows, plan_purchase
from .contracts import SPRING_SHOPPING_SEEDS, SpringShopping, date_order

_BEAN = "(O)473"
_POTATO = "(O)475"
_STACK = 999


def _plots(farm: Mapping[str, Any], candidates: Any) -> dict[tuple[int, int], bool] | None:
    declared, tiles = _rows(candidates), _rows(farm.get("tiles"))
    if declared is None or tiles is None:
        return None
    samples = {(tile["x"], tile["y"]): tile for tile in tiles if tile.get("map_id") == "Farm"
               and all(_number(tile.get(axis)) is not None for axis in ("x", "y"))}
    available = {}
    for candidate in declared:
        if any(_number(candidate.get(axis)) is None for axis in ("x", "y")):
            return None
        point = candidate["x"], candidate["y"]
        tile = samples.get(point, {})
        if (tile.get("same_frame") is not True or type(tile.get("in_bounds")) is not bool
                or type(tile.get("walkable")) is not bool or "crop" not in tile
                or (tile.get("has_hoe_dirt") is not True and type(tile.get("tillable")) is not bool)):
            return None
        if (tile["in_bounds"] and tile["walkable"] and tile["crop"] is None and not tile.get("obstacle")
                and (tile.get("has_hoe_dirt") is True or tile["tillable"])):
            available[point] = available.get(point, False) or candidate.get("trellis") is True
    return available


def _simulate_purchase(state: dict[str, Any], offer: dict[str, Any], quantity: int) -> None:
    """Reserve shared slots and charge the copied wallet for the next preview line."""
    bag = state["inventory"]
    items = bag["items"]
    remaining = quantity
    for item in items:
        if item["item_id"] == offer["item_id"] and item.get("quality") == offer["quality"]:
            take = min(remaining, max(0, item["max_stack"] - item["quantity"]))
            item["quantity"] += take
            remaining -= take
    occupied = {item["slot"] for item in items}
    for slot in range(bag["capacity"]):
        if not remaining:
            break
        if slot not in occupied:
            take = min(remaining, _STACK)
            items.append({"slot": slot, "item_id": offer["item_id"], "quantity": take,
                          "quality": offer["quality"], "max_stack": _STACK})
            remaining -= take
    state["wallet"] -= quantity * offer["price"]
    state["menu_state"]["shop"]["balance"] = state["wallet"]
    if offer.get("infinite") is not True:
        offer["stock"] -= quantity


def _quote_shortfall(state: dict[str, Any], offer: dict[str, Any], floor: int, needed: int) -> str:
    if not offer:
        return "quote_unknown"
    price = offer["price"]
    inventory = _inventory(state["inventory"])
    space = _purchase_space(inventory, offer["item_id"], offer["quality"], _STACK) if inventory is not None else None
    if space is None:
        return "inventory_unverified"
    limits = {
        "backpack_space": space,
        "stock": needed if offer.get("infinite") is True else offer["stock"],
        "budget": (state["wallet"] - floor) // price if price else needed,
        "order_limit": _STACK,
    }
    return min(limits, key=limits.__getitem__)


def preview_shopping(request: Mapping[str, Any]) -> dict[str, Any]:
    """Suggest explicit backpack targets without creating a game operation."""
    shop, farm = _mapping(request.get("shop")), _mapping(request.get("farm"))
    budget, reserve = _number(request.get("budget")), _number(request.get("reserve_gold"))
    wallet = _number(shop.get("wallet"))
    menu = _mapping(shop.get("menu_state"))
    quotes = _mapping(menu.get("shop"))
    entries = _rows(quotes.get("entries"))
    inventory = _inventory(shop.get("inventory"))
    explicit = request.get("explicit_targets", {})
    flexible = request.get("flexible", [])
    if (not isinstance(explicit, dict) or any(seed not in SPRING_SHOPPING_SEEDS or not _number(count)
                                             for seed, count in explicit.items())
            or not isinstance(flexible, list) or any(not isinstance(seed, str) or seed not in SPRING_SHOPPING_SEEDS
                                                     for seed in flexible)
            or not (explicit or flexible)):
        raise ValueError("使用春季种子 ID 指定明确背包目标或待分配品种")

    def blocked(reason: str) -> dict[str, Any]:
        return {"status": "unverified", "reason": reason, "shopping": None}

    if budget is None or reserve is None:
        return blocked("budget_unknown" if budget is None else "reserve_gold_unknown")
    if (shop.get("map_id") != "SeedShop" or menu.get("kind") != "shop" or not menu.get("id")
            or _number(quotes.get("currency")) != 0 or wallet is None or _number(quotes.get("balance")) != wallet
            or entries is None):
        return blocked("shop_quote_unverified")
    ids = [offer["id"] for offer in entries if offer.get("id")]
    if any(not isinstance(offer_id, str) for offer_id in ids) or len(set(ids)) != len(ids):
        return blocked("shop_quote_unverified")
    if farm.get("map_id") != "Farm" or not _newer(farm, shop) or date_order(shop["game_date"])[1] != 0:
        return blocked("farm_snapshot_unverified")
    plots = _plots(farm, request.get("plots"))
    if plots is None:
        return blocked("plot_evidence_missing")
    if inventory is None or _purchase_space(inventory, "", 0, _STACK) is None:
        return blocked("inventory_unverified")
    held = {seed: inventory.quantity_of(seed) for seed in set(explicit) | set(flexible)}
    if any(count is None for count in held.values()):
        return blocked("inventory_unverified")
    if wallet < reserve:
        return {"status": "incomplete", "reason": "reserve_gold_shortfall", "shopping": None}
    state = deepcopy(dict(shop))
    floor = max(wallet - budget, reserve)
    entries = state["menu_state"]["shop"]["entries"]
    allocations, shortfalls = {}, []

    def allocate(seed: str, wanted: int, *, required: bool = True) -> None:
        eligible = [point for point, trellis in plots.items() if trellis or seed != _BEAN]
        if seed != _BEAN:
            eligible.sort(key=plots.__getitem__)
        selected = eligible[:wanted]
        line = allocations.setdefault(seed, {"existing": 0, "buy": 0, "plots": [], "quotes": []})
        existing = min(len(selected), held[seed] - line["existing"])
        needed = len(selected) - existing
        bought = 0
        reason = "trellis_plot" if seed == _BEAN else "plot_capacity"
        if needed:
            offers = {offer["id"]: offer for offer in entries
                      if offer.get("item_id") == seed and offer.get("id") and offer.get("trade_item") is None
                      and offer.get("available") is True and offer.get("supported") is True
                      and _number(offer.get("price")) is not None and _number(offer.get("quality")) is not None
                      and (offer.get("infinite") is True or _number(offer.get("stock")) is not None)}
            order = plan_purchase(state, seed, needed, stack_limit=_STACK, reserve_gold=floor)
            offer = offers[order["offer_id"]] if order else next(iter(offers.values()), {})
            bought = order["quantity"] if order else 0
            if bought < needed:
                reason = _quote_shortfall(state, offer, floor, needed)
                if reason == "quote_unknown" and any(entry.get("item_id") == seed and entry.get("available") is False
                                                     for entry in entries):
                    reason = "quote_unavailable"
            if order:
                _simulate_purchase(state, offer, bought)
                line["quotes"].append({"offer_id": order["offer_id"], "quantity": bought,
                                       "unit_price": order["expected_unit_price"]})
        line["existing"] += existing
        line["buy"] += bought
        for x, y in selected[:existing + bought]:
            line["plots"].append({"map_id": "Farm", "x": x, "y": y})
            del plots[x, y]
        if required and existing + bought < wanted:
            shortfalls.append({"seed_id": seed, "missing": wanted - existing - bought, "reason": reason})

    for seed in sorted(explicit, key=lambda seed: seed != _BEAN):
        allocate(seed, explicit[seed])
    if not shortfalls:
        for seed in sorted(dict.fromkeys(flexible), key=lambda seed: seed != _BEAN):
            if seed not in explicit:
                allocate(seed, 1)
    if not shortfalls and _POTATO in flexible and _POTATO not in explicit:
        allocate(_POTATO, len(plots), required=False)
    shopping = None
    if not shortfalls:
        targets = {seed: explicit.get(seed, held[seed] + line["buy"]) for seed, line in allocations.items()}
        shopping = SpringShopping(targets=targets, budget=budget, reserve_gold=reserve,
                                  goal_id=request.get("goal_id")).model_dump()
    return {"status": "ready" if shopping else "incomplete", "shopping": shopping, "shortfalls": shortfalls,
            "allocations": allocations, "estimated_spend": wallet - state["wallet"], "estimated_wallet": state["wallet"],
            "farm_seq": farm["seq"], "shop_seq": shop["seq"]}
