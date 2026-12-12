"""使用 AgentControl 经 MCP 返回的字段验证宿主对账。"""

from asyncio import CancelledError

import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from stardew_agent.contracts import Inventory, InventoryItem, TileRef
from stardew_agent.host_economy import (
    plan_purchase,
    purchase_spring_seeds,
    reconcile_wood,
    ship_surplus_once,
    shipping_surplus,
    verify_purchase,
)


CHEST = TileRef("Farm", 65, 15)
OTHER_CHEST = TileRef("Farm", 68, 18)
WOOD = "(O)388"
SEED = "(O)472"
FISH = "(O)145"


def stack(item_id, quantity, *, slot=0, quality=0, max_stack=999):
    return InventoryItem(item_id, "", quantity, slot, quality, max_stack)


def snapshot(seq, *items, **fields):
    return {
        "save_key": "isolated-save", "player": {"farmer_id": "farmer"},
        "session_id": "loaded-save", "seq": seq, "control_epoch": 1,
        "game_date": "Spring 1, Year 1", "wallet": 500, "pickups": [],
        "inventory": Inventory(items, capacity=12).to_dict(), **fields,
    }


def box(target, *items):
    return {"id": "chest-menu", "container": {
        "target": target.to_dict(), "items": [item.to_dict() for item in items],
    }}


def drop(drop_id, quantity):
    return {"id": drop_id, "item_id": WOOD, "quantity": quantity}


def craft_receipt(**fields):
    return {
        "operation_id": "craft:chest", "session_id": "loaded-save", "status": "succeeded",
        "after": {"recipe": "Chest", "cooking": False, "item_id": "(BC)130", "gained": 1,
                  "consumed": {"388": 50}}, **fields,
    }


def test_wood_tracks_visible_drop_ids_net_pickup_recipe_and_new_chest():
    start = snapshot(1, stack(WOOD, 3))
    first = snapshot(2, stack(WOOD, 37), pickups=[drop("seen-twice", 8)])
    last = snapshot(3, stack(WOOD, 40), stack(WOOD, 17, slot=4),
                    pickups=[drop("seen-twice", 8), drop("still-on-ground", 4)])
    final = snapshot(5, stack(WOOD, 2), menu_state=box(CHEST, stack(WOOD, 5)))

    result = reconcile_wood([start, first, first, last, last], final, CHEST, craft_receipt())

    assert result == {
        "save_id": "isolated-save", "farmer_id": "farmer", "game_date": "Spring 1, Year 1",
        "operation_id": "craft:chest",
        "evidence": {"session_id": "loaded-save", "gathering_seqs": [1, 2, 3], "final_seq": 5,
                     "chest": CHEST.to_dict(), "wood_at_start": 3, "wood_drops_seen": 12,
                     "wood_picked_up": 54, "wood_spent_on_chest": 50, "wood_in_backpack": 2,
                     "wood_in_chest": 5, "unaccounted_wood": 0},
    }


def test_shrinking_native_wood_batches_do_not_count_as_backpack_pickups():
    start = snapshot(1, stack(WOOD, 2), pickups=[drop("batch-a", 3), drop("batch-b", 4)])
    repeated = snapshot(2, stack(WOOD, 2), pickups=[drop("batch-a", 3), drop("batch-b", 4)])
    shrunk = snapshot(3, stack(WOOD, 2), pickups=[drop("batch-a", 1)])
    before_pickup = reconcile_wood([start, repeated, shrunk], shrunk, CHEST)["evidence"]
    assert before_pickup["wood_drops_seen"] == 7
    assert before_pickup["wood_picked_up"] == 0

    received = snapshot(4, stack(WOOD, 3), pickups=[])
    after_pickup = reconcile_wood([start, repeated, shrunk, received], received, CHEST)["evidence"]
    assert after_pickup["wood_drops_seen"] == 7
    assert after_pickup["wood_picked_up"] == 1


def test_wood_incomplete_snapshots_do_not_turn_into_zero_or_craft_proof():
    start = snapshot(1, stack(WOOD, 0))
    end = snapshot(3, stack(WOOD, None), pickups=None)
    wrong_box = snapshot(4, inventory=None, menu_state=box(OTHER_CHEST))

    result = reconcile_wood([start, end], wrong_box, CHEST, craft_receipt(status="unknown"))

    for field in ("wood_drops_seen", "wood_picked_up", "wood_spent_on_chest",
                  "wood_in_backpack", "wood_in_chest", "unaccounted_wood"):
        assert result["evidence"][field] is None
    assert result["operation_id"] == "craft:chest"


