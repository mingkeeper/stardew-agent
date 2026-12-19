"""Bounded lower-mine collection and descent over observed native MCP actions."""

import asyncio
from collections import Counter, deque
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from math import isfinite
from time import monotonic
from typing import Literal

from .host_economy import _context, _inventory, _mapping, _newer, _number, _purchase_space, _rows
from .mine_shell_pickaxe import (
    SHELL_PICKAXE_UNVERIFIED, ShellPickaxeLimits, journal_shell_pickaxe_hits, shell_pickaxe_hits, valid_shell_pickaxe,
)
from .route_cost import STEP_SECONDS, Clearance, Point, Route, compare_route, neighbors, walking_distances, walking_route
from .season_fishing import _clock_minutes
from .season_loop import (
    COMPLETED_ACTION_STATUSES, TRANSPORT_ERRORS, CallTool, Data, Decide, PlannedAction, SeasonLoop, SeasonPaused,
    _JournalChanged,
)
from .season_mine_descent_evidence import (
    _DEFENSE_PENDING, _DEFENSE_STATES, _DEFENSE_UNVERIFIED, _INTERRUPTED,
    _INTERRUPTED_BROKEN, _INTERRUPTED_DAMAGED, _INTERRUPTED_UNVERIFIED, _MARKER, _NO_DESCENT, _NO_HIT, _NO_SWING,
    _SCYTHE_CLEARED, _SCYTHE_UNVERIFIED, _STALE_REJECTED, _TRANSITION_READY, _TRANSITION_SAMPLE, _TRANSITION_UNVERIFIED,
    mine_defense_phase, mine_food_same_serving, mine_interrupt_observations, mine_ladder_arrived_during_defense,
    mine_coal_recovery, mine_ladder_recovery, mine_node_after_defense, mine_obstacle_hits, mine_pickup_accounting,
    mine_interrupted_node, mine_interrupted_scythe, mine_interrupted_work_phase,
    mine_node_before_defense, mine_node_stale_rejected,
    COMPACT_NODE_REJECTIONS, compact_clearance_strike_proved, compact_ladder_routes, compact_node_rejection,
    compact_target_routes,
    engagement_blockers, engagement_node_routes, engagement_revocation_proved, engagement_revocation_same_epoch,
    engagement_strike_proved, mine_opening,
    initial_isolation_watch, isolated_node_routes,
    scythe_interrupted_native_clearance, scythe_not_invoked, scythe_proved, settled_engagement_interruption,
    stamina_food_threshold, stamina_serving_proved,
    retained_interruption_chain, stationary_shell_routes,
    threat_distance_squared, _backpack, _bag_gains, _monster_point,
)
from .season_mine_materials import _ACTION_MINUTES, _COAL_NODES, _COPPER_NODES, _MINE_STONES, _guid, _site, _stock, _totals
from .season_mine_recovery import ROUTE_REJECTED, ROUTE_TOOLS, RouteTarget, progress_signature, route_plane, route_target, unreachable_proved
from .season_mine_route import _point

_VALUABLE_NODES = _COPPER_NODES | _COAL_NODES | {
    f"(O){item}" for item in (2, 4, 6, 8, 10, 12, 14, 44, 46, 75, 76, 77, 95, 290, 764, 765)
}
_VALUABLE_DROPS = frozenset(
    f"(O){item}" for item in (*range(60, 75, 2), 80, 82, 84, 86, 378, 380, 382, 384, 386, 535, 536, 537, 749)
)
_SEARCH_STONES = _MINE_STONES | {f"(O){item}" for item in (48, 50, 52, 54, 56, 58, 668, 670, 760, 762)}
_VISIT_TOOLS = {"move_to", "mine_node", "mine_pickup", "mine_reward", "mine_scythe", "mine_transition", "mine_survival"}
_SPECIAL_REWARDS = {100: "stardrop", 120: "skull_key"}
_REWARD_UNVERIFIED = "mine_descent_reward_unverified"
_THREAT_ROUTE = "mine_descent_threat_route_unverified"
_LADDER_THREAT = "mine_descent_ladder_threat_blocked"
_ROUTE_WAIT_REASONS = {_THREAT_ROUTE, _LADDER_THREAT, "mine_descent_nearby_monster"}
_ROUTE_PROOF_MISSING = {"mine_descent_ladder_route_unverified", "mine_descent_no_verified_route"}
_LADDER_DEFENSE = "mine_descent_ladder_defense_unverified"
_FOOD_PENDING = "mine_descent_food_pending"
_STAMINA_FOOD_WAIT = "mine_descent_stamina_food_wait"
_FOOD_UNAVAILABLE = {"food_unavailable", "food_not_authorized", "food_slot_changed", "food_history_full",
                     "food_effect_unverified", "food_context_changed"}
_CLEARANCE_TIMEOUT = "mine_descent_local_clearance_timeout"
_CLEARANCE_UNVERIFIED = "mine_descent_local_clearance_unverified"
_CLEARANCE_RETREAT = "mine_descent_local_clearance_retreat"
_IDLE_EVENT_SAMPLE = "mine_descent_local_event_sample"
_ARRIVAL_BEFORE_DEFENSE = "mine_arrival_before_defense"
_COMPLETED_BEFORE_DEFENSE = "mine_completed_before_defense"
_ENGAGEMENT_STRIKE = "mine_engagement_strike"
_LADDER_CLEARANCE_STRIKE = "mine_ladder_clearance_strike"
_TARGET_CLEARANCE_STRIKE = "mine_target_clearance_strike"
_ENGAGEMENT_REVOKED = "mine_engagement_route_unverified"
_DEFENSE_PICKUP_SAMPLE = "mine_descent_defense_pickup_sample"
_ENGAGEMENT_REVOCATION_SAMPLE = "mine_engagement_revocation_sample"
_COMBAT_WAVE_SAMPLE = "mine_descent_combat_wave_sample"
_CLEARANCE_POLLS = 16
_CLEARANCE_INITIAL_SECONDS = 12
# The native guard stalls after 8 seconds without a hit and caps engagement
# at 22 seconds. Allow two seconds for its final clearance observation.
_COMBAT_IDLE_SECONDS = 8
_COMBAT_CLEARANCE_SECONDS = 24
_FAR_LADDER_APPROACH_SECONDS = 20
_DESCENT_ROUNDS = 192
# This is the explicit total for one descent journal. SeasonLoop still bounds
# each invocation independently, and the original total remains in the intents.
_MAX_DESCENT_ACTIONS = 512
_PREFLIGHT_CHANGED = "mine_descent_preflight_changed"
_READ_RETRIES = (0.2, 0.5, 1)
_TRANSIENT_READS = {
    "sample_timeout", "observation_incomplete", "observation_unavailable",
}
_NO_ALTERNATIVE = "mine_descent_no_alternative_route"
_OBJECTIVE_CHANGED = "mine_descent_objective_changed"


class _LocalMineReplan(SeasonPaused):
    """A local planning veto raised before a tool intent can be written."""

    def __init__(self, reason: str, *, before: Data | None = None, observed: Data | None = None):
        super().__init__(reason)
        self.before = before
        self.observed = observed


class _ClearanceProgress:
    """Keep per-monster progress across the same protected visit."""

    def __init__(self):
        self.health = {}
        self.nearest = {}
        self.killed = set()

    def observe(self, previous: Data, current: Data, *, controlled: bool) -> bool:
        rows = _rows(_mapping(current.get("mining")).get("monsters"))
        if rows is None:
            return False
        monsters = {}
        for row in rows:
            identity = row.get("id")
            if not isinstance(identity, str) or not identity or identity in monsters or identity in self.killed:
                raise SeasonPaused(_CLEARANCE_UNVERIFIED)
            monsters[identity] = row

        location = current["map_id"]
        position = _point(current["player"], location)
        prior_position = _point(previous["player"], location)
        watch = current["mine_survival"]
        approaching = (controlled and watch.get("state") == "defending" and watch.get("reason") == "approaching_threat"
                       and position is not None and prior_position is not None and position != prior_position)
        advanced = False
        for identity, row in monsters.items():
            health = _number(row.get("health"))
            if health:
                old = self.health.get(identity, health)
                advanced |= controlled and health < old
                self.health[identity] = min(health, old)
            target = _monster_point(_mapping(row.get("target")), location)
            if target is not None and position is not None:
                distance = threat_distance_squared(position, target)
                best = self.nearest.get(identity)
                if (approaching and best is not None and distance < best
                        and distance < threat_distance_squared(prior_position, target)):
                    advanced = True
                self.nearest[identity] = distance if best is None else min(distance, best)

        combat = _mapping(watch.get("combat"))
        old_combat = _mapping(previous["mine_survival"].get("combat"))
        hits, prior_hits = map(_number, (combat.get("confirmed_hits"), old_combat.get("confirmed_hits")))
        swing = _mapping(combat.get("last_swing"))
        if (controlled and hits is not None and prior_hits is not None and hits > prior_hits
                and (swing.get("floor"), swing.get("visit_id")) == _site(current)
                and swing.get("state") in {"native_damage_frame", "finished"}
                and _number(swing.get("native_damage_frames"))):
            prior_monsters = _rows(_mapping(previous.get("mining")).get("monsters")) or ()
            alive = {row.get("id") for row in prior_monsters if isinstance(row.get("id"), str) and _number(row.get("health"))}
            for hit in _rows(swing.get("hits")) or ():
                identity = hit.get("target_id")
                if (isinstance(identity, str) and identity in alive and identity not in self.killed
                        and _number(hit.get("health_before")) and _number(hit.get("health_after")) == 0):
                    if identity in monsters:
                        raise SeasonPaused(_CLEARANCE_UNVERIFIED)
                    self.killed.add(identity)
                    advanced = True
        return advanced


@dataclass(frozen=True)
class MineDescentLimits:
    start_floor: int
    finish_floor: int
    finish_by: int
    max_actions: int
    max_hits: int
    min_health: int
    stamina_reserve: int
    objective: Literal["ore", "depth"] = "ore"
    shell_pickaxe: ShellPickaxeLimits | None = None

    def document(self) -> Data:
        settings = asdict(self)
        if self.shell_pickaxe is None:
            del settings["shell_pickaxe"]
        return settings


@dataclass(frozen=True)
class _DescentDecision:
    callback: Decide
    objective: Literal["ore", "depth"]
    shell_pickaxe: Data | None
    preview: Callable[[Data, list[Data]], PlannedAction | None]
    retained_clearance_marker: Callable[[Data, list[Data]], str | None]

    async def __call__(self, state, plan, records, read):
        return await self.callback(state, plan, records, read)


def _distance(left: Point, right: Point) -> int:
    return abs(left[0] - right[0]) + abs(left[1] - right[1])


def _near_threat(point: Point, threat: Point) -> bool:
    # The bridge sees moving collision boxes. Keep a six-tile margin around
    # observed centers after an interruption, including diagonal approaches.
    return threat_distance_squared(point, threat) <= 36


def _engagement_threats_moved(before: Data, current: Data) -> bool:
    location = current["map_id"]
    start = _point(current["player"], location)
    if start is None:
        return False
    near, visible = set(), set()
    for frame in (before, current):
        monsters = _rows(_mapping(frame.get("mining")).get("monsters"))
        if monsters is None:
            return False
        seen = set()
        for row in monsters:
            point = _monster_point(_mapping(row.get("target")), location)
            health, identity = _number(row.get("health")), row.get("id")
            if point is None or health is None or not isinstance(identity, str) or not identity or identity in seen:
                return False
            seen.add(identity)
            if not health:
                continue
            nearby = _near_threat(start, point)
            if frame is before:
                if nearby:
                    near.add(identity)
            elif nearby:
                return False
            else:
                visible.add(identity)
    return bool(near) and near <= visible


def _interruption_threat_positions(state: Data, receipt: Data, recovered: Data, target: Data, *,
                                   approach_from: Data | None = None) -> set[Point]:
    location = state["map_id"]
    stopped = _point(_mapping(_mapping(receipt.get("after")).get("position")), location)
    goal = _point(target, location)
    if stopped is None or goal is None or _context(state)[:-1] != _context(recovered)[:-1] or _site(state) != _site(recovered):
        return set()
    def positions(frame):
        rows = _rows(_mapping(frame.get("mining")).get("monsters"))
        if rows is None:
            raise SeasonPaused(_THREAT_ROUTE)
        result = {}
        for row in rows:
            identity, point = row.get("id"), _monster_point(_mapping(row.get("target")), location)
            if not isinstance(identity, str) or not identity or identity in result or point is None:
                raise SeasonPaused(_THREAT_ROUTE)
            result[identity] = point
        return result

    recovered_positions = positions(recovered)
    earlier = (recovered_positions,) if approach_from is None else (positions(approach_from), recovered_positions)
    tracked = {identity for frame in earlier for identity, point in frame.items() if _near_threat(stopped, point)}
    if not tracked:
        return set()
    approach = (stopped, goal) if approach_from is None else (stopped, goal, *neighbors(goal))
    relevant = {identity: point for identity, point in positions(state).items() if identity in tracked
                and any(_near_threat(tile, point) for tile in approach)}
    # A short move by the same threat does not clear the route it just interrupted.
    return set(relevant.values()) | {point for identity, point in recovered_positions.items() if identity in relevant}


def _native_route_avoids_threats(start: Point, target: Point, tiles: dict[Point, Data], monsters: set[Point]) -> bool:
    # MineNode and MineTransition use AgentControl.FindRoute. Match its BFS
    # order, allowing unknown cells into the search. A first route that uses
    # only known cells remains first if any of those unknown cells are closed.
    stands = set(neighbors(target))
    frontier = deque([(start, True)])
    seen = {start, target}
    while frontier and len(seen) <= 16384:
        point, safe = frontier.popleft()
        if point in stands:
            return safe and not any(_near_threat(point, monster) for monster in monsters)
        for step in neighbors(point):
            passable = tiles.get(step, {}).get("route_passable")
            if step in seen or min(step) < 0 or passable is False:
                continue
            seen.add(step)
            frontier.append((step, safe and passable is True and not any(_near_threat(step, monster) for monster in monsters)))
    return False


def _safety(state: Data, limits: MineDescentLimits) -> tuple[Point, set[Point], float, int, bool]:
    player = _mapping(state.get("player"))
    start = _point(player, state["map_id"])
    event = _mapping(_mapping(state.get("social")).get("event_state"))
    survival = _mapping(state.get("mine_survival"))
    if _mapping(survival.get("food")).get("pending") is not None:
        raise SeasonPaused(_FOOD_PENDING)
    if survival and (survival.get("enabled") is not True or survival.get("state") != "watching"
                     or not _number(survival.get("remaining_ms"))):
        raise SeasonPaused("mine_survival_interrupted")
    if (start is None or event.get("active") is not False or event.get("controllable") is not True
            or state.get("menu") is not None or state.get("menu_state")):
        raise SeasonPaused("mine_descent_control_unverified")
    health, energy = player.get("health"), player.get("energy")
    if any(type(value) not in (int, float) or not isfinite(value) for value in (health, energy)):
        raise SeasonPaused("mine_descent_resources_unverified")
    if health <= limits.min_health:
        raise SeasonPaused("mine_descent_health_limit")
    monsters = _rows(_mapping(state.get("mining")).get("monsters"))
    if monsters is None:
        raise SeasonPaused("mine_descent_risk_unverified")
    points = set()
    for row in monsters:
        point = _monster_point(_mapping(row.get("target")), state["map_id"])
        if point is None or _number(row.get("health")) is None:
            raise SeasonPaused("mine_descent_risk_unverified")
        if row["health"] > 0:
            points.add(point)
    isolation_required = survival.get("clearance_supported") is True and any(_near_threat(start, point) for point in points)
    clock = _clock_minutes(state.get("game_time"))
    if clock is None:
        raise SeasonPaused("mine_descent_clock_unverified")
    actions_until_deadline = (_clock_minutes(limits.finish_by) - clock) // _ACTION_MINUTES
    return start, points, energy - limits.stamina_reserve, actions_until_deadline, isolation_required


