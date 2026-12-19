"""Shared connection checks and diagnostic reports for the two local bridges."""

from collections.abc import Callable
from dataclasses import replace
from typing import TypeVar

from ..contracts import BackendError, DoctorReport, DoctorStatus, Observation

_Response = TypeVar("_Response")


def observation_fields(obs: Observation, descriptions: dict[str, str], *, stardojo: bool):
    """Keep each bridge's field order and its coverage rule for inventory IDs."""
    items = obs.inventory.items
    tiles = obs.tiles
    fields = {
        "player.farmer_id": obs.player.farmer_id is not None,
        "player.tile": bool(obs.player.ref.map_id),
        "player.facing": obs.player.facing is not None,
        "player.energy": obs.player.energy is not None,
        **({"map_id": bool(obs.map_id)} if stardojo else {}),
        "game_date": bool(obs.game_date),
        "game_time": obs.game_time is not None,
        "menu": obs.menu is not None,
        "inventory.name": bool(items) and all(item.name for item in items),
        "inventory.item_id": bool(items) and (any if stardojo else all)(item.item_id for item in items),
        "inventory.quantity": bool(items) and all(item.quantity is not None for item in items),
        "tiles": bool(tiles),
        "tiles.crop_id": any(tile.crop and tile.crop.crop_id for tile in tiles),
        "tiles.watered": any(tile.watered is not None for tile in tiles),
    }
    flags = ("placeable", "walkable", "tillable") if stardojo else ("tillable", "walkable")
    for flag in flags:
        fields[f"tiles.{flag}"] = any(getattr(tile, flag) is not None for tile in tiles)
    for key in ("save_key", "session_id", "seq"):
        fields[key] = getattr(obs, key) is not None

    available = tuple(key for key, present in fields.items() if present)
    missing = tuple(key for key, present in fields.items() if not present)
    fallback = "上游未提供" if stardojo else "桥未提供"
    gaps = [f"{key}: {descriptions.get(key, fallback)}" for key in missing]
    if stardojo and not fields["tiles.watered"]:
        gaps.append("tiles.watered: 无作物的已耕格无法判断是否浇水")
    if stardojo and any(not tile.same_frame for tile in tiles):
        gaps.append("tiles.same_frame: 定点补读的格来自另一次请求，不能与本次背包合并")
    return available, missing, tuple(dict.fromkeys(gaps))


def observation_ready(observation: Observation) -> bool:
    return (
        observation.player.farmer_id is not None
        and bool(observation.player.ref.map_id)
        and bool(observation.game_date)
        and observation.game_time is not None
    )


def probe_bridge(backend, process_running: bool | None, notes: tuple[str, ...],
                 read: Callable[[], _Response]) -> tuple[DoctorReport, _Response | None]:
    capabilities = backend.capabilities()
    config = backend.config
    path = config.game_dir_path()
    gaps = list(notes)
    if path is None:
        gaps.append("STARDEW_GAME_DIR: 未配置，无法核对游戏版本与安装目录")
    elif not path.is_dir():
        gaps.append(f"STARDEW_GAME_DIR: {path} 不是可读目录")
    if capabilities.game_version is None:
        gaps.append("game_version: 游戏目录里没有可解析的 Stardew Valley.deps.json")

    report = DoctorReport(
        backend=backend.name, game_dir=config.game_dir, game_version=capabilities.game_version,
        process_running=process_running, bridge_host=config.host, bridge_port=config.port,
        capabilities=capabilities, gaps=tuple(gaps), bridge_connected=False, save_loaded=None,
        status=DoctorStatus.PROCESS_NOT_RUNNING, message="游戏与 SMAPI 进程都没有运行",
    )
    if process_running is False:
        return report, None

    try:
        response = read()
    except BackendError as error:
        connected = error.status is not DoctorStatus.BRIDGE_UNAVAILABLE
        unloaded = error.status is DoctorStatus.SAVE_NOT_LOADED
        message = error.message
        if not connected:
            process_note = "游戏进程状态未知" if process_running is None else "游戏进程在运行"
            message = f"{process_note}但桥不可用：{message}"
        gaps.append(f"{'save' if unloaded else 'bridge'}: {error.reason}")
        return replace(report, status=error.status, message=message, bridge_connected=connected,
                       save_loaded=False if unloaded else None, gaps=tuple(gaps)), None
    except ValueError as error:
        return replace(report, status=DoctorStatus.OBSERVATION_INCOMPLETE, message=str(error),
                       bridge_connected=True), None

    return replace(report, bridge_connected=True, status=DoctorStatus.OBSERVATION_INCOMPLETE,
                   message="已连上桥，但缺少农夫标识、地图、日期、时间或玩家格，不能确认存档已载入"), response


def observation_report(report: DoctorReport, observation: Observation, fields, ready_message: str) -> DoctorReport:
    available, missing, gaps = fields
    ready = observation_ready(observation)
    return replace(report, observation=observation, available_fields=available, missing_fields=missing,
                   gaps=(*report.gaps, *gaps), save_loaded=ready,
                   status=DoctorStatus.READY if ready else report.status,
                   message=ready_message if ready else report.message)
