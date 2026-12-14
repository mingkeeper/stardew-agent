"""Foreground mine control. One native action at a time, with a durable single-writer journal."""

import asyncio
from collections import Counter
from dataclasses import dataclass, field
from time import monotonic
from uuid import uuid4

from .host_economy import _context, _mapping, _number, _rows
from .mine_shell_pickaxe import shell_pickaxe_hits
from .season_fishing import _clock_minutes
from .season_loop import Data, PlannedAction, SeasonLoop, SeasonPaused, _JournalChanged
from .season_mine_descent import (
    MineDescentLimits, _SPECIAL_REWARDS, _VISIT_TOOLS, _choose, _near_threat, _special_reward_claimed,
)
from .season_mine_descent_evidence import _bag_gains, _monster_point, _source
from .season_mine_materials import _guid, _site
from .season_mine_recovery import route_target
from .season_mine_route import _point

SESSION = "mine_session_v1"
_UNCERTAIN = "mine_command_unverified"


def _checkpoint(state):
    # Geometry is valid only in the sampled tick. Replay needs the effects,
    # control identity and original targets. Planning always reads a new map.
    return {key: value for key, value in state.items() if key not in {"tiles", "social"}}


def _execution(state):
    return _mapping(_mapping(state.get("mine_survival")).get("execution"))


def check_mine_occupancy(state, destination=None):
    """The bridge remains authoritative, including after the last planning read."""
    watch = _mapping(state.get("mine_survival"))
    if "coop" not in watch:
        return
    coop = _mapping(watch["coop"])
    if coop.get("block") in ("mine_coop_floor_occupied", "mine_coop_host_unavailable", "multiplayer_unsupported"):
        raise SeasonPaused(coop["block"])
    floors = coop.get("occupied_floors")
    if (coop.get("block", False) is not None or not isinstance(floors, list)
            or any(type(level) is not int or not 1 <= level <= 120 for level in floors)):
        raise SeasonPaused("mine_coop_peer_unknown")
    if _mapping(state.get("mining")).get("floor") in floors:
        raise SeasonPaused("mine_coop_floor_occupied")
    if destination in floors:
        raise SeasonPaused("mine_coop_destination_occupied")


def _scope(reference, state, limits):
    """The authorization persists across local fights, never across takeover or a new day."""
    watch = _mapping(state.get("mine_survival"))
    check_mine_occupancy(state)
    if ("coop" in watch) != ("coop" in reference["mine_survival"]):
        raise SeasonPaused("mine_coop_mode_changed")
    execution = _execution(state)
    if (watch.get("enabled") is not True or watch.get("state") in {"retreating", "disabled"}
            or watch.get("min_health") != limits.min_health or not _number(watch.get("remaining_ms"))
            or not _guid(execution.get("authorization_id"))
            or execution.get("authorization_id") != _execution(reference).get("authorization_id")
            or _context(state)[:-1] != _context(reference)[:-1]
            or _number(execution.get("control_epoch")) != state["control_epoch"]
            or _number(execution.get("serial")) is None):
        raise SeasonPaused("mine_session_control_released")
    if execution.get("ready") is not True:
        return False
    if (watch.get("state") != "watching" or watch.get("reason") is not None
            or _mapping(watch.get("food")).get("pending") is not None
            or execution.get("visit_id") != _site(state)[1] or state.get("menu") or state.get("menu_state")):
        raise SeasonPaused("mine_session_inconsistent_control")
    base = reference["control_epoch"]
    if reference["mine_survival"]["state"] != "watching":
        base -= 1
    # The game can expire an unpolled external job without cancelling the
    # owner's longer protection lease. Only this one terminal command can
    # explain a single epoch change. _native_command binds its full identity.
    last = _mapping(execution.get("last"))
    receipt = _mapping(last.get("receipt"))
    if (execution["serial"] == _execution(reference)["serial"] + 1 and last.get("request_epoch") == base
            and receipt.get("control_epoch") == base and receipt.get("reason") == "control_expired"
            and receipt.get("status") in {"unknown", "cancelled"}):
        base += 1
    if (state["control_epoch"] != base and (state["control_epoch"] < base or (state["control_epoch"] - base) % 2
            or watch.get("recovered_epoch") != state["control_epoch"])):
        raise SeasonPaused("mine_session_epoch_unverified")
    shell_pickaxe_hits(state, limits.document().get("shell_pickaxe"), reference)
    return True


