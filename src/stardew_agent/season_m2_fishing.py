"""Insert caller-scheduled fishing outings into the existing spring farm policy."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace

from .host_economy import _mapping
from .season.contracts import SeasonPlan, spring5_harvest_check
from .season_fishing_day import make_fishing_day_decider
from .season_fishing_income import make_fishing_income_decider, read_fishing_income_progress
from .season_fishing_settlement import plan_fishing_settlement
from .season_loop import Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_m2_farm import _PHASE, _SPRING_2, _SPRING_5
from .season_m2_host import make_m2_farm_decider

_HANDOFF = "m2_fishing_handoff"
_TIME_PAUSES = {"fishing_return_time_reserved", "fishing_return_late", "fishing_day_time_reserved"}
_INCOME_OUTCOMES = {"fishing_income_target_unmet", "fishing_income_unverified"}


@dataclass(frozen=True, kw_only=True)
class FishingOuting:
    """One booking. The caller independently authorizes each day's surplus shipment."""

    operation_id: str
    outing_date: str
    target_catches: int
    return_by: int
    return_reserve_minutes: int
    finish_by: int
    goal_id: str | None = None
    ship_surplus: bool = False


@dataclass(frozen=True, kw_only=True)
class FishingIncomeOuting:
    """Host booking for bounded fishing and explicitly authorized surplus shipment."""

    operation_id: str
    outing_date: str
    ship_surplus: bool
    location: str | None = None
    start_at: int | None = None
    return_by: int | None = None
    return_reserve_minutes: int | None = None
    finish_by: int | None = None
    max_casts: int | None = None
    minimum_gold: int | None = None
    goal_id: str | None = None


_Booking = FishingOuting | FishingIncomeOuting


def make_m2_fishing_decider(
    m1: Decide, *, operation_id: str, outing_date: str, target_catches: int, return_by: int,
    return_reserve_minutes: int, finish_by: int, goal_id: str | None = None, ship_surplus: bool = True,
) -> Decide:
    """Compose the existing single-day booking with spring farm care."""
    outing = FishingOuting(
        operation_id=operation_id, outing_date=outing_date, target_catches=target_catches,
        return_by=return_by, return_reserve_minutes=return_reserve_minutes,
        finish_by=finish_by, goal_id=goal_id, ship_surplus=ship_surplus,
    )
    return _make_schedule(m1, (outing,), last_day=_SPRING_5)


def make_m2_fishing_itinerary_decider(m1: Decide, *, outings: Sequence[_Booking]) -> Decide:
    """Compose Spring 2–4 bookings with the usual Spring 2 policy and farm care.

    Use a distinct operation ID per day and reuse the bookings and journal on
    resume. The farm handles unbooked days. After overnight fish shipments,
    the previous booking's settlement runs before the new day's farm work.
    Read income bookings with read_fishing_income_progress for each ID.
    A settled shortfall or unattributed payment hands back to farm care.
    """
    return _make_schedule(m1, outings, last_day=_SPRING_5 - 1)


def _make_schedule(m1: Decide, outings: Sequence[_Booking], *, last_day: int) -> Decide:
    farming = make_m2_farm_decider(m1)
    bookings: dict[int, tuple[_Booking, Decide]] = {}
    ids = set()
    for outing in outings:
        day = day_index(outing.outing_date)
        if not _SPRING_2 <= day <= last_day:
            raise ValueError("钓鱼日超出农务组合的日期范围")
        if day in bookings or outing.operation_id in ids:
            raise ValueError("各钓鱼日的日期与操作编号须唯一")
        if type(outing.ship_surplus) is not bool:
            raise ValueError("逐日出货授权须明确为布尔值")
        make_decider = make_fishing_income_decider if isinstance(outing, FishingIncomeOuting) else make_fishing_day_decider
        bookings[day] = outing, make_decider(**asdict(outing))
        ids.add(outing.operation_id)
    if not bookings:
        return farming

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        today = day_index(state["game_date"])
        care_through_spring5 = any(spring5_harvest_check(check) for goal in plan.goals for check in goal.success)
        farm_work_today = today <= _SPRING_2 or (care_through_spring5 and today <= _SPRING_5)
        intents = [(row, _mapping(row.get("metadata"))) for row in records if row["status"] == "intent"]
        handed_back = {metadata.get(_HANDOFF) for _, metadata in intents}
        started = {_mapping(metadata.get("fishing_day")).get("operation_id") for _, metadata in intents}

        if previous := bookings.get(today - 1):
            prior, prior_decider = previous
            sleep = next((metadata for row, metadata in intents if row["evidence"]["tool"] == "farm_sleep"
                          and metadata.get("fishing_settlement") == prior.operation_id), None)
            if sleep is not None:
                if sleep.get("fishing_day"):
                    try:
                        settlement = await prior_decider(state, plan, records, read)
                    except SeasonPaused as error:
                        if (not isinstance(prior, FishingIncomeOuting) or str(error) not in _INCOME_OUTCOMES
                                or read_fishing_income_progress(records, operation_id=prior.operation_id)["settlement_id"] is None):
                            raise
                        settlement = None
                else:
                    settlement = await plan_fishing_settlement(
                        state, records, read, operation_id=prior.operation_id, goal_id=prior.goal_id,
                    )
                if settlement is not None:
                    return settlement

        if any(day < today and outing.operation_id not in handed_back | started
               for day, (outing, _) in bookings.items()):
            raise SeasonPaused("m2_fishing_day_missed")

        future_booking = any(day > today for day in bookings)
        booking = bookings.get(today)
        if booking is None:
            action = await farming(state, plan, records, read) if farm_work_today else None
            if action is None and future_booking:
                raise SeasonPaused("m2_fishing_day_unreachable")
            return action

        outing, fishing = booking
        operation_id = outing.operation_id
        action = None
        if farm_work_today and (operation_id not in started or operation_id in handed_back):
            action = await farming(state, plan, records, read)
        if operation_id not in handed_back:
            if action is not None and action.tool != "farm_sleep" and action.metadata.get(_PHASE) != "bedtime":
                return action
            try:
                outing_action = await fishing(state, plan, records, read)
            except SeasonPaused as error:
                income_budget_used = (isinstance(outing, FishingIncomeOuting)
                                      and str(error) in {"fishing_cast_budget_exhausted", "fishing_income_window_insufficient"})
                if ((str(error) not in _TIME_PAUSES and not income_budget_used)
                        or state.get("map_id") not in {"Farm", "FarmHouse"}):
                    raise
            else:
                if outing_action is not None:
                    return outing_action
            if operation_id in started and farm_work_today:
                action = await farming(state, plan, records, read)

        if action is None:
            if future_booking:
                raise SeasonPaused("m2_fishing_day_unreachable")
            return None
        metadata = {**action.metadata, _HANDOFF: operation_id}
        if action.tool == "farm_sleep" and any(meta.get("fishing_shipping") == operation_id for _, meta in intents):
            # Keep the farm's sleep action while recording the fish settlement evidence.
            audit = await plan_fishing_settlement(state, records, read, operation_id=operation_id, goal_id=outing.goal_id)
            if audit is None or audit.tool != action.tool or audit.arguments != action.arguments:
                raise SeasonPaused("m2_fishing_bedtime_unverified")
            metadata.update(audit.metadata)
        return replace(action, metadata=metadata)

    return decide
