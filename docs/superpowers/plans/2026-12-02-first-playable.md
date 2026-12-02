# M1 实施计划 · 让两种模型在真实农场种好三株防风草

> 历史计划。下文的 T2 环境说明记录首次 StarDojo 适配时的状态。后续 SMAPI 安装、AgentControl 实机结果与当前优先级见[后续验收记录](../../validation/2026-12-02-t2.md)和[MCP 开发路线图](../../mcp-roadmap.md)。

> 执行者按 T1 至 T5 的依赖顺序工作，用任务内的命令和游戏状态判定结果，勾选已完成的任务。每个任务对应一份可独立验证的 Git 变更。

**目标**　固定脚本能种一格，云端和本地各一个真实模型能在同一起始条件下自主选地、种好三格并准确报告余种。

**架构**　Python 运行器通过游戏适配器观察农场，经过技能和串行执行器控制当前农夫。模型、确定性假农场和真实游戏分别通过独立接口接入。

**技术栈**　Windows、Python 3.11+、uv、pytest、Git，实机侧采用 SMAPI 和经验证的 StarDojo 接口。需要补充游戏能力时再引入 C# 项目。项目背景见[总体设计](../specs/2026-12-02-agent-design.md)，日常操作见[开发手册](../../../AGENTS.md)。

## 开发基线

- 初始仓库交付文档和 Git 配置约定。以下 Python 命令是**对应任务实现后的验收入口**。T1 建包、生成并提交 `uv.lock` 后，后续任务使用 `uv sync --locked --group dev`。
- 两个后端名固定为 `fake` 和 `live`。CLI 的全局选项放在子命令前面。默认用 `fake`，输出中标注后端。实机操作使用独立测试存档。
- 实机基线采用 Windows Steam 1.6.15。记录实际游戏、SMAPI、StarDojo 及自有模组的版本或构建标识。安装路径和监听端口从本机配置读取。
- 场景起点为春季晴天、标准农场、农舍门外、菜单关闭。“门口”在 M1 中取室外入口格的曼哈顿距离六格以内。至少有三格可达未耕空地，背包有锄头、防风草种子至少三颗、水量至少三格的水壶，体力足够。另备空壶和有障碍的用例。
- 基准取专用存档前一晚的正常保存。在测试日入睡前退回标题，重新加载同一份基准并走到约定起始格，可独立复跑云端和本地模型。核对日期、入口、初始地块和物资，再开启下一轮。
- 验收器在首次写入前保留区域基线、种子总数和日期。结束时核对三个不同的原始空地都有目标作物且湿润、种子数恰好减少三颗、回复中的余数等于当前背包数量。离线或手动接管后的结果单独记录。

## 需要覆盖的失败场景

| 场景 | 负责验证 |
| --- | --- |
| 游戏侧缺少湿润或作物字段，干地与未知混淆 | T1 明确未知值，T2 对照实机读数 |
| 接管、切换存档或另一进程抢占控制 | T3 验证停止和旧命令失效，T5 验证迟到的模型响应 |
| 播种已生效，但回执在途中丢失或运行器重启 | T4 验证实际种子只消耗一次 |
| 空壶、不可达、体力不足或目标已有作物 | T4 验证原因、剩余工作和无额外消耗 |
| 模型返回非法 JSON、不可用技能、错误数量或提前报完成 | T5 在执行前校验，完成前核对目标 |

## T1 · 看得到的离线农场

- [x] **交付 T1。** 在空工作区建立包，执行 `observe` 可看到同一份可重复的农场观测。

**变更位置**　`pyproject.toml`、`uv.lock`、`src/stardew_agent/{__init__,cli,contracts}.py`、`src/stardew_agent/backends/fake.py`、`tests/test_observe.py`。花括号是文件名简写。命令入口为 `stardew-agent = stardew_agent.cli:main`，pytest 放入 `dev` 依赖组，注册 `live` 标记并默认选择离线用例。

