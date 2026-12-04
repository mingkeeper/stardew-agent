"""T2：AgentControl 只读桥后端的协议、同帧语义与失败分类。

传输替身喂入按桥源码（``mods/AgentControl``）形状构造的响应，并用一个真实回环
TCP 假桥覆盖分帧、断线与写入拒绝。所有用例只读：不启动游戏。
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

from stardew_agent.backends.agentcontrol import (
    BUILD_PATTERN,
    PROTOCOL_NOTES,
    PROTOCOL_SCHEMA,
    AgentControlBackend,
    AgentControlConfig,
    AgentControlTransport,
    SocketTransport,
    field_report,
    observation_ready,
)
from stardew_agent.cli import main
from stardew_agent.contracts import BackendError, DoctorStatus, TileRef


class RecordingTransport(AgentControlTransport):
    """记录请求 JSON 并按顺序返回预置响应；不打开 socket。"""

    def __init__(self, responses: Sequence[Any]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(dict(payload))
        if not self.responses:
            raise AssertionError("没有更多预置响应")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _tile(
    x: int,
    y: int,
    *,
    kind: str = "unknown",
    tillable: bool | None = True,
    walkable: bool | None = True,
    watered: bool | None = None,
    crop: dict[str, Any] | None = None,
    source: str = "radius",
    map_id: str = "Farm",
) -> dict[str, Any]:
    return {
        "map_id": map_id,
        "x": x,
        "y": y,
        "source": source,
        "in_bounds": True,
        "kind": kind,
        "tillable": tillable,
        "walkable": walkable,
        "watered": watered,
        "has_hoe_dirt": kind == "soil",
        "crop": crop,
        "objects": [],
        "building": False,
        "large_terrain": False,
        "terrain_type": None,
    }


def _response(
    *,
    session_id: str | None = "sess-1",
    seq: int | None = 7,
    save_key: str | None = "123456",
    bridge: str | None = "AgentControl 0.1.0",
    farmer: str | None = "Tester",
    map_id: str = "Farm",
    x: int = 64,
    y: int = 15,
    day: int | None = 3,
    season: str = "spring",
    year: int = 1,
    time: int | None = 610,
    inventory: list[dict[str, Any]] | None = None,
    tiles: list[dict[str, Any]] | None = None,
    menu: str | None = None,
    schema: int | None = PROTOCOL_SCHEMA,
) -> dict[str, Any]:
    if inventory is None:
        inventory = [
            {"slot": 0, "item_id": "(T)Hoe", "name": "Hoe", "quantity": 1},
            {"slot": 1, "item_id": "(T)WateringCan", "name": "Watering Can", "quantity": 1},
            {"slot": 2, "item_id": "(O)472", "name": "Parsnip Seeds", "quantity": 15},
        ]
    if tiles is None:
        tiles = [
            _tile(64, 16, kind="grass", tillable=True, walkable=True),
            _tile(
                64,
                17,
                kind="soil",
                tillable=False,
                walkable=True,
                watered=False,
                crop={"seed_id": "472", "harvest_id": "24", "growth_stage": 0},
            ),
            _tile(65, 16, kind="obstacle", tillable=False, walkable=False),
            _tile(66, 16, kind="water", tillable=None, walkable=False),
        ]
    return {
        "schema": schema,
        "op": "observe",
        "ok": True,
        "bridge": bridge,
        "session_id": session_id,
        "seq": seq,
        "save_key": save_key,
        "sampled_utc": "2026-12-02T05:00:00.0000000Z",
        "world_ready": True,
        "player": {
            "farmer_id": farmer,
            "unique_multiplayer_id": "987654321",
            "map_id": map_id,
            "location_name": map_id,
            "x": x,
            "y": y,
            "pixel_x": x * 64,
            "pixel_y": y * 64,
            "facing": "down",
            "energy": 270.5,
            "max_energy": 270.0,
            "current_tool_slot": 0,
        },
        "game_date": None
        if day is None
        else {"season": season, "day": day, "year": year, "text": f"{season} {day}, Year {year}"},
        "game_time": time,
        "menu": menu,
        "inventory": inventory,
        "tiles": tiles,
    }


def _backend(responses: Sequence[Any], *, process_names: Sequence[str] = ("StardewModdingAPI.exe",)) -> tuple[AgentControlBackend, RecordingTransport]:
    transport = RecordingTransport(responses)
    backend = AgentControlBackend(
        config=AgentControlConfig(port=10783),
        transport=transport,
        process_probe=lambda: process_names,
    )
    return backend, transport


@pytest.fixture()
def game_dir() -> Iterator[Path]:
    """在仓库忽略目录里建一个带 deps.json 的游戏目录，避免依赖系统临时目录。"""
    root = Path.cwd() / ".local" / "pytest-work" / uuid.uuid4().hex
    root.mkdir(parents=True)
    (root / "Stardew Valley.deps.json").write_text(
        json.dumps(
            {"targets": {".NETCoreApp,Version=v6.0/win-x64": {"Stardew Valley/1.6.15.24356": {}}}}
        ),
        encoding="utf-8",
    )
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# 同帧语义与稳定字段


def test_observe_reads_tiles_inventory_and_player_from_one_sample() -> None:
    backend, transport = _backend([_response()])
    observation = backend.observe()

    assert transport.requests == [{"op": "observe", "radius": 3}]
    assert observation.save_key == "123456"
    assert observation.session_id == "sess-1"
    assert observation.seq == 7
    assert observation.player.farmer_id == "Tester"
    assert observation.player.ref == TileRef("Farm", 64, 15)
    assert observation.player.energy == pytest.approx(270.5)
    assert observation.game_date == "Spring 3, Year 1"
    assert observation.game_time == 610
    assert all(tile.same_frame is True for tile in observation.tiles)


def test_inventory_uses_stable_qualified_ids_and_keeps_same_name_items() -> None:
    inventory = [
        {"slot": 0, "item_id": "(O)472", "name": "Parsnip Seeds", "quantity": 15},
        {"slot": 1, "item_id": "(O)473", "name": "Parsnip Seeds", "quantity": 2},
        {"slot": 2, "item_id": "(T)Hoe", "name": "Hoe", "quantity": 1},
    ]
    backend, _ = _backend([_response(inventory=inventory)])
    observation = backend.observe()

    seeds = [item for item in observation.inventory.items if item.name == "Parsnip Seeds"]
    assert {(item.item_id, item.slot) for item in seeds} == {("(O)472", 0), ("(O)473", 1)}
    assert observation.inventory.quantity_of("(O)472") == 15
    assert observation.inventory.quantity_of("(O)999") == 0


def test_tile_fields_distinguish_false_null_and_zero() -> None:
    tiles = [
        _tile(10, 10, kind="soil", tillable=False, walkable=True, watered=False),
        _tile(11, 10, kind="unknown", tillable=None, walkable=None, watered=None),
        _tile(12, 10, kind="water", tillable=None, walkable=False, watered=None),
    ]
    backend, _ = _backend([_response(tiles=tiles)])
    observation = backend.observe()

    dry = observation.tile(TileRef("Farm", 10, 10))
    unknown = observation.tile(TileRef("Farm", 11, 10))
    water = observation.tile(TileRef("Farm", 12, 10))
    assert dry is not None and dry.watered is False and dry.watered is not None
    assert dry.tillable is False
    assert unknown is not None and unknown.watered is None and unknown.tillable is None
    assert water is not None and water.kind.value == "water" and water.walkable is False


def test_crop_uses_seed_id_and_growth_stage() -> None:
    backend, _ = _backend([_response()])
    observation = backend.observe()

    tile = observation.tile(TileRef("Farm", 64, 17))
    assert tile is not None and tile.crop is not None
    assert tile.crop.crop_id == "472"
    assert tile.crop.growth_stage == 0
    assert tile.crop.name is None, "桥没有返回作物名称，适配器不能补"
    assert tile.watered is False


def test_targets_are_sampled_in_the_same_request() -> None:
    far = _tile(90, 40, kind="soil", tillable=False, walkable=True, watered=True, source="target")
    backend, transport = _backend([_response(tiles=[*_response()["tiles"], far])])
    observation = backend.observe([TileRef("Farm", 90, 40)])

    assert transport.requests == [
        {"op": "observe", "radius": 3, "targets": [[90, 40]]},
    ], "目标必须随同一次采样下发，不能补读"
    tile = observation.tile(TileRef("Farm", 90, 40))
    assert tile is not None and tile.same_frame is True
    assert tile.watered is True


def test_target_absent_from_response_is_an_error_not_an_empty_tile() -> None:
    backend, _ = _backend([_response()])
    with pytest.raises(BackendError) as caught:
        backend.observe([TileRef("Farm", 90, 40)])
    assert caught.value.status is DoctorStatus.OBSERVATION_INCOMPLETE
    assert caught.value.reason == "missing_target_tile"


def test_foreign_map_target_is_rejected_before_reading() -> None:
    backend, transport = _backend([_response()])
    with pytest.raises(ValueError):
        backend.observe([TileRef("Town", 10, 10)])
    # 请求已经发出，但拒绝发生在目标校验；不能把它当成地图内的格。
    assert transport.requests == [{"op": "observe", "radius": 3, "targets": [[10, 10]]}]


def test_observe_at_matches_cli_target_semantics() -> None:
    far = _tile(90, 40, source="target")
    backend, transport = _backend([_response(tiles=[*_response()["tiles"], far])])
    observation = backend.observe_at([(90, 40)])

    assert transport.requests == [{"op": "observe", "radius": 3, "targets": [[90, 40]]}]
    assert observation.tile(TileRef("Farm", 90, 40)) is not None


# ---------------------------------------------------------------------------
# 失败分类


def test_bridge_error_classes_map_to_doctor_status() -> None:
    cases = {
        "save_not_loaded": DoctorStatus.SAVE_NOT_LOADED,
        "invalid_request": DoctorStatus.CONFIG_INVALID,
        "unsupported_op": DoctorStatus.CONFIG_INVALID,
        "sample_timeout": DoctorStatus.BRIDGE_ERROR,
        "sample_error": DoctorStatus.BRIDGE_ERROR,
        "bridge_error": DoctorStatus.BRIDGE_ERROR,
    }
    for reason, status in cases.items():
        backend, _ = _backend(
            [{"schema": PROTOCOL_SCHEMA, "ok": False, "error": reason, "message": "x"}]
        )
        with pytest.raises(BackendError) as caught:
            backend.observe()
        assert caught.value.status is status, reason


def test_protocol_schema_mismatch_is_a_bridge_error() -> None:
    backend, _ = _backend([_response(schema=99)])
    with pytest.raises(BackendError) as caught:
        backend.observe()
    assert caught.value.reason == "protocol_mismatch"


def test_missing_player_is_not_reported_as_ready() -> None:
    payload = _response()
    payload["player"] = {"map_id": "Farm"}  # 缺坐标
    backend, _ = _backend([payload])
    with pytest.raises(BackendError) as caught:
        backend.observe()
    assert caught.value.reason == "missing_player"


def test_doctor_ready_with_all_prerequisites(game_dir: Path) -> None:
    backend, _ = _backend([_response()])
    backend.config = AgentControlConfig(game_dir=str(game_dir))
    report = backend.doctor()

    assert report.ok is True
    assert report.exit_code == 0
    assert report.status is DoctorStatus.READY
    assert report.save_loaded is True
    assert report.bridge_connected is True
    assert report.capabilities.bridge_build == "AgentControl 0.1.0"
    assert "session_id" in report.available_fields
    assert "seq" in report.available_fields
    assert "tiles.watered" in report.available_fields
    assert "tiles.tillable" in report.available_fields
    assert "save_key" in report.available_fields
    assert report.observation is not None
    assert observation_ready(report.observation)


def test_doctor_reports_process_not_running_without_connecting() -> None:
    backend, transport = _backend([_response()], process_names=("explorer.exe",))
    report = backend.doctor()

    assert report.status is DoctorStatus.PROCESS_NOT_RUNNING
    assert report.exit_code == 2
    assert report.bridge_connected is False
    assert transport.requests == []


def test_doctor_reports_bridge_unavailable() -> None:
    backend, _ = _backend(
        [BackendError(DoctorStatus.BRIDGE_UNAVAILABLE, "connect_refused", "拒绝连接")]
    )
    report = backend.doctor()
    assert report.status is DoctorStatus.BRIDGE_UNAVAILABLE
    assert report.exit_code == 2
    assert report.bridge_connected is False
    assert report.save_loaded is None


def test_doctor_reports_save_not_loaded_separately() -> None:
    backend, _ = _backend(
        [{"schema": PROTOCOL_SCHEMA, "ok": False, "error": "save_not_loaded", "message": "标题画面"}]
    )
    report = backend.doctor()
    assert report.status is DoctorStatus.SAVE_NOT_LOADED
    assert report.bridge_connected is True
    assert report.save_loaded is False
    assert report.exit_code == 2


def test_doctor_reports_incomplete_observation_for_missing_date() -> None:
    backend, _ = _backend([_response(day=None)])
    report = backend.doctor()
    assert report.status is DoctorStatus.OBSERVATION_INCOMPLETE
    assert report.save_loaded is False
    assert report.exit_code == 2
    assert any(gap.startswith("game_date:") for gap in report.gaps)


def test_doctor_flags_unknown_bridge_build() -> None:
    backend, _ = _backend([_response(bridge="SomethingElse 9.9.9")])
    report = backend.doctor()
    assert report.ok is True
    assert any("未识别的构建标识" in gap for gap in report.gaps)


def test_protocol_notes_state_read_only_scope() -> None:
    assert any("只读" in note or "read_only" in note for note in PROTOCOL_NOTES)
    assert BUILD_PATTERN.match("AgentControl 0.1.0") is not None
    assert BUILD_PATTERN.match("AgentControl nightly") is None


# ---------------------------------------------------------------------------
# 配置与 CLI


def test_config_from_env() -> None:
    config = AgentControlConfig.from_env(
        {
            "STARDEW_GAME_DIR": r"C:\Games\Stardew",
            "STARDEW_BRIDGE_PORT": "10800",
            "STARDEW_BRIDGE_RADIUS": "4",
        }
    )
    assert config.port == 10800
    assert config.radius == 4
    assert config.game_dir == r"C:\Games\Stardew"
    assert config.host == "127.0.0.1"


@pytest.mark.parametrize(
    "environ",
    [
        {"STARDEW_BRIDGE_PORT": "not-a-port"},
        {"STARDEW_BRIDGE_RADIUS": "0"},
        {"STARDEW_BRIDGE_RADIUS": "99"},
    ],
)
def test_config_rejects_bad_environment(environ: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        AgentControlConfig.from_env(environ)


def test_config_rejects_non_loopback_host() -> None:
    with pytest.raises(ValueError):
        AgentControlConfig(host="0.0.0.0")


def _run_cli(capsys: pytest.CaptureFixture[str], args: Sequence[str]) -> tuple[int, dict[str, Any]]:
    code = main(list(args))
    captured = capsys.readouterr()
    return code, json.loads(captured.out)


def test_cli_live_observe_exit_zero_and_marks_backend(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    backend, transport = _backend([_response()])
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(capsys, ["--backend", "live", "observe"])

    assert code == 0
    assert payload["ok"] is True
    assert payload["backend"] == "live"
    assert payload["observation"]["session_id"] == "sess-1"
    assert payload["observation"]["seq"] == 7
    assert payload["observation"]["player"]["farmer_id"] == "Tester"
    assert payload["capabilities"]["commands"]["observe"] == "available"
    assert payload["capabilities"]["commands"]["submit"] == "missing"
    assert transport.requests == [{"op": "observe", "radius": 3}]


def test_cli_live_observe_targets_uses_single_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    far = _tile(90, 40, source="target", watered=True, kind="soil", tillable=False)
    backend, transport = _backend([_response(tiles=[*_response()["tiles"], far])])
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(
        capsys, ["--backend", "live", "observe", "--target", "90,40"]
    )

    assert code == 0
    tiles = {(tile["x"], tile["y"]): tile for tile in payload["observation"]["tiles"]}
    assert tiles[(90, 40)]["same_frame"] is True
    assert tiles[(90, 40)]["watered"] is True
    assert transport.requests == [{"op": "observe", "radius": 3, "targets": [[90, 40]]}]


def test_cli_live_observe_exit_two_on_save_not_loaded(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    backend, _ = _backend(
        [{"schema": PROTOCOL_SCHEMA, "ok": False, "error": "save_not_loaded", "message": "标题"}]
    )
    monkeypatch.setattr(
        "stardew_agent.cli.create_live_backend", lambda *, bridge=None: backend
    )

    code, payload = _run_cli(capsys, ["--backend", "live", "observe"])

    assert code == 2
    assert payload["status"] == "save_not_loaded"


# ---------------------------------------------------------------------------
# 真实回环 TCP：分帧、断线、拒绝写入


class FakeBridge:
    """最小假桥：按行返回脚本化响应，并记录收到的请求。"""

    def __init__(self, handler) -> None:
        self.handler = handler
        self.requests: list[dict[str, Any]] = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        with self.sock:
            while True:
                try:
                    connection, _ = self.sock.accept()
                except OSError:
                    return
                with connection:
                    pending = b""
                    while True:
                        try:
                            data = connection.recv(4096)
                        except OSError:
                            break
                        if not data:
                            break
                        pending += data
                        while b"\n" in pending:
                            line, _, pending = pending.partition(b"\n")
                            request = json.loads(line)
                            self.requests.append(request)
                            reply = self.handler(request)
                            if reply is None:
                                connection.close()
                                return
                            connection.sendall(json.dumps(reply).encode() + b"\n")

    def close(self) -> None:
        self.sock.close()
        self.thread.join(timeout=2)


@pytest.fixture()
def bridge_factory() -> Iterator[Any]:
    created: list[FakeBridge] = []

    def make(handler) -> FakeBridge:
        bridge = FakeBridge(handler)
        created.append(bridge)
        return bridge

    try:
        yield make
    finally:
        for bridge in created:
            bridge.close()


def test_socket_transport_round_trip_over_loopback(bridge_factory) -> None:
    bridge = bridge_factory(lambda request: _response(seq=request["radius"]))
    transport = SocketTransport(AgentControlConfig(port=bridge.port, read_timeout=2.0))

    response = transport.request({"op": "observe", "radius": 5})

    assert response["seq"] == 5
    assert bridge.requests == [{"op": "observe", "radius": 5}]


def test_socket_transport_reports_refused_connection() -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    transport = SocketTransport(AgentControlConfig(port=port, connect_timeout=0.5))
    with pytest.raises(BackendError) as caught:
        transport.request({"op": "observe"})
    assert caught.value.status is DoctorStatus.BRIDGE_UNAVAILABLE


def test_socket_transport_reports_disconnect_without_newline(bridge_factory) -> None:
    bridge = bridge_factory(lambda request: None)
    transport = SocketTransport(AgentControlConfig(port=bridge.port, read_timeout=2.0))

    with pytest.raises(BackendError) as caught:
        transport.request({"op": "observe"})
    assert caught.value.reason == "disconnected"
    assert caught.value.status is DoctorStatus.BRIDGE_ERROR


def test_socket_transport_reports_invalid_json(bridge_factory) -> None:
    bridge = bridge_factory(lambda request: None)
    transport = SocketTransport(AgentControlConfig(port=bridge.port, read_timeout=2.0))

    # 直接发一行非 JSON 响应：用假桥的 handler 无法表达，改用原始 socket。
    bridge.close()
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw.bind(("127.0.0.1", 0))
    raw.listen(1)
    port = raw.getsockname()[1]

    def serve() -> None:
        with raw:
            connection, _ = raw.accept()
            with connection:
                connection.recv(4096)
                connection.sendall(b"not json\n")

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        with pytest.raises(BackendError) as caught:
            SocketTransport(AgentControlConfig(port=port, read_timeout=2.0)).request({"op": "observe"})
        assert caught.value.reason == "invalid_payload"
    finally:
        thread.join(timeout=5)
        raw.close()


def test_bridge_rejects_write_operations_at_protocol_level(bridge_factory) -> None:
    """写入类请求只会得到 unsupported_op；桥端不会进入游戏线程。"""

    def handler(request: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema": PROTOCOL_SCHEMA,
            "op": request.get("op"),
            "ok": False,
            "error": "unsupported_op",
            "message": "本桥只接受 observe",
        }

    bridge = bridge_factory(handler)
    transport = SocketTransport(AgentControlConfig(port=bridge.port, read_timeout=2.0))
    response = transport.request({"op": "submit", "command": "move"})

    assert response["ok"] is False
    assert response["error"] == "unsupported_op"
    # 声称可用 observe 的后端收到拒绝也不能把失败当成快照。
    backend = AgentControlBackend(
        config=AgentControlConfig(port=bridge.port),
        transport=transport,
        process_probe=lambda: ("StardewModdingAPI.exe",),
    )
    with pytest.raises(BackendError) as caught:
        backend.observe()
    assert caught.value.status is DoctorStatus.CONFIG_INVALID
    assert caught.value.reason == "unsupported_op"
    assert bridge.requests == [
        {"op": "submit", "command": "move"},
        {"op": "observe", "radius": 3},
    ]


def test_field_report_lists_gaps_without_inventing_fields() -> None:
    backend, _ = _backend([_response(menu=None, tiles=[_tile(1, 1, kind="unknown", tillable=None, walkable=None)])])
    observation = backend.observe()
    available, missing, gaps = field_report(observation)

    assert "tiles" in available
    assert "menu" in missing
    assert "tiles.watered" in missing
    assert any(gap.startswith("tiles.watered:") for gap in gaps)


def test_p1_target_fields_and_seed_stack_totals():
    from stardew_agent.backends.agentcontrol import _parse_tile
    from stardew_agent.contracts import Inventory, InventoryItem

    target = {"map_id": "Farm", "x": 45, "y": 25}
    for fields, expected in [
        ({"in_bounds": True, "has_hoe_dirt": False}, (True, False, None)),
        ({"in_bounds": True, "has_hoe_dirt": True, "watered": False}, (True, True, False)),
        ({"in_bounds": True, "has_hoe_dirt": True, "watered": True}, (True, True, True)),
        ({"in_bounds": False}, (False, None, None)),
        ({}, (None, None, None)),
    ]:
        tile = _parse_tile({**target, **fields}).to_dict()
        assert (tile["in_bounds"], tile["has_hoe_dirt"], tile["watered"]) == expected

    stacks = (
        InventoryItem("472", "Parsnip Seeds", 3, 0),
        InventoryItem("(O)472", "Parsnip Seeds", 12, 1),
        InventoryItem("(BC)472", "Other Item", 7, 2),
    )
    assert Inventory(stacks).quantity_of("(O)472") == 15
    assert Inventory(stacks).quantity_of("472", object_item=True) == 15
    assert Inventory(stacks).quantity_of("472") == 3
    assert Inventory((*stacks, InventoryItem("(O)472", "Unknown", None))).quantity_of("(O)472") is None


def test_p4_observation_preserves_native_ids_and_does_not_advertise_them_on_old_bridge():
    common = {**_response(), "action_protocol": 1}
    destination = {"map_id": "SeedShop", "x": 6, "y": 29}
    doorway = {"map_id": "Town", "x": 43, "y": 56}
    native_exit = {"id": "exit:43:56", "target": doorway, "destination": destination, "available": False}
    menu = {"id": "native-page-2", "kind": "dialogue", "object_id": "npc:Pierre",
            "options": [{"id": "response:0", "available": False}]}
    transport = RecordingTransport([
        {**common, "extra_actions": ["travel_to", "menu_choose"], "exits": [native_exit], "menu_state": menu},
        common,
    ])
    backend = AgentControlBackend(transport=transport)
    observed = backend.observe()
    assert observed.exits == (native_exit,)
    assert observed.menu_state == menu
    assert backend.capabilities().supports("travel_to")
    assert not backend.capabilities().supports("menu_close")

    assert backend.observe().exits is None
    assert backend.capabilities().supports("move_to")
    assert not backend.capabilities().supports("travel_to")


def test_p5_observes_distinct_quality_stacks_and_wallet_without_guessing():
    common = _response(inventory=[
        {"slot": 0, "item_id": "(O)24", "name": "Parsnip", "quantity": 2, "quality": 0, "max_stack": 999},
        {"slot": 3, "item_id": "(O)24", "name": "Parsnip", "quantity": 4, "quality": 2, "max_stack": 999},
    ])
    shop = {"id": "store-1", "kind": "shop", "shop": {"currency": 0, "balance": 500, "entries": [
        {"id": "offer:0", "item_id": "(O)472", "price": 20, "stock": 5},
    ]}}
    backend = AgentControlBackend(transport=RecordingTransport([
        {**common, "inventory_capacity": 12, "wallet": 500,
         "equipment": {"hat": None, "boots": {"item_id": "(B)504"}}, "menu_state": shop},
        common,
    ]))
    observed = backend.observe()
    assert observed.inventory.capacity == 12
    assert observed.inventory.quantity_of("(O)24", quality=2) == 4
    assert observed.inventory.quantity_of("(O)24") == 6
    assert observed.inventory.items[1].max_stack == 999
    assert observed.inventory.equipment["boots"]["item_id"] == "(B)504"
    assert observed.wallet == 500
    assert observed.menu_state == shop
    assert backend.observe().wallet is None


def test_multiplayer_capabilities_follow_the_bridge_action_list():
    common = {**_response(), "action_protocol": 1}
    transport = RecordingTransport([
        {**common, "allowed_actions": ["move_to", "stop", "travel_to", "fish_once"]},
        common,
    ])
    backend = AgentControlBackend(transport=transport)
    backend.observe()
    for action in ("submit", "move_to", "stop", "travel_to", "fish_once"):
        assert backend.capabilities().supports(action)
    for action in ("farm_till", "farm_sleep", "crab_pot_place"):
        assert not backend.capabilities().supports(action)

    backend.observe()
    assert backend.capabilities().supports("farm_till")
    assert not backend.capabilities().supports("fish_once")