def test_empty_chest_and_drops_are_known_zero_but_a_single_frame_is_no_pickup_proof():
    frame = snapshot(1, menu_state=box(CHEST))
    evidence = reconcile_wood([frame, frame], frame, CHEST)["evidence"]

    assert evidence["wood_in_backpack"] == evidence["wood_in_chest"] == evidence["wood_drops_seen"] == 0
    assert evidence["wood_picked_up"] is None
    assert evidence["wood_spent_on_chest"] is None


def test_wood_rejects_cross_session_gathering_evidence_and_receipts():
    before = snapshot(1)
    after = snapshot(2, stack(WOOD, 50), session_id="reloaded")
    final = snapshot(3, session_id="reloaded", menu_state=box(CHEST))
    result = reconcile_wood([before, after], final, CHEST, craft_receipt())

    assert result["evidence"]["wood_picked_up"] is None
    assert result["evidence"]["wood_spent_on_chest"] is None


def shop(**fields):
    return {"id": "current-menu", "kind": "shop", "shop": {
        "currency": 0, "balance": 500, "entries": [{
            "id": "offer:2", "item_id": SEED, "price": 20, "stock": 8, "infinite": False,
            "supported": True, "available": True, "quality": 0, "trade_item": None, **fields,
        }],
    }}


@pytest.mark.parametrize(("shop_fields", "reserve", "expected"), [
    ({}, 400, 5),
    ({}, 0, 8),
    ({"stock": None, "infinite": True}, 0, 20),
    ({"stock": None}, 0, None),
    ({"price": None}, 0, None),
    ({"supported": False}, 0, None),
    ({}, 490, None),
])
def test_purchase_uses_live_quote_wallet_stock_and_reserve(shop_fields, reserve, expected):
    frame = snapshot(1, game_date="Spring 2, Year 1", menu_state=shop(**shop_fields))

    args = plan_purchase(frame, SEED, 20, stack_limit=999, reserve_gold=reserve)

    if expected is None:
        assert args is None
    else:
        assert args == {"menu_id": "current-menu", "offer_id": "offer:2",
                        "quantity": expected, "expected_unit_price": 20}


def test_purchase_caps_quantity_to_matching_stack_space_and_checks_both_deltas():
    full = [stack("(T)Hoe", 1, slot=slot) for slot in range(1, 12)]
    before = snapshot(1, stack(SEED, 998), *full, menu_state=shop())
    args = plan_purchase(before, SEED, 10, stack_limit=999)
    assert args["quantity"] == 1
    assert plan_purchase(snapshot(1, stack(SEED, 999), *full, menu_state=shop()),
                         SEED, 10, stack_limit=999) is None

    assert verify_purchase(before, snapshot(2, stack(SEED, 999), wallet=480), SEED, args) is True
    assert verify_purchase(before, snapshot(2, stack(SEED, 998), wallet=480), SEED, args) is False
    assert verify_purchase(before, snapshot(2, stack(SEED, 999), wallet=None), SEED, args) is None
    assert verify_purchase(before, {**snapshot(2, stack(SEED, 999), wallet=480), "seq": None}, SEED, args) is None


def test_shipping_keeps_one_across_qualities_and_observed_chests():
    backpack = snapshot(6, stack(FISH, 1, quality=2))
    empty = snapshot(4, menu_state=box(CHEST))
    stored = snapshot(5, menu_state=box(OTHER_CHEST, stack(FISH, 1)))

    assert shipping_surplus(backpack, FISH, {CHEST: empty}) == 0
    assert shipping_surplus(backpack, FISH, {CHEST: empty, OTHER_CHEST: stored}) == 1
    assert shipping_surplus(snapshot(6, stack(FISH, 3), stack(FISH, 2, slot=1, quality=2)), FISH, {}) == 4
    assert shipping_surplus(backpack, FISH, {CHEST: stored}) is None
    assert shipping_surplus(backpack, FISH, {CHEST: None}) is None
    assert shipping_surplus(backpack, FISH, {OTHER_CHEST: {**stored, "control_epoch": 0}}) is None


@pytest.fixture
def anyio_backend():
    return "asyncio"


POTATO, CAULIFLOWER, BEAN = "(O)475", "(O)474", "(O)473"
BIN = TileRef("Farm", 71, 14)


class EconomyClient:
    def __init__(self, observations, *, receipts=(), bins=()):
        self.observations = iter(observations)
        self.receipts = iter(receipts)
        self.bins = iter(bins)
        self.calls = []

    async def read(self, name, args):
        if name == "observe":
            assert args == {}
            return {"observation": next(self.observations)}
        assert (name, args) == ("farm_details", {"section": "shipping"})
        return next(self.bins)

    async def execute(self, name, args):
        self.calls.append((name, args))
        receipt = next(self.receipts)
        if isinstance(receipt, Exception):
            raise receipt
        return receipt


