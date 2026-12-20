"""Compile Chinese natural-language spring strategy text into a validated SeasonPlan."""

from __future__ import annotations

import re

from .contracts import (
    SPRING_5,
    SPRING_5_HARVEST_METRIC,
    SPRING_28,
    SUMMER_1,
    GoalCheck,
    SeasonGoal,
    SeasonPlan,
)

DAY_1 = "Spring 1, Year 1"
DAY_2 = "Spring 2, Year 1"
FESTIVAL_NORMAL_CONSTRAINT = "节日当天按普通可用农场工作和正常睡眠处理，不做活动"
RETAIN_ONE_CONSTRAINT = "每种作物至少保留一份"
NO_SHIP_CONSTRAINT = "禁止出货"
NO_SHOP_CONSTRAINT = "禁止采购种子"
RESERVE_GOLD_PREFIX = "最低留款:"


def _extract_gold(text: str, pattern: str, default: int | None) -> int | None:
    matches = set(re.findall(rf"(?:{pattern})([0-9]+)金", text))
    if len(matches) > 1:
        raise ValueError("同一资金约束出现多个不同金额")
    return int(matches.pop()) if matches else default


def _infer_end_date(text: str) -> str:
    if re.search(r"夏[一1]|整[个]?季|整个春天|春28|春二十八|一个季度", text):
        return SUMMER_1
    if re.search(r"到春[五5]|至春[五5]|春[五5]结束|春[五5]停止", text):
        return SPRING_5
    if re.search(r"到春[二2]|至春[二2]|春[二2]结束|春[二2]停止", text):
        return DAY_2
    return SUMMER_1


def compile_spring_guide(source: str, *, end_date_override: str | None = None) -> SeasonPlan:
    """Parse a Chinese spring strategy into a festival-free SeasonPlan without external LLMs."""
    if not source or not source.strip():
        raise ValueError("攻略不能为空")
    compact = re.sub(r"\s+", "", source)
    if re.search(r"第[二2]年|秋季|冬季|夏季开局", compact):
        raise ValueError("当前整季自动经营仅支持第一年春季新档到夏一读回")
    if not re.search(r"春|季|防风草|农场|种|经营", compact):
        raise ValueError("请提供第一年春季农场经营目标")

    end_date = end_date_override or _infer_end_date(compact)
    reserve_gold = _extract_gold(compact, "至少留|留款|预留|至少保留|保留", 0) or 0
    allow_ship = not re.search(r"(?:不|不要|禁止)(?:出货|卖|出售)", compact)
    allow_shop = not re.search(r"(?:不|不要|禁止)(?:买|购种|采购)", compact)
    retain_one = bool(re.search(r"留一份|保留一份|至少留[一1]份", compact))

    goals: list[SeasonGoal] = []

    def add_goal(goal_id: str, metric: str, deadline: str, value: bool | int = True) -> None:
        check = GoalCheck(metric=metric, operator="eq" if type(value) is bool else "gte", value=value)
        goals.append(
            SeasonGoal(
                id=goal_id,
                deadline=deadline,
                priority=len(goals) + 1,
                success=[check],
                prerequisites=[],
                alternatives=[],
            )
        )

    add_goal("claim_starter_gift", "parsnip_seeds_claimed", DAY_1, 15)
    add_goal("plant_starter_parsnips", "parsnip_tiles_planted", DAY_1, 15)
    add_goal("water_starter_parsnips", "parsnip_tiles_watered", DAY_1, 15)
    add_goal("reach_spring_2", "spring_2_reached", DAY_2, True)
    if end_date in {SPRING_5, SPRING_28, SUMMER_1}:
        add_goal("harvest_spring_5_parsnips", SPRING_5_HARVEST_METRIC, SPRING_5, True)
    if end_date in {SPRING_28, SUMMER_1}:
        add_goal("spring_28_closeout", "unsupported_spring_28_closeout", SPRING_28, True)
    if end_date == SUMMER_1:
        add_goal("summer_1_readback", "unsupported_summer_1_readback", SUMMER_1, True)

    constraints = [FESTIVAL_NORMAL_CONSTRAINT, f"{RESERVE_GOLD_PREFIX}{reserve_gold}"]
    if retain_one:
        constraints.append(RETAIN_ONE_CONSTRAINT)
    if not allow_ship:
        constraints.append(NO_SHIP_CONSTRAINT)
    if not allow_shop:
        constraints.append(NO_SHOP_CONSTRAINT)

    return SeasonPlan(
        source_text=source,
        start_date=DAY_1,
        end_date=end_date,
        goals=goals,
        constraints=constraints,
        unrecognized=[],
    )


def guide_options_from_plan(plan: SeasonPlan) -> dict[str, int | bool]:
    """Extract runtime options (reserve_gold, shipping, shopping, retention) from SeasonPlan constraints."""
    reserve_gold = 0
    for line in plan.constraints:
        if line.startswith(RESERVE_GOLD_PREFIX):
            raw = line.removeprefix(RESERVE_GOLD_PREFIX).strip()
            if raw.isdigit():
                reserve_gold = int(raw)
    return {
        "reserve_gold": reserve_gold,
        "allow_shipping": NO_SHIP_CONSTRAINT not in plan.constraints,
        "allow_shopping": NO_SHOP_CONSTRAINT not in plan.constraints,
        "retain_one_each": RETAIN_ONE_CONSTRAINT in plan.constraints,
    }
