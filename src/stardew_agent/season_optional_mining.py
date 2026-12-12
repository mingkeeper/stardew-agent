"""A host-authorized, bounded attempt at the original conditional copper and coal goal."""

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from math import isfinite

from .host_economy import _mapping, _newer, _number, _rows
from .season.contracts import OPTIONAL_MINE_METRICS, SeasonPlan, date_order, optional_mine_clause
from .season.mine_host import _return_from_mine
from .season.mine_progress import first_mine_evidence
from .season.shopping_progress import journal_snapshot
from .season_first_mine import _EVENT, _FIRST_FLOOR, _LOBBY, _ROUTE
from .season_fishing import _clock_minutes
from .season_loop import (
    COMPLETED_ACTION_STATUSES, CallTool, Data, Decide, PlannedAction, SeasonPaused, _observed_effect, day_index,
)
from .season_mine_materials import _ACTION_MINUTES, _MARKER, _MATERIALS
from .season_mine_outing import make_mine_outing_policy

_WINDOW = "optional_mine_window"
_NIGHT_PROOF = "optional_mine_night"
_DAILY_NIGHT = "spring_daily_night"
_PICKAXES = {f"(T){metal}Pickaxe" for metal in ("", "Copper", "Steel", "Gold", "Iridium")}


@dataclass(frozen=True)
class OptionalMineWindow:
    goal_id: str
    game_date: str
    opens_at: int
    closes_at: int
    max_hits: int
    return_by: int
    stamina_reserve: int
    source_clause: str


@dataclass(frozen=True)
class OptionalMineNight:
    window: OptionalMineWindow
    evidence: Callable[[Data, SeasonPlan, list[Data]], Data]
    protect: Callable[[Data, PlannedAction, Data], PlannedAction]
    closed: Callable[[Data, SeasonPlan, list[Data]], Data | None]


def _check_source_binding(plan: SeasonPlan, window: OptionalMineWindow) -> None:
    # An exact, standalone permission is supported. Other mining clauses or raw
    # goals require a source-to-goal mapping that the current plan cannot prove.
    raw_goals = [goal.id for goal in plan.goals
                 if any(check.metric in OPTIONAL_MINE_METRICS for check in goal.success)]
    permission = optional_mine_clause(plan.source_text, window.source_clause)
    if raw_goals != [window.goal_id] or permission is None:
        raise ValueError("可选采矿目标须唯一绑定原文中的完整采矿条款")
    if permission["day"] is not None and date_order(window.game_date)[1:] != (0, int(permission["day"])):
        raise ValueError("可选采矿目标须唯一绑定原文中完整且明确允许的采矿条款")


def _approach_steps(location: str) -> int | None:
    # Only the observed exit proposed by the existing policy is ever used.
    # This is an action allowance, never a claim that the subsequent exits are open.
    if location == _LOBBY:
        return 0
    if location == "Mountain":
        return 1
    choices = [_approach_steps(neighbor) for neighbor in _ROUTE.get(location, ())]
    return min((steps + 1 for steps in choices if steps is not None), default=None)


def _resources(state: Mapping) -> tuple[float, int, list[Mapping]]:
    energy = _mapping(state.get("player")).get("energy")
    clock = _clock_minutes(state.get("game_time"))
    items = _rows(_mapping(state.get("inventory")).get("items"))
    if (type(energy) not in (int, float) or not isfinite(energy) or clock is None or items is None
            or any(not isinstance(item.get("item_id"), str) or not item["item_id"]
                   or _number(item.get("slot")) is None for item in items)
            or len({item["slot"] for item in items}) != len(items)):
        raise SeasonPaused("mine_optional_resources_unknown")
    return energy, clock, list(items)


def _pickaxe_present(items: list[Mapping]) -> bool:
    return any(item["item_id"] in _PICKAXES for item in items)


def _native_pickaxe(state: Mapping, items: list[Mapping]) -> bool:
    take = min((item for item in items if item["item_id"] in _PICKAXES), key=lambda row: row["slot"], default=None)
    pickaxe = _mapping(_mapping(state.get("mining")).get("pickaxe"))
    return bool(take and pickaxe.get("item_id") == take["item_id"] and pickaxe.get("slot") == take["slot"]
                and _number(pickaxe.get("hit_damage"))
                and _number(pickaxe.get("stamina_per_hit_upper_bound")) in (0, 1, 2))


