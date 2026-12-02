"""游戏后端注册表。

T1 只有确定性的 ``fake``；T2 接入只读的 ``live``。命令行、技能和测试都按这里
的名字取后端，避免在入口重复拼装。
"""

from __future__ import annotations

from collections.abc import Callable

from ..contracts import GameBackend
from .fake import FakeBackend
from .stardojo import LiveConfig, StarDojoBackend

BACKENDS: dict[str, Callable[[], GameBackend]] = {
    "fake": FakeBackend,
    "live": lambda: StarDojoBackend(config=LiveConfig.from_env()),
}


def create_backend(name: str) -> GameBackend:
    """按名字创建后端；未知名字抛 ``KeyError`` 并带上可用列表。"""
    try:
        factory = BACKENDS[name]
    except KeyError:
        available = "、".join(sorted(BACKENDS))
        raise KeyError(f"未知后端 {name!r}，可用后端：{available}") from None
    return factory()


def create_live_backend(config: LiveConfig | None = None) -> StarDojoBackend:
    """用显式配置创建真实后端；命令行从环境变量构造配置。"""
    return StarDojoBackend(config=config if config is not None else LiveConfig())


__all__ = [
    "BACKENDS",
    "FakeBackend",
    "LiveConfig",
    "StarDojoBackend",
    "create_backend",
    "create_live_backend",
]
