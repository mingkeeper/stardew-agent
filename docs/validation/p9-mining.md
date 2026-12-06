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
