# M1 春 13 彩蛋节专项

验收条件是从农场经原版入口触发彩蛋节，识别原版摊位，按现场报价购种并对账，同号重放后核对消费只有一次，回到农场并在当天逐格播种浇水。

## 隔离复跑

使用独立游戏副本、空的 `XDG_CONFIG_HOME` 和独立的 `SMAPI_MODS_PATH`，为 AgentControl 配置一个未占用的本地端口。本次在 macOS 使用文件系统沙盒，限定游戏进程只能写入本次专项目录，同时拒绝读取常规游戏、存档和 Steam 用户数据目录。启动前在专项目录内外分别验证写入允许和拒绝。生产模组和夹具的 Release 构建均关闭自动部署与打包。

```bash
uv sync --locked --group dev
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet build tests/live/fixtures/p10/P10Fixture.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
```

按 [P10 夹具步骤](p10-special-audit.md#复跑) 安装两个模组，配置专项端口，并在副本标题画面通过 `STARDEW_P10_FIXTURE_REQUEST` 请求创建新的 `P10Test`。等 `observe` 读到春 1 后运行下列命令。每次复跑均从一份新建的一次性存档开始。

```bash
STARDEW_SPRING13_LIVE=1 STARDEW_BRIDGE_PORT=29893 \
  STARDEW_P10_FIXTURE_REQUEST="$STARDEW_P10_FIXTURE_REQUEST" \
  uv run --locked pytest -m live tests/live/test_spring13.py -v -s -rs
```

夹具设定春 13 10:00 和农场起点，清理两块待耕地上的杂物。翻地、跨图进镇、原版节日触发、走近摊位、买种、确认离场、返场、播种和浇水全部经 MCP stdio 触发。节日启动以后继续使用同一存档，夹具没有注入节日、人物站位、钱包、草莓种子或作物。该流程验证了春 13 的自然入场和后续动作，连续经营到春 13 的验收留到 M4。

`travel_to` 已跨入最终目标地图，且原版节日拦截了剩余步行时，回执以 `failed / festival_redirected` 表示指定格尚未到达。用回执中的 `after.festival_id` 和 `after.position` 核对本次导航结果，再用 `observe.special.festival` 确认节日地图与当前活动。反例在节日内重新调用 `travel_to`，核对常规 `player_busy` 回执。

## 隔离实测

macOS、星露谷物语 1.6.15 build 24356、SMAPI 4.5.2、AgentControl 0.10.0，单人标准农场。

| 检查 | 证据 |
| --- | --- |
| 入场 | 路线经过巴士站并跨入镇上，基线回归在 `Town (0,54)` 得到 `player_busy`。修复版在同格返回 `festival_redirected` 和 `festival_spring13`。同会话重观测在 `Temp (12,54)` 读到同一节日和 `eggFestival` 活动。 |
| 摊位及采购 | `Temp (20,53)` 打开原版商店，`(O)745` 报价 100 金，买两粒后钱包 500 → 300，背包种子 0 → 2。相同操作编号重放返回原回执，最终仍只扣 200 金。 |
| 返场及当晚作业 | 原版离场后在春 13 的 22:00 恢复对 `Farm (64,15)` 的控制。凌晨 02:00 前有约四个游戏内小时。两格 `Farm (63,18)`、`Farm (64,18)` 均在观测时钟仍显示 22:00 时读到草莓及湿润状态，背包剩余种子为 0。 |

更新到主线 `aa848db` 后复测，观测序号为出发 8、入场 10、开店 11、采购后 12、返场 15、播浇完成 17。专项 1 项通过，完整离线回归 149 项通过并排除 90 项实机用例。AgentControl 与 P10Fixture 的 Release 构建均为 0 警告、0 错误。

同号重放覆盖当前会话中的回执恢复。跨游戏进程重启后的持久对账、批量上限及连续自然进度到春 13 待后续阶段验证。
