# P8 钓鱼与蟹笼验收

## 工具入口

P8 写工具通过 `stardew-mcp --bridge agentcontrol` 接入。在 `observe` 中读取 `session_id` 和 `control_epoch`，给每次新操作分配新的 `operation_id`。遇到传输中断时，用相同操作编号和相同参数补查回执。

| 工具 | 输入与核对 |
| --- | --- |
| `observe` | 地格的 `walkable`、`fishable` 和蟹笼快照来自同一游戏帧。背包中的鱼竿返回配件槽类型和现有配件。钓鱼进行时返回 `fishing.phase`。 |
| `fishing_attach`、`fishing_detach` | 使用观察到的鱼竿栏位和 ID，指定配件槽。装饵转移该栏位的整叠鱼饵，装浮标转移一个。装卸回执给出数量和鱼竿后态。 |
| `fish_once` | 先站到选定位置，使站位和目标水格在同一行或列。传入 `stand_x`、`stand_y`、`target`、`rod_slot`、`rod_id`、`cast_power`（10–100）、`bite_timeout_seconds`（1–60）。实际落点不符时收竿，回执附落点。本次操作只抛一竿。 |
| `crab_pot_place`、`crab_pot_bait`、`crab_pot_collect` | 从相邻正交格操作。放置和装饵各扣一件指定栏位物品。收取前观察成熟状态和产物，随后核对背包增量及已清空的蟹笼。 |

`fish_once` 的 `after.phases` 记录本竿经过的步骤，`after.items` 只列已经实际进入背包的捕获物。若原版物品菜单仍需处理，回执返回 `items_pending`，并列出 `pending_items`。宝箱标记保留在 `after.treasure`。结果也会区分鱼逃脱、捕获鱼和捕获杂物。等待咬钩和小游戏中可用 F8 接管，持有控制权的 MCP 客户端也可调用 `stop`。

## macOS 实机记录

隔离存档在海滩 `(3, 20)` 向南满力抛竿，实际落到 `(3, 26)`。一轮的原版阶段依次为蓄力、抛竿、等咬钩、提竿、小游戏和收鱼。背包中品质 4 的 `(O)147` 实增 1 件，回执与前后快照一致。另一次独立运行捕获了品质 4 的 `(O)129`。

等待咬钩和小游戏各触发一次 SMAPI F8 事件。两个回执均为 `cancelled / player_takeover`，角色在新控制代次下走到相邻格。错误落点和咬钩超时也都恢复移动。随机宝箱及自然逃脱未作为必现用例复跑。

蟹笼用例验证了背包减 1 个蟹笼、地图出现空蟹笼、装饵减 1、原版日更生成产物、收取后背包增加实际产物且蟹笼清空。满包用例确认捕获物留在原版 `ItemGrabMenu`，背包数量保持原值。重复补查装配、单竿和收取回执时均未执行第二次。

最终结果为离线 **95 项通过**、P8 隔离实机 **7 项通过**。生产模组与夹具的 Release 构建均为 0 警告、0 错误。

## 复跑

使用星露谷 1.6.15 build 24356、SMAPI 4.5.2 和 AgentControl 0.6.0。以下命令构建生产模组和验收夹具。

```bash
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false
dotnet build tests/live/fixtures/p8/P8Fixture.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false
```

将两套 DLL 与各自的 manifest 放入隔离游戏副本的 `Mods/AgentControl` 和 `Mods/P8Fixture` 目录。在空的 `XDG_CONFIG_HOME` 下启动该副本，配置独立的 AgentControl 回环端口，并让游戏进程和测试共享一个临时路径 `STARDEW_P8_FIXTURE_REQUEST`。在 SMAPI 控制台依次执行 `p8_fixture create` 和 `p8_fixture shore`。等角色出现在海滩，再运行测试。夹具只在名为 `P8Test` 的专用存档准备道具、站位和原版蟹笼的每日更新。接管用例在主线程触发 SMAPI 的 F8 事件。

```bash
uv run --locked pytest -m 'not live'
STARDEW_P8_LIVE=1 STARDEW_BRIDGE_PORT=29784 \
  STARDEW_P8_FIXTURE_REQUEST="$STARDEW_P8_FIXTURE_REQUEST" \
  uv run --locked pytest -m live tests/live/test_fishing.py -v
```

可设置 `STARDEW_P8_EVIDENCE` 指向临时 JSON 文件，保存一次真实鱼入包的操作回执。
