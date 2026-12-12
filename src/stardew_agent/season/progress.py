"""从同一次运行的证据推导目标进度。"""

from collections.abc import Iterable, Mapping
from typing import Any

from .contracts import SeasonPlan, date_order


def summarize_progress(
    plan: SeasonPlan,
    records: Iterable[Mapping[str, Any]] = (),
    *,
    run_id: str | None = None,
    save_id: str | None = None,
    farmer_id: str | None = None,
    game_date: str | None = None,
) -> dict[str, Any]:
    scope = {"run_id": run_id, "save_id": save_id, "farmer_id": farmer_id}
    today = date_order(game_date) if game_date is not None else None
    start = date_order(plan.start_date) if plan.start_date is not None else None
    verified = {}
    for record in records:
        if not all(scope.values()):
            raise ValueError("读取执行记录需要运行、存档和农夫标识")
        if any(record.get(key) != value for key, value in scope.items()):
            continue
        if record.get("status") != "verified" or not record.get("operation_id"):
            continue
        record_date = record.get("game_date")
        if not isinstance(record_date, str):
            raise ValueError("已核实记录缺少游戏日期")
        date = date_order(record_date)
        if (start is not None and date < start) or (today is not None and date > today):
            continue
        evidence = record.get("evidence")
        metrics = evidence.get("metrics") if isinstance(evidence, Mapping) else None
        goal_id = record.get("goal_id")
        if isinstance(goal_id, str) and isinstance(metrics, Mapping):
            verified.setdefault(goal_id, []).append((date, record, metrics))

    goals = []
    next_deadlines = []
    for goal in sorted(plan.goals, key=lambda goal: goal.priority):
        deadline = date_order(goal.deadline) if goal.deadline is not None else None
        # 同一条后态记录必须满足全部条件，避免跨日拼接成虚假的成功。
        matches = [entry for entry in verified.get(goal.id, ())
                   if all(check.matches(entry[2].get(check.metric)) for check in goal.success)]
        evidence = None
        if matches:
            date, evidence, _ = min(matches, key=lambda entry: entry[0])
            status = "achieved_late" if deadline is not None and date > deadline else "achieved"
        elif today is not None and deadline is not None and today > deadline:
            status = "overdue"
        else:
            status = "pending"
            if goal.deadline is not None:
                next_deadlines.append(goal.deadline)
        goals.append({**goal.model_dump(), "status": status, "evidence": evidence})

    return {
        **scope,
        "game_date": game_date,
        "achieved": sum(goal["status"] == "achieved" for goal in goals),
        "total": len(goals),
        "next_deadline": min(next_deadlines, key=date_order, default=None),
        "goals": goals,
        "constraints": plan.constraints,
        "unrecognized": plan.unrecognized,
    }