def _pickaxe(state: Data) -> tuple[int, int] | None:
    pickaxe = _mapping(state["mining"].get("pickaxe"))
    damage, cost, slot = (_number(pickaxe.get(key)) for key in ("hit_damage", "stamina_per_hit_upper_bound", "slot"))
    if (not damage or cost is None or cost > 2 or slot is None or not pickaxe.get("item_id")
            or not any(item.get("slot") == slot and item.get("item_id") == pickaxe["item_id"]
                       for item in _rows(_mapping(state.get("inventory")).get("items")) or ())):
        return None
    return damage, cost


def _stamina_food_ready(state: Data, inventory) -> bool:
    food = _mapping(_mapping(state.get("mine_survival")).get("food"))
    threshold = stamina_food_threshold(food)
    if threshold is None or state["player"]["energy"] > threshold or food.get("reason") in _FOOD_UNAVAILABLE:
        return False
    return any(
        isinstance(item := row.get("item_id"), str) and item.startswith("(O)")
        and (reserve := _number(row.get("reserve"))) is not None
        and (count := inventory.quantity_of(item)) is not None and count > reserve
        for row in _rows(food.get("food_allowlist")) or ()
    )


def _target_action(tool: str, row: Data, visit: str, **arguments) -> PlannedAction:
    return PlannedAction(None, tool, {"target": row["target"], "visit_id": visit, "target_id": row["id"], **arguments})


def _strike_seconds(hits: int) -> float:
    return 1.2 + .3 * (hits - 1)


def _compact_strike_marker(args: Data) -> str | None:
    if "ladder_route" in args:
        return _LADDER_CLEARANCE_STRIKE
    if _mapping(args.get("target_route")).get("status") == "clearance":
        return _TARGET_CLEARANCE_STRIKE
    return None


def _choose_engagement_node(state, tools, proofs, *, budget, energy, hits_left, avoided):
    if "mine_node" not in tools:
        raise SeasonPaused("mine_descent_tool_unavailable")
    pickaxe = _pickaxe(state)
    if pickaxe is None:
        raise SeasonPaused("mine_descent_pickaxe_unverified")
    damage, cost = pickaxe
    nodes = {row["id"]: row for row in state["mining"]["nodes"]}
    candidates = []
    for proof in proofs:
        hits = stamina = 0
        for blocker in engagement_blockers(proof):
            node = nodes[blocker["target_id"]]
            remaining = _number(node.get("remaining_durability"))
            if (not remaining or (remaining + damage - 1) // damage != blocker["required_hits"]
                    or blocker["hit_stamina"] > cost
                    or route_target("mine_node", blocker) in avoided):
                break
            hits += blocker["required_hits"]
            stamina += blocker["required_hits"] * blocker["hit_stamina"]
        else:
            action = _target_action("mine_node", nodes[proof["target_id"]], proof["visit_id"],
                                    max_hits=1, engagement_route=proof)
            candidates.append((action, hits, stamina, len(proof["engagement_path"])))
    if not candidates:
        raise SeasonPaused(_THREAT_ROUTE)
    in_budget = [option for option in candidates if option[1] <= min(hits_left, budget)]
    if not in_budget:
        raise SeasonPaused("mine_descent_engagement_budget")
    feasible = [option for option in in_budget if option[2] <= energy]
    if not feasible:
        raise SeasonPaused("mine_descent_stamina_limit")
    return min(feasible, key=lambda option: (
        option[3] * STEP_SECONDS + option[1] * _strike_seconds(1),
        option[1], option[0].arguments["target_id"],
    ))[0]


def _approach_wave(state: Data, opening=None) -> PlannedAction | None:
    """Move one visible step toward a wave or a verified mixed obstacle."""
    mine, watch = state["mining"], _mapping(state.get("mine_survival"))
    location = state["map_id"]
    start = _point(state["player"], location)
    actors = _rows(mine.get("monsters"))
    exits = _rows(mine.get("transitions"))
    opening = opening or mine_opening(state)
    if opening and opening["kind"] == "walk":
        return PlannedAction(None, "move_to", {"target": opening["target"]},
                             metadata={"mine_wave": [opening["monster_id"]]})
    if (not actors or start is None or exits is None or any(row.get("kind") == "ladder_down" for row in exits)
            or mine.get("nodes") != [] or mine.get("rewards") != [] or watch.get("clearance_supported") is not True
            or watch.get("enabled") is not True or watch.get("state") != "watching"):
        return None
    live = [row for row in actors if _number(row.get("health"))]
    ids = [row.get("id") for row in live]
    targets = [_monster_point(_mapping(row.get("target")), location) for row in live]
    if (not ids or any(not isinstance(identity, str) or not identity for identity in ids)
            or len(set(ids)) != len(ids) or None in targets or any(_near_threat(start, target) for target in targets)):
        return None
    walkable = {_point(tile, location) for tile in _rows(state.get("tiles")) or ()
                if tile.get("same_frame") is True and tile.get("in_bounds") is True and tile.get("route_passable") is True}
    queue, seen = deque([(start, None)]), {start}
    while queue:
        point, first = queue.popleft()
        for step in neighbors(point):
            if step in seen or step not in walkable:
                continue
            seen.add(step)
            if any(_near_threat(step, target) for target in targets):
                x, y = first or step
                return PlannedAction(None, "move_to", {"target": {"map_id": location, "x": x, "y": y}},
                                     metadata={"mine_wave": sorted(ids)})
            queue.append((step, first or step))
    return None


def _wave_step_verified(intent: Data, proof: Data, after: Data, records: list[Data]) -> bool:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    step = _approach_wave(before)
    if (not step or args.get("operation_id") != intent["operation_id"] or _site(before) != _site(after)
            or any(args.get(key) != before[key] for key in ("session_id", "control_epoch"))
            or any(proof.get(key) != args.get(key) for key in ("operation_id", "session_id", "control_epoch", "target"))
            or args.get("target") != step.arguments["target"] or proof.get("position") != args["target"]
            or intent["metadata"].get("mine_wave") != step.metadata["mine_wave"]):
        return False
    if proof.get("reason") == _INTERRUPTED:
        samples = mine_interrupt_observations(records, intent["operation_id"])
        return mine_interrupted_work_phase(intent, proof, after, samples) == "recovered"
    return ((proof.get("status"), proof.get("reason")) == ("succeeded", "arrived") and _newer(before, after)
            and _point(after["player"], after["map_id"]) == _point(args["target"], after["map_id"]))


