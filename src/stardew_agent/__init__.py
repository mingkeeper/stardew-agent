"""星露谷物语 AI 助手的 Python 包。

第一项可交付行为是离线观测：``stardew-agent --backend fake observe`` 输出一份
可重复、可被测试解析的农场快照，并明确区分“干地”和“水分未知”。
"""

from __future__ import annotations

__version__ = "0.1.0"

SCHEMA_VERSION = 1

__all__ = ["SCHEMA_VERSION", "__version__"]
