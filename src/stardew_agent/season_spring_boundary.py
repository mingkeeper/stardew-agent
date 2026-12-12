"""Host-only Spring 28 close and optional read-only Summer 1 reload verification."""

from collections.abc import Awaitable, Callable
from dataclasses import replace

from .host_economy import _context, _mapping, _number
from .season.contracts import SPRING_28 as SPRING_END, SUMMER_1 as SUMMER_START, SeasonPlan
from .season.shopping_progress import journal_snapshot
from .season_community_center_defer import _night_checkpoint, _plan_night_settlement, _plan_night_sleep, _shipping_details
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, PlannedAction, ReadTool, SeasonPaused, _observed_effect, day_index
from .season_spring_daily import _NIGHT, _require_due_work

_MARKER = "spring_boundary"
_RETURN = "spring_boundary_return"
SPRING_CLOSEOUT = "spring_closeout"


def _sleep_intents(records: list[Data]) -> list[Data]:
    return [row for row in records if row.get("status") == "intent" and _mapping(row.get("metadata")).get(_MARKER) == "sleep"]


def _sleep_observation(records: list[Data], intent: Data) -> tuple[Data, Data, str | None]:
    operation = intent["operation_id"]
    args = intent["evidence"]["arguments"]
    before = journal_snapshot(intent, "before")
    [outcome] = [row for row in records if row["operation_id"] == operation and row["status"] in COMPLETED_ACTION_STATUSES]
    morning = journal_snapshot(outcome, "after")
    old, new = _context(before), _context(morning)
    if (not operation or intent["evidence"].get("tool") != "farm_sleep"
            or args.get("operation_id") != operation or args.get("session_id") != old[3]
            or args.get("control_epoch") != old[4] or args.get("day") != day_index(SPRING_END) - 1
            or _mapping(args.get("target")).get("map_id") != "FarmHouse"
            or outcome["evidence"].get("tool") != "farm_sleep" or outcome["evidence"].get("verified_by") != "observation"
            or _mapping(outcome.get("metadata")).get(_MARKER) != "sleep"
            or old[2] != SPRING_END or new[2] != SUMMER_START or old[:2] != new[:2] or old[3:] != new[3:]
            or before["map_id"] != "FarmHouse" or morning["map_id"] != "FarmHouse"
            or before["seq"] >= morning["seq"] or records.index(outcome) <= records.index(intent)
            or not _observed_effect(intent, morning)):
        raise ValueError("overnight observation does not match the Spring 28 intent")
    receipts = [row for row in records if row.get("operation_id") == operation and row["status"] == "receipt"]
    received = receipts[0] if len(receipts) == 1 else {}
    receipt = _mapping(_mapping(received.get("evidence")).get("receipt"))
    verified = bool(receipt and received.get("game_date") == SPRING_END
                    and received["evidence"].get("ref")
                    and records.index(intent) < records.index(received) < records.index(outcome)
                    and receipt.get("status") == "succeeded" and receipt.get("reason") == "sleep_started"
                    and all(receipt.get(key) == args[key] for key in ("operation_id", "session_id", "control_epoch", "target"))
                    and _mapping(receipt.get("before")).get("day") == args["day"]
                    and _mapping(receipt.get("after")).get("day") in {args["day"], args["day"] + 1})
    return morning, outcome, received["evidence"]["ref"] if verified else None


def spring_boundary_evidence(records: list[Data], observation: Data | None = None, *,
                             overnight_to_summer: bool = False) -> Data:
    """Report phase evidence from the same journal and a caller-supplied current observation."""
    requested = "pending" if overnight_to_summer else "not_requested"
    summer_intents = sum(row.get("status") == "intent" and row.get("game_date") == SUMMER_START for row in records)
    report = {"overnight": {"status": requested}, "reload": {"status": requested},
              "summer_intents": summer_intents, "season_completion": "not_evaluated"}
    if not overnight_to_summer:
        return report

    fields = ("run_id", "save_id", "farmer_id", "mode")
    scope = tuple(records[0].get(key) for key in fields) if records and records[0].get("status") == "started" else ()
    if not scope or not all(scope) or any(tuple(row.get(key) for key in fields) != scope for row in records):
        report["reload"]["reason"] = "journal_unverified"
        return report
    try:
        [intent] = _sleep_intents(records)
        morning, outcome, receipt_ref = _sleep_observation(records, intent)
    except (AttributeError, KeyError, TypeError, ValueError, SeasonPaused):
        report["reload"]["reason"] = "overnight_unverified"
        return report
    report["overnight"] = {
        "status": "verified" if receipt_ref else "observed",
        "receipt_ref": receipt_ref, "operation_id": intent["operation_id"],
        "intent_ref": intent["evidence"]["ref"], "morning_ref": outcome["evidence"]["ref"],
        "game_date": morning["game_date"], "session_id": morning["session_id"],
    }
    if summer_intents:
        report["reload"]["reason"] = "summer_actions_present"
    elif not receipt_ref:
        report["reload"]["reason"] = "overnight_receipt_unverified"
    elif observation is None:
        report["reload"]["reason"] = "observation_missing"
    else:
        save, farmer, date, session, epoch = _context(observation)
        if ((save, farmer) != scope[1:3] or date != SUMMER_START or not isinstance(session, str) or not session
                or _number(epoch) is None or not _number(observation.get("seq"))):
            report["reload"]["reason"] = "reload_observation_mismatch"
        elif session == morning["session_id"]:
            report["reload"]["reason"] = "same_session"
        else:
            report["reload"] = {"status": "verified", "game_date": date, "save_id": save, "farmer_id": farmer,
                                "session_id": session, "seq": observation["seq"]}
    return report


