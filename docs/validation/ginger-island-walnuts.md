# 姜岛金核桃实机验收记录

- **游戏与环境**：原版《星露谷物语》1.6.15（macOS arm64）、SMAPI 4.5.2、AgentControl 0.12.0（`.NET 10.0.405 SDK` Release 构建，0 错误 0 警告）、独立隔离 `XDG_CONFIG_HOME` 与专用端口 `29891`、专用测试档 `WalnutTest`（[WalnutFixture](../../tests/live/fixtures/walnuts/Fixture.cs)）。
- **验证入口**：命令行 `stardew-walnuts check` / `stardew-walnuts run --execute --auto-sleep`、以及真实 MCP stdio 客户端调用 `stardew-mcp --backend live` 的 `walnut_status` 与 `walnut_collect`。

## 完整连续实机跑测记录（0 起步、零中途跳转）

### 连续跑测 v8（`prepare_fresh_full`，`IslandSouth (21, 35)` `0 / 130` 起步）

- **启动命令**：`stardew-walnuts --scope all run --execute --auto-sleep --max-days 8 --max-actions 1800 --stop-at 2330`
- **起点状态**：`golden_walnuts_found = 0`、`golden_walnuts_balance = 0`，全部 5 只主干鹦鹉均未解锁，Day 112（第 2 年春季第 1 天）`06:00` 姜岛雨天，无任何中途传送。
- **连续实机结果**：单次连续运行达成 **`0 → 80 / 130`**，自动按序解锁 **全部 5 只主干鹦鹉**（`leo_hut` → `west_turtle` → `dig_site_bridge` → `farmhouse` → `resort`），并实现以下关键全链路实机闭环：
  1. **南部 + 东部 + 雷欧树屋 + 宝石祭坛 + 东北孤立高台**：自动清扫 `IslandEast`、`IslandHut`、`IslandShrine`（香蕉祭坛 `+3`、宝石鸟四方祭坛 `+5`），自动解锁 `leo_hut` 与 `west_turtle`，并由 `IslandNorth (43, 90) -> IslandSouth (27, 1)` 实机首通孤立高台树丛 `Bush_IslandSouth_31_5` 后安全返回 `IslandNorth`。
  2. **姜岛北部全清（含全部 4 类原版隐藏地形）**：
     - 火山西侧熔岩水道：`VolcanoDungeon0` 自动冷却岩浆河至西侧秘密出口 `(6, 50) -> IslandNorth (12, 31)`，连续采集 `Bush_IslandNorth_13_33` 与 `Bush_IslandNorth_5_30` 后经 `VolcanoDungeon0 (6, 48)` 安全退回 `IslandNorth` 主区；
     - 悬索桥高台：自动解锁 `dig_site_bridge` 后穿过挖掘场北侧暗道，沿 `SuspensionBridge(38, 39)` 东行采齐 `Bush_IslandNorth_45_38` 与 `Bush_IslandNorth_47_40`，再西行安全返回；
     - 挖掘场与考古帐篷：自动清草掘出 `Buried_IslandNorth_19_39`、贴近 2 格宽树丛右侧采集 `Bush_IslandNorth_4_42`、炸弹爆破 `field_office_boulder`、完成全部 2 份问卷与 11 件化石捐赠领奖（`+13`）；
     - 火山前弹弓射树 `slingshot_tree`、日记残页 `#10` 均一次通过。
  3. **姜岛西部全清 + 自动过夜续跑 + 度假村 + 东南部 + 饕餮青蛙**：
     - 自动解锁 `farmhouse`，自动清障采集 `Bush_IslandWest_64_30`，8 邻对角站位采集 `Bush_IslandWest_15_3`，自动递增 `swingTicker` 砸碎 `ResourceClump(672)` 巨石后掘出 `Buried_IslandWest_43_74`；
     - 连续收齐沉船船长室 `Bush_CaptainRoom_2_4`、沙地鼠 `SandDuggy`、水晶洞 5 轮音符 `IslandWestCavePuzzle (+3)`、日记残页 `#4` 与 `#6`；
     - 自动解锁第 5 只主干鹦鹉 `resort`，于 Day 112 `23:30` 自动回 `IslandFarmHouse` 睡觉推进至 Day 113 `06:00` 并无缝续跑；
     - Day 113 自动进入 `IslandSouthEast` / `IslandSouthEastCave` 收齐埋藏核桃，并完成饕餮青蛙 3 轮成熟作物验收（`IslandGourmand1/2/3`，`+15`，总计 `80 / 130`）。
  4. **跨镇伯迪任务链实机启动**：在 `80 / 130` 后自动与 `IslandWest` 伯迪对话拿到 `(O)864` → 自动乘船返航鹈鹕镇 → 找到肯特交接获得 `(O)865`。
  5. **v8 尾段暴露的 4 项问题与已落盘修复**：
     - `pool_island_farming` 因未过滤镰刀收获作物（小麦）导致在 `(81, 52)` 重复空采耗尽 1800 步上限 → 已过滤 `HarvestMethod.Scythe` 并校验 `dirt.crop is null`；
     - `tide_pool_fish` / `island_fishing` 需先 `move_to(stand_x, stand_y)` 再调 `fish_once` → 已在 `runner.py` 补齐；
     - `birdie_quest` 遇 `Saloon` 12:00 前未开门报 `exit_closed` → 已改为按游戏时刻退避重试，不再永久跳过；
     - `pool_tiger_slime` / `volcano_dungeon` 怪物攻击改为原生 `location.damageMonster(...)` 精确判定伤害。

