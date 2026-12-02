"""Exercise the installed MCP command over real stdio pipes."""

import asyncio
import json
import shutil
import socket
import sysconfig
from contextlib import asynccontextmanager

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def connect(*args, env=None):
    command = shutil.which("stardew-mcp", path=sysconfig.get_path("scripts"))
    assert command, "the installed package must expose stardew-mcp"
    params = StdioServerParameters(command=command, args=list(args), env=env)
    async with asyncio.timeout(30):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                handshake = await client.initialize()
                assert handshake.serverInfo.name == "stardew-mcp"
                yield client


async def test_client_can_read_the_fake_farm():
    async with connect("--backend", "fake") as client:
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == {"observe", "doctor"}
        assert all(tool.annotations.readOnlyHint is True for tool in tools)

        diagnostic = await client.call_tool("doctor", {})
        assert not diagnostic.isError
        assert diagnostic.structuredContent["backend"] == "fake"

        target = {"map_id": "Farm", "x": 80, "y": 22}
        reply = await client.call_tool("observe", {"targets": [target]})
        assert not reply.isError
        payload = reply.structuredContent
        assert json.loads(reply.content[0].text) == payload
        assert payload["backend"] == "fake"
        farm = payload["observation"]
        assert farm["map_id"] == "Farm"
        seeds = next(row for row in farm["inventory"]["items"] if row["item_id"] == "472")
        assert seeds["name"] == "防风草种子" and seeds["quantity"] == 15
        tiles = {(tile["x"], tile["y"]): tile for tile in farm["tiles"]}
        assert tiles[(64, 16)]["watered"] is False
        assert tiles[(80, 22)]["watered"] is None


async def test_default_live_mode_remains_discoverable_with_invalid_bridge_config():
    async with connect(env={"STARDEW_BRIDGE_PORT": "invalid"}) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == {"observe", "doctor"}
        report = await client.call_tool("doctor", {})
        assert not report.isError  # Diagnosis succeeded and describes the configuration issue.
        assert report.structuredContent["status"] == "config_invalid"
        reply = await client.call_tool("observe", {})
        assert reply.isError
        assert reply.structuredContent["backend"] == "live"
        assert reply.structuredContent["status"] == "config_invalid"
        assert "observation" not in reply.structuredContent


async def test_live_diagnosis_keeps_game_and_protocol_status_distinct():
    # Reserve a loopback port without listening so this test never reads a player's game.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        async with connect(env={"STARDEW_BRIDGE_PORT": str(reserved.getsockname()[1])}) as client:
            diagnosis = await client.call_tool("doctor", {})
            assert not diagnosis.isError
            report = diagnosis.structuredContent
            assert report["backend"] == "live" and report["ok"] is False
            assert report["bridge"]["connected"] is False
            reply = await client.call_tool("observe", {})
            assert reply.isError
            assert reply.structuredContent["status"] == "bridge_unavailable"


async def test_invalid_arguments_and_wrong_map_leave_the_session_usable():
    async with connect("--backend", "fake") as client:
        invalid = await client.call_tool("observe", {"targets": [{"x": 1, "y": "bad"}]})
        assert invalid.isError
        extra = await client.call_tool("doctor", {"unexpected": True})
        assert extra.isError
        wrong_map = await client.call_tool("observe", {"targets": [{"map_id": "Town", "x": 1, "y": 2}]})
        assert wrong_map.isError
        assert wrong_map.structuredContent["reason"] == "invalid_target"
        assert not (await client.call_tool("observe", {})).isError
