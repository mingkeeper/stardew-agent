"""StarDojo 只读后端：通过回环 TCP 读取真实农场。

协议来源（本机只读核对 + 上游源码）：

* 上游仓库 ``StarDojo2025/stardojo`` 提交 ``e251401cf1e84ba07cbfa08283a7aba52290e578``，
  ``StardojoMod/manifest.json`` 声明版本 ``1.0.0``。
* ``StardojoMod/ModEntry.cs``：模组在游戏进程内启动 ``127.0.0.1`` 上的 TCP 监听，
  默认端口 ``10783``，启动参数 ``--port-id`` 可改；每条消息按 ``%`` 拆分后通过
  反射调用 ``ActionsAPI``/``InitTaskAPI`` 的静态方法。字符串返回值以 ``<EOF>``
  结尾；字节数组返回（旧 ``observe``）写入游戏目录的
  ``shared_memory_<port>.bin``，需要 CBOR 解码。
* ``StardojoMod/actions/ActionsAPI.cs``：``observe_v2%<size>`` 返回整份
  ``GameData`` 的 JSON 字符串；``get_surroundings%<size>`` 返回“JSON 字符串的
  JSON 数组”；``get_tile_info%<x>%<y>`` 返回单格 JSON。三者在同一个
  ``UpdateTicked`` 回调内同步执行，因此一次响应内的字段来自同一游戏帧。
* ``StardojoMod/actions/Actions.cs``：``Player`` 含 ``Name, Location, Position
  ({X,Y} 像素格), FacingDirection, Inventory[{Name, Quantity}], CurrentInventory``；
  ``GameState`` 含 ``Time, DayOfMonth, Season, Year, Weather``；``Crops`` 是
  当前地图**整张地图**的 ``{id, position, isWatered, isDead, forage_crop,
  current_phase}`` 数组；``SurroundingsData`` 只覆盖玩家周围 ``size`` 格，每格含
  ``position, object_at_tile, terrain_at_tile, building_info,
  crop_at_tile{seed_id,index_harvest}, debris_at_tile, tile_properties,
  furniture_at_tile, exit_info, npc_info, placeable``。

因此一次 ``observe_v2`` 就能在同一帧里同时给到背包、玩家和整图的作物读数；
观察半径外的作物格也按 ``Crops`` 的绝对坐标补进快照（仍标 ``same_frame``）。

据此可以确认的上游缺口（本后端正报告为未知，而不是猜）：

* 背包只有物品名称与数量，没有稳定物品 ID；同名不同物品只能靠栏位序号区分。
* 单格数据没有“是否已浇水”；只有 ``Crops`` 数组里带作物的格子有 ``isWatered``。
* 单格没有“可耕”“可走”字段，也没有地图 ID 字符串；地图名来自 ``Player.Location``。
* 响应不带存档标识、会话标识或采样序号；Adapters 不能编造这些值。
* ``get_tile_info`` 是另一次请求，只能作为“非同一帧”的补充读数。
* ``Size`` 只覆盖当前地图上以玩家为中心的方框，不能在一个请求里补读远处格。

本模块只读：只发送 ``observe_v2`` 与 ``get_tile_info``，绝不发送移动、使用、
选物、交互等写入命令。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import socket
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .. import SCHEMA_VERSION
from ..contracts import (
    BackendError,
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

BACKEND_NAME = "live"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 10783
DEFAULT_RADIUS = 3
DEFAULT_CONNECT_TIMEOUT = 1.5
DEFAULT_READ_TIMEOUT = 15.0
EOF_MARKER = "<EOF>"
# 模组在方法抛异常（例如标题画面里没有世界数据）时返回的兜底字符串。
EMPTY_PAYLOAD = "Message received"
# 上游把 ``observe_v2`` 的异常也归到这个兜底值，二者无法从传输层区分。
UNLOADED_NOTE = (
    "星露谷未载入存档（或模组采集世界数据时抛错，或该模组构建没有 observe_v2）；"
    "上游返回空载荷，无法进一步区分，详情见 SMAPI 日志"
)
STARDOJO_REFERENCE = "StarDojo2025/stardojo@e251401 (StardojoMod 1.0.0)"
PROTOCOL_GAPS = (
    f"protocol: {STARDOJO_REFERENCE}",
    "encoding: 模组用 Encoding.ASCII 回写 socket，非 ASCII 物品名可能变成 '?'",
    "same_frame: 单次 observe_v2 在同一 UpdateTicked 内采样；get_tile_info 是另一次请求",
)
GAME_EXECUTABLES = ("stardew valley.exe", "stardewmoddingapi.exe")

_FACING = {0: Facing.UP, 1: Facing.RIGHT, 2: Facing.DOWN, 3: Facing.LEFT}
_SEASONS = {"spring": "Spring", "summer": "Summer", "fall": "Fall", "winter": "Winter"}


# ---------------------------------------------------------------------------
# 配置


@dataclass(frozen=True, slots=True)
class LiveConfig:
    """只读连接的配置；地址固定为回环，端口与超时有限。"""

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
        if self.radius < 1:
            raise ValueError("观测半径必须为正")
        if self.connect_timeout <= 0 or self.read_timeout <= 0:
            raise ValueError("超时必须为正")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "LiveConfig":
        """读取 ``STARDEW_GAME_DIR`` 与 ``STARDEW_BRIDGE_PORT``。"""
        env = os.environ if environ is None else environ
        raw_port = (env.get("STARDEW_BRIDGE_PORT") or "").strip()
        if raw_port:
            try:
                port = int(raw_port)
            except ValueError:
                raise ValueError(f"STARDEW_BRIDGE_PORT 不是整数：{raw_port!r}") from None
        else:
            port = DEFAULT_PORT
        raw_dir = (env.get("STARDEW_GAME_DIR") or "").strip()
        return cls(port=port, game_dir=raw_dir or None)

    def game_dir_path(self) -> Path | None:
        return None if self.game_dir is None else Path(self.game_dir)


# ---------------------------------------------------------------------------
# 传输层


class StarDojoTransport:
    """发送一条命令并返回去掉 ``<EOF>`` 的原始响应。"""

    def request(self, command: str) -> str:  # pragma: no cover - 协议实现
        raise NotImplementedError


class SocketTransport(StarDojoTransport):
    """回环 TCP 传输；断线、拒连与超时分别按真实失败分类。"""

    def __init__(self, config: LiveConfig) -> None:
        self.config = config

    def request(self, command: str) -> str:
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
            sock.sendall(command.encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                try:
                    data = sock.recv(4096)
                except TimeoutError as error:
                    raise BackendError(
                        DoctorStatus.BRIDGE_ERROR,
                        "read_timeout",
                        f"{command.split('%', 1)[0]} 等待响应超过 "
                        f"{self.config.read_timeout:g} 秒：{error}",
                    ) from error
                if not data:
                    raise BackendError(
                        DoctorStatus.BRIDGE_ERROR,
                        "disconnected",
                        f"{command.split('%', 1)[0]} 响应未以 {EOF_MARKER} 结束即断开",
                    )
                chunks.append(data)
                joined = b"".join(chunks)
                if joined.endswith(EOF_MARKER.encode("utf-8")):
                    return joined[: -len(EOF_MARKER)].decode("utf-8", errors="replace")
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
                f"{command.split('%', 1)[0]} 传输失败：{error}",
            ) from error
        finally:
            sock.close()


# ---------------------------------------------------------------------------
# 游戏进程与版本（只读）


def _windows_process_names() -> tuple[str, ...]:
    """用 Toolhelp 快照列出进程名；失败时返回空元组。"""
    if os.name != "nt":
        return ()
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        return ()
    names: list[str] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return ()
        while True:
            names.append(str(entry.szExeFile))
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return tuple(names)


def game_process_running(probe: Callable[[], Sequence[str]] | None = None) -> bool | None:
    """判断游戏或 SMAPI 进程是否在运行；无法判断时返回 ``None``。"""
    if probe is None:
        if os.name != "nt":
            return None
        probe = _windows_process_names
    try:
        names = {name.strip().lower() for name in probe()}
    except Exception:  # pragma: no cover - 探测失败按未知处理
        return None
    return bool(names & set(GAME_EXECUTABLES))


def detect_game_version(game_dir: Path | None) -> str | None:
    """从游戏自带的 ``deps.json`` 读取版本；读不到时保持未知。"""
    if game_dir is None:
        return None
    deps = game_dir / "Stardew Valley.deps.json"
    try:
        text = deps.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r'"Stardew Valley/([0-9][^"/]*)"', text)
    return match.group(1) if match else None


# ---------------------------------------------------------------------------
# 解析（严格按已验证字段，未知保持 None）


def _as_int(value: Any) -> int | None:
    """接受整数与整值浮点。

    上游 ``Crops[].position`` 是 ``Vector2``，Newtonsoft 会把它写成 ``64.0``；
    只接受 ``int`` 会把整张地图的作物读数静默丢掉。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _as_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _as_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip() and value.strip().lower() != "none":
        return value
    return None


