# 矿井宿主监管入口

## 在矿井内自主冲层

在普通矿井大厅或已解锁的起点电梯层，使用与本仓库配套的 AgentControl。确认游戏已载入目标存档、背包有镐、可用的近战装备和镰刀，给奖励留出空位。按[游戏桥配置](../README.md)指定实例，首次运行使用新的日志路径。以下命令会实际控制当前角色。

```sh
mkdir -p .local
export STARDEW_BRIDGE=agentcontrol
export STARDEW_BRIDGE_RADIUS=16
uv run --locked stardew-season mine-depth --start-floor 80 --finish-floor 90 --journal .local/mine-day1.sqlite
```

上面的命令使用 macOS 终端语法和[本次实测](validation/mine-unattended.md)的观测半径。另需设置 `STARDEW_GAME_DIR` 和与目标游戏一致的 `STARDEW_BRIDGE_PORT`。先用 `uv run --locked stardew-agent --backend live doctor` 确认连接。单人游戏失焦时若启用了暂停，重新聚焦后才能继续，租期仍按实际时间消耗。

- 每次进矿只启动一次。起止层都取 5 的倍数，省略 `--finish-floor` 时目标为 120。在大厅只允许搭乘已解锁的起点电梯，后续逐层走下行梯。领取沿途宝箱和煤炭包，达到目标层后核对奖励。100 层核对星之果实，120 层核对骷髅钥匙。
- 可以按游戏日分段，例如第一天设 `--finish-floor 90`，下次人在大厅时设 `--start-floor 90` 并使用新的当日日志。命令不负责出矿、回家、睡觉或第二天自动启动。默认停工时间为游戏内 23:30，可传 `--finish-by 2200` 提前结束。停在未解锁的楼层不算完成。
- 仅使用背包中最多 10 个普通奶酪。生命严格低于一半或体力不高于 10 时由游戏线程逐份处理，两者同时触发只占用一份。生命不高于 30 时优先尝试撤离。跨日测试沿用剩余奶酪。保护期间预留 1 点体力，允许最多 10 次敲壳。玩家随时可用默认接管键 F8 收回控制。
- 每次保护租期 120 秒，默认最多续 6 次。可用 `--renewals 0` 禁止续期。每份当日日志最多 512 次动作、1024 次镐击，包含敲壳预留。网络重连与重开同日志都不重置额度。日志旁的 `.owner` 是私有凭据，不要上传。只有确认仍在原会话且没有玩家接管时才允许同日志恢复。
- 命令以 JSON 报告结果。`completed` 代表到达设定终点且终点奖励已核验，`paused` 附原因并返回退出码 3。到达终点后宿主不再发新指令，已有本地保护持续至租期结束、退出矿井或 F8 接管。只有终点层的奖励影响完成判定，途中无法安全领取的物品可能留在原地。
- 启动前的只读检查失败，可以修正准备条件后用原命令再试。入口的乘梯与开启保护单独记在 `.entry.jsonl`。它已有记录且 SQLite 日志尚未建立时，`mine_depth_entry_pending` 表示上次入口动作待核实。保留原记录，避免重新下达不确定是否执行过的写入。

## 多人合作中的独立下矿

真人房主正常开房。AI 帮手用自己的游戏客户端加入，安装 AgentControl 0.11.0 和配套程序，在帮手的终端里运行上面的命令。只做矿井自动化时，房主无需安装这套桥或运行 MCP。多名 AI 各自绑定自己的客户端、端口和日志。房主也可在自己的客户端使用相同入口。

1. 先到矿井大厅，调用 `doctor` 和 `observe`，确认本地农夫身份、背包和 `mine_transition` 的可用状态。多人矿井权限只在普通矿井及大厅开放，当前不支持同进程分屏。
2. 查看 `mine_survival.coop.occupied_floors`。这是客户端收到的其他农夫所在矿层，真人和 AI 适用相同规则。联机总人数不设额外上限。大厅可以共用，其他矿层有人不影响本层行动。
3. 大厅电梯的目的层被占用时会直接拒绝出发。矿内下一层有人时，规划器会短暂等待并重新观察，桥在实际使用入口前再次检查。一直有人会返回 `mine_coop_destination_occupied`。当前层出现队友时，桥撤销控制并返回 `mine_coop_floor_occupied`，请接手角色。离开后不会自行重启已撤销的指令。位置无法确认或与房主失联时也会停止。
4. 联机状态通过游戏同步。若两人同时进同一空层，可能先落地再收到对方位置，此时按同层处理。已发生的镐击、扣减和位移保留。打开本地菜单或切到后台并不能保证联机世界暂停，需中止自动操作时请按接管键。

