"""The mine descent journal accepts only verified sweeps and proven no-hit interruptions."""

from .host_economy import _context, _mapping, _newer, _number, _rows
from .season_loop import Data, SeasonPaused, tile_at
from .season_mine_materials import _site

_MARKER = "mine_descent"
_NO_HIT = "mine_descent_cancelled_no_hit"
_INTERRUPTED = "mine_survival_interrupted"


def _source(frame: Data, field: str, args: Data) -> Data:
    rows = _rows(_mapping(frame.get("mining")).get(field))
    if rows is None:
        return {}
    matches = [row for row in rows if row.get("id") == args["target_id"] and row.get("target") == args["target"]]
    return dict(matches[0]) if len(matches) == 1 else {}


def _receipt_identity(args: Data, receipt: Data) -> bool:
    return (all(args.get(key) is not None and receipt.get(key) == args[key]
                for key in ("operation_id", "session_id", "control_epoch"))
            and receipt.get("target") == args.get("target"))


def scythe_proved(before: Data, after: Data, args: Data, receipt: Data) -> bool:
    native = _mapping(receipt.get("before"))
    outcome = _mapping(receipt.get("after"))
    site = _site(before)
    original = _source(before, "weeds", args)
    weeds = _rows(_mapping(after.get("mining")).get("weeds"))
    swept = _rows(outcome.get("swept_tiles"))
    changed = _rows(outcome.get("changed_tiles"))
    cleared = _rows(outcome.get("cleared"))
    tile = tile_at(after, args["target"])
    old = _number(original.get("remaining_durability"))
    target = args["target"]
    if (not _newer(before, after) or _site(after) != site or site[1] != args["visit_id"]
            or any(args[key] != before[key] for key in ("session_id", "control_epoch"))
            or not _receipt_identity(args, receipt) or outcome.get("same_visit") is not True
            or any(frame.get(key) != args[key] for frame in (native, outcome)
                   for key in ("visit_id", "target_id", "tool_slot", "tool_item_id"))
            or old is None or native.get("remaining_durability") != old or native.get("item_id") != original.get("item_id")
            or _number(outcome.get("swings")) != 1 or swept is None or target not in swept or changed is None or target not in changed
            or cleared is None or weeds is None or tile.get("in_bounds") is not True):
        return False
    result = receipt.get("status"), receipt.get("reason")
    if result == ("succeeded", "weed_cleared"):
        return (outcome.get("target_cleared") is True and target in cleared and tile.get("obstacle") != "weed"
                and all(row.get("target") != target and row.get("id") != args["target_id"] for row in weeds))
    refreshed = _source(after, "weeds", args)
    new = _number(refreshed.get("remaining_durability"))
    damage = _number(_mapping(_mapping(before.get("mining")).get("scythe")).get("hit_damage"))
    return (result == ("partial", "weed_damaged") and outcome.get("target_cleared") is False and target not in cleared
            and new is not None and damage is not None and 1 <= old - new <= damage
            and outcome.get("remaining_durability") == new and refreshed.get("item_id") == original.get("item_id"))


def _backpack(frame: Data) -> tuple[int, dict] | None:
    inv = _mapping(frame.get("inventory"))
    capacity = _number(inv.get("capacity"))
    rows = _rows(inv.get("items"))
    if not capacity or rows is None:
        return None
    result = {}
    for row in rows:
        slot, count, quality = (_number(row.get(key)) for key in ("slot", "quantity", "quality"))
        item = row.get("item_id")
        if slot is None or slot >= capacity or slot in result or not count or quality is None or not isinstance(item, str) or not item:
            return None
        result[slot] = (item, count, quality)
    return capacity, result


def mine_hit_cancelled(before: Data, current: Data, args: Data, receipt: Data) -> bool:
    """A cancelled native receipt can attest no invocation; unknown cannot."""
    if (receipt.get("status") != "cancelled" or receipt.get("reason") != _INTERRUPTED
            or not _receipt_identity(args, receipt)):
        return False
    old_context, new_context = _context(before), _context(current)
    old_epoch, new_epoch = map(_number, (old_context[-1], new_context[-1]))
    old_seq, new_seq = map(_number, (before.get("seq"), current.get("seq")))
    watch = _mapping(current.get("mine_survival"))
    event = _mapping(_mapping(current.get("social")).get("event_state"))
    if (old_context[:-1] != new_context[:-1] or not all(old_context[:-1]) or old_epoch is None or new_epoch is None
            or new_epoch <= old_epoch or args["control_epoch"] != old_epoch or args["session_id"] != old_context[-2]
            or old_seq is None or new_seq is None or new_seq <= old_seq
            or watch.get("enabled") is not True or watch.get("state") != "watching" or not _number(watch.get("remaining_ms"))
            or watch.get("interrupted_operation_id") not in (None, args["operation_id"])
            or event.get("controllable") is not True or event.get("active") is not False
            or current.get("menu") is not None or current.get("menu_state")):
        return False
    try:
        floor, visit = _site(before)
        current_site = _site(current)
    except SeasonPaused:
        return False
    if current_site != (floor, visit) or args.get("visit_id") != visit:
        return False
    # The bridge can interrupt before constructing a MiningJob. In that case
    # cancelled attests no invocation and there is no native mining snapshot.
    for frame in (receipt.get("before"), receipt.get("after")):
        if frame is None:
            continue
        native = _mapping(frame)
        if (native.get("floor") != floor or native.get("visit_id") != visit or native.get("target_id") != args["target_id"]
                or native.get("node_present") is False or _number(native.get("hits")) != 0
                or any(native.get(field) != [] for field in ("picked_up", "pickup_batches", "inventory_gains"))):
            return False
    source = _source(before, "nodes", args)
    refreshed = _source(current, "nodes", args)
    bag = _backpack(before)
    durability = _number(source.get("remaining_durability"))
    return (durability is not None and durability == _number(refreshed.get("remaining_durability"))
            and bool(source.get("item_id")) and source["item_id"] == refreshed.get("item_id")
            and bag is not None and bag == _backpack(current))
