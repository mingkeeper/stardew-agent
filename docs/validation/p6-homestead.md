# P6 跨日农场验收

环境为 macOS 26.6.2、星露谷物语 1.6.15 build 24356、SMAPI 4.5.2、AgentControl 0.5.0。通过独立 SMAPI 实例、独立回环端口与临时标准单人农场运行。实机用例通过 stdio 调用 MCP；保存与结算由游戏执行。测试模组只负责准备起始存档状态。

| 项目 | 实机读数 | 仍待验证 |
| --- | --- | --- |
| 整场查询与作物资料 | 原版标准农场第一页能读到成熟作物；第二页与首页采样标识一致。收获后旧游标返回 `snapshot_changed`。原版 `Data/Crops` 读出防风草在春季生长，成熟需 4 天。 | 已开放温室和姜岛西部的合计与明细；未解锁区域边界。 |
| 清理与照料 | 树枝能清除，错误的石块类型被拒绝。树枝消失时出现 5 个碎屑，背包未立即增加。普通肥料从 5 份减到 4 份，重复施肥报告目标已满足。 | 工具等级不足、背包满、捡入资源的实机对照。装水及批量体力不足实机复验。 |
| 制作与烹饪 | 扣 50 木材制作 1 个木箱；在升级后农舍的厨房扣 1 枚蛋烹饪 1 份煎蛋。 | 冰箱供料与缺料清单实机复验。 |
| 加工 | 1 株防风草进入果酱罐，确认状态为加工中，原版计时 4000 分钟。重复投料被拒绝，提前取货不可用。过夜后取出 1 个腌菜 `(O)342`，再次取货报告空罐。 | 满包的原版取货路径。 |
| 动物 | 已实现读取个体、抚摸、添干草和工具收取产物。 | 奶牛和饲槽实机验证。 |
| 订单 | 铜斧升级报价 2000 金，钱包 10000 → 8000，挂单显示剩余 2 天。测试中的第一个鸡舍位置被引擎拒绝，资源未扣。 | 清空建造位置后下单、完工，以及铜斧到期领取。 |
| 出货与过夜 | 出货 1 个腌菜，同一个操作编号重试得到原回执；新编号仍用旧出货预期时不会再投入。原版结算收入 120，钱包 500 → 620，出货箱清空。 | 重启 MCP 和重新加载存档后的回放。 |

跨日用例的排序由游戏日期控制。实得在日序 1、2、3 完成三次加工过夜，日序 4 结算。农舍入口通过原版建筑门交互，床和结算界面按宿主动作执行。出货提交使用当前 `day`、`source_slot`、`item_id`、`quality`、`quantity` 和该品质的 `expected_shipped`。

## 复跑

用 [测试模组](../../tests/live/fixtures/p6/Fixture.cs) 准备专用存档。复制游戏与 Mod 目录，AgentControl 使用独立端口，SMAPI 的配置与存档使用单独根目录。启动后在 SMAPI 控制台逐条执行，等每条完成再输入下一条。

| 用例 | 控制台准备 | 环境变量 |
| --- | --- | --- |
| 收获、加工和跨日结算 | `p6_fixture create`、`p6_fixture setup` | `STARDEW_P6_LIVE=crossday` |
| 木箱 | `p6_fixture setup` | `STARDEW_P6_LIVE=craft` |
| 煎蛋 | `p6_fixture kitchen`，加载升级后的地图后再次执行 | `STARDEW_P6_LIVE=cooking` |
| 清枝和施肥 | `p6_fixture setup`、`p6_fixture clear` | `STARDEW_P6_LIVE=field` |
| 奶牛照料 | `p6_fixture animals` | `STARDEW_P6_LIVE=animals` |
| 鸡舍订单 | `p6_fixture building`、`p6_fixture carpenter_menu` | `STARDEW_P6_LIVE=building` |
| 铜斧升级 | `p6_fixture blacksmith`、`p6_fixture blacksmith_menu` | `STARDEW_P6_LIVE=upgrade` |

```sh
uv run --locked pytest -m 'not live'
uv run --locked pytest -m live tests/live/test_homestead.py -q -s
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
```

已知实现范围包括原版背包及农舍冰箱、原版加工对象、手摘收获、指定饲槽饲料、挤奶桶或剪刀收取，以及普通木匠建造和铁匠工具升级。镰刀类收获返回 `harvest_tool_required`。建筑升级蓝图和魔法建造不在本次实机范围。

[P6 路线图](../mcp-roadmap.md#p6) · [能力表](../capabilities.md)
