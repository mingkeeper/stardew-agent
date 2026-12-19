"""Native action evidence and recovery checks for the mine descent journal."""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence

from .host_economy import _context, _mapping, _newer, _number, _rows
from .route_cost import Point, neighbors
from .season_loop import COMPLETED_ACTION_STATUSES, Data, SeasonPaused, tile_at
from .season_mine_materials import _guid, _reconcile, _site, _totals, native_stamina
from .season_mine_route import _point

_MARKER = "mine_descent"
_NO_HIT = "mine_descent_cancelled_no_hit"
_INTERRUPTED = "mine_survival_interrupted"
_INTERRUPTED_BROKEN = "mine_descent_interrupted_node_broken"
_INTERRUPTED_DAMAGED = "mine_descent_interrupted_node_damaged"
_INTERRUPTED_UNVERIFIED = "mine_descent_interrupted_node_unverified"
_DEFENSE_PENDING = "mine_descent_defense_pending"
_DEFENSE_UNVERIFIED = "mine_descent_defense_unverified"
_STALE_REJECTED = "mine_descent_stale_control_rejected"
_NO_SWING = "mine_descent_cancelled_no_swing"
_SCYTHE_CLEARED = "mine_descent_interrupted_scythe_cleared"
_SCYTHE_UNVERIFIED = "mine_descent_scythe_unverified"
_NO_DESCENT = "mine_descent_cancelled_no_transition"
_TRANSITION_UNVERIFIED = "mine_descent_transition_unverified"
_TRANSITION_READY = "mine_descent_transition_resume_ready"
_TRANSITION_SAMPLE = "mine_descent_transition_defense_sample"
_DEFENSE_STATES = {"blocked", "defending", "evading", "rechecking", "recovering", "retreating"}


def _monster_point(target: Mapping, location: str) -> Point | None:
    # Native monster centers can leave the tile plane temporarily.
    x, y = target.get("x"), target.get("y")
    return (x, y) if target.get("map_id") == location and type(x) is int and type(y) is int else None


def threat_distance_squared(point: Point, monster: Point) -> int:
    return (point[0] - monster[0]) ** 2 + (point[1] - monster[1]) ** 2


def initial_isolation_watch(protection: Mapping, epoch: int | None) -> bool:
    # The first native lease has no recovery generation yet.
    return epoch == 0 and "recovered_epoch" in protection and protection["recovered_epoch"] is None


def _ready_watch(frame, watch, epoch):
    # The current lease may start after previous visits or survive the end
    # of a shorter command. Its ready flag is scoped to this visit and tick.
    if "execution" in watch:
        window = _mapping(watch["execution"])
        return (window.get("ready") is True and _guid(window.get("authorization_id"))
                and _number(window.get("serial")) is not None and _number(window.get("control_epoch")) == epoch
                and window.get("visit_id") == _site(frame)[1])
    return epoch == _number(watch.get("recovered_epoch")) or initial_isolation_watch(watch, epoch)


def _compact_path(start, steps, location, forbidden):
    if steps is None or len(steps) > 96:
        return None
    path = [start, *(_point(tile, location) for tile in steps)]
    if (None in path or forbidden.intersection(path[1:]) or len(set(path)) != len(path)
            or any(step not in neighbors(previous) for previous, step in zip(path, path[1:]))):
        return None
    return path


def _compact_cells(frame, location):
    tiles = [(point, tile) for tile in _rows(frame.get("tiles")) or ()
             if tile.get("same_frame") is True and (point := _point(tile, location)) is not None]
    return ({point: tile.get("route_passable") for point, tile in tiles if tile.get("in_bounds") is True},
            {point for point, tile in tiles if tile.get("in_bounds") is False})


def _compact_monsters(mine, location):
    monsters = _rows(mine.get("monsters"))
    if monsters is None:
        return None
    actors = {}
    for monster in monsters:
        health = _number(monster.get("health"))
        if health == 0:
            continue
        identity = monster.get("id")
        point = _monster_point(_mapping(monster.get("target")), location)
        if health is None or not isinstance(identity, str) or not identity or identity in actors or point is None:
            return None
        actors[identity] = point
    return actors


def _compact_threats(actors, path):
    return {identity for identity, point in actors.items()
            if any(abs(x - point[0]) + abs(y - point[1]) <= 2 for x, y in path)}


def mine_obstacle_durability(kind: str, value: object) -> int | None:
    durability = _number(value)
    # Native weeds at zero still occupy their tile until a scythe sweep.
    return durability if kind == "weed" or (kind == "stone" and durability) else None


