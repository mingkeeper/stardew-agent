"""原有 SeasonLoop SQLite 日志重开后的采购恢复。"""

from copy import deepcopy

import pytest

from stardew_agent.contracts import InventoryItem
from stardew_agent.season_loop import SeasonLoop, SeasonPaused
from stardew_agent.season_purchase import plan_spring_purchase


POTATO = "(O)475"
GOALS = {"source_text": "春二采购土豆种子", "goals": [], "start_date": None, "end_date": None,
         "constraints": [], "unrecognized": ["春二采购土豆种子"]}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Store:
    def __init__(self, *, first_stock=999, include_delivery=True):
        self.writes = []
        self.lookups = []
        self.receipt = {}
        self.include_delivery = include_delivery
        self.offer = {"id": "potato", "item_id": POTATO, "price": 50, "quality": 0,
                      "available": True, "supported": True, "stock": first_stock}
        self.shop = {"currency": 0, "balance": 500, "entries": [self.offer]}
        self.state = {
            "save_key": "save", "session_id": "session", "control_epoch": 0, "seq": 0,
            "game_date": "Spring 2, Year 1", "game_time": 930, "map_id": "SeedShop",
            "wallet": 500, "menu": "ShopMenu", "menu_state": {"id": "shop", "kind": "shop", "shop": self.shop},
            "player": {"farmer_id": "farmer", "map_id": "SeedShop", "x": 1, "y": 2},
            "inventory": {"items": [], "capacity": 12}, "tiles": [],
        }

    async def call(self, tool, args):
        if tool == "observe":
            self.state["seq"] += 1
            return {"ok": True, "observation": deepcopy(self.state)}
        if tool == "shop_buy_receipt":
            self.lookups.append(args)
            assert args == self.writes[0]
            return deepcopy(self.receipt)
        assert tool == "shop_buy"
        assert "metadata" not in args
        self.writes.append(args)
        wallet = self.state["wallet"]
        quantity, unit_price = args["quantity"], args["expected_unit_price"]
        total = quantity * unit_price
        self.state["wallet"] -= total
        self.shop["balance"] = self.state["wallet"]
        self.offer["stock"] = 999
        items = self.state["inventory"]["items"]
        count = items[0]["quantity"] if items else 0
        if self.include_delivery:
            items[:] = [InventoryItem(POTATO, "Potato Seeds", count + quantity, 0, 0, 999).to_dict()]
        if len(self.writes) == 1:
            self.receipt = {key: args[key] for key in ("operation_id", "session_id", "control_epoch")}
            self.receipt.update(status="succeeded", before={"wallet": wallet, "inventory": count},
                                after={"wallet": self.state["wallet"], "inventory": count + quantity,
                                       "quantity": quantity, "unit_price": unit_price, "total": total})
            raise ConnectionError("connection lost after the first attempted purchase")
        return {"status": "succeeded", "operation_id": args["operation_id"]}


def policy(*, budget=100, interrupt_after_verification=False, goal_id="buy"):
    async def decide(state, goals, records, read):
        if interrupt_after_verification and any(row["status"] == "verified" for row in records):
            raise SeasonPaused("interrupted_after_verification")
        return plan_spring_purchase(state, records, {POTATO: 3}, budget=budget, operation_id="spring2", goal_id=goal_id)
    return decide


def loop(store, path, decide=None):
    return SeasonLoop(store.call, path, run_id="spring", decide=decide or policy())


@pytest.mark.anyio
@pytest.mark.parametrize(("first_stock", "quantities", "goal_id"), [(999, [2], "buy"), (1, [1, 1], None)])
async def test_reopened_journal_neither_resets_budget_nor_replays_payment(tmp_path, first_stock, quantities, goal_id):
    store = Store(first_stock=first_stock)
    path = tmp_path / "season.sqlite"
    assert (await loop(store, path, policy(goal_id=goal_id)).run(GOALS))["reason"] == "disconnected"

    restarted = loop(store, path, policy(goal_id=goal_id))
    before = restarted.records()
    intent = next(row for row in before if row["status"] == "intent")
    assert intent["save_id"] == "save"
    assert intent["operation_id"] == store.writes[0]["operation_id"]
    assert intent["metadata"]["purchase_round"] == {
        "operation_id": "spring2", "opening_wallet": 500, "budget": 100,
        "reserve_gold": 0, "targets": {POTATO: 3},
    }

    assert (await restarted.run(GOALS))["status"] == "completed"
    assert store.state["wallet"] == 400
    assert [args["quantity"] for args in store.writes] == quantities
    assert len({args["operation_id"] for args in store.writes}) == len(quantities)
    assert store.lookups == [store.writes[0]]
    restored = restarted.records()
    assert any(row["status"] == "receipt" and row["operation_id"] == intent["operation_id"]
               and row["evidence"].get("source") == "shop_buy_receipt" for row in restored)
    assert all(row["metadata"]["purchase_round"] == intent["metadata"]["purchase_round"]
               for row in restored if row["status"] == "intent")


