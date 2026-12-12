"""在 SeasonLoop 的持久意图中保存并恢复春季采购轮次。"""

from collections import Counter
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any

from .host_economy import _SPRING_SEEDS, _inventory, _mapping, _number, _rows, _simulate_purchase, plan_purchase
from .season_loop import COMPLETED_ACTION_STATUSES, PlannedAction, SeasonPaused


def _validate_purchase(targets: Mapping[str, int], budget: int | None, reserve_gold: int | None,
                       operation_id: str, minimum_mode: str | None) -> None:
    if (not operation_id or minimum_mode not in (None, "buy", "stock")
            or (minimum_mode is None or budget is not None) and _number(budget) is None
            or (minimum_mode is None or reserve_gold is not None) and _number(reserve_gold) is None
            or any(item not in _SPRING_SEEDS or _number(goal) is None for item, goal in targets.items())):
        raise ValueError("采购轮次需要有效编号、预算与春季种子目标")


def _checkpoint(state: Mapping[str, Any]) -> tuple[int, Counter[tuple[str, int]]]:
    wallet = _number(state.get("wallet"))
    inventory = _inventory(state.get("inventory"))
    if wallet is None:
        raise SeasonPaused("purchase_wallet_unknown")
    if inventory is None:
        raise SeasonPaused("purchase_inventory_unknown")
    stock: Counter[tuple[str, int]] = Counter()
    for item in inventory.items:
        if item.quantity is None or item.quality is None:
            raise SeasonPaused("purchase_inventory_unknown")
        stock[item.item_id, item.quality] += item.quantity
    return wallet, stock


def _check_state(state: Mapping[str, Any], wallet: int, stock: Counter[tuple[str, int]]) -> None:
    actual_wallet, actual_stock = _checkpoint(state)
    if actual_wallet != wallet:
        raise SeasonPaused("purchase_wallet_changed")
    if actual_stock != stock:
        raise SeasonPaused("purchase_inventory_changed")


def _remaining(stock: Counter[tuple[str, int]], targets: Mapping[str, int]) -> dict[str, int]:
    return {seed: max(0, target - sum(count for (item, _), count in stock.items() if item == seed))
            for seed, target in targets.items()}


def _round_intents(records: Sequence[Mapping[str, Any]], operation_id: str) -> list[Mapping[str, Any]]:
    return [row for row in records if row["status"] == "intent"
            and _mapping(_mapping(row.get("metadata")).get("purchase_round")).get("operation_id") == operation_id]