def mine_obstacle_hits(kind: str, value: object, damage: int | None) -> int | None:
    durability = mine_obstacle_durability(kind, value)
    return max(1, (durability + damage - 1) // damage) if durability is not None and damage else None


def _compact_obstacles(mine, location):
    obstacles = {}
    for kind, field in (("stone", "nodes"), ("weed", "weeds")):
        for row in _rows(mine.get(field)) or ():
            point = _point(_mapping(row.get("target")), location)
            if point is not None:
                obstacles.setdefault(point, []).append((kind, row))
    return obstacles


def compact_ladder_routes(frame: Data) -> dict[str, Data]:
    """Check compact native proofs against the same observation and known cells."""
    mine = _mapping(frame.get("mining"))
    proofs = _rows(mine.get("ladder_routes"))
    watch = _mapping(frame.get("mine_survival"))
    epoch = _number(frame.get("control_epoch"))
    if (not proofs or epoch is None or watch.get("enabled") is not True
            or watch.get("clearance_supported") is not True or watch.get("state") != "watching"):
        return {}
    floor, visit = _site(frame)
    location = frame["map_id"]
    start = _point(_mapping(frame.get("player")), location)
    if start is None:
        return {}
    transitions = _rows(mine.get("transitions")) or ()
    ladder_tiles = {_point(_mapping(row.get("target")), location) for row in transitions
                    if row.get("kind") == "ladder_down"}
    cells, outside = _compact_cells(frame, location)
    obstacles = _compact_obstacles(mine, location)
    clearable = {point for point, rows in obstacles.items() if len(rows) == 1
                 for kind, row in rows if mine_obstacle_durability(kind, row.get("remaining_durability")) is not None}
    actors = _compact_monsters(mine, location)
    if actors is None:
        return {}

    verified, seen = {}, set()
    for proof in proofs:
        identity, status, ids = (proof.get(key) for key in ("target_id", "status", "blocker_ids"))
        if not isinstance(identity, str) or not identity or identity in seen:
            return {}
        seen.add(identity)
        matches = [row for row in transitions if row.get("id") == identity]
        target = _point(_mapping(proof.get("target")), location)
        steps = _rows(proof.get("path"))
        if (proof.get("visit_id") != visit or _number(proof.get("control_epoch")) != epoch
                or _point(_mapping(proof.get("start")), location) != start or target is None
                or _number(proof.get("destination_level")) != floor + 1 or floor >= 120
                or len(matches) != 1 or matches[0].get("kind") != "ladder_down"
                or matches[0].get("destination_level") != floor + 1 or matches[0].get("target") != proof.get("target")
                or steps is None or len(steps) > 96 or not isinstance(ids, list)):
            continue
        path = _compact_path(start, steps, location, ladder_tiles | outside | {target})
        if path is None or start in (outside | {target}) or target in outside or path[-1] not in neighbors(target):
            continue
        if any(step in obstacles and step not in clearable for step in path[1:]):
            continue
        clearance = proof.get("clearance")
        walk = path
        if status == "clearance":
            source = _mapping(clearance)
            kind = source.get("kind")
            prefix = _rows(source.get("path"))
            if kind not in ("stone", "weed") or prefix is None or len(prefix) > 40 or len(prefix) >= len(steps):
                continue
            field = "nodes" if kind == "stone" else "weeds"
            matches = [row for row in _rows(mine.get(field)) or () if row.get("id") == source.get("target_id")]
            if (len(matches) != 1 or not isinstance(source.get("target_id"), str) or not source["target_id"]
                    or matches[0].get("target") != source.get("target")
                    or mine_obstacle_durability(kind, matches[0].get("remaining_durability")) is None
                    or list(prefix) != list(steps[:len(prefix)]) or source.get("target") != steps[len(prefix)]
                    or _point(_mapping(source.get("stand")), location) != path[len(prefix)]
                    or cells.get(path[len(prefix) + 1]) is True):
                continue
            walk = path[:len(prefix) + 1]
        elif status not in ("clear", "threat_blocked") or clearance is not None:
            continue
        # A threat-only route is never a movement permit. The same creature
        # can obscure its tile and the neighboring tile with its collision box.
        occupied = set(actors.values()) if status == "threat_blocked" else set()
        if any(step in cells and cells[step] is not True
               and not (status == "threat_blocked" and (step in clearable or cells[step] is False
                        and (step in occupied or any(point in occupied for point in neighbors(step)))))
               for step in walk[1:]):
            continue
        if status == "clearance" and any(step in cells and cells[step] is not True and step not in clearable
                                         for step in path[len(walk):]):
            continue
        hazard_cells = [*walk, path[len(walk)]] if status == "clearance" else [*walk, target]
        threatened = _compact_threats(actors, hazard_cells)
        if status == "threat_blocked":
            if (not threatened or not ids or any(not isinstance(name, str) or name not in actors for name in ids)
                    or len(set(ids)) != len(ids) or not threatened <= set(ids)):
                continue
        elif ids or threatened:
            continue
        verified[identity] = proof
    return verified


def compact_target_routes(frame: Data) -> dict[tuple[str, str], tuple[Data, int, int]]:
    """Validate a target route and return its transit pickaxe and scythe hits."""
    mine = _mapping(frame.get("mining"))
    proofs = _rows(mine.get("target_routes"))
    watch = _mapping(frame.get("mine_survival"))
    epoch = _number(frame.get("control_epoch"))
    if (not proofs or epoch is None or watch.get("enabled") is not True
            or watch.get("clearance_supported") is not True or watch.get("state") != "watching"):
        return {}
    _, visit = _site(frame)
    location = frame["map_id"]
    start = _point(_mapping(frame.get("player")), location)
    actors = _compact_monsters(mine, location)
    if start is None or actors is None:
        return {}
    cells, outside = _compact_cells(frame, location)
    ladder_tiles = {_point(_mapping(row.get("target")), location) for row in _rows(mine.get("transitions")) or ()
                    if row.get("kind") == "ladder_down"}
    nodes = _rows(mine.get("nodes")) or ()
    obstacles = _compact_obstacles(mine, location)
    tool_damage = {}
    if pickaxe := _pickaxe_identity(frame):
        tool_damage["stone"] = pickaxe[2]
    scythe = _mapping(mine.get("scythe"))
    bag, slot = _backpack(frame), _number(scythe.get("slot"))
    if (bag and slot is not None and isinstance(item := scythe.get("item_id"), str)
            and bag[1].get(slot, ())[:2] == (item, 1) and (damage := _number(scythe.get("hit_damage")))):
        tool_damage["weed"] = damage

    verified, seen = {}, set()
    for proof in proofs:
        identity, kind, status = (proof.get(key) for key in ("target_id", "target_kind", "status"))
        if (not isinstance(identity, str) or not identity or kind not in ("node", "chest", "coal_bag")
                or status not in ("clear", "clearance")):
            continue
        if (kind, identity) in seen:
            return {}
        seen.add((kind, identity))
        sources = nodes if kind == "node" else [row for row in _rows(mine.get("rewards")) or ()
                                                if row.get("kind") == kind and row.get("state") == "available"]
        matches = [row for row in sources if row.get("id") == identity]
        target = _point(_mapping(proof.get("target")), location)
        stand = _point(_mapping(proof.get("stand")), location)
        steps = _rows(proof.get("path"))
        if (proof.get("visit_id") != visit or _number(proof.get("control_epoch")) != epoch
                or _point(_mapping(proof.get("start")), location) != start or len(matches) != 1
                or matches[0].get("target") != proof.get("target") or target is None or stand is None
                or start == target or target in outside or start in outside):
            continue
        if kind == "node":
            durability = mine_obstacle_durability("stone", proof.get("remaining_durability"))
            if (stand not in neighbors(target) or durability is None
                    or durability != mine_obstacle_durability("stone", matches[0].get("remaining_durability"))
                    or proof.get("item_id") != matches[0].get("item_id")):
                continue
        elif proof.get("stand") != matches[0].get("approach"):
            continue
        path = _compact_path(start, steps, location, ladder_tiles | outside | {target})
        if path is None or path[-1] != stand:
            continue

        hits = Counter()
        blocks = []
        for index, step in enumerate(path[1:]):
            objects = obstacles.get(step, [])
            if not objects and (step not in cells or cells[step] is True):
                continue
            if len(objects) != 1 or cells.get(step) is True:
                break
            obstacle_kind, obstacle = objects[0]
            swings = mine_obstacle_hits(obstacle_kind, obstacle.get("remaining_durability"), tool_damage.get(obstacle_kind, 0))
            if swings is None or any(not isinstance(obstacle.get(key), str) or not obstacle[key] for key in ("id", "item_id")):
                break
            hits[obstacle_kind] += swings
            blocks.append((index, obstacle_kind, obstacle))
        else:
            if _number(proof.get("cost")) != len(steps) + 5 * hits.total():
                continue
            clearance = proof.get("clearance")
            if status == "clear":
                if blocks or clearance is not None or _compact_threats(actors, [*path, target]):
                    continue
            else:
                if not blocks:
                    continue
                index, obstacle_kind, obstacle = blocks[0]
                source = _mapping(clearance)
                if (index > 40 or source.get("path") != list(steps[:index])
                        or _point(_mapping(source.get("stand")), location) != path[index]
                        or source.get("kind") != obstacle_kind or source.get("target_id") != obstacle.get("id")
                        or mine_obstacle_durability(obstacle_kind, source.get("remaining_durability"))
                        != obstacle["remaining_durability"]
                        or source.get("target") != obstacle.get("target") or source.get("item_id") != obstacle.get("item_id")
                        or _compact_threats(actors, path[:index + 2])):
                    continue
            verified[kind, identity] = (proof, hits["stone"], hits["weed"])
    return verified


def isolated_node_routes(frame: Data) -> dict[str, Data]:
    """Bind bridge-proved isolation to the current monsters and exact mine path."""
    mining = _mapping(frame.get("mining"))
    proofs = _rows(mining.get("isolated_node_routes"))
    protection = _mapping(frame.get("mine_survival"))
    epoch = _number(frame.get("control_epoch"))
    if (not proofs or protection.get("clearance_supported") is not True or protection.get("enabled") is not True
            or protection.get("state") != "watching" or protection.get("reason") is not None
            or protection.get("interrupted_operation_id", False) is not None
            or epoch is None or not _ready_watch(frame, protection, epoch)):
        return {}
    _, visit = _site(frame)
    location = frame["map_id"]
    start = _point(_mapping(frame.get("player")), location)
    monsters = _rows(mining.get("monsters"))
    nodes = _rows(mining.get("nodes"))
    if start is None or not monsters or not nodes:
        return {}
    actors = {}
    for row in monsters:
        identity, point, health = row.get("id"), _monster_point(_mapping(row.get("target")), location), _number(row.get("health"))
        if not isinstance(identity, str) or not identity or identity in actors or point is None or not health:
            return {}
        if abs(start[0] - point[0]) + abs(start[1] - point[1]) <= 3:
            return {}
        actors[identity] = point
    walkable = {point for tile in _rows(frame.get("tiles")) or ()
                if tile.get("same_frame") is True and tile.get("in_bounds") is True and tile.get("route_passable") is True
                and (point := _point(tile, location)) is not None}
    verified, seen = {}, set()
    for proof in proofs:
        identity = proof.get("target_id")
        if not isinstance(identity, str) or not identity or identity in seen:
            return {}
        seen.add(identity)
        target = _point(_mapping(proof.get("target")), location)
        stand = _point(_mapping(proof.get("stand")), location)
        path = _rows(proof.get("path"))
        covers = proof.get("monster_ids")
        matches = [node for node in nodes if node.get("id") == identity]
        if (proof.get("visit_id") != visit or _number(proof.get("control_epoch")) != epoch
                or _point(_mapping(proof.get("start")), location) != start
                or target is None or stand not in neighbors(target) or path is None
                or not isinstance(covers, list) or not covers or len(matches) != 1
                or matches[0].get("target") != proof.get("target")):
            continue
        route = [start, *(_point(tile, location) for tile in path)]
        if (route[-1] != stand or len(set(route)) != len(route) or target in route
                or any(step not in walkable or step not in neighbors(previous) for previous, step in zip(route, route[1:]))):
            continue
        nearby = {name: point for name, point in actors.items()
                  if any(threat_distance_squared(tile, point) <= 36 for tile in (*route, target))}
        # An off-plane actor can be a threat but cannot prove a terrain seal.
        if covers != sorted(nearby) or any(min(point) < 0 for point in nearby.values()):
            continue
        for point in nearby.values():
            distances = [threat_distance_squared(tile, point) for tile in route]
            if distances != sorted(distances) or threat_distance_squared(target, point) < distances[0]:
                break
        else:
            verified[identity] = dict(proof)
    return verified


def stationary_shell_routes(frame: Data) -> dict[str, Data]:
    """Select native isolation certificates covering only the verified shelled crab."""
    watch = _mapping(frame.get("mine_survival"))
    probe = _mapping(watch.get("engagement_probe"))
    target = _mapping(probe.get("target"))
    identity, shell = target.get("id"), _number(target.get("shell_health"))
    epoch = _number(frame.get("control_epoch"))
    engagement = _rows(_mapping(frame.get("mining")).get("engagement_node_routes"))
    if (engagement not in ([], ()) or probe.get("reason") != "stationary_shell"
            or target.get("shell_state") != "stationary_guarded"
            or not isinstance(identity, str) or not identity or shell is None or shell <= 4
            or epoch is None or _number(probe.get("control_epoch")) != epoch
            or probe.get("visit_id") != _site(frame)[1]):
        return {}
    return {node: proof for node, proof in isolated_node_routes(frame).items() if proof["monster_ids"] == [identity]}


def retained_interruption_chain(frame: Data, records: Sequence[Data]) -> str | None:
    """Check marker continuity. The caller's ledger verifies each original effect."""
    watch = _mapping(frame.get("mine_survival"))
    marker = watch.get("interrupted_operation_id")
    epoch = _number(frame.get("control_epoch"))
    if (not isinstance(marker, str) or not marker or epoch is None
            or _number(watch.get("recovered_epoch")) != epoch):
        return None
    lifecycle = [(index, row) for index, row in enumerate(records) if row["operation_id"] == marker
                 and row["status"] not in {"paused", "resumed"}]
    if len(lifecycle) != 3 or [row["status"] for _, row in lifecycle[:2]] != ["intent", "receipt"]:
        return None
    (_, intent), (_, receipt), (index, settled) = lifecycle
    proof = _mapping(receipt["evidence"].get("receipt"))
    after = settled["evidence"].get("after")
    reasons = {"mine_node": {_NO_HIT, _INTERRUPTED_BROKEN, _INTERRUPTED_DAMAGED},
               "mine_transition": {_NO_DESCENT}, "mine_scythe": {_NO_SWING, _SCYTHE_CLEARED}}
    tool = intent["evidence"].get("tool")
    # An arrival at a combat approach cell and an already opened coal bag
    # settle as observed, even when the native receipt was interrupted.
    observed = (settled["status"] == "observed" and (tool, settled["evidence"].get("verified_by")) in {
        ("move_to", "mine_wave_step"), ("mine_reward", "mine_coal_opened"),
    })
    deferred = settled["status"] == "deferred" and settled["evidence"].get("reason") in reasons.get(tool, ())
    if (_MARKER not in intent["metadata"] or proof.get("reason") != _INTERRUPTED
            or proof.get("operation_id") != marker or not (observed or deferred)
            or not isinstance(after, dict) or deferred and _site(after) == _site(frame)):
        return None

    context = _context(frame)

    def retained(observed):
        protection = _mapping(observed.get("mine_survival"))
        return (_context(observed) == context and protection.get("interrupted_operation_id") == marker
                and _number(protection.get("recovered_epoch")) == epoch and protection.get("enabled") is True
                and protection.get("state") == "watching" and protection.get("reason") is None)

    if not retained(after) or not retained(frame):
        return None
    previous = after
    pending = None
    received = False
    for row in records[index + 1:]:
        if any(row.get(key) != settled.get(key) for key in ("run_id", "mode", "save_id", "farmer_id")):
            return None
        status, operation = row["status"], row["operation_id"]
        if status == "intent":
            if pending is not None or not operation or _MARKER not in row["metadata"]:
                return None
            pending, received = operation, False
        elif status == "receipt":
            if not pending or operation != pending or received:
                return None
            received = True
        elif status in COMPLETED_ACTION_STATUSES | {"deferred"}:
            if not pending or operation != pending or not received:
                return None
            pending = None
        for key in ("before", "after"):
            observed = row["evidence"].get(key)
            if isinstance(observed, dict) and observed != previous:
                if not _newer(previous, observed) or not retained(observed):
                    return None
                previous = observed
    if pending or _site(previous) != _site(frame) or (frame != previous and not _newer(previous, frame)):
        return None
    return marker


def settled_engagement_interruption(frame: Data, records: Sequence[Data]) -> str | None:
    """Use only a settled same-visit marker or the verified prefix leading here."""
    watch = _mapping(frame.get("mine_survival"))
    identity = watch.get("interrupted_operation_id")
    if not isinstance(identity, str) or not identity:
        return None
    for row in reversed(records):
        if row["operation_id"] != identity or row["status"] != "deferred":
            continue
        evidence = row["evidence"]
        after = evidence.get("after")
        if (evidence.get("reason") in {_NO_DESCENT, _NO_SWING, _NO_HIT, _SCYTHE_CLEARED, _INTERRUPTED_DAMAGED, _INTERRUPTED_BROKEN}
                and isinstance(after, dict) and after["seq"] <= frame["seq"]
                and _context(after) == _context(frame) and _site(after) == _site(frame)):
            return identity
    # The full journal is supplied when replaying an older strike. Stop
    # before that intent so a later visit cannot validate an earlier choice.
    for index, row in enumerate(records):
        if row["status"] == "intent" and row["evidence"].get("before") == frame:
            records = records[:index]
            break
    return retained_interruption_chain(frame, records)


def mine_opening(frame: Data, avoided=()) -> Data | None:
    """Accept one adjacent step, skipping spent edges without guessing a new route."""
    watch = _mapping(frame.get("mine_survival"))
    probe = _mapping(watch.get("engagement_probe"))
    primary = _mapping(probe.get("opening"))
    if not primary:
        return None
    for step in (primary, *(_rows(probe.get("alternatives")) or ())[:3]):
        if checked := _checked_opening(frame, watch, probe, step):
            tool = {"walk": "move_to", "stone": "mine_node", "weed": "mine_scythe"}[checked["kind"]]
            key = tool, checked.get("target_id"), _point(checked["target"], frame["map_id"])
            if key not in avoided:
                return checked
    return None


def _checked_opening(frame, watch, probe, step):
    mine = _mapping(frame.get("mining"))
    actor = _mapping(probe.get("target"))
    jumping = (probe.get("reason") == "ground_state_unverified" and actor.get("id") == step.get("monster_id")
               and type(actor.get("ready_to_jump")) is int and actor.get("charging") is False and actor.get("flying") is False)
    if (not step or mine.get("engagement_node_routes") != [] or watch.get("enabled") is not True
            or watch.get("clearance_supported") is not True or watch.get("state") != "watching"
            or watch.get("reason") is not None or _mapping(watch.get("food")).get("pending") is not None
            or not jumping and probe.get("reason") not in {"no_clearance_route", "no_verified_stone"}
            or _number(probe.get("control_epoch")) != frame.get("control_epoch")
            or probe.get("visit_id") != _site(frame)[1]):
        return None
    location = frame["map_id"]
    start = _point(frame["player"], location)
    target = _point(_mapping(step.get("target")), location)
    actors = _compact_monsters(mine, location)
    actor = step.get("monster_id")
    if (not actors or not isinstance(actor, str) or actor not in actors or start is None
            or _point(_mapping(step.get("start")), location) != start or target not in neighbors(start)
            or _monster_point(_mapping(step.get("monster_tile")), location) != actors[actor]
            or threat_distance_squared(start, actors[actor]) > 36
            or any(abs(x - start[0]) + abs(y - start[1]) < 2 for x, y in actors.values())):
        return None
    cells, _ = _compact_cells(frame, location)
    kind = step.get("kind")
    if kind == "walk":
        if cells.get(target) is not True or step.get("target_id") is not None or target in actors.values():
            return None
    elif kind in ("weed", "stone"):
        if (cells.get(target) is not False or not step.get("target_id")
                or not _source(frame, "nodes" if kind == "stone" else "weeds", step)):
            return None
    else:
        return None
    return dict(step)


def engagement_blockers(proof: Data) -> Sequence[Data]:
    return (_rows(proof["blockers"]) or ()) if "blockers" in proof else (proof,)


def engagement_node_routes(frame: Data, settled_interruption: str | None = None) -> list[Data]:
    """Validate a native route and its ordered blocking rocks in this observation."""
    mining = _mapping(frame.get("mining"))
    proofs = _rows(mining.get("engagement_node_routes"))
    watch = _mapping(frame.get("mine_survival"))
    epoch = _number(frame.get("control_epoch"))
    if (not proofs or epoch is None or watch.get("clearance_supported") is not True
            or watch.get("enabled") is not True or watch.get("state") != "watching" or watch.get("reason") is not None
            or watch.get("interrupted_operation_id", False) not in (None, settled_interruption)
            or not _ready_watch(frame, watch, epoch)):
        return []
    _, visit = _site(frame)
    location = frame["map_id"]
    start = _point(_mapping(frame.get("player")), location)
    if start is None:
        return []
    actors = {}
    for row in _rows(mining.get("monsters")) or ():
        identity, point = row.get("id"), _monster_point(_mapping(row.get("target")), location)
        if not isinstance(identity, str) or not identity or point is None or identity in actors or not _number(row.get("health")):
            return []
        actors[identity] = point
    tiles = {point: row.get("route_passable") for row in _rows(frame.get("tiles")) or ()
             if row.get("same_frame") is True and row.get("in_bounds") is True
             and (point := _point(row, location)) is not None}
    verified = []
    for proof in proofs:
        target, stand, attack = (_point(_mapping(proof.get(key)), location)
                                 for key in ("target", "stand", "engagement_stand"))
        walk, engage = (_rows(proof.get(key)) for key in ("path", "engagement_path"))
        monster_id = proof.get("monster_id")
        monster = actors.get(monster_id) if isinstance(monster_id, str) else None
        if (proof.get("visit_id") != visit or _number(proof.get("control_epoch")) != epoch
                or _point(_mapping(proof.get("start")), location) != start
                or target is None or stand is None or attack is None or walk is None or not engage
                or len(engage) > 12
                or monster is None or min(monster) < 0 or threat_distance_squared(start, monster) > 36
                or tiles.get(target) is not False):
            continue
        blockers = engagement_blockers(proof)
        fields = ("target_id", "target", "required_hits", "hit_stamina")
        if (not 1 <= len(blockers) <= 2 or any(blockers[0].get(key) != proof.get(key) for key in fields)):
            continue
        blocked = []
        for row in blockers:
            point = _point(_mapping(row.get("target")), location)
            hits, cost = _number(row.get("required_hits")), native_stamina(row.get("hit_stamina"))
            if (point is None or point in blocked or tiles.get(point) is not False or not hits
                    or cost is None or not 0 <= cost <= 2
                    or not isinstance(row.get("target_id"), str) or not row["target_id"]
                    or not _source(frame, "nodes", row)):
                break
            blocked.append(point)
        if len(blocked) != len(blockers):
            continue
        steps = [_point(step, location) for step in engage]
        approach = [_point(step, location) for step in walk]
        if (len(steps) <= len(approach) or steps[:len(approach)] != approach or steps[len(approach)] != target
                or (approach[-1] if approach else start) != stand or steps[-1] != attack
                or [step for step in steps if step in blocked] != blocked
                or len(set([start, *steps])) != len(steps) + 1 or monster in steps
                or any(step is None or (step not in blocked and tiles.get(step) is not True)
                       or step not in neighbors(previous) for previous, step in zip([start, *steps], steps))
                or any(threat_distance_squared(step, point) <= 36 for identity, point in actors.items()
                       if identity != monster_id for step in (start, *steps))):
            continue
        guarded_tiles = []
        for tile, (x, y) in zip([proof["start"], *walk], [start, *approach]):
            distance = abs(x - monster[0]) + abs(y - monster[1])
            if distance < 2 or (distance == 2 and (x + monster[0], y + monster[1]) != (2 * target[0], 2 * target[1])):
                break
            if distance == 2:
                guarded_tiles.append(tile)
        else:
            if proof.get("guarded_approach", []) != guarded_tiles:
                continue
            if guarded_tiles:
                probe = _mapping(watch.get("engagement_probe"))
                actor = _mapping(probe.get("target"))
                if (probe.get("reason") != "clearance_route" or probe.get("visit_id") != visit
                        or _number(probe.get("control_epoch")) != epoch or actor.get("id") != monster_id
                        or actor.get("ground_eligible") is not True or actor.get("flying") is not False
                        or actor.get("charging") is not False):
                    continue
            verified.append(dict(proof))
    return verified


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
    old = mine_obstacle_durability("weed", original.get("remaining_durability"))
    target = args["target"]
    if (not _newer(before, after) or _site(after) != site or site[1] != args["visit_id"]
            or any(args[key] != before[key] for key in ("session_id", "control_epoch"))
            or not _receipt_identity(args, receipt) or outcome.get("same_visit") is not True
            or any(frame.get(key) != args[key] for frame in (native, outcome)
                   for key in ("visit_id", "target_id", "tool_slot", "tool_item_id"))
            or old is None or mine_obstacle_durability("weed", native.get("remaining_durability")) != old
            or not original.get("item_id") or native.get("item_id") != original["item_id"]
            or _number(outcome.get("swings")) != 1 or swept is None or target not in swept or changed is None or target not in changed
            or cleared is None or weeds is None or tile.get("in_bounds") is not True):
        return False
    result = receipt.get("status"), receipt.get("reason")
    if result == ("succeeded", "weed_cleared"):
        return (outcome.get("target_cleared") is True
                and "remaining_durability" in outcome and outcome["remaining_durability"] is None
                and target in cleared and tile.get("obstacle") != "weed"
                and all(row.get("target") != target and row.get("id") != args["target_id"] for row in weeds))
    refreshed = _source(after, "weeds", args)
    new = mine_obstacle_durability("weed", refreshed.get("remaining_durability"))
    damage = _number(_mapping(_mapping(before.get("mining")).get("scythe")).get("hit_damage"))
    return (result == ("partial", "weed_damaged") and outcome.get("target_cleared") is False and target not in cleared
            and new is not None and damage is not None and 1 <= old - new <= damage
            and mine_obstacle_durability("weed", outcome.get("remaining_durability")) == new
            and refreshed.get("item_id") == original.get("item_id"))


def _backpack(frame: Data) -> tuple[int, dict] | None:
    inv = _mapping(frame.get("inventory"))
    capacity = _number(inv.get("capacity"))
    rows = _rows(inv.get("items"))
    if not capacity or rows is None:
        return None
    result = {}
    for row in rows:
        slot, count, quality = _number(row.get("slot")), _number(row.get("quantity")), _number(row.get("quality"))
        item = row.get("item_id")
        if slot is None or slot >= capacity or slot in result or not count or quality is None or not isinstance(item, str) or not item:
            return None
        result[slot] = (item, count, quality)
    return capacity, result


def mine_interrupt_observations(records: Sequence[Data], operation: str) -> list[Data]:
    samples = []
    for row in records:
        if row["operation_id"] != operation:
            continue
        if row["status"] == "deferred" and row["evidence"].get("reason") in {
            _NO_HIT, _NO_SWING, _SCYTHE_CLEARED, _NO_DESCENT, _INTERRUPTED_BROKEN, _INTERRUPTED_DAMAGED,
        }:
            break
        if row["status"] == "paused" and row["evidence"].get("reason") in {
            _INTERRUPTED, _INTERRUPTED_UNVERIFIED, _SCYTHE_UNVERIFIED, _TRANSITION_UNVERIFIED, _TRANSITION_READY, _TRANSITION_SAMPLE,
        }:
            if isinstance(frame := row["evidence"].get("observed"), dict):
                samples.append(frame)
    return samples


def _bag_gains(before: Data, after: Data, *, pending_serving: bool = False, arrival_visit: str | None = None) -> Counter | None:
    first, last = _backpack(before), _backpack(after)
    if (first is None or last is None or first[0] != last[0]
            or not _apply_food_debits(before, after, *first, pending_serving=pending_serving, arrival_visit=arrival_visit)):
        return None
    delta = Counter()
    for slot in first[1].keys() | last[1].keys():
        item, count, quality = last[1].get(slot, (None, 0, None))
        old_item, old_count, old_quality = first[1].get(slot, (item, 0, quality))
        if (item, quality) != (old_item, old_quality) or count < old_count:
            return None
        if count > old_count:
            delta[item, quality] += count - old_count
    return delta


def _food_stock_matches(event: Data, slots: dict, reserve: int, *, posted: bool) -> bool:
    item, quality, slot = (event[key] for key in ("item_id", "quality", "slot"))
    suffix = "after" if posted else "before"
    count, total = (_number(event.get(f"{key}_{suffix}")) for key in ("slot", "inventory"))
    if count is None or total is None or total < count or (not posted and count == 0):
        return False
    return (slots.get(slot) == ((item, count, quality) if count else None)
            and sum(amount for entry, amount, q in slots.values() if (entry, q) == (item, quality)) == total
            and sum(amount for entry, amount, _ in slots.values() if entry == item) >= reserve + int(not posted))


def _verified_food_debit(event: Data) -> bool:
    count, total = (_number(event.get(f"{key}_before")) for key in ("slot", "inventory"))
    return (bool(count and total and total >= count) and event.get("debit_verified") is True
            and _number(event.get("quantity")) == 1 and _number(event.get("slot_after")) == count - 1
            and _number(event.get("inventory_after")) == total - 1)


def stamina_food_threshold(food: Data) -> int | None:
    threshold = _number(food.get("food_stamina_threshold"))
    return threshold if threshold and threshold <= 24 else None


def _stamina_food_gain(event: Data, food: Data) -> bool:
    threshold = stamina_food_threshold(food)
    start, end, native_start, native_end = (
        native_stamina(event.get(key))
        for key in ("stamina_before", "stamina_after", "native_stamina_before", "native_stamina_after")
    )
    return (threshold is not None and event.get("trigger") == "stamina"
            and start is not None and end is not None and 0 <= start <= threshold and end > start
            and start == native_start and end == native_end)


def stamina_serving_proved(before: Data, after: Data) -> bool:
    old, new = (_mapping(_mapping(frame.get("mine_survival")).get("food")) for frame in (before, after))
    prior, events = (_rows(food.get("consumption")) for food in (old, new))
    if prior is None or events is None or len(events) != len(prior) + 1:
        return False
    serving = events[-1]
    energy = native_stamina(_mapping(after.get("player")).get("energy"))
    return ((serving.get("status"), serving.get("reason")) == ("succeeded", "food_consumed")
            and _stamina_food_gain(serving, new)
            and energy == native_stamina(serving["stamina_after"]) and _bag_gains(before, after) == Counter())


def mine_food_same_serving(pending: Data, serving: Data) -> bool:
    keys = ("id", "session_id", "farmer_id", "visit_id", "control_epoch", "item_id", "quality", "slot",
            "slot_before", "inventory_before", "health_before", "trigger")
    old, new = pending.get("stamina_before"), serving.get("stamina_before")
    start = native_stamina(old)
    stamina_matches = (old is None and new is None and pending.get("trigger") != "stamina"
                       or start is not None and start == native_stamina(new))
    return stamina_matches and all(pending.get(key) == serving.get(key) for key in keys)


def _unposted_food_debit(event: Data, *, allow_unsampled: bool = False) -> bool:
    unchanged = all(_number(event.get(f"{key}_after")) == _number(event.get(f"{key}_before"))
                    for key in ("slot", "inventory"))
    unsampled = allow_unsampled and all(key in event and event[key] is None for key in ("slot_after", "inventory_after"))
    return event.get("debit_verified") is False and event.get("quantity") is None and (unchanged or unsampled)


def _apply_food_debits(before: Data, after: Data, capacity: int, slots: dict, *, pending_serving: bool,
                       arrival_visit: str | None = None) -> bool:
    old, new = (_mapping(_mapping(frame.get("mine_survival")).get("food")) for frame in (before, after))
    if not old and not new:
        return True
    prior, events = (_rows(food.get("consumption")) for food in (old, new))
    allowlist = _rows(new.get("food_allowlist"))
    if (prior is None or events is None or allowlist is None or old.get("food_allowlist") != allowlist
            or old.get("food_stamina_threshold") != new.get("food_stamina_threshold")
            or events[:len(prior)] != prior):
        return False
    reserves = {row["item_id"]: _number(row.get("reserve")) for row in allowlist
                if isinstance(row.get("item_id"), str) and row["item_id"].startswith("(O)")}
    ids = [row.get("id") for row in events]
    added = events[len(prior):]
    starting, ending = old.get("pending"), new.get("pending")
    new_pending = pending_serving and starting is None and isinstance(ending, dict)
    if new_pending:
        if added or ending.get("status") != "pending":
            return False
        ids.append(ending.get("id"))
        added = [ending]
    elif ending is not None and (ending != starting or added or before["control_epoch"] != after["control_epoch"]):
        return False
    if (len(reserves) != len(allowlist) or any(reserve is None for reserve in reserves.values())
            or any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids)):
        return False
    if not added and starting is None:
        return True
    # A completed ladder can land directly in a local fight. Only its new
    # visit may account for a serving, never an old or still pending batch.
    origin, visit = _site(before)
    if arrival_visit is not None:
        if starting or ending or arrival_visit == visit or _site(after) != (origin + 1, arrival_visit):
            return False
        visit = arrival_visit
    elif _site(before) != _site(after):
        return False
    if _context(before)[:-1] != _context(after)[:-1]:
        return False
    paid_at_start = False
    if starting is not None:
        pending = _mapping(starting)
        batch = pending.get("id")
        item = pending.get("item_id")
        if (pending.get("status") != "pending" or not isinstance(batch, str) or not batch or batch in ids[:len(prior)]
                or not isinstance(item, str) or item not in reserves
                or any(_number(pending.get(key)) is None for key in ("control_epoch", "slot", "quality"))
                or pending["slot"] >= capacity
                or pending["control_epoch"] != before["control_epoch"] or pending.get("session_id") != before["session_id"]
                or pending.get("visit_id") != _site(before)[1] or pending.get("farmer_id") != before["player"]["farmer_id"]
                or (added and not mine_food_same_serving(pending, added[0]))
                or (not added and ending is None)):
            return False
        paid_at_start = _verified_food_debit(pending)
        if (not (paid_at_start or _unposted_food_debit(pending, allow_unsampled=pending_serving))
                or not _food_stock_matches(pending, slots, reserves[item], posted=paid_at_start)):
            return False

    epoch = before["control_epoch"]
    for index, event in enumerate(added):
        generation, slot, quality = (_number(event.get(key)) for key in ("control_epoch", "slot", "quality"))
        item = event.get("item_id")
        posted = index == 0 and paid_at_start
        unpaid = new_pending and _unposted_food_debit(event, allow_unsampled=True)
        if (not isinstance(item, str) or item not in reserves or quality is None or slot is None or slot >= capacity
                or not (unpaid or _verified_food_debit(event))
                or (event.get("trigger") == "stamina" and (
                    stamina_food_threshold(new) is None
                    or event.get("status") == "succeeded" and not _stamina_food_gain(event, new)))
                or (not new_pending and (event.get("status"), event.get("reason")) not in {
                    ("succeeded", "food_consumed"), ("unknown", "food_effect_unverified"),
                })
                or event.get("session_id") != before["session_id"] or event.get("visit_id") != visit
                or event.get("farmer_id") != before["player"]["farmer_id"]
                or generation is None or not epoch <= generation <= after["control_epoch"]
                or not _food_stock_matches(event, slots, reserves[item], posted=posted)):
            return False
        if not posted and not unpaid:
            if event["slot_after"]:
                slots[slot] = item, event["slot_after"], quality
            else:
                del slots[slot]
        epoch = generation
    return True


