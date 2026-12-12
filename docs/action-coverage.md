# 原版 1.6.15 操作覆盖审计

目标版本为 Windows 和 macOS 的原版 1.6.15 build 24356。已盘点条目按「地图或界面、手势、预期效果」计数。同一原版机制仅换物品 ID、格位、目的地或难度参数时合并。即使由同一个 MCP 工具执行，点按、蓄力、持续输入和多格扫掠也分别登记。观察、资料查询、批量编排和协议重试列为辅助能力，统计分母只计算玩家动作。

基线为包含 P7 的 `main` 提交 `adb3105`。表内的「实机通过」表示该行存在原版游戏断言记录，各证据页注明平台和桥版本。P7 和 P10 的证据来自合并前各自的 macOS 单人实测，合并版本及 Windows 待实机复跑。StarDojo 保留只读，假后端覆盖早期农场、导航及部分 P7 场景，P10 假后端的能力仍标为缺失。原版操作与界面分类参考 [桌面操作](https://stardewvalleywiki.com/Controls)、[节日](https://stardewvalleywiki.com/Festivals)、[家具](https://stardewvalleywiki.com/Furniture)、[矿车](https://stardewvalleywiki.com/Minecart) 和 [1.6 版本记录](https://stardewvalleywiki.com/Version_history)。

## 计数

| 范围 | 已盘点 | 实机通过 | 离线通过 | 受阻 | 计划 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 基线动作 | 68 | 58 | 1 | 3 | 6 |
| P7 新增动作 | 10 | 10 | 0 | 0 | 0 |
| P10 动作 | 59 | 40 | 4 | 3 | 12 |
| 合计 | 137 | 108 | 5 | 6 | 18 |

已有实机证据的覆盖率为 **108 / 137（78.83%）**。尚待盘点的范围见本文末尾，动作数量待逐项核定。

## 已有动作

缩写 **AC** 指 AgentControl，**F** 指 Python 假后端。此表把已记录的正向动作与仍缺证据的同类手势分开。测试用例与受阻说明见各行末列。

| ID | 地图或界面、手势 | 核对的结果 | MCP 工具与主要参数 | 适配器 | 状态与证据、失败原因 |
| --- | --- | --- | --- | --- | --- |
| A01 | 世界地图，持续方向输入 | 抵达同图格 | `move_to(target)` | AC、F | 实机通过 · [首个可玩版本](validation/p1-p3-mvp.md#2026-12-02-实机结果)，目标不可达或已阻挡 |
| A02 | 地图边界，踏入地图出口 | 沿出口切换地图 | `travel_to(target)` | AC、F | 实机通过 · [营业往返](validation/p4-navigation.md#实机证据)，出口关闭、越界 |
| A03 | 建筑门，点按 | 打开或进入已开放建筑 | `travel_to(target)`、`interact(target, object_id)` | AC、F | 实机通过 · [杂货店门禁](validation/p4-navigation.md#实机证据)，`exit_closed` |
| A04 | 柜台，点按 | 打开对应商店 | `interact(target, object_id)` | AC、F | 实机通过 · [原版柜台](validation/p4-navigation.md#实机证据)，对象或进路变化 |
| A05 | 对话，点按继续 | 对话翻页 | `menu_choose(menu_id, option_id)` | AC、F | 实机通过 · [双页对话](validation/p4-navigation.md#实机证据)，`stale_menu` |
| A06 | 问答，点按选项 | 提交原版取消选项 | `menu_choose(menu_id, option_id)` | AC、F | 实机通过 · [背包升级展台](validation/p4-navigation.md#实机证据)，`invalid_option` |
| A07 | 普通商店，点击关闭 | 返回世界 | `menu_close(menu_id)` | AC、F | 实机通过 · [原版柜台](validation/p4-navigation.md#实机证据)，`menu_not_ready` |
| A08 | 背包，拖动整堆 | 物品换格 | `inventory_move(source_slot, destination_slot, quantity)` | AC、F | 离线通过 · [假后端格位移动](../tests/test_mcp_server.py)，`slot_blocked` |
| A09 | 背包，分堆点按 | 数量分到新格 | 同 A08 | AC、F | 实机通过 · [品质与分堆](validation/p5-economy.md#故障与边界场景) |
| A10 | 背包，同品质叠加 | 合并且数量守恒 | 同 A08 | AC、F | 实机通过 · [品质与合并](validation/p5-economy.md#故障与边界场景)，异品质不可合并 |
| A11 | 装备栏，拖入装备 | 装备槽变更 | `inventory_equip(source_slot, item_id, equipment_slot)` | AC、F | 实机通过 · [装备与食用](validation/p5-economy.md#故障与边界场景)，`equipment_mismatch` |
| A12 | 世界地图，确认食用 | 物品减一，体力或生命变化 | `inventory_use(source_slot, item_id)` | AC、F | 实机通过 · [吃防风草](validation/p5-economy.md#故障与边界场景)，`not_consumable` |
| A13 | 箱子，点按开启 | 打开对应容器 | `interact(target, object_id)` | AC、F | 实机通过 · [买种存箱](validation/p5-economy.md#买种存箱)，箱子锁定或移动 |
| A14 | 箱子界面，存入 | 背包减少，箱子增加 | `chest_transfer(target, menu_id, direction, source_slot, quantity)` | AC、F | 实机通过 · [买种存箱](validation/p5-economy.md#买种存箱)，`stale_menu` |
| A15 | 箱子界面，取出 | 箱子减少，背包增加，支持部分转移 | 同 A14 | AC、F | 实机通过 · [满包部分取出](validation/p5-economy.md#故障与边界场景)，`inventory_full` |
| A16 | 商店，购买 | 支付并取得指定数量，有限库存递减 | `shop_buy(menu_id, offer_id, expected_unit_price, quantity)` | AC、F | 实机通过 · [买种与售罄](validation/p5-economy.md)，余额不足、`sold_out` |
| A17 | 商店，出售 | 物品减少，货币增加 | `shop_sell(menu_id, source_slot, expected_unit_price, quantity)` | AC、F | 实机通过 · [原版出售](validation/p5-economy.md#故障与边界场景) |
| A18 | 耕地，锄头点按 | 单格翻土 | `farm_till(target)` | AC、F | 实机通过 · [翻土前后](validation/p1-p3-mvp.md#2026-12-02-实机结果)，工具缺失、格不可耕 |
| A19 | 耕地，锄头蓄力 | 多格翻土 | 待适配蓄力与作用区 | — | 计划 · [桌面蓄力手势](https://stardewvalleywiki.com/Controls) |
| A20 | 已耕地，种子点按 | 作物出现，种子减一 | `farm_plant(target, seed_id)` | AC、F | 实机通过 · [播种前后](validation/p1-p3-mvp.md#2026-12-02-实机结果)，地块已有种植 |
| A21 | 已耕地，水壶点按 | 单格湿润，水量减一 | `farm_water(target)` | AC、F | 实机通过 · [浇水前后](validation/p1-p3-mvp.md#2026-12-02-实机结果)，`water_empty` 有离线场景 |
| A22 | 已耕地，水壶蓄力 | 原版范围多格湿润 | 待适配蓄力与作用区 | — | 计划 · [桌面蓄力手势](https://stardewvalleywiki.com/Controls) |
| A23 | 水边，水壶点按补水 | 水量增加至上限 | `farm_fill(target)` | AC | 实机通过 · [空壶补水](validation/p6-homestead.md) |
| A24 | 土地，施肥点按 | 肥料扣一，耕地记录变化 | `farm_fertilize(target, source_slot, item_id)` | AC | 实机通过 · [施肥](validation/p6-homestead.md) |
| A25 | 成熟作物，徒手点按 | 作物被采收，产物入包 | `farm_harvest(target)` | AC | 实机通过 · [收获与跨日](validation/p6-homestead.md) |
| A26 | 成熟作物，点按镰刀收取目标作物 | 小麦碎屑出现 | `farm_harvest(target)` | AC | 实机通过 · [P6 单株小麦](validation/p6-homestead.md)，镰刀多目标作物另行复验 |
| A27 | 农场，捡地面野生采集物 | 物品消失并入包 | `farm_clear(target, obstacle)` | AC | 实机通过 · [野山葵与满包](validation/p6-homestead.md) |
| A28 | 农场，斧点按树枝 | 障碍消失并生成碎屑 | 同 A27 | AC | 实机通过 · [树枝](validation/p6-homestead.md)，错误类型拒绝 |
| A29 | 农场，镰刀多格挥砍杂草 | 扫掠区内原版杂草清除 | `farm_scythe(target)` | AC | 实机通过 · [复跑证据](validation/p6-homestead.md#复跑)，目标格和相邻杂草消失，远处对照留存 |
| A30 | 农场，镐点按碎石 | 碎石消失并生成产物 | `farm_clear(target, obstacle)` | AC | 受阻 · [P6 用例](../tests/live/test_homestead.py)，只记录错误类型，需可清理碎石专用夹具 |
| A31 | 农场，重复斧劈树木或树桩 | 原版生命值变化或移除 | `farm_clear(target, obstacle)` | AC | 受阻 · [P6 工具等级用例](validation/p6-homestead.md)，基础斧不能清除大树桩 |
| A32 | 背包制造页，选配方 | 制造物入包且材料减少 | `farm_craft(recipe, cooking)` | AC | 实机通过 · [制作木箱](validation/p6-homestead.md) |
| A33 | 厨房，选菜谱 | 冰箱材料减少，菜品入包 | 同 A32 | AC | 实机通过 · [烹饪煎蛋](validation/p6-homestead.md) |
| A34 | 加工设备，放入原料 | 原料扣减并开启原版计时 | `machine_load(target, source_slot, item_id)` | AC | 实机通过 · [果酱罐投料](validation/p6-homestead.md) |
| A35 | 加工设备，点按成品 | 产物入包并清除待收状态 | `machine_collect(target)` | AC | 实机通过 · [果酱罐取货](validation/p6-homestead.md)，`inventory_full` |
| A36 | 畜舍，点按指定动物 | 抚摸状态改变 | `animal_pet(target, animal_id)` | AC | 实机通过 · [奶牛照料](validation/p6-homestead.md) |
| A37 | 畜舍，向饲槽放干草 | 饲槽有草，背包减一 | `animal_feed(target, source_slot)` | AC | 实机通过 · [干草饲槽](validation/p6-homestead.md) |
| A38 | 畜舍，对指定动物使用工具 | 畜产品入包或保留 | `animal_collect(target, animal_id)` | AC | 实机通过 · [挤奶](validation/p6-homestead.md)，剪毛待同手势实机复跑 |
| A39 | 木匠菜单，选建筑和落点 | 扣资源并生成原版建造订单 | `farm_build_order(target, menu_id, blueprint_id)` | AC | 实机通过 · [鸡舍下单与完工](validation/p6-homestead.md)，占用不扣资源 |
| A40 | 铁匠菜单，确认升级 | 扣资源并生成工具挂单 | `tool_upgrade_order`，见工具 Schema | AC | 实机通过 · [铜斧下单](validation/p6-homestead.md) |
| A41 | 铁匠柜台，取回工具 | 工具入包并清除挂单 | `tool_upgrade_collect`，见工具 Schema | AC | 实机通过 · [铜斧领取](validation/p6-homestead.md) |
| A42 | 出货箱，放入货物 | 背包减少，箱内记录增加 | `farm_ship(target, source_slot, item_id, quantity, day, expected_shipped)` | AC | 实机通过 · [出货与防重放](validation/p6-homestead.md) |
| A43 | 农舍床边，确认睡觉 | 进入原版隔日流程 | `farm_sleep(target)` | AC | 实机通过 · [跨日结算](validation/p6-homestead.md) |
| A44 | 出货结算页，确认 | 进入次日并核对收入 | `farm_settle` | AC | 实机通过 · [核对 120 金](validation/p6-homestead.md) |
| A45 | 鱼竿装备槽，拖入配件 | 鱼饵或浮标离开背包，鱼竿记录更新 | `fishing_attach(rod_slot, rod_id, attachment_slot, source_slot)` | AC | 实机通过 · [装配、兼容与回放](validation/p8-fishing.md) |
| A46 | 鱼竿装备槽，卸下配件 | 配件回包并清除鱼竿栏 | `fishing_detach(rod_slot, rod_id, attachment_slot, item_id)` | AC | 实机通过 · [配件卸下](validation/p8-fishing.md) |
| A47 | 水边，按住再释放鱼竿 | 命中目标水格 | `fish_once(target, stand_x, stand_y, rod_slot, rod_id, cast_power, bite_timeout_seconds)` | AC | 实机通过 · [海滩满力抛竿](validation/p8-fishing.md#macos-实机记录) |
| A48 | 水边，咬钩点按 | 进入提竿与小游戏 | 同 A47 | AC | 实机通过 · [咬钩阶段链](validation/p8-fishing.md#macos-实机记录)，咬钩超时 |
| A49 | 钓鱼条，持续按住／释放 | 捕鱼完成或逃脱 | 同 A47 | AC | 实机通过 · [实际鱼入包](validation/p8-fishing.md#macos-实机记录)，自然逃脱和取消分别记录 |
| A50 | 钓鱼宝箱界面，取物 | 宝箱战利品入包，满包保留 | `fish_once` | AC | 实机通过 · [原版钓鱼宝箱](validation/p8-fishing.md#自动领取钓鱼宝箱) |
| A51 | 岸边点按水格，放蟹笼 | 蟹笼出现，背包减一 | `crab_pot_place(target, source_slot)` | AC | 实机通过 · [蟹笼状态](validation/p8-fishing.md#macos-实机记录) |
| A52 | 岸边点按蟹笼，装饵 | 蟹笼记录有饵 | `crab_pot_bait(target, source_slot)` | AC | 实机通过 · [蟹笼装饵](validation/p8-fishing.md#macos-实机记录) |
| A53 | 岸边点按成熟蟹笼 | 产物入包，清空产物状态 | `crab_pot_collect(target)` | AC | 实机通过 · [原版日更与取货](validation/p8-fishing.md#macos-实机记录)，提前收取被拒 |
| A54 | 岸边点按空蟹笼，拾回 | 蟹笼移除并返还道具 | 待适配拾回 | — | 计划 · [待补动作](validation/p10-special-audit.md#剩余场景) |
| A55 | 矿层，镐点按矿点 | 矿点破坏并出现原版掉落 | `mine_node(target, visit_id, target_id, max_hits)` | AC | 实机通过 · [普通矿井铜矿](validation/p9-mining.md#实机结果)，旧访问或目标已失效 |
| A56 | 地面，走近掉落 | 原版拾取指定来源，满包保留 | `mine_pickup(target, visit_id, target_id)`、`move_to(target, pickup)` | AC | 实机通过 · [矿井掉落](validation/p9-mining.md#实机结果)、[仓储记录](validation/storage-backpack.md#实机证据) |
| A57 | 溢出拾取，选现有物品替换并丢弃 | 待领取物入包、指定原物丢弃，核对返金 | `move_to(target, pickup)`、`fish_once(..., pickup)` | AC | 实机通过 · [仓储换物](validation/storage-backpack.md#实机证据)，常驻保留与 F8 |
| A58 | 矿层，点按近战攻击 | 目标生命下降或击败 | `mine_engage(target, visit_id, target_id, min_health, timeout_seconds)` | AC | 实机通过 · [挥剑与限界](validation/p9-mining.md#实机结果) |
| A59 | 矿层，持续移位避敌 | 躲避后重新接敌 | 同 A58 | AC | 实机通过 · [普通矿井走位](validation/p9-mining.md#实机结果) |
| A60 | 矿层，武器特殊攻击／格挡 | 原版冷却、攻击与格挡 | 待适配近战副动作 | — | 计划 · [操作参照](https://stardewvalleywiki.com/Controls) |
| A61 | 矿层，弹弓拉动瞄准并释放 | 弹药与弹体、伤害 | 待适配弹弓 | — | 计划 · [操作参照](https://stardewvalleywiki.com/Controls) |
| A62 | 矿层或农场，点按放置炸弹 | 原版引爆范围与目标状态 | 待适配放置及延迟后态 | — | 计划 · [待补动作](validation/p10-special-audit.md#剩余场景) |
| A63 | 普通矿井入口，点按 | 到达目标层 | `mine_transition(target, visit_id, target_id, destination_level)` | AC | 实机通过 · [第 1 层](validation/p9-mining.md#实机结果)，入口受阻 |
| A64 | 普通矿层，点按下降梯 | 到达下一楼层 | 同 A63 | AC | 实机通过 · [第 2 层](validation/p9-mining.md#实机结果)，缺少梯子、旧楼层 |
| A65 | 普通矿层，点按撤离并确认 | 到达入口地图 | 同 A63 | AC | 实机通过 · [矿井出口](validation/p9-mining.md#实机结果) |
| A66 | 普通矿井电梯，选择楼层 | 到达已解锁层 | 同 A63 | AC | 实机通过 · [电梯 5/10 层](validation/p9-mining.md#实机结果)，`elevator_locked` |
| A67 | 农场，逐格镰刀点按 | 单格杂草或草丛清除，相邻杂草保留 | `farm_clear(target, obstacle)` | AC | 实机通过 · [单格除草记录](validation/p6-homestead.md) |
| A68 | 农场，镰刀多格扫掠成熟作物 | 受扫掠作物变化和掉落 | `farm_scythe(target)` | AC | 受阻 · [多格实测](validation/p6-homestead.md)仅记录杂草，需相邻成熟镰刀作物测试 |

## P10 动作

离线协议用例覆盖各工具的发现、入参、桥接格式和失败回执，不能代替原版机制断言。 [P10 离线用例](../tests/test_special.py) · [P10 实机测试](../tests/live/test_special_audit.py)

| ID | 地图或界面、手势 | 核对的结果 | MCP 工具与主要参数 | 适配器 | 状态与证据、失败原因 |
| --- | --- | --- | --- | --- | --- |
| S01 | 农舍，点按放置家具 | 实体、位置和朝向正确，背包减一 | `furniture_place(target, slot, item_id, rotation)` | AC | 实机通过 · [家具](validation/p10-special-audit.md#家具与布置)，`placement_blocked` 时保留原物 |
| S02 | 农舍，点按旋转 | 同实例朝向推进 | `furniture_rotate(target, furniture_id)` | AC | 实机通过 · [家具](validation/p10-special-audit.md#家具与布置)，`not_rotatable`、`furniture_in_use` |
| S03 | 农舍，点按拾回 | 同实例从地块进入背包 | `furniture_pickup(target, furniture_id)` | AC | 实机通过 · [家具](validation/p10-special-audit.md#家具与布置)，`inventory_full` 或家具重叠 |
| S04 | 农舍，选区铺地板 | 原版区域图案变化，物品减一 | `furniture_place(target, slot, item_id, rotation=0)` | AC | 实机通过 · [地板](validation/p10-special-audit.md#家具与布置)，区域不存在 |
| S05 | 农舍，选区贴壁纸 | 原版墙面图案变化，物品减一 | 同 S04 | AC | 实机通过 · [家具](validation/p10-special-audit.md#家具与布置)，无可应用区域时拒绝 |
| S06 | 农舍，挂墙家具 | 原版墙面吸附和朝向 | 同 S01 | AC | 实机通过 · [家具](validation/p10-special-audit.md#家具与布置)，落点需符合原版墙面 |
| S07 | 农舍，将摆件放在桌面 | 桌面持有物更新 | 待适配桌面 | — | 计划 · [剩余场景](validation/p10-special-audit.md#剩余场景) |
| S08 | 农舍，点按家具坐下或站起 | 原版座位占用变化 | 待适配座椅 | — | 计划 · [家具参照](https://stardewvalleywiki.com/Furniture) |
| S09 | 博物馆，点按柜台后选捐赠 | 进入捐赠面板 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [博物馆](validation/p10-special-audit.md#博物馆)，`menu_not_ready` |
| S10 | 博物馆，从背包点击物品再点展格 | 馆藏登记且物品减一 | `museum_donate(target, menu_id, slot, item_id)` | AC | 实机通过 · [博物馆](validation/p10-special-audit.md#博物馆)，`display_blocked`、`already_registered` |
| S11 | 博物馆，点击旧展格再点新展格 | 馆藏 ID 从旧格转到新格 | `museum_move(source, target, menu_id, item_id)` | AC | 实机通过 · [博物馆](validation/p10-special-audit.md#博物馆)，`display_changed`、`display_not_visible` |
| S12 | 博物馆，领取馆藏里程碑奖励 | 原版奖励记录和物品入包 | 现可开启柜台，领奖待适配 | AC | 计划 · [剩余场景](validation/p10-special-audit.md#剩余场景) |
| S13 | 协调节日地图，点摊位 | 原版节日商店及报价出现 | `special_open(target, entry_id)` | AC | 实机通过 · [节日](validation/p10-special-audit.md#节日)，未开市或不在相邻格 |
| S14 | 节日摊位购买 | 节日币种余额与物品差额 | `shop_buy`，使用原报价 | AC | 实机通过 · [节日](validation/p10-special-audit.md#节日)，本次未验证所有货币和商店 |
| S15 | 节日，点主持人并选择比赛报名 | 原版赛事活动开始 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [节日](validation/p10-special-audit.md#节日)，彩蛋节实测，其他赛事待逐项复跑 |
| S16 | 彩蛋节，在计时内点按彩蛋 | 彩蛋消失，原版分数增加 | `special_open(target, entry_id)` | AC | 实机通过 · [节日](validation/p10-special-audit.md#节日)，活动结束或彩蛋已搬走时拒绝 |
| S17 | 集市，点弹弓摊并确认 | 原版小游戏与费用状态 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [节日](validation/p10-special-audit.md#节日)，取消和金币不足待实机验证 |
| S18 | 集市，弹弓小游戏中点按退出 | 核对成绩、星星币和返回地图 | `festival_game_end(activity_id)` | AC | 实机通过 · [节日](validation/p10-special-audit.md#节日)，本轮结算为零分及零星星币 |
| S19 | 集市，大力士计时点按 | 原版结算对话与星星币变化 | `special_choose(menu_id, option_id=strike)` | AC | 离线通过 · [节日](validation/p10-special-audit.md#节日)，需要在原版站位开始 |
| S20 | 节日，点击离场并确认 | 恢复正常世界与可操控状态 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [节日](validation/p10-special-audit.md#节日)，集市离场后抵达农场 |
| S21 | 集市，向展示箱放货、评审及领回 | 展品数量、原版评审与领奖 | 待适配展示箱 | — | 计划 · [集市](https://stardewvalleywiki.com/Stardew_Valley_Fair) |
| S22 | 夏威夷宴会，投料入汤 | 汤品质量与州长结算 | 待适配汤锅菜单 | — | 计划 · [节日](https://stardewvalleywiki.com/Festivals) |
| S23 | 节日，舞伴邀请／交换礼物 | 玩家关系和节日结果 | 待适配专属选项及物品 | — | 计划 · [节日](https://stardewvalleywiki.com/Festivals) |
| S24 | 鹈鹕镇酒吧，点草原之王机台 | 本次机器与草原之王实例绑定 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，`entry_changed` |
| S25 | 草原之王，开始或继续 | 原版从标题进入游戏 | `arcade_input(arcade_id, action=start, milliseconds=0)` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，`start_unavailable` |
| S26 | 草原之王，按住方向并释放 | 玩家位置改变，持续输入清除 | `arcade_input(arcade_id, action, milliseconds)` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，`stale_arcade` |
| S27 | 草原之王，按住射击键并释放 | 原版射击，比分及波次可读 | 同 S26，使用 `fire_*` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，观察实际弹体 |
| S28 | 草原之王，暂停或恢复 | 游戏内更新停止后继续 | 同 S26，`pause`／`resume` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，模组暂停仅限当前实例 |
| S29 | 草原之王，退出 | 原版清理后返回游戏机所在地图 | 同 S26，`exit` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，剧情里的合作场景可能拒绝退出 |
| S30 | 鹈鹕镇酒吧，点赛车机台并选模式 | 骷髅钥匙门禁、当前机器与所选模式 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，已测进度模式和 `not_unlocked`，无尽模式待复跑 |
| S31 | 祝尼魔赛车，点按开始 | 标题／地图进入赛道 | `arcade_input(arcade_id, action=start, milliseconds)` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，标题切换期间解除输入 |
| S32 | 祝尼魔赛车，按住跳跃并释放 | 原版高度或进度变化 | 同 S31，`jump` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，赛车自动前进 |
| S33 | 祝尼魔赛车，暂停或恢复 | 原版计时与运动停启 | 同 S31，`pause`／`resume` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机)，`pause_unavailable` |
| S34 | 祝尼魔赛车，退出 | 核对脱离赛车及恢复玩家控制 | 同 S31，`exit` | AC | 实机通过 · [街机](validation/p10-special-audit.md#街机) |
| S35 | 世界地图，点马 | 骑乘绑定到指定马 | `special_open(target, entry_id)` | AC | 实机通过 · [骑乘和交通](validation/p10-special-audit.md#骑乘和交通)，`already_mounted` |
| S36 | 骑乘中点按下马 | 骑乘状态清除 | `horse_dismount(horse_id)` | AC | 实机通过 · [骑乘和交通](validation/p10-special-audit.md#骑乘和交通)，`horse_changed` |
| S37 | 巴士站，点售票机 | 检查修复标记，显示票价与选项 | `special_open(target, entry_id)` | AC | 实机通过 · [骑乘和交通](validation/p10-special-audit.md#骑乘和交通)，`not_unlocked` |
| S38 | 巴士站，确认买票 | 扣票价，到达沙漠 | `special_choose(menu_id, option_id)` | AC | 实机通过 · [骑乘和交通](validation/p10-special-audit.md#骑乘和交通)，`boarding_rejected`、`insufficient_funds` |
| S39 | 巴士票问答，选择取消 | 钱和地图保留原值 | 同 S38 | AC | 实机通过 · [骑乘和交通](validation/p10-special-audit.md#骑乘和交通)，已支付后的原版脚本取消另行登记 |
| S40 | 矿车，选择已解锁站点 | 核对免费转场与地图 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [骑乘和交通](validation/p10-special-audit.md#骑乘和交通)，`not_unlocked` |
| S41 | 码头后舱，买船票 | 扣票价并到达姜岛 | 同 S40，或 `island_depart(target, price)` | AC | 实机通过 · [P10 乘船](validation/p10-special-audit.md#骑乘和交通) · [P7 姜岛](validation/p7-social.md#macos-单人实机结果)，首航演出待复跑 |
| S42 | 特殊交通付款后尝试取消原版航程 | 核对原版脚本终止、退款和落点 | `stop`／F8 释放模组控制 | AC | 受阻 · [P7 船票接管](validation/p7-social.md#macos-单人实机结果)证实 F8 后仍计费并抵达姜岛，原版中途取消与退款待验 |
| S43 | 沙漠返程车、姜岛返船、图腾及传送柱 | 各原版触发手势和目的地 | 待适配特殊返程及传送物件 | — | 计划 · [剩余场景](validation/p10-special-audit.md#剩余场景) |
| S44 | 火山，点锻造台 | 原版锻造界面打开 | `special_open(target, entry_id)` | AC | 实机通过 · [锻造](validation/p10-special-audit.md#锻造)，不在可达格 |
| S45 | 锻造界面，放入装备和材料并确认 | 碎片费用、材料及装备属性改变 | `forge_apply(menu_id, equipment_slot, equipment_id, material_slot, material_id)` | AC | 实机通过 · [锻造](validation/p10-special-audit.md#锻造)，`invalid_recipe`、`materials_insufficient` |
| S46 | 锻造界面，逆锻造 | 恢复原装备并返还部分碎片 | 待适配逆锻造 | — | 计划 · [锻造](https://stardewvalleywiki.com/Forge) |
| S47 | 农庄信箱，点按未读信件 | 打开首封信并读回登记标记和正文 | `special_open(target, entry_id)` | AC | 实机通过 · [家庭专用界面](validation/p10-special-audit.md#电视与信件)，`no_unread_mail` |
| S48 | 信件界面，点前后页 | 当前页变化，旧页 ID 作废 | `letter_page(menu_id, direction)` | AC | 实机通过 · [家庭专用界面](validation/p10-special-audit.md#电视与信件)，多页原版信件需复跑 |
| S49 | 信件界面，领取附件 | 奖励入包 | 待接附件 | — | 计划 · [剩余场景](validation/p10-special-audit.md#剩余场景) |
| S50 | 农舍，点电视并选择频道 | 选项生效并出现节目对话 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 实机通过 · [家庭专用界面](validation/p10-special-audit.md#电视与信件)，频道受日期或解锁条件影响 |
| S51 | 收藏菜单，分页及重读已收信件 | 原版收藏页与历史信件 | `collection_check(item_id)` 可查询登记，面板交互待适配 | AC | 计划 · [剩余场景](validation/p10-special-audit.md#剩余场景) |
| S52 | 缝纫机、染缸、换装专用页 | 守恒、装备外观变化 | 待适配专用界面 | — | 计划 · [剩余场景](validation/p10-special-audit.md#剩余场景) |
| S53 | 集市，点击钓鱼摊并确认 | 原版钓鱼小游戏启动并核对报名费 | `special_open(target, entry_id)`、`special_choose(menu_id, option_id)` | AC | 离线通过 · [节日](validation/p10-special-audit.md#节日)，须补钓鱼摊场景 |
| S54 | 集市，钓鱼小游戏中点按退出 | 分数、星星币与返回位置 | `festival_game_end(activity_id)` | AC | 离线通过 · [节日](validation/p10-special-audit.md#节日)，须补钓鱼摊场景 |
| S55 | 节日，选择取消离场 | 原版活动继续 | `special_choose(menu_id, option_id)` | AC | 离线通过 · [节日](validation/p10-special-audit.md#节日)，须补留场断言 |
| S56 | 冰雪节，限时抛竿与提竿 | 原版竞赛鱼数及颁奖 | 待适配竞赛计分 | — | 受阻 · [剩余场景](validation/p10-special-audit.md#剩余场景)，需专用日程和钓鱼场景 |
| S57 | 沙漠节，选号后等障碍赛结果 | 原版赛事记录和相应奖励 | 待适配沙漠节界面 | — | 计划 · [节日列表](https://stardewvalleywiki.com/Festivals) |
| S58 | 节日摊位，出售 | 节日币种增加，货物减少 | `shop_sell`，以原版提供的出售选项为准 | AC | 受阻 · [节日](validation/p10-special-audit.md#节日)，集市星星币商店无出售入口，需要适用摊位 |
| S59 | 码头后舱，船票问答取消 | 关闭购票提示，保留金币与出发地图 | `menu_choose(menu_id, option_id)` 或 `special_choose(menu_id, option_id)` | AC | 实机通过 · [P7 付款前接管后选 No](validation/p7-social.md#macos-单人实机结果)，P10 的 `special_choose` 路径待复跑 |

## P7 社交、委托与世界进度

船票共用 S41、S42 和 S59，社区中心前门和过场翻页沿用 A03、A05。以下动作的实机证据均来自 [P7 macOS 单人验收](validation/p7-social.md#macos-单人实机结果)。公告委托及信件由夹具准备，Joja 在独立存档测试。

| ID | 地图或界面、手势 | 核对的结果 | MCP 工具与主要参数 | 适配器 | 状态与证据、失败原因 |
| --- | --- | --- | --- | --- | --- |
| P01 | 镇上，点按 NPC 发起对话 | 指定 NPC 当天对话记录变为真 | `talk_to(target, npc_id)` | AC、F | 实机通过 · Abigail；旧坐标返回 `npc_moved` |
| P02 | 镇上，递交选中栏位的礼物 | 赠礼次数增加，指定品质堆减一 | `give_gift(target, npc_id, slot, item_id, quality)` | AC、F | 实机通过 · 金星防风草；每日与每周限额保留库存 |
| P03 | 公告板，点按接受委托 | 任务进入任务栏，剩余 2 天 | `quest_accept(page_id, quest_id)` | AC、F | 实机通过 · 夹具准备公告页，自然生成待验 |
| P04 | 信件，点按接受委托 | 信中任务出现在任务栏 | `quest_accept(page_id, quest_id)` | AC | 实机通过 · `quest:26`，自然来信待验 |
| P05 | 镇上，向委托人交付物品 | 从指定栏扣除 2 件并完成委托 | `quest_deliver(target, npc_id, quest_id, slot, item_id, quality)` | AC、F | 实机通过 · 防风草；骑马和睡眠时保留状态 |
| P06 | 任务栏，点按领取金币奖励 | 增加 105 金且只结算一次 | `quest_claim(quest_id)` | AC、F | 实机通过 · 不同操作号重复领取返回 `already_claimed` |
| P07 | 剧情对话，点选分支 | 显示所选分支的文本，结束后农夫恢复可控 | `event_choose(page_id, choice_id)` | AC、F | 实机通过 · 夹具剧情的第二项 |
| P08 | 社区中心，点按卷轴 | 打开原版收集包菜单 | `interact(target, object_id)` | AC、F | 实机通过 · 经原版前门抵达卷轴 |
| P09 | 收集包，点击箱内材料格提交物品 | 材料各减一，对应两项标记生效 | `bundle_donate(page_id, bundle_id, ingredient_index, slot, item_id, quality)` | AC、F | 实机通过 · 防风草与青豆；详情页先退回概览 |
| P10 | Joja 项目菜单，点击确认购买工程 | 金库工程生效，扣 40,000 金 | `joja_purchase(page_id, project_id, price)` | AC、F | 实机通过 · 夹具打开项目菜单，原生入场待验 |

## 尚待盘点

待逐地图和子界面建立条目的范围包括全部 1.6 农场变体与农舍升级布局、社区建筑升级后的交互、联机邀请/入场与分屏差异、姜岛解锁链和火山机关逐区域、骷髅洞穴以及危险矿井的楼层变种、齐先生房间与各特别订单面板、赌场与夜市每项设施、各被动节日和版本专属地图替换。还需盘点秘密纸条、失物招领、广告牌日历、成就细项、换装及染色更多可选物件、地图游戏菜单各页、高级设置和正常保存退出流程。当前分母仅涵盖表中具备独立验收条件的动作，不能代表 1.6.15 全部动作。

## 辅助能力

`doctor`、`observe`、`farm_snapshot`、`crop_info`、`npc_info`、`collection_check` 和 `storage_inspect` 是读数，`farm_batch`、`storage_sort`、`backpack_prepare` 调用已有写动作。已测试整场分页、可读鱼竿配件、矿层访问 ID、品质守恒与合作备包。用 `stop` 或 F8 终止在途动作，并用同一 `operation_id` 和参数查回执。 [P1–P3](validation/p1-p3-mvp.md) · [P6](validation/p6-homestead.md) · [NPC 资料](validation/p7-social.md#macos-单人实机结果) · [P8](validation/p8-fishing.md) · [P9](validation/p9-mining.md) · [仓储](validation/storage-backpack.md) · [特殊动作](validation/p10-special-audit.md)