def _night_action(records: list[Data], tool: str, date: str, night: str) -> tuple[int, int] | None:
    intents = [(index, row) for index, row in enumerate(records)
               if row["status"] == "intent" and row["game_date"] == date
               and row["metadata"].get(_DAILY_NIGHT) == night and row["evidence"].get("tool") == tool]
    if len(intents) != 1:
        return None
    index, intent = intents[0]
    done = [later for later, row in enumerate(records) if later > index and row["operation_id"] == intent["operation_id"]
            and row["mode"] == intent["mode"] == records[0]["mode"] and row["status"] in COMPLETED_ACTION_STATUSES
            and row["evidence"].get("tool") == tool and row["evidence"].get("verified_by") == "observation"]
    return (index, done[0]) if len(done) == 1 else None


def _closed_night(
    records: list[Data], today: str, window: OptionalMineWindow, binding: Data,
    night_evidence: Callable[[Data, SeasonPlan, list[Data]], Data], plan: SeasonPlan,
) -> Data | None:
    sleep = _night_action(records, "farm_sleep", window.game_date, window.game_date)
    if sleep is None:
        return None
    intent, slept = (records[index] for index in sleep)
    evidence = _mapping(intent["metadata"].get(_NIGHT_PROOF))
    if any(evidence.get(key) != value for key, value in binding.items()):
        return None
    before, morning = journal_snapshot(intent, "before"), journal_snapshot(slept, "after")
    args = intent["evidence"]["arguments"]
    if (before["map_id"] != morning["map_id"] or before["map_id"] != "FarmHouse"
            or _mapping(args.get("target")).get("map_id") != "FarmHouse"
            or args.get("operation_id") != intent["operation_id"]
            or args.get("day") != day_index(window.game_date) - 1
            or not _observed_effect(intent, morning) or day_index(morning["game_date"]) > day_index(today)
            or night_evidence(dict(before), plan, records[:sleep[0]]) != dict(evidence)):
        return None
    settled = slept
    settlement = "not_needed"
    if morning["menu"] == "ShippingMenu":
        settle = _night_action(records, "farm_settle", morning["game_date"], window.game_date)
        if settle is None or settle[0] <= sleep[1]:
            return None
        settle_intent, settled = (records[index] for index in settle)
        shipping, cleared = journal_snapshot(settle_intent, "before"), journal_snapshot(settled, "after")
        args = settle_intent["evidence"]["arguments"]
        if (shipping["game_date"] != morning["game_date"] or shipping["map_id"] != "FarmHouse"
                or cleared["map_id"] != "FarmHouse" or shipping["menu"] != "ShippingMenu"
                or args.get("day") != day_index(morning["game_date"]) - 1
                or args.get("operation_id") != settle_intent["operation_id"]
                or not _newer(shipping, cleared) or not _observed_effect(settle_intent, cleared)):
            return None
        morning = cleared
        settlement = "observed"
    event = _mapping(_mapping(morning.get("social")).get("event_state"))
    if (morning["menu"] is not None or morning.get("menu_state") or event.get("active") is not False
            or event.get("controllable") is not True):
        return None
    collected = evidence.get("collected", {item: 0 for item in _MATERIALS})
    attempt_status = "conditions_not_met"
    if "return_ref" in evidence:
        attempt_status = "collected" if any(collected.values()) else "attempted"
    return {"status": "handled", "window": binding["window"], "mine_evidence": dict(evidence),
            "sleep_ref": slept["evidence"]["ref"], "settlement_ref": settled["evidence"]["ref"],
            "settlement": settlement, "settled_date": morning["game_date"],
            "attempt_status": attempt_status, "collected": collected}


