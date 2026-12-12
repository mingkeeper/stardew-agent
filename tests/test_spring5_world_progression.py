"""Exercise the Spring 5 discovery and entry contract over MCP stdio."""

import asyncio
import json

import pytest

from test_mcp_server import anyio_backend, connect

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(("town_raining", "intro_seen", "old_bridge"), [
    (False, False, False),
    (True, False, False),
    (False, True, False),
    (None, False, False),
    (False, False, True),
], ids=["dry-town", "rain-in-town", "intro-seen", "town-weather-unavailable", "old-bridge"])
async def test_spring5_town_intro_observation_before_entry(town_raining, intro_seen, old_bridge):
    town = {"map_id": "Town", "x": 0, "y": 54}
    stop = {"map_id": "BusStop", "x": 44, "y": 23}
    exit_to_town = {
        "id": "exit:44:22", "kind": "warp", "available": True,
        "target": {**stop, "y": 22}, "destination": town,
    }
    entered_town = False
    requests = []
    progression = {"community_center_available": intro_seen, "route": "undecided"}
    if not old_bridge:
        progression.update(community_center_intro_seen=intro_seen, community_center_town_raining=town_raining)

    async def bridge(reader, writer):
        nonlocal entered_town
        try:
            request = json.loads(await reader.readline())
            requests.append(request["op"])
            event_active = entered_town and town_raining is False and not intro_seen
            if request["op"] == "observe":
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1,
                    "extra_actions": ["travel_to", "event_choose", "bundle_donate", "mine_transition"],
                    "save_key": "spring5-fixture", "session_id": "spring5", "control_epoch": 0,
                    "seq": 2 if entered_town else 1,
                    "game_date": {"year": 1, "season": "spring", "day": 5}, "game_time": 900,
                    "player": {**(town if entered_town else stop), "farmer_id": "Fixture"},
                    "exits": [] if entered_town else [exit_to_town],
                    "inventory": [], "tiles": [],
                    "social": {
                        "event_state": {"active": event_active, "event_id": "611439" if event_active else None},
                        "progression": progression,
                    },
                }
            else:
                assert request["op"] == "travel_to" and request["target"] == town
                entered_town = True
                event_active = town_raining is False and not intro_seen
                reply = {
                    "schema": 1, "operation_id": request["operation_id"], "position": town,
                    "route": [exit_to_town], "status": "failed" if event_active else "succeeded",
                    "reason": "player_busy" if event_active else "arrived",
                }
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1])}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            start = (await client.call_tool("observe")).structuredContent["observation"]
            assert start["game_date"] == "Spring 5, Year 1" and start["game_time"] == 900
            assert start["map_id"] == "BusStop"
            assert start["exits"] == [exit_to_town]
            assert start["social"]["event_state"] == {"active": False, "event_id": None}
            observed = start["social"]["progression"]
            if old_bridge:
                assert "community_center_intro_seen" not in observed
                assert "community_center_town_raining" not in observed
            else:
                assert observed["community_center_intro_seen"] is intro_seen
                assert observed["community_center_town_raining"] is town_raining
            assert requests == ["observe"]
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert {"travel_to", "event_choose", "bundle_donate", "mine_transition"} <= tools

            if town_raining is None:
                return
            trip = await client.call_tool("travel_to", {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": "enter-town", "target": start["exits"][0]["destination"],
            })
            event_expected = town_raining is False and not intro_seen
            assert trip.structuredContent["reason"] == ("player_busy" if event_expected else "arrived")
            state = (await client.call_tool("observe")).structuredContent["observation"]
            assert state["social"]["event_state"]["event_id"] == ("611439" if event_expected else None)
