# 矿井杂草清理

81 层旧记录中，原版寻路在清掉数块岩石后仍报告梯子不可达。序号 20 的观测记录了 51 个被原版碰撞判为不可通行的杂草格，其中 `(14, 6)` 接近农夫。背包第 4 格为普通镰刀 `(W)47`。原日志只有通用杂草种类，无法确认当时每格的物品 ID 或判定哪一格是唯一堵点。

隔离 1.6.15 程序集的 `MineShaft.tryToAddAreaUniques` 显示普通 80 层区段生成 `(O)316` 至 `(O)318`。桥仅在普通矿井 1 至 120 层将原版具体对象写入 `observation.mining.weeds`，需同时满足原版 `Object.IsWeeds`、已知矿区生成 ID 和可见性。每条含 `id`、`item_id`、`target`、`remaining_durability`。`mining.scythe` 给出背包首把原版镰刀的 `slot`、`item_id`、`hit_damage` 与 `stamina_per_hit_upper_bound`。该伤害取自原版 `Object.performToolAction` 的杂草分支。摇动冷却中的正耐久杂草会被拒绝挥击，宿主可用新观测重估。

`mine_scythe` 要求 `session_id`、`control_epoch`、`operation_id`、`target`、`visit_id`、`target_id`、`tool_slot`、`tool_item_id`。桥在接近过程中重新核对矿层访问、对象和镰刀，在相邻格朝目标挥一次。原版范围可能波及相邻对象或怪物。回执列出 `swept_tiles`、`cleared`、`changed_tiles`、`outside_target` 四组标准 TileRef 坐标。

同访问内原版扫掠命中并移除原目标且该格仍无对象时，回执为 `succeeded / weed_cleared`，`after.target_cleared` 为真。只核实耐久减少时为 `partial / weed_damaged`。未知或实时保护中断仍保留原命令编号和代次，不按新编号重挥。换层或无法核验时，宿主先暂停并查回执。清除之后从新帧 `route_passable` 核对路线。掉落和入包沿用 `mine_pickup` 原有证据。

81 层脱敏回放记录了一次从 `(10, 4)` 走到 `(9, 7)` 的保护中断，目标杂草在 `(9, 10)`。旧回执只保留通用矿井帧。新桥在走近之前绑定这次操作的杂草实例与镰刀。只有原农夫、访问、杂草和镰刀在中断时仍能核实，且该操作尚未提交原版工具动作、角色也没有正在使用工具时，原回执才附上 `after.scythe_swing: "not_invoked"`。位置及库存等已有证据用于各自的核对，顶层状态沿用原判定。已发起挥击仍走原版扫掠证据路径。旧回执缺少证明时继续保留未知。

离线专项使用隔离程序集核对原版对象、首镰、身份、范围记录和部分损伤，并用合成 MCP stdio 场景覆盖丢回包及同身份重连。夹具的物体变化是合成输入。实际游戏的完整挥击、角色控制、路径和拾取组合仍需独立测试档验证。

构建和运行命令见 [矿井工具与寻路验证](p9-mining.md)。无界面夹具运行时须与隔离游戏程序集的架构一致。
