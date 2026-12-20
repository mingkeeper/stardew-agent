"""AgentControl 只读桥后端：在游戏线程的一次更新里采齐地块、背包与玩家状态。

协议来源（源码与构建见 ``mods/AgentControl``）：

* 模组在游戏进程内监听 ``127.0.0.1``（默认端口 ``10783``，可在模组
  ``config.json`` 改），只接受一行 JSON 的 ``{"op": "observe", ...}`` 请求，
  其它操作一律以 ``unsupported_op`` 拒绝。
* 采样在 ``UpdateTicked`` 回调里完成：附近地块、定点目标格、背包、玩家、日期
  与菜单都读自同一帧。响应带 ``session_id``（每次载入存档新生成）、``seq``
  （会话内单调递增）与 ``save_key``（``Game1.uniqueIDForThisGame``）。
* 定点目标直接在同一个请求里下发，因此与背包、玩家属于同一快照，``same_frame``
  为真；这一点与 StarDojo 的 ``get_tile_info`` 补读不同。
* 物品使用 ``QualifiedItemId``（例如 ``(O)472``），同名不同物品仍可区分。
* 地块明确给出 ``kind``、``tillable``、``walkable``、``watered``（仅已耕格）与
  作物稳定 ID；未知一律为 ``null``，适配器不猜测。

本模块只发送 ``observe``；不含任何写入、控制或存档命令。
"""

from __future__ import annotations

from uuid import uuid4

import json
import os
import re
import socket
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import SCHEMA_VERSION
from ..contracts import (
    ActionRequest,
    BackendError,
    FARM_COMMANDS,
    WRITE_COMMANDS,
    CapabilitySet,
    CapabilityStatus,
    Crop,
    DoctorReport,
    DoctorStatus,
    Facing,
    Inventory,
    InventoryItem,
    Observation,
    PlayerState,
    Tile,
    TileKind,
    TileRef,
)
from .stardojo import detect_game_version, game_process_running

BACKEND_NAME = "live"
PROTOCOL_NAME = "agentcontrol"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 10783
DEFAULT_RADIUS = 3
DEFAULT_CONNECT_TIMEOUT = 2.0
DEFAULT_READ_TIMEOUT = 10.0
PROTOCOL_SCHEMA = 1
BRIDGE_ENV = "STARDEW_BRIDGE"
GAME_EXECUTABLES = ("stardew valley.exe", "stardewmoddingapi.exe")
BUILD_PATTERN = re.compile(r"^AgentControl \d+\.\d+\.\d+$")

PROTOCOL_NOTES = (
    "protocol: AgentControl 只读桥 (schema 1)",
    "same_frame: 半径地块、定点目标、背包、玩家与日期都来自同一次 UpdateTicked 采样",
    "read_only: 桥只接受 observe，写入通道属于 T3，尚未实现",
)

FIELD_GAPS: dict[str, str] = {
    "inventory.name": "背包为空或桥没有返回背包",
    "inventory.item_id": "背包栏位缺少 QualifiedItemId",
    "inventory.quantity": "背包栏位缺少数量",
    "tiles": "附近与目标都没有返回地块",
    "tiles.watered": "没有已耕格，湿润状态对它没有意义",
    "tiles.tillable": "没有可判定可耕性的格（水面或已有障碍）",
    "tiles.walkable": "桥没有给出可走读数",
    "tiles.crop_id": "视野与目标内没有作物",
    "menu": "当前没有打开菜单",
    "save_key": "桥没有返回存档标识",
    "session_id": "桥没有返回会话标识",
    "seq": "桥没有返回采样序号",
}

_FACING = {"up": Facing.UP, "right": Facing.RIGHT, "down": Facing.DOWN, "left": Facing.LEFT}
_KINDS = {kind.value: kind for kind in TileKind}
_SEASONS = {"spring": "Spring", "summer": "Summer", "fall": "Fall", "winter": "Winter"}


# ---------------------------------------------------------------------------
# 配置


