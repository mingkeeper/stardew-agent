"""Combine the Spring 2 host policy with care of the original Spring 1 crop."""

from dataclasses import replace

from .season.contracts import PURCHASED_CROPS_METRIC, SeasonPlan, purchased_crops_check, spring5_harvest_check
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_m1 import _travel
from .season_m2_farm import _PHASE, _SPRING_2, decide_m2_farm
from .season_purchased_crops import decide_purchased_spring_crops

_RETURN_ROUTE = {"SeedShop": "Town", "Beach": "Town", "Town": "BusStop", "BusStop": "Farm"}


def make_m2_farm_decider(m1: Decide) -> Decide:
    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        # SeasonLoop reconciles the pending intent before asking for a new action.
        # Once the return or the first farm action is observed, its phase is durable.
        farm_started = any(row["status"] in COMPLETED_ACTION_STATUSES and row["metadata"].get(_PHASE)
                           for row in records)
        today = day_index(state["game_date"])
        spring5 = any(spring5_harvest_check(check) for goal in plan.goals for check in goal.success)
        if today > _SPRING_2 and not spring5:
            raise SeasonPaused("outside_m1_dates")
        if today <= _SPRING_2 and not farm_started:
            shopping = plan.shopping
            planting_goal = None
            if today == _SPRING_2 and shopping is not None:
                planting_goal = next((
                    goal for goal in plan.goals
                    if (goal.deadline is None or today <= day_index(goal.deadline))
                    and any(map(purchased_crops_check, goal.success))
                ), None)
            planting_started = False
            if planting_goal is not None:
                started = records[0] if records else {}
                run_id = started.get("run_id")
                if (started.get("status") != "started" or not isinstance(run_id, str) or not run_id.strip()
                        or started.get("save_id") != state["save_key"]
                        or started.get("farmer_id") != state["player"]["farmer_id"]):
                    raise SeasonPaused("purchased_crops_run_unverified")
                round_id = f"{run_id}:shopping:{shopping.goal_id}"
                planting_started = any(
                    row["status"] in COMPLETED_ACTION_STATUSES | {"blocked", "deferred"}
                    and (row.get("run_id"), row.get("save_id"), row.get("farmer_id"))
                    == (run_id, state["save_key"], state["player"]["farmer_id"])
                    and (row["metadata"].get("spring_purchase_return") == round_id
                         or row["metadata"].get("spring_planting_batch") == f"{round_id}:purchased-crops")
                    for row in records
                )
            if not planting_started:
                action = await m1(state, plan, records, read)
                if action is not None:
                    return action
            if planting_goal is not None:
                water = any(check.metric == PURCHASED_CROPS_METRIC for check in planting_goal.success)
                action = decide_purchased_spring_crops(state, plan, records, run_id=run_id, goal_id=planting_goal.id, water=water)
                if action is not None:
                    return action

        if not spring5:
            return None
        destination = _RETURN_ROUTE.get(state["map_id"])
        if destination:
            return replace(_travel(state, destination, None), metadata={_PHASE: "return"})
        return await decide_m2_farm(state, plan, records, read)

    return decide
