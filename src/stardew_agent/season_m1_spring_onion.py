"""An explicitly booked spring onion outing before the existing M1 bedtime."""

from dataclasses import asdict, dataclass, replace

from .season.contracts import SeasonPlan
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused
from .season_spring_onion import _picked, make_spring_onion_decider

_SPRING_1 = "Spring 1, Year 1"
_AUTHORIZATION = "m1_spring_onion_authorization"
_HANDOFF = "m1_spring_onion_handoff"
_SAFE_STOPS = {
    "spring_onion_backpack_full",
    "spring_onion_not_observed",
    "spring_onion_search_exhausted",
    "spring_onion_stamina_low",
    "spring_onion_time_reserved",
}


@dataclass(frozen=True, kw_only=True)
class SpringOnionOuting:
    operation_id: str
    target_count: int
    required: bool
    return_by: int
    return_reserve_minutes: int
    stamina_reserve: int
    goal_id: str | None = None


def make_m1_spring_onion_decider(m1: Decide, *, outing: SpringOnionOuting | None = None) -> Decide:
    """Insert the authorized outing after M1's farm work and before its sleep.

    Pass the same booking and journal when resuming. A best-effort shortfall
    returns control to the original bedtime action with the verified count and
    stop reason on its intent. A required shortfall or uncertain effect pauses.
    """
    if outing is None:
        return m1
    if type(outing.required) is not bool:
        raise ValueError("大葱数量是否必达须明确指定")
    authorization = asdict(outing)
    collect = make_spring_onion_decider(**{key: value for key, value in authorization.items() if key != "required"})

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        intents = [row for row in records if row["status"] == "intent"]
        scheduled = [row for row in intents if _AUTHORIZATION in row.get("metadata", {})
                     or row.get("metadata", {}).get("spring_onion_outing") == outing.operation_id]
        if any(row["metadata"].get(_AUTHORIZATION) != authorization for row in scheduled):
            raise SeasonPaused("spring_onion_authorization_changed")
        if any(_HANDOFF in row["metadata"] for row in scheduled):
            return await m1(state, plan, records, read)
        if state["game_date"] != _SPRING_1:
            if outing.required:
                raise SeasonPaused("spring_onion_day_missed")
            return await m1(state, plan, records, read)

        bedtime = None
        if not scheduled:
            bedtime = await m1(state, plan, records, read)
            if bedtime is None or not (
                bedtime.tool == "farm_sleep" or bedtime.tool == "travel_to"
                and bedtime.arguments.get("target", {}).get("map_id") == "FarmHouse"
            ):
                return bedtime

        reason = "target_met"
        try:
            action = await collect(state, plan, records, read)
        except SeasonPaused as error:
            reason = str(error)
            if outing.required or state["map_id"] not in {"Farm", "FarmHouse"} or reason not in _SAFE_STOPS:
                raise
        else:
            if action is not None:
                return replace(action, metadata={**action.metadata, _AUTHORIZATION: authorization})

        if bedtime is None:
            bedtime = await m1(state, plan, records, read)
        if bedtime is None:
            raise SeasonPaused("spring_onion_bedtime_handoff_unverified")
        picked = sum(_picked(row, records) for row in scheduled if row["evidence"]["tool"] == "farm_harvest")
        return replace(bedtime, metadata={
            **bedtime.metadata, _AUTHORIZATION: authorization,
            _HANDOFF: {"reason": reason, "picked": picked, "target_count": outing.target_count},
        })

    return decide
