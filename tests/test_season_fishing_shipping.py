"""Exercise returned catch provenance and the existing farm_ship journal."""

from copy import deepcopy

import pytest

from stardew_agent import season_fishing_shipping
from stardew_agent.contracts import InventoryItem, TileRef
from stardew_agent.season_fishing import decide_mountain_fishing_outing
from stardew_agent.season_loop import COMPLETED_ACTION_STATUSES, SeasonLoop, day_index

from test_season_fishing import FISH, WATER
from test_season_fishing_outing import OutingLake, PLAN


OTHER_FISH = "(O)145"
UNRELATED = "(O)388"
BIN = TileRef("Farm", 72, 14).to_dict()
OUTING = "lake-shipping"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class ShippingFarm(OutingLake):
    def __init__(self, catches=None, *, existing=True):
        super().__init__()
        if existing:
            self.state["inventory"]["items"].extend([
                InventoryItem(FISH, "", 3, 1, 0).to_dict(),
                InventoryItem(FISH, "", 2, 2, 1).to_dict(),
                InventoryItem(UNRELATED, "", 9, 8, 0).to_dict(),
            ])
        self.catches = catches if catches is not None else [(FISH, 1, 0), (OTHER_FISH, 0, 3), (FISH, 1, 2)]
        self.bin_items = {(FISH, 1): 2}
        self.receipt_problem = None
        self.late_read = False

    async def call(self, tool, args):
        identity = {key: args[key] for key in ("operation_id", "session_id", "control_epoch")} if tool in {
            "fish_once", "farm_ship",
        } else {}
        if tool == "fish_once":
            self.actions.append((tool, args))
            item_id, quality, slot = self.catches.pop(0)
            items = self.state["inventory"]["items"]
            stack = next((item for item in items if item["slot"] == slot), None)
            if stack is None:
                items.append(InventoryItem(item_id, "", 1, slot, quality).to_dict())
            else:
                assert (stack["item_id"], stack["quality"]) == (item_id, quality)
                stack["quantity"] += 1
            self.state["player"]["energy"] -= 8
            return {"status": "succeeded", "reason": "fish_caught", **identity,
                    "after": {"catch_kind": "fish", "items": [{"item_id": item_id, "quality": quality, "quantity": 1}],
                              "landed": {"x": WATER.x, "y": WATER.y}, "pending_items": None}}
        if tool == "farm_details":
            assert self.state["map_id"] == "Farm" and args == {"section": "shipping"}
            if self.late_read:
                self.state["game_time"] = 2330
            return {"ok": True, "section": "shipping", "map_id": "Farm", "day": day_index(self.state["game_date"]) - 1, "data": {
                "shipping_bin": BIN, "pending_settlement": False,
                "items": [{"item_id": item_id, "quality": quality, "quantity": count}
                          for (item_id, quality), count in self.bin_items.items()],
            }}
        if tool == "farm_ship":
            self.actions.append((tool, args))
            assert args["target"] == BIN and self.state["map_id"] == "Farm"
            assert args["day"] == day_index(self.state["game_date"]) - 1
            item_id, quality = args["item_id"], args["quality"]
            quantity = args["quantity"]
            key = (item_id, quality)
            items = self.state["inventory"]["items"]
            stack = next(item for item in items if item["slot"] == args["source_slot"])
            assert (stack["item_id"], stack["quality"]) == key
            inventory = sum(item["quantity"] for item in items if (item["item_id"], item["quality"]) == key)
            shipped = self.bin_items.get(key, 0)
            assert shipped == args["expected_shipped"] and 0 < quantity <= stack["quantity"]
            stack["quantity"] -= quantity
            if not stack["quantity"]:
                items.remove(stack)
            self.bin_items[key] = shipped + quantity
            if self.receipt_problem == "lost":
                raise ConnectionError("fish reached the bin before the receipt was lost")
            return {"status": "succeeded", "reason": "completed", **identity,
                    "before": {"item_id": item_id, "quality": quality, "inventory": inventory, "shipped": shipped},
                    "after": {"item_id": item_id, "quality": quality, "inventory": inventory - quantity,
                              "shipped": shipped + (0 if self.receipt_problem == "contradictory" else quantity),
                              "quantity": quantity}}
        return await super().call(tool, args)


def shipping_run(farm, path, *, target=3, interrupt=None):
    async def policy(state, plan, records, read):
        if interrupt and interrupt(state, records):
            raise ConnectionError("host stopped between verified actions")
        if state["map_id"] != "Farm":
            return await decide_mountain_fishing_outing(state, records, read, operation_id=OUTING,
                                                        target_catches=target, return_by=2400,
                                                        return_reserve_minutes=240)
        return await season_fishing_shipping.plan_fishing_shipping(
            state, records, read, operation_id=OUTING, finish_by=2400,
        )
    return SeasonLoop(farm.call, path, run_id="fishing-shipping", decide=policy)


