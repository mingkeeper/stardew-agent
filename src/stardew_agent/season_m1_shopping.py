"""先完成 M1 农务，再把春季采购交给经济决策。"""

from dataclasses import replace

from .season.contracts import SeasonPlan
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, day_index
from .season_m1 import decide_m1
from .season_purchase import decide_spring_shopping


def make_m1_shopping_decider(run_id: str) -> Decide:
    """返回可传给 SeasonLoop(decide=...) 的决策函数。恢复时沿用原运行 ID。"""
    spring_2 = day_index("Spring 2, Year 1")

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        # 旧版计划和恢复日志可能没有 shopping 字段。
        shopping = getattr(plan, "shopping", None)
        if shopping is None or not shopping.targets:
            return await decide_m1(state, plan, records, read)

        today = day_index(state["game_date"])
        if today < spring_2:
            return await decide_m1(state, plan, records, read)
        goal = next((goal for goal in plan.goals if goal.id == shopping.goal_id), None)
        if goal is None:
            raise SeasonPaused("shopping_goal_missing")

        round_id = f"{run_id}:shopping:{goal.id}"
        shopping_started = any(
            row["status"] in COMPLETED_ACTION_STATUSES and row.get("run_id") == run_id
            and row.get("save_id") == state.get("save_key") and row.get("farmer_id") == state["player"]["farmer_id"]
            and (row.get("metadata") or {}).get("m1_shopping") == round_id for row in records
        )
        if not shopping_started:
            m1_action = await decide_m1(state, plan, records, read)
            if m1_action is not None:
                return m1_action

        if goal.deadline is None:
            raise SeasonPaused("shopping_deadline_missing")
        if today > day_index(goal.deadline):
            raise SeasonPaused("purchase_deadline_passed")
        action = decide_spring_shopping(state, records, shopping.targets, budget=shopping.budget,
                                        reserve_gold=shopping.reserve_gold, operation_id=round_id, goal_id=goal.id,
                                        minimum_mode=shopping.minimum_mode)
        if action is None:
            return None
        # 首个已观察的采购行程动作持久标记交接，后续在镇上不再重新安排浇水。
        return replace(action, metadata={**action.metadata, "m1_shopping": round_id})

    return decide
