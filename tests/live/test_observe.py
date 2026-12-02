"""T2 实机用例：需要本机游戏、SMAPI、StarDojo 模组和已载入的专用存档。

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

from stardew_agent.backends.stardojo import (
    LiveConfig,
    SocketTransport,
    StarDojoBackend,
    game_process_running,
)
from stardew_agent.cli import main
from stardew_agent.contracts import TileRef

pytestmark = pytest.mark.live


def _config() -> LiveConfig:
    return LiveConfig.from_env()


def _bridge_open(config: LiveConfig) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(config.connect_timeout)
    try:
        return probe.connect_ex((config.host, config.port)) == 0
    finally:
        probe.close()


@pytest.fixture(scope="module")
def live_backend() -> StarDojoBackend:
    config = _config()
    running = game_process_running()
    if running is False:
        pytest.skip("游戏与 SMAPI 进程都没有运行（实机未启动）")
    if not _bridge_open(config):
        pytest.skip(
            f"没有进程监听 127.0.0.1:{config.port}"
            "（SMAPI/StarDojo 模组未加载，或端口与 STARDEW_BRIDGE_PORT 不一致）"
        )
    return StarDojoBackend(config=config, transport=SocketTransport(config))


@pytest.fixture(scope="module")
def ready_observation(live_backend: StarDojoBackend):
    """只有在实机真的就绪时才继续；否则把具体缺口写进跳过原因。"""
    report = live_backend.doctor()
    if not report.ok:
        pytest.skip(
            f"桥在监听但不是可验收的观测：{report.status.value} / {report.message}"
        )
    assert report.observation is not None
    return report.observation


def test_live_doctor_reports_ready_or_explains_gap(
    live_backend: StarDojoBackend,
) -> None:
    report = live_backend.doctor()
    if not report.ok:
        assert report.exit_code == 2
        pytest.skip(
            f"桥在监听但不是可验收的观测：{report.status.value} / {report.message}"
        )
    assert report.save_loaded is True
    assert report.observation is not None
    assert report.observation.player.farmer_id
    assert report.observation.player.ref.map_id
    assert report.observation.game_date
    assert report.observation.game_time is not None


def test_live_observe_returns_real_tiles(
    live_backend: StarDojoBackend, ready_observation
) -> None:
    observation = live_backend.observe()
    assert observation.player.farmer_id == ready_observation.player.farmer_id
    assert observation.player.ref.map_id
    assert observation.game_date
    assert observation.tiles, "实机观测必须至少读到自己周围的地块"
    # 所有格都带当前地图 ID，坐标是游戏内绝对格而不是相对偏移。
    assert all(tile.ref.map_id == observation.map_id for tile in observation.tiles)
    assert any(tile.same_frame for tile in observation.tiles)
    # 上游缺口必须如实呈现：没有存档 ID/会话/采样序号。
    assert observation.save_key is None
    assert observation.session_id is None
    assert observation.seq is None


def test_live_observe_targets_reads_specific_tile(
    live_backend: StarDojoBackend, ready_observation
) -> None:
    player = ready_observation.player.ref
    # 观察半径默认 3；取一个明显在半径外的同图格，必须靠定点补读拿到。
    target = (player.x + 20, player.y + 20)
    with_target = live_backend.observe_at([target])
    tile = with_target.tile(TileRef(player.map_id, target[0], target[1]))
    assert tile is not None
    assert (tile.ref.x, tile.ref.y) == target
    assert tile.same_frame is False, "定点补读属于另一次请求"
    # 同一份 observe_v2 里的近格仍是同帧证据。
    assert any(tile.same_frame for tile in with_target.tiles)


def test_live_capabilities_do_not_claim_write_actions(
    live_backend: StarDojoBackend,
) -> None:
    capabilities = live_backend.capabilities()
    assert capabilities.supports("observe") is True
    # 动作类通道属于 T3；只读阶段不能声明可用。
    for command in ("acquire", "submit", "stop"):
        assert capabilities.supports(command) is False


def test_live_doctor_lists_field_gaps(live_backend: StarDojoBackend) -> None:
    report = live_backend.doctor()
    if not report.ok:
        pytest.skip(f"观测未就绪：{report.status.value}")
    assert report.gaps
    assert any(gap.startswith("session_id:") for gap in report.gaps)
    assert any(gap.startswith("inventory.item_id:") for gap in report.gaps)


def test_live_cli_doctor_exit_code(
    live_backend: StarDojoBackend, capsys: pytest.CaptureFixture[str]
) -> None:
    if os.environ.get("STARDEW_GAME_DIR") is None:
        pytest.skip("未设置 STARDEW_GAME_DIR，CLI 只报告配置缺口")
    code = main(["--backend", "live", "doctor"])
    captured = capsys.readouterr()
    assert '"backend": "live"' in captured.out
    assert code in (0, 2)
    report = live_backend.doctor()
    assert code == report.exit_code
