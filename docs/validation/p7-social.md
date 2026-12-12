# P7 社交、委托与世界进度验收

适用环境为原版 Stardew Valley 1.6.15 build 24356、SMAPI 4.5.2 和 AgentControl 0.10.0。P7 写入沿用原有会话、控制代次、单写入者、F8 接管与同号回执。实机写入范围为单人存档。

## MCP 调用

| 工具 | 参数来源与成功证据 |
| --- | --- |
| `observe`、`npc_info` | `observation.social` 从同一游戏帧读取人物、任务、事件及世界进度，旧桥可省略。以 NPC 内部 ID 查生日、礼物规则与条件日程。AgentControl 从已安装的游戏资料返回 `game_data` 和版本，离线提供标为 `reference` 的原版 1.6.15 示例。以最新 `observe` 确认人物仍在现场。 |
| `talk_to`、`give_gift` | 提交 `npcs` 中的 `npc_id` 与 `target`。礼物还需背包 `slot`、`item_id` 和 `quality`。游戏线程逐帧确认地图与人物实例，沉睡或骑马时拒绝送礼和交付。 |
| `quest_accept`、`quest_deliver`、`quest_claim` | 从 `interactions` 打开每日公告或邮箱。信件多页时用 `menu_choose` 的 `continue` 翻页。使用 `quest_offer` 的页面及任务 ID 接受，然后按 `quests` 的委托人和物品要求交付。金币领奖记录随存档保存，重复调用报告 `already_claimed`。 |
| `event_choose` | 使用 `event_state.page_id` 和当前选项 ID。后态为 `event_page_changed` 时重读并处理下一页，`event_finished` 表示恢复可控。 |
| `bundle_donate`、`joja_purchase` | 通过 `interact` 打开社区中心卷轴或 `JoinJoja` 柜台。向当前卷轴提交指定收集包、材料索引和背包栏位，或在 Joja 项目菜单提交项目 ID 和当前报价。核对对应进度与背包或钱包变化。 |
| `island_depart` | 根据 `progression.island` 判断后屋及船的状态。经鱼店后门进入 `BoatTunnel`，从新快照取售票机坐标及报价。回执确认船票金额、到达 `IslandSouth` 及恢复可控。接管回执给出提示页、钱包和航程阶段。 |

日程规则可能含条件分支和跳转。礼物资料列出人物专用规则和稳定物品 ID，通用偏好及特殊物品交互由原版处理。送礼用于普通礼物，委托交付用于要求指定物品的任务，领奖支持任务栏金币。普通送礼调用原版特殊订单的 probe，当前 NPC 与物品会触发特殊订单接收时返回 `quest_intercepts_gift`。社区中心提交一项完整材料，Joja 覆盖开发菜单上的五项工程。

人物移动时用新快照和新操作编号。礼物按背包栏位与品质核对，JSON 中通过 Schema 校验的整数值会以整数传给游戏桥。等 `menu_state.closable` 后通过 `menu_close` 关闭消息。收集包详情页的 `menu_close` 先返回概览并报告 `menu_changed`，再次关闭概览才恢复控制。状态不明时保留原操作编号和参数重试。

AgentControl 的 P7 写工具通过 `observe` 提供的能力声明发现。新连接先观测再刷新 `tools/list`。旧桥和多人会话只公布它们声明可用的 P7 写工具，StarDojo 提供只读能力。直接调用不可用的 P7 写工具时返回结构化 `unavailable`。Fake 可通过导航和交互访问模拟公告、剧情、收集包和 Joja 页面，默认示例的船未解锁，`island_depart` 不在其可用工具中。

`island_depart` 受到接管时，`awaiting_confirmation` 表示付款尚未提交，可用回执中的提示页选择 No。付款确认后回执以 `voyage_in_progress` 报告实际扣款，原版航程继续，随后用新快照确认到达。

## 复跑

以 Release 构建 `mods/AgentControl/AgentControl.csproj` 与 `tests/live/fixtures/p7/P7Fixture.csproj`。将各自的 DLL 和 manifest 复制到**隔离游戏副本**的模组目录，配置独立回环端口。在独立的 `XDG_CONFIG_HOME` 下启动 SMAPI，给游戏进程和 pytest 设置同一个 `STARDEW_P7_FIXTURE_REQUEST` 临时路径。

在 SMAPI 标题画面执行 `p7_fixture_create`，等日志确认载入 `P7Test`。复跑可用 `p7_fixture_load <P7Test_存档目录名>`。夹具只在 `P7Test` 存档中准备位置、道具和任务，实际写入由 MCP 调用执行。可设置 `STARDEW_P7_EVIDENCE` 将回执写入本地 JSONL。

