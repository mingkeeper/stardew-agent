"""姜岛金核桃确定性极速收集程序。

设计目标：
- AI Agent 仅负责前置检查（`walnut_status`）与从箱子补齐缺失工具/物品；
- 物品齐备后，一键调用本运行器（经 MCP `walnut_collect` 或 CLI `stardew-walnuts`），
  全程在本地确定性循环中直接驱动游戏桥执行，无大模型往返延迟；
- 遇到已收集的金核桃自动跳过；沿最优路线分区域清扫，并在核桃余额足够时
  按顺序自动解锁鹦鹉通道（树屋 -> 西部海龟 -> 断桥 -> 农舍 -> 度假村）；
- 支持 F8 玩家接管、体力/时间上限与单次动作上限保护。
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..contracts import ActionRequest, BackendError, DoctorStatus, InventoryItem, TileRef
from ..knowledge.walnuts import (
    PARROT_UNLOCKS,
    TOTAL_WALNUTS,
    WALNUT_BY_ID,
    WALNUT_CATALOG,
    WalnutSpec,
)
from .audit import WalnutAuditReport, audit_walnuts

ISLAND_MAPS = frozenset(
    {
        "IslandSouth",
        "IslandEast",
        "IslandHut",
        "IslandShrine",
        "IslandNorth",
        "IslandNorthCave1",
        "IslandFieldOffice",
        "IslandWest",
        "IslandFarmHouse",
        "IslandFarmCave",
        "IslandWestCave1",
        "CaptainRoom",
        "IslandSouthEast",
        "IslandSouthEastCave",
        "Caldera",
        "VolcanoDungeon",
    }
)

# 与 C# Control.IslandWalnuts.cs 直接对应的原生动作集合
NATIVE_WALNUT_TASKS = frozenset(
    {
        "bush",
        "dig",
        "journal_dig",
        "hut_tree",
        "slingshot",
        "whack_mole",
        "banana_shrine",
        "gem_shrine",
        "crystal_cave",
        "field_office_survey",
        "field_office_fossil",
        "gourmand_frog",
        "mermaid_song",
        "mussel_nodes",
        "pirate_darts",
        "tiger_slime",
        "island_farming",
        "golden_coconut",
        "birdie_quest",
        "volcano_dungeon",
    }
)

FATAL_REASONS = frozenset(
    {
        "stale_control",
        "stale_session",
        "player_takeover",
        "control_busy",
        "control_expired",
        "save_changed",
        "receipt_limit",
        "multiplayer_unsupported",
    }
)

# 跨图到达各姜岛地图时的默认安全可通行落点（接近入口，后续由 walnut_action 自行精确定位）
MAP_ENTRY_TILES: dict[str, tuple[int, int]] = {
    "IslandSouth": (21, 35),
    "IslandEast": (15, 30),
    "IslandHut": (7, 13),
    "IslandShrine": (14, 28),
    "IslandNorth": (35, 88),
    "IslandFieldOffice": (4, 10),
    "IslandWest": (103, 40),
    "CaptainRoom": (4, 5),
    "IslandWestCave1": (6, 11),
    "IslandFarmCave": (4, 9),
    "IslandSouthEast": (2, 18),
    "IslandSouthEastCave": (20, 14),
    "Caldera": (21, 38),
    "VolcanoDungeon": (31, 52),
    "Blacksmith": (5, 16),
    "BoatTunnel": (6, 10),
}


@dataclass(frozen=True, slots=True)
class WalnutRunConfig:
    """一次确定性金核桃收集运行的边界与开关。"""

    scope: str = "fast_auto"  # "fast_auto" | "all_ready" | "all"
    auto_unlock_parrots: bool = True
    auto_depart_island: bool = True
    zones: tuple[str, ...] | None = None
    walnut_ids: tuple[str, ...] | None = None
    strict_items: bool = False
    dry_run: bool = False
    max_actions: int = 200
    min_energy: float = 12.0
    stop_at: int = 2330
    poll_interval: float = 0.05
    action_timeout: float = 48.0
    travel_timeout: float = 120.0
    journal_path: Path | None = None


@dataclass(slots=True)
class WalnutRunResult:
    """运行结束后返回给 MCP 宿主或命令行的结构化报告。"""

    status: str  # "succeeded" | "partial" | "paused" | "preview" | "failed"
    reason: str
    found_before: int
    found_after: int
    total_walnuts: int = TOTAL_WALNUTS
    balance_after: int = 0
    actions_executed: int = 0
    elapsed_seconds: float = 0.0
    collected_this_run: list[dict[str, Any]] = field(default_factory=list)
    skipped_already_collected: list[str] = field(default_factory=list)
    unlocked_parrots: list[dict[str, Any]] = field(default_factory=list)
    blocked_missing_items: list[dict[str, Any]] = field(default_factory=list)
    blocked_conditions: list[dict[str, Any]] = field(default_factory=list)
    failed_entries: list[dict[str, Any]] = field(default_factory=list)
    audit_after: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "found_before": self.found_before,
            "found_after": self.found_after,
            "gained_this_run": max(0, self.found_after - self.found_before),
            "total_walnuts": self.total_walnuts,
            "remaining_total": max(0, self.total_walnuts - self.found_after),
            "balance_after": self.balance_after,
            "actions_executed": self.actions_executed,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "collected_this_run": self.collected_this_run,
            "skipped_already_collected_count": len(self.skipped_already_collected),
            "unlocked_parrots": self.unlocked_parrots,
            "blocked_missing_items": self.blocked_missing_items,
            "blocked_conditions": self.blocked_conditions,
            "failed_entries": self.failed_entries,
            "audit_after": self.audit_after,
        }


SAFE_ENERGY_FOOD_IDS = ("(O)424", "(O)196", "(O)226", "(O)227", "(O)832", "(O)259", "(O)404")


def _try_eat_for_energy(runner: "WalnutRunner", snapshot: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    """体力偏低时自动吃一份安全补给食物（不消耗任务/祭坛物品）。"""
    for item in snapshot.get("inventory") or ():
        iid = str(item.get("item_id") or "")
        if iid in SAFE_ENERGY_FOOD_IDS and int(item.get("quantity") or 0) > 0:
            receipt = runner._execute_action(
                snapshot,
                "inventory_use",
                None,
                tag="eat-food",
                action_args={"slot": int(item["slot"]), "item_id": iid, "quality": int(item.get("quality") or 0)},
                timeout=10.0,
            )
            if receipt.get("status") == "succeeded":
                return True, runner._read_snapshot()
    return False, dict(snapshot)


def _inventory_from_snapshot(raw_items: Sequence[Mapping[str, Any]]) -> tuple[InventoryItem, ...]:
    items: list[InventoryItem] = []
    for raw in raw_items:
        items.append(
            InventoryItem(
                slot=int(raw["slot"]),
                name=str(raw.get("name") or raw.get("item_id") or ""),
                item_id=raw.get("item_id"),
                quantity=raw.get("quantity"),
                quality=raw.get("quality"),
            )
        )
        # 若弹弓内已装填弹药，合成一条虚拟弹药记录供 audit 识别
        loaded = int(raw.get("loaded_ammo") or 0)
        if loaded > 0 and str(raw.get("item_id") or "") in {"(W)32", "(W)33", "(W)34"}:
            items.append(
                InventoryItem(
                    slot=int(raw["slot"]),
                    name="已装填弹药",
                    item_id="(O)390",
                    quantity=loaded,
                    quality=0,
                )
            )
    return tuple(items)


class WalnutRunner:
    """直接驱动游戏桥执行姜岛金核桃全收集的确定性状态机。"""

    def __init__(
        self,
        backend: Any,
        config: WalnutRunConfig | None = None,
        *,
        session_id: str | None = None,
        control_epoch: int | None = None,
        operation_prefix: str | None = None,
    ) -> None:
        self.backend = backend
        self.config = config or WalnutRunConfig()
        self.expected_session = session_id
        self.expected_epoch = control_epoch
        self.run_id = operation_prefix or f"walnut-{secrets.token_hex(6)}"
        self._step = 0
        self._attempted_failures: dict[str, int] = {}
        self._unlocked_parrots: list[dict[str, Any]] = []
        self._collected_log: list[dict[str, Any]] = []
        self._failed_log: list[dict[str, Any]] = []

    def _next_op_id(self, tag: str) -> str:
        self._step += 1
        return f"{self.run_id}-{self._step}-{tag}"

    def _read_snapshot(self) -> dict[str, Any]:
        reader = getattr(self.backend, "island_walnuts", None)
        if reader is None:
            raise BackendError(
                DoctorStatus.CONFIG_INVALID,
                "walnut_bridge_unsupported",
                "当前游戏桥不支持 island_walnuts 单帧观测，请升级 AgentControl 模组。",
            )
        return reader()

    def _settle_transient_busy(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        """等待短暂过场/拾取动画，并自动推进剧情事件页与单页“继续”提示框。"""
        deadline = time.monotonic() + 25.0
        cur = dict(snapshot)
        while cur.get("busy") and time.monotonic() < deadline:
            try:
                obs = self.backend.observe()
                event_state = (obs.social or {}).get("event_state") or {}
                if event_state.get("active") and event_state.get("page_id"):
                    eopts = event_state.get("options") or []
                    pick = next((o for o in eopts if o.get("available")), None)
                    if pick is not None:
                        self._execute_action(
                            cur,
                            "event_choose",
                            None,
                            tag="advance-event",
                            action_args={"page_id": str(event_state["page_id"]), "choice_id": str(pick["id"])},
                            timeout=5.0,
                        )
                else:
                    menu_state = obs.menu_state or {}
                    if menu_state.get("kind") == "dialogue":
                        options = menu_state.get("options") or []
                        cont = next((o for o in options if o.get("id") == "continue" and o.get("available")), None)
                        if cont is not None and menu_state.get("id"):
                            self._execute_action(
                                cur,
                                "menu_choose",
                                None,
                                tag="dismiss-dialogue",
                                action_args=None,
                                menu_id=str(menu_state["id"]),
                                option_id="continue",
                                timeout=5.0,
                            )
            except Exception:
                pass
            if self.config.poll_interval > 0:
                time.sleep(min(0.25, max(0.05, self.config.poll_interval * 4)))
            cur = self._read_snapshot()
        return cur

    def _execute_action(
        self,
        snapshot: Mapping[str, Any],
        command: str,
        target: TileRef | None,
        *,
        tag: str,
        action_args: Mapping[str, Any] | None = None,
        menu_id: str | None = None,
        option_id: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        op_id = self._next_op_id(tag)
        req = ActionRequest(
            command=command,
            session_id=str(snapshot["session_id"]),
            control_epoch=int(snapshot["control_epoch"]),
            operation_id=op_id,
            target=target,
            menu_id=menu_id,
            option_id=option_id,
            action_args=dict(action_args) if action_args is not None else None,
        )
        deadline = time.monotonic() + (timeout or self.config.action_timeout)
        receipt = self.backend.action(req, poll=False)
        while receipt.get("status") == "running" and time.monotonic() < deadline:
            if self.config.poll_interval > 0:
                time.sleep(self.config.poll_interval)
            receipt = self.backend.action(req, poll=True)
        return receipt

    def _ensure_map(self, snapshot: Mapping[str, Any], target_map: str, fallback_tile: tuple[int, int] | None = None) -> tuple[bool, str, dict[str, Any]]:
        current_map = str(snapshot.get("map_id") or "")
        if current_map == target_map:
            return True, "already_on_map", dict(snapshot)

        # 若当前不在姜岛且目标是姜岛地图，先经威利船舱前往姜岛南部
        if current_map not in ISLAND_MAPS and target_map in ISLAND_MAPS:
            if not self.config.auto_depart_island:
                return False, "not_on_island", dict(snapshot)
            if current_map != "BoatTunnel":
                bt_tile = MAP_ENTRY_TILES["BoatTunnel"]
                receipt = self._execute_action(
                    snapshot,
                    "travel_to",
                    TileRef("BoatTunnel", bt_tile[0], bt_tile[1]),
                    tag="to-boattunnel",
                    timeout=self.config.travel_timeout,
                )
                if receipt.get("status") != "succeeded":
                    return False, str(receipt.get("reason") or "travel_failed"), dict(snapshot)
                snapshot = self._read_snapshot()
            ticket_tile = TileRef("BoatTunnel", 4, 9)
            ticket_price = 1000
            try:
                obs = self.backend.observe()
                raw_island = ((obs.social or {}).get("progression") or {}).get("island") or {}
                raw_target = raw_island.get("ticket_target") or raw_island.get("target")
                if isinstance(raw_target, dict) and raw_target.get("map_id") == "BoatTunnel":
                    ticket_tile = TileRef("BoatTunnel", int(raw_target["x"]), int(raw_target["y"]))
                if isinstance(raw_island.get("ticket_price"), int):
                    ticket_price = raw_island["ticket_price"]
            except Exception:
                pass
            receipt = self._execute_action(
                snapshot,
                "island_depart",
                ticket_tile,
                tag="island-depart",
                action_args={"price": ticket_price},
                timeout=self.config.travel_timeout,
            )
            if receipt.get("status") != "succeeded":
                return False, str(receipt.get("reason") or "island_depart_failed"), dict(snapshot)
            snapshot = self._read_snapshot()
            if str(snapshot.get("map_id")) == target_map:
                return True, "arrived", dict(snapshot)

        dest = MAP_ENTRY_TILES.get(target_map) or fallback_tile or (5, 5)
        receipt = self._execute_action(
            snapshot,
            "travel_to",
            TileRef(target_map, dest[0], dest[1]),
            tag=f"travel-{target_map.lower()}",
            timeout=self.config.travel_timeout,
        )
        fresh = self._read_snapshot()
        if str(fresh.get("map_id")) == target_map:
            return True, "arrived", fresh
        if receipt.get("status") != "succeeded":
            return False, str(receipt.get("reason") or "travel_failed"), fresh
        return False, "wrong_map", fresh

    def _try_unlock_next_parrot(self, snapshot: Mapping[str, Any]) -> tuple[bool, str | None, dict[str, Any]]:
        """如果余额足够且有前置已满足的鹦鹉，自动解锁下一只鹦鹉。"""
        if not self.config.auto_unlock_parrots:
            return False, None, dict(snapshot)
        iw = snapshot["island_walnuts"]
        unlocks = iw.get("unlocks") or {}
        balance = int(iw.get("golden_walnuts_balance") or 0)
        for parrot in PARROT_UNLOCKS:
            if unlocks.get(parrot.unlock_key):
                continue
            if not all(unlocks.get(dep) for dep in parrot.depends_on):
                continue
            if balance < parrot.cost:
                continue
            ok, reason, snapshot = self._ensure_map(snapshot, parrot.map_id, parrot.tile)
            if not ok:
                return False, reason, dict(snapshot)
            receipt = self._execute_action(
                snapshot,
                "walnut_action",
                TileRef(parrot.map_id, parrot.tile[0], parrot.tile[1]),
                tag=f"parrot-{parrot.unlock_key}",
                action_args={"task": "parrot_unlock", "perch_id": parrot.perch_id},
            )
            status = receipt.get("status")
            rec_reason = str(receipt.get("reason") or "")
            if status == "succeeded":
                self._unlocked_parrots.append(
                    {
                        "unlock_key": parrot.unlock_key,
                        "perch_id": parrot.perch_id,
                        "name_zh": parrot.name_zh,
                        "cost": parrot.cost,
                    }
                )
                return True, None, self._read_snapshot()
            if rec_reason in FATAL_REASONS:
                return False, rec_reason, dict(snapshot)
            # 非致命失败，记录后避免死循环
            self._attempted_failures[f"parrot:{parrot.unlock_key}"] = (
                self._attempted_failures.get(f"parrot:{parrot.unlock_key}", 0) + 1
            )
            return False, None, dict(snapshot)
        return False, None, dict(snapshot)

    def _ensure_field_office_boulder(self, snapshot: Mapping[str, Any]) -> tuple[bool, str | None, dict[str, Any]]:
        unlocks = (snapshot["island_walnuts"].get("unlocks") or {})
        if unlocks.get("field_office_boulder"):
            return True, None, dict(snapshot)
        ok, reason, snapshot = self._ensure_map(snapshot, "IslandNorth", (21, 50))
        if not ok:
            return False, reason, dict(snapshot)
        receipt = self._execute_action(
            snapshot,
            "walnut_action",
            TileRef("IslandNorth", 21, 47),
            tag="bomb-boulder",
            action_args={"task": "bomb_boulder"},
        )
        if receipt.get("status") == "succeeded":
            return True, None, self._read_snapshot()
        return False, str(receipt.get("reason") or "boulder_failed"), dict(snapshot)

    def _pick_next_spec(self, report: WalnutAuditReport) -> WalnutSpec | None:
        wanted_ids = set(self.config.walnut_ids) if self.config.walnut_ids else None
        for entry in report.ready_now:
            wid = entry["walnut_id"]
            if wanted_ids is not None and wid not in wanted_ids:
                continue
            if self._attempted_failures.get(wid, 0) >= 2:
                continue
            spec = WALNUT_BY_ID[wid]
            if spec.method in NATIVE_WALNUT_TASKS or spec.method in {"tide_pool_fish", "island_fishing"}:
                return spec
        return None

    def _run_spec(self, snapshot: Mapping[str, Any], spec: WalnutSpec) -> tuple[dict[str, Any], dict[str, Any]]:
        # 考古帐篷前置巨石自动爆破
        if spec.map_id == "IslandFieldOffice":
            ok, reason, snapshot = self._ensure_field_office_boulder(snapshot)
            if not ok:
                return {"status": "failed", "reason": reason or "boulder_blocked"}, dict(snapshot)

        # 切到目标地图
        fallback = spec.tile or MAP_ENTRY_TILES.get(spec.map_id, (5, 5))
        ok, reason, snapshot = self._ensure_map(snapshot, spec.map_id, fallback)
        if not ok:
            return {"status": "failed", "reason": reason}, dict(snapshot)

        # 钓鱼类复用已有 fish_once（自动从背包寻找鱼竿栏位）
        if spec.method in {"tide_pool_fish", "island_fishing"}:
            tile = spec.tile or (21, 44)
            rod_ids = {"(T)TrainingRod", "(T)BambooPole", "(T)FiberglassRod", "(T)IridiumRod", "(T)AdvancedIridiumRod"}
            rod_slot = next(
                (int(item["slot"]) for item in (snapshot.get("inventory") or ()) if item.get("item_id") in rod_ids),
                None,
            )
            if rod_slot is None:
                return {"status": "failed", "reason": "rod_missing"}, dict(snapshot)
            receipt = self._execute_action(
                snapshot,
                "fish_once",
                TileRef(spec.map_id, tile[0], tile[1]),
                tag=f"fish-{spec.walnut_id}",
                action_args={"rod_slot": rod_slot, "cast_power": 80, "max_wait_seconds": 25},
                timeout=35.0,
            )
            return receipt, self._read_snapshot()

        tile = spec.tile or (5, 5)
        extra_val = dict(spec.extra).get("survey") or dict(spec.extra).get("stage") or dict(spec.extra).get("collection")
        args: dict[str, Any] = {
            "task": spec.method,
            "tracker_key": spec.tracker_key,
        }
        if extra_val is not None:
            args["extra"] = extra_val
        action_timeout = 125.0 if spec.method in {"crystal_cave", "gourmand_frog"} else None
        receipt = self._execute_action(
            snapshot,
            "walnut_action",
            TileRef(spec.map_id, tile[0], tile[1]),
            tag=spec.walnut_id[:32],
            action_args=args,
            timeout=action_timeout,
        )
        return receipt, self._read_snapshot()

    def _write_journal(self, result: WalnutRunResult) -> None:
        if self.config.journal_path is None:
            return
        self.config.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.journal_path.write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def run(self) -> WalnutRunResult:
        """执行一键确定性金核桃收集主循环。"""
        started = time.monotonic()
        snapshot = self._read_snapshot()

        if self.expected_session is not None and str(snapshot.get("session_id")) != self.expected_session:
            return WalnutRunResult(
                status="paused",
                reason="stale_session",
                found_before=int(snapshot["island_walnuts"].get("golden_walnuts_found") or 0),
                found_after=int(snapshot["island_walnuts"].get("golden_walnuts_found") or 0),
                elapsed_seconds=time.monotonic() - started,
            )
        if self.expected_epoch is not None and int(snapshot.get("control_epoch", -1)) != self.expected_epoch:
            return WalnutRunResult(
                status="paused",
                reason="stale_control",
                found_before=int(snapshot["island_walnuts"].get("golden_walnuts_found") or 0),
                found_after=int(snapshot["island_walnuts"].get("golden_walnuts_found") or 0),
                elapsed_seconds=time.monotonic() - started,
            )

        base_session = str(snapshot["session_id"])
        found_before = int(snapshot["island_walnuts"].get("golden_walnuts_found") or 0)
        initial_audit = audit_walnuts(
            snapshot["island_walnuts"],
            _inventory_from_snapshot(snapshot.get("inventory") or ()),
            scope=self.config.scope,
            auto_unlock_parrots=self.config.auto_unlock_parrots,
            zones=self.config.zones,
        )
        skipped_initial = [entry["walnut_id"] for entry in initial_audit.collected_entries]

        if self.config.dry_run:
            res = WalnutRunResult(
                status="preview",
                reason="dry_run",
                found_before=found_before,
                found_after=found_before,
                balance_after=int(snapshot["island_walnuts"].get("golden_walnuts_balance") or 0),
                elapsed_seconds=time.monotonic() - started,
                skipped_already_collected=skipped_initial,
                blocked_missing_items=initial_audit.missing_items_fast_auto
                if self.config.scope == "fast_auto"
                else initial_audit.missing_items_all,
                blocked_conditions=initial_audit.needs_condition,
                audit_after=initial_audit.to_dict(),
            )
            self._write_journal(res)
            return res

        if self.config.strict_items:
            missing = (
                initial_audit.missing_items_fast_auto
                if self.config.scope == "fast_auto"
                else initial_audit.missing_items_all
            )
            if missing:
                res = WalnutRunResult(
                    status="paused",
                    reason="missing_required_items",
                    found_before=found_before,
                    found_after=found_before,
                    balance_after=int(snapshot["island_walnuts"].get("golden_walnuts_balance") or 0),
                    elapsed_seconds=time.monotonic() - started,
                    skipped_already_collected=skipped_initial,
                    blocked_missing_items=missing,
                    blocked_conditions=initial_audit.needs_condition,
                    audit_after=initial_audit.to_dict(),
                )
                self._write_journal(res)
                return res

        stop_reason = "completed"
        stop_status = "succeeded"

        while True:
            if str(snapshot.get("session_id")) != base_session:
                stop_status, stop_reason = "paused", "stale_session"
                break

            player = snapshot.get("player") or {}
            energy = float(player.get("energy") if player.get("energy") is not None else 999.0)
            game_time = int(snapshot.get("game_time") or 600)
            if snapshot.get("busy"):
                snapshot = self._settle_transient_busy(snapshot)
                if snapshot.get("busy"):
                    stop_status, stop_reason = "paused", "player_busy"
                    break
            if energy <= self.config.min_energy:
                ate, snapshot = _try_eat_for_energy(self, snapshot)
                if ate:
                    continue
                stop_status, stop_reason = "paused", "energy_low"
                break
            if game_time >= self.config.stop_at:
                stop_status, stop_reason = "paused", "time_limit"
                break
            if self._step >= self.config.max_actions:
                stop_status, stop_reason = "paused", "action_limit"
                break

            inv = _inventory_from_snapshot(snapshot.get("inventory") or ())
            # 当前阶段先只看已实际解锁的区域，余额够时先自动解锁鹦鹉
            live_report = audit_walnuts(
                snapshot["island_walnuts"],
                inv,
                scope=self.config.scope,
                auto_unlock_parrots=False,
                zones=self.config.zones,
            )
            if live_report.found_total >= TOTAL_WALNUTS:
                stop_status, stop_reason = "succeeded", "all_130_collected"
                break

            # 先看看是否能解锁新的鹦鹉区域，扩大同一趟可收集范围
            spec = self._pick_next_spec(live_report)
            if spec is None:
                unlocked, fatal, snapshot = self._try_unlock_next_parrot(snapshot)
                if fatal in FATAL_REASONS:
                    stop_status, stop_reason = "paused", fatal
                    break
                if unlocked:
                    continue
                # 没有可直接跑的目标，也没法再解锁新鹦鹉 -> 本趟结束
                full_audit = audit_walnuts(
                    snapshot["island_walnuts"],
                    inv,
                    scope=self.config.scope,
                    auto_unlock_parrots=self.config.auto_unlock_parrots,
                    zones=self.config.zones,
                )
                wanted_set = set(self.config.walnut_ids) if self.config.walnut_ids else None
                if wanted_set is not None:
                    done_set = set(full_audit.to_dict()["collected_walnut_ids"])
                    all_wanted_done = wanted_set <= done_set
                    if all_wanted_done and not self._failed_log:
                        stop_status, stop_reason = "succeeded", "completed"
                    else:
                        stop_status, stop_reason = "partial", "remaining_blocked"
                elif full_audit.found_total >= TOTAL_WALNUTS:
                    stop_status, stop_reason = "succeeded", "all_130_collected"
                elif full_audit.needs_items or full_audit.needs_condition or full_audit.needs_unlock or self._failed_log:
                    stop_status, stop_reason = "partial", "remaining_blocked"
                else:
                    stop_status, stop_reason = "succeeded", "completed"
                break

            before_found = int(snapshot["island_walnuts"].get("golden_walnuts_found") or 0)
            receipt, snapshot = self._run_spec(snapshot, spec)
            after_found = int(snapshot["island_walnuts"].get("golden_walnuts_found") or 0)
            status = str(receipt.get("status") or "unknown")
            reason = str(receipt.get("reason") or "")

            if reason in FATAL_REASONS:
                stop_status, stop_reason = "paused", reason
                break

            if status == "succeeded":
                self._collected_log.append(
                    {
                        "walnut_id": spec.walnut_id,
                        "name_zh": spec.name_zh,
                        "map_id": spec.map_id,
                        "method": spec.method,
                        "reason": reason,
                        "gained": max(0, after_found - before_found),
                    }
                )
            else:
                self._attempted_failures[spec.walnut_id] = self._attempted_failures.get(spec.walnut_id, 0) + 1
                self._failed_log.append(
                    {
                        "walnut_id": spec.walnut_id,
                        "name_zh": spec.name_zh,
                        "map_id": spec.map_id,
                        "method": spec.method,
                        "status": status,
                        "reason": reason,
                    }
                )

        final_inv = _inventory_from_snapshot(snapshot.get("inventory") or ())
        final_audit = audit_walnuts(
            snapshot["island_walnuts"],
            final_inv,
            scope=self.config.scope,
            auto_unlock_parrots=self.config.auto_unlock_parrots,
            zones=self.config.zones,
        )
        result = WalnutRunResult(
            status=stop_status,
            reason=stop_reason,
            found_before=found_before,
            found_after=final_audit.found_total,
            balance_after=final_audit.balance,
            actions_executed=self._step,
            elapsed_seconds=time.monotonic() - started,
            collected_this_run=self._collected_log,
            skipped_already_collected=skipped_initial,
            unlocked_parrots=self._unlocked_parrots,
            blocked_missing_items=final_audit.missing_items_fast_auto
            if self.config.scope == "fast_auto"
            else final_audit.missing_items_all,
            blocked_conditions=final_audit.needs_condition,
            failed_entries=self._failed_log,
            audit_after=final_audit.to_dict(),
        )
        self._write_journal(result)
        return result