def make_spring_boundary_decider(
    spring: Decide, *, final_day: Decide, overnight_to_summer: bool = False,
    read_closeout: Callable[[SeasonPlan, list[Data], ReadTool], Awaitable[Data]] | None = None,
) -> Decide:
    """Install before the spring journal completes. Only an explicit host opt-in sleeps past Spring 28."""
    if type(overnight_to_summer) is not bool:
        raise ValueError("春末过夜授权应为布尔值")

    async def decide(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        date = state["game_date"]
        today = day_index(date)
        if today < day_index(SPRING_END):
            action = await spring(state, plan, records, read)
            if action is not None and action.tool == "exit_to_title":
                raise SeasonPaused("spring_boundary_manual_reload_only")
            return action
        if date == SUMMER_START and overnight_to_summer:
            proof = spring_boundary_evidence(records, state, overnight_to_summer=True)
            if proof["overnight"]["status"] == "pending":
                raise SeasonPaused("spring_boundary_overnight_unverified")
            if proof["reload"]["status"] != "verified":
                raise SeasonPaused("spring_boundary_reload_pending")
            return None
        if date != SPRING_END or plan.start_date and today < day_index(plan.start_date):
            raise SeasonPaused("spring_boundary_outside_plan")
        if plan.end_date is not None and today > day_index(plan.end_date):
            raise SeasonPaused("spring_boundary_outside_plan")

        night = _night_checkpoint(state, records, _NIGHT)
        if night is None and records and records[0]["game_date"] != SPRING_END:
            raise SeasonPaused("spring_boundary_prior_night_unverified")
        if state.get("menu") == "ShippingMenu":
            if night is None or night["evidence"].get("tool") != "farm_sleep":
                raise SeasonPaused("spring_boundary_settlement_unverified")
            return await _plan_night_settlement(state, read, night, _NIGHT)
        if night is not None and night["evidence"].get("tool") == "farm_sleep":
            if night["evidence"]["after"].get("menu") == "ShippingMenu":
                raise SeasonPaused("spring_boundary_settlement_unverified")
            shipping = await _shipping_details(state, read)
            if _mapping(shipping.get("data")).get("pending_settlement") is not False or shipping.get("menu_id") is not None:
                raise SeasonPaused("spring_boundary_settlement_unverified")

        returning = _night_checkpoint(state, records, _RETURN)
        if returning is None:
            action = await final_day(state, plan, records, read)
            if action is not None:
                if action.tool == "exit_to_title":
                    raise SeasonPaused("spring_boundary_manual_reload_only")
                if action.tool in {"farm_sleep", "farm_settle"}:
                    raise SeasonPaused("spring_boundary_unexpected_night_action")
                return action
        elif (returning["evidence"].get("tool") != "travel_to"
              or returning["evidence"].get("verified_by") != "observation"
              or returning["evidence"]["after"]["map_id"] != state["map_id"]):
            raise SeasonPaused("spring_boundary_return_unverified")

        _require_due_work(state, plan, records)
        if not overnight_to_summer:
            return None
        if plan.end_date is None or day_index(plan.end_date) < day_index(SUMMER_START):
            raise SeasonPaused("spring_boundary_deadline")
        if _sleep_intents(records):
            raise SeasonPaused("spring_boundary_overnight_unverified")
        if state.get("menu") is not None or state.get("menu_state"):
            raise SeasonPaused("spring_boundary_menu_open")
        action = await _plan_night_sleep(state, read, _NIGHT)
        metadata = {**action.metadata, _MARKER: "sleep"} if action.tool == "farm_sleep" else {
            **action.metadata, _RETURN: SPRING_END,
        }
        if action.tool == "farm_sleep" and read_closeout is not None:
            closeout = await read_closeout(plan, records, read)
            if ((closeout["session_id"], closeout["control_epoch"]) != (state["session_id"], state["control_epoch"])
                    or closeout["shipping"]["pending_settlement"] is not False
                    or closeout["seq"] <= state["seq"]):
                raise SeasonPaused("spring_boundary_closeout_unverified")
            metadata[SPRING_CLOSEOUT] = closeout
        return replace(action, metadata=metadata)

    return decide
