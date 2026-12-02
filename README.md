# 星露谷物语 AI 助手

目标是让玩家用中文给当前农夫下达任务。Agent 观察游戏、选择技能、操作角色，再用实际发生的变化核对结果。模型可在云端或本机运行，玩家可以随时接回角色。

**当前阶段为规划。** 第一项可玩体验是“在农舍门口种三株防风草，浇好水，告诉我还剩多少种子”。先让固定脚本种成一格，再让两种真实模型分别完成三格。首个开发任务是 T1，离线即可进行。

| 从哪里开始 | 内容 |
| --- | --- |
| [AI 开发手册](AGENTS.md) | 新会话的阅读顺序、开发约定、Git 操作、验证和交接 |
| [总体设计与完整能力路线图](docs/superpowers/specs/2026-12-02-agent-design.md) | 产品范围、模块边界、动作契约、游戏能力覆盖和各阶段验收 |
| [首个可玩版本实施计划](docs/superpowers/plans/2026-12-02-first-playable.md) | 从空仓库开始的五个任务、预期文件、命令和通过条件 |

首版面向 Windows Steam 单人存档，采用 Python 运行器和 SMAPI 游戏适配器。优先验证 StarDojo，借鉴 stardew-anima 将玩家意图封装成游戏技能的做法。[stardew-anima](https://github.com/Oldcircle/stardew-anima) · [StarDojo](https://github.com/StarDojo2025/stardojo)
