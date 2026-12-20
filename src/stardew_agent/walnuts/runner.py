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

def _is_island_map(map_id: str) -> bool:
    return map_id in ISLAND_MAPS or map_id.startswith("VolcanoDungeon")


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
        "multiplayer_host_unavailable",
        "save_not_loaded",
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
    "IslandFarmHouse": (14, 14),
    "CaptainRoom": (4, 5),
    "IslandWestCave1": (6, 11),
    "IslandFarmCave": (4, 9),
    "IslandSouthEast": (2, 18),
    "IslandSouthEastCave": (20, 14),
    "Caldera": (21, 38),
    "VolcanoDungeon": (30, 42),
    "VolcanoDungeon0": (30, 42),
    "Blacksmith": (5, 16),
    "BoatTunnel": (6, 10),
    "BusStop": (16, 11),
    "Desert": (18, 28),
    "SandyHouse": (4, 8),
}


@dataclass(frozen=True, slots=True)
class WalnutRunConfig:
    """一次确定性金核桃收集运行的边界与开关。"""

    scope: str = "fast_auto"  # "fast_auto" | "all_ready" | "all"
    auto_unlock_parrots: bool = True
    auto_depart_island: bool = True
    auto_sleep: bool = False
    max_days: int = 10
    zones: tuple[str, ...] | None = None
    walnut_ids: tuple[str, ...] | None = None
    strict_items: bool = False
    dry_run: bool = False
    max_actions: int = 600
    min_energy: float = 12.0
    stop_at: int = 2330
    poll_interval: float = 0.05
    action_timeout: float = 85.0
    travel_timeout: float = 125.0
    transient_retry_timeout: float = 6.0
    transient_retry_interval: float = 0.15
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
    multiplayer: dict[str, Any] | None = None
    multiplayer_notices: list[str] = field(default_factory=list)
    audit_after: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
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
            "multiplayer_notices": self.multiplayer_notices,
            "audit_after": self.audit_after,
        }
        if self.multiplayer is not None:
            payload["multiplayer"] = self.multiplayer
        return payload


SAFE_ENERGY_FOOD_IDS = ("(O)424", "(O)196", "(O)226", "(O)227", "(O)832", "(O)259", "(O)404")


