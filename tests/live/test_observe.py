"""用选定的 SMAPI 只读桥核对真实存档。默认使用 AgentControl。

默认不运行（``pytest`` 的 ``addopts`` 排除 ``live``）。显式运行：

```powershell
$env:STARDEW_GAME_DIR = 'C:\\Program Files (x86)\\Steam\\steamapps\\common\\Stardew Valley'
$env:STARDEW_BRIDGE_PORT = '10783'
uv run --locked pytest -m live tests/live/test_observe.py
```

前置条件不满足时用例跳过，并把具体缺口写进跳过原因；要求“读不到就跳过”
而不是伪报通过。用例只读：不移动角色、不使用工具、不写存档。
"""

from __future__ import annotations

import os
import socket

import pytest

from stardew_agent.backends import AgentControlBackend, StarDojoBackend, create_live_backend
from stardew_agent.backends.stardojo import game_process_running
from stardew_agent.cli import main
from stardew_agent.contracts import DoctorStatus, TileRef

pytestmark = pytest.mark.live

LiveBackend = AgentControlBackend | StarDojoBackend


@pytest.fixture(scope="module")
def live_backend() -> LiveBackend:
    backend = create_live_backend()
    config = backend.config
    if game_process_running() is False:
        pytest.skip("游戏与 SMAPI 进程都没有运行（实机未启动）")
    with socket.socket() as probe:
        probe.settimeout(config.connect_timeout)
        if probe.connect_ex((config.host, config.port)) != 0:
            pytest.skip(f"所选游戏桥尚未监听 {config.host}:{config.port}")
    return backend


@pytest.fixture(scope="module")
def ready_report(live_backend: LiveBackend):
    report = live_backend.doctor()
    if report.status is DoctorStatus.SAVE_NOT_LOADED:
        pytest.skip(report.message)
    assert report.ok, f"{report.status.value} / {report.message}"
    assert report.observation is not None
    return report


def test_live_doctor_reports_ready_or_explains_gap(ready_report) -> None:
    report = ready_report
    assert report.save_loaded is True
    assert report.observation is not None
    assert report.observation.player.farmer_id
    assert report.observation.player.ref.map_id
    assert report.observation.game_date
    assert report.observation.game_time is not None


def test_live_observe_returns_real_tiles(
    live_backend: LiveBackend, ready_report
) -> None:
    observation = live_backend.observe()
    first = ready_report.observation
    assert observation.player.farmer_id == first.player.farmer_id
    assert observation.player.ref.map_id
    assert observation.game_date
    assert observation.tiles, "实机观测必须至少读到自己周围的地块"
    # 所有格都带当前地图 ID，坐标是游戏内绝对格而不是相对偏移。
    assert all(tile.ref.map_id == observation.map_id for tile in observation.tiles)
    assert any(tile.same_frame for tile in observation.tiles)
    if isinstance(live_backend, AgentControlBackend):
        assert observation.save_key and observation.save_key == first.save_key
        assert observation.session_id and observation.session_id == first.session_id
        assert observation.seq > first.seq
    else:
        assert observation.save_key is None and observation.session_id is None and observation.seq is None


def test_live_observe_targets_reads_specific_tile(
    live_backend: LiveBackend, ready_report
) -> None:
    first = ready_report.observation
    player = first.player.ref
    if player.map_id != "Farm":
        pytest.skip("远处地块验收需要站在专用标准农场的室外")
    # 标准农场内坐标。选择在观察半径以外且尚未随整图作物列表返回的格子。
    for x, y in ((45, 25), (65, 25), (15, 45), (45, 55)):
        target = TileRef("Farm", x, y)
        distance = max(abs(x - player.x), abs(y - player.y))
        if distance > live_backend.config.radius and first.tile(target) is None:
            break
    else:
        pytest.skip("当前站位与已知地块未留下可用于定点读取的测试格")
    with_target = live_backend.observe([target])
    tile = with_target.tile(target)
    assert tile is not None
    assert tile.same_frame is isinstance(live_backend, AgentControlBackend)
    assert any(t.same_frame for t in with_target.tiles)


def test_live_capabilities_match_bridge_handshake(live_backend: LiveBackend) -> None:
    live_backend.observe()
    capabilities = live_backend.capabilities()
    assert capabilities.supports("observe")
    supported = isinstance(live_backend, AgentControlBackend) and live_backend.control_supported
    for command in ("submit", "stop", "move_to", "farm_till", "farm_plant", "farm_water"):
        assert capabilities.supports(command) == supported


def test_live_doctor_lists_field_gaps(live_backend: LiveBackend, ready_report) -> None:
    if isinstance(live_backend, AgentControlBackend):
        assert {"session_id", "seq", "save_key"} <= set(ready_report.available_fields)
        assert ready_report.capabilities.bridge_build
    else:
        assert any(gap.startswith("session_id:") for gap in ready_report.gaps)
        assert any(gap.startswith("inventory.item_id:") for gap in ready_report.gaps)


def test_live_cli_doctor_exit_code(
    live_backend: LiveBackend, capsys: pytest.CaptureFixture[str]
) -> None:
    if os.environ.get("STARDEW_GAME_DIR") is None:
        pytest.skip("未设置 STARDEW_GAME_DIR，CLI 只报告配置缺口")
    code = main(["--backend", "live", "doctor"])
    captured = capsys.readouterr()
    assert '"backend": "live"' in captured.out
    assert code in (0, 2)
    report = live_backend.doctor()
    assert code == report.exit_code
