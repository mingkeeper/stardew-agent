"""Opt-in Spring 2 policy for farm work, Willy's rod, and seed shopping."""

from dataclasses import replace

from .host_economy import _mapping, _quantity
from .season.contracts import SeasonPlan
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_m1 import decide_m1
from .season_m1_shopping import make_m1_shopping_decider
from .season_purchase import decide_spring_shopping
from .season_willy import _ROD, _exit, decide_willy_intro_with_wait

WILLY_ROD_METRIC = "bamboo_pole_received"
_SPRING_2 = day_index("Spring 2, Year 1")


def make_m1_willy_shopping_decider(run_id: str) -> Decide:
    """Inject into SeasonLoop with the original run ID and a bamboo_pole_received eq true goal."""
    legacy = make_m1_shopping_decider(run_id)

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        rod_goals = [goal for goal in plan.goals if any(check.metric == WILLY_ROD_METRIC for check in goal.success)]
        if not rod_goals:
            return await legacy(state, plan, records, read)
        if any(check.operator != "eq" or check.value is not True for goal in rod_goals
               for check in goal.success if check.metric == WILLY_ROD_METRIC):
            raise SeasonPaused("unsupported_willy_rod_target")
        goal = min(rod_goals, key=lambda row: (day_index(row.deadline) if row.deadline else _SPRING_2, row.priority))
        today = day_index(state["game_date"])
        phase = next((row["metadata"]["m1_willy_phase"] for row in reversed(records)
                      if row["status"] in COMPLETED_ACTION_STATUSES | {"deferred"}
                      and row.get("run_id") == run_id and row.get("save_id") == state.get("save_key")
                      and row.get("farmer_id") == state["player"]["farmer_id"]
                      and row.get("game_date") == state["game_date"]
                      and (row.get("metadata") or {}).get("m1_willy_phase") in {"willy", "shopping"}), None)
        if phase is None:
            # Preserve other checks on compound goals while keeping the public plan in the journal.
            farm_goals = []
            for item in plan.goals:
                checks = [check for check in item.success if check.metric != WILLY_ROD_METRIC]
                if checks:
                    farm_goals.append(item.model_copy(update={"success": checks}))
            farm = await decide_m1(state, plan.model_copy(update={"goals": farm_goals}), records, read)
            if farm is not None or today < _SPRING_2:
                return farm

        if phase == "shopping":
            # A store menu is expected here; still require the rod in the current backpack.
            count = _quantity(state.get("inventory"), _ROD)
            if count is None or count < 1:
                raise SeasonPaused("willy_rod_unverified")
            event = _mapping(_mapping(state.get("social")).get("event_state"))
            shop_menu = state.get("map_id") == "SeedShop" and _mapping(state.get("menu_state")).get("kind") == "shop"
            if event.get("active") is not False or (not shop_menu and event.get("controllable") is not True):
                raise SeasonPaused("willy_control_unavailable")
        else:
            if goal.deadline and today > day_index(goal.deadline):
                raise SeasonPaused("willy_deadline_passed")
            try:
                action = await decide_willy_intro_with_wait(state, read, goal_id=goal.id)
            except SeasonPaused as error:
                if str(error) != "willy_beach_route_unavailable":
                    raise
                hop = {"FarmHouse": "Farm", "Farm": "BusStop", "BusStop": "Town"}.get(state.get("map_id"))
                target = _exit(state, hop) if hop else None
                if target is None:
                    raise
                action = PlannedAction(goal.id, "travel_to", {"target": target})
            if action is not None:
                return replace(action, metadata={**action.metadata, "m1_willy_phase": "willy"})

        shopping = plan.shopping
        if shopping is None:
            return None
        deadline = plan.shopping_deadline
        if deadline is None:
            raise SeasonPaused("shopping_deadline_missing")
        if today > day_index(deadline):
            raise SeasonPaused("purchase_deadline_passed")
        try:
            action = decide_spring_shopping(
                state, records, shopping.targets, budget=shopping.budget, reserve_gold=shopping.reserve_gold,
                operation_id=f"{run_id}:shopping:{shopping.goal_id}", goal_id=shopping.goal_id,
            )
        except SeasonPaused as error:
            if str(error) != "purchase_route_unavailable" or state.get("map_id") != "Beach":
                raise
            target = _exit(state, "Town")
            if target is None:
                raise
            action = PlannedAction(None, "travel_to", {"target": target})
        if action is None:
            return None
        return replace(action, metadata={**action.metadata, "m1_willy_phase": "shopping"})

    return decide
