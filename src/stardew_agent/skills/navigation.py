"""Deterministic navigation and menus for the offline farm."""

from collections import deque

from ..contracts import TileRef


def _ref(map_id: str, x: int, y: int) -> TileRef:
    return TileRef(map_id, x, y)


# The offline farm has the same route shape as the vanilla standard farm.
EXITS = (
    (_ref("Farm", 79, 17), _ref("BusStop", 0, 23)),
    (_ref("BusStop", 0, 23), _ref("Farm", 79, 17)),
    (_ref("BusStop", 36, 23), _ref("Town", 0, 54)),
    (_ref("Town", 0, 54), _ref("BusStop", 36, 23)),
    (_ref("Town", 43, 55), _ref("SeedShop", 5, 17)),
    (_ref("SeedShop", 5, 18), _ref("Town", 43, 55)),
    (_ref("Town", 52, 20), _ref("CommunityCenter", 32, 23)),
    (_ref("CommunityCenter", 32, 24), _ref("Town", 52, 21)),
    (_ref("Town", 94, 37), _ref("JojaMart", 16, 24)),
    (_ref("JojaMart", 16, 25), _ref("Town", 94, 38)),
    (_ref("Town", 50, 103), _ref("BoatTunnel", 6, 12)),
    (_ref("BoatTunnel", 6, 13), _ref("Town", 50, 102)),
)
COUNTER = _ref("SeedShop", 4, 17)
PIERRE = _ref("SeedShop", 6, 17)


def exits_from(map_id: str, *, shop_open: bool):
    return tuple({
        "id": f"{source.map_id}:{source.x}:{source.y}",
        "target": source.to_dict(), "destination": destination.to_dict(),
        "available": shop_open or destination.map_id != "SeedShop",
    } for source, destination in EXITS if source.map_id == map_id)


def interactions_at(map_id: str):
    if map_id != "SeedShop":
        return ()
    return (
        {"id": "counter:SeedShop", "kind": "counter", "target": COUNTER.to_dict(),
         "approach": _ref("SeedShop", 5, 17).to_dict()},
        {"id": "npc:Pierre", "kind": "npc", "target": PIERRE.to_dict(),
         "approach": _ref("SeedShop", 5, 17).to_dict()},
    )


def find_route(start: str, destination: str) -> list[tuple[TileRef, TileRef]] | None:
    frontier = deque([(start, [])])
    visited = {start}
    while frontier:
        current, route = frontier.popleft()
        if current == destination:
            return route
        for source, entry in EXITS:
            if source.map_id == current and entry.map_id not in visited:
                visited.add(entry.map_id)
                frontier.append((entry.map_id, [*route, (source, entry)]))
    return None
