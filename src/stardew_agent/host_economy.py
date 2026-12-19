"""宿主侧资源核算。输入为 MCP 结构化结果中的 observation 和动作回执。"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from hashlib import sha256
from typing import Any

from mcp.shared.exceptions import McpError

from .contracts import Inventory, InventoryItem, TileRef

_WOOD = "(O)388"
_SPRING_SEEDS = {"(O)475", "(O)474", "(O)473"}  # Potato, Cauliflower, Bean Starter
_ToolCall = Callable[[str, dict[str, Any]], Awaitable[Mapping[str, Any] | None]]


def _number(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if type(value) is dict or isinstance(value, Mapping) else {}


def _rows(value: Any) -> Sequence[Mapping[str, Any]] | None:
    if isinstance(value, (list, tuple)) and all(type(row) is dict or isinstance(row, Mapping) for row in value):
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


def _newer(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    first, last = _number(before.get("seq")), _number(after.get("seq"))
    return first is not None and last is not None and first < last and _same_context(before, after)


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
    craft_receipt: Mapping[str, Any] | None = None, *, wood_picked_up_during_craft: int = 0,
) -> dict[str, Any]:
    """核算一次采木窗口以及同日新箱中的木材。

    gathering 应覆盖从采木前到结束的观测。宿主须确保窗口内背包木材只因拾取而变化，
    并绑定随后制作这口新箱的回执。同次制作期间的独立实收只计入已验证的数量。
    掉落只统计窗口内看见的木材实体。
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
    if picked is not None and spent is not None:
        picked += wood_picked_up_during_craft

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


def _simulate_purchase(state: dict[str, Any], offer: dict[str, Any], quantity: int, *, stack_limit: int) -> None:
    """Reserve shared slots and charge the copied wallet for the next quote."""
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
            take = min(remaining, stack_limit)
            items.append({"slot": slot, "item_id": offer["item_id"], "quantity": take,
                          "quality": offer["quality"], "max_stack": stack_limit})
            remaining -= take
    state["wallet"] -= quantity * offer["price"]
    state["menu_state"]["shop"]["balance"] = state["wallet"]
    if offer.get("infinite") is not True:
        offer["stock"] -= quantity


def verify_purchase(
    before: Mapping[str, Any], after: Mapping[str, Any], item_id: str, arguments: Mapping[str, Any],
) -> bool | None:
    """对单次采购窗口核对全部品质的入包净增和钱包净扣；无法比较时返回 None。"""
    if not _newer(before, after):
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


async def _call(tool: _ToolCall, name: str, args: dict[str, Any]) -> Mapping[str, Any]:
    try:
        return _mapping(await tool(name, args))
    except (McpError, OSError):
        return {}


async def _observe(read: _ToolCall) -> Mapping[str, Any]:
    return _mapping((await _call(read, "observe", {})).get("observation"))


def _action_args(observation: Mapping[str, Any], operation_id: str) -> dict[str, Any]:
    return {"operation_id": operation_id, "session_id": observation["session_id"],
            "control_epoch": observation["control_epoch"]}


async def purchase_spring_seeds(
    read: _ToolCall, execute: _ToolCall, targets: Mapping[str, int], *,
    budget: int, operation_id: str, reserve_gold: int = 0, opening_wallet: int | None = None,
) -> dict[str, Any]:
    """在已打开的商店里按调用方顺序补足土豆、花椰菜和青豆种子目标库存。

    read 返回 MCP 结构化读数。execute 沿用宿主的单笔写入与持久回执记录，
    回执丢失时可返回 None，MCP 或通信异常也会触发对账。调用方应串行执行，先处理未结操作再重启流程。
    首笔写入前由调用方持久记录 opening_wallet、budget、reserve_gold 和 operation_id，
    恢复时使用同一组值。同一轮的钱包变化须来自该轮采购。已有背包库存计入 targets，
    verified_spent 只统计本次调用已核实的支出。
    """
    if (not operation_id or _number(budget) is None or _number(reserve_gold) is None
            or (opening_wallet is not None and _number(opening_wallet) is None)
            or any(item not in _SPRING_SEEDS or _number(goal) is None for item, goal in targets.items())):
        raise ValueError("采购目标须为支持的种子 ID 和非负数量，且需要有效预算与操作编号")

    state = await _observe(read)
    wallet = _number(state.get("wallet"))
    evidence = []
    spent = 0

    def result(status: str, reason: str) -> dict[str, Any]:
        inventory = state.get("inventory")
        remaining = {item: None if (count := _quantity(inventory, item)) is None else max(0, goal - count)
                     for item, goal in targets.items()}
        return {"status": status, "reason": reason, "operation_id": operation_id, "verified_spent": spent,
                "remaining": remaining, "evidence": evidence}

    if opening_wallet is None:
        return result("blocked", "opening_wallet_unknown")
    if wallet is None or not _same_context(state, state) or _number(state.get("seq")) is None:
        return result("blocked", "observation_unavailable")
    floor = max(opening_wallet - budget, reserve_gold)
    for item, goal in targets.items():
        count = _quantity(state.get("inventory"), item)
        if count is None:
            return result("partial" if evidence else "blocked", "inventory_unknown")
        while count < goal:
            quote = plan_purchase(state, item, goal - count, stack_limit=999, reserve_gold=floor)
            if quote is None:
                break
            digest = sha256(f"{operation_id}:{item}:{count}".encode()).hexdigest()
            args = {**_action_args(state, f"buy:{digest}"), **quote}
            receipt = await _call(execute, "shop_buy", args)
            after = await _observe(read)
            matched = verify_purchase(state, after, item, quote)
            status = receipt.get("status")
            evidence.append({"item_id": item, "operation_id": args["operation_id"], "arguments": args,
                             "receipt": status, "verified": matched, "before_seq": state.get("seq"),
                             "after_seq": after.get("seq"), "wallet_before": state.get("wallet"),
                             "wallet_after": after.get("wallet"), "inventory_before": count,
                             "inventory_after": _quantity(after.get("inventory"), item)})
            state = after
            if matched is not True or status not in (None, "unknown", "succeeded"):
                return result("unknown", "purchase_unverified")
            spent += quote["quantity"] * quote["expected_unit_price"]
            count += quote["quantity"]

    summary = result("succeeded", "target_met")
    if any(summary["remaining"].values()):
        summary.update(status="partial" if evidence else "blocked", reason="target_unmet")
    return summary


