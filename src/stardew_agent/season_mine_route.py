"""Estimate one honest shortcut to a mine node using same-frame route evidence."""

from collections.abc import Mapping
from dataclasses import dataclass

from .host_economy import _mapping, _number, _rows
from .route_cost import Clearance, compare_route, neighbors
from .season_loop import Data


@dataclass(frozen=True)
class MineShortcut:
    blocker: Mapping
    hits: int
    pickaxe: Mapping
    estimate: Data


def _point(row: Mapping, location: str) -> tuple[int, int] | None:
    x, y = _number(row.get("x")), _number(row.get("y"))
    return (x, y) if row.get("map_id") == location and x is not None and y is not None else None


def mine_shortcut(
    state: Data, destination: Mapping, *, hit_budget: int, energy_budget: float, action_budget: int,
    tried: set[tuple[str, str]],
) -> MineShortcut | None:
    """Return only the first blocker. The native action and next frame settle its effects."""
    location = state["map_id"]
    start = _point(_mapping(state.get("player")), location)
    goal = _point(_mapping(destination.get("target")), location)
    if start is None or goal is None or hit_budget <= 0 or energy_budget < 0 or action_budget <= 0:
        return None

    mine = _mapping(state.get("mining"))
    pickaxe = _mapping(mine.get("pickaxe"))
    damage, stamina, slot = (_number(pickaxe.get(key)) for key in ("hit_damage", "stamina_per_hit_upper_bound", "slot"))
    if not damage or stamina is None or stamina > 2 or slot is None or not isinstance(pickaxe.get("item_id"), str):
        return None
    items = _rows(_mapping(state.get("inventory")).get("items")) or ()
    if not any(item.get("slot") == slot and item.get("item_id") == pickaxe["item_id"] for item in items):
        return None

    passable, blocked = set(), set()
    for row in _rows(state.get("tiles")) or ():
        point = _point(row, location)
        if point is None or row.get("same_frame") is not True or row.get("in_bounds") is not True:
            continue
        if row.get("route_passable") is True:
            passable.add(point)
        elif row.get("route_passable") is False:
            blocked.add(point)
    blockers = {}
    for row in _rows(mine.get("nodes")) or ():
        point = _point(_mapping(row.get("target")), location)
        node_id, durability = row.get("id"), _number(row.get("remaining_durability"))
        if (point not in blocked or point in passable or point in (start, goal) or durability is None
                or not isinstance(node_id, str) or not node_id or (mine.get("visit_id"), node_id) in tried):
            continue
        hits = max(1, (durability + damage - 1) // damage)
        if hits <= min(12, hit_budget) and hits * stamina <= energy_budget:
            blockers[point] = (row, hits)
    if not blockers:
        return None

    # mine_node approaches an orthogonal neighbor and never walks through its destination.
    stands = set(neighbors(goal))
    costs = {point: Clearance(1.2 + 0.3 * (hits - 1), hits * stamina)
             for point, (_, hits) in blockers.items()}
    route = compare_route(start, stands, passable - {goal}, costs, energy_budget=energy_budget)
    if route.shortcut is None or route.around is None or not route.shortcut.clears:
        return None
    total_hits = sum(blockers[point][1] for point in route.shortcut.clears)
    if total_hits > hit_budget or len(route.shortcut.clears) > action_budget:
        return None
    first, hits = blockers[route.shortcut.clears[0]]
    return MineShortcut(first, hits, pickaxe, {
        "destination_id": destination["id"],
        "around_steps": route.around.steps, "around_seconds": route.around.seconds,
        "shortcut_steps": route.shortcut.steps, "shortcut_seconds": route.shortcut.seconds,
        "shortcut_hits": total_hits,
    })