@pytest.mark.anyio
async def test_reopened_journal_leaves_an_ambiguous_payment_pending(tmp_path):
    store = Store(include_delivery=False)
    path = tmp_path / "season.sqlite"
    assert (await loop(store, path).run(GOALS))["reason"] == "disconnected"

    result = await loop(store, path).run(GOALS)

    assert result["reason"] == "effect_unverified"
    assert len(store.writes) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(("fault", "reason", "queries"), [
    ("receipt_missing", "effect_unverified", 1),
    ("receipt_id", "receipt_mismatch", 1),
    ("save", "save_mismatch", 0),
    ("farmer", "save_mismatch", 0),
    ("session", "session_changed", 0),
    ("control", "control_changed", 0),
])
async def test_pending_payment_is_never_replayed_when_receipt_or_identity_is_invalid(tmp_path, fault, reason, queries):
    store = Store(first_stock=1)
    path = tmp_path / "season.sqlite"
    assert (await loop(store, path).run(GOALS))["reason"] == "disconnected"
    if fault == "receipt_missing":
        store.receipt.update(status="unknown", reason="operation_missing")
        del store.receipt["before"], store.receipt["after"]
    elif fault == "receipt_id":
        store.receipt["operation_id"] = "wrong-operation"
    elif fault == "farmer":
        store.state["player"]["farmer_id"] = "other-farmer"
    else:
        key, value = {"save": ("save_key", "other-save"), "session": ("session_id", "other-session"),
                      "control": ("control_epoch", 1)}[fault]
        store.state[key] = value

    for _ in range(2):
        assert (await loop(store, path).run(GOALS, resume_control=True))["reason"] == reason
    assert len(store.lookups) == queries * 2
    assert len(store.writes) == 1
    assert store.state["wallet"] == 450
    assert store.state["inventory"]["items"][0]["quantity"] == 1


@pytest.mark.anyio
async def test_recovered_trade_does_not_cover_an_unrelated_inventory_change(tmp_path):
    store = Store(first_stock=1)
    path = tmp_path / "season.sqlite"
    assert (await loop(store, path).run(GOALS))["reason"] == "disconnected"
    store.state["inventory"]["items"].append(InventoryItem("(O)390", "Stone", 1, 1, 0, 999).to_dict())

    result = await loop(store, path).run(GOALS)

    assert result["reason"] == "purchase_inventory_changed"
    assert len(store.writes) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(("changed", "reason"), [
    ("income", "purchase_wallet_changed"), ("expense", "purchase_wallet_changed"),
    ("inventory", "purchase_inventory_changed"), ("missing_inventory", "purchase_inventory_unknown"),
    ("budget", "purchase_round_changed"), ("save", "save_mismatch"),
])
async def test_reopened_journal_stops_on_unreconciled_round_changes(tmp_path, changed, reason):
    store = Store(first_stock=1)
    path = tmp_path / "season.sqlite"
    assert (await loop(store, path).run(GOALS))["reason"] == "disconnected"
    assert (await loop(store, path, policy(interrupt_after_verification=True)).run(GOALS))["reason"] == (
        "interrupted_after_verification")
    if changed in {"income", "expense"}:
        delta = 50 if changed == "income" else -50
        store.state["wallet"] += delta
        store.shop["balance"] += delta
    if changed == "inventory":
        items = store.state["inventory"]["items"]
        items.append(InventoryItem("(O)390", "Stone", 1, 1, 0, 999).to_dict())
    if changed == "missing_inventory":
        store.state["inventory"]["items"][0]["quantity"] = None
    if changed == "save":
        store.state["save_key"] = "other-save"

    result = await loop(store, path, policy(budget=200 if changed == "budget" else 100)).run(GOALS)

    assert result["reason"] == reason
    assert len(store.writes) == 1
