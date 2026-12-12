# P6 跨日农场验收

环境为 macOS 26.6.2、星露谷物语 1.6.15 build 24356、SMAPI 4.5.2、AgentControl 0.5.0。通过独立 SMAPI 实例、独立回环端口与临时标准单人农场运行。实机用例通过 stdio 调用 MCP；保存与结算由游戏执行。测试模组只负责准备起始存档状态。

| 项目 | 实机读数 | 仍待验证 |
| --- | --- | --- |
| 整场查询与作物资料 | 原版标准农场第一页能读到成熟作物；第二页与首页采样标识一致。收获后旧游标返回 `snapshot_changed`。原版 `Data/Crops` 读出防风草在春季生长，成熟需 4 天。开放温室和姜岛西部后，三处农区的分页明细逐项加总等于各区与全场摘要。 | — |
| 清理与照料 | 树枝能清除，错误的石块类型被拒绝。树枝消失时出现 5 个碎屑，背包未立即增加。大树桩拒绝基础斧。野山葵 `(O)16` 拾取 1 份，背包满时保留地上的物品。普通肥料从 5 份减到 4 份，重复施肥报告目标已满足。空水壶补到 40，再试装水不改变读数。两格批量浇水在体力耗尽时报告首格已完成、第二格仍干。镰刀收割小麦后生成地面碎屑，最终复跑产生 1 个碎屑，背包增量仍为 0。 | — |
| 制作与烹饪 | 扣 50 木材制作 1 个木箱，再试返回缺 50 木材；在升级后农舍的厨房用冰箱中 1 枚蛋烹饪 1 份煎蛋，背包原先没有蛋。 | — |
| 加工 | 1 株防风草进入果酱罐，确认状态为加工中，原版计时 4000 分钟。重复投料被拒绝，提前取货不可用。过夜后取出 1 个腌菜 `(O)342`，再次取货报告空罐。满背包返回 `inventory_full`，成品仍留在罐内。 | — |
| 动物 | 指定奶牛的抚摸标记变真，干草 5 → 4 且饲槽由空转满，挤奶获得 1 份牛奶 `(O)184`。重复抚摸与添草均报告当天已满足。 | — |
| 订单 | 铜斧升级报价 2000 金，钱包 10000 → 8000，扣 5 铜锭，挂单显示剩余 2 天。两次原版过夜后可领，铜斧入包 1 把，挂单清空。原版木匠界面在 `Farm (58,22)` 下单鸡舍，扣 4000 金、300 木材和 100 石头。日序 0 剩余 3 天，日序 3 在同一坐标完工。受阻位置的订单未扣资源。 | — |
| 出货与过夜 | 出货 1 个腌菜，同一个操作编号重试得到原回执；重开 MCP 后同日重发返回 `shipping_changed`，背包第二件保留。隔日回农场重发返回 `stale_day`。原版结算收入 120，钱包 500 → 620，出货箱清空。 | 重新加载同一存档后的回放。 |

跨日用例的排序由游戏日期控制。实得在日序 1、2、3 完成三次加工过夜，日序 4 结算。农舍入口通过原版建筑门交互，床和结算界面按宿主动作执行。出货提交使用当前 `day`、`source_slot`、`item_id`、`quality`、`quantity` 和该品质的 `expected_shipped`。

## 复跑

AgentControl 与 P6Fixture 的 Release 构建均为 0 警告、0 错误。回归有 97 项离线用例通过。19 个 P6 实机用例按下表分别准备并执行。Windows 和游戏重载路径仍待复验。

用 [测试模组](../../tests/live/fixtures/p6/Fixture.cs) 准备专用存档。复制游戏与 Mod 目录，AgentControl 使用独立端口，SMAPI 的配置与存档使用单独根目录。启动后在 SMAPI 控制台逐条执行，等每条完成再输入下一条。

| 用例 | 控制台准备 | 环境变量 |
| --- | --- | --- |
| 收获、加工和跨日结算 | `p6_fixture create`、`p6_fixture setup` | `STARDEW_P6_LIVE=crossday` |
| 木箱 | `p6_fixture setup` | `STARDEW_P6_LIVE=craft` |
| 煎蛋 | `p6_fixture kitchen`，加载升级后的地图后再次执行 | `STARDEW_P6_LIVE=cooking` |
| 清枝和施肥 | `p6_fixture setup`、`p6_fixture clear` | `STARDEW_P6_LIVE=field` |
| 用尽肥料后复核 | `p6_fixture create`、`p6_fixture fertilizer_retry` | `STARDEW_P6_LIVE=fertilizer_retry` |
| 单格除草 | `p6_fixture create`、`p6_fixture weeds` | `STARDEW_P6_LIVE=weeds` |
| 原版镰刀挥砍 | `p6_fixture create`、`p6_fixture scythe_sweep` | `STARDEW_P6_LIVE=scythe_sweep` |
| 全农区分页 | `p6_fixture regions` | `STARDEW_P6_LIVE=regions` |
| 体力不足批量浇水 | `p6_fixture batch` | `STARDEW_P6_LIVE=batch` |
| 重连和隔日防重发 | `p6_fixture ship_reconnect` | `STARDEW_P6_LIVE=ship_reconnect` |
| 镰刀收获 | `p6_fixture scythe` | `STARDEW_P6_LIVE=scythe` |
| 装水 | `p6_fixture water` | `STARDEW_P6_LIVE=water` |
| 采集及满背包 | `p6_fixture forage` 或 `p6_fixture forage_full` | 对应 `forage` 或 `forage_full` |
| 大树桩工具等级 | `p6_fixture clump` | `STARDEW_P6_LIVE=clump` |
| 加工取货满背包 | `p6_fixture machine_full` | `STARDEW_P6_LIVE=machine_full` |
| 奶牛照料 | `p6_fixture animals` | `STARDEW_P6_LIVE=animals` |
| 鸡舍订单 | `p6_fixture building`、`p6_fixture carpenter_menu` | `STARDEW_P6_LIVE=building` |
| 鸡舍完工 | 成功下单后执行 `p6_fixture farm` | `STARDEW_P6_LIVE=building_days` |
| 铜斧升级 | `p6_fixture blacksmith`、`p6_fixture blacksmith_menu` | `STARDEW_P6_LIVE=upgrade` |
| 铜斧到期 | 铜斧下单后执行 `p6_fixture farm` | `STARDEW_P6_LIVE=upgrade_days` |
| 铜斧领取 | 到期后执行 `p6_fixture blacksmith_collect` | `STARDEW_P6_LIVE=upgrade_collect` |

