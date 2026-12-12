"""Wire the outing, shipping and native settlement contracts through SeasonLoop."""

import asyncio
import json
from copy import deepcopy

import pytest

from stardew_agent import season_fishing_settlement
from stardew_agent.contracts import TileRef
from stardew_agent.season.contracts import MOUNTAIN_FISH_METRIC, MountainFishing, SeasonGoal
from stardew_agent.season.fishing_progress import fishing_operation_id, fishing_progress
from stardew_agent.season_fishing_day import make_fishing_day_decider
from stardew_agent.season_loop import COMPLETED_ACTION_STATUSES, SeasonLoop, SeasonPaused

from test_season_fishing_outing import BACKWOODS, FARM, PLAN, exit_to
from test_season_fishing_shipping import BIN, FISH, OTHER_FISH, ShippingFarm, shipments
from test_mcp_server import connect


OUTING = "fish-and-settle"
HOUSE = TileRef("FarmHouse", 4, 5)
BED = TileRef("FarmHouse", 8, 6).to_dict()
CROP = "(O)24"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("native", [False, True])
async def test_mcp_shipping_details_preserve_optional_native_amounts(tmp_path, native):
    seen = []
    items = [{"item_id": FISH, "quality": 1, "quantity": 2, "amount": 216}]

    async def bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            seen.append(request)
            assert request == {"op": "farm_details", "section": "shipping"}
            data = {"shipping_income": 216}
            if native:
                data["settlement_items"] = items
            reply = {"ok": True, "schema": 1, "section": "shipping", "day": 2, "map_id": "FarmHouse",
                     "menu_id": "shipping", "data": data}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]), "STARDEW_GAME_DIR": str(tmp_path)}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            reads = [await client.call_tool("farm_details", {"section": "shipping"}) for _ in range(2)]
            assert all(not reply.isError for reply in reads)
            assert reads[0].structuredContent == reads[1].structuredContent
            data = reads[0].structuredContent["data"]
            assert data.get("settlement_items") == (items if native else None)
    assert len(seen) == 2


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
        self.settlement_items = None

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
                             "settlement_items": self.settlement_items if menu else None,
                             "items": [{"item_id": item, "quality": quality, "quantity": count}
                                       for (item, quality), count in self.bin_items.items()]}}
        if tool == "travel_to" and args["target"] == HOUSE.to_dict():
            assert self.state["map_id"] == "Farm" and exit_to("Farm", HOUSE) in self.state["exits"]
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
            self.state["exits"] = [exit_to("Farm", BACKWOODS), exit_to("Farm", HOUSE)]
        return response


def overnight(farm, path, *, target=3, interrupt_after=None, outing_date="Spring 2, Year 1",
              operation_id=OUTING, goal_id=None):
    production = make_fishing_day_decider(
        operation_id=operation_id, outing_date=outing_date, target_catches=target, goal_id=goal_id,
        return_by=2400, return_reserve_minutes=240, finish_by=2400,
    )

    async def policy(state, plan, records, read):
        if interrupt_after and any(row["status"] in COMPLETED_ACTION_STATUSES
                                   and row["evidence"].get("tool") == interrupt_after for row in records):
            raise ConnectionError(f"host stopped after {interrupt_after}")
        return await production(state, plan, records, read)

    return SeasonLoop(farm.call, path, run_id="fish-settlement", decide=policy, observe_interval=0)


