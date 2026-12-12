"""从同一次运行的证据推导目标进度。"""

from collections.abc import Iterable, Mapping
from typing import Any

from ..season_mine_outing import mine_outing_progress
from ..season_loop import SeasonPaused
from ..season_spring_foraging import spring_foraging_completion
from .community_center_progress import COMMUNITY_METRICS, community_center_evidence, community_center_goal
from .contracts import (
    FISH_INCOME_METRICS,
    MINE_MATERIAL_METRICS, MOUNTAIN_FISH_METRIC, OPTIONAL_MINE_METRICS, PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC,
    SPRING_5_HARVEST_METRIC, SPRING_13_STRAWBERRY_METRIC,
    SPRING_FORAGING_METRIC, SUMMER_1, SUMMER_1_RELOAD_METRIC, SeasonGoal, SeasonPlan, date_order,
    purchased_crops_check, spring5_harvest_check,
)
from .fishing_income_progress import fishing_income_progress
from .fishing_progress import fishing_progress
from .harvest_progress import spring5_harvest_evidence
from .late_spring_host import STRAWBERRY_METRICS, late_spring_progress, strawberry_check
from .mine_progress import MINE_METRIC, first_mine_evidence, first_mine_goal
from .optional_mine_host import optional_mine_window, optional_mining_progress
from .purchased_crop_progress import purchased_crop_evidence
from .shopping_progress import SHOPPING_METRIC_TYPES, journal_snapshot, shopping_evidence
from .spring13_host import spring13_progress
from .spring_daily_progress import spring_daily_progress
from .willy_progress import WILLY_ROD_METRIC, willy_check, willy_evidence
from .wood_progress import WOOD_METRIC, wood_check, wood_gathered_evidence

_SPRING_2 = "Spring 2, Year 1"
_SPRING_2_METRICS = {"spring_2_reached", "spring_2_parsnip_tiles_watered"}


def _evidence_mode(record: Mapping[str, Any], evidence: Mapping[str, Any]) -> str:
    if record.get("mode") == "synthetic":
        return "synthetic"
    ref = evidence.get("ref")
    if record.get("mode") == "live" and isinstance(ref, str) and ref.strip():
        return "live"
    return "unverified"


def _in_report_window(value: object, today: tuple[int, int, int] | None) -> bool:
    try:
        return isinstance(value, str) and (today is None or date_order(value) <= today)
    except ValueError:
        return False


