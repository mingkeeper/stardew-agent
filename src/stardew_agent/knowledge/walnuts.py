"""姜岛 130 颗金核桃（原版 1.6.15）完整资料与解锁拓扑。

数据来源：本地《星露谷物语》1.6.15 ``Stardew Valley.dll`` 内部追踪键
（``collectedNutTracker``、``limitedNutDrops`` 及各 ``IslandLocation`` 字段）与中文 Wiki。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

GAME_VERSION = "1.6.15"
TOTAL_WALNUTS = 130

TrackerKind = Literal["collected_nut_tracker", "limited_nut_drop", "location_flag"]
ExecutionTier = Literal["fast_auto", "farm_rng", "quest_chain"]
ItemCategory = Literal["tool", "weapon", "ammo", "consumable", "furniture", "fossil", "seed", "mineral"]


@dataclass(frozen=True, slots=True)
class ItemRequirement:
    """收集某颗或某批金核桃所需的背包物品/工具。"""

    key: str
    name_zh: str
    item_ids: tuple[str, ...]
    quantity: int = 1
    category: ItemCategory = "consumable"
    note: str = ""


@dataclass(frozen=True, slots=True)
class ParrotUnlockSpec:
    """姜岛鹦鹉解锁节点（按顺序自动解锁区域）。"""

    unlock_key: str
    perch_id: str
    name_zh: str
    map_id: str
    tile: tuple[int, int]
    cost: int
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WalnutSpec:
    """单处或单池金核桃规格。"""

    walnut_id: str
    name_zh: str
    zone: str
    map_id: str
    tile: tuple[int, int] | None
    amount: int
    tracker_kind: TrackerKind
    tracker_key: str
    method: str
    execution_tier: ExecutionTier
    route_order: int
    required_unlocks: tuple[str, ...] = ()
    required_items: tuple[ItemRequirement, ...] = ()
    conditions: tuple[str, ...] = ()
    extra: tuple[tuple[str, str], ...] = ()


# ---------------------------------------------------------------------------
# 常用工具与物品需求定义（使用原版 1.6 QualifiedItemId）

REQ_HOE = ItemRequirement(
    key="hoe",
    name_zh="锄头",
    item_ids=("(T)Hoe", "(T)CopperHoe", "(T)SteelHoe", "(T)GoldHoe", "(T)IridiumHoe"),
    category="tool",
    note="用于挖掘姜岛所有隐藏核桃格与日记残页宝藏",
)
REQ_AXE = ItemRequirement(
    key="axe",
    name_zh="斧头",
    item_ids=("(T)Axe", "(T)CopperAxe", "(T)SteelAxe", "(T)GoldAxe", "(T)IridiumAxe"),
    category="tool",
    note="用于砍击雷欧树屋内的核桃树",
)
REQ_WATERING_CAN = ItemRequirement(
    key="watering_can",
    name_zh="水壶",
    item_ids=(
        "(T)WateringCan",
        "(T)CopperWateringCan",
        "(T)SteelWateringCan",
        "(T)GoldWateringCan",
        "(T)IridiumWateringCan",
    ),
    category="tool",
    note="用于打地鼠（沙地鼠）及火山岩浆铺路",
)
REQ_PICKAXE = ItemRequirement(
    key="pickaxe",
    name_zh="十字镐",
    item_ids=("(T)Pickaxe", "(T)CopperPickaxe", "(T)SteelPickaxe", "(T)GoldPickaxe", "(T)IridiumPickaxe"),
    category="tool",
    note="用于敲击贻贝矿石与火山矿石",
)
REQ_FISHING_ROD = ItemRequirement(
    key="fishing_rod",
    name_zh="鱼竿",
    item_ids=("(T)TrainingRod", "(T)BambooPole", "(T)FiberglassRod", "(T)IridiumRod", "(T)AdvancedIridiumRod"),
    category="tool",
    note="用于西部海星池塘钓鱼与姜岛钓鱼掉落池",
)
REQ_SLINGSHOT = ItemRequirement(
    key="slingshot",
    name_zh="弹弓",
    item_ids=("(W)32", "(W)33", "(W)34"),
    category="tool",
    note="用于姜岛北部火山口左侧树上射落金核桃（任意弹弓均可）",
)
REQ_SLINGSHOT_AMMO = ItemRequirement(
    key="slingshot_ammo",
    name_zh="弹弓弹药（石头/矿石/爆炸弹药等）",
    item_ids=("(O)390", "(O)378", "(O)380", "(O)384", "(O)386", "(O)382", "(O)441", "(O)768"),
    quantity=5,
    category="ammo",
    note="需装填或放入背包供弹弓装填，普通石头 (O)390 即可",
)
REQ_BOMB = ItemRequirement(
    key="bomb",
    name_zh="炸弹",
    item_ids=("(O)287", "(O)286", "(O)288"),
    quantity=1,
    category="consumable",
    note="用于炸开姜岛北部考古洞穴前的巨石（救出蜗牛教授）",
)
REQ_BANANA = ItemRequirement(
    key="banana",
    name_zh="香蕉",
    item_ids=("(O)91",),
    quantity=1,
    category="consumable",
    note="用于姜岛东部香蕉祭坛（获得 3 颗金核桃）",
)
REQ_MELEE_WEAPON = ItemRequirement(
    key="melee_weapon",
    name_zh="近战武器",
    item_ids=(),  # 任意 (W) 且非弹弓，由 audit 按前缀识别
    category="weapon",
    note="用于虎纹史莱姆与火山地牢战斗",
)
REQ_FLUTE_BLOCKS = ItemRequirement(
    key="flute_block",
    name_zh="长笛块",
    item_ids=("(O)464", "(BC)464"),
    quantity=5,
    category="furniture",
    note="雨天在姜岛东南部为美人鱼演奏 2-11-9-5-7 音高（获得 5 颗金核桃）",
)
REQ_GEM_AMETHYST = ItemRequirement(key="gem_amethyst", name_zh="紫水晶", item_ids=("(O)66",), category="mineral", note="宝石鸟祭坛候选宝石")
REQ_GEM_AQUAMARINE = ItemRequirement(key="gem_aquamarine", name_zh="海蓝宝石", item_ids=("(O)62",), category="mineral", note="宝石鸟祭坛候选宝石")
REQ_GEM_EMERALD = ItemRequirement(key="gem_emerald", name_zh="绿宝石", item_ids=("(O)60",), category="mineral", note="宝石鸟祭坛候选宝石")
REQ_GEM_RUBY = ItemRequirement(key="gem_ruby", name_zh="红宝石", item_ids=("(O)64",), category="mineral", note="宝石鸟祭坛候选宝石")
REQ_GEM_TOPAZ = ItemRequirement(key="gem_topaz", name_zh="黄水晶", item_ids=("(O)68",), category="mineral", note="宝石鸟祭坛候选宝石")

# 考古帐篷 11 件化石
REQ_FOSSIL_SKULL = ItemRequirement(key="fossil_skull", name_zh="化石头骨", item_ids=("(O)820",), category="fossil")
REQ_FOSSIL_SPINE = ItemRequirement(key="fossil_spine", name_zh="化石脊椎", item_ids=("(O)821",), category="fossil")
REQ_FOSSIL_TAIL = ItemRequirement(key="fossil_tail", name_zh="化石尾巴", item_ids=("(O)822",), category="fossil")
REQ_FOSSIL_LEG = ItemRequirement(key="fossil_leg", name_zh="化石腿", item_ids=("(O)823",), quantity=2, category="fossil")
REQ_FOSSIL_RIBS = ItemRequirement(key="fossil_ribs", name_zh="化石肋骨", item_ids=("(O)824",), category="fossil")
REQ_SNAKE_SKULL = ItemRequirement(key="snake_skull", name_zh="蛇头骨", item_ids=("(O)825",), category="fossil")
REQ_SNAKE_VERTEBRAE = ItemRequirement(key="snake_vertebrae", name_zh="蛇脊椎骨", item_ids=("(O)826",), quantity=2, category="fossil")
REQ_MUMMIFIED_BAT = ItemRequirement(key="mummified_bat", name_zh="木乃伊蝙蝠", item_ids=("(O)827",), category="fossil")
REQ_MUMMIFIED_FROG = ItemRequirement(key="mummified_frog", name_zh="木乃伊青蛙", item_ids=("(O)828",), category="fossil")

# 饕餮青蛙种子（若尚未种植成熟）
REQ_MELON_SEEDS = ItemRequirement(key="melon_seeds", name_zh="甜瓜种子", item_ids=("(O)479",), quantity=1, category="seed")
REQ_WHEAT_SEEDS = ItemRequirement(key="wheat_seeds", name_zh="小麦种子", item_ids=("(O)483",), quantity=1, category="seed")
REQ_GARLIC_SEEDS = ItemRequirement(key="garlic_seeds", name_zh="大蒜种子", item_ids=("(O)476",), quantity=1, category="seed")

REQ_GOLDEN_COCONUT = ItemRequirement(
    key="golden_coconut",
    name_zh="金色椰子",
    item_ids=("(O)791",),
    quantity=1,
    category="consumable",
    note="带到铁匠铺克林特处敲开首颗金色椰子必得 1 颗金核桃",
)

# ---------------------------------------------------------------------------
# 姜岛鹦鹉解锁链（按成本与解锁收益排序）

PARROT_UNLOCKS: tuple[ParrotUnlockSpec, ...] = (
    ParrotUnlockSpec(
        unlock_key="leo_hut",
        perch_id="Hut",
        name_zh="雷欧树屋鹦鹉（开启姜岛北部通道）",
        map_id="IslandHut",
        tile=(7, 6),
        cost=1,
        depends_on=("island_boat",),
    ),
    ParrotUnlockSpec(
        unlock_key="west_turtle",
        perch_id="Turtle",
        name_zh="姜岛南部海龟（开启姜岛西部农场）",
        map_id="IslandSouth",
        tile=(5, 9),
        cost=10,
        depends_on=("leo_hut",),
    ),
    ParrotUnlockSpec(
        unlock_key="dig_site_bridge",
        perch_id="Bridge",
        name_zh="姜岛北部断桥（开启挖掘场与考古帐篷）",
        map_id="IslandNorth",
        tile=(35, 52),
        cost=10,
        depends_on=("west_turtle",),
    ),
    ParrotUnlockSpec(
        unlock_key="farmhouse",
        perch_id="House",
        name_zh="姜岛农舍（解锁度假村前置）",
        map_id="IslandWest",
        tile=(81, 40),
        cost=20,
        depends_on=("west_turtle",),
    ),
    ParrotUnlockSpec(
        unlock_key="resort",
        perch_id="Resort",
        name_zh="海滩度假村（开启姜岛东南部与海盗湾）",
        map_id="IslandSouth",
        tile=(17, 22),
        cost=20,
        depends_on=("farmhouse",),
    ),
    ParrotUnlockSpec(
        unlock_key="island_trader",
        perch_id="Trader",
        name_zh="姜岛商人",
        map_id="IslandNorth",
        tile=(32, 72),
        cost=10,
        depends_on=("farmhouse",),
    ),
    ParrotUnlockSpec(
        unlock_key="parrot_express",
        perch_id="ParrotPlatforms",
        name_zh="鹦鹉快车（提升全岛穿梭速度）",
        map_id="IslandWest",
        tile=(72, 10),
        cost=10,
        depends_on=("west_turtle",),
    ),
)

PARROT_UNLOCK_BY_KEY: dict[str, ParrotUnlockSpec] = {u.unlock_key: u for u in PARROT_UNLOCKS}

# ---------------------------------------------------------------------------
# 全部 130 颗金核桃清单（顺序按最优路线编排：南 -> 东/树屋/祭坛 -> 北/挖掘场 -> 西/沉船/洞穴 -> 东南/海盗湾 -> 火山/锻造炉 -> 通用池）


def _bush(
    walnut_id: str,
    name_zh: str,
    zone: str,
    map_id: str,
    x: int,
    y: int,
    route_order: int,
    unlocks: tuple[str, ...],
    tracker_key: str | None = None,
) -> WalnutSpec:
    return WalnutSpec(
        walnut_id=walnut_id,
        name_zh=name_zh,
        zone=zone,
        map_id=map_id,
        tile=(x, y),
        amount=1,
        tracker_kind="collected_nut_tracker",
        tracker_key=tracker_key or f"Bush_{map_id}_{x}_{y}",
        method="bush",
        execution_tier="fast_auto",
        route_order=route_order,
        required_unlocks=unlocks,
    )


def _buried(
    walnut_id: str,
    name_zh: str,
    zone: str,
    map_id: str,
    x: int,
    y: int,
    route_order: int,
    unlocks: tuple[str, ...],
) -> WalnutSpec:
    return WalnutSpec(
        walnut_id=walnut_id,
        name_zh=name_zh,
        zone=zone,
        map_id=map_id,
        tile=(x, y),
        amount=1,
        tracker_kind="collected_nut_tracker",
        tracker_key=f"Buried_{map_id}_{x}_{y}",
        method="dig",
        execution_tier="fast_auto",
        route_order=route_order,
        required_unlocks=unlocks,
        required_items=(REQ_HOE,),
    )


WALNUT_CATALOG: tuple[WalnutSpec, ...] = (
    # ==================== 1. 姜岛南部 (1) ====================
    # 南部东北高台 (31, 5) 需由北部南缘 (43, 90) 传送口进入，故前置为 leo_hut
    _bush("bush_island_south_31_5", "南部东北角隐藏树丛", "IslandSouth", "IslandSouth", 31, 5, 29, ("leo_hut",)),

    # ==================== 2. 姜岛东部、雷欧树屋与宝石祭坛 (11) ====================
    _bush("bush_island_east_17_37", "东部丛林入口树丛", "IslandEast", "IslandEast", 17, 37, 20, ("island_boat",)),
    WalnutSpec(
        walnut_id="hut_tree",
        name_zh="雷欧树屋内右侧核桃树（斧头或镐砍击）",
        zone="IslandEast",
        map_id="IslandHut",
        tile=(10, 8),
        amount=1,
        tracker_kind="location_flag",
        tracker_key="IslandHut:treeNutObtained",
        method="hut_tree",
        execution_tier="fast_auto",
        route_order=21,
        required_unlocks=("island_boat",),
        required_items=(REQ_AXE,),
    ),
    WalnutSpec(
        walnut_id="banana_shrine",
        name_zh="东部香蕉祭坛（献上 1 根香蕉）",
        zone="IslandEast",
        map_id="IslandEast",
        tile=(16, 26),
        amount=3,
        tracker_kind="location_flag",
        tracker_key="IslandEast:bananaShrineComplete",
        method="banana_shrine",
        execution_tier="fast_auto",
        route_order=22,
        required_unlocks=("island_boat",),
        required_items=(REQ_BANANA,),
    ),
    _bush(
        "bush_island_shrine_23_34",
        "宝石鸟祭坛下方隐藏树丛",
        "IslandEast",
        "IslandShrine",
        23,
        34,
        23,
        ("island_boat",),
        tracker_key="Bush_IslandShrine_23_34",
    ),
    WalnutSpec(
        walnut_id="gem_birds_shrine",
        name_zh="宝石鸟四方祭坛（放置对应四颗宝石）",
        zone="IslandEast",
        map_id="IslandShrine",
        tile=(24, 22),
        amount=5,
        tracker_kind="location_flag",
        tracker_key="IslandShrine:puzzleFinished",
        method="gem_shrine",
        execution_tier="fast_auto",
        route_order=24,
        required_unlocks=("island_boat",),
        required_items=(REQ_GEM_AMETHYST, REQ_GEM_AQUAMARINE, REQ_GEM_EMERALD, REQ_GEM_RUBY, REQ_GEM_TOPAZ),
    ),

    # ==================== 3. 姜岛北部、挖掘场与考古帐篷 (30) ====================
    _bush("bush_island_north_9_84", "北部南缘西侧树丛", "IslandNorth", "IslandNorth", 9, 84, 30, ("leo_hut",)),
    _buried("buried_island_north_26_81", "北部入口石环埋藏点", "IslandNorth", "IslandNorth", 26, 81, 31, ("leo_hut",)),
    _buried("buried_island_north_42_77", "北部小径花环埋藏点", "IslandNorth", "IslandNorth", 42, 77, 32, ("leo_hut",)),
    _buried("buried_island_north_57_79", "北部东侧沙环埋藏点", "IslandNorth", "IslandNorth", 57, 79, 33, ("leo_hut",)),
    _buried("buried_island_north_62_54", "北部中段东侧石环埋藏点", "IslandNorth", "IslandNorth", 62, 54, 34, ("leo_hut",)),
    _bush("bush_island_north_45_38", "北部中段高台西侧树丛", "IslandNorth", "IslandNorth", 45, 38, 45, ("dig_site_bridge",)),
    _bush("bush_island_north_47_40", "北部中段高台东侧树丛", "IslandNorth", "IslandNorth", 47, 40, 46, ("dig_site_bridge",)),
    _bush("bush_island_north_56_27", "北部火山口右下暗道树丛", "IslandNorth", "IslandNorth", 56, 27, 37, ("leo_hut",)),
    _buried("buried_island_north_54_21", "北部火山口下方石环埋藏点", "IslandNorth", "IslandNorth", 54, 21, 38, ("leo_hut",)),
    WalnutSpec(
        walnut_id="slingshot_tree",
        name_zh="北部火山口左侧大树金核桃（弹弓射击）",
        zone="IslandNorth",
        map_id="IslandNorth",
        tile=(58, 9),
        amount=1,
        tracker_kind="location_flag",
        tracker_key="IslandNorth:treeNutShot",
        method="slingshot",
        execution_tier="fast_auto",
        route_order=39,
        required_unlocks=("leo_hut",),
        required_items=(REQ_SLINGSHOT, REQ_SLINGSHOT_AMMO),
    ),
    WalnutSpec(
        walnut_id="journal_scrap_10",
        name_zh="日记残页 #10 宝藏（火山口外弯树旁）",
        zone="IslandNorth",
        map_id="IslandNorth",
        tile=(27, 28),
        amount=1,
        tracker_kind="limited_nut_drop",
        tracker_key="Island_N_BuriedTreasureNut",
        method="journal_dig",
        execution_tier="fast_auto",
        route_order=40,
        required_unlocks=("leo_hut",),
        required_items=(REQ_HOE,),
        conditions=("journal_scrap_10",),
    ),
    _bush("bush_island_north_20_26", "北部火山前隐藏出口树丛", "IslandNorth", "IslandNorth", 20, 26, 41, ("leo_hut",)),
    WalnutSpec(
        walnut_id="bush_island_north_13_33",
        name_zh="北部火山外水道西岸树丛",
        zone="IslandNorth",
        map_id="IslandNorth",
        tile=(13, 33),
        method="bush",
        execution_tier="fast_auto",
        amount=1,
        tracker_kind="collected_nut_tracker",
        tracker_key="Bush_IslandNorth_13_33",
        route_order=42,
        required_unlocks=("leo_hut",),
        required_items=(REQ_WATERING_CAN,),
    ),
    WalnutSpec(
        walnut_id="bush_island_north_5_30",
        name_zh="北部火山外水道最西端树丛",
        zone="IslandNorth",
        map_id="IslandNorth",
        tile=(5, 30),
        method="bush",
        execution_tier="fast_auto",
        amount=1,
        tracker_kind="collected_nut_tracker",
        tracker_key="Bush_IslandNorth_5_30",
        route_order=43,
        required_unlocks=("leo_hut",),
        required_items=(REQ_WATERING_CAN,),
    ),
    _buried("buried_island_north_19_13", "北部火山西侧悬崖埋藏点", "IslandNorth", "IslandNorth", 19, 13, 44, ("leo_hut",)),
    _buried("buried_island_north_19_39", "北部挖掘场上方花圈埋藏点", "IslandNorth", "IslandNorth", 19, 39, 47, ("dig_site_bridge",)),
    _bush("bush_island_north_4_42", "北部挖掘场西侧悬崖树丛", "IslandNorth", "IslandNorth", 4, 42, 48, ("dig_site_bridge",)),
    # 考古帐篷：2 份问卷 + 4 组化石 (13 颗)
    WalnutSpec(
        walnut_id="field_office_survey_flowers",
        name_zh="考古帐篷问卷：岛上紫色花朵数量（答案 22）",
        zone="IslandNorth",
        map_id="IslandFieldOffice",
        tile=(4, 7),
        amount=1,
        tracker_kind="location_flag",
        tracker_key="IslandFieldOffice:plantsRestoredLeft",
        method="field_office_survey",
        execution_tier="fast_auto",
        route_order=47,
        required_unlocks=("dig_site_bridge",),
        required_items=(REQ_BOMB,),
        extra=(("survey", "purple_flowers"), ("answer", "22")),
    ),
    WalnutSpec(
        walnut_id="field_office_survey_starfish",
        name_zh="考古帐篷问卷：岛上紫色海星数量（答案 18）",
        zone="IslandNorth",
        map_id="IslandFieldOffice",
        tile=(4, 7),
        amount=1,
        tracker_kind="location_flag",
        tracker_key="IslandFieldOffice:plantsRestoredRight",
        method="field_office_survey",
        execution_tier="fast_auto",
        route_order=48,
        required_unlocks=("dig_site_bridge",),
        required_items=(REQ_BOMB,),
        extra=(("survey", "purple_starfish"), ("answer", "18")),
    ),
    WalnutSpec(
        walnut_id="field_office_large_animal",
        name_zh="考古帐篷捐赠：大型动物化石全套（6 件）",
        zone="IslandNorth",
        map_id="IslandFieldOffice",
        tile=(4, 7),
        amount=6,
        tracker_kind="location_flag",
        tracker_key="IslandFieldOffice:large_animal",
        method="field_office_fossil",
        execution_tier="fast_auto",
        route_order=49,
        required_unlocks=("dig_site_bridge",),
        required_items=(
            REQ_BOMB,
            REQ_FOSSIL_SKULL,
            REQ_FOSSIL_SPINE,
            REQ_FOSSIL_TAIL,
            REQ_FOSSIL_LEG,
            REQ_FOSSIL_RIBS,
        ),
        extra=(("collection", "large_animal"),),
    ),
    WalnutSpec(
        walnut_id="field_office_snake",
        name_zh="考古帐篷捐赠：蛇化石全套（头骨 1 + 脊椎 2）",
        zone="IslandNorth",
        map_id="IslandFieldOffice",
        tile=(4, 7),
        amount=3,
        tracker_kind="location_flag",
        tracker_key="IslandFieldOffice:snake",
        method="field_office_fossil",
        execution_tier="fast_auto",
        route_order=50,
        required_unlocks=("dig_site_bridge",),
        required_items=(REQ_BOMB, REQ_SNAKE_SKULL, REQ_SNAKE_VERTEBRAE),
        extra=(("collection", "snake"),),
    ),
    WalnutSpec(
        walnut_id="field_office_frog",
        name_zh="考古帐篷捐赠：木乃伊青蛙",
        zone="IslandNorth",
        map_id="IslandFieldOffice",
        tile=(4, 7),
        amount=1,
        tracker_kind="location_flag",
        tracker_key="IslandFieldOffice:frog",
        method="field_office_fossil",
        execution_tier="fast_auto",
        route_order=51,
        required_unlocks=("dig_site_bridge",),
        required_items=(REQ_BOMB, REQ_MUMMIFIED_FROG),
        extra=(("collection", "frog"),),
    ),
    WalnutSpec(
        walnut_id="field_office_bat",
        name_zh="考古帐篷捐赠：木乃伊蝙蝠",
        zone="IslandNorth",
        map_id="IslandFieldOffice",
        tile=(4, 7),
        amount=1,
        tracker_kind="location_flag",
        tracker_key="IslandFieldOffice:bat",
        method="field_office_fossil",
        execution_tier="fast_auto",
        route_order=52,
        required_unlocks=("dig_site_bridge",),
        required_items=(REQ_BOMB, REQ_MUMMIFIED_BAT),
        extra=(("collection", "bat"),),
    ),

    # ==================== 4. 姜岛西部、沉船、水晶洞与青蛙洞 (53) ====================
    _bush("bush_island_west_104_3", "西部东北山顶树丛", "IslandWest", "IslandWest", 104, 3, 60, ("west_turtle",)),
    _buried("buried_island_west_88_14", "西部东北山崖埋藏点", "IslandWest", "IslandWest", 88, 14, 61, ("west_turtle",)),
    _bush("bush_island_west_75_29", "西部农舍上方山崖树丛", "IslandWest", "IslandWest", 75, 29, 62, ("west_turtle",)),
    _bush("bush_island_west_64_30", "西部农舍西北悬崖树丛", "IslandWest", "IslandWest", 64, 30, 63, ("west_turtle",)),
    _bush("bush_island_west_54_18", "西部虎纹史莱姆区东北树丛", "IslandWest", "IslandWest", 54, 18, 64, ("west_turtle",)),
    _bush("bush_island_west_38_56", "西部中段悬崖树丛", "IslandWest", "IslandWest", 38, 56, 65, ("west_turtle",)),
    _buried("buried_island_west_39_24", "西部史莱姆区花圈埋藏点", "IslandWest", "IslandWest", 39, 24, 66, ("west_turtle",)),
    _bush("bush_island_west_31_24", "西部核桃房东侧山腰树丛", "IslandWest", "IslandWest", 31, 24, 67, ("west_turtle",)),
    _bush("bush_island_west_25_30", "西部齐先生核桃房南侧树丛", "IslandWest", "IslandWest", 25, 30, 68, ("west_turtle",)),
    _bush("bush_island_west_15_3", "西部西北角高崖树丛", "IslandWest", "IslandWest", 15, 3, 69, ("west_turtle",)),
    _buried("buried_island_west_21_81", "西部海滩西南角埋藏点", "IslandWest", "IslandWest", 21, 81, 70, ("west_turtle",)),
    _buried("buried_island_west_30_75", "西部海滩中左埋藏点", "IslandWest", "IslandWest", 30, 75, 71, ("west_turtle",)),
    _buried("buried_island_west_43_74", "西部海滩中段埋藏点", "IslandWest", "IslandWest", 43, 74, 72, ("west_turtle",)),
    _buried("buried_island_west_62_76", "西部农田南侧沙滩埋藏点", "IslandWest", "IslandWest", 62, 76, 73, ("west_turtle",)),
    WalnutSpec(
        walnut_id="journal_scrap_4",
        name_zh="日记残页 #4 宝藏（伯迪小屋北侧草地）",
        zone="IslandWest",
        map_id="IslandWest",
        tile=(18, 42),
        amount=1,
        tracker_kind="limited_nut_drop",
        tracker_key="Island_W_BuriedTreasureNut",
        method="journal_dig",
        execution_tier="fast_auto",
        route_order=74,
        required_unlocks=("west_turtle",),
        required_items=(REQ_HOE,),
        conditions=("journal_scrap_4",),
    ),
    WalnutSpec(
        walnut_id="journal_scrap_6",
        name_zh="日记残页 #6 宝藏（西部东南角弯椰树）",
        zone="IslandWest",
        map_id="IslandWest",
        tile=(104, 74),
        amount=1,
        tracker_kind="limited_nut_drop",
        tracker_key="Island_W_BuriedTreasureNut2",
        method="journal_dig",
        execution_tier="fast_auto",
        route_order=75,
        required_unlocks=("west_turtle",),
        required_items=(REQ_HOE,),
        conditions=("journal_scrap_6",),
    ),
    _bush("bush_captain_room_2_4", "沉船船长室内隐藏树丛", "IslandWest", "CaptainRoom", 2, 4, 76, ("west_turtle",)),
    WalnutSpec(
        walnut_id="sand_duggy",
        name_zh="西部海滩打地鼠（阻挡洞口后敲击沙地鼠）",
        zone="IslandWest",
        map_id="IslandWest",
        tile=(37, 87),
        amount=1,
        tracker_kind="collected_nut_tracker",
        tracker_key="SandDuggy",
        method="whack_mole",
        execution_tier="fast_auto",
        route_order=77,
        required_unlocks=("west_turtle",),
        required_items=(REQ_HOE,),
    ),
    WalnutSpec(
        walnut_id="tide_pool_fish",
        name_zh="东南部海星潮汐池钓鱼",
        zone="IslandSouthEast",
        map_id="IslandSouthEast",
        tile=(19, 21),
        amount=1,
        tracker_kind="location_flag",
        tracker_key="IslandSouthEast:fishedWalnut",
        method="tide_pool_fish",
        execution_tier="fast_auto",
        route_order=91,
        required_unlocks=("resort",),
        required_items=(REQ_FISHING_ROD,),
    ),
    WalnutSpec(
        walnut_id="crystal_cave",
        name_zh="西部水晶洞记忆小游戏（5 轮音符）",
        zone="IslandWest",
        map_id="IslandWestCave1",
        tile=(6, 7),
        amount=3,
        tracker_kind="location_flag",
        tracker_key="IslandWestCave1:completed",
        method="crystal_cave",
        execution_tier="fast_auto",
        route_order=79,
        required_unlocks=("west_turtle",),
    ),
    WalnutSpec(
        walnut_id="gourmand_melon",
        name_zh="饕餮青蛙任务 1：展示成熟的甜瓜",
        zone="IslandWest",
        map_id="IslandFarmCave",
        tile=(4, 5),
        amount=5,
        tracker_kind="location_flag",
        tracker_key="IslandFarmCave:gourmand>=1",
        method="gourmand_frog",
        execution_tier="quest_chain",
        route_order=80,
        required_unlocks=("west_turtle",),
        required_items=(REQ_HOE, REQ_WATERING_CAN, REQ_MELON_SEEDS),
        conditions=("grown_melon",),
        extra=(("stage", "1"), ("crop", "Melon")),
    ),
    WalnutSpec(
        walnut_id="gourmand_wheat",
        name_zh="饕餮青蛙任务 2：展示成熟的小麦",
        zone="IslandWest",
        map_id="IslandFarmCave",
        tile=(4, 5),
        amount=5,
        tracker_kind="location_flag",
        tracker_key="IslandFarmCave:gourmand>=2",
        method="gourmand_frog",
        execution_tier="quest_chain",
        route_order=81,
        required_unlocks=("west_turtle",),
        required_items=(REQ_HOE, REQ_WATERING_CAN, REQ_WHEAT_SEEDS),
        conditions=("grown_wheat",),
        extra=(("stage", "2"), ("crop", "Wheat")),
    ),
    WalnutSpec(
        walnut_id="gourmand_garlic",
        name_zh="饕餮青蛙任务 3：展示成熟的大蒜",
        zone="IslandWest",
        map_id="IslandFarmCave",
        tile=(4, 5),
        amount=5,
        tracker_kind="location_flag",
        tracker_key="IslandFarmCave:gourmand>=3",
        method="gourmand_frog",
        execution_tier="quest_chain",
        route_order=82,
        required_unlocks=("west_turtle",),
        required_items=(REQ_HOE, REQ_WATERING_CAN, REQ_GARLIC_SEEDS),
        conditions=("grown_garlic",),
        extra=(("stage", "3"), ("crop", "Garlic")),
    ),
    WalnutSpec(
        walnut_id="birdie_quest",
        name_zh="伯迪任务：海盗的妻子（跨镇物品交换链）",
        zone="IslandWest",
        map_id="IslandWest",
        tile=(19, 44),
        amount=5,
        tracker_kind="collected_nut_tracker",
        tracker_key="Birdie",
        method="birdie_quest",
        execution_tier="quest_chain",
        route_order=83,
        required_unlocks=("west_turtle",),
    ),
    WalnutSpec(
        walnut_id="pool_mussel_nodes",
        name_zh="西部海滩敲击贻贝矿石（随机池 5 颗）",
        zone="IslandWest",
        map_id="IslandWest",
        tile=(28, 79),
        amount=5,
        tracker_kind="limited_nut_drop",
        tracker_key="MusselStone",
        method="mussel_nodes",
        execution_tier="farm_rng",
        route_order=84,
        required_unlocks=("west_turtle",),
        required_items=(REQ_PICKAXE,),
    ),
    WalnutSpec(
        walnut_id="pool_tiger_slime",
        name_zh="西部史莱姆林击败虎纹史莱姆（1 颗）",
        zone="IslandWest",
        map_id="IslandWest",
        tile=(48, 28),
        amount=1,
        tracker_kind="limited_nut_drop",
        tracker_key="TigerSlimeNut",
        method="tiger_slime",
        execution_tier="farm_rng",
        route_order=85,
        required_unlocks=("west_turtle",),
        required_items=(REQ_MELEE_WEAPON,),
    ),
    WalnutSpec(
        walnut_id="pool_island_farming",
        name_zh="姜岛农田收获单次收获作物（随机池 5 颗）",
        zone="IslandWest",
        map_id="IslandWest",
        tile=(82, 55),
        amount=5,
        tracker_kind="limited_nut_drop",
        tracker_key="IslandFarming",
        method="island_farming",
        execution_tier="farm_rng",
        route_order=86,
        required_unlocks=("west_turtle",),
        required_items=(REQ_HOE, REQ_WATERING_CAN),
    ),

    # ==================== 5. 姜岛东南部与海盗湾 (10) ====================
    _buried("buried_island_southeast_25_17", "东南部黄色海星菱形埋藏点", "IslandSouthEast", "IslandSouthEast", 25, 17, 90, ("resort",)),
    WalnutSpec(
        walnut_id="mermaid_song",
        name_zh="东南部雨天美人鱼长笛块演奏（2-11-9-5-7）",
        zone="IslandSouthEast",
        map_id="IslandSouthEast",
        tile=(21, 21),
        amount=5,
        tracker_kind="location_flag",
        tracker_key="IslandSouthEast:mermaidPuzzleFinished",
        method="mermaid_song",
        execution_tier="fast_auto",
        route_order=91,
        required_unlocks=("resort",),
        required_items=(REQ_FLUTE_BLOCKS,),
        conditions=("rainy_island",),
    ),
    _buried("buried_island_southeast_cave_36_26", "海盗湾内部木桶旁埋藏点", "IslandSouthEast", "IslandSouthEastCave", 36, 26, 92, ("resort",)),
    WalnutSpec(
        walnut_id="pirate_darts",
        name_zh="海盗湾飞镖小游戏（连胜 3 局）",
        zone="IslandSouthEast",
        map_id="IslandSouthEastCave",
        tile=(30, 8),
        amount=3,
        tracker_kind="limited_nut_drop",
        tracker_key="Darts",
        method="pirate_darts",
        execution_tier="fast_auto",
        route_order=93,
        required_unlocks=("resort",),
        conditions=("even_day_evening_2000",),
    ),

    # ==================== 6. 火山地牢与锻造炉 (19) ====================
    _bush("bush_caldera_28_36", "火山顶部锻造炉东侧树丛", "Volcano", "Caldera", 28, 36, 100, ("leo_hut", "caldera_or_volcano")),
    _bush("bush_caldera_9_34", "火山顶部锻造炉西侧树丛", "Volcano", "Caldera", 9, 34, 101, ("leo_hut", "caldera_or_volcano")),
    WalnutSpec(
        walnut_id="pool_volcano_mining",
        name_zh="火山地牢挖矿掉落（随机池 5 颗）",
        zone="Volcano",
        map_id="VolcanoDungeon",
        tile=None,
        amount=5,
        tracker_kind="limited_nut_drop",
        tracker_key="VolcanoMining",
        method="volcano_dungeon",
        execution_tier="farm_rng",
        route_order=102,
        required_unlocks=("leo_hut",),
        required_items=(REQ_PICKAXE, REQ_WATERING_CAN, REQ_MELEE_WEAPON),
    ),
    WalnutSpec(
        walnut_id="pool_volcano_monsters",
        name_zh="火山地牢击杀怪物掉落（随机池 5 颗）",
        zone="Volcano",
        map_id="VolcanoDungeon",
        tile=None,
        amount=5,
        tracker_kind="limited_nut_drop",
        tracker_key="VolcanoMonsterDrop",
        method="volcano_dungeon",
        execution_tier="farm_rng",
        route_order=103,
        required_unlocks=("leo_hut",),
        required_items=(REQ_MELEE_WEAPON, REQ_WATERING_CAN),
    ),
    WalnutSpec(
        walnut_id="pool_volcano_barrels",
        name_zh="火山地牢打碎木箱掉落（随机池 5 颗）",
        zone="Volcano",
        map_id="VolcanoDungeon",
        tile=None,
        amount=5,
        tracker_kind="limited_nut_drop",
        tracker_key="VolcanoBarrel",
        method="volcano_dungeon",
        execution_tier="farm_rng",
        route_order=104,
        required_unlocks=("leo_hut",),
        required_items=(REQ_MELEE_WEAPON, REQ_WATERING_CAN),
    ),
    WalnutSpec(
        walnut_id="pool_volcano_normal_chest",
        name_zh="火山地牢普通宝箱（1 颗）",
        zone="Volcano",
        map_id="VolcanoDungeon",
        tile=None,
        amount=1,
        tracker_kind="limited_nut_drop",
        tracker_key="VolcanoNormalChest",
        method="volcano_dungeon",
        execution_tier="farm_rng",
        route_order=105,
        required_unlocks=("leo_hut",),
        required_items=(REQ_MELEE_WEAPON, REQ_WATERING_CAN),
    ),
    WalnutSpec(
        walnut_id="pool_volcano_rare_chest",
        name_zh="火山地牢稀有宝箱（1 颗）",
        zone="Volcano",
        map_id="VolcanoDungeon",
        tile=None,
        amount=1,
        tracker_kind="limited_nut_drop",
        tracker_key="VolcanoRareChest",
        method="volcano_dungeon",
        execution_tier="farm_rng",
        route_order=106,
        required_unlocks=("leo_hut",),
        required_items=(REQ_MELEE_WEAPON, REQ_WATERING_CAN),
    ),

    # ==================== 7. 姜岛全区钓鱼与首颗金色椰子 (6) ====================
    WalnutSpec(
        walnut_id="pool_island_fishing",
        name_zh="姜岛任意水域钓鱼（随机池 5 颗）",
        zone="IslandGeneral",
        map_id="IslandSouth",
        tile=(21, 44),
        amount=5,
        tracker_kind="limited_nut_drop",
        tracker_key="IslandFishing",
        method="island_fishing",
        execution_tier="farm_rng",
        route_order=110,
        required_unlocks=("island_boat",),
        required_items=(REQ_FISHING_ROD,),
    ),
    WalnutSpec(
        walnut_id="golden_coconut",
        name_zh="铁匠铺敲开首颗金色椰子（必得 1 颗）",
        zone="IslandGeneral",
        map_id="Blacksmith",
        tile=(3, 15),
        amount=1,
        tracker_kind="collected_nut_tracker",
        tracker_key="GoldenCoconut",
        method="golden_coconut",
        execution_tier="farm_rng",
        route_order=111,
        required_unlocks=("island_boat",),
        required_items=(REQ_GOLDEN_COCONUT,),
        conditions=("clint_open",),
    ),
)

WALNUT_BY_ID: dict[str, WalnutSpec] = {spec.walnut_id: spec for spec in WALNUT_CATALOG}

assert sum(spec.amount for spec in WALNUT_CATALOG) == TOTAL_WALNUTS, (
    f"金核桃总数必须为 {TOTAL_WALNUTS}，当前为 {sum(spec.amount for spec in WALNUT_CATALOG)}"
)
