"""A bounded Mountain Lake outing whose success depends on native fish payment."""

from collections.abc import Sequence

from .host_economy import _mapping, _number
from .season.contracts import SeasonPlan
from .season_fishing import _OUTING_STOP_REASONS, _clock_minutes, _decide_mountain_fishing_outing, _require_verified_catch
from .season_fishing_day import _make_fishing_day_decider
from .season_fishing_settlement import reconcile_fishing_settlement
from .season_fishing_shipping import _has_saleable_catch
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused

_SURPLUS = "fishing_saleable_surplus"
_CAST_LIMIT = "fishing_cast_budget_exhausted"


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
