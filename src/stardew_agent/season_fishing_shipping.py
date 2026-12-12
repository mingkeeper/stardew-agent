"""Return verified Mountain Lake catches to the shipping bin, one stack at a time."""

from collections import Counter
from collections.abc import Iterator, Sequence

from .host_economy import _bin_quantity, _inventory, _mapping, _newer, _number, shipping_surplus
from .season_fishing import _clock_minutes, _require_fishing_control, _verified_fish
from .season_loop import COMPLETED_ACTION_STATUSES, Data, PlannedAction, ReadTool, SeasonPaused

# Allow the bridge's up-to-25-second walk to the bin on the base game clock.
_SHIP_MINUTES = 40
_Stack = tuple[str, int, int]  # item ID, quality, slot


def _stock(state: Data, species: set[str]) -> Counter[_Stack]:
    inventory = _inventory(state.get("inventory"))
    if inventory is None:
        raise SeasonPaused("fishing_shipping_inventory_unknown")
    counts: Counter[_Stack] = Counter()
    slots = set()
    for item in inventory.items:
        if item.slot is None or item.slot > 255 or item.slot in slots:
            raise SeasonPaused("fishing_shipping_inventory_unknown")
        slots.add(item.slot)
        if item.item_id in species:
            if not item.quantity or item.quality is None or item.quality > 4:
                raise SeasonPaused("fishing_shipping_inventory_unknown")
            counts[item.item_id, item.quality, item.slot] = item.quantity
    return counts


def _restore(
    state: Data, records: Sequence[Data], operation_id: str,
) -> tuple[set[str], Counter[_Stack], Counter[_Stack], dict[tuple[str, int], int]]:
    identity = (state.get("save_key"), _mapping(state.get("player")).get("farmer_id"), state.get("game_date"))
    intents = [row for row in records if row["status"] == "intent" and (
        _mapping(row.get("metadata")).get("fishing_shipping") == operation_id
        or (_mapping(row.get("metadata")).get("mountain_outing") == operation_id
            and row["evidence"]["tool"] == "fish_once")
    )]
    receipts = {row["operation_id"]: row for row in records if row["status"] == "receipt"}
    completed = {row["operation_id"]: row for row in records if row["status"] in COMPLETED_ACTION_STATUSES}
    steps, species, seen = [], set(), set()
    for intent in intents:
        key = intent["operation_id"]
        receipt, done = receipts.get(key), completed.get(key)
        if receipt is None or done is None:
            raise SeasonPaused("fishing_shipping_pending")
        if key in seen or any((row.get("save_id"), row.get("farmer_id"), row.get("game_date")) != identity
                              for row in (intent, receipt, done)):
            raise SeasonPaused("fishing_shipping_journal_mismatch")
        seen.add(key)
        evidence = intent["evidence"]
        before, after = evidence["before"], done["evidence"]["after"]
        proof = receipt["evidence"]["receipt"]
        caught = None
        if evidence["tool"] == "fish_once":
            if not _verified_fish(intent, after, proof):
                raise SeasonPaused("fishing_catch_unverified")
            caught = proof["after"]["items"][0]
            species.add(caught["item_id"])
        steps.append((evidence, before, after, proof, caught))

    if not species:
        if steps:
            raise SeasonPaused("fishing_shipping_journal_mismatch")
        return species, Counter(), Counter(), {}

    opening = _stock(steps[0][1], species)
    expected = opening.copy()
    bin_counts: dict[tuple[str, int], int] = {}
    for evidence, before, after, proof, caught in steps:
        if _stock(before, species) != expected:
            raise SeasonPaused("fishing_shipping_inventory_changed")
        observed = _stock(after, species)
        if caught is not None:
            increase = observed - expected
            if (bin_counts or expected - observed or sum(increase.values()) != caught["quantity"]
                    or any(stack[:2] != (caught["item_id"], caught["quality"]) for stack in increase)):
                raise SeasonPaused("fishing_shipping_inventory_changed")
            expected = observed
            continue

        args = evidence["arguments"]
        item, quality, slot = args.get("item_id"), _number(args.get("quality")), _number(args.get("source_slot"))
        quantity, bin_before = _number(args.get("quantity")), _number(args.get("expected_shipped"))
        stack = (item, quality, slot)
        variant = (item, quality)
        bag_before = sum(count for key, count in expected.items() if key[:2] == variant)
        surplus = shipping_surplus(before, item, {})
        reported_before, reported_after = _mapping(proof.get("before")), _mapping(proof.get("after"))
        if (evidence["tool"] != "farm_ship" or item not in species or not quantity or bin_before is None
                or quantity > expected[stack] - opening[stack] or surplus is None or quantity > surplus
                or not _newer(before, after) or proof.get("status") != "succeeded"
                or not all(proof.get(key) == args.get(key) for key in ("operation_id", "session_id", "control_epoch"))
                or not all(row.get("item_id") == item and row.get("quality") == quality
                           for row in (reported_before, reported_after))
                or bin_before != bin_counts.get(variant, bin_before)
                or reported_before.get("shipped") != bin_before or reported_after.get("shipped") != bin_before + quantity
                or reported_before.get("inventory") != bag_before or reported_after.get("inventory") != bag_before - quantity
                or reported_after.get("quantity") != quantity):
            raise SeasonPaused("fishing_shipment_unverified")
        expected[stack] -= quantity
        if observed != expected:
            raise SeasonPaused("fishing_shipment_unverified")
        bin_counts[variant] = bin_before + quantity

    return species, opening, expected, bin_counts


