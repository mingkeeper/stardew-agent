"""Host integration for optional overnight and manual Summer 1 reload."""

from ..host_economy import _mapping
from ..season_loop import COMPLETED_ACTION_STATUSES, TRANSPORT_ERRORS, Data, SeasonLoop, SeasonPaused, _JournalChanged, day_index
from ..season_spring_boundary import SPRING_CLOSEOUT, _sleep_intents, spring_boundary_evidence
from .contracts import SPRING_28, SUMMER_1, SeasonPlan
from .progress import _in_report_window
from .summer1_economy import SETTLEMENT_OBSERVATION, compare_economy, economy_reason, economy_state, shipping_credit

RELOAD_CHECKPOINT = "summer1_reload_verified"
RELOAD_OBSERVATION = "summer1_reload_observed"


def spring_closeout_evidence(records: list[Data]) -> tuple[Data, Data] | None:
    intents = _sleep_intents(records)
    if len(intents) != 1:
        return None
    intent, = intents
    evidence = _mapping(intent.get("evidence"))
    before = _mapping(evidence.get("before"))
    args = _mapping(evidence.get("arguments"))
    report = _mapping(_mapping(intent.get("metadata")).get(SPRING_CLOSEOUT))
    if (evidence.get("ref") and evidence.get("tool") == "farm_sleep" and intent.get("operation_id")
            and args.get("operation_id") == intent["operation_id"] and args.get("day") == day_index(SPRING_28) - 1
            and _mapping(args.get("target")).get("map_id") == before.get("map_id") == "FarmHouse"
            and intent.get("game_date") == before.get("game_date") == report.get("game_date") == SPRING_28
            and (intent.get("save_id"), intent.get("farmer_id")) == (report.get("save_id"), report.get("farmer_id"))
            == (before.get("save_key"), _mapping(before.get("player")).get("farmer_id"))
            and all(report.get(key) == before.get(key) for key in ("session_id", "control_epoch", "wallet"))
            and all(args.get(key) == before.get(key) for key in ("session_id", "control_epoch"))
            and type(report.get("seq")) is int and type(before.get("seq")) is int and report["seq"] < before["seq"]
            and _mapping(report.get("shipping")).get("pending_settlement") is False):
        return intent, dict(report)
    return None


def _morning_row(records: list[Data], report: Data) -> Data:
    overnight = report["overnight"]
    return next((row for row in records
                 if overnight.get("morning_ref") and row["operation_id"] == overnight["operation_id"]
                 and row["status"] in COMPLETED_ACTION_STATUSES
                 and _mapping(row.get("evidence")).get("ref") == overnight["morning_ref"]), {})


def _reload_rows(records: list[Data], report: Data) -> list[Data]:
    morning = _morning_row(records, report)
    if not morning:
        return []
    return [row for row in records[records.index(morning) + 1:]
            if row["status"] in {RELOAD_CHECKPOINT, RELOAD_OBSERVATION} and row["game_date"] == SUMMER_1
            and (evidence := _mapping(row.get("evidence"))).get("ref")
            and evidence.get("overnight_operation_id") == morning["operation_id"]]


def _economy(records: list[Data], report: Data, intent: Data, current: Data) -> Data:
    spring = _mapping(intent["evidence"].get("before"))
    morning_row = _morning_row(records, report)
    morning = _mapping(_mapping(morning_row.get("evidence")).get("after"))
    settlement = None
    if morning:
        for row in records[records.index(morning_row) + 1:]:
            evidence = _mapping(row.get("evidence"))
            if (row["status"] == SETTLEMENT_OBSERVATION and row["game_date"] == SUMMER_1 and evidence.get("ref")
                    and evidence.get("overnight_operation_id") == intent["operation_id"]
                    and evidence.get("morning_ref") == report["overnight"]["morning_ref"]
                    and (credit := shipping_credit(spring, morning, evidence)) is not None):
                settlement = {"amount": credit, "ref": evidence["ref"]}
                break
    return {"overnight": compare_economy(spring, morning, settlement=settlement),
            "reload": compare_economy(morning, current)}


async def _read_settlement(loop: SeasonLoop, records: list[Data], report: Data, intent: Data,
                           before: Data | None = None) -> None:
    if (report["overnight"]["status"] != "verified"
            or _economy(records, report, intent, {})["overnight"]["wallet"]["status"] != "unexplained"):
        return
    morning_row = _morning_row(records, report)
    morning = morning_row["evidence"]["after"]
    before = before if before is not None else await loop._observe()
    if before.get("menu") != "ShippingMenu" or before["session_id"] != morning["session_id"]:
        return
    try:
        details = await loop._read("farm_details", {"section": "shipping"})
    except SeasonPaused:
        return
    after = await loop._observe()
    sample = {"before": before, "after": after, "details": details}
    if shipping_credit(intent["evidence"]["before"], morning, sample) is not None:
        loop._append(records, after, SETTLEMENT_OBSERVATION, **sample,
                     overnight_operation_id=intent["operation_id"], morning_ref=report["overnight"]["morning_ref"])


