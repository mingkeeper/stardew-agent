"""Plan one Egg Festival seed purchase and prove the evening handoff."""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from re import split
from typing import Any

from ..host_economy import (
    _inventory, _mapping, _newer, _number, _purchase_space, _quantity, _rows, plan_purchase, verify_purchase,
)
from ..season_fishing import _clock_minutes, _observed_route
from ..season_loop import COMPLETED_ACTION_STATUSES, CallTool, Data, Decide, PlannedAction, SeasonPaused
from .contracts import SPRING_13, SPRING_13_STRAWBERRY_METRIC, SeasonPlan, date_order
from .festival import _STRAWBERRY_SEED
from .shopping_progress import journal_snapshot

_EVENT = "festival_spring13"
_MARKER = "spring13_festival"
_ROUTE = {"FarmHouse": ("Farm",), "Farm": ("BusStop",), "BusStop": ("Town",), "Town": ("BusStop",)}
_SIDES = ((0, 1), (1, 0), (-1, 0), (0, -1))
_CAPACITY_CLAUSE = "春13：参加彩蛋节，在当晚能播浇的范围内买尽量多的草莓种子，返回农场后当晚全部播种并浇水"


def check_capacity_spending(plan: SeasonPlan, goal_id: str, source_clause: str) -> None:
    clauses = [clause.strip() for clause in split(r"[。；;！？\n]", plan.source_text)
               if any(label in clause for label in ("春13", "春十三", "彩蛋节", "草莓种子"))]
    goals = [goal for goal in plan.goals if any(check.metric == SPRING_13_STRAWBERRY_METRIC for check in goal.success)]
    if (source_clause != _CAPACITY_CLAUSE or clauses != [source_clause] or plan.spring13_festival is not None
            or len(goals) != 1 or goals[0].id != goal_id or goals[0].deadline != SPRING_13
            or len(goals[0].success) != 1 or not goals[0].success[0].matches(True)):
        raise SeasonPaused("festival_capacity_spending_not_authorized")


def _festival(state: Mapping) -> Mapping:
    return _mapping(_mapping(state.get("special")).get("festival"))


def _point(row: Mapping) -> tuple[str, int, int] | None:
    location, x, y = row.get("map_id"), _number(row.get("x")), _number(row.get("y"))
    return (location, x, y) if isinstance(location, str) and location and x is not None and y is not None else None


def _position(state: Mapping) -> tuple[str, int, int] | None:
    special = _mapping(state.get("special"))
    point = _point(_mapping(state.get("player")))
    target = _point(_mapping(_mapping(special.get("position")).get("target")))
    return point if point == target and point and point[0] == state.get("map_id") else None


def _egg(state: Mapping) -> bool:
    event = _festival(state)
    return (event.get("id") == _EVENT and event.get("activity") == "eggFestival"
            and event.get("minigame") is None and _position(state) is not None)


def _travel_ready(state: Mapping) -> bool:
    position = _mapping(_mapping(state.get("special")).get("position"))
    return (not _festival(state) and position.get("ready") is True
            and state.get("menu") is None and not state.get("menu_state"))


def _matched(receipt: Mapping, args: Mapping) -> bool:
    return bool(args.get("operation_id")) and all(
        receipt.get(key) == args.get(key) for key in ("operation_id", "session_id", "control_epoch")
    )


def _steps(state: Mapping, records: Sequence[Data], round_id: str) -> list[Data]:
    if not records:
        return []
    identity = (records[0].get("run_id"), state.get("save_key"), _mapping(state.get("player")).get("farmer_id"),
                state.get("game_date"))
    return [row for row in records
            if _mapping(_mapping(row.get("metadata")).get(_MARKER)).get("round_id") == round_id
            and (row.get("run_id"), row.get("save_id"), row.get("farmer_id"), row.get("game_date")) == identity]


def _phase(rows: Sequence[Data], phase: str) -> Data | None:
    matches = [row for row in rows if row["status"] == "intent" and row["metadata"].get("festival_phase") == phase]
    if len(matches) > 1:
        raise SeasonPaused("festival_duplicate_intent")
    return matches[0] if matches else None


