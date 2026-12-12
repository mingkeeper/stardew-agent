"""Host-scheduled late-spring crop care and observed strawberry rounds."""

from collections import Counter

from .contracts import TileRef
from .host_economy import _newer, _number
from .season.contracts import SeasonPlan, date_order
from .season.festival import _STRAWBERRY_SEED
from .season.shopping_progress import journal_snapshot
from .season_loop import COMPLETED_ACTION_STATUSES, Data, Decide, SeasonPaused, _observed_effect, ref
from .season_purchased_crops import purchased_crop_targets
from .season_spring_care import _STRAWBERRY_BATCH, _decide_crop_targets, _harvested_today
from .season_spring_harvest import MARKER, spring_crop_harvest_evidence
from .season_spring_planting import _planting_journal
from .season_strawberry_farm import _DAY, _stock, _verified_purchase

_ROUNDS = 2


def _planted_batch(
    state: Data, records: list[Data], prepared: Data, purchase_operation_id: str,
) -> tuple[str, dict[TileRef, str], list[Data]]:
    started = records[0] if records else {}
    scope = {"run_id": started.get("run_id"), "save_id": state["save_key"], "farmer_id": state["player"]["farmer_id"]}
    round_id = prepared.get("round_id")
    if (started.get("status") != "started" or not scope["run_id"]
            or not isinstance(purchase_operation_id, str) or not purchase_operation_id.strip()
            or any(started.get(key) != value or prepared.get(key) != value for key, value in scope.items())
            or prepared.get("game_date") != _DAY or not isinstance(round_id, str) or not round_id.strip()
            or not isinstance(prepared.get("plots"), list)):
        raise SeasonPaused("strawberry_farm_manifest_changed")
    plots = {ref(tile) for tile in prepared["plots"]}
    if (_number(prepared.get("capacity")) != len(plots) or len(plots) != len(prepared["plots"])
            or any(tile.map_id != "Farm" for tile in plots)):
        raise SeasonPaused("strawberry_farm_manifest_changed")
    scoped = [row for row in records if all(row.get(key) == value for key, value in scope.items())]
    batch_id = f"{round_id}:strawberries:{purchase_operation_id}"
    rows = [row for row in scoped if row.get("metadata", {}).get("spring_planting_batch") == batch_id]
    if not rows:
        return batch_id, {}, scoped
    wanted = rows[0]["metadata"].get("spring_planting_quantities") or {}
    count = _number(wanted.get(_STRAWBERRY_SEED))
    if (not count or count > len(plots) or any(row["game_date"] != _DAY for row in rows)
            or wanted != {_STRAWBERRY_SEED: count}):
        raise SeasonPaused("strawberry_planting_batch_changed")
    _, planted = _planting_journal(state, scoped, batch_id, wanted)
    if not planted.keys() <= plots:
        raise SeasonPaused("strawberry_planting_batch_changed")

    intents = {row["operation_id"]: row for row in rows
               if row["status"] == "intent" and row["evidence"].get("tool") == "farm_plant"}
    anchor = None
    for done in rows:
        intent = intents.get(done["operation_id"])
        if intent is None or done["status"] not in COMPLETED_ACTION_STATUSES:
            continue
        before, after = journal_snapshot(intent, "before"), journal_snapshot(done, "after")
        if (done["evidence"].get("tool") != "farm_plant" or before["map_id"] != "Farm"
                or after["map_id"] != "Farm" or intent["mode"] != done["mode"]
                or not _newer(before, after) or not _observed_effect(intent, after)):
            raise SeasonPaused("strawberry_planting_effect_unverified")
        anchor = after
    if anchor is not None:
        purchased, reserve = _verified_purchase(scoped, purchase_operation_id, prepared, anchor)
        if purchased != count or _stock(anchor) != reserve + count - len(planted):
            raise SeasonPaused("strawberry_planting_batch_changed")
    return batch_id, planted, scoped


