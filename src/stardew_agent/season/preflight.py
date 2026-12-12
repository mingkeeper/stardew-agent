"""Read-only diagnostics over a validated season plan, before opening MCP."""

from typing import Any

from ..season_fishing_income import _LIMITS
from .community_center_progress import COMMUNITY_METRICS
from .contracts import (
    FISH_INCOME_METRICS,
    M1_METRICS, MINE_MATERIAL_METRICS, MINE_METRIC, MOUNTAIN_FISH_METRIC, OPTIONAL_MINE_METRICS,
    PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC,
    SPRING_5_HARVEST_METRIC, SPRING_12, SPRING_13, SPRING_13_STRAWBERRY_METRIC, SPRING_28, SPRING_FORAGING_METRIC,
    SUMMER_1, SUMMER_1_RELOAD_METRIC, GoalCheck, MountainFishingIncome, SeasonPlan, date_order, fishing_income_check,
    purchased_crops_check,
)
from .late_spring_host import STRAWBERRY_METRICS, strawberry_check
from .optional_mine_host import RUNTIME_LIMITS, optional_mine_window
from .progress import unsupported_goal_metrics
from .shopping_progress import SHOPPING_METRIC_TYPES
from .willy_progress import WILLY_ROD_METRIC
from .wood_progress import WOOD_METRIC


_STAGES = {
    "opening": set(M1_METRICS) | {WILLY_ROD_METRIC, WOOD_METRIC},
    "spring_farm": {SPRING_5_HARVEST_METRIC, PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC},
    "shopping": set(SHOPPING_METRIC_TYPES),
    "fishing": {MOUNTAIN_FISH_METRIC},
    "fishing_income": FISH_INCOME_METRICS,
    "community_center": COMMUNITY_METRICS,
    "spring_foraging": {SPRING_FORAGING_METRIC},
    "mine": MINE_MATERIAL_METRICS | {MINE_METRIC},
    "optional_mining": OPTIONAL_MINE_METRICS,
    "spring13_festival": {SPRING_13_STRAWBERRY_METRIC},
    "late_spring": STRAWBERRY_METRICS,
    "summer1_reload": {SUMMER_1_RELOAD_METRIC},
}
_RUNTIME_READS = {
    "opening": ["farm_tiles", "inventory", "action_effects"],
    "spring_farm": ["crop_state", "inventory", "purchase_or_planting_evidence"],
    "shopping": ["shop_quotes", "wallet", "inventory"],
    "fishing": ["reachable_fishing_tiles", "fish_catch_evidence"],
    "fishing_income": ["observed_clock", "available_exits", "energy", "inventory_capacity", "reachable_fishing_tiles",
                       "fish_catch_evidence", "saleable_surplus", "itemized_settlement_evidence"],
    "community_center": ["story_availability", "event_evidence"],
    "spring_foraging": ["scroll_deciphering", "retained_inventory", "donation_evidence"],
    "mine": ["mine_access", "stamina", "visit_and_material_evidence"],
    "optional_mining": ["mine_access", "observed_clock", "available_exits", "stamina", "pickaxe", "visit_and_material_evidence"],
    "spring_daily": ["crop_state", "overnight_and_settlement_evidence"],
    "spring13_festival": ["festival_availability", "shop_quotes", "same_night_planting_capacity"],
    "late_spring": ["original_batch", "crop_state", "harvest_evidence"],
    "spring_closeout": ["wallet", "visible_inventory", "settlement_evidence"],
    "summer1_reload": ["overnight_receipt", "reload_identity", "wallet", "visible_inventory"],
}


def _missing_fields(
    plan: SeasonPlan, check: GoalCheck, deadline: str | None, income: MountainFishingIncome | None = None,
) -> list[str]:
    """Explain absent bookings without recasting legacy or unsupported goals."""
    metric = check.metric
    if fishing_income_check(check):
        if income is None:
            return ["fishing_income.outing_date", "fishing_income.ship_surplus"]
        fields = ["fishing_income.ship_surplus"] if income.ship_surplus is not True else []
        year, season, day = date_order(income.outing_date)
        if any(date_order(limit) < (year, season, day + 1) for limit in (deadline, plan.end_date) if limit is not None):
            fields.append("fishing_income.settlement_timing")
        return fields
    if (purchased_crops_check(check) or metric == "shopping_targets_met" and check.matches(True)) and plan.shopping is None:
        fields = ["shopping.targets"]
        return fields if deadline else [*fields, "goal.deadline"]
    if check.operator == "gte" and type(check.value) is int and check.value > 0:
        if metric == MOUNTAIN_FISH_METRIC and not plan.fishing_bookings:
            return ["fishing.outing_date"]
        if metric in MINE_MATERIAL_METRICS and plan.mining is None:
            fields = ["mining.entry_goal_id", "mining.max_hits", "mining.return_by", "mining.stamina_reserve"]
            return fields if deadline else [*fields, "goal.deadline"]
    if metric == SPRING_13_STRAWBERRY_METRIC and check.matches(True) and deadline in (None, SPRING_13):
        if plan.spring13_festival is None:
            fields = _missing_festival(plan)
            return fields if deadline else [*fields, "goal.deadline"]
    if strawberry_check(check) and plan.late_spring_until is None:
        return ["late_spring_until"] + _missing_festival(plan)
    if metric == SUMMER_1_RELOAD_METRIC and check.matches(True) and deadline in (None, SUMMER_1):
        if plan.summer1_reload_goal_id is None:
            fields = ["summer1_reload_goal_id"]
            if plan.end_date is None or date_order(plan.end_date) < date_order(SUMMER_1):
                fields.append("end_date")
            if plan.late_spring_until != SPRING_28:
                fields.extend(["late_spring_until", *_missing_festival(plan)])
            return fields if deadline else [*fields, "goal.deadline"]
    return []


