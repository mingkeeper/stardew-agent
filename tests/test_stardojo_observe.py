"""T2：真实只读后端必须按上游协议读取，并把各类前提分开报告。

传输替身记录真实命令文本，喂入按上游 ``Actions.cs`` 观测结构构造的载荷，
覆盖：就绪、未载入存档、连接被拒/超时/断线、字段缺口、同名不同 ID、
``false`` 与 ``null`` 与 ``0`` 的区别、定点补读的“非同一帧”、两种 CLI 退出码。
"""

from __future__ import annotations

import json
import shutil
import socket
import threading
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from stardew_agent.backends import create_backend, create_live_backend
from stardew_agent.backends.stardojo import (
    EMPTY_PAYLOAD,
    LiveConfig,
    SocketTransport,
    StarDojoBackend,
    StarDojoTransport,
    detect_game_version,
    field_report,
)
from stardew_agent.cli import main
from stardew_agent.contracts import BackendError, DoctorStatus, TileRef


# ---------------------------------------------------------------------------
# 传输替身与载荷


class RecordingTransport(StarDojoTransport):
    """记录命令并按前缀返回预置响应；不打开任何 socket。"""

    def __init__(self, responses: dict[str, str] | None = None) -> None:
        self.responses = dict(responses or {})
        self.commands: list[str] = []

    def request(self, command: str) -> str:
        self.commands.append(command)
        for prefix, response in self.responses.items():
            if command.startswith(prefix):
                if isinstance(response, BaseException):  # type: ignore[arg-type]
                    raise response
                return response
        return ""