def _harvests(state: Data, records: list[Data], batch_id: str, plots: dict[TileRef, str]):
    intents = {}
    done = {}
    for row in records:
        if row.get("metadata", {}).get(_STRAWBERRY_BATCH) != batch_id:
            continue
        if row["status"] == "intent":
            intents[row["operation_id"]] = row
        elif row["status"] in COMPLETED_ACTION_STATUSES | {"blocked", "deferred"}:
            done[row["operation_id"]] = row
    harvested = set()
    rounds: Counter[TileRef] = Counter()
    quantity = 0
    for operation, intent in intents.items():
        outcome = done.get(operation)
        if outcome is None:
            raise SeasonPaused("spring_crop_harvest_pending")
        if outcome["status"] == "deferred":
            continue
        date = intent["game_date"]
        target = ref(intent["evidence"]["arguments"]["target"])
        evidence = outcome["evidence"]
        if (target not in plots or not (1, 0, 14) <= date_order(date) <= date_order(state["game_date"])
                or date != outcome["game_date"] or outcome["status"] not in COMPLETED_ACTION_STATUSES
                or intent["mode"] != outcome["mode"] or intent["evidence"].get("tool") != "farm_harvest"
                or evidence.get("tool") != "farm_harvest" or evidence.get("verified_by") != "observation"):
            raise SeasonPaused("spring_crop_harvest_unverified")
        journal_snapshot(intent, "before")
        proof = spring_crop_harvest_evidence(intent, journal_snapshot(outcome, "after"))
        key = (date, target)
        if (proof is None or proof[MARKER] != evidence.get(MARKER) or proof[MARKER]["seed_id"] != _STRAWBERRY_SEED
                or key in harvested or rounds[target] >= _ROUNDS):
            raise SeasonPaused("spring_crop_harvest_unverified")
        harvested.add(key)
        rounds[target] += 1
        quantity += proof[MARKER]["quantity"]
    today = {target for date, target in harvested if date == state["game_date"]}
    return rounds, today, quantity


def strawberry_harvest_progress(
    state: Data, records: list[Data], *, prepared: Data, purchase_operation_id: str,
) -> Data:
    """Count confirmed gains and complete rounds across the proven batch."""
    batch, planted, scoped = _planted_batch(state, records, prepared, purchase_operation_id)
    rounds, _, quantity = _harvests(state, scoped, batch, planted)
    return {"rounds": min((rounds[target] for target in planted), default=0), "quantity": quantity,
            "plots": [{"target": target.to_dict(), "rounds": rounds[target]} for target in planted]}


def make_strawberry_care_decider(
    *, prepared: Data | None = None, purchase_operation_id: str | None = None,
) -> Decide:
    """Return one daytime action on explicitly scheduled Spring 14–28 dates."""
    if (prepared is None) != (purchase_operation_id is None) or (prepared is not None and not purchase_operation_id):
        raise ValueError("草莓照料需要原准备记录及原购买操作号")

    async def decide(state, plan: SeasonPlan, records, read):
        today = date_order(state["game_date"])
        if (not (1, 0, 14) <= today <= (1, 0, 28)
                or plan.start_date and today < date_order(plan.start_date)
                or plan.end_date and today > date_order(plan.end_date)):
            raise SeasonPaused("strawberry_care_outside_schedule")
        originals = purchased_crop_targets(state, plan, records)
        harvested = _harvested_today(state, records, originals) if originals else set()
        if prepared is None:
            return await _decide_crop_targets(state, records, read, originals, harvested)

        batch, planted, scoped = _planted_batch(state, records, prepared, purchase_operation_id)
        rounds, berries_today, _ = _harvests(state, scoped, batch, planted)
        targets = {target: seed for target, seed in originals.items() if target not in planted}
        targets.update({target: seed for target, seed in planted.items() if rounds[target] < _ROUNDS})
        return await _decide_crop_targets(state, records, read, targets, harvested | berries_today, strawberry_batch=batch)

    return decide