@dataclass(frozen=True, slots=True)
class AgentControlConfig:
    """只读连接的配置；地址固定回环，端口、半径与超时有限。"""

    port: int = DEFAULT_PORT
    game_dir: str | None = None
    radius: int = DEFAULT_RADIUS
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    read_timeout: float = DEFAULT_READ_TIMEOUT
    host: str = DEFAULT_HOST

    def __post_init__(self) -> None:
        if self.host != DEFAULT_HOST:
            raise ValueError("只允许连接回环地址 127.0.0.1")
        if not 1 <= self.port <= 65535:
            raise ValueError(f"端口必须在 1..65535，实际 {self.port}")
        if not 1 <= self.radius <= 16:
            raise ValueError(f"观测半径必须在 1..16，实际 {self.radius}")
        if self.connect_timeout <= 0 or self.read_timeout <= 0:
            raise ValueError("超时必须为正")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "AgentControlConfig":
        env = os.environ if environ is None else environ
        raw_port = (env.get("STARDEW_BRIDGE_PORT") or "").strip()
        if raw_port:
            try:
                port = int(raw_port)
            except ValueError:
                raise ValueError(f"STARDEW_BRIDGE_PORT 不是整数：{raw_port!r}") from None
        else:
            port = DEFAULT_PORT
        raw_radius = (env.get("STARDEW_BRIDGE_RADIUS") or "").strip()
        if raw_radius:
            try:
                radius = int(raw_radius)
            except ValueError:
                raise ValueError(f"STARDEW_BRIDGE_RADIUS 不是整数：{raw_radius!r}") from None
        else:
            radius = DEFAULT_RADIUS
        raw_dir = (env.get("STARDEW_GAME_DIR") or "").strip()
        return cls(port=port, game_dir=raw_dir or None, radius=radius)

    def game_dir_path(self) -> Path | None:
        return None if self.game_dir is None else Path(self.game_dir)


# ---------------------------------------------------------------------------
# 传输层


class AgentControlTransport:
    """发送一行 JSON 请求并返回解析后的响应对象。"""

    def request(self, payload: Mapping[str, Any]) -> dict[str, Any]:  # pragma: no cover - 协议实现
        raise NotImplementedError