def mine_defense_phase(before: Data, frame: Data) -> str | None:
    """Recognize the bridge's idle intervention and calm epoch increments."""
    old, new = _context(before), _context(frame)
    if (not all(old[:-1]) or old[:-1] != new[:-1] or _number(old[-1]) is None or _number(new[-1]) is None
            or _number(frame.get("seq")) is None or frame["seq"] <= before["seq"]):
        return None
    try:
        if _site(before) != _site(frame):
            return None
    except SeasonPaused:
        return None
    watching, sampled = (_mapping(state.get("mine_survival")) for state in (before, frame))
    health_limit = _number(watching.get("min_health"))
    remaining = _number(sampled.get("remaining_ms"))
    if (watching.get("enabled") is not True or watching.get("state") != "watching" or not health_limit
            or sampled.get("enabled") is not True or _number(sampled.get("min_health")) != health_limit
            or sampled.get("interrupted_operation_id", False) is not None
            or not remaining or remaining > (_number(watching.get("remaining_ms")) or 0)):
        return None
    if new[-1] == old[-1] + 1 and sampled.get("state") in _DEFENSE_STATES:
        return "active"
    event = _mapping(_mapping(frame.get("social")).get("event_state"))
    if (new[-1] == old[-1] + 2 and _number(sampled.get("recovered_epoch")) == new[-1]
            and sampled.get("state") == "watching" and sampled.get("reason") is None
            and frame.get("menu") is None and not frame.get("menu_state")
            and event.get("active") is False and event.get("controllable") is True):
        return "calm"
    return None