def _saleable_stacks(
    state: Data, opening: Counter[_Stack], expected: Counter[_Stack],
) -> Iterator[tuple[_Stack, int]]:
    for stack, caught in sorted((expected - opening).items()):
        surplus = shipping_surplus(state, stack[0], {})
        if surplus is None:
            raise SeasonPaused("fishing_shipping_inventory_unknown")
        if quantity := min(surplus, caught, 999):
            yield stack, quantity


def _has_saleable_catch(state: Data, records: Sequence[Data], operation_id: str) -> bool:
    species, opening, expected, _ = _restore(state, records, operation_id)
    if species and _stock(state, species) != expected:
        raise SeasonPaused("fishing_shipping_inventory_changed")
    return next(_saleable_stacks(state, opening, expected), None) is not None


async def plan_fishing_shipping(
    state: Data, records: Sequence[Data], read: ReadTool, *, operation_id: str, finish_by: int,
    goal_id: str | None = None,
) -> PlannedAction | None:
    """Propose one farm_ship using the same outing ID and SeasonLoop journal.

    Call after returning to Farm. Choose finish_by in HHMM to leave time for
    the caller's evening policy. None hands control back when no fish can be
    shipped safely within the time budget. Keep one per species in the bag.
    Shipments add to the bin. Any overnight settlement belongs to the caller.
    """
    deadline = _clock_minutes(finish_by)
    if not operation_id or deadline is None:
        raise ValueError("鱼获出货需要本轮钓鱼编号和有效的收尾时刻")

    def has_time(frame: Data) -> bool:
        clock = _clock_minutes(frame.get("game_time"))
        if clock is None:
            raise SeasonPaused("fishing_shipping_time_unknown")
        return clock + _SHIP_MINUTES <= deadline

    if not has_time(state):
        return None
    if state.get("map_id") != "Farm":
        raise SeasonPaused("fishing_shipping_not_on_farm")
    _require_fishing_control(state)
    species, opening, expected, bin_counts = _restore(state, records, operation_id)
    if not species:
        return None
    if _stock(state, species) != expected:
        raise SeasonPaused("fishing_shipping_inventory_changed")
    for (item, quality, slot), quantity in _saleable_stacks(state, opening, expected):
        details = await read("farm_details", {"section": "shipping"})
        fresh = _mapping((await read("observe", {})).get("observation"))
        if not _newer(state, fresh) or fresh.get("map_id") != "Farm":
            raise SeasonPaused("fishing_shipping_context_changed")
        if not has_time(fresh):
            return None
        _require_fishing_control(fresh)
        if _stock(fresh, species) != expected:
            raise SeasonPaused("fishing_shipping_inventory_changed")
        day = _number(details.get("day"))
        target = _mapping(_mapping(details.get("data")).get("shipping_bin"))
        shipped = _bin_quantity(details, item, quality)
        if (day is None or shipped is None or details.get("map_id") != "Farm" or target.get("map_id") != "Farm"
                or any(_number(target.get(axis)) is None for axis in ("x", "y"))):
            raise SeasonPaused("fishing_shipping_bin_unknown")
        if shipped != bin_counts.get((item, quality), shipped):
            raise SeasonPaused("fishing_shipping_bin_changed")
        return PlannedAction(goal_id, "farm_ship", {
            "target": dict(target), "day": day, "expected_shipped": shipped, "item_id": item,
            "quality": quality, "source_slot": slot, "quantity": quantity,
        }, metadata={"fishing_shipping": operation_id})
    return None
