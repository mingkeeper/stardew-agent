"""Isolated live cross-day acceptance harness for season_runner.run_season."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from stardew_agent.contracts import TileRef
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import (
    COMPLETED_ACTION_STATUSES,
    PlannedAction,
    SeasonPaused,
    day_index,
    quantity,
    ref,
    tile_at,
)
from stardew_agent.season_runner import day_replan_context, run_season

from .test_navigation import _client, anyio_backend

pytestmark = [pytest.mark.live, pytest.mark.anyio]

SEED = "(O)472"
PARSNIP = "(O)24"
DEFAULT_PLOT_COUNT = 15


def _distance(left: dict[str, Any], right: dict[str, Any]) -> int:
    return abs(left["x"] - right["x"]) + abs(left["y"] - right["y"])


def _tillable(tile: dict[str, Any]) -> bool:
    return (
        tile.get("tillable") is True
        and tile.get("has_hoe_dirt") is False
        and tile.get("walkable") is True
        and tile.get("kind") != "obstacle"
        and not tile.get("obstacle")
    )


async def _find_tile(read, targets: list[dict[str, Any]], predicate) -> dict[str, Any] | None:
    for idx in range(0, len(targets), 16):
        batch = targets[idx : idx + 16]
        sample = (await read("observe", {"targets": batch}))["observation"]
        scoped = {ref(tile): tile for tile in sample["tiles"] if tile.get("same_frame") is True}
        for target in batch:
            tile = scoped.get(ref(target), {})
            if predicate(tile):
                return tile
    return None


async def _find_tillable(read, state: dict[str, Any], blocked: set[tuple[str, TileRef]]) -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []
    cursor = None
    for _ in range(32):
        args = {"page_size": 256, **({"cursor": cursor} if cursor else {})}
        page = await read("farm_snapshot", args)
        candidates.extend(
            ref(tile).to_dict()
            for tile in page["tiles"]
            if tile.get("map_id") == "Farm"
            and tile.get("tillable") is True
            and ("farm_till", ref(tile)) not in blocked
        )
        cursor = page.get("next_cursor")
        if not cursor:
            break
    candidates.sort(key=lambda tile: _distance(tile, state["player"]))
    return await _find_tile(read, candidates, _tillable)


async def _find_water_source(read, state: dict[str, Any], blocked: set[tuple[str, TileRef]]) -> dict[str, Any] | None:
    origin = state["player"]
    probes = [
        TileRef("Farm", x, y).to_dict()
        for y in range(0, 65, 2)
        for x in range(0, 80, 2)
        if ("farm_fill", TileRef("Farm", x, y)) not in blocked
    ]
    probes.sort(key=lambda tile: _distance(tile, origin))
    return await _find_tile(read, probes, lambda tile: tile.get("water_source") is True)


def _planted_plots(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    done = {row["operation_id"] for row in records if row["status"] in COMPLETED_ACTION_STATUSES}
    seen: set[TileRef] = set()
    plots: list[dict[str, Any]] = []
    for row in records:
        if row["status"] != "intent" or row["operation_id"] not in done:
            continue
        if row["evidence"].get("tool") != "farm_plant":
            continue
        target = row["evidence"]["arguments"]["target"]
        key = ref(target)
        if key not in seen:
            seen.add(key)
            plots.append(target)
    return plots


async def _farm_crop_tiles(read, state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    mature: list[dict[str, Any]] = []
    dry: list[dict[str, Any]] = []
    cursor = None
    for _ in range(32):
        args = {"page_size": 256, **({"cursor": cursor} if cursor else {})}
        page = await read("farm_snapshot", args)
        for tile in page["tiles"]:
            if tile.get("map_id") != "Farm":
                continue
            target = ref(tile).to_dict()
            if tile.get("mature") is True:
                mature.append(target)
            elif tile.get("needs_water") is True:
                dry.append(target)
        cursor = page.get("next_cursor")
        if not cursor:
            break
    origin = state["player"]
    mature.sort(key=lambda tile: _distance(tile, origin))
    dry.sort(key=lambda tile: _distance(tile, origin))
    return mature, dry


def _make_live_farm_decider(*, plot_count: int = DEFAULT_PLOT_COUNT, ship_harvest: bool = True):
    async def decide_day(state: dict[str, Any], plan: SeasonPlan, records: list[dict[str, Any]], read):
        ctx = day_replan_context(state, plan, records)
        date = state["game_date"]
        menu = state.get("menu_state") or {}
        if menu:
            proceed = next(
                (opt for opt in menu.get("options", []) if opt.get("id") == "continue" and opt.get("available") is True),
                None,
            )
            if menu.get("kind") == "dialogue" and proceed:
                return PlannedAction(None, "menu_choose", {"menu_id": menu["id"], "option_id": proceed["id"]})
            if menu.get("closable") is True:
                return PlannedAction(None, "menu_close", {"menu_id": menu["id"]})
            if menu.get("kind") == "dialogue":
                raise SeasonPaused("menu_not_ready")
            raise SeasonPaused(f"live_unhandled_menu:{state.get('menu')}")

        event_state = (state.get("social") or {}).get("event_state") or {}
        if event_state.get("active") is True:
            options = event_state.get("options") or []
            page_id = event_state.get("page_id")
            chosen = next((opt for opt in options if opt.get("available") is True), None)
            if page_id and chosen:
                return PlannedAction(None, "event_choose", {"page_id": page_id, "choice_id": chosen["id"]})
            raise SeasonPaused("live_event_active")

        # Day 1: claim starter gift in FarmHouse first.
        if date == "Spring 1, Year 1" and state["map_id"] == "FarmHouse":
            gift = next(
                (row for row in state.get("interactions") or () if row.get("kind") == "starter_gift" and row.get("available") is True),
                None,
            )
            if gift is not None:
                return PlannedAction(None, "interact", {"object_id": gift["id"], "target": gift["target"]})

        # Leave FarmHouse to Farm once per day if we haven't already worked on Farm today.
        if state["map_id"] == "FarmHouse":
            visited_farm = any(
                row["status"] in COMPLETED_ACTION_STATUSES
                and row["game_date"] == date
                and row["evidence"].get("tool") == "travel_to"
                and (row["evidence"].get("after") or {}).get("map_id") == "Farm"
                for row in records
            )
            if not visited_farm:
                exit_to_farm = next(
                    (row["destination"] for row in state.get("exits") or ()
                     if row.get("available") is True and row["destination"]["map_id"] == "Farm"),
                    None,
                )
                if exit_to_farm is None:
                    raise SeasonPaused("missing_exit_to_Farm")
                return PlannedAction(None, "travel_to", {"target": exit_to_farm})
            return None

        if state["map_id"] != "Farm":
            return None

        if ctx["game_time"] is not None and ctx["game_time"] >= 2200:
            return None
        if isinstance(ctx["energy"], (int, float)) and ctx["energy"] <= 12:
            return None

        blocked = {
            (row["evidence"]["tool"], ref(row["evidence"]["target"]))
            for row in records
            if row["status"] == "blocked" and row["game_date"] == date
        }

        mature_tiles, dry_tiles = await _farm_crop_tiles(read, state)
        # 1) Harvest mature crops first.
        if mature_tiles:
            target = mature_tiles[0]
            return PlannedAction(None, "farm_harvest", {"target": target}, metadata={"harvest_item_id": PARSNIP})

        # 2) Water dry growing crops if not raining.
        if dry_tiles and ctx["is_raining"] is not True:
            if state["player"].get("watering_can_water") == 0:
                source = await _find_water_source(read, state, blocked)
                if source is None:
                    raise SeasonPaused("water_source_not_observed")
                return PlannedAction(None, "farm_fill", {"target": ref(source).to_dict()})
            return PlannedAction(None, "farm_water", {"target": dry_tiles[0]})

        # 3) On Spring 1 (or while seeds remain and plot_count not reached), till & plant & water.
        planted = _planted_plots(records)
        seeds_left = quantity(state["inventory"]["items"], SEED) or 0
        if seeds_left > 0 and len(planted) < plot_count:
            tiles = [t for t in state["tiles"] if t.get("in_bounds") is True and t.get("same_frame") is True]
            empty_tilled = [t for t in tiles if t.get("has_hoe_dirt") is True and not t.get("crop")]
            if empty_tilled:
                return PlannedAction(None, "farm_plant", {"target": ref(empty_tilled[0]).to_dict(), "seed_id": SEED})
            tillable = next((t for t in tiles if _tillable(t) and ("farm_till", ref(t)) not in blocked), None)
            if tillable is None:
                tillable = await _find_tillable(read, state, blocked)
            if tillable is None:
                raise SeasonPaused("no_tillable_plot")
            return PlannedAction(None, "farm_till", {"target": ref(tillable).to_dict()})

        # 4) Ship harvested parsnips (keeping 1 in bag) to exercise real overnight ShippingMenu settlement.
        if ship_harvest:
            parsnip_stacks = [
                row for row in state["inventory"]["items"]
                if row.get("item_id") == PARSNIP and (row.get("quantity") or 0) > 0
            ]
            total_parsnips = sum(row["quantity"] for row in parsnip_stacks)
            if total_parsnips > 1:
                stack = parsnip_stacks[0]
                ship_qty = min(stack["quantity"], total_parsnips - 1)
                details = await read("farm_details", {"section": "shipping"})
                bin_target = details["data"]["shipping_bin"]
                already = sum(
                    row["quantity"]
                    for row in details["data"].get("items", ())
                    if row.get("item_id") == PARSNIP and row.get("quality") == stack["quality"]
                )
                return PlannedAction(
                    None,
                    "farm_ship",
                    {
                        "target": bin_target,
                        "day": details["day"],
                        "expected_shipped": already,
                        "item_id": PARSNIP,
                        "quality": stack["quality"],
                        "source_slot": stack["slot"],
                        "quantity": ship_qty,
                    },
                    metadata={"replan": {"reason": "ship_harvest_surplus"}},
                )

        return None

    return decide_day


async def test_live_season_runner_cross_day(tmp_path):
    target_end = os.environ.get("STARDEW_SEASON_LIVE_END")
    if not target_end:
        pytest.skip("仅在独立隔离测试档和独立端口就绪后设置 STARDEW_SEASON_LIVE_END（如 'Spring 2, Year 1'）")
    port = os.environ.get("STARDEW_BRIDGE_PORT")
    if not port or port == "18765":
        pytest.skip("必须使用独立回环端口 STARDEW_BRIDGE_PORT，禁止使用默认端口")

    plot_count = int(os.environ.get("STARDEW_SEASON_LIVE_PLOTS", str(DEFAULT_PLOT_COUNT)))
    journal = Path(os.environ.get("STARDEW_SEASON_LIVE_JOURNAL", str(tmp_path / "live-season.sqlite")))
    run_id = os.environ.get("STARDEW_SEASON_LIVE_RUN_ID", "live-season-01")
    owner = os.environ.get("STARDEW_MCP_CONTROL_OWNER")
    env = {"STARDEW_BRIDGE_RADIUS": "6"}
    if owner:
        env["STARDEW_MCP_CONTROL_OWNER"] = owner

    plan = SeasonPlan.model_validate({
        "source_text": f"隔离实机验证：从春 1 自动经营到 {target_end}，按天气、库存、体力重排并正常睡眠结算。",
        "start_date": "Spring 1, Year 1",
        "end_date": target_end,
        "constraints": ["不透支", "节日按普通农场日执行并正常睡眠"],
        "unrecognized": [],
        "goals": [
            {
                "id": "live_cross_day_reach",
                "deadline": target_end,
                "priority": 1,
                "prerequisites": [],
                "alternatives": [],
                "success": [{"metric": "unsupported_live_cross_day", "operator": "eq", "value": True}],
            }
        ],
    })
    decide_day = _make_live_farm_decider(plot_count=plot_count)

    async with _client(env) as client:
        doctor = (await client.call_tool("doctor", {})).structuredContent
        first_obs = (await client.call_tool("observe", {})).structuredContent
        result = await run_season(
            client.call_tool,
            plan,
            journal_path=journal,
            run_id=run_id,
            decide_day=decide_day,
            mode="live",
            end_date=target_end,
            resume_control=os.environ.get("STARDEW_SEASON_LIVE_RESUME") == "1",
            observe_interval=0.5,
            max_actions_per_day=128,
        )

    report = {
        "doctor_status": doctor.get("status"),
        "bridge_build": (first_obs.get("capabilities") or {}).get("bridge_build"),
        "save_key": (first_obs.get("observation") or {}).get("save_key"),
        "farmer_id": ((first_obs.get("observation") or {}).get("player") or {}).get("farmer_id"),
        "target_end": target_end,
        "journal": str(journal),
        "result": result,
    }
    report_path = os.environ.get("STARDEW_SEASON_LIVE_REPORT")
    if report_path:
        Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    assert result["status"] == "completed", report
    assert result["game_date"] == target_end, report