def _point(value: Any) -> tuple[int, int] | None:
    """``Point``/``Vector2`` 在 Newtonsoft 下是 ``{X, Y}`` 对象。"""
    if isinstance(value, dict):
        x, y = _as_int(value.get("X")), _as_int(value.get("Y"))
        if x is not None and y is not None:
            return x, y
    if isinstance(value, list) and len(value) >= 2:
        x, y = _as_int(value[0]), _as_int(value[1])
        if x is not None and y is not None:
            return x, y
    return None


def _tile_position(value: Any) -> tuple[int, int] | None:
    return _point(value)


@dataclass(frozen=True, slots=True)
class _TileFacts:
    """单格原始字段的分类结果；坐标另由调用方补上地图 ID。"""

    x: int
    y: int
    kind: TileKind
    watered: bool | None
    crop: Crop | None
    placeable: bool | None


def _classify_tile(raw: Mapping[str, Any], watered: bool | None) -> _TileFacts | None:
    pos = _tile_position(raw.get("position"))
    if pos is None:
        return None

    terrain = raw.get("terrain_at_tile")
    terrain_text = terrain if isinstance(terrain, str) else ""
    object_at = _as_str(raw.get("object_at_tile"))
    building = _as_str(raw.get("building_info"))
    debris = _as_str(raw.get("debris_at_tile"))
    furniture = _as_str(raw.get("furniture_at_tile"))
    properties = raw.get("tile_properties")
    properties_text = properties if isinstance(properties, str) else ""
    placeable = _as_bool(raw.get("placeable"))

    crop_raw = raw.get("crop_at_tile")
    crop: Crop | None = None
    if isinstance(crop_raw, dict):
        crop = Crop(
            crop_id=_as_str(crop_raw.get("seed_id")),
            name=None,
            growth_stage=None,
        )

    if crop is not None:
        kind = TileKind.SOIL
    elif "HoeDirt" in terrain_text:
        kind = TileKind.SOIL
    elif "Water: True" in properties_text or "Water: T" in properties_text:
        kind = TileKind.WATER
    elif object_at or building or debris or furniture:
        kind = TileKind.OBSTACLE
    else:
        # 上游没有地形种类字段：``placeable`` 只说明能不能放东西，不能证明
        # 这里是草地或可耕地，所以种类保持未知，只额外记录 placeable。
        kind = TileKind.UNKNOWN

    # 上游只在 Crops 数组里给出带作物已耕格的湿润状态；其余格不能推断为 False。
    watered_known = watered if kind is TileKind.SOIL else None
    return _TileFacts(
        x=pos[0],
        y=pos[1],
        kind=kind,
        watered=watered_known,
        crop=crop,
        placeable=placeable,
    )


