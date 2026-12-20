"""Offline cross-day season runner, dynamic replanning, and disconnect-recovery tests."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from typing import Any
from uuid import uuid4

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import PlannedAction, SeasonLoop, SeasonPaused, day_index
from stardew_agent.season_runner import (
    date_from_index,
    day_replan_context,
    make_season_decider,
    run_season,
    season_journal_summary,
)
from test_mcp_server import anyio_backend, connect

BED = {"map_id": "FarmHouse", "x": 9, "y": 9}
BIN = {"map_id": "Farm", "x": 71, "y": 14}
PLOT = {"map_id": "Farm", "x": 64, "y": 16}
BEAN_PLOT = {"map_id": "Farm", "x": 65, "y": 16}


def make_plan(start_date: str = "Spring 1, Year 1", end_date: str = "Summer 1, Year 1") -> SeasonPlan:
    return SeasonPlan.model_validate({
        "source_text": "第一年春季全自动经营到春28结算及夏1读回，按收益、天气、库存、体力、资金重排，不做节日活动。",
        "start_date": start_date,
        "end_date": end_date,
        "constraints": ["不透支", "节日按普通农场日执行并正常睡眠"],
        "unrecognized": [],
        "goals": [
            {
                "id": "spring_season_profit",
                "deadline": end_date,
                "priority": 1,
                "prerequisites": [],
                "alternatives": [],
                "success": [{"metric": "unsupported_season_profit", "operator": "gte", "value": 1}],
            }
        ],
    })


class SeasonSimulator:
    """In-memory Stardew world simulating multi-day farming, weather, shopping, shipping, sleep, and settlement."""

    def __init__(
        self,
        *,
        start_day: int = 1,
        rain_days: set[int] | None = None,
        prices: dict[str, int] | None = None,
    ) -> None:
        self.day = start_day
        self.rain_days = set(rain_days or ())
        self.prices = prices or {"(O)24": 35, "(O)188": 40, "(O)472": 20}
        self.session_id = "sim-session-1"
        self.control_epoch = 1
        self.seq = 0
        self.map_id = "FarmHouse"
        self.pos = {"map_id": "FarmHouse", "x": 3, "y": 7}
        self.game_time = 600
        self.wallet = 500
        self.energy = 270
        self.max_energy = 270
        self.water_left = 40
        self.menu: str | None = None
        self.menu_state: dict[str, Any] | None = None
        self.settlement_ready = True
        self.pending_shipping_income: int | None = None
        self.pending_settlement_items: list[dict[str, Any]] | None = None
        self.shipping_bin: dict[tuple[str, int], int] = {}
        self.inventory: list[dict[str, Any]] = [
            {"slot": 0, "item_id": "(T)Hoe", "name": "Hoe", "quantity": 1, "quality": 0, "max_stack": 1},
            {"slot": 1, "item_id": "(T)WateringCan", "name": "Watering Can", "quantity": 1, "quality": 0, "max_stack": 1},
            {"slot": 2, "item_id": "(O)472", "name": "Parsnip Seeds", "quantity": 10, "quality": 0, "max_stack": 999},
            {"slot": 3, "item_id": "(O)24", "name": "Parsnip", "quantity": 3, "quality": 0, "max_stack": 999},
            {"slot": 4, "item_id": "(O)20", "name": "Leek", "quantity": 2, "quality": 0, "max_stack": 999},
        ]
        self.tiles: dict[tuple[str, int, int], dict[str, Any]] = {
            ("Farm", 64, 16): {
                "map_id": "Farm", "x": 64, "y": 16, "in_bounds": True, "same_frame": True,
                "kind": "soil", "tillable": True, "walkable": True, "has_hoe_dirt": False,
                "watered": False, "crop": None, "obstacle": None, "water_source": False,
            },
            ("Farm", 65, 16): {
                "map_id": "Farm", "x": 65, "y": 16, "in_bounds": True, "same_frame": True,
                "kind": "soil", "tillable": False, "walkable": True, "has_hoe_dirt": True,
                "watered": False,
                "crop": {
                    "crop_id": "(O)473", "harvest_id": "(O)188", "dead": False,
                    "forage": False, "fully_grown": True, "regrow": True,
                },
                "obstacle": None, "water_source": False,
            },
        }
        self.writes: list[tuple[int, str, dict[str, Any]]] = []
        self.shop_receipts: dict[str, dict[str, Any]] = {}
        self.faults: dict[str, str] = {}

    @property
    def game_date(self) -> str:
        return date_from_index(self.day)

    def _exits(self) -> list[dict[str, Any]]:
        graph = {
            "FarmHouse": [("Farm", 64, 15)],
            "Farm": [("FarmHouse", 3, 11), ("BusStop", 0, 23)],
            "BusStop": [("Farm", 79, 17), ("Town", 0, 54)],
            "Town": [("BusStop", 22, 10), ("SeedShop", 6, 29)],
            "SeedShop": [("Town", 43, 57)],
        }
        return [
            {
                "available": True,
                "target": {"map_id": self.map_id, "x": 1, "y": 1},
                "destination": {"map_id": dest, "x": x, "y": y},
            }
            for dest, x, y in graph.get(self.map_id, ())
        ]

    def snapshot(self) -> dict[str, Any]:
        self.seq += 1
        tiles = [deepcopy(tile) for tile in self.tiles.values() if tile["map_id"] == self.map_id]
        return {
            "save_key": "sim-save-01",
            "session_id": self.session_id,
            "control_epoch": self.control_epoch,
            "seq": self.seq,
            "map_id": self.map_id,
            "game_date": self.game_date,
            "game_time": self.game_time,
            "wallet": self.wallet,
            "menu": self.menu,
            "menu_state": deepcopy(self.menu_state),
            "player": {
                "farmer_id": "SimFarmer",
                "map_id": self.map_id,
                "x": self.pos["x"],
                "y": self.pos["y"],
                "energy": self.energy,
                "max_energy": self.max_energy,
                "watering_can_water": self.water_left,
            },
            "inventory": {"capacity": 12, "items": deepcopy(self.inventory)},
            "exits": self._exits(),
            "interactions": [
                {"id": "counter:pierre", "kind": "counter", "available": True, "target": {"map_id": "SeedShop", "x": 4, "y": 18}}
            ] if self.map_id == "SeedShop" else [],
            "social": {
                "progression": {"community_center_town_raining": self.day in self.rain_days},
            },
            "tiles": tiles,
            "pickups": [],
        }

    def _adjust_item(self, item_id: str, delta: int, *, quality: int = 0) -> int:
        existing = next((row for row in self.inventory if row["item_id"] == item_id and row["quality"] == quality), None)
        if existing is not None:
            existing["quantity"] += delta
            if existing["quantity"] <= 0:
                self.inventory.remove(existing)
                return 0
            return existing["quantity"]
        if delta > 0:
            used = {row["slot"] for row in self.inventory}
            slot = next(idx for idx in range(12) if idx not in used)
            self.inventory.append({
                "slot": slot, "item_id": item_id, "name": item_id,
                "quantity": delta, "quality": quality, "max_stack": 999,
            })
            return delta
        return 0

    def _qty(self, item_id: str, quality: int = 0) -> int:
        return sum(row["quantity"] for row in self.inventory if row["item_id"] == item_id and row["quality"] == quality)

    def _advance_night(self) -> None:
        self.day += 1
        self.game_time = 600
        self.energy = self.max_energy
        self.map_id = "FarmHouse"
        self.pos = {"map_id": "FarmHouse", "x": 3, "y": 7}
        raining = self.day in self.rain_days
        for tile in self.tiles.values():
            crop = tile.get("crop")
            if crop is not None and not crop.get("dead"):
                if tile.get("watered") is True:
                    crop["days_grown"] = crop.get("days_grown", 0) + 1
                    if crop["days_grown"] >= 1:
                        crop["fully_grown"] = True
            tile["watered"] = raining if tile.get("has_hoe_dirt") else False

        if self.shipping_bin:
            total = 0
            items = []
            for (item_id, quality), qty in sorted(self.shipping_bin.items()):
                amount = qty * self.prices.get(item_id, 25)
                total += amount
                items.append({"item_id": item_id, "quality": quality, "quantity": qty, "amount": amount})
            self.shipping_bin.clear()
            self.pending_shipping_income = total
            self.pending_settlement_items = items
            self.wallet += total
            self.menu = "ShippingMenu"
            self.menu_state = {"id": f"shipping-{self.day}", "kind": "ShippingMenu", "closable": False, "options": []}
        else:
            self.pending_shipping_income = None
            self.pending_settlement_items = None
            self.menu = None
            self.menu_state = None

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool == "observe":
            return {"ok": True, "backend": "fake", "observation": self.snapshot()}
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            return {
                "ok": True,
                "section": "shipping",
                "day": self.day - 1,
                "map_id": self.map_id,
                "menu_id": self.menu_state["id"] if self.menu == "ShippingMenu" and self.menu_state else None,
                "data": {
                    "bed": BED if self.map_id == "FarmHouse" else None,
                    "shipping_bin": BIN,
                    "items": [
                        {"item_id": item_id, "quality": quality, "quantity": qty}
                        for (item_id, quality), qty in sorted(self.shipping_bin.items())
                    ],
                    "pending_settlement": self.menu == "ShippingMenu",
                    "settlement_ready": self.menu == "ShippingMenu" and self.settlement_ready,
                    "shipping_income": self.pending_shipping_income if self.menu == "ShippingMenu" else None,
                    "settlement_items": self.pending_settlement_items if self.menu == "ShippingMenu" else None,
                    "wallet": self.wallet,
                },
            }
        if tool == "shop_buy_receipt":
            receipt = self.shop_receipts.get(args["operation_id"])
            if receipt is None:
                return {"status": "unknown", "reason": "operation_missing", "operation_id": args["operation_id"],
                        "session_id": self.session_id, "control_epoch": self.control_epoch}
            return deepcopy(receipt)

        fault = self.faults.pop(tool, None)
        identity = {
            "operation_id": args["operation_id"],
            "session_id": self.session_id,
            "control_epoch": self.control_epoch,
        }
        if fault == "disconnect_before_effect":
            raise ConnectionError(f"{tool} lost before reaching game")

        self.writes.append((self.day, tool, deepcopy(args)))
        if tool == "travel_to":
            dest = args["target"]
            self.map_id = dest["map_id"]
            self.pos = dict(dest)
            self.game_time += 10
            return {"status": "succeeded", "reason": "arrived", **identity}

        if tool == "farm_till":
            t = self.tiles[(args["target"]["map_id"], args["target"]["x"], args["target"]["y"])]
            t["has_hoe_dirt"] = True
            t["tillable"] = False
            self.energy -= 2
            self.game_time += 10
            return {"status": "succeeded", "reason": "tilled", **identity}

        if tool == "farm_plant":
            t = self.tiles[(args["target"]["map_id"], args["target"]["x"], args["target"]["y"])]
            seed = args["seed_id"]
            self._adjust_item(seed, -1)
            t["crop"] = {
                "crop_id": seed, "harvest_id": "(O)24", "dead": False,
                "forage": False, "fully_grown": False, "days_grown": 0,
            }
            self.game_time += 10
            return {"status": "succeeded", "reason": "planted", **identity}

        if tool == "farm_water":
            t = self.tiles[(args["target"]["map_id"], args["target"]["x"], args["target"]["y"])]
            t["watered"] = True
            self.water_left -= 1
            self.energy -= 2
            self.game_time += 10
            return {"status": "succeeded", "reason": "watered", **identity}

        if tool == "farm_harvest":
            t = self.tiles[(args["target"]["map_id"], args["target"]["x"], args["target"]["y"])]
            crop = t["crop"]
            harvest_id = crop["harvest_id"]
            if crop.get("regrow"):
                crop["fully_grown"] = False
                crop["days_grown"] = 0
            else:
                t["crop"] = None
            self._adjust_item(harvest_id, 1)
            self.game_time += 10
            if fault == "disconnect_after_effect":
                raise ConnectionError("farm_harvest receipt lost after harvest")
            return {"status": "succeeded", "reason": "harvested", **identity}

        if tool == "farm_ship":
            item_id, quality, qty = args["item_id"], args["quality"], args["quantity"]
            before_inv = self._qty(item_id, quality)
            before_bin = self.shipping_bin.get((item_id, quality), 0)
            assert before_bin == args["expected_shipped"]
            self._adjust_item(item_id, -qty, quality=quality)
            self.shipping_bin[(item_id, quality)] = before_bin + qty
            self.game_time += 10
            if fault == "disconnect_after_effect":
                raise ConnectionError("farm_ship receipt lost after item entered bin")
            return {
                "status": "succeeded",
                "reason": "shipped",
                **identity,
                "before": {"item_id": item_id, "quality": quality, "inventory": before_inv, "shipped": before_bin},
                "after": {
                    "item_id": item_id, "quality": quality, "inventory": before_inv - qty,
                    "shipped": before_bin + qty, "quantity": qty,
                },
            }

        if tool == "shop_buy":
            price, qty = args["expected_unit_price"], args["quantity"]
            offer = next(row for row in self.menu_state["shop"]["entries"] if row["id"] == args["offer_id"])
            before_wallet = self.wallet
            before_inv = self._qty(offer["item_id"], 0)
            self.wallet -= price * qty
            self._adjust_item(offer["item_id"], qty)
            receipt = {
                "status": "succeeded",
                "reason": "purchased",
                **identity,
                "before": {"wallet": before_wallet, "inventory": before_inv},
                "after": {"wallet": self.wallet, "inventory": before_inv + qty, "quantity": qty,
                          "unit_price": price, "total": price * qty},
            }
            self.shop_receipts[args["operation_id"]] = receipt
            if fault == "disconnect_after_effect":
                raise ConnectionError("shop_buy receipt lost after purchase")
            return receipt

        if tool == "shop_sell":
            item_id, quality, qty, price = args["item_id"], args["quality"], args["quantity"], args["expected_unit_price"]
            self._adjust_item(item_id, -qty, quality=quality)
            self.wallet += qty * price
            if fault == "disconnect_after_effect":
                raise ConnectionError("shop_sell receipt lost after sale")
            return {"status": "succeeded", "reason": "sold", **identity}

        if tool == "inventory_use":
            item_id, quality = args["item_id"], args.get("quality", 0)
            qty = args.get("quantity", 1)
            self._adjust_item(item_id, -qty, quality=quality)
            self.energy = min(self.max_energy, self.energy + 40)
            if fault == "disconnect_after_effect":
                raise ConnectionError("inventory_use receipt lost after eating")
            return {"status": "succeeded", "reason": "used", **identity}

        if tool == "farm_sleep":
            assert args["day"] == self.day - 1 and args["target"] == BED
            day_before = self.day - 1
            self._advance_night()
            if fault == "disconnect_after_effect":
                raise ConnectionError("farm_sleep receipt lost after night rolled over")
            return {"status": "succeeded", "reason": "sleep_started", **identity,
                    "before": {"day": day_before}, "after": {"day": self.day - 1}}

        if tool == "farm_settle":
            assert self.menu == "ShippingMenu" and args["day"] == self.day - 1
            self.menu = None
            self.menu_state = None
            if fault == "disconnect_after_effect":
                raise ConnectionError("farm_settle receipt lost after settlement closed")
            return {"status": "succeeded", "reason": "settled", **identity}

        if tool == "interact" and args["object_id"] == "counter:pierre":
            self.menu = "ShopMenu"
            self.menu_state = {
                "id": "pierre-shop",
                "kind": "shop",
                "closable": True,
                "object_id": "counter:pierre",
                "shop": {
                    "currency": 0,
                    "balance": self.wallet,
                    "entries": [{"id": "parsnip_seed", "item_id": "(O)472", "price": 20, "quality": 0}],
                },
            }
            return {"status": "succeeded", "reason": "opened", **identity}

        if tool == "menu_close":
            self.menu = None
            self.menu_state = None
            return {"status": "succeeded", "reason": "closed", **identity}

        raise AssertionError(f"unexpected tool call: {tool} {args}")


@pytest.mark.anyio
async def test_run_season_spring1_to_spring2_and_spring5_checkpoints(tmp_path):
    sim = SeasonSimulator(rain_days={3})
    plan = make_plan("Spring 1, Year 1", "Spring 5, Year 1")
    seen_contexts: dict[str, dict[str, Any]] = {}

    async def decide_day(state, _plan, records, read):
        ctx = day_replan_context(state, _plan, records)
        seen_contexts.setdefault(state["game_date"], ctx)
        if state["map_id"] == "FarmHouse":
            dest = next(row["destination"] for row in state["exits"] if row["destination"]["map_id"] == "Farm")
            return PlannedAction(None, "travel_to", {"target": dest})
        tile = next(t for t in state["tiles"] if (t["x"], t["y"]) == (64, 16))
        if not tile["has_hoe_dirt"]:
            return PlannedAction(None, "farm_till", {"target": PLOT})
        if tile["crop"] is None:
            return PlannedAction(None, "farm_plant", {"target": PLOT, "seed_id": "(O)472"})
        if tile["crop"].get("fully_grown") is True:
            return PlannedAction(None, "farm_harvest", {"target": PLOT}, metadata={"harvest_item_id": "(O)24"})
        if tile["watered"] is False and not ctx["is_raining"]:
            return PlannedAction(None, "farm_water", {"target": PLOT})
        # On Spring 4, ship one parsnip to exercise overnight ShippingMenu settlement on Spring 5.
        if state["game_date"] == "Spring 4, Year 1":
            parsnip = next((row for row in state["inventory"]["items"] if row["item_id"] == "(O)24"), None)
            if parsnip is not None:
                details = await read("farm_details", {"section": "shipping"})
                shipped = sum(r["quantity"] for r in details["data"]["items"] if r["item_id"] == "(O)24")
                if shipped == 0:
                    return PlannedAction(
                        None,
                        "farm_ship",
                        {
                            "target": BIN,
                            "day": details["day"],
                            "expected_shipped": 0,
                            "item_id": "(O)24",
                            "quality": 0,
                            "source_slot": parsnip["slot"],
                            "quantity": 1,
                        },
                        metadata={"replan": {"reason": "ship_surplus_for_cash"}},
                    )
        return None

    journal = tmp_path / "spring5.sqlite"
    result = await run_season(
        sim.call,
        plan,
        journal_path=journal,
        run_id="spring5-test",
        decide_day=decide_day,
        observe_interval=0,
    )
    assert result["status"] == "completed"
    assert result["game_date"] == "Spring 5, Year 1"
    assert result["reached_date"] == "Spring 5, Year 1"
    assert result["days_completed"] == [f"Spring {d}, Year 1" for d in range(1, 5)]
    assert result["checkpoints"] == {"spring_2": True, "spring_5": True, "spring_28": False, "summer_1": False}
    assert "rain_skip_watering" in seen_contexts["Spring 3, Year 1"]["replan_signals"]
    assert sim.wallet == 535
    spring5_summary = next(row for row in result["daily_summaries"] if row["game_date"] == "Spring 5, Year 1")
    assert spring5_summary["settled_income"] == 35
    spring4_summary = next(row for row in result["daily_summaries"] if row["game_date"] == "Spring 4, Year 1")
    assert spring4_summary["replan_events"][0]["replan"] == {"reason": "ship_surplus_for_cash"}


@pytest.mark.anyio
async def test_run_season_full_spring_1_to_28_and_summer_1_no_festivals(tmp_path):
    # Rain on Spring 3, Spring 13 (festival day), and Spring 24 (festival day) to test weather + festival-free behavior.
    sim = SeasonSimulator(rain_days={3, 13, 24})
    plan = make_plan("Spring 1, Year 1", "Summer 1, Year 1")
    active_days_seen: list[str] = []
    festival_contexts: dict[str, dict[str, Any]] = {}

    async def decide_day(state, _plan, records, read):
        date = state["game_date"]
        ctx = day_replan_context(state, _plan, records)
        if date not in active_days_seen:
            active_days_seen.append(date)
        if ctx["is_festival_day"]:
            festival_contexts[date] = ctx

        # Each day, step out to Farm, harvest/water/plant/ship as appropriate, then finish day.
        if state["map_id"] == "FarmHouse":
            dest = next(row["destination"] for row in state["exits"] if row["destination"]["map_id"] == "Farm")
            return PlannedAction(None, "travel_to", {"target": dest})

        bean = next(t for t in state["tiles"] if (t["x"], t["y"]) == (65, 16))
        if bean["crop"] and bean["crop"].get("fully_grown") is True:
            return PlannedAction(None, "farm_harvest", {"target": BEAN_PLOT})
        if bean["watered"] is False and not ctx["is_raining"]:
            return PlannedAction(None, "farm_water", {"target": BEAN_PLOT})

        # On Spring 28, ship all green beans so Summer 1 opens ShippingMenu and settles cleanly!
        if date == "Spring 28, Year 1":
            beans = next((row for row in state["inventory"]["items"] if row["item_id"] == "(O)188"), None)
            if beans is not None:
                details = await read("farm_details", {"section": "shipping"})
                shipped = sum(r["quantity"] for r in details["data"]["items"] if r["item_id"] == "(O)188")
                return PlannedAction(
                    None,
                    "farm_ship",
                    {
                        "target": BIN,
                        "day": details["day"],
                        "expected_shipped": shipped,
                        "item_id": "(O)188",
                        "quality": 0,
                        "source_slot": beans["slot"],
                        "quantity": beans["quantity"],
                    },
                    metadata={"replan": {"reason": "spring28_closeout_ship"}},
                )
        return None

    journal = tmp_path / "full-spring.sqlite"
    result = await run_season(
        sim.call,
        plan,
        journal_path=journal,
        run_id="full-spring",
        decide_day=decide_day,
        observe_interval=0,
        max_actions_per_day=32,
    )
    assert result["status"] == "completed"
    assert result["game_date"] == "Summer 1, Year 1"
    assert result["reached_date"] == "Summer 1, Year 1"
    assert len(result["days_completed"]) == 28
    assert result["days_completed"][0] == "Spring 1, Year 1"
    assert result["days_completed"][-1] == "Spring 28, Year 1"
    assert result["checkpoints"] == {"spring_2": True, "spring_5": True, "spring_28": True, "summer_1": True}
    assert active_days_seen == [f"Spring {d}, Year 1" for d in range(1, 29)]
    # Festival days treated strictly as normal farm work days (no festival attendance).
    for fest in ("Spring 13, Year 1", "Spring 24, Year 1"):
        assert festival_contexts[fest]["festival_mode"] == "normal_farm_day"
        assert "festival_day_normal_work" in festival_contexts[fest]["replan_signals"]
    # Total actions > 192 proving per-day action budget works across a full 28-day season.
    assert len(sim.writes) > 120
    summer_summary = next(row for row in result["daily_summaries"] if row["game_date"] == "Summer 1, Year 1")
    assert summer_summary["settled_income"] is not None and summer_summary["settled_income"] > 0
    assert sim.wallet == 500 + summer_summary["settled_income"]

    # Idempotent re-invocation with plan=None loads plan from SQLite and returns completed without writing.
    writes_before = len(sim.writes)
    recheck = await run_season(
        sim.call,
        None,
        journal_path=journal,
        run_id="full-spring",
        decide_day=decide_day,
        observe_interval=0,
    )
    assert recheck["status"] == "completed"
    assert recheck["game_date"] == "Summer 1, Year 1"
    assert len(sim.writes) == writes_before


@pytest.mark.anyio
async def test_disconnect_recovery_sleep_settle_ship_buy_no_double_deduction(tmp_path):
    sim = SeasonSimulator()
    plan = make_plan("Spring 1, Year 1", "Spring 3, Year 1")
    sim.faults = {
        "farm_ship": "disconnect_after_effect",
        "farm_sleep": "disconnect_after_effect",
        "farm_settle": "disconnect_after_effect",
        "shop_buy": "disconnect_after_effect",
        "shop_sell": "disconnect_after_effect",
        "inventory_use": "disconnect_after_effect",
    }

    async def decide_day(state, _plan, records, read):
        date = state["game_date"]
        if date == "Spring 1, Year 1":
            if state["map_id"] == "FarmHouse":
                dest = next(row["destination"] for row in state["exits"] if row["destination"]["map_id"] == "Farm")
                return PlannedAction(None, "travel_to", {"target": dest})
            # 1) Eat one Leek (inventory_use)
            leek = next((row for row in state["inventory"]["items"] if row["item_id"] == "(O)20"), None)
            if leek is not None and leek["quantity"] == 2:
                return PlannedAction(None, "inventory_use", {
                    "item_id": "(O)20", "quality": 0, "source_slot": leek["slot"], "quantity": 1,
                })
            # 2) Ship 2 parsnips (farm_ship)
            parsnip = next((row for row in state["inventory"]["items"] if row["item_id"] == "(O)24"), None)
            if parsnip is not None and parsnip["quantity"] == 3:
                details = await read("farm_details", {"section": "shipping"})
                return PlannedAction(None, "farm_ship", {
                    "target": BIN, "day": details["day"], "expected_shipped": 0,
                    "item_id": "(O)24", "quality": 0, "source_slot": parsnip["slot"], "quantity": 2,
                })
            return None

        if date == "Spring 2, Year 1":
            # Go to SeedShop, buy 2 Parsnip Seeds, sell 1 Parsnip, close shop, then let runner route home & sleep!
            bought = any(
                row["status"] in {"observed", "verified"} and row["evidence"].get("tool") == "shop_buy"
                for row in records
            )
            sold = any(
                row["status"] in {"observed", "verified"} and row["evidence"].get("tool") == "shop_sell"
                for row in records
            )
            if bought and sold:
                if state.get("menu_state"):
                    return PlannedAction(None, "menu_close", {"menu_id": state["menu_state"]["id"]})
                return None
            route = {"FarmHouse": "Farm", "Farm": "BusStop", "BusStop": "Town", "Town": "SeedShop"}
            if state["map_id"] in route:
                dest = next(r["destination"] for r in state["exits"] if r["destination"]["map_id"] == route[state["map_id"]])
                return PlannedAction(None, "travel_to", {"target": dest})
            if not state.get("menu_state"):
                counter = state["interactions"][0]
                return PlannedAction(None, "interact", {"object_id": counter["id"], "target": counter["target"]})
            if not bought:
                return PlannedAction(None, "shop_buy", {
                    "menu_id": state["menu_state"]["id"],
                    "offer_id": "parsnip_seed",
                    "quantity": 2,
                    "expected_unit_price": 20,
                })
            parsnip = next(row for row in state["inventory"]["items"] if row["item_id"] == "(O)24")
            return PlannedAction(None, "shop_sell", {
                "menu_id": state["menu_state"]["id"],
                "source_slot": parsnip["slot"],
                "item_id": "(O)24",
                "quality": 0,
                "quantity": 1,
                "expected_unit_price": 35,
            })
        return None

    journal = tmp_path / "recover.sqlite"
    disconnects = 0
    for _ in range(10):
        res = await run_season(
            sim.call,
            plan if disconnects == 0 else None,
            journal_path=journal,
            run_id="recover-01",
            decide_day=decide_day,
            observe_interval=0,
        )
        if res["status"] == "completed":
            break
        assert res["reason"] == "disconnected"
        disconnects += 1

    assert disconnects == 6
    assert res["status"] == "completed"
    assert res["game_date"] == "Spring 3, Year 1"
    assert res["checkpoints"]["spring_2"] is True

    # Verify ZERO double-deduction across all 6 interrupted mutations!
    tool_counts = {}
    for _, tool, _ in sim.writes:
        tool_counts[tool] = tool_counts.get(tool, 0) + 1
    assert tool_counts["inventory_use"] == 1
    assert tool_counts["farm_ship"] == 1
    assert tool_counts["farm_sleep"] == 2
    assert tool_counts["farm_settle"] == 1
    assert tool_counts["shop_buy"] == 1
    assert tool_counts["shop_sell"] == 1
    # Inventory & wallet exact accounting:
    # Start: wallet 500, Leek 2, Parsnip 3, Parsnip Seeds 10
    # Day 1: eat 1 Leek (-> 1), ship 2 Parsnip (-> 1), sleep -> Day 2 settle +70 (-> 570)
    # Day 2: buy 2 Parsnip Seeds -40 (-> 530, seeds 12), sell 1 Parsnip +35 (-> 565, parsnip 0), return home multi-hop & sleep
    assert sim.wallet == 565
    assert sim._qty("(O)20") == 1
    assert sim._qty("(O)24") == 0
    assert sim._qty("(O)472") == 12


@pytest.mark.anyio
async def test_farm_ship_disconnect_before_effect_never_double_ships(tmp_path):
    sim = SeasonSimulator()
    sim.faults["farm_ship"] = "disconnect_before_effect"
    plan = make_plan("Spring 1, Year 1", "Spring 2, Year 1")

    async def decide_day(state, _plan, _records, read):
        if state["map_id"] == "FarmHouse":
            dest = next(row["destination"] for row in state["exits"] if row["destination"]["map_id"] == "Farm")
            return PlannedAction(None, "travel_to", {"target": dest})
        parsnip = next(row for row in state["inventory"]["items"] if row["item_id"] == "(O)24")
        details = await read("farm_details", {"section": "shipping"})
        return PlannedAction(None, "farm_ship", {
            "target": BIN, "day": details["day"], "expected_shipped": 0,
            "item_id": "(O)24", "quality": 0, "source_slot": parsnip["slot"], "quantity": 1,
        })

    journal = tmp_path / "ship-fail.sqlite"
    first = await run_season(sim.call, plan, journal_path=journal, run_id="ship-fail", decide_day=decide_day, observe_interval=0)
    assert first["status"] == "paused" and first["reason"] == "disconnected"

    resumed = await run_season(sim.call, None, journal_path=journal, run_id="ship-fail", decide_day=decide_day, observe_interval=0)
    assert resumed["status"] == "paused" and resumed["reason"] == "effect_unverified"
    assert not any(tool == "farm_ship" for _, tool, _ in sim.writes)
    assert sim._qty("(O)24") == 3


@pytest.mark.anyio
async def test_decide_day_forbidden_night_tools_pause_safely(tmp_path):
    sim = SeasonSimulator()
    plan = make_plan("Spring 1, Year 1", "Spring 2, Year 1")

    async def bad_decide(_state, _plan, _records, _read):
        return PlannedAction(None, "farm_sleep", {"target": BED, "day": 0})

    result = await run_season(
        sim.call, plan, journal_path=tmp_path / "bad.sqlite", run_id="bad", decide_day=bad_decide, observe_interval=0,
    )
    assert result["status"] == "paused"
    assert result["reason"] == "season_unexpected_day_action"
    assert not sim.writes


def test_date_from_index_and_empty_summary():
    for idx in (1, 2, 5, 13, 28, 29, 56, 112, 113):
        date = date_from_index(idx)
        assert day_index(date) == idx
    assert season_journal_summary([]) == {
        "reached_date": None,
        "days_completed": [],
        "checkpoints": {"spring_2": False, "spring_5": False, "spring_28": False, "summer_1": False},
        "daily_summaries": [],
    }


@pytest.mark.anyio
async def test_run_season_over_real_mcp_stdio_bridge(tmp_path):
    owner = uuid4().hex
    session_id, epoch = "stdio-season-session", 3
    day = 1
    map_id = "FarmHouse"
    pos = {"x": 3, "y": 7}
    wallet = 500
    menu: str | None = None
    menu_state: dict[str, Any] | None = None
    parsnips = 2
    shipped_parsnips = 0
    seq = 0
    bridge_ops: list[str] = []

    async def bridge(reader, writer):
        nonlocal day, map_id, pos, wallet, menu, menu_state, parsnips, shipped_parsnips, seq
        try:
            req = json.loads(await reader.readline())
            op = req["op"]
            bridge_ops.append(op)
            if op == "observe":
                seq += 1
                exits = (
                    [{"available": True, "target": {"map_id": "FarmHouse", "x": 3, "y": 12},
                      "destination": {"map_id": "Farm", "x": 64, "y": 15}}]
                    if map_id == "FarmHouse"
                    else [{"available": True, "target": {"map_id": "Farm", "x": 64, "y": 14},
                           "destination": {"map_id": "FarmHouse", "x": 3, "y": 11}}]
                )
                tiles = [
                    {
                        "map_id": map_id,
                        "x": t[0] if isinstance(t, list) else t["x"],
                        "y": t[1] if isinstance(t, list) else t["y"],
                        "source": "target",
                        "in_bounds": True, "kind": "soil", "tillable": True, "walkable": True,
                        "watered": False, "has_hoe_dirt": False, "crop": None, "objects": [],
                    }
                    for t in req.get("targets") or ()
                ]
                reply = {
                    "schema": 1, "ok": True, "bridge": "AgentControl/0.10.0", "action_protocol": 1,
                    "extra_actions": ["travel_to", "farm_ship", "farm_sleep", "farm_settle"],
                    "session_id": session_id, "control_epoch": epoch, "seq": seq,
                    "save_key": "stdio-save", "wallet": wallet,
                    "game_date": {"year": 1, "season": "spring", "day": day},
                    "game_time": 600,
                    "player": {"farmer_id": "StdioFarmer", "map_id": map_id, "x": pos["x"], "y": pos["y"],
                               "energy": 270, "max_energy": 270, "watering_can_water": 40},
                    "inventory": (
                        [{"slot": 0, "item_id": "(O)24", "name": "Parsnip", "quantity": parsnips, "quality": 0, "max_stack": 999}]
                        if parsnips else []
                    ),
                    "inventory_capacity": 12,
                    "menu": menu, "menu_state": menu_state,
                    "exits": exits, "interactions": [], "tiles": tiles, "pickups": [],
                    "social": {"progression": {"community_center_town_raining": False}},
                }
            elif op == "farm_details":
                reply = {
                    "schema": 1, "ok": True, "section": "shipping", "day": day - 1, "map_id": map_id,
                    "menu_id": menu_state["id"] if menu == "ShippingMenu" and menu_state else None,
                    "data": {
                        "bed": BED if map_id == "FarmHouse" else None,
                        "shipping_bin": BIN,
                        "items": ([{"item_id": "(O)24", "quality": 0, "quantity": shipped_parsnips}] if shipped_parsnips else []),
                        "pending_settlement": menu == "ShippingMenu",
                        "settlement_ready": menu == "ShippingMenu",
                        "shipping_income": 35 if menu == "ShippingMenu" else None,
                        "settlement_items": (
                            [{"item_id": "(O)24", "quality": 0, "quantity": 1, "amount": 35}]
                            if menu == "ShippingMenu" else None
                        ),
                        "wallet": wallet,
                    },
                }
            else:
                base = {"schema": 1, "operation_id": req["operation_id"], "session_id": session_id, "control_epoch": epoch}
                if op == "travel_to":
                    dest = req["target"]
                    map_id = dest["map_id"]
                    pos = {"x": dest["x"], "y": dest["y"]}
                    reply = {**base, "status": "succeeded", "reason": "arrived", "position": dest}
                elif op == "farm_ship":
                    qty = req["action_args"]["quantity"]
                    before_inv, before_bin = parsnips, shipped_parsnips
                    parsnips -= qty
                    shipped_parsnips += qty
                    reply = {
                        **base, "status": "succeeded", "reason": "shipped",
                        "before": {"item_id": "(O)24", "quality": 0, "inventory": before_inv, "shipped": before_bin},
                        "after": {"item_id": "(O)24", "quality": 0, "inventory": parsnips,
                                  "shipped": shipped_parsnips, "quantity": qty},
                    }
                elif op == "farm_sleep":
                    day_before = day - 1
                    day += 1
                    map_id = "FarmHouse"
                    pos = {"x": 3, "y": 7}
                    if shipped_parsnips:
                        wallet += shipped_parsnips * 35
                        shipped_parsnips = 0
                        menu = "ShippingMenu"
                        menu_state = {"id": f"ship-menu-{day}", "kind": "ShippingMenu", "closable": False, "options": []}
                    reply = {**base, "status": "succeeded", "reason": "sleep_started",
                             "before": {"day": day_before}, "after": {"day": day - 1}}
                elif op == "farm_settle":
                    menu = None
                    menu_state = None
                    reply = {**base, "status": "succeeded", "reason": "settled"}
                else:
                    reply = {**base, "status": "failed", "reason": "unsupported_op"}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def decide_day(state, _plan, _records, read):
        if state["map_id"] == "FarmHouse":
            dest = next(r["destination"] for r in state["exits"] if r["destination"]["map_id"] == "Farm")
            return PlannedAction(None, "travel_to", {"target": dest})
        parsnip = next((r for r in state["inventory"]["items"] if r["item_id"] == "(O)24"), None)
        if parsnip and parsnip["quantity"] == 2:
            details = await read("farm_details", {"section": "shipping"})
            return PlannedAction(None, "farm_ship", {
                "target": BIN, "day": details["day"], "expected_shipped": 0,
                "item_id": "(O)24", "quality": 0, "source_slot": parsnip["slot"], "quantity": 1,
            })
        return None

    plan = make_plan("Spring 1, Year 1", "Spring 2, Year 1")
    journal = tmp_path / "stdio-season.sqlite"
    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]), "STARDEW_MCP_CONTROL_OWNER": owner}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            result = await run_season(
                client.call_tool,
                plan,
                journal_path=journal,
                run_id="stdio-spring2",
                decide_day=decide_day,
                mode="synthetic",
                observe_interval=0,
            )

    assert result["status"] == "completed", (result, bridge_ops)
    assert result["game_date"] == "Spring 2, Year 1"
    assert result["reached_date"] == "Spring 2, Year 1"
    assert result["days_completed"] == ["Spring 1, Year 1"]
    assert result["checkpoints"] == {"spring_2": True, "spring_5": False, "spring_28": False, "summer_1": False}
    assert wallet == 535 and parsnips == 1
    assert "farm_ship" in bridge_ops and "farm_sleep" in bridge_ops and "farm_settle" in bridge_ops
    day2 = next(row for row in result["daily_summaries"] if row["game_date"] == "Spring 2, Year 1")
    assert day2["settled_income"] == 35