@pytest.mark.anyio
@pytest.mark.parametrize(("case", "expected"), [
    ("fish_only", 220), ("distinct_mixed", 220), ("old_same_quality", None),
    ("mini_bin_same_quality", None), ("missing_line", None), ("missing_zero_line", None), ("wrong_total", None),
])
async def test_native_settlement_items_attribute_only_unambiguous_outing_fish(tmp_path, case, expected):
    farm = SettlementFarm()
    related_count = 2 if case not in {"old_same_quality", "mini_bin_same_quality"} else 3
    if case == "old_same_quality":
        farm.bin_items[FISH, 1] = 1
    mixed = case in {"distinct_mixed", "missing_line", "missing_zero_line"}
    if mixed:
        farm.bin_items[CROP, 0] = 2
    if case == "distinct_mixed":
        farm.bin_items[FISH, 0] = 1
    farm.total = farm.actual_income = (related_count * 110 + (78 if mixed and case != "missing_zero_line" else 0)
                                       + (50 if case == "distinct_mixed" else 0))
    farm.settlement_items = [
        {"item_id": FISH, "quality": 1, "quantity": related_count,
         "amount": related_count * 110 - (1 if case == "wrong_total" else 0)},
    ]
    if case == "distinct_mixed":
        farm.settlement_items.extend([
            {"item_id": CROP, "quality": 0, "quantity": 2, "amount": 78},
            {"item_id": FISH, "quality": 0, "quantity": 1, "amount": 50},
        ])
    farm.drop_settle_receipt = True
    run_id, date = "fish-settlement", "Spring 2, Year 1"
    goal_id = "catch"
    operation = fishing_operation_id(run_id, goal_id)
    path = tmp_path / "native-lines.sqlite"

    def restart():
        return overnight(farm, path, operation_id=operation, goal_id=goal_id)

    first = restart()
    assert (await first.run(PLAN))["reason"] == "disconnected"
    assert season_fishing_settlement.reconcile_fishing_settlement(first.records(), operation_id=operation) is None
    resumed = restart()
    assert (await resumed.run(PLAN))["status"] == "completed"
    settled = season_fishing_settlement.reconcile_fishing_settlement(resumed.records(), operation_id=operation)
    assert settled["fish_income"] == expected
    assert settled["shipping_income"] == farm.total
    booking = MountainFishing(goal_id=goal_id, outing_date=date, ship_surplus=True)
    goal = SeasonGoal.model_validate({
        "id": goal_id, "deadline": date, "priority": 1, "prerequisites": [], "alternatives": [],
        "success": [{"metric": MOUNTAIN_FISH_METRIC, "operator": "gte", "value": 3}],
    })
    report = fishing_progress(resumed.records(), booking, goal, run_id)[0]
    assert report["income_evidence"]["fish_income"] == expected
    assert report["income_evidence"]["attribution_reason"] == {
        "old_same_quality": "shipping_source_ambiguous", "mini_bin_same_quality": "shipping_source_ambiguous",
        "missing_line": "settlement_items_unverified", "missing_zero_line": "settlement_items_unverified",
        "wrong_total": "settlement_items_unverified",
    }.get(case, "native_settlement_items")
    assert report["income_evidence"]["settlement_id"] == settled["settlement_id"]
    writes = list(farm.actions)
    assert [tool for tool, _ in writes].count("farm_settle") == 1
    assert all("settlement_items" not in args for _, args in writes)
    assert (await restart().run(PLAN))["status"] == "completed"
    assert farm.actions == writes and fishing_progress(restart().records(), booking, goal, run_id)[0] == report


@pytest.mark.anyio
@pytest.mark.parametrize("mini_bin_income", [0, 90])
async def test_income_evidence_cannot_attribute_even_an_apparently_fish_only_bin(tmp_path, mini_bin_income):
    date = "Spring 2, Year 1"
    run_id = "fish-settlement"
    booking = MountainFishing(goal_id="catch", outing_date=date, ship_surplus=True)
    goal = SeasonGoal.model_validate({
        "id": "catch", "deadline": date, "priority": 1, "prerequisites": [], "alternatives": [],
        "success": [{"metric": MOUNTAIN_FISH_METRIC, "operator": "gte", "value": 3}],
    })
    operation_id = fishing_operation_id(run_id, goal.id)
    farm = SettlementFarm(mini_bin_income=mini_bin_income)
    path = tmp_path / "income.sqlite"

    def runner(stop=None):
        return overnight(farm, path, operation_id=operation_id, goal_id=goal.id, interrupt_after=stop)

    def audit(loop):
        return fishing_progress(loop.records(), booking, goal, run_id)[0]

    before = runner("farm_ship")
    assert (await before.run(PLAN))["reason"] == "disconnected"
    waiting = audit(before)
    assert waiting["verified_catches"] == 3 and waiting["settlement"] is None
    assert waiting["income_evidence"]["shipment_status"] == "verified"
    assert waiting["income_evidence"]["settlement_status"] == "pending"
    assert len(waiting["income_evidence"]["shipment_refs"]) == 1
    assert waiting["income_evidence"]["fish_income"] is None
    assert farm.state["wallet"] == 500

    farm.drop_sleep_receipt = True
    assert (await runner().run(PLAN))["reason"] == "disconnected"
    resumed = runner()
    assert (await resumed.run(PLAN))["status"] == "completed"
    report = audit(resumed)
    evidence = report["income_evidence"]
    assert report["settlement"]["shipping_income"] == 220 + mini_bin_income
    assert report["verified_catches"] == 3
    assert evidence["shipment_status"] == evidence["settlement_status"] == "verified"
    assert evidence["settlement_id"] == report["settlement"]["settlement_id"]
    assert evidence["attribution_reason"] == "complete_itemized_settlement_unavailable"
    assert evidence["fish_income"] is None
    assert evidence["shipped"] == [{"item_id": FISH, "quality": 1, "quantity": 2}]
    assert evidence["retained"] == [{"item_id": FISH, "quantity": 5}, {"item_id": OTHER_FISH, "quantity": 1}]
    assert len(evidence["shipment_refs"]) == 2
    writes = list(farm.actions)
    assert (await runner().run(PLAN))["status"] == "completed"
    assert farm.actions == writes and audit(runner()) == report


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
    first_loop = overnight(farm, path, interrupt_after="farm_sleep" if interruption == "after_sleep" else None)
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