def _parse_player(payload: Mapping[str, Any]) -> PlayerState | None:
    raw = payload.get("Player")
    if not isinstance(raw, dict):
        return None
    position = _point(raw.get("Position"))
    location = _as_str(raw.get("Location"))
    farmer = _as_str(raw.get("Name"))
    facing_raw = _as_int(raw.get("FacingDirection"))
    facing = _FACING.get(facing_raw) if facing_raw is not None else None
    if position is None or location is None:
        return None
    stamina = raw.get("Stamina")
    energy: float | None = None
    if isinstance(stamina, (int, float)) and not isinstance(stamina, bool):
        energy = float(stamina)
    return PlayerState(
        farmer_id=farmer,
        ref=TileRef(location, position[0], position[1]),
        facing=facing,
        energy=energy,
    )


def _parse_inventory(payload: Mapping[str, Any]) -> Inventory:
    player = payload.get("Player")
    slots = player.get("Inventory") if isinstance(player, dict) else None
    items: list[InventoryItem] = []
    if isinstance(slots, list):
        for slot, entry in enumerate(slots):
            if not isinstance(entry, dict):
                continue
            name = _as_str(entry.get("Name"))
            if name is None:
                # 空栏位；保留序号但不制造物品。
                continue
            quantity = _as_int(entry.get("Quantity"))
            items.append(
                InventoryItem(
                    item_id=None,
                    name=name,
                    quantity=quantity,
                    slot=slot,
                )
            )
    return Inventory(items=tuple(items))


