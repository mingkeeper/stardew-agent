"""以 MCP stdio 提供已实现的农场工具。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from collections.abc import Sequence
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import __version__
from .backends import BRIDGES, DEFAULT_BRIDGE, AgentControlBackend, create_backend
from .backends.agentcontrol import BRIDGE_ENV
from .contracts import (
    ActionBackend, ActionRequest, BackendError, CapabilityStatus, DoctorStatus, FISHING_COMMANDS, GameBackend,
    MINING_COMMANDS, MINE_SURVIVAL_COMMAND, SOCIAL_COMMANDS, SPECIAL_COMMANDS, TileRef, WRITE_COMMANDS,
    build_observation_envelope,
)
from .mine_shell_pickaxe import shell_pickaxe_authorized, valid_shell_pickaxe
from .skills.farming import action_request, run_action, run_action_request, run_batch
from .skills.farm_work import farm_request, farm_schema
from .skills.fishing import FISHING_FIELDS, FISHING_TARGETS
from .skills.homestead import BATCH_ACTIONS, HOMESTEAD_FIELDS, HOMESTEAD_OPTIONAL_FIELDS, MENU_COMMANDS, TARGETLESS_COMMANDS
from .skills.inventory import ECONOMY_FIELDS, ECONOMY_OPTIONAL_FIELDS
from .skills.mining import MINING_FIELDS, MINING_OPTIONAL_FIELDS
from .skills.special import SPECIAL_FIELDS, SPECIAL_TARGETS, SPECIAL_DESCRIPTIONS
from .knowledge.npcs import npc_info
from .skills.quests import QUEST_FIELDS
from .skills.social import NPC_ID, SOCIAL_FIELDS, SOCIAL_TARGETS
from .skills.storage import PICKUP_OPTIONAL_FIELDS, STORAGE_FIELDS, STORAGE_WORKFLOWS
from .skills.storage_workflow import run_storage
from .walnuts.audit import audit_walnuts
from .walnuts.runner import WalnutRunConfig, WalnutRunner, _inventory_from_snapshot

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


FARM_SNAPSHOT_TOOL = types.Tool(
    name="farm_snapshot",
    description="查询已开放农场区域的待浇、成熟和可耕格，使用 next_cursor 翻页。旧游标失效时从首页重读。",
    inputSchema={
        "type": "object",
        "properties": {
            "page_size": {"type": "integer", "minimum": 1, "maximum": 256},
            "cursor": {"type": "string", "minLength": 1, "maxLength": 160},
        },
        "additionalProperties": False,
    },
    annotations=types.ToolAnnotations(readOnlyHint=True),
)


FARM_DETAILS_TOOLS = (
    types.Tool(
        name="farm_details", description="查看加工机、动物、配方、建筑及出货。layout 核对标准农场图纸，operations 返回当前区域作业和受管仓储同帧状态。",
        inputSchema={"type": "object", "properties": {"section": {"enum": [
            "production", "animals", "recipes", "orders", "shipping", "layout", "operations",
        ]}}, "required": ["section"], "additionalProperties": False},
        annotations=types.ToolAnnotations(readOnlyHint=True),
    ),
    types.Tool(
        name="crop_info", description="查询当前游戏 Data/Crops 中指定种子的季节、生长期和收获物。",
        inputSchema={"type": "object", "properties": {"seed_id": {"type": "string", "minLength": 1, "maxLength": 128}},
                     "required": ["seed_id"], "additionalProperties": False},
        annotations=types.ToolAnnotations(readOnlyHint=True),
    ),
)


ACTION_ID_FIELDS = {
    "session_id": {"type": "string", "minLength": 1, "maxLength": 128},
    "control_epoch": {"type": "integer", "minimum": 0, "maximum": 2147483647},
    "operation_id": {"type": "string", "minLength": 1, "maxLength": 128},
}

FARM_WORK_TOOL = types.Tool(
    name="farm_work",
    description="根据 farm_details 的 operations 同帧状态，在标准农场指定格执行一次作业。只用右黄区受管箱。"
                "stack 为源格当前总量，quantity 为本次授权数量。receipt_only 为真时只复查原回执。",
    inputSchema=farm_schema(ACTION_ID_FIELDS, TOOLS[0].inputSchema["properties"]["targets"]["items"]),
    annotations=types.ToolAnnotations(readOnlyHint=False, idempotentHint=True),
)


def _action_tool(name: str, description: str) -> types.Tool:
    properties = dict(ACTION_ID_FIELDS)
    if (
        name in HOMESTEAD_FIELDS and name not in TARGETLESS_COMMANDS
        or name in MINING_FIELDS or name in SOCIAL_TARGETS or name in SPECIAL_TARGETS
        or name in {"move_to", "farm_till", "farm_plant", "farm_water", "travel_to", "interact", "chest_transfer", "storage_label"} | FISHING_TARGETS
    ):
        properties["target"] = TOOLS[0].inputSchema["properties"]["targets"]["items"]
    for field in {
        "farm_plant": ("seed_id",),
        "interact": ("object_id",),
        "menu_choose": ("menu_id", "option_id"),
        "menu_close": ("menu_id",),
        "chest_transfer": ("menu_id",),
        "storage_label": ("menu_id",),
        "shop_buy": ("menu_id",),
        "shop_sell": ("menu_id",),
    }.get(name, ()):
        properties[field] = {"type": "string", "minLength": 1, "maxLength": 128}
    if name in MENU_COMMANDS:
        properties["menu_id"] = {"type": "string", "minLength": 1, "maxLength": 128}
    properties.update(ECONOMY_FIELDS.get(name, HOMESTEAD_FIELDS.get(name, {})))
    properties.update(FISHING_FIELDS.get(name, {}))
    properties.update(STORAGE_FIELDS.get(name, STORAGE_WORKFLOWS.get(name, {})))
    properties.update(MINING_FIELDS.get(name, {}))
    properties.update(SPECIAL_FIELDS.get(name, {}))
    properties.update(SOCIAL_FIELDS.get(name, QUEST_FIELDS.get(name, {})))
    optional = (ECONOMY_OPTIONAL_FIELDS | PICKUP_OPTIONAL_FIELDS | HOMESTEAD_OPTIONAL_FIELDS | MINING_OPTIONAL_FIELDS).get(name, {})
    if name == "travel_to":
        optional = {"receipt_only": {"type": "boolean", "description": "只复查同一趟跨图的原回执，不发起移动。"}}
    if name == "farm_batch":
        properties["action"] = {"enum": list(BATCH_ACTIONS)}
        properties["targets"] = {
            "type": "array", "minItems": 1, "maxItems": 16, "uniqueItems": True,
            "items": TOOLS[0].inputSchema["properties"]["targets"]["items"],
        }
    return types.Tool(
        name=name,
        description=description + "。从 observe 传入 session_id、control_epoch；重试保持 operation_id 和参数一致。",
        inputSchema={
            "type": "object", "properties": {**properties, **optional}, "required": list(properties),
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(readOnlyHint=False, idempotentHint=True),
    )


SHOP_BUY_RECEIPT_TOOL = types.Tool(
    name="shop_buy_receipt",
    description="只查询原购种请求的回执，传入原 shop_buy 的完整参数。取得回执后重读钱包和库存核对结果。",
    inputSchema=_action_tool("shop_buy", "").inputSchema,
    annotations=types.ToolAnnotations(readOnlyHint=True, idempotentHint=True),
)

EXIT_TO_TITLE_FIELDS = {
    **{key: {"type": "string", "minLength": 1, "maxLength": 128} for key in ("save_key", "farmer_id", "map_id")},
    "confirm_discard_unsaved": {"type": "boolean", "const": True},
}
EXIT_TO_TITLE_TOOL = types.Tool(
    name="exit_to_title",
    description="仅供明确授权的隔离单人档测试。丢弃未保存进度并返回游戏标题。"
    "从最近一次 observe 复制存档、农夫、地图、会话和控制代次。查询同一次操作时沿用原编号和全部原参数。",
    inputSchema={
        "type": "object",
        "properties": {**ACTION_ID_FIELDS, **EXIT_TO_TITLE_FIELDS},
        "required": [*ACTION_ID_FIELDS, *EXIT_TO_TITLE_FIELDS],
        "additionalProperties": False,
    },
    annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True),
)


ACTION_TOOLS = (
    _action_tool("move_to", "在当前地图走到指定格"),
    _action_tool("stop", "停止本 MCP 客户端的操作并释放控制权"),
    _action_tool("farm_till", "在农场使用基础锄头锄一格"),
    _action_tool("farm_plant", "在已耕空地播一粒原版作物种子，seed_id 使用稳定物品 ID"),
    _action_tool("farm_water", "用基础水壶浇一格，已湿润时直接返回"),
    _action_tool("travel_to", "经过游戏出口走到指定地图和格子"),
    _action_tool("interact", "走近并交互，使用 observe 中对象的 target 和 id。starter_gift 可领取农舍开局礼盒中的防风草种子"),
    _action_tool("menu_choose", "用 observe 中当前菜单与选项的 ID 选择对话选项"),
    _action_tool("menu_close", "关闭 observe 中指定的当前菜单"),
    _action_tool("inventory_move", "移动或拆分背包中的指定物品堆叠"),
    _action_tool("inventory_equip", "把背包物品穿戴到指定装备槽"),
    _action_tool("inventory_use", "正常食用一件背包中的可消耗品"),
    _action_tool("chest_place", "走近目标格并放置指定背包格位的一只普通木箱 (BC)130"),
    _action_tool("chest_transfer", "在当前打开的指定箱子和背包间转移物品"),
    _action_tool("storage_configure", "房主设置仓储区；每位农夫可设置自己的常驻保留清单，area 为 null 时仅更新清单"),
    _action_tool("storage_label", "为仓储区内当前持锁的箱子设置类别"),
    _action_tool("storage_expand", "为待存物品扩仓，背包里须有对应待存物"),
    _action_tool("shop_buy", "按观察到的单价购买指定商店条目"),
    _action_tool("shop_sell", "按观察到的单价出售指定背包物品"),
    _action_tool("farm_clear", "按指定障碍种类清理一格并核对掉落"),
    _action_tool("farm_scythe", "走近并朝指定格挥一次原版镰刀。原版多格扫掠可影响目标格外，回执列出覆盖范围和变化"),
    _action_tool("farm_fill", "从指定水源为水壶装水"),
    _action_tool("farm_fertilize", "从指定背包格位给目标地块施肥"),
    _action_tool("farm_harvest", "收获指定成熟作物，区分入包与落地"),
    _action_tool("farm_batch", "按给出的顺序照料目标地块，遇到失败返回剩余地块"),
    _action_tool("machine_load", "向指定空闲加工设备投入背包中的材料"),
    _action_tool("machine_collect", "从指定加工设备取出已完成的产物"),
    _action_tool("farm_ship", "从指定背包格位向出货箱放入明确数量"),
    _action_tool("farm_craft", "制作一份已学配方，烹饪仅在自家厨房可用"),
    _action_tool("animal_pet", "按今日和动物 ID 抚摸指定个体"),
    _action_tool("animal_feed", "用背包中的一份干草填指定动物饲槽"),
    _action_tool("animal_collect", "按今日和动物 ID 用对应工具收取产物"),
    _action_tool("farm_sleep", "确认当前日期后使用指定床铺进入夜间结算"),
    _action_tool("farm_settle", "确认当前日期和结算菜单后结束出货结算"),
    _action_tool("farm_build_order", "从当前木匠菜单选择蓝图并提交指定建造位置"),
    _action_tool("tool_upgrade_order", "从当前铁匠升级菜单按报价下单"),
    _action_tool("tool_upgrade_collect", "在铁匠铺领取指定的已完成工具"),
)

FISHING_TOOLS = (
    _action_tool("fish_once", "从指定站位向目标水格抛一竿。抛竿力度用百分数指定，落到其他格时收竿"),
    _action_tool("fishing_attach", "将指定背包鱼饵堆或一个浮标装入鱼竿空槽"),
    _action_tool("fishing_detach", "将指定槽的鱼饵或浮标卸回背包"),
    _action_tool("crab_pot_place", "在相邻目标水格放一个指定栏位的蟹笼"),
    _action_tool("crab_pot_bait", "使用指定栏位的鱼饵为相邻蟹笼装饵"),
    _action_tool("crab_pot_collect", "收取相邻蟹笼的已成熟产物"),
)

SPECIAL_TOOLS = tuple(_action_tool(name, SPECIAL_DESCRIPTIONS[name]) for name in SPECIAL_COMMANDS)

MINING_TOOLS = (
    _action_tool("mine_node", "走到当前矿层的指定节点旁，用镐有限次敲击并核对资源"),
    _action_tool("mine_pickup", "领取当前矿层由原版标识指认的地面掉落物"),
    _action_tool("mine_reward", "接近并领取当前普通矿层已观测的原版宝箱或煤炭包，核对消费与实得"),
    _action_tool("mine_engage", "用近战武器应对当前矿层指定怪物，达到生命值下限或超时即停止"),
    _action_tool("mine_transition", "通过当前观察到的原版矿井入口、梯子或电梯到达指定楼层，入口层为 0"),
    _action_tool("mine_scythe", "用当前矿层观察到的镰刀挥击一处已识别杂草。原版扫掠可影响邻格，回执列出实测范围与变化"),
)

_LADDER_DEFENSE_FIELDS = {
    "target": TOOLS[0].inputSchema["properties"]["targets"]["items"],
    "visit_id": ACTION_ID_FIELDS["operation_id"],
    "target_id": ACTION_ID_FIELDS["operation_id"],
    "destination_level": {"type": "integer", "minimum": 2, "maximum": 120},
}

MINE_SURVIVAL_TOOL = types.Tool(
    name=MINE_SURVIVAL_COMMAND,
    description="启用、续租或停用单人矿井实时保护，也可请求保护模式处理指定下层梯子的挡路威胁。处理后重新观察。",
    inputSchema={
        "type": "object",
        "properties": {
            **ACTION_ID_FIELDS,
            "mode": {"enum": ["enable", "renew", "disable", "defend_ladder"]},
            **_LADDER_DEFENSE_FIELDS,
            "lease_seconds": {"type": "integer", "minimum": 1, "maximum": 120},
            "min_health": {"type": "integer", "minimum": 1, "maximum": 999},
            "food_stamina_threshold": {"type": "integer", "minimum": 1, "maximum": 24},
            "shell_pickaxe": {
                "type": "object",
                "properties": {
                    "max_hits": {"type": "integer", "minimum": 1, "maximum": 10},
                    "stamina_reserve": {"type": "integer", "minimum": 0, "maximum": 270},
                },
                "required": ["max_hits", "stamina_reserve"],
                "additionalProperties": False,
            },
            "food_allowlist": {
                "type": "array", "maxItems": 32, "items": {
                    "type": "object", "additionalProperties": False, "required": ["item_id", "reserve"],
                    "properties": {"item_id": {"type": "string", "pattern": r"^\(O\).+$", "maxLength": 128},
                                   "reserve": {"type": "integer", "minimum": 0, "maximum": 99999}},
                },
            },
        },
        "required": [*ACTION_ID_FIELDS, "mode"],
        "additionalProperties": False,
        "if": {"properties": {"mode": {"const": "defend_ladder"}}},
        "else": {"not": {"anyOf": [{"required": [key]} for key in _LADDER_DEFENSE_FIELDS]}},
        "oneOf": [
            {"properties": {"mode": {"const": "enable"}}, "required": ["lease_seconds", "min_health"],
             "dependentSchemas": {"food_stamina_threshold": {
                 "required": ["food_allowlist"], "properties": {"food_allowlist": {"minItems": 1}},
             }}},
            {"properties": {"mode": {"const": "renew"}}, "required": ["lease_seconds"],
             "not": {"anyOf": [{"required": ["min_health"]}, {"required": ["food_allowlist"]},
                               {"required": ["food_stamina_threshold"]}, {"required": ["shell_pickaxe"]}]}},
            {"properties": {"mode": {"const": "disable"}},
             "not": {"anyOf": [{"required": ["lease_seconds"]}, {"required": ["min_health"]},
                               {"required": ["food_allowlist"]}, {"required": ["food_stamina_threshold"]}, {"required": ["shell_pickaxe"]}]}},
            {"properties": {"mode": {"const": "defend_ladder"}}, "required": list(_LADDER_DEFENSE_FIELDS),
             "not": {"anyOf": [{"required": [key]} for key in
                               ("lease_seconds", "min_health", "food_allowlist", "food_stamina_threshold", "shell_pickaxe")]}},
        ],
    },
    annotations=types.ToolAnnotations(readOnlyHint=False, idempotentHint=True),
)

NPC_INFO_TOOL = types.Tool(
    name="npc_info", description="查询 NPC 生日、日程和礼物资料。AgentControl 可查询当前安装的游戏数据，离线提供部分原版 1.6.15 示例。",
    inputSchema={"type": "object", "properties": {"npc_id": NPC_ID}, "required": ["npc_id"],
                 "additionalProperties": False},
    annotations=types.ToolAnnotations(readOnlyHint=True),
)

SOCIAL_TOOLS = (
    _action_tool("talk_to", "走近观察到的 NPC，复查位置后发起对话"),
    _action_tool("give_gift", "向观察到的 NPC 送出指定栏位、物品 ID 和品质的一件普通礼物"),
    _action_tool("quest_accept", "在当前公告板或信件上接受观察到的委托"),
    _action_tool("quest_deliver", "向观察到的委托人交付指定栏位的任务物品"),
    _action_tool("quest_claim", "领取已完成任务的金币奖励"),
    _action_tool("event_choose", "提交当前剧情对话页选项，或在提供继续选项时翻页"),
    _action_tool("bundle_donate", "在社区中心当前菜单为指定收集包捐献一项完整材料"),
    _action_tool("joja_purchase", "按当前 Joja 菜单报价购买指定项目"),
    _action_tool("island_depart", "在威利船舱使用售票机，核对船票扣款与姜岛码头到达"),
)

STORAGE_TOOLS = (
    _action_tool("storage_sort", "盘点仓储区，按分类整理箱子并核对物品总量"),
    _action_tool("backpack_prepare", "按目的清单存取物品并保留空格，返回实际数量与缺口"),
    types.Tool(name="storage_inspect", description="读取仓储区、箱子标签和当前农夫的常驻保留清单",
               inputSchema={"type": "object", "additionalProperties": False},
               annotations=types.ToolAnnotations(readOnlyHint=True)),
)

WALNUT_STATUS_TOOL = types.Tool(
    name="walnut_status",
    description=(
        "读取姜岛 130 颗金核桃的收集进度、已收集跳过项与背包缺件清单（弹弓、弹药、锄头、斧头、水壶、炸弹、香蕉、宝石、长笛块、化石等）。"
        "AI 应先调用本工具检查缺件，如缺件则反馈或从箱子取出补齐，齐备后一键调用 walnut_collect。"
    ),
    inputSchema={
        "type": "object",
        "properties": {
            "scope": {"enum": ["fast_auto", "all_ready", "all"]},
            "auto_unlock_parrots": {"type": "boolean"},
            "zones": {
                "type": "array",
                "items": {
                    "enum": [
                        "IslandSouth",
                        "IslandEast",
                        "IslandNorth",
                        "IslandWest",
                        "IslandSouthEast",
                        "Volcano",
                        "IslandGeneral",
                    ]
                },
            },
        },
        "additionalProperties": False,
    },
    annotations=types.ToolAnnotations(readOnlyHint=True),
)

WALNUT_COLLECT_TOOL = types.Tool(
    name="walnut_collect",
    description=(
        "一键运行本地确定性姜岛金核桃极速收集程序（全程本地直接驱动游戏桥，无需大模型逐格调用）。"
        "支持单人及多人联机（房主与客机 farmhand），自动跳过已收集金核桃，按最优路线收集并自动解锁鹦鹉通道。"
        "联机客机或多名玩家在线时会自动降级跳过单方面强制跨日睡觉（auto_sleep）并给出提示。"
        "支持 strict_items（缺件即暂停）与 dry_run（仅预览）。"
        "从 observe 或 walnut_status 传入 session_id、control_epoch 和 operation_id。"
    ),
    inputSchema={
        "type": "object",
        "properties": {
            **ACTION_ID_FIELDS,
            "scope": {"enum": ["fast_auto", "all_ready", "all"]},
            "auto_unlock_parrots": {"type": "boolean"},
            "auto_depart_island": {"type": "boolean"},
            "auto_sleep": {"type": "boolean"},
            "max_days": {"type": "integer", "minimum": 1, "maximum": 30},
            "zones": WALNUT_STATUS_TOOL.inputSchema["properties"]["zones"],
            "walnut_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 64}},
            "strict_items": {"type": "boolean"},
            "dry_run": {"type": "boolean"},
            "max_actions": {"type": "integer", "minimum": 1, "maximum": 2000},
            "min_energy": {"type": "number", "minimum": 0, "maximum": 270},
            "stop_at": {"type": "integer", "minimum": 600, "maximum": 2600},
        },
        "required": list(ACTION_ID_FIELDS),
        "additionalProperties": False,
    },
    annotations=types.ToolAnnotations(readOnlyHint=False, idempotentHint=True),
)

WALNUT_TOOLS = (WALNUT_STATUS_TOOL, WALNUT_COLLECT_TOOL)


def _result(payload: dict[str, Any], *, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structuredContent=payload,
        isError=is_error,
    )


def _call(backend: GameBackend, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
    if name == "npc_info":
        entry = npc_info(arguments["npc_id"])
        query = getattr(backend, "npc_info", None)
        if query is not None:
            try:
                return _result({"backend": backend.name, **query(**arguments)})
            except BackendError as error:
                if entry is None:
                    return _result({"ok": False, "reason": error.reason, "message": error.message}, is_error=True)
        return _result({"ok": True, **entry} if entry else {"ok": False, "reason": "npc_info_missing"},
                       is_error=entry is None)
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
        if name in {"farm_snapshot", "farm_details", "crop_info"}:
            sample = getattr(backend, name, None)
            if sample is None:
                return _result({"ok": False, "reason": "unsupported_op"}, is_error=True)
            return _result({"backend": backend.name, "ok": True, **sample(**arguments)})
        snapshot = build_observation_envelope(backend, targets)
        if name == "storage_inspect":
            observation = snapshot.observation
            if observation.storage is None:
                return _result({"ok": False, "reason": "storage_unsupported"}, is_error=True)
            return _result({"ok": True, "session_id": observation.session_id,
                            "control_epoch": observation.control_epoch, **observation.storage})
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
        if isinstance(backend, AgentControlBackend) and (owner := os.getenv("STARDEW_MCP_CONTROL_OWNER")) is not None:
            if re.fullmatch("[0-9a-f]{32}", owner) is None:
                raise ValueError("STARDEW_MCP_CONTROL_OWNER 必须是 32 位小写十六进制控制标识")
            backend.owner = owner
    except ValueError as error:
        backend = None
        config_error = str(error)
    batch_plans: dict[tuple[str, str], str] = {}
    storage_plans = {}
    offers_actions = backend_name == "fake" or selected_bridge == "agentcontrol"
    farm_details_tools = (*FARM_DETAILS_TOOLS, FARM_WORK_TOOL) if backend_name == "live" and selected_bridge == "agentcontrol" else ()

    offers_fishing = backend_name == "live" and selected_bridge == "agentcontrol"

    def social_tools():
        if backend is None or not offers_actions:
            return ()
        available = backend.capabilities().commands
        return tuple(tool for tool in SOCIAL_TOOLS if available.get(tool.name) == CapabilityStatus.AVAILABLE)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        if not offers_actions:
            return [*TOOLS, NPC_INFO_TOOL]
        return [*TOOLS, NPC_INFO_TOOL, FARM_SNAPSHOT_TOOL, *WALNUT_TOOLS, *farm_details_tools, *social_tools(),
                *(tool for tool in ACTION_TOOLS
                  if offers_fishing or tool.name not in STORAGE_FIELDS and tool.name not in {"farm_scythe", "chest_place"}),
                *((EXIT_TO_TITLE_TOOL, SHOP_BUY_RECEIPT_TOOL, *FISHING_TOOLS, *STORAGE_TOOLS, *MINING_TOOLS,
                   MINE_SURVIVAL_TOOL, *SPECIAL_TOOLS)
                  if offers_fishing else ())]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        if backend is None:
            return _result({
                "backend": backend_name, "ok": False, "status": "config_invalid",
                "message": config_error,
            }, is_error=name != "doctor")
        if name == WALNUT_STATUS_TOOL.name:
            reader = getattr(backend, "island_walnuts", None)
            if reader is None:
                return _result({"backend": backend.name, "ok": False, "reason": "unsupported_op"}, is_error=True)
            try:
                snapshot = await asyncio.to_thread(reader)
            except BackendError as error:
                return _result(
                    {"backend": backend.name, "ok": False, "status": error.status.value, "reason": error.reason, "message": error.message},
                    is_error=True,
                )
            report = audit_walnuts(
                snapshot["island_walnuts"],
                _inventory_from_snapshot(snapshot.get("inventory") or ()),
                scope=arguments.get("scope", "all_ready"),
                auto_unlock_parrots=arguments.get("auto_unlock_parrots", True),
                zones=arguments.get("zones"),
                multiplayer=snapshot.get("multiplayer"),
            )
            return _result(
                {
                    "backend": backend.name,
                    "ok": True,
                    "session_id": snapshot.get("session_id"),
                    "control_epoch": snapshot.get("control_epoch"),
                    "map_id": snapshot.get("map_id"),
                    **report.to_dict(),
                }
            )
        if name == WALNUT_COLLECT_TOOL.name:
            if not offers_actions or not isinstance(backend, ActionBackend) or getattr(backend, "island_walnuts", None) is None:
                return _result({"backend": backend.name, "status": "failed", "reason": "unsupported_op"}, is_error=True)
            config = WalnutRunConfig(
                scope=arguments.get("scope", "fast_auto"),
                auto_unlock_parrots=arguments.get("auto_unlock_parrots", True),
                auto_depart_island=arguments.get("auto_depart_island", True),
                auto_sleep=arguments.get("auto_sleep", False),
                max_days=int(arguments.get("max_days", 10)),
                zones=tuple(arguments["zones"]) if arguments.get("zones") else None,
                walnut_ids=tuple(arguments["walnut_ids"]) if arguments.get("walnut_ids") else None,
                strict_items=arguments.get("strict_items", False),
                dry_run=arguments.get("dry_run", False),
                max_actions=int(arguments.get("max_actions", 600)),
                min_energy=float(arguments.get("min_energy", 12.0)),
                stop_at=int(arguments.get("stop_at", 2330)),
                poll_interval=0.0 if backend.name == "fake" else 0.05,
            )
            runner = WalnutRunner(
                backend,
                config,
                session_id=arguments["session_id"],
                control_epoch=int(arguments["control_epoch"]),
                operation_prefix=arguments["operation_id"],
            )
            try:
                outcome = await asyncio.to_thread(runner.run)
            except BackendError as error:
                return _result(
                    {"backend": backend.name, "status": "failed", "reason": error.reason, "message": error.message},
                    is_error=True,
                )
            return _result(
                {"backend": backend.name, "operation_id": arguments["operation_id"], **outcome.to_dict()},
                is_error=outcome.status not in {"succeeded", "partial", "preview"},
            )
        if name == EXIT_TO_TITLE_TOOL.name:
            if not isinstance(backend, AgentControlBackend):
                return _result({"status": "failed", "reason": "unsupported_op"}, is_error=True)
            request = ActionRequest(
                name, arguments["session_id"], int(arguments["control_epoch"]), arguments["operation_id"],
                action_args={key: arguments[key] for key in EXIT_TO_TITLE_FIELDS},
            )
            receipt = await run_action_request(backend, request)
            if receipt["status"] == "succeeded" and (
                any(receipt.get(key) != arguments[key] for key in ACTION_ID_FIELDS)
                or receipt.get("reason") != "returned_to_title"
                or not isinstance(after := receipt.get("after"), dict)
                or after.get("title_reached") is not True or after.get("session_invalidated") is not True
            ):
                receipt = {"status": "unknown", "reason": "title_unconfirmed", "operation_id": request.operation_id}
            return _result({"backend": backend.name, **receipt}, is_error=receipt["status"] != "succeeded")
        if name == "farm_work":
            if not isinstance(backend, AgentControlBackend):
                return _result({"status": "failed", "reason": "unsupported_op"}, is_error=True)
            request = farm_request(arguments)
            receipt = await run_action_request(backend, request, poll=arguments.get("receipt_only", False))
            if (receipt.get("operation_id") != request.operation_id or receipt.get("session_id") != request.session_id
                    or receipt.get("control_epoch") != request.control_epoch and receipt.get("status") == "succeeded"
                    or receipt.get("target") != request.target.to_dict()):
                receipt = {"status": "unknown", "reason": "farm_receipt_mismatch", "operation_id": request.operation_id}
            return _result({"backend": backend.name, **receipt}, is_error=receipt["status"] != "succeeded")
        if name == "shop_buy_receipt":
            if not isinstance(backend, AgentControlBackend):
                return _result({"status": "failed", "reason": "unsupported_op"}, is_error=True)
            request = action_request("shop_buy", arguments)
            try:
                receipt = await asyncio.to_thread(backend.action, request, poll=True)
            except BackendError as error:
                receipt = {"status": "unknown", "reason": error.reason, "operation_id": request.operation_id}
            return _result({"backend": backend.name, **receipt}, is_error=receipt["status"] != "succeeded")
        if name == MINE_SURVIVAL_COMMAND:
            if not isinstance(backend, AgentControlBackend):
                return _result({"status": "failed", "reason": "unsupported_op"}, is_error=True)
            action_args = {"mode": arguments["mode"], **{
                key: int(arguments[key]) for key in ("lease_seconds", "min_health") if key in arguments
            }}
            if arguments["mode"] == "defend_ladder":
                target = arguments["target"]
                action_args.update(visit_id=arguments["visit_id"], target_id=arguments["target_id"],
                                   destination_level=int(arguments["destination_level"]),
                                   target=TileRef(target["map_id"], int(target["x"]), int(target["y"])).to_dict())
            if "food_stamina_threshold" in arguments:
                threshold = arguments["food_stamina_threshold"]
                if (arguments["mode"] != "enable" or type(threshold) is not int or not 1 <= threshold <= 24
                        or not arguments.get("food_allowlist")):
                    return _result({"status": "failed", "reason": "invalid_mine_food_stamina_threshold"}, is_error=True)
                action_args["food_stamina_threshold"] = threshold
            if "shell_pickaxe" in arguments:
                shell = arguments["shell_pickaxe"]
                if arguments["mode"] != "enable" or not valid_shell_pickaxe(shell):
                    return _result({"status": "failed", "reason": "invalid_mine_shell_pickaxe"}, is_error=True)
                action_args["shell_pickaxe"] = shell
            if "food_allowlist" in arguments:
                food = arguments["food_allowlist"]
                if len({entry["item_id"] for entry in food}) != len(food):
                    return _result({"status": "failed", "reason": "invalid_mine_survival_food"}, is_error=True)
                action_args["food_allowlist"] = [
                    {"item_id": entry["item_id"], "reserve": int(entry["reserve"])} for entry in food
                ]
            request = ActionRequest(
                name, arguments["session_id"], int(arguments["control_epoch"]), arguments["operation_id"],
                action_args=action_args,
            )
            receipt = await run_action_request(backend, request)
            if arguments["mode"] == "enable" and receipt["status"] == "succeeded":
                snapshot = receipt.get("after")
                returned = snapshot.get("shell_pickaxe") if isinstance(snapshot, dict) else None
                requested = action_args.get("shell_pickaxe")
                if requested is None:
                    confirmed = returned is None or (isinstance(returned, dict) and returned.get("enabled") is False
                                                     and returned.get("authorization_id") is None)
                else:
                    confirmed = (isinstance(returned, dict) and shell_pickaxe_authorized(returned, requested)
                                 and type(returned.get("hits_used")) is int and returned["hits_used"] == 0
                                 and returned.get("strikes") == [])
                if not confirmed:
                    receipt = {**receipt, "status": "unknown", "reason": "shell_pickaxe_configuration_unverified"}
            if "food_stamina_threshold" in action_args and receipt["status"] == "succeeded":
                snapshot = receipt.get("after")
                food = snapshot.get("food") if isinstance(snapshot, dict) else None
                returned = food.get("food_stamina_threshold") if isinstance(food, dict) else None
                if type(returned) is not int or returned != action_args["food_stamina_threshold"]:
                    receipt = {**receipt, "status": "unknown", "reason": "food_stamina_threshold_unverified"}
            return _result({"backend": backend.name, **receipt}, is_error=receipt["status"] != "succeeded")
        if name in STORAGE_WORKFLOWS:
            if not offers_fishing or not isinstance(backend, ActionBackend):
                return _result({"status": "failed", "reason": "unsupported_op"}, is_error=True)
            receipt = await run_storage(backend, name, arguments, storage_plans)
            return _result({"backend": backend.name, **receipt}, is_error=receipt["status"] != "succeeded")
        if name in SOCIAL_COMMANDS:
            unavailable = ("read_only_bridge" if not offers_actions else
                           "fake_scenario_unavailable" if backend_name == "fake"
                           and backend.capabilities().commands.get(name) != CapabilityStatus.AVAILABLE else None)
            if unavailable:
                return _result({"backend": backend.name, "status": "failed", "reason": "unavailable",
                                "detail": unavailable}, is_error=True)
        if name in WRITE_COMMANDS or name == "farm_batch":
            if (not offers_actions or name in (*FISHING_COMMANDS, *MINING_COMMANDS, *SPECIAL_COMMANDS) and not offers_fishing
                    or not isinstance(backend, ActionBackend)):
                return _result({"status": "failed", "reason": "unsupported_op"}, is_error=True)
            receipt = (await run_batch(backend, arguments, batch_plans) if name == "farm_batch"
                       else await run_action(backend, name, arguments))
            if name in SOCIAL_COMMANDS and receipt.get("reason") in {"unsupported_op", "multiplayer_unsupported"}:
                receipt = {**receipt, "reason": "unavailable", "detail": receipt["reason"]}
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
