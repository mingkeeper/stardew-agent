"""Offline tests for Chinese spring guide compilation, dynamic intraday replanning, and auto-spring CLI."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from typing import Any

import pytest

from stardew_agent.season import cli
from stardew_agent.season.guide import compile_spring_guide, guide_options_from_plan
from stardew_agent.season.intraday import (
    CAULIFLOWER_SEED,
    PARSNIP_SEED,
    POTATO_SEED,
    choose_profitable_spring_seed,
    make_spring_intraday_decider,
)
from stardew_agent.season_runner import run_season
from test_season_runner import BED, BIN, SeasonSimulator


def test_compile_spring_guide_parses_chinese_whole_season_and_options():
    plan = compile_spring_guide(
        "第一年春1新档开局，种防风草、按天气资金体力库存动态重排，买高收益春种，每种保留一份，至少留100金，不做节日活动，自动经营到春28结算及夏1读回。"
    )
    assert plan.start_date == "Spring 1, Year 1"
    assert plan.end_date == "Summer 1, Year 1"
    assert plan.spring13_festival is None
    assert plan.late_spring_until is None
    assert plan.summer1_reload_goal_id is None
    opts = guide_options_from_plan(plan)
    assert opts == {
        "reserve_gold": 100,
        "allow_shipping": True,
        "allow_shopping": True,
        "retain_one_each": True,
    }
    assert any("节日" in c for c in plan.constraints)

    short = compile_spring_guide("第一年春1到春5，禁止采购种子，禁止出货。")
    assert short.end_date == "Spring 5, Year 1"
    assert guide_options_from_plan(short)["allow_shipping"] is False
    assert guide_options_from_plan(short)["allow_shopping"] is False

    with pytest.raises(ValueError):
        compile_spring_guide("第二年秋季种蔓越莓")


def test_choose_profitable_spring_seed_adapts_to_days_remaining_and_wallet():
    # Plenty of days & gold: Potato (6d, 50g, ~8.3g/day) beats Cauliflower (12d, 80g, ~7.9g/day) and Parsnip.
    best, qty = choose_profitable_spring_seed(days_remaining=20, wallet=500, reserve_gold=100, max_quantity=10)
    assert best.seed_id == POTATO_SEED and qty == 8

    # Only 5 days left (Spring 23): Potato (6d) cannot mature; replans to Parsnip (4d)!
    best, qty = choose_profitable_spring_seed(days_remaining=5, wallet=500, reserve_gold=100, max_quantity=10)
    assert best.seed_id == PARSNIP_SEED and qty == 10

    # Only 3 days left (Spring 25): No spring seed can mature before Spring 28 -> saves gold for Summer 1!
    assert choose_profitable_spring_seed(days_remaining=3, wallet=1000, reserve_gold=0, max_quantity=10) is None

    # Low cash above reserve (only 45g available): cannot afford Potato (50g), replans to Parsnip (20g x 2)!
    best, qty = choose_profitable_spring_seed(days_remaining=15, wallet=145, reserve_gold=100, max_quantity=10)
    assert best.seed_id == PARSNIP_SEED and qty == 2


class FullSpringSim(SeasonSimulator):
    """Extended simulator with farm_snapshot, starter_gift, multi-tile growth, and LevelUpMenu."""

    def __init__(self, *, rain_days: set[int] | None = None) -> None:
        super().__init__(start_day=1, rain_days=rain_days, prices={"(O)24": 35, "(O)192": 80, "(O)190": 175})
        self.gift_present = True
        self.inventory = [
            {"slot": 0, "item_id": "(T)Hoe", "name": "Hoe", "quantity": 1, "quality": 0, "max_stack": 1},
            {"slot": 1, "item_id": "(T)WateringCan", "name": "Watering Can", "quantity": 1, "quality": 0, "max_stack": 1},
        ]
        self.tiles = {
            ("Farm", 60 + i, 18): {
                "map_id": "Farm", "x": 60 + i, "y": 18, "in_bounds": True, "same_frame": True,
                "kind": "soil", "tillable": True, "walkable": True, "has_hoe_dirt": False,
                "watered": False, "crop": None, "obstacle": None, "water_source": False,
            }
            for i in range(20)
        }
        self.tiles[("Farm", 70, 32)] = {
            "map_id": "Farm", "x": 70, "y": 32, "in_bounds": True, "same_frame": True,
            "kind": "water", "tillable": False, "walkable": False, "has_hoe_dirt": False,
            "watered": None, "crop": None, "obstacle": None, "water_source": True,
        }
        self.growth_days = {PARSNIP_SEED: 4, POTATO_SEED: 6, CAULIFLOWER_SEED: 12}
        self.harvest_ids = {PARSNIP_SEED: "(O)24", POTATO_SEED: "(O)192", CAULIFLOWER_SEED: "(O)190"}
        self.pending_level_up: str | None = None
        self.xp = 0
        self.level = 0
        self.save_menu_ticks = 0

    def snapshot(self) -> dict[str, Any]:
        if self.save_menu_ticks > 0:
            self.save_menu_ticks -= 1
            snap = super().snapshot()
            snap["menu"] = "SaveGameMenu"
            snap["menu_state"] = {"id": "save-menu", "kind": "SaveGameMenu", "closable": False, "options": []}
            return snap
        snap = super().snapshot()
        if self.map_id == "FarmHouse" and self.gift_present:
            snap["interactions"] = [
                {"id": "starter_gift:3:7", "kind": "starter_gift", "available": True,
                 "target": {"map_id": "FarmHouse", "x": 3, "y": 7}}
            ]
        return snap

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
                    if crop["days_grown"] >= self.growth_days.get(crop["crop_id"], 4):
                        crop["fully_grown"] = True
            if tile.get("has_hoe_dirt"):
                tile["watered"] = raining

        if self.shipping_bin:
            total = 0
            items = []
            for (item_id, quality), qty in sorted(self.shipping_bin.items()):
                amount = qty * self.prices.get(item_id, 35)
                total += amount
                items.append({"item_id": item_id, "quality": quality, "quantity": qty, "amount": amount})
            self.shipping_bin.clear()
            self.pending_shipping_income = total
            self.pending_settlement_items = items
            self.wallet += total
        else:
            self.pending_shipping_income = None
            self.pending_settlement_items = None

        self.save_menu_ticks = 1
        if self.pending_level_up is not None:
            kind = self.pending_level_up
            self.pending_level_up = None
            self.menu = "LevelUpMenu"
            opts = (
                [{"id": "profession:0", "label": "Tiller", "available": True},
                 {"id": "profession:1", "label": "Rancher", "available": True}]
                if kind == "profession"
                else [{"id": "continue", "label": "OK", "available": True}]
            )
            self.menu_state = {
                "id": f"levelup-{self.day}",
                "kind": "LevelUpMenu",
                "closable": kind != "profession",
                "options": opts,
            }
        elif self.pending_shipping_income is not None:
            self.menu = "ShippingMenu"
            self.menu_state = {"id": f"shipping-{self.day}", "kind": "ShippingMenu", "closable": False, "options": []}
        else:
            self.menu = None
            self.menu_state = None

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool == "farm_snapshot":
            rows = []
            for tile in self.tiles.values():
                if tile["map_id"] != "Farm":
                    continue
                crop = tile.get("crop")
                row = {
                    "map_id": "Farm",
                    "x": tile["x"],
                    "y": tile["y"],
                    "mature": bool(crop and not crop.get("dead") and crop.get("fully_grown")),
                    "needs_water": bool(crop and not crop.get("dead") and not crop.get("fully_grown") and tile.get("watered") is False),
                    "tillable": tile.get("tillable") is True and not tile.get("has_hoe_dirt"),
                }
                if any(row[k] for k in ("mature", "needs_water", "tillable")):
                    rows.append(row)
            return {"ok": True, "tiles": rows, "next_cursor": None}

        identity = {"operation_id": args.get("operation_id"), "session_id": self.session_id, "control_epoch": self.control_epoch}
        if tool == "interact" and args.get("object_id", "").startswith("starter_gift:"):
            self.writes.append((self.day, tool, deepcopy(args)))
            self.gift_present = False
            self._adjust_item(PARSNIP_SEED, 15)
            self.menu = "DialogueBox"
            self.menu_state = {"id": "gift-dlg", "kind": "dialogue", "closable": True,
                               "options": [{"id": "continue", "label": "继续", "available": True}]}
            return {"status": "succeeded", "reason": "starter_gift_claimed", **identity}

        if tool == "interact" and args.get("object_id") == "counter:pierre":
            self.writes.append((self.day, tool, deepcopy(args)))
            self.menu = "ShopMenu"
            self.menu_state = {
                "id": "pierre-shop",
                "kind": "shop",
                "closable": True,
                "object_id": "counter:pierre",
                "shop": {
                    "currency": 0,
                    "balance": self.wallet,
                    "entries": [
                        {"id": "parsnip_seed", "item_id": PARSNIP_SEED, "price": 20, "quality": 0},
                        {"id": "potato_seed", "item_id": POTATO_SEED, "price": 50, "quality": 0},
                        {"id": "cauli_seed", "item_id": CAULIFLOWER_SEED, "price": 80, "quality": 0},
                    ],
                },
            }
            return {"status": "succeeded", "reason": "opened", **identity}

        if tool == "farm_plant":
            self.writes.append((self.day, tool, deepcopy(args)))
            t = self.tiles[(args["target"]["map_id"], args["target"]["x"], args["target"]["y"])]
            seed = args["seed_id"]
            self._adjust_item(seed, -1)
            t["crop"] = {
                "crop_id": seed,
                "harvest_id": self.harvest_ids[seed],
                "dead": False,
                "forage": False,
                "fully_grown": False,
                "days_grown": 0,
            }
            self.game_time += 10
            return {"status": "succeeded", "reason": "planted", **identity}

        if tool == "farm_fill":
            self.writes.append((self.day, tool, deepcopy(args)))
            self.water_left = 40
            self.game_time += 10
            return {"status": "succeeded", "reason": "filled", **identity}

        if tool == "farm_harvest":
            self.xp += 8
            if self.level == 0 and self.xp >= 100:
                self.level = 1
                self.pending_level_up = "normal"
            elif self.level == 1 and self.xp >= 200:
                self.level = 5
                self.pending_level_up = "profession"
            return await super().call(tool, args)

        if tool == "menu_choose":
            self.writes.append((self.day, tool, deepcopy(args)))
            if self.menu == "LevelUpMenu":
                if self.pending_shipping_income is not None:
                    self.menu = "ShippingMenu"
                    self.menu_state = {"id": f"shipping-{self.day}", "kind": "ShippingMenu", "closable": False, "options": []}
                else:
                    self.menu = None
                    self.menu_state = None
                return {"status": "succeeded", "reason": "menu_changed", **identity}
            self.menu = None
            self.menu_state = None
            return {"status": "succeeded", "reason": "menu_closed", **identity}

        if tool == "travel_to" and args["target"]["map_id"] == "Farm":
            # Simulate morning farm arrival near Pierre's opening window so reinvestment triggers across rounds.
            self.game_time = max(self.game_time, 900)
        return await super().call(tool, args)


@pytest.mark.anyio
async def test_single_chinese_guide_runs_full_spring_1_to_summer_1_with_levelup_and_replan(tmp_path):
    plan = compile_spring_guide(
        "第一年春1新档开局，种防风草、按收益天气资金体力库存动态重排，每种保留一份，至少留100金，节日按普通农场日执行并正常睡眠，一直经营到春28结算及夏1读回。"
    )
    sim = FullSpringSim(rain_days={3, 13, 24})
    decide_day = make_spring_intraday_decider(max_active_plots=15)

    result = await run_season(
        sim.call,
        plan,
        journal_path=tmp_path / "auto-full-spring.sqlite",
        run_id="auto-spring-full",
        decide_day=decide_day,
        observe_interval=0,
        max_actions_per_day=128,
    )
    assert result["status"] == "completed", result
    assert result["game_date"] == "Summer 1, Year 1"
    assert result["reached_date"] == "Summer 1, Year 1"
    assert len(result["days_completed"]) == 28
    assert result["checkpoints"] == {"spring_2": True, "spring_5": True, "spring_28": True, "summer_1": True}
    # Verify real economic progression: started with 500g, harvested, shipped, reinvested in profitable seeds, ended richer!
    assert sim.wallet > 500
    # Verify both normal LevelUpMenu and Level 5 profession LevelUpMenu were dismissed automatically!
    level_ups = [row for _, tool, row in sim.writes if tool == "menu_choose" and str(row.get("menu_id", "")).startswith("levelup-")]
    assert any(row["option_id"] == "continue" for row in level_ups)
    assert any(row["option_id"] == "profession:0" for row in level_ups)
    # Verify zero town/shop visits on festival days (Spring 13 & Spring 24) or Wednesdays (3, 10, 17, 24)!
    shop_days = {day for day, tool, _ in sim.writes if tool == "shop_buy"}
    assert shop_days and shop_days.isdisjoint({3, 10, 13, 17, 24})
    # Verify zero seed purchases after Spring 24 (too late to mature before Spring 28)!
    assert all(day <= 24 for day in shop_days)
    # Verify reserve_gold >= 100 was respected on every purchase!
    assert all(row["closing_wallet"] >= 100 for row in result["daily_summaries"] if row["closing_wallet"] is not None)


@pytest.mark.anyio
async def test_intraday_handles_morning_event_choose_with_choice_id(tmp_path):
    plan = compile_spring_guide("第一年春1到春2，不做节日活动。")
    sim = FullSpringSim()
    sim.day = 20
    sim.map_id = "Farm"
    sim.pos = {"map_id": "Farm", "x": 64, "y": 15}
    sim.gift_present = False
    event_pages = [
        {"active": True, "page_id": "evt-1", "options": [{"id": "continue", "label": "继续", "available": True}]},
        {"active": True, "page_id": "evt-2", "options": [
            {"id": "response:0", "label": "Yes", "available": True},
            {"id": "response:1", "label": "No", "available": True},
        ]},
        {"active": False, "page_id": None, "options": []},
    ]
    event_idx = 0
    seen_choices: list[dict[str, Any]] = []

    orig_call = sim.call

    async def call_with_event(tool: str, args: dict[str, Any]) -> dict[str, Any]:
        nonlocal event_idx
        if tool == "observe":
            res = await orig_call(tool, args)
            res["observation"]["social"]["event_state"] = deepcopy(event_pages[event_idx])
            return res
        if tool == "event_choose":
            seen_choices.append(deepcopy(args))
            assert "choice_id" in args and "option_id" not in args
            event_idx = min(event_idx + 1, len(event_pages) - 1)
            return {
                "status": "succeeded",
                "reason": "event_advanced",
                "operation_id": args["operation_id"],
                "session_id": sim.session_id,
                "control_epoch": sim.control_epoch,
            }
        return await orig_call(tool, args)

    result = await run_season(
        call_with_event,
        plan,
        journal_path=tmp_path / "event.sqlite",
        run_id="event-test",
        decide_day=make_spring_intraday_decider(),
        start_date="Spring 20, Year 1",
        end_date="Spring 21, Year 1",
        observe_interval=0,
    )
    assert result["status"] == "completed"
    assert result["game_date"] == "Spring 21, Year 1"
    assert [c["choice_id"] for c in seen_choices] == ["continue", "response:1"]


def test_cli_auto_spring_compiles_and_resumes_from_journal(tmp_path, monkeypatch, capsys):
    strategy = tmp_path / "strategy.txt"
    strategy.write_text("第一年春1到春2，每种保留一份，至少留100金，不做节日活动。", encoding="utf-8")
    journal = tmp_path / "cli-auto.sqlite"
    calls: list[dict[str, Any]] = []

    class DummySession:
        def __init__(self, *_a, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def initialize(self):
            return None

        async def call_tool(self, *_a, **_kw):
            return {}

    class DummyStdio:
        async def __aenter__(self):
            return (None, None)

        async def __aexit__(self, *_a):
            return False

    async def fake_run_season(call_tool, plan, *, journal_path, run_id, decide_day, mode, end_date, resume_control):
        calls.append({"plan": plan, "run_id": run_id, "mode": mode, "end_date": end_date, "resume_control": resume_control})
        return {
            "status": "completed",
            "game_date": "Spring 2, Year 1",
            "reached_date": "Spring 2, Year 1",
            "days_completed": ["Spring 1, Year 1"],
            "checkpoints": {"spring_2": True, "spring_5": False, "spring_28": False, "summer_1": False},
            "reason": None,
            "operation_id": None,
            "daily_summaries": [],
        }

    monkeypatch.setattr(cli, "stdio_client", lambda _params: DummyStdio())
    monkeypatch.setattr(cli, "ClientSession", DummySession)
    monkeypatch.setattr(cli, "run_season", fake_run_season)

    rc = cli.main(["auto-spring", str(strategy), "--journal", str(journal), "--run-id", "cli-01", "--backend", "fake"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["execution"]["scope"] == "auto_spring"
    assert payload["execution"]["status"] == "completed"
    assert payload["plan"]["end_date"] == "Spring 2, Year 1"
    assert calls[0]["plan"].start_date == "Spring 1, Year 1"