def _continuity(before, current, limits, *, action=False, renewal=False, arrival_visit=None):
    SeasonLoop._guard(before, current, resume=True)
    if not _scope(before, current, limits):
        raise SeasonPaused("mine_session_busy")
    if not action and (_site(before) != _site(current) or _execution(before)["serial"] != _execution(current)["serial"]):
        raise SeasonPaused("mine_session_unexpected_action")
    if not renewal and current["mine_survival"]["remaining_ms"] > before["mine_survival"]["remaining_ms"]:
        raise SeasonPaused("mine_session_lease_changed")
    gains = _bag_gains(before, current, arrival_visit=arrival_visit)
    if gains is None:
        raise SeasonPaused("mine_session_inventory_unverified")
    return gains


def _native_command(intent, receipt, after):
    """Recover a lost reply from the game thread, or prove a pre-admission refusal."""
    before, args, tool = (intent["evidence"][key] for key in ("before", "arguments", "tool"))
    window = _execution(after)
    serial = window["serial"] - _execution(before)["serial"]
    last = _mapping(window.get("last"))
    cached = _mapping(last.get("receipt"))
    if serial == 1:
        if (last.get("tool") != tool or last.get("request_epoch") != before["control_epoch"]
                or type(last.get("invoked")) is not bool or _number(last.get("hits")) is None
                or not cached or cached.get("control_epoch") != before["control_epoch"]):
            raise SeasonPaused(_UNCERTAIN)
        native = {"backend": "live", **cached}
        # run_action_request can only return these four fields when the
        # transport timed out. It has no information about physical effects.
        timeout = (receipt is not None and receipt.keys() == {"backend", "status", "reason", "operation_id"}
                   and receipt["backend"] == "live" and receipt["status"] == "unknown"
                   and receipt["operation_id"] == intent["operation_id"])
        if receipt is not None and not timeout and receipt != native:
            raise SeasonPaused("mine_session_receipt_conflict")
        receipt = native
    elif (serial == 0 and receipt and receipt.get("status") == "failed"
          and all(k in receipt and receipt[k] is None for k in ("before", "after", "route"))
          and receipt.get("reason") not in {"operation_conflict", "receipt_limit", "stale_session"}):
        last = {"invoked": False, "hits": 0}
    else:
        raise SeasonPaused(_UNCERTAIN)
    if (receipt.get("backend") != "live" or _number(receipt.get("schema")) != 1
            or receipt.get("session_id") != before["session_id"] or args.get("session_id") != before["session_id"]
            or args.get("control_epoch") != before["control_epoch"] or args.get("operation_id") != intent["operation_id"]
            or receipt.get("operation_id") != intent["operation_id"]
            or receipt.get("target") != (None if tool == "mine_survival" else args.get("target"))):
        raise SeasonPaused(_UNCERTAIN)
    return receipt, last["invoked"], last["hits"]