def start_on_farm(farm):
    farm.state.update(map_id="Farm", tiles=[], exits=[exit_to("Farm", BACKWOODS), exit_to("Farm", HOUSE)])
    farm.state["player"].update(FARM.to_dict())


@pytest.mark.anyio
async def test_farm_round_trip_keeps_one_from_two_new_catches(tmp_path):
    farm = SettlementFarm()
    start_on_farm(farm)
    farm.catches = [(FISH, 1, 0), (FISH, 0, 1)]
    farm.state["inventory"]["items"] = farm.state["inventory"]["items"][:1]
    farm.total = farm.actual_income = 100
    loop = overnight(farm, tmp_path / "two-new-catches.sqlite", target=2)
    result = await loop.run(PLAN)
    assert result["status"] == "completed"
    assert [tool for tool, _ in farm.actions] == [
        "travel_to", "travel_to", "fish_once", "fish_once", "travel_to", "travel_to",
        "farm_ship", "travel_to", "farm_sleep", "farm_settle",
    ]
    assert [(args["item_id"], args["quality"], args["quantity"]) for args in shipments(farm)] == [(FISH, 0, 1)]
    fish = [row for row in farm.state["inventory"]["items"] if row["item_id"] == FISH]
    assert len(fish) == 1 and fish[0]["quality"] == 1 and fish[0]["quantity"] == 1
    report = season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING)
    assert report["shipping_income"] == farm.state["wallet"] - 500 == 100
    assert report["fish_income"] is None


@pytest.mark.anyio
async def test_mixed_bin_round_trip_resumes_from_same_journal_at_each_boundary(tmp_path):
    farm = SettlementFarm(mixed=True)
    start_on_farm(farm)
    farm.catches = [(FISH, 1, 0), (FISH, 1, 2)]
    prior_inventory = deepcopy(farm.state["inventory"]["items"])
    path = tmp_path / "round-trip.sqlite"

    for stop_after, expected_writes, wallet in (
        ("fish_once", 3, 500), ("farm_ship", 7, 500), ("farm_sleep", 10, 838),
    ):
        loop = overnight(farm, path, target=2, interrupt_after=stop_after)
        result = await loop.run(PLAN)
        assert result["status"] == "paused" and result["reason"] == "disconnected"
        assert len(farm.actions) == expected_writes and farm.actions[-1][0] == stop_after
        assert farm.state["wallet"] == wallet
        assert season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING) is None
        if stop_after == "farm_ship":
            assert farm.bin_items == {(CROP, 0): 2, (FISH, 1): 2}

    farm.drop_settle_receipt = True
    lost = await overnight(farm, path, target=2).run(PLAN)
    assert lost["status"] == "paused" and lost["reason"] == "disconnected"
    loop = overnight(farm, path, target=2)
    assert (await loop.run(PLAN))["status"] == "completed"
    assert [tool for tool, _ in farm.actions] == [
        "travel_to", "travel_to", "fish_once", "fish_once", "travel_to", "travel_to",
        "farm_ship", "farm_ship", "travel_to", "farm_sleep", "farm_settle",
    ]
    assert [args["target"]["map_id"] for tool, args in farm.actions if tool == "travel_to"] == [
        "Backwoods", "Mountain", "Backwoods", "Farm", "FarmHouse",
    ]
    assert [(args["source_slot"], args["quantity"], args["expected_shipped"])
            for args in shipments(farm)] == [(0, 1, 1), (2, 1, 2)]
    assert farm.state["inventory"]["items"] == prior_inventory
    assert farm.state["game_date"] == "Spring 3, Year 1" and not farm.bin_items
    money = season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING)
    assert money["shipping_income"] == farm.state["wallet"] - 500 == 338
    assert money["fish_shipped"] == [{"item_id": FISH, "quality": 1, "quantity": 2}]
    assert money["fish_income"] is None

    replay = overnight(farm, path, target=2)
    assert (await replay.run(PLAN))["status"] == "completed"
    assert season_fishing_settlement.reconcile_fishing_settlement(replay.records(), operation_id=OUTING) == money
    assert len(farm.actions) == 11 and farm.state["wallet"] == 838


