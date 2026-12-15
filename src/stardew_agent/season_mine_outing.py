"""Compose first-floor entry, materials, and a witnessed return on one SeasonLoop."""

from collections.abc import Callable, Mapping
from dataclasses import replace
from math import isfinite
from pathlib import Path
from typing import Literal

from .host_economy import _mapping, _newer, _number, _rows
from .season.contracts import MINE_COAL_METRIC, MINE_COPPER_METRIC, SeasonPlan, date_order
from .season.mine_host import _return_from_mine
from .season.mine_progress import first_mine_evidence, first_mine_goal
from .season.shopping_progress import journal_snapshot
from .season_first_mine import _FIRST_FLOOR, _LOBBY, decide_first_mine_entry
from .season_fishing import _clock_minutes
from .season_loop import COMPLETED_ACTION_STATUSES, CallTool, Data, Decide, SeasonLoop, SeasonPaused
from .season_mine_materials import _ACTION_MINUTES, _COAL, _COPPER, _MARKER, _mine_materials_policy, _restore, _stock

_RETURN = "mine_outing_return"
_RETREAT = {"mine_materials_deadline_passed", "mine_materials_time_limit", "mine_materials_energy_limit",
            "mine_materials_hit_budget", "mine_materials_no_source"}


def _lobby_visit(state: Mapping) -> str | None:
    player = _mapping(state.get("player"))
    mine = _mapping(state.get("mining"))
    event = _mapping(_mapping(state.get("social")).get("event_state"))
    visit = mine.get("visit_id")
    if (state.get("map_id") == player.get("map_id") == _LOBBY and _number(mine.get("floor")) == 0
            and isinstance(visit, str) and visit and all(_number(player.get(axis)) is not None for axis in ("x", "y"))
            and event.get("active") is False and event.get("controllable") is True
            and state.get("menu") is None and not state.get("menu_state")):
        return visit
    return None


def _return_frame(records: list[Data], intent: Data, settings: Data, current: Data | None = None) -> Mapping | None:
    key = intent["operation_id"]
    receipt = next((row for row in records if row["status"] == "receipt" and row["operation_id"] == key), None)
    done = next((row for row in records if row["status"] in COMPLETED_ACTION_STATUSES
                 and row["operation_id"] == key), None)
    try:
        if intent["metadata"][_RETURN]["settings"] != settings or not receipt or not done:
            return None
        before, after = journal_snapshot(intent, "before"), journal_snapshot(done, "after")
        ticket = _mapping(receipt["evidence"].get("receipt"))
        arrived = _mapping(ticket.get("after"))
        args = intent["evidence"]["arguments"]
        mine = _mapping(before.get("mining"))
        visit = _lobby_visit(after)
        verified = (
            intent["goal_id"] == settings["materials_goal_id"]
            and intent["evidence"]["tool"] == "mine_transition" and args["destination_level"] == 0
            and before.get("map_id") == _mapping(before.get("player")).get("map_id") == _FIRST_FLOOR
            and _number(mine.get("floor")) == 1 and mine.get("visit_id") == args["visit_id"]
            and bool(visit) and visit != args["visit_id"] and (current is None or visit == _lobby_visit(current))
            and _newer(before, after)
            and any(portal.get("kind") == "exit" and portal.get("id") == args["target_id"]
                    and portal.get("target") == args["target"] and _number(portal.get("destination_level")) == 0
                    for portal in _rows(mine.get("transitions")) or ())
            and ticket.get("status") == "succeeded" and ticket.get("reason") == "mine_arrived"
            and ticket.get("target") == args["target"] and _number(arrived.get("floor")) == 0
            and arrived.get("visit_id") == visit
            and all(ticket.get(field) == args[field] for field in ("operation_id", "session_id", "control_epoch"))
        )
        return after if verified else None
    except (KeyError, TypeError, ValueError, SeasonPaused):
        return None


def _work_clock(return_minutes: int) -> int:
    hours, minutes = divmod(return_minutes - _ACTION_MINUTES, 60)
    return hours * 100 + minutes