def test_explicit_stardojo_configuration_selects_its_protocol(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STARDEW_BRIDGE", "agentcontrol")
    config = LiveConfig(port=10791)
    selected = create_live_backend(config)
    assert isinstance(selected, StarDojoBackend)
    assert selected.config is config
    with pytest.raises(ValueError):
        create_live_backend(config, bridge="agentcontrol")


def _payload(
    *,
    name: str | None = "Ada",
    location: str | None = "Farm",
    position: Any = None,
    facing: Any = 2,
    stamina: Any = 270.5,
    inventory: list[Any] | None = None,
    day: int | None = 3,
    season: Any = "spring",
    year: int | None = 1,
    time: int | None = 610,
    crops: list[Any] | None = None,
    surroundings: list[Any] | None = None,
    menu: Any = None,
) -> dict[str, Any]:
    """按上游 ``GatherGameData`` 的字段形状构造一份载荷。"""
    if position is None:
        position = {"X": 64, "Y": 15}
    if inventory is None:
        inventory = [
            {"Name": "Hoe", "Quantity": 1},
            {"Name": "Watering Can", "Quantity": 1},
            {"Name": "Parsnip Seeds", "Quantity": 15},
            {"Name": None, "Quantity": None},
        ]
    if surroundings is None:
        surroundings = [
            {
                "position": [64, 16],
                "object_at_tile": "",
                "terrain_at_tile": "StardewValley.TerrainFeatures.HoeDirt",
                "building_info": "",
                "crop_at_tile": None,
                "debris_at_tile": "",
                "tile_properties": "",
                "furniture_at_tile": "",
                "exit_info": "",
                "npc_info": "",
                "placeable": False,
            },
            {
                "position": [64, 17],
                "object_at_tile": "",
                "terrain_at_tile": "StardewValley.TerrainFeatures.HoeDirt",
                "building_info": "",
                "crop_at_tile": {"seed_id": "472", "index_harvest": "24"},
                "debris_at_tile": "",
                "tile_properties": "",
                "furniture_at_tile": "",
                "exit_info": "",
                "npc_info": "",
                "placeable": False,
            },
            {
                "position": [65, 16],
                "object_at_tile": "Stone",
                "terrain_at_tile": "",
                "building_info": "",
                "crop_at_tile": None,
                "debris_at_tile": "",
                "tile_properties": "",
                "furniture_at_tile": "",
                "exit_info": "",
                "npc_info": "",
                "placeable": False,
            },
            {
                "position": [66, 16],
                "object_at_tile": "",
                "terrain_at_tile": "",
                "building_info": "",
                "crop_at_tile": None,
                "debris_at_tile": "",
                "tile_properties": "Water: True; ",
                "furniture_at_tile": "",
                "exit_info": "",
                "npc_info": "",
                "placeable": False,
            },
            {
                "position": [67, 16],
                "object_at_tile": "",
                "terrain_at_tile": "",
                "building_info": "",
                "crop_at_tile": None,
                "debris_at_tile": "",
                "tile_properties": "",
                "furniture_at_tile": "",
                "exit_info": "",
                "npc_info": "",
                "placeable": True,
            },
        ]
    state: dict[str, Any] = {}
    if time is not None:
        state["Time"] = time
    if day is not None:
        state["DayOfMonth"] = day
    if season is not None:
        state["Season"] = season
    if year is not None:
        state["Year"] = year
    state["Weather"] = "Sunny"
    return {
        "Player": {
            "Name": name,
            "Health": 100,
            "Stamina": stamina,
            "Money": 500,
            "Location": location,
            "Position": position,
            "FacingDirection": facing,
            "Inventory": inventory,
            "CurrentInventory": {"Index": 0, "CurrentItem": "Hoe"},
        },
        "NPCs": [],
        "GameState": state,
        "Farm": {"Animals": [], "Buildings": [], "Pets": []},
        "CurrentMenuData": {"type": menu} if menu else {"type": "No Menu"},
        "Buildings": [],
        "Crops": crops or [],
        "Exits": [],
        "ShopCounters": [],
        "MetaData": {"ViewportSize": [1280, 720]},
        "CallBackData": {"OnDayStarted": 0},
        "SurroundingsData": surroundings,
    }


def _backed(
    responses: dict[str, str],
    *,
    process_names: Sequence[str] = ("StardewModdingAPI.exe",),
    game_dir: Path | None = None,
) -> tuple[StarDojoBackend, RecordingTransport]:
    transport = RecordingTransport(responses)
    config = LiveConfig(game_dir=None if game_dir is None else str(game_dir))
    backend = StarDojoBackend(
        config=config,
        transport=transport,
        process_probe=lambda: process_names,
    )
    return backend, transport


@pytest.fixture()
def game_dir() -> Iterator[Path]:
    """在仓库忽略目录里建一个带 deps.json 的游戏目录。

    不用 pytest 的 ``tmp_path``：某些机器上的系统临时目录 ACL 已损坏，测试
    不应因此失败。
    """
    root = Path.cwd() / ".local" / "pytest-work" / uuid.uuid4().hex
    root.mkdir(parents=True)
    (root / "Stardew Valley.deps.json").write_text(
        json.dumps({"targets": {".NETCoreApp,Version=v6.0/win-x64": {
            "Stardew Valley/1.6.15.24356": {}
        }}}),
        encoding="utf-8",
    )
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# 协议形状


def test_live_observe_uses_real_protocol_and_absolute_tiles() -> None:
    backend, transport = _backed({"observe_v2": json.dumps(_payload())})
    observation = backend.observe()

    assert transport.commands == ["observe_v2%3"]
    # 上游返回相对玩家为中心的方框；契约要求带地图 ID 的绝对格坐标。
    assert observation.map_id == "Farm"
    refs = {(tile.ref.x, tile.ref.y) for tile in observation.tiles}
    assert (64, 16) in refs and (65, 16) in refs
    assert all(tile.ref.map_id == "Farm" for tile in observation.tiles)
    assert observation.player.ref == TileRef("Farm", 64, 15)
    assert observation.player.facing.value == "down"
    assert observation.player.energy == pytest.approx(270.5)
    assert observation.game_date == "Spring 3, Year 1"
    assert observation.game_time == 610
    assert observation.location_name == "Farm"


def test_live_observation_keeps_unknown_identifiers() -> None:
    backend, _ = _backed({"observe_v2": json.dumps(_payload())})
    observation = backend.observe()

    # 上游没有存档、会话与采样序号；适配器不能编造。
    assert observation.save_key is None
    assert observation.session_id is None
    assert observation.seq is None
    assert observation.menu is None


def test_live_inventory_distinguishes_same_name_without_faking_ids() -> None:
    inventory = [
        {"Name": "Mystery Box", "Quantity": 1},
        {"Name": "Mystery Box", "Quantity": 4},
        {"Name": None, "Quantity": None},
        {"Name": "Parsnip Seeds", "Quantity": None},
    ]
    backend, _ = _backed({"observe_v2": json.dumps(_payload(inventory=inventory))})
    observation = backend.observe()

    boxes = [item for item in observation.inventory.items if item.name == "Mystery Box"]
    assert len(boxes) == 2, "同名不同栏位必须保留为两条"
    assert [item.slot for item in boxes] == [0, 1]
    assert [item.quantity for item in boxes] == [1, 4]
    # 上游没有稳定 ID，不能按名称伪造一个。
    assert all(item.item_id is None for item in boxes)

    seeds = next(item for item in observation.inventory.items if item.name == "Parsnip Seeds")
    assert seeds.quantity is None, "缺失数量是 None，不是 0"
    assert observation.inventory.quantity_of("472") == 0
    # 上游没有 ID，按 ID 查不到任何一条，也不会误把同名物当成已知物品。
    assert observation.inventory.find("472") is None


def test_live_inventory_keeps_zero_quantity_distinct_from_unknown() -> None:
    inventory = [
        {"Name": "Empty Stack", "Quantity": 0},
        {"Name": "Unknown Stack", "Quantity": None},
    ]
    backend, _ = _backed({"observe_v2": json.dumps(_payload(inventory=inventory))})
    observation = backend.observe()

    empty, unknown = observation.inventory.items
    assert empty.quantity == 0 and empty.quantity is not None
    assert unknown.quantity is None


def test_live_surrounding_crop_metadata_merges_with_map_crops() -> None:
    """近格同时出现在两处时，保留整图 Crops 的生长阶段与湿润读数。"""
    crops = [
        {
            "id": "472",
            "position": {"X": 64.0, "Y": 17.0},
            "isWatered": False,
            "current_phase": 1,
        }
    ]
    backend, _ = _backed({"observe_v2": json.dumps(_payload(crops=crops))})
    observation = backend.observe()

    tile = observation.tile(TileRef("Farm", 64, 17))
    assert tile is not None
    assert tile.crop is not None
    assert tile.crop.crop_id == "472"
    assert tile.crop.growth_stage == 1
    assert tile.watered is False
    assert tile.same_frame is True


def test_live_tile_watered_keeps_false_null_and_zero() -> None:
    crops = [
        {"id": "472", "position": {"X": 64, "Y": 17}, "isWatered": True, "isDead": False},
    ]
    payload = _payload(crops=crops)
    # 已知湿润状态来自 Crops 数组，而不是从地形字符串猜测。
    backend, _ = _backed({"observe_v2": json.dumps(payload)})
    observation = backend.observe()

    watered = observation.tile(TileRef("Farm", 64, 17))
    assert watered is not None
    assert watered.watered is True
    assert watered.crop is not None
    assert watered.crop.crop_id == "472"
    assert watered.crop.name is None, "上游没有作物名称，不能凭空补"
    assert watered.kind.value == "soil"

    tilled_dry = observation.tile(TileRef("Farm", 64, 16))
    assert tilled_dry is not None
    assert tilled_dry.watered is None, "无作物已耕格的湿润状态未知，不是 False"

    stone = observation.tile(TileRef("Farm", 65, 16))
    assert stone is not None and stone.kind.value == "obstacle"
    water = observation.tile(TileRef("Farm", 66, 16))
    assert water is not None and water.kind.value == "water"
    empty = observation.tile(TileRef("Farm", 67, 16))
    assert empty is not None
    assert empty.kind.value == "unknown", "上游没有地形种类字段，不能猜成草地"
    # 上游单格数据没有可耕/可走字段，必须保持未知。
    assert empty.tillable is None and empty.walkable is None
    # placeable 是上游明确读数，与可耕/可走分开保存。
    assert empty.placeable is True
    assert stone is not None and stone.placeable is False


def test_live_watered_false_is_not_unknown() -> None:
    crops = [
        {"position": {"X": 64, "Y": 17}, "isWatered": False},
    ]
    backend, _ = _backed({"observe_v2": json.dumps(_payload(crops=crops))})
    observation = backend.observe()

    tile = observation.tile(TileRef("Farm", 64, 17))
    assert tile is not None
    assert tile.watered is False
    assert tile.watered is not None


def test_live_map_crops_cover_far_tiles_in_same_frame() -> None:
    """``Crops`` 是整图数组，远格也能在同一份响应里读到作物与湿润。"""
    crops = [
        {
            "id": "472",
            "position": {"X": 90.0, "Y": 40.0},
            "isWatered": True,
            "isDead": False,
            "forage_crop": False,
            "current_phase": 2,
        },
        {
            "id": None,
            "position": {"X": 91.0, "Y": 40.0},
            "isWatered": None,
        },
    ]
    backend, transport = _backed({"observe_v2": json.dumps(_payload(crops=crops))})
    observation = backend.observe()

    assert transport.commands == ["observe_v2%3"], "同一帧已够，不该再发补读"
    far = observation.tile(TileRef("Farm", 90, 40))
    assert far is not None
    assert far.same_frame is True, "整图 Crops 与背包来自同一份响应"
    assert far.watered is True
    assert far.crop is not None
    assert far.crop.crop_id == "472"
    assert far.crop.growth_stage == 2
    assert far.tillable is None and far.walkable is None

    # 作物存在但没有种子 ID 与湿润读数时，两者都保持未知。
    unknown = observation.tile(TileRef("Farm", 91, 40))
    assert unknown is not None
    assert unknown.crop is not None and unknown.crop.crop_id is None
    assert unknown.watered is None


def test_live_observe_targets_reads_far_tile_out_of_radius() -> None:
    far_tile = {
        "position": [90, 40],
        "object_at_tile": "",
        "terrain_at_tile": "StardewValley.TerrainFeatures.HoeDirt",
        "building_info": "",
        "crop_at_tile": {"seed_id": "472", "index_harvest": "24"},
        "debris_at_tile": "",
        "tile_properties": "",
        "furniture_at_tile": "",
        "exit_info": "",
        "npc_info": "",
        "placeable": False,
    }
    backend, transport = _backed(
        {
            "observe_v2": json.dumps(_payload()),
            "get_tile_info": json.dumps(far_tile),
        }
    )
    observation = backend.observe([TileRef("Farm", 90, 40)])

    assert transport.commands == ["observe_v2%3", "get_tile_info%90%40"]
    far = observation.tile(TileRef("Farm", 90, 40))
    assert far is not None
    assert far.crop is not None and far.crop.crop_id == "472"
    # 定点补读与背包不是同一帧，不能当作验收的同帧证据。
    assert far.same_frame is False
    nearby = observation.tile(TileRef("Farm", 64, 16))
    assert nearby is not None and nearby.same_frame is True
    # 单格响应没有 Crops 数组，湿润状态仍是未知。
    assert far.watered is None


def test_live_target_read_failure_is_not_reported_as_empty_tile() -> None:
    backend, _ = _backed(
        {"observe_v2": json.dumps(_payload()), "get_tile_info": EMPTY_PAYLOAD}
    )
    with pytest.raises(BackendError) as caught:
        backend.observe([TileRef("Farm", 90, 40)])
    assert caught.value.status is DoctorStatus.SAVE_NOT_LOADED

    backend, _ = _backed(
        {"observe_v2": json.dumps(_payload()), "get_tile_info": ""}
    )
    with pytest.raises(BackendError) as caught:
        backend.observe([TileRef("Farm", 90, 40)])
    assert caught.value.status is DoctorStatus.BRIDGE_ERROR
    assert caught.value.reason == "empty_response"


def test_live_target_read_without_position_stays_unknown() -> None:
    backend, _ = _backed(
        {"observe_v2": json.dumps(_payload()), "get_tile_info": json.dumps({"placeable": True})}
    )
    observation = backend.observe([TileRef("Farm", 90, 40)])
    tile = observation.tile(TileRef("Farm", 90, 40))
    assert tile is not None
    assert tile.kind.value == "unknown"
    assert tile.same_frame is False


def test_live_observe_rejects_foreign_map_target() -> None:
    backend, transport = _backed({"observe_v2": json.dumps(_payload())})
    with pytest.raises(ValueError):
        backend.observe([TileRef("Town", 10, 10)])
    assert transport.commands == ["observe_v2%3"], "跨图目标不能发出补读请求"


# ---------------------------------------------------------------------------
# 失败分类


def test_live_observe_reports_unloaded_save_without_claiming_ready() -> None:
    backend, _ = _backed({"observe_v2": EMPTY_PAYLOAD})
    with pytest.raises(BackendError) as caught:
        backend.observe()
    assert caught.value.status is DoctorStatus.SAVE_NOT_LOADED
    assert caught.value.reason == "save_not_loaded"


def test_live_observe_reports_invalid_json_as_bridge_error() -> None:
    backend, _ = _backed({"observe_v2": "<html>not the bridge</html>"})
    with pytest.raises(BackendError) as caught:
        backend.observe()
    assert caught.value.status is DoctorStatus.BRIDGE_ERROR
    assert caught.value.reason == "invalid_payload"


def test_live_observe_reports_disconnect_as_bridge_error() -> None:
    backend, _ = _backed(
        {"observe_v2": BackendError(DoctorStatus.BRIDGE_ERROR, "disconnected", "断开")}
    )
    with pytest.raises(BackendError) as caught:
        backend.observe()
    assert caught.value.status is DoctorStatus.BRIDGE_ERROR
    assert caught.value.reason == "disconnected"


# ---------------------------------------------------------------------------
# 诊断：分层结论


def test_doctor_ready_requires_farmer_map_date_and_player_tile(game_dir: Path) -> None:
    backend, transport = _backed(
        {"observe_v2": json.dumps(_payload())}, game_dir=game_dir
    )
    report = backend.doctor()

    assert report.ok is True
    assert report.exit_code == 0
    assert report.status is DoctorStatus.READY
    assert report.process_running is True
    assert report.bridge_connected is True
    assert report.save_loaded is True
    assert report.game_version == "1.6.15.24356"
    assert "player.farmer_id" in report.available_fields
    assert "game_date" in report.available_fields
    # 上游缺口必须出现在诊断里，而不是被静默补值。
    assert any(gap.startswith("inventory.item_id:") for gap in report.gaps)
    assert any(gap.startswith("session_id:") for gap in report.gaps)
    assert transport.commands == ["observe_v2%3"]


def test_doctor_reports_process_not_running() -> None:
    backend, transport = _backed(
        {"observe_v2": EMPTY_PAYLOAD}, process_names=("explorer.exe",)
    )
    report = backend.doctor()

    assert report.status is DoctorStatus.PROCESS_NOT_RUNNING
    assert report.exit_code == 2
    assert report.process_running is False
    assert report.bridge_connected is False
    assert transport.commands == [], "进程没运行就不该尝试连接"


def test_doctor_reports_bridge_unavailable_when_process_runs() -> None:
    backend, _ = _backed(
        {
            "observe_v2": BackendError(
                DoctorStatus.BRIDGE_UNAVAILABLE, "connect_refused", "拒绝连接"
            )
        }
    )
    report = backend.doctor()

    assert report.status is DoctorStatus.BRIDGE_UNAVAILABLE
    assert report.exit_code == 2
    assert report.process_running is True
    assert report.bridge_connected is False
    assert report.save_loaded is None


def test_doctor_reports_bridge_error_separately_from_save_state() -> None:
    backend, _ = _backed(
        {"observe_v2": BackendError(DoctorStatus.BRIDGE_ERROR, "read_timeout", "超时")}
    )
    report = backend.doctor()

    assert report.status is DoctorStatus.BRIDGE_ERROR
    assert report.exit_code == 2
    assert report.bridge_connected is True
    assert report.save_loaded is None, "桥报错时不能伪报存档状态"


def test_doctor_reports_save_not_loaded() -> None:
    backend, _ = _backed({"observe_v2": EMPTY_PAYLOAD})
    report = backend.doctor()

    assert report.status is DoctorStatus.SAVE_NOT_LOADED
    assert report.exit_code == 2
    assert report.bridge_connected is True
    assert report.save_loaded is False


def test_doctor_reports_missing_player_as_observation_incomplete() -> None:
    payload = _payload()
    payload["Player"].pop("Position")
    backend, _ = _backed({"observe_v2": json.dumps(payload)})
    report = backend.doctor()

    # 桥和 JSON 协议都正常，所以既不能说断线，也不能说就绪。
    assert report.status is DoctorStatus.OBSERVATION_INCOMPLETE
    assert report.bridge_connected is True
    assert report.save_loaded is None
    assert any("missing_player" in gap for gap in report.gaps)


def test_doctor_rejects_payload_without_game_date() -> None:
    backend, _ = _backed(
        {"observe_v2": json.dumps(_payload(day=None, season=None, year=None))}
    )
    report = backend.doctor()

    assert report.status is DoctorStatus.OBSERVATION_INCOMPLETE
    assert report.exit_code == 2
    assert report.bridge_connected is True
    assert report.save_loaded is False


def test_doctor_rejects_payload_without_player_identity() -> None:
    backend, _ = _backed({"observe_v2": json.dumps(_payload(name=None))})
    report = backend.doctor()

    assert report.status is DoctorStatus.OBSERVATION_INCOMPLETE
    assert report.exit_code == 2
    assert report.save_loaded is False


def test_doctor_ready_without_game_dir_but_records_gap() -> None:
    """游戏目录只是版本来源；缺它不阻止就绪，但必须作为缺口列出。"""
    backend, _ = _backed({"observe_v2": json.dumps(_payload())})
    report = backend.doctor()

    assert report.ok is True
    assert report.game_version is None
    assert any(gap.startswith("STARDEW_GAME_DIR:") for gap in report.gaps)


# ---------------------------------------------------------------------------
# CLI 退出码


def _run_cli(
    capsys: pytest.CaptureFixture[str], args: Sequence[str]
) -> tuple[int, dict[str, Any]]:
    code = main(list(args))
    captured = capsys.readouterr()
    return code, json.loads(captured.out)


def test_cli_live_observe_exit_zero_when_ready(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    game_dir: Path,
) -> None:
    monkeypatch.setenv("STARDEW_BRIDGE_PORT", "10783")
    monkeypatch.setenv("STARDEW_GAME_DIR", str(game_dir))
    backend, transport = _backed({"observe_v2": json.dumps(_payload())})
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(capsys, ["--backend", "live", "observe"])

    assert code == 0
    assert payload["ok"] is True
    assert payload["backend"] == "live"
    assert payload["observation"]["player"]["farmer_id"] == "Ada"
    assert payload["capabilities"]["commands"]["observe"] == "available"
    assert payload["capabilities"]["commands"]["submit"] == "missing"
    assert transport.commands == ["observe_v2%3"]


def test_cli_live_observe_exit_two_and_parseable_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    backend, _ = _backed({"observe_v2": EMPTY_PAYLOAD})
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(capsys, ["--backend", "live", "observe"])

    assert code == 2
    assert payload["ok"] is False
    assert payload["status"] == "save_not_loaded"


def test_cli_live_doctor_exit_zero_when_ready(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    game_dir: Path,
) -> None:
    backend, _ = _backed({"observe_v2": json.dumps(_payload())}, game_dir=game_dir)
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(capsys, ["--backend", "live", "doctor"])

    assert code == 0
    assert payload["ok"] is True
    assert payload["status"] == "ready"
    assert payload["bridge"]["connected"] is True
    assert payload["bridge"]["save_loaded"] is True
    assert payload["game"]["version"] == "1.6.15.24356"


def test_cli_live_doctor_exit_two_when_bridge_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    backend, _ = _backed(
        {
            "observe_v2": BackendError(
                DoctorStatus.BRIDGE_UNAVAILABLE, "connect_refused", "拒绝连接"
            )
        }
    )
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(capsys, ["--backend", "live", "doctor"])

    assert code == 2
    assert payload["status"] == "bridge_unavailable"
    assert payload["bridge"]["connected"] is False


def test_cli_live_observe_target_option_reads_far_tile(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    far_tile = {
        "position": [90, 40],
        "object_at_tile": "",
        "terrain_at_tile": "StardewValley.TerrainFeatures.HoeDirt",
        "building_info": "",
        "crop_at_tile": {"seed_id": "472", "index_harvest": "24"},
        "debris_at_tile": "",
        "tile_properties": "",
        "furniture_at_tile": "",
        "exit_info": "",
        "npc_info": "",
        "placeable": False,
    }
    backend, transport = _backed(
        {"observe_v2": json.dumps(_payload()), "get_tile_info": json.dumps(far_tile)}
    )
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(
        capsys, ["--backend", "live", "observe", "--target", "90,40"]
    )

    assert code == 0
    tiles = {
        (tile["x"], tile["y"]): tile for tile in payload["observation"]["tiles"]
    }
    assert tiles[(90, 40)]["crop"]["crop_id"] == "472"
    assert tiles[(90, 40)]["same_frame"] is False
    assert tiles[(64, 17)]["same_frame"] is True
    assert transport.commands == ["observe_v2%3", "get_tile_info%90%40"]


def test_cli_rejects_target_with_fake_backend(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, payload = _run_cli(capsys, ["--backend", "fake", "observe", "--target", "1,2"])

    assert code == 2
    assert payload["status"] == "config_invalid"


def test_cli_rejects_bad_target_format(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    backend, transport = _backed({"observe_v2": json.dumps(_payload())})
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(
        capsys, ["--backend", "live", "observe", "--target", "ninety"]
    )

    assert code == 2
    assert payload["status"] == "config_invalid"
    assert transport.commands == [], "坐标非法时不应发起任何请求"


def test_cli_rejects_bad_port_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("STARDEW_BRIDGE_PORT", "not-a-port")

    code, payload = _run_cli(capsys, ["--backend", "live", "doctor"])

    assert code == 2
    assert payload["status"] == "config_invalid"


# ---------------------------------------------------------------------------
# 配置、版本与真实 socket 传输


def test_live_config_reads_environment() -> None:
    config = LiveConfig.from_env(
        {"STARDEW_GAME_DIR": r"C:\Games\Stardew", "STARDEW_BRIDGE_PORT": "10800"}
    )
    assert config.port == 10800
    assert config.game_dir == r"C:\Games\Stardew"
    assert config.host == "127.0.0.1"


def test_live_config_rejects_non_loopback() -> None:
    with pytest.raises(ValueError):
        LiveConfig(host="0.0.0.0")


def test_detect_game_version_from_deps(game_dir: Path) -> None:
    assert detect_game_version(game_dir) == "1.6.15.24356"
    assert detect_game_version(game_dir / "missing") is None


def test_field_report_marks_missing_item_ids() -> None:
    backend, _ = _backed({"observe_v2": json.dumps(_payload())})
    observation = backend.observe()
    available, missing, gaps = field_report(observation)

    assert "inventory.item_id" in missing
    assert "inventory.name" in available
    assert any("inventory.item_id" in gap for gap in gaps)


def test_socket_transport_handles_eof_and_disconnect() -> None:
    """真实 socket：一个回显 ``<EOF>``，一个收到命令后直接关闭。"""

    def serve(sock: socket.socket) -> threading.Thread:
        def run() -> None:
            with sock:
                connection, _ = sock.accept()
                with connection:
                    data = connection.recv(1024)
                    if data.strip() == b"observe_v2%3":
                        connection.sendall(b'{"ok": true}<EOF>')
                    # 其他命令：直接关闭，模拟断线。

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    good = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    good.bind(("127.0.0.1", 0))
    good.listen(1)
    port = good.getsockname()[1]
    thread = serve(good)
    transport = SocketTransport(LiveConfig(port=port, read_timeout=2.0))
    try:
        assert transport.request("observe_v2%3") == '{"ok": true}'
    finally:
        thread.join(timeout=5)
        good.close()

    bad = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    bad.bind(("127.0.0.1", 0))
    bad.listen(1)
    bad_port = bad.getsockname()[1]
    thread = serve(bad)
    transport = SocketTransport(LiveConfig(port=bad_port, read_timeout=2.0))
    try:
        with pytest.raises(BackendError) as caught:
            transport.request("get_tile_info%1%1")
        assert caught.value.reason == "disconnected"
        assert caught.value.status is DoctorStatus.BRIDGE_ERROR
    finally:
        thread.join(timeout=5)
        bad.close()


def test_socket_transport_reports_refused_connection() -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    transport = SocketTransport(LiveConfig(port=port, connect_timeout=0.5))
    with pytest.raises(BackendError) as caught:
        transport.request("observe_v2%3")
    assert caught.value.status is DoctorStatus.BRIDGE_UNAVAILABLE


def test_socket_transport_reports_read_timeout() -> None:
    import time

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]

    def run() -> None:
        with sock:
            connection, _ = sock.accept()
            with connection:
                connection.recv(1024)
                time.sleep(1.5)  # 超过 read_timeout，且一直不写响应

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    transport = SocketTransport(LiveConfig(port=port, read_timeout=0.3))
    try:
        with pytest.raises(BackendError) as caught:
            transport.request("observe_v2%3")
        assert caught.value.status is DoctorStatus.BRIDGE_ERROR
        assert caught.value.reason == "read_timeout"
    finally:
        thread.join(timeout=5)
        sock.close()


def test_live_observe_rejects_non_object_json() -> None:
    backend, _ = _backed({"observe_v2": "[]"})
    with pytest.raises(BackendError) as caught:
        backend.observe()
    assert caught.value.status is DoctorStatus.BRIDGE_ERROR
    assert caught.value.reason == "invalid_payload"


def test_fake_backend_still_registered_and_unchanged() -> None:
    backend = create_backend("fake")
    observation = backend.observe()
    assert backend.name == "fake"
    assert observation.player.ref == TileRef("Farm", 64, 15)
    assert observation.save_key == "fake-farm-spring-1"
    assert observation.session_id == "fake-session-1"
    assert observation.seq == 1