1. 先写 `test_fake_observe_distinguishes_unknown_from_dry`。调用 CLI 或其 `main`，解析标准输出，断言后端名、`Farm`、玩家格坐标、种子物品 ID 和数量，干地为 `false`、水分未知为 `null`。增加同一起点两次载入结果可复现的断言。
2. 建立包和观测模型。假农场提供至少三块可耕干地、一块障碍、一个未知地块和足够的起始物资。实现 `FakeBackend.observe() -> Observation` 和 `capabilities() -> CapabilitySet`。当前只注册已有实现的命令。
3. 首次用 `uv lock` 生成锁文件。运行以下命令，要求测试通过、最后一条输出一份可解析的快照。提交 `feat: 增加离线农场观测入口`。

```powershell
uv sync --locked --group dev
uv run --locked pytest tests/test_observe.py
uv run --locked stardew-agent --backend fake observe
```

## T2 · 在本机读到真实地块

- [ ] **交付 T2。** 只读诊断能区分游戏未启动、未加载存档和就绪，能说明哪些字段实际可用。

**变更位置**　`backends/stardojo.py`、`cli.py`、`contracts.py`、`tests/test_stardojo_observe.py`、`tests/live/test_observe.py`。从 T2 起，Python 产品路径相对于 `src/stardew_agent/`，`tests/` 与 `mods/` 从仓库根算起。

