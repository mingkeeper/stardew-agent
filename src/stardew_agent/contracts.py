"""跨后端共享的观测、能力与游戏适配器契约。

约定来自总体设计的“稳定契约”一节：

* 地块使用地图 ID 加绝对格坐标 ``map_id, x, y``，x 向右、y 向下。
* 快照带稳定标识、会话与采样序号，物品使用游戏限定 ID。
* 地块字段用 ``None`` 表示未知，绝不把未知水分当成干地。
* 适配器声明能力状态，未实现的命令不进入能力表。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from . import SCHEMA_VERSION


class Facing(str, Enum):
    """农夫朝向；与游戏内方向一致。"""

    UP = "up"
    RIGHT = "right"
    DOWN = "down"
    LEFT = "left"


class TileKind(str, Enum):
    """地块种类；``UNKNOWN`` 表示观测不足，不能推断可耕或可走。"""

    SOIL = "soil"
    GRASS = "grass"
    WATER = "water"
    OBSTACLE = "obstacle"
    UNKNOWN = "unknown"


class CapabilityStatus(str, Enum):
    """单项能力的验证状态。"""

    AVAILABLE = "available"
    MISSING = "missing"
    UNVERIFIED = "unverified"


@dataclass(frozen=True, slots=True)
class TileRef:
    """同一地图内的绝对格坐标。"""

    map_id: str
    x: int
    y: int

    def __post_init__(self) -> None:
        if not self.map_id:
            raise ValueError("TileRef.map_id 不能为空")

    def to_dict(self) -> dict[str, Any]:
        return {"map_id": self.map_id, "x": self.x, "y": self.y}


@dataclass(frozen=True, slots=True)
class Crop:
    """地块上的作物；只记录稳定 ID 与可见生长信息。

    ``crop_id`` 为 ``None`` 时表示上游报告了作物、却没有给出稳定种子 ID；
    ``name`` 为 ``None`` 时表示没有可读名称。调用方应显示稳定 ID 或明确说
    不知道，而不是按 ID 猜名字。
    """

    crop_id: str | None = None
    name: str | None = None
    growth_stage: int | None = None
    dead: bool | None = None
    fully_grown: bool | None = None
    forage_crop_id: str | None = None

    def __post_init__(self) -> None:
        if self.crop_id == "":
            raise ValueError("Crop.crop_id 为空字符串；未知请用 None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "crop_id": self.crop_id,
            "name": self.name,
            "growth_stage": self.growth_stage,
            **({"dead": self.dead} if self.dead is not None else {}),
            **({"fully_grown": self.fully_grown} if self.fully_grown is not None else {}),
            **({"forage_crop_id": self.forage_crop_id} if self.forage_crop_id is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class Tile:
    """一块地块的观测。

    ``tillable``、``walkable``、``watered`` 为 ``None`` 时表示该字段未知，
    调用方必须把它与 ``False``（明确的干地或不可走）区分开。

    ``same_frame`` 表示该格是否与快照其余字段来自同一次游戏采样。定点补读
    （另一个请求）得到的格为 ``False``；只有 ``True`` 的格可与本次玩家、
    背包读数合并用于验收。

    ``placeable`` 是上游明确给出的“能在这里放置物件”读数；它不等于可走或
    可耕，所以不能据此推断 ``walkable``/``tillable``。
    """

    ref: TileRef
    kind: TileKind
    tillable: bool | None
    walkable: bool | None
    watered: bool | None
    crop: Crop | None = None
    same_frame: bool = True
    placeable: bool | None = None
    has_hoe_dirt: bool | None = None
    in_bounds: bool | None = None
    fishable: bool | None = None
    crab_pot: dict[str, Any] | None = None

    obstacle: str | None = None
    water_source: bool | None = None
    route_passable: bool | None = None
    route_clearance: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.ref.to_dict(),
            "kind": self.kind.value,
            "tillable": self.tillable,
            "walkable": self.walkable,
            "watered": self.watered,
            **({"obstacle": self.obstacle} if self.obstacle is not None else {}),
            **({"water_source": self.water_source} if self.water_source is not None else {}),
            **({"route_passable": self.route_passable} if self.route_passable is not None else {}),
            **({"route_clearance": self.route_clearance} if self.route_clearance is not None else {}),
            "crop": None if self.crop is None else self.crop.to_dict(),
            "placeable": self.placeable,
            "same_frame": self.same_frame,
            "has_hoe_dirt": self.has_hoe_dirt,
            "in_bounds": self.in_bounds,
            **({"fishable": self.fishable, "crab_pot": self.crab_pot} if self.fishable is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class InventoryItem:
    """背包中的一个栏位；同名不同 ID 的物品仍分开记录。

    ``item_id`` 为 ``None`` 时表示上游没有提供稳定 ID；不能按名称补一个 ID，
    也不能把同名物品合并成一条。``slot`` 是背包栏位序号，上游未提供时为
    ``None``；同名物品至少可以靠栏位序号区分。``quantity`` 为 ``None`` 表示
    上游没有给出数量，不能当成 0。
    """

    item_id: str | None
    name: str
    quantity: int | None
    slot: int | None = None
    quality: int | None = None
    max_stack: int | None = None
    fishing_rod: dict[str, Any] | None = None
    storage_category: str | None = None

    def __post_init__(self) -> None:
        if self.quantity is not None and self.quantity < 0:
            raise ValueError("InventoryItem.quantity 不能为负")
        if self.item_id == "":
            raise ValueError("InventoryItem.item_id 为空字符串；未知请用 None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "name": self.name,
            "quantity": self.quantity,
            "slot": self.slot,
            "quality": self.quality,
            "max_stack": self.max_stack,
            **({"fishing_rod": self.fishing_rod} if self.fishing_rod is not None else {}),
            **({"category": self.storage_category} if self.storage_category is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class Inventory:
    """背包观测，按栏位顺序保存。"""

    items: tuple[InventoryItem, ...] = ()
    capacity: int | None = None
    equipment: dict[str, Any] | None = None

    def find(self, item_id: str) -> InventoryItem | None:
        for item in self.items:
            if item.item_id == item_id:
                return item
        return None

    def quantity_of(self, item_id: str, *, object_item: bool = False, quality: int | None = None) -> int | None:
        """合计所有匹配栏位。仅在物品类别明确时兼容未限定的 Object ID。"""
        ids = {item_id}
        if object_item or item_id.startswith("(O)"):
            raw = item_id.removeprefix("(O)")
            if not raw.startswith("("):
                ids.update((raw, f"(O){raw}"))
        matches = [item for item in self.items if item.item_id in ids]
        if quality is not None and any(item.quality is None for item in matches):
            return None
        quantities = [item.quantity for item in matches if quality is None or item.quality == quality]
        if None in quantities:
            return None
        return sum(quantity for quantity in quantities if quantity is not None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "capacity": self.capacity,
            "equipment": self.equipment,
        }


@dataclass(frozen=True, slots=True)
class PlayerState:
    """当前农夫的身份与位置。

    ``farmer_id`` 为 ``None`` 表示上游没有给出农夫标识；这样的快照不算就绪。
    """

    farmer_id: str | None
    ref: TileRef
    facing: Facing | None
    energy: float | None = None
    current_tool_slot: int | None = None
    watering_can_water: int | None = None
    health: int | None = None
    max_health: int | None = None

    def __post_init__(self) -> None:
        if self.farmer_id == "":
            raise ValueError("PlayerState.farmer_id 为空字符串；未知请用 None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "farmer_id": self.farmer_id,
            **self.ref.to_dict(),
            "facing": None if self.facing is None else self.facing.value,
            "energy": self.energy,
            "current_tool_slot": self.current_tool_slot,
            "watering_can_water": self.watering_can_water,
            **({"health": self.health, "max_health": self.max_health} if self.health is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class Observation:
    """一次采样得到的农场快照。

    ``session_id`` 与 ``seq`` 共同标识本次加载和采样；同一会话内字段应来自
    同一帧，无法对齐的数据只保留未知。

    ``save_key``、``session_id``、``seq`` 为 ``None`` 表示上游没有提供稳定
    存档标识、会话标识或采样序号——不能由适配器编造。真实地块是否与背包同帧
    由 ``Tile.same_frame`` 单独标注。
    """

    save_key: str | None
    player: PlayerState
    location_name: str
    game_date: str | None
    game_time: int | None
    inventory: Inventory
    tiles: tuple[Tile, ...]
    session_id: str | None
    seq: int | None
    control_epoch: int = 0
    menu: str | None = None
    schema_version: int = SCHEMA_VERSION
    exits: tuple[dict[str, Any], ...] | None = None
    interactions: tuple[dict[str, Any], ...] | None = None
    menu_state: dict[str, Any] | None = None
    wallet: int | None = None
    fishing: dict[str, Any] | None = None
    storage: dict[str, Any] | None = None
    pickups: tuple[dict[str, Any], ...] | None = None
    mining: dict[str, Any] | None = None
    special: dict[str, Any] | None = None
    # Same-frame NPC, quest, event and progression state; absent on older bridges.
    social: dict[str, Any] | None = None
    wood_pickups: dict[str, Any] | None = None
    mine_survival: dict[str, Any] | None = None

    @property
    def map_id(self) -> str:
        return self.player.ref.map_id

    def tile(self, ref: TileRef) -> Tile | None:
        for tile in self.tiles:
            if tile.ref == ref:
                return tile
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "save_key": self.save_key,
            "session_id": self.session_id,
            "seq": self.seq,
            "control_epoch": self.control_epoch,
            "map_id": self.map_id,
            "location_name": self.location_name,
            "game_date": self.game_date,
            "game_time": self.game_time,
            "menu": self.menu,
            "exits": self.exits,
            "interactions": self.interactions,
            "menu_state": self.menu_state,
            "wallet": self.wallet,
            **({"fishing": self.fishing} if self.fishing is not None else {}),
            **({"storage": self.storage} if self.storage is not None else {}),
            **({"pickups": self.pickups} if self.pickups is not None else {}),
            **({"wood_pickups": self.wood_pickups} if self.wood_pickups is not None else {}),
            **({"mining": self.mining} if self.mining is not None else {}),
            **({"mine_survival": self.mine_survival} if self.mine_survival is not None else {}),
            **({"special": self.special} if self.special is not None else {}),
            **({"social": self.social} if self.social is not None else {}),
            "player": self.player.to_dict(),
            "inventory": self.inventory.to_dict(),
            "tiles": [tile.to_dict() for tile in self.tiles],
        }


@dataclass(frozen=True, slots=True)
class CapabilitySet:
    """适配器能力声明；只列出已有实现或明确标记缺口的命令。"""

    backend: str
    commands: Mapping[str, CapabilityStatus]
    schema_version: int = SCHEMA_VERSION
    game_version: str | None = None
    bridge_build: str | None = None

    def status_of(self, command: str) -> CapabilityStatus:
        return self.commands.get(command, CapabilityStatus.MISSING)

    def supports(self, command: str) -> bool:
        return self.status_of(command) is CapabilityStatus.AVAILABLE

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "backend": self.backend,
            "game_version": self.game_version,
            "bridge_build": self.bridge_build,
            "commands": {name: status.value for name, status in self.commands.items()},
        }


@dataclass(frozen=True, slots=True)
class ObservationEnvelope:
    """CLI 输出的一份完整快照：后端名、能力与观测。"""

    backend: str
    capabilities: CapabilitySet
    observation: Observation

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.observation.schema_version,
            "backend": self.backend,
            "capabilities": self.capabilities.to_dict(),
            "observation": self.observation.to_dict(),
        }


class DoctorStatus(str, Enum):
    """只读诊断的结论；只有 ``READY`` 允许返回退出码 0。"""

    CONFIG_INVALID = "config_invalid"
    PROCESS_NOT_RUNNING = "process_not_running"
    BRIDGE_UNAVAILABLE = "bridge_unavailable"
    BRIDGE_ERROR = "bridge_error"
    SAVE_NOT_LOADED = "save_not_loaded"
    OBSERVATION_INCOMPLETE = "observation_incomplete"
    READY = "ready"


class BackendError(Exception):
    """后端可分类的失败；``status`` 说明是哪一层前提不满足。

    连接失败、断线、超时和协议错误都必须以真实失败上报，不能伪装成
    “存档未载入”或“就绪”。
    """

    def __init__(self, status: DoctorStatus, reason: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.message = message

    def to_dict(self, backend: str) -> dict[str, Any]:
        return {"backend": backend, "ok": False, "status": self.status.value,
                "reason": self.reason, "message": self.message}


@dataclass(frozen=True, slots=True)
class DoctorReport:
    """只读诊断结果：进程、连接、存档、观测能力和字段缺口分开列。"""

    backend: str
    status: DoctorStatus
    game_dir: str | None
    game_version: str | None
    process_running: bool | None
    bridge_host: str
    bridge_port: int
    bridge_connected: bool
    save_loaded: bool | None
    message: str
    capabilities: CapabilitySet
    available_fields: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    observation: Observation | None = None

    @property
    def ok(self) -> bool:
        return self.status is DoctorStatus.READY

    @property
    def observation_ready(self) -> bool:
        """只有 ``READY`` 才算观测就绪；附带的部分快照不算。"""
        return self.ok and self.observation is not None

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.capabilities.schema_version,
            "backend": self.backend,
            "ok": self.ok,
            "exit_code": self.exit_code,
            "status": self.status.value,
            "message": self.message,
            "game": {
                "dir": self.game_dir,
                "version": self.game_version,
                "process_running": self.process_running,
            },
            "bridge": {
                "host": self.bridge_host,
                "port": self.bridge_port,
                "connected": self.bridge_connected,
                "save_loaded": self.save_loaded,
                "observation_ready": self.observation_ready,
                "build": self.capabilities.bridge_build,
            },
            "capabilities": self.capabilities.to_dict(),
            "fields": {
                "available": list(self.available_fields),
                "missing": list(self.missing_fields),
                "gaps": list(self.gaps),
            },
            "observation": None
            if self.observation is None
            else self.observation.to_dict(),
        }


FARM_COMMANDS = ("move_to", "stop", "farm_till", "farm_plant", "farm_water")
NAVIGATION_COMMANDS = ("travel_to", "interact", "menu_choose", "menu_close")
ECONOMY_COMMANDS = ("inventory_move", "inventory_equip", "inventory_use", "chest_transfer", "shop_buy", "shop_sell")
FISHING_COMMANDS = ("fish_once", "fishing_attach", "fishing_detach", "crab_pot_place", "crab_pot_bait", "crab_pot_collect")
HOMESTEAD_COMMANDS = ("farm_work", "farm_clear", "farm_scythe", "farm_fill", "farm_fertilize", "farm_harvest",
                      "machine_load", "machine_collect", "farm_ship", "farm_craft", "chest_place",
                      "animal_pet", "animal_feed", "animal_collect", "farm_sleep", "farm_settle",
                      "farm_build_order", "tool_upgrade_order", "tool_upgrade_collect")
STORAGE_COMMANDS = ("storage_configure", "storage_label", "storage_expand")
MINING_COMMANDS = ("mine_node", "mine_pickup", "mine_engage", "mine_transition", "mine_scythe", "mine_reward")
MINE_SURVIVAL_COMMAND = "mine_survival"
SPECIAL_COMMANDS = (
    "furniture_place", "furniture_rotate", "furniture_pickup", "special_open",
    "special_choose", "special_close", "museum_donate", "museum_move", "arcade_input",
    "horse_dismount", "forge_apply", "letter_page", "collection_check", "festival_game_end",
)
SOCIAL_COMMANDS = ("talk_to", "give_gift", "quest_accept", "quest_deliver", "quest_claim",
                   "event_choose", "bundle_donate", "joja_purchase", "island_depart")
WRITE_COMMANDS = (*FARM_COMMANDS, *NAVIGATION_COMMANDS, *ECONOMY_COMMANDS, *HOMESTEAD_COMMANDS, *FISHING_COMMANDS, *STORAGE_COMMANDS, *MINING_COMMANDS, MINE_SURVIVAL_COMMAND, *SOCIAL_COMMANDS, *SPECIAL_COMMANDS)


@dataclass(frozen=True, slots=True)
class ActionRequest:
    command: str
    session_id: str
    control_epoch: int
    operation_id: str
    target: TileRef | None = None
    seed_id: str | None = None
    object_id: str | None = None
    menu_id: str | None = None
    option_id: str | None = None
    action_args: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.command,
            "session_id": self.session_id,
            "control_epoch": self.control_epoch,
            "operation_id": self.operation_id,
            "target": self.target.to_dict() if self.target else None,
            "seed_id": self.seed_id,
            **{key: value for key, value in (
                ("object_id", self.object_id), ("menu_id", self.menu_id), ("option_id", self.option_id),
                ("action_args", self.action_args),
            ) if value is not None},
        }


@runtime_checkable
class ActionBackend(Protocol):
    def action(self, request: ActionRequest, *, poll: bool = False) -> dict[str, Any]:
        """提交一次写操作，或查询并续租在途操作。"""
        ...


@runtime_checkable
class GameBackend(Protocol):
    """游戏适配器；读观测与写控制由同一后端提供。"""

    name: str

    def capabilities(self) -> CapabilitySet:
        """返回规范化能力声明。"""
        ...

    def observe(self, targets: Iterable[TileRef] = ()) -> Observation:
        """读取附近地块；传入同图绝对坐标时在同一快照中一并读取。"""
        ...


def build_observation_envelope(
    backend: GameBackend, targets: Sequence[TileRef] = ()
) -> ObservationEnvelope:
    """把后端的观测与能力打包成 CLI 可直接序列化的结构。"""
    # AgentControl 从本次回复中读取桥的构建标识。
    observation = backend.observe(targets)
    return ObservationEnvelope(
        backend=backend.name,
        capabilities=backend.capabilities(),
        observation=observation,
    )


__all__ = [
    "BackendError",
    "CapabilitySet",
    "CapabilityStatus",
    "Crop",
    "DoctorReport",
    "DoctorStatus",
    "Facing",
    "GameBackend",
    "Inventory",
    "InventoryItem",
    "Observation",
    "ObservationEnvelope",
    "PlayerState",
    "Tile",
    "TileKind",
    "TileRef",
    "build_observation_envelope",
]