def _result(rows: Sequence[Data], intent: Data) -> tuple[Data, Mapping]:
    matching = [row for row in rows if row["operation_id"] == intent["operation_id"]]
    after = next((row for row in reversed(matching) if row["status"] in COMPLETED_ACTION_STATUSES), None)
    receipt = next((row for row in reversed(matching) if row["status"] == "receipt"), None)
    if after is None or receipt is None:
        raise SeasonPaused("festival_action_unverified")
    return after, _mapping(receipt["evidence"].get("receipt"))


def _entry_rows(state: Mapping, kind: str) -> list[Mapping]:
    return [entry for entry in _rows(_mapping(state.get("special")).get("entries")) or ()
            if entry.get("kind") == kind and entry.get("available") is True
            and isinstance(entry.get("id"), str) and entry["id"]
            and _point(_mapping(entry.get("target"))) is not None
            and entry["target"]["map_id"] == state.get("map_id")]


def _source(state: Mapping, menu: Mapping, kind: str) -> bool:
    source = menu.get("object_id")
    return any(source == entry["id"] for entry in _entry_rows(state, kind))


def _quote(state: Data, settings: Mapping) -> Data | None:
    menu = _mapping(state.get("menu_state"))
    if not _egg(state) or menu.get("kind") != "shop" or not _source(state, menu, "festival_shop"):
        raise SeasonPaused("festival_shop_unverified")
    shop = _mapping(menu.get("shop"))
    wallet = _number(state.get("wallet"))
    entries = _rows(shop.get("entries"))
    inventory = _inventory(state.get("inventory"))
    strawberry = [row for row in entries or () if row.get("item_id") == _STRAWBERRY_SEED and row.get("supported") is True]
    if (wallet is None or _number(shop.get("currency")) != 0 or _number(shop.get("balance")) != wallet
            or _quantity(state.get("inventory"), _STRAWBERRY_SEED) is None or inventory is None or not strawberry
            or any(not _number(row.get("price")) or _number(row.get("quality")) is None
                   or _purchase_space(inventory, _STRAWBERRY_SEED, row["quality"], 999) is None
                   for row in strawberry)):
        raise SeasonPaused("festival_quote_unverified")
    floor = settings["reserve_gold"]
    if settings["budget"] is not None:
        floor = max(floor, wallet - settings["budget"])
    return plan_purchase(state, _STRAWBERRY_SEED, settings["plant_capacity"], stack_limit=999, reserve_gold=floor)


def _purchased(rows: Sequence[Data], intent: Data) -> tuple[int, Mapping]:
    outcome, receipt = _result(rows, intent)
    before, after = journal_snapshot(intent, "before"), journal_snapshot(outcome, "after")
    args = intent["evidence"]["arguments"]
    quote = _quote(dict(before), intent["metadata"][_MARKER])
    reported_before, reported_after = _mapping(receipt.get("before")), _mapping(receipt.get("after"))
    quantity, price = args["quantity"], args["expected_unit_price"]
    old, new = (_quantity(frame.get("inventory"), _STRAWBERRY_SEED) for frame in (before, after))
    if (intent["evidence"]["tool"] != "shop_buy" or outcome["evidence"].get("verified_by") != "observation"
            or not _egg(after) or quote != {key: args[key] for key in ("menu_id", "offer_id", "quantity", "expected_unit_price")}
            or not _matched(receipt, args) or receipt.get("status") != "succeeded" or receipt.get("reason") != "purchased"
            or not verify_purchase(before, after, _STRAWBERRY_SEED, args)
            or reported_before.get("wallet") != before.get("wallet") or reported_before.get("inventory") != old
            or reported_after.get("wallet") != after.get("wallet") or reported_after.get("inventory") != new
            or reported_after.get("quantity") != quantity or reported_after.get("unit_price") != price
            or reported_after.get("total") != quantity * price):
        raise SeasonPaused("festival_purchase_unverified")
    return quantity, after


def _farm_return(state: Mapping, settings: Mapping) -> bool:
    special = _mapping(state.get("special"))
    position = _mapping(special.get("position"))
    time = _clock_minutes(state.get("game_time"))
    return (state.get("game_date") == settings["day"] and _position(state) == _point(settings["return_entry"])
            and "festival" in special and special["festival"] is None and position.get("festival_id") is None
            and position.get("ready") is True and state.get("menu") is None and not state.get("menu_state")
            and time is not None and 22 * 60 <= time <= _clock_minutes(settings["return_by"]))


