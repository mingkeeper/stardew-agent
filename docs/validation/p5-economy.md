# P5 物品、箱子与原版交易验收

环境为 macOS 26.6.2、星露谷物语 1.6.15 build 24356、SMAPI 4.5.2、AgentControl 0.4.0。以 MCP stdio 客户端连接隔离的游戏副本。测试使用春季第 1 天标准单人农场，普通箱放在 `Farm (63,15)`，农夫从 `Farm (64,15)` 出发。

## 买种存箱

从农场经巴士站和镇走到杂货店，读取防风草种子原版单价 20。资金不足的购买被拒绝。正常购买 5 粒，然后返回农场，把 5 粒存入指定箱子。

| 读数 | 出发 | 购买后 | 存箱后 |
| --- | ---: | ---: | ---: |
| 钱包 | 500 | 400 | 400 |
| 背包内种子 | 15 | 20 | 15 |
| 箱内种子 | 0 | — | 5 |

回环代理丢弃了一份原版 AgentControl 已生成的成功回执。同一 MCP 进程以相同操作编号补查，补查和显式重试都得到同一笔回执，金币只减少 100。最后关闭箱子，旧菜单 ID 返回 `stale_menu`。

## 故障与边界场景

| 场景 | 实得结果 |
| --- | --- |
| 品质、拆分与合并 | 同名防风草品质 0 和 2，分别按格读取。不同品质合并返回 `slot_blocked`，同品质拆分后可并回原堆。 |
| 装备与吃食物 | 鞋装入帽槽返回 `equipment_mismatch`，装入鞋槽后观测为 `(B)504`。吃掉一株普通防风草后数量 2 → 1，体力 200 → 225。 |
| 有限库存与出售 | 种子库存 2 → 1 → 0，超过可售数量及售罄后的请求返回 `sold_out`。出售普通防风草 1 株，钱包 460 → 495，原堆保留 1 株。等待原版出售动画结束，菜单报告可关闭。 |
| 满包与部分取出 | 满包时把非堆叠工具移到已占用格返回 `slot_blocked`。请求从箱取 5 粒，背包 998 → 999，箱内 10 → 9，实际转移 1 粒。再次取出返回 `inventory_full`。 |

## 构建与回归

AgentControl Release 构建为 0 警告、0 错误，94 项离线用例和 4 项 macOS 实机用例通过。另有 7 项既有实机只读、CLI 和 MCP 用例通过，2 项 P3 写入用例按配置跳过。

## 复跑

用 SMAPI 加载 AgentControl 0.4.0 和专用标准农场，配置 `STARDEW_GAME_DIR`、`STARDEW_BRIDGE_PORT`。开店场景在 09:30 左右起跑，背包中准备 15 粒防风草种子，钱包准备 500 金。背包用例准备两种品质的防风草及 `(B)504`，留一个空格，体力设为 200。满包用例在箱中放 10 粒种子，背包放 998 粒并填满其余格。有限库存用例通过专用测试模组将当前原版杂货店的防风草种子条目设为 2 份，以复现真实引擎的有限库存路径。在测试模组的游戏线程回调中等待原版柜台打开，并对该临时存档设置以下初始状态。

```cs
var shop = (ShopMenu)Game1.activeClickableMenu;
var seed = shop.forSale.Single(item => item.QualifiedItemId == "(O)472");
var offer = shop.itemPriceAndStock[seed];
offer.Stock = 2;
offer.SyncedKey = "p5-fixture-parsnips";
offer.LimitedStockMode = (StardewValley.GameData.Shops.LimitedStockMode)0;
shop.itemPriceAndStock[seed] = offer;
Game1.player.team.synchronizedShopStock.UpdateLocalStockWithSyncedQuanitities(shop.ShopId, shop.itemPriceAndStock);
```

```sh
uv run --locked pytest -m 'not live'
STARDEW_P5_LIVE=roundtrip uv run --locked pytest -m live tests/live/test_economy.py -k purchase -s
STARDEW_P5_LIVE=inventory uv run --locked pytest -m live tests/live/test_economy.py -k consume -s
STARDEW_P5_LIVE=capacity uv run --locked pytest -m live tests/live/test_economy.py -k available_stack_space -s
STARDEW_P5_LIVE=sale uv run --locked pytest -m live tests/live/test_economy.py -k finite_stock -s
```

普通原版箱子和能直接入包的商店商品适用。原版配方、以物易物、购买脚本与自动领取效果由独立玩法处理。Windows 实机待复验。

[P5 路线图](../mcp-roadmap.md#p5) · [能力表](../capabilities.md)
