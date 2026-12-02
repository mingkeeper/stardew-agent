"""游戏后端注册表。

T1 只有确定性的 ``fake``；T2 再接入 ``live``。命令行、技能和测试都按这里的
名字取后端，避免在入口重复拼装。
"""

from __future__ import annotations

from collections.abc import Callable

from ..contracts import GameBackend
from .fake import FakeBackend

BACKENDS: dict[str, Callable[[], GameBackend]] = {
    "fake": FakeBackend,
}


def create_backend(name: str) -> GameBackend:
    """按名字创建后端；未知名字抛 ``KeyError`` 并带上可用列表。"""
    try:
        factory = BACKENDS[name]
    except KeyError:
        available = "、".join(sorted(BACKENDS))
        raise KeyError(f"未知后端 {name!r}，可用后端：{available}") from None
    return factory()


__all__ = ["BACKENDS", "FakeBackend", "create_backend"]