def _resolve(intent, receipt, after, limits):
    before, args, tool = (intent["evidence"][key] for key in ("before", "arguments", "tool"))
    renewal = tool == "mine_survival" and args.get("mode") == "renew"
    origin, visit = _site(before)
    destination = _site(after)
    arriving = destination != (origin, visit) and tool == "mine_transition"
    gains = _continuity(before, after, limits, action=True, renewal=renewal,
                        arrival_visit=destination[1] if arriving else None)
    receipt, invoked, hits = _native_command(intent, receipt, after)
    result = _mapping(receipt.get("after"))
    if destination != (origin, visit):
        if (not invoked or tool != "mine_transition" or (receipt.get("status"), receipt.get("reason")) != ("succeeded", "mine_arrived")
                or args.get("visit_id") != visit or args.get("destination_level") != origin + 1
                or _source(before, "transitions", args).get("kind") != "ladder_down"
                or _site(after) != (origin + 1, result.get("visit_id")) or result.get("visit_id") == visit
                or result.get("floor") != origin + 1 or _mapping(receipt.get("before")).get("visit_id") != visit):
            raise SeasonPaused("mine_session_arrival_unverified")
        return receipt, "arrived", 0
    if not invoked and tool not in {"move_to", "mine_pickup"}:
        if hits or receipt.get("status") not in {"failed", "cancelled", "unknown"}:
            raise SeasonPaused(_UNCERTAIN)
        return receipt, "not_invoked", 0
    if tool == "mine_survival":
        expected = "mine_survival_renewed" if renewal else "mine_ladder_defense_armed"
        if receipt.get("status") != "succeeded" or receipt.get("reason") != expected:
            raise SeasonPaused(_UNCERTAIN)
        if renewal and not (before["mine_survival"]["remaining_ms"] < after["mine_survival"]["remaining_ms"]
                            <= result.get("remaining_ms", 0) <= args["lease_seconds"] * 1000):
            raise SeasonPaused("mine_session_lease_unverified")
        return receipt, "renewed" if renewal else "defended", 0
    if tool == "move_to":
        moved = tuple(before["player"][axis] for axis in ("x", "y")) != tuple(after["player"][axis] for axis in ("x", "y"))
        return receipt, "moved" if moved else "unchanged", 0
    if tool == "mine_pickup":
        drop_id = args["target_id"]
        drop = next((row for row in before["pickups"] if row.get("id") == drop_id), None)
        remaining = _rows(after.get("pickups"))
        if not drop or not _number(drop.get("quantity")) or remaining is None:
            raise SeasonPaused(_UNCERTAIN)
        if any(row.get("id") == drop_id for row in remaining):
            return receipt, "unchanged", 0
        # The ground changed even if we cannot credit a pickup. Another
        # stack of the same item must never stand in for the requested GUID.
        batches = [row for row in _rows(result.get("pickup_batches")) or () if row.get("drop_id") == drop_id]
        taken = (args.get("visit_id") == result.get("visit_id") == visit and result.get("target_id") == drop_id
                 and len(batches) == 1 and all(batches[0].get(k) == drop[k] for k in ("item_id", "quality", "quantity"))
                 and gains[drop["item_id"], drop["quality"]] >= drop["quantity"])
        return receipt, "collected" if taken else "gone", 0
    if (args.get("visit_id") != visit or result.get("visit_id") != visit or result.get("target_id") != args.get("target_id")):
        raise SeasonPaused(_UNCERTAIN)
    if tool in {"mine_node", "mine_scythe"}:
        source = "nodes" if tool == "mine_node" else "weeds"
        old, new = (_source(frame, source, args) for frame in (before, after))
        if not old or _rows(after["mining"].get(source)) is None:
            raise SeasonPaused(_UNCERTAIN)
        if tool == "mine_node" and (not 0 < hits <= args["max_hits"] or hits != result.get("hits")):
            raise SeasonPaused(_UNCERTAIN)
        if not new:
            return receipt, "cleared", hits
        start, current = (_number(node.get("remaining_durability")) for node in (old, new))
        if start is not None and current is not None and current < start:
            return receipt, "damaged", hits
        return receipt, "unchanged", hits
    if tool == "mine_reward":
        source = _source(before, "rewards", args)
        target = _source(after, "rewards", args)
        if (source.get("state") != "available" or target.get("state") != "consumed"
                or result.get("reward_state") != "consumed" or result.get("reward_kind") != source.get("kind")):
            raise SeasonPaused("mine_session_reward_unverified")
        if source.get("kind") == "chest":
            special = _SPECIAL_REWARDS.get(origin)
            if special:
                if (result.get("native_reward") != special
                        or _special_reward_claimed(after["mining"].get("special_reward"), special) is not True):
                    raise SeasonPaused("mine_session_reward_unverified")
            else:
                item = _mapping(result.get("expected"))
                if (not _number(item.get("quantity"))
                        or gains[item.get("item_id"), item.get("quality")] < item["quantity"]):
                    raise SeasonPaused("mine_session_reward_unverified")
        return receipt, "opened", 0
    raise SeasonPaused(_UNCERTAIN)


def _local_target(state):
    probe = _mapping(state["mine_survival"].get("engagement_probe"))
    identity = _mapping(probe.get("target")).get("id")
    start = _point(state["player"], state["map_id"])
    if (not identity or not start or probe.get("visit_id") != _site(state)[1]
            or _number(probe.get("control_epoch")) != state["control_epoch"]):
        return False
    return any(row.get("id") == identity and _number(row.get("health"))
               and (point := _monster_point(_mapping(row.get("target")), state["map_id"])) is not None
               and _near_threat(start, point) for row in _rows(state["mining"].get("monsters")) or ())


def _local_work(before, after):
    def progress(state):
        watch = state["mine_survival"]
        return (
            _number(_mapping(watch.get("combat")).get("confirmed_hits")) or 0,
            _number(_mapping(watch.get("shell_pickaxe")).get("hits_used")) or 0,
            len(_rows(_mapping(watch.get("food")).get("consumption")) or ()),
        )

    return any(new > old for old, new in zip(progress(before), progress(after)))