房主正常退房时，帮手可能收到 `save_not_loaded`。重新进房后检查当前角色和存档进度，不能依靠旧会话重复发出结果不明的命令。详见[联机实测](validation/mine-coop.md)。同层协作、控制其他客户端及自动回家过夜均不在该入口范围内。

## 控制与恢复边界

游戏线程处理实时接敌、闪避、进食、弹窗和控制交接。宿主复用矿井规划器，每次只提交一个操作。保护授权内的 `mine_survival.execution` 发布就绪位、授权标识、已结束的外部操作序号和最近一条原生回执。局部战斗和进食不占用该序号。旧版桥缺少此能力时，入口在乘电梯前停止。

| 阶段 | 恢复条件 |
| --- | --- |
| 还未提交 | 短暂读数错误只重读。等待游戏归还控制，用同一控制期两张新快照确认同一个候选，重复帧不计。通常最多尝试 32 次、12 秒。如果原生探针仍指向当前矿层附近的活怪，当前决策阶段可延长到 192 次、48 秒。 |
| 已提交，响应丢失 | 原意图已写入 SQLite。重连后只接受同一授权、序号恰好加一且操作号与工具一致的原生回执。 |
| 执行中遇敌 | 保留原始结果，等待游戏线程处理完毕。按实际调用、命中数、剩余耐久、地面掉落和背包分别核算。没有执行的动作不扣镐击。 |
| 飞怪被击退 | 飞怪在接敌范围外、仍在警戒范围内时，先站稳等待。靠近后重新接战。连续安全 450 毫秒才恢复采矿，危急血量仍优先撤离。 |
| 接敌路线变化 | 打怪和靠近缩壳蟹共用站位搜索。以当前碰撞和可出手范围为准，走过的格子只在等长路线中降低优先级。折返继续扣步数，不延长战斗时间。 |
| 战斗暂时找不到出手位置 | 能挥击或直接走近时仍由游戏线程处理。远程怪保持静止、有安全间距、没有飞弹和冲锋时，允许规划器朝它走一步或清理第一处障碍。飞怪还要确认视线被挡。每步重新检查，紧急接敌和低血量撤离仍有优先权。 |
| 场景变化 | 重新读取现场，优先清理阻挡接敌的障碍。只有原生下梯回执和新访问共同证实楼层加一才承认前进。 |
| 远处目标 | 没有可直接执行的路线时，游戏端按行走和清障成本寻找通向梯子或奖励的路。尚未出梯时也考虑矿点和活怪。各类目标共用一次全层搜索，最多展开 4096 个状态。只提示下一格，宿主用当前视野再次核验。可以走回已知通路，沿同一方向的重复行走仍有上限。 |
| 贴近障碍 | 挥镐时检查原地间距。近到不能挥镐时，仍可选择经过碰撞核验、能拉开距离的一步，走完再看。清障只授权第一块石头的一击，站位、工具、威胁和石头都要复核，石头后方出现更短的路径允许继续。 |
| 判断进展 | 未出手但已走近时，用回执与新帧交叉核对位置。只有比本次进入该层以来更接近这个目标才算进展。 |
| 没有进展 | 同目标连续两次无效就换候选。实击、敲壳和已核验补给会改变下一次尝试的条件。单纯时间流逝、掉血或来回移动不算进展。仍找不到可执行目标时停止。 |
| 失去控制 | 玩家接管、切档、越日、保护失效、账目不符或无法确认已提交动作时停止写入。 |

## 已有保护授权的宿主调用

`stardew_agent.season_mine_supervisor.supervise_mine_descent` 由用户启动的宿主前台调用。它用现有 `MineDescentLoop` 和原 SQLite 日志处理矿井操作。连接异常时，它先等待当前 stdio 子进程退出，再以相同参数启动 MCP 子进程。超过本次任务的重连预算、被用户取消或遇到需要确认的状态时，调用结束。

宿主应持有已建立的矿井保护授权，并把原有的 `STARDEW_MCP_CONTROL_OWNER` 随 MCP 连接参数传给监管入口。只配置已运行游戏的 MCP 连接。下面的接线保留调用方原有的目标、预算、控制凭据和日志。

```python
import sys
from pathlib import Path

from mcp import StdioServerParameters
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_mine_descent import MineDescentLimits
from stardew_agent.season_mine_supervisor import supervise_mine_descent


async def run_current_mine_task(
    journal: Path,
    plan: SeasonPlan,
    limits: MineDescentLimits,
    run_id: str,
    owner: str,
    bridge_env: dict[str, str],
    *,
    renew_lease_seconds: int | None = None,
):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-m", "stardew_agent.mcp_server", "--backend", "live", "--bridge", "agentcontrol"],
        env={**bridge_env, "STARDEW_MCP_CONTROL_OWNER": owner},
    )
    return await supervise_mine_descent(
        server, journal, plan, limits, run_id=run_id,
        renew_lease_seconds=renew_lease_seconds,
    )
```