async def _run_through_overnight(loop: SeasonLoop, plan: SeasonPlan, *, resume_control: bool) -> Data:
    result = await loop.run(plan, resume_control=resume_control)
    if result.get("game_date") == SUMMER_1:
        records = loop.records()
        report = spring_boundary_evidence(records, overnight_to_summer=True)
        if (closeout := spring_closeout_evidence(records)) is not None:
            try:
                await _read_settlement(loop, records, report, closeout[0])
            except TRANSPORT_ERRORS:
                return {**result, "status": "paused", "reason": "disconnected"}
    return result


def boundary_progress(plan: SeasonPlan, records: list[Data], today: tuple[int, int, int] | None) -> tuple[Data, Data | None]:
    rows = records if records and _mapping(records[0].get("evidence")).get("goals") == plan.model_dump(mode="json") else []
    if today is not None:
        rows = [row for row in rows if _in_report_window(row.get("game_date"), today)]
    report = spring_boundary_evidence(rows, overnight_to_summer=True)
    closeout = spring_closeout_evidence(rows) if report["reload"].get("reason") != "journal_unverified" else None
    checkpoint = None
    if closeout is None and report["overnight"]["status"] == "verified":
        report["reload"]["reason"] = "spring_closeout_unverified"
    if closeout:
        intent, inventory = closeout
        report[SPRING_CLOSEOUT] = inventory
        report["closeout_ref"] = intent["evidence"]["ref"]
        candidates = _reload_rows(rows, report)
        if candidates:
            latest = candidates[-1]
            evidence = latest["evidence"]
            observation = _mapping(evidence.get("after"))
            reload = spring_boundary_evidence(rows, observation, overnight_to_summer=True)["reload"]
            report["economy"] = _economy(rows[:rows.index(latest)], report, intent,
                                         observation if reload["status"] == "verified" else {})
            if reload["status"] == "verified":
                report["reload_identity"] = reload
                reason = economy_reason(**report["economy"])
                if reason:
                    report["reload"] = {"status": "pending", "reason": reason}
                else:
                    report["reload"] = {**reload, "ref": evidence["ref"]}
                    checkpoint = latest
            else:
                report["reload"] = reload
        else:
            report["economy"] = _economy(rows, report, intent, {})
    return report, checkpoint


async def resume_summer1(loop: SeasonLoop, plan: SeasonPlan, *, resume_control: bool) -> Data:
    records = loop.records()
    intents = _sleep_intents(records)
    state = None
    try:
        if not intents or (records[0]["run_id"], records[0]["mode"], records[0]["evidence"]["goals"]) != (
            loop.run_id, loop.mode, plan.model_dump(mode="json"),
        ):
            return await _run_through_overnight(loop, plan, resume_control=resume_control)
        intent = intents[0]
        operation = intent["operation_id"]
        state = await loop._observe()
        proof = spring_boundary_evidence(records, state, overnight_to_summer=True)
        last = next(row for row in reversed(records) if row["status"] != "paused")
        before = intent["evidence"]["before"]
        if (len(intents) == 1 and proof["overnight"]["status"] == "pending"
                and last["operation_id"] == operation and last["status"] in {"intent", "receipt"}
                and state["game_date"] in {SPRING_28, SUMMER_1}
                and state["save_key"] == before["save_key"]
                and state["player"]["farmer_id"] == before["player"]["farmer_id"]
                and all(state[key] == before[key] for key in ("session_id", "control_epoch"))):
            # The executor can reconcile the original in-flight sleep without resending it.
            return await _run_through_overnight(loop, plan, resume_control=False)
        closeout = spring_closeout_evidence(records)
        if closeout is not None and proof["reload"].get("reason") == "same_session":
            await _read_settlement(loop, records, proof, intent, state)
        if proof["reload"]["status"] != "verified":
            raise SeasonPaused("spring_boundary_" + proof["reload"]["reason"])
        if closeout is None:
            raise SeasonPaused("spring_boundary_closeout_unverified")
        reason = economy_reason(**_economy(records, proof, intent, state))
        candidates = _reload_rows(records, proof)
        latest = candidates[-1] if candidates else {}
        previous = _mapping(_mapping(latest.get("evidence")).get("after"))
        status = RELOAD_OBSERVATION if reason else RELOAD_CHECKPOINT
        if (previous.get("session_id") != state["session_id"]
                or economy_state(previous) != economy_state(state)
                or latest.get("status") != status):
            loop._append(records, state, status, after=state, overnight_operation_id=operation)
        if reason:
            raise SeasonPaused("spring_boundary_" + reason)
        return {"status": "completed", "game_date": SUMMER_1}
    except TRANSPORT_ERRORS:
        reason = "disconnected"
    except _JournalChanged:
        reason = "journal_changed"
    except SeasonPaused as error:
        reason = str(error)
    return {"status": "paused", "reason": reason, "game_date": state["game_date"] if state else None,
            "operation_id": None}