def _choose(
    state: Data, limits: MineDescentLimits, tools: frozenset[str],
    *, actions_left: int, hits_left: int, tried: set[tuple[str, str]], interruption_threats: set[Point],
    avoided: set[RouteTarget], defended_ladder: bool = False, settled_interruption: str | None = None,
    coal_drops: frozenset[str] = frozenset(), stage_targets: bool = False,
) -> PlannedAction | None:
    floor, visit = _site(state)
    if floor > limits.finish_floor:
        raise SeasonPaused("mine_descent_visit_changed")
    depth = limits.objective == "depth"
    start, monsters, energy, actions_until_deadline, isolation_required = _safety(state, limits)
    mining = state["mining"]
    engagement_supported = "engagement_node_routes" in mining
    opening = mine_opening(state, avoided) if isolation_required and engagement_supported else None
    # The route verifier already checks the stand, every approach tile,
    # the two-tile guard and other actors. Apply the generic proximity
    # margin only to actions that lack a native clearance plan.
    engagement = engagement_node_routes(state, settled_interruption) if isolation_required and engagement_supported else []
    if not engagement and not opening and any(_distance(start, point) <= 3 for point in monsters):
        raise SeasonPaused("mine_descent_nearby_monster")
    isolated_routes = isolated_node_routes(state) if isolation_required and not engagement_supported else {}
    if isolation_required and not engagement_supported and not isolated_routes:
        raise SeasonPaused(_THREAT_ROUTE)
    threat_persists = bool(interruption_threats)
    budget = min(actions_left, actions_until_deadline)
    budget_reason = ("mine_descent_action_budget" if actions_left <= 0 or actions_left <= actions_until_deadline
                     else "mine_descent_time_limit")
    inventory = _inventory(state.get("inventory"))
    nodes, drops, transitions = (_rows(mining.get("nodes")), _rows(state.get("pickups")), _rows(mining.get("transitions")))
    if inventory is None:
        raise SeasonPaused("mine_descent_targets_unverified")
    if any(rows is None for rows in (nodes, drops, transitions)):
        raise _LocalMineReplan("mine_descent_targets_unverified")
    if budget > 0 and hits_left > 0 and (nodes or floor < limits.finish_floor) and _stamina_food_ready(state, inventory):
        raise SeasonPaused(_STAMINA_FOOD_WAIT)
    if isolation_required and engagement_supported:
        if budget <= 0:
            raise SeasonPaused("mine_descent_action_budget" if actions_left <= 0 else "mine_descent_time_limit")
        if engagement:
            return _choose_engagement_node(state, tools, engagement, budget=budget, energy=energy,
                                           hits_left=hits_left, avoided=avoided)
        isolated_routes = stationary_shell_routes(state)
        if not isolated_routes and not opening:
            raise SeasonPaused(_THREAT_ROUTE)
        if opening and opening["kind"] == "walk":
            if "move_to" not in tools:
                raise SeasonPaused("mine_descent_tool_unavailable")
            return _approach_wave(state, opening)

    location = state["map_id"]
    tiles = {point: row for row in _rows(state.get("tiles")) or ()
             if row.get("same_frame") is True and row.get("in_bounds") is True and (point := _point(row, location)) is not None}
    geometry = {point for point, row in tiles.items() if row.get("route_passable") is True}
    passable = {point for point in geometry if all(_distance(point, monster) > 2 for monster in monsters)}
    blocked = {point for point, row in tiles.items() if row.get("route_passable") is False
               and all(_distance(point, monster) > 2 for monster in monsters)}
    if opening:
        blocked.add(_point(opening["target"], location))
    weeds = {point for point in blocked if tiles[point].get("obstacle") == "weed"}
    scythe = _mapping(mining.get("scythe"))
    tool_id, slot = scythe.get("item_id"), _number(scythe.get("slot"))
    scythe_damage = _number(scythe.get("hit_damage"))
    can_clear_weed = ("mine_scythe" in tools and slot is not None and scythe_damage
                      and _number(scythe.get("stamina_per_hit_upper_bound")) == 0
                      and isinstance(tool_id, str) and any(item.item_id == tool_id and item.slot == slot and item.quantity == 1
                                                            for item in inventory.items))
    pickaxe = _pickaxe(state)
    strikes, blockers = {}, {}
    for node in nodes:
        point = _point(_mapping(node.get("target")), location)
        if point is None or not node.get("id") or (visit, node["id"]) in tried or pickaxe is None:
            continue
        damage, per_hit = pickaxe
        count = mine_obstacle_hits("stone", node.get("remaining_durability"), damage)
        if count is None:
            continue
        strikes[node["id"]] = (count, count * per_hit)
        if (point in blocked and "mine_node" in tools and ("mine_node", node["id"], point) not in avoided
                and count <= min(hits_left, 12) and count * per_hit <= energy):
            blockers[point] = (_target_action("mine_node", node, visit, max_hits=count), Clearance(_strike_seconds(count), count * per_hit))
    for weed in _rows(mining.get("weeds")) or ():
        point = _point(_mapping(weed.get("target")), location)
        if point not in blocked:
            continue
        weeds.add(point)
        swings = mine_obstacle_hits("weed", weed.get("remaining_durability"), scythe_damage)
        if (can_clear_weed and swings is not None
                and all(isinstance(weed.get(key), str) and weed[key] for key in ("id", "item_id"))
                and ("mine_scythe", weed["id"], point) not in avoided):
            action = _target_action("mine_scythe", weed, visit, tool_slot=slot, tool_item_id=tool_id)
            blockers[point] = (replace(action, metadata={"expected_swings": swings}), Clearance(1.2 * swings, 0))

    def opening_action(action):
        if action.tool == "mine_node":
            return replace(action, arguments={**action.arguments, "max_hits": 1})
        return action

    if opening:
        point = _point(opening["target"], location)
        if point is None or point not in blockers:
            raise SeasonPaused(_THREAT_ROUTE)
        action, _ = blockers[point]
        if action.arguments["target_id"] != opening["target_id"]:
            raise SeasonPaused(_THREAT_ROUTE)
        return opening_action(action)

    distances = None

    def route_for(action: PlannedAction, *, diagnostic_weeds: bool = False):
        nonlocal distances
        if avoided and route_target(action.tool, action.arguments) in avoided:
            return None
        target = _point(_mapping(action.arguments.get("target")), location)
        if target is None:
            return None
        if threat_persists and (action.tool not in {"mine_node", "mine_transition"}
                                or not _native_route_avoids_threats(start, target, tiles, monsters | interruption_threats)):
            return None
        if isolation_required:
            if action.tool != "mine_node":
                return None
            proof = isolated_routes.get(action.arguments["target_id"])
            if proof is None or proof["target"] != action.arguments["target"]:
                return None
            steps = len(proof["path"])
            return Route(steps, (), STEP_SECONDS * steps)
        stands = set(neighbors(target))
        if action.tool == "mine_reward":
            stands = {_point(action.metadata["reward_approach"], location)}
        elif action.tool == "mine_pickup":
            stands.add(target)
        # A path to any adjacent stand reaches a stand before it could cross the target.
        if action.tool != "mine_reward":
            if distances is None:
                distances = walking_distances(start, passable)
            if route := walking_route(distances, stands):
                return route
        walkable = passable if action.tool == "mine_pickup" else passable - {target}
        clearances = {} if threat_persists else {point: cost for point, (_, cost) in blockers.items() if point not in (start, target)}
        if diagnostic_weeds:
            clearances.update({point: Clearance(1.2, 0) for point in weeds - {start, target}})
        comparison = compare_route(start, stands & (walkable | {start} | clearances.keys()), walkable,
                                   clearances, energy_budget=max(0, energy), allow_blocked_route=True,
                                   distances=None if action.tool == "mine_reward" else distances)
        return comparison.around or comparison.shortcut

    failures = {}

    def action_limit(tool, *, actions=1, hits=0, stamina=0):
        if actions > budget:
            return budget_reason
        if tool not in tools:
            return ("mine_descent_reward_capability_unavailable" if tool == "mine_reward"
                    else "mine_descent_tool_unavailable")
        if hits > hits_left:
            return "mine_descent_hit_budget"
        if stamina > (energy if tool == "mine_node" else max(0, energy)):
            return "mine_descent_stamina_limit"

    def route_limit(action: PlannedAction, route: Route) -> str | None:
        clear_hits = sum(blockers[point][0].arguments.get("max_hits", 0) for point in route.clears)
        clear_actions = sum(blockers[point][0].metadata.get("expected_swings", 1) for point in route.clears)
        clear_stamina = sum(blockers[point][1].energy for point in route.clears)
        reason = action_limit(action.tool, actions=1 + clear_actions, hits=clear_hits, stamina=clear_stamina)
        if reason or action.tool != "mine_node":
            return reason
        cost = strikes.get(action.arguments["target_id"])
        if cost is None:
            return "mine_descent_pickaxe_unverified"
        hits, stamina = cost
        if hits > 12:
            return "mine_descent_hit_budget"
        return action_limit(action.tool, hits=hits + clear_hits, stamina=stamina + clear_stamina)

    ore_ids = {row["id"] for row in nodes if row.get("id") and row.get("item_id") in _VALUABLE_NODES}

    def select(candidates: Sequence[PlannedAction], *, search_ladder: bool = False) -> PlannedAction | None:
        feasible = []
        for action in candidates:
            if (route := route_for(action)) is None:
                continue
            if reason := route_limit(action, route):
                failures.setdefault(action.tool, reason)
            else:
                feasible.append((action, route))
        if not feasible:
            return None
        if search_ladder:
            def search_cost(pair):
                action, route = pair
                identity = action.arguments["target_id"]
                hits, _ = strikes.get(identity, (0, 0))
                seconds = route.seconds + (_strike_seconds(hits) if hits else 0)
                return round(seconds * 1000), identity not in ore_ids, str(action.arguments)

            action, route = min(feasible, key=search_cost)
        else:
            action, route = min(feasible, key=lambda pair: (pair[1].seconds, str(pair[0].arguments)))
        if action.tool == "mine_node":
            hits, _ = strikes[action.arguments["target_id"]]
            action = replace(action, arguments={**action.arguments, "max_hits": hits})
        return blockers[route.clears[0]][0] if route.clears else action

    def node_action(row):
        proof = isolated_routes.get(row["id"])
        return _target_action("mine_node", row, visit, **({"isolated_route": proof} if proof is not None else {}))

    target_routes = compact_target_routes(state) if not threat_persists and not isolation_required else {}
    excluded_blocks = {
        point for tool, rows in (("mine_node", nodes), ("mine_scythe", _rows(mining.get("weeds")) or ()))
        for row in rows if isinstance(row.get("id"), str)
        and (point := _point(_mapping(row.get("target")), location)) is not None
        and (tool, row["id"], point) in avoided
    }

    def excluded_clearance(proof):
        return bool(excluded_blocks) and any(_point(step, location) in excluded_blocks for step in proof["path"])

    def select_compact(candidates, *, search_ladder=False):
        viable = []
        for action in candidates:
            identity = action.arguments["target_id"]
            kind = "node" if action.tool == "mine_node" else action.metadata["reward_kind"]
            route = target_routes.get((kind, identity))
            if route is None or route_target(action.tool, action.arguments) in avoided:
                continue
            proof, stone_hits, weed_swings = route
            if proof["status"] == "clearance":
                source = proof["clearance"]
                tool = "mine_node" if source["kind"] == "stone" else "mine_scythe"
                arguments = {"target": source["target"], "target_id": source["target_id"], "visit_id": visit,
                             "target_route": proof}
                if excluded_clearance(proof) or (visit, source["target_id"]) in tried:
                    continue
            goal_hits, goal_energy = 0, 0
            reason = action_limit(action.tool, actions=stone_hits + weed_swings + 1)
            if kind == "node":
                goal_hits, goal_energy = strikes.get(identity, (0, 0))
                if not goal_hits:
                    reason = reason or "mine_descent_pickaxe_unverified"
                elif goal_hits > 12:
                    reason = reason or "mine_descent_hit_budget"
            if stone_hits and ("mine_node" not in tools or pickaxe is None):
                reason = reason or "mine_descent_pickaxe_unverified"
            if weed_swings and not can_clear_weed:
                reason = reason or "mine_descent_weed_clearance_unavailable"
            reason = reason or action_limit(action.tool, hits=stone_hits + goal_hits,
                                            stamina=stone_hits * (pickaxe[1] if pickaxe else 0) + goal_energy)
            if reason:
                failures.setdefault(action.tool, reason)
                continue
            if proof["status"] == "clearance":
                if tool == "mine_node":
                    arguments["max_hits"] = 1
                else:
                    arguments.update(tool_slot=slot, tool_item_id=tool_id)
                selected = PlannedAction(None, tool, arguments)
            else:
                arguments = {**action.arguments, "target_route": proof}
                if kind == "node":
                    arguments["max_hits"] = goal_hits
                selected = replace(action, arguments=arguments)
            cost = proof["cost"] + (5 * goal_hits if search_ladder else 0)
            viable.append((cost, search_ladder and identity not in ore_ids, identity, selected))
        return min(viable, key=lambda choice: choice[:3])[-1] if viable else None

    def advance(tool, targets):
        # A destination is not permission to walk an unknown corridor.
        # Reuse the local collision plane and tool limits for one edge only.
        if (not stage_targets or isolation_required or threat_persists or budget < 2
                or tool not in tools or "move_to" not in tools):
            return None
        goals = {point for row in targets if row.get("id")
                 and (point := _point(_mapping(row.get("target")), location)) is not None
                 and (tool, row["id"], point) not in avoided}
        if not goals:
            return None

        def remaining(cell):
            return min(_distance(cell, target) for target in goals)

        bound = remaining(start)
        if bound <= 1:
            return None
        barriers = {point for point, (action, _) in blockers.items()
                    if not action_limit(action.tool, actions=2, hits=action.arguments.get("max_hits", 0))}
        # A full-floor direction can legitimately reverse an earlier step.
        # Never execute the tail. Recheck the next cell against the live plane
        # and let the session's per-direction limit stop oscillation.
        window = _mapping(_mapping(state.get("mine_survival")).get("execution"))
        if (window.get("ready") is True and window.get("visit_id") == visit
                and _number(window.get("control_epoch")) == state["control_epoch"]):
            for hint in _rows(window.get("goal_steps")) or ():
                step = _point(_mapping(hint.get("next")), location)
                if (step not in neighbors(start) or step in goals or not _number(hint.get("cost"))
                        or _point(_mapping(hint.get("start")), location) != start
                        or _point(_mapping(hint.get("goal")), location) not in goals
                        or not any(row.get("id") == hint.get("goal_id") and row.get("target") == hint.get("goal")
                                   for row in targets)):
                    continue
                if step in passable and hint.get("obstacle_id") is None:
                    return PlannedAction(None, "move_to", {"target": hint["next"]})
                if step in barriers and blockers[step][0].arguments["target_id"] == hint.get("obstacle_id"):
                    return opening_action(blockers[step][0])
        if tool in {"mine_node", "move_to"}:
            return None  # Search work only along a confirmed floor-wide direction.
        unavailable = goals | {point for name, _, point in avoided if name == "move_to"}
        # Prefer a walk. Only open a shortcut if the walkable component
        # offers no closer vantage point. A lateral first step is allowed.
        for cells in (passable, passable | barriers):
            seen = unavailable | {start}
            queue = deque([(start, None)])
            best = None
            while queue:
                point, first = queue.popleft()
                for step in neighbors(point):
                    if step in seen or step not in cells:
                        continue
                    seen.add(step)
                    edge = first or step
                    distance = remaining(step)
                    if distance < bound:
                        bound, best = distance, edge
                    queue.append((step, edge))
            if best in blockers:
                return opening_action(blockers[best][0])
            if best:
                return PlannedAction(None, "move_to", {"target": {"map_id": location, "x": best[0], "y": best[1]}})
        return None

    no_alternative = "mine_descent_action_budget" if actions_left <= 0 else _NO_ALTERNATIVE
    available_rewards = [row for row in _rows(mining.get("rewards")) or () if row.get("state") == "available"]
    special = _SPECIAL_REWARDS.get(floor)
    special_rows = [row for row in available_rewards if row.get("kind") == "chest"] if special else []
    claimed = _special_reward_claimed(mining.get("special_reward"), special) if special else None
    candidates = special_rows if special and claimed is not True else available_rewards
    rewards = [replace(_target_action("mine_reward", row, visit),
                       metadata={"reward_approach": row["approach"], "reward_kind": row["kind"]})
               for row in candidates
               if row.get("kind") in {"chest", "coal_bag"} and isinstance(row.get("id"), str) and row["id"]
               and _point(_mapping(row.get("target")), location) is not None
               and _point(_mapping(row.get("approach")), location) is not None]
    if special and (claimed is None or (claimed and special_rows) or (
            not claimed and (len(special_rows) != 1 or special_rows[0].get("native_reward") != special))):
        raise SeasonPaused(_REWARD_UNVERIFIED)
    if action := (select(rewards) or select_compact(rewards)):
        return action
    if candidates and "mine_reward" not in failures:
        if approach := advance("mine_reward", [row for row in candidates if row.get("kind") in {"chest", "coal_bag"}]):
            return approach
    if special and not claimed:
        raise SeasonPaused(_THREAT_ROUTE if threat_persists or isolation_required
                           else failures.get("mine_reward", _REWARD_UNVERIFIED))
    worthwhile_drops, valuable = [], []
    if not depth or coal_drops:
        for row in drops:
            if depth and (row.get("id") not in coal_drops or row.get("item_id") != "(O)382"
                          or _number(row.get("quality")) != 0 or row.get("mine_level") != floor):
                continue
            item, quality, quantity = row.get("item_id"), _number(row.get("quality")), _number(row.get("quantity"))
            if item not in _VALUABLE_DROPS or not _guid(row.get("id")) or quality is None or not quantity:
                continue
            pickup = _target_action("mine_pickup", row, visit)
            space = _purchase_space(inventory, item, quality, 999)
            if space is None or space < quantity:
                if (route := route_for(pickup)) is not None:
                    failures.setdefault("mine_pickup", route_limit(pickup, route) or "mine_descent_inventory_unavailable")
                continue
            worthwhile_drops.append(pickup)
        if action := select(worthwhile_drops):
            return action
    if not depth:
        valuable = [node_action(row) for row in nodes if row.get("id") in ore_ids and (visit, row["id"]) not in tried]
        if action := (select(valuable) or select_compact(valuable)):
            return action
        reason = failures.get("mine_node")
        if ((reason == "mine_descent_hit_budget" and hits_left <= 0)
                or (reason == "mine_descent_stamina_limit" and energy <= 0)
                or (reason is not None and budget <= 0)):
            raise SeasonPaused(reason)
    if floor == limits.finish_floor:
        if isolation_required or (threat_persists and (valuable or rewards or worthwhile_drops)):
            raise SeasonPaused(_THREAT_ROUTE)
        if available_rewards:
            raise SeasonPaused(failures.get("mine_reward", _REWARD_UNVERIFIED))
        if reason := failures.get("mine_pickup") or failures.get("mine_node"):
            raise SeasonPaused(reason)
        if avoided and any(route_target(action.tool, action.arguments) in avoided for action in (*valuable, *worthwhile_drops)):
            raise SeasonPaused(no_alternative)
        return None

    ladders = [_target_action("mine_transition", row, visit, destination_level=floor + 1) for row in transitions
               if row.get("kind") == "ladder_down" and row.get("destination_level") == floor + 1 and row.get("id")]
    if ladders:
        if action := select(ladders):
            return action
        if not threat_persists and not isolation_required:
            def defend(ladder):
                if budget <= 0:
                    raise SeasonPaused(budget_reason)
                protection = _mapping(state.get("mine_survival"))
                previous_defense = protection.get("ladder_defense")
                previous_visit = _mapping(previous_defense).get("visit_id")
                if (not defended_ladder and "mine_survival" in tools and protection.get("enabled") is True
                        and protection.get("clearance_supported") is True
                        and protection.get("ladder_defense_supported") is True
                        and (previous_defense is None or isinstance(previous_visit, str) and previous_visit and previous_visit != visit)):
                    return PlannedAction(None, "mine_survival", {**ladder.arguments, "mode": "defend_ladder"})
                raise SeasonPaused(_LADDER_THREAT)

            proofs = compact_ladder_routes(state)
            compact = [(ladder, proof) for ladder in ladders
                       if route_target(ladder.tool, ladder.arguments) not in avoided
                       and (proof := proofs.get(ladder.arguments["target_id"])) is not None]
            if compact and budget <= 0:
                raise SeasonPaused(budget_reason)
            clear = [(ladder, proof) for ladder, proof in compact if proof["status"] == "clear"]
            if clear:
                if reason := action_limit("mine_transition"):
                    failures.setdefault("mine_transition", reason)
                else:
                    ladder, proof = min(clear, key=lambda pair: (len(pair[1]["path"]), pair[1]["target_id"]))
                    return replace(ladder, arguments={**ladder.arguments, "ladder_route": proof})
            for _, proof in compact:
                if proof["status"] != "clearance" or budget <= 1 or excluded_clearance(proof):
                    continue
                if reason := action_limit("mine_transition"):
                    failures.setdefault("mine_transition", reason)
                    continue
                source = proof["clearance"]
                if source["kind"] == "stone":
                    count, cost = strikes.get(source["target_id"], (0, 0))
                    if "mine_node" in tools and 0 < count <= hits_left and cost <= energy and count < budget:
                        return PlannedAction(None, "mine_node", {
                            "visit_id": visit, "target_id": source["target_id"], "target": source["target"],
                            "max_hits": 1, "ladder_route": proof,
                        })
                elif can_clear_weed:
                    weed = next(row for row in _rows(mining["weeds"]) if row.get("id") == source["target_id"])
                    swings = mine_obstacle_hits("weed", weed.get("remaining_durability"), scythe_damage)
                    if swings is not None and swings < budget:
                        return _target_action("mine_scythe", weed, visit, tool_slot=slot, tool_item_id=tool_id,
                                              ladder_route=proof)
            if reason := failures.get("mine_transition"):
                raise SeasonPaused(reason)
            for ladder, proof in compact:
                if proof["status"] == "threat_blocked":
                    # Defense is registered once. After it yields, use only
                    # an independently walkable adjacent tile, never execute
                    # the diagnostic path through a later group of blockers.
                    previous = _mapping(state["mine_survival"].get("ladder_defense"))
                    bound = all(previous.get(key) == proof[key] for key in ("visit_id", "target_id", "target"))
                    if (stage_targets and defended_ladder and bound and "move_to" in tools and proof["path"]
                            and previous.get("state") in {"ended", "blocked", "cleared"}):
                        step = _point(proof["path"][0], location)
                        if step in passable and step in neighbors(start) and ("move_to", None, step) not in avoided:
                            return PlannedAction(None, "move_to", {"target": proof["path"][0]})
                    if (bound and previous.get("state") in {"blocked", "cleared"}
                            and previous.get("reason") in {None, "ladder_engagement_unreachable"}):
                        prefix = set()
                        for cell in proof["path"]:
                            point = _point(cell, location)
                            if point not in passable:
                                break
                            prefix.add(point)
                        candidates = [action for point, (action, _) in blockers.items()
                                      if action.tool == "mine_node" and _distance(start, point) > 1
                                      and any(near in prefix for near in neighbors(point))]
                        if approach := select(candidates):
                            return approach
                    return defend(ladder)
            for ladder in ladders:
                if route_target(ladder.tool, ladder.arguments) in avoided:
                    continue
                target = _point(ladder.arguments["target"], location)
                if target is None:
                    continue
                # A walkable route with just the threat margin removed proves
                # what stopped the host. It is never an executable route.
                stands = set(neighbors(target)) & (geometry | {start})
                if not compare_route(start, stands, geometry - {target}, {}, energy_budget=0).around:
                    continue
                return defend(ladder)
            if not mining.get("ladder_routes") and "mine_transition" not in failures:
                candidates = [row for row in transitions if row.get("kind") == "ladder_down"
                              and row.get("destination_level") == floor + 1]
                if approach := advance("mine_transition", candidates):
                    return approach
            if weeds - blockers.keys() and any(route_for(ladder, diagnostic_weeds=True) is not None for ladder in ladders):
                raise SeasonPaused("mine_descent_weed_clearance_unavailable")
            if avoided:
                raise SeasonPaused(no_alternative)
            raise SeasonPaused(failures.get("mine_reward") or failures.get("mine_pickup") or "mine_descent_ladder_route_unverified")
    if not nodes and monsters and "move_to" in tools and not threat_persists:
        if approach := _approach_wave(state):
            if budget <= 0:
                raise SeasonPaused(budget_reason)
            return approach
    search_items = _SEARCH_STONES | _VALUABLE_NODES if depth else _SEARCH_STONES
    searchable = [row for row in nodes if row.get("item_id") in search_items
                  and row.get("id") and (visit, row["id"]) not in tried]
    ordinary = [node_action(row) for row in searchable]
    if action := (select(ordinary, search_ladder=depth) or select_compact(ordinary, search_ladder=depth)):
        return action
    if reason := failures.get("mine_reward") or failures.get("mine_pickup") or failures.get("mine_node"):
        raise SeasonPaused(reason)
    if stage_targets and not ladders:
        affordable = [row for row in searchable if (cost := strikes.get(row["id"])) and cost[0] <= 12
                      and not action_limit("mine_node", actions=2, hits=cost[0], stamina=cost[1])]
        if approach := advance("mine_node", affordable):
            return approach
        if monsters:
            live = [row for row in mining["monsters"] if _number(row.get("health"))]
            if approach := advance("move_to", live):
                return approach
    raise SeasonPaused(_THREAT_ROUTE if threat_persists or isolation_required
                       else no_alternative if avoided else "mine_descent_no_verified_route")


def _special_reward_claimed(raw, kind: str) -> bool | None:
    row = _mapping(raw)
    received, consumed = row.get("received"), row.get("chest_consumed")
    if row.get("kind") != kind or type(received) is not bool or type(consumed) is not bool:
        return None
    if kind == "skull_key":
        return received if received or not consumed else None
    stamina = _number(row.get("base_max_stamina"))
    return received if received == consumed and stamina is not None and stamina > 0 else None


