# 姜岛金核桃实机验收记录

- **游戏与环境**：原版《星露谷物语》1.6.15（macOS arm64）、SMAPI 4.5.2、AgentControl 0.12.0（`.NET 10.0.405 SDK` Release 构建，0 错误 0 警告）、独立隔离 `XDG_CONFIG_HOME` 与专用端口 `29891`、专用测试档 `WalnutTest`（[WalnutFixture](../../tests/live/fixtures/walnuts/Fixture.cs)）。
- **验证入口**：命令行 `stardew-walnuts check` / `stardew-walnuts run --execute`、以及真实 MCP stdio 客户端调用 `stardew-mcp --backend live` 的 `walnut_status` 与 `walnut_collect`。

## 实机已通过场景汇总

| 场景 | 工具/方式 | 实机前后核桃数 | 验证结果 |
| --- | --- | --- | --- |
| 背包缺件审计 | `stardew-walnuts --scope fast_auto check` | `0 → 0` | 仅带锄头与水壶时准确返回 `agent_recommendation: "fetch_missing_items"` 及全部 20 项缺件（弹弓、弹药、斧头、炸弹、香蕉、宝石、长笛块、11 件化石等），识别出已有锄头/水壶。 |
| 补齐备货 + 跳过已收集项 | `stardew-walnuts --scope fast_auto check` | `1 → 1` | 预置 `Bush_IslandSouth_31_5` 为已收集后，返回 `ready_to_run`、`missing_items_fast_auto: []`、`collected_entries: 1`。 |
| 南部 + 东部 + 雷欧树屋 + 香蕉祭坛 + 宝石鸟祭坛 + 自动解锁树屋鹦鹉 | `stardew-walnuts --scope all_ready run --execute` | `1 → 12`（`+11`） | 自动跳过南部已收集树丛；自动关闭首次金核桃弹窗；实机完成东部树丛 (+1)、树屋砍树 (+1)、香蕉祭坛 (+3)、祭坛隐藏树丛 (+1)、宝石鸟四方祭坛 (+5)，并自动扣 1 颗核桃解锁 `leo_hut` 鹦鹉。 |
| 自动推进过场 + 姜岛北部 + 自动解锁西部海龟 + 姜岛西部 + 沉船船长室 | `stardew-walnuts --scope fast_auto run --execute` | `12 → 36`（`+24`） | 自动经 `event_choose` 推进雷欧过场；清扫北部树丛/埋藏点/日记残页 `#10` (+10)；自动花 10 颗核桃解锁 `west_turtle` 海龟；自动进入西部清扫树丛/埋藏点/日记残页 `#4` 与 `#6`/沉船船长室 `CaptainRoom` (+14)；体力耗尽触发安全暂停 `energy_low`（随后已补入奶酪自动补体力）。 |
| 北部弹弓射树 | `WalnutRunner`（`slingshot_tree`） | `0 → 1`（`+1`） | 自动装填石头弹药并站至 `(58, 16)` 向上发射弹丸，首枪命中 `(58, 9)` 树顶金核桃。 |
| 西部沙地鼠（打地鼠） | `WalnutRunner`（`sand_duggy`） | `1 → 2`（`+1`） | 站在 3 格逃逸半径外使用升级水壶直接命中 `SandDuggy`。 |
| 炸弹爆破考古巨石 + 考古帐篷 2 份问卷 + 11 件化石捐赠与领奖 | `WalnutRunner`（`bomb_boulder` + `field_office_*`） | `0 → 13`（`+13`） | 实机在 `(21, 48)` 放炸弹后撤并确认 `caveOpened = true`；进入 `IslandFieldOffice` 完成花朵 (22) 与海星 (18) 问卷 (+2)、捐赠全套 11 件化石并自动领取 `uncollectedRewards` (+11)，0 失败。 |
| 饕餮青蛙 3 轮成熟作物验收 | `WalnutRunner`（`gourmand_melon/wheat/garlic`） | `+15` | 依次触发甜瓜、小麦、大蒜验收过场并领取全部 15 颗金核桃。 |
| 东南部埋藏点 + 海盗湾埋藏点 + 雨天美人鱼长笛演奏 | `WalnutRunner`（`mermaid_song` + 埋藏点） | `+7` | 雨天在东南部自动摆放 5 块长笛块 `(O)464`、调音至 `200/1100/900/500/700` 并横向走过触发美人鱼演奏 (+5)，同时挖出东南部 (+1) 与海盗湾内部 (+1) 埋藏核桃。 |
| 海盗湾飞镖小游戏 3 连胜 | `WalnutRunner`（`pirate_darts`） | `13 → 16`（`+3`） | 偶数晴夜 20:10 后自动开局并驱动原版 `Darts` 小游戏精准收尾至 0 分，连续赢取全部 3 颗飞镖核桃。 |
| 真实 MCP stdio + 西部水晶洞 5 轮音符记忆 | `stardew-mcp --backend live`（`walnut_status` + `walnut_collect`） | `0 → 3`（`+3`） | 经独立 MCP stdio 客户端调用 `walnut_status` 确认齐备，一键调用 `walnut_collect(walnut_ids=["crystal_cave"])`，40.51 秒内 0 失败完成全部 5 轮音符记忆。 |

## 待后续实机补充验证的项

以下场景的 C# 与 Python 处理器已全部实现且通过 0 错误构建与离线回归，受限于随机掉落或跨镇日程，后续可在对应存档条件补充专项实机日志：

- 火山地牢 1–9 层随机掉落池（`VolcanoMining` / `VolcanoMonsterDrop` / `VolcanoBarrel` / `VolcanoNormalChest` / `VolcanoRareChest` 共 17 颗）与 10 层锻造炉 2 树丛；
- 伯迪「海盗的妻子」跨镇 6 NPC 交换链（5 颗）；
- 重复活动掉落池（姜岛钓鱼 5 颗 + 海星潮汐池 1 颗、贻贝矿石 5 颗、虎纹史莱姆 1 颗、姜岛收获作物 5 颗、铁匠铺首颗金色椰子 1 颗）；
- 姜岛北部中段高台暗道 2 树丛（`45_38`, `47_40`）与火山内水道出口树丛（`13_33`）需后续补充暗道入口中继寻路点。
