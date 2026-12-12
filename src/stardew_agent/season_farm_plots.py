"""Read-only Farm plot preview for purchased spring seeds."""

from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Any

from .contracts import TileRef
from .season.contracts import SPRING_SHOPPING_SEEDS

_BEAN = "(O)473"
_FARM = "Farm"
_Point = tuple[int, int]
_Row = Mapping[str, Any]


def _point(row: object) -> _Point | None:
    if not isinstance(row, Mapping) or row.get("map_id") != _FARM:
        return None
    x, y = row.get("x"), row.get("y")
    if type(x) is int and type(y) is int and x >= 0 and y >= 0:
        return x, y
    return None


def _neighbors(point: _Point) -> Iterator[_Point]:
    x, y = point
    yield x, y - 1
    yield x - 1, y
    yield x + 1, y
    yield x, y + 1


def _connected(origin: _Point, walkable: set[_Point]) -> set[_Point]:
    reached = {origin}
    pending = [origin]
    while pending:
        for neighbor in _neighbors(pending.pop()):
            if neighbor in walkable and neighbor not in reached:
                reached.add(neighbor)
                pending.append(neighbor)
    return reached


def _workable(target: _Point, reachable: set[_Point]) -> bool:
    return any(neighbor in reachable for neighbor in _neighbors(target))


def _targets(rows: Iterable[_Row]) -> set[_Point]:
    return {point for row in rows if (point := _point(row.get("target"))) is not None}


def _access_blockers(observation: _Row) -> set[_Point]:
    return _targets(observation.get("exits") or ()) | _targets(
        row for row in observation.get("interactions") or () if row.get("kind") in {"chest", "npc"}
    )


def _farm_reachability(observation: _Row) -> tuple[dict[_Point, _Row], set[_Point]]:
    origin = _point(observation.get("player"))
    tiles = {
        point: row
        for row in observation.get("tiles") or ()
        if (point := _point(row)) is not None and row.get("same_frame") is True
    }
    walkable = {
        point for point, row in tiles.items()
        if row.get("in_bounds") is True and row.get("walkable") is True
        and row.get("kind") not in {"obstacle", "water"} and not row.get("obstacle")
        and (row.get("crop") or {}).get("crop_id") not in {"473", _BEAN}
    } - _access_blockers(observation)
    if observation.get("map_id") != _FARM or origin is None or origin not in walkable:
        return tiles, set()
    return tiles, _connected(origin, walkable)


def _validate_quantities(quantities: Mapping[str, int]) -> None:
    if quantities.keys() - SPRING_SHOPPING_SEEDS or any(
        type(count) is not int or count < 0 for count in quantities.values()
    ):
        raise ValueError("地块分配只接受受支持的春季种子 ID 和非负整数数量")


def allocate_spring_seed_plots(
    observation: _Row, quantities: Mapping[str, int], *, excluded: Collection[TileRef] = (),
) -> dict[str, Any]:
    """Preview this planting batch from one MCP observe.observation on the Farm.

    Quantities are the seeds to plant, not inventory targets. Each plot supplies a
    target, an adjacent working stand and whether tilling is needed. Shortfalls
    count only placements supported by this frame. Route checks use sampled
    passability, and cannot replace the bridge's collision checks when acting.
    """
    _validate_quantities(quantities)
    plots: dict[str, list[dict[str, Any]]] = {seed: [] for seed in quantities}
    origin = _point(observation.get("player"))
    tiles, reachable = _farm_reachability(observation)
    if origin is None or not reachable:
        return {
            "plots": plots, "shortfall": {seed: count for seed, count in quantities.items() if count},
            "reason": "farm_observation_unverified",
        }

    # Protect observed destinations and their reported approach squares from planting.
    exits = observation.get("exits") or ()
    interactions = observation.get("interactions") or ()
    reserved = {origin} | {(tile.x, tile.y) for tile in excluded if tile.map_id == _FARM}
    for row in (*exits, *interactions):
        reserved.update(point for field in ("target", "approach") if (point := _point(row.get(field))) is not None)
    work_targets = _targets(exits) | _targets(row for row in interactions if row.get("kind") == "chest")
    work_targets.update(point for point, row in tiles.items()
                        if row.get("crop") is not None or row.get("water_source") is True)
    access = {point for point in work_targets if _workable(point, reachable)}
    candidates = {
        point for point in reachable - reserved - work_targets
        if "crop" in tiles[point] and tiles[point]["crop"] is None
        and (tiles[point].get("has_hoe_dirt") is True or (
            tiles[point].get("has_hoe_dirt") is False and tiles[point].get("tillable") is True
        ))
        and _workable(point, reachable)
    }

    def preference(point: _Point) -> tuple[bool, int, int, int]:
        x, y = point
        return (tiles[point]["has_hoe_dirt"] is not True, abs(x - origin[0]) + abs(y - origin[1]), y, x)

    ordered = sorted(candidates, key=preference)
    beans: list[_Point] = []
    # Keep sampled routes intact, including their boundary towards unsampled ground.
    known = {point for point, row in tiles.items()
             if row.get("in_bounds") is False or type(row.get("walkable")) is bool}
    for point in ordered:
        if len(beans) == quantities.get(_BEAN, 0):
            break
        if any(x >= 0 and y >= 0 and (x, y) not in known for x, y in _neighbors(point)):
            continue
        remaining = reachable - {point}
        if (_connected(origin, remaining) != remaining
                or not all(_workable(target, remaining) for target in access.union(beans, {point}))):
            continue
        reachable = remaining
        beans.append(point)

    def assignments(points: list[_Point]) -> list[dict[str, Any]]:
        return [
            {
                "target": TileRef(_FARM, *target).to_dict(),
                "stand": TileRef(_FARM, *next(stand for stand in _neighbors(target) if stand in reachable)).to_dict(),
                "needs_till": tiles[target]["has_hoe_dirt"] is not True,
            }
            for target in points
        ]

    if _BEAN in plots:
        plots[_BEAN] = assignments(beans)
    remaining = [point for point in ordered if point in reachable and _workable(point, reachable)]
    for seed in quantities:
        if seed != _BEAN:
            count = quantities[seed]
            plots[seed] = assignments(remaining[:count])
            remaining = remaining[count:]
    shortfall = {seed: count - len(plots[seed]) for seed, count in quantities.items() if count > len(plots[seed])}
    return {"plots": plots, "shortfall": shortfall, "reason": "insufficient_safe_plots" if shortfall else None}
