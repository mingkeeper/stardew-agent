"""A bounded Mountain Lake outing whose success depends on native fish payment."""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import replace

from .host_economy import _context, _inventory, _mapping, _number
from .season.contracts import SeasonPlan
from .season_fishing import (
    _HOMEWARD, _MIN_CAST_ENERGY, _OUTING_ACTION_MINUTES, _OUTING_STOP_REASONS, _ROUTE, _clock_minutes,
    _decide_mountain_fishing_outing, _observed_route, _require_fishing_control, _require_rod_and_capacity,
    _require_verified_catch,
)
from .season_fishing_day import _make_fishing_day_decider
from .season_fishing_settlement import reconcile_fishing_settlement
from .season_fishing_shipping import _SHIP_MINUTES, _has_saleable_catch
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index

_SURPLUS = "fishing_saleable_surplus"
_CAST_LIMIT = "fishing_cast_budget_exhausted"
_WINDOW = "fishing_income_window"
_LIMITS = ("location", "start_at", "return_by", "return_reserve_minutes", "finish_by", "max_casts")
# Planning allowance per connected outdoor map. The native action limits
# and observed-clock checks still apply to every movement, cast and shipment.
_ROUTE_MINUTES = 60
_FINISH_TIME = 2600


def _minutes_clock(minutes: int) -> int:
    return minutes // 60 * 100 + minutes % 60


def _hops_to_lake(map_id: str) -> int:
    if map_id == "Mountain":
        return 0
    return 1 + min(map(_hops_to_lake, _ROUTE[map_id]))


def _hops_home(map_id: str) -> int:
    if map_id == "Farm":
        return 0
    return 1 + max(map(_hops_home, _HOMEWARD[map_id]))


