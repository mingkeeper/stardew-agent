"""Drive one native chest menu at a time and retain composite receipts."""

import asyncio
import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256

from ..contracts import BackendError
from .farming import run_action
from .storage import assign_chests, backpack_difference, item_key


class StorageInterrupted(Exception):
    def __init__(self, status, reason):
        self.status = status
        self.reason = reason


class StorageWorkflow:
    def __init__(self, backend, arguments):
        self.backend = backend
        self.arguments = arguments
        self.receipts = []
        self.remaining = []
        self.chests = []
        self.opened = None
        self.in_flight = None

    async def observe(self):
        state = await asyncio.to_thread(self.backend.observe)
        if state.session_id != self.arguments["session_id"]:
            raise StorageInterrupted("failed", "stale_session")
        if state.control_epoch != self.arguments["control_epoch"]:
            raise StorageInterrupted("cancelled", "stale_control")
        if state.storage is None or state.inventory.capacity is None:
            raise StorageInterrupted("failed", "storage_unsupported")
        return state

    async def action(self, name, *, failures=(), **fields):
        parent = self.arguments["operation_id"]
        digest = sha256(f"{parent}:{len(self.receipts)}".encode()).hexdigest()
        arguments = {
            "session_id": self.arguments["session_id"], "control_epoch": self.arguments["control_epoch"],
            "operation_id": f"storage:{digest}", **fields,
        }
        self.in_flight = {"command": name, **arguments}
        result = await run_action(self.backend, name, arguments)
        self.receipts.append(result)
        if result["status"] != "unknown":
            self.in_flight = None
        if result["status"] != "succeeded" and (result["status"] != "failed" or result["reason"] not in failures):
            raise StorageInterrupted(result["status"], result["reason"])
        return result

    async def close(self):
        if self.opened is not None:
            await self.action("menu_close", menu_id=self.opened["id"])
            self.opened = None

    async def open(self, chest):
        target = chest["target"]
        if self.opened is not None and self.opened["container"]["target"] != target:
            await self.close()
        if self.opened is None:
            for _ in range(20):
                result = await self.action("interact", target=target, object_id=f"chest:{target['x']}:{target['y']}",
                                           failures=("container_locked",))
                if result["status"] == "succeeded":
                    break
                await asyncio.sleep(0.25)
            else:
                raise StorageInterrupted("failed", "container_locked")
        state = await self.observe()
        menu = state.menu_state
        if not menu or (menu.get("container") or {}).get("target") != target:
            raise StorageInterrupted("unknown", "container_unverified")
        self.opened = menu
        chest.update(menu["container"])
        return state

    async def scan(self):
        state = await self.observe()
        if state.menu_state is not None:
            raise StorageInterrupted("failed", "player_busy")
        if not state.storage.get("area"):
            raise StorageInterrupted("failed", "storage_not_configured")
        if state.storage["area"]["map_id"] != state.map_id:
            raise StorageInterrupted("failed", "outside_storage")
        if not self.chests:
            self.chests = state.storage.get("chests") or []
        for chest in self.chests:
            await self.open(chest)
            await self.close()
        return await self.observe()

    async def label(self, chest, category):
        await self.open(chest)
        await self.action("storage_label", target=chest["target"], menu_id=self.opened["id"], category=category)
        await self.open(chest)
        await self.close()

    async def classify(self):
        assignments = assign_chests(self.chests)
        for chest in self.chests:
            target = chest["target"]
            category = assignments.get((target["x"], target["y"]))
            if chest["category"] is None and category is not None:
                await self.label(chest, category)

    async def transfer(self, chest, item, quantity, direction):
        await self.action("chest_transfer", target=chest["target"], menu_id=self.opened["id"],
                          source_slot=item["slot"], item_id=item["item_id"], quality=item["quality"],
                          quantity=quantity, direction=direction,
                          failures=("slot_changed", "quantity_unavailable", "inventory_full"))
        result = self.receipts[-1]
        if result["status"] == "succeeded":
            return result["after"]["quantity"]
        return 0

    async def deposit(self, key, quantity, category, *, exclude=None, expand=True):
        choices = [chest for chest in self.chests if chest is not exclude and chest["category"] == category]
        choices.sort(key=lambda chest: not any(item_key(item) == key and item["quantity"] < item["max_stack"]
                                               for item in chest["items"]))
        for chest in choices:
            state = await self.open(chest)
            if chest["category"] != category:
                await self.close()
                continue
            for item in state.inventory.items:
                raw = item.to_dict()
                if quantity and item_key(raw) == key:
                    quantity -= await self.transfer(chest, raw, min(quantity, item.quantity), "deposit")
            await self.close()
            if not quantity:
                return 0
        free = next((chest for chest in self.chests if chest is not exclude
                     and chest["category"] is None and not chest["items"]), None)
        if free:
            await self.open(free)
            if free["category"] is None and not free["items"]:
                await self.action("storage_label", target=free["target"], menu_id=self.opened["id"], category=category)
                await self.open(free)
            await self.close()
            if free["category"] == category:
                return await self.deposit(key, quantity, category, exclude=exclude, expand=expand)
        if expand and quantity:
            await self.close()
            result = await self.expand(key, quantity, category)
            if result["status"] == "succeeded":
                target = result["after"]["target"]
                chest = next((entry for entry in self.chests if entry["target"] == target), None)
                if chest is None:
                    chest = {"target": target}
                    self.chests.append(chest)
                await self.open(chest)
                if chest["category"] is None and not chest["items"]:
                    await self.action("storage_label", target=target, menu_id=self.opened["id"], category=category)
                    await self.open(chest)
                await self.close()
                left = await self.deposit(key, quantity, category, exclude=exclude, expand=False)
                if left:
                    self.remaining.append({"item_id": key[0], "quality": key[1], "quantity": left,
                                           "location": "backpack", "reason": "no_storage_capacity"})
                return left
            self.remaining.append({"item_id": key[0], "quality": key[1], "quantity": quantity,
                                   "location": "backpack", "reason": result["reason"], "detail": result.get("after")})
        return quantity

    async def expand(self, key, quantity, category):
        failures = ("recipe_not_learned", "no_placement_tile", "missing_ingredients", "inventory_full",
                    "placement_blocked", "container_locked", "expansion_locked")
        arguments = dict(item_id=key[0], quality=key[1], quantity=min(quantity, 999), category=category)
        async def request():
            for _ in range(10):
                result = await self.action("storage_expand", failures=failures, **arguments)
                if result["reason"] not in {"expansion_locked", "container_locked"}:
                    break
                await asyncio.sleep(0.25)
            return result

        result = await request()
        if result["reason"] != "missing_ingredients":
            return result
        for item_id, missing in result["after"]["missing"].items():
            if item_id.isdecimal():
                item_id = f"(O){item_id}"
            for chest in self.chests:
                if not missing:
                    break
                await self.open(chest)
                for item in chest["items"]:
                    if missing and item["item_id"] == item_id:
                        missing -= await self.transfer(chest, item, min(missing, item["quantity"]), "withdraw")
                await self.close()
        return await request()

    async def put_away(self, reserved, keep):
        state = await self.observe()
        candidates = {(item.item_id, item.quality): item.storage_category for item in state.inventory.items
                      if item.item_id not in keep and item.storage_category}
        for key, category in candidates.items():
            state = await self.observe()
            count = state.inventory.quantity_of(key[0], quality=key[1])
            if count is not None and count > reserved[key]:
                await self.deposit(key, count - reserved[key], category)

    async def sort(self, state):
        await self.put_away(Counter(), set(state.storage["keep"]))
        for chest in tuple(self.chests):
            await self.open(chest)
            items = list(chest["items"])
            for item in items:
                category = item.get("category")
                if category == chest["category"] and category is not None:
                    continue
                if category is None:
                    self.remaining.append({**item, "location": chest["target"], "reason": "unknown_category"})
                    continue
                await self.open(chest)
                same_slot = next((entry for entry in chest["items"] if entry["slot"] == item["slot"]
                                  and item_key(entry) == item_key(item)), None)
                if same_slot is None:
                    self.remaining.append({**item, "location": chest["target"], "reason": "slot_changed"})
                    continue
                quantity = await self.transfer(chest, same_slot, same_slot["quantity"], "withdraw")
                await self.close()
                if quantity < same_slot["quantity"]:
                    self.remaining.append({**same_slot, "quantity": same_slot["quantity"] - quantity,
                                           "location": chest["target"], "reason": "not_moved"})
                if quantity:
                    before = len(self.remaining)
                    leftover = await self.deposit(item_key(item), quantity, category, exclude=chest)
                    if leftover and len(self.remaining) == before:
                        self.remaining.append({**item, "quantity": leftover, "location": "backpack", "reason": "no_storage_capacity"})
            await self.close()

    async def prepare(self, state):
        wanted = self.arguments["carry"]
        reserved = Counter()
        for item in wanted:
            reserved[item_key(item)] += item["quantity"]
        keep = set(state.storage["keep"]) | set(self.arguments["keep"])
        await self.put_away(reserved, keep)
        for chest in self.chests:
            state = await self.open(chest)
            missing = Counter()
            for item in backpack_difference([item.to_dict() for item in state.inventory.items], wanted):
                missing[item_key(item)] += item["quantity"]
            if not missing:
                await self.close()
                break
            free = state.inventory.capacity - len(state.inventory.items) - self.arguments["empty_slots"]
            carried = [item.to_dict() for item in state.inventory.items]
            for source in chest["items"]:
                key = item_key(source)
                # Stack compatibility is confirmed again by the game's transfer.
                stack_space = sum(max(0, item["max_stack"] - item["quantity"]) for item in carried
                                  if item_key(item) == key and item["max_stack"] is not None)
                quantity = min(missing[key], source["quantity"], stack_space + max(0, free) * source["max_stack"])
                if quantity:
                    # Per-transfer empty-slot limit is checked on the game thread.
                    moved = await self.withdraw_for_pack(chest, source, quantity)
                    missing[key] -= moved
                    state = await self.open(chest)
                    free = state.inventory.capacity - len(state.inventory.items) - self.arguments["empty_slots"]
                    carried = [item.to_dict() for item in state.inventory.items]
            await self.close()
        state = await self.observe()
        items = [item.to_dict() for item in state.inventory.items]
        empty = state.inventory.capacity - len(items)
        missing = backpack_difference(items, wanted)
        return {"items": items, "missing": missing, "empty_slots": empty,
                "empty_slot_deficit": max(0, self.arguments["empty_slots"] - empty)}

    async def withdraw_for_pack(self, chest, item, quantity):
        result = await self.action("chest_transfer", target=chest["target"], menu_id=self.opened["id"],
                                   source_slot=item["slot"], item_id=item["item_id"], quality=item["quality"],
                                   quantity=quantity, direction="withdraw", reserve_empty=self.arguments["empty_slots"],
                                   failures=("slot_changed", "quantity_unavailable", "inventory_full"))
        return result["after"]["quantity"] if result["status"] == "succeeded" else 0

    def totals(self, state):
        counts = Counter()
        for item in [item.to_dict() for item in state.inventory.items] + [
            item for chest in self.chests for item in chest["items"]
        ]:
            counts[item_key(item)] += item["quantity"]
        return counts

    def account_for_expansion(self, counts):
        for receipt in self.receipts:
            result = receipt.get("after") or {}
            if not isinstance(result, dict):
                continue
            if craft := result.get("craft"):
                for item in craft["consumed_items"]:
                    counts[item_key(item)] -= item["quantity"]
                counts[item_key(craft)] += craft["gained"]
            if placed := result.get("placed_item"):
                counts[item_key(placed)] -= placed["quantity"]

    async def run(self, name):
        evidence = {}
        try:
            state = await self.scan()
            before = self.totals(state)
            await self.classify()
            if name == "storage_sort":
                await self.sort(state)
            else:
                evidence.update(await self.prepare(state))
            state = await self.scan()
            after = self.totals(state)
            if name == "storage_sort":
                self.account_for_expansion(before)
                evidence["differences"] = [
                    {"item_id": key[0], "quality": key[1], "before": before[key], "after": after[key]}
                    for key in sorted(before.keys() | after.keys(), key=str) if before[key] != after[key]
                ]
            reason = "partial" if self.remaining or evidence.get("missing") or evidence.get("empty_slot_deficit") else "completed"
            status = "succeeded"
            if evidence.get("differences"):
                status, reason = "unknown", "totals_changed"
        except StorageInterrupted as error:
            status, reason = error.status, error.reason
        except BackendError as error:
            status, reason = "unknown", error.reason
        if self.opened is not None and status not in {"unknown", "cancelled"}:
            try:
                await self.close()
            except (StorageInterrupted, BackendError) as error:
                status, reason = "unknown", error.reason
        return {"operation_id": self.arguments["operation_id"], "status": status, "reason": reason,
                "remaining": self.remaining, "receipts": self.receipts,
                **({"in_flight": self.in_flight} if self.in_flight else {}), **evidence}


