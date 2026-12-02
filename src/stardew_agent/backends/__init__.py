"""游戏后端注册表。AgentControl 和 fake 提供写入，StarDojo 提供观测。"""

from __future__ import annotations

import os
from collections.abc import Callable

from ..contracts import GameBackend
from .agentcontrol import BRIDGE_ENV, AgentControlBackend, AgentControlConfig
from .fake import FakeBackend
from .stardojo import LiveConfig, StarDojoBackend

BRIDGES = ("agentcontrol", "stardojo")
DEFAULT_BRIDGE = "agentcontrol"


def create_live_backend(
    config: AgentControlConfig | LiveConfig | None = None,
    bridge: str | None = None,
) -> AgentControlBackend | StarDojoBackend:
    """显式配置或桥名优先，其次读取 STARDEW_BRIDGE，默认使用 AgentControl。"""
    if config is None:
        selected = bridge if bridge is not None else os.environ.get(BRIDGE_ENV) or DEFAULT_BRIDGE
        if selected == "agentcontrol":
            config = AgentControlConfig.from_env()
        elif selected == "stardojo":
            config = LiveConfig.from_env()
        else:
            raise ValueError(f"未知游戏桥 {selected!r}，可用桥为 {'、'.join(BRIDGES)}")

    if isinstance(config, AgentControlConfig) and bridge in (None, "agentcontrol"):
        return AgentControlBackend(config=config)
    if isinstance(config, LiveConfig) and bridge in (None, "stardojo"):
        return StarDojoBackend(config=config)
    raise ValueError(f"{type(config).__name__} 与所选游戏桥 {bridge!r} 不匹配")


BACKENDS: dict[str, Callable[[], GameBackend]] = {
    "fake": FakeBackend,
    "live": create_live_backend,
}


def create_backend(name: str, *, bridge: str | None = None) -> GameBackend:
    """按名字创建后端；未知名字抛 ``KeyError`` 并带上可用列表。"""
    if name == "live" and bridge is not None:
        return create_live_backend(bridge=bridge)
    try:
        factory = BACKENDS[name]
    except KeyError:
        available = "、".join(sorted(BACKENDS))
        raise KeyError(f"未知后端 {name!r}，可用后端：{available}") from None
    return factory()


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