- 每个日志只由一个监管入口管理。接入前关闭直接使用同一日志的其他执行器。监管入口独占同目录的 `.supervisor-lock`，每次建连前核对业务日志的 SQLite 写锁。原业务日志仍由 `MineDescentLoop` 维护。
- `.supervisor` 保存任务与连接配置的摘要、关闭确认和累计重连次数。保留它与原日志。自动重连的退避依次为 1、2、4 秒，进程重开时沿用原计数。若已完成日志的矿井结果仍成立，直接返回，省去 MCP 连接。
- 重连接到的新进程先读取 `observe`。它核对存档、农夫、日期、会话、控制代次、楼层访问、租约和补给授权。上下层不一致时，只有绑定原意图及新访问的已存原生到层回执允许进入原日志核验。若到层后已立即接敌，沿用原循环的到层核验，并把刚核验的接敌帧交回原循环结案。缺失该帧且代次已跳到战后时需要人工核实。核验通过后，原策略重读并选择新操作。
- 未存回执的意图保留待核验。当前矿井工具缺少独立的只读回执查询，所以即使看到目标石头消失或人已到下层，宿主也会暂停。已存回执交给原循环，原循环拒绝的部分执行或未知结果同样保留待核验。
- 遇玩家接管、撤离、过期或改动的授权、无新证据的重复卡点，宿主返回暂停结果。它沿用调用方提供的控制凭据，桥端继续负责验证所有者并执行写操作的授权检查。
- 若监管进程被强制结束，或 stdio 关闭失败，日志侧的 `active` 标记会阻止下一次启动。此时需要操作方先独立确认旧进程与控制权状态。关闭标记只由确认退出的 stdio 生命周期清除。

## 显式续租

宿主收到 `mine_survival_lease_short` 后可以交还给用户。用户明确授权一次续租时，用原日志、计划、预算、`run_id`、连接配置及所有者再次调用。

```python
result = await run_current_mine_task(
    journal, plan, limits, run_id, owner, bridge_env,
    renew_lease_seconds=120,
)
```

`renew_lease_seconds` 只在 live 模式接受 26 至 120 的整数，每次调用最多提交一次。监管先重读，核对上次确为租期不足、原租约仍生效、访问和控制代次未变，并由原日志核实没有待决矿井写入。随后用同一 MCP 连接发出 `mine_survival(mode="renew")`。如果重读恰逢同访的自然接敌，监管最多只读等待 24 秒或原租约剩余时长。它从同一连接亲自读取连续的接敌和恢复帧，核对补给后的背包与控制代次，再在原租约到期前提交续期。缺帧、接管、撤离或过期时暂停。直接调用 `MineDescentLoop.run` 不会提交续期。

日志会保留续租意图和原生回执。只有操作号、会话、代次与原请求一致，且新帧同时满足原身份、补给授权和回执所证租期，才会用这个真实新帧建立锚点并继续。断线时可用已落盘的回执完成只读核验，丢失回执则保持待核验。续租沿用原有执行与重连预算，外部租期增长仍会暂停。

## 可选的硬壳用镐预算

宿主在初次调用 `mine_survival(mode="enable")` 时可显式传入
`shell_pickaxe={"max_hits":2,"stamina_reserve":10}`。省略该字段时硬壳用镐关闭。
`max_hits` 接受 1 至 10 的整数，`stamina_reserve` 接受 0 至 270 的整数。续租沿用原配置及累计用量。

同一个任务在 `MineDescentLimits` 中应带上对应的预算，例如
`shell_pickaxe=ShellPickaxeLimits(max_hits=2, stamina_reserve=10)`。
`ShellPickaxeLimits` 可从 `stardew_agent.season_mine_descent` 导入。子预算从总镐击额度中预留，例如总额 14、硬壳预留 2 时，普通采矿最多可用 12 击。硬壳保留体力必须至少达到任务的体力保留量。

宿主按同一原生 `authorization_id` 核对只能追加的实击历史。每击必须对应原生调用、壳值恰减 1，并证明操作后仍满足保留体力。零耗镐击仍占一击。
硬壳实击计入总镐击账本，矿物收入仍以原采矿与拾取证据核算。重连和续租沿用原子预算。重新启用产生新授权，原任务会暂停核验。效果不明或证据缺失也会交还。

离线回归通过真的 MCP stdio 子进程模拟断线，以及同一模拟游戏状态与日志的接续。

```sh
uv run --locked --offline pytest -q tests/test_mine_supervisor_stdio.py tests/test_mine_supervisor_renewal_stdio.py tests/test_mine_shell_pickaxe.py
```