def _parse_game_date(payload: Mapping[str, Any]) -> tuple[str | None, int | None]:
    state = payload.get("GameState")
    if not isinstance(state, dict):
        return None, None
    day = _as_int(state.get("DayOfMonth"))
    year = _as_int(state.get("Year"))
    season_raw = state.get("Season")
    season = _SEASONS.get(season_raw.lower()) if isinstance(season_raw, str) else None
    time = _as_int(state.get("Time"))
    if day is None or year is None or season is None:
        return None, time
    return f"{season} {day}, Year {year}", time


def _parse_menu(payload: Mapping[str, Any]) -> str | None:
    menu = payload.get("CurrentMenuData")
    if not isinstance(menu, dict):
        return None
    kind = _as_str(menu.get("type"))
    if kind is None or kind == "No Menu":
        return None
    return kind


@dataclass(frozen=True, slots=True)
class _CropFact:
    """``Crops`` 数组的一条读数；与 ``SurroundingsData`` 分开解析。"""

    x: int
    y: int
    crop: Crop
    watered: bool | None


def _parse_crops(payload: Mapping[str, Any]) -> list[_CropFact]:
    """整图作物数组；字段名为 ``id``，位置是 ``Vector2`` 浮点。"""
    raw = payload.get("Crops")
    if not isinstance(raw, list):
        return []
    result: list[_CropFact] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        pos = _point(entry.get("position"))
        if pos is None:
            continue
        crop = Crop(
            crop_id=_as_str(entry.get("id")),
            name=None,
            growth_stage=_as_int(entry.get("current_phase")),
        )
        result.append(
            _CropFact(
                x=pos[0],
                y=pos[1],
                crop=crop,
                watered=_as_bool(entry.get("isWatered")),
            )
        )
    return result


def _crop_watered_map(payload: Mapping[str, Any]) -> dict[tuple[int, int], bool]:
    """``Crops`` 数组里带作物的已耕格在本次采样中的湿润状态。"""
    return {
        (fact.x, fact.y): fact.watered
        for fact in _parse_crops(payload)
        if fact.watered is not None
    }


def _parse_surroundings(
    payload: Mapping[str, Any], map_id: str
) -> list[Tile]:
    raw_tiles = payload.get("SurroundingsData")
    if not isinstance(raw_tiles, list):
        return []
    watered_by_pos = _crop_watered_map(payload)
    tiles: list[Tile] = []
    for raw in raw_tiles:
        if not isinstance(raw, dict):
            continue
        pos = _tile_position(raw.get("position"))
        facts = _classify_tile(raw, watered=watered_by_pos.get(pos) if pos else None)
        if facts is None:
            continue
        tiles.append(
            Tile(
                ref=TileRef(map_id, facts.x, facts.y),
                kind=facts.kind,
                tillable=None,
                walkable=None,
                watered=facts.watered,
                crop=facts.crop,
                same_frame=True,
                placeable=facts.placeable,
            )
        )
    return tiles