class SocketTransport(AgentControlTransport):
    """回环 TCP 传输：一行一条 JSON，按真实失败分类。"""

    def __init__(self, config: AgentControlConfig) -> None:
        self.config = config

    def request(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
        try:
            sock = socket.create_connection(
                (self.config.host, self.config.port), timeout=self.config.connect_timeout
            )
        except ConnectionRefusedError as error:
            raise BackendError(
                DoctorStatus.BRIDGE_UNAVAILABLE,
                "connect_refused",
                f"{self.config.host}:{self.config.port} 拒绝连接：{error}",
            ) from error
        except TimeoutError as error:
            raise BackendError(
                DoctorStatus.BRIDGE_UNAVAILABLE,
                "connect_timeout",
                f"连接 {self.config.host}:{self.config.port} 超时：{error}",
            ) from error
        except OSError as error:
            raise BackendError(
                DoctorStatus.BRIDGE_UNAVAILABLE,
                "connect_failed",
                f"无法连接 {self.config.host}:{self.config.port}：{error}",
            ) from error

        try:
            sock.settimeout(self.config.read_timeout)
            sock.sendall(body)
            chunks: list[bytes] = []
            while True:
                try:
                    data = sock.recv(65536)
                except TimeoutError as error:
                    raise BackendError(
                        DoctorStatus.BRIDGE_ERROR,
                        "read_timeout",
                        f"等待桥响应超过 {self.config.read_timeout:g} 秒：{error}",
                    ) from error
                if not data:
                    raise BackendError(
                        DoctorStatus.BRIDGE_ERROR,
                        "disconnected",
                        "桥在返回完整响应前关闭了连接",
                    )
                chunks.append(data)
                joined = b"".join(chunks)
                if b"\n" in joined:
                    line, _, _ = joined.partition(b"\n")
                    try:
                        decoded = json.loads(line.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError as error:
                        raise BackendError(
                            DoctorStatus.BRIDGE_ERROR,
                            "invalid_payload",
                            f"桥返回的不是合法 JSON：{error}",
                        ) from error
                    if not isinstance(decoded, dict):
                        raise BackendError(
                            DoctorStatus.BRIDGE_ERROR,
                            "invalid_payload",
                            "桥返回的 JSON 不是对象",
                        )
                    return decoded
                if len(joined) > 64 * 1024 * 1024:
                    raise BackendError(
                        DoctorStatus.BRIDGE_ERROR,
                        "response_too_large",
                        "响应超过 64 MiB，疑似协议不匹配",
                    )
        except OSError as error:
            raise BackendError(
                DoctorStatus.BRIDGE_ERROR,
                "socket_error",
                f"与桥通信失败：{error}",
            ) from error
        finally:
            sock.close()


# ---------------------------------------------------------------------------
# 解析


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _as_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _as_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip() and value.strip().lower() != "none":
        return value
    return None


def _parse_tile(raw: Mapping[str, Any]) -> Tile | None:
    map_id = _as_str(raw.get("map_id"))
    x, y = _as_int(raw.get("x")), _as_int(raw.get("y"))
    if map_id is None or x is None or y is None:
        return None
    kind = _KINDS.get(_as_str(raw.get("kind")) or "", TileKind.UNKNOWN)
    crop_raw = raw.get("crop")
    crop: Crop | None = None
    if isinstance(crop_raw, dict):
        crop = Crop(
            crop_id=_as_str(crop_raw.get("seed_id")),
            name=None,
            growth_stage=_as_int(crop_raw.get("growth_stage")),
            dead=_as_bool(crop_raw.get("dead")),
            fully_grown=_as_bool(crop_raw.get("fully_grown")),
            forage_crop_id=_as_str(crop_raw.get("forage_crop_id")),
        )
    return Tile(
        ref=TileRef(map_id, x, y),
        kind=kind,
        tillable=_as_bool(raw.get("tillable")),
        walkable=_as_bool(raw.get("walkable")),
        watered=_as_bool(raw.get("watered")),
        crop=crop,
        # 桥在一次更新里采齐所有格：半径内、定点目标与背包共享同一快照。
        same_frame=True,
        placeable=None,
        has_hoe_dirt=_as_bool(raw.get("has_hoe_dirt")),
        in_bounds=_as_bool(raw.get("in_bounds")),
        fishable=_as_bool(raw.get("fishable")),
        crab_pot=raw["crab_pot"] if isinstance(raw.get("crab_pot"), dict) else None,
        obstacle=_as_str(raw.get("obstacle")),
        water_source=_as_bool(raw.get("water_source")),
        route_passable=_as_bool(raw.get("route_passable")),
        route_clearance=raw["route_clearance"] if isinstance(raw.get("route_clearance"), dict) else None,
    )


def _parse_player(payload: Mapping[str, Any]) -> PlayerState | None:
    raw = payload.get("player")
    if not isinstance(raw, dict):
        return None
    map_id = _as_str(raw.get("map_id"))
    x, y = _as_int(raw.get("x")), _as_int(raw.get("y"))
    farmer = _as_str(raw.get("farmer_id"))
    if map_id is None or x is None or y is None:
        return None
    facing = _FACING.get(_as_str(raw.get("facing")) or "")
    return PlayerState(
        farmer_id=farmer,
        ref=TileRef(map_id, x, y),
        facing=facing,
        energy=_as_float(raw.get("energy")),
        current_tool_slot=_as_int(raw.get("current_tool_slot")),
        watering_can_water=_as_int(raw.get("watering_can_water")),
        health=_as_int(raw.get("health")),
        max_health=_as_int(raw.get("max_health")),
    )


def _parse_inventory(payload: Mapping[str, Any]) -> Inventory:
    raw = payload.get("inventory")
    items: list[InventoryItem] = []
    if isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            name = _as_str(entry.get("name"))
            item_id = _as_str(entry.get("item_id"))
            if name is None and item_id is None:
                continue
            items.append(
                InventoryItem(
                    item_id=item_id,
                    name=name or "",
                    quantity=_as_int(entry.get("quantity")),
                    slot=_as_int(entry.get("slot")),
                    quality=_as_int(entry.get("quality")),
                    max_stack=_as_int(entry.get("max_stack")),
                    storage_category=_as_str(entry.get("category")),
                    fishing_rod=entry["fishing_rod"] if isinstance(entry.get("fishing_rod"), dict) else None,
                )
            )
    equipment = payload.get("equipment")
    return Inventory(
        items=tuple(items),
        capacity=_as_int(payload.get("inventory_capacity")),
        equipment=equipment if isinstance(equipment, dict) else None,
    )


def _parse_date(payload: Mapping[str, Any]) -> str | None:
    raw = payload.get("game_date")
    if not isinstance(raw, dict):
        return None
    season = _as_str(raw.get("season"))
    day = _as_int(raw.get("day"))
    year = _as_int(raw.get("year"))
    if season is None or day is None or year is None:
        return None
    return f"{_SEASONS.get(season.lower(), season)} {day}, Year {year}"


def _build_observation(payload: Mapping[str, Any]) -> Observation:
    player = _parse_player(payload)
    if player is None:
        raise BackendError(
            DoctorStatus.OBSERVATION_INCOMPLETE,
            "missing_player",
            "桥响应里没有可用的农夫、地图或玩家格",
        )
    tiles: list[Tile] = []
    raw_tiles = payload.get("tiles")
    if isinstance(raw_tiles, list):
        for raw in raw_tiles:
            if not isinstance(raw, dict):
                continue
            tile = _parse_tile(raw)
            if tile is not None:
                tiles.append(tile)
    tiles.sort(key=lambda tile: (tile.ref.map_id, tile.ref.y, tile.ref.x))
    menu = _as_str(payload.get("menu"))
    return Observation(
        save_key=_as_str(payload.get("save_key")),
        player=player,
        location_name=_as_str(payload.get("player", {}).get("location_name")) or player.ref.map_id,
        game_date=_parse_date(payload),
        game_time=_as_int(payload.get("game_time")),
        inventory=_parse_inventory(payload),
        tiles=tuple(tiles),
        session_id=_as_str(payload.get("session_id")),
        seq=_as_int(payload.get("seq")),
        control_epoch=_as_int(payload.get("control_epoch")) or 0,
        menu=menu,
        exits=tuple(payload["exits"]) if isinstance(payload.get("exits"), list) else None,
        interactions=tuple(payload["interactions"]) if isinstance(payload.get("interactions"), list) else None,
        menu_state=payload["menu_state"] if isinstance(payload.get("menu_state"), dict) else None,
        fishing=payload["fishing"] if isinstance(payload.get("fishing"), dict) else None,
        storage=payload["storage"] if isinstance(payload.get("storage"), dict) else None,
        pickups=tuple(payload["pickups"]) if isinstance(payload.get("pickups"), list) else None,
        wood_pickups=payload["wood_pickups"] if isinstance(payload.get("wood_pickups"), dict) else None,
        special=payload["special"] if isinstance(payload.get("special"), dict) else None,
        mining=payload["mining"] if isinstance(payload.get("mining"), dict) else None,
        mine_survival=payload["mine_survival"] if isinstance(payload.get("mine_survival"), dict) else None,
        social=payload["social"] if isinstance(payload.get("social"), dict) else None,
        wallet=_as_int(payload.get("wallet")),
    )


def field_report(observation: Observation) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """把一份快照拆成“可用字段 / 缺失字段 / 缺口说明”。"""
    probes: tuple[tuple[str, Callable[[Observation], bool]], ...] = (
        ("player.farmer_id", lambda obs: obs.player.farmer_id is not None),
        ("player.tile", lambda obs: bool(obs.player.ref.map_id)),
        ("player.facing", lambda obs: obs.player.facing is not None),
        ("player.energy", lambda obs: obs.player.energy is not None),
        ("game_date", lambda obs: bool(obs.game_date)),
        ("game_time", lambda obs: obs.game_time is not None),
        ("menu", lambda obs: obs.menu is not None),
        ("inventory.name", lambda obs: bool(obs.inventory.items) and all(item.name for item in obs.inventory.items)),
        ("inventory.item_id", lambda obs: bool(obs.inventory.items) and all(item.item_id for item in obs.inventory.items)),
        ("inventory.quantity", lambda obs: bool(obs.inventory.items) and all(item.quantity is not None for item in obs.inventory.items)),
        ("tiles", lambda obs: bool(obs.tiles)),
        ("tiles.crop_id", lambda obs: any(tile.crop and tile.crop.crop_id for tile in obs.tiles)),
        ("tiles.watered", lambda obs: any(tile.watered is not None for tile in obs.tiles)),
        ("tiles.tillable", lambda obs: any(tile.tillable is not None for tile in obs.tiles)),
        ("tiles.walkable", lambda obs: any(tile.walkable is not None for tile in obs.tiles)),
        ("save_key", lambda obs: obs.save_key is not None),
        ("session_id", lambda obs: obs.session_id is not None),
        ("seq", lambda obs: obs.seq is not None),
    )
    available: list[str] = []
    missing: list[str] = []
    gaps: list[str] = []
    for name, probe in probes:
        if probe(observation):
            available.append(name)
        else:
            missing.append(name)
            gaps.append(f"{name}: {FIELD_GAPS.get(name, '桥未提供')}")
    return tuple(available), tuple(missing), tuple(dict.fromkeys(gaps))


def observation_ready(observation: Observation) -> bool:
    """就绪必须同时有农夫、地图、日期时间与玩家绝对坐标。"""
    return (
        observation.player.farmer_id is not None
        and bool(observation.player.ref.map_id)
        and bool(observation.game_date)
        and observation.game_time is not None
    )


# ---------------------------------------------------------------------------
# 后端


@dataclass
class AgentControlBackend:
    """AgentControl 观测及游戏线程动作适配器。"""

    name: str = BACKEND_NAME
    config: AgentControlConfig = field(default_factory=AgentControlConfig)
    transport: AgentControlTransport | None = None
    process_probe: Callable[[], Sequence[str]] | None = None
    bridge_build: str | None = None

    def __post_init__(self) -> None:
        if self.transport is None:
            self.transport = SocketTransport(self.config)

    control_supported: bool = False
    extra_actions: frozenset[str] = frozenset()
    allowed_actions: frozenset[str] | None = None
    owner: str = field(default_factory=lambda: uuid4().hex, repr=False)

    def action(self, request: ActionRequest, *, poll: bool = False) -> dict[str, Any]:
        response = self.transport.request({**request.to_dict(), "owner": self.owner, "poll": poll})
        if response.get("schema") != PROTOCOL_SCHEMA:
            raise BackendError(DoctorStatus.BRIDGE_ERROR, "protocol_mismatch", "桥协议版本不匹配")
        if "status" not in response:
            reason = response.get("error", "bridge_error")
            if reason in {"sample_timeout", "bridge_error"}:
                raise BackendError(DoctorStatus.BRIDGE_ERROR, reason, "桥未确认操作结果")
            return {
                "status": "failed",
                "reason": reason,
                "operation_id": request.operation_id,
            }
        return response

    # -- 能力 ---------------------------------------------------------

    def capabilities(self) -> CapabilitySet:
        available_actions = self.allowed_actions
        if available_actions is None:
            available_actions = self.extra_actions.union(FARM_COMMANDS)
        return CapabilitySet(
            backend=self.name,
            commands={
                "observe": CapabilityStatus.AVAILABLE,
                "acquire": CapabilityStatus.MISSING,
                "submit": CapabilityStatus.AVAILABLE if self.control_supported else CapabilityStatus.MISSING,
                **{name: CapabilityStatus.AVAILABLE if self.control_supported and (name in available_actions)
                   else CapabilityStatus.MISSING for name in WRITE_COMMANDS},
            },
            schema_version=SCHEMA_VERSION,
            game_version=detect_game_version(self.config.game_dir_path()),
            bridge_build=self.bridge_build,
        )

    # -- 观测 ---------------------------------------------------------

    def _observe_payload(
        self, targets: Iterable[TileRef] = (), coords: Sequence[tuple[int, int]] = ()
    ) -> dict[str, Any]:
        target_list = [[ref.x, ref.y] for ref in targets]
        target_list.extend([int(x), int(y)] for x, y in coords)
        request: dict[str, Any] = {"op": "observe", "radius": self.config.radius}
        if target_list:
            request["targets"] = target_list
        response = self.transport.request(request)
        if response.get("ok") is not True:
            reason = _as_str(response.get("error")) or "bridge_error"
            message = _as_str(response.get("message")) or "桥返回了失败响应"
            if reason in {"invalid_request", "unsupported_op"}:
                raise BackendError(DoctorStatus.CONFIG_INVALID, reason, message)
            if reason == "save_not_loaded":
                raise BackendError(DoctorStatus.SAVE_NOT_LOADED, reason, message)
            raise BackendError(DoctorStatus.BRIDGE_ERROR, reason, message)
        schema = _as_int(response.get("schema"))
        if schema != PROTOCOL_SCHEMA:
            raise BackendError(
                DoctorStatus.BRIDGE_ERROR,
                "protocol_mismatch",
                f"桥协议版本 {schema!r} 与客户端期望的 {PROTOCOL_SCHEMA} 不一致",
            )
        build = _as_str(response.get("bridge"))
        if build is not None and BUILD_PATTERN.match(build) is not None:
            # 能力表里显示实际构建，供 doctor/observe 一起核对。
            self.bridge_build = build
        self.control_supported = response.get("action_protocol") == 1
        allowed = response.get("allowed_actions")
        self.allowed_actions = (
            frozenset(name for name in allowed if isinstance(name, str)) if isinstance(allowed, list) else None
        )
        extra = response.get("extra_actions")
        self.extra_actions = frozenset(name for name in extra if isinstance(name, str)) if isinstance(extra, list) else frozenset()
        return response

    def farm_snapshot(self, page_size: int = 64, cursor: str | None = None) -> dict[str, Any]:
        request: dict[str, Any] = {"op": "farm_snapshot", "page_size": page_size}
        if cursor is not None:
            request["cursor"] = cursor
        return self._farm_query(request)

    def farm_details(self, section: str) -> dict[str, Any]:
        return self._farm_query({"op": "farm_details", "section": section})

    def crop_info(self, seed_id: str) -> dict[str, Any]:
        return self._farm_query({"op": "crop_info", "seed_id": seed_id})

    def npc_info(self, npc_id: str) -> dict[str, Any]:
        return self._farm_query({"op": "npc_info", "npc_id": npc_id})

    def island_walnuts(self) -> dict[str, Any]:
        return self._farm_query({"op": "island_walnuts"})

    def _farm_query(self, request: dict[str, Any]) -> dict[str, Any]:
        response = self.transport.request(request)
        if _as_int(response.get("schema")) != PROTOCOL_SCHEMA:
            raise BackendError(DoctorStatus.BRIDGE_ERROR, "protocol_mismatch", "桥协议版本不匹配")
        if response.get("ok") is not True:
            reason = _as_str(response.get("error")) or "bridge_error"
            status = {
                "snapshot_changed": DoctorStatus.OBSERVATION_INCOMPLETE,
                "save_not_loaded": DoctorStatus.SAVE_NOT_LOADED,
                "unsupported_op": DoctorStatus.CONFIG_INVALID,
                "invalid_request": DoctorStatus.CONFIG_INVALID,
            }.get(reason, DoctorStatus.BRIDGE_ERROR)
            raise BackendError(status, reason, _as_str(response.get("message")) or "游戏资料查询失败")
        return response

    def observe(self, targets: Iterable[TileRef] = ()) -> Observation:
        """一次请求采齐半径地块、定点目标、背包与玩家。

        目标与背包由桥在同一次 ``UpdateTicked`` 里采样，因此 ``same_frame`` 为真；
        跨图目标在读取前拒绝，避免拿另一张地图的坐标去补读。
        """
        wanted = list(targets)
        response = self._observe_payload(wanted)
        observation = _build_observation(response)
        if not wanted:
            return observation

        player_map = observation.player.ref.map_id
        known = {tile.ref for tile in observation.tiles}
        for ref in wanted:
            if ref.map_id != player_map:
                raise ValueError(
                    f"目标地块不在当前地图 {player_map}：{ref.to_dict()}"
                )
            if ref not in known:
                # 桥在同一次采样里返回所有目标；缺格说明协议不完整，不能伪造。
                raise BackendError(
                    DoctorStatus.OBSERVATION_INCOMPLETE,
                    "missing_target_tile",
                    f"桥没有返回目标格 {ref.to_dict()}",
                )
        return observation

    def observe_at(self, coords: Sequence[tuple[int, int]]) -> Observation:
        """按当前地图的绝对坐标定点读取；与背包同一次采样，标 ``same_frame``。"""
        response = self._observe_payload(coords=coords)
        observation = _build_observation(response)
        known = {(tile.ref.x, tile.ref.y) for tile in observation.tiles}
        for x, y in coords:
            if (x, y) not in known:
                raise BackendError(
                    DoctorStatus.OBSERVATION_INCOMPLETE,
                    "missing_target_tile",
                    f"桥没有返回目标格 {{'map_id': {observation.map_id!r}, 'x': {x}, 'y': {y}}}",
                )
        return observation

    # -- 诊断 ---------------------------------------------------------
    def doctor(self) -> DoctorReport:
        capabilities = self.capabilities()
        game_dir = self.config.game_dir
        game_version = capabilities.game_version
        process_running = game_process_running(self.process_probe)

        def report(
            status: DoctorStatus,
            message: str,
            *,
            connected: bool,
            save_loaded: bool | None,
            observation: Observation | None = None,
            available: Sequence[str] = (),
            missing: Sequence[str] = (),
            gaps: Sequence[str] = (),
            bridge_build: str | None = None,
        ) -> DoctorReport:
            caps = capabilities
            if bridge_build is not None:
                caps = CapabilitySet(
                    backend=caps.backend,
                    commands=self.capabilities().commands,
                    schema_version=caps.schema_version,
                    game_version=caps.game_version,
                    bridge_build=bridge_build,
                )
            return DoctorReport(
                backend=self.name,
                status=status,
                game_dir=game_dir,
                game_version=game_version,
                process_running=process_running,
                bridge_host=self.config.host,
                bridge_port=self.config.port,
                bridge_connected=connected,
                save_loaded=save_loaded,
                message=message,
                capabilities=caps,
                available_fields=tuple(available),
                missing_fields=tuple(missing),
                gaps=(*PROTOCOL_NOTES, *gaps),
                observation=observation,
            )

        game_dir_path = self.config.game_dir_path()
        gaps: list[str] = []
        if game_dir_path is None:
            gaps.append("STARDEW_GAME_DIR: 未配置，无法核对游戏版本与安装目录")
        elif not game_dir_path.is_dir():
            gaps.append(f"STARDEW_GAME_DIR: {game_dir_path} 不是可读目录")
        if game_version is None:
            gaps.append("game_version: 游戏目录里没有可解析的 Stardew Valley.deps.json")

        if process_running is False:
            return report(
                DoctorStatus.PROCESS_NOT_RUNNING,
                "游戏与 SMAPI 进程都没有运行",
                connected=False,
                save_loaded=None,
                gaps=tuple(gaps),
            )

        try:
            response = self._observe_payload()
        except BackendError as error:
            if error.status is DoctorStatus.BRIDGE_UNAVAILABLE:
                process_note = "游戏进程状态未知" if process_running is None else "游戏进程在运行"
                return report(
                    DoctorStatus.BRIDGE_UNAVAILABLE,
                    f"{process_note}但桥不可用：{error.message}",
                    connected=False,
                    save_loaded=None,
                    gaps=(*gaps, f"bridge: {error.reason}"),
                )
            if error.status is DoctorStatus.SAVE_NOT_LOADED:
                return report(
                    DoctorStatus.SAVE_NOT_LOADED,
                    error.message,
                    connected=True,
                    save_loaded=False,
                    gaps=(*gaps, f"save: {error.reason}"),
                )
            return report(
                error.status,
                error.message,
                connected=True,
                save_loaded=None,
                gaps=(*gaps, f"bridge: {error.reason}"),
            )
        except ValueError as error:
            return report(
                DoctorStatus.OBSERVATION_INCOMPLETE,
                str(error),
                connected=True,
                save_loaded=None,
                gaps=tuple(gaps),
            )

        bridge_build = _as_str(response.get("bridge"))
        if bridge_build is not None and BUILD_PATTERN.match(bridge_build) is None:
            gaps.append(f"bridge: 未识别的构建标识 {bridge_build!r}")
        try:
            observation = _build_observation(response)
        except BackendError as error:
            return report(
                error.status,
                error.message,
                connected=True,
                save_loaded=None,
                bridge_build=bridge_build,
                gaps=(*gaps, f"bridge: {error.reason}"),
            )

        available, missing, field_gaps = field_report(observation)
        if not observation_ready(observation):
            return report(
                DoctorStatus.OBSERVATION_INCOMPLETE,
                "已连上桥，但缺少农夫标识、地图、日期、时间或玩家格，不能确认存档已载入",
                connected=True,
                save_loaded=False,
                observation=observation,
                available=available,
                missing=missing,
                gaps=(*gaps, *field_gaps),
                bridge_build=bridge_build,
            )
        return report(
            DoctorStatus.READY,
            "观测就绪：已连上桥并读到当前农夫、地图、日期和玩家绝对坐标",
            connected=True,
            save_loaded=True,
            observation=observation,
            available=available,
            missing=missing,
            gaps=(*gaps, *field_gaps),
            bridge_build=bridge_build,
        )


__all__ = [
    "AgentControlBackend",
    "AgentControlConfig",
    "AgentControlTransport",
    "BACKEND_NAME",
    "BRIDGE_ENV",
    "BUILD_PATTERN",
    "DEFAULT_PORT",
    "FIELD_GAPS",
    "PROTOCOL_NAME",
    "PROTOCOL_NOTES",
    "PROTOCOL_SCHEMA",
    "SocketTransport",
    "field_report",
    "observation_ready",
]