def _prove_reward(before: Data, after: Data, args: Data, proof: Data) -> bool:
    def original(frame, status):
        matches = [row for row in _rows(frame["mining"].get("rewards")) or () if row.get("state") == status
                   and row.get("id") == args["target_id"] and row.get("target") == args["target"]]
        return matches[0] if len(matches) == 1 else {}

    outcome = _mapping(proof.get("after"))
    if (proof.get("status") != "succeeded" or proof.get("target") != args["target"]
            or outcome.get("reward_state") != "consumed" or args["visit_id"] != _site(before)[1]):
        return False
    source_row = original(before, "available")
    kind = source_row.get("kind")
    if kind not in {"chest", "coal_bag"} or original(after, "consumed").get("kind") != kind:
        return False
    floor, visit = _site(before)
    if kind == "chest" and (special := _SPECIAL_REWARDS.get(floor)):
        if not _newer(before, after) or (floor, visit) != _site(after):
            return False
        if (source_row.get("native_reward") != special or proof.get("reason") != "mine_reward_collected"
                or outcome.get("native_reward") != special):
            return False
        if any(proof.get(key) != args[key] for key in ("operation_id", "session_id", "control_epoch")):
            return False
        source = _mapping(proof.get("before"))
        for row, state in ((source, "available"), (outcome, "consumed")):
            if (row.get("floor"), row.get("visit_id"), row.get("target_id"), row.get("target"),
                    row.get("reward_kind"), row.get("reward_state")) != (floor, visit, args["target_id"], args["target"], "chest", state):
                return False
        old, new = before["mining"].get("special_reward"), after["mining"].get("special_reward")
        if (source.get("special_reward") != old or outcome.get("special_reward") != new
                or _special_reward_claimed(old, special) is not False or _special_reward_claimed(new, special) is not True
                or not new["chest_consumed"] or outcome.get("picked_up") != [] or _number(outcome.get("inventory_gain")) != 0):
            return False
        return special != "stardrop" or new["base_max_stamina"] == old["base_max_stamina"] + 34
    rows = _rows(outcome.get("picked_up"))
    if not rows or any(not isinstance(row.get("item_id"), str) for row in rows):
        return False
    items = frozenset(row["item_id"] for row in rows)
    received = _totals(rows, items=items)
    old, new = _stock(before, items=items), _stock(after, items=items)
    return bool(received and not old - new and not (received - (new - old)))


def _completed_local_phase(before: Data, frame: Data, *, arrived=False) -> str | None:
    old, watch = (_mapping(state.get("mine_survival")) for state in (before, frame))
    if (old.get("clearance_supported") is not True or watch.get("clearance_supported") is not True
            or "recovered_epoch" not in old or "recovered_epoch" not in watch):
        return None
    anchor = before
    if arrived:
        # Receipt validation binds the actual new visit separately. This
        # comparison concerns only the protection lease and generation.
        anchor = {**before, "map_id": frame["map_id"], "mining": frame["mining"],
                  "player": {**before["player"], "map_id": frame["map_id"]}}
    phase = mine_defense_phase(anchor, frame)
    if phase == "active":
        return phase if watch["recovered_epoch"] == old["recovered_epoch"] else None
    if phase == "calm" and _mapping(watch.get("food")).get("pending") is None and _bag_gains(before, frame) is not None:
        return phase
    return None


def _mine_completion_before_defense(intent: Data, receipt: Data, frame: Data) -> bool:
    before, args, tool = (intent["evidence"][key] for key in ("before", "arguments", "tool"))
    if tool == "mine_transition":
        if mine_ladder_arrived_during_defense(intent, receipt, frame):
            return True
        if (_completed_local_phase(before, frame, arrived=True) != "calm"
                or (receipt.get("status"), receipt.get("reason")) != ("succeeded", "mine_arrived")):
            return False
        floor, visit = _site(before)
        destination = _site(frame)
        source = [row for row in _rows(before["mining"].get("transitions")) or ()
                  if row.get("id") == args["target_id"] and row.get("target") == args["target"]]
        if (args.get("visit_id") != visit or args.get("destination_level") != floor + 1
                or destination[0] != floor + 1 or destination[1] == visit or len(source) != 1
                or source[0].get("kind") != "ladder_down" or source[0].get("destination_level") != floor + 1
                or _point(frame["player"], frame["map_id"]) is None):
            return False
        for key, site, location in (("before", (floor, visit), before["map_id"]), ("after", destination, frame["map_id"])):
            native = _mapping(receipt.get(key))
            if ((native.get("floor"), native.get("visit_id")) != site or native.get("target_id") != args["target_id"]
                    or _point(_mapping(native.get("position")), location) is None):
                return False
    elif _completed_local_phase(before, frame) is None:
        return False
    if (args.get("operation_id") != intent["operation_id"] or args.get("session_id") != before["session_id"]
            or args.get("control_epoch") != before["control_epoch"]
            or any(receipt.get(key) != args[key] for key in ("operation_id", "session_id", "control_epoch", "target"))):
        return False
    if tool == "mine_transition":
        return True
    # The phase above proved the epoch change. Compare the original effect
    # fields under their original epoch without replacing the journaled frame.
    outcome = {**frame, "control_epoch": before["control_epoch"]}
    if tool == "mine_scythe":
        return scythe_proved(before, outcome, args, receipt)
    if tool != "mine_reward" or receipt.get("reason") != "mine_reward_collected":
        return False
    floor, visit = _site(before)
    original = [row for row in _rows(before["mining"].get("rewards")) or ()
                if row.get("id") == args["target_id"] and row.get("target") == args["target"]]
    if len(original) != 1:
        return False
    for key, reward_state in (("before", "available"), ("after", "consumed")):
        native = _mapping(receipt.get(key))
        if ((native.get("floor"), native.get("visit_id"), native.get("target_id"), native.get("target"),
             native.get("reward_state"), native.get("reward_kind"))
                != (floor, visit, args["target_id"], args["target"], reward_state, original[0].get("kind"))):
            return False
    return _prove_reward(before, outcome, args, receipt)


def _ladder_binding(value, args: Data) -> bool:
    proof = _mapping(value)
    return (_number(proof.get("requested_epoch")) == args["control_epoch"]
            and all(proof.get(key) == args[key] for key in ("operation_id", "visit_id", "target_id", "target", "destination_level")))


def _ladder_defense_receipt(args: Data, receipt: Data) -> bool:
    defense = _mapping(_mapping(receipt.get("after")).get("ladder_defense"))
    return ((receipt.get("status"), receipt.get("reason")) == ("succeeded", "mine_ladder_defense_armed")
            and all(receipt.get(key) == args[key] for key in ("operation_id", "session_id", "control_epoch"))
            and _ladder_binding(defense, args) and defense.get("state") == "armed")


def _ladder_defense_phase(before: Data, frame: Data, args: Data) -> str | None:
    opening, watch = (_mapping(row.get("mine_survival")) for row in (before, frame))
    defense = _mapping(watch.get("ladder_defense"))
    floor, visit = _site(before)
    lease, original_lease = (_number(row.get("remaining_ms")) for row in (watch, opening))
    health, minimum = _number(_mapping(frame.get("player")).get("health")), _number(opening.get("min_health"))
    if (_context(before)[:-1] != _context(frame)[:-1] or _site(frame) != (floor, visit) or frame["seq"] <= before["seq"]
            or args["visit_id"] != visit or args["destination_level"] != floor + 1
            or not _ladder_binding(defense, args) or watch.get("ladder_defense_supported") is not True
            or watch.get("enabled") is not True or watch.get("clearance_supported") is not True
            or watch.get("interrupted_operation_id", False) is not None
            or not minimum or minimum != watch.get("min_health") or health is None or health <= minimum
            or not lease or original_lease is None or lease > original_lease
            or watch.get("state") == "retreating"
            or watch.get("reason") in {"combat_stalled_exit_unreachable", "mine_exit_unreachable"}):
        return None
    ladders = [row for row in _rows(_mapping(frame.get("mining")).get("transitions")) or ()
               if row.get("id") == args["target_id"]]
    if (len(ladders) != 1 or ladders[0].get("target") != args["target"]
            or ladders[0].get("kind") != "ladder_down" or ladders[0].get("destination_level") != floor + 1):
        return None
    generation = frame["control_epoch"] - before["control_epoch"]
    calm = (watch.get("state") == "watching" and watch.get("reason") is None
            and _mapping(watch.get("food")).get("pending") is None)
    if generation == 0 or generation == 1:
        if watch.get("recovered_epoch") != opening.get("recovered_epoch"):
            return None
    elif generation != 2 or _number(watch.get("recovered_epoch")) != frame["control_epoch"]:
        return None
    if not (calm if generation != 1 else watch.get("state") in _DEFENSE_STATES):
        return None
    if defense.get("state") in {"blocked", "ended"}:
        if (defense.get("state") == "blocked" and defense.get("reason") == "ladder_engagement_unreachable"
                and generation in (1, 2)):
            route = compact_ladder_routes(before).get(args["target_id"])
            position = _point(frame["player"], frame["map_id"])
            if (route and route["status"] == "threat_blocked" and position is not None
                    and position in [_point(tile, frame["map_id"]) for tile in route["path"]]):
                if not calm:
                    return "waiting"
                event = _mapping(_mapping(frame.get("social")).get("event_state"))
                if (frame.get("menu") is None and not frame.get("menu_state")
                        and event.get("active") is False and event.get("controllable") is True):
                    return "staged"
        return "blocked"
    if calm and defense.get("state") == "cleared":
        event = _mapping(_mapping(frame.get("social")).get("event_state"))
        if (frame.get("menu") is None and not frame.get("menu_state")
                and event.get("active") is False and event.get("controllable") is True):
            return "cleared"
        return None
    if defense.get("state") in {"armed", "engaging", "cleared"}:
        return "waiting"
    return None


def _claimed_pickups(receipt: Data) -> Counter | None:
    rows = _rows(_mapping(receipt.get("after")).get("picked_up", []))
    if rows is None:
        return None
    items = frozenset(row["item_id"] for row in rows if isinstance(row.get("item_id"), str))
    return _totals(rows, items=items)


def _settlement_extras(intent: Data, receipt: Data, after: Data) -> list[Data]:
    """Check the full backpack before committing and on replay, even for movement."""
    details = intent["evidence"]
    before, tool = details["before"], details["tool"]
    gains = _bag_gains(before, after, pending_serving=True)
    if gains is None:
        # Older read-only food configurations omit the consumption log. They
        # cannot explain any change to a stack, including a single debit.
        old, new = (_mapping(_mapping(frame.get("mine_survival")).get("food")) for frame in (before, after))
        if (old != new or "consumption" in old or old.get("pending") is not None
                or _backpack(before) is None or before["inventory"] != after.get("inventory")):
            raise SeasonPaused("mine_materials_gain_unverified")
        gains = Counter()
    if tool == "mine_reward" and receipt.get("status") != "unknown" and not _prove_reward(before, after, details["arguments"], receipt):
        raise SeasonPaused(_REWARD_UNVERIFIED)
    claimed = _claimed_pickups(receipt) if tool in {"mine_node", "mine_pickup", "mine_reward"} else Counter()
    if claimed is None or claimed - gains:
        raise SeasonPaused("mine_materials_gain_unverified")
    return [{"item_id": item, "quality": quality, "quantity": qty}
            for (item, quality), qty in sorted((gains - claimed).items())]