def _merge_map_crops(
    tiles: Sequence[Tile], payload: Mapping[str, Any], map_id: str
) -> list[Tile]:
    """用整图 ``Crops`` 数组补齐作物与湿润读数。

    同一份响应就是同一帧，所以这里补出来的格仍标 ``same_frame=True``；它们
    可以用于验收，而 ``get_tile_info`` 的补读不行。
    """
    crops = _parse_crops(payload)
    if not crops:
        return list(tiles)
    by_pos = {(fact.x, fact.y): fact for fact in crops}
    merged: list[Tile] = []
    seen: set[tuple[int, int]] = set()
    for tile in tiles:
        key = (tile.ref.x, tile.ref.y)
        seen.add(key)
        fact = by_pos.get(key)
        if fact is None:
            merged.append(tile)
            continue
        # 整图 Crops 带 current_phase；SurroundingsData 只带 seed_id。
        # 优先用能从上游证明更多字段的那一份，缺失时才回退。
        crop = fact.crop if fact.crop.crop_id is not None else tile.crop
        merged.append(
            Tile(
                ref=tile.ref,
                kind=TileKind.SOIL,
                tillable=tile.tillable,
                walkable=tile.walkable,
                watered=fact.watered if fact.watered is not None else tile.watered,
                crop=crop,
                same_frame=tile.same_frame,
                placeable=tile.placeable,
            )
        )
    for fact in crops:
        if (fact.x, fact.y) in seen:
            continue
        merged.append(
            Tile(
                ref=TileRef(map_id, fact.x, fact.y),
                kind=TileKind.SOIL,
                tillable=None,
                walkable=None,
                watered=fact.watered,
                crop=fact.crop,
                same_frame=True,
            )
        )
    return merged


_FIELD_PROBES: tuple[tuple[str, Callable[[Observation], bool]], ...] = (
    ("player.farmer_id", lambda obs: obs.player.farmer_id is not None),
    ("player.tile", lambda obs: bool(obs.player.ref.map_id)),
    ("player.facing", lambda obs: obs.player.facing is not None),
    ("player.energy", lambda obs: obs.player.energy is not None),
    ("map_id", lambda obs: bool(obs.map_id)),
    ("game_date", lambda obs: bool(obs.game_date)),
    ("game_time", lambda obs: obs.game_time is not None),
    ("menu", lambda obs: obs.menu is not None),
    ("inventory.name", lambda obs: bool(obs.inventory.items) and all(item.name for item in obs.inventory.items)),
    ("inventory.item_id", lambda obs: any(item.item_id for item in obs.inventory.items)),
    ("inventory.quantity", lambda obs: bool(obs.inventory.items) and all(item.quantity is not None for item in obs.inventory.items)),
    ("tiles", lambda obs: bool(obs.tiles)),
    ("tiles.crop_id", lambda obs: any(tile.crop and tile.crop.crop_id for tile in obs.tiles)),
    ("tiles.watered", lambda obs: any(tile.watered is not None for tile in obs.tiles)),
    ("tiles.placeable", lambda obs: any(tile.placeable is not None for tile in obs.tiles)),
    ("tiles.walkable", lambda obs: any(tile.walkable is not None for tile in obs.tiles)),
    ("tiles.tillable", lambda obs: any(tile.tillable is not None for tile in obs.tiles)),
    ("save_key", lambda obs: obs.save_key is not None),
    ("session_id", lambda obs: obs.session_id is not None),
    ("seq", lambda obs: obs.seq is not None),
)

FIELD_GAPS: dict[str, str] = {
    "inventory.name": "背包为空或响应里没有背包",
    "inventory.item_id": "上游背包只有物品名称与数量，没有稳定 ID",
    "inventory.quantity": "背包为空或上游部分栏位没有数量",
    "tiles": "响应里没有附近地块",
    "tiles.watered": "无作物的地块没有湿润字段",
    "tiles.placeable": "上游没有给出 placeable 读数",
    "tiles.walkable": "上游单格数据没有可走字段",
    "tiles.tillable": "上游单格数据没有可耕字段",
    "save_key": "上游响应没有存档标识",
    "session_id": "上游响应没有会话标识，需自有只读桥",
    "seq": "上游响应没有采样序号，需自有只读桥",
    "menu": "当前没有打开菜单",
    "tiles.crop_id": "视野内没有作物，或作物缺少种子 ID",
}