def unsupported_goal_metrics(plan: SeasonPlan, goal: SeasonGoal) -> list[str]:
    unsupported = goal.unsupported_metrics
    if all(wood_check(check) for check in goal.success if check.metric == WOOD_METRIC):
        unsupported = [metric for metric in unsupported if metric != WOOD_METRIC]
    if all(willy_check(check) for check in goal.success if check.metric == WILLY_ROD_METRIC):
        unsupported = [metric for metric in unsupported if metric != WILLY_ROD_METRIC]
    if all(spring5_harvest_check(check) for check in goal.success if check.metric == SPRING_5_HARVEST_METRIC):
        unsupported = [metric for metric in unsupported if metric != SPRING_5_HARVEST_METRIC]
    if plan.shopping is not None:
        for metric in (PURCHASED_PLANTING_METRIC, PURCHASED_CROPS_METRIC):
            if all(purchased_crops_check(check) for check in goal.success if check.metric == metric):
                unsupported = [name for name in unsupported if name != metric]
    if community_center_goal(goal):
        unsupported = [metric for metric in unsupported if metric not in COMMUNITY_METRICS]
    if first_mine_goal(goal):
        unsupported = [metric for metric in unsupported if metric != MINE_METRIC]
    if plan.mining is not None and goal.id == plan.mining.materials_goal_id:
        unsupported = [metric for metric in unsupported if metric not in MINE_MATERIAL_METRICS]
    if (optional := plan.authorized_optional_mining) is not None and goal.id == optional.goal_id and optional_mine_window(optional):
        unsupported = [metric for metric in unsupported if metric not in OPTIONAL_MINE_METRICS]
    if plan.spring13_festival is not None and goal.id == plan.spring13_festival.goal_id:
        unsupported = [metric for metric in unsupported if metric != SPRING_13_STRAWBERRY_METRIC]
    if plan.late_spring_until is not None and all(map(strawberry_check, goal.success)):
        unsupported = [metric for metric in unsupported if metric not in STRAWBERRY_METRICS]
    if goal.id == plan.summer1_reload_goal_id:
        unsupported = [metric for metric in unsupported if metric != SUMMER_1_RELOAD_METRIC]
    if goal == plan.spring_foraging_goal:
        unsupported = [metric for metric in unsupported if metric != SPRING_FORAGING_METRIC]
    if any(goal.id == booking.goal_id for booking in plan.fishing_bookings):
        unsupported = [metric for metric in unsupported if metric != MOUNTAIN_FISH_METRIC]
    if any(goal.id == booking.goal_id for booking in plan.authorized_fishing_income):
        unsupported = [metric for metric in unsupported if metric not in FISH_INCOME_METRICS]
    if plan.shopping is None or goal.id != plan.shopping.goal_id:
        return unsupported
    return [metric for metric in unsupported if any(
        check.metric == metric and type(check.value) is not SHOPPING_METRIC_TYPES.get(metric) for check in goal.success
    )]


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
    modes: set[str] = set()
    shopping_records = []
    willy_records = []
    harvest_records = []
    foraging_records = []
    foraging_goal = plan.spring_foraging_goal
    story_records = []
    fishing_records = []
    bookings = plan.fishing_bookings
    income_bookings = plan.authorized_fishing_income
    itinerary = plan.fishing_itinerary is not None
    mine_records = []
    optional = plan.authorized_optional_mining
    optional_window = optional_mine_window(optional) if optional is not None else None
    optional_records = []
    daily_records = []
    mine_goals = {goal.id for goal in plan.goals if first_mine_goal(goal)}
    wood_requested = any(wood_check(check) for goal in plan.goals for check in goal.success)
    wood_records = []
    story_goals = {goal.id for goal in plan.goals if community_center_goal(goal)}
    harvest_goals = {goal.id for goal in plan.goals if any(map(spring5_harvest_check, goal.success))}
    willy_goals = {goal.id for goal in plan.goals if any(map(willy_check, goal.success))}
    for record in records:
        if not all(scope.values()):
            raise ValueError("读取执行记录需要运行、存档和农夫标识")
        if any(record.get(key) != value for key, value in scope.items()):
            continue
        if optional_window is not None and _in_report_window(record.get("game_date"), today):
            optional_records.append(record)
        if wood_requested:
            wood_records.append(record)
        if foraging_goal is not None and _in_report_window(record.get("game_date"), today):
            foraging_records.append(record)
        if plan.spring_daily_until is not None:
            daily_records.append(record)
        if plan.shopping is not None:
            shopping_records.append(record)
        status = record.get("status")
        if status not in ("observed", "verified") and not (
            willy_goals or harvest_goals or story_goals or mine_goals or bookings or income_bookings
        ):
            continue
        record_date = record.get("game_date")
        operation_id = record.get("operation_id")
        has_operation = isinstance(operation_id, str) and bool(operation_id.strip())
        try:
            if not isinstance(record_date, str):
                raise ValueError("已核实记录缺少游戏日期")
            date = date_order(record_date)
        except ValueError:
            if status == "verified" and has_operation:
                raise
            modes.add("unverified")
            continue
        if (start is not None and date < start) or (today is not None and date > today):
            continue
        if willy_goals:
            willy_records.append(record)
        if harvest_goals:
            harvest_records.append(record)
        if story_goals:
            story_records.append(record)
        if mine_goals:
            mine_records.append(record)
        if bookings or income_bookings:
            fishing_records.append(record)
        if status not in ("observed", "verified"):
            continue
        evidence = record.get("evidence")
        if not isinstance(evidence, Mapping):
            modes.add("unverified")
            continue
        if status == "observed":
            modes.add(_evidence_mode(record, evidence) if isinstance(evidence.get("after"), Mapping) else "unverified")
            continue
        metrics = evidence.get("metrics")
        goal_id = record.get("goal_id")
        if not has_operation or not isinstance(goal_id, str) or not isinstance(metrics, Mapping):
            modes.add("unverified")
            continue
        modes.add(_evidence_mode(record, evidence))
        verified.setdefault(goal_id, []).append((date, record, metrics))

    shopping = shopping_evidence(plan, shopping_records, game_date)
    if shopping is not None:
        metrics = shopping["evidence"]["metrics"]
        verified.setdefault(shopping["goal_id"], []).append((date_order(shopping["game_date"]), shopping, metrics))
        modes.add(_evidence_mode(shopping, shopping["evidence"]))
    harvest = spring5_harvest_evidence(harvest_records)
    if harvest is not None:
        metrics = harvest["evidence"]["metrics"]
        for goal_id in harvest_goals:
            verified.setdefault(goal_id, []).append((date_order(harvest["game_date"]), {**harvest, "goal_id": goal_id}, metrics))
    fishing = []
    fish_proofs = {}
    fishing_dates = {}
    goals_by_id = {goal.id: goal for goal in plan.goals}
    for booking in bookings:
        goal_id = booking.goal_id
        outing, fish = fishing_progress(fishing_records, booking, goals_by_id[goal_id], run_id, itinerary=itinerary)
        fishing.append(outing)
        fishing_dates[goal_id] = booking.outing_date
        if fish is not None:
            metrics = fish["evidence"]["metrics"]
            fish_proofs[goal_id] = fish
            verified.setdefault(goal_id, []).append((date_order(fish["game_date"]), fish, metrics))
            modes.add(_evidence_mode(fish, fish["evidence"]))
    fishing_income = []
    income_proofs = {}
    for booking in income_bookings:
        goal = goals_by_id[booking.goal_id]
        report, proof = fishing_income_progress(fishing_records, booking, goal, run_id)
        fishing_income.append(report)
        if proof is not None:
            income_proofs[goal.id] = proof
            verified.setdefault(goal.id, []).append((date_order(proof["game_date"]), proof, proof["evidence"]["metrics"]))
            modes.add(_evidence_mode(proof, proof["evidence"]))
    mine = first_mine_evidence(mine_records, mine_goals)
    if mine is not None:
        metrics = mine["evidence"]["metrics"]
        for goal_id in mine_goals:
            verified.setdefault(goal_id, []).append((date_order(mine["game_date"]), {**mine, "goal_id": goal_id}, metrics))
        modes.add(_evidence_mode(mine, mine["evidence"]))
    mining = materials = None
    optional_report = optional_mining_progress(plan, optional_window, optional_records, run_id) if optional_window else None
    if optional_report is not None and optional_report["evidence_mode"] != "unverified":
        modes.add(optional_report["evidence_mode"])
    if plan.mining is not None:
        mining, materials = mine_outing_progress(plan, mine_records, mine)
        if materials is not None:
            metrics = materials["evidence"]["metrics"]
            verified.setdefault(materials["goal_id"], []).append((date_order(materials["game_date"]), materials, metrics))
            modes.add(_evidence_mode(materials, materials["evidence"]))
    festival = festival_proof = None
    if plan.spring13_festival is not None:
        relevant = [row for row in daily_records if _in_report_window(row.get("game_date"), today)]
        festival, festival_proof = spring13_progress(plan, relevant, run_id)
        if festival_proof is not None:
            metrics = festival_proof["evidence"]["metrics"]
            verified.setdefault(festival_proof["goal_id"], []).append((date_order(festival_proof["game_date"]), festival_proof, metrics))
            modes.add(_evidence_mode(festival_proof, festival_proof["evidence"]))
    late = None
    strawberry_proofs = []
    if plan.late_spring_until is not None:
        late, strawberry_proofs = late_spring_progress(plan, daily_records, today)
        modes.update(_evidence_mode(row, row["evidence"]) for row in strawberry_proofs)
    boundary = None
    if plan.summer1_reload_goal_id is not None:
        from .summer1_host import boundary_progress

        boundary, reload = boundary_progress(plan, daily_records, today)
        if "spring_closeout" in boundary:
            late["status"] = "completed"
        if reload is not None:
            metrics = {SUMMER_1_RELOAD_METRIC: True}
            evidence = {**reload, "goal_id": plan.summer1_reload_goal_id,
                        "evidence": {**reload["evidence"], "metrics": metrics}}
            verified[plan.summer1_reload_goal_id] = [(date_order(SUMMER_1), evidence, metrics)]
            modes.add(_evidence_mode(reload, reload["evidence"]))
    foraging_proof = None
    if foraging_records and foraging_goal is not None:
        started = foraging_records[0]
        if (started.get("status") == "started" and started["evidence"].get("goals") == plan.model_dump(mode="json")
                and all(row.get("mode") == started.get("mode") for row in foraging_records)):
            for row in reversed(foraging_records):
                if row.get("goal_id") != foraging_goal.id or row.get("status") not in {"verified", "observed"}:
                    continue
                try:
                    proof = spring_foraging_completion(
                        journal_snapshot(row, "after"), plan, foraging_records, run_id=run_id, goal=foraging_goal,
                    )
                except (KeyError, TypeError, ValueError, SeasonPaused):
                    break
                if proof is not None:
                    source = next(record for record in foraging_records if record["evidence"].get("ref") == proof["completion_ref"])
                    metrics = {SPRING_FORAGING_METRIC: True}
                    foraging_proof = {**source, "evidence": {**source["evidence"], "metrics": metrics, "spring_foraging": proof}}
                    verified.setdefault(foraging_goal.id, []).append(
                        (date_order(proof["completion_date"]), foraging_proof, metrics)
                    )
                    modes.add(_evidence_mode(source, source["evidence"]))
                    break
    goals = []
    next_deadlines = []
    wood = wood_gathered_evidence(wood_records, start_date=plan.start_date, game_date=game_date)
    if wood:
        modes.add(_evidence_mode(wood[-1], wood[-1]["evidence"]))
    wood_by_sample = {(row["evidence"]["after"]["session_id"], row["evidence"]["after"]["seq"]): row for row in wood}

    def wood_at(row: Mapping[str, Any]) -> Mapping[str, Any]:
        after = row["evidence"].get("after") or {}
        if not isinstance(after, Mapping) or not isinstance(after.get("session_id"), str) or type(after.get("seq")) is not int:
            return {}
        proof = wood_by_sample.get((after["session_id"], after["seq"]))
        if proof and row["game_date"] == proof["game_date"] and after == proof["evidence"]["after"]:
            return proof["evidence"]
        return {}

    for goal in sorted(plan.goals, key=lambda goal: goal.priority):
        due = fishing_dates[goal.id] if itinerary and goal.id in fishing_dates else goal.deadline
        deadline = date_order(due) if due is not None else None
        unsupported = unsupported_goal_metrics(plan, goal)
        checks_wood = any(wood_check(check) for check in goal.success)
        willy = willy_evidence(goal.id, willy_records) if goal.id in willy_goals else None
        received = willy[1] if willy is not None and willy[0] else None
        if received is not None:
            verified.setdefault(goal.id, []).append((date_order(received["game_date"]), received, received["evidence"]["metrics"]))
            modes.add(_evidence_mode(received, received["evidence"]))
        planted = None
        if (plan.shopping is not None and shopping is not None
                and (deadline is None or date_order(shopping["game_date"]) <= deadline)
                and any(map(purchased_crops_check, goal.success))):
            water = any(check.metric == PURCHASED_CROPS_METRIC for check in goal.success)
            planted = purchased_crop_evidence(plan.shopping, shopping, shopping_records, goal.id, water=water)
            if planted is not None:
                metrics = planted["evidence"]["metrics"]
                verified.setdefault(goal.id, []).append((date_order(planted["game_date"]), planted, metrics))
                modes.add(_evidence_mode(planted, planted["evidence"]))
        story = community_center_evidence(goal, story_records) if goal.id in story_goals else None
        if story is not None:
            metrics = story["evidence"]["metrics"]
            verified.setdefault(goal.id, []).append((date_order(story["game_date"]), story, metrics))
            modes.add(_evidence_mode(story, story["evidence"]))
        candidates = verified.get(goal.id, ())
        if all(map(strawberry_check, goal.success)):
            candidates = [
                (date_order(row["game_date"]), {**row, "goal_id": goal.id}, row["evidence"]["metrics"])
                for row in strawberry_proofs
            ]
        if checks_wood and all(wood_check(check) for check in goal.success):
            candidates = [
                (date_order(row["game_date"]), {**row, "goal_id": goal.id}, row["evidence"]["metrics"]) for row in wood
            ]
        # 同一条后态记录必须满足全部条件，避免跨日拼接成虚假的成功。
        matches = [
            entry for entry in candidates
            if all(
                (check.metric not in SHOPPING_METRIC_TYPES or entry[1] is shopping)
                and (check.metric != WILLY_ROD_METRIC or entry[1] is received)
                and (check.metric != MOUNTAIN_FISH_METRIC or entry[1] is fish_proofs.get(goal.id))
                and (check.metric not in FISH_INCOME_METRICS or entry[1] is income_proofs.get(goal.id))
                and (check.metric != MINE_METRIC or mine is not None and entry[1]["evidence"] is mine["evidence"])
                and (check.metric not in MINE_MATERIAL_METRICS or entry[1] is materials)
                and (check.metric != SPRING_13_STRAWBERRY_METRIC or entry[1] is festival_proof)
                and (check.metric != SPRING_FORAGING_METRIC or entry[1] is foraging_proof)
                and (check.metric not in COMMUNITY_METRICS or entry[1] is story)
                and (check.metric not in {PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC} or entry[1] is planted)
                and (check.metric != SPRING_5_HARVEST_METRIC or harvest is not None
                     and entry[1]["evidence"] is harvest["evidence"])
                and (check.metric not in _SPRING_2_METRICS or entry[1]["game_date"] == _SPRING_2)
                and check.matches(wood_at(entry[1]).get("metrics", {}).get(WOOD_METRIC)
                                  if check.metric == WOOD_METRIC else entry[2].get(check.metric))
                for check in goal.success
            )
        ]
        evidence = None
        if unsupported:
            status = "unsupported"
        elif optional_report is not None and goal.id == optional_window.goal_id:
            # Handling a conditional window, even with receipts, is not a quantity target.
            status = optional_report["status"]
        elif matches:
            date, evidence, _ = min(matches, key=lambda entry: entry[0])
            status = "achieved_late" if deadline is not None and date > deadline else "achieved"
            if checks_wood:
                proof = wood_at(evidence)
                detail = evidence["evidence"]
                evidence = {**evidence, "evidence": {
                    **detail, "metrics": {**detail["metrics"], **proof["metrics"]},
                    "wood_pickup_windows": proof["wood_pickup_windows"],
                }}
        elif willy is not None and not willy[0]:
            status, evidence = "already_owned", willy[1]
            modes.add(_evidence_mode(evidence, evidence["evidence"]))
        elif today is not None and deadline is not None and today > deadline:
            status = "overdue"
        else:
            status = "pending"
            if due is not None:
                next_deadlines.append(due)
        goals.append({**goal.model_dump(), "status": status, "evidence": evidence, "unsupported_metrics": unsupported})

    result = {
        **scope,
        "game_date": game_date,
        "evidence_mode": "mixed" if len(modes) > 1 else next(iter(modes), "unverified"),
        "live_acceptance": "not_evaluated",
        "achieved": sum(goal["status"] == "achieved" for goal in goals),
        "total": len(goals),
        "next_deadline": min(next_deadlines, key=date_order, default=None),
        "goals": goals,
        "constraints": plan.constraints,
        "unrecognized": plan.unrecognized,
    }
    if itinerary:
        result["fishing_itinerary"] = fishing
    elif fishing:
        result["fishing"] = fishing[0]
    if optional_report is not None:
        result["optional_mining"] = optional_report
    if fishing_income:
        result["fishing_income"] = fishing_income
    if wood_requested:
        last = wood[-1]["evidence"] if wood else {}
        result["wood_gathering"] = {"verified_quantity": last.get("metrics", {}).get(WOOD_METRIC, 0),
                                    "pickup_windows": last.get("wood_pickup_windows", [])}
    if mining is not None:
        result["mining"] = mining
    if plan.spring_daily_until is not None:
        result["spring_daily"] = spring_daily_progress(plan, daily_records, game_date)
    if festival is not None:
        result["spring13_festival"] = festival
    if late is not None:
        result["late_spring"] = late
    if boundary is not None:
        result["spring_boundary"] = boundary
    if plan.shopping is not None:
        due = plan.shopping_deadline
        status = "overdue" if today is not None and due is not None and today > date_order(due) else "pending"
        result["shopping"] = {"goal_id": plan.shopping.goal_id,
                              "status": "achieved" if shopping is not None else status, "evidence": shopping}
    return result