@dataclass
class StoragePlan:
    signature: str
    workflow: StorageWorkflow
    task: asyncio.Task
    callers: int = 0


async def run_storage(backend, name, arguments, plans):
    key = (arguments["session_id"], arguments["operation_id"])
    signature = json.dumps([name, arguments], sort_keys=True)
    if key not in plans:
        if len(plans) >= 512:
            return {"status": "failed", "reason": "receipt_limit", "operation_id": key[1]}
        workflow = StorageWorkflow(backend, arguments)
        plans[key] = StoragePlan(signature, workflow, asyncio.create_task(workflow.run(name)))
    plan = plans[key]
    if plan.signature != signature:
        return {"status": "failed", "reason": "operation_conflict", "operation_id": key[1]}
    plan.callers += 1
    try:
        return await asyncio.shield(plan.task)
    except asyncio.CancelledError:
        if not plan.task.cancelled():
            if plan.callers == 1 and not plan.task.done():
                plan.task.cancel()
            raise
        workflow = plan.workflow
        return {"status": "unknown" if workflow.in_flight else "cancelled", "reason": "caller_cancelled",
                "operation_id": key[1], "receipts": workflow.receipts, "remaining": workflow.remaining,
                **({"in_flight": workflow.in_flight} if workflow.in_flight else {})}
    finally:
        plan.callers -= 1
