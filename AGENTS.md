# AI 开发手册

本仓库开发一个能接管《星露谷物语》当前农夫的 Agent。玩家提供中文目标，模型选择技能，本地程序驱动角色，成功由游戏状态证明。这份手册供每次进入仓库的开发 AI 使用。

## 开始一个会话

1. 在仓库根目录查看 Git 状态、当前分支和最近提交，读清已有改动。相邻的 `stardew-anima-dev`、`stardew-anima-main` 是参考材料，本项目的文件、分支和提交均位于 `stardew-agent`。
2. 打开[总体设计与能力路线图](docs/superpowers/specs/2026-12-02-agent-design.md)，确认任务所属里程碑，再读[首版实施计划](docs/superpowers/plans/2026-12-02-first-playable.md)中对应任务。以用户当前目标、仓库实际代码和最近一次验证记录确定起点。初始文档提交后的第一项是 T1。
3. 用一句话明确本次要交付的玩家行为、涉及的接口和可观察的通过条件。按已有任务推进，遇到文档与实机不一致时保留复现，修正对应适配器或约定，并更新受影响的文档。

```powershell
git rev-parse --show-toplevel
git status --short --branch
git log -5 --oneline --decorate
git diff --stat
git diff --cached --stat
```

## 代码放在哪里

下表是目标结构。随任务创建需要的文件。契约放在 `src/stardew_agent/contracts.py`，产品 Python 包为 `stardew_agent`。

| 变更 | 所属位置 | 检查点 |
| --- | --- | --- |
| 模型供应商、工具调用或纯文本 JSON | `src/stardew_agent/providers/` | 输入统一上下文，输出 `Decision`，覆盖超时、非法参数、未知技能 |
| 目标解析、动作调度、任务记录、结果核验 | `src/stardew_agent/runtime/` | 目标验收器独立检查结果，日志可定位到一次决策和一次写入 |
| 玩法技能 | `src/stardew_agent/skills/` | 稳定技能名、参数 Schema、前置条件、动作后态、失败原因 |
| 读游戏、坐标转换、发送输入 | `src/stardew_agent/backends/` | 真实和假后端遵守同一接口，上游协议和版本差异在此处理 |
| 游戏内必须逐帧运行的代码 | `mods/AgentControl/`（按需） | 游戏线程只做短时采样与控制，热键接管在游戏内生效 |
| 游戏资料与中文名称 | `src/stardew_agent/knowledge/` | 记录稳定 ID、来源和版本，当天状态取自当前观测 |
| 对人或其他 Agent 的入口 | `src/stardew_agent/cli.py`、后续 `mcp_server.py` | 两个入口复用同一技能目录、控制权和执行器 |
| 验证样例 | `tests/`、`tests/fixtures/`、`tests/live/` | 合成或脱敏样例可入库，带状态变化的实测从专用存档开始 |

游戏适配器处理上游动作，技能描述玩家意图，运行器控制执行顺序。模型供应商依赖只出现在模型适配器。命令行和 MCP 只做输入输出映射。一次写游戏的调用必须能追踪到执行器及它持有的控制权。

## 增加一个技能

以 `farm_water` 为例，使用以下流程可以继续添加开箱、送礼或钓鱼技能。

1. 写下验收句。例如“输入一块可达干地，农夫走到相邻格，用水壶后这块地的湿润状态变为真”。列出适用菜单、所需物品和后端能力。对重复指令确定可以从当前状态判断的行为。
2. 在对应玩法文件注册 `SkillSpec`。技能名使用稳定的英文小写与下划线，描述可用中文。参数含稳定物品 ID 或 `TileRef(map_id, x, y)`。参数和返回类型的变更同时更新注册表、适配器及仍在读取旧记录的代码。
3. 在运行前确认地图、地块、工具、体力及控制权。按需调用现有移步、朝向、选物和使用动作。等待动作落定，再读取新快照验证后置条件。例如已湿地可直接报告目标已满足、耗水为零。
4. 返回 `SkillResult(status, reason, evidence)`。批量动作记录已完成格和剩余格。壶空用 `water_empty`，无法证明在途动作效果用 `unknown`。先核对可能重复扣物的未结动作，再处理有证据可恢复的部分。
5. 用假后端验证成功与一个会造成误操作的失败场景，再用真实游戏证明对应输入确实改变了目标状态。首个实机技能交付时建立 `docs/capabilities.md`，以后在该表中更新这项能力的版本、证据和状态。

