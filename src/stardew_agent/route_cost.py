"""Compare observed walking with an estimated route through removable blockers."""

from collections import deque
from collections.abc import Mapping, Set
from dataclasses import dataclass
from heapq import heappop, heappush

Point = tuple[int, int]
STEP_SECONDS = 0.25


@dataclass(frozen=True)
class Clearance:
    seconds: float
    energy: float


@dataclass(frozen=True)
class Route:
    steps: int
    clears: tuple[Point, ...]
    seconds: float


@dataclass(frozen=True)
class RouteComparison:
    around: Route | None
    shortcut: Route | None


def neighbors(point: Point) -> tuple[Point, ...]:
    x, y = point
    return (x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y)


def walking_distances(start: Point, passable: Set[Point], *, until: Set[Point] | None = None) -> dict[Point, int]:
    """Breadth-first distances, optionally stopping once all requested points are reached."""
    remaining = set(until) if until is not None else None
    distances = {start: 0}
    pending = deque([start])
    while pending:
        point = pending.popleft()
        if remaining is not None:
            remaining.discard(point)
            if not remaining:
                break
        for step in neighbors(point):
            if step not in distances and step in passable:
                distances[step] = distances[point] + 1
                pending.append(step)
    return distances


def walking_route(distances: Mapping[Point, int], stands: Set[Point]) -> Route | None:
    steps = min((distances[p] for p in stands if p in distances), default=None)
    return Route(steps, (), steps * STEP_SECONDS) if steps is not None else None


def compare_route(start: Point, stands: Set[Point], passable: Set[Point],
                  clearances: Mapping[Point, Clearance], *, energy_budget: float,
                  allow_blocked_route: bool = False, distances: Mapping[Point, int] | None = None) -> RouteComparison:
    """Compare observed paths, optionally permitting a route through known blockers only."""
    def search(options: Mapping[Point, Clearance], limit: float = float("inf")) -> Route | None:
        queue = [(0.0, 0.0, start, 0, ())]
        # At a point, discard any visit costing at least as much time and stamina.
        settled: dict[Point, list[tuple[float, float]]] = {}
        while queue:
            seconds, energy, point, steps, clears = heappop(queue)
            if seconds >= limit:
                break
            labels = settled.setdefault(point, [])
            if any(cost <= seconds and spent <= energy for cost, spent in labels):
                continue
            labels.append((seconds, energy))
            if point in stands:
                return Route(steps, clears, seconds)
            for step in neighbors(point):
                if step in passable:
                    heappush(queue, (seconds + STEP_SECONDS, energy, step, steps + 1, clears))
                elif (clearance := options.get(step)) is not None and energy + clearance.energy <= energy_budget:
                    # Prefer saving stamina when otherwise equivalent. Charge each swing and its energy.
                    cost = STEP_SECONDS + clearance.seconds + STEP_SECONDS * clearance.energy
                    heappush(queue, (seconds + cost, energy + clearance.energy, step, steps + 1, (*clears, step)))
        return None

    around = search({}) if distances is None else walking_route(distances, stands)
    shortcut = (search(clearances, around.seconds if around else float("inf"))
                if clearances and (around is not None or allow_blocked_route) else None)
    return RouteComparison(around, shortcut)
