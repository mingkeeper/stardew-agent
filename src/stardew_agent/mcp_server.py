"""以 MCP stdio 提供已实现的农场工具。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import Sequence
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import __version__
from .backends import BRIDGES, DEFAULT_BRIDGE, create_backend
from .backends.agentcontrol import BRIDGE_ENV
from .contracts import (
    ActionBackend, BackendError, DoctorStatus, FISHING_COMMANDS, GameBackend, TileRef, WRITE_COMMANDS,
    build_observation_envelope,
)
from .skills.farming import run_action
from .skills.fishing import FISHING_FIELDS, FISHING_TARGETS
from .skills.inventory import ECONOMY_FIELDS

TOOLS = (
    types.Tool(
        name="observe",
        description="读取当前地图、农夫、背包和地块。targets 可指定同一地图的绝对格坐标。水分 null 表示未知。",
        inputSchema={
            "type": "object",
            "properties": {
                "targets": {
                    "type": "array",
                    "maxItems": 16,
                    "uniqueItems": True,
                    "items": {
                        "type": "object",
                        "properties": {
                            "map_id": {"type": "string", "minLength": 1},
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                        },
                        "required": ["map_id", "x", "y"],
                        "additionalProperties": False,
                    },
                },
            },
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(readOnlyHint=True),
    ),
    types.Tool(
        name="doctor",
        description="检查所选后端。live 报告游戏进程、模组连接、存档和字段缺口，fake 报告离线示例的状态。",
        inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
        annotations=types.ToolAnnotations(readOnlyHint=True),
    ),
)


def _action_tool(name: str, description: str) -> types.Tool:
    properties = {
        "session_id": {"type": "string", "minLength": 1, "maxLength": 128},
        "control_epoch": {"type": "integer", "minimum": 0, "maximum": 2147483647},
        "operation_id": {"type": "string", "minLength": 1, "maxLength": 128},
    }
    if name in {"move_to", "farm_till", "farm_plant", "farm_water", "travel_to", "interact", "chest_transfer"} | FISHING_TARGETS:
        properties["target"] = TOOLS[0].inputSchema["properties"]["targets"]["items"]
    for field in {
        "farm_plant": ("seed_id",),
        "interact": ("object_id",),
        "menu_choose": ("menu_id", "option_id"),
        "menu_close": ("menu_id",),
        "chest_transfer": ("menu_id",),
        "shop_buy": ("menu_id",),
        "shop_sell": ("menu_id",),
    }.get(name, ()):
        properties[field] = {"type": "string", "minLength": 1, "maxLength": 128}
    properties.update(ECONOMY_FIELDS.get(name, {}))
    properties.update(FISHING_FIELDS.get(name, {}))
    return types.Tool(
        name=name,
        description=description + "。从 observe 传入 session_id、control_epoch；重试保持 operation_id 和参数一致。",
        inputSchema={
            "type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(readOnlyHint=False, idempotentHint=True),
    )


ACTION_TOOLS = (
    _action_tool("move_to", "在当前地图走到指定格"),
    _action_tool("stop", "停止本 MCP 客户端的操作并释放控制权"),
    _action_tool("farm_till", "在农场使用基础锄头锄一格"),
    _action_tool("farm_plant", "在已耕空地播一颗防风草种子，seed_id 用 (O)472"),
    _action_tool("farm_water", "用基础水壶浇一格，已湿润时直接返回"),
    _action_tool("travel_to", "经过游戏出口走到指定地图和格子"),
    _action_tool("interact", "走近并交互，使用 observe 中对象的 target 和 id"),
    _action_tool("menu_choose", "用 observe 中当前菜单与选项的 ID 选择对话选项"),
    _action_tool("menu_close", "关闭 observe 中指定的当前菜单"),
    _action_tool("inventory_move", "移动或拆分背包中的指定物品堆叠"),
    _action_tool("inventory_equip", "把背包物品穿戴到指定装备槽"),
    _action_tool("inventory_use", "正常食用一件背包中的可消耗品"),
    _action_tool("chest_transfer", "在当前打开的指定箱子和背包间转移物品"),
    _action_tool("shop_buy", "按观察到的单价购买指定商店条目"),
    _action_tool("shop_sell", "按观察到的单价出售指定背包物品"),
)

FISHING_TOOLS = (
    _action_tool("fish_once", "从指定站位向目标水格抛一竿。抛竿力度用百分数指定，落到其他格时收竿"),
    _action_tool("fishing_attach", "将指定背包鱼饵堆或一个浮标装入鱼竿空槽"),
    _action_tool("fishing_detach", "将指定槽的鱼饵或浮标卸回背包"),
    _action_tool("crab_pot_place", "在相邻目标水格放一个指定栏位的蟹笼"),
    _action_tool("crab_pot_bait", "使用指定栏位的鱼饵为相邻蟹笼装饵"),
    _action_tool("crab_pot_collect", "收取相邻蟹笼的已成熟产物"),
)


def _result(payload: dict[str, Any], *, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structuredContent=payload,
        isError=is_error,
    )


def _call(backend: GameBackend, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
    if name == "doctor":
        if hasattr(backend, "doctor"):
            return _result(backend.doctor().to_dict())
        if backend.name != "fake":
            raise ValueError(f"后端 {backend.name!r} 未提供诊断")
        return _result(
            {
                "backend": backend.name,
                "ok": True,
                "status": "ready",
                "message": "离线示例农场已就绪。",
                "capabilities": backend.capabilities().to_dict(),
            }
        )

    targets = [
        TileRef(raw["map_id"], int(raw["x"]), int(raw["y"]))
        for raw in arguments.get("targets", [])
    ]
    try:
        snapshot = build_observation_envelope(backend, targets)
    except BackendError as error:
        return _result(
            {
                "backend": backend.name,
                "ok": False,
                "status": error.status.value,
                "reason": error.reason,
                "message": error.message,
            },
            is_error=True,
        )
    except ValueError as error:
        return _result(
            {
                "backend": backend.name,
                "ok": False,
                "reason": "invalid_target" if targets else "invalid_observation",
                "message": str(error),
            },
            is_error=True,
        )
    return _result({"ok": True, **snapshot.to_dict()})


async def serve(backend_name: str, bridge: str | None = None) -> None:
    server = Server("stardew-mcp", version=__version__)
    selected_bridge = bridge or os.environ.get(BRIDGE_ENV) or DEFAULT_BRIDGE
    backend = None
    config_error = None
    try:
        backend = create_backend(backend_name, bridge=bridge)
    except ValueError as error:
        config_error = str(error)
    offers_actions = backend_name == "fake" or selected_bridge == "agentcontrol"

    offers_fishing = backend_name == "live" and selected_bridge == "agentcontrol"

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [*TOOLS, *(ACTION_TOOLS if offers_actions else ()), *(FISHING_TOOLS if offers_fishing else ())]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        if backend is None:
            return _result({
                "backend": backend_name, "ok": False, "status": "config_invalid",
                "message": config_error,
            }, is_error=name != "doctor")
        if name in WRITE_COMMANDS:
            if (not offers_actions or name in FISHING_COMMANDS and not offers_fishing
                    or not isinstance(backend, ActionBackend)):
                return _result({"status": "failed", "reason": "unsupported_op"}, is_error=True)
            receipt = await run_action(backend, name, arguments)
            return _result({"backend": backend.name, **receipt},
                           is_error=receipt["status"] != "succeeded")
        return await asyncio.to_thread(_call, backend, name, arguments)

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="stardew-mcp", description="在本机通过标准输入输出提供星露谷 MCP 工具。"
    )
    parser.add_argument(
        "--backend",
        choices=("fake", "live"),
        default="live",
        help="默认 live，离线演示请选择 fake",
    )
    parser.add_argument("--bridge", choices=BRIDGES, help="覆盖 STARDEW_BRIDGE，默认使用 agentcontrol。")
    args = parser.parse_args(argv)
    asyncio.run(serve(args.backend, args.bridge))


if __name__ == "__main__":
    main()