### 接新模型、后端或知识源

- **模型**　实现 `decide(context) -> Decision`。在协议边界处理鉴权、超时、工具调用或 JSON 提取。用录制或合成响应测试原生工具调用、纯文本、空响应和非法参数。兼容 API 可以复用已有适配器，仅新增本地配置。接完后用同一存档、指令和目标验收器比较。
- **游戏后端**　实现 `GameBackend`，声明经过验证的能力。先接只读观测，再测写入、停止和断线。旧会话命令、地图切换、同时启用两个入口都是契约用例。对缺失字段保留“未知”，由技能目录决定可用性。
- **知识源**　给规则附上游戏版本、物品 ID 和来源链接。把资料和运行时快照分别标明出处。价格、种植或营业规则可以辅助规划，交易、种植或开门是否成功仍以游戏后态验收。

## 测试与实机证据

| 任务阶段 | 可以执行的验证 |
| --- | --- |
| 只有文档 | 检查相对链接、示例与接口的一致性，运行 `git diff --cached --check` |
| T1 建包后 | 在仓库根运行 `uv sync --locked --group dev`、`uv run --locked pytest -m "not live"`、`uv run --locked stardew-agent --backend fake observe` |
| T2 实机接入后 | 通过 SMAPI 载入专用单人存档，设置本机游戏路径和实际监听端口，运行 `uv run --locked stardew-agent --backend live doctor` 与对应的 `tests/live/` 用例 |
| T4 / T5 | 先核对日期、地图、背包和初始地块，再按[实施计划](docs/superpowers/plans/2026-12-02-first-playable.md)运行脚本、云端模型和本地模型的独立场景 |

单测用确定性假后端和合成模型响应，日常运行不需要密钥。实机测试使用 pytest 的 `live` 标记，默认离线。运行记录至少含游戏/桥接/API 模式与版本、前后快照编号、目标坐标、预期与实得差额、通过数和跳过数。只有实际运行并通过的游戏断言才能将能力标记为“实机通过”。依赖暂缺时继续可做的离线任务，在交接里列出待补的实测及具体条件。

本机配置放在 `.local/config.toml`，模型密钥由环境变量提供。原始运行日志、个人存档和游戏程序集放在 Git 工作树之外或忽略目录中。回归用的小型合成样例放在 `tests/fixtures/`。提交一段实机证据时保留复现所需的游戏状态，去掉密钥、玩家身份和机器路径。

## Git 工作方式

主分支为 `main`。按可独立验证的工作单元开发，可用 `feat/`、`fix/`、`docs/` 加简短任务名。已有任务分支可继续使用。新任务从相应基线创建分支，保留现场的用户改动。以下示例对应 T1。

```powershell
git switch main
git switch -c feat/t1-offline-observe
```

完成一个可验证的行为后，先运行该任务的检查，再按路径暂存和审查差异。示例中的路径在 T1 建包后出现。计划勾选或验收记录有变化时一并按路径暂存。

```powershell
git add -- pyproject.toml uv.lock src/stardew_agent tests/test_observe.py
git diff --cached --check
git diff --cached
git commit -m "feat: 增加离线农场观测入口"
git status --short --branch
git log -1 --oneline
```

提交标题用 `feat:`、`fix:`、`test:` 或 `docs:` 概括本次行为。若开发环境缺少作者身份，可使用单次身份完成当前 AI 提交，例如 `git -c user.name="Stardew Agent AI" -c user.email="agent@stardew.invalid" commit -m "feat: 增加离线农场观测入口"`。一个提交只包含一个有意义的改动。交付本地分支时报告分支名和提交号。需要合入时从目标分支审查差异、运行相关场景，再按仓库实际历史合并。远端与推送目标以用户指定或已配置的仓库为准。

## 交接给下一个 AI

把可长期复用的接口决策、能力状态和验收证据写回对应设计、实施计划或覆盖表。会话结束时用下列格式交代当前事实，下一个 AI 可以直接从“下一项”开始。

```text
完成的任务与玩家可见行为
工作分支、提交号、尚未提交的相关改动
执行过的命令及结果，实机或模型场景的证据
仍待验证的部分、所缺条件及影响范围
下一项任务 ID、入口文件、通过条件
```