def engagement_strike_proved(intent: Data, receipt: Data, frame: Data, records: Sequence[Data]) -> int:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    route = _mapping(args.get("engagement_route"))
    approved = engagement_node_routes(before, settled_engagement_interruption(before, records))
    reason = "mine_descent_engagement_strike_unverified"
    if route not in approved or any(route[key] != args[key] for key in ("target", "target_id", "visit_id")):
        raise SeasonPaused(reason)
    return _single_strike_proved(intent, receipt, frame, route["hit_stamina"], reason)


def compact_clearance_strike_proved(intent: Data, receipt: Data, frame: Data) -> int:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    if "ladder_route" in args:
        route = _mapping(args.get("ladder_route"))
        approved = route in compact_ladder_routes(before).values()
        reason = "mine_descent_ladder_clearance_unverified"
    else:
        route = _mapping(args.get("target_route"))
        approved = any(route == proof for proof, _, _ in compact_target_routes(before).values())
        reason = "mine_descent_target_clearance_unverified"
    source = _mapping(route.get("clearance"))
    if (not approved or route.get("status") != "clearance"
            or source.get("kind") != "stone" or route.get("visit_id") != args.get("visit_id")
            or any(source.get(key) != args.get(key) for key in ("target", "target_id"))):
        raise SeasonPaused(reason)
    pickaxe = _mapping(before["mining"].get("pickaxe"))
    return _single_strike_proved(intent, receipt, frame, pickaxe.get("stamina_per_hit_upper_bound"), reason)


def _single_strike_proved(intent: Data, receipt: Data, frame: Data, hit_stamina, reason: str) -> int:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    target = _source(before, "nodes", args)
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    durability = _number(target.get("remaining_durability"))
    status = (receipt.get("status"), receipt.get("reason"))
    broken = status == ("succeeded", "node_broken")
    epoch = frame["control_epoch"]
    pickaxe = _pickaxe_identity(before)
    watch = _mapping(frame.get("mine_survival"))
    if (args.get("max_hits") != 1 or _number(result.get("hits")) != 1 or _number(incoming.get("hits")) != 0
            or incoming.get("node_present") is not True or not durability
            or _number(incoming.get("remaining_durability")) != durability
            or "remaining_durability" not in result or pickaxe is None or pickaxe != _pickaxe_identity(frame)
            or watch.get("clearance_supported") is not True or watch.get("enabled") is not True):
        raise SeasonPaused(reason)
    if epoch != before["control_epoch"]:
        phase = mine_defense_phase(before, frame)
        if (not broken or phase not in {"active", "calm"}
                or (phase == "active" and watch.get("recovered_epoch") != before["mine_survival"].get("recovered_epoch"))):
            raise SeasonPaused(reason)
    elif watch.get("state") != "watching":
        raise SeasonPaused(reason)
    remaining = result["remaining_durability"]
    if broken:
        verified = (remaining is None or _number(remaining) == 0) and _mine_tile_vacated(frame, args)
    else:
        current = _source(frame, "nodes", args)
        verified = (status == ("partial", "hit_limit") and (left := _number(remaining)) is not None
                    and 0 < left < durability and _number(current.get("remaining_durability")) == left
                    and current.get("item_id") == target.get("item_id"))
    energy_before, energy_after = (native_stamina(native.get("stamina")) for native in (incoming, result))
    hit_cost = native_stamina(hit_stamina)
    if (not verified or energy_before is None or energy_after is None or hit_cost is None
            or not 0 <= energy_after <= energy_before or energy_after < native_stamina(energy_before - hit_cost)):
        raise SeasonPaused(reason)
    return _confirmed_node_hits(intent, receipt, frame)


def engagement_revocation_proved(intent: Data, receipt: Data, frame: Data, records: Sequence[Data]) -> bool:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    watch = _mapping(frame.get("mine_survival"))
    floor, visit = _site(before)
    original = _source(before, "nodes", args)
    current = _source(frame, "nodes", args)
    durability = _number(original.get("remaining_durability"))
    pickaxe = _pickaxe_identity(before)
    location = before["map_id"]
    stopped = _point(_mapping(result.get("position")), location)
    acknowledged = settled_engagement_interruption(before, records)
    if mine_defense_phase(before, frame) == "active":
        # The first sample may already show a local combat step. Only an
        # unchanged, unstarted job can bind its original position in that case.
        energy = native_stamina(before["player"].get("energy"))
        if (receipt.get("route") != [] or stopped != _point(before["player"], location)
                or energy is None or any(native_stamina(row.get("stamina")) != energy for row in (incoming, result))
                or "recovered_epoch" not in watch
                or watch["recovered_epoch"] != before["mine_survival"].get("recovered_epoch")):
            return False
    elif (not _newer(before, frame) or watch.get("state") != "watching" or watch.get("reason") is not None
          or watch.get("interrupted_operation_id", False) not in (None, acknowledged)
          or stopped != _point(frame["player"], location)):
        return False
    if ((receipt.get("status"), receipt.get("reason")) != ("failed", "mine_engagement_route_unverified")
            or result.get("node_strike") != "not_invoked" or not _receipt_identity(args, receipt)
            or args["operation_id"] != intent["operation_id"] or args["visit_id"] != visit
            or args.get("session_id") != before["session_id"] or args.get("control_epoch") != before["control_epoch"]
            or args.get("engagement_route") not in engagement_node_routes(before, acknowledged)
            or _site(frame) != (floor, visit) or stopped is None
            or watch.get("enabled") is not True or watch.get("clearance_supported") is not True
            or _point(_mapping(incoming.get("position")), location) != _point(before["player"], location)
            or not durability or _number(current.get("remaining_durability")) != durability
            or current.get("item_id") != original.get("item_id") or pickaxe is None or pickaxe != _pickaxe_identity(frame)):
        return False
    return _unstruck_inventory(intent, receipt, frame, durability) is not None


def engagement_revocation_same_epoch(intent: Data, receipt: Data, sample: Data, first: Data, frame: Data,
                                     records: Sequence[Data]) -> bool:
    """Prove a stable route or that the original threat is now outside range."""
    watch = sample["mine_survival"]
    lease = _number(watch.get("remaining_ms"))
    health = _number(sample["player"].get("health"))
    minimum = _number(watch.get("min_health"))
    food = _mapping(watch.get("food"))
    if (not _newer(sample, first) or not _newer(first, frame) or not lease or not minimum
            or health is None or health <= minimum or food.get("pending") is not None
            or "recovered_epoch" not in watch):
        return False
    monster_id = _mapping(intent["evidence"]["arguments"].get("engagement_route")).get("monster_id")
    routes = None
    for observed in (first, frame):
        protection = _mapping(observed.get("mine_survival"))
        remaining = _number(protection.get("remaining_ms"))
        event = _mapping(_mapping(observed.get("social")).get("event_state"))
        if (not remaining or remaining > lease or protection.get("min_health") != minimum
                or "recovered_epoch" not in protection or protection["recovered_epoch"] != watch["recovered_epoch"]
                or observed["player"].get("health") != health
                or _mapping(protection.get("food")).get("pending") is not None
                or _mapping(protection.get("food")).get("consumption") != food.get("consumption")
                or observed.get("menu") is not None or observed.get("menu_state")
                or event.get("active") is not False or event.get("controllable") is not True
                or not engagement_revocation_proved(intent, receipt, observed, records)
                or _bag_gains(sample, observed) != Counter()):
            return False
        current = engagement_node_routes(observed, settled_engagement_interruption(observed, records))
        if not current:
            # Leaving engagement range can revoke the approach without a swing
            # or a control handoff. Confirm the original actor is still visible.
            location = observed["map_id"]
            start = _point(observed["player"], location)
            actors = _compact_monsters(_mapping(observed.get("mining")), location)
            if (frame["seq"] != first["seq"] + 1 or start is None or actors is None or monster_id not in actors
                    or any(threat_distance_squared(start, point) <= 36 for point in actors.values())):
                return False
        if routes is not None and routes != current:
            return False
        routes, lease = current, remaining
    return True


COMPACT_NODE_REJECTIONS = {
    "mine_ladder_route_unverified": "ladder_route",
    "mine_target_route_unverified": "target_route",
}


