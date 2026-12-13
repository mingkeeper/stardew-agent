# P9 矿井实机验收

环境为 macOS、原版 Stardew Valley 1.6.15 build 24356、SMAPI 4.5.2、AgentControl 0.9.0，使用隔离的单人普通矿井存档。

## MCP 工具

- `observe` 给出生命值。进入矿井入口或普通矿层时，附上当前矿层访问 ID、可采节点、怪物、梯子与电梯。已观察到的掉落 GUID 仍从 `pickups` 读取。
- `mine_node` 在当前访问中用镐敲击指定节点，回执报告实际敲击次数、节点是否仍在、相关掉落和实际入包数量。
- `mine_pickup` 以原版掉落 GUID 绑定一个物品来源。原版领取成功且同一物品的即时背包增量吻合后，回执报告指定掉落入包。
- `mine_engage` 通过原版近战武器动作应对当前层指定怪物。请求包含最低生命值和最多 25 秒的行动时限。
- `mine_transition` 以入口、梯子或电梯的观察 ID 绑定原版交互，以实际到达的楼层与位置确认。目标层 0 指矿井入口。

每个写请求使用 `observe` 返回的 `visit_id` 和相关目标 ID。进入下一层或离开后返回原层，重新读取访问 ID 和目标。同号重试使用原参数。

`picked_up` 记录通过原版领取确认的物品。`inventory_gains` 另外列出操作期间观测到的背包净增量。战斗回执中的 `ground` 列出目标附近新出现的掉落。

## 矿井多块掉落回执

`mine_pickup` 使用 `observe.pickups` 的掉落 GUID 和当前 `visit_id` 定位原版资源批次。多块时移动到剩余碎块附近并等待原版逐块领取。单块物品堆保留原有领取方式。矿井原版领取钩子核对农夫、矿层访问、GUID、物品及品质，并按每块的实际入包数量去重。

- `pickup_batches` 逐 GUID 列出本次操作的原版实收。`picked_up` 按物品和品质汇总同一证据。`inventory_gains` 独立显示背包净增，包含其他来源的入包。调用方应对照两份证据，相同物品同品质的差额不符时暂停处理。
- 完整领取返回 `succeeded/picked_up`。例如背包只能容纳批次的一部分时，`partial/pickup_partial` 只记经核对的实收，未领取碎块仍可留在地上。没有原版实收证据的消失或受其他同类来源干扰时，暂停并核对现态。
- 同一会话中，以原所有者、操作编号及原参数查询缓存回执可恢复结果，包括租约过期回执。未知状态下先核对背包与当前批次。重载后原会话的回执不可恢复，宿主需要暂停。