在 macOS 的 Stardew Valley 1.6.15 build 24356、SMAPI 4.5.2 隔离农场中，旧版对普通杂草返回 `obstacle_remains`。修复后 `farm_clear` 用普通镰刀清掉指定的普通杂草和单株草丛，相邻杂草保留，重复提交同号请求返回原回执。树枝清理和施肥用例也通过。

同一环境使用 AgentControl 0.10.0 复跑施肥。首次调用将普通肥料 `(O)368` 从 1 份减到 0 份。用新操作编号复核 `Farm (64,16)` 时，修复前返回 `fertilizer_missing`，修复后返回 `already_satisfied`，回执数量仍为 0。用空格位尝试给未施肥的 `Farm (63,15)` 施肥仍返回 `fertilizer_missing`。该场景和原有清枝、施肥场景各通过 1 项。

`farm_scythe` 接收一个农场目标格，农夫走到相邻格并朝目标挥一次镰刀。`swept_tiles` 记录这刀各帧的原版扫掠范围，`cleared` 记录移除的物件和草丛，`outside_target` 记录目标格外发生变化的格子。原版镰刀也可能影响扫掠范围里的可收割作物。

macOS 隔离实机确认，一次调用清掉瞄准格和相邻杂草，远处的对照杂草仍在。重试同一操作编号返回相同回执。

```sh
uv run --locked pytest -m 'not live'
uv run --locked pytest -m live tests/live/test_homestead.py -q -s
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet build tests/live/fixtures/p6/P6Fixture.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
```

已知实现范围包括原版背包及农舍冰箱、原版加工对象、手摘收获、指定饲槽饲料、挤奶桶或剪刀收取，以及普通木匠建造和铁匠工具升级。镰刀类收获有独立原版路径，回执区分入包和掉落。建筑升级蓝图和魔法建造不在本次实机范围。

[P6 路线图](../mcp-roadmap.md#p6) · [能力表](../capabilities.md)

## 普通木箱放置

`chest_place` 使用 `target`、`source_slot`、`item_id: "(BC)130"` 和观测到的 `quality`。农夫在同图走近目标，原版检查拒绝被占用或无法放置的格位。放置后回执记录来源栏位前后数量及新箱的 `object_id`，再用 `observe`、`interact` 和 `chest_transfer` 核对存取。沿用同一操作号和原参数重试。换操作号投向已放箱的格位返回 `placement_blocked`。

砍树用 `farm_clear(obstacle="tree")`，倒下的树仍可能留下树桩并返回 `obstacle_remains`。`observe.pickups` 会按原版掉落实体列出可识别的木材碎块。用 `move_to` 走到其 `target` 附近，等待原版拾取，再读背包中 `(O)388` 的实得增量。地面数量和 `new_debris` 都只反映掉落。背包至少收到 50 木后，`farm_craft(recipe="Chest", cooking=false)` 才能扣 50 木制作一只普通木箱。

在加载 P6Fixture 和新版 AgentControl 的独立标准农场，用新建的 `P6Test` 农夫执行 `p6_fixture chest_place`。夹具只准备树和放置测试格，一开始背包须无木材与木箱。用下列命令复跑；本轮仅收集用例，隔离实机仍待验证。

```sh
STARDEW_M1_LIVE=chest_place uv run --locked pytest -m live tests/live/test_homestead.py -k wooden_chest
```


## 采木通路的无界面回归

使用与隔离引用程序集架构一致的 .NET 6 运行时。测试在内存构造原版农场、工具和物件，校验原版角色碰撞、清障前物件与工具复核，以及半径 16 的地块采样耗时。计时覆盖地块部分，不含整帧观测和实际移动。

```sh
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet build tests/bridge/FarmRoute/FarmRoute.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR"
dotnet tests/bridge/FarmRoute/bin/Release/net6.0/FarmRoute.dll "$STARDEW_GAME_DIR" mods/AgentControl/bin/Release/net6.0/AgentControl.dll
```