## 专项实机已通过场景汇总（含独立验证与真实 MCP stdio）

| 场景 | 工具/方式 | 实机前后核桃数 | 验证结果 |
| --- | --- | --- | --- |
| 背包缺件审计 | `stardew-walnuts --scope fast_auto check` | `0 → 0` | 仅带锄头与水壶时准确返回 `agent_recommendation: "fetch_missing_items"` 及全部 20 项缺件。 |
| 补齐备货 + 跳过已收集项 | `stardew-walnuts --scope fast_auto check` | `1 → 1` | 预置已收集核桃后返回 `ready_to_run`、`missing_items_fast_auto: []`、`collected_entries: 1`。 |
| 雨天美人鱼长笛演奏 | `WalnutRunner`（`mermaid_song`） | `+5` | 雨天自动摆放 5 块长笛块 `(O)464`、调音至 `200/1100/900/500/700` 并横向走过触发演奏 (+5)。 |
| 海盗湾飞镖小游戏 3 连胜 | `WalnutRunner`（`pirate_darts`） | `13 → 16`（`+3`） | 偶数晴夜 20:10 后自动开局并驱动原版 `Darts` 精准收尾至 0 分，连赢 3 局 (+3)。 |
| 铁匠铺首颗金色椰子 | `WalnutRunner`（`golden_coconut`） | `+1` | 在 `Blacksmith` 柜台扣 25g 与 1 颗金色椰子并标记 `GoldenCoconut` (+1)。 |
| 贻贝矿石掉落 | `WalnutRunner`（`pool_mussel_nodes`） | `+1` | 在 `IslandWest` 海滩自动寻矿并敲击 `(O)25` 产出 `MusselStone` 金核桃。 |
| 真实 MCP stdio + 西部水晶洞 5 轮音符记忆 | `stardew-mcp --backend live`（`walnut_status` + `walnut_collect`） | `0 → 3`（`+3`） | 经独立 MCP stdio 客户端调用 `walnut_status` 确认齐备，一键调用 `walnut_collect(walnut_ids=["crystal_cave"])`，40.51 秒内 0 失败完成全部 5 轮音符记忆。 |

## 待后续实机补充验证的项

以下尾段随机池与跨镇场景的修复与 C#/Python 实现均已落盘并通过 0 错误编译与全套离线回归，受限于 v8 农田步数循环耗尽后尚未进入尾段循环，后续可基于本次修复后版本继续跑通 `80 → 130` 完整多日实机终验：

- 火山地牢 1–9 层连续推层随机掉落池（`VolcanoMining` / `VolcanoMonsterDrop` / `VolcanoBarrel` / `VolcanoNormalChest` / `VolcanoRareChest` 共 17 颗）与 10 层 `Caldera` 2 树丛及自动返回 `IslandNorth`；
- 伯迪「海盗的妻子」后半段跨镇交换（格斯 → 巴士往返沙漠桑迪 → 乔治 → 法师 → 威利 → 回岛交付伯迪，共 5 颗）；
- 海星潮汐池（`tide_pool_fish`，补齐 `move_to` 后）及姜岛钓鱼（5 颗）、虎纹史莱姆（改用 `damageMonster` 后）、农田随机池（过滤小麦后，5 颗）在单次多日连跑中的完整收尾。
