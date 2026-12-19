"""Festival-free cross-day season runner, durable summary, and dynamic replanning context."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from .host_economy import _mapping, _number
from .season.contracts import SeasonPlan, date_order
from .season_fishing import _observed_route
from .season_loop import (
    COMPLETED_ACTION_STATUSES,
    CallTool,
    Data,
    Decide,
    PlannedAction,
    ReadTool,
    SeasonLoop,
    SeasonPaused,
    day_index,
)

DEFAULT_START_DATE = "Spring 1, Year 1"
DEFAULT_END_DATE = "Summer 1, Year 1"
NIGHT_MARKER = "season_runner_night"
RETURN_MARKER = "season_runner_return"
_SEASONS = ("Spring", "Summer", "Fall", "Winter")
_SPRING_FESTIVAL_DATES = frozenset({"Spring 13, Year 1", "Spring 24, Year 1"})
_FORBIDDEN_DAY_TOOLS = frozenset({"farm_sleep", "farm_settle", "exit_to_title"})

_HOME_ROUTES: dict[str, tuple[str, ...]] = {
    "Farm": ("FarmHouse",),
    "BusStop": ("Farm",),
    "Backwoods": ("Farm",),
    "Forest": ("Farm",),
    "Town": ("BusStop",),
    "SeedShop": ("Town",),
    "Beach": ("Town",),
    "Blacksmith": ("Town",),
    "Saloon": ("Town",),
    "JojaMart": ("Town",),
    "CommunityCenter": ("Town",),
    "Hospital": ("Town",),
    "ArchaeologyHouse": ("Town",),
    "Mountain": ("Backwoods", "Town"),
    "Mine": ("Mountain",),
    "WizardHouse": ("Forest",),
    "AnimalShop": ("Forest",),
    "ScienceHouse": ("Mountain",),
    "FishShop": ("Beach",),
}


def date_from_index(index: int) -> str:
    """Inverse of day_index() using the game observation date format."""
    if type(index) is not int or index < 1:
        raise ValueError(f"无效的游戏日序号：{index!r}")
    zero = index - 1
    year = zero // 112 + 1
    rem = zero % 112
    season = _SEASONS[rem // 28]
    day = rem % 28 + 1
    return f"{season} {day}, Year {year}"


def _weather_raining(state: Mapping[str, Any]) -> bool | None:
    weather = state.get("weather")
    if isinstance(weather, Mapping) and isinstance(weather.get("is_raining"), bool):
        return weather["is_raining"]
    if isinstance(weather, str):
        lowered = weather.lower()
        if lowered in {"rain", "raining", "storm", "green_rain"}:
            return True
        if lowered in {"sun", "sunny", "clear", "wind", "snow"}:
            return False
    progression = _mapping(_mapping(state.get("social")).get("progression"))
    raining = progression.get("community_center_town_raining")
    return raining if isinstance(raining, bool) else None


def _scoped_records(state: Mapping[str, Any], records: Sequence[Data]) -> list[Data]:
    if not records:
        return []
    identity = (records[0].get("run_id"), state.get("save_key"), _mapping(state.get("player")).get("farmer_id"))
    return [row for row in records if (row.get("run_id"), row.get("save_id"), row.get("farmer_id")) == identity]


def _day_checkpoint(state: Data, records: Sequence[Data], marker: str) -> Data | None:
    date = state["game_date"]
    for row in reversed(_scoped_records(state, records)):
        if row["game_date"] == date and row["status"] in COMPLETED_ACTION_STATUSES and _mapping(row.get("metadata")).get(marker):
            return row
    return None


def _has_day_progress(state: Data, records: Sequence[Data]) -> bool:
    date = state["game_date"]
    for row in reversed(_scoped_records(state, records)):
        if row["game_date"] != date or row["status"] not in COMPLETED_ACTION_STATUSES:
            continue
        if _mapping(row.get("evidence")).get("tool") not in {"farm_sleep", "farm_settle"}:
            return True
    return False


async def _shipping_details(state: Data, read: ReadTool) -> Data:
    details = await read("farm_details", {"section": "shipping"})
    expected_day = day_index(state["game_date"]) - 1
    if (details.get("section") != "shipping" or details.get("map_id") != state["map_id"]
            or _number(details.get("day")) != expected_day):
        raise SeasonPaused("season_shipping_unverified")
    return details


def _prior_night_date(state: Data, night: Data | None) -> str:
    today = day_index(state["game_date"])
    if night is not None:
        if (night["evidence"].get("tool") not in {"farm_sleep", "menu_choose", "menu_close"}
                or night["evidence"].get("verified_by") != "observation"
                or day_index(night["metadata"][NIGHT_MARKER]) + 1 != today):
            raise SeasonPaused("season_settlement_unverified")
        return night["metadata"][NIGHT_MARKER]
    if today > 1:
        return date_from_index(today - 1)
    raise SeasonPaused("season_settlement_unverified")


def _plan_level_up(state: Data, night: Data | None) -> PlannedAction:
    prior_night = _prior_night_date(state, night)
    menu_state = _mapping(state.get("menu_state"))
    menu_id = menu_state.get("id")
    if not isinstance(menu_id, str) or not menu_id:
        raise SeasonPaused("menu_not_ready")
    options = [row for row in (menu_state.get("options") or ()) if isinstance(row, Mapping)]
    preferred = (
        next((row for row in options if row.get("id") == "continue"), None)
        or next((row for row in options if row.get("id") == "profession:0"), None)
        or (options[0] if options else None)
    )
    if preferred is not None:
        if preferred.get("available") is not True:
            raise SeasonPaused("menu_not_ready")
        choice_id = str(preferred["id"])
        return PlannedAction(
            None,
            "menu_choose",
            {"menu_id": menu_id, "option_id": choice_id},
            metadata={NIGHT_MARKER: prior_night, "level_up_choice": choice_id},
        )
    if menu_state.get("closable") is True:
        return PlannedAction(
            None,
            "menu_close",
            {"menu_id": menu_id},
            metadata={NIGHT_MARKER: prior_night, "level_up_choice": "close"},
        )
    raise SeasonPaused("season_level_up_menu_unsupported")


async def _plan_morning_settlement(state: Data, read: ReadTool, night: Data | None) -> PlannedAction:
    if state["map_id"] != "FarmHouse":
        raise SeasonPaused("season_settlement_unverified")
    prior_night = _prior_night_date(state, night)

    shipping = await _shipping_details(state, read)
    data = _mapping(shipping.get("data"))
    menu_id = shipping.get("menu_id")
    if (not menu_id or _mapping(state.get("menu_state")).get("id") != menu_id
            or data.get("pending_settlement") is not True):
        raise SeasonPaused("season_settlement_unverified")
    if data.get("settlement_ready") is not True:
        raise SeasonPaused("settlement_not_ready")
    metadata: Data = {NIGHT_MARKER: prior_night}
    if _number(data.get("shipping_income")) is not None:
        metadata["shipping_income"] = data["shipping_income"]
    if isinstance(data.get("settlement_items"), list):
        metadata["settlement_items"] = data["settlement_items"]
    return PlannedAction(None, "farm_settle", {"day": shipping["day"], "menu_id": menu_id}, metadata=metadata)


async def _plan_bedtime(state: Data, read: ReadTool) -> PlannedAction:
    if state["map_id"] != "FarmHouse":
        action = _observed_route(state, _HOME_ROUTES, reason="season_return_home_unavailable")
        return replace(action, metadata={**action.metadata, RETURN_MARKER: state["game_date"]})
    shipping = await _shipping_details(state, read)
    data = _mapping(shipping.get("data"))
    bed = _mapping(data.get("bed"))
    if (bed.get("map_id") != "FarmHouse" or any(_number(bed.get(axis)) is None for axis in ("x", "y"))
            or data.get("pending_settlement") is not False or shipping.get("menu_id") is not None):
        raise SeasonPaused("season_bed_unverified")
    return PlannedAction(None, "farm_sleep", {"target": dict(bed), "day": shipping["day"]},
                         metadata={NIGHT_MARKER: state["game_date"]})


def day_replan_context(state: Data, plan: SeasonPlan, records: Sequence[Data]) -> Data:
    """Build a structured daily replanning snapshot from live state and durable journal."""
    date = state["game_date"]
    year, season_idx, day_num = date_order(date)
    player = _mapping(state.get("player"))
    inventory = _mapping(state.get("inventory"))
    items = inventory.get("items") if isinstance(inventory.get("items"), list) else []
    capacity = _number(inventory.get("capacity"))
    used_slots = len(items)
    free_slots = max(0, capacity - used_slots) if capacity is not None else None
    energy = player.get("energy")
    max_energy = player.get("max_energy")
    wallet = _number(state.get("wallet"))
    game_time = _number(state.get("game_time"))
    raining = _weather_raining(state)
    festival_day = date in _SPRING_FESTIVAL_DATES

    summary = season_journal_summary(records)
    last_income = None
    for row in reversed(summary["daily_summaries"]):
        if row["settled_income"] is not None:
            last_income = row["settled_income"]
            break

    today_summary = next((row for row in summary["daily_summaries"] if row["game_date"] == date), None)
    signals: list[str] = []
    if raining is True:
        signals.append("rain_skip_watering")
    if isinstance(energy, (int, float)) and energy <= 30:
        signals.append("low_stamina")
    if game_time is not None and game_time >= 2200:
        signals.append("late_hour_return")
    if free_slots is not None and free_slots <= 1:
        signals.append("inventory_low_space")
    if festival_day:
        signals.append("festival_day_normal_work")
    if season_idx == 0 and day_num >= 24:
        signals.append("season_closing_no_slow_seeds")

    return {
        "game_date": date,
        "year": year,
        "season": _SEASONS[season_idx],
        "day_of_season": day_num,
        "days_remaining_in_season": 28 - day_num,
        "game_time": game_time,
        "is_raining": raining,
        "is_festival_day": festival_day,
        "festival_mode": "normal_farm_day" if festival_day else None,
        "wallet": wallet,
        "energy": energy,
        "max_energy": max_energy,
        "watering_can_water": _number(player.get("watering_can_water")),
        "inventory_used": used_slots,
        "inventory_capacity": capacity,
        "inventory_free_slots": free_slots,
        "days_completed": summary["days_completed"],
        "last_settlement_income": last_income,
        "today_actions": today_summary["actions_count"] if today_summary else 0,
        "today_shipped": today_summary["shipped_items"] if today_summary else [],
        "today_purchased": today_summary["purchased_items"] if today_summary else [],
        "plan_end_date": plan.end_date,
        "replan_signals": signals,
    }


def make_season_decider(
    decide_day: Decide,
    *,
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    settle_final_morning: bool = True,
) -> Decide:
    """Wrap an intraday policy with festival-free cross-day sleep and settlement.

    - Active days: start_date <= game_date < end_date (festival days are treated
      as ordinary farm work + normal sleep; no festival attendance).
    - Morning ShippingMenu is settled and verified before calling decide_day.
    - When decide_day returns None, the wrapper routes home to FarmHouse and sleeps.
    - Reaching end_date (e.g. Summer 1, Year 1) settles the final morning (if
      settle_final_morning=True) and returns None so SeasonLoop completes cleanly.
    """
    start_idx = day_index(start_date)
    end_idx = day_index(end_date)
    if start_idx > end_idx:
        raise ValueError("跨日范围无效：start_date 不能晚于 end_date")

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        today = day_index(state["game_date"])
        if today < start_idx or today > end_idx:
            raise SeasonPaused("season_date_outside_range")

        night = _day_checkpoint(state, records, NIGHT_MARKER)
        if state.get("menu") == "SaveGameMenu":
            raise SeasonPaused("settlement_not_ready")
        if state.get("menu") == "LevelUpMenu":
            if today == end_idx and not settle_final_morning:
                return None
            return _plan_level_up(state, night)
        if state.get("menu") == "ShippingMenu":
            if today == end_idx and not settle_final_morning:
                return None
            return await _plan_morning_settlement(state, read, night)

        if night is not None and _mapping(night.get("evidence")).get("tool") == "farm_sleep":
            after_sleep = _mapping(_mapping(night.get("evidence")).get("after"))
            if (night["evidence"].get("verified_by") != "observation"
                    or day_index(night["metadata"][NIGHT_MARKER]) + 1 != today
                    or after_sleep.get("map_id") != "FarmHouse"
                    or after_sleep.get("menu") == "ShippingMenu"):
                raise SeasonPaused("season_settlement_unverified")
            if state["map_id"] == "FarmHouse" and not _has_day_progress(state, records):
                shipping = await _shipping_details(state, read)
                data = _mapping(shipping.get("data"))
                if data.get("pending_settlement") is True:
                    raise SeasonPaused("settlement_not_ready")
                if data.get("pending_settlement") is not False or shipping.get("menu_id") is not None:
                    raise SeasonPaused("season_settlement_unverified")

        if today == end_idx:
            if settle_final_morning and state.get("menu") is not None:
                raise SeasonPaused("season_menu_open")
            return None

        returning = _day_checkpoint(state, records, RETURN_MARKER)
        if returning is None:
            action = await decide_day(state, plan, records, read)
            if action is not None:
                if action.tool in _FORBIDDEN_DAY_TOOLS:
                    raise SeasonPaused("season_unexpected_day_action")
                return action
        elif (_mapping(returning.get("evidence")).get("tool") != "travel_to"
              or _mapping(returning.get("evidence")).get("verified_by") != "observation"
              or _mapping(_mapping(returning.get("evidence")).get("after")).get("map_id") != state["map_id"]):
            raise SeasonPaused("season_return_home_unverified")

        if state.get("menu") is not None or state.get("menu_state"):
            raise SeasonPaused("season_menu_open")
        return await _plan_bedtime(state, read)

    return decide


def season_journal_summary(records: Sequence[Data]) -> Data:
    """Derive reached date, completed days, checkpoints, and daily summaries from SeasonLoop records."""
    if not records:
        return {
            "reached_date": None,
            "days_completed": [],
            "checkpoints": {"spring_2": False, "spring_5": False, "spring_28": False, "summer_1": False},
            "daily_summaries": [],
        }

    intents = {
        row["operation_id"]: row
        for row in records
        if row.get("status") == "intent" and row.get("operation_id")
    }
    receipts = {
        row["operation_id"]: _mapping(_mapping(row.get("evidence")).get("receipt"))
        for row in records
        if row.get("status") == "receipt" and row.get("operation_id")
    }

    by_day: dict[str, Data] = {}
    reached_idx = 0
    reached_date: str | None = None
    clean_reached_idx = 0
    completed_days: list[str] = []

    def ensure_day(date: str, snap: Mapping[str, Any]) -> Data:
        entry = by_day.get(date)
        if entry is None:
            player = _mapping(snap.get("player"))
            entry = {
                "game_date": date,
                "opening_wallet": _number(snap.get("wallet")),
                "closing_wallet": _number(snap.get("wallet")),
                "opening_energy": player.get("energy"),
                "closing_energy": player.get("energy"),
                "weather_raining": _weather_raining(snap),
                "is_festival_day": date in _SPRING_FESTIVAL_DATES,
                "actions_count": 0,
                "tools": Counter(),
                "shipped_items": [],
                "purchased_items": [],
                "replan_events": [],
                "sleep_operation_id": None,
                "settle_operation_id": None,
                "settled_income": None,
            }
            by_day[date] = entry
        else:
            wallet = _number(snap.get("wallet"))
            if wallet is not None:
                if entry["opening_wallet"] is None:
                    entry["opening_wallet"] = wallet
                entry["closing_wallet"] = wallet
            energy = _mapping(snap.get("player")).get("energy")
            if isinstance(energy, (int, float)):
                if entry["opening_energy"] is None:
                    entry["opening_energy"] = energy
                entry["closing_energy"] = energy
            raining = _weather_raining(snap)
            if raining is not None:
                entry["weather_raining"] = raining
        return entry

    for row in records:
        status = row.get("status")
        if status not in COMPLETED_ACTION_STATUSES | {"started", "resumed", "completed"}:
            continue
        evidence = _mapping(row.get("evidence"))
        after = _mapping(evidence.get("after"))
        date = after.get("game_date") or row.get("game_date")
        if not isinstance(date, str):
            continue
        try:
            idx = day_index(date)
        except SeasonPaused:
            continue
        if idx > reached_idx:
            reached_idx = idx
            reached_date = date
        if after.get("menu") != "ShippingMenu" and idx > clean_reached_idx:
            clean_reached_idx = idx

        day_entry = ensure_day(date, after)
        if status not in COMPLETED_ACTION_STATUSES:
            continue

        tool = evidence.get("tool")
        op_id = row.get("operation_id")
        intent = intents.get(op_id) if op_id else None
        intent_args = _mapping(_mapping(intent.get("evidence")).get("arguments")) if intent else {}
        metadata = _mapping(row.get("metadata"))

        if tool == "farm_sleep":
            sleep_night = metadata.get(NIGHT_MARKER) or (intent.get("game_date") if intent else None)
            if isinstance(sleep_night, str):
                night_before = _mapping(_mapping(intent.get("evidence")).get("before")) if intent else {}
                night_entry = ensure_day(sleep_night, night_before)
                night_entry["sleep_operation_id"] = op_id
                night_entry["actions_count"] += 1
                night_entry["tools"]["farm_sleep"] += 1
                if sleep_night not in completed_days:
                    completed_days.append(sleep_night)
            continue

        if isinstance(tool, str):
            day_entry["actions_count"] += 1
            day_entry["tools"][tool] += 1

        if "replan" in metadata:
            day_entry["replan_events"].append({
                "operation_id": op_id,
                "tool": tool,
                "replan": metadata["replan"],
            })

        if tool == "farm_settle":
            day_entry["settle_operation_id"] = op_id
            income = _number(metadata.get("shipping_income"))
            if income is None and intent is not None:
                before_wallet = _number(_mapping(_mapping(intent.get("evidence")).get("before")).get("wallet"))
                after_wallet = _number(after.get("wallet"))
                if before_wallet is not None and after_wallet is not None and after_wallet >= before_wallet:
                    income = after_wallet - before_wallet
            if income is not None:
                day_entry["settled_income"] = income
        elif tool == "farm_ship" and intent_args:
            day_entry["shipped_items"].append({
                "operation_id": op_id,
                "item_id": intent_args.get("item_id"),
                "quality": intent_args.get("quality"),
                "quantity": intent_args.get("quantity"),
            })
        elif tool == "shop_buy" and intent_args:
            receipt = receipts.get(op_id, {})
            after_receipt = _mapping(receipt.get("after"))
            unit_price = _number(intent_args.get("expected_unit_price"))
            qty = _number(intent_args.get("quantity"))
            day_entry["purchased_items"].append({
                "operation_id": op_id,
                "offer_id": intent_args.get("offer_id"),
                "quantity": qty,
                "unit_price": unit_price,
                "total": _number(after_receipt.get("total"))
                if _number(after_receipt.get("total")) is not None
                else (qty * unit_price if qty is not None and unit_price is not None else None),
            })

    ordered_summaries = []
    for date in sorted(by_day, key=day_index):
        entry = by_day[date]
        ordered_summaries.append({**entry, "tools": dict(entry["tools"])})

    completed_days.sort(key=day_index)
    return {
        "reached_date": reached_date,
        "days_completed": completed_days,
        "checkpoints": {
            "spring_2": clean_reached_idx >= day_index("Spring 2, Year 1"),
            "spring_5": clean_reached_idx >= day_index("Spring 5, Year 1"),
            "spring_28": clean_reached_idx >= day_index("Spring 28, Year 1"),
            "summer_1": clean_reached_idx >= day_index("Summer 1, Year 1"),
        },
        "daily_summaries": ordered_summaries,
    }


async def run_season(
    call_tool: CallTool,
    plan: SeasonPlan | Mapping[str, Any] | None = None,
    *,
    journal_path: Path,
    run_id: str,
    decide_day: Decide,
    mode: Literal["live", "synthetic"] = "synthetic",
    start_date: str | None = None,
    end_date: str | None = None,
    settle_final_morning: bool = True,
    resume_control: bool = False,
    observe_interval: float = 0.5,
    max_actions_per_day: int = 256,
) -> Data:
    """Run a compiled SeasonPlan across days with durable SQLite recovery and summary."""
    probe = SeasonLoop(call_tool, journal_path, run_id=run_id, mode=mode, observe_interval=observe_interval)
    existing = probe.records()
    if plan is None:
        if not existing:
            raise ValueError("恢复需要已有运行日志，首次运行请传入 SeasonPlan")
        resolved_plan = SeasonPlan.model_validate(existing[0]["evidence"]["goals"])
    else:
        resolved_plan = plan if isinstance(plan, SeasonPlan) else SeasonPlan.model_validate(plan)

    effective_start = start_date or resolved_plan.start_date or DEFAULT_START_DATE
    effective_end = end_date or resolved_plan.end_date or DEFAULT_END_DATE
    decider = make_season_decider(
        decide_day,
        start_date=effective_start,
        end_date=effective_end,
        settle_final_morning=settle_final_morning,
    )
    loop = SeasonLoop(
        call_tool,
        journal_path,
        run_id=run_id,
        mode=mode,
        decide=decider,
        observe_interval=observe_interval,
        max_actions_per_day=max_actions_per_day,
    )
    execution = await loop.run(resolved_plan, resume_control=resume_control)
    summary = season_journal_summary(loop.records())
    return {
        "status": execution["status"],
        "game_date": execution.get("game_date"),
        "reached_date": summary["reached_date"],
        "days_completed": summary["days_completed"],
        "checkpoints": summary["checkpoints"],
        "reason": execution.get("reason"),
        "operation_id": execution.get("operation_id"),
        "daily_summaries": summary["daily_summaries"],
    }