def _work_key(tool, args):
    if tool == "mine_survival":
        return tool, args["mode"], None
    return route_target(tool, args)


@dataclass
class _Journey:
    """Only real effects change the next plan. Waiting and polling never spend actions."""

    limits: MineDescentLimits
    anchor: Data
    allowance: int
    actions: int = 0
    hits: int = 0
    renewals: int = 0
    failures: Counter = field(default_factory=Counter)
    closest: dict = field(default_factory=dict)
    steps: Counter = field(default_factory=Counter)
    coal: set[str] = field(default_factory=set)
    defended: bool = False
    pending: Data | None = None
    receipt: Data | None = None

    def _approached(self, key, before, receipt, after):
        # A stopped walk may have reached its stand. Credit only a new best
        # distance in this visit, never motion back and forth or an unverified tile.
        target = key[2]
        location = before["map_id"]
        start = _point(before["player"], location)
        end = _point(after["player"], location)
        if target is None or start is None or end is None or end != _point(_mapping(receipt.get("position")), location):
            return False

        def distance(p):
            return abs(target[0] - p[0]) + abs(target[1] - p[1])

        current, reached = distance(start), distance(end)
        best = min(self.closest.get(key, current), current)
        self.closest[key] = min(best, reached)
        return reached < best

    def note(self, intent, receipt, after, outcome, hits):
        tool, args, before = (intent["evidence"][key] for key in ("tool", "arguments", "before"))
        self.actions += 1
        self.hits += hits
        # A battle or serving changed the conditions of the next attempt,
        # even if it preempted the entire command. Motion alone can oscillate.
        progressed = _local_work(before, after)
        if progressed:
            self.steps.clear()
            self.failures.clear()
        if outcome == "renewed":
            self.renewals += 1
        elif outcome == "arrived":
            self.defended = False
            self.coal.clear()
            self.closest.clear()
            self.failures.clear()
            self.steps.clear()
        elif outcome == "defended":
            self.defended = True
        elif outcome in {"damaged", "cleared", "opened", "collected"}:
            self.steps.clear()
            self.failures.pop(_work_key(tool, args), None)
            if outcome == "opened":
                self.coal.update(guid for guid in receipt["after"].get("drop_ids", ()) if _guid(guid))
        elif not progressed:
            if tool == "move_to":
                self.steps[self.step_key(before, args)] += 1
            else:
                key = _work_key(tool, args)
                if outcome == "not_invoked" and self._approached(key, before, receipt, after):
                    self.failures.pop(key, None)
                else:
                    self.failures[key] += 1
        if self.actions > self.limits.max_actions or self.hits > self.limits.max_hits or self.renewals > self.allowance:
            raise SeasonPaused("mine_session_budget")
        self.anchor, self.pending, self.receipt = after, None, None

    @staticmethod
    def step_key(state, args):
        return tuple(obj[axis] for obj in (state["player"], args["target"]) for axis in ("x", "y"))

    def renewal(self):
        if self.failures["mine_survival", "renew", None] >= 2:
            raise SeasonPaused("mine_session_no_progress")
        if self.renewals >= self.allowance:
            raise SeasonPaused("mine_survival_lease_short")
        return PlannedAction(None, "mine_survival", {"mode": "renew", "lease_seconds": 120})

    def decision(self, state):
        limits = self.limits
        watch = state["mine_survival"]
        # Completion is an observation, not another authorized action. A
        # final reward may have used the very last step or most of the lease.
        terminal = _site(state)[0] == limits.finish_floor
        if self.actions >= limits.max_actions and not terminal:
            raise SeasonPaused("mine_session_budget")
        if not terminal and watch["remaining_ms"] < 26_000:
            clock = _clock_minutes(state.get("game_time"))
            if clock is None or clock >= _clock_minutes(limits.finish_by):
                raise SeasonPaused("mine_descent_time_limit")
            return self.renewal()
        reserved = limits.shell_pickaxe.max_hits if limits.shell_pickaxe else 0
        avoided = {key for key, count in self.failures.items() if count >= 2}
        avoided.update(("move_to", None, (x, y)) for x, y, _, _ in self.steps)
        action = _choose(state, limits, frozenset(_VISIT_TOOLS), actions_left=limits.max_actions - self.actions,
                         hits_left=limits.max_hits - reserved - self.hits, tried=set(), interruption_threats=set(),
                         avoided=avoided, defended_ladder=self.defended, stage_targets=True,
                         settled_interruption=watch.get("interrupted_operation_id"), coal_drops=frozenset(self.coal))
        if action:
            if action.tool == "mine_transition":
                check_mine_occupancy(state, action.arguments["destination_level"])
            if self.actions >= limits.max_actions:
                raise SeasonPaused("mine_session_budget")
            if watch["remaining_ms"] < 26_000:
                return self.renewal()
            if action.tool == "move_to" and self.steps[self.step_key(state, action.arguments)] >= 2:
                raise SeasonPaused("mine_session_no_progress")
            if action.tool != "move_to" and self.failures[_work_key(action.tool, action.arguments)] >= 2:
                raise SeasonPaused("mine_session_no_progress")
        return action