def store(seq, wallet, *items, **prices):
    offers = [shop(item_id=item, id=f"offer:{seq}:{item}", price=price, infinite=True, stock=None)
              ["shop"]["entries"][0] for item, price in prices.items()]
    menu = {"id": f"menu:{seq}", "kind": "shop",
            "shop": {"currency": 0, "balance": wallet, "entries": offers}}
    return snapshot(seq, *items, wallet=wallet, menu_state=menu, game_date="Spring 2, Year 1")


@pytest.mark.anyio
async def test_spring_purchase_requotes_after_every_purchase_and_reconciles_lost_receipt():
    p, c, b = stack(POTATO, 2), stack(CAULIFLOWER, 2, slot=1), stack(BEAN, 1, slot=2)
    client = EconomyClient([
        store(1, 500, stack(POTATO, 1), **{POTATO: 50, CAULIFLOWER: 80, BEAN: 60}),
        store(2, 450, p, **{CAULIFLOWER: 85, BEAN: 60}),
        store(3, 280, p, c, **{BEAN: 65}),
        store(4, 215, p, c, b),
        store(5, 215, p, c, b),
    ], receipts=[McpError(ErrorData(code=408, message="Response timed out")),
                 {"status": "succeeded"}, {"status": "succeeded"}])

    result = await purchase_spring_seeds(client.read, client.execute, {POTATO: 2, CAULIFLOWER: 2, BEAN: 1},
                                         budget=285, operation_id="spring-two", opening_wallet=500)

    assert result["status"] == "succeeded"
    assert result["remaining"] == {POTATO: 0, CAULIFLOWER: 0, BEAN: 0}
    assert result["verified_spent"] == 285
    assert [row["receipt"] for row in result["evidence"]] == [None, "succeeded", "succeeded"]
    assert [(name, args["menu_id"], args["quantity"], args["expected_unit_price"])
            for name, args in client.calls] == [
                ("shop_buy", "menu:1", 1, 50), ("shop_buy", "menu:2", 2, 85), ("shop_buy", "menu:3", 1, 65),
            ]
    assert len({args["operation_id"] for _, args in client.calls}) == 3

    resumed = await purchase_spring_seeds(client.read, client.execute, {POTATO: 2, CAULIFLOWER: 2, BEAN: 1},
                                          budget=285, operation_id="spring-two", opening_wallet=500)
    assert resumed["status"] == "succeeded"
    assert resumed["evidence"] == []
    assert len(client.calls) == 3


@pytest.mark.anyio
async def test_unknown_purchase_stops_before_any_further_payment():
    client = EconomyClient([store(1, 500, **{POTATO: 50, CAULIFLOWER: 80}),
                            store(2, 450, **{CAULIFLOWER: 80})], receipts=[None])

    result = await purchase_spring_seeds(client.read, client.execute, {POTATO: 1, CAULIFLOWER: 1},
                                         budget=500, operation_id="lost", opening_wallet=500)

    assert result["status"] == "unknown"
    assert len(client.calls) == 1
    assert result["evidence"][0]["verified"] is False