本机游戏目录为 `C:\Program Files (x86)\Steam\steamapps\common\Stardew Valley`。按 Windows 指南安装兼容版 SMAPI，将 StarDojo README 指向的预编译游戏模组解压到游戏的 `Mods` 目录，或用选定的上游提交构建模组。记录所用的发布版本、文件摘要或源码提交。[SMAPI Windows 安装指南](https://stardewvalleywiki.com/Modding:Installing_SMAPI_on_Windows) · [StarDojo 下载与构建](https://github.com/StarDojo2025/stardojo)

由 `StardewModdingAPI.exe` 启动游戏并加载模组，模组自行启动回环 TCP 服务。已阅读的上游入口源码默认监听 `127.0.0.1:10783`，可用启动参数 `--port-id` 指定端口。实际构建以启动配置及 SMAPI 日志为准。加载专用存档后，只有能读到对应农夫、地图、日期及玩家所在格，才报告观测就绪。[StarDojo 游戏模组入口](https://github.com/StarDojo2025/stardojo/blob/main/StardojoMod/ModEntry.cs)

1. 为真实后端写传输替身用例，分别喂入已知快照、缺字段和断线。把上游相对坐标换成带地图 ID 的绝对格坐标。断言未提供的字段保持未知，背包中同名不同 ID 的物品仍可区分。
2. 实现 `--backend live doctor` 和 `--backend live observe`。从 `STARDEW_GAME_DIR` 和 `STARDEW_BRIDGE_PORT` 读取路径与实际端口，连接回环地址。诊断分列游戏进程、模组连接、已载入存档、观测能力和缺口。就绪返回退出码 0，连接或观测前提不足返回 2。诊断只读，动作类能力保留“待实测”状态。
3. 在测试存档里做一次锄地、浇水、播种，用前后快照比对地图、坐标、作物、土壤和背包。验证 `observe(targets=())` 的定点读取能覆盖同图内已离开观察半径的目标。如果上游构建无法启动、缺少字段或无法给读数标注同一帧，则在 `mods/AgentControl/` 实现自有只读桥，直接在一次游戏更新中采齐验收所需的目标格和背包。由游戏内组件按加载生成会话标识、按采样分配序号，无法对齐的上游数据只供规划参考。记录实际组件版本与字段样例。
4. 以下离线用例应通过，实机测试应出现实际通过的断言。提交 `feat: 接入真实农场只读观测`。

```powershell
uv run --locked pytest tests/test_stardojo_observe.py
uv run --locked stardew-agent --backend live doctor
uv run --locked stardew-agent --backend live observe
uv run --locked pytest -m live tests/live/test_observe.py
```

**T2 验收记录（2026-12-02）**　离线部分已完成并提交：`--backend live doctor` / `observe`、协议解析、字段缺口与退出码均按上方用例通过（`tests/test_stardojo_observe.py` 41 项，`uv run --locked pytest -m "not live"` 共 43 项）。实机部分**未通过**，任务保持未勾选：本机游戏目录为 1.6.15.24356，但未安装 SMAPI、`Mods` 目录不存在、StarDojo 模组未构建、没有 .NET SDK（`dotnet --list-sdks` 为空），且游戏进程未运行；`doctor` 报 `process_not_running`（退出码 2），`observe` 报 `bridge_unavailable`/`connect_timeout`（退出码 2），`tests/live/test_observe.py` 6 项按此跳过。协议来源为上游源码 `StarDojo2025/stardojo@e251401`（`StardojoMod` 1.0.0）。已确认的上游缺口：背包无稳定物品 ID、无作物格无湿润字段、无可耕/可走字段、响应无存档/会话/采样序号、`get_tile_info` 与 `observe_v2` 不同帧、socket 以 ASCII 回写。`Crops` 是整图数组，因此视野外作物可在同一份响应中读到并标为同帧。完成实机验收所需条件：安装 SMAPI 4.5.2、构建并载入 StarDojo 模组、用专用存档载入后重跑上述两条命令与 live 用例。

## T3 · 一次只动一个农夫，随时能接回

- [ ] **交付 T3。** 已验证的写入后端让角色走向目标并支持游戏内接管，其他进程和过期指令无法继续驱动角色。

**变更位置**　`runtime/executor.py`、`runtime/journal.py`、`contracts.py`、`backends/{fake,stardojo}.py`、按需增加的 `mods/AgentControl/`、`tests/test_control.py`、`tests/live/test_control.py`。

1. 用假时钟和假后端写用例，覆盖两进程竞争同一实例、移动中停止、载入同一存档导致会话更新。断言一个写入者取得控制权，旧代次命令被拒绝，停止后队列清空。即使新会话复用相同数值的代次，旧会话的迟到停止请求也不能取消新任务。验证时间正常推进时仍能执行有效命令。
2. 增加 `acquire(session_id) -> ControlLease`、`submit(command) -> Receipt`、`stop(session_id, control_epoch) -> StopAck`。游戏内唯一控制组件在加载时签发会话、取得控制时签发代次，真正派发和停止时均核验两者。运行器对游戏实例持有进程互斥，每条命令带会话、代次、编号和目标前提。写前落盘记录，收到收据后再采样。读取状态和停止可以在动作进行时响应。
3. 在游戏内绑定可配置的 F8。验证目标后端能在更新回调停止寻路、释放持续输入并废弃旧队列。若 StarDojo 只能发起整段移动而无法确认停止，使用 C# 模组承担全部写操作和接管，Python 保留同一接口。实现主机失联后游戏端释放控制，可用有期限的控制权配合心跳。
4. 实机测一次正常到达、一次途中 F8、一次中断 Python 连接。在游戏窗口观察停下后下一段路线未执行、玩家输入生效，保存前后状态。提交 `feat: 增加单写入者和游戏内接管`。

```powershell
uv run --locked pytest tests/test_control.py
uv run --locked pytest -m live tests/live/test_control.py
```

## T4 · 固定脚本种成一格

- [ ] **交付 T4。** 一次运行完成选地、走位、锄地、播种、浇水、验收，且能解释失败发生在哪一步。

**变更位置**　`skills/registry.py`、`skills/farming.py`、`runtime/{executor,journal}.py`、`cli.py`、`tests/test_farming.py`、`tests/live/test_one_tile.py`。

1. 登记 `farm_till(target)`、`farm_plant(target, seed_id)`、`farm_water(target)`。每个处理器通过执行器选择可达相邻格、面向目标、选物、使用并等后态稳定。格上已有作物时保护原作物。能力或字段未知时返回具体缺口。
2. 写离线用例覆盖一格成功、不可达、空水壶、体力不足。分别断言前后 `TileRef`、作物、湿润状态、种子差额和失败原因。加一个先成功播种再丢回执的用例，重启后应核对记录和作物，种子消耗仍为一颗。动作未落定或无法归因时返回 `unknown`，暂停后续写入。
3. 增加 `demo one-tile`，使用同一注册表和执行器逐项调用技能。输出目标坐标、实际种子消耗、浇水读数、已完成的步骤。空壶场景中已播的种子应保留，结果里准确显示待浇水。
4. 以下命令分别验证离线行为和一次真实操作。每条可能改变游戏的命令从场景起点开始。提交 `feat: 验证单格耕种闭环`。

```powershell
uv run --locked pytest tests/test_farming.py
uv run --locked stardew-agent --backend fake demo one-tile
uv run --locked stardew-agent --backend live demo one-tile
uv run --locked pytest -m live tests/live/test_one_tile.py
```

## T5 · 两种模型用同一套技能完成中文目标

- [ ] **交付 T5。** Agent 根据现场选三个不同地块，独立通过 M1 的目标验收，结束时给出余种和实际完成情况。

**变更位置**　`providers/compatible.py`、`providers/base.py`、`runtime/agent.py`、`runtime/goals.py`、`cli.py`、`tests/test_agent.py`、`tests/test_provider.py`、`tests/live/test_three_tiles.py`。

1. 在 `runtime/goals.py` 定义首个可验收目标“种植指定种子并浇水”。从用户指令取得种子、数量与区域，绑定本存档的农舍室外入口及六格范围。入口来自游戏地图或本存档实测地标。无法确定数量、区域或作物时报告缺少的信息。模型从本轮候选格中自主选地。执行器在首次向新格提交锄地前预留一个名额，重复同格沿用该名额。播种和浇水只允许作用于本任务已选格。确认尚未改动的不可达格可释放名额，已改动或效果待定的格保留名额。第四个不同目标、区域外目标或超过三颗的种子开支均在写入前拒绝，测试断言第四格保持原样。
2. `ModelProvider.decide(context) -> Decision` 接受目标、当前快照摘要、可用技能及上步结果。在 `.local/config.toml` 中用 `cloud` 与 `local` 两个配置名保存 `base_url, model, mode, api_key_env`。首个适配器支持兼容 API 的 `tools` 与 `json` 两种模式，密钥从环境读取。其他 API 协议实现同一接口。两种模式都按技能 Schema 校验。
3. 实现“观察 → 决策 → 校验 → 执行 → 核对”循环。一次决策至多执行一项技能，带可配置的步数、时长和调用超时。模型声称完成时仍运行目标验收器。无效输出纠正一次，仍不合格就停止。测试等待模型时玩家接管、候选地块被阻挡、意外切菜单、游戏跨日和提早报完成。断言旧响应产生零写入，状态变化触发重新观察，M1 当日目标跨日则报告实际进度。
4. 用脚本化模型和假后端覆盖上述分支，并验证两种模型协议的非法 JSON、未知技能和超限。随后用两个**真实模型**分别从相同起点完成下列实机任务，至少一个使用纯文本 JSON。保存模型标识、协议、游戏与模组版本、成功次数/尝试次数、原始回复与实际展示给玩家的余种数。独立验收器按 `run_id` 读取本轮区域基线和选中坐标，校验存档与本次会话相符，再调用 `observe(targets=三个选中格)`，用同一快照的作物、湿度和背包核对本轮结果与回复。
5. 运行以下检查。实现全局 `--json` 选项，使标准输出只含最终 JSON（含 `run_id`），进度写标准错误。每次独立验收通过 `STARDEW_TEST_RUN_ID` 指定运行，核对其存档、会话和当前农田。两个模型各至少一次达成完整条件，再提交 M1 验收记录。模型或实机不可用时保留已通过的离线证据，标明尚待完成的场景。提交 `feat: 通过可切换模型运行种植任务`。

```powershell
uv run --locked pytest -m "not live"
$cloudRun = uv run --locked stardew-agent --backend live --provider cloud --json run "在农舍门口种三株防风草并浇水，告诉我剩几颗种子"
$env:STARDEW_TEST_RUN_ID = ($cloudRun | ConvertFrom-Json).run_id
uv run --locked pytest -m live tests/live/test_three_tiles.py
```

确认云端本轮证据后，重新加载基准并回到约定起始格，再运行本地模型。

```powershell
$localRun = uv run --locked stardew-agent --backend live --provider local --json run "在农舍门口种三株防风草并浇水，告诉我剩几颗种子"
$env:STARDEW_TEST_RUN_ID = ($localRun | ConvertFrom-Json).run_id
uv run --locked pytest -m live tests/live/test_three_tiles.py
```

## M1 之后

M1 首次取得实机证据时，在 `docs/capabilities.md` 建立动作覆盖表，在其中引用可复现的场景、版本和提交。下一阶段按总体设计的 M2 展开，首条跨图场景是“去商店买种子并存进箱子”。其他玩法沿用同一技能、控制权与验收契约。[完整路线图](../specs/2026-12-02-agent-design.md)