def compact_node_rejection(intent: Data, receipt: Data, frame: Data, records: Sequence[Data]) -> Data | None:
    """Settle a refused compact approach using native no-strike evidence."""
    details = intent["evidence"]
    before, args = (details[key] for key in ("before", "arguments"))
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    reason = receipt.get("reason")
    route_key = COMPACT_NODE_REJECTIONS.get(reason)
    if (details.get("tool") != "mine_node" or receipt.get("status") != "failed" or route_key is None
            or args.keys() & {"ladder_route", "target_route", "engagement_route", "isolated_route"} != {route_key}
            or result.get("node_strike") != "not_invoked" or not _receipt_identity(args, receipt)
            or args.get("operation_id") != intent["operation_id"] or not _newer(before, frame)
            or any(args.get(key) != before.get(key) for key in ("session_id", "control_epoch"))):
        return None
    floor, visit = _site(before)
    location = before["map_id"]
    route = _mapping(args.get(route_key))
    if route_key == "ladder_route":
        approved = route in compact_ladder_routes(before).values()
    else:
        approved = any(route == proof for proof, _, _ in compact_target_routes(before).values())
    if route.get("status") == "clearance":
        source = _mapping(route.get("clearance"))
        bound = source.get("kind") == "stone" and args.get("max_hits") == 1
    else:
        source = route
        bound = route_key == "target_route" and route.get("status") == "clear" and route.get("target_kind") == "node"
    if (not approved or not bound or args.get("visit_id") != visit or _site(frame) != (floor, visit)
            or frame["map_id"] != location or any(source.get(key) != args.get(key) for key in ("target", "target_id"))):
        return None

    original, current = (_source(state, "nodes", args) for state in (before, frame))
    pickaxe = _pickaxe_identity(before)
    durability = _number(original.get("remaining_durability"))
    watch = _mapping(frame.get("mine_survival"))
    initial = _mapping(before.get("mine_survival"))
    event = _mapping(_mapping(frame.get("social")).get("event_state"))
    acknowledged = settled_engagement_interruption(before, records)
    old_food, food = (_mapping(state.get("food")) for state in (initial, watch))
    start, stopped = (_point(_mapping(native.get("position")), location) for native in (incoming, result))
    energy = native_stamina(_mapping(before.get("player")).get("energy"))
    if (not durability or durability != _number(current.get("remaining_durability"))
            or not original.get("item_id") or original["item_id"] != current.get("item_id")
            or pickaxe is None or pickaxe != _pickaxe_identity(frame)
            or start is None or start != _point(before["player"], location)
            or stopped is None or stopped != _point(frame["player"], location)
            or stopped != _point(_mapping(receipt.get("position")), location) or _rows(receipt.get("route")) is None
            or energy is None or any(native_stamina(value) != energy for value in (
                incoming.get("stamina"), result.get("stamina"), frame["player"].get("energy"),
            ))
            or initial.get("enabled") is not True or initial.get("clearance_supported") is not True
            or initial.get("state") != "watching" or initial.get("reason") is not None
            or watch.get("enabled") is not True or watch.get("clearance_supported") is not True
            or watch.get("state") != "watching" or watch.get("reason") is not None
            or initial.get("interrupted_operation_id") not in (None, acknowledged)
            or watch.get("interrupted_operation_id") not in (None, acknowledged)
            or initial.get("recovered_epoch") != watch.get("recovered_epoch")
            or old_food.get("pending") is not None or food.get("pending") is not None
            or old_food.get("consumption") != food.get("consumption")
            or event.get("active") is not False or event.get("controllable") is not True
            or frame.get("menu") is not None or frame.get("menu_state")):
        return None
    gains = _unstruck_inventory(intent, receipt, frame, durability)
    if gains is None:
        return None
    return {"independent_inventory_gains": [
        {"item_id": item, "quality": quality, "quantity": count} for (item, quality), count in sorted(gains.items())
    ]}


def _unstruck_inventory(intent: Data, receipt: Data, frame: Data, durability: int) -> Counter | None:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    floor, visit = _site(before)
    for native in (incoming, result):
        if ((native.get("floor"), native.get("visit_id"), native.get("target_id")) != (floor, visit, args["target_id"])
                or native.get("node_present") is not True or _number(native.get("hits")) != 0
                or _number(native.get("remaining_durability")) != durability
                or any(native.get(key) != [] for key in ("picked_up", "pickup_batches", "ground"))):
            return None
    gains = _rows(result.get("inventory_gains"))
    if gains is None or incoming.get("inventory_gains") != []:
        return None
    totals = _totals(gains, items=frozenset(row["item_id"] for row in gains if isinstance(row.get("item_id"), str)))
    if totals is None or not _observed_other_pickups(before, frame, (), intent["operation_id"], totals):
        return None
    return _bag_gains(before, frame)


def mine_ladder_arrived_during_defense(intent: Data, receipt: Data, frame: Data) -> bool:
    """Verify a completed descent before settling the destination's idle defense."""
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    epoch = _number(before.get("control_epoch"))
    first_seq, observed_seq = (_number(row.get("seq")) for row in (before, frame))
    if (intent["evidence"].get("tool") != "mine_transition"
            or (receipt.get("status"), receipt.get("reason")) != ("succeeded", "mine_arrived")
            or args.get("operation_id") != intent["operation_id"] or not _receipt_identity(args, receipt)
            or args.get("session_id") != before.get("session_id")
            or epoch is None or any(_number(row.get("control_epoch")) != epoch for row in (args, receipt))
            or _number(frame.get("control_epoch")) != epoch + 1 or first_seq is None or observed_seq is None
            or observed_seq <= first_seq):
        return False
    floor, visit = _site(before)
    destination = _site(frame)
    source = _source(before, "transitions", args)
    if (args.get("visit_id") != visit or source.get("kind") != "ladder_down"
            or _number(args.get("destination_level")) != floor + 1 or source.get("destination_level") != floor + 1
            or destination[0] != floor + 1 or destination[1] == visit):
        return False
    for native, (level, visit_id), location in (
        (_mapping(receipt.get("before")), (floor, visit), before["map_id"]),
        (_mapping(receipt.get("after")), destination, frame["map_id"]),
    ):
        if ((_number(native.get("floor")), native.get("visit_id")) != (level, visit_id)
                or native.get("target_id") != args["target_id"]
                or _point(_mapping(native.get("position")), location) is None):
            return False
    old, watch = (_mapping(state.get("mine_survival")) for state in (before, frame))
    original_lease, remaining, minimum = (_number(old.get("remaining_ms")), _number(watch.get("remaining_ms")),
                                          _number(old.get("min_health")))
    context = _context(before)
    return (all(context[:-1]) and _context(frame)[:-1] == context[:-1]
            and _point(_mapping(frame.get("player")), frame["map_id"]) is not None
            and old.get("enabled") is True and old.get("clearance_supported") is True and old.get("state") == "watching"
            and watch.get("enabled") is True and watch.get("clearance_supported") is True
            and watch.get("state") in _DEFENSE_STATES and watch.get("interrupted_operation_id", False) is None
            and "recovered_epoch" in watch and "recovered_epoch" in old and watch["recovered_epoch"] == old["recovered_epoch"]
            and bool(minimum and original_lease and remaining)
            and _number(watch.get("min_health")) == minimum and remaining <= original_lease)


def mine_node_stale_rejected(intent: Data, receipt: Data, current: Data) -> bool:
    tool, before, args = (intent["evidence"][key] for key in ("tool", "before", "arguments"))
    if tool != "mine_node" or mine_defense_phase(before, current) != "calm":
        return False
    # Control.Handle checks cached receipts and matching active jobs before the
    # epoch gate. That gate precedes job creation and reports the bridge epoch.
    return (receipt.get("backend") == "live" and _number(receipt.get("schema")) == 1
            and (receipt.get("status"), receipt.get("reason")) == ("failed", "stale_control")
            and all(key in receipt and receipt[key] is None for key in ("before", "after", "route"))
            and receipt.get("operation_id") == args.get("operation_id") == intent["operation_id"]
            and receipt.get("session_id") == args.get("session_id") == before["session_id"]
            and _number(args.get("control_epoch")) == before["control_epoch"]
            and _number(receipt.get("control_epoch")) == before["control_epoch"] + 1
            and args.get("visit_id") == _site(before)[1]
            and receipt.get("target") == args.get("target")
            and _mapping(args.get("target")).get("map_id") == _mapping(receipt.get("position")).get("map_id") == before["map_id"]
            and bool(_source(before, "nodes", args)))


def _node_stamina_serving(before: Data, receipt: Data, frame: Data, *, pending: bool) -> bool:
    watching, current = (state["mine_survival"] for state in (before, frame))
    old, new = (_mapping(watch.get("food")) for watch in (watching, current))
    threshold = stamina_food_threshold(new)
    prior, events = (_rows(food.get("consumption")) for food in (old, new))
    if threshold is None or old.get("pending") is not None or prior is None or events is None:
        return False
    if pending:
        if (current.get("state") != "recovering" or current.get("reason") != "mine_survival_food"
                or current.get("recovered_epoch") != watching.get("recovered_epoch") or events != prior):
            return False
        serving = _mapping(new.get("pending"))
    else:
        if len(events) != len(prior) + 1 or new.get("pending") is not None:
            return False
        serving = events[-1]
    native_before, native_after, opening_energy, energy, start = map(native_stamina, (
        _mapping(receipt.get("before")).get("stamina"), _mapping(receipt.get("after")).get("stamina"),
        before["player"].get("energy"), frame["player"].get("energy"), serving.get("stamina_before"),
    ))
    if (None in (native_before, native_after, opening_energy, energy, start)
            or native_before != opening_energy or not 0 <= native_after <= threshold < native_before
            or start != native_after or serving.get("trigger") != "stamina"
            or _number(serving.get("control_epoch")) != before["control_epoch"] + 1):
        return False
    if pending:
        return (energy >= native_after and serving.get("status") == "pending"
                and all(key in serving and serving[key] is None
                        for key in ("stamina_after", "native_stamina_before", "native_stamina_after")))
    return ((serving.get("status"), serving.get("reason")) == ("succeeded", "food_consumed")
            and _stamina_food_gain(serving, new) and energy == native_stamina(serving["stamina_after"]))


def _mine_node_during_defense(intent: Data, receipt: Data, frame: Data, *, pending_serving: bool = False) -> int:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    if ((receipt.get("status"), receipt.get("reason")) != ("succeeded", "node_broken")
            or incoming.get("node_present") is not True or _number(incoming.get("hits")) != 0
            or not _source(before, "nodes", args) or not _mine_tile_vacated(frame, args)):
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    return _confirmed_node_hits(intent, receipt, frame, pending_serving=pending_serving)


def _confirmed_node_hits(intent: Data, receipt: Data, frame: Data, *, pending_serving: bool = False) -> int:
    before = intent["evidence"]["before"]
    gains = _bag_gains(before, frame, pending_serving=pending_serving)
    if gains is None:
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    result = _mapping(receipt.get("after"))
    rows = _rows(result.get("picked_up"))
    reported = _rows(result.get("inventory_gains"))
    batches = _rows(result.get("pickup_batches"))
    if rows is None or reported is None or batches is None:
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    items = frozenset(row["item_id"] for row in (*rows, *reported, *batches) if isinstance(row.get("item_id"), str))
    native = _totals(rows, items=items)
    if native is None or native - gains:
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    _, hits = _reconcile(intent, receipt, frame, items=items, defense_epoch=frame["control_epoch"],
                         incidental_gains=Counter({k: n for k, n in (gains - native).items() if k[0] in items}))
    return hits


def mine_node_before_defense(intent: Data, receipt: Data, active: Data) -> int:
    before = intent["evidence"]["before"]
    if mine_defense_phase(before, active) != "active" or active["mine_survival"].get("state") == "retreating":
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    food = _mapping(active["mine_survival"].get("food"))
    pending_serving = food.get("pending") is not None
    if pending_serving and not _node_stamina_serving(before, receipt, active, pending=True):
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    return _mine_node_during_defense(intent, receipt, active, pending_serving=pending_serving)


def mine_defense_recovered(intent: Data, active: Data, current: Data, *, pending_serving: bool = False,
                           pickup_samples: Sequence[Data] = ()) -> bool:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    if (mine_defense_phase(before, current) != "calm" or current["seq"] <= active["seq"]
            or current["mine_survival"]["remaining_ms"] > active["mine_survival"]["remaining_ms"]
            or not _mine_tile_vacated(current, args)):
        return False
    gains = _bag_gains(active, current, pending_serving=pending_serving)
    if gains is None or not gains:
        return gains is not None

    # The node's own gains have already been reconciled at the active frame.
    # Keep surplus separate, rejecting contradictory ground evidence and debits.
    history = _mapping(active["mine_survival"].get("food")).get("consumption")
    if pending_serving or _rows(pickup_samples) is None:
        return False
    previous = active
    for frame in (*pickup_samples, current):
        if (frame is not current and (mine_defense_phase(before, frame) != "active" or frame["seq"] >= current["seq"])
                or frame["seq"] <= previous["seq"]
                or frame["mine_survival"]["remaining_ms"] > previous["mine_survival"]["remaining_ms"]):
            return False
        food = _mapping(frame["mine_survival"].get("food"))
        if food.get("pending") is not None or food.get("consumption") != history:
            return False
        previous = frame
    return _observed_other_pickups(active, current, pickup_samples, args["operation_id"], Counter(), allow_unattributed=True)


