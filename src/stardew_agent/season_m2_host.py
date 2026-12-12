"""Combine the Spring 2 host policy with care of the original Spring 1 crop."""

from dataclasses import replace

from .season.contracts import SeasonPlan
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, day_index
from .season_m1 import _travel
from .season_m2_farm import _PHASE, _SPRING_2, decide_m2_farm

_RETURN_ROUTE = {"SeedShop": "Town", "Beach": "Town", "Town": "BusStop", "BusStop": "Farm"}


def make_m2_farm_decider(m1: Decide) -> Decide:
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        # SeasonLoop reconciles the pending intent before asking for a new action.
        # Once the return or the first farm action is observed, its phase is durable.
        farm_started = any(row["status"] in COMPLETED_ACTION_STATUSES and row["metadata"].get(_PHASE)
                           for row in records)
        if day_index(state["game_date"]) <= _SPRING_2 and not farm_started:
            action = await m1(state, plan, records, read)
            if action is not None:
                return action

        destination = _RETURN_ROUTE.get(state["map_id"])
        if destination:
            return replace(_travel(state, destination, None), metadata={_PHASE: "return"})
        return await decide_m2_farm(state, plan, records, read)

    return decide
