"""姜岛金核桃一键收集命令行脚本（`stardew-walnuts`）。

用法：
- 预检缺件与进度（只读）：``uv run --locked stardew-walnuts check``
- 预览路线（只读）：``uv run --locked stardew-walnuts run``
- 真正一键全收集：``uv run --locked stardew-walnuts run --execute``
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from ..backends import BRIDGES, DEFAULT_BRIDGE, create_backend
from ..contracts import BackendError
from .audit import audit_walnuts
from .runner import WalnutRunConfig, WalnutRunner, _inventory_from_snapshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stardew-walnuts",
        description="姜岛 130 颗金核桃预检与确定性极速一键收集脚本（跳过已收集项）。",
    )
    parser.add_argument("--backend", choices=("live", "fake"), default="live", help="默认 live 连接真实游戏，fake 用于离线测试")
    parser.add_argument("--bridge", choices=BRIDGES, default=DEFAULT_BRIDGE, help="游戏桥类型（默认 agentcontrol）")
    parser.add_argument("--scope", choices=("fast_auto", "all_ready", "all"), default="all_ready", help="盘点或执行范围")
    parser.add_argument("--zones", type=str, default=None, help="仅处理指定区域（逗号分隔，如 IslandSouth,IslandEast,IslandNorth）")
    parser.add_argument("--no-auto-unlock", action="store_true", help="禁止自动消耗金核桃解锁鹦鹉区域")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="只读检查当前金核桃进度、已收集跳过数与背包缺件清单")

    run_cmd = sub.add_parser("run", help="运行确定性极速收集程序（默认 dry-run 预览，加 --execute 实际操作游戏）")
    run_cmd.add_argument("--execute", action="store_true", help="真正控制游戏执行收集（省略时仅预览路线）")
    run_cmd.add_argument("--strict-items", action="store_true", help="若背包缺少所需工具/物品则立即暂停，不跳过继续跑")
    run_cmd.add_argument("--no-auto-depart", action="store_true", help="不在姜岛时不自动乘威利的船前往姜岛")
    run_cmd.add_argument("--auto-sleep", action="store_true", help="农舍解锁后自动过夜睡到次日继续全收集（含刷矿/刷怪/不同天气）")
    run_cmd.add_argument("--max-days", type=int, default=10, help="开启 --auto-sleep 时的最大跨越天数（默认 10）")
    run_cmd.add_argument("--max-actions", type=int, default=600, help="单次运行最大桥动作数（默认 600）")
    run_cmd.add_argument("--min-energy", type=float, default=12.0, help="低于此体力时暂停（默认 12）")
    run_cmd.add_argument("--stop-at", type=int, default=2330, help="到达此游戏时刻暂停（默认 2330）")
    run_cmd.add_argument("--journal", type=Path, default=None, help="可选：保存本次运行 JSON 报告路径")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    backend = create_backend(args.backend, bridge=args.bridge)
    zones = tuple(z.strip() for z in args.zones.split(",") if z.strip()) if args.zones else None
    try:
        if args.command == "check":
            snapshot = backend.island_walnuts()
            report = audit_walnuts(
                snapshot["island_walnuts"],
                _inventory_from_snapshot(snapshot.get("inventory") or ()),
                scope=args.scope,
                auto_unlock_parrots=not args.no_auto_unlock,
                zones=zones,
                multiplayer=snapshot.get("multiplayer"),
            )
            payload = {
                "ok": True,
                "backend": backend.name,
                "session_id": snapshot.get("session_id"),
                "control_epoch": snapshot.get("control_epoch"),
                "map_id": snapshot.get("map_id"),
                **report.to_dict(),
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        config = WalnutRunConfig(
            scope=args.scope,
            auto_unlock_parrots=not args.no_auto_unlock,
            auto_depart_island=not args.no_auto_depart,
            auto_sleep=args.auto_sleep,
            max_days=args.max_days,
            zones=zones,
            strict_items=args.strict_items,
            dry_run=not args.execute,
            max_actions=args.max_actions,
            min_energy=args.min_energy,
            stop_at=args.stop_at,
            journal_path=args.journal,
        )
        runner = WalnutRunner(backend, config)
        result = runner.run()
        print(json.dumps({"ok": result.status in {"succeeded", "partial", "preview"}, **result.to_dict()}, ensure_ascii=False, indent=2))
        return 0 if result.status in {"succeeded", "preview"} else (3 if result.status in {"partial", "paused"} else 2)
    except BackendError as error:
        print(
            json.dumps(
                {"ok": False, "status": error.status.value, "reason": error.reason, "message": error.message},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
