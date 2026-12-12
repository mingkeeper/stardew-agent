# M3 春 5 社区中心与矿井

## 进镇前观测

`observe.social.progression` 的 `community_center_intro_seen` 读取当前农夫是否看过原版事件 `611439`。`community_center_town_raining` 读取镇上天气上下文的原版下雨标志，即使农夫仍在巴士站。Town 或其天气条目缺失时返回 `null`，旧版桥可能省略两个字段。

原版星露谷物语 1.6.15 的镇上事件资源要求游戏已玩超过四天、08:00 至 13:00（含边界）、镇上满足 `w sunny`、农夫在 `Town (0,54)` 且为房主。原版 `sunny` 判断是镇上的 `IsRainingHere()` 为假。雨态为假只确认天气这项条件，雨态未知时保留不确定。新观测读取现存天气状态，在条目缺失时也不会初始化天气或消耗随机数。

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