def spring13_festival_handoff(state: Data, records: list[Data], *, round_id: str) -> Data | None:
    """Verify the actual evening handoff and expose the original purchase ID to farming."""
    rows = _steps(state, records, round_id)
    leaving = _phase(rows, "exit")
    if leaving is None:
        return None
    settings = leaving["metadata"][_MARKER]
    if any(row["metadata"][_MARKER] != settings for row in rows):
        raise SeasonPaused("festival_settings_changed")
    outcome, receipt = _result(rows, leaving)
    before, after = journal_snapshot(leaving, "before"), journal_snapshot(outcome, "after")
    args = leaving["evidence"]["arguments"]
    ticket = _mapping(_mapping(receipt.get("after")).get("position"))
    special_menu = _mapping(_mapping(before.get("special")).get("menu"))
    if (leaving["evidence"]["tool"] != "special_choose" or args.get("option_id") != "confirm"
            or special_menu.get("id") != args.get("menu_id") or not _source(before, special_menu, "festival_exit")
            or not _egg(before) or not _newer(before, after) or not _matched(receipt, args)
            or receipt.get("status") != "succeeded" or receipt.get("reason") != "festival_exited"
            or ticket.get("ready") is not True or ticket.get("festival_id") is not None
            or _point(_mapping(ticket.get("target"))) != _position(after)
            or not _farm_return(after, settings) or not _farm_return(state, settings)):
        raise SeasonPaused("festival_return_unverified")

    buy = _phase(rows, "buy")
    quantity, bought = _purchased(rows, buy) if buy else (0, before)
    expected_wallet, expected_seed = bought.get("wallet"), _quantity(bought.get("inventory"), _STRAWBERRY_SEED)
    if (expected_wallet is None or expected_seed is None or (buy and bought["seq"] >= before["seq"])
            or state.get("wallet") != expected_wallet
            or _quantity(state.get("inventory"), _STRAWBERRY_SEED) != expected_seed):
        raise SeasonPaused("festival_return_stock_changed")
    return {"purchase_operation_id": buy["operation_id"] if buy else None, "quantity": quantity,
            "return_entry": dict(settings["return_entry"]), "returned_at": after["game_time"],
            "return_evidence_ref": outcome["evidence"]["ref"]}


async def _approach(state: Data, read, kind: str) -> tuple[Data, str, Data]:
    position = _position(state)
    if position is None:
        raise SeasonPaused("festival_position_unknown")
    location, x, y = position
    entries = _entry_rows(state, kind)
    original = {entry["id"]: entry["target"] for entry in entries}
    for entry in entries:
        _, tx, ty = _point(entry["target"])
        if abs(tx - x) + abs(ty - y) <= 1:
            return state, "special_open", {"target": entry["target"], "entry_id": entry["id"]}

    pairs = []
    for entry in entries:
        _, tx, ty = _point(entry["target"])
        pairs.extend((entry["id"], (location, tx + dx, ty + dy)) for dx, dy in _SIDES if tx + dx >= 0 and ty + dy >= 0)
    pairs.sort(key=lambda pair: abs(pair[1][1] - x) + abs(pair[1][2] - y))
    targets = list(dict.fromkeys(point for _, point in pairs))[:16]
    if not targets:
        raise SeasonPaused("festival_site_unavailable")
    reply = await read("observe", {"targets": [
        {"map_id": name, "x": tx, "y": ty} for name, tx, ty in targets
    ]})
    fresh = reply.get("observation") if reply.get("ok") is True else None
    if (not isinstance(fresh, dict) or not _newer(state, fresh) or not _egg(fresh) or _position(fresh) != position
            or fresh.get("menu") is not None or fresh.get("menu_state")):
        raise SeasonPaused("festival_approach_changed")
    active = {entry["id"]: entry["target"] for entry in _entry_rows(fresh, kind)}
    safe = {_point(row) for row in _rows(fresh.get("tiles")) or ()
            if row.get("same_frame") is True and row.get("in_bounds") is True and row.get("walkable") is True
            and row.get("kind") not in (None, "unknown", "water", "obstacle")}
    for entry, point in pairs:
        if point in safe and point in targets and active.get(entry) == original[entry]:
            name, tx, ty = point
            return fresh, "move_to", {"target": {"map_id": name, "x": tx, "y": ty}}
    raise SeasonPaused("festival_approach_unverified")


