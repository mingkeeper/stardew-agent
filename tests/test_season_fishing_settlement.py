"""Wire the outing, shipping and native settlement contracts through SeasonLoop."""

import pytest

from stardew_agent import season_fishing_settlement
from stardew_agent.contracts import TileRef
from stardew_agent.season_fishing import decide_mountain_fishing_outing
from stardew_agent.season_fishing_shipping import plan_fishing_shipping
from stardew_agent.season_loop import COMPLETED_ACTION_STATUSES, SeasonLoop, SeasonPaused

from test_season_fishing_outing import PLAN, exit_to
from test_season_fishing_shipping import BIN, FISH, ShippingFarm, shipments


OUTING = "fish-and-settle"
HOUSE = TileRef("FarmHouse", 4, 5)
BED = TileRef("FarmHouse", 8, 6).to_dict()
CROP = "(O)24"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class SettlementFarm(ShippingFarm):
    def __init__(self, *, mixed=False, mini_bin_income=0):
        super().__init__()
        self.bin_items = {(CROP, 0): 2, (FISH, 1): 1} if mixed else {}
        self.total = (338 if mixed else 220) + mini_bin_income
        self.actual_income = self.total
        self.drop_sleep_receipt = False
        self.drop_settle_receipt = False
        self.remove_shipment = False
        self.menu_missing = False
        self.menu_delay = 0

    async def call(self, tool, args):
        today = 1 if self.state["game_date"] == "Spring 2, Year 1" else 2
        if tool == "observe" and today == 2 and self.menu_delay:
            self.menu_delay -= 1
            if self.menu_delay == 0:
                self.state.update(menu="ShippingMenu", menu_state={"id": "shipping-menu"})
        menu = self.state["menu"]
        if tool == "farm_details" and self.state["map_id"] == "FarmHouse":
            return {"ok": True, "section": "shipping", "map_id": "FarmHouse", "day": today,
                    "menu_id": "shipping-menu" if menu else None,
                    "data": {"bed": BED, "shipping_bin": BIN, "wallet": self.state["wallet"],
                             "pending_settlement": menu == "ShippingMenu", "settlement_ready": menu == "ShippingMenu",
                             "shipping_income": self.total if menu else None,
                             "items": [{"item_id": item, "quality": quality, "quantity": count}
                                       for (item, quality), count in self.bin_items.items()]}}
        if tool == "travel_to" and args["target"] == HOUSE.to_dict():
            assert self.state["map_id"] == "Farm" and [exit_to("Farm", HOUSE)] == self.state["exits"]
            self.actions.append((tool, args))
            self.state.update(map_id="FarmHouse", exits=[], tiles=[])
            self.state["player"].update(HOUSE.to_dict())
            if self.remove_shipment:
                self.bin_items[FISH, 1] -= 1
            return {"status": "succeeded", "operation_id": args["operation_id"]}
        if tool in {"farm_sleep", "farm_settle"}:
            self.actions.append((tool, args))
            old = {"day": today, "wallet": self.state["wallet"]}
            assert args["day"] == today
            if tool == "farm_sleep":
                assert today == 1 and args["target"] == BED and self.bin_items and menu is None
                self.state.update(game_date="Spring 3, Year 1", game_time=600)
                if not self.menu_missing and not self.menu_delay:
                    self.state.update(menu="ShippingMenu", menu_state={"id": "shipping-menu"})
                self.bin_items.clear()
                self.state["wallet"] += self.actual_income
                if self.drop_sleep_receipt:
                    raise ConnectionError("the game crossed the night before the sleep receipt arrived")
                reason, after = "sleep_started", {"day": 1, "time_went_to_bed": 1220}
            else:
                assert today == 2 and menu == "ShippingMenu" and args["menu_id"] == "shipping-menu"
                self.state.update(menu=None, menu_state=None)
                if self.drop_settle_receipt:
                    raise ConnectionError("native settlement finished before receipt arrived")
                reason, after = "settled", {"day": 2, "wallet": self.state["wallet"]}
            return {"status": "succeeded", "reason": reason, "before": old, "after": after,
                    **{key: args[key] for key in ("operation_id", "control_epoch", "session_id")}}
        response = await super().call(tool, args)
        if tool == "travel_to" and self.state["map_id"] == "Farm":
            self.state["exits"] = [exit_to("Farm", HOUSE)]
        return response


