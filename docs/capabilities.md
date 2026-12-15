# MCP 能力表

适用版本为原版 1.6.15.24356。P1–P3 的实机桥为 AgentControl 0.2.0，P4、P5 和 P6 在 macOS 分别使用 AgentControl 0.3.0、0.4.0 与 0.5.0。P8 在 macOS 使用 AgentControl 0.6.0。StarDojo 保留只读入口。

逐动作的盘点口径、覆盖率、Windows/macOS 验收范围与 P7 并表情况见 [原版动作覆盖审计](action-coverage.md)。AgentControl 0.10.0 的特殊玩法按各场景记录验证状态。 [P10 验收与复跑](validation/p10-special-audit.md)

| 工具 | 已验证场景 | 状态 |
| --- | --- | --- |
| `doctor`、`observe` | 同帧背包与农田，三格半径外定点读取 | 实机通过 |
| `move_to(target)` | 同图多格到达、受阻、越界、单写入者、控制过期 | 实机通过 |
| `stop` | 停止在途动作与旧代次拒绝 | 实机通过 |
| `exit_to_title` | 专用隔离档的原版返回标题流程、同号回执、旧会话失效 | 离线通过，[隔离实机待验](validation/exit-to-title.md) |
| `farm_till(target)` | 基础锄头单格，读回耕地标志 | 实机通过 |
| `farm_plant(target, seed_id)` | 春季防风草，作物 ID 与种子总数变化，重复请求使用已有回执 | 实机通过 |
| `farm_water(target)` | 基础壶单位耗水与目标格湿润 | 实机通过 |
| `observe` 出口、交互与菜单 | 杂货店门禁、各柜台格的 ID 与接近格、真实柜台和问答选项 | macOS 实机通过 |
| `travel_to(target)` | 农场到杂货店往返、关门入口证据、目标受阻、途中停止、过场拒绝移动 | macOS 实机通过 |
| `interact` | 走近杂货店柜台与背包升级展台，读回对应菜单 | macOS 实机通过 |
| `interact`（`starter_gift`） | 通过 `observe` 发现自己农舍的开局礼盒。领取回执核对 15 粒 `(O)472` 入包和礼盒消失。领取动画结束后，读取并关闭原版对话再继续移动。 | MCP 协议离线通过，[隔离新档实机待验](../tests/live/test_starter_gift.py) |
| `menu_choose`、`menu_close` | 无效与过期选项拒绝、原版取消选项、双页对话翻页、退出柜台 | macOS 实机通过 |
| `observe` 背包与交易 | 品质、容量、装备、钱包、商店报价与库存、当前箱子 | macOS 实机通过 |
| `inventory_move`、`inventory_equip`、`inventory_use` | 拆分与合并、格位和装备不匹配、正常穿戴与食用 | macOS 实机通过 |
| `chest_transfer` | 同一坐标箱子存取、满包部分取出、关闭后旧菜单拒绝 | macOS 实机通过 |
| `chest_place` | 单人放置指定背包栏的普通木箱 `(BC)130`，核对该格的箱子和一件消耗。放置后用 `observe` 发现并存取。 | MCP 协议离线通过，[隔离农场实机待验](validation/p6-homestead.md#普通木箱放置) |
| `shop_buy`、`shop_sell` | 买 5 粒、钱不足、限量与售罄、出售一件、付款回执丢失后补查 | macOS 实机通过 |
| `farm_snapshot`、`crop_info` | 标准农场分页、旧游标失效、原版防风草生长期 | macOS 实机通过 |
| `farm_clear`、`farm_fertilize`、`farm_harvest` | 树枝、错误类型、肥料扣减、手摘收获 | macOS 实机场景通过 |
| `farm_scythe` | 指定一格作瞄准点，使用镰刀完成一次原版多格挥砍，报告目标格外的变化 | [P6 复跑场景](validation/p6-homestead.md) |
| `farm_craft`、`machine_load`、`machine_collect` | 制作木箱、厨房煎蛋、隔夜加工与取货 | macOS 实机场景通过 |
| `farm_ship`、`farm_sleep`、`farm_settle` | 原版结算 120 金、出货箱清空、同操作编号回放 | macOS 实机场景通过 |
| `farm_fill`、`farm_batch` | 水壶补水，体力不足时保留批量已完成与剩余地块 | macOS 实机通过 |
| `animal_pet`、`animal_feed`、`animal_collect` | 指定奶牛同日抚摸、添干草、挤奶与重复照料判定 | macOS 实机通过 |
| `farm_build_order`、`tool_upgrade_order`、`tool_upgrade_collect` | 木匠下单与完工，铜斧下单、到期及领取 | macOS 实机通过 |
| `observe` 钓点与鱼竿 | 站位和可钓水格、鱼竿配件、蟹笼与当前捕鱼阶段 | macOS 实机通过 |
| `fishing_attach`、`fishing_detach` | 鱼饵与浮标往返，拒绝不兼容配件，核对背包数量和回执重放 | macOS 实机通过 |
| `fish_once` | 错误落点、咬钩超时、真实鱼入包、满包待处理菜单 | macOS 实机通过 |
| AgentControl 0.7.1 钓鱼宝箱 | 自动领取、背包数量核对、关菜单后可重抛、满包保留余物 | macOS 单人与合作主机实机通过，见 [实测与范围](validation/p8-fishing.md#自动领取钓鱼宝箱) |
| `crab_pot_place`、`crab_pot_bait`、`crab_pot_collect` | 相邻放置与装饵、拒绝提早收取、原版日更后收取 | macOS 实机通过 |
| AgentControl 0.7.0 合作会话 | 房主与独立 LAN 帮手各自出门、钓鱼入包。房主另测配件装卸及两阶段接管 | macOS 实机通过，见 [实测与范围](validation/p8-fishing.md#合作会话) |
| `storage_sort`、`backpack_prepare` | 混装箱分类、按品质核对守恒、按差额补给、房主与帮手共享最后五个鱼饵 | macOS 实机通过，见 [仓储验收](validation/storage-backpack.md) |
| `storage_configure`、`storage_inspect`、`storage_expand` | 仓储区和农夫保留项、带图标的大箱制作及后续入库、保存重载 | macOS 实机通过，见 [仓储验收](validation/storage-backpack.md) |
| `move_to`、`fish_once` 满包换物 | 农场及矿井掉落、钓鱼宝箱、原版返金、常驻保留、同号回执和 F8 | macOS 实机通过，见 [仓储验收](validation/storage-backpack.md) |
| `observe` 矿层、`mine_node`、`mine_pickup` | 保存访问和节点标识、铜矿节点与体力变化、原版掉落 GUID、满包和同号重试 | macOS 单人普通矿井实机通过，见 [P9 验收](validation/p9-mining.md) |
| `mine_engage`、`mine_transition` | 原版挥剑、生命值下限、超时、F8、入口与梯子、电梯解锁及旧层请求 | macOS 单人普通矿井实机通过，见 [P9 验收](validation/p9-mining.md) |
| `mine_survival` 和矿井动作组合 | 宿主命令 `stardew-season mine-depth` 每趟从大厅独立执行，遇敌后核实原动作、重新选路并继续 | macOS 单人普通矿井 [80 至 120 层分日实测](validation/mine-unattended.md)，矿外行程另行处理 |
| AgentControl 0.11.0 合作矿井 | AI 帮手在本机独自下矿。检查其他玩家所在楼层，处理远端加载、接敌及同层停控 | macOS 双客户端 [合作矿井实测](validation/mine-coop.md)。更多玩家的位置组合仅做离线验证 |
| AgentControl 0.12.0 标准农场 | [`farm_details`、`farm_work` 和 `stardew-farm`](farm-operations.md) 支持指定分区的受管仓储、种植、畜牧与加工，按日志恢复 | [原版数据夹具、离线宿主及 MCP 子进程](validation/farm-operations.md)已验证。单人及 LAN 实机待验 |
| `observe.social`、`npc_info` | 同帧 NPC 位置和关系记录、1.6.15 资料、到达前切图拒绝 | macOS 单人实机通过，见 [P7 验收](validation/p7-social.md) |
| `talk_to`、`give_gift` | 对话、限额、睡眠与骑马拒绝、同名品质堆叠、特殊订单精确拦截、回执重放 | macOS 单人实机通过，见 [P7 验收](validation/p7-social.md) |
| `quest_accept`、`quest_deliver`、`quest_claim` | 公告和信件接受、交付两件、金币仅领取一次 | macOS 单人实机通过，见 [P7 验收](validation/p7-social.md) |
| `event_choose`、`bundle_donate`、`joja_purchase` | 剧情分支、原版前门和卷轴、连续捐献及退出、独立存档的 Joja 项目 | macOS 单人实机通过，见 [P7 验收](validation/p7-social.md) |
| `island_depart` | 锁定、付费前后接管、已看过首航演出时实际到达姜岛并恢复控制 | macOS 单人实机通过，见 [P7 验收](validation/p7-social.md) |
| F8 接管 | 等咬钩和小游戏时触发 SMAPI F8 事件，取消后恢复移动 | macOS 实机事件通过 |
| 空壶 | 已耕格保留原态，返回 `water_empty` | 离线通过 |
| `furniture_place`、`furniture_rotate`、`furniture_pickup` | 核对坐标、朝向、占用保留、回包及室内装饰 | [P10 家具与布置](validation/p10-special-audit.md#家具与布置) |
| `museum_donate`、`museum_move`、`collection_check` | 捐赠扣一、占用不扣、展格移位与登记查询 | macOS 实机通过，见 [P10 博物馆](validation/p10-special-audit.md#博物馆) |
| `special_open`、`special_choose`、`special_close`、`festival_game_end` | 特殊对象、节日摊位和小游戏进入与退出 | [P10 节日](validation/p10-special-audit.md#节日) |
| `arcade_input` | 草原之王及祝尼魔赛车的按住、暂停、释放和退出，草原之王 F8 | macOS 实机通过，见 [P10 街机](validation/p10-special-audit.md#街机) |
| `special_open`、`special_choose`、`horse_dismount` | 上马、下马、巴士拒载与取消、巴士／矿车／船抵达和费用 | macOS 实机通过，见 [P10 骑乘和交通](validation/p10-special-audit.md#骑乘和交通) |
| `forge_apply`、`letter_page`、`special_open`、`special_choose` | 锻造扣料和武器属性变化、读信与翻页、电视天气选项 | macOS 实机通过，见 [锻造](validation/p10-special-audit.md#锻造)与 [电视和信件](validation/p10-special-audit.md#电视与信件) |

[P1–P3 实机记录](validation/p1-p3-mvp.md) · [P4 实机记录与复跑命令](validation/p4-navigation.md) · [P5 实机记录与复跑命令](validation/p5-economy.md) · [P6 实机记录与复跑命令](validation/p6-homestead.md) · [P8 实机记录与复跑命令](validation/p8-fishing.md)