def mine_node_after_defense(intent: Data, receipt: Data, current: Data, active: Data | None, *,
                            pickup_samples: Sequence[Data] = ()) -> int:
    before = intent["evidence"]["before"]
    if mine_defense_phase(before, current) != "calm":
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    food = _mapping(current["mine_survival"].get("food"))
    old_food = _mapping(before["mine_survival"].get("food"))
    new_events = (_rows(food.get("consumption")) or ())[len(_rows(old_food.get("consumption")) or ()):]
    new_stamina = any(event.get("trigger") == "stamina" for event in new_events)
    if active is not None:
        hits = mine_node_before_defense(intent, receipt, active)
        pending = _mapping(_mapping(active["mine_survival"].get("food")).get("pending"))
        if not mine_defense_recovered(intent, active, current, pending_serving=bool(pending), pickup_samples=pickup_samples):
            raise SeasonPaused(_DEFENSE_UNVERIFIED)
        if not new_stamina and not pending:
            return hits
    # A calm-only journal can close only on the bridge's own completed serving
    # at the intervening epoch, tied to the stamina left by this exact strike.
    if not _node_stamina_serving(before, receipt, current, pending=False):
        raise SeasonPaused(_DEFENSE_UNVERIFIED)
    return _mine_node_during_defense(intent, receipt, current)


def _mine_tile_vacated(frame: Data, args: Data) -> bool:
    nodes = _rows(_mapping(frame.get("mining")).get("nodes"))
    return nodes is not None and not any(node.get("id") == args["target_id"] or node.get("target") == args["target"]
                                         for node in nodes)


def _interrupted_control_recovered(before: Data, current: Data, args: Data, samples: Sequence[Data], *,
                                   target_proved: Callable[[Data, Data], bool] = _mine_tile_vacated) -> bool:
    context = _context(before)
    scope, epoch = context[:-1], _number(context[-1])
    latest = _mapping(current.get("mine_survival"))
    event = _mapping(_mapping(current.get("social")).get("event_state"))
    initial = _mapping(before.get("mine_survival"))
    remaining, minimum = (_number(initial.get(key)) for key in ("remaining_ms", "min_health"))
    if (epoch is None or not all(scope) or not remaining or not minimum
            or initial.get("enabled") is not True or initial.get("state") != "watching"
            or latest.get("state") != "watching" or latest.get("reason") is not None
            or _number(latest.get("recovered_epoch")) != _number(current.get("control_epoch"))
            or current.get("menu") is not None or current.get("menu_state")
            or event.get("controllable") is not True or event.get("active") is not False):
        return False
    site = _site(before)
    seq, trusted_epoch, recovered = before["seq"], epoch, epoch
    for frame in (*samples, current):
        next_seq = _number(frame.get("seq"))
        if next_seq is not None and next_seq <= before["seq"] and frame is not current:
            continue  # The first pause may still contain the intent frame.
        watch = _mapping(frame.get("mine_survival"))
        observed_epoch, marker, lease = (_number(frame.get("control_epoch")), _number(watch.get("recovered_epoch")),
                                         _number(watch.get("remaining_ms")))
        if (next_seq is None or next_seq <= seq or next_seq > current["seq"]
                or _context(frame)[:-1] != scope or _site(frame) != site or not target_proved(frame, args)
                or observed_epoch is None or observed_epoch < trusted_epoch
                or watch.get("enabled") is not True or _number(watch.get("min_health")) != minimum
                or not lease or lease > remaining or "interrupted_operation_id" not in watch
                or watch["interrupted_operation_id"] not in (None, args["operation_id"])
                or watch.get("state") not in _DEFENSE_STATES | {"watching"}):
            return False
        if observed_epoch == epoch + 1 and recovered == epoch:
            if (watch.get("state") not in _DEFENSE_STATES or watch["interrupted_operation_id"] != args["operation_id"]
                    or watch.get("recovered_epoch") != initial.get("recovered_epoch")):
                return False
        else:
            # A takeover clears the marker. Even after re-enabling, a new
            # intervention and recovery require two further epoch increments.
            if marker is None or not max(epoch + 2, recovered) <= marker <= min(trusted_epoch + 2, observed_epoch):
                return False
            if recovered == epoch and marker != epoch + 2:
                return False
            if observed_epoch == epoch + 2 and watch["interrupted_operation_id"] != args["operation_id"]:
                return False
            recovered = marker
        seq, trusted_epoch, remaining = next_seq, observed_epoch, lease
    return recovered >= epoch + 2


def scythe_not_invoked(receipt: Data) -> bool:
    return (receipt.get("status") in {"unknown", "cancelled"} and receipt.get("reason") == _INTERRUPTED
            and _mapping(receipt.get("after")).get("scythe_swing") == "not_invoked")


def _interrupted_control_phase(before: Data, current: Data, samples: Sequence[Data], args: Data,
                               target_proved: Callable[[Data, Data], bool]) -> str | None:
    initial = _mapping(before.get("mine_survival"))
    epoch, minimum, lease = (_number(before.get("control_epoch")), _number(initial.get("min_health")),
                             _number(initial.get("remaining_ms")))
    if epoch is None or not minimum or not lease or initial.get("enabled") is not True or initial.get("state") != "watching":
        return None
    context, site = _context(before)[:-1], _site(before)
    previous = before
    seen = {}
    for frame in (*samples, current):
        seq = _number(frame.get("seq"))
        if frame is not current and seq is not None and (seq <= before["seq"] or seen.get(seq) == frame):
            continue  # The common loop can also record its earlier pause anchor.
        watch = _mapping(frame.get("mine_survival"))
        generation, remaining = _number(frame.get("control_epoch")), _number(watch.get("remaining_ms"))
        health = _number(_mapping(frame.get("player")).get("health"))
        old_clock, clock = _number(previous.get("game_time")), _number(frame.get("game_time"))
        if (seq is None or not previous["seq"] < seq <= current["seq"]
                or _context(frame)[:-1] != context or _site(frame) != site or not target_proved(frame, args)
                or (old_clock is not None and clock is not None and clock < old_clock)
                or generation is None or generation <= epoch or not 0 <= generation - previous["control_epoch"] <= 2
                or watch.get("enabled") is not True or watch.get("min_health") != minimum
                or not remaining or remaining > lease or health is None or health <= minimum):
            return None
        offset = generation - epoch
        active = offset % 2 == 1
        marker = initial.get("recovered_epoch") if offset == 1 else generation - int(active)
        # A later incident starts idle and must retain the immediately preceding
        # native recovery marker, even if its watching frame fell between reads.
        if (watch.get("interrupted_operation_id", False) != (args["operation_id"] if offset <= 2 else None)
                or watch.get("recovered_epoch") != marker
                or (watch.get("state") not in _DEFENSE_STATES if active
                    else watch.get("state") != "watching" or watch.get("reason") is not None)):
            return None
        if watch.get("state") == "retreating" or watch.get("reason") in {
            "combat_stalled_exit_unreachable", "mine_exit_unreachable",
        }:
            return "retreat" if frame is current else None
        seen[seq], previous, lease = frame, frame, remaining
    if active:
        return "active"
    event = _mapping(_mapping(current.get("social")).get("event_state"))
    if (current.get("menu") is not None or current.get("menu_state") or event.get("controllable") is not True
            or event.get("active") is not False or _mapping(watch.get("food")).get("pending") is not None):
        return None
    return "recovered"


def _interrupted_ground_pickups(before: Data, current: Data, samples: Sequence[Data], operation: str, totals: Counter) -> bool:
    if _bag_gains(before, current) is None:
        return False
    settled = _rows(_mapping(_mapping(current.get("mine_survival")).get("food")).get("consumption")) or ()
    verified = []
    for frame in samples:
        watch = _mapping(frame.get("mine_survival"))
        food = _mapping(watch.get("food"))
        pending = food.get("pending")
        if pending is not None and frame["seq"] > before["seq"]:
            prior = _rows(food.get("consumption"))
            if prior is None or len(prior) >= len(settled) or _bag_gains(frame, current) is None:
                return False
            # Project only the independently confirmed debit into the in-memory
            # frame where it posted, keeping ground observations at their real seq.
            posted = _verified_food_debit(_mapping(pending))
            food = {**food, "pending": None, "consumption": list(settled[:len(prior) + int(posted)])}
            frame = {**frame, "mine_survival": {**watch, "food": food}}
        verified.append(frame)
    return _observed_other_pickups(before, current, verified, operation, totals)


