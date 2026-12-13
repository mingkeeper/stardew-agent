"""Authorization and native strike evidence for the optional mine shell pickaxe."""

from dataclasses import dataclass
from math import isfinite

from .host_economy import _context, _mapping, _number, _rows
from .season_loop import Data, SeasonPaused
from .season_mine_materials import _guid, _site

SHELL_PICKAXE_UNVERIFIED = "mine_descent_shell_pickaxe_unverified"


@dataclass(frozen=True)
class ShellPickaxeLimits:
    max_hits: int
    stamina_reserve: int


def valid_shell_pickaxe(raw: object) -> bool:
    return (isinstance(raw, dict) and raw.keys() == {"max_hits", "stamina_reserve"}
            and type(raw["max_hits"]) is int and 1 <= raw["max_hits"] <= 10
            and type(raw["stamina_reserve"]) is int and 0 <= raw["stamina_reserve"] <= 270)


def shell_pickaxe_authorized(snapshot: Data, config: Data) -> bool:
    return (snapshot.get("enabled") is True and _guid(snapshot.get("authorization_id"))
            and all(_number(snapshot.get(key)) == config[key] for key in config))


def _native_strike(event: Data, reserve: int) -> bool:
    before, after, cost = (event.get(key) for key in ("stamina_before", "stamina_after", "stamina_cost"))
    old, new = (_number(event.get(key)) for key in ("shell_before", "shell_after"))
    return (event.get("native_invoked") is True and (event.get("status"), event.get("reason")) == (
                "succeeded", "shell_pickaxe_hit",
            )
            and old is not None and old > 0 and new == old - 1
            and all(type(value) in (int, float) and isfinite(value) for value in (before, after, cost))
            and before >= after >= reserve and cost >= 0 and (cost == 0) == (before == after)
            and abs(after - (before - cost)) <= 0.001)


def shell_pickaxe_hits(frame: Data, config: Data | None, previous: Data | None = None) -> int:
    """Return the proved native hit count, with immutable authorization and history."""
    watch = _mapping(frame.get("mine_survival"))
    raw = watch.get("shell_pickaxe")
    snapshot = _mapping(raw)
    if config is None:
        if raw is not None and not (snapshot.get("enabled") is False and snapshot.get("authorization_id") is None):
            raise SeasonPaused("mine_descent_shell_pickaxe_not_authorized")
        return 0
    if watch.get("enabled") is not True or not shell_pickaxe_authorized(snapshot, config):
        raise SeasonPaused(SHELL_PICKAXE_UNVERIFIED)
    events = _rows(snapshot.get("strikes"))
    count = _number(snapshot.get("hits_used"))
    session = _context(frame)
    epoch, seq = _number(session[-1]), _number(frame.get("seq"))
    if (events is None or count is None or count != len(events) or count > config["max_hits"]
            or not all(isinstance(value, str) and value for value in session[:-1])
            or epoch is None or seq is None):
        raise SeasonPaused(SHELL_PICKAXE_UNVERIFIED)
    _, visit = _site(frame)
    visits = {visit}
    start = 0
    lower_epoch = 0
    if previous is not None:
        earlier = _mapping(_mapping(previous.get("mine_survival")).get("shell_pickaxe"))
        prior = _rows(earlier.get("strikes"))
        bound = _context(previous)
        lower_epoch, last_seq = _number(bound[-1]), _number(previous.get("seq"))
        if (not shell_pickaxe_authorized(earlier, config) or snapshot["authorization_id"] != earlier["authorization_id"]
                or prior is None or _number(earlier.get("hits_used")) != len(prior)
                or events[:len(prior)] != prior or session[:-1] != bound[:-1]
                or lower_epoch is None or lower_epoch > epoch or last_seq is None or last_seq > seq
                or (last_seq == seq and snapshot != earlier)):
            raise SeasonPaused(SHELL_PICKAXE_UNVERIFIED)
        start = len(prior)
        visits.add(_site(previous)[1])
    ids = set()
    targets = set()
    for index, event in enumerate(events):
        identity, generation = event.get("id"), _number(event.get("control_epoch"))
        strike_visit, target = event.get("visit_id"), event.get("target_id")
        if (not _guid(identity) or identity in ids or not _guid(target)
                or not isinstance(strike_visit, str) or not strike_visit or (strike_visit, target) in targets
                or generation is None or generation > epoch or not _native_strike(event, config["stamina_reserve"])):
            raise SeasonPaused(SHELL_PICKAXE_UNVERIFIED)
        if index >= start:
            if generation < lower_epoch or (previous is not None and strike_visit not in visits):
                raise SeasonPaused(SHELL_PICKAXE_UNVERIFIED)
            lower_epoch = generation
        ids.add(identity)
        targets.add((strike_visit, target))
    return count


def journal_shell_pickaxe_hits(state: Data, records: list[Data], config: Data | None) -> int:
    if config is None:
        return shell_pickaxe_hits(state, None)
    # Records may describe the same observation more than once, including the
    # earlier checkpoint of a resumed operation. Order by native sample number.
    frames = [frame for row in records for key in ("before", "observed", "defense_observed", "after")
              if isinstance(frame := row["evidence"].get(key), dict) and _number(frame.get("seq")) is not None]
    previous = None
    for frame in sorted(frames, key=lambda frame: frame["seq"]):
        shell_pickaxe_hits(frame, config, previous)
        previous = frame
    return shell_pickaxe_hits(state, config, previous)
