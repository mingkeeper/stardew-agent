"""Observed return and planting handoff for the completed spring shopping round."""

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence

from .contracts import TileRef
from .host_economy import _inventory, _newer, _number
from .season.contracts import SeasonPlan, date_order, purchased_crops_check
from .season.shopping_progress import journal_snapshot, shopping_evidence
from .season_loop import COMPLETED_ACTION_STATUSES, Data, PlannedAction, SeasonPaused, _equivalent_item, ref
from .season_purchase import _checkpoint
from .season.layout import STANDARD_LAYOUT
from .season_spring_planting import _planting_journal, decide_spring_planting

_RETURN = {"Town": "BusStop", "BusStop": "Farm"}


def _exit_targets(state: Data, destination: str) -> Iterator[Data]:
    for row in state.get("exits") or ():
        target = row.get("destination") or {}
        if (row.get("available") is True and (row.get("target") or {}).get("map_id") == state.get("map_id")
                and target.get("map_id") == destination
                and all(_number(target.get(axis)) is not None for axis in ("x", "y"))):
            yield target


def _left_shop(records: Sequence[Data], checkout: Data) -> bool:
    after_checkout = False
    departures: dict[str, tuple[Data, Data]] = {}
    for row in records:
        if row["operation_id"] == checkout["operation_id"] and row["status"] == checkout["status"]:
            after_checkout = True
            continue
        if not after_checkout or row["game_date"] != checkout["game_date"]:
            continue
        evidence = row["evidence"]
        if evidence.get("tool") != "travel_to":
            continue
        if row["status"] == "intent":
            before = journal_snapshot(row, "before")
            args = evidence["arguments"]
            target = args["target"]
            if before.get("map_id") == "SeedShop" and target in _exit_targets(before, "Town"):
                departures[row["operation_id"]] = (before, target)
        elif (row["status"] in COMPLETED_ACTION_STATUSES and evidence.get("verified_by") == "observation"
              and row["operation_id"] in departures):
            before, target = departures[row["operation_id"]]
            after = journal_snapshot(row, "after")
            if (after.get("map_id") == "Town" and _newer(before, after)
                    and all(after["player"].get(key) == target[key] for key in ("map_id", "x", "y"))):
                return True
    return False


def seed_total(items: Counter[tuple[str, int]], seed: str) -> int:
    return sum(count for (item, _), count in items.items() if item == seed)


def net_purchased_seeds(
    opening: Counter[tuple[str, int]], closing: Counter[tuple[str, int]], targets: Mapping[str, int],
) -> dict[str, int]:
    return {seed: added for seed in targets if (added := seed_total(closing, seed) - seed_total(opening, seed)) > 0}


def purchased_crop_targets(state: Data, plan: SeasonPlan, records: Sequence[Data]) -> dict[TileRef, str]:
    """Read only verified Spring 2 sowing from this run's explicitly requested batch."""
    opening_day = "Spring 2, Year 1"
    shopping = plan.shopping
    if shopping is None or not records or records[0].get("status") != "started":
        return {}
    goals = {goal.id for goal in plan.goals
             if (goal.deadline is None or date_order(goal.deadline) >= date_order(opening_day))
             and any(map(purchased_crops_check, goal.success))}
    run_id = records[0].get("run_id")
    if not goals or not isinstance(run_id, str) or not run_id.strip():
        return {}
    scope = (run_id, state["save_key"], state["player"]["farmer_id"])
    if (records[0].get("run_id"), records[0].get("save_id"), records[0].get("farmer_id")) != scope:
        return {}
    batch = f"{run_id}:shopping:{shopping.goal_id}:purchased-crops"
    sowing = [row for row in records if (row.get("run_id"), row.get("save_id"), row.get("farmer_id")) == scope
              and row.get("game_date") == opening_day and row.get("goal_id") in goals
              and row.get("metadata", {}).get("spring_planting_batch") == batch
              and row["evidence"].get("tool") == "farm_plant"]
    verified = {row["operation_id"] for row in sowing if row["status"] in COMPLETED_ACTION_STATUSES
                and row["evidence"].get("verified_by") == "observation"}
    targets = {}
    for row in sowing:
        if row["status"] == "intent" and row["operation_id"] in verified:
            args = row["evidence"]["arguments"]
            if args["target"]["map_id"] == "Farm" and args["seed_id"] in shopping.targets:
                targets[ref(args["target"])] = args["seed_id"]
    return targets