def mine_outing_progress(plan: SeasonPlan, records: list[Data], entry: Data | None) -> tuple[Data, Data | None]:
    """Read the verified gains and lobby handoff from an already scoped journal."""
    booking = plan.mining
    assert booking is not None
    targets = plan.mining_targets
    required = {_COPPER: targets.get(MINE_COPPER_METRIC, 0), _COAL: targets.get(MINE_COAL_METRIC, 0)}
    deadline = _clock_minutes(booking.return_by)
    settings = {"required": required, "max_hits": booking.max_hits, "finish_by": _work_clock(deadline),
                "stamina_reserve": booking.stamina_reserve}
    exit_settings = {**booking.model_dump(), "copper": required[_COPPER], "coal": required[_COAL]}
    material_rows = [row for row in records if row.get("goal_id") == booking.materials_goal_id]
    ledger = _restore([], booking.materials_goal_id, settings)
    try:
        if entry is not None:
            entered = journal_snapshot(entry, "after")
            visit = _mapping(entered["mining"]).get("visit_id")
            operations = set()
            for row in material_rows:
                if row.get("mode") != entry.get("mode"):
                    raise SeasonPaused("mine_materials_receipt_unverified")
                if _MARKER not in _mapping(row.get("metadata")):
                    continue
                status = row.get("status")
                if status == "intent":
                    operation = row.get("operation_id")
                    if not operation or operation in operations:
                        raise SeasonPaused("mine_materials_receipt_unverified")
                    operations.add(operation)
                if status == "intent" or status in COMPLETED_ACTION_STATUSES:
                    frame = journal_snapshot(row, "before" if status == "intent" else "after")
                    if (frame["game_date"] != entered["game_date"]
                            or _mapping(frame["mining"]).get("visit_id") != visit):
                        raise SeasonPaused("mine_materials_receipt_unverified")
            ledger = _restore(material_rows, booking.materials_goal_id, settings)
    except (KeyError, TypeError, ValueError, SeasonPaused):
        ledger.pause = "mine_materials_receipt_unverified"
    collected = {item: ledger.collected[item] for item in required}
    missing = {item: max(0, quantity - collected[item]) for item, quantity in required.items()}
    summary = {"goal_id": booking.materials_goal_id, "collected": collected, "missing": missing,
               "hits_confirmed": ledger.hits, "hit_budget": booking.max_hits, "returned_to_lobby": False,
               "reason": ledger.pause}
    exits = [row for row in material_rows if row.get("status") == "intent" and _RETURN in _mapping(row.get("metadata"))]
    if len(exits) != 1 or entry is None:
        return summary, None
    exit_row = exits[0]
    # Entries, mining operations and both sides of the return must share one evidence mode.
    if any(row.get("mode") != entry.get("mode") for row in material_rows):
        return summary, None
    arrived = _return_frame(material_rows, exit_row, exit_settings)
    if arrived is None:
        return summary, None
    summary["returned_to_lobby"] = True
    try:
        before = journal_snapshot(exit_row, "before")
        entered = journal_snapshot(entry, "after")
        goal_deadline = next(goal.deadline for goal in plan.goals if goal.id == booking.materials_goal_id)
        if (before["game_date"] != entered["game_date"] or ledger.hits > booking.max_hits
                or _mapping(before["mining"]).get("visit_id") != _mapping(entered["mining"]).get("visit_id")
                or ledger.expected is not None and _stock(before) != ledger.expected
                or _stock(before) != _stock(arrived)):
            raise SeasonPaused("mine_outing_return_unverified")
        if date_order(arrived["game_date"]) > date_order(goal_deadline):
            raise SeasonPaused("mine_materials_deadline_passed")
        arrived_at = _clock_minutes(arrived.get("game_time"))
        if arrived_at is None or arrived_at > deadline:
            raise SeasonPaused("mine_outing_return_time_unverified" if arrived_at is None else "mine_outing_return_late")
        reason = summary["reason"] or exit_row["metadata"][_RETURN]["shortfall"]
        if reason or any(missing.values()):
            raise SeasonPaused(reason or "mine_materials_completion_unverified")
    except (KeyError, TypeError, ValueError, SeasonPaused) as error:
        summary["reason"] = str(error) if isinstance(error, SeasonPaused) else "mine_outing_return_unverified"
        return summary, None
    done = next(row for row in material_rows if row["status"] in COMPLETED_ACTION_STATUSES
                and row["operation_id"] == exit_row["operation_id"])
    metrics = {metric: collected[item] for metric, item in ((MINE_COPPER_METRIC, _COPPER), (MINE_COAL_METRIC, _COAL))}
    return summary, {**done, "evidence": {**done["evidence"], "metrics": metrics}}


