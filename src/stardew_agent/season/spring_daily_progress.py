"""Project the bounded daily phase and the observed gains of purchased crops."""

from ..host_economy import _mapping
from ..season_loop import COMPLETED_ACTION_STATUSES, SeasonPaused, ref
from ..season_purchased_crops import purchased_crop_targets
from ..season_spring_harvest import MARKER, spring_crop_harvest_evidence
from .contracts import SPRING_12, SPRING_13, SeasonPlan, date_order
from .shopping_progress import journal_snapshot


def spring_daily_progress(plan: SeasonPlan, records: list, game_date: str | None) -> dict:
    until = plan.spring_daily_until
    assert until is not None
    counts = {}
    intents = {}
    consumed = set()
    completed = False
    if (not records or records[0].get("status") != "started"
            or _mapping(records[0].get("evidence")).get("goals") != plan.model_dump(mode="json")):
        return {"through": until, "status": "pending", "harvests": []}
    bound = min(date_order(until), date_order(game_date)) if game_date else date_order(until)
    targets = None
    last_night = set()
    for row in records:
        date = row.get("game_date")
        evidence = _mapping(row.get("evidence"))
        if plan.spring13_festival is not None and (game_date is None or date_order(game_date) >= date_order(SPRING_13)):
            marker = _mapping(row.get("metadata")).get("spring_daily_night")
            if marker == SPRING_12 and evidence.get("tool") == "farm_sleep":
                operation = row.get("operation_id")
                if date == SPRING_12 and row.get("status") == "intent" and operation:
                    last_night.add(operation)
                if (date == SPRING_13 and row.get("status") in COMPLETED_ACTION_STATUSES and operation in last_night
                        and evidence.get("verified_by") == "observation"):
                    try:
                        completed = journal_snapshot(row, "after").get("map_id") == "FarmHouse"
                    except SeasonPaused:
                        pass
        try:
            if not isinstance(date, str) or not (1, 0, 6) <= date_order(date) <= bound:
                continue
        except ValueError:
            continue
        operation = row.get("operation_id")
        if row.get("status") == "completed" and date == until:
            try:
                journal_snapshot(row, "after")
            except SeasonPaused:
                continue
            completed = True
        elif operation and MARKER in _mapping(row.get("metadata")):
            if row.get("status") == "intent" and operation not in intents:
                intents[operation] = row
            elif row.get("status") in COMPLETED_ACTION_STATUSES and operation in intents and operation not in consumed:
                intent = intents[operation]
                if (row.get("mode") != intent.get("mode") or row["game_date"] != intent["game_date"]
                        or evidence.get("tool") != "farm_harvest" or evidence.get("verified_by") != "observation"):
                    continue
                try:
                    before = journal_snapshot(intent, "before")
                    after = journal_snapshot(row, "after")
                    if targets is None:
                        targets = purchased_crop_targets(before, plan, records)
                    target = ref(intent["evidence"]["arguments"]["target"])
                    proof = spring_crop_harvest_evidence(intent, after)
                except (KeyError, TypeError, ValueError, SeasonPaused):
                    continue
                if (proof is None or proof[MARKER] != evidence.get(MARKER)
                        or targets.get(target) != proof[MARKER]["seed_id"]):
                    continue
                consumed.add(operation)
                harvest = proof[MARKER]
                items = counts.setdefault(date, {})
                item = harvest["item_id"]
                items[item] = items.get(item, 0) + harvest["quantity"]
    return {"through": until, "status": "completed" if completed else "pending",
            "harvests": [{"game_date": date, "items": counts[date]} for date in sorted(counts, key=date_order)]}