def decide_purchased_spring_crops(
    state: Data, plan: SeasonPlan, records: Sequence[Data], *, run_id: str, goal_id: str | None = None, water: bool = True,
) -> PlannedAction | None:
    """After the shopping policy finishes, keep calling until the purchased crops are wet.

    Returns None for a round with no purchases or a finished batch. Continue this
    phase on resume rather than rechecking shopping goals against post-plant stock.
    """
    shopping = plan.shopping
    if shopping is None:
        return None
    round_id = f"{run_id}:shopping:{shopping.goal_id}"
    scope = (run_id, state["save_key"], state["player"]["farmer_id"])
    scoped = [row for row in records if (row.get("run_id"), row.get("save_id"), row.get("farmer_id")) == scope]
    first_buy = next((row for row in scoped if row["status"] == "intent"
                      and row["evidence"].get("tool") == "shop_buy"
                      and (row.get("metadata", {}).get("purchase_round") or {}).get("operation_id") == round_id), None)
    if first_buy is None:
        return None

    day = state["game_date"]
    checkout = shopping_evidence(plan, scoped, day)
    if checkout is None or checkout.get("metadata", {}).get("purchase_departure") != round_id:
        raise SeasonPaused("spring_purchase_checkout_unverified")
    if checkout["game_date"] != day or date_order(day) < (1, 0, 2):
        raise SeasonPaused("spring_purchase_handoff_date_changed")
    after = journal_snapshot(checkout, "after")
    close_intent = next((row for row in scoped if row["status"] == "intent"
                         and row["operation_id"] == checkout["operation_id"]), None)
    before_close = journal_snapshot(close_intent, "before") if close_intent else {}
    if (not close_intent or close_intent["evidence"].get("tool") != "menu_close"
            or close_intent.get("metadata", {}).get("purchase_departure") != round_id
            or before_close.get("map_id") != "SeedShop" or after.get("map_id") != "SeedShop"
            or (before_close.get("menu_state") or {}).get("kind") != "shop"
            or (before_close.get("menu_state") or {}).get("id") != close_intent["evidence"]["arguments"].get("menu_id")
            or after.get("menu") is not None or after.get("menu_state") or not _newer(before_close, after)):
        raise SeasonPaused("spring_purchase_checkout_unverified")
    if not _left_shop(scoped, checkout):
        raise SeasonPaused("spring_purchase_departure_unverified")
    if state.get("menu") is not None or state.get("menu_state") or state.get("fishing"):
        raise SeasonPaused("spring_purchase_return_busy")

    _, opening = _checkpoint(journal_snapshot(first_buy, "before"))
    _, closing = _checkpoint(after)
    _, stock = _checkpoint(state)

    quantities = net_purchased_seeds(opening, closing, shopping.targets)
    batch_id = f"{round_id}:purchased-crops"
    _, planted = _planting_journal(state, scoped, batch_id, quantities)
    used = Counter(planted.values())
    if (any(seed in quantities and stock[seed, quality] < old for (seed, quality), old in opening.items())
            or any(seed_total(stock, seed) < seed_total(closing, seed) - used[seed] for seed in quantities)):
        raise SeasonPaused("spring_purchased_seed_stock_changed")

    location = state.get("map_id")
    if location != "Farm":
        destination = _RETURN.get(location)
        target = next(_exit_targets(state, destination), None) if destination else None
        if target is None:
            raise SeasonPaused("spring_purchase_return_unavailable")
        return PlannedAction(None, "travel_to", {"target": target}, metadata={"spring_purchase_return": round_id})

    action = decide_spring_planting(
        state, scoped, batch_id=batch_id, quantities=quantities, goal_id=goal_id, water=water,
        standard_layout=STANDARD_LAYOUT in plan.constraints,
    )
    if action is not None and action.tool == "farm_plant":
        seed = action.arguments["seed_id"]
        inventory = _inventory(state["inventory"])
        assert inventory is not None  # The stock checkpoint above used the same observation.
        matches = [item for item in inventory.items
                   if _equivalent_item(item.item_id, seed) and item.quantity]
        slots = {item.slot for item in matches}
        if not matches or None in slots or len(slots) != len(matches):
            raise SeasonPaused("spring_purchased_seed_slot_unknown")
        first = min(matches, key=lambda item: item.slot)
        if stock[seed, first.quality] <= opening[seed, first.quality]:
            raise SeasonPaused("spring_purchased_seed_reserve_conflict")
    return action