def field_report(observation: Observation) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """把一份快照拆成“可用字段 / 缺失字段 / 缺口说明”。"""
    available: list[str] = []
    missing: list[str] = []
    gaps: list[str] = []
    for name, probe in _FIELD_PROBES:
        if probe(observation):
            available.append(name)
        else:
            missing.append(name)
            gaps.append(f"{name}: {FIELD_GAPS.get(name, '上游未提供')}")
    if not any(tile.watered is not None for tile in observation.tiles):
        note = "tiles.watered: 无作物的已耕格无法判断是否浇水"
        if note not in gaps:
            gaps.append(note)
    if any(not tile.same_frame for tile in observation.tiles):
        gaps.append("tiles.same_frame: 定点补读的格来自另一次请求，不能与本次背包合并")
    # 保持首次出现的顺序去重，避免同一缺口重复报告。
    return tuple(available), tuple(missing), tuple(dict.fromkeys(gaps))


def observation_ready(observation: Observation) -> bool:
    """只有同时具备农夫、地图、日期时间和玩家格时才算可验收的观测。"""
    return (
        observation.player.farmer_id is not None
        and bool(observation.player.ref.map_id)
        and bool(observation.game_date)
        and observation.game_time is not None
    )


# ---------------------------------------------------------------------------
# 后端