def make_mine_outing_policy(
    call_tool: CallTool, plan: SeasonPlan, *, run_id: str,
    entry_goal_id: str, materials_goal_id: str, copper: int, coal: int, max_hits: int, return_by: int,
    stamina_reserve: int = 10, _optional_window: Data | None = None,
) -> tuple[Decide, CallTool, Callable[..., Data]]:
    """Return the decision, guarded tool call and lobby-handoff report for one SeasonLoop."""
    entry = next((goal for goal in plan.goals if goal.id == entry_goal_id
                  and (_optional_window is not None or first_mine_goal(goal))), None)
    deadline = _clock_minutes(return_by)
    if (entry is None or (entry_goal_id == materials_goal_id) != (_optional_window is not None)
            or deadline is None or deadline < 360 + _ACTION_MINUTES):
        raise ValueError("需指定独立的矿井进入及采集目标，并为返回大厅保留时间")
    latest_work = deadline - _ACTION_MINUTES
    finish_by = _work_clock(deadline)
    settings = {"entry_goal_id": entry_goal_id, "materials_goal_id": materials_goal_id, "copper": copper,
                "coal": coal, "max_hits": max_hits, "return_by": return_by, "stamina_reserve": stamina_reserve}
    if _optional_window is not None:
        settings["optional_window"] = _optional_window
    latest = None

    def entry_limits(state: Data) -> None:
        clock = _clock_minutes(state.get("game_time"))
        energy = _mapping(state.get("player")).get("energy")
        if clock is None or clock + _ACTION_MINUTES > latest_work:
            raise SeasonPaused("mine_materials_time_limit")
        if type(energy) not in (int, float) or not isfinite(energy) or energy < stamina_reserve:
            raise SeasonPaused("mine_materials_energy_limit")

    async def observe_call(tool: str, args: Data):
        nonlocal latest
        if tool == "mine_transition" and args["destination_level"] == 1:
            if latest is None or _lobby_visit(latest) != args["visit_id"]:
                raise SeasonPaused("mine_outing_entry_unverified")
            entry_limits(latest)
        response = await call_tool(tool, args)
        if tool == "observe":
            payload = response if isinstance(response, dict) else response.structuredContent
            latest = payload.get("observation") if isinstance(payload, dict) and payload.get("ok") is True else None
        return response

    collect, fenced_call, material_report = _mine_materials_policy(
        observe_call, plan, goal_id=materials_goal_id, copper=copper, coal=coal, max_hits=max_hits,
        finish_by=finish_by, stamina_reserve=stamina_reserve, optional_window=_optional_window,
    )

    def scoped(records: list[Data], state: Data) -> list[Data]:
        return [row for row in records if (row.get("run_id"), row.get("save_id"), row.get("farmer_id"))
                == (run_id, state["save_key"], state["player"]["farmer_id"])]

    def return_intent(records: list[Data]) -> Data | None:
        return next((row for row in records if row["status"] == "intent" and row["goal_id"] == materials_goal_id
                     and _RETURN in row["metadata"]), None)

    async def decide(state, plan, records, read):
        relevant = scoped(records, state)
        previous_exit = return_intent(relevant)
        if previous_exit:
            if _return_frame(relevant, previous_exit, settings, state if _optional_window is None else None) is not None:
                return None
            raise SeasonPaused("mine_outing_return_unverified")

        first = first_mine_evidence(relevant, {entry_goal_id})
        if first is None:
            today = date_order(state["game_date"])
            if (plan.start_date and today < date_order(plan.start_date)
                    or plan.end_date and today > date_order(plan.end_date)
                    or entry.deadline and today > date_order(entry.deadline)):
                raise SeasonPaused("mine_goal_outside_dates")
            action = await decide_first_mine_entry(state, relevant, read, goal_id=entry_goal_id)
            if action is None:
                raise SeasonPaused("mine_outing_entry_unverified")
            if action.tool == "mine_transition":
                entry_limits(state)
            return action

        entered = journal_snapshot(first, "after")
        if (state.get("map_id") != _FIRST_FLOOR or _mapping(state.get("mining")).get("visit_id")
                != _mapping(entered.get("mining")).get("visit_id")):
            raise SeasonPaused("mine_outing_floor_changed")
        shortfall = None
        try:
            action = await collect(state, plan, relevant, read)
        except SeasonPaused as error:
            if str(error) not in _RETREAT:
                raise
            shortfall, action = str(error), None
        if action is not None:
            return action
        exit_action = _return_from_mine(state)
        if exit_action is None:
            raise SeasonPaused("mine_outing_return_unverified")
        return replace(exit_action, goal_id=materials_goal_id,
                       metadata={_RETURN: {"settings": settings, "shortfall": shortfall}})

    def report(result: Data, records: list[Data], *, observed: Data | None = None) -> Data:
        progress = material_report(result, records, allow_shortfall=True)
        state = observed if observed is not None else latest
        relevant = scoped(records, state) if state is not None else []
        exit_row = return_intent(relevant)
        if _optional_window is not None:
            arrived = _return_frame(relevant, exit_row, settings) if exit_row else None
            if arrived is None:
                return {**progress, "returned_to_lobby": False}
            arrived_at = _clock_minutes(arrived.get("game_time"))
            reason = "mine_outing_return_time_unverified" if arrived_at is None else (
                "mine_outing_return_late" if arrived_at > deadline else None)
            try:
                if _stock(journal_snapshot(exit_row, "before")) != _stock(arrived):
                    raise SeasonPaused("mine_materials_inventory_changed")
            except SeasonPaused as error:
                reason = reason or str(error)
            return {**progress, "returned_to_lobby": True, "returned_on_time": reason is None,
                    "return_ref": next(row["evidence"]["ref"] for row in relevant
                                       if row["operation_id"] == exit_row["operation_id"] and row["status"] in COMPLETED_ACTION_STATUSES),
                    "stop_reason": exit_row["metadata"][_RETURN]["shortfall"], "return_reason": reason}
        if result["status"] != "completed":
            return {**progress, "returned_to_lobby": False}
        arrived = _return_frame(relevant, exit_row, settings, latest) if exit_row and latest else None
        if arrived is None:
            return {**progress, "status": "paused", "reason": "mine_outing_return_unverified", "returned_to_lobby": False}
        if progress["status"] == "completed":
            shortfall = exit_row["metadata"][_RETURN]["shortfall"]
            try:
                arrived_at = _clock_minutes(arrived.get("game_time"))
                if arrived_at is None or arrived_at > deadline:
                    raise SeasonPaused("mine_outing_return_time_unverified" if arrived_at is None else "mine_outing_return_late")
                if _stock(journal_snapshot(exit_row, "before")) != _stock(latest):
                    raise SeasonPaused("mine_materials_inventory_changed")
                if shortfall or any(progress["missing"].values()):
                    raise SeasonPaused(shortfall or "mine_materials_completion_unverified")
            except SeasonPaused as error:
                progress.update(status="paused", reason=str(error))
        return {**progress, "returned_to_lobby": True}

    return decide, fenced_call, report


async def run_mine_outing(
    call_tool: CallTool, journal_path: Path, goals: SeasonPlan | Mapping, *, run_id: str,
    entry_goal_id: str, materials_goal_id: str, copper: int, coal: int, max_hits: int, return_by: int,
    stamina_reserve: int = 10, mode: Literal["live", "synthetic"] = "synthetic", resume_control: bool = False,
) -> Data:
    """Run the complete outing, or resume it with the same journal and limits."""
    plan = goals if isinstance(goals, SeasonPlan) else SeasonPlan.model_validate(goals)
    decide, fenced_call, report = make_mine_outing_policy(
        call_tool, plan, run_id=run_id, entry_goal_id=entry_goal_id, materials_goal_id=materials_goal_id,
        copper=copper, coal=coal, max_hits=max_hits, return_by=return_by, stamina_reserve=stamina_reserve,
    )
    loop = SeasonLoop(fenced_call, journal_path, run_id=run_id, mode=mode, decide=decide)
    return report(await loop.run(plan, resume_control=resume_control), loop.records())
