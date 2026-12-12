"""Host-authorized overnight deferral of a missed Community Center introduction."""

from collections.abc import Callable

from .host_economy import _mapping, _number
from .season.contracts import SeasonPlan
from .season_community_center_flow import STORY_METRICS
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_fishing import _observed_route
from .season_m2_host import _RETURN_ROUTE

_NIGHT = "community_center_defer_night"
_HOME_ROUTE = {origin: (target,) for origin, target in {**_RETURN_ROUTE, "Farm": "FarmHouse"}.items()}


async def _shipping_details(state: Data, read: ReadTool) -> Data:
    details = await read("farm_details", {"section": "shipping"})
    day = day_index(state["game_date"]) - 1
    if (details.get("section") != "shipping" or details.get("map_id") != state["map_id"]
            or _number(details.get("day")) != day):
        raise SeasonPaused("community_center_defer_shipping_unverified")
    return details


def make_community_center_defer_decider(
    story: Decide, *, can_close_day: Callable[[Data, SeasonPlan, list[Data]], bool],
) -> Decide:
    """Wrap the story policy after the host has accounted for other work.

    The callback authorizes closing the observed day. A future morning before the
    entry window remains paused until the host observes the natural clock advance.
    """
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        if state.get("menu") == "ShippingMenu" and records:
            identity = (records[0].get("run_id"), state.get("save_key"), _mapping(state.get("player")).get("farmer_id"))
            night = next((row for row in reversed(records)
                          if (row.get("run_id"), row.get("save_id"), row.get("farmer_id")) == identity
                          and row["game_date"] == state["game_date"] and row["status"] in COMPLETED_ACTION_STATUSES
                          and (row.get("metadata") or {}).get(_NIGHT)), None)
            if night is not None and night["evidence"].get("tool") == "farm_sleep":
                if (state["map_id"] != "FarmHouse" or night["evidence"].get("verified_by") != "observation"
                        or day_index(night["metadata"][_NIGHT]) + 1 != day_index(state["game_date"])):
                    raise SeasonPaused("community_center_defer_shipping_unverified")
                shipping = await _shipping_details(state, read)
                data = _mapping(shipping.get("data"))
                menu_id = shipping.get("menu_id")
                if (not menu_id or _mapping(state.get("menu_state")).get("id") != menu_id
                        or data.get("pending_settlement") is not True):
                    raise SeasonPaused("community_center_defer_shipping_unverified")
                if data.get("settlement_ready") is not True:
                    raise SeasonPaused("settlement_not_ready")
                return PlannedAction(None, "farm_settle", {"day": shipping["day"], "menu_id": menu_id},
                                     metadata={_NIGHT: night["metadata"][_NIGHT]})

        try:
            return await story(state, plan, records, read)
        except SeasonPaused as error:
            reason = str(error)
            time = _number(state.get("game_time"))
            if reason != "community_center_defer_rain" and not (
                reason == "community_center_defer_outside_window" and time is not None and time > 1300
            ):
                raise
            goals = [goal for goal in plan.goals if any(check.metric in STORY_METRICS for check in goal.success)]
            if not goals:
                raise
            tomorrow = day_index(state["game_date"]) + 1
            deadlines = [goal.deadline for goal in goals if goal.deadline is not None]
            if plan.end_date is not None:
                deadlines.append(plan.end_date)
            if any(tomorrow > day_index(deadline) for deadline in deadlines):
                raise SeasonPaused("community_center_defer_deadline_passed") from error
            if can_close_day(state, plan, records) is not True:
                raise

        if state["map_id"] != "FarmHouse":
            return _observed_route(state, _HOME_ROUTE, reason="community_center_defer_home_unavailable")
        shipping = await _shipping_details(state, read)
        data = _mapping(shipping.get("data"))
        bed = _mapping(data.get("bed"))
        if (bed.get("map_id") != "FarmHouse" or any(_number(bed.get(axis)) is None for axis in ("x", "y"))
                or data.get("pending_settlement") is not False or shipping.get("menu_id") is not None):
            raise SeasonPaused("community_center_defer_bed_unverified")
        return PlannedAction(None, "farm_sleep", {"target": dict(bed), "day": shipping["day"]},
                             metadata={_NIGHT: state["game_date"]})

    return decide
