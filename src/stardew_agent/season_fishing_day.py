"""Compose one caller-scheduled fishing outing, shipping and overnight settlement."""

from dataclasses import replace

from .host_economy import _mapping, _number
from .season.contracts import SeasonPlan
from .season_fishing import _OUTING_ACTION_MINUTES, _clock_minutes, decide_mountain_fishing_outing
from .season_fishing_settlement import plan_fishing_settlement
from .season_fishing_shipping import _SHIP_MINUTES, plan_fishing_shipping
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index


def make_fishing_day_decider(
    *, operation_id: str, outing_date: str, target_catches: int, return_by: int,
    return_reserve_minutes: int, finish_by: int, goal_id: str | None = None, ship_surplus: bool = True,
) -> Decide:
    """Make a SeasonLoop policy for one game day and its resulting settlement.

    Use a unique operation_id and reopen the same journal with the same inputs.
    return_by and finish_by are game-clock HHMM deadlines. finish_by caps the
    day's actions through going to bed. A host may hand off on the time pauses
    fishing_return_time_reserved, fishing_return_late and fishing_day_time_reserved.
    Schedule the outing on outing_date. On other days it pauses without acting.
    Once sleep is submitted, the settlement can continue the following morning.

    With no surplus to ship, the outing can finish without settlement. Read
    booked income through reconcile_fishing_settlement with the same ID.
    """
    if (not operation_id or not _number(target_catches) or not _number(return_reserve_minutes)
            or _clock_minutes(return_by) is None or _clock_minutes(finish_by) is None):
        raise ValueError("单日钓鱼需要有效的行程编号、鱼获目标、返程余量和游戏内截止时刻")
    settings = {
        "operation_id": operation_id, "outing_date": outing_date, "target_catches": target_catches,
        "return_by": return_by, "return_reserve_minutes": return_reserve_minutes,
        "finish_by": finish_by, "goal_id": goal_id,
    }

    async def outing(state: Data, _plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        return await decide_mountain_fishing_outing(
            state, records, read, operation_id=operation_id, target_catches=target_catches,
            return_by=min(return_by, finish_by), return_reserve_minutes=return_reserve_minutes, goal_id=goal_id,
        )

    return _make_fishing_day_decider(settings, outing, ship_surplus=ship_surplus)


def _make_fishing_day_decider(settings: Data, outing: Decide, *, ship_surplus: bool) -> Decide:
    operation_id, goal_id = settings["operation_id"], settings["goal_id"]
    day = day_index(settings["outing_date"])
    finish_by = settings["finish_by"]
    end = _clock_minutes(finish_by)

    def mark(action: PlannedAction, phase: str) -> PlannedAction:
        metadata = {**settings, "phase": phase}
        if not ship_surplus:
            metadata["ship_surplus"] = False
        return replace(action, metadata={**action.metadata, "fishing_day": metadata})

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        intents = [
            (row, metadata) for row in records if row["status"] == "intent"
            and (metadata := _mapping(_mapping(row.get("metadata")).get("fishing_day"))).get("operation_id") == operation_id
        ]
        if any(any(metadata.get(key) != value for key, value in settings.items())
               or metadata.get("ship_surplus", True) != ship_surplus for _, metadata in intents):
            raise SeasonPaused("fishing_day_changed")
        phase = intents[-1][1]["phase"] if intents else "outing"
        slept = any(row["evidence"]["tool"] == "farm_sleep" for row, _ in intents)
        today = day_index(state["game_date"])
        if slept and today == day + 1:
            action = await plan_fishing_settlement(state, records, read, operation_id=operation_id, goal_id=goal_id)
            return mark(action, "settlement") if action is not None else None
        if today != day or slept:
            raise SeasonPaused("fishing_day_date_changed" if intents else "fishing_day_not_scheduled")

        if phase == "outing":
            action = await outing(state, plan, records, read)
            if action is not None:
                return mark(action, "outing")
        if not ship_surplus:
            return None

        latest = state

        async def read_latest(tool: str, args: Data) -> Data:
            nonlocal latest
            reply = await read(tool, args)
            if tool == "observe":
                latest = dict(_mapping(reply.get("observation")))
            return reply

        def reserve(minutes: int) -> None:
            clock = _clock_minutes(latest.get("game_time"))
            if clock is None:
                raise SeasonPaused("fishing_day_time_unknown")
            if clock + minutes > end:
                raise SeasonPaused("fishing_day_time_reserved")

        if phase != "settlement":
            action = await plan_fishing_shipping(
                state, records, read_latest, operation_id=operation_id, finish_by=finish_by, goal_id=goal_id,
            )
            if action is not None:
                return mark(action, "shipping")
            reserve(_SHIP_MINUTES)
            if phase != "shipping":
                return None

        # Once the bedtime leg is journaled, leave the shipping phase closed.
        bedtime_minutes = _OUTING_ACTION_MINUTES["move_to"]
        if latest.get("map_id") == "Farm":
            bedtime_minutes += _OUTING_ACTION_MINUTES["travel_to"]
        reserve(bedtime_minutes)
        action = await plan_fishing_settlement(latest, records, read_latest, operation_id=operation_id, goal_id=goal_id)
        if action is not None:
            reserve(bedtime_minutes)
            return mark(action, "settlement")
        return None

    return decide