def shipments(farm):
    return [args for tool, args in farm.actions if tool == "farm_ship"]


@pytest.mark.anyio
@pytest.mark.parametrize("restart", [False, True])
async def test_ships_only_proven_lots_and_never_repeats_after_reopen(tmp_path, restart):
    farm = ShippingFarm()
    prior = deepcopy(farm.state["inventory"]["items"])
    path = tmp_path / "shipping.sqlite"

    def interrupt(state, records):
        return restart and any(row["status"] in COMPLETED_ACTION_STATUSES
                               and row["evidence"].get("tool") == "farm_ship" for row in records)

    first = await shipping_run(farm, path, interrupt=interrupt).run(PLAN)
    if restart:
        assert first["reason"] == "disconnected" and len(shipments(farm)) == 1
    result = await shipping_run(farm, path).run(PLAN)
    assert result["status"] == "completed"
    assert [(args["item_id"], args["source_slot"], args["quantity"], args["expected_shipped"])
            for args in shipments(farm)] == [(FISH, 0, 1, 2), (FISH, 2, 1, 3)]
    remaining = {item["slot"]: item for item in farm.state["inventory"]["items"]}
    assert all(remaining[item["slot"]] == item for item in prior)
    assert remaining[3]["item_id"] == OTHER_FISH and remaining[3]["quantity"] == 1
    assert farm.state["wallet"] == 500
    assert not any(tool in {"farm_sleep", "farm_settle"} for tool, _ in farm.actions)


@pytest.mark.anyio
async def test_keep_one_across_qualities(tmp_path):
    farm = ShippingFarm([(FISH, 1, 0), (FISH, 0, 1)], existing=False)
    assert (await shipping_run(farm, tmp_path / "keep.sqlite", target=2).run(PLAN))["status"] == "completed"
    assert len(shipments(farm)) == 1 and shipments(farm)[0]["quantity"] == 1
    assert sum(item["quantity"] for item in farm.state["inventory"]["items"] if item["item_id"] == FISH) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("receipt", ["lost", "contradictory"])
async def test_unsettled_ship_intent_does_not_repeat(tmp_path, receipt):
    farm = ShippingFarm()
    farm.receipt_problem = receipt
    path = tmp_path / "unverified.sqlite"
    assert (await shipping_run(farm, path).run(PLAN))["status"] == "paused"
    result = await shipping_run(farm, path).run(PLAN)
    assert result["status"] == "paused"
    assert result["reason"] == ("effect_unverified" if receipt == "lost" else "fishing_shipment_unverified")
    assert len(shipments(farm)) == 1 and farm.state["wallet"] == 500


@pytest.mark.anyio
async def test_check_time_after_reading_shipping_bin(tmp_path):
    farm = ShippingFarm()
    farm.late_read = True
    result = await shipping_run(farm, tmp_path / "late.sqlite").run(PLAN)
    assert result["status"] == "completed"
    assert farm.state["game_time"] == 2330 and not shipments(farm)


@pytest.mark.anyio
async def test_changed_lot_after_return_blocks_shipping(tmp_path):
    farm = ShippingFarm()
    path = tmp_path / "changed.sqlite"
    first = await shipping_run(farm, path, interrupt=lambda state, records: state["map_id"] == "Farm").run(PLAN)
    assert first["reason"] == "disconnected"
    # Same total, but the observed caught stack has moved onto a different slot.
    farm.state["inventory"]["items"][-2]["slot"] = 11
    result = await shipping_run(farm, path).run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "fishing_shipping_inventory_changed"
    assert not shipments(farm)


@pytest.mark.anyio
async def test_bin_change_between_shipments_blocks_followup(tmp_path):
    farm = ShippingFarm()
    path = tmp_path / "bin-change.sqlite"

    def interrupt(state, records):
        return any(row["status"] in COMPLETED_ACTION_STATUSES
                   and row["evidence"].get("tool") == "farm_ship" for row in records)

    first = await shipping_run(farm, path, interrupt=interrupt).run(PLAN)
    assert first["reason"] == "disconnected" and len(shipments(farm)) == 1
    farm.bin_items[FISH, 1] += 1
    resumed = await shipping_run(farm, path).run(PLAN)
    assert resumed["status"] == "paused" and resumed["reason"] == "fishing_shipping_bin_changed"
    assert len(shipments(farm)) == 1
