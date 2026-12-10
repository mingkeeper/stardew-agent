# P7 社交、委托与世界进度验收

适用环境为原版 Stardew Valley 1.6.15 build 24356、SMAPI 4.5.2 和 AgentControl 0.10.0。P7 写入沿用原有会话、控制代次、单写入者、F8 接管与同号回执。实机写入范围为单人存档。

## MCP 调用

| 工具 | 参数来源与成功证据 |
| --- | --- |
| `observe`、`npc_info` | `observation.social` 从同一游戏帧读取人物、任务、事件及世界进度，旧桥可省略。以 NPC 内部 ID 查生日、礼物规则与条件日程。AgentControl 从已安装的游戏资料返回 `game_data` 和版本，离线提供标为 `reference` 的原版 1.6.15 示例。以最新 `observe` 确认人物仍在现场。 |
| `talk_to`、`give_gift` | 提交 `npcs` 中的 `npc_id` 与 `target`。礼物还需背包 `slot`、`item_id` 和 `quality`。回执核对对话接收人、当天记录或实际扣除的一件物品。 |
| `quest_accept`、`quest_deliver`、`quest_claim` | 从 `interactions` 打开每日公告或邮箱。信件多页时用 `menu_choose` 的 `continue` 翻页。使用 `quest_offer` 的页面及任务 ID 接受，然后按 `quests` 的委托人和物品要求交付。金币领奖记录随存档保存，重复调用报告 `already_claimed`。 |
| `event_choose` | 使用 `event_state.page_id` 和当前选项 ID。后态为 `event_page_changed` 时重读并处理下一页，`event_finished` 表示恢复可控。 |
| `bundle_donate`、`joja_purchase` | 通过 `interact` 打开社区中心卷轴或 `JoinJoja` 柜台。向当前卷轴提交指定收集包、材料索引和背包栏位，或在 Joja 项目菜单提交项目 ID 和当前报价。核对对应进度与背包或钱包变化。 |
| `island_depart` | 根据 `progression.island` 判断后屋及船的状态。经鱼店后门进入 `BoatTunnel`，从新快照取售票机坐标及报价。回执确认船票金额、到达 `IslandSouth` 及恢复可控。 |

日程规则可能含条件分支和跳转。礼物资料列出人物专用规则和稳定物品 ID，通用偏好及特殊物品交互由原版处理。送礼用于普通礼物，委托交付用于要求指定物品的任务，领奖支持任务栏金币。社区中心提交一项完整材料，Joja 覆盖开发菜单上的五项工程。

人物移动时用新快照和新操作编号。恰当的礼物可以占用同名物品中的一个独立品质堆叠。已打开的消息可以等 `menu_state.closable` 后通过 `menu_close` 关闭。状态不明时保留原操作编号和参数重试。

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
| 定位与资料 | 查询 Pierre 的安装数据，得到春季 26 日生日与条件日程。镇上重读 Abigail 的稳定 ID 和接近格，移动后旧坐标返回 `npc_moved`。 |
| 对话与送礼 | Abigail 当天对话记录变为真。快照 14 至 20，目标为 `Town (50, 53)`，第 4 栏金星防风草 `(O)24` 从 4 减至 3，普通品质堆保持原量。每日与每周上限均拒绝扣物，同号重放回执，改动栏位返回冲突。 |
| 委托 | 公告板委托接受后剩 2 天。指定栏交付 2 株防风草，奖励增加 105 金。相同及新操作号重复领奖均未再增金。信件中的 `quest:26` 接受后出现在任务栏。 |
| F8 接管 | 正在走近 Abigail 时触发 F8。回执为 `cancelled / player_takeover`，控制代次增加 1，背包和送礼次数保持原值。 |
| 剧情分支 | 宿主选择第二项，下一页实际文本为 `P7-second`。翻页完成后事件结束，农夫恢复可控。 |
| 社区中心与 Joja | 收集包 0 的材料 0 标记变为真，普通防风草从 3 减至 2。另一存档的 Joja 金库工程标记生效，钱包从 50,000 减至 10,000 金。 |
| 姜岛 | 锁定时返回 `island_locked`。使用 `BoatTunnel (4, 9)` 售票机后钱包从 2,500 减至 1,500 金，独立快照确认到达 `IslandSouth (21, 43)` 且恢复控制。 |

离线回归共 114 项通过，实机分两次共 8 项通过。两套 Release 构建均为 0 警告、0 错误。原始回执保留在工作树之外。合作写入、首次航程的小型演出和特殊订单交付需单独验证。

资料字段可参阅 [NPC 资料定义](https://stardewvalleywiki.com/Modding:NPC_data)、[日程规则](https://stardewvalleywiki.com/Modding:Schedule_data)与[物品 ID](https://stardewvalleywiki.com/Modding:Items)。
