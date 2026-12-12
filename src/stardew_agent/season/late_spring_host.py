"""Continue the proven festival batch and present late-spring evidence."""

from ..host_economy import _mapping
from ..season_closeout import read_spring_closeout
from ..season_closeout_evidence import derive_spring_closeout_inputs
from ..season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, ReadTool, SeasonPaused
from ..season_strawberry_care import make_strawberry_care_decider, strawberry_harvest_progress
from ..season_spring_harvest import MARKER
from .contracts import (
    STRAWBERRY_QUANTITY_METRIC, STRAWBERRY_ROUNDS_METRIC, GoalCheck, SeasonPlan, date_order,
)
from .shopping_progress import journal_snapshot
from .spring13_host import spring13_farm_handoff, spring13_round_id
from .festival import _STRAWBERRY_SEED

STRAWBERRY_METRICS = {STRAWBERRY_ROUNDS_METRIC, STRAWBERRY_QUANTITY_METRIC}


def strawberry_check(check: GoalCheck) -> bool:
    return (check.metric in STRAWBERRY_METRICS and check.operator == "gte" and type(check.value) is int
            and check.value > 0 and (check.metric != STRAWBERRY_ROUNDS_METRIC or check.value <= 2))


def _batch(state: Data, plan: SeasonPlan, records: list[Data]) -> Data:
    booking = plan.spring13_festival
    assert booking is not None
    found = spring13_farm_handoff(state, records, round_id=spring13_round_id(records[0]["run_id"], booking.goal_id))
    if found is None or not found["handoff"]["purchase_operation_id"] or not found["handoff"]["quantity"]:
        raise SeasonPaused("late_spring_festival_handoff_unverified")
    return found


def make_late_spring_day_decider() -> Decide:
    async def decide(state, plan, records, read):
        batch = _batch(state, plan, records)
        care = make_strawberry_care_decider(
            prepared=batch["prepared"], purchase_operation_id=batch["handoff"]["purchase_operation_id"],
        )
        return await care(state, plan, records, read)

    return decide


def late_spring_progress(
    plan: SeasonPlan, records: list[Data], today: tuple[int, int, int] | None,
) -> tuple[Data, list[Data]]:
    until = plan.late_spring_until
    assert until is not None
    summary = {"through": until, "status": "pending", "rounds": None, "quantity": None, "plots": []}
    if (not records or records[0].get("status") != "started"
            or _mapping(records[0].get("evidence")).get("goals") != plan.model_dump(mode="json")):
        return summary, []
    cutoff = min(today, date_order(until)) if today is not None else date_order(until)
    records = [row for row in records if row.get("mode") == records[0].get("mode")]
    proofs = []
    for index, row in enumerate(records):
        date = row.get("game_date")
        status = row.get("status")
        details = _mapping(row.get("evidence"))
        try:
            if (not isinstance(date, str) or not (1, 0, 14) <= date_order(date) <= cutoff
                    or not (status == "completed" or status in COMPLETED_ACTION_STATUSES
                            and details.get("tool") in {"farm_sleep", "farm_harvest"})):
                continue
            state = dict(journal_snapshot(row, "after"))
            history = records[:index + 1]
            batch = _batch(state, plan, history)
            result = strawberry_harvest_progress(
                state, history, prepared=batch["prepared"], purchase_operation_id=batch["handoff"]["purchase_operation_id"],
            )
            if len(result["plots"]) != batch["handoff"]["quantity"]:
                continue
        except (KeyError, TypeError, ValueError, SeasonPaused):
            continue
        summary.update(result)
        if status == "completed" and date == until:
            summary["status"] = "completed"
        if (details.get("tool") == "farm_harvest"
                and _mapping(details.get(MARKER)).get("seed_id") == _STRAWBERRY_SEED):
            proofs.append({**row, "evidence": {**details, "metrics": {
                STRAWBERRY_ROUNDS_METRIC: result["rounds"], STRAWBERRY_QUANTITY_METRIC: result["quantity"],
            }, "purchase_operation_id": batch["handoff"]["purchase_operation_id"]}})
    return summary, proofs


async def spring28_inventory(
    plan: SeasonPlan, records: list[Data], read: ReadTool, *, run_id: str,
) -> Data:
    first = records[0] if records else {}
    if first.get("run_id") != run_id or _mapping(first.get("evidence")).get("goals") != plan.model_dump(mode="json"):
        raise SeasonPaused("spring_closeout_context_changed")
    save_id, farmer_id = first.get("save_id"), first.get("farmer_id")
    if not save_id or not farmer_id:
        raise SeasonPaused("spring_closeout_context_changed")
    inputs = derive_spring_closeout_inputs(records, run_id=run_id, save_id=save_id, farmer_id=farmer_id)
    report = await read_spring_closeout(
        read, retain_item_ids=inputs["retain_item_ids"], known_chests=inputs["known_chests"],
        reserve_gold=plan.summer_seed_reserve_gold,
    )
    if (report["save_id"], report["farmer_id"], report["game_date"]) != (save_id, farmer_id, plan.late_spring_until):
        raise SeasonPaused("spring_closeout_context_changed")
    return {**report, "retention_evidence": inputs["retention_evidence"], "chest_evidence": inputs["chest_evidence"]}
