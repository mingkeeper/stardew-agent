import asyncio
import json

import pytest

from stardew_agent.backends.agentcontrol import _build_observation
from stardew_agent.backends.fake import FakeBackend
from stardew_agent.contracts import SPECIAL_COMMANDS, ActionRequest, CapabilityStatus
from stardew_agent.skills.special import SPECIAL_FIELDS, SPECIAL_TARGETS
from test_mcp_server import anyio_backend, connect

pytestmark = pytest.mark.anyio


def test_special_snapshot_is_optional_for_older_bridges():
    payload = {"player": {"farmer_id": "farmer", "map_id": "Saloon", "x": 8, "y": 8}}
    assert "special" not in _build_observation(payload).to_dict()
    payload["special"] = {"arcade": {"id": "arcade", "score": 23}, "entries": [], "furniture": []}
    assert _build_observation(payload).to_dict()["special"] == payload["special"]


def test_fake_reports_missing_special_actions_without_mutating_inventory():
    backend = FakeBackend()
    state = backend.observe()
    assert all(backend.capabilities().commands[name] == CapabilityStatus.MISSING for name in SPECIAL_COMMANDS)
    receipt = backend.action(ActionRequest(
        "arcade_input", state.session_id, state.control_epoch, "test",
        action_args={"arcade_id": "fake", "action": "exit", "milliseconds": 0},
    ))
    assert receipt["reason"] == "unsupported_op"
    assert backend.observe().inventory == state.inventory


async def test_special_stdio_schemas_forward_all_fields_with_one_operation_identity():
    calls = []
    target = {"map_id": "Saloon", "x": 8, "y": 8}
    expected_failures = {"museum_move": "display_blocked", "forge_apply": "materials_insufficient"}
    examples = {"source": target, "direction": "next"}
    base = {"session_id": "save", "control_epoch": 2}

    async def bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            calls.append(request)
            reason = expected_failures.get(request["op"], "completed")
            if request["op"] == "furniture_place" and not request["poll"]:
                if sum(row["op"] == "furniture_place" for row in calls) == 1:
                    return  # The game may already have applied the submission.
                status = "running"
            else:
                status = "failed" if request["op"] in expected_failures else "succeeded"
            writer.write((json.dumps({"schema": 1, "status": status, "reason": reason,
                                      "operation_id": request["operation_id"]}) + "\n").encode())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        port = str(listener.sockets[0].getsockname()[1])
        async with connect("--backend", "live", "--bridge", "agentcontrol", env={"STARDEW_BRIDGE_PORT": port}) as client:
            listing = {tool.name: tool.inputSchema for tool in (await client.list_tools()).tools}
            invalid = await client.call_tool("arcade_input", {
                **base, "operation_id": "invalid", "arcade_id": "arcade", "action": "jump", "milliseconds": 3001,
            })
            assert invalid.isError and not calls
            for name, fields in SPECIAL_FIELDS.items():
                common = {**base, "operation_id": name}
                params = {
                    key: examples.get(key, schema["enum"][0] if "enum" in schema else schema.get("minimum", "item"))
                    for key, schema in fields.items()
                }
                args = {**common, **params}
                if name in SPECIAL_TARGETS:
                    args["target"] = target
                assert set(listing[name]["required"]) == set(args)
                assert listing[name]["additionalProperties"] is False
                result = await client.call_tool(name, args)
                assert result.isError == (name in expected_failures)
                assert result.structuredContent["operation_id"] == name
                assert calls[-1]["action_args"] == params
                assert calls[-1].get("target") == args.get("target")

    place_calls = [row for row in calls if row["op"] == "furniture_place"]
    assert len(place_calls) == 3 and place_calls[0] == place_calls[1]
    assert place_calls[2] == {**place_calls[0], "poll": True}


@pytest.mark.parametrize("backend,bridge", [("fake", "agentcontrol"), ("live", "stardojo")])
async def test_special_tools_are_not_advertised_for_other_adapters(backend, bridge):
    async with connect("--backend", backend, "--bridge", bridge) as client:
        listed = {tool.name for tool in (await client.list_tools()).tools}
        assert listed.isdisjoint(SPECIAL_COMMANDS)