def make_spring13_festival_policy(
    call_tool: CallTool, *, round_id: str, goal_id: str, plant_capacity: int, return_entry: Mapping[str, Any],
    budget: int | None, reserve_gold: int, day: str = SPRING_13, entry_window: tuple[int, int] = (900, 1400),
    return_by: int = 2330, capacity_spending_clause: str | None = None,
) -> tuple[Decide, CallTool, Callable[[Data, list[Data]], Data]]:
    """Use the prepared farm capacity, then hand the verified buy ID back on the same journal."""
    opens, closes = (_clock_minutes(time) for time in entry_window)
    latest_return = _clock_minutes(return_by)
    point = _point(return_entry)
    scheduled = date_order(day)
    if (not round_id or not goal_id or scheduled[1:] != (0, 13)
            or any(_number(value) is None for value in (plant_capacity, reserve_gold))
            or (budget is not None and _number(budget) is None)
            or (budget is None and capacity_spending_clause != _CAPACITY_CLAUSE)
            or not point or point[0] != "Farm" or opens is None or closes is None or opens >= closes
            or latest_return is None or not 22 * 60 <= latest_return < 26 * 60):
        raise ValueError("需要春十三目标、原版返场点、当晚容量及资金和时段边界")
    settings = {"round_id": round_id, "goal_id": goal_id, "day": day, "plant_capacity": plant_capacity,
                "return_entry": {"map_id": point[0], "x": point[1], "y": point[2]}, "budget": budget,
                "reserve_gold": reserve_gold, "return_by": return_by, "entry_window": list(entry_window)}
    if capacity_spending_clause is not None:
        settings["capacity_spending_clause"] = capacity_spending_clause
    latest = planned = None

    def emit(state: Data, tool: str, args: Data, phase: str, **extra) -> PlannedAction:
        nonlocal planned
        planned = (state, tool, args, phase)
        return PlannedAction(goal_id, tool, args, metadata={_MARKER: settings, "festival_phase": phase, **extra})

    def entry_time(state: Data) -> None:
        clock = _clock_minutes(state.get("game_time"))
        if clock is None:
            raise SeasonPaused("festival_entry_time_unknown")
        if state["game_date"] != day or clock >= closes:
            raise SeasonPaused("festival_entry_missed")
        if clock < opens:
            raise SeasonPaused("festival_entry_not_open")

    async def decide(state, plan, records, read):
        if capacity_spending_clause is not None:
            check_capacity_spending(plan, goal_id, capacity_spending_clause)
        goal = next((goal for goal in plan.goals if goal.id == goal_id), None)
        if goal is None:
            raise SeasonPaused("festival_goal_missing")
        if (plan.start_date and scheduled < date_order(plan.start_date)
                or any(scheduled > date_order(limit) for limit in (plan.end_date, goal.deadline) if limit)):
            raise SeasonPaused("festival_goal_outside_dates")
        if state["game_date"] != day:
            raise SeasonPaused("festival_day_not_reached" if date_order(state["game_date"]) < date_order(day)
                               else "festival_entry_missed")
        rows = _steps(state, records, round_id)
        if any(row["metadata"][_MARKER] != settings for row in rows):
            raise SeasonPaused("festival_settings_changed")
        if spring13_festival_handoff(state, records, round_id=round_id) is not None:
            return None
        if plant_capacity == 0:
            raise SeasonPaused("festival_capacity_insufficient")
        if "festival" not in _mapping(state.get("special")) or _position(state) is None:
            raise SeasonPaused("festival_observation_unavailable")
        if not _egg(state):
            if _festival(state) or _phase(rows, "enter") or _phase(rows, "buy"):
                raise SeasonPaused("festival_entry_unverified")
            entry_time(state)
            if not _travel_ready(state):
                raise SeasonPaused("festival_travel_unavailable")
            action = _observed_route(state, _ROUTE, reason="festival_route_unavailable")
            phase = "enter" if action.arguments["target"]["map_id"] == "Town" else "travel"
            return emit(state, action.tool, action.arguments, phase)

        buy = _phase(rows, "buy")
        if buy is not None:
            _purchased(rows, buy)
        closed = _phase(rows, "close")
        menu = _mapping(state.get("menu_state"))
        special_menu = _mapping(_mapping(state.get("special")).get("menu"))
        if _source(state, special_menu, "festival_exit") and closed:
            _result(rows, closed)
            if (not special_menu.get("id") or menu.get("id") != special_menu["id"] or not any(
                    opt.get("id") == "confirm" and opt.get("available") is True
                    for opt in _rows(special_menu.get("options")) or ())):
                raise SeasonPaused("festival_exit_confirmation_unverified")
            return emit(state, "special_choose", {"menu_id": special_menu["id"], "option_id": "confirm"}, "exit")
        if menu:
            if closed or menu.get("kind") != "shop" or not _source(state, menu, "festival_shop"):
                raise SeasonPaused("festival_menu_unverified")
            quote = _quote(state, settings) if not buy else None
            if quote:
                return emit(state, "shop_buy", quote, "buy")
            if menu.get("closable") is not True or not menu.get("id"):
                raise SeasonPaused("festival_shop_close_unverified")
            return emit(state, "special_close", {"menu_id": menu["id"]}, "close")
        if state.get("menu") is not None or buy and not closed:
            raise SeasonPaused("festival_menu_unverified")
        if closed:
            _result(rows, closed)
        fresh, tool, args = await _approach(state, read, "festival_exit" if closed else "festival_shop")
        return emit(fresh, tool, args, "site")

    async def observe_call(tool: str, args: Data):
        nonlocal latest
        response = await call_tool(tool, args)
        payload = response if isinstance(response, dict) else response.structuredContent
        if tool == "observe":
            latest = payload.get("observation") if isinstance(payload, dict) and payload.get("ok") is True else None
        return response, payload

    async def call(tool: str, args: Data):
        nonlocal planned
        if planned is None or tool != planned[1] or any(args.get(key) != value for key, value in planned[2].items()):
            return (await observe_call(tool, args))[0]
        before, _, terms, phase = planned
        planned = None
        if latest is None or not _newer(before, latest):
            raise SeasonPaused("festival_preflight_changed")
        preflight = latest
        if tool == "travel_to":
            entry_time(preflight)
            if (not _travel_ready(preflight)
                    or _observed_route(preflight, _ROUTE, reason="festival_route_unavailable").arguments != terms):
                raise SeasonPaused("festival_route_changed")
        elif tool == "shop_buy" and _quote(preflight, settings) != terms:
            raise SeasonPaused("festival_quote_changed")
        response, raw = await observe_call(tool, args)
        if phase != "enter" or not isinstance(raw, dict) or raw.get("status") != "failed":
            return response
        evidence = _mapping(raw.get("after"))
        route = _rows(raw.get("route")) or ()
        if (not _matched(raw, args) or raw.get("target") != args["target"] or not route
                or route[-1].get("destination") != args["target"]
                or _point(_mapping(raw.get("position"))) is None
                or raw.get("reason") not in {"festival_redirected", "player_busy"}
                or raw.get("reason") == "festival_redirected"
                and (evidence.get("festival_id") != _EVENT or evidence.get("position") != raw.get("position"))):
            return response
        for attempt in range(8):
            _, sample = await observe_call("observe", {})
            fresh = sample.get("observation") if isinstance(sample, dict) and sample.get("ok") is True else None
            if fresh is None or not _newer(preflight, fresh):
                break
            if _egg(fresh):
                # This composite receipt records the verified festival arrival and keeps the native navigation result.
                return {**raw, "status": "succeeded", "reason": "festival_entered",
                        "native_receipt": raw, "festival_observation_seq": fresh["seq"]}
            if _festival(fresh) and _festival(fresh).get("id") != _EVENT:
                break
            if attempt < 7:
                await asyncio.sleep(0.2)
        return response

    def report(result: Data, records: list[Data]) -> Data:
        if result["status"] != "completed" or latest is None:
            return result
        try:
            if any(row["metadata"][_MARKER] != settings for row in _steps(latest, records, round_id)):
                raise SeasonPaused("festival_settings_changed")
            handoff = spring13_festival_handoff(latest, records, round_id=round_id)
            if handoff is None:
                raise SeasonPaused("festival_return_unverified")
        except SeasonPaused as error:
            return {**result, "status": "paused", "reason": str(error)}
        return {**result, **handoff, **({"status": "paused", "reason": "festival_no_purchase"} if not handoff["quantity"] else {})}

    return decide, call, report
