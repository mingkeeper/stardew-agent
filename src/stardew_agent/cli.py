"""命令行入口。

当前只注册已经实现的能力：``observe`` 读取一份农场快照并打印为 JSON。
全局选项放在子命令前面，例如 ``stardew-agent --backend fake observe``。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from .backends import BACKENDS, create_backend
from .contracts import build_observation_envelope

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
        choices=sorted(BACKENDS),
        default="fake",
        help="游戏适配器；默认 fake（离线假农场）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser(
        "observe",
        help="打印一份农场观测快照",
        description="读取当前农场并输出一份带后端名和能力声明的 JSON 快照。",
    )
    return parser


def _observe(args: argparse.Namespace) -> int:
    try:
        backend = create_backend(args.backend)
    except KeyError as error:
        print(error.args[0], file=sys.stderr)
        return 2

    envelope = build_observation_envelope(backend)
    payload = envelope.to_dict()
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """解析参数并执行；返回进程退出码。"""
    _use_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "observe":
        return _observe(args)

    parser.error(f"未实现的命令：{args.command}")
    return 2


if __name__ == "__main__":  # pragma: no cover - 由 python -m 调用
    raise SystemExit(main())
