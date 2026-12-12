"""Host integration for optional overnight and manual Summer 1 reload."""

from ..host_economy import _mapping
from ..season_loop import TRANSPORT_ERRORS, Data, SeasonLoop, SeasonPaused, _JournalChanged, day_index
from ..season_spring_boundary import SPRING_CLOSEOUT, _sleep_intents, spring_boundary_evidence
from .contracts import SPRING_28, SUMMER_1, SeasonPlan
from .progress import _in_report_window

RELOAD_CHECKPOINT = "summer1_reload_verified"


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
        report[SPRING_CLOSEOUT] = closeout[1]
        report["closeout_ref"] = closeout[0]["evidence"]["ref"]
        morning = report["overnight"].get("morning_ref")
        for index, row in enumerate(rows):
            evidence = _mapping(row.get("evidence"))
            if (row.get("status") == RELOAD_CHECKPOINT and row.get("game_date") == SUMMER_1 and evidence.get("ref")
                    and morning and evidence.get("overnight_operation_id") == closeout[0]["operation_id"]
                    and any(_mapping(previous.get("evidence")).get("ref") == morning for previous in rows[:index])):
                reload = spring_boundary_evidence(rows, evidence.get("after"), overnight_to_summer=True)["reload"]
                if reload["status"] == "verified":
                    report["reload"] = {**reload, "ref": evidence["ref"]}
                    checkpoint = row
                    break
    return report, checkpoint


async def resume_summer1(loop: SeasonLoop, plan: SeasonPlan, *, resume_control: bool) -> Data:
    records = loop.records()
    intents = _sleep_intents(records)
    if not intents or (records[0]["run_id"], records[0]["mode"], records[0]["evidence"]["goals"]) != (
        loop.run_id, loop.mode, plan.model_dump(mode="json"),
    ):
        return await loop.run(plan, resume_control=resume_control)

    state = None
    operation = intents[0]["operation_id"]
    try:
        state = await loop._observe()
        proof = spring_boundary_evidence(records, state, overnight_to_summer=True)
        last = next(row for row in reversed(records) if row["status"] != "paused")
        before = intents[0]["evidence"]["before"]
        if (len(intents) == 1 and proof["overnight"]["status"] == "pending"
                and last["operation_id"] == operation and last["status"] in {"intent", "receipt"}
                and state["game_date"] in {SPRING_28, SUMMER_1}
                and state["save_key"] == before["save_key"]
                and state["player"]["farmer_id"] == before["player"]["farmer_id"]
                and all(state[key] == before[key] for key in ("session_id", "control_epoch"))):
            # The executor can reconcile the original in-flight sleep without resending it.
            return await loop.run(plan, resume_control=False)
        if proof["reload"]["status"] != "verified":
            raise SeasonPaused("spring_boundary_" + proof["reload"]["reason"])
        if spring_closeout_evidence(records) is None:
            raise SeasonPaused("spring_boundary_closeout_unverified")
        if not any(row["status"] == RELOAD_CHECKPOINT for row in records):
            loop._append(records, state, RELOAD_CHECKPOINT, after=state, overnight_operation_id=operation)
        return {"status": "completed", "game_date": SUMMER_1}
    except TRANSPORT_ERRORS:
        reason = "disconnected"
    except _JournalChanged:
        reason = "journal_changed"
    except SeasonPaused as error:
        reason = str(error)
    return {"status": "paused", "reason": reason, "game_date": state["game_date"] if state else None,
            "operation_id": None}
