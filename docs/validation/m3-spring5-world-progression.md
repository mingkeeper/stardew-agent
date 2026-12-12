# M3 春 5 社区中心与矿井

## 进镇前观测

`observe.social.progression` 的 `community_center_intro_seen` 读取当前农夫是否看过原版事件 `611439`。`community_center_town_raining` 读取镇上天气上下文的原版下雨标志，即使农夫仍在巴士站。Town 或其天气条目缺失时返回 `null`，旧版桥可能省略两个字段。

原版星露谷物语 1.6.15 的镇上事件资源要求游戏已玩超过四天、08:00 至 13:00（含边界）、镇上满足 `w sunny`、农夫在 `Town (0,54)` 且为房主。原版 `sunny` 判断是镇上的 `IsRainingHere()` 为假。雨态为假只确认天气这项条件，雨态未知时保留不确定。新观测读取现存天气状态，在条目缺失时也不会初始化天气或消耗随机数。

## 卷轴与巫师来信

原版社区中心首个可见卷轴在工艺室 `(14,23)`。打开原版 `JunimoNoteMenu` 时，游戏在当前农夫的来信记录写入 `seenJunimoNote`，移除任务 26，并将 `wizardJunimoNote` 安排到次日。解读卷轴另由 `canReadJunimoText` 控制。献祭动作仍须核对现场的 `bundle_page.can_donate`。

`observe.social.progression.community_center_scroll_seen` 读取当前农夫的已调查标记。`community_center_wizard_letter` 按当前农夫的信件记录、完整邮箱和次日队列依序报告 `read`、`mailbox`、`scheduled`，均无匹配时报告 `none`。状态重叠时优先取已到达的较后阶段。`read` 表示原版已登记，登记发生在点开信件时。特殊的 `%&NL&%` 次日标记不会投递可打开的信件，只有该标记时返回 `null`。旧桥字段缺失仍为未知。邮箱中的巫师信可以排在其他邮件之后，`special.next_mail_id` 仍指向首封信。

宿主可将 `season_community_scroll.decide_community_center_scroll(state, goal_id=...)` 包装进 `SeasonLoop`。决策只在社区中心开放且确认卷轴未调查、巫师信也未排队时进入和交互。卷轴已调查且巫师信已排队、在邮箱或已登记时，若原版卷轴页仍开着，核对来源后关闭后即完成本段。次日调度和前往巫师塔由后续宿主策略负责。

```sh
uv run --locked pytest tests/test_season_community_scroll.py -q
dotnet run --project tests/bridge/WizardLetter -c Release -- mods/AgentControl/bin/Release/net6.0/AgentControl.dll
```

## 巫师邀请与解读

`season_community_wizard.decide_community_center_wizard(state, read, goal_id=...)` 可作为宿主的独立剧情决策。次日邀请排在邮箱首封时才使用原版邮箱交互，打开邀请时原版自动登记信件和任务 1。邀请夹在其他邮件后时保留邮箱顺序，由宿主安排前序邮件。有附件或身份不匹配的菜单保留暂停。

原版 `WizardHouse` 事件 `112` 要求已调查卷轴。策略还核对邀请已登记和森林门当前可用，按原版地图门禁 06:00 至 23:00 前的时段进入。过场就绪后只推进当前页。事件中途可能写入解读标记，验收要求过场结束、农夫恢复操控，并且 `community_center_wizard_intro_seen` 和 `community_center_scroll_deciphered` 同时为真。两个字段读取当前农夫的事件记录和与原版卷轴一致的 `canReadJunimoText` 标记。旧桥字段缺失保留未知。献祭仍须核对原版菜单和捐献后态。

MCP 邮箱工具按执行时的首封打开，策略核对当前观测的首封。现有工具参数没有可原子核对的邮件 ID，宿主需保持邮箱操作串行。

## 首次入矿

`observe.social.progression.mine_entrance_open` 读取原版 Mountain 落石状态的反值。地图上的 warp 可以在落石尚未移除时就显示可用，因此使用落石状态确认开放。读取不到时为未知。`mine_intro_seen` 读取当前农夫的原版事件 `100162` 记录。旧桥缺字段时两项均保留未知。

宿主可将 `season_first_mine.decide_first_mine_entry(state, records, read, goal_id=...)` 接到首次入矿阶段。策略沿当前观测出口到山区，从普通入口进入大厅并推进实际触发的事件页。确认事件结束、农夫可操控且背包有生锈的剑 `(W)0` 后，使用大厅的当前访问标识和观测入口调用 `mine_transition`。完成依据为 `UndergroundMine1`、当前农夫位置和楼层 1 的访问后态。入层最终回执丢失时，现有执行器仍可保留待核并暂停。铜煤另需开采和实际入包的证据。

## 玩家路径与证据

| 阶段 | MCP 路径与通过条件 |
| --- | --- |
| 自然进镇 | 先到 `BusStop`，从现场出口读取 Town 落点并用 `travel_to` 入镇。过场已开始时，导航可能回报 `player_busy`，用 `observe.social.event_state` 确认实际事件。事件 `611439` 自行写入 `ccDoorUnlock` 并增加任务 26。按当前可用页用 `event_choose` 推进，核对事件结束及社区中心门禁开放。 |
| 卷轴与巫师 | 从现场门和 `bundle_note` 经 `interact` 打开原版卷轴，初次菜单不可献祭。原版卷轴安排次日 `wizardJunimoNote`，可在邮件观测后用 `special_open` 读信。经森林原版门进 `WizardHouse` 并推进事件 `112`。回到社区中心重开卷轴，以 `bundle_page.can_donate` 和逐项标记验收献祭。 |
| 矿井 | 山区原版在已玩至少五天时移除落石，并在每日更新发 `landslideDone`。此门槛独立于献祭。经原版出口去 `Mine` 大厅，首次事件 `100162` 完成后核对生锈的剑入包。从 `observe.mining` 取当前访问和入口，用 `mine_transition` 核对首层到达。 |

由 MCP 主动触发的自然进镇、卷轴到巫师的整条链、首次入矿与铜煤入包仍待实机验证。历史 P7 夹具预置开门和解读标记，并实测过门与单项献祭。历史 P9 夹具预置矿井入口和首次事件状态，并实测过入层、铜矿入包与返回入口。 [P7 社区中心](p7-social.md#macos-单人实机结果) · [P9 矿井](p9-mining.md#实机结果)

```sh
uv run --locked pytest tests/test_spring5_world_progression.py -q
uv run --locked pytest -m 'not live'
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
```

本轮从原版资源和程序集静态核对前置条件。基线专项复现了巴士站晴雨观测无法区分。修复后，在主线 `fba0cfc` 上的离线专项用合成桥检查真实 MCP stdio 对晴雨、已看标记、未知值及旧桥缺失字段的保留，5 项通过。完整离线回归 271 项通过，排除 92 项实机用例，AgentControl Release 构建零警告、零错误。后续剧情变化由夹具模拟。
