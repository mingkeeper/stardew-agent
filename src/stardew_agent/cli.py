"""命令行入口。

已经实现的命令：

* ``--backend fake observe``：打印确定性的假农场快照。
* ``--backend live observe``：读取真实农场快照（只读）。
* ``--backend live doctor``：分层诊断进程、桥连接、存档与观测能力。

全局选项放在子命令前面，例如 ``stardew-agent --backend live doctor``。
``live`` 默认用仓库内的 AgentControl 只读桥，``--bridge stardojo`` 可切到上游
StarDojo 模组做对照。两者都从环境变量读取 ``STARDEW_GAME_DIR`` 与
``STARDEW_BRIDGE_PORT``。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from .backends import BRIDGES, create_backend, create_live_backend
from .contracts import BackendError, DoctorStatus, ObservationEnvelope, build_observation_envelope

PROGRAM = "stardew-agent"


def _use_utf8_stdout() -> None:
    """JSON 按 RFC 8259 用 UTF-8 输出，避免中文名依赖控制台代码页。"""
    stdout = sys.stdout
    reconfigure = getattr(stdout, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8")
    except (OSError, ValueError):  # pragma: no cover - 被替换的流不支持时忽略
        pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description="观察并驱动《星露谷物语》当前农夫。",
    )
    parser.add_argument(
        "--backend",
        choices=("fake", "live"),
        default="fake",
        help="游戏适配器；默认 fake（离线假农场），live 为真实只读桥",
    )
    parser.add_argument(
        "--bridge",
        choices=BRIDGES,
        help=(
            "覆盖 STARDEW_BRIDGE，默认使用 agentcontrol。上游模组使用 stardojo。"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    observe = subparsers.add_parser(
        "observe",
        help="打印一份农场观测快照",
        description="读取当前农场并输出一份带后端名和能力声明的 JSON 快照。",
    )
    observe.add_argument(
        "--target",
        action="append",
        default=[],
        metavar="X,Y",
        help="同图定点格坐标；可重复。仅 live 后端使用",
    )

    subparsers.add_parser(
        "doctor",
        help="只读诊断（仅 live）",
        description=(
            "分别报告游戏进程、桥连接、存档载入、观测能力和字段缺口。"
            "就绪返回 0，前提不足返回 2。"
        ),
    )
    return parser


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _parse_targets(raw: Sequence[str]) -> list[tuple[int, int]]:
    parsed: list[tuple[int, int]] = []
    for item in raw:
        parts = item.split(",")
        if len(parts) != 2:
            raise ValueError(f"--target 需要 X,Y 形式：{item!r}")
        try:
            parsed.append((int(parts[0]), int(parts[1])))
        except ValueError:
            raise ValueError(f"--target 坐标必须是整数：{item!r}") from None
    return parsed


def _error(backend: str, message: str, status: DoctorStatus = DoctorStatus.CONFIG_INVALID) -> int:
    _print_json({"backend": backend, "ok": False, "status": status.value, "message": message})
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    """解析参数并执行；返回进程退出码。"""
    _use_utf8_stdout()
    args = build_parser().parse_args(argv)
    if args.backend == "fake":
        if args.command == "doctor":
            return _error("fake", "doctor 只适用于真实后端；请加 --backend live")
        if args.target:
            return _error("fake", "--target 只适用于 --backend live")
        _print_json(build_observation_envelope(create_backend("fake")).to_dict())
        return 0

    try:
        pairs = _parse_targets(args.target) if args.command == "observe" else []
        backend = create_live_backend(bridge=args.bridge)
    except ValueError as error:
        return _error("live", str(error))

    if args.command == "doctor":
        report = backend.doctor()
        _print_json(report.to_dict())
        return report.exit_code

    try:
        observation = backend.observe_at(pairs) if pairs else backend.observe()
        snapshot = ObservationEnvelope(backend.name, backend.capabilities(), observation).to_dict()
    except BackendError as error:
        _print_json(error.to_dict(backend.name))
        return 2
    except ValueError as error:
        return _error(backend.name, str(error), DoctorStatus.OBSERVATION_INCOMPLETE)
    _print_json({"ok": True, **snapshot})
    return 0


if __name__ == "__main__":  # pragma: no cover - 由 python -m 调用
    raise SystemExit(main())
