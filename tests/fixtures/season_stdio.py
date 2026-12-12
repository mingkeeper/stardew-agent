"""Synthetic gift-box state that survives loss of the MCP stdio process."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool


async def serve(path: Path) -> None:
    world = json.loads(path.read_text()) if path.exists() else {"seq": 0, "claims": []}
    target = {"map_id": "FarmHouse", "x": 7, "y": 4}
    gift_id = "starter_gift:7:4"
    server = Server("stardew-mcp")

    @server.list_tools()
    async def list_tools():
        return [Tool(name=name, inputSchema={"type": "object"}) for name in ("observe", "interact", "menu_choose")]

    @server.call_tool()
    async def call_tool(name, arguments):
        if name == "interact":
            assert arguments["object_id"] == gift_id
            world["claims"].append(arguments["operation_id"])
            path.write_text(json.dumps(world))
            os._exit(0)  # Commit the game effect, then drop the response and transport.
        if name == "menu_choose":
            world["menu_closed"] = True
            path.write_text(json.dumps(world))
            return {"status": "succeeded", "operation_id": arguments["operation_id"]}
        world["seq"] += 1
        path.write_text(json.dumps(world))
        claimed = bool(world["claims"])
        menu = claimed and not world.get("menu_closed")
        return {"ok": True, "backend": "fake", "observation": {
            "save_key": "fixture-save", "session_id": "fixture-session", "control_epoch": 0, "seq": world["seq"],
            "game_date": "Spring 1, Year 1", "game_time": 600, "map_id": "FarmHouse",
            "menu": "DialogueBox" if menu else None,
            "menu_state": {"id": "intro", "kind": "dialogue", "options": [{"id": "continue", "available": True}]} if menu else None,
            "player": {**target, "farmer_id": "fixture-farmer"}, "tiles": [{**target, "same_frame": True}],
            "inventory": {"items": [{"item_id": "(O)472", "quantity": 15}] if claimed else []},
            "interactions": [] if claimed else [{"id": gift_id, "kind": "starter_gift", "target": target,
                                                 "available": True}],
        }}

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1])))