@pytest.mark.anyio
async def test_farm_round_trip_stays_home_with_insufficient_return_time(tmp_path):
    farm = SettlementFarm(mixed=True)
    start_on_farm(farm)
    farm.state["game_time"] = 1630
    loop = overnight(farm, tmp_path / "late-start.sqlite", target=2)
    result = await loop.run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "fishing_return_time_reserved"
    assert not farm.actions and farm.state["map_id"] == "Farm" and farm.state["wallet"] == 500
    assert season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING) is None


@pytest.mark.anyio
async def test_house_start_follows_outing_and_respects_single_catch_target(tmp_path):
    farm = SettlementFarm()
    farm.state.update(map_id="FarmHouse", tiles=[], exits=[exit_to("FarmHouse", FARM)])
    farm.state["player"].update(HOUSE.to_dict())
    farm.catches = [(FISH, 1, 0)]
    farm.total = farm.actual_income = 110
    loop = overnight(farm, tmp_path / "house.sqlite", target=1)
    assert (await loop.run(PLAN))["status"] == "completed"
    assert [args["target"]["map_id"] for tool, args in farm.actions if tool == "travel_to"] == [
        "Farm", "Backwoods", "Mountain", "Backwoods", "Farm", "FarmHouse",
    ]
    assert [tool for tool, _ in farm.actions].count("fish_once") == 1
    assert len(shipments(farm)) == 1
    assert farm.state["wallet"] == 610


@pytest.mark.anyio
async def test_shipping_time_expiring_between_lots_yields_without_sleeping(tmp_path):
    farm = SettlementFarm(mixed=True)
    start_on_farm(farm)
    farm.catches = [(FISH, 1, 0), (FISH, 1, 2)]
    path = tmp_path / "eve.sqlite"
    first = overnight(farm, path, target=2, interrupt_after="farm_ship")
    assert (await first.run(PLAN))["reason"] == "disconnected"
    farm.late_read = True
    loop = overnight(farm, path, target=2)
    outcome = await loop.run(PLAN)
    assert outcome["status"] == "paused" and outcome["reason"] == "fishing_day_time_reserved"
    assert farm.state["map_id"] == "Farm" and farm.state["wallet"] == 500
    assert len(shipments(farm)) == 1 and len(farm.actions) == 7
    assert season_fishing_settlement.reconcile_fishing_settlement(loop.records(), operation_id=OUTING) is None


@pytest.mark.anyio
async def test_resume_refuses_to_change_committed_catch_target(tmp_path):
    farm = SettlementFarm()
    start_on_farm(farm)
    path = tmp_path / "changed-target.sqlite"
    first = overnight(farm, path, target=2, interrupt_after="fish_once")
    assert (await first.run(PLAN))["reason"] == "disconnected"
    result = await overnight(farm, path, target=3).run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "fishing_day_changed"
    assert [tool for tool, _ in farm.actions] == ["travel_to", "travel_to", "fish_once"]


@pytest.mark.anyio
async def test_does_not_start_outing_before_caller_date(tmp_path):
    farm = SettlementFarm()
    start_on_farm(farm)
    loop = overnight(farm, tmp_path / "future.sqlite", target=2, outing_date="Spring 3, Year 1")
    result = await loop.run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "fishing_day_not_scheduled"
    assert not farm.actions and farm.state["wallet"] == 500
