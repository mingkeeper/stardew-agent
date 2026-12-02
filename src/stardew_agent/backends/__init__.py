"""游戏后端注册表。

T1 只有确定性的 ``fake``；T2 接入只读的 ``live``。``live`` 后面有两种只读桥：

* ``agentcontrol``（默认）：仓库内 ``mods/AgentControl`` 的一次更新单帧采样桥，
  带会话、序号、存档标识与稳定物品 ID。
* ``stardojo``：上游 StarDojo 模组，字段与同帧保证不足，保留用于对照与回归。

两者都只实现 ``observe``。命令行、技能和测试按这里的名字取后端，避免在入口
重复拼装。
"""

from __future__ import annotations

from collections.abc import Callable

from ..contracts import GameBackend
from .agentcontrol import AgentControlBackend, AgentControlConfig
from .fake import FakeBackend
from .stardojo import LiveConfig, StarDojoBackend

BACKENDS: dict[str, Callable[[], GameBackend]] = {
    "fake": FakeBackend,
    "live": lambda: AgentControlBackend(config=AgentControlConfig.from_env()),
}

BRIDGES = ("agentcontrol", "stardojo")
DEFAULT_BRIDGE = "agentcontrol"


def create_backend(name: str) -> GameBackend:
    """按名字创建后端；未知名字抛 ``KeyError`` 并带上可用列表。"""
    try:
        factory = BACKENDS[name]
    except KeyError:
        available = "、".join(sorted(BACKENDS))
        raise KeyError(f"未知后端 {name!r}，可用后端：{available}") from None
    return factory()


def create_live_backend(
    config: object | None = None, bridge: str = DEFAULT_BRIDGE
) -> AgentControlBackend | StarDojoBackend:
    """用显式配置创建真实只读后端；``bridge`` 选择具体协议实现。"""
    if bridge == "agentcontrol":
        resolved = config if isinstance(config, AgentControlConfig) else AgentControlConfig.from_env()
        return AgentControlBackend(config=resolved)
    if bridge == "stardojo":
        resolved_live = config if isinstance(config, LiveConfig) else LiveConfig.from_env()
        return StarDojoBackend(config=resolved_live)
    raise ValueError(f"未知只读桥 {bridge!r}，可用：{'、'.join(BRIDGES)}")


__all__ = [
    "BACKENDS",
    "BRIDGES",
    "DEFAULT_BRIDGE",
    "AgentControlBackend",
    "AgentControlConfig",
    "FakeBackend",
    "LiveConfig",
    "StarDojoBackend",
    "create_backend",
    "create_live_backend",
]
