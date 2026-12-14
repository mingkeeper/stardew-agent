"""Evidence for bounded mine-host recovery outside ladder and reward actions."""

from .host_economy import _context, _mapping, _newer, _number, _rows
from .season_loop import Data
from .season_mine_descent_evidence import _backpack, _monster_point
from .season_mine_materials import _site
from .season_mine_route import _point

ROUTE_REJECTED = "mine_descent_route_not_executed"
ROUTE_TOOLS = {"mine_node": ("nodes", "node_present"), "mine_pickup": ("pickups", "drop_present")}
RouteTarget = tuple[str, str, tuple[int, int] | None]


def _targets(state: Data, rows, keys, *, point=_point):
    if rows is None or any(not isinstance(row.get("id"), str) for row in rows):
        return None
    return {row.get("id"): (point(_mapping(row.get("target")), state["map_id"]), *(row.get(key) for key in keys))
            for row in rows}


def progress_signature(state: Data):
    mining = _mapping(state.get("mining"))
    player = _mapping(state.get("player"))
    return (
        _site(state), _point(player, state["map_id"]), player.get("health"),
        _targets(state, _rows(mining.get("nodes")), ("remaining_durability",)),
        _targets(state, _rows(mining.get("weeds")), ("remaining_durability",)),
        _targets(state, _rows(mining.get("monsters")), ("health",), point=_monster_point),
        _targets(state, _rows(mining.get("rewards")), ("state",)),
        _targets(state, _rows(mining.get("transitions")), ("destination_level",)),
        _targets(state, _rows(state.get("pickups")), ("item_id", "quality", "quantity", "chunk_count")),
        _backpack(state),
    )


def route_plane(state: Data):
    location = state["map_id"]
    tiles = _rows(state.get("tiles"))
    if tiles is None:
        return None
    return {point: (tile.get("route_passable"), tile.get("obstacle"))
            for tile in tiles if tile.get("same_frame") is True and tile.get("in_bounds") is True
            and (point := _point(tile, location)) is not None}


def route_origin(state: Data):
    plane = route_plane(state)
    if plane is None:
        return None
    location = state["map_id"]
    threats = _rows(_mapping(state.get("mining")).get("monsters")) or ()
    monsters = _targets(state, [row for row in threats if _number(row.get("health"))], (), point=_monster_point)
    return _context(state)[:-1], _site(state), _point(_mapping(state.get("player")), location), plane, monsters


def route_target(tool: str, args: Data) -> RouteTarget:
    return tool, args["target_id"], _point(args["target"], args["target"]["map_id"])


def unreachable_proved(intent: Data, receipt: Data, after: Data) -> bool:
    details = intent["evidence"]
    before, tool, args = (details[key] for key in ("before", "tool", "arguments"))
    if (tool not in ROUTE_TOOLS or (receipt.get("status"), receipt.get("reason")) != ("failed", "unreachable")
            or not _newer(before, after) or _site(before) != _site(after)
            or intent["operation_id"] != args["operation_id"]
            or any(receipt.get(key) != args[key] for key in ("operation_id", "session_id", "control_epoch", "target"))
            or any(before.get(key) != args[key] for key in ("session_id", "control_epoch"))):
        return False
    floor, visit = _site(before)
    field, present = ROUTE_TOOLS[tool]
    if args["visit_id"] != visit or not all(
        native.get("floor") == floor and native.get("visit_id") == visit and native.get("target_id") == args["target_id"]
        and type(native.get("hits")) is int and native["hits"] == 0
        and native.get(present) is True
        and all(native.get(key) == [] for key in ("picked_up", "inventory_gains", "pickup_batches"))
        and _point(_mapping(native.get("position")), snapshot["map_id"]) == _point(snapshot["player"], snapshot["map_id"])
        for native, snapshot in ((_mapping(receipt.get("before")), before), (_mapping(receipt.get("after")), after))
    ):
        return False

    def target(state):
        source = state if field == "pickups" else _mapping(state.get("mining"))
        matches = [row for row in _rows(source.get(field)) or ()
                   if row.get("id") == args["target_id"] and row.get("target") == args["target"]]
        return matches[0] if len(matches) == 1 else None

    original, current = target(before), target(after)
    if original is None or original != current:
        return False
    if tool == "mine_node" and _number(original.get("remaining_durability")) is None:
        return False
    if tool == "mine_pickup" and (not _number(original.get("quantity")) or _number(original.get("quality")) is None):
        return False
    stock = _backpack(before)
    player = _mapping(before.get("player"))
    return (stock is not None and stock == _backpack(after)
            and all(type(player.get(key)) in (int, float) and player[key] == _mapping(after.get("player")).get(key)
                    for key in ("health", "energy")))
