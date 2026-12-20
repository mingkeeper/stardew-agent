"""Connect the observed farm capacity, Egg Festival and evening planting."""

import asyncio
from dataclasses import replace

from ..host_economy import _mapping, _newer, _number
from ..season_fishing import _clock_minutes, _observed_route
from ..season_loop import COMPLETED_ACTION_STATUSES, CallTool, Data, Decide, ReadTool, SeasonPaused, ref
from ..season_m2_farm import _purchased_water
from ..season_purchased_crops import purchased_crop_targets
from ..season_strawberry_farm import decide_strawberry_planting, prepare_strawberry_farm
from .contracts import SPRING_13, SPRING_13_STRAWBERRY_METRIC, SeasonPlan, Spring13Festival
from .egg_festival import _CAPACITY_CLAUSE, check_capacity_spending, make_spring13_festival_policy, spring13_festival_handoff
from .shopping_progress import journal_snapshot

SPRING13_PREPARED = "spring13_prepared"
# Native Egg Festival departure observed in docs/validation/m1-spring13.md.
_RETURN_ENTRY = {"map_id": "Farm", "x": 64, "y": 15}
_PREPARE_BY, _RETURN_BY, _FINISH_BY = 1230, 2330, 2540


def spring13_round_id(run_id: str, goal_id: str) -> str:
    return f"{run_id}:spring13:{goal_id}"


def _manifest(records: list[Data], round_id: str) -> Data | None:
    matches = [row for row in records if row.get("status") == "intent" and row.get("game_date") == SPRING_13
               and _mapping(_mapping(row.get("metadata")).get(SPRING13_PREPARED)).get("round_id") == round_id]
    if not matches:
        return None
    if len(matches) != 1:
        raise SeasonPaused("strawberry_farm_manifest_changed")
    row = matches[0]
    data = row["metadata"][SPRING13_PREPARED]
    snapshot = journal_snapshot(row, "before")
    if (row["evidence"].get("tool") != "travel_to" or row["metadata"].get("festival_phase") != "travel"
            or _mapping(row["evidence"]["arguments"].get("target")).get("map_id") != "BusStop"
            or data.get("run_id") != row["run_id"] or data.get("save_id") != row["save_id"]
            or data.get("farmer_id") != row["farmer_id"] or data.get("session_id") != snapshot["session_id"]
            or snapshot["map_id"] != "Farm" or data.get("return_entry") != _RETURN_ENTRY
            or type(data.get("seq")) is not int or data["seq"] >= snapshot["seq"]
            or type(data.get("capacity")) is not int or data["capacity"] < 0):
        raise SeasonPaused("strawberry_farm_manifest_changed")
    return data


def _handoff(records: list[Data], round_id: str) -> Data | None:
    for row in records:
        metadata = _mapping(row.get("metadata"))
        if (row.get("status") in COMPLETED_ACTION_STATUSES and row.get("game_date") == SPRING_13
                and metadata.get("festival_phase") == "exit"
                and _mapping(metadata.get("spring13_festival")).get("round_id") == round_id):
            return spring13_festival_handoff(dict(journal_snapshot(row, "after")), records, round_id=round_id)
    return None


def spring13_farm_handoff(state: Data, records: list[Data], *, round_id: str) -> Data | None:
    """Read the original verified return and manifest even after seeds were used."""
    if not records:
        return None
    scope = (records[0].get("run_id"), state.get("save_key"), _mapping(state.get("player")).get("farmer_id"),
             records[0].get("mode"))
    if not all(scope):
        return None
    relevant = [row for row in records if (row.get("run_id"), row.get("save_id"), row.get("farmer_id"), row.get("mode")) == scope]
    prepared = _manifest(relevant, round_id)
    handoff = _handoff(relevant, round_id) if prepared is not None else None
    return {"prepared": prepared, "handoff": handoff} if handoff is not None else None


async def _wait_until_entry(state: Data, read: ReadTool) -> Data:
    clock = _clock_minutes(state.get("game_time"))
    if clock is None:
        raise SeasonPaused("festival_entry_time_unknown")
    if clock >= 9 * 60:
        return state
    timer = asyncio.get_running_loop().time
    end, idle = timer() + 180, timer() + 18
    while (remaining := min(end, idle) - timer()) > 0:
        await asyncio.sleep(min(1, remaining))
        if timer() >= min(end, idle):
            break
        # Let the transport finish its bounded read, but do not act on a late frame.
        reply = await read("observe", {})
        if timer() >= min(end, idle):
            break
        fresh = _mapping(reply.get("observation"))
        now = _clock_minutes(fresh.get("game_time"))
        event = _mapping(_mapping(fresh.get("social")).get("event_state"))
        if (not _newer(state, fresh) or now is None or now < clock or ref(fresh["player"]) != ref(state["player"])
                or fresh.get("menu") is not None or fresh.get("menu_state")
                or event.get("active") is not False or event.get("controllable") is not True):
            raise SeasonPaused("festival_entry_wait_changed")
        if now >= 9 * 60:
            return dict(fresh)
        if now > clock:
            idle = timer() + 18
        state, clock = fresh, now
    raise SeasonPaused("festival_entry_not_open")


def make_spring13_host(call_tool: CallTool, booking: Spring13Festival, run_id: str) -> tuple[Decide, CallTool]:
    return _make_spring13_host(call_tool, run_id=run_id, **booking.model_dump())


