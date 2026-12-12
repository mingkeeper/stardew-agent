"""Read keep-one progress for acquisitions verified in one spring journal."""

from collections import defaultdict
from collections.abc import Sequence

from .contracts import Inventory, TileRef
from .host_economy import _mapping, _number, _same_context
from .season.contracts import date_order
from .season.shopping_progress import journal_snapshot
from .season_closeout import _inventory_observation
from .season_closeout_evidence import derive_spring_closeout_inputs
from .season_loop import Data, ReadTool, SeasonPaused

_CATEGORIES = ("crops", "fish", "forage")


def _scoped_history(
    records: Sequence[Data], scope: tuple[str, str, str], state: Data, current_date: tuple[int, int, int],
) -> list[Data]:
    by_ref: dict[str, Data] = {}
    history = []
    for row in records:
        if (row.get("run_id"), row.get("save_id"), row.get("farmer_id")) != scope:
            continue
        evidence = _mapping(row.get("evidence"))
        ref = evidence.get("ref")
        if isinstance(ref, str) and ref:
            existing = by_ref.get(ref)
            if existing is not None:
                if existing != row:
                    raise SeasonPaused("spring_retention_evidence_ref_conflict")
                continue
            by_ref[ref] = row
        history.append(row)

    starts = [row for row in history if row.get("status") == "started"]
    if len(starts) != 1:
        raise SeasonPaused("spring_retention_run_unverified")
    mode = starts[0].get("mode")
    if mode not in ("live", "synthetic") or any(row.get("mode") != mode for row in history):
        raise SeasonPaused("spring_retention_journal_mode_mismatch")
    try:
        journal_snapshot(starts[0], "after")
    except SeasonPaused as error:
        raise SeasonPaused("spring_retention_run_unverified") from error
    for row in history:
        for key in ("before", "after"):
            try:
                snapshot = journal_snapshot(row, key)
                later = date_order(snapshot["game_date"]) > current_date
            except (SeasonPaused, KeyError, ValueError):
                continue
            if later or snapshot["session_id"] == state["session_id"] and snapshot["seq"] > state["seq"]:
                raise SeasonPaused("spring_retention_observation_stale")
    return history


def _category(intent: Data) -> str | None:
    details = _mapping(intent.get("evidence"))
    args = _mapping(details.get("arguments"))
    tool = details.get("tool")
    if tool == "fish_once":
        return "fish"
    if tool == "farm_harvest":
        return "forage" if _mapping(args.get("target")).get("map_id") == "Forest" else "crops"
    if tool == "farm_clear" and args.get("obstacle") == "forage":
        return "forage"
    return None


def _spring_acquisition_categories(history: Sequence[Data]) -> dict[str, set[str]]:
    operations = defaultdict(set)
    for row in history:
        operation = row.get("operation_id")
        if row.get("status") != "intent" or not isinstance(operation, str) or not operation:
            continue
        try:
            if date_order(row["game_date"])[:2] == (1, 0) and (category := _category(row)):
                operations[operation].add(category)
        except (KeyError, ValueError):
            continue
    return dict(operations)


def _coverage(statuses: Sequence[str], *, complete: bool = True) -> str:
    if "shortfall" in statuses:
        return "shortfall"
    return "verified" if complete and statuses and all(value == "verified" for value in statuses) else "unknown"


def _quantity_range(stock: Inventory | None, item_id: str) -> tuple[int | None, int]:
    if stock is None:
        return None, 0
    count = stock.quantity_of(item_id)
    if count is not None:
        return count, count
    known = Inventory(tuple(item for item in stock.items if item.quantity is not None))
    return None, known.quantity_of(item_id) or 0


async def read_spring_retention_progress(
    read: ReadTool, records: Sequence[Data], *, run_id: str, save_id: str, farmer_id: str,
    audited_chests: Sequence[TileRef] | None = None,
) -> Data:
    """Read current retention of acquired Spring Year 1 species.

    Use the same run journal and a current observation of its save and farmer.
    Only supply audited_chests when the caller can establish that it lists the
    entire storage scope. An empty list asserts that no storage can hold stock.
    A chest contributes only while already open in the current observation.
    """
    scope = (run_id, save_id, farmer_id)
    if not all(isinstance(value, str) and value.strip() for value in scope):
        raise ValueError("留一进度需要运行、存档和农夫标识")
    if any(not isinstance(chest, TileRef) for chest in audited_chests or ()):
        raise ValueError("已盘点箱位需要 TileRef")
    reply = await read("observe", {})
    state = _mapping(reply.get("observation"))
    if (reply.get("ok") is not True or not _same_context(state, state) or not _number(state.get("seq"))
            or (state.get("save_key"), _mapping(state.get("player")).get("farmer_id")) != scope[1:]):
        raise SeasonPaused("spring_retention_observation_unverified")
    try:
        current_date = date_order(state["game_date"])
    except ValueError as error:
        raise SeasonPaused("spring_retention_observation_unverified") from error
    if current_date[:2] != (1, 0) and current_date != (1, 1, 1):
        raise SeasonPaused("outside_spring_retention_dates")
    history = _scoped_history(records, scope, state, current_date)
    derived = derive_spring_closeout_inputs(history, run_id=run_id, save_id=save_id, farmer_id=farmer_id)
    intents = _spring_acquisition_categories(history)

    backpack, opened, chest_stock, chests = _inventory_observation(state, [*derived["known_chests"], *(audited_chests or ())])
    unknown_chests = [chest for chest in chests if chest != opened or chest_stock is None]
    storage_complete = audited_chests is not None and set(chests) == set(audited_chests) and not unknown_chests

    keep_one = {}
    proven = set()
    for item, evidence in derived["retention_evidence"].items():
        operations = {trace["operation_id"] for trace in evidence}
        proven.update(operations)
        bag, bag_minimum = _quantity_range(backpack, item)
        chest, chest_minimum = _quantity_range(chest_stock, item)
        retained = bag_minimum + chest_minimum > 0
        missing = bag == 0 and storage_complete and (opened is None or chest == 0)
        keep_one[item] = {
            "categories": sorted(set().union(*(intents[operation] for operation in operations))),
            "backpack_quantity": bag, "observed_chest_quantity": chest,
            "status": "verified" if retained else "shortfall" if missing else "unknown",
            "shortfall": 0 if retained else 1 if missing else None, "acquisition_evidence": evidence,
        }

    categories = {}
    for category in _CATEGORIES:
        items = sorted(item for item, row in keep_one.items() if category in row["categories"])
        unverified = sorted(operation for operation in intents.keys() - proven if category in intents[operation])
        categories[category] = {
            "item_ids": items, "unverified_operations": unverified,
            "status": _coverage([keep_one[item]["status"] for item in items], complete=not unverified),
        }
    return {
        "run_id": run_id, "save_id": save_id, "farmer_id": farmer_id,
        "game_date": state["game_date"], "session_id": state["session_id"], "seq": state["seq"],
        "control_epoch": state["control_epoch"], "storage_complete": storage_complete,
        "unknown_chests": [chest.to_dict() for chest in unknown_chests],
        "status": _coverage([row["status"] for row in categories.values()]),
        "categories": categories, "keep_one": keep_one,
    }
