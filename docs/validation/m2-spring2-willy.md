# M2 春 2 威利来信与竹竿

原版星露谷物语 1.6.15 的海滩事件 `739330` 检查 06:00 至 17:10（含边界）及 `*n spring_2_1`。该邮件条件读取房主或本地农夫的原版已收信记录。原版还会用本地农夫已看记录和本次地图切换以来的事件记录防重。

`observe.social.progression.willy_intro_mail_received` 和 `willy_intro_seen` 分别提供上述邮件条件与防重状态。旧桥省略这两个字段时保留未知。邮件和剧情状态都不能证明竹竿已到账，验收以背包里的 `(T)BambooPole` 为准。

1. 用 `observe.special.next_mail_id` 核对威利来信。找到信箱入口，调用 `special_open`，检查回执的 `mail_id` 与 `registered`。从新的 `observe.special.menu` 取得菜单 ID 后关闭原版信件。
2. 进海滩前核对时间、来信、已看状态及背包容量。已有竹竿时直接记录持有。事件已看却无竹竿时保留未到账状态，暂停过场路线。仍有领取资格时先预留一个空栏。满包时可先通过已授权的普通箱存放腾位，再用 `observe` 核对空栏。
3. 从镇上已观察到的出口经 `travel_to` 抵达海滩。进入原版剧情后，导航可能返回 `player_busy`。重读 `observe.social.event_state`，核对事件 `739330`，按当前可用页用 `event_choose` 推进。核对恢复控制，并在新快照中确认竹竿入包。
4. 已进入剧情且背包没有空栏时，原版可能打开保留待领竹竿的强制溢出菜单。看到过场中无可用对话页且有未绑定普通箱的容器菜单时暂停，由玩家接管。专项流程不会关闭该菜单、转移或丢弃物品，也不能从容器快照核实其内容。

```sh
uv run --locked pytest tests/test_spring2_willy.py -q
uv run --locked pytest -m 'not live'
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
```

静态核对来自原版海滩事件资源和原版奖励处理。离线专项通过实际 MCP stdio 连接合成桥，验证读信、进海滩后重观察、逐页推进、竹竿到账、已有或已看的防重，以及满包、时间已过、邮件缺失和旧桥未知时暂停。强制菜单用例断言仅发出观测。原版授予和菜单后态由夹具模拟，这条路线尚未接入季度宿主调度。

基于主线 `933facc` 验证，专项 9 项通过，完整离线回归 298 项通过并排除 92 项实机用例。AgentControl Release 构建零警告、零错误，关闭自动部署及打包。

P10 用夹具放入原版威利来信后实测了信箱读信。[P10 电视与信件](p10-special-audit.md#电视与信件) 自然到信、进海滩、竹竿入包，以及已经进入强制菜单后的现场接管仍待在专用档实机验证。