def _ledger(state: Data, records: list[Data], terms: Data):
    if records and records[0]["evidence"].get("objective", "ore") != terms["limits"]["objective"]:
        raise SeasonPaused(_OBJECTIVE_CHANGED)
    settings = terms["limits"]
    shell = settings.get("shell_pickaxe")
    if records and records[0]["evidence"].get("shell_pickaxe") != shell:
        raise SeasonPaused("mine_descent_limits_changed")
    used_shell_hits = journal_shell_pickaxe_hits(state, records, shell)
    site = _site(state)
    expected = None
    tried = set()
    actions = hits = 0
    defended_ladder = False
    failed_routes: Counter[RouteTarget] = Counter()
    open_tiles: set[Point] = set()
    lowest: dict[tuple[str, str], int] = {}
    latest_seq = -1
    scope = _context(state)[:-1]

    # Replay only this visit. Coordinates can oscillate without changing the
    # lowest observed HP/durability or opening any new ground.
    def note_progress(frame, *, strike=False, prior_plane=None):
        nonlocal latest_seq
        seq = _number(frame.get("seq"))
        if (_site(frame) != site or _context(frame)[:-1] != scope or seq is None or seq <= latest_seq):
            return False
        latest_seq = seq
        plane = route_plane(frame) or {}
        newly_open = {point for point, (walkable, _) in plane.items() if walkable is True} - open_tiles
        open_tiles.update(newly_open)
        progressed = bool(newly_open if prior_plane is None else newly_open.intersection(prior_plane))
        mining = _mapping(frame.get("mining"))
        for collection, field in (("monsters", "health"), ("nodes", "remaining_durability"), ("weeds", "remaining_durability")):
            for row in _rows(mining.get(collection)) or ():
                identity, value = row.get("id"), _number(row.get(field))
                if not isinstance(identity, str) or not identity or value is None or value < 0:
                    continue
                key = collection, identity
                previous = lowest.get(key, value)
                progressed |= value < previous
                lowest[key] = min(previous, value)
        if progressed:
            failed_routes.clear()
        elif strike:
            # Strikes can change clearance even when the sampled plane has no
            # corresponding tile. Preserve avoidance of unrelated loose drops.
            for target in list(failed_routes):
                if target[0] != "mine_pickup":
                    del failed_routes[target]
        return progressed

    def note_failure(before, after, tool, args, *, compact=False):
        if _site(before) != site:
            return
        # Moving into a new observation window is not itself an open route.
        prior_plane = (route_plane(before) or {}) if compact else None
        if not note_progress(after, prior_plane=prior_plane):
            failed_routes[route_target(tool, args)] += 1
    interruption_threats: set[Point] = set()
    receipts = {row["operation_id"]: row["evidence"].get("receipt") for row in records if row["status"] == "receipt"}
    settled = {row["operation_id"]: row["evidence"] for row in records if row["status"] in COMPLETED_ACTION_STATUSES}
    interruptions = {row["operation_id"]: row["evidence"] for row in records if row["status"] == "deferred"
                     and row["evidence"].get("reason") in {
                         _NO_HIT, _NO_SWING, _NO_DESCENT, _INTERRUPTED_BROKEN, _INTERRUPTED_DAMAGED, _STALE_REJECTED,
                         ROUTE_REJECTED, _SCYTHE_CLEARED,
                     }}
    for intent in records:
        if intent["status"] != "intent" or _MARKER not in intent["metadata"]:
            continue
        operation = intent["operation_id"]
        proof, outcome = _mapping(receipts.get(operation)), settled.get(operation, {})
        after = outcome.get("after")
        saved = _mapping(intent["metadata"][_MARKER])
        if {**saved, "limits": {"objective": "ore", **_mapping(saved.get("limits"))}} != terms:
            raise SeasonPaused("mine_descent_limits_changed")
        tool, args, before = (intent["evidence"][key] for key in ("tool", "arguments", "before"))
        origin = _site(before)
        if (origin != expected if expected is not None else origin[0] != terms["limits"]["start_floor"]):
            raise SeasonPaused("mine_descent_evidence_mismatch")
        if origin == site:
            note_progress(before)
        if tool == "mine_survival" and args.get("mode") == "defend_ladder":
            phase = "staged" if outcome.get("verified_by") == "ladder_staged" else "cleared"
            if (after is None or not _ladder_defense_receipt(args, proof)
                    or _ladder_defense_phase(before, after, args) != phase or _bag_gains(before, after) is None):
                raise SeasonPaused(_LADDER_DEFENSE)
            note_progress(after)
            defended_ladder |= origin == site
            actions += 1
            expected = origin
            continue
        resolution = interruptions.get(operation, {})
        if proof.get("reason") == _ENGAGEMENT_REVOKED and "engagement_route" in args:
            sample = resolution.get("revocation_observed")
            recovered = resolution.get("after")
            stable = resolution.get("same_epoch_route_sample")
            if (resolution.get("reason") != _NO_HIT or not isinstance(sample, dict) or not isinstance(recovered, dict)
                    or not engagement_revocation_proved(intent, proof, sample, records)):
                raise SeasonPaused("mine_descent_engagement_strike_unverified")
            if stable is not None:
                if (not isinstance(stable, dict)
                        or not engagement_revocation_same_epoch(intent, proof, sample, stable, recovered, records)):
                    raise SeasonPaused("mine_descent_engagement_strike_unverified")
                if origin == site:
                    note_progress(recovered, prior_plane=route_plane(before) or {})
                    failed_routes[route_target(tool, args)] += 1
            elif _completed_local_phase(before if sample["control_epoch"] != before["control_epoch"] else sample, recovered) != "calm":
                raise SeasonPaused("mine_descent_engagement_strike_unverified")
            else:
                note_failure(before, recovered, tool, args)
            if stable is None and origin == site:
                stopped = _point(sample["player"], state["map_id"])
                actor = args["engagement_route"]["monster_id"]
                if any(row.get("id") == actor and _number(row.get("health"))
                       and ((point := _monster_point(_mapping(row.get("target")), state["map_id"])) is None
                            or _near_threat(stopped, point))
                       for row in _rows(recovered["mining"].get("monsters")) or ()):
                    failed_routes[route_target(tool, args)] = 2
            actions += 1
            expected = origin
            continue
        if resolution.get("reason") == ROUTE_REJECTED:
            compact = proof.get("reason") in COMPACT_NODE_REJECTIONS
            if compact:
                verified = compact_node_rejection(intent, proof, resolution["after"], records)
                if verified is None or resolution.get("independent_inventory_gains") != verified["independent_inventory_gains"]:
                    raise SeasonPaused("effect_unverified")
            elif not unreachable_proved(intent, proof, resolution["after"]):
                raise SeasonPaused("effect_unverified")
            note_failure(before, resolution["after"], tool, args, compact=compact)
            actions += 1
            expected = origin
            continue
        if proof.get("reason") == "stale_control":
            resolution = interruptions.get(operation, {})
            if (resolution.get("reason") != _STALE_REJECTED
                    or not mine_node_stale_rejected(intent, proof, resolution["after"])):
                raise SeasonPaused("effect_unverified")
            actions += 1
            expected = origin
            continue
        if tool == "move_to":
            if (after is None or not _wave_step_verified(intent, proof, after, records)
                    or _settlement_extras(intent, proof, after) != outcome.get("non_action_inventory_gains", [])):
                raise SeasonPaused(_CLEARANCE_UNVERIFIED)
            actions += 1
            expected = origin
            continue
        if proof.get("reason") == _INTERRUPTED and tool != "mine_reward":
            resolution = interruptions.get(operation)
            if tool == "mine_transition":
                samples = mine_interrupt_observations(records, operation)
                if (resolution is None or resolution.get("reason") != _NO_DESCENT
                        or mine_ladder_recovery(intent, proof, resolution["after"], samples) != "recovered"):
                    raise SeasonPaused(_TRANSITION_UNVERIFIED)
                note_failure(before, resolution["after"], tool, args)
                interruption_threats |= _interruption_threat_positions(state, proof, resolution["after"], args["target"],
                                                                       approach_from=before)
                actions += 1
                expected = origin
                continue
            if tool == "mine_scythe":
                samples = mine_interrupt_observations(records, operation)
                if resolution is None:
                    raise SeasonPaused(_SCYTHE_UNVERIFIED)
                resumed = resolution["after"]
                verified = mine_interrupted_scythe(intent, proof, resumed, samples)
                if any(resolution.get(key) != value for key, value in verified.items()):
                    raise SeasonPaused(_SCYTHE_UNVERIFIED)
                if verified["reason"] == _NO_SWING:
                    note_failure(before, resumed, tool, args)
                    interruption_threats |= _interruption_threat_positions(state, proof, resumed, args["target"],
                                                                           approach_from=before)
                elif origin == site:
                    note_progress(resumed, strike=True)
                actions += 1
                expected = origin
                continue
            if tool != "mine_node" or resolution is None:
                raise SeasonPaused(_INTERRUPTED)
            resumed = resolution["after"]
            samples = mine_interrupt_observations(records, operation)
            verified = mine_interrupted_node(intent, proof, resumed, samples)
            if any(resolution.get(key, [] if key == "pickup_batches" else None) != value for key, value in verified.items()):
                raise SeasonPaused(_INTERRUPTED_UNVERIFIED)
            hits += verified.get("hits", 0)
            if verified["reason"] == _NO_HIT:
                note_failure(before, resumed, tool, args)
            elif origin == site:
                note_progress(resumed, strike=True)
            if verified["reason"] == _INTERRUPTED_BROKEN:
                tried.add((origin[1], args["target_id"]))
            else:
                interruption_threats |= _interruption_threat_positions(
                    state, proof, resumed, args["target"], approach_from=before if verified["reason"] == _INTERRUPTED_DAMAGED else None,
                )
            actions += 1
            expected = origin
            continue
        if after is None or not proof:
            raise SeasonPaused("mine_descent_operation_unverified")
        extras = _settlement_extras(intent, proof, after)
        if outcome.get("non_action_inventory_gains", extras) != extras:
            raise SeasonPaused("mine_materials_gain_unverified")
        destination = _site(after)
        defense = outcome.get("defense_observed")
        if "engagement_route" in args:
            if outcome.get("verified_by") != _ENGAGEMENT_STRIKE:
                raise SeasonPaused("mine_descent_engagement_strike_unverified")
            hits += engagement_strike_proved(intent, proof, after, records)
            if proof.get("status") == "succeeded":
                tried.add((origin[1], args["target_id"]))
        elif tool == "mine_node" and (clearance_marker := _compact_strike_marker(args)):
            if outcome.get("verified_by") != clearance_marker:
                raise SeasonPaused("mine_descent_clearance_unverified")
            hits += compact_clearance_strike_proved(intent, proof, after)
            if proof.get("status") == "succeeded":
                tried.add((origin[1], args["target_id"]))
        elif defense is not None or outcome.get("verified_by") == "native_stamina_food":
            if tool != "mine_node" or defense is not None and not isinstance(defense, dict):
                raise SeasonPaused(_DEFENSE_UNVERIFIED)
            hits += mine_node_after_defense(
                intent, proof, after, defense, pickup_samples=outcome.get("defense_pickup_samples", ()),
            )
            tried.add((origin[1], args["target_id"]))
        elif tool == "mine_reward" and proof.get("status") == "unknown":
            remaining = mine_coal_recovery(intent, proof, after, mine_interrupt_observations(records, operation))
            if remaining is None or remaining != outcome.get("remaining_coal_drops"):
                raise SeasonPaused(_REWARD_UNVERIFIED)
        elif outcome.get("verified_by") == _ARRIVAL_BEFORE_DEFENSE:
            if not _mine_completion_before_defense(intent, proof, after):
                raise SeasonPaused("mine_descent_landing_unverified")
        elif outcome.get("verified_by") == _COMPLETED_BEFORE_DEFENSE:
            if not _mine_completion_before_defense(intent, proof, after):
                raise SeasonPaused(_CLEARANCE_UNVERIFIED)
        elif not _newer(before, after) or any(proof.get(key) != args[key] for key in ("operation_id", "session_id", "control_epoch")):
            raise SeasonPaused("mine_descent_evidence_mismatch")
        elif tool == "mine_transition":
            landed = _mapping(proof.get("after"))
            if (proof.get("status") != "succeeded" or proof.get("reason") != "mine_arrived" or proof.get("target") != args["target"]
                    or destination[0] != origin[0] + 1 or destination[0] != args.get("destination_level")
                    or destination != (landed.get("floor"), landed.get("visit_id")) or destination[1] == origin[1]):
                raise SeasonPaused("mine_descent_landing_unverified")
        elif origin != destination:
            raise SeasonPaused("mine_descent_visit_changed")
        elif tool in {"mine_node", "mine_pickup"}:
            verified = mine_pickup_accounting(intent, proof, after)
            if (outcome.get("verified_by") == "mine_pickup_accounting"
                    and any(outcome.get(key) != value for key, value in verified.items())):
                raise SeasonPaused("mine_materials_gain_unverified")
            if tool == "mine_node":
                hits += proof["after"]["hits"]
            if tool == "mine_node" and proof.get("status") == "succeeded":
                tried.add((origin[1], args["target_id"]))
        elif tool == "mine_scythe":
            if not scythe_proved(before, after, args, proof):
                raise SeasonPaused("mine_descent_clearance_unverified")
        elif tool != "mine_reward":
            raise SeasonPaused("mine_descent_reward_unverified")
        if origin == site and destination == site:
            note_progress(after, strike=tool in {"mine_node", "mine_scythe"})
        actions += 1
        expected = destination
    if (site != expected if expected is not None else site[0] != terms["limits"]["start_floor"]):
        raise SeasonPaused("mine_descent_visit_changed")
    if shell is not None and hits > settings["max_hits"] - shell["max_hits"]:
        raise SeasonPaused(SHELL_PICKAXE_UNVERIFIED)
    note_progress(state)
    avoided = {target for target, failures in failed_routes.items() if failures >= 2}
    return actions, hits + used_shell_hits, tried, interruption_threats, avoided, defended_ladder


def _retained_clearance_marker(frame: Data, records: list[Data], terms: Data) -> str | None:
    """Check whether a settled native interruption followed a verified descent."""
    marker = retained_interruption_chain(frame, records)
    if marker is None:
        return None
    # Replay the original cancellation and every effect, including the ladder
    # receipts that link its visit to the current one.
    _ledger(frame, records, terms)
    return marker


def make_mine_descent_policy(
    call_tool: CallTool, limits: MineDescentLimits, *, tools: frozenset[str] = frozenset(_VISIT_TOOLS),
) -> tuple[Decide, CallTool]:
    """Supply these callbacks to MineDescentLoop, retaining its journal across restarts."""
    if (not 1 <= limits.start_floor <= limits.finish_floor <= 120 or _clock_minutes(limits.finish_by) is None
            or not 1 <= limits.max_actions <= _MAX_DESCENT_ACTIONS
            or limits.max_hits < 0 or limits.min_health < 1 or limits.stamina_reserve < 0
            or limits.objective not in ("ore", "depth")):
        raise ValueError("invalid mine descent limits")
    terms = {"limits": limits.document()}
    shell = terms["limits"].get("shell_pickaxe")
    if shell is not None and (not valid_shell_pickaxe(shell) or shell["max_hits"] > limits.max_hits
                              or shell["stamina_reserve"] < limits.stamina_reserve):
        raise ValueError("invalid mine shell pickaxe limits")
    planned = latest = shell_frame = None
    live = False
    capabilities = {}

    def propose(state: Data, records: list[Data]) -> PlannedAction | None:
        if live:
            survival = _mapping(state.get("mine_survival"))
            if survival.get("enabled") is not True:
                raise SeasonPaused("mine_survival_required")
            if (_number(survival.get("remaining_ms")) or 0) < 26_000:
                raise SeasonPaused("mine_survival_lease_short")
            if (_number(survival.get("min_health")) or 0) < limits.min_health:
                raise SeasonPaused("mine_survival_threshold_unverified")
            if _rows(_mapping(state.get("mining")).get("rewards")) is None:
                raise SeasonPaused("mine_descent_reward_capability_unavailable")
        usable = frozenset(tool for tool in tools if capabilities.get(tool, "available") == "available")
        actions, hits, tried, interruption_threats, avoided, defended_ladder = _ledger(state, records, terms)
        reserved = shell["max_hits"] - _mapping(state["mine_survival"]["shell_pickaxe"])["hits_used"] if shell else 0
        chosen = _choose(state, limits, usable, actions_left=limits.max_actions - actions,
                       hits_left=limits.max_hits - hits - reserved, tried=tried, interruption_threats=interruption_threats,
                       avoided=avoided, defended_ladder=defended_ladder,
                       coal_drops=frozenset(guid for row in records if row["status"] == "observed"
                                            and row["evidence"].get("verified_by") == "mine_coal_opened"
                                            and _site(row["evidence"]["after"]) == _site(state)
                                            for guid in row["evidence"]["remaining_coal_drops"]),
                       settled_interruption=settled_engagement_interruption(state, records))
        if chosen and chosen.tool == "move_to":
            # A moving group must not lead us back over the same cells.
            target = _point(chosen.arguments["target"], state["map_id"])
            for row in reversed(records):
                if row["status"] != "intent" or row["metadata"].get("mine_wave") != chosen.metadata["mine_wave"]:
                    continue
                old = row["evidence"]["before"]
                if _site(old) == _site(state) and _point(old["player"], old["map_id"]) == target:
                    raise SeasonPaused("mine_descent_no_progress")
        return chosen

    async def decide(state, _plan, records, _read):
        nonlocal planned
        planned = None
        action = propose(state, records)
        if action is None:
            return None
        planned = (state, list(records), action, None)
        return replace(action, metadata={**action.metadata, _MARKER: terms})

    async def wait_for_artifact(response, args):
        # A mine pickup can suspend movement for a native animation and a
        # bound dialogue. The bridge owns that UI. Do not plan through it.
        previous = None
        for _ in range(36):
            payload = response if isinstance(response, dict) else response.structuredContent
            frame = _mapping(_mapping(payload).get("observation"))
            watch = _mapping(frame.get("mine_survival"))
            if previous is not None:
                if (not _newer(previous, frame) or _site(previous) != _site(frame)
                        or watch.get("enabled") is not True
                        or not 0 < (_number(watch.get("remaining_ms")) or 0) <= previous["mine_survival"]["remaining_ms"]):
                    raise SeasonPaused("mine_descent_control_unverified")
            if watch.get("artifact_prompt") is not True or watch.get("state") != "watching":
                return response
            if watch.get("enabled") is not True or not _number(watch.get("remaining_ms")):
                break
            previous = frame
            await asyncio.sleep(0.2)
            response = await call_tool("observe", args)
        raise SeasonPaused("mine_descent_artifact_timeout")

    async def call(tool, args):
        nonlocal planned, latest, live, capabilities, shell_frame
        if tool != "observe":
            if planned is None:
                raise SeasonPaused("mine_descent_action_unplanned")
            before, _, action, checked = planned
            planned = None
            if (latest is None or latest is not checked or not _newer(before, latest) or tool != action.tool
                    or any(args.get(key) != value for key, value in action.arguments.items())):
                raise SeasonPaused(_PREFLIGHT_CHANGED)
        try:
            response = await call_tool(tool, args)
            if tool == "observe":
                response = await wait_for_artifact(response, args)
        except (SeasonPaused, *TRANSPORT_ERRORS):
            planned = None
            raise
        if tool == "observe":
            payload = response if isinstance(response, dict) else response.structuredContent
            latest = payload.get("observation") if isinstance(payload, dict) and payload.get("ok") is True else None
            if not isinstance(latest, dict):
                planned = None
            if isinstance(payload, dict) and payload.get("ok") is True and not isinstance(latest, dict):
                raise SeasonPaused("observation_incomplete")
            if latest is not None:
                shell_pickaxe_hits(latest, shell, shell_frame)
                if shell is not None:
                    shell_frame = latest
                live = payload.get("backend") == "live"
                capabilities = _mapping(_mapping(payload.get("capabilities")).get("commands"))
                if planned is not None:
                    before, records, action, _ = planned
                    planned = None
                    if _newer(before, latest):
                        try:
                            candidate = propose(latest, records)
                        except _LocalMineReplan as error:
                            raise _LocalMineReplan(str(error), before=before, observed=latest) from error
                        if candidate != action:
                            route_bound = "isolated_route" in action.arguments or "engagement_route" in action.arguments
                            if route_bound:
                                raise SeasonPaused(_THREAT_ROUTE)
                            raise _LocalMineReplan(_PREFLIGHT_CHANGED, before=before, observed=latest)
                        planned = (before, records, action, latest)
        return response

    def retained_clearance_marker(frame, records):
        return _retained_clearance_marker(frame, records, terms)

    return _DescentDecision(decide, limits.objective, shell, propose, retained_clearance_marker), call


