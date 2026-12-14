"""A typed local planner veto can be retried without recording a write."""

from copy import deepcopy

import pytest

import stardew_agent.season_mine_descent as descent
from stardew_agent.season_loop import SeasonPaused

from test_season_mine_bounded_recovery import LIMITS, PreflightWorld, waits
from test_season_mine_descent import GOALS, host


LOCAL_VETO = "fixture_new_local_visibility_veto"


@pytest.mark.anyio
@pytest.mark.parametrize("at_preflight", [False, True])
async def test_unlisted_local_veto_replans_before_any_intent(tmp_path, waits, monkeypatch, at_preflight):
    world = PreflightWorld(changes=0)
    native = descent._choose
    failure = getattr(descent, "_LocalMineReplan", SeasonPaused)
    journal = tmp_path / "mine.sqlite"
    chosen = []

    def choose(frame, *args, **kwargs):
        if world.reads == (2 if at_preflight else 1):
            assert all(row["status"] != "intent" for row in loop.records())
            world.state["mining"]["nodes"].pop(0)
            raise failure(LOCAL_VETO)
        action = native(frame, *args, **kwargs)
        if action is not None:
            chosen.append((frame["seq"], action.arguments["target_id"]))
        return action

    # The alternate remains after the first cut, and normal native processing
    # uncovers the ladder when that alternate is mined.
    original_call = world.call

    async def call(tool, args):
        result = await original_call(tool, args)
        if tool == "mine_node" and args["target_id"] == "farther":
            world.ladder()
        return result

    world.call = call
    loop = host(world, journal, LIMITS)
    monkeypatch.setattr(descent, "_choose", choose)
    result = await loop.run(deepcopy(GOALS))
    assert result["status"] == "completed", (result, world.reads, chosen, world.writes)
    assert [args["target_id"] for _, tool, args in world.writes if tool == "mine_node"] == ["farther"]
    assert len({seq for seq, target in chosen if target == "farther"}) >= 2
    assert all(row["operation_id"] is None for row in loop.records() if row["status"] == "paused")


@pytest.mark.anyio
@pytest.mark.parametrize("oscillating", [False, True])
async def test_persistent_or_oscillating_veto_does_not_restart_the_read_budget(tmp_path, waits, monkeypatch, oscillating):
    world = PreflightWorld(changes=0)
    native = descent._choose

    def choose(frame, *args, **kwargs):
        if not oscillating or world.reads % 2:
            raise descent._LocalMineReplan(LOCAL_VETO)
        return native(frame, *args, **kwargs)

    monkeypatch.setattr(descent, "_choose", choose)
    loop = host(world, tmp_path / "mine.sqlite", LIMITS)
    result = await loop.run(GOALS)
    assert result["reason"] == "mine_descent_no_progress", result
    assert waits == [0.2, 0.5, 1] and world.reads <= 8 and not world.writes
    assert not any(row["status"] == "intent" for row in loop.records())


@pytest.mark.anyio
async def test_missing_target_rows_recover_but_missing_inventory_stops(tmp_path, waits):
    for field in ("nodes", "inventory"):
        world = PreflightWorld(changes=0)
        original = world.call

        async def call(tool, args):
            response = await original(tool, args)
            if tool == "observe" and world.reads == 1:
                frame = response["observation"]
                if field == "nodes":
                    frame["mining"].pop("nodes")
                else:
                    frame.pop("inventory")
            return response

        world.call = call
        result = await host(world, tmp_path / f"{field}.sqlite", LIMITS).run(GOALS)
        if field == "nodes":
            assert result["status"] == "completed"
            assert len(world.writes) == 2
        else:
            assert result["reason"] == "mine_descent_targets_unverified"
            assert world.reads == 1 and not world.writes
    assert waits == [0.2]


@pytest.mark.anyio
async def test_deadline_expiry_prevents_the_next_read_and_all_writes(tmp_path, monkeypatch):
    world = PreflightWorld(changes=0)
    now = 100.0

    async def sleep(_seconds):
        nonlocal now
        now += descent._CLEARANCE_INITIAL_SECONDS + 0.01

    def choose(*args, **kwargs):
        raise descent._LocalMineReplan(LOCAL_VETO)

    monkeypatch.setattr(descent, "monotonic", lambda: now)
    monkeypatch.setattr(descent.asyncio, "sleep", sleep)
    monkeypatch.setattr(descent, "_choose", choose)
    result = await host(world, tmp_path / "mine.sqlite", LIMITS).run(GOALS)
    assert result["reason"] == "mine_descent_no_progress"
    assert world.reads == 1 and not world.writes


