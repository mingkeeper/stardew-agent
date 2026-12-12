"""Insert one caller-scheduled fishing outing into the existing spring farm policy."""

from dataclasses import replace

from .host_economy import _mapping
from .season.contracts import SeasonPlan, spring5_harvest_check
from .season_fishing_day import make_fishing_day_decider
from .season_fishing_settlement import plan_fishing_settlement
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_m2_farm import _PHASE, _SPRING_2, _SPRING_5
from .season_m2_host import make_m2_farm_decider

_HANDOFF = "m2_fishing_handoff"
_TIME_PAUSES = {"fishing_return_time_reserved", "fishing_return_late", "fishing_day_time_reserved"}


def make_m2_fishing_decider(
    m1: Decide, *, operation_id: str, outing_date: str, target_catches: int, return_by: int,
    return_reserve_minutes: int, finish_by: int, goal_id: str | None = None, ship_surplus: bool = True,
) -> Decide:
    """Compose the original farm host and a requested fishing day on one SeasonLoop.

    Pass the usual Spring 2 policy as m1 and keep the same journal and arguments
    on resume. Intercept the requested day's farm bedtime only after its work,
    then run fishing. On an empty surplus or a time pause at home, return bedtime
    to the farm policy. A fishing settlement takes precedence the next morning.
    """
    day = day_index(outing_date)
    if not _SPRING_2 <= day <= _SPRING_5:
        raise ValueError("农务组合的钓鱼日须在第一年春二至春五")
    farming = make_m2_farm_decider(m1)
    fishing = make_fishing_day_decider(
        operation_id=operation_id, outing_date=outing_date, target_catches=target_catches,
        return_by=return_by, return_reserve_minutes=return_reserve_minutes, finish_by=finish_by, goal_id=goal_id, ship_surplus=ship_surplus,
    )

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        today = day_index(state["game_date"])
        care_through_spring5 = any(spring5_harvest_check(check) for goal in plan.goals for check in goal.success)
        intents = [row for row in records if row["status"] == "intent"]
        handed_back = any(_mapping(row.get("metadata")).get(_HANDOFF) == operation_id for row in intents)
        fishing_started = any(_mapping(_mapping(row.get("metadata")).get("fishing_day")).get("operation_id")
                              == operation_id for row in intents)
        sleep = next((row for row in intents if row["evidence"]["tool"] == "farm_sleep"
                      and _mapping(row.get("metadata")).get("fishing_settlement") == operation_id), None)

        if today > day:
            if sleep is not None and today == day + 1:
                if _mapping(sleep.get("metadata")).get("fishing_day"):
                    settled = await fishing(state, plan, records, read)
                else:
                    settled = await plan_fishing_settlement(state, records, read, operation_id=operation_id, goal_id=goal_id)
                if settled is not None:
                    return settled
                if today > _SPRING_5 or not care_through_spring5:
                    return None
            elif not handed_back and not fishing_started:
                raise SeasonPaused("m2_fishing_day_missed")
            return await farming(state, plan, records, read) if care_through_spring5 else None

        if today < day:
            if today > _SPRING_2 and not care_through_spring5:
                raise SeasonPaused("m2_fishing_day_unreachable")
            action = await farming(state, plan, records, read)
            if action is None:
                raise SeasonPaused("m2_fishing_day_unreachable")
            return action

        action = None
        farm_work_today = today <= _SPRING_2 or care_through_spring5
        if farm_work_today and (not fishing_started or handed_back):
            action = await farming(state, plan, records, read)
        if not handed_back:
            if action is not None and action.tool != "farm_sleep" and action.metadata.get(_PHASE) != "bedtime":
                return action
            try:
                outing_action = await fishing(state, plan, records, read)
            except SeasonPaused as error:
                if str(error) not in _TIME_PAUSES or state.get("map_id") not in {"Farm", "FarmHouse"}:
                    raise
            else:
                if outing_action is not None:
                    return outing_action
            if fishing_started and farm_work_today:
                action = await farming(state, plan, records, read)

        if action is None:
            return None
        metadata = {**action.metadata, _HANDOFF: operation_id}
        if action.tool == "farm_sleep" and any(_mapping(row.get("metadata")).get("fishing_shipping") == operation_id
                                               for row in intents):
            # Keep the farm's sleep action while recording the fish settlement evidence.
            audit = await plan_fishing_settlement(state, records, read, operation_id=operation_id, goal_id=goal_id)
            if audit is None or audit.tool != action.tool or audit.arguments != action.arguments:
                raise SeasonPaused("m2_fishing_bedtime_unverified")
            metadata.update(audit.metadata)
        return replace(action, metadata=metadata)

    return decide
