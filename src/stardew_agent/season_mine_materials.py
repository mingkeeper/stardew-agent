"""Collect verified copper and coal on an observed ordinary mine floor."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from struct import pack, unpack
from typing import Literal
from uuid import UUID

from .host_economy import _inventory, _mapping, _newer, _number, _rows
from .season.contracts import SeasonPlan, date_order
from .season_fishing import _clock_minutes
from .season_loop import COMPLETED_ACTION_STATUSES, CallTool, Data, PlannedAction, SeasonLoop, SeasonPaused
from .season_mine_route import mine_shortcut

_COPPER = "(O)378"
_COAL = "(O)382"
_MATERIALS = (_COPPER, _COAL)
_TOOLS = {"mine_node", "mine_pickup"}
_MARKER = "mine_materials"
# The vanilla bridge allows 25 real seconds per action. Reserve four base-clock ticks.
_ACTION_MINUTES = 40
_COPPER_NODES = {"(O)751", "(O)849"}
_COAL_NODES = {"(O)BasicCoalNode0", "(O)BasicCoalNode1"}
_MINE_STONES = {"(O)32", "(O)34", "(O)36", "(O)38", "(O)40", "(O)42"}
_COAL_STONES = {"(O)668", "(O)670"}
_Stack = tuple[str, int]


@dataclass
class _Ledger:
    expected: Counter[_Stack] | None = None
    collected: Counter[str] = field(default_factory=Counter)
    tried: set[tuple[str, str]] = field(default_factory=set)
    hits: int = 0
    pause: str | None = None


def _stock(state: Mapping, *, items: frozenset[str] | tuple[str, ...] = _MATERIALS) -> Counter[_Stack]:
    inventory = _inventory(state.get("inventory"))
    if inventory is None:
        raise SeasonPaused("mine_materials_inventory_unknown")
    stock: Counter[_Stack] = Counter()
    for item in inventory.items:
        if item.item_id in items:
            if item.quantity is None or item.quality is None:
                raise SeasonPaused("mine_materials_inventory_unknown")
            if item.quantity:
                stock[item.item_id, item.quality] += item.quantity
    return stock


def native_stamina(value: object) -> float | None:
    # The receipt emits a native float's shortest decimal; observe can emit
    # the same value promoted to double. Compare the native values exactly.
    if type(value) not in (float, int):
        return None
    try:
        return unpack("!f", pack("!f", value))[0] if isfinite(value) else None
    except OverflowError:
        return None


def _site(state: Mapping) -> tuple[int, str]:
    mining = _mapping(state.get("mining"))
    player = _mapping(state.get("player"))
    floor, visit = _number(mining.get("floor")), mining.get("visit_id")
    if (floor is None or not 1 <= floor <= 120 or not isinstance(visit, str) or not visit
            or state.get("map_id") != player.get("map_id") or state.get("map_id") != f"UndergroundMine{floor}"):
        raise SeasonPaused("mine_materials_floor_unknown")
    return floor, visit


def _ready(state: Data, deadline: int, reserve: int, hits: int = 0) -> None:
    _site(state)
    social = _mapping(state.get("social"))
    event = _mapping(social.get("event_state"))
    if (_mapping(social.get("progression")).get("mine_intro_seen") is not True
            or event.get("active") is not False or event.get("controllable") is not True
            or state.get("menu") is not None or state.get("menu_state")):
        raise SeasonPaused("mine_materials_control_unavailable")
    clock = _clock_minutes(state.get("game_time"))
    if clock is None or clock + _ACTION_MINUTES > deadline:
        raise SeasonPaused("mine_materials_time_limit")
    energy = _mapping(state.get("player")).get("energy")
    if type(energy) not in (float, int) or not isfinite(energy) or energy < reserve + 2 * hits:
        raise SeasonPaused("mine_materials_energy_limit")


def _targets(state: Mapping, tool: str) -> list[Mapping]:
    if tool == "mine_pickup":
        rows = _rows(state.get("pickups"))
    else:
        rows = _rows(_mapping(state.get("mining")).get("nodes"))
    if rows is None:
        raise SeasonPaused("mine_materials_targets_unknown")
    return list(rows)


def _guid(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 32:
        return False
    try:
        return UUID(hex=value).hex == value
    except ValueError:
        return False


def _valid_target(row: Mapping, state: Mapping) -> bool:
    target = _mapping(row.get("target"))
    return (isinstance(row.get("id"), str) and bool(row["id"])
            and target.get("map_id") == state.get("map_id")
            and all(_number(target.get(axis)) is not None for axis in ("x", "y")))


def _totals(raw: object, *, batches: bool = False, items: frozenset[str] | tuple[str, ...] = _MATERIALS) -> Counter[_Stack] | None:
    rows = _rows(raw)
    if rows is None:
        return None
    totals: Counter[_Stack] = Counter()
    seen = set()
    for row in rows:
        item, qty, quality = row.get("item_id"), _number(row.get("quantity")), _number(row.get("quality"))
        key = row.get("drop_id") if batches else (item, quality)
        if (not isinstance(item, str) or not item or not qty or quality is None
                or (batches and not _guid(key)) or key in seen):
            return None
        seen.add(key)
        if item in items:
            totals[item, quality] += qty
    return totals


def _reconcile(intent: Data, proof: Mapping, after: Mapping, *,
               items: frozenset[str] | tuple[str, ...] = _MATERIALS,
               defense_epoch: int | None = None,
               incidental_gains: Counter[_Stack] | None = None) -> tuple[Counter[_Stack], int]:
    evidence = intent["evidence"]
    before, args, tool = evidence["before"], evidence["arguments"], evidence["tool"]
    reported = _mapping(proof.get("after"))
    native_before = _mapping(proof.get("before"))
    floor, visit = _site(before)
    # Only the descent host calls this with a separately verified defense epoch.
    observation_anchor = before if defense_epoch is None else {**before, "control_epoch": defense_epoch}
    if (not _newer(observation_anchor, after) or _site(after) != (floor, visit)
            or args.get("operation_id") != intent["operation_id"]
            or any(args.get(key) != before.get(key) for key in ("session_id", "control_epoch"))
            or any(proof.get(key) != args[key] for key in ("operation_id", "session_id", "control_epoch"))
            or proof.get("target") != args["target"] or args["visit_id"] != visit
            or any(row.get("visit_id") != visit or row.get("floor") != floor or row.get("target_id") != args["target_id"]
                   for row in (native_before, reported))):
        raise SeasonPaused("mine_materials_receipt_mismatch")
    batches = reported.get("pickup_batches")
    confirmed = _totals(batches, batches=True, items=items)
    reported_gains = _totals(reported.get("inventory_gains"), items=items)
    stock_before, stock_after = _stock(before, items=items), _stock(after, items=items)
    delta = stock_after - stock_before
    if (confirmed is None or confirmed != _totals(reported.get("picked_up"), items=items)
            or reported_gains is None or stock_before - stock_after):
        raise SeasonPaused("mine_materials_gain_unverified")
    if incidental_gains is None:
        balanced = confirmed == reported_gains == delta
    else:
        # The descent host has independently reconciled the whole backpack.
        # An earlier native receipt can contain only part of the extra gains.
        balanced = confirmed + incidental_gains == delta and not (confirmed - reported_gains or reported_gains - delta)
    if not balanced:
        raise SeasonPaused("mine_materials_gain_unverified")

    status = (proof.get("status"), proof.get("reason"))
    old_targets, new_targets = _targets(before, tool), _targets(after, tool)
    target = next((row for row in old_targets if row.get("id") == args["target_id"]), None)
    remains = any(row.get("id") == args["target_id"] for row in new_targets)
    if target is None or target.get("target") != args["target"]:
        raise SeasonPaused("mine_materials_source_changed")
    if tool == "mine_pickup":
        item = (target.get("item_id"), target.get("quality"))
        qty, expected = confirmed.get(item, 0), _number(target.get("quantity"))
        if (any(row.get("drop_id") != args["target_id"] for row in batches) or not expected
                or qty <= 0 or qty != sum(confirmed.values())
                or not (status == ("succeeded", "picked_up") and qty == expected and not remains
                        and reported.get("drop_present") is False
                        or status == ("partial", "pickup_partial") and qty < expected)):
            raise SeasonPaused("mine_materials_source_changed")
        return confirmed, 0

    hits = _number(reported.get("hits"))
    if (not hits or hits > args["max_hits"]
            or not (status == ("succeeded", "node_broken") and not remains and reported.get("node_present") is False
                    or status == ("partial", "hit_limit") and hits == args["max_hits"]
                    and remains and reported.get("node_present") is True)):
        raise SeasonPaused("mine_materials_node_unverified")
    if "mine_shortcut" in intent["metadata"] and status == ("succeeded", "node_broken"):
        matching = [node for node in old_targets if node.get("id") == args["target_id"] or node.get("target") == args["target"]]
        if len(matching) != 1 or any(node.get("target") == args["target"] for node in new_targets):
            raise SeasonPaused("mine_materials_source_changed")
    return confirmed, hits


def mine_shortcut_proved(intent: Data, receipt: Data | None, after: Data) -> bool:
    """Prove a shortcut opened its original node tile, even without a stamina or inventory change."""
    details = intent["evidence"]
    if (details["tool"] != "mine_node" or "mine_shortcut" not in intent["metadata"]
            or not receipt or (receipt.get("status"), receipt.get("reason")) != ("succeeded", "node_broken")):
        return False
    try:
        _reconcile(intent, receipt, after)
    except SeasonPaused:
        return False
    return True


def _restore(records: list[Data], goal_id: str, settings: Data, latest: Data | None = None) -> _Ledger:
    ledger = _Ledger()
    if not records:
        return ledger
    receipts = {row["operation_id"]: row for row in records if row["status"] == "receipt"}
    # The executor's no-progress frame can still prove a broken shortcut node in the report.
    completed = {row["operation_id"]: row for row in records if row["status"] in COMPLETED_ACTION_STATUSES
                 or row["status"] == "no_progress" and "mine_shortcut" in row["metadata"]}
    for intent in records:
        if intent["status"] != "intent" or _MARKER not in intent["metadata"]:
            continue
        key = intent["operation_id"]
        if intent["goal_id"] != goal_id or intent["metadata"][_MARKER] != settings:
            ledger.pause = "mine_materials_settings_changed"
            break
        proof = _mapping(_mapping(receipts.get(key, {}).get("evidence")).get("receipt"))
        if not proof:
            ledger.pause = "mine_materials_receipt_missing"
            break
        if proof.get("source") == "mine_materials_preflight":
            ledger.pause = proof["reason"]
            break
        partial = proof.get("status") == "partial"
        # SeasonLoop stops on a partial receipt. Independently check the fresh read,
        # including after restart, while leaving the durable intent pending.
        after = completed[key]["evidence"]["after"] if key in completed else latest if partial else None
        if not isinstance(after, Mapping):
            ledger.pause = "mine_materials_receipt_unverified"
            break
        try:
            before = intent["evidence"]["before"]
            if ledger.expected is not None and _stock(before) != ledger.expected:
                raise SeasonPaused("mine_materials_inventory_changed")
            confirmed, hits = _reconcile(intent, proof, after)
            ledger.expected = _stock(after)
        except SeasonPaused as error:
            ledger.pause = str(error)
            break
        for (item, _), count in confirmed.items():
            ledger.collected[item] += count
        ledger.hits += hits
        if hits:
            args = intent["evidence"]["arguments"]
            ledger.tried.add((args["visit_id"], args["target_id"]))
        if partial:
            ledger.pause = "mine_materials_partial_pickup" if not hits else "mine_materials_partial_node"
            break
    return ledger


def _mine_materials_policy(
    call_tool: CallTool, plan: SeasonPlan, *, goal_id: str, copper: int, coal: int,
    max_hits: int, finish_by: int, stamina_reserve: int, optional_window: Data | None = None,
):
    required = {_COPPER: copper, _COAL: coal}
    deadline = _clock_minutes(finish_by)
    if (any(_number(count) is None for count in required.values())
            or bool(any(required.values())) == (optional_window is not None) or _number(max_hits) is None
            or _number(stamina_reserve) is None or deadline is None):
        raise ValueError("矿井目标需要有效的铜煤数量、敲击预算、截止时刻和体力保留量")
    goal = next((goal for goal in plan.goals if goal.id == goal_id), None)
    if goal is None:
        raise ValueError("采集目标必须由宿主明确指定")
    last_day = goal.deadline or plan.end_date
    settings = {"required": required, "max_hits": max_hits, "finish_by": finish_by, "stamina_reserve": stamina_reserve}
    if optional_window is not None:
        settings["optional_window"] = optional_window
    latest = None
    planned = None
    planned_shortcut = None

    def shortcut(state: Data, destination: Mapping, reserved_hits: int, ledger: _Ledger):
        clock = _clock_minutes(state.get("game_time"))
        return mine_shortcut(
            state, destination, hit_budget=max_hits - ledger.hits - reserved_hits,
            energy_budget=state["player"]["energy"] - stamina_reserve - 2 * reserved_hits,
            action_budget=(deadline - clock) // _ACTION_MINUTES - 1, tried=ledger.tried,
        )

    async def decide(state, _plan, records, _read):
        nonlocal planned, planned_shortcut
        ledger = _restore(records, goal_id, settings)
        if ledger.pause:
            raise SeasonPaused(ledger.pause)
        stock = _stock(state)
        if ledger.expected is not None and stock != ledger.expected:
            raise SeasonPaused("mine_materials_inventory_changed")
        missing = _MATERIALS if optional_window is not None else Counter(required) - ledger.collected
        if not missing:
            return None
        if last_day is not None and date_order(state["game_date"]) > date_order(last_day):
            raise SeasonPaused("mine_materials_deadline_passed")
        _ready(state, deadline, stamina_reserve)
        floor, visit = _site(state)
        drops = [row for row in _targets(state, "mine_pickup") if row.get("item_id") in missing]
        valid_drops = [row for row in drops if _valid_target(row, state)
                       and row.get("mine_level") == floor and _guid(row["id"])
                       and _number(row.get("quantity")) and _number(row.get("chunk_count"))
                       and _number(row.get("quality")) is not None]
        if optional_window is not None and len(valid_drops) != len(drops):
            raise SeasonPaused("mine_materials_targets_unknown")
        drop = next(iter(valid_drops), None)
        extra = {}
        metadata = {_MARKER: settings}
        planned_shortcut = None
        tool, target = "mine_pickup", drop
        if target is None:
            tool = "mine_node"
            budget = max_hits - ledger.hits
            if budget <= 0:
                raise SeasonPaused("mine_materials_hit_budget")
            affordable = int((_mapping(state["player"])["energy"] - stamina_reserve) // 2)
            if not affordable:
                raise SeasonPaused("mine_materials_energy_limit")
            choices = [(ids, limit) for item, ids, limit in
                       ((_COPPER, _COPPER_NODES, 3), (_COAL, _COAL_NODES, 5)) if item in missing]
            choices.append((_MINE_STONES | _COAL_STONES if _COAL in missing else _MINE_STONES, 2))
            nodes = _targets(state, tool)
            candidates = [(row, limit) for ids, limit in choices for row in nodes if row.get("item_id") in ids
                          and _valid_target(row, state) and (visit, row["id"]) not in ledger.tried]
            if optional_window is not None and any(
                not isinstance(row.get("item_id"), str) or not _valid_target(row, state) for row in nodes
            ):
                raise SeasonPaused("mine_materials_targets_unknown")
            if not candidates:
                raise SeasonPaused("mine_materials_no_source")
            target, limit = candidates[0]
            reserved_hits = min(budget, affordable, limit)
            if optional_window is not None:
                damage = _number(_mapping(_mapping(state.get("mining")).get("pickaxe")).get("hit_damage"))
                costs = [(row, _number(row.get("remaining_durability"))) for row, _ in candidates]
                if not damage or any(durability is None for _, durability in costs):
                    raise SeasonPaused("mine_optional_pickaxe_unverified" if not damage else "mine_materials_targets_unknown")
                costs = [(row, max(1, (durability + damage - 1) // damage)) for row, durability in costs]
                fitted = next(((row, hits) for row, hits in costs if hits <= min(budget, affordable, 12)), None)
                if fitted is None:
                    raise SeasonPaused("mine_materials_energy_limit" if affordable < min(budget, 12)
                                       else "mine_materials_hit_budget")
                target, reserved_hits = fitted
            extra["max_hits"] = reserved_hits
            candidate = shortcut(state, target, reserved_hits, ledger)
            if candidate is not None:
                planned_shortcut = (target, reserved_hits, ledger, candidate)
                target = candidate.blocker
                extra["max_hits"] = candidate.hits
                metadata["mine_shortcut"] = candidate.estimate
        planned = (state, target, stock)
        return PlannedAction(goal_id, tool, {"visit_id": visit, "target_id": target["id"],
                             "target": dict(target["target"]), **extra}, metadata=metadata)

    async def fenced_call(tool: str, args: Data):
        nonlocal latest
        if tool in _TOOLS:
            try:
                frame, target, stock = planned
                if (latest is None or not _newer(frame, latest) or _site(frame) != _site(latest)
                        or any(latest.get(key) != args[key] for key in ("session_id", "control_epoch"))):
                    raise SeasonPaused("mine_materials_context_changed")
                _ready(latest, deadline, stamina_reserve, args.get("max_hits", 0) if planned_shortcut is None else 0)
                if _stock(latest) != stock:
                    raise SeasonPaused("mine_materials_inventory_changed")
                if target not in _targets(latest, tool):
                    raise SeasonPaused("mine_materials_source_changed")
                if planned_shortcut is not None:
                    destination, reserved_hits, ledger, proposed = planned_shortcut
                    fresh = shortcut(latest, destination, reserved_hits, ledger)
                    if (destination not in _targets(latest, tool) or fresh is None
                            or (fresh.blocker, fresh.hits, fresh.pickaxe) != (proposed.blocker, proposed.hits, proposed.pickaxe)):
                        raise SeasonPaused("mine_shortcut_changed")
            except SeasonPaused as error:
                return {"status": "failed", "reason": str(error), "source": "mine_materials_preflight", **{
                    key: args[key] for key in ("operation_id", "session_id", "control_epoch")
                }}
        response = await call_tool(tool, args)
        if tool == "observe":
            payload = response if isinstance(response, dict) else response.structuredContent
            latest = payload.get("observation") if isinstance(payload, dict) and payload.get("ok") is True else None
        return response

    def report(result: Data, records: list[Data], *, allow_shortfall: bool = False) -> Data:
        ledger = _Ledger()
        if result.get("reason") not in {"run_mismatch", "mode_mismatch", "goals_mismatch", "save_mismatch"}:
            ledger = _restore(records, goal_id, settings, latest)
        if ledger.pause and result.get("reason") in {None, "effect_unverified", "no_progress"}:
            result = {**result, "status": "paused", "reason": ledger.pause}
        missing = {item: max(0, qty - ledger.collected[item]) for item, qty in required.items()}
        if result["status"] == "completed":
            try:
                if (not allow_shortfall and any(missing.values()) or latest is None
                        or (ledger.expected is not None and _stock(latest) != ledger.expected)):
                    raise SeasonPaused("mine_materials_completion_unverified")
            except SeasonPaused as error:
                result = {**result, "status": "paused", "reason": str(error)}
        return {**result, "collected": {item: ledger.collected[item] for item in required}, "missing": missing,
                "hits_confirmed": ledger.hits, "hit_budget": max_hits}

    return decide, fenced_call, report


async def run_mine_materials(
    call_tool: CallTool, journal_path: Path, goals: SeasonPlan | Mapping, *, run_id: str, goal_id: str,
    copper: int, coal: int, max_hits: int, finish_by: int, stamina_reserve: int = 10,
    mode: Literal["live", "synthetic"] = "synthetic", resume_control: bool = False,
) -> Data:
    """Run one explicit collection goal using its own SeasonLoop journal.

    Reuse the same journal, run ID and limits when restarting. `finish_by` is the
    latest HHMM to finish work on this floor. Returning and storing belong to the
    caller. A verified partial result reports its gain and leaves the loop paused.
    """
    plan = goals if isinstance(goals, SeasonPlan) else SeasonPlan.model_validate(goals)
    decide, fenced_call, report = _mine_materials_policy(
        call_tool, plan, goal_id=goal_id, copper=copper, coal=coal, max_hits=max_hits,
        finish_by=finish_by, stamina_reserve=stamina_reserve,
    )
    loop = SeasonLoop(fenced_call, journal_path, run_id=run_id, mode=mode, decide=decide)
    result = await loop.run(plan, resume_control=resume_control)
    return report(result, loop.records())