def _missing_festival(plan: SeasonPlan) -> list[str]:
    if plan.spring13_festival is not None:
        return []
    fields = ["spring13_festival.budget", "spring13_festival.reserve_gold"]
    return fields if plan.spring_daily_until == SPRING_12 else ["spring_daily_until", *fields]


def _input(field: str) -> dict[str, str]:
    if field == "shopping.targets":
        return {"field": field, "source": "plan_or_shopping_preview"}
    if field == "mining.entry_goal_id":
        return {"field": field, "source": "plan"}
    return {"field": field, "source": "user_decision"}


def preflight_season(plan: SeasonPlan, *, game_date: str | None = None) -> dict[str, Any]:
    """Describe configured stages and gaps using the original goal deadlines.

    Runtime checks still need observations. Unsupported conditions and their optional
    booking hints are diagnostic, and undisclosed deadlines stay undated.
    """
    today = date_order(game_date) if game_date is not None else None
    stages: dict[str, dict[str, Any]] = {}

    def stage(name: str) -> dict[str, Any]:
        return stages.setdefault(name, {"id": name, "goal_ids": [], "runtime_reads": list(_RUNTIME_READS[name])})

    goals, dated, undated = [], [], []
    income_bookings = {booking.goal_id: booking for booking in plan.fishing_income or ()}
    optional_mine = plan.authorized_optional_mining
    window = optional_mine_window(optional_mine) if optional_mine is not None else None
    for goal in sorted(plan.goals, key=lambda item: item.priority):
        income = income_bookings.get(goal.id)
        unsupported = unsupported_goal_metrics(plan, goal)
        missing = {check.metric: fields for check in goal.success if check.metric in unsupported
                   and (fields := _missing_fields(plan, check, goal.deadline, income))}
        unmapped = [metric for metric in unsupported if metric not in missing]
        inputs = [_input(field) for field in dict.fromkeys(field for fields in missing.values() for field in fields)]
        status = "unsupported" if unmapped else "needs_input" if inputs else "runtime_check"
        row = {**goal.model_dump(), "status": status, "unsupported_metrics": unsupported, "unmapped_metrics": unmapped,
               "inputs": inputs}
        if any(map(fishing_income_check, goal.success)):
            row["outing_date"] = income.outing_date if income else None
            row["runtime_inputs"] = [f"fishing_income.{key}" for key in _LIMITS
                                     if income is None or getattr(income, key) is None]
        if window is not None and goal.id == window.goal_id:
            row["runtime_inputs"] = [f"optional_mining.{key}" for key in RUNTIME_LIMITS if getattr(optional_mine, key) is None]
            stage("optional_mining").update(game_date=window.game_date, source_clause=window.source_clause)
        elif plan.optional_mining is not None and goal.id == plan.optional_mining.goal_id:
            row["optional_mining_reason"] = "window_conflict" if optional_mine is not None else "source_binding_unverified"
        if status == "runtime_check":
            metrics = {check.metric for check in goal.success}
            for name, stage_metrics in _STAGES.items():
                if metrics & stage_metrics:
                    stage(name)["goal_ids"].append(goal.id)
        else:
            outing = income.outing_date if income is not None else None
            gap_date = min(filter(None, (goal.deadline, outing)), key=date_order, default=None)
            if gap_date is None:
                undated.append(row)
            else:
                dated.append((gap_date, row, outing == gap_date and outing != goal.deadline))
        goals.append(row)

    if plan.spring_daily_until is not None:
        stage("spring_daily")["through"] = plan.spring_daily_until
    if "shopping" in stages and plan.shopping is not None and plan.shopping.minimum_mode is not None:
        stages["shopping"]["minimum_mode"] = plan.shopping.minimum_mode
    if plan.fishing_bookings:
        fishing = stage("fishing")
        fishing["outing_dates"] = [booking.outing_date for booking in plan.fishing_bookings]
        if any(booking.ship_surplus for booking in plan.fishing_bookings):
            fishing["runtime_reads"].append("settlement_evidence")
    if plan.authorized_fishing_income:
        stage("fishing_income")["outing_dates"] = [booking.outing_date for booking in plan.authorized_fishing_income]
    if plan.spring13_festival is not None:
        stage("spring13_festival")["through"] = SPRING_13
    if plan.late_spring_until is not None:
        stage("late_spring")["through"] = plan.late_spring_until
    if plan.late_spring_until == SPRING_28:
        stage("spring_closeout")["through"] = SPRING_28
    if plan.summer1_reload_goal_id is not None:
        stage("summer1_reload")["through"] = SUMMER_1

    earliest = min((date for date, _, _ in dated), key=date_order, default=None)
    first = [(row, outing) for date, row, outing in dated if date == earliest]
    gap = None
    if first:
        gap = {"date": earliest, "goal_ids": [row["id"] for row, _ in first],
               "past_deadline": today is not None and any(row["deadline"] and date_order(row["deadline"]) < today
                                                          for row, _ in first)}
        if any(outing for _, outing in first):
            gap["date_basis"] = "outing_date" if all(outing for _, outing in first) else "outing_date_and_deadline"
    return {
        "game_date": game_date,
        "start_date": plan.start_date,
        "end_date": plan.end_date,
        "stages": list(stages.values()),
        "goals": goals,
        "first_gap": gap,
        "undated_gap_goal_ids": [row["id"] for row in undated],
        "constraints": list(plan.constraints),
        "unrecognized": list(plan.unrecognized),
        "season_completion": "not_evaluated",
    }