class MineDescentLoop(SeasonLoop):
    """Verify native mine outcomes without changing common SeasonLoop behavior."""

    def _append(self, records, state, status, **fields):
        if status == "started" and isinstance(self.decide, _DescentDecision):
            fields["objective"] = self.decide.objective
            if self.decide.shell_pickaxe is not None:
                fields["shell_pickaxe"] = self.decide.shell_pickaxe
        intent = fields.get("intent")
        if status in COMPLETED_ACTION_STATUSES and intent and _MARKER in intent["metadata"]:
            receipt = next((row["evidence"]["receipt"] for row in reversed(records)
                            if row["status"] == "receipt" and row["operation_id"] == intent["operation_id"]), None)
            if not receipt:
                raise SeasonPaused("mine_descent_operation_unverified")
            extras = _settlement_extras(intent, receipt, fields["after"])
            if extras and fields.get("verified_by") != "mine_pickup_accounting":
                fields["non_action_inventory_gains"] = extras
        return super()._append(records, state, status, **fields)

    async def _observe(self, targets=None):
        checkpoint = getattr(self, "_descent_replan_frame", None)
        try:
            if checkpoint is None:
                frame = await super()._observe(targets)
            else:
                remaining = self._descent_replan_deadline - monotonic()
                if remaining <= 0:
                    raise SeasonPaused("mine_descent_no_progress")
                async with asyncio.timeout(remaining):
                    frame = await super()._observe(targets)
        except TimeoutError:
            if checkpoint is None:
                raise
            raise SeasonPaused("mine_descent_no_progress") from None
        except _LocalMineReplan as error:
            if error.before is not None and error.observed is not None:
                if checkpoint is not None:
                    self._advance_replan_frame(checkpoint, error.observed)
                self._descent_local_veto = (str(error), error.before, error.observed)
            raise
        if checkpoint is not None:
            self._advance_replan_frame(checkpoint, frame)
        if getattr(self, "_descent_run_active", False):
            self._descent_latest_frame = frame
        return frame

    async def _call(self, tool, args):
        if tool in _VISIT_TOOLS:
            # The common loop has just recorded an intent. Later frames
            # belong to its native receipt/recovery path, not a read-only retry.
            self._descent_replan_frame = None
        return await super()._call(tool, args)

    def _advance_replan_frame(self, before, current):
        self._check_replan_frame(before, current)
        now = monotonic()
        if now >= self._descent_replan_deadline:
            raise SeasonPaused("mine_descent_no_progress")
        self._descent_replan_frame = current
        self._descent_replan_deadline = min(
            self._descent_replan_deadline, now + current["mine_survival"]["remaining_ms"] / 1000,
        )

    def _check_replan_frame(self, before, current):
        if before is not current:
            self._guard(before, current)
        old, new = (_mapping(frame.get("mine_survival")) for frame in (before, current))
        food_before, food_after = (_mapping(watch.get("food")) for watch in (old, new))
        lease = _number(new.get("remaining_ms"))
        if (_site(before) != _site(current) or before.get("map_id") != current.get("map_id")
                or not lease or lease > (_number(old.get("remaining_ms")) or 0)
                or any(watch.get("enabled") is not True or watch.get("state") != "watching" for watch in (old, new))
                or any(old.get(key) != new.get(key) for key in ("min_health", "clearance_supported", "reason",
                    "interrupted_operation_id", "recovered_epoch", "shell_pickaxe", "ladder_defense"))
                or any(food.get("pending") is not None for food in (food_before, food_after))
                or any(food_before.get(key) != food_after.get(key) for key in
                       ("food_allowlist", "food_stamina_threshold", "consumption"))):
            raise SeasonPaused("mine_descent_local_replan_changed")
        for frame in (before, current):
            event = _mapping(_mapping(frame.get("social")).get("event_state"))
            if (frame.get("menu") is not None or frame.get("menu_state")
                    or event.get("active") is not False or event.get("controllable") is not True):
                raise SeasonPaused("mine_descent_control_unverified")
        stock = _backpack(before)
        resources = tuple(before["player"].get(key) for key in ("health", "energy"))
        if (stock is None or stock != _backpack(current)
                or before.get("wallet") != current.get("wallet")
                or any(type(value) not in (int, float) or not isfinite(value) for value in resources)
                or resources != tuple(current["player"].get(key) for key in ("health", "energy"))):
            raise SeasonPaused("mine_descent_local_replan_changed")

    @staticmethod
    def _paused_food_frame(records):
        for row in reversed(records):
            if row["status"] != "paused" or row["operation_id"] is not None:
                break
            evidence = row["evidence"]
            if evidence.get("reason") in {_FOOD_PENDING, _STAMINA_FOOD_WAIT}:
                return evidence.get("observed")
        return None

    async def run(self, goals, *, resume_control=False):
        records = self.records()
        decision = self.decide
        if (records and isinstance(decision, _DescentDecision) and records[0]["run_id"] == self.run_id
                and records[0]["mode"] == self.mode
                and records[0]["evidence"].get("objective", "ore") != decision.objective):
            return {"status": "paused", "reason": _OBJECTIVE_CHANGED, "game_date": None, "operation_id": None}

        # SeasonLoop limits each segment to 192 rounds. Share the same ceiling
        # across the segments that one invocation starts after verified recovery.
        if getattr(self, "_descent_run_active", False):
            return {"status": "paused", "reason": "journal_changed", "game_date": None, "operation_id": None}
        rounds_left = _DESCENT_ROUNDS

        async def bounded(state, plan, entries, read):
            nonlocal rounds_left
            if rounds_left == 0:
                raise SeasonPaused("action_limit")
            rounds_left -= 1
            try:
                action = await decision(state, plan, entries, read)
                if action is None and self._descent_replan_frame is not None and isinstance(decision, _DescentDecision):
                    confirmation = await self._observe()
                    state = confirmation
                    if decision.preview(confirmation, entries) is not None:
                        raise _LocalMineReplan(_PREFLIGHT_CHANGED)
                return action
            except _LocalMineReplan as error:
                self._descent_local_veto = (str(error), state, state)
                raise

        self._descent_run_active = True
        self._descent_latest_frame = None
        self._descent_replan_frame = None
        self._descent_local_veto = None
        self.decide = replace(decision, callback=bounded) if isinstance(decision, _DescentDecision) else bounded
        try:
            # Reuse the connection only during this guarded run. Each append commits independently.
            with self._connection() as self._journal_db:
                return await self._run_local_events(goals, records, resume_control=resume_control)
        finally:
            self._journal_db = None
            self.decide = decision
            self._descent_run_active = False
            self._descent_latest_frame = None
            self._descent_replan_frame = None
            self._descent_local_veto = None

    async def _run_local_events(self, goals, records, *, resume_control):
        observed_visit = None
        route_replanned = None
        combat = _ClearanceProgress()
        stalled = False
        completed_actions = sum(row["status"] in COMPLETED_ACTION_STATUSES and row["operation_id"] is not None
                                for row in records)
        for _ in range(_DESCENT_ROUNDS):
            food_wait = resume_control and self._paused_food_frame(records) is not None
            result = await self._run_with_read_retries(goals, resume_control=resume_control and not food_wait)
            resume_control = False  # Only the caller can authorize the initial takeover.
            if result["status"] == "completed":
                final = next(row["evidence"]["after"] for row in reversed(self.records()) if row["status"] == "completed")
                mining = _mapping(final.get("mining"))
                if (special := _SPECIAL_REWARDS.get(mining.get("floor"))) and (
                        _special_reward_claimed(mining.get("special_reward"), special) is not True):
                    return {**result, "status": "paused", "reason": _REWARD_UNVERIFIED}
                return result
            if self._descent_replan_frame is not None:
                return result  # A read-only retry cannot authorize a control/defense recovery.
            reason = result.get("reason")
            if reason not in _ROUTE_WAIT_REASONS | _ROUTE_PROOF_MISSING | {
                _INTERRUPTED, _FOOD_PENDING, _STAMINA_FOOD_WAIT, "control_changed",
            }:
                return result
            records = self.records()
            if not records or records[-1]["status"] != "paused" or records[-1]["evidence"].get("reason") != reason:
                return result
            checkpoint = next((row for row in reversed(records) if row["status"] != "paused"), {})
            if checkpoint.get("status") in {"intent", "receipt"}:
                return result
            if (operation := result.get("operation_id")) is not None:
                # The first fresh read after settling a reopened intent may
                # fail while SeasonLoop still carries that intent in its result.
                settled = checkpoint["status"] in COMPLETED_ACTION_STATUSES or (
                    checkpoint["status"] == "deferred" and checkpoint["evidence"].get("reason") in {
                        _NO_DESCENT, _NO_HIT, _NO_SWING, _INTERRUPTED_DAMAGED, _INTERRUPTED_BROKEN, _STALE_REJECTED,
                        ROUTE_REJECTED, _SCYTHE_CLEARED,
                    }
                )
                if (records[-1]["operation_id"] != operation or checkpoint["operation_id"] != operation
                        or not settled or not checkpoint["evidence"].get("after")):
                    return result
                result = {**result, "operation_id": None}
            before = records[-1]["evidence"].get("observed")
            first_read = None
            try:
                if reason == "control_changed":
                    observed = before
                    before = await self._idle_event_frame(records, before)
                    if before is not None and before == self._completed_event_anchor(records):
                        first_read = observed
                protection = _mapping(_mapping(before).get("mine_survival"))
                if protection.get("clearance_supported") is not True or protection.get("enabled") is not True:
                    return result
                visit = _site(before)
                completed = sum(row["status"] in COMPLETED_ACTION_STATUSES and row["operation_id"] is not None
                                for row in records)
                mining = _mapping(before.get("mining"))
                decision = self.decide
                modern_route = (isinstance(decision, _DescentDecision)
                                and bool(_number(protection.get("min_health")))
                                and any(key in mining for key in ("engagement_node_routes", "ladder_routes", "target_routes"))
                                and reason in _ROUTE_WAIT_REASONS | _ROUTE_PROOF_MISSING)
                if reason in _ROUTE_PROOF_MISSING and not modern_route:
                    return result
                if (observed_visit == visit and protection.get("state") == "watching"
                        and reason in _ROUTE_WAIT_REASONS | _ROUTE_PROOF_MISSING
                        and (not modern_route or route_replanned == (visit, completed))):
                    # A second route veto alone does not witness a new local event.
                    return result
                if reason == "control_changed" and protection.get("state") in _DEFENSE_STATES:
                    if not any(row["evidence"].get("reason") == _IDLE_EVENT_SAMPLE
                               and row["evidence"].get("observed") == before for row in reversed(records)):
                        self._append(records, before, "paused", reason=_IDLE_EVENT_SAMPLE, observed=before)
                food = _mapping(protection.get("food"))
                servings = _rows(food.get("consumption")) or ()
                trigger = _mapping(food.get("pending")).get("trigger")
                stamina_wait = (
                    reason == _STAMINA_FOOD_WAIT or trigger == "stamina"
                    or (reason == "control_changed" and not trigger and protection.get("state") == "watching"
                        and stamina_food_threshold(food) is not None)
                    or (food.get("pending") is None and protection.get("reason") == "mine_survival_food"
                        and bool(servings) and servings[-1].get("trigger") == "stamina")
                )
                def record_wave(frame):
                    self._append(records, frame, "paused", reason=_COMBAT_WAVE_SAMPLE, observed=frame)

                def preview_route(frame):
                    try:
                        action = decision.preview(frame, records)
                    except SeasonPaused as error:
                        if str(error) in _ROUTE_WAIT_REASONS | _ROUTE_PROOF_MISSING:
                            return None
                        raise
                    if action is not None and action.tool == "mine_survival":
                        route = compact_ladder_routes(frame).get(action.arguments.get("target_id"))
                        if not route or route["status"] != "threat_blocked":
                            return None
                    return action

                retained_marker = (decision.retained_clearance_marker(before, records)
                                   if modern_route and protection.get("interrupted_operation_id") else None)
                current = await self._wait_for_local_clearance(
                    before, after_threat_pause=reason == _THREAT_ROUTE, stamina_wait=stamina_wait,
                    record_wave=record_wave, records=records, first_read=first_read,
                    preview_route=preview_route if modern_route else None,
                    retained_marker=retained_marker,
                )
                if current is None:
                    return result if reason in _ROUTE_PROOF_MISSING else {**result, "reason": _CLEARANCE_TIMEOUT}

                if visit != observed_visit:
                    observed_visit, combat, stalled = visit, _ClearanceProgress(), False
                combat.observe(before, before, controlled=False)
                damage = combat.observe(before, current, controlled=True)
                after_food = _mapping(current["mine_survival"].get("food"))
                fresh_route = modern_route and current["control_epoch"] == before["control_epoch"]
                if fresh_route:
                    route_replanned = (visit, completed)
                progressed = (damage or fresh_route or len(_rows(after_food.get("consumption")) or ()) > len(servings)
                              or completed > completed_actions)
                if stalled and not progressed:
                    self._append(records, current, "paused", reason="mine_descent_no_progress", observed=current)
                    return {**result, "reason": "mine_descent_no_progress"}
                stalled, completed_actions = not progressed, completed
                self._append(records, current, "resumed", before=before, after=current, verified_by="mine_survival")
            except _JournalChanged:
                return {**result, "reason": "journal_changed"}
            except TimeoutError:
                return {**result, "reason": _CLEARANCE_TIMEOUT}
            except TRANSPORT_ERRORS:
                return {**result, "reason": "disconnected"}
            except SeasonPaused as error:
                return {**result, "reason": str(error)}
        return {**result, "reason": "action_limit"}

    @staticmethod
    def _completed_event_anchor(records):
        checkpoint = next((row for row in reversed(records) if row["status"] != "paused"), {})
        evidence = _mapping(checkpoint.get("evidence"))
        if (checkpoint.get("status") in COMPLETED_ACTION_STATUSES and evidence.get("verified_by") in {
            _ARRIVAL_BEFORE_DEFENSE, _COMPLETED_BEFORE_DEFENSE, _ENGAGEMENT_STRIKE, _LADDER_CLEARANCE_STRIKE,
            _TARGET_CLEARANCE_STRIKE,
        }):
            frame = evidence.get("after")
            if _mapping(_mapping(frame).get("mine_survival")).get("state") in _DEFENSE_STATES:
                return frame
        return None

    async def _idle_event_frame(self, records, observed):
        # An already witnessed serving can be rechecked against its own frame on
        # journal reopen, without granting blanket permission to resume control.
        if before := self._paused_food_frame(records[:-1]):
            return before
        checkpoint = next((row for row in reversed(records) if row["status"] != "paused"), {})
        anchor = _mapping(checkpoint.get("evidence")).get("after")
        if not isinstance(anchor, dict) or not isinstance(observed, dict):
            return None
        old_watch = _mapping(anchor.get("mine_survival"))
        if (old_watch.get("clearance_supported") is not True or old_watch.get("enabled") is not True
                or _context(anchor)[:-1] != _context(observed)[:-1]):
            return None
        if anchor == self._completed_event_anchor(records):
            return anchor
        if observed["control_epoch"] == anchor["control_epoch"]:
            # The common loop can record its old frame after a preflight fence.
            latest = self._descent_latest_frame
            if latest is not None and latest["seq"] > observed["seq"]:
                observed = latest
            else:
                async with asyncio.timeout(_CLEARANCE_INITIAL_SECONDS):
                    observed = await self._observe()
        def local_active(frame):
            watch = _mapping(frame.get("mine_survival"))
            if (mine_defense_phase(anchor, frame) != "active" or watch.get("clearance_supported") is not True
                    or watch.get("recovered_epoch") != old_watch.get("recovered_epoch")):
                return False
            self._guard(anchor, frame, resume=True)
            return True

        if local_active(observed):
            return observed
        if mine_defense_phase(anchor, observed) == "calm":
            for row in reversed(records[:-1]):
                if row["status"] != "paused":
                    break
                if row["evidence"].get("reason") == _IDLE_EVENT_SAMPLE:
                    sample = row["evidence"].get("observed")
                    return sample if isinstance(sample, dict) and local_active(sample) else None
        return None

    async def _run_with_read_retries(self, goals, *, resume_control):
        signs = []
        for attempt in range(len(_READ_RETRIES) + 1):
            self._descent_local_veto = None
            result = await super().run(goals, resume_control=resume_control and attempt == 0)
            veto = self._descent_local_veto
            local = veto is not None and veto[0] == result.get("reason")
            if result.get("operation_id") is not None or not (local or result.get("reason") in _TRANSIENT_READS):
                return result
            records = self.records()
            checkpoint = next((row for row in reversed(records) if row["status"] != "paused"), {})
            if checkpoint.get("status") in {"intent", "receipt"}:
                return result
            if local:
                _, before, observed = veto
                if (not isinstance(self.decide, _DescentDecision) or not records or records[-1]["status"] != "paused"
                        or records[-1]["evidence"].get("reason") != veto[0] or not self._read_only_checkpoint(records)):
                    return result
                first_local_retry = self._descent_replan_frame is None
                self._descent_replan_frame = observed
                try:
                    self._check_replan_frame(before, observed)
                except SeasonPaused as error:
                    return {**result, "reason": str(error)}
                if first_local_retry:
                    lease_ms = observed["mine_survival"]["remaining_ms"]
                    self._descent_replan_deadline = monotonic() + min(_CLEARANCE_INITIAL_SECONDS, lease_ms / 1000)
            if records and records[-1]["status"] == "paused":
                observed = records[-1]["evidence"].get("observed")
                if isinstance(observed, dict):
                    try:
                        signs.append(progress_signature(observed))
                    except SeasonPaused:
                        pass
            if attempt < len(_READ_RETRIES):
                if (self._descent_replan_frame is not None
                        and monotonic() + _READ_RETRIES[attempt] >= self._descent_replan_deadline):
                    return {**result, "reason": "mine_descent_no_progress"}
                await asyncio.sleep(_READ_RETRIES[attempt])
        progressed = any(
            old is not None and new is not None and old != new
            for first, last in zip(signs, signs[1:]) for old, new in zip(first, last)
        )
        reason = "mine_descent_read_retry_exhausted" if progressed else "mine_descent_no_progress"
        return {**result, "reason": reason}

    @staticmethod
    def _read_only_checkpoint(records):
        seen = set()
        pending = None
        received = False
        for row in records:
            status, operation = row["status"], row["operation_id"]
            if status == "intent":
                if pending is not None or not operation or operation in seen:
                    return False
                seen.add(operation)
                pending, received = operation, False
            elif status == "receipt":
                if not pending or pending != operation or received:
                    return False
                received = True
            elif status in COMPLETED_ACTION_STATUSES | {"deferred"} and operation is not None:
                if pending != operation or not received or not isinstance(row["evidence"].get("after"), dict):
                    return False
                pending = None
        return pending is None

    async def _wait_for_local_clearance(self, before, *, after_threat_pause, stamina_wait=False,
                                        record_wave=None, records=(), first_read=None, preview_route=None,
                                        confirm_revocation=None, retained_marker=None):
        initial = before["mine_survival"]
        site = _site(before)
        minimum = _number(initial.get("min_health"))
        old_health = _number(before["player"].get("health"))
        if not minimum or old_health is None or old_health <= minimum:
            raise SeasonPaused("mine_descent_health_limit")
        if initial.get("state") == "retreating" or initial.get("reason") in {
            "combat_stalled_exit_unreachable", "mine_exit_unreachable",
        }:
            raise SeasonPaused(_CLEARANCE_RETREAT)
        active_at_start = initial.get("state") in _DEFENSE_STATES
        if active_at_start and initial.get("interrupted_operation_id") is not None:
            raise SeasonPaused(_CLEARANCE_UNVERIFIED)
        epoch = before["control_epoch"] - int(active_at_start)
        last_recovered = initial.get("recovered_epoch")
        acknowledged = (settled_engagement_interruption(before, records)
                        if "engagement_node_routes" in before["mining"] else None)
        acknowledged = acknowledged or retained_marker
        same_epoch_wait = ((after_threat_pause or preview_route is not None) and initial.get("state") == "watching"
                           and initial.get("interrupted_operation_id", False) in (None, acknowledged)
                           and initial.get("reason") is None)
        post_combat = same_epoch_wait and _number(last_recovered) == epoch
        first_watch = same_epoch_wait and initial_isolation_watch(initial, epoch)
        origin = _point(before["player"], before["map_id"])
        original_route = clear_sample = None
        original_checked = False
        serving_sample = None
        previous = before
        started = monotonic()
        lease = _number(initial.get("remaining_ms"))
        if not lease:
            raise SeasonPaused(_CLEARANCE_UNVERIFIED)
        hard_stop = min(started + _COMBAT_CLEARANCE_SECONDS, started + lease / 1000)
        deadline = min(hard_stop, started + _CLEARANCE_INITIAL_SECONDS)
        polls = 0
        combat_progress = False
        progress = _ClearanceProgress()
        completed_anchor = before == self._completed_event_anchor(records)
        if not stamina_wait:
            progress.observe(before, before, controlled=False)
        while combat_progress or polls < _CLEARANCE_POLLS:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            if first_read is not None:
                current, first_read = first_read, None
            else:
                async with asyncio.timeout(remaining):
                    await asyncio.sleep(self.observe_interval)
                    current = await self._observe()
            now = monotonic()
            if now >= deadline:
                break
            polls += 1
            if completed_anchor and current == previous:
                continue
            self._guard(previous, current, resume=True)
            watch = _mapping(current.get("mine_survival"))
            lease = _number(watch.get("remaining_ms"))
            if (_context(current)[:-1] != _context(before)[:-1] or _site(current) != site
                    or watch.get("enabled") is not True or watch.get("clearance_supported") is not True
                    or watch.get("min_health") != initial.get("min_health")
                    or not lease or lease > (_number(previous["mine_survival"].get("remaining_ms")) or 0)):
                raise SeasonPaused(_CLEARANCE_UNVERIFIED)
            generation = current["control_epoch"]
            state = watch.get("state")
            health = _number(current["player"].get("health"))
            if health is None or health <= minimum:
                raise SeasonPaused("mine_descent_health_limit")
            if state == "retreating" or watch.get("reason") in {"combat_stalled_exit_unreachable", "mine_exit_unreachable"}:
                raise SeasonPaused(_CLEARANCE_RETREAT)
            food = _mapping(watch.get("food"))
            if stamina_wait:
                if stamina_food_threshold(food) != stamina_food_threshold(_mapping(initial.get("food"))):
                    raise SeasonPaused(_CLEARANCE_UNVERIFIED)
                if generation == epoch and state == "watching" and food.get("reason") in _FOOD_UNAVAILABLE:
                    raise SeasonPaused("mine_descent_" + food["reason"])
            hard_stop = min(hard_stop, now + lease / 1000)
            deadline = min(deadline, hard_stop)
            prior, previous = previous, current
            if generation == epoch and not active_at_start and state == "watching":
                if confirm_revocation is not None and confirm_revocation(prior, current):
                    if monotonic() < deadline:
                        return current
                    break
                # Require two matching reads. An empty floor can settle a
                # same-epoch wait only after witnessed native recovery.
                recovered = post_combat and _number(watch.get("recovered_epoch")) == epoch
                initial_proof = first_watch and initial_isolation_watch(watch, generation)
                clear = ((recovered or initial_proof) and watch.get("clearance_supported") is True
                         and watch.get("interrupted_operation_id", False) in (None, acknowledged) and watch.get("reason") is None
                         and (retained_marker is None or watch.get("interrupted_operation_id") == retained_marker)
                         and _mapping(watch.get("food")).get("pending") is None
                         and health == old_health and origin is not None
                         and _point(current["player"], current["map_id"]) == origin
                         and _bag_gains(before, current) is not None)
                sample = None
                if (clear and preview_route is not None and not stamina_wait
                        and _mapping(initial.get("food")).get("pending") is None):
                    # The policy can recognize new route evidence without
                    # writing an intent or caching a preflight decision.
                    candidate = preview_route(current)
                    if candidate is not None:
                        if not original_checked:
                            original_checked = True
                            original_route = preview_route(before)
                        if candidate != original_route:
                            sample = candidate
                elif clear and preview_route is None:
                    mining = _mapping(current.get("mining"))
                    if ("engagement_node_routes" in mining and _engagement_threats_moved(before, current)
                            or recovered and _rows(mining.get("monsters")) in ([], ())):
                        sample = {}
                    else:
                        if "engagement_node_routes" in mining:
                            sample = engagement_node_routes(current, acknowledged) or stationary_shell_routes(current) or None
                        else:
                            sample = isolated_node_routes(current) or None
                if sample is not None and sample == clear_sample and monotonic() < deadline:
                    return current
                clear_sample = sample
                if not stamina_wait:
                    progress.observe(prior, current, controlled=False)
                continue
            if watch.get("interrupted_operation_id", False) is not None:
                raise SeasonPaused(_CLEARANCE_UNVERIFIED)
            if (not stamina_wait and active_at_start and prior["control_epoch"] == epoch + 1
                    and generation == epoch + 3 and state in _DEFENSE_STATES
                    and _number(watch.get("recovered_epoch")) == epoch + 2):
                # Native recovery can fall between reads. The next idle
                # intervention must carry the exact intervening recovery ID.
                epoch += 2
                last_recovered = epoch
                if record_wave is not None:
                    record_wave(current)
            if generation == epoch + 1 and state in _DEFENSE_STATES and watch.get("recovered_epoch") == last_recovered:
                if stamina_wait and (state != "recovering" or watch.get("reason") != "mine_survival_food"
                                     or (food.get("pending") is not None
                                         and _mapping(food["pending"]).get("trigger") != "stamina")):
                    raise SeasonPaused(_CLEARANCE_UNVERIFIED)
                if stamina_wait and serving_sample is None and food.get("pending") is not None:
                    serving_sample = current
                if not stamina_wait:
                    fighting = state in {"defending", "evading", "rechecking"}
                    if progress.observe(prior, current, controlled=fighting):
                        combat_progress = True
                        deadline = max(deadline, min(hard_stop, now + _COMBAT_IDLE_SECONDS))
                active_at_start = True
                continue
            if (generation == epoch + 2 and state == "watching" and _number(watch.get("recovered_epoch")) == generation
                    and watch.get("reason") is None and food.get("pending") is None):
                if stamina_wait:
                    if (not stamina_serving_proved(before, current)
                            or serving_sample is not None and not stamina_serving_proved(serving_sample, current)):
                        raise SeasonPaused(_CLEARANCE_UNVERIFIED)
                else:
                    if _bag_gains(before, current) is None:
                        raise SeasonPaused(_CLEARANCE_UNVERIFIED)
                    progress.observe(prior, current, controlled=False)
                return current
            raise SeasonPaused(_CLEARANCE_UNVERIFIED)
        return None

    async def _finish_node_after_defense(self, records, intent, state, receipt):
        before = intent["evidence"]["before"]
        self._guard(before, state, resume=True)
        witnessed = next((row["evidence"]["observed"] for row in reversed(records)
                          if row["operation_id"] == intent["operation_id"] and row["status"] == "paused"
                          and row["evidence"].get("reason") == _DEFENSE_PENDING), None)
        if witnessed is not None:
            mine_node_before_defense(intent, receipt, witnessed)
            self._guard(witnessed, state, resume=True)
            lease = _number(_mapping(state.get("mine_survival")).get("remaining_ms"))
            if lease is None or lease > witnessed["mine_survival"]["remaining_ms"]:
                raise SeasonPaused(_DEFENSE_UNVERIFIED)
        pickup_samples = [row["evidence"]["observed"] for row in records
                          if row["operation_id"] == intent["operation_id"] and row["status"] == "paused"
                          and row["evidence"].get("reason") == _DEFENSE_PICKUP_SAMPLE
                          and witnessed is not None and row["evidence"]["observed"]["seq"] > witnessed["seq"]]
        serving_deadline = None
        for attempt in range(25):
            phase = mine_defense_phase(before, state)
            if phase == "calm":
                break
            if phase != "active" or state["mine_survival"].get("state") == "retreating":
                raise SeasonPaused(_DEFENSE_UNVERIFIED)
            food = _mapping(state["mine_survival"].get("food"))
            pending = _mapping(food.get("pending"))
            previous_food = _mapping(_mapping(_mapping(witnessed).get("mine_survival")).get("food"))
            previous_pending = _mapping(previous_food.get("pending"))
            paid, was_paid = (serving.get("debit_verified") is True for serving in (pending, previous_pending))
            if pending and previous_pending and (not mine_food_same_serving(previous_pending, pending) or was_paid and not paid):
                raise SeasonPaused(_DEFENSE_UNVERIFIED)
            if witnessed is None or pending:
                mine_node_before_defense(intent, receipt, state)
            if witnessed is None or pending and (not previous_pending or paid and not was_paid):
                witnessed = state
                pickup_samples.clear()
                self._append(records, before, "paused", intent=intent, reason=_DEFENSE_PENDING, observed=witnessed)
            if not pending:
                ground_anchor = pickup_samples[-1] if pickup_samples else witnessed
                if state["seq"] > ground_anchor["seq"] and any(state.get(key) != ground_anchor.get(key) for key in ("pickups", "inventory")):
                    pickup_samples.append(state)
                    self._append(records, before, "paused", intent=intent, reason=_DEFENSE_PICKUP_SAMPLE, observed=state)
            if attempt == 24:
                raise SeasonPaused(_DEFENSE_PENDING)
            wait_seconds = None
            if pending or previous_pending:
                now = monotonic()
                if serving_deadline is None:
                    serving_deadline = now + _CLEARANCE_INITIAL_SECONDS
                serving_deadline = min(serving_deadline, now + state["mine_survival"]["remaining_ms"] / 1000)
                wait_seconds = max(0, serving_deadline - now)
            try:
                async with asyncio.timeout(wait_seconds):
                    await asyncio.sleep(self.observe_interval)
                    observed = await self._observe()
            except TimeoutError:
                if wait_seconds is None:
                    raise
                raise SeasonPaused(_DEFENSE_PENDING) from None
            self._guard(state, observed, resume=True)
            if (_number(_mapping(observed.get("mine_survival")).get("remaining_ms")) is None
                    or observed["mine_survival"]["remaining_ms"] > state["mine_survival"]["remaining_ms"]):
                raise SeasonPaused(_DEFENSE_UNVERIFIED)
            state = observed
        try:
            mine_node_after_defense(intent, receipt, state, witnessed, pickup_samples=pickup_samples)
        except SeasonPaused as error:
            food = _mapping(_mapping(_mapping(witnessed).get("mine_survival")).get("food"))
            if food.get("pending") is not None:
                self._append(records, before, "paused", intent=intent, reason=str(error), observed=state)
            raise
        evidence = ({"defense_observed": witnessed} if witnessed is not None
                    else {"verified_by": "native_stamina_food"})
        if pickup_samples:
            evidence["defense_pickup_samples"] = pickup_samples
        status = "verified" if intent["goal_id"] is not None else "observed"
        self._append(records, state, status, intent=intent, after=state, tool="mine_node", **evidence)
        return state

    async def _wait_for_interrupted_work(self, records, intent, state, receipt, samples, unverified):
        before = intent["evidence"]["before"]
        started = monotonic()
        hard_stop = started + _COMBAT_CLEARANCE_SECONDS
        # A faster observer must not shorten the native combat window.
        poll_limit = max(48, int(_COMBAT_CLEARANCE_SECONDS / max(0.25, self.observe_interval)))
        deadline = started + _CLEARANCE_INITIAL_SECONDS
        progress = _ClearanceProgress()
        progress.observe(before, before, controlled=False)
        prior = before
        polls = 0
        progressed = False
        while True:
            watch = _mapping(state.get("mine_survival"))
            phase = mine_interrupted_work_phase(intent, receipt, state, samples)
            if phase == "recovered":
                return state
            self._append(records, before, "paused", intent=intent, reason=_INTERRUPTED, observed=state)
            samples.append(state)
            if phase == "retreat":
                raise SeasonPaused(_CLEARANCE_RETREAT)
            if phase != "active":
                raise SeasonPaused(unverified)
            now = monotonic()
            hard_stop = min(hard_stop, now + watch["remaining_ms"] / 1000)
            fighting = watch["state"] in {"defending", "evading", "rechecking"}
            if progress.observe(prior, state, controlled=fighting):
                progressed = True
                deadline = max(deadline, now + _COMBAT_IDLE_SECONDS)
            remaining = min(deadline, hard_stop) - now
            if (remaining <= 0 or polls >= poll_limit
                    or (not progressed and polls >= _CLEARANCE_POLLS)):
                raise SeasonPaused(_INTERRUPTED)
            prior = state
            try:
                async with asyncio.timeout(remaining):
                    await asyncio.sleep(self.observe_interval)
                    state = await self._observe()
            except TimeoutError:
                raise SeasonPaused(_INTERRUPTED) from None
            polls += 1

    async def _wait_for_pickup_posting(self, before, state, receipt):
        """A native receipt can precede its inventory snapshot. Never resend the action."""
        claimed = _claimed_pickups(receipt)
        if not claimed:
            return state
        for _ in range(2):
            watch = _mapping(state.get("mine_survival"))
            normal = _newer(before, state) and watch.get("state") == "watching"
            defending = mine_defense_phase(before, state) == "active" and watch.get("state") == "defending"
            if (not (normal or defending) or state.get("menu") or _site(before) != _site(state)
                    or not _number(watch.get("remaining_ms")) or watch.get("enabled") is not True):
                break
            gains = _bag_gains(before, state)
            if gains is None or not claimed - gains:
                break
            await asyncio.sleep(self.observe_interval)
            latest = await self._observe()
            self._guard(state, latest)
            if _site(latest) != _site(state) or _bag_gains(state, latest) is None:
                raise SeasonPaused("mine_materials_gain_unverified")
            state = latest
        return state

    async def _finish_intent(self, records, intent, state, receipt, *, resume):
        details = intent["evidence"]
        tool, args, before = (details[key] for key in ("tool", "arguments", "before"))
        if _MARKER not in intent["metadata"]:
            return await super()._finish_intent(records, intent, state, receipt, resume=resume)
        if tool == "move_to":
            self._guard(before, state, resume=True)
            if not receipt:
                raise SeasonPaused(_CLEARANCE_UNVERIFIED)
            if receipt.get("reason") == _INTERRUPTED:
                samples = mine_interrupt_observations(records, intent["operation_id"])
                state = await self._wait_for_interrupted_work(records, intent, state, receipt, samples, _CLEARANCE_UNVERIFIED)
            if not _wave_step_verified(intent, receipt, state, records):
                raise SeasonPaused(_CLEARANCE_UNVERIFIED)
            self._append(records, state, "observed", intent=intent, after=state, tool=tool, verified_by="mine_wave_step")
            return state
        if tool in {"mine_node", "mine_pickup", "mine_reward"} and receipt and receipt.get("status") == "succeeded":
            state = await self._wait_for_pickup_posting(before, state, receipt)
        if (tool in {"mine_transition", "mine_scythe", "mine_reward"} and receipt and receipt.get("status") == "succeeded"
                and before["control_epoch"] != state["control_epoch"]):
            self._guard(before, state, resume=True)
            if not _mine_completion_before_defense(intent, receipt, state):
                raise SeasonPaused({"mine_transition": "mine_descent_landing_unverified",
                                    "mine_scythe": "mine_descent_clearance_unverified",
                                    "mine_reward": _REWARD_UNVERIFIED}[tool])
            verified_by = _ARRIVAL_BEFORE_DEFENSE if tool == "mine_transition" else _COMPLETED_BEFORE_DEFENSE
            self._append(records, state, "observed", intent=intent, after=state, tool=tool, verified_by=verified_by)
            return state
        if tool == "mine_survival" and args.get("mode") == "defend_ladder":
            if not receipt or not _ladder_defense_receipt(args, receipt):
                raise SeasonPaused(_LADDER_DEFENSE)
            compact = compact_ladder_routes(before).get(args["target_id"])
            seconds = _COMBAT_CLEARANCE_SECONDS
            interval = self.observe_interval
            polls = 2 * seconds
            if compact is not None and compact["status"] == "threat_blocked":
                # The native defense can first walk a verified prefix without
                # changing control generation, then run its ordinary combat.
                seconds += _FAR_LADDER_APPROACH_SECONDS
                interval = max(interval, 0.05)
                polls = int(seconds / interval) + 1
                remaining = _number(_mapping(state.get("mine_survival")).get("remaining_ms"))
                if not remaining:
                    raise SeasonPaused(_LADDER_DEFENSE)
                seconds = min(seconds, remaining / 1000)
            try:
                async with asyncio.timeout(seconds):
                    for _ in range(polls):
                        self._guard(before, state, resume=True)
                        phase = _ladder_defense_phase(before, state, args)
                        if phase in {"cleared", "staged"} and _bag_gains(before, state) is not None:
                            self._append(records, state, "observed", intent=intent, after=state, tool=tool,
                                         verified_by="ladder_staged" if phase == "staged" else "ladder_defense")
                            return state
                        if phase != "waiting":
                            reason = _mapping(_mapping(state.get("mine_survival")).get("ladder_defense")).get("reason")
                            raise SeasonPaused(reason if phase == "blocked" and reason in {
                                "ladder_route_unknown", "ladder_engagement_unreachable", "ladder_weapon_missing",
                            } else _LADDER_DEFENSE)
                        await asyncio.sleep(interval)
                        observed = await self._observe()
                        self._guard(state, observed, resume=True)
                        if (observed["control_epoch"] < state["control_epoch"]
                                or _number(_mapping(observed.get("mine_survival")).get("remaining_ms")) is None
                                or observed["mine_survival"]["remaining_ms"] > state["mine_survival"]["remaining_ms"]):
                            raise SeasonPaused(_LADDER_DEFENSE)
                        state = observed
            except TimeoutError:
                pass
            raise SeasonPaused(_CLEARANCE_TIMEOUT)
        if tool == "mine_reward" and _site(before)[0] in _SPECIAL_REWARDS:
            # Coal bags on the same floor still follow ordinary inventory reconciliation.
            source = next((row for row in _rows(before["mining"].get("rewards")) or ()
                           if row.get("id") == args["target_id"] and row.get("target") == args["target"]), {})
            if source.get("kind") == "chest":
                self._guard(before, state)
                if not receipt or (receipt.get("status"), receipt.get("reason")) != ("succeeded", "mine_reward_collected"):
                    raise SeasonPaused(_REWARD_UNVERIFIED)
                for attempt in range(5):
                    if _site(state) != _site(before):
                        raise SeasonPaused("mine_descent_visit_changed")
                    event = _mapping(_mapping(state.get("social")).get("event_state"))
                    if (not state.get("menu") and not state.get("menu_state") and event.get("active") is False
                            and event.get("controllable") is True and _prove_reward(before, state, args, receipt)):
                        status = "verified" if intent["goal_id"] is not None else "observed"
                        self._append(records, state, status, intent=intent, after=state, tool=tool,
                                     verified_by="observation")
                        return state
                    if state.get("menu") or state.get("menu_state") or attempt == 4:
                        break
                    await asyncio.sleep(self.observe_interval)
                    observed = await self._observe()
                    self._guard(state, observed)
                    state = observed
                raise SeasonPaused(_REWARD_UNVERIFIED)
        if (tool in ROUTE_TOOLS and receipt
                and (receipt.get("status"), receipt.get("reason")) == ("failed", "unreachable")):
            self._guard(before, state)
            if not unreachable_proved(intent, receipt, state):
                raise SeasonPaused("effect_unverified")
            self._append(records, state, "deferred", intent=intent, after=state, tool=tool, reason=ROUTE_REJECTED)
            return state
        if tool == "mine_node" and receipt and receipt.get("reason") in COMPACT_NODE_REJECTIONS:
            self._guard(before, state)
            verified = compact_node_rejection(intent, receipt, state, records)
            if verified is None:
                raise SeasonPaused("effect_unverified")
            self._append(records, state, "deferred", intent=intent, after=state, tool=tool, reason=ROUTE_REJECTED, **verified)
            return state
        if resume and tool == "mine_node" and receipt and receipt.get("reason") == "stale_control":
            self._guard(before, state, resume=True)
            if not mine_node_stale_rejected(intent, receipt, state):
                raise SeasonPaused("effect_unverified")
            self._append(records, state, "deferred", intent=intent, after=state, tool=tool, reason=_STALE_REJECTED)
            return state
        if tool == "mine_reward" and receipt and receipt.get("status") == "unknown":
            self._guard(before, state, resume=True)
            samples = mine_interrupt_observations(records, intent["operation_id"])
            if receipt.get("reason") == _INTERRUPTED:
                state = await self._wait_for_interrupted_work(records, intent, state, receipt, samples, _REWARD_UNVERIFIED)
            remaining = mine_coal_recovery(intent, receipt, state, samples)
            if remaining is None:
                raise SeasonPaused(_REWARD_UNVERIFIED)
            self._append(records, state, "observed", intent=intent, after=state, tool=tool,
                         verified_by="mine_coal_opened", remaining_coal_drops=remaining)
            return state
        if receipt and receipt.get("reason") == _INTERRUPTED:
            if tool == "mine_transition":
                self._guard(before, state, resume=True)
                samples = mine_interrupt_observations(records, intent["operation_id"])
                phase = mine_ladder_recovery(intent, receipt, state, samples)
                clearance = _mapping(state.get("mine_survival")).get("clearance_supported") is True
                if phase in {"active", "recovered"} and clearance:
                    try:
                        progress = _ClearanceProgress()
                        progress.observe(state, state, controlled=False)
                        idle = 0
                        async with asyncio.timeout(_COMBAT_CLEARANCE_SECONDS):
                            for _ in range(48):
                                calm_epoch = state["control_epoch"] if phase == "recovered" else None
                                self._append(records, before, "paused", intent=intent, reason=_TRANSITION_SAMPLE, observed=state)
                                samples.append(state)
                                await asyncio.sleep(self.observe_interval)
                                observed = await self._observe()
                                self._guard(state, observed, resume=True)
                                idle = 0 if progress.observe(state, observed, controlled=True) else idle + 1
                                state = observed
                                phase = mine_ladder_recovery(intent, receipt, state, samples)
                                if _mapping(state.get("mine_survival")).get("clearance_supported") is not True:
                                    phase = None
                                if phase is None or (phase == "recovered" and state["control_epoch"] == calm_epoch):
                                    break
                                if idle >= 24 and phase == "active":
                                    self._append(records, before, "paused", intent=intent, reason=_TRANSITION_SAMPLE, observed=state)
                                    raise SeasonPaused(_INTERRUPTED)
                            else:
                                self._append(records, before, "paused", intent=intent, reason=_TRANSITION_SAMPLE, observed=state)
                                raise SeasonPaused(_INTERRUPTED)
                    except TimeoutError:
                        raise SeasonPaused(_INTERRUPTED) from None
                if phase == "active":
                    reason = _INTERRUPTED
                elif phase != "recovered":
                    reason = _TRANSITION_UNVERIFIED
                elif not resume and not clearance:
                    reason = _TRANSITION_READY
                else:
                    self._append(records, state, "deferred", intent=intent, after=state, tool=tool, reason=_NO_DESCENT)
                    return state
                if (not resume and records[-1]["status"] == "receipt"
                        and _mapping(receipt.get("after")).get("ladder_transition") == "not_invoked"):
                    # The common loop's first pause still carries the preflight frame.
                    self._append(records, before, "paused", intent=intent, reason=reason, observed=state)
                raise SeasonPaused(reason)
            if tool not in {"mine_node", "mine_scythe"}:
                raise SeasonPaused(_INTERRUPTED)
            self._guard(before, state, resume=True)
            samples = mine_interrupt_observations(records, intent["operation_id"])
            clearance = _mapping(before.get("mine_survival")).get("clearance_supported") is True
            unverified = _SCYTHE_UNVERIFIED if tool == "mine_scythe" else _INTERRUPTED_UNVERIFIED
            if (tool == "mine_scythe" and not scythe_not_invoked(receipt)
                    and scythe_interrupted_native_clearance(intent, receipt) is None):
                raise SeasonPaused(unverified)
            if clearance:
                state = await self._wait_for_interrupted_work(records, intent, state, receipt, samples, unverified)
            elif not resume:
                raise SeasonPaused(_INTERRUPTED)
            else:
                watch = _mapping(state.get("mine_survival"))
                same_interruption = (tool == "mine_node" or (
                    state["control_epoch"] == before["control_epoch"] + 1
                    and watch.get("interrupted_operation_id") == intent["operation_id"]
                ))
                if (_context(before)[:-1] == _context(state)[:-1] and _site(before) == _site(state)
                        and same_interruption and watch.get("enabled") is True
                        and watch.get("state") in _DEFENSE_STATES):
                    raise SeasonPaused(_INTERRUPTED)
            try:
                if tool == "mine_scythe":
                    verified = mine_interrupted_scythe(intent, receipt, state, samples)
                else:
                    verified = mine_interrupted_node(intent, receipt, state, samples)
            except SeasonPaused:
                if clearance:
                    self._append(records, before, "paused", intent=intent, reason=unverified, observed=state)
                raise
            self._append(records, state, "deferred", intent=intent, after=state, tool=tool, **verified)
            return state
        if tool == "mine_node" and "engagement_route" in args:
            if not receipt:
                raise SeasonPaused("mine_descent_engagement_strike_unverified")
            self._guard(before, state, resume=True)
            if receipt.get("reason") == _ENGAGEMENT_REVOKED:
                prior = next((row["evidence"]["observed"] for row in records
                              if row["operation_id"] == intent["operation_id"] and row["status"] == "paused"
                              and row["evidence"].get("reason") == _ENGAGEMENT_REVOCATION_SAMPLE), None)
                sample = state if prior is None else prior
                if not engagement_revocation_proved(intent, receipt, sample, records):
                    raise SeasonPaused("mine_descent_engagement_strike_unverified")
                if prior is None:
                    self._append(records, before, "paused", intent=intent, reason=_ENGAGEMENT_REVOCATION_SAMPLE, observed=sample)
                stable = None

                def confirm_revocation(first, current):
                    nonlocal stable
                    if not engagement_revocation_same_epoch(intent, receipt, sample, first, current, records):
                        return False
                    stable = first
                    return True

                try:
                    recovered = await self._wait_for_local_clearance(sample, after_threat_pause=False,
                                                                     first_read=state if prior is not None else None,
                                                                     confirm_revocation=confirm_revocation)
                except TimeoutError:
                    raise SeasonPaused(_CLEARANCE_TIMEOUT) from None
                if recovered is None:
                    raise SeasonPaused(_CLEARANCE_TIMEOUT)
                anchor = before if sample["control_epoch"] != before["control_epoch"] else sample
                if stable is None and _completed_local_phase(anchor, recovered) != "calm":
                    raise SeasonPaused(_CLEARANCE_UNVERIFIED)
                evidence = {"same_epoch_route_sample": stable} if stable is not None else {}
                self._append(records, recovered, "deferred", intent=intent, after=recovered, tool=tool,
                             reason=_NO_HIT, revocation_observed=sample, **evidence)
                return recovered
            engagement_strike_proved(intent, receipt, state, records)
            self._append(records, state, "observed", intent=intent, after=state, tool=tool, verified_by=_ENGAGEMENT_STRIKE)
            return state
        if tool == "mine_node" and receipt and (clearance_marker := _compact_strike_marker(args)):
            self._guard(before, state, resume=True)
            compact_clearance_strike_proved(intent, receipt, state)
            self._append(records, state, "observed", intent=intent, after=state, tool=tool, verified_by=clearance_marker)
            return state
        if (tool == "mine_node" and receipt and (receipt.get("status"), receipt.get("reason")) == ("succeeded", "node_broken")
                and before["control_epoch"] != state["control_epoch"]):
            return await self._finish_node_after_defense(records, intent, state, receipt)
        if tool in {"mine_node", "mine_pickup"} and receipt and receipt.get("status") in {"succeeded", "partial"}:
            self._guard(before, state)
            verified = mine_pickup_accounting(intent, receipt, state)
            status = "verified" if intent["goal_id"] is not None else "observed"
            self._append(records, state, status, intent=intent, after=state, tool=tool,
                         verified_by="mine_pickup_accounting", **verified)
            return state
        if tool == "mine_scythe":
            self._guard(before, state, resume=resume)
            state = await self._targeted(state, [args["target"]])
            if receipt is None or not scythe_proved(before, state, args, receipt):
                raise SeasonPaused("mine_descent_clearance_unverified")
            self._append(records, state, "observed", intent=intent, after=state, tool=tool, verified_by="observation")
            return state
        return await super()._finish_intent(records, intent, state, receipt, resume=resume)
