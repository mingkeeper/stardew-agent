"""姜岛金核桃状态审计与背包缺件检查。

供 AI Agent（MCP 宿主）在调用一键收集脚本前使用：
1. 对照 130 颗金核桃清单，跳过已收集项；
2. 根据当前解锁状态、鹦鹉自动解锁预算、天气/时间/日记残页条件拆分可执行项；
3. 检查玩家背包，列出每项缺失工具/物品的稳定 ID、缺口数量与影响的核桃，
   便于 Agent 提示玩家或自行从箱子取出后再一键运行确定性收集程序。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ..contracts import InventoryItem
from ..knowledge.walnuts import (
    ItemRequirement,
    PARROT_UNLOCKS,
    PARROT_UNLOCK_BY_KEY,
    TOTAL_WALNUTS,
    WALNUT_CATALOG,
    WalnutSpec,
)

SLINGSHOT_IDS = frozenset({"(W)32", "(W)33", "(W)34"})


def _normalize_id(item_id: str | None) -> str:
    return (item_id or "").strip()


LEGACY_FAKE_TOOL_IDS: dict[str, frozenset[str]] = {
    "hoe": frozenset({"21"}),
    "watering_can": frozenset({"24"}),
}


def count_inventory_match(items: Sequence[InventoryItem], req: ItemRequirement) -> tuple[int, list[int]]:
    """统计背包中满足物品需求的总数与匹配栏位。"""
    total = 0
    slots: list[int] = []
    if req.key == "melee_weapon":
        for item in items:
            qid = _normalize_id(item.item_id)
            if qid.startswith("(W)") and qid not in SLINGSHOT_IDS:
                total += max(1, item.quantity or 1)
                slots.append(item.slot)
        return total, slots

    wanted = set(req.item_ids)
    # 兼容假后端或未带前缀的裸 ID（如 "91" 匹配 "(O)91"，以及假农场 "21"/"24" 农具 ID）
    bare_wanted = {wid.split(")", 1)[1] for wid in wanted if ")" in wid} | set(LEGACY_FAKE_TOOL_IDS.get(req.key, ()))
    for item in items:
        qid = _normalize_id(item.item_id)
        if qid in wanted or (qid and ")" not in qid and qid in bare_wanted):
            qty = item.quantity if item.quantity is not None else 1
            total += max(0, qty)
            slots.append(item.slot)
    return total, slots


def _collected_amount(spec: WalnutSpec, state: Mapping[str, Any]) -> int:
    """从游戏桥上报的 island_walnuts 状态计算单条规格已收集的核桃数。"""
    tracker = set(state.get("collected_nut_tracker") or ())
    limited = state.get("limited_nut_drops") or {}
    flags = state.get("flags") or {}

    if spec.tracker_kind == "collected_nut_tracker":
        return spec.amount if spec.tracker_key in tracker else 0

    if spec.tracker_kind == "limited_nut_drop":
        raw = limited.get(spec.tracker_key, 0)
        try:
            count = int(raw)
        except (TypeError, ValueError):
            count = 0
        return max(0, min(spec.amount, count))

    # location_flag
    if spec.tracker_key.startswith("IslandFarmCave:gourmand>="):
        stage = int(spec.tracker_key.split(">=")[1])
        fulfilled = int(flags.get("IslandFarmCave:gourmandRequestsFulfilled") or 0)
        return spec.amount if fulfilled >= stage else 0

    if spec.tracker_key in flags:
        val = flags[spec.tracker_key]
        if isinstance(val, bool):
            return spec.amount if val else 0
        try:
            return max(0, min(spec.amount, int(val)))
        except (TypeError, ValueError):
            return 0
    return 0


def _effective_requirements(spec: WalnutSpec, state: Mapping[str, Any]) -> tuple[ItemRequirement, ...]:
    """根据当前世界状态裁剪已不再需要的物品（如巨石已炸开则不再需要炸弹）。"""
    unlocks = state.get("unlocks") or {}
    flags = state.get("flags") or {}
    reqs: list[ItemRequirement] = []

    if spec.walnut_id == "gem_birds_shrine":
        # 如果游戏快照给出了已知未放置宝石 ID 列表，仅检查所需宝石
        needed_gems = state.get("gem_shrine_missing_gems")
        if isinstance(needed_gems, list) and needed_gems:
            needed_set = set(needed_gems)
            return tuple(r for r in spec.required_items if any(i in needed_set for i in r.item_ids))
        return spec.required_items

    if spec.method == "gourmand_frog":
        conditions = state.get("conditions") or {}
        if all(bool(conditions.get(cond)) for cond in spec.conditions):
            # 作物已成熟，直接去洞穴找青蛙验收即可，不需要种子和农具
            return ()

    for req in spec.required_items:
        if req.key == "bomb" and bool(unlocks.get("field_office_boulder")):
            continue
        if spec.method == "field_office_fossil":
            donated = set(flags.get("IslandFieldOffice:donated_items") or ())
            if donated and any(item_id in donated for item_id in req.item_ids):
                continue
        reqs.append(req)
    return tuple(reqs)


def _simulate_auto_unlocks(
    unlocks: Mapping[str, bool],
    balance: int,
    remaining_by_spec: Mapping[str, int],
    *,
    auto_unlock_parrots: bool,
) -> tuple[set[str], list[dict[str, Any]]]:
    """估算在启用自动鹦鹉解锁时，一趟运行中可逐步开启的区域集合。"""
    opened = {k for k, v in unlocks.items() if v}
    planned: list[dict[str, Any]] = []
    if not auto_unlock_parrots or "island_boat" not in opened:
        return opened, planned

    available_nuts = max(0, balance)
    counted_specs: set[str] = set()

    changed = True
    while changed:
        changed = False
        # 把当前已开区域中 fast_auto 确定可拿的核桃计入可用预算
        for spec in WALNUT_CATALOG:
            if spec.walnut_id in counted_specs:
                continue
            rem = remaining_by_spec.get(spec.walnut_id, 0)
            if rem <= 0 or spec.execution_tier != "fast_auto":
                continue
            if all(u in opened for u in spec.required_unlocks) and not spec.conditions:
                available_nuts += rem
                counted_specs.add(spec.walnut_id)
                changed = True

        # 检查是否可解锁下一只鹦鹉
        for parrot in PARROT_UNLOCKS:
            if parrot.unlock_key in opened:
                continue
            if all(dep in opened for dep in parrot.depends_on) and available_nuts >= parrot.cost:
                available_nuts -= parrot.cost
                opened.add(parrot.unlock_key)
                planned.append(
                    {
                        "unlock_key": parrot.unlock_key,
                        "perch_id": parrot.perch_id,
                        "name_zh": parrot.name_zh,
                        "map_id": parrot.map_id,
                        "tile": {"map_id": parrot.map_id, "x": parrot.tile[0], "y": parrot.tile[1]},
                        "cost": parrot.cost,
                    }
                )
                changed = True
    return opened, planned


@dataclass(slots=True)
class WalnutAuditReport:
    """供 MCP 客户端与命令行消费的结构化审计结果。"""

    found_total: int
    total_walnuts: int
    balance: int
    collected_entries: list[dict[str, Any]] = field(default_factory=list)
    ready_now: list[dict[str, Any]] = field(default_factory=list)
    needs_items: list[dict[str, Any]] = field(default_factory=list)
    needs_unlock: list[dict[str, Any]] = field(default_factory=list)
    needs_condition: list[dict[str, Any]] = field(default_factory=list)
    missing_items_fast_auto: list[dict[str, Any]] = field(default_factory=list)
    missing_items_all: list[dict[str, Any]] = field(default_factory=list)
    present_items: list[dict[str, Any]] = field(default_factory=list)
    planned_parrot_unlocks: list[dict[str, Any]] = field(default_factory=list)
    unlocks: dict[str, bool] = field(default_factory=dict)
    conditions: dict[str, bool] = field(default_factory=dict)
    multiplayer: dict[str, Any] | None = None
    agent_recommendation: str = "ready_to_run"
    summary_zh: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "found_total": self.found_total,
            "total_walnuts": self.total_walnuts,
            "remaining_total": max(0, self.total_walnuts - self.found_total),
            "balance": self.balance,
            "agent_recommendation": self.agent_recommendation,
            "summary_zh": self.summary_zh,
            "counts": {
                "collected_entries": len(self.collected_entries),
                "ready_now_entries": len(self.ready_now),
                "ready_now_walnuts": sum(item["remaining"] for item in self.ready_now),
                "needs_items_entries": len(self.needs_items),
                "needs_items_walnuts": sum(item["remaining"] for item in self.needs_items),
                "needs_unlock_entries": len(self.needs_unlock),
                "needs_condition_entries": len(self.needs_condition),
            },
            "missing_items_fast_auto": self.missing_items_fast_auto,
            "missing_items_all": self.missing_items_all,
            "present_items": self.present_items,
            "planned_parrot_unlocks": self.planned_parrot_unlocks,
            "unlocks": self.unlocks,
            "conditions": self.conditions,
            "ready_now": self.ready_now,
            "needs_items": self.needs_items,
            "needs_unlock": self.needs_unlock,
            "needs_condition": self.needs_condition,
            "collected_walnut_ids": [item["walnut_id"] for item in self.collected_entries],
        }
        if self.multiplayer is not None:
            payload["multiplayer"] = self.multiplayer
        return payload


def _normalize_multiplayer(raw: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    is_mp = bool(raw.get("is_multiplayer"))
    is_host = bool(raw.get("is_host", True))
    online = int(raw.get("online_players") or 1)
    can_sleep = raw.get("can_auto_sleep")
    if can_sleep is None:
        can_sleep = (not is_mp) or (is_host and online <= 1)
    else:
        can_sleep = bool(can_sleep)
    limitations: list[str] = []
    if is_mp and not can_sleep:
        limitations.append(
            "auto_sleep_requires_all_players: 联机客机或多名玩家在线时无法单方面强制跨日，需全员上床过夜"
        )
    return {
        "is_multiplayer": is_mp,
        "is_host": is_host,
        "is_split_screen": bool(raw.get("is_split_screen", False)),
        "online_players": online,
        "shared_wallet": bool(raw.get("shared_wallet", False)),
        "host_available": bool(raw.get("host_available", True)),
        "can_auto_sleep": can_sleep,
        "limitations": limitations,
    }


def audit_walnuts(
    island_state: Mapping[str, Any],
    inventory: Sequence[InventoryItem],
    *,
    scope: str = "all_ready",
    auto_unlock_parrots: bool = True,
    zones: Sequence[str] | None = None,
    multiplayer: Mapping[str, Any] | None = None,
) -> WalnutAuditReport:
    """对照 130 颗金核桃清单审计当前进度、缺件与可执行队列。

    ``scope`` 取值：
    - ``"fast_auto"``：仅统计确定性极速收集项（树丛、挖掘、树屋、弹弓、地鼠、祭坛、水晶洞、美人鱼、飞镖、问卷、化石捐赠等）。
    - ``"all_ready"``（默认）：包含确定性项 + 背包/条件已就绪的随机池和任务项。
    - ``"all"``：盘点全部 130 颗（含需刷取的火山/钓鱼/种植池和任务链）。
    """
    unlocks = {str(k): bool(v) for k, v in (island_state.get("unlocks") or {}).items()}
    conditions = {str(k): bool(v) for k, v in (island_state.get("conditions") or {}).items()}
    balance = int(island_state.get("golden_walnuts_balance") or 0)
    zone_filter = set(zones) if zones else None

    remaining_by_spec: dict[str, int] = {}
    collected_sum = 0
    for spec in WALNUT_CATALOG:
        got = _collected_amount(spec, island_state)
        collected_sum += got
        remaining_by_spec[spec.walnut_id] = max(0, spec.amount - got)

    reported_found = island_state.get("golden_walnuts_found")
    found_total = max(collected_sum, int(reported_found)) if reported_found is not None else collected_sum
    found_total = min(TOTAL_WALNUTS, found_total)

    reachable_unlocks, planned_parrots = _simulate_auto_unlocks(
        unlocks, balance, remaining_by_spec, auto_unlock_parrots=auto_unlock_parrots
    )

    report = WalnutAuditReport(
        found_total=found_total,
        total_walnuts=TOTAL_WALNUTS,
        balance=balance,
        planned_parrot_unlocks=planned_parrots,
        unlocks=unlocks,
        conditions=conditions,
        multiplayer=_normalize_multiplayer(multiplayer),
    )

    missing_fast: dict[str, dict[str, Any]] = {}
    missing_all: dict[str, dict[str, Any]] = {}
    present_map: dict[str, dict[str, Any]] = {}

    for spec in sorted(WALNUT_CATALOG, key=lambda s: s.route_order):
        if zone_filter is not None and spec.zone not in zone_filter:
            continue
        rem = remaining_by_spec[spec.walnut_id]
        got = spec.amount - rem
        base_entry: dict[str, Any] = {
            "walnut_id": spec.walnut_id,
            "name_zh": spec.name_zh,
            "zone": spec.zone,
            "map_id": spec.map_id,
            "tile": None if spec.tile is None else {"map_id": spec.map_id, "x": spec.tile[0], "y": spec.tile[1]},
            "method": spec.method,
            "execution_tier": spec.execution_tier,
            "amount": spec.amount,
            "collected": got,
            "remaining": rem,
            "tracker_key": spec.tracker_key,
        }
        if rem == 0:
            report.collected_entries.append(base_entry)
            continue

        if scope == "fast_auto" and spec.execution_tier != "fast_auto":
            continue

        eff_reqs = _effective_requirements(spec, island_state)
        missing_for_spec: list[dict[str, Any]] = []
        for req in eff_reqs:
            have, slots = count_inventory_match(inventory, req)
            if have >= req.quantity:
                present_map.setdefault(
                    req.key,
                    {
                        "key": req.key,
                        "name_zh": req.name_zh,
                        "have_quantity": have,
                        "slots": slots,
                        "category": req.category,
                    },
                )
            else:
                shortfall = req.quantity - have
                item_info = {
                    "key": req.key,
                    "name_zh": req.name_zh,
                    "item_ids": list(req.item_ids),
                    "needed_quantity": req.quantity,
                    "have_quantity": have,
                    "shortfall": shortfall,
                    "category": req.category,
                    "note": req.note,
                }
                missing_for_spec.append(item_info)
                for bucket in (missing_all, missing_fast) if spec.execution_tier == "fast_auto" else (missing_all,):
                    existing = bucket.get(req.key)
                    if existing is None:
                        bucket[req.key] = {
                            **item_info,
                            "needed_by_walnuts": [spec.walnut_id],
                            "walnut_yield": rem,
                        }
                    else:
                        existing["needed_quantity"] = max(existing["needed_quantity"], req.quantity)
                        existing["shortfall"] = max(0, existing["needed_quantity"] - have)
                        if spec.walnut_id not in existing["needed_by_walnuts"]:
                            existing["needed_by_walnuts"].append(spec.walnut_id)
                            existing["walnut_yield"] += rem

        missing_unlocks = [u for u in spec.required_unlocks if u not in reachable_unlocks]
        missing_conds = [c for c in spec.conditions if not conditions.get(c, False)]

        if missing_unlocks:
            report.needs_unlock.append(
                {
                    **base_entry,
                    "missing_unlocks": [
                        {
                            "unlock_key": u,
                            "name_zh": PARROT_UNLOCK_BY_KEY[u].name_zh if u in PARROT_UNLOCK_BY_KEY else u,
                            "cost": PARROT_UNLOCK_BY_KEY[u].cost if u in PARROT_UNLOCK_BY_KEY else None,
                        }
                        for u in missing_unlocks
                    ],
                }
            )
        elif missing_conds:
            report.needs_condition.append({**base_entry, "missing_conditions": missing_conds})
        elif missing_for_spec:
            report.needs_items.append({**base_entry, "missing_items": missing_for_spec})
        else:
            report.ready_now.append(base_entry)

    report.missing_items_fast_auto = sorted(
        missing_fast.values(), key=lambda item: (-item["walnut_yield"], item["key"])
    )
    report.missing_items_all = sorted(
        missing_all.values(), key=lambda item: (-item["walnut_yield"], item["key"])
    )
    report.present_items = sorted(present_map.values(), key=lambda item: item["key"])

    if found_total >= TOTAL_WALNUTS:
        report.agent_recommendation = "all_collected"
        report.summary_zh = f"姜岛全部 {TOTAL_WALNUTS} 颗金核桃已集齐，无需执行收集程序。"
    elif not unlocks.get("island_boat", False):
        report.agent_recommendation = "unlock_island_first"
        report.summary_zh = "尚未解锁威利前往姜岛的航船（需先修好鱼店后屋的船）。"
    elif report.missing_items_fast_auto:
        names = "、".join(item["name_zh"] for item in report.missing_items_fast_auto[:6])
        more = "" if len(report.missing_items_fast_auto) <= 6 else f" 等 {len(report.missing_items_fast_auto)} 项"
        report.agent_recommendation = "fetch_missing_items"
        report.summary_zh = (
            f"已收集 {found_total}/{TOTAL_WALNUTS} 颗。背包缺少：{names}{more}。"
            f"请先由 Agent 从箱子补齐缺件，再一键调用 walnut_collect（当前已有 "
            f"{sum(e['remaining'] for e in report.ready_now)} 颗无需缺件即可直接收集）。"
        )
    elif report.ready_now:
        ready_nuts = sum(e["remaining"] for e in report.ready_now)
        report.agent_recommendation = "ready_to_run"
        report.summary_zh = (
            f"已收集 {found_total}/{TOTAL_WALNUTS} 颗，所需工具与物品已齐备。"
            f"可直接一键运行 walnut_collect，本次预计收集 {ready_nuts} 颗（自动跳过已收集项）。"
        )
    else:
        report.agent_recommendation = "wait_for_conditions"
        report.summary_zh = (
            f"已收集 {found_total}/{TOTAL_WALNUTS} 颗，当前无立即可收项；剩余核桃受限于天气、时间、作物生长或日记残页条件。"
        )
    return report
