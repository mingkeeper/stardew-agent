"""以 MCP stdio 提供已实现的农场工具。"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Sequence
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import __version__
from .backends import BRIDGES, create_backend
from .contracts import BackendError, DoctorStatus, TileRef, build_observation_envelope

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


def _result(payload: dict[str, Any], *, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structuredContent=payload,
        isError=is_error,
    )


def _call(
    backend_name: str, name: str, arguments: dict[str, Any], bridge: str | None
) -> types.CallToolResult:
    if name not in ("observe", "doctor"):
        raise ValueError(f"未知工具 {name!r}")

    # 在调用时读取配置，游戏未启动或端口配置有误时客户端也能发现工具。
    try:
        backend = create_backend(backend_name, bridge=bridge)
    except ValueError as error:
        return _result(
            {
                "backend": backend_name,
                "ok": False,
                "status": DoctorStatus.CONFIG_INVALID.value,
                "message": str(error),
            },
            is_error=name != "doctor",
        )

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

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return list(TOOLS)

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        return await asyncio.to_thread(_call, backend_name, name, arguments, bridge)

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
