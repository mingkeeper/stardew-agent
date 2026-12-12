"""Progress evidence for collecting the entire original parsnip batch."""

from ..season_loop import COMPLETED_ACTION_STATUSES, Data, SeasonPaused, _observed_effect, ref
from .contracts import SPRING_5, SPRING_5_HARVEST_METRIC
from .shopping_progress import journal_snapshot

_SPRING_1 = "Spring 1, Year 1"
_PLANT = "farm_plant"
_HARVEST = "farm_harvest"


def spring5_harvest_evidence(records: list[Data]) -> Data | None:
    intents = {}
    planted = set()
    harvested = {}
    for row in records:
        operation = row.get("operation_id")
        details = row.get("evidence") or {}
        tool = details.get("tool")
        if not operation or tool not in {_PLANT, _HARVEST}:
            continue
        if row["status"] == "intent":
            intents[operation] = row
            continue
        if row["status"] not in COMPLETED_ACTION_STATUSES or details.get("verified_by") != "observation":
            continue
        intent = intents.get(operation)
        if not intent or intent.get("mode") != row.get("mode") or intent["evidence"].get("tool") != tool:
            continue
        args = intent["evidence"].get("arguments") or {}
        try:
            target = ref(args["target"])
            journal_snapshot(intent, "before")
            after = journal_snapshot(row, "after")
            if args.get("operation_id") != operation or not _observed_effect(intent, after):
                continue
        except (SeasonPaused, AttributeError, KeyError, TypeError, ValueError):
            continue
        if tool == _PLANT and row["game_date"] == intent["game_date"] == _SPRING_1 and args.get("seed_id") == "(O)472":
            planted.add(target)
        if (tool == _HARVEST and row["game_date"] == intent["game_date"] == SPRING_5
                and (intent.get("metadata") or {}).get("harvest_item_id") == "(O)24" and target in planted):
            harvested.setdefault(target, row)
    if not planted or planted != harvested.keys():
        return None
    last = next(reversed(harvested.values()))
    return {**last, "evidence": {**last["evidence"], "metrics": {SPRING_5_HARVEST_METRIC: True},
                                 "harvest_operation_ids": [row["operation_id"] for row in harvested.values()]}}