def _replay(records, limits):
    opening = records[0]["evidence"]
    if opening.get("runtime") != SESSION or opening.get("limits") != limits.document():
        raise SeasonPaused("mine_supervisor_task_changed")
    trip = _Journey(limits, opening["after"], opening["renewals"])
    if _site(trip.anchor)[0] != limits.start_floor or _execution(trip.anchor).get("serial") != 0:
        raise SeasonPaused("mine_session_start_unverified")
    seen = set()
    for row in records[1:]:
        phase, evidence, op = row["status"], row["evidence"], row["operation_id"]
        if phase == "paused":
            continue
        if phase == "intent":
            if trip.pending or not op or op in seen:
                raise SeasonPaused(_UNCERTAIN)
            _continuity(trip.anchor, evidence["before"], limits)
            seen.add(op)
            trip.pending = row
        elif phase == "completed":
            if trip.pending:
                raise SeasonPaused(_UNCERTAIN)
            _continuity(trip.anchor, evidence["after"], limits)
            trip.anchor = evidence["after"]
        elif not trip.pending or trip.pending["operation_id"] != op:
            raise SeasonPaused(_UNCERTAIN)
        elif phase == "receipt" and trip.receipt is None:
            trip.receipt = evidence["receipt"]
        elif phase in {"observed", "deferred"} and trip.receipt:
            receipt, outcome, hits = _resolve(trip.pending, trip.receipt, evidence["after"], limits)
            if evidence["outcome"] != outcome or evidence["hits"] != hits:
                raise SeasonPaused(_UNCERTAIN)
            trip.note(trip.pending, receipt, evidence["after"], outcome, hits)
        else:
            raise SeasonPaused(_UNCERTAIN)
    return trip


def _complete(state, limits):
    floor, _ = _site(state)
    special = _SPECIAL_REWARDS.get(floor)
    if (floor != limits.finish_floor or any(row.get("state") == "available" for row in state["mining"]["rewards"])
            or special and _special_reward_claimed(state["mining"].get("special_reward"), special) is not True):
        raise SeasonPaused("mine_session_goal_unverified")
    return {"status": "completed", "floor": floor, "game_date": state["game_date"]}


def completed_session(records, limits):
    return _complete(_replay(records, limits).anchor, limits)