def _try_eat_for_energy(runner: "WalnutRunner", snapshot: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    """体力或生命偏低时自动吃一份安全补给食物（直接由游戏线程执行 eat_food）。"""
    has_food = any(
        str(item.get("item_id") or "") in SAFE_ENERGY_FOOD_IDS and int(item.get("quantity") or 0) > 0
        for item in (snapshot.get("inventory") or ())
    )
    if not has_food:
        return False, dict(snapshot)
    cur_map = str(snapshot.get("map_id") or "IslandSouth")
    player = snapshot.get("player") or {}
    receipt = runner._execute_action(
        snapshot,
        "walnut_action",
        TileRef(cur_map, int(player.get("x") or 0), int(player.get("y") or 0)),
        tag="eat-food",
        action_args={"task": "eat_food"},
        timeout=15.0,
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
        self._days_slept = 0
        self._attempted_failures: dict[str, int] = {}
        self._failure_reasons: dict[str, str] = {}
        self._retry_after_time: dict[str, int] = {}
        self._unlocked_parrots: list[dict[str, Any]] = []
        self._collected_log: list[dict[str, Any]] = []
        self._failed_log: list[dict[str, Any]] = []
        self._multiplayer_notices: list[str] = []

    def _add_multiplayer_notice(self, notice: str) -> None:
        if notice and notice not in self._multiplayer_notices:
            self._multiplayer_notices.append(notice)

    @staticmethod
    def _is_save_not_loaded_error(error: BackendError) -> bool:
        return error.reason == "save_not_loaded" or error.status == DoctorStatus.SAVE_NOT_LOADED

    @staticmethod
    def _can_auto_sleep(snapshot: Mapping[str, Any]) -> bool:
        mp = snapshot.get("multiplayer")
        if not isinstance(mp, Mapping):
            return True
        if mp.get("can_auto_sleep") is not None:
            return bool(mp["can_auto_sleep"])
        if mp.get("is_multiplayer"):
            return bool(mp.get("is_host", True)) and int(mp.get("online_players") or 1) <= 1
        return True

    def _record_sleep_degradation(self, snapshot: Mapping[str, Any]) -> None:
        mp = snapshot.get("multiplayer") if isinstance(snapshot.get("multiplayer"), Mapping) else {}
        is_host = bool(mp.get("is_host", True))
        if not is_host:
            self._add_multiplayer_notice(
                "多人联机客机无法单方面强制全服跨日，已自动跳过 auto_sleep；"
                "今日可收集的金核桃已完成处理，请与房主及其他玩家一起上床过夜后再继续。"
            )
        else:
            self._add_multiplayer_notice(
                "多人联机且有其他在线玩家时无法单方面强制跨日，已自动跳过 auto_sleep；"
                "请等待所有在线玩家一起上床过夜后再继续收集。"
            )

    def _can_retry_transient(self, attempt: int, retry_deadline: float, outer_deadline: float | None = None) -> bool:
        if self.config.poll_interval <= 0:
            return attempt < 6
        now = time.monotonic()
        cap = retry_deadline if outer_deadline is None else min(retry_deadline, outer_deadline)
        if now >= cap:
            return False
        step = min(self.config.transient_retry_interval, cap - now)
        if step > 0:
            time.sleep(step)
        return True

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
        retry_deadline = time.monotonic() + max(0.0, self.config.transient_retry_timeout)
        attempt = 0
        while True:
            try:
                return reader()
            except BackendError as error:
                if not self._is_save_not_loaded_error(error):
                    raise
                if not self._can_retry_transient(attempt, retry_deadline):
                    raise
                attempt += 1

    def _settle_transient_busy(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        """等待短暂过场/拾取动画，并自动推进剧情事件页与单页“继续”提示框。"""
        deadline = time.monotonic() + 25.0
        cur = dict(snapshot)
        while cur.get("busy") and time.monotonic() < deadline:
            cur_map = str(cur.get("map_id") or "")
            p = cur.get("player") or {}
            dismissed = False
            if cur_map:
                try:
                    rec = self._execute_action(
                        cur,
                        "walnut_action",
                        TileRef(cur_map, int(p.get("x") or 0), int(p.get("y") or 0)),
                        tag="dismiss-popup",
                        action_args={"task": "dismiss_popup"},
                        timeout=5.0,
                    )
                    dismissed = rec.get("status") == "succeeded"
                except Exception:
                    dismissed = False
            if not dismissed:
                try:
                    caps = self.backend.capabilities()
                    obs = self.backend.observe()
                    event_state = (obs.social or {}).get("event_state") or {}
                    if event_state.get("active") and event_state.get("page_id") and caps.supports("event_choose"):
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
                    elif caps.supports("menu_choose"):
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

        # 1) 初次提交：若恰好碰到跨图过场瞬间的 save_not_loaded，短暂重试同一 operation_id
        submit_retry_deadline = min(deadline, time.monotonic() + max(0.0, self.config.transient_retry_timeout))
        submit_attempt = 0
        while True:
            try:
                receipt = self.backend.action(req, poll=False)
            except BackendError as error:
                if self._is_save_not_loaded_error(error) and self._can_retry_transient(
                    submit_attempt, submit_retry_deadline, deadline
                ):
                    submit_attempt += 1
                    continue
                raise
            if receipt.get("status") == "failed" and receipt.get("reason") == "save_not_loaded":
                if self._can_retry_transient(submit_attempt, submit_retry_deadline, deadline):
                    submit_attempt += 1
                    continue
            break

        # 2) 轮询阶段：切图/坐船/进出火山瞬间偶发单帧 save_not_loaded 时继续短暂等待重试
        poll_retry_deadline: float | None = None
        poll_attempt = 0
        while receipt.get("status") == "running" and time.monotonic() < deadline:
            if self.config.poll_interval > 0:
                time.sleep(self.config.poll_interval)
            try:
                next_receipt = self.backend.action(req, poll=True)
            except BackendError as error:
                if self._is_save_not_loaded_error(error):
                    if poll_retry_deadline is None:
                        poll_retry_deadline = min(deadline, time.monotonic() + max(0.0, self.config.transient_retry_timeout))
                    if self._can_retry_transient(poll_attempt, poll_retry_deadline, deadline):
                        poll_attempt += 1
                        continue
                raise
            if next_receipt.get("status") == "failed" and next_receipt.get("reason") == "save_not_loaded":
                if poll_retry_deadline is None:
                    poll_retry_deadline = min(deadline, time.monotonic() + max(0.0, self.config.transient_retry_timeout))
                if self._can_retry_transient(poll_attempt, poll_retry_deadline, deadline):
                    poll_attempt += 1
                    continue
            receipt = next_receipt
            poll_retry_deadline = None
            poll_attempt = 0
        return receipt

    @staticmethod
    def _is_south_north_ledge(snapshot: Mapping[str, Any]) -> bool:
        p = snapshot.get("player") or {}
        return str(snapshot.get("map_id") or "") == "IslandSouth" and 26 <= int(p.get("x") or 0) <= 33 and int(p.get("y") or 99) <= 7

    @staticmethod
    def _is_north_west_bank(snapshot: Mapping[str, Any]) -> bool:
        p = snapshot.get("player") or {}
        return str(snapshot.get("map_id") or "") == "IslandNorth" and 4 <= int(p.get("x") or 99) <= 15 and 29 <= int(p.get("y") or 0) <= 34

    @staticmethod
    def _is_north_east_bridge_ledge(snapshot: Mapping[str, Any]) -> bool:
        p = snapshot.get("player") or {}
        return str(snapshot.get("map_id") or "") == "IslandNorth" and 44 <= int(p.get("x") or 0) <= 48 and 38 <= int(p.get("y") or 0) <= 40

    def _refill_can_if_low(self, snapshot: Mapping[str, Any], min_water: int = 35) -> dict[str, Any]:
        water = (snapshot.get("player") or {}).get("watering_can_water")
        if water is not None and int(water) >= min_water:
            return dict(snapshot)
        cur_map = str(snapshot.get("map_id") or "")
        if cur_map not in {"IslandNorth", "IslandSouth", "IslandWest"}:
            return dict(snapshot)
        self._execute_action(
            snapshot,
            "walnut_action",
            TileRef(cur_map, int((snapshot.get("player") or {}).get("x") or 20), int((snapshot.get("player") or {}).get("y") or 20)),
            tag="refill-can",
            action_args={"task": "refill_can"},
            timeout=45.0,
        )
        return self._read_snapshot()

    def _leave_isolated_pocket(
        self,
        snapshot: Mapping[str, Any],
        *,
        target_map: str | None = None,
        next_walnut_id: str | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        """确保玩家从孤立高台、火山地牢或沙漠安全退回到常规导航网络。"""
        cur = dict(snapshot)

        # 1) IslandSouth 东北孤立高台 -> 返回 IslandNorth (43, 89)
        if self._is_south_north_ledge(cur) and next_walnut_id != "bush_island_south_31_5":
            r = self._execute_action(
                cur,
                "walnut_action",
                TileRef("IslandSouth", 27, 0),
                tag="exit-south-ledge",
                action_args={"task": "island_ledge_warp", "extra": "south_ledge_to_north"},
            )
            cur = self._settle_transient_busy(self._read_snapshot())
            if self._is_south_north_ledge(cur):
                return False, str(r.get("reason") or "south_ledge_exit_failed"), cur

        # 2) IslandNorth 火山西岸孤岛 -> 经 VolcanoDungeon0 返回主区
        if self._is_north_west_bank(cur) and next_walnut_id not in {"bush_island_north_13_33", "bush_island_north_5_30"}:
            r = self._execute_action(
                cur,
                "walnut_action",
                TileRef("IslandNorth", 12, 30),
                tag="exit-west-bank",
                action_args={"task": "island_ledge_warp", "extra": "west_bank_to_volcano"},
            )
            cur = self._settle_transient_busy(self._read_snapshot())
            if self._is_north_west_bank(cur):
                return False, str(r.get("reason") or "west_bank_exit_failed"), cur

        # 3) IslandNorth 悬索桥东侧孤台 -> 向西穿回 (37, 39)
        if self._is_north_east_bridge_ledge(cur) and next_walnut_id not in {"bush_island_north_45_38", "bush_island_north_47_40"}:
            r = self._execute_action(
                cur,
                "walnut_action",
                TileRef("IslandNorth", 37, 39),
                tag="exit-north-bridge",
                action_args={"task": "north_bridge_cross", "extra": "west"},
            )
            cur = self._settle_transient_busy(self._read_snapshot())
            if self._is_north_east_bridge_ledge(cur):
                return False, str(r.get("reason") or "bridge_exit_failed"), cur

        # 4) 火山地牢 / Caldera 内部 -> 仅当目标不在火山时安全退回 IslandNorth
        cur_map = str(cur.get("map_id") or "")
        wants_volcano = target_map in {"VolcanoDungeon", "VolcanoDungeon0", "Caldera"} or (
            target_map is not None and target_map.startswith("VolcanoDungeon")
        )
        if (cur_map.startswith("VolcanoDungeon") or cur_map == "Caldera") and not wants_volcano:
            for _ in range(18):
                cm = str(cur.get("map_id") or "")
                if cm == "IslandNorth":
                    break
                if not (cm.startswith("VolcanoDungeon") or cm == "Caldera"):
                    break
                r = self._execute_action(
                    cur,
                    "walnut_action",
                    TileRef(cm, 31, 54),
                    tag="volcano-exit",
                    action_args={"task": "volcano_exit"},
                    timeout=90.0,
                )
                cur = self._settle_transient_busy(self._read_snapshot())
                if r.get("status") != "succeeded" and str(cur.get("map_id") or "") == cm:
                    return False, str(r.get("reason") or "volcano_exit_failed"), cur
            if str(cur.get("map_id") or "").startswith("VolcanoDungeon") or str(cur.get("map_id") or "") == "Caldera":
                return False, "volcano_exit_incomplete", cur

        # 5) 沙漠 / SandyHouse -> 目标不在沙漠时乘巴士回 BusStop
        cur_map = str(cur.get("map_id") or "")
        if cur_map in {"Desert", "SandyHouse"} and target_map not in {"Desert", "SandyHouse"}:
            if cur_map == "SandyHouse":
                r = self._execute_action(
                    cur,
                    "travel_to",
                    TileRef("Desert", 18, 28),
                    tag="leave-sandy",
                    timeout=self.config.travel_timeout,
                )
                cur = self._settle_transient_busy(self._read_snapshot())
                if str(cur.get("map_id") or "") != "Desert":
                    return False, str(r.get("reason") or "leave_sandy_failed"), cur
            r = self._execute_action(
                cur,
                "walnut_action",
                TileRef("Desert", 18, 27),
                tag="bus-from-desert",
                action_args={"task": "bus_to_desert", "extra": "return"},
                timeout=self.config.travel_timeout,
            )
            cur = self._settle_transient_busy(self._read_snapshot())
            if str(cur.get("map_id") or "") in {"Desert", "SandyHouse"}:
                return False, str(r.get("reason") or "bus_from_desert_failed"), cur

        return True, "ok", cur

    def _ensure_map(
        self,
        snapshot: Mapping[str, Any],
        target_map: str,
        fallback_tile: tuple[int, int] | None = None,
        *,
        next_walnut_id: str | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        ok_p, reason_p, snapshot = self._leave_isolated_pocket(
            snapshot, target_map=target_map, next_walnut_id=next_walnut_id
        )
        if not ok_p:
            return False, reason_p, dict(snapshot)

        current_map = str(snapshot.get("map_id") or "")
        if current_map == target_map:
            return True, "already_on_map", dict(snapshot)

        # 若当前不在姜岛且目标是姜岛地图，先经威利船舱前往姜岛南部
        if not _is_island_map(current_map) and _is_island_map(target_map):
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

        # 若当前在姜岛，目标在鹈鹕镇/沙漠，先在 IslandSouth 乘船返航到 Beach
        if _is_island_map(current_map) and not _is_island_map(target_map):
            if current_map != "IslandSouth":
                ok_south, reason_south, snapshot = self._ensure_map(snapshot, "IslandSouth")
                if not ok_south:
                    return False, reason_south, dict(snapshot)
            receipt = self._execute_action(
                snapshot,
                "walnut_action",
                TileRef("IslandSouth", 21, 43),
                tag="boat-return",
                action_args={"task": "boat_return"},
                timeout=self.config.travel_timeout,
            )
            if receipt.get("status") != "succeeded":
                return False, str(receipt.get("reason") or "boat_return_failed"), dict(snapshot)
            snapshot = self._settle_transient_busy(self._read_snapshot())
            if str(snapshot.get("map_id")) == target_map:
                return True, "arrived", dict(snapshot)

        # 若目标是 Desert / SandyHouse，先到 BusStop 购票乘巴士前往 Desert
        if target_map in {"Desert", "SandyHouse"} and current_map not in {"Desert", "SandyHouse"}:
            if current_map != "BusStop":
                ok_bs, reason_bs, snapshot = self._ensure_map(snapshot, "BusStop")
                if not ok_bs:
                    return False, reason_bs, dict(snapshot)
            receipt = self._execute_action(
                snapshot,
                "walnut_action",
                TileRef("BusStop", 17, 10),
                tag="bus-to-desert",
                action_args={"task": "bus_to_desert"},
                timeout=self.config.travel_timeout,
            )
            snapshot = self._settle_transient_busy(self._read_snapshot())
            if str(snapshot.get("map_id") or "") != "Desert":
                return False, str(receipt.get("reason") or "bus_to_desert_failed"), dict(snapshot)
            if target_map == "Desert":
                return True, "arrived", dict(snapshot)

        # 若目标是 VolcanoDungeon / VolcanoDungeon0，经 IslandNorth 火山入口门进入 VolcanoDungeon0
        if target_map in {"VolcanoDungeon", "VolcanoDungeon0"}:
            if str(snapshot.get("map_id") or "").startswith("VolcanoDungeon"):
                return True, "already_in_volcano", dict(snapshot)
            if str(snapshot.get("map_id") or "") != "IslandNorth":
                ok_n, reason_n, snapshot = self._ensure_map(snapshot, "IslandNorth")
                if not ok_n:
                    return False, reason_n, dict(snapshot)
            snapshot = self._refill_can_if_low(snapshot, min_water=35)
            receipt = self._execute_action(
                snapshot,
                "walnut_action",
                TileRef("IslandNorth", 40, 22),
                tag="volcano-enter",
                action_args={"task": "volcano_enter"},
                timeout=self.config.travel_timeout,
            )
            fresh = self._settle_transient_busy(self._read_snapshot())
            if str(fresh.get("map_id") or "").startswith("VolcanoDungeon"):
                return True, "arrived", fresh
            return False, str(receipt.get("reason") or "volcano_enter_failed"), fresh

        dest = MAP_ENTRY_TILES.get(target_map) or fallback_tile or (5, 5)
        receipt = self._execute_action(
            snapshot,
            "travel_to",
            TileRef(target_map, dest[0], dest[1]),
            tag=f"travel-{target_map.lower()}",
            timeout=self.config.travel_timeout,
        )
        fresh = self._read_snapshot()
        if str(fresh.get("map_id")) == target_map or (
            target_map == "VolcanoDungeon0" and str(fresh.get("map_id") or "").startswith("VolcanoDungeon")
        ):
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
            if parrot.unlock_key in {"island_trader", "parrot_express"}:
                continue
            if unlocks.get(parrot.unlock_key):
                continue
            if self._attempted_failures.get(f"parrot:{parrot.unlock_key}", 0) >= 2:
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
            fresh = self._settle_transient_busy(self._read_snapshot())
            if (fresh["island_walnuts"].get("unlocks") or {}).get(parrot.unlock_key):
                self._unlocked_parrots.append(
                    {
                        "unlock_key": parrot.unlock_key,
                        "perch_id": parrot.perch_id,
                        "name_zh": parrot.name_zh,
                        "cost": parrot.cost,
                    }
                )
                return True, None, fresh
            if status == "succeeded":
                self._attempted_failures[f"parrot:{parrot.unlock_key}"] = (
                    self._attempted_failures.get(f"parrot:{parrot.unlock_key}", 0) + 1
                )
                return False, None, fresh
            if rec_reason in FATAL_REASONS:
                return False, rec_reason, fresh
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

    def _pick_next_spec(self, report: WalnutAuditReport, snapshot: Mapping[str, Any] | None = None) -> WalnutSpec | None:
        wanted_ids = set(self.config.walnut_ids) if self.config.walnut_ids else None
        tier_rank = {"fast_auto": 0, "quest_chain": 1, "farm_rng": 2}
        candidates: list[WalnutSpec] = []
        now_time = int(snapshot.get("game_time") or 600) if snapshot is not None else 600
        for entry in report.ready_now:
            wid = entry["walnut_id"]
            if wanted_ids is not None and wid not in wanted_ids:
                continue
            if self._attempted_failures.get(wid, 0) >= 2:
                continue
            if self._retry_after_time.get(wid, 0) > now_time:
                continue
            spec = WALNUT_BY_ID[wid]
            if spec.method in NATIVE_WALNUT_TASKS or spec.method in {"tide_pool_fish", "island_fishing"}:
                candidates.append(spec)
        if not candidates:
            return None
        # 若玩家当前已处于孤立高台/河岸/火山/火山口内，优先顺手清完该区域的剩余核桃再离开
        if snapshot is not None:
            cur_map = str(snapshot.get("map_id") or "")
            sticky_ids: set[str] = set()
            if cur_map == "Caldera":
                sticky_ids = {"bush_caldera_28_36", "bush_caldera_9_34"}
            elif self._is_north_west_bank(snapshot):
                sticky_ids = {"bush_island_north_13_33", "bush_island_north_5_30"}
            elif self._is_north_east_bridge_ledge(snapshot):
                sticky_ids = {"bush_island_north_45_38", "bush_island_north_47_40"}
            elif cur_map.startswith("VolcanoDungeon") and cur_map != "VolcanoDungeon0":
                sticky_ids = {s.walnut_id for s in candidates if s.method == "volcano_dungeon"}
            sticky = [s for s in candidates if s.walnut_id in sticky_ids]
            if sticky:
                sticky.sort(key=lambda s: s.route_order)
                return sticky[0]
        candidates.sort(key=lambda s: (tier_rank.get(s.execution_tier, 9), s.route_order))
        return candidates[0]

    def _run_spec(self, snapshot: Mapping[str, Any], spec: WalnutSpec) -> tuple[dict[str, Any], dict[str, Any]]:
        # 1) IslandSouth (31, 5) 东北孤立高台：经 IslandNorth (43, 90) 传送进入
        if spec.walnut_id == "bush_island_south_31_5":
            if not self._is_south_north_ledge(snapshot):
                ok_n, reason_n, snapshot = self._ensure_map(snapshot, "IslandNorth")
                if not ok_n:
                    return {"status": "failed", "reason": reason_n}, dict(snapshot)
                r_ledge = self._execute_action(
                    snapshot,
                    "walnut_action",
                    TileRef("IslandNorth", 43, 89),
                    tag="enter-south-ledge",
                    action_args={"task": "island_ledge_warp", "extra": "north_to_south_ledge"},
                )
                snapshot = self._settle_transient_busy(self._read_snapshot())
                if not self._is_south_north_ledge(snapshot):
                    return r_ledge, dict(snapshot)

        # 2) IslandNorth (45, 38) 与 (47, 40) 悬索桥东侧高台：经 SuspensionBridge (37,39)->(44,39) 横穿
        if spec.walnut_id in {"bush_island_north_45_38", "bush_island_north_47_40"}:
            if not self._is_north_east_bridge_ledge(snapshot):
                ok_n, reason_n, snapshot = self._ensure_map(snapshot, "IslandNorth", next_walnut_id=spec.walnut_id)
                if not ok_n:
                    return {"status": "failed", "reason": reason_n}, dict(snapshot)
                r_bridge = self._execute_action(
                    snapshot,
                    "walnut_action",
                    TileRef("IslandNorth", 44, 39),
                    tag="enter-north-bridge",
                    action_args={"task": "north_bridge_cross", "extra": "east"},
                )
                snapshot = self._settle_transient_busy(self._read_snapshot())
                if not self._is_north_east_bridge_ledge(snapshot):
                    return r_bridge, dict(snapshot)

        # 3) IslandNorth (13, 33) 与 (5, 30) 火山西岸孤岛：先进入 VolcanoDungeon0 沿左侧冷却岩浆走出西侧秘密出口 (6, 50)
        if spec.walnut_id in {"bush_island_north_13_33", "bush_island_north_5_30"}:
            if not self._is_north_west_bank(snapshot):
                ok_v, reason_v, snapshot = self._ensure_map(snapshot, "VolcanoDungeon0", next_walnut_id=spec.walnut_id)
                if not ok_v:
                    return {"status": "failed", "reason": reason_v}, dict(snapshot)
                for _ in range(8):
                    if self._is_north_west_bank(snapshot):
                        break
                    r_west = self._execute_action(
                        snapshot,
                        "walnut_action",
                        TileRef("VolcanoDungeon0", 6, 50),
                        tag="volcano-west-exit",
                        action_args={"task": "volcano_west_exit"},
                        timeout=90.0,
                    )
                    snapshot = self._settle_transient_busy(self._read_snapshot())
                    if r_west.get("status") != "succeeded" and not self._is_north_west_bank(snapshot):
                        return r_west, dict(snapshot)
                if not self._is_north_west_bank(snapshot):
                    return {"status": "failed", "reason": "volcano_west_exit_incomplete"}, dict(snapshot)

        # 考古帐篷前置巨石自动爆破
        if spec.map_id == "IslandFieldOffice":
            ok, reason, snapshot = self._ensure_field_office_boulder(snapshot)
            if not ok:
                return {"status": "failed", "reason": reason or "boulder_blocked"}, dict(snapshot)

        # 伯迪跨镇任务链：根据游戏上报的 birdie_next 实时定位当前 NPC 所在地图并前往交互
        if spec.method == "birdie_quest":
            bnext = (snapshot.get("island_walnuts") or {}).get("birdie_next") or {}
            npc_map = bnext.get("map_id") or "IslandWest"
            ok, reason, snapshot = self._ensure_map(snapshot, str(npc_map))
            if not ok:
                return {"status": "failed", "reason": reason}, dict(snapshot)
            bx = int(bnext.get("x") or 19)
            by = int(bnext.get("y") or 44)
            receipt = self._execute_action(
                snapshot,
                "walnut_action",
                TileRef(str(snapshot.get("map_id")), bx, by),
                tag="birdie-step",
                action_args={"task": "birdie_quest", "tracker_key": spec.tracker_key},
            )
            return receipt, self._settle_transient_busy(self._read_snapshot())

        # 切到目标地图
        fallback = spec.tile or MAP_ENTRY_TILES.get(spec.map_id, (5, 5))
        ok, reason, snapshot = self._ensure_map(snapshot, spec.map_id, fallback, next_walnut_id=spec.walnut_id)
        if not ok:
            return {"status": "failed", "reason": reason}, dict(snapshot)

        # 钓鱼类复用已有 fish_once（自动从背包寻找鱼竿栏位并传入精确站位与目标水格）
        if spec.method in {"tide_pool_fish", "island_fishing"}:
            tile = spec.tile or (21, 44)
            rod_ids = {"(T)TrainingRod", "(T)BambooPole", "(T)FiberglassRod", "(T)IridiumRod", "(T)AdvancedIridiumRod"}
            rod_item = next(
                (item for item in (snapshot.get("inventory") or ()) if item.get("item_id") in rod_ids),
                None,
            )
            if rod_item is None:
                return {"status": "failed", "reason": "rod_missing"}, dict(snapshot)
            if spec.method == "tide_pool_fish":
                stand_x, stand_y, power = 19, 24, 25
            else:
                stand_x, stand_y, power = 21, 41, 50
            # fish_once 要求农夫先站到 stand_x/stand_y，若不在目标站位先 move_to
            p_now = snapshot.get("player") or {}
            if int(p_now.get("x") or -1) != stand_x or int(p_now.get("y") or -1) != stand_y:
                move_rec = self._execute_action(
                    snapshot,
                    "move_to",
                    TileRef(spec.map_id, stand_x, stand_y),
                    tag=f"stand-{spec.walnut_id[:20]}",
                    timeout=35.0,
                )
                snapshot = self._read_snapshot()
                if move_rec.get("status") != "succeeded":
                    return move_rec, dict(snapshot)
            receipt = self._execute_action(
                snapshot,
                "fish_once",
                TileRef(spec.map_id, tile[0], tile[1]),
                tag=f"fish-{spec.walnut_id}",
                action_args={
                    "rod_slot": int(rod_item["slot"]),
                    "rod_id": str(rod_item["item_id"]),
                    "stand_x": stand_x,
                    "stand_y": stand_y,
                    "cast_power": power,
                    "bite_timeout_seconds": 30,
                },
                timeout=45.0,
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
        action_timeout = 135.0 if spec.method in {"crystal_cave", "gourmand_frog"} else self.config.action_timeout
        action_map = str(snapshot.get("map_id")) if spec.method == "volcano_dungeon" else spec.map_id
        receipt = self._execute_action(
            snapshot,
            "walnut_action",
            TileRef(action_map, tile[0], tile[1]),
            tag=spec.walnut_id[:32],
            action_args=args,
            timeout=action_timeout,
        )
        return receipt, self._read_snapshot()

    def _try_sleep_next_day(self, snapshot: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
        """当开启 auto_sleep 且农舍已解锁时，回姜岛农舍睡觉推进到次日清晨，刷新每日刷新的矿点/怪物/火山/天气。"""
        if not self.config.auto_sleep or self._days_slept >= self.config.max_days:
            return False, dict(snapshot)
        if not self._can_auto_sleep(snapshot):
            self._record_sleep_degradation(snapshot)
            return False, dict(snapshot)
        unlocks = (snapshot.get("island_walnuts") or {}).get("unlocks") or {}
        if not unlocks.get("farmhouse"):
            return False, dict(snapshot)
        ok_home, _, snapshot = self._ensure_map(snapshot, "IslandFarmHouse")
        if not ok_home:
            return False, dict(snapshot)
        receipt = self._execute_action(
            snapshot,
            "walnut_action",
            TileRef("IslandFarmHouse", 22, 4),
            tag="sleep-next-day",
            action_args={"task": "sleep_bed"},
            timeout=125.0,
        )
        fresh = self._settle_transient_busy(self._read_snapshot())
        if receipt.get("status") != "succeeded":
            if receipt.get("reason") == "multiplayer_sleep_requires_all_players":
                self._record_sleep_degradation(fresh)
            return False, fresh
        self._days_slept += 1
        self._retry_after_time.clear()
        # 次日刷新后清除与当日刷怪/刷矿/商店时段相关的临时失败计数，允许次日继续收集
        transient_reasons = {
            "no_tiger_slimes",
            "slimes_cleared",
            "no_mussel_nodes",
            "no_mature_single_harvest_crops",
            "volcano_no_target",
            "npc_not_in_map",
            "exit_closed",
            "time_limit",
            "water_empty",
        }
        for wid, rsn in list(self._failure_reasons.items()):
            if rsn in transient_reasons:
                self._attempted_failures.pop(wid, None)
                self._failure_reasons.pop(wid, None)
        return True, fresh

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
            multiplayer=snapshot.get("multiplayer"),
        )
        skipped_initial = [entry["walnut_id"] for entry in initial_audit.collected_entries]
        if self.config.auto_sleep and not self._can_auto_sleep(snapshot):
            self._record_sleep_degradation(snapshot)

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
                multiplayer=initial_audit.multiplayer,
                multiplayer_notices=list(self._multiplayer_notices),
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
                    multiplayer=initial_audit.multiplayer,
                    multiplayer_notices=list(self._multiplayer_notices),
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
            health = float(player.get("health") if player.get("health") is not None else 999.0)
            max_health = float(player.get("max_health") if player.get("max_health") is not None else 100.0)
            game_time = int(snapshot.get("game_time") or 600)
            if snapshot.get("busy"):
                snapshot = self._settle_transient_busy(snapshot)
                if snapshot.get("busy"):
                    stop_status, stop_reason = "paused", "player_busy"
                    break
            if energy <= self.config.min_energy or health <= max_health * 0.6:
                ate, snapshot = _try_eat_for_energy(self, snapshot)
                if ate:
                    continue
                if energy <= self.config.min_energy:
                    stop_status, stop_reason = "paused", "energy_low"
                    break
            if game_time >= self.config.stop_at:
                slept, snapshot = self._try_sleep_next_day(snapshot)
                if slept:
                    continue
                stop_status, stop_reason = "paused", "time_limit"
                break
            if self._step >= self.config.max_actions:
                stop_status, stop_reason = "paused", "action_limit"
                break

            inv = _inventory_from_snapshot(snapshot.get("inventory") or ())
            # 顺路解锁时仅解锁核心主干鹦鹉（排除非必须的 trader / parrot_express），避免提前耗光去农舍/度假村的预算
            if self.config.auto_unlock_parrots:
                iw_now = snapshot["island_walnuts"]
                cur_unlocks = iw_now.get("unlocks") or {}
                cur_balance = int(iw_now.get("golden_walnuts_balance") or 0)
                can_unlock_same_map = any(
                    p.unlock_key not in {"island_trader", "parrot_express"}
                    and not cur_unlocks.get(p.unlock_key)
                    and all(cur_unlocks.get(dep) for dep in p.depends_on)
                    and cur_balance >= p.cost
                    and p.map_id == str(snapshot.get("map_id") or "")
                    and self._attempted_failures.get(f"parrot:{p.unlock_key}", 0) < 2
                    for p in PARROT_UNLOCKS
                )
                if can_unlock_same_map:
                    unlocked_here, fatal_here, snapshot = self._try_unlock_next_parrot(snapshot)
                    if fatal_here in FATAL_REASONS:
                        stop_status, stop_reason = "paused", fatal_here
                        break
                    if unlocked_here:
                        continue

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

            # 先看看是否能解锁新的鹦鹉区域，扩大同一趟可收集范围（优先在进入慢速随机池前解锁）
            spec = self._pick_next_spec(live_report, snapshot)
            if spec is None or spec.execution_tier != "fast_auto":
                unlocked, fatal, snapshot = self._try_unlock_next_parrot(snapshot)
                if fatal in FATAL_REASONS:
                    stop_status, stop_reason = "paused", fatal
                    break
                if unlocked:
                    continue
            if spec is None:
                # 若还有需次日刷新/不同天气/偶日夜晚/营业时段的剩余核桃，自动睡到次日继续
                if live_report.found_total < TOTAL_WALNUTS and self.config.auto_sleep:
                    slept, snapshot = self._try_sleep_next_day(snapshot)
                    if slept:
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
                if reason == "exit_closed" and spec.method in {"birdie_quest", "golden_coconut"}:
                    # 商店/酒馆未开门时按游戏时刻退避（例如酒馆 12:00 开门），不永久放弃当日重试
                    self._retry_after_time[spec.walnut_id] = int(snapshot.get("game_time") or 600) + 150
                else:
                    inc = 2 if reason in {"unreachable", "walnut_action_timeout", "route_unavailable"} else 1
                    self._attempted_failures[spec.walnut_id] = self._attempted_failures.get(spec.walnut_id, 0) + inc
                self._failure_reasons[spec.walnut_id] = reason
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
            multiplayer=snapshot.get("multiplayer"),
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
            multiplayer=final_audit.multiplayer,
            multiplayer_notices=list(self._multiplayer_notices),
            audit_after=final_audit.to_dict(),
        )
        self._write_journal(result)
        return result
