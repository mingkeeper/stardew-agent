"""Rank wood work by current farm routes and propose one worthwhile clearance."""

from collections.abc import Sequence

from .route_cost import Clearance, Point, compare_route, neighbors, walking_distances
from .season_loop import Data, ref


def _point(tile: Data) -> Point:
    return tile["x"], tile["y"]


def wood_route(state: Data, tiles: list[Data], targets: Sequence[Data], blocked: set, *,
               timber: bool) -> tuple[int, Data | None]:
    """Return a target index and, when proven worthwhile, its first blocker."""
    player = state["player"]
    origin = _point(player)
    protected = {_point(target) for key in ("exits", "interactions") for row in state.get(key) or ()
                 if (target := row.get("target")) and target.get("map_id") == state["map_id"]}
    current = {_point(tile): tile for tile in tiles if tile.get("same_frame") is True
               and tile.get("in_bounds") is True and tile.get("map_id") == state["map_id"]}
    passable = {point for point, tile in current.items() if tile.get("route_passable") is True} - protected
    items = {row.get("item_id") for row in state["inventory"]["items"] if (row.get("quantity") or 0) > 0}
    energy = player.get("energy")
    clearances = {}
    can_work_timber = any(item and item.startswith("(T)") and item.endswith("Axe") for item in items)
    if type(energy) in (float, int) and (not timber or energy >= 2 and can_work_timber):
        for point, tile in current.items():
            mark = tile.get("route_clearance") or {}
            kind = mark.get("kind")
            if (kind in {"weed", "stone"} and tile.get("route_passable") is False
                    and tile.get("kind") == "obstacle" and tile.get("obstacle") == kind
                    and mark.get("item_id") in items and mark.get("item_id") is not None
                    and type(mark.get("energy")) in (float, int) and 0 <= mark["energy"] <= 2
                    and point not in protected and not tile.get("crop") and not tile.get("has_hoe_dirt")
                    and not tile.get("water_source") and ("farm_clear", ref(tile)) not in blocked):
                clearances[point] = Clearance(0.75 if kind == "weed" else 1.0, mark["energy"])

    allowed = passable | {origin}
    distances = walking_distances(origin, passable) if len(targets) > 1 else None
    choices = []
    for index, target in enumerate(targets):
        point = _point(target)
        stands = set(neighbors(point)) if timber else {point}
        # Do not clear a tool stand just to reach the work tile.
        comparison = compare_route(origin, stands & allowed, passable,
                                   clearances, distances=distances, energy_budget=max(0, (energy or 0) - (2 if timber else 0)))
        route = comparison.shortcut or comparison.around
        if route is not None:
            # A one-hit branch takes less work than a tree. Prefer it within two walking steps.
            branch_credit = 0.5 if timber and target.get("obstacle") == "twig" else 0.0
            choices.append((route.seconds - branch_credit, index, route.clears))
    if choices:
        _, index, clears = min(choices)
        return index, current[clears[0]] if clears else None
    # Legacy or incomplete frames retain existing actions. They never authorize a clearance.
    return 0, None