@pytest.mark.anyio
@pytest.mark.parametrize("unsafe_read", [2, 3])
@pytest.mark.parametrize(("change", "reason"), [
    ("takeover", "control_changed"),
    ("save", "save_mismatch"),
    ("session", "session_changed"),
    ("visit", "mine_descent_local_replan_changed"),
    ("menu", "mine_descent_control_unverified"),
    ("authorization", "mine_descent_local_replan_changed"),
    ("resources", "mine_descent_local_replan_changed"),
])
async def test_local_veto_never_crosses_a_fence(tmp_path, waits, monkeypatch, change, reason, unsafe_read):
    world = PreflightWorld(changes=0)
    native, original = descent._choose, world.call

    def choose(frame, *args, **kwargs):
        if world.reads == 1:
            raise descent._LocalMineReplan(LOCAL_VETO)
        return native(frame, *args, **kwargs)

    async def call(tool, args):
        response = await original(tool, args)
        if tool == "observe" and world.reads == unsafe_read:
            frame = response["observation"]
            if change == "takeover":
                frame["control_epoch"] += 1
            elif change == "save":
                frame["save_key"] = "new-save"
            elif change == "session":
                frame["session_id"] = "new-session"
            elif change == "visit":
                frame["mining"]["visit_id"] = "new-visit"
            elif change == "menu":
                frame["menu"] = "DialogueBox"
            elif change == "authorization":
                frame["mine_survival"]["food"] = {"food_allowlist": [{"item_id": "(O)424", "reserve": 0}]}
            elif change == "resources":
                frame["player"]["energy"] -= 1
        return response

    world.call = call
    monkeypatch.setattr(descent, "_choose", choose)
    loop = host(world, tmp_path / "mine.sqlite", LIMITS)
    assert (await loop.run(GOALS))["reason"] == reason
    assert waits == [0.2] and world.reads == unsafe_read and not world.writes
    assert not any(row["status"] == "intent" for row in loop.records())


@pytest.mark.anyio
@pytest.mark.parametrize("reason", [LOCAL_VETO, "mine_descent_limits_changed", "mine_descent_hit_budget"])
async def test_ordinary_pauses_are_not_retryable_by_reason_or_missing_operation(tmp_path, waits, monkeypatch, reason):
    world = PreflightWorld(changes=0)

    def choose(*args, **kwargs):
        raise SeasonPaused(reason)

    monkeypatch.setattr(descent, "_choose", choose)
    result = await host(world, tmp_path / "mine.sqlite", LIMITS).run(GOALS)
    assert result["reason"] == reason and result["operation_id"] is None
    assert not waits and world.reads == 1 and not world.writes


@pytest.mark.anyio
async def test_local_replan_does_not_retry_an_unresolved_write(tmp_path, waits):
    world = PreflightWorld(changes=0)
    original = world.call

    async def call(tool, args):
        response = await original(tool, args)
        if tool == "mine_node":
            response.update(status="unknown", reason=LOCAL_VETO)
        return response

    world.call = call
    journal = tmp_path / "mine.sqlite"
    first = await host(world, journal, LIMITS).run(GOALS)
    second = await host(world, journal, LIMITS).run(GOALS)
    assert first["status"] == second["status"] == "paused" and first["operation_id"] == second["operation_id"]
    assert first["operation_id"] == world.writes[0][2]["operation_id"]
    assert not waits and len(world.writes) == 1


@pytest.mark.anyio
async def test_programming_error_still_propagates(tmp_path, waits, monkeypatch):
    world = PreflightWorld(changes=0)

    def choose(*args, **kwargs):
        raise TypeError("fixture planning bug")

    monkeypatch.setattr(descent, "_choose", choose)
    with pytest.raises(TypeError, match="fixture planning bug"):
        await host(world, tmp_path / "mine.sqlite", LIMITS).run(GOALS)
    assert not waits and not world.writes
