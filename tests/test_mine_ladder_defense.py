"""Prove the observed route obstruction before requesting scoped local defense."""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from stardew_agent.mcp_server import MINE_SURVIVAL_TOOL

from test_mcp_server import connect
from test_season_mine_descent import GOALS, LIMITS, TOOLS, DescentWorld, host, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["cleared", "still_blocked", "refused", "takeover", "wrong_target",
                                 "geometry", "unobserved", "legacy", "alternative", "lost_transport", "budget",
                                 "previous_visit", "native_blocked"])
async def test_ladder_fight_requires_observed_geometry_and_never_replays_request(tmp_path, case):
    world = DescentWorld()
    world.reenter(84)
    state = world.state
    world.ladder()
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, recovered_epoch=None, interrupted_operation_id=None, reason=None)
    if case != "legacy":
        watch["ladder_defense_supported"] = True
    if case == "previous_visit":
        watch["ladder_defense"] = {"visit_id": "previous-visit", "state": "cleared"}
    state["mining"]["monsters"] = [{"id": "threat", "health": 120, "target": tile(84, 6, 2)}]
    if case == "geometry":
        state["tiles"][-1]["route_passable"] = False
    elif case == "unobserved":
        state["tiles"].pop()
    elif case == "alternative":
        state["mining"]["transitions"].append(
            {"id": "alternate", "kind": "ladder_down", "target": tile(84, 3, 1), "destination_level": 85},
        )
    native = world.call
    registered = None
    polls = 0

    async def call(tool, args):
        nonlocal registered, polls
        if tool == "observe" and registered is not None:
            polls += 1
            defense = watch["ladder_defense"]
            if polls == 1:
                if case == "lost_transport":
                    raise ConnectionError("lost first observation after registration")
                if case == "wrong_target":
                    defense["target_id"] = "different"
                elif case == "native_blocked":
                    defense.update(state="blocked", reason="ladder_route_unknown")
                elif case == "takeover":
                    state["control_epoch"] = 3
                    watch["recovered_epoch"] = 3
                    defense["state"] = "cleared"
                elif case != "refused":
                    state["control_epoch"] = 1
                    watch.update(state="defending", reason="approaching_threat", remaining_ms=59_000)
                    defense["state"] = "engaging"
            if polls == 2 and case in {"cleared", "still_blocked", "lost_transport", "budget", "previous_visit"}:
                state["control_epoch"] = 2
                watch.update(state="watching", recovered_epoch=2, reason=None, remaining_ms=58_000)
                defense["state"] = "cleared"
                if case != "still_blocked":
                    state["mining"]["monsters"] = []
        if tool != "mine_survival":
            return await native(tool, args)
        assert registered is None and args["mode"] == "defend_ladder"
        registered = args
        world.writes.append((84, tool, deepcopy(args)))
        defense = {key: args[key] for key in ("operation_id", "target_id", "target", "visit_id", "destination_level")}
        defense.update(requested_epoch=0, state="armed", reason=None)
        watch["ladder_defense"] = defense
        return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch")},
                "status": "failed" if case == "refused" else "succeeded",
                "reason": "native_unreachable" if case == "refused" else "mine_ladder_defense_armed",
                "after": {"ladder_defense": deepcopy(defense)}}

    world.call = call
    limits = replace(LIMITS, start_floor=84, finish_floor=85, objective="depth",
                     max_actions=1 if case == "budget" else LIMITS.max_actions)
    journal = tmp_path / "ladder-defense.sqlite"
    tools = TOOLS | {"mine_survival"}
    loop = host(world, journal, limits, tools=tools)
    result = await loop.run(GOALS)
    if case == "lost_transport":
        assert result["reason"] == "disconnected" and result["operation_id"] == registered["operation_id"]
        loop = host(world, journal, limits, tools=tools)
        result = await loop.run(GOALS, resume_control=True)
    if case in {"cleared", "alternative", "lost_transport", "previous_visit"}:
        assert result["status"] == "completed"
        if case == "alternative":
            assert [args["target_id"] for _, _, args in world.writes] == ["alternate"]
        else:
            assert [tool for _, tool, _ in world.writes] == ["mine_survival", "mine_transition"]
            assert world.writes[-1][2]["operation_id"] != registered["operation_id"]
            assert world.writes[-1][2]["control_epoch"] == 2
    elif case in {"geometry", "unobserved", "legacy"}:
        assert not world.writes
        if case == "legacy":
            assert result["reason"] == "mine_descent_local_clearance_timeout"
            assert any(row["evidence"].get("reason") == "mine_descent_ladder_threat_blocked" for row in loop.records())
        else:
            assert result["reason"] == "mine_descent_ladder_route_unverified"
    else:
        assert [tool for _, tool, _ in world.writes] == ["mine_survival"]
        assert result["reason"] == {
            "budget": "mine_descent_action_budget",
            "still_blocked": "mine_descent_local_clearance_timeout",
            "native_blocked": "ladder_route_unknown",
        }.get(case, "mine_descent_ladder_defense_unverified")
        assert world.state["mining"]["floor"] == 84


def test_ladder_defense_schema_requires_scoped_target_and_accepts_no_lease_parameters():
    validate = Draft202012Validator(MINE_SURVIVAL_TOOL.inputSchema).is_valid
    action = {"session_id": "mine", "control_epoch": 10, "operation_id": "clear-ladder", "mode": "defend_ladder",
              "visit_id": "visit-84", "target_id": "ladder", "target": tile(84, 23, 9), "destination_level": 85}
    assert validate(action)
    assert not validate({**action, "mode": "disable"})
    assert not validate({**action, "lease_seconds": 30})
    for key in ("visit_id", "target_id", "target", "destination_level"):
        assert not validate({name: value for name, value in action.items() if name != key})


@pytest.mark.anyio
async def test_stdio_ladder_defense_passes_target_and_scope_in_action_args():
    keys = {"session_id": "mine", "control_epoch": 10, "operation_id": "defend-once"}
    scope = {"mode": "defend_ladder", "visit_id": "visit-84", "target_id": "ladder",
             "target": tile(84, 23, 9), "destination_level": 85}
    requests = []

    async def fixture(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            writer.write((json.dumps({"schema": 1, "status": "succeeded", "reason": "mine_ladder_defense_armed",
                                      **keys}) + "\n").encode())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(fixture, "127.0.0.1", 0) as listener:
        async with connect(env={"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1])}) as client:
            result = await client.call_tool("mine_survival", {**keys, **scope})
            assert not result.isError
    sent, = requests
    assert sent["op"] == "mine_survival" and sent["target"] is None and sent["poll"] is False
    assert sent["action_args"] == scope