class MineSession(SeasonLoop):
    """Keep the same authorization, journal and movement budget through all local events."""

    def start(self, frame, goals, limits, renewals):
        if not _guid(_execution(frame).get("authorization_id")) or _execution(frame).get("serial") != 0:
            raise SeasonPaused("mine_execution_bridge_required")
        self._append([], frame, "started", after=_checkpoint(frame), goals=goals.model_dump(mode="json"), runtime=SESSION,
                     objective=limits.objective, limits=limits.document(), renewals=renewals,
                     shell_pickaxe=limits.document().get("shell_pickaxe"))

    async def _read(self, tool, args):
        payload = await super()._read(tool, args)
        if self.mode == "live" and payload.get("backend") != "live":
            raise SeasonPaused("live_source_unverified")
        frame = _mapping(payload.get("observation"))
        if not frame or not _mapping(frame.get("player")):
            raise SeasonPaused("observation_incomplete")
        return payload

    async def _settled_frame(self, anchor, limits):
        end = monotonic() + 48
        previous = anchor
        missed = 0
        for _ in range(240):
            try:
                frame = await self._observe()
                if frame["seq"] == previous["seq"] and frame == previous:
                    raise SeasonPaused("stale_observation")
            except SeasonPaused as error:
                # Retry the passive read only. Scope checks and the command
                # that led here always stay outside this retry boundary.
                if (str(error) in {"live_source_unverified", "player_takeover", "session_changed", "control_changed"}
                        or missed >= 3 or monotonic() >= end):
                    raise
                await asyncio.sleep(self.observe_interval * (2 ** missed))
                missed += 1
                continue
            missed = 0
            self._guard(previous, frame, resume=True)
            if _scope(anchor, frame, limits):
                return frame
            if monotonic() >= end:
                break
            previous = frame
            await asyncio.sleep(self.observe_interval)
        raise SeasonPaused("mine_session_world_busy")

    async def _plan(self, trip):
        # Short-lived observation faults and changing candidates have the same
        # read-only recovery. Never send a decision computed from an old map.
        previous = None
        reason = "mine_session_unstable"
        started = monotonic()
        last = trip.anchor
        limit, seconds = 32, 12
        for attempt in range(192):
            current = await self._settled_frame(last, trip.limits)
            _continuity(trip.anchor, current, trip.limits)
            if current["control_epoch"] != last["control_epoch"]:
                # Local combat or food can occupy longer than the planning
                # window. Give the new world a fresh pair of reads.
                previous = None
                started = monotonic()
                limit, seconds = attempt + 32, 12
            last = current
            try:
                candidate = trip.decision(current)
            except SeasonPaused as error:
                reason = str(error)
                if reason in {"mine_session_budget", "mine_survival_lease_short", "mine_descent_time_limit",
                              "mine_descent_health_limit", "mine_descent_hit_budget", "mine_session_no_progress"}:
                    raise
                previous = None
                # A quiet frame between native interventions is not the end
                # of an encounter. Extend only the read budget, never a write.
                if _local_target(current):
                    limit, seconds = 192, 48
                await asyncio.sleep(self.observe_interval)
            else:
                if previous and previous[0] == candidate and previous[1] == current["control_epoch"]:
                    return current, candidate
                previous = candidate, current["control_epoch"]
            if attempt + 1 >= limit or monotonic() - started >= seconds:
                break
        raise SeasonPaused(reason)

    async def drive(self, limits):
        records = self.records()
        trip = _replay(records, limits)
        if records[-1]["status"] == "completed":
            return _complete(trip.anchor, limits)
        try:
            while True:
                if not trip.pending:
                    frame, action = await self._plan(trip)
                    if action is None:
                        result = _complete(frame, limits)
                        self._append(records, frame, "completed", after=_checkpoint(frame))
                        return result
                    args = dict(action.arguments, operation_id=uuid4().hex,
                                session_id=frame["session_id"], control_epoch=frame["control_epoch"])
                    entry = {"goal_id": None, "operation_id": args["operation_id"],
                             "metadata": {"mine_descent": {"limits": limits.document()}}}
                    trip.pending = self._append(records, frame, "intent", before=_checkpoint(frame), intent=entry,
                                                tool=action.tool, arguments=args)
                    try:
                        trip.receipt = await self._call(action.tool, args)
                    except SeasonPaused as error:
                        if str(error) not in {"missing_structured_result", "mine_supervisor_unresponsive", "mine_supervisor_mcp_error"}:
                            raise
                        # Keep the original intent pending. Only the game's
                        # matching terminal command below can supply a reply.
                    else:
                        self._append(records, frame, "receipt", intent=trip.pending, receipt=trip.receipt)
                before = trip.pending["evidence"]["before"]
                after = await self._settled_frame(before, limits)
                receipt, outcome, hits = _resolve(trip.pending, trip.receipt, after, limits)
                if trip.receipt is None:
                    self._append(records, before, "receipt", intent=trip.pending, receipt=receipt, recovered=True)
                status = "deferred" if outcome in {"not_invoked", "unchanged", "gone"} else "observed"
                self._append(records, after, status, intent=trip.pending, after=_checkpoint(after), outcome=outcome,
                             hits=hits, verified_by=SESSION, tool=trip.pending["evidence"]["tool"])
                trip.note(trip.pending, receipt, after, outcome, hits)
        except _JournalChanged:
            return {"status": "paused", "reason": "journal_changed"}
        except SeasonPaused as error:
            anchor = trip.pending["evidence"]["before"] if trip.pending else trip.anchor
            self._append(records, anchor, "paused", intent=trip.pending, reason=str(error))
            return {"status": "paused", "reason": str(error), "game_date": anchor["game_date"],
                    "floor": _site(anchor)[0], "operation_id": trip.pending["operation_id"] if trip.pending else None}