@dataclass
class StarDojoBackend:
    """真实的只读观测后端，能力表只声明 ``observe``。"""

    name: str = BACKEND_NAME
    config: LiveConfig = field(default_factory=LiveConfig)
    transport: StarDojoTransport | None = None
    process_probe: Callable[[], Sequence[str]] | None = None

    def __post_init__(self) -> None:
        if self.transport is None:
            self.transport = SocketTransport(self.config)

    # -- 能力 ---------------------------------------------------------

    def capabilities(self) -> CapabilitySet:
        return CapabilitySet(
            backend=self.name,
            commands={
                "observe": CapabilityStatus.AVAILABLE,
                # 动作类通道属于 T3，本任务不声明可用。
                "acquire": CapabilityStatus.MISSING,
                "submit": CapabilityStatus.MISSING,
                "stop": CapabilityStatus.MISSING,
            },
            schema_version=SCHEMA_VERSION,
            game_version=detect_game_version(self.config.game_dir_path()),
            bridge_build=None,
        )

    # -- 观测 ---------------------------------------------------------

    def _observe_payload(self) -> dict[str, Any]:
        raw = self.transport.request(f"observe_v2%{self.config.radius}")
        text = raw.strip()
        if text == EMPTY_PAYLOAD:
            raise BackendError(DoctorStatus.SAVE_NOT_LOADED, "save_not_loaded", UNLOADED_NOTE)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as error:
            raise BackendError(
                DoctorStatus.BRIDGE_ERROR,
                "invalid_payload",
                f"observe_v2 返回的不是合法 JSON：{error}；首 120 字符：{text[:120]!r}",
            ) from error
        if not isinstance(payload, dict):
            raise BackendError(
                DoctorStatus.BRIDGE_ERROR,
                "invalid_payload",
                "observe_v2 返回的 JSON 不是对象",
            )
        return payload

    def observe(self, targets: Iterable[TileRef] = ()) -> Observation:
        payload = self._observe_payload()
        player = _parse_player(payload)
        if player is None:
            # 桥返回了合法 JSON，所以连接和协议都成立；只是缺少验收需要的身份。
            raise BackendError(
                DoctorStatus.OBSERVATION_INCOMPLETE,
                "missing_player",
                "响应里没有可用的农夫、地图或玩家格",
            )

        game_date, game_time = _parse_game_date(payload)
        inventory = _parse_inventory(payload)
        tiles = _parse_surroundings(payload, player.ref.map_id)
        tiles = _merge_map_crops(tiles, payload, player.ref.map_id)

        known = {tile.ref for tile in tiles}
        for ref in targets:
            if ref.map_id != player.ref.map_id:
                raise ValueError(
                    f"目标地块不在当前地图 {player.ref.map_id}：{ref.to_dict()}"
                )
            if ref in known:
                continue
            tiles.append(self._read_tile(ref))

        return self._build_observation(
            payload=payload,
            player=player,
            game_date=game_date,
            game_time=game_time,
            inventory=inventory,
            tiles=tiles,
        )

    def observe_at(self, coords: Sequence[tuple[int, int]]) -> Observation:
        """先读整份快照，再按坐标补读当前地图上的格。

        补读走另一条请求，因此这些格标记为非同一帧；调用方不得把它们与本次
        背包读数合并作为验收证据。
        """
        observation = self.observe()
        known = {tile.ref for tile in observation.tiles}
        map_id = observation.player.ref.map_id
        extra: list[Tile] = []
        for x, y in coords:
            ref = TileRef(map_id, x, y)
            if ref in known:
                continue
            extra.append(self._read_tile(ref))
        if not extra:
            return observation
        tiles = sorted(
            (*observation.tiles, *extra),
            key=lambda tile: (tile.ref.map_id, tile.ref.y, tile.ref.x),
        )
        return replace(observation, tiles=tiles)

    def _build_observation(
        self,
        *,
        payload: Mapping[str, Any],
        player: PlayerState,
        game_date: str | None,
        game_time: int | None,
        inventory: Inventory,
        tiles: Sequence[Tile],
    ) -> Observation:
        ordered = sorted(
            tiles, key=lambda tile: (tile.ref.map_id, tile.ref.y, tile.ref.x)
        )
        return Observation(
            save_key=None,
            player=player,
            location_name=player.ref.map_id,
            game_date=game_date,
            game_time=game_time,
            inventory=inventory,
            tiles=tuple(ordered),
            session_id=None,
            seq=None,
            control_epoch=0,
            menu=_parse_menu(payload),
        )

    def _read_tile(self, ref: TileRef) -> Tile:
        """定点补读一格；它与本次快照不是同一帧。"""
        raw = self.transport.request(f"get_tile_info%{ref.x}%{ref.y}")
        text = raw.strip()
        if text == EMPTY_PAYLOAD:
            # 与整份观测同样的兜底字符串：不能把它当成“这格什么也没有”。
            raise BackendError(DoctorStatus.SAVE_NOT_LOADED, "save_not_loaded", UNLOADED_NOTE)
        if not text:
            raise BackendError(
                DoctorStatus.BRIDGE_ERROR,
                "empty_response",
                f"get_tile_info({ref.x},{ref.y}) 返回了空响应",
            )
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as error:
            raise BackendError(
                DoctorStatus.BRIDGE_ERROR,
                "invalid_payload",
                f"get_tile_info({ref.x},{ref.y}) 返回的不是合法 JSON：{error}",
            ) from error
        facts = _classify_tile(parsed, watered=None) if isinstance(parsed, dict) else None
        if facts is None:
            return Tile(
                ref=ref,
                kind=TileKind.UNKNOWN,
                tillable=None,
                walkable=None,
                watered=None,
                crop=None,
                same_frame=False,
            )
        return Tile(
            ref=TileRef(ref.map_id, facts.x, facts.y),
            kind=facts.kind,
            tillable=None,
            walkable=None,
            watered=facts.watered,
            crop=facts.crop,
            same_frame=False,
            placeable=facts.placeable,
        )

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
        ) -> DoctorReport:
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
                capabilities=capabilities,
                available_fields=tuple(available),
                missing_fields=tuple(missing),
                gaps=(*PROTOCOL_GAPS, *gaps),
                observation=observation,
            )

        game_dir_path = self.config.game_dir_path()
        gaps: list[str] = []
        if game_dir_path is None:
            gaps.append(
                "STARDEW_GAME_DIR: 未配置，无法核对游戏版本与安装目录"
            )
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
            observation = self.observe()
        except BackendError as error:
            if error.status is DoctorStatus.BRIDGE_UNAVAILABLE:
                process_note = (
                    "游戏进程状态未知"
                    if process_running is None
                    else "游戏进程在运行"
                )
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
            # 剩余情况：桥层错误（断线/超时/协议不符）或响应缺少验收字段。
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
            )
        return report(
            DoctorStatus.READY,
            "观测就绪：已连上桥并读到当前农夫、地图、日期和玩家格",
            connected=True,
            save_loaded=True,
            observation=observation,
            available=available,
            missing=missing,
            gaps=(*gaps, *field_gaps),
        )


__all__ = [
    "BACKEND_NAME",
    "DEFAULT_PORT",
    "EMPTY_PAYLOAD",
    "LiveConfig",
    "PROTOCOL_GAPS",
    "STARDOJO_REFERENCE",
    "SocketTransport",
    "StarDojoBackend",
    "StarDojoTransport",
    "detect_game_version",
    "field_report",
    "game_process_running",
    "observation_ready",
]