def mine_ladder_recovery(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> str | None:
    tool, before, args = (intent["evidence"][key] for key in ("tool", "before", "arguments"))
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    if (tool != "mine_transition" or (receipt.get("status"), receipt.get("reason")) != ("unknown", _INTERRUPTED)
            or result.get("ladder_transition") != "not_invoked" or not _receipt_identity(args, receipt)):
        return None
    floor, visit = _site(before)
    destination = floor + 1
    if (args.get("operation_id") != intent["operation_id"] or args.get("visit_id") != visit
            or any(args.get(key) != before.get(key) for key in ("session_id", "control_epoch"))
            or destination > 120 or _number(args.get("destination_level")) != destination
            or _number(result.get("destination_level")) != destination):
        return None
    for native in (incoming, result):
        position = _mapping(native.get("position"))
        if (native.get("floor") != floor or native.get("visit_id") != visit or native.get("target_id") != args["target_id"]
                or _number(native.get("hits")) != 0 or any(native.get(key) != [] for key in ("picked_up", "pickup_batches"))
                or position.get("map_id") != before["map_id"]
                or any(_number(position.get(axis)) is None for axis in ("x", "y"))):
            return None
    gains = _rows(result.get("inventory_gains"))
    if incoming.get("inventory_gains") != [] or gains is None:
        return None
    totals = _totals(gains, items=frozenset(row["item_id"] for row in gains if isinstance(row.get("item_id"), str)))

    def same_ladder(frame: Data, arguments: Data) -> bool:
        ladder = _source(frame, "transitions", arguments)
        return ladder.get("kind") == "ladder_down" and _number(ladder.get("destination_level")) == destination

    if totals is None or not same_ladder(before, args):
        return None
    phase = _interrupted_control_phase(before, current, samples, args, same_ladder)
    if phase == "recovered" and not _interrupted_ground_pickups(before, current, samples, intent["operation_id"], totals):
        return None
    return phase if phase != "retreat" else None


def mine_coal_recovery(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> list[str] | None:
    """Prove the bag was opened and return its still-visible individual drops."""
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    floor, visit = _site(before)
    start, end = (_mapping(receipt.get(key)) for key in ("before", "after"))
    if (intent["evidence"]["tool"] != "mine_reward" or receipt.get("status") != "unknown"
            or not _receipt_identity(args, receipt) or args["operation_id"] != intent["operation_id"]
            or any(args.get(key) != before.get(key) for key in ("session_id", "control_epoch"))
            or args.get("visit_id") != visit or start.get("drop_ids") != [] or start.get("picked_up") != []
            or _number(start.get("inventory_gain")) != 0):
        return None
    for native, frame, status in ((start, before, "available"), (end, current, "consumed")):
        source = _source(frame, "rewards", args)
        expected = _mapping(native.get("expected"))
        if (source.get("kind") != "coal_bag" or source.get("state") != status
                or native.get("reward_state") != status or native.get("reward_kind") != "coal_bag"
                or native.get("target_id") != args["target_id"] or native.get("target") != args["target"]
                or (native.get("floor"), native.get("visit_id")) != (floor, visit)
                or expected.get("item_id") != "(O)382" or _number(expected.get("quality")) != 0
                or _number(expected.get("quantity")) != 6):
            return None
    if receipt.get("reason") == _INTERRUPTED:
        if mine_interrupted_work_phase(intent, receipt, current, samples) != "recovered":
            return None
    elif receipt.get("reason") != "mine_reward_pickup_unreachable" or not _newer(before, current) or _site(current) != (floor, visit):
        return None
    ids = end.get("drop_ids")
    prior, ground = (_ground_drops(frame, args["operation_id"]) for frame in (before, current))
    gains = _bag_gains(before, current)
    if (not isinstance(ids, list) or len(ids) != 6 or not all(_guid(guid) for guid in ids) or len(set(ids)) != 6
            or prior is None or ground is None or gains is None or set(ids).intersection(prior)):
        return None
    pending = sorted(set(ids).intersection(ground))
    coal = ("(O)382", 0)
    picked = _rows(end.get("picked_up"))
    confirmed = _totals(picked, items={coal[0]})
    net = _number(end.get("inventory_gain"))
    if (confirmed is None or len(picked) != len(confirmed) or net is None or net > gains[coal]
            or any(ground[guid][:2] != (coal, 1) for guid in pending)
            or set(confirmed) - {coal} or confirmed[coal] > min(net, 6 - len(pending))
            or gains[coal] < 6 - len(pending)):
        return None
    return pending


def mine_interrupted_work_phase(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> str | None:
    """Fence read-only waiting to the native receipt and its protection chain."""
    tool, before, args = (intent["evidence"][key] for key in ("tool", "before", "arguments"))
    if tool == "move_to":
        if (not _receipt_identity(args, receipt) or args.get("operation_id") != intent.get("operation_id")
                or (receipt.get("status"), receipt.get("reason")) != ("unknown", _INTERRUPTED)
                or receipt.get("position") != args.get("target")):
            return None
        # The single step already reached its destination. Only the local
        # controller may move while the original operation is being settled.
        return _interrupted_control_phase(before, current, samples, args, lambda frame, _: True)
    if tool == "mine_reward":
        def consumed(frame, arguments):
            source = _source(frame, "rewards", arguments)
            return source.get("kind") == "coal_bag" and source.get("state") == "consumed"

        if (receipt.get("status"), receipt.get("reason")) != ("unknown", _INTERRUPTED) or not _receipt_identity(args, receipt):
            return None
        return _interrupted_control_phase(before, current, samples, args, consumed)
    if tool == "mine_scythe" and not scythe_not_invoked(receipt):
        cleared = scythe_interrupted_native_clearance(intent, receipt)
        if cleared is None:
            return None

        def still_cleared(frame, arguments):
            watch = _mapping(frame.get("mine_survival"))
            weeds = _rows(_mapping(frame.get("mining")).get("weeds"))
            return (watch.get("clearance_supported") is True and "recovered_epoch" in watch
                    and _scythe_slot_matches(frame, arguments) and weeds is not None
                    and all(row.get("id") != arguments["target_id"] and row.get("target") not in cleared for row in weeds)
                    and all((tile := tile_at(frame, target)).get("same_frame") is True
                            and tile.get("in_bounds") is True and tile.get("obstacle") != "weed" for target in cleared))

        phase = _interrupted_control_phase(before, current, samples, args, still_cleared)
        if phase == "recovered" and not any(
            frame["seq"] > before["seq"] and frame["control_epoch"] == before["control_epoch"] + 1 for frame in samples
        ):
            return None
        return phase
    result = _mapping(receipt.get("after"))
    floor, visit = _site(before)
    if (receipt.get("reason") != _INTERRUPTED or args.get("operation_id") != intent["operation_id"]
            or args.get("visit_id") != visit
            or any(args.get(key) != before.get(key) for key in ("session_id", "control_epoch"))
            or not _receipt_identity(args, receipt)
            or any((frame.get("floor"), frame.get("visit_id"), frame.get("target_id")) != (floor, visit, args["target_id"])
                   for frame in (_mapping(receipt.get("before")), result))):
        return None
    if tool == "mine_scythe" and scythe_not_invoked(receipt):
        field, broken = "weeds", False
    elif tool == "mine_node" and receipt.get("status") == "unknown":
        field, broken = "nodes", result.get("node_present") is False
        if result.get("node_strike") == "not_invoked":
            if _number(result.get("hits")) != 0 or result.get("node_present") is not True:
                return None
        else:
            _interrupted_strike(intent, receipt)
            if type(result.get("node_present")) is not bool:
                return None
    else:
        return None
    original = _source(before, field, args)
    if not original.get("item_id"):
        return None

    def same_target(frame, arguments):
        watch = _mapping(frame.get("mine_survival"))
        return (watch.get("clearance_supported") is True and "recovered_epoch" in watch
                and (_mine_tile_vacated(frame, arguments) if broken else
                     _source(frame, field, arguments).get("item_id") == original["item_id"]))

    return _interrupted_control_phase(before, current, samples, args, same_target)


def _scythe_slot_matches(frame: Data, args: Data) -> bool:
    scythe = _mapping(_mapping(frame.get("mining")).get("scythe"))
    bag = _backpack(frame)
    slot, item = _number(args.get("tool_slot")), args.get("tool_item_id")
    return (bag is not None and slot is not None and isinstance(item, str) and bool(item)
            and _number(scythe.get("slot")) == slot and scythe.get("item_id") == item
            and bag[1].get(slot, ())[:2] == (item, 1))


def scythe_interrupted_native_clearance(intent: Data, receipt: Data) -> list[Data] | None:
    """Bind an interrupted single sweep to its original weed and reported effects."""
    tool, before, args = (intent["evidence"][key] for key in ("tool", "before", "arguments"))
    native, outcome = (_mapping(receipt.get(key)) for key in ("before", "after"))
    original = _source(before, "weeds", args)
    old = _number(original.get("remaining_durability"))
    if (tool != "mine_scythe" or (receipt.get("status"), receipt.get("reason")) != ("unknown", _INTERRUPTED)
            or not _receipt_identity(args, receipt) or args.get("operation_id") != intent["operation_id"]
            or any(args.get(key) != before.get(key) for key in ("session_id", "control_epoch"))
            or _site(before)[1] != args["visit_id"] or not _scythe_slot_matches(before, args)
            or any(frame.get(key) != args[key] for frame in (native, outcome)
                   for key in ("visit_id", "target_id", "tool_slot", "tool_item_id"))
            or old is None or old < 0 or _number(native.get("remaining_durability")) != old or not original.get("item_id")
            or native.get("item_id") != original["item_id"] or outcome.get("same_visit") is not True
            or _number(outcome.get("swings")) != 1 or outcome.get("target_cleared") is not True
            or outcome.get("scythe_swing") == "not_invoked"
            or "remaining_durability" not in outcome or outcome["remaining_durability"] is not None):
        return None

    points = {}
    for key in ("swept_tiles", "changed_tiles", "cleared"):
        rows = _rows(outcome.get(key))
        if not rows:
            return None
        positions = {_point(tile, before["map_id"]) for tile in rows}
        if None in positions or len(positions) != len(rows):
            return None
        points[key] = positions
    target = _point(args["target"], before["map_id"])
    if (target not in points["cleared"] or not points["cleared"] <= points["changed_tiles"] <= points["swept_tiles"]):
        return None
    weeds = _rows(_mapping(before["mining"]).get("weeds")) or ()
    if not points["cleared"] <= {_point(_mapping(weed.get("target")), before["map_id"]) for weed in weeds}:
        return None
    return outcome["cleared"]


def mine_interrupted_scythe(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> Data:
    if scythe_not_invoked(receipt):
        if not mine_scythe_cancelled(intent, receipt, current, samples):
            raise SeasonPaused(_SCYTHE_UNVERIFIED)
        return {"reason": _NO_SWING}

    before = intent["evidence"]["before"]
    gains = _bag_gains(before, current)
    if (gains is None or mine_interrupted_work_phase(intent, receipt, current, samples) != "recovered"
            or not _interrupted_ground_pickups(before, current, samples, intent["operation_id"], Counter())):
        raise SeasonPaused(_SCYTHE_UNVERIFIED)
    return {"reason": _SCYTHE_CLEARED, "swings": 1, "independent_inventory_gains": [
        {"item_id": item, "quality": quality, "quantity": count} for (item, quality), count in sorted(gains.items())
    ]}


def mine_scythe_cancelled(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> bool:
    tool, before, args = (intent["evidence"][key] for key in ("tool", "before", "arguments"))
    if tool != "mine_scythe" or not scythe_not_invoked(receipt) or not _receipt_identity(args, receipt):
        return False
    floor, visit = _site(before)
    original = _source(before, "weeds", args)
    bag = _backpack(before)
    slot, tool_id = _number(args.get("tool_slot")), args.get("tool_item_id")
    if (args.get("operation_id") != intent["operation_id"] or args.get("visit_id") != visit
            or any(args.get(key) != before.get(key) for key in ("session_id", "control_epoch"))
            or _number(original.get("remaining_durability")) is None or not original.get("item_id")
            or bag is None or slot is None or not tool_id or bag[1].get(slot, ())[:2] != (tool_id, 1)):
        return False
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    for native in (incoming, result):
        position = _mapping(native.get("position"))
        if (native.get("floor") != floor or native.get("visit_id") != visit or native.get("target_id") != args["target_id"]
                or any(native.get(key) != [] for key in ("picked_up", "pickup_batches"))
                or position.get("map_id") != before["map_id"]
                or any(_number(position.get(axis)) is None for axis in ("x", "y"))):
            return False
    gains = _rows(result.get("inventory_gains"))
    if incoming.get("inventory_gains") != [] or gains is None:
        return False
    totals = _totals(gains, items=frozenset(row["item_id"] for row in gains if isinstance(row.get("item_id"), str)))

    def intact(frame: Data, arguments: Data) -> bool:
        weed = _source(frame, "weeds", arguments)
        scythe = _mapping(_mapping(frame.get("mining")).get("scythe"))
        return (weed.get("item_id") == original["item_id"]
                and _number(weed.get("remaining_durability")) == original["remaining_durability"]
                and _number(scythe.get("slot")) == slot and scythe.get("item_id") == tool_id)

    return (totals is not None and intact(before, args)
            and _interrupted_control_recovered(before, current, args, samples, target_proved=intact)
            and _observed_other_pickups(before, current, samples, args["operation_id"], totals))


def _pickaxe_identity(frame: Data) -> tuple[int, str, int] | None:
    tool = _mapping(_mapping(frame.get("mining")).get("pickaxe"))
    slot, damage = (_number(tool.get(key)) for key in ("slot", "hit_damage"))
    item = tool.get("item_id")
    bag = _backpack(frame)
    if (slot is None or not damage or not isinstance(item, str) or not item
            or bag is None or bag[1].get(slot, ())[:2] != (item, 1)):
        return None
    return slot, item, damage


def mine_interrupted_node(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> Data:
    """Settle a proven interruption without retrying the original operation."""
    tool, before, args = (intent["evidence"][key] for key in ("tool", "before", "arguments"))
    if tool != "mine_node" or args.get("operation_id") != intent["operation_id"]:
        raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    outcome = _mapping(receipt.get("after"))
    if not _number(outcome.get("hits")):
        observed, unattributed = Counter(), Counter()
        if not mine_hit_cancelled(before, current, args, receipt, samples=samples, external_pickups=(observed, unattributed)):
            raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
        if unattributed:
            audited = {key: [{"item_id": item, "quality": quality, "quantity": quantity}
                             for (item, quality), quantity in sorted(amounts.items())]
                       for key, amounts in (("independent_inventory_gains", observed),
                                            ("unattributed_inventory_gains", unattributed))}
            return {"reason": _NO_HIT, **audited}
        return {"reason": _NO_HIT}
    if outcome.get("node_present") is False:
        hits, batches = mine_interrupted_break(intent, receipt, current, samples)
        return {"reason": _INTERRUPTED_BROKEN, "hits": hits, "pickup_batches": batches,
                "pickup_status": "verified" if batches else "unknown"}
    return _mine_interrupted_damage(intent, receipt, current, samples)


def _interrupted_strike(intent: Data, receipt: Data) -> int:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    incoming, result = (_mapping(receipt.get(key)) for key in ("before", "after"))
    floor, visit = _site(before)
    hits, limit = _number(result.get("hits")), _number(args.get("max_hits"))
    operation = intent["operation_id"]
    if ((receipt.get("status"), receipt.get("reason")) != ("unknown", _INTERRUPTED)
            or not _receipt_identity(args, receipt) or args.get("operation_id") != operation
            or any(args.get(key) != before.get(key) for key in ("control_epoch", "session_id"))
            or args.get("visit_id") != visit or not _source(before, "nodes", args)
            or any(frame.get("floor") != floor or frame.get("visit_id") != visit
                   or frame.get("target_id") != args["target_id"]
                   for frame in (incoming, result))
            or any(incoming.get(key) != [] for key in ("picked_up", "pickup_batches", "inventory_gains"))
            or incoming.get("node_present") is not True or _number(incoming.get("hits")) != 0
            or result.get("node_strike") == "not_invoked"
            or not hits or limit is None or hits > limit):
        raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    return hits


def _mine_interrupted_damage(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> Data:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    hits = _interrupted_strike(intent, receipt)
    result = _mapping(receipt.get("after"))
    original = _source(before, "nodes", args)
    durability = _number(original.get("remaining_durability"))
    pickaxe = _pickaxe_identity(before)
    stopped = _mapping(result.get("position"))
    if (not durability or not original.get("item_id") or pickaxe is None or result.get("node_present") is not True
            or stopped.get("map_id") != before["map_id"] or any(_number(stopped.get(axis)) is None for axis in ("x", "y"))
            or any(result.get(key) != [] for key in ("picked_up", "pickup_batches", "inventory_gains", "ground"))):
        raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    remaining = durability - hits * pickaxe[2]

    def damaged(frame: Data, arguments: Data) -> bool:
        node = _source(frame, "nodes", arguments)
        return (node.get("item_id") == original["item_id"] and _number(node.get("remaining_durability")) == remaining
                and _pickaxe_identity(frame) == pickaxe and _bag_gains(before, frame) is not None)

    if remaining <= 0 or not _interrupted_control_recovered(before, current, args, samples, target_proved=damaged):
        raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    return {"reason": _INTERRUPTED_DAMAGED, "hits": hits, "remaining_durability": remaining, "pickup_batches": []}


def mine_interrupted_break(intent: Data, receipt: Data, current: Data, samples: Sequence[Data]) -> tuple[int, list[Data]]:
    """Verify the removed node and any separately confirmed native pickups."""
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    hits = _interrupted_strike(intent, receipt)
    result = _mapping(receipt.get("after"))
    operation = intent["operation_id"]
    pickaxe = _pickaxe_identity(before)

    def broken(frame: Data, arguments: Data) -> bool:
        return _mine_tile_vacated(frame, arguments) and _pickaxe_identity(frame) == pickaxe

    ground = _ground_drops({**before, "pickups": result.get("ground")}, operation)
    batches, picked, gains = (_rows(result.get(key)) for key in ("pickup_batches", "picked_up", "inventory_gains"))
    # An explicitly empty native drop report leaves pickup credit unknown.
    # The bound strike and the recovered visit still prove the removed node.
    if (result.get("node_present") is not False or pickaxe is None or ground is None or batches is None
            or not _interrupted_control_recovered(before, current, args, samples, target_proved=broken)):
        raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    items = frozenset(row["item_id"] for rows in (batches, picked, gains) for row in rows or ()
                      if isinstance(row.get("item_id"), str))
    confirmed = _totals(batches, batches=True, items=items)
    if confirmed is None or confirmed != _totals(picked, items=items) or confirmed != _totals(gains, items=items):
        raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    if not batches and _mapping(_mapping(current.get("mine_survival")).get("food")) and _bag_gains(before, current) is None:
        raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    if batches:
        batch_ids = {row["drop_id"] for row in batches}
        if not batch_ids.isdisjoint(ground):
            raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
        for frame in (before, *samples, current):
            visible = _ground_drops(frame, operation)
            if visible is None or not batch_ids.isdisjoint(visible):
                raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
            if frame["seq"] <= before["seq"]:
                continue
            delta = _bag_gains(before, frame)
            # Battle drops may increase other stock by recovery. Only the
            # exact item and quality quantities backed by native GUIDs count.
            if delta is None or any(delta[key] != amount for key, amount in confirmed.items()):
                raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
    return hits, [{key: row[key] for key in ("drop_id", "item_id", "quality", "quantity")} for row in batches]


def _ground_drops(state: Data, operation: str) -> dict | None:
    floor, _ = _site(state)
    rows = _rows(state.get("pickups"))
    if rows is None:
        return None
    drops = {}
    for row in rows:
        drop_id, item = row.get("id"), row.get("item_id")
        quality, quantity = map(_number, (row.get("quality"), row.get("quantity")))
        if (not _guid(drop_id) or drop_id in drops or not isinstance(item, str) or not item
                or quality is None or not quantity or row.get("mine_level") != floor
                or _mapping(row.get("target")).get("map_id") != state["map_id"]):
            return None
        drops[drop_id] = ((item, quality), quantity, row.get("source_operation_id") == operation)
    return drops


def mine_pickup_accounting(intent: Data, receipt: Data, after: Data) -> Data:
    """Reconcile a lower-mine action without attributing incidental inventory gains to it."""
    details = intent["evidence"]
    before, args, tool = (details[key] for key in ("before", "arguments", "tool"))
    if tool not in {"mine_node", "mine_pickup"}:
        raise SeasonPaused("mine_materials_receipt_mismatch")
    if not _newer(before, after) or _site(before) != _site(after):
        raise SeasonPaused("mine_materials_receipt_mismatch")
    operation = args["operation_id"]
    result = _mapping(receipt.get("after"))
    batches = _rows(result.get("pickup_batches"))
    reported = _rows(result.get("inventory_gains"))
    claimed = _rows(result.get("picked_up"))
    delta = _bag_gains(before, after)
    reason = "mine_materials_gain_unverified"
    if batches is None or reported is None or claimed is None or delta is None:
        raise SeasonPaused(reason)
    items = frozenset(item for item, _ in delta) | frozenset(
        row["item_id"] for row in (*batches, *reported, *claimed) if isinstance(row.get("item_id"), str)
    )
    native = _totals(batches, batches=True, items=items)
    if native is None or native - delta:
        raise SeasonPaused(reason)
    extra = delta - native
    _reconcile(intent, receipt, after, items=items, incidental_gains=extra)
    if tool == "mine_node" and receipt.get("status") == "partial":
        start = _number(_source(before, "nodes", args).get("remaining_durability"))
        remaining = _number(_source(after, "nodes", args).get("remaining_durability"))
        native_before = _mapping(receipt.get("before"))
        if (start is None or remaining is None or not 0 < remaining < start
                or _number(native_before.get("remaining_durability")) != start
                or _number(result.get("remaining_durability")) != remaining):
            raise SeasonPaused("mine_materials_node_unverified")

    old, new = (_ground_drops(sample, operation) for sample in (before, after))
    if any(drops is None and sample.get("pickups") is not None for drops, sample in ((old, before), (new, after))):
        raise SeasonPaused(reason)
    old, new = old or {}, new or {}
    by_id = {row["drop_id"]: row for row in batches}
    for drop_id, batch in by_id.items():
        key = batch["item_id"], batch["quality"]
        remaining = new.get(drop_id)
        if remaining is not None and remaining[0] != key:
            raise SeasonPaused(reason)
        if tool == "mine_node":
            if drop_id in old:
                raise SeasonPaused(reason)
        elif (drop_id not in old or old[drop_id][0] != key
              or old[drop_id][1] - (remaining[1] if remaining else 0) != batch["quantity"]):
            raise SeasonPaused(reason)

    reductions = Counter()
    independent = []
    if before.get("pickups") is not None and after.get("pickups") is not None:
        for drop_id, (key, count, attributed) in old.items():
            if drop_id in by_id:
                continue
            remaining_key, remaining, now_attributed = new.get(drop_id, (key, 0, attributed))
            if remaining_key != key or remaining > count or now_attributed != attributed:
                raise SeasonPaused(reason)
            if key not in extra or remaining == count:
                continue
            if attributed:
                raise SeasonPaused(reason)
            item, quality = key
            quantity = count - remaining
            reductions[key] += quantity
            independent.append({"drop_id": drop_id, "item_id": item, "quality": quality, "quantity": quantity})
    if reductions - extra:
        raise SeasonPaused(reason)
    return {
        "pickup_batches": [{key: row[key] for key in ("drop_id", "item_id", "quality", "quantity")} for row in batches],
        "independent_pickup_batches": independent,
        "unattributed_inventory_gains": [
            {"item_id": item, "quality": quality, "quantity": quantity}
            for (item, quality), quantity in sorted((extra - reductions).items())
        ],
    }


def _native_combat_kill(previous: Data, frame: Data) -> bool:
    old, new = (_mapping(_mapping(sample.get("mine_survival")).get("combat")) for sample in (previous, frame))
    for key in ("confirmed_hits", "native_damage_frames"):
        prior, latest = _number(old.get(key)), _number(new.get(key))
        if prior is None or latest is None or latest <= prior:
            return False
    last_swing = _mapping(new.get("last_swing"))
    if ((last_swing.get("floor"), last_swing.get("visit_id")) != _site(frame)
            or last_swing.get("state") != "finished" or not _number(last_swing.get("native_damage_frames"))):
        return False
    target = last_swing.get("target_id")
    old_monsters, new_monsters = (_rows(_mapping(sample.get("mining")).get("monsters")) for sample in (previous, frame))
    return (isinstance(target, str) and bool(target) and old_monsters is not None and new_monsters is not None
            and any(row.get("id") == target and _number(row.get("health")) for row in old_monsters)
            and not any(row.get("id") == target for row in new_monsters)
            and any(hit.get("target_id") == target and _number(hit.get("health_before")) and _number(hit.get("health_after")) == 0
                    for hit in _rows(last_swing.get("hits")) or ()))


def _observed_other_pickups(
    before: Data, current: Data, samples: Sequence[Data], operation: str, native_gains: Counter, *,
    external_pickups: tuple[Counter, Counter] | None = None, allow_unattributed: bool = False,
) -> bool:
    context = _context(current)
    site = _site(current)
    previous = before
    remaining_native = native_gains.copy()
    for frame in (*samples, current):
        sample_context = _context(frame)
        # Stale frames may be written by the pause before a fresh read completed.
        seq = _number(frame.get("seq"))
        if seq is not None and seq <= previous["seq"]:
            continue
        try:
            sample_site = _site(frame)
        except SeasonPaused:
            return False
        if (seq is None or seq > current["seq"] or sample_context[:-1] != context[:-1] or sample_site != site
                or _number(sample_context[-1]) is None or not previous["control_epoch"] <= sample_context[-1] <= context[-1]):
            return False
        increase = _bag_gains(previous, frame)
        if increase is None:
            return False
        # A no-strike receipt can document incidental inventory gains up to
        # the interruption. They must already exist at the first newer epoch.
        witnessed_native = remaining_native & increase
        remaining_native -= witnessed_native
        if sample_context[-1] > before["control_epoch"] and remaining_native:
            return False
        other = increase - witnessed_native
        if other:
            old, new = _ground_drops(previous, operation), _ground_drops(frame, operation)
            if old is None or new is None:
                return False
            reduced = Counter()
            for drop_id, (stack, amount, attributed) in old.items():
                if stack not in other:
                    continue
                remaining, count, now_attributed = new.get(drop_id, (stack, 0, False))
                if attributed or now_attributed or remaining != stack or count > amount:
                    return False
                if count < amount:
                    reduced[stack] += amount - count
            if other != reduced:
                missing = other - reduced
                # A verified kill can explain the gap in ground observations,
                # without assigning the newly observed stacks to the kill or node.
                if (reduced - other or not missing.keys().isdisjoint(reduced)
                        or any(attributed and stack in missing for stack, _, attributed in (*old.values(), *new.values()))
                        or not allow_unattributed and (external_pickups is None or not _native_combat_kill(previous, frame))):
                    return False
                if external_pickups is not None:
                    external_pickups[1].update(missing)
            if external_pickups is not None:
                external_pickups[0].update(reduced)
        previous = frame
    return previous is current and not remaining_native


def mine_hit_cancelled(before: Data, current: Data, args: Data, receipt: Data, *, samples: Sequence[Data] = (),
                       external_pickups: tuple[Counter, Counter] | None = None) -> bool:
    """Check an original cancellation or explicit native proof that no strike ran."""
    attested = receipt.get("status") == "unknown" and _mapping(receipt.get("after")).get("node_strike") == "not_invoked"
    if (not attested and receipt.get("status") != "cancelled" or receipt.get("reason") != _INTERRUPTED
            or not _receipt_identity(args, receipt)):
        return False
    if any(args[key] != before[key] for key in ("control_epoch", "session_id")):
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
    for index, frame in enumerate((receipt.get("before"), receipt.get("after"))):
        if frame is None and not attested:
            continue
        native = _mapping(frame)
        if (native.get("floor") != floor or native.get("visit_id") != visit or native.get("target_id") != args["target_id"]
                or native.get("node_present") is False or _number(native.get("hits")) != 0
                or native.get("node_strike") not in (None, "not_invoked")
                or any(native.get(field) != [] for field in ("picked_up", "pickup_batches"))
                or (not attested or index == 0) and native.get("inventory_gains") != []):
            return False
    source = _source(before, "nodes", args)
    bag = _backpack(before)
    durability = _number(source.get("remaining_durability"))
    pickaxe = _pickaxe_identity(before)
    if durability is None or not source.get("item_id") or bag is None or pickaxe is None:
        return False

    def intact(frame: Data, arguments: Data) -> bool:
        refreshed = _source(frame, "nodes", arguments)
        return (durability == _number(refreshed.get("remaining_durability"))
                and source["item_id"] == refreshed.get("item_id") and _pickaxe_identity(frame) == pickaxe)

    if not _interrupted_control_recovered(before, current, args, samples, target_proved=intact):
        return False
    if not attested:
        return _bag_gains(before, current) == Counter()
    after = _mapping(receipt.get("after"))
    native_gains = _rows(after.get("inventory_gains"))
    if after.get("node_present") is not True or native_gains is None:
        return False
    listed = _totals(native_gains, items=frozenset(row["item_id"] for row in native_gains if isinstance(row.get("item_id"), str)))
    # The fallback cannot reconcile a concurrent native claim or an original
    # ground batch without its intervening observations.
    auditable = external_pickups if (listed == Counter() and after.get("ground") == []
                                     and _mapping(receipt.get("before")).get("ground") == []) else None
    return listed is not None and _observed_other_pickups(
        before, current, samples, args["operation_id"], listed, external_pickups=auditable,
    )