def make_capacity_based_spring13_host(
    call_tool: CallTool, *, run_id: str, goal_id: str, source_clause: str, reserve_gold: int, budget: int | None = None,
) -> tuple[Decide, CallTool]:
    """Use the host's explicit capacity-spend authorization and current reserve."""
    if (not run_id or not goal_id or source_clause != _CAPACITY_CLAUSE or _number(reserve_gold) is None
            or (budget is not None and _number(budget) is None)):
        raise ValueError("按当晚容量购种须明确原文授权、目标、当期留款与适用的消费上限")
    return _make_spring13_host(call_tool, run_id=run_id, goal_id=goal_id, budget=budget, reserve_gold=reserve_gold,
                               capacity_spending_clause=source_clause)


def _make_spring13_host(
    call_tool: CallTool, *, run_id: str, goal_id: str, budget: int | None, reserve_gold: int,
    capacity_spending_clause: str | None = None,
) -> tuple[Decide, CallTool]:
    round_id = spring13_round_id(run_id, goal_id)
    festival_decide = None
    dispatch = call_tool

    async def call(tool: str, args: Data):
        return await dispatch(tool, args)

    async def decide(state, plan, records, read):
        nonlocal festival_decide, dispatch
        if capacity_spending_clause is not None:
            check_capacity_spending(plan, goal_id, capacity_spending_clause)
        if (recovered := spring13_farm_handoff(state, records, round_id=round_id)) is not None:
            handoff = recovered["handoff"]
            if not handoff["quantity"]:
                raise SeasonPaused("festival_no_purchase")
            return decide_strawberry_planting(
                state, records, prepared=recovered["prepared"], purchase_operation_id=handoff["purchase_operation_id"],
            )

        prepared = _manifest(records, round_id)
        fresh = prepared is None
        if fresh:
            if state["map_id"] == "FarmHouse":
                return _observed_route(state, {"FarmHouse": ("Farm",)}, reason="festival_route_unavailable")
            targets = purchased_crop_targets(state, plan, records)
            if targets and state["map_id"] == "Farm":
                care = await _purchased_water(state, targets, records, read)
                if care is not None:
                    return care
            action, prepared = prepare_strawberry_farm(
                state, records, round_id=round_id, return_entry=_RETURN_ENTRY, return_by=_RETURN_BY,
                prepare_by=_PREPARE_BY, finish_by=_FINISH_BY,
            )
            if action is not None:
                return action
            ready = await _wait_until_entry(state, read)
            if ready is not state:
                state = ready
                action, prepared = prepare_strawberry_farm(
                    state, records, round_id=round_id, return_entry=_RETURN_ENTRY, return_by=_RETURN_BY,
                    prepare_by=_PREPARE_BY, finish_by=_FINISH_BY,
                )
                if action is not None:
                    return action
            prepared = {**prepared, "return_entry": _RETURN_ENTRY}

        if festival_decide is None or fresh:
            festival_decide, dispatch, _ = make_spring13_festival_policy(
                call_tool, goal_id=goal_id, budget=budget, reserve_gold=reserve_gold,
                capacity_spending_clause=capacity_spending_clause, round_id=round_id, plant_capacity=prepared["capacity"],
                return_entry=prepared["return_entry"], return_by=_RETURN_BY,
            )
        action = await festival_decide(state, plan, records, read)
        if action is None:
            raise SeasonPaused("festival_return_unverified")
        return replace(action, metadata={**action.metadata, SPRING13_PREPARED: prepared}) if fresh else action

    return decide, call


def spring13_progress(plan: SeasonPlan, records: list[Data], run_id: str | None) -> tuple[Data, Data | None]:
    booking = plan.spring13_festival
    assert booking is not None
    summary = {"date": SPRING_13, "status": "pending", "capacity": None, "purchased": None, "returned_at": None}
    if (not run_id or not records or records[0].get("status") != "started"
            or _mapping(records[0].get("evidence")).get("goals") != plan.model_dump(mode="json")):
        return summary, None
    records = [row for row in records if row.get("mode") == records[0].get("mode")]
    round_id = spring13_round_id(run_id, booking.goal_id)
    try:
        prepared = _manifest(records, round_id)
        if prepared is None:
            return summary, None
        summary["capacity"] = prepared["capacity"]
        handoff = _handoff(records, round_id)
        if handoff is None:
            return summary, None
        summary.update(purchased=handoff["quantity"], returned_at=handoff["returned_at"])
        if not handoff["quantity"]:
            return summary, None
        batch = f"{round_id}:strawberries:{handoff['purchase_operation_id']}"
        for row in reversed(records):
            if row.get("game_date") != SPRING_13:
                continue
            if row.get("status") != "completed" and not (
                row.get("status") in COMPLETED_ACTION_STATUSES
                and _mapping(row.get("metadata")).get("spring_planting_batch") == batch
                and row["evidence"].get("tool") in {"farm_plant", "farm_water"}
                and row["evidence"].get("verified_by") == "observation"
            ):
                continue
            state = dict(journal_snapshot(row, "after"))
            history = records[:records.index(row) + 1]
            if decide_strawberry_planting(state, history, prepared=prepared,
                                          purchase_operation_id=handoff["purchase_operation_id"]) is None:
                summary["status"] = "completed"
                return summary, {**row, "goal_id": booking.goal_id, "evidence": {
                    **row["evidence"], "metrics": {SPRING_13_STRAWBERRY_METRIC: True},
                    "purchase_operation_id": handoff["purchase_operation_id"],
                    "return_evidence_ref": handoff["return_evidence_ref"],
                }}
    except (KeyError, TypeError, ValueError, SeasonPaused):
        pass
    return summary, None