def overnight(farm, path, *, interrupt_after_sleep=False):
    async def policy(state, plan, records, read):
        if interrupt_after_sleep and any(row["status"] in COMPLETED_ACTION_STATUSES
                                         and row["evidence"].get("tool") == "farm_sleep" for row in records):
            raise ConnectionError("host stopped on the morning shipping menu")
        if state["map_id"] == "Farm":
            shipping = await plan_fishing_shipping(state, records, read, operation_id=OUTING, finish_by=2400)
            if shipping is not None:
                return shipping
        elif state["map_id"] != "FarmHouse":
            return await decide_mountain_fishing_outing(
                state, records, read, operation_id=OUTING, target_catches=3,
                return_by=2400, return_reserve_minutes=240,
            )
        return await season_fishing_settlement.plan_fishing_settlement(state, records, read, operation_id=OUTING)

    return SeasonLoop(farm.call, path, run_id="fish-settlement", decide=policy, observe_interval=0)


@pytest.mark.anyio
@pytest.mark.parametrize(("mixed", "mini_bin_income", "interruption"), [
    (False, 0, None), (True, 0, "after_sleep"), (False, 90, "after_sleep"),
    (True, 0, "lost_sleep_receipt"), (False, 0, "lost_settle_receipt"),
])
async def test_wallet_delta_once_across_native_settlement_and_restart(tmp_path, mixed, mini_bin_income, interruption):
    farm = SettlementFarm(mixed=mixed, mini_bin_income=mini_bin_income)
    farm.drop_sleep_receipt = interruption == "lost_sleep_receipt"
    farm.drop_settle_receipt = interruption == "lost_settle_receipt"
    path = tmp_path / "overnight.sqlite"
    first_loop = overnight(farm, path, interrupt_after_sleep=interruption == "after_sleep")
    first = await first_loop.run(PLAN)
    if interruption:
        assert first["reason"] == "disconnected"
        assert season_fishing_settlement.reconcile_fishing_settlement(first_loop.records(), operation_id=OUTING) is None

    restarted = overnight(farm, path)
    assert (await restarted.run(PLAN))["status"] == "completed"
    report = season_fishing_settlement.reconcile_fishing_settlement(restarted.records(), operation_id=OUTING)
    assert report["wallet_before"] == 500 and report["wallet_after"] == 500 + farm.total
    assert report["shipping_income"] == farm.total
    assert report["fish_income"] is None
    assert report["fish_shipped"] == [{"item_id": FISH, "quality": 1, "quantity": 2}]
    assert len(shipments(farm)) == 2 and not farm.bin_items
    assert [tool for tool, _ in farm.actions].count("farm_sleep") == 1
    assert [tool for tool, _ in farm.actions].count("farm_settle") == 1
    assert (await overnight(farm, path).run(PLAN))["status"] == "completed"
    replayed = season_fishing_settlement.reconcile_fishing_settlement(overnight(farm, path).records(), operation_id=OUTING)
    assert replayed == report
    keyed_income = {row["settlement_id"]: row["shipping_income"] for row in (report, replayed)}
    assert sum(keyed_income.values()) == farm.total == farm.state["wallet"] - 500


@pytest.mark.anyio
@pytest.mark.parametrize("problem", ["menu_missing", "wrong_wallet"])
async def test_no_income_if_menu_or_wallet_evidence_is_missing(tmp_path, problem):
    farm = SettlementFarm()
    if problem == "menu_missing":
        farm.menu_missing = True
    else:
        farm.actual_income -= 30
    loop = overnight(farm, tmp_path / "unproved.sqlite")
    result = await loop.run(PLAN)
    assert result["status"] == "paused"
    assert result["reason"] == ("settlement_not_ready" if farm.menu_missing
                                else "fishing_settlement_wallet_unverified")
    if farm.menu_missing:
        assert season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING) is None
    else:
        with pytest.raises(SeasonPaused, match="fishing_settlement_wallet_unverified"):
            season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING)


@pytest.mark.anyio
async def test_changed_bin_manifest_does_not_schedule_sleep(tmp_path):
    farm = SettlementFarm(mixed=True)
    farm.remove_shipment = True
    loop = overnight(farm, tmp_path / "bin-changed.sqlite")
    result = await loop.run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "fishing_settlement_manifest_unverified"
    assert not any(tool in {"farm_sleep", "farm_settle"} for tool, _ in farm.actions)
    assert farm.state["wallet"] == 500


@pytest.mark.anyio
async def test_waits_for_shipping_menu_after_clock_rolls_over(tmp_path):
    farm = SettlementFarm()
    farm.menu_delay = 5
    loop = overnight(farm, tmp_path / "delayed-menu.sqlite")
    assert (await loop.run(PLAN))["status"] == "completed"
    report = season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING)
    assert report["shipping_income"] == 220
    assert [tool for tool, _ in farm.actions].count("farm_settle") == 1