```bash
uv sync --locked --group dev
uv run --locked pytest -m 'not live'
STARDEW_BRIDGE_PORT=29887 STARDEW_P7_LIVE=1 \
  STARDEW_P7_FIXTURE_REQUEST=/tmp/stardew-p7-fixture-request \
  uv run --locked pytest -m live tests/live/test_social.py -v -k 'not joja'
```

另建一个专用档并载入，在同一环境下以 `-k joja` 运行 Joja 项目用例。船票用例从已看过首航演出的状态复跑原版航程。

## macOS 单人实机结果

使用两个独立的隔离存档。第一个运行人物、任务、剧情、社区中心与船票用例，第二个运行 Joja 项目用例。夹具准备剧情、货物及状态，MCP 触发真实原版对话、奖励、菜单交互和船程。

| 场景 | 实际结果 |
| --- | --- |
| 定位与资料 | 查询 Pierre 的安装数据，得到春季 26 日生日与条件日程。镇上重读 Abigail 的稳定 ID 和接近格，移动后旧坐标返回 `npc_moved`。已走出起点后分别移走 NPC 或将农夫切图，收到 `npc_moved` 或 `map_changed`，礼物数量及计数保持原值。 |
| 对话与送礼 | Abigail 当天对话记录变为真。快照 14 至 20，目标为 `Town (50, 53)`，第 4 栏金星防风草 `(O)24` 从 4 减至 3，普通品质堆保持原量。每日与每周上限均拒绝扣物，库存、友谊和赠礼次数保持原值。同号重放回执，改动栏位返回冲突。睡眠或骑马时的送礼与交付均保留库存、友谊及任务状态。 |
| 委托 | 公告板委托接受后剩 2 天。指定栏交付 2 株防风草，奖励增加 105 金。相同及新操作号重复领奖均未再增金。信件中的 `quest:26` 接受后出现在任务栏。 |
| F8 接管 | 正在走近 Abigail 时触发 F8。回执为 `cancelled / player_takeover`，控制代次增加 1，背包和送礼次数保持原值。 |
| 剧情分支 | 宿主选择第二项，下一页实际文本为 `P7-second`。翻页完成后事件结束，农夫恢复可控。 |
| 社区中心与 Joja | 镇上锁门拒绝出行。设置原版门禁后，经前门到达 `CommunityCenter (32, 23)`，通过现场卷轴打开菜单。未完成的收集包 0 连续捐入防风草与青豆各一件，两项标记变为真。详情页返回概览，再关闭恢复控制。另一存档的 Joja 金库工程标记生效，钱包从 50,000 减至 10,000 金。 |
| 姜岛 | 锁定时返回 `island_locked`。使用 `BoatTunnel (4, 9)` 售票机后钱包从 2,500 减至 1,500 金，独立快照确认到达 `IslandSouth (21, 43)` 且恢复控制。付款前接管保留原钱包，随后可选 No。付款后接管保留 1,000 金实际支出，继续航行并到达目的地。 |

| 覆盖边界 | 本轮证据与范围 |
| --- | --- |
| 原生入场 | 社区中心由 Town 原版前门和卷轴进入。Joja 项目菜单与船舱起点由夹具准备。 |
| 委托生成 | 公告委托和信件内容由夹具准备，并由原版菜单接受。独立快照确认公告剩余 2 天、交付 2 件和实得 105 金。自然生成的公告与信件仍待验证。 |
| 实体 F8 | 夹具发出 SMAPI 的 F8 事件，覆盖接近 NPC 期间、船票确认前与付费后。实体键盘输入仍待验证。 |
| 首次航程 | 原版航船和地图切换已验证。夹具预先设置 `seenBoatJourney`，首次航程的小型演出仍待验证。 |
| 特殊订单 | 实机覆盖另一 NPC 的交付目标、同一 NPC 的无关物品以及匹配时拒绝扣物。特殊订单交付本身与合作写入仍待验证。 |

离线回归 121 项通过。实机通过 13 项，其中主隔离存档 12 项，另一个隔离存档通过 Joja 用例。AgentControl 和 P7Fixture 的 Release 构建均为 0 警告、0 错误。原始回执保留在工作树之外。

资料字段可参阅 [NPC 资料定义](https://stardewvalleywiki.com/Modding:NPC_data)、[日程规则](https://stardewvalleywiki.com/Modding:Schedule_data)与[物品 ID](https://stardewvalleywiki.com/Modding:Items)。