无界面专项沿用 [GroundDrops 复跑命令](storage-backpack.md#批量资源掉落观测)，由原版程序集执行实际 `Debris.collect`，验证铜、煤批次及单块、满包部分领取、错批、矿层访问隔离和租约过期后的同号回执。该专项模拟原版收集后的移除与桥处理时序。游戏内地面移动和自然拾取过程待实机复验。

## 宿主的铜煤采集

完成首次入矿后，宿主可调用 `season_mine_materials.run_mine_materials`，传入显式目标 ID、铜煤数量、敲击总预算、矿层作业截止 HHMM 和体力保留量。采集使用独立 SeasonLoop 日志。重启时沿用日志、运行 ID 和参数。宿主另外安排撤离与入库。

采集优先捡拾当前层可见的目标资源，再按预算敲击可识别的铜矿、煤矿或可能掉煤的普通矿石。每步将 `pickup_batches`、`picked_up`、`inventory_gains` 与同一次动作前后的背包净增对照，旧库存不计。敲击数用原版回执核对。手上证据不足、目标改变或到达时间与体力边界时返回短缺。部分回执只报告可验证的实际入包，并保持暂停。重启仍需同一上下文的新背包观测才能核对部分回执；丢失回执时暂停检查，原动作不会重发。

首次入矿、铜煤采集和返回大厅可以通过 `season_mine_outing.run_mine_outing` 共用一份日志。从首次入矿前调用，传入进入与采集目标 ID，以及最迟返回大厅的 `return_by`（HHMM）。采集为出口保留 40 游戏分钟。已确认的预算、时间或体力短缺会使用本层观测到的出口。回执与新观测共同确认大厅到达后，结果给出 `returned_to_lobby`、实收、缺额及暂停原因。未结写操作会保持暂停，等候核实。已经单独完成并封存的首层日志不能作为采集起点。

已有 SeasonLoop 的宿主可调用 `make_mine_outing_policy`，把返回的决策和工具调用一起接入，并在大厅交接时用同一日志生成报告。

## 清障工具观测

`observe.mining.nodes[*].remaining_durability` 是原版可破石节点当前耐久，取自同帧 `MinutesUntilReady`，负值按 0 返回。节点仍在且耐久为 0 时也需要一次原版敲击。普通可破石之外的障碍按未知处理。`observe.mining.pickaxe` 是 `mine_node` 会选用的首把镐，包含背包格、物品 ID、升级等级、`hit_damage` 和 `stamina_per_hit_upper_bound`。原版未蓄力镐的伤害为 `max(1, upgrade_level + 1) + additionalPower`，体力上界为 2，省力镐为 0。无镐返回 `null`。无法核实原版伤害、镐的实现或等级时，相应字段为 `null`。旧桥省略这些字段。

### 连续下层宿主

`season_mine_descent.make_mine_descent_policy` 返回同一个 `MineDescentLoop` 使用的决策和工具调用。调用方从已观测的起始层提交终止层、停工时刻、总动作数、总敲击数以及生命和体力留量。两种目标都先处理可达的宝箱和煤炭包，并核对特殊楼层奖励。

- 「一层层收矿，能拿的矿物优先」对应 `objective="ore"`，也是默认值。先拾取已识别的有价值掉落，再采掘有价值矿点。当前层采完后走下一层梯子，没有梯子时找可达的普通石。终止层也会采矿和拾取。
- 「尽快下到 100 层，领取奖励后停」对应 `objective="depth"`。先走有可证路线的下一层梯子。没有梯子时，按路径与预计敲击耗时之和选可达节点，同成本优先矿点。终止层领取奖励后停。

下面的宿主调用从已观测的 80 层出发，沿用当前 MCP 工具调用 `call_tool` 和行程 `goals`。

```python
from pathlib import Path
from stardew_agent.season_mine_descent import MineDescentLimits, MineDescentLoop, make_mine_descent_policy

limits = MineDescentLimits(
    start_floor=80, finish_floor=100, finish_by=2400, max_actions=80,
    max_hits=40, min_health=35, stamina_reserve=10, objective="depth",
)
decide, call = make_mine_descent_policy(call_tool, limits)
loop = MineDescentLoop(call, Path("mine-depth.sqlite"), run_id="mine-depth", mode="live", decide=decide)
result = await loop.run(goals)
```

续跑使用相同的日志、运行编号和目标。缺少目标字段的旧日志按 `ore` 读取，指定另一目标会返回 `mine_descent_objective_changed`。

每次按同帧可通行格核查路线，写入前再读当前控制、资源、目标和路线。已有梯子无可证路线时暂停。杂草清理使用 `mine_scythe`，由 `mining.weeds` 确认阻挡物，以 `mining.scythe` 绑定背包槽、物品、伤害和耗能。普通镰刀遇到耐久 2 的杂草可分次扫掠，按预计次数预留动作预算。`weed_damaged` 只在原生回执和新帧都证实同一株耐久下降时结案，随后重算路线。一次扫掠可影响多格，清掉目标不能证明后续格可通。缺清草证据返回 `mine_descent_weed_clearance_unavailable`。同帧路线不完整时保留未核实。

领取使用 `observe.mining.rewards` 提供的当前访问、目标 ID 和站位。`mine_reward` 完成后同时核对原生消费回执、原对象状态与背包净增。实机运行要求能读取奖励候选及 `mine_survival` 已警戒，保护生命阈值覆盖当前计划留量，租约剩余至少覆盖一次原生调用。宿主可在无待结动作时续租后恢复。保护打断的旧操作仍保留原编号和回执，疑似生效的写入未核实时暂停。策略不会代为申请租约、购买食物、传送或重发待结动作。

恢复时，原编号的原生 `cancelled/mine_survival_interrupted` 可证明动作没有触发。原生附带状态时须与零敲击、无领取一致，且背包须保持不变。`unknown/mine_survival_interrupted` 要以零敲击结案，原回执须明确提供 `after.node_strike = "not_invoked"`。两种回执都要求同存档、同农夫、同会话、同矿层访问、同节点和耐久，以及更新控制代次下的警戒状态。带明示未敲击证据的回执允许核对原生记录的背包净增，或在同访问的连续快照中以地面掉落减量核对同物品、品质和数量的入包增量。这些物品不计入旧采矿动作的收益。缺原生证明或存在无法解释的背包变化时仍暂停。通过核验后用新帧重新决策，原请求计入动作预算，零敲击不占敲击预算。

82 层旧记录的金矿点剩余耐久为 4，原回执为 `unknown`、零敲击，缺少 `node_strike`。用只读日志副本重放时，旧回执保持待核。以新桥回执契约构造对照时，临近怪物仍令宿主暂停，随后有地面快照对应的纤维和树液增量可以核验；末帧无法归因的铜矿增量仍令宿主暂停。此次为离线重放。

82 层另一笔在 `(13, 25)` 的采矿已敲击两次，原生回执确认破石及一块石头入包，紧接着保护在空闲时进入防御。宿主在同一访问中用防御帧核对原生回执与背包，然后只读等待带 `recovered_epoch` 的恢复警戒帧。原节点、控场、背包或代次有疑义时暂停。合成时序验证恢复后继续下层，原实测随后撤退，未观察到同层恢复警戒。

83 层在 `(3, 25)` 的另一次开采于掉落确认入包前被打断。原回执记录两次敲击、节点消失和石头掉落 GUID。同一矿层访问的新帧再次确认节点已消失。宿主用同日志中的 `recovered_epoch` 逐段核对保护自然恢复，确认后仅把两次敲击计入预算，入包状态保持未知，原回执保留 `unknown`。控制链不完整时暂停且不送出下一动作。原日志离线回放保留了 83 层回执并规划不同矿点，继续到 85 层的验证来自合成夹具。

80 至 85 层联测使用合成观测与原生形状回执。81 层回归从运行记录提取脱敏地形，保留入口、梯子、普通石和杂草阻隔。领取、保护、清草和整段连续下层的实机效果仍需分别验证。

宿主可用 `max(1, ceil(remaining_durability / hit_damage))` 估算敲击上界，并与敲击预算、体力及返程时间对照。矿层访问、工具或耐久发生变化后先重新读取。是否腾出可走地块仍须检查动作回执和新一帧碰撞证据。

无界面专项用隔离程序集验证原版对象耐久、首镐次序、额外威力、未知工具、重复读取和访问变更。

接入共用 `compare_route` 后，采掘动作在当前访问里对照同帧 `route_passable`、目标相邻格和原版可破石。仅在已观察到绕行且清障估算更省时，才发出第一个 `mine_node` 清障。当前工具未知、缺同帧证据或预算不足时，原采掘动作交给原版寻路。拾取和返大厅仍由原版路径执行。

计入候选清障的总敲击与体力，并为目标采掘和每次清障各保留 40 游戏分钟。矿井行程另为返大厅保留 40 分钟。同一日志用原版回执核算每次清障的实际敲击与入包，清完一块就读新帧重算。断线时可核对已保存的回执；回执缺失则暂停，原操作不会重发。当前执行器在原版只改变节点、未产生其他可见变化时保持暂停，矿井报告仍核算经回执和后态验证的敲击。合成长绕路 16 步、4 秒，清障路线 4 步、约 2.7 秒的评分含体力权重，短绕路保留。实机路径和时间尚待复验。

复跑无界面专项时，`STARDEW_GAME_DIR` 指向隔离的游戏程序集目录。

```sh
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet build tests/bridge/MineClearance/MineClearance.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR"
dotnet tests/bridge/MineClearance/bin/Release/net6.0/MineClearance.dll "$STARDEW_GAME_DIR" mods/AgentControl/bin/Release/net6.0/AgentControl.dll
```

## 复跑

以 Release 构建 `mods/AgentControl/AgentControl.csproj` 和 `tests/live/fixtures/p9/P9Fixture.csproj`。在隔离游戏副本加载两个模组。在标题画面的 SMAPI 控制台执行 `p9_fixture_create`，创建名为 `P9Test` 的专用档。启动游戏时设置 `STARDEW_P9_FIXTURE_REQUEST`，让实机测试可准备确定的节点、怪物和背包状态。原版交互和入包由 AgentControl 执行。

```bash
uv run --locked pytest -m 'not live'
STARDEW_BRIDGE_PORT=29881 STARDEW_P9_LIVE=1 \
  STARDEW_P9_FIXTURE_REQUEST=/tmp/stardew-p9-fixture-request \
  uv run --locked pytest -m live tests/live/test_mining.py -v
```

可设置 `STARDEW_P9_EVIDENCE` 将实机回执追加到本地 JSON Lines 文件。原始回执含会话与实例标识，提交证据前移除这些标识与本地路径。

## 实机结果

| 场景 | 实际结果 |
| --- | --- |
| 入层与访问标识 | 从矿井入口进入第 1 层，再经梯子到第 2 层。旧第 1 层节点请求返回 `stale_mine_visit`。回到入口后，同坐标的旧入口请求同样被拒绝。未出现的转场目标返回 `mine_transition_missing`。 |
| 采掘 | 第 1 层铜矿节点敲击 1 次后消失，体力从 270 降至 268，原版领取路径确认 2 个铜矿石 `(O)378` 入包，背包净增量与回执一致。同号重试返回原结果。 |
| 地面拾取 | 满包时，指定钻石 GUID 仍在地上，返回 `inventory_full`。腾出一格后，原版领取确认同一来源消失，钻石 `(O)72` 恰好入包 1 个。同号重试返回原结果。 |
| 战斗与停止 | 第 2 层生命值为 10、下限为 20 时原地停止，攻击次数为零。恢复后通过一次原版挥剑和一次躲避击败目标，结束时生命值为 96。另测 1 秒超时及 F8 接管，接管后目标生命值保持在回执核对值。 |
| 撤离与电梯 | 在第 2 层通过原版梯子确认菜单返回入口 `Mine (23, 8)`。电梯拒绝前往尚未解锁的第 10 层，并实际抵达已解锁的第 5 层 `UndergroundMine5 (10, 6)`。 |
| 转场中断与受阻 | 走向入矿口期间触发 F8，回执为 `player_takeover`，仍在入口层。堵住入口相邻格后返回 `unreachable`，农夫没有切层。 |

AgentControl Release 构建为 0 警告、0 错误。108 项离线测试通过，4 项 P9 实机用例通过。本轮实机范围为 macOS 单人普通矿井。
