"""Opt-in Spring 2 policy for farm work, Willy's rod, and seed shopping."""

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .host_economy import _mapping, _newer, _number, _quantity, _rows
from .season.contracts import SeasonPlan
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_m1 import decide_m1
from .season_m1_shopping import make_m1_shopping_decider
from .season_purchase import decide_spring_shopping
from .season_willy import _ROD, _exit, decide_willy_intro_with_wait

WILLY_ROD_METRIC = "bamboo_pole_received"
_SPRING_2 = day_index("Spring 2, Year 1")
_SHOP_OPENS = 900
_SHOP_WAIT_FROM = 840
_SHOP_WAIT_SECONDS = 20
_SHOP_POLL_SECONDS = 2


def _seed_shop_doors(state: Data) -> list[Mapping[str, Any]]:
    return [row for row in _rows(state.get("exits")) or ()
            if row.get("kind") == "door" and _mapping(row.get("target")).get("map_id") == "Town"
            and _mapping(row.get("destination")).get("map_id") == "SeedShop"]


async def _wait_for_seed_shop(state: Data, read: ReadTool) -> Data:
    """Only sample the last two clock ticks before the normal Spring 2 opening."""
    time = _number(state.get("game_time"))
    doors = _seed_shop_doors(state)
    if (day_index(state["game_date"]) != _SPRING_2 or state.get("map_id") != "Town"
            or time is None or not _SHOP_WAIT_FROM <= time < _SHOP_OPENS
            or state.get("menu") is not None or state.get("menu_state")
            or not doors or any(row.get("available") is not False for row in doors)):
        raise SeasonPaused("purchase_shop_closed")

    clock = asyncio.get_running_loop().time
    deadline = clock() + _SHOP_WAIT_SECONDS
    while (remaining := deadline - clock()) > 0:
        await asyncio.sleep(min(_SHOP_POLL_SECONDS, remaining))
        if clock() >= deadline:
            break
        # Finish an outstanding MCP read before returning. Its reply may reach stdio
        # during teardown if the policy cancels the call. The bridge bounds the read.
        reply = await read("observe", {})
        if clock() >= deadline:
            break
        current = reply.get("observation") if reply.get("ok") is True else None
        if not isinstance(current, dict) or not _newer(state, current):
            raise SeasonPaused("purchase_shop_wait_context_changed")
        event = _mapping(_mapping(current.get("social")).get("event_state"))
        current_time = _number(current.get("game_time"))
        if (current.get("map_id") != "Town" or current_time is None or current_time < time
                or current.get("menu") is not None or current.get("menu_state")
                or event.get("active") is not False or event.get("controllable") is not True
                or not _quantity(current.get("inventory"), _ROD)):
            raise SeasonPaused("purchase_shop_wait_context_changed")
        doors = _seed_shop_doors(current)
        if _exit({**current, "exits": doors}, "SeedShop") is not None:
            return current
        if (current_time >= _SHOP_OPENS or not doors
                or any(row.get("available") is not False for row in doors)):
            raise SeasonPaused("purchase_shop_closed")
        state, time = current, current_time
    raise SeasonPaused("purchase_shop_wait_timeout")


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
        def purchase(observation: Data) -> PlannedAction | None:
            return decide_spring_shopping(
                observation, records, shopping.targets, budget=shopping.budget, reserve_gold=shopping.reserve_gold,
                operation_id=f"{run_id}:shopping:{shopping.goal_id}", goal_id=shopping.goal_id,
                minimum_mode=shopping.minimum_mode,
            )

        try:
            action = purchase(state)
        except SeasonPaused as error:
            if str(error) == "purchase_shop_closed":
                action = purchase(await _wait_for_seed_shop(state, read))
            elif str(error) == "purchase_route_unavailable" and state.get("map_id") == "Beach":
                target = _exit(state, "Town")
                if target is None:
                    raise
                action = PlannedAction(None, "travel_to", {"target": target})
            else:
                raise
        if action is None:
            return None
        return replace(action, metadata={**action.metadata, "m1_willy_phase": "shopping"})

    return decide
