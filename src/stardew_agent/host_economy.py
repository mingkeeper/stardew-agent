"""宿主侧资源核算。输入为 MCP 结构化结果中的 observation 和动作回执。"""

from collections.abc import Mapping, Sequence
from typing import Any

from .contracts import Inventory, InventoryItem, TileRef

_WOOD = "(O)388"


def _number(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _rows(value: Any) -> Sequence[Mapping[str, Any]] | None:
    if isinstance(value, (list, tuple)) and all(isinstance(row, Mapping) for row in value):
        return value
    return None


def _inventory(raw: Any) -> Inventory | None:
    data = _mapping(raw)
    rows = _rows(data.get("items"))
    if rows is None or any(not isinstance(row.get("item_id"), str) or not row["item_id"] for row in rows):
        return None
    return Inventory(tuple(InventoryItem(
        item_id=row["item_id"], name="", quantity=_number(row.get("quantity")),
        slot=_number(row.get("slot")), quality=_number(row.get("quality")),
        max_stack=_number(row.get("max_stack")),
    ) for row in rows), capacity=_number(data.get("capacity")))


def _quantity(raw: Any, item_id: str) -> int | None:
    inventory = _inventory(raw)
    return None if inventory is None else inventory.quantity_of(item_id)


def _context(observation: Mapping[str, Any]) -> tuple[Any, ...]:
    return (observation.get("save_key"), _mapping(observation.get("player")).get("farmer_id"),
            observation.get("game_date"), observation.get("session_id"), observation.get("control_epoch"))


def _same_context(first: Mapping[str, Any], second: Mapping[str, Any]) -> bool:
    context = _context(first)
    return (all(isinstance(value, str) and value for value in context[:-1])
            and _number(context[-1]) is not None and context == _context(second))


def _chest_inventory(observation: Mapping[str, Any], chest: TileRef) -> Any:
    menu = _mapping(observation.get("menu_state"))
    container = _mapping(menu.get("container"))
    return container if container.get("target") == chest.to_dict() else None


def _wood_drops(frames: Sequence[Mapping[str, Any]]) -> int | None:
    drops: dict[str, int] = {}
    if not frames:
        return None
    for frame in frames:
        rows = _rows(frame.get("pickups"))
        if rows is None:
            return None
        for row in rows:
            item_id = row.get("item_id")
            if not item_id:
                return None
            if item_id != _WOOD:
                continue
            drop_id, quantity = row.get("id"), _number(row.get("quantity"))
            if not isinstance(drop_id, str) or not drop_id or quantity is None:
                return None
            drops[drop_id] = max(quantity, drops.get(drop_id, 0))
    return sum(drops.values())


def reconcile_wood(
    gathering: Sequence[Mapping[str, Any]], final: Mapping[str, Any], chest: TileRef,
    craft_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """核算一次采木窗口以及同日新箱中的木材。

    gathering 应覆盖从采木前到结束的观测。宿主须确保窗口内背包木材只因拾取而变化，
    并绑定随后制作这口新箱的回执。掉落只统计窗口内看见的木材实体。
    final 应同时读取背包和这口新箱；unaccounted_wood 是仍需解释的差额。
    """
    save, farmer, date, session, _ = _context(final)
    final_seq = _number(final.get("seq"))
    frames = {}
    for frame in gathering:
        seq = _number(frame.get("seq"))
        if not _same_context(frame, final) or seq is None or final_seq is None or seq > final_seq:
            frames.clear()
            break
        frames[seq] = frame
    seqs = sorted(frames)
    start = _quantity(frames[seqs[0]].get("inventory"), _WOOD) if seqs else None
    end = _quantity(frames[seqs[-1]].get("inventory"), _WOOD) if seqs else None
    picked = end - start if len(seqs) > 1 and start is not None and end is not None and end >= start else None

    receipt = _mapping(craft_receipt)
    operation = receipt.get("operation_id") if session and receipt.get("session_id") == session else None
    after = _mapping(receipt.get("after"))
    consumed = _mapping(after.get("consumed"))
    spent = None
    if (operation and receipt.get("status") == "succeeded" and after.get("recipe") == "Chest"
            and after.get("cooking") is False and after.get("item_id") == "(BC)130"
            and _number(after.get("gained")) == 1 and _number(consumed.get("388")) == 50):
        spent = 50

    backpack = _quantity(final.get("inventory"), _WOOD)
    stored = _quantity(_chest_inventory(final, chest), _WOOD)
    unexplained = None
    if start is not None and picked is not None and spent is not None and backpack is not None and stored is not None:
        unexplained = start + picked - spent - backpack - stored
    return {
        "save_id": save, "farmer_id": farmer, "game_date": date, "operation_id": operation,
        "evidence": {"session_id": session, "gathering_seqs": seqs, "final_seq": final_seq,
                     "chest": chest.to_dict(), "wood_at_start": start,
                     "wood_drops_seen": _wood_drops([frames[seq] for seq in seqs]), "wood_picked_up": picked,
                     "wood_spent_on_chest": spent, "wood_in_backpack": backpack,
                     "wood_in_chest": stored, "unaccounted_wood": unexplained},
    }


def _purchase_space(inventory: Inventory, item_id: str, quality: int, stack_limit: int) -> int | None:
    capacity = inventory.capacity
    slots = {item.slot for item in inventory.items}
    if capacity is None or len(slots) != len(inventory.items) or any(slot is None or slot >= capacity for slot in slots):
        return None
    space = (capacity - len(slots)) * stack_limit
    for item in inventory.items:
        if item.item_id != item_id or item.quality != quality:
            continue
        if item.quantity is None or item.max_stack is None:
            return None
        space += max(0, item.max_stack - item.quantity)
    return space


def plan_purchase(
    observation: Mapping[str, Any], item_id: str, desired: int, *, stack_limit: int,
    reserve_gold: int = 0,
) -> dict[str, Any] | None:
    """按当前金币报价规划一笔原版采购，返回可传给 shop_buy 的参数。

    stack_limit 由调用方按物品资料提供。每笔完成后重读报价、金币和背包，再规划下一笔。
    """
    menu = _mapping(observation.get("menu_state"))
    shop = _mapping(menu.get("shop"))
    entries = _rows(shop.get("entries"))
    wallet = _number(observation.get("wallet"))
    inventory = _inventory(observation.get("inventory"))
    if (menu.get("kind") != "shop" or not menu.get("id") or _number(shop.get("currency")) != 0
            or wallet is None or wallet != _number(shop.get("balance")) or inventory is None
            or not _number(desired) or not _number(stack_limit) or _number(reserve_gold) is None
            or wallet < reserve_gold or entries is None):
        return None
    for offer in entries:
        if (offer.get("item_id") != item_id or not offer.get("id") or offer.get("trade_item") is not None
                or offer.get("available") is not True or offer.get("supported") is not True):
            continue
        price, quality = _number(offer.get("price")), _number(offer.get("quality"))
        stock = desired if offer.get("infinite") is True else _number(offer.get("stock"))
        if price is None or quality is None or stock is None:
            continue
        space = _purchase_space(inventory, item_id, quality, stack_limit)
        if space is None:
            return None
        affordable = (wallet - reserve_gold) // price if price else desired
        quantity = min(desired, affordable, stock, space, stack_limit, 999)
        if quantity > 0:
            return {"menu_id": menu["id"], "offer_id": offer["id"],
                    "quantity": quantity, "expected_unit_price": price}
    return None


def verify_purchase(
    before: Mapping[str, Any], after: Mapping[str, Any], item_id: str, arguments: Mapping[str, Any],
) -> bool | None:
    """对单次采购窗口核对全部品质的入包净增和钱包净扣；无法比较时返回 None。"""
    first, last = _number(before.get("seq")), _number(after.get("seq"))
    if not _same_context(before, after) or first is None or last is None or last <= first:
        return None
    cost_each = _number(arguments.get("expected_unit_price"))
    quantity = _number(arguments.get("quantity"))
    old_wallet, new_wallet = _number(before.get("wallet")), _number(after.get("wallet"))
    old_count = _quantity(before.get("inventory"), item_id)
    new_count = _quantity(after.get("inventory"), item_id)
    if (cost_each is None or not quantity or old_wallet is None or new_wallet is None
            or old_count is None or new_count is None):
        return None
    return new_count - old_count == quantity and old_wallet - new_wallet == quantity * cost_each


def shipping_surplus(
    observation: Mapping[str, Any], item_id: str, chests: Mapping[TileRef, Mapping[str, Any] | None],
) -> int | None:
    """计算背包可出货数量，按物品 ID 跨品质和指定箱子留一份。

    每口箱须有本次盘点打开该箱时的观测，且盘点后内容未再改变。
    返回背包总量上限。调用方须用当前栏位与出货箱读数提交一笔，再重新核算。
    """
    backpack = _quantity(observation.get("inventory"), item_id)
    seq = _number(observation.get("seq"))
    if backpack is None or seq is None:
        return None
    retained = 0
    for chest, reading in chests.items():
        if reading is None or not _same_context(observation, reading):
            return None
        read_seq = _number(reading.get("seq"))
        quantity = _quantity(_chest_inventory(reading, chest), item_id)
        if read_seq is None or read_seq > seq or quantity is None:
            return None
        retained += quantity
    return min(backpack, max(0, backpack + retained - 1))