def _minimum_basket(state: Mapping[str, Any], remaining: Mapping[str, int], floor: int,
                    prices: Mapping[str, int] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Verify the complete minimum against one quote and shared backpack capacity."""
    offers = _rows(_mapping(_mapping(state.get("menu_state")).get("shop")).get("entries")) or ()
    ids = [row.get("id") for row in offers if row.get("id")]
    if any(not isinstance(value, str) for value in ids) or len(set(ids)) != len(ids):
        raise SeasonPaused("purchase_minimum_quote_unverified")
    orders = []
    for seed, count in remaining.items():
        if not count:
            continue
        quote = plan_purchase(state, seed, count, stack_limit=999)
        if quote is None or quote["quantity"] != count:
            raise SeasonPaused("purchase_minimum_quote_or_stock_unverified")
        if prices is not None and prices.get(seed) != quote["expected_unit_price"]:
            raise SeasonPaused("purchase_minimum_price_changed")
        orders.append((seed, quote))
    if state["wallet"] - sum(order["quantity"] * order["expected_unit_price"] for _, order in orders) < floor:
        raise SeasonPaused("purchase_minimum_funds_insufficient")
    simulated = deepcopy(dict(state))
    for seed, order in orders:
        if plan_purchase(simulated, seed, order["quantity"], stack_limit=999, reserve_gold=floor) != order:
            raise SeasonPaused("purchase_minimum_capacity_unverified")
        rows = simulated["menu_state"]["shop"]["entries"]
        offer = next(row for row in rows if row.get("id") == order["offer_id"])
        _simulate_purchase(simulated, offer, order["quantity"], stack_limit=999)
    return orders


def _purchase_terms(state: Mapping[str, Any], targets: Mapping[str, int], *, operation_id: str,
                    budget: int | None, reserve_gold: int | None, minimum_mode: str | None) -> dict[str, Any]:
    wallet, stock = _checkpoint(state)
    if minimum_mode is None:
        return {"operation_id": operation_id, "budget": budget, "reserve_gold": reserve_gold,
                "targets": dict(targets), "opening_wallet": wallet}
    reserve = reserve_gold if reserve_gold is not None else 0
    effective = ({seed: quantity + sum(count for (item, _), count in stock.items() if item == seed)
                  for seed, quantity in targets.items()} if minimum_mode == "buy" else dict(targets))
    floor = max(reserve, wallet - budget) if budget is not None else reserve
    basket = _minimum_basket(state, _remaining(stock, effective), floor)
    price_by_seed = {seed: quote["expected_unit_price"] for seed, quote in basket}
    total = sum(quote["quantity"] * quote["expected_unit_price"] for _, quote in basket)
    return {"operation_id": operation_id, "budget": total, "reserve_gold": reserve, "targets": effective,
            "opening_wallet": wallet, "minimum_mode": minimum_mode, "unit_prices": price_by_seed}


def _restore_round(
    state: Mapping[str, Any], records: Sequence[Mapping[str, Any]], intents: Sequence[Mapping[str, Any]],
    purchase_round: Mapping[str, Any], goal_id: str | None,
) -> None:
    """逐笔核算已验证的数量与金币差额，核对原日志里的前后态。"""
    wallet = purchase_round["opening_wallet"]
    floor = max(wallet - purchase_round["budget"], purchase_round["reserve_gold"])
    _, stock = _checkpoint(intents[0]["evidence"]["before"])
    observed = {row["operation_id"]: row for row in records if row["status"] in COMPLETED_ACTION_STATUSES}
    identity = (state.get("save_key"), _mapping(state.get("player")).get("farmer_id"), state.get("game_date"))
    for intent in intents:
        after = observed.get(intent["operation_id"])
        if after is None:
            raise SeasonPaused("purchase_pending")
        for row in (intent, after):
            if (row.get("save_id"), row.get("farmer_id"), row.get("game_date")) != identity:
                raise SeasonPaused("purchase_identity_changed")
            if row.get("goal_id") != goal_id or _mapping(row.get("metadata")).get("purchase_round") != purchase_round:
                raise SeasonPaused("purchase_round_changed")
        evidence = intent["evidence"]
        before = evidence["before"]
        _check_state(before, wallet, stock)
        args = evidence["arguments"]
        menu = _mapping(before.get("menu_state"))
        shop = _mapping(menu.get("shop"))
        offer = next((row for row in shop.get("entries", ()) if row.get("id") == args.get("offer_id")), {})
        item, quality = offer.get("item_id"), _number(offer.get("quality"))
        count, price = _number(args.get("quantity")), _number(args.get("expected_unit_price"))
        if (evidence.get("tool") != "shop_buy" or item not in purchase_round["targets"] or quality is None
                or not count or price is None or wallet - count * price < floor):
            raise SeasonPaused("purchase_round_unverified")
        if purchase_round.get("minimum_mode") and (price != purchase_round["unit_prices"].get(item)
                                                   or count != _remaining(stock, purchase_round["targets"])[item]):
            raise SeasonPaused("purchase_round_unverified")
        wallet -= count * price
        stock[item, quality] += count
        _check_state(after["evidence"]["after"], wallet, stock)
    _check_state(state, wallet, stock)


def plan_spring_purchase(
    state: Mapping[str, Any], records: Sequence[Mapping[str, Any]], targets: Mapping[str, int], *,
    budget: int | None, operation_id: str, reserve_gold: int | None = 0, goal_id: str | None = None,
    minimum_mode: str | None = None,
) -> PlannedAction | None:
    """供 SeasonLoop 的 decide 使用，按当前报价提出一笔春种采购。

    operation_id 是调用方为轮次指定的稳定 ID，SeasonLoop 为每笔交易生成独立 ID。
    同一轮只能在同一存档、农夫和游戏日内恢复。重启后 SeasonLoop 先只读查询
    shop_buy_receipt 并核对后态，确认未结交易后才再次调用 decide。
    """
    _validate_purchase(targets, budget, reserve_gold, operation_id, minimum_mode)

    _, stock = _checkpoint(state)
    intents = _round_intents(records, operation_id)
    purchase_round = _purchase_terms(intents[0]["evidence"]["before"] if intents else state, targets,
                                     operation_id=operation_id, budget=budget, reserve_gold=reserve_gold,
                                     minimum_mode=minimum_mode)
    if intents:
        saved = intents[0]["metadata"]["purchase_round"]
        if saved != purchase_round:
            raise SeasonPaused("purchase_round_changed")
        _restore_round(state, records, intents, purchase_round, goal_id)

    floor = max(purchase_round["opening_wallet"] - purchase_round["budget"], purchase_round["reserve_gold"])
    if minimum_mode is not None:
        basket = _minimum_basket(state, _remaining(stock, purchase_round["targets"]), floor, purchase_round["unit_prices"])
        return (PlannedAction(goal_id, "shop_buy", basket[0][1], metadata={"purchase_round": purchase_round})
                if basket else None)
    for item, target in purchase_round["targets"].items():
        count = sum(amount for (item_id, _), amount in stock.items() if item_id == item)
        if count >= target:
            continue
        quote = plan_purchase(state, item, target - count, stack_limit=999, reserve_gold=floor)
        if quote is not None:
            return PlannedAction(goal_id, "shop_buy", quote, metadata={"purchase_round": purchase_round})
    return None


def _observed_exit(state: Mapping[str, Any], destination: str) -> PlannedAction:
    exits = [row for row in state.get("exits") or () if row["destination"]["map_id"] == destination]
    for row in exits:
        if row.get("available") is True:
            return PlannedAction(None, "travel_to", {"target": row["destination"]})
    if destination == "SeedShop" and exits and all(row.get("available") is False for row in exits):
        raise SeasonPaused("purchase_shop_closed")
    raise SeasonPaused("purchase_route_unavailable")


def decide_spring_shopping(
    state: Mapping[str, Any], records: Sequence[Mapping[str, Any]], targets: Mapping[str, int] | None, *,
    budget: int | None, operation_id: str, reserve_gold: int | None = 0, goal_id: str | None = None,
    minimum_mode: str | None = None,
) -> PlannedAction | None:
    """在春 2 调度中提出一笔前往皮埃尔杂货店、采购或离店的动作。

    targets 是显式背包目标。调度方选择采购时段、截止日和轮次编号；关店时可在新观察后重排。
    一轮购买结束后关闭商店菜单，离店后按背包数量确认目标。仍有缺额时暂停。
    """
    if not targets:
        return None
    _validate_purchase(targets, budget, reserve_gold, operation_id, minimum_mode)
    if not any(targets.values()):
        return None

    wallet, stock = _checkpoint(state)
    if minimum_mode is not None and reserve_gold is not None and wallet < reserve_gold:
        raise SeasonPaused("purchase_minimum_funds_insufficient")
    intents = _round_intents(records, operation_id) if minimum_mode is not None else []
    if intents:
        opening = intents[0]["evidence"]["before"]
        terms = _purchase_terms(opening, targets, operation_id=operation_id, budget=budget, reserve_gold=reserve_gold,
                                minimum_mode=minimum_mode)
        remaining = _remaining(stock, terms["targets"])
    else:
        remaining = dict(targets) if minimum_mode == "buy" else _remaining(stock, targets)
    met = not any(remaining.values())
    departing = any(row["status"] in COMPLETED_ACTION_STATUSES and row.get("game_date") == state.get("game_date")
                    and row["evidence"].get("tool") == "menu_close"
                    and _mapping(row.get("metadata")).get("purchase_departure") == operation_id for row in records)
    location = state.get("map_id")
    if location != "SeedShop":
        if met:
            return None
        if departing:
            raise SeasonPaused("purchase_targets_unmet")

    menu = _mapping(state.get("menu_state"))
    if location == "SeedShop":
        counters = [row for row in state.get("interactions") or () if row.get("kind") == "counter"]
        if menu:
            if (menu.get("kind") != "shop" or not any(row.get("id") == menu.get("object_id") for row in counters)):
                raise SeasonPaused("purchase_shop_menu_unknown")
            if not departing:
                purchase = plan_spring_purchase(state, records, targets, budget=budget, reserve_gold=reserve_gold,
                                                operation_id=operation_id, goal_id=goal_id, minimum_mode=minimum_mode)
                if purchase is not None:
                    return purchase
            if menu.get("closable") is not True or not menu.get("id"):
                raise SeasonPaused("purchase_shop_menu_not_ready")
            return PlannedAction(None, "menu_close", {"menu_id": menu["id"]},
                                 metadata={"purchase_departure": operation_id, "purchase_remaining": remaining})
        if state.get("menu") is not None:
            raise SeasonPaused("purchase_shop_menu_not_ready")
        if met or departing:
            return _observed_exit(state, "Town")
        counter = next((row for row in counters if row.get("available") is True), None)
        if counter is None:
            raise SeasonPaused("purchase_counter_unavailable")
        return PlannedAction(None, "interact", {"target": counter["target"], "object_id": counter["id"]})

    if menu or state.get("menu") is not None:
        raise SeasonPaused("purchase_shop_menu_unknown")
    destination = {"FarmHouse": "Farm", "Farm": "BusStop", "BusStop": "Town", "Town": "SeedShop"}.get(location)
    if destination is None:
        raise SeasonPaused("purchase_route_unavailable")
    return _observed_exit(state, destination)
