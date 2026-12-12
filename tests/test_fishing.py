import asyncio
import json

import pytest
from test_mcp_server import connect


@pytest.mark.parametrize(("command", "fields", "checked_field", "below_minimum"), [
    ("fish_once", {
        "stand_x": 30, "stand_y": 37, "rod_slot": 1, "rod_id": "(T)FiberglassRod",
        "cast_power": 75, "bite_timeout_seconds": 20,
    }, "cast_power", 9.0),
    ("crab_pot_bait", {"source_slot": 2, "item_id": "(O)685", "quality": 0}, "source_slot", -1.0),
], ids=["cast", "bait"])
def test_fishing_integer_arguments_match_the_game_bridge(command, fields, checked_field, below_minimum):
    requests = []

    async def game_bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            writer.write(json.dumps({
                "schema": 1, "operation_id": request["operation_id"], "status": "succeeded",
            }).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def call():
        async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            async with connect("--backend", "live", "--bridge", "agentcontrol", env={
                "STARDEW_BRIDGE_PORT": str(port),
            }) as client:
                arguments = {
                    "session_id": "save-session", "control_epoch": 0, "operation_id": "one-action",
                    "target": {"map_id": "Beach", "x": 30, "y": 40},
                    **{key: float(value) if type(value) is int else value for key, value in fields.items()},
                }
                for invalid in (fields[checked_field] + 0.5, True, below_minimum):
                    assert (await client.call_tool(command, {**arguments, checked_field: invalid})).isError
                assert not requests
                assert not (await client.call_tool(command, arguments)).isError

    asyncio.run(call())

    request, = requests
    assert request["op"] == command
    assert request["action_args"] == fields
    assert {key: type(value) for key, value in request["action_args"].items()} == {
        key: type(value) for key, value in fields.items()
    }