def make_optional_mine_handoff(
    call_tool: CallTool, plan: SeasonPlan, *, run_id: str, window: OptionalMineWindow, single_day_only: bool = False,
) -> tuple[Decide, CallTool, Callable[..., Data], OptionalMineNight]:
    """Return decision, fenced tools, and window report for the same SeasonLoop log.

    The host explicitly selects a source goal and a single date/window after reserving
    time for prior obligations and travel beyond the mine lobby. Its source_clause
    quotes the whole permission from the original plan. No goal metrics are emitted.
    Set single_day_only only when the host has scheduled no later window for this goal.
    """
    date = date_order(window.game_date)
    opens, closes, returns = map(_clock_minutes, (window.opens_at, window.closes_at, window.return_by))
    goal = next((goal for goal in plan.goals if goal.id == window.goal_id), None)
    if (not run_id or goal is None or not all(check.metric in OPTIONAL_MINE_METRICS and check.matches(True)
                                               for check in goal.success)
            or plan.mining is not None and plan.mining.materials_goal_id == window.goal_id
            or any(value is None for value in (opens, closes, returns))
            or not opens < returns <= closes or returns < 360 + _ACTION_MINUTES
            or _number(window.max_hits) is None or _number(window.stamina_reserve) is None
            or plan.start_date and date < date_order(plan.start_date)
            or any(date > date_order(limit) for limit in (goal.deadline, plan.end_date) if limit)):
        raise ValueError("可选采矿需要明确的原目标、日期、当日时窗、返厅截止和预算")
    _check_source_binding(plan, window)

    binding = asdict(window)
    night_binding = {"window": binding, **({"single_day_only": True} if single_day_only is True else {})}
    goal_document = plan.model_dump(mode="json")
    latest = planned = judgement = pending_night = None
    outing, fenced, summarize = make_mine_outing_policy(
        call_tool, plan, run_id=run_id, entry_goal_id=window.goal_id, materials_goal_id=window.goal_id,
        copper=0, coal=0, max_hits=window.max_hits, return_by=window.return_by,
        stamina_reserve=window.stamina_reserve, _optional_window=binding,
    )

    def scope(state, records):
        if not records or records[0]["evidence"].get("goals") != goal_document:
            raise SeasonPaused("mine_optional_plan_changed")
        identity = (run_id, state["save_key"], state["player"]["farmer_id"])
        if any((row["run_id"], row["save_id"], row["farmer_id"]) != identity for row in records):
            raise SeasonPaused("mine_optional_context_changed")
        if any(row["metadata"].get(_WINDOW) not in (None, binding)
               for row in records if row.get("goal_id") == window.goal_id):
            raise SeasonPaused("mine_optional_window_changed")
        return [row for row in records if row["game_date"] == window.game_date
                and (row.get("goal_id") == window.goal_id or _MARKER not in row["metadata"])]

    def entry_reason(state):
        if state["game_date"] != window.game_date:
            raise SeasonPaused("mine_optional_window_date_unverified")
        energy, clock, items = _resources(state)
        if clock < opens:
            raise SeasonPaused("mine_optional_window_not_started")
        social = _mapping(state.get("social"))
        event = _mapping(social.get("event_state"))
        original_intro = state.get("map_id") == _LOBBY and event.get("active") is True and event.get("event_id") == _EVENT
        if not original_intro and (event.get("active") is not False or event.get("controllable") is not True
                                   or state.get("menu") is not None or state.get("menu_state")):
            raise SeasonPaused("mine_optional_control_unknown")
        progress = _mapping(social.get("progression"))
        opened = progress.get("mine_entrance_open")
        if opened is False:
            return "mine_entrance_blocked"
        if opened is not True:
            raise SeasonPaused("mine_entrance_unknown")
        if not _pickaxe_present(items):
            return "mine_optional_pickaxe_missing"
        if not window.max_hits:
            return "mine_materials_hit_budget"
        if energy < window.stamina_reserve + 2:
            return "mine_materials_energy_limit"
        approach = _approach_steps(state.get("map_id"))
        if approach is None:
            raise SeasonPaused("mine_optional_approach_unknown")
        if clock + (approach + 3) * _ACTION_MINUTES > returns:
            return "mine_materials_time_limit"
        return None

    def night_evidence(state: Data, supplied: SeasonPlan, records: list[Data]) -> Data:
        if state["game_date"] != window.game_date or supplied.model_dump(mode="json") != goal_document:
            raise SeasonPaused("mine_optional_night_context_changed")
        require_night_control(state)
        relevant = scope(state, records)
        departures = [row for row in relevant if row["status"] == "intent" and _NIGHT_PROOF in row["metadata"]]
        if any(any(_mapping(row["metadata"][_NIGHT_PROOF]).get(key) != value for key, value in night_binding.items())
               or (_mapping(row["metadata"][_NIGHT_PROOF]).get("single_day_only") is True) != (single_day_only is True)
               for row in departures):
            raise SeasonPaused("mine_optional_night_context_changed")
        progress = summarize({"status": "paused"}, relevant, observed=state)
        if progress.get("returned_on_time") and not progress.get("reason"):
            return {**night_binding, "return_ref": progress["return_ref"],
                    **({"collected": progress["collected"]} if single_day_only is True else {})}
        if first_mine_evidence(relevant, {window.goal_id}) is not None:
            raise SeasonPaused("mine_optional_night_unverified")

        for row in departures:
            proof = _mapping(row["metadata"][_NIGHT_PROOF])
            if (proof.get("window") != binding
                    or row["evidence"].get("tool") not in {"travel_to", "farm_sleep"}):
                raise SeasonPaused("mine_optional_night_context_changed")
            done = next((done for done in relevant if done["operation_id"] == row["operation_id"]
                         and done["status"] in COMPLETED_ACTION_STATUSES), None)
            if (done is None or done["mode"] != row["mode"] or done["evidence"].get("verified_by") != "observation"
                    or done["evidence"].get("tool") != row["evidence"]["tool"] or "departure_ref" in proof):
                raise SeasonPaused("mine_optional_night_unverified")
            observed = journal_snapshot(row, "before")
            now = _clock_minutes(state["game_time"])
            if (proof.get("condition") is None or entry_reason(observed) != proof["condition"] or now is None
                    or _clock_minutes(observed["game_time"]) > now):
                raise SeasonPaused("mine_optional_night_unverified")
            return {**proof, "departure_ref": row["evidence"]["ref"]}

        reason = entry_reason(state)
        if reason is None:
            raise SeasonPaused("mine_optional_night_unverified")
        return {**night_binding, "condition": reason}

    def closed_window(state: Data, supplied: SeasonPlan, records: list[Data]) -> Data | None:
        night_day = day_index(window.game_date)
        if (single_day_only is not True or day_index(state["game_date"]) <= night_day
                or supplied.model_dump(mode="json") != goal_document or not records):
            return None
        try:
            scope(state, records)
            return _closed_night(records, state["game_date"], window, night_binding, night_evidence, supplied)
        except (KeyError, TypeError, ValueError, SeasonPaused):
            return None

    def require_night_control(state: Data) -> None:
        event = _mapping(_mapping(state.get("social")).get("event_state"))
        if (event.get("active") is not False or event.get("controllable") is not True
                or state.get("menu") is not None or state.get("menu_state")):
            raise SeasonPaused("mine_optional_night_control_unavailable")

    def protect_night(state: Data, action: PlannedAction, proof: Data) -> PlannedAction:
        nonlocal pending_night
        pending_night = (state, action, proof)
        return replace(action, metadata={**action.metadata, _NIGHT_PROOF: proof})

    async def decide(state, supplied, records, read):
        nonlocal planned, judgement
        planned = judgement = None
        if supplied.model_dump(mode="json") != goal_document:
            raise SeasonPaused("mine_optional_plan_changed")
        relevant = scope(state, records)
        entered = first_mine_evidence(relevant, {window.goal_id})
        if state["game_date"] != window.game_date and not any(row["metadata"].get(_WINDOW) == binding for row in relevant):
            raise SeasonPaused("mine_optional_window_date_unverified")
        if entered is None:
            reason = entry_reason(state)
            if reason is not None:
                if _mapping(_mapping(state.get("social")).get("event_state")).get("active") is True:
                    raise SeasonPaused("mine_optional_control_unknown")
                judgement = (state, reason)
                return None
        if state["map_id"] == _FIRST_FLOOR:
            _resources(state)
            _return_from_mine(state)
        action = await outing(state, supplied, relevant, read)
        if action is None:
            verified = summarize({"status": "paused"}, relevant)
            if not verified.get("returned_on_time"):
                raise SeasonPaused(verified.get("return_reason") or "mine_outing_return_unverified")
            return None
        if action.tool == "mine_node" and not _native_pickaxe(state, _resources(state)[2]):
            raise SeasonPaused("mine_optional_pickaxe_unverified")
        planned = (state, action)
        return replace(action, goal_id=window.goal_id, metadata={**action.metadata, _WINDOW: binding})

    async def call(tool, args):
        nonlocal latest, planned, pending_night
        if pending_night is not None and tool == pending_night[1].tool:
            state, action, proof = pending_night
            pending_night = None
            if (latest is None or not _newer(state, latest) or latest["map_id"] != state["map_id"]
                    or any(args.get(key) != value for key, value in action.arguments.items())):
                raise SeasonPaused("mine_optional_night_preflight_changed")
            require_night_control(latest)
            if "condition" in proof and "departure_ref" not in proof and entry_reason(latest) != proof["condition"]:
                raise SeasonPaused("mine_optional_night_preflight_changed")
        if planned is not None and tool == planned[1].tool:
            state, action = planned
            planned = None
            if (latest is None or latest["game_date"] != window.game_date or latest["map_id"] != state["map_id"]
                    or not _newer(state, latest)
                    or any(args.get(key) != value for key, value in action.arguments.items())):
                raise SeasonPaused("mine_optional_preflight_changed")
            if state["map_id"] != _FIRST_FLOOR:
                if entry_reason(latest) is not None:
                    raise SeasonPaused("mine_optional_preflight_changed")
                if tool == "travel_to" and not any(
                    row.get("available") is True and row.get("destination") == args["target"]
                    and _mapping(row.get("target")).get("map_id") == latest["map_id"]
                    for row in _rows(latest.get("exits")) or ()
                ):
                    raise SeasonPaused("mine_optional_preflight_changed")
            elif tool in {"mine_node", "mine_pickup"}:
                _return_from_mine(latest)
                _, _, items = _resources(latest)
                if tool == "mine_node" and (not _native_pickaxe(latest, items)
                        or _mapping(latest.get("mining")).get("pickaxe") != _mapping(state.get("mining")).get("pickaxe")):
                    raise SeasonPaused("mine_optional_pickaxe_unverified")
        response = await fenced(tool, args)
        if tool == "observe":
            payload = response if isinstance(response, dict) else response.structuredContent
            latest = payload.get("observation") if isinstance(payload, dict) and payload.get("ok") is True else None
        return response

    def report_outing(result, records, observed):
        base = {"window": binding, "status": "unknown", "reason": result.get("reason"),
                "collected": {item: 0 for item in _MATERIALS}, "hits_confirmed": 0,
                "attempted": None, "returned_to_lobby": False}
        if observed is None or result.get("reason") in {"run_mismatch", "mode_mismatch", "save_mismatch", "goals_mismatch"}:
            return base
        try:
            relevant = scope(observed, records)
        except SeasonPaused as error:
            return {**base, "reason": str(error)}
        progress = summarize({**result, "status": "paused", "reason": None}, relevant, observed=observed)
        proof = first_mine_evidence(relevant, {window.goal_id})
        entry_pending = any(row["status"] == "intent" and row["goal_id"] == window.goal_id
                            and row["evidence"].get("arguments", {}).get("destination_level") == 1 for row in relevant)
        phase = {**base, **{key: progress[key] for key in ("collected", "hits_confirmed", "returned_to_lobby")},
                 "attempted": True if proof else None if entry_pending else False,
                 "entry_ref": proof["evidence"]["ref"] if proof else None}
        if progress.get("returned_on_time") and not progress.get("reason"):
            return {**phase, "status": "collected" if any(phase["collected"].values()) else "attempted",
                    "reason": progress["stop_reason"], "return_ref": progress["return_ref"]}
        saved_judgement = judgement
        if saved_judgement is None and result["status"] == "completed" and not proof:
            completed = next((row for row in reversed(relevant) if row["status"] == "completed"), None)
            if completed is not None:
                try:
                    frame = journal_snapshot(completed, "after")
                    reason = entry_reason(frame)
                    if reason is not None:
                        saved_judgement = (frame, reason)
                except SeasonPaused:
                    pass
        if saved_judgement is not None and not result.get("reason"):
            frame, reason = saved_judgement
            fields = ("save_key", "session_id", "control_epoch", "game_date", "game_time", "seq", "map_id")
            return {**phase, "status": "conditions_not_met", "reason": reason,
                    "observation": {**{key: frame[key] for key in fields}, "farmer_id": frame["player"]["farmer_id"]}}
        return {**phase, "reason": progress.get("return_reason") or progress.get("reason") or base["reason"]
                or "mine_optional_result_unknown"}

    def report(result, records, *, state=None):
        observed = state if state is not None else latest
        phase = report_outing(result, records, observed)
        if observed is not None and result.get("reason") not in {"run_mismatch", "mode_mismatch", "goals_mismatch", "save_mismatch"}:
            closure = closed_window(observed, plan, records)
            if closure is not None:
                phase["closure"] = closure
                phase.update(status=closure["attempt_status"], collected=closure["collected"])
                if closure["attempt_status"] == "conditions_not_met":
                    phase.update(reason=closure["mine_evidence"]["condition"], attempted=False)
        return phase

    return decide, call, report, OptionalMineNight(window, night_evidence, protect_night, closed_window)


def make_optional_mine_policy(
    call_tool: CallTool, plan: SeasonPlan, *, run_id: str, window: OptionalMineWindow,
) -> tuple[Decide, CallTool, Callable[[Data, list[Data]], Data]]:
    """Run the optional outing without integrating the overnight schedule."""
    decide, call, report, _ = make_optional_mine_handoff(call_tool, plan, run_id=run_id, window=window)
    return decide, call, report