def _derive_income_window(request: Data, state: Data) -> tuple[Data, Data]:
    _require_fishing_control(state)
    _require_rod_and_capacity(state)
    now = _clock_minutes(state.get("game_time"))
    if now is None:
        raise SeasonPaused("fishing_outing_time_unknown")
    first = None if state["map_id"] == "Mountain" else _observed_route(state).arguments["target"]
    outbound = 0 if first is None else 1 + _hops_to_lake(first["map_id"])
    # Leave room for the Town fallback if the shorter Backwoods exit is unavailable later.
    homeward = _hops_home("Mountain")
    reserve = max(request["return_reserve_minutes"] or 0, homeward * _ROUTE_MINUTES)
    finish = request["finish_by"] if request["finish_by"] is not None else _FINISH_TIME
    start = request["start_at"] if request["start_at"] is not None else state["game_time"]
    if now < _clock_minutes(start):
        raise SeasonPaused("fishing_income_window_not_open")
    bedtime = _OUTING_ACTION_MINUTES["travel_to"] + _OUTING_ACTION_MINUTES["move_to"]
    return_limit = _clock_minutes(finish) - bedtime - _SHIP_MINUTES
    if request["return_by"] is not None:
        return_limit = min(return_limit, _clock_minutes(request["return_by"]))
    inventory = _inventory(state["inventory"])
    assert inventory is not None  # Checked above with the rod and slot availability.
    free_slots = inventory.capacity - len(inventory.items)
    energy = state["player"]["energy"]
    time_casts = (return_limit - now - outbound * _ROUTE_MINUTES - reserve) // _OUTING_ACTION_MINUTES["fish_once"]
    usable_casts = min(time_casts, free_slots, int(energy // _MIN_CAST_ENERGY) - 1)
    if request["max_casts"] is not None:
        usable_casts = min(usable_casts, request["max_casts"])
    if usable_casts < 1:
        raise SeasonPaused("fishing_income_window_insufficient")
    settings = {**request, "location": "Mountain", "start_at": start, "return_by": _minutes_clock(return_limit),
                "return_reserve_minutes": reserve, "finish_by": finish, "max_casts": usable_casts}
    basis = {"first_exit": first, "outbound_hops": outbound, "homeward_hops": homeward, "route_minutes_per_hop": _ROUTE_MINUTES,
             "free_slots": free_slots, "energy": energy, "cast_minutes": _OUTING_ACTION_MINUTES["fish_once"],
             "bedtime_and_shipping_minutes": bedtime + _SHIP_MINUTES}
    return settings, basis


def income_window_from_intent(request: Data, intent: Data) -> tuple[Data, Data]:
    saved = intent["metadata"][_WINDOW]
    state = saved["observation"]
    before = intent["evidence"]["before"]
    if (_context(state) != _context(before) or state["map_id"] != before["map_id"]
            or state["seq"] > before["seq"] or _clock_minutes(state["game_time"]) > _clock_minutes(before["game_time"])):
        raise SeasonPaused("fishing_income_window_changed")
    settings, basis = _derive_income_window(request, state)
    if basis != saved["basis"]:
        raise SeasonPaused("fishing_income_window_changed")
    return settings, {"observation_ref": intent["evidence"]["ref"], "game_time": state["game_time"], **basis}


def read_fishing_income_progress(records: Sequence[Data], *, operation_id: str) -> Data:
    """Read one booked outing; use settlement_id to identify the same payment on replay."""
    intents = [(row, settings) for row in records if row["status"] == "intent"
               and (settings := _mapping(_mapping(row.get("metadata")).get("fishing_day"))).get("operation_id") == operation_id
               and "max_casts" in settings]
    scope = ("run_id", "save_id", "farmer_id", "mode")
    result = {"operation_id": operation_id, "status": "pending", "minimum_gold": None,
              "attempted_casts": 0, "verified_catches": 0, "return_reason": None,
              "fish_income": None, "settlement_id": None}
    if not intents:
        return result
    first, settings = intents[0]
    result["minimum_gold"] = minimum = settings.get("minimum_gold")
    if (minimum is not None and not _number(minimum)) or any(any(row.get(key) != first.get(key) for key in scope)
           or any(metadata.get(key) != settings.get(key) for key in settings if key != "phase")
           for row, metadata in intents):
        return {**result, "status": "unknown"}
    casts = [row for row, _ in intents if row["evidence"]["tool"] == "fish_once"]
    result["attempted_casts"] = len(casts)
    result["return_reason"] = next((row["metadata"]["return_reason"] for row, _ in intents
                                    if "return_reason" in row["metadata"]), None)
    if settings.get("ship_surplus") is not True:
        return result
    window = [row for row in records if all(row.get(key) == first.get(key) for key in scope)]
    for row in casts:
        try:
            result["verified_catches"] += _require_verified_catch(row, window)
        except (KeyError, TypeError, ValueError, SeasonPaused):
            continue
    try:
        payment = reconcile_fishing_settlement(window, operation_id=operation_id)
    except (KeyError, TypeError, ValueError, SeasonPaused):
        return {**result, "status": "unknown"}
    if payment is None:
        return result
    income = payment["fish_income"]
    status = "unknown" if income is None else "achieved" if income >= (minimum or 1) else "unmet"
    return {**result, "status": status, "fish_income": income, "settlement_id": payment["settlement_id"],
            "fish_shipped": payment["fish_shipped"]}


def make_fishing_income_decider(
    *, operation_id: str, outing_date: str, ship_surplus: bool, location: str | None = None,
    start_at: int | None = None, return_by: int | None = None, return_reserve_minutes: int | None = None,
    finish_by: int | None = None, max_casts: int | None = None, minimum_gold: int | None = None,
    goal_id: str | None = None,
) -> Decide:
    request = {"operation_id": operation_id, "outing_date": outing_date, "location": location, "start_at": start_at,
               "return_by": return_by, "return_reserve_minutes": return_reserve_minutes, "finish_by": finish_by,
               "max_casts": max_casts, "ship_surplus": ship_surplus, "minimum_gold": minimum_gold, "goal_id": goal_id}
    if all(request[key] is not None for key in _LIMITS):
        return _make_booked_income_decider(**request)
    if (location not in (None, "Mountain") or not operation_id or type(ship_surplus) is not bool
            or any(value is not None and _clock_minutes(value) is None for value in (start_at, return_by, finish_by))
            or any(value is not None and not _number(value) for value in (return_reserve_minutes, max_casts, minimum_gold))):
        raise ValueError("自动鱼款行程需要有效编号和受支持的明示限制")

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        if ship_surplus is not True:
            raise SeasonPaused("fishing_income_shipping_not_authorized")
        first = next((row for row in records if row["status"] == "intent"
                      and _mapping(row["metadata"].get("fishing_day")).get("operation_id") == operation_id), None)
        if first is not None:
            try:
                settings, _ = income_window_from_intent(request, first)
            except (KeyError, TypeError, ValueError) as error:
                raise SeasonPaused("fishing_income_window_changed") from error
            return await _make_booked_income_decider(**settings)(state, plan, records, read)
        if day_index(state["game_date"]) != day_index(outing_date):
            raise SeasonPaused("fishing_day_not_scheduled")
        observation = deepcopy({key: state.get(key) for key in (
            "save_key", "session_id", "control_epoch", "seq", "game_date", "game_time", "map_id", "exits",
            "inventory", "player", "menu", "menu_state", "social", "fishing",
        )})
        settings, basis = _derive_income_window(request, observation)
        action = await _make_booked_income_decider(**settings)(state, plan, records, read)
        return replace(action, metadata={**action.metadata, _WINDOW: {"observation": observation, "basis": basis}}) if action else None

    return decide


def _make_booked_income_decider(
    *, operation_id: str, outing_date: str, location: str, start_at: int, return_by: int,
    return_reserve_minutes: int, finish_by: int, max_casts: int, ship_surplus: bool,
    minimum_gold: int | None = None, goal_id: str | None = None,
) -> Decide:
    """Book a bounded outing and its authorized shipping and overnight settlement.

    Supply HHMM start, return and finish clocks, and a positive cast budget.
    Without an amount target, return on the first verified saleable surplus.
    With an amount target, use the safe work budget and evaluate only after
    settlement. Reuse the same booking, run and journal when resuming.
    """
    start, deadline, finish = map(_clock_minutes, (start_at, return_by, finish_by))
    if (location != "Mountain" or not isinstance(operation_id, str) or not operation_id.strip()
            or start is None or deadline is None or finish is None or not start < deadline <= finish
            or not _number(return_reserve_minutes) or not _number(max_casts) or type(ship_surplus) is not bool
            or minimum_gold is not None and not _number(minimum_gold)):
        raise ValueError("钓鱼收入需要山湖授权、有效时窗、正数竿次和返程留量、明确出货许可及可选的正数金额")
    settings = {"operation_id": operation_id, "outing_date": outing_date, "location": location, "start_at": start_at,
                "return_by": return_by, "return_reserve_minutes": return_reserve_minutes, "finish_by": finish_by,
                "max_casts": max_casts, "ship_surplus": ship_surplus, "minimum_gold": minimum_gold, "goal_id": goal_id}

    async def outing(state: Data, _plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        clock = _clock_minutes(state.get("game_time"))
        if clock is None:
            raise SeasonPaused("fishing_outing_time_unknown")
        if clock < start:
            raise SeasonPaused("fishing_income_window_not_open")

        def stop(frame: Data, _caught: int, casts: int) -> str | None:
            if minimum_gold is None and casts and _has_saleable_catch(frame, records, operation_id):
                return _SURPLUS
            return _CAST_LIMIT if casts >= max_casts else None

        try:
            return await _decide_mountain_fishing_outing(
                state, records, read, operation_id=operation_id, deadline=deadline,
                return_reserve_minutes=return_reserve_minutes, goal_id=goal_id, stop=stop,
            )
        except SeasonPaused as error:
            if (str(error) not in _OUTING_STOP_REASONS | {_SURPLUS, _CAST_LIMIT}
                    or state["map_id"] != "Farm" or not _has_saleable_catch(state, records, operation_id)):
                raise
        return None

    fishing_day = _make_fishing_day_decider(settings, outing, ship_surplus=ship_surplus)

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        if not ship_surplus:
            raise SeasonPaused("fishing_income_shipping_not_authorized")
        action = await fishing_day(state, plan, records, read)
        if action is not None:
            return action
        status = read_fishing_income_progress(records, operation_id=operation_id)["status"]
        if status == "achieved":
            return None
        if status == "unmet":
            raise SeasonPaused("fishing_income_target_unmet")
        raise SeasonPaused("fishing_income_unverified")

    return decide