@pytest.mark.anyio
async def test_purchase_partial_budget_never_spends_the_reserve():
    client = EconomyClient([store(1, 500, **{POTATO: 50, CAULIFLOWER: 80}),
                            store(2, 400, stack(POTATO, 2), **{POTATO: 50, CAULIFLOWER: 80})],
                           receipts=[{"status": "succeeded"}])

    result = await purchase_spring_seeds(client.read, client.execute, {POTATO: 3, CAULIFLOWER: 1},
                                         budget=150, reserve_gold=380, operation_id="partial", opening_wallet=500)

    assert result["status"] == "partial"
    assert result["remaining"] == {POTATO: 1, CAULIFLOWER: 1}
    assert result["verified_spent"] == 100
    assert len(client.calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("interrupted", [False, True], ids=["partial-result", "after-first-trade"])
async def test_resuming_purchase_preserves_round_budget(interrupted):
    two, three = stack(POTATO, 2), stack(POTATO, 3)
    observations = [store(1, 500, **{POTATO: 50}), store(2, 400, two, **{POTATO: 50})]
    if not interrupted:
        observations.append(store(3, 400, two, **{POTATO: 50}))
    observations.extend([store(4, 400, two, **{POTATO: 50}), store(5, 350, three)])
    client = EconomyClient(observations, receipts=[{"status": "succeeded"}, {"status": "succeeded"}])

    async def read_before_interruption(name, args):
        if client.calls:
            raise CancelledError
        return await client.read(name, args)

    kwargs = {"budget": 100, "reserve_gold": 0, "operation_id": "same-round", "opening_wallet": 500}
    if interrupted:
        with pytest.raises(CancelledError):
            await purchase_spring_seeds(read_before_interruption, client.execute, {POTATO: 3}, **kwargs)
    else:
        first = await purchase_spring_seeds(client.read, client.execute, {POTATO: 3}, **kwargs)
        assert first["status"] == "partial"
        assert first["verified_spent"] == 100

    resumed = await purchase_spring_seeds(client.read, client.execute, {POTATO: 3}, **kwargs)

    assert resumed["status"] == "blocked"
    assert resumed["remaining"] == {POTATO: 1}
    assert [args["quantity"] for _, args in client.calls] == [2]

    new_round = await purchase_spring_seeds(client.read, client.execute, {POTATO: 3},
                                            budget=50, operation_id="new-round", opening_wallet=400)
    assert new_round["status"] == "succeeded"
    assert new_round["verified_spent"] == 50
    assert [args["quantity"] for _, args in client.calls] == [2, 1]


@pytest.mark.anyio
async def test_purchase_without_persisted_opening_wallet_stops_before_writing():
    client = EconomyClient([store(1, 400, stack(POTATO, 2), **{POTATO: 50})])

    result = await purchase_spring_seeds(client.read, client.execute, {POTATO: 3},
                                         budget=100, operation_id="same-round")

    assert result["status"] == "blocked"
    assert result["reason"] == "opening_wallet_unknown"
    assert result["remaining"] == {POTATO: 1}
    assert client.calls == []


@pytest.mark.anyio
async def test_spring_purchase_does_not_send_writes_with_a_full_backpack():
    full = [stack("(T)Hoe", 1, slot=slot) for slot in range(12)]
    client = EconomyClient([store(1, 500, *full, **{POTATO: 50, BEAN: 60})])

    result = await purchase_spring_seeds(client.read, client.execute, {POTATO: 2, BEAN: 1},
                                         budget=500, operation_id="full", opening_wallet=500)

    assert result["status"] == "blocked"
    assert result["remaining"] == {POTATO: 2, BEAN: 1}
    assert client.calls == []


def shipping_details(quantity=0, *, day=1):
    return {"ok": True, "section": "shipping", "day": day, "map_id": "Farm", "data": {
        "shipping_bin": BIN.to_dict(), "pending_settlement": False,
        "items": [{"item_id": FISH, "quality": 2, "quantity": quantity}] if quantity else [],
    }}


@pytest.mark.anyio
@pytest.mark.parametrize("evidence", ["stale", "removed", "unknown", "new_control"])
async def test_last_backpack_copy_is_kept_if_chest_audit_is_unusable(evidence):
    old = snapshot(4, menu_state=box(CHEST, stack(FISH, 1)))
    frames = {
        "stale": old, "removed": snapshot(6, menu_state=box(CHEST)),
        "unknown": None, "new_control": snapshot(6, control_epoch=2, menu_state=box(CHEST, stack(FISH, 1))),
    }
    backpack = stack(FISH, 1, quality=2)
    client = EconomyClient([snapshot(5, backpack), snapshot(7, backpack)])

    async def audit():
        return {CHEST: frames[evidence]}

    result = await ship_surplus_once(client.read, client.execute, FISH, operation_id="keep", audit_chests=audit)

    assert result["reason"] == "keep_one"
    assert client.calls == []


@pytest.mark.anyio
async def test_shipping_uses_current_audit_and_reconciles_a_lost_receipt_once():
    fish = stack(FISH, 1, quality=2)
    client = EconomyClient([snapshot(5, fish), snapshot(7, fish), snapshot(8)], receipts=[TimeoutError()],
                           bins=[shipping_details(2), shipping_details(3)])

    async def audit():
        return {CHEST: snapshot(6, menu_state=box(CHEST, stack(FISH, 1)))}

    result = await ship_surplus_once(client.read, client.execute, FISH, operation_id="ship", audit_chests=audit)

    assert result["status"] == "succeeded"
    assert result["quantity"] == 1
    assert client.calls == [("farm_ship", {"operation_id": "ship", "control_epoch": 1, "session_id": "loaded-save",
                                           "target": BIN.to_dict(), "day": 1, "expected_shipped": 2,
                                           "item_id": FISH, "quantity": 1, "quality": 2, "source_slot": 0})]


@pytest.mark.anyio
async def test_shipping_without_chests_reserves_across_quality_and_requires_bin_delta():
    silver = stack(FISH, 2, quality=2)
    ordinary = stack(FISH, 1, slot=1)
    client = EconomyClient([snapshot(5, silver, ordinary), snapshot(6, ordinary)], receipts=[None],
                           bins=[shipping_details(), shipping_details()])

    result = await ship_surplus_once(client.read, client.execute, FISH, operation_id="unverified")

    assert client.calls[0][1]["quantity"] == 2
    assert result["status"] == "unknown"