def _bin_quantity(details: Mapping[str, Any], item_id: str, quality: int) -> int | None:
    data = _mapping(details.get("data"))
    inventory = _inventory({"items": data.get("items")})
    if details.get("section") != "shipping" or data.get("pending_settlement") is not False or inventory is None:
        return None
    return inventory.quantity_of(item_id, quality=quality)


async def ship_surplus_once(
    read: _ToolCall, execute: _ToolCall, item_id: str, *, operation_id: str,
    audit_chests: Callable[[], Awaitable[Mapping[TileRef, Mapping[str, Any] | None] | None]] | None = None,
) -> dict[str, Any]:
    """最多出货一个背包栏位的盈余，出货后用背包与出货箱双向对账。

    可选盘点回调须在本次调用内逐箱打开读取并关菜单，从读到每个箱子起不得再变更其内容。
    回调由持有控制权的宿主串行运行，旧读数或未核实的箱子无法承担留存。
    read 和 execute 的约定同 purchase_spring_seeds。
    """
    if not item_id or not operation_id:
        raise ValueError("出货需要稳定物品 ID 和操作编号")
    anchor = await _observe(read)
    state = anchor
    chests = {}
    if audit_chests is not None:
        try:
            chests = await audit_chests() or {}
        except (McpError, OSError):
            pass
        state = await _observe(read)
        if not _newer(anchor, state):
            return {"status": "blocked", "reason": "audit_context_changed"}
    if (not _same_context(state, state) or state.get("menu") is not None or state.get("menu_state") is not None):
        return {"status": "blocked", "reason": "observation_unavailable"}

    if any(reading is None or not _newer(anchor, reading) for reading in chests.values()):
        chests = {}
    surplus = shipping_surplus(state, item_id, chests)
    if surplus is None and chests:
        chests = {}
        surplus = shipping_surplus(state, item_id, chests)
    if not surplus:
        return {"status": "blocked", "reason": "inventory_unknown" if surplus is None else "keep_one"}

    inventory = _inventory(state.get("inventory"))
    if inventory is None:
        return {"status": "blocked", "reason": "inventory_unknown"}
    stack = next((item for item in inventory.items if item.item_id == item_id and item.quantity
                  and item.quality is not None and item.quality <= 4 and item.slot is not None and item.slot <= 255), None)
    if stack is None:
        return {"status": "blocked", "reason": "source_slot_unknown"}
    details = await _call(read, "farm_details", {"section": "shipping"})
    target = _mapping(_mapping(details.get("data")).get("shipping_bin"))
    day = _number(details.get("day"))
    shipped = _bin_quantity(details, item_id, stack.quality)
    before_count = inventory.quantity_of(item_id, quality=stack.quality)
    if (day is None or shipped is None or before_count is None or target.get("map_id") != "Farm"
            or details.get("map_id") != "Farm" or _number(target.get("x")) is None or _number(target.get("y")) is None):
        return {"status": "blocked", "reason": "shipping_unavailable"}

    quantity = min(stack.quantity, surplus, 999)
    args = {**_action_args(state, operation_id), "target": target, "day": day, "expected_shipped": shipped,
            "item_id": item_id, "quality": stack.quality, "source_slot": stack.slot, "quantity": quantity}
    receipt = await _call(execute, "farm_ship", args)
    details_after = await _call(read, "farm_details", {"section": "shipping"})
    after = await _observe(read)
    new_inventory = _inventory(after.get("inventory"))
    new_count = None if new_inventory is None else new_inventory.quantity_of(item_id, quality=stack.quality)
    new_shipped = _bin_quantity(details_after, item_id, stack.quality)
    status = receipt.get("status")
    verified = (_newer(state, after) and _number(details_after.get("day")) == day
                and _mapping(details_after.get("data")).get("shipping_bin") == target
                and new_count == before_count - quantity and new_shipped == shipped + quantity
                and status in (None, "unknown", "succeeded"))
    return {"status": "succeeded" if verified else "unknown",
            "reason": "shipped" if verified else "shipping_unverified", "operation_id": operation_id,
            "quantity": quantity if verified else None,
            "evidence": {"arguments": args, "receipt": status, "before_seq": state.get("seq"),
                         "after_seq": after.get("seq"), "inventory_before": before_count, "inventory_after": new_count,
                         "shipped_before": shipped, "shipped_after": new_shipped,
                         "chest_seqs": [reading["seq"] for reading in chests.values()]}}
