# AgentControl 矿井实时保护

矿井 81 层的实测记录里，农夫在 `12:33:16.914 UTC` 位于 `(13, 5)`，生命 100，最近一只史莱姆距 6 格。约 12 秒后下一帧观测到生命 0，怪物已到同格。两次观测之间没有动作请求。该记录没有观察到期间的每帧血量或攻击时间。

保护默认关闭。单人普通矿井第 1 至 120 层可使用 AgentControl 的 MCP 工具 `mine_survival`。请求需提供 `session_id`、`control_epoch`、`operation_id` 和以下参数。桥仍用 MCP 进程原有的控制身份。

| `mode` | 参数与效果 |
| --- | --- |
| `enable` | 提供 `min_health` 和 `lease_seconds`，生命阈值须低于当前最大生命。取得绑定当前农夫的 1 至 120 秒保护租约。 |
| `renew` | 提供 `lease_seconds`，使用原所有者、当前代次和新操作 ID。 |
| `disable` | 使用原所有者和当前代次，停用保护并停止该控制期的动作。 |

原请求重发与轮询只取原回执。保护独立于正在进行的命令和其轮询，动作租约过期也继续保护到保护租约截止。桥端 `observe` 的可选 `mine_survival` 字段给出是否启用、当前状态、剩余租约和被打断的操作 ID。危险时优先停止旧动作，并用原版近战、避让或退出矿井。低于或等于保留生命时优先尝试原版出口，路径不通时尝试一步远离逼近怪物。尚未建立食物消费授权接入。已启动的应对受同一保护租约限制。

保护打断原命令后返回 `mine_survival_interrupted`。若可能已施加作用，回执是 `unknown`。保留原请求代次，允许查原回执。开始应对和恢复操控都会轮换控制代次。宿主应重读当前血量、位置、矿层访问与原操作后态后再规划，保护不会续跑旧命令。停用、玩家接管、离矿、会话变更和租约到期均可结束保护。原生动作已经应用的部分仍需核验。

82 层验证记录中，农夫从 `(4, 5)` 移动到 `(5, 10)` 后被保护打断，目标矿石在 `(4, 10)`，旧回执为 `unknown` 且记录零敲击。新增的可选 `after.node_strike: "not_invoked"` 只在原 `mine_node` 因保护中断、同一农夫同一矿层访问仍可核实原矿石、且该操作未进入同步 `Pickaxe.DoFunction`、没有待决工具使用时签发。原状态、位置和背包回执继续保留。后一帧的掉落或背包变化须独立核验其来源。缺字段或已进入原版调用时，原回执的未知状态继续有效。脱敏的无界面 `MineClearance` 夹具覆盖移动中断、调用边界、待决工具、跨访问和无关背包增量。

保护自然恢复警戒时，`mine_survival.recovered_epoch` 记录桥刚切换到的控制代次。终止和新启用保护会清除此字段。矿井宿主用它区分自然恢复和接管后重新启用保护。

82 层的另一段记录中，`mine_node` 的预检观测为序号 34、代次 0。操作 `682436311589405f8df5d97eb8da3804` 的原生回执是代次 1 的 `failed / stale_control`，`before`、`after` 和 `route` 均为空。序号 35、36 观察到正在防御，序号 38–40 观察到恢复警戒，代次和 `recovered_epoch` 均为 2。桥先查同操作的缓存回执和活动任务，再校验控制代次。代次不符时在创建任务前退出。人工接管会递增代次并清除恢复标记，重新启用保护后还需要两次代次递增才能产生新的恢复标记。

矿井下降宿主在显式续跑时核对原生拒绝、同一会话、存档、农夫、日期和矿层访问，并要求同一保护租约已自然恢复。通过后把旧意图记为 `deferred / mine_descent_stale_control_rejected`，消耗一次尝试预算和零次敲击，保留原回执。宿主重新观测后才能用当前代次和新操作 ID 作出下一次决策。用原日志副本离线回放时，基线续跑停在 `effect_unverified`，修复后在代次 2 重新选出 `(7, 8)`，回放仅记录新请求。测试还覆盖新观测改变目标优先级，以及代次、身份、访问、回执或保护状态不符时保留未结意图。

离线验收使用 AgentControl Release 和无图形状态机夹具。夹具的中间威胁帧是合成数据，覆盖没有动作请求时的风险优先级、阈值、原所有者、临时中断、恢复、租约和接管。实际史莱姆反应距离、动态路线和真实离场效果仍需用独立测试档验证。

```sh
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$ISOLATED_GAME_REFERENCES" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet run --project tests/bridge/MineSurvival -c Release -- "$PWD/mods/AgentControl/bin/Release/net6.0/AgentControl.dll"
```
