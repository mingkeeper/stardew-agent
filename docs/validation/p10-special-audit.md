# P10 特殊玩法验收

目标版本为原版星露谷 1.6.15 build 24356。执行环境为 macOS、SMAPI 4.5.2、AgentControl 0.10.0、单人专用存档。覆盖表汇总旧版实测与本次证据，Windows 和多人单列待验。 [动作覆盖表](../action-coverage.md)

## 工具与证据约定

- `observe.special` 是可选的同帧对象。游戏桥从当前位置读取设施入口、可用状态、家具实例与朝向、墙面与地板区域、博物馆可见展格和馆藏、当前特殊菜单、街机、节日、坐骑及待读信件 ID。旧版本的 AgentControl、假后端和 StarDojo 可以省略该字段。
- 对设施从同一地图的 `special.entries` 取 `id` 和 `target`，调用 `special_open(target, entry_id)`。节日交互需在相邻格。对特殊菜单从 `special.menu` 取当前菜单 ID 和选项 ID，调用 `special_choose` 或 `special_close`。博物馆、锻造、信件各自还有专用参数。
- 草原之王使用 `arcade_input` 的方向和射击动作。祝尼魔赛车只有开始和跳跃输入，赛道自动前进。方向、射击、跳跃及赛车开始填写 1–3000 毫秒时限，时间结束立即释放，草原之王开始及暂停、恢复、退出填写 0。主动提前解除使用 `stop`，玩家接管使用 F8。草原之王的暂停由桥限定在本次街机实例，祝尼魔赛车使用原版暂停状态。
- 成功获知交通结果时，回执给出抵达地图、是否恢复控制及实际费用。选「否」在原版问答界面取消。付款后原版驾驶或过场独立运行，MCP 的 `stop` 或 F8 释放桥控制，未完成的结果为 `unknown`，需要重读地图与钱包。
- 用 `collection_check(item_id)` 查出货、捕鱼、古物、矿物、菜谱和馆藏登记。信件以 `letter_opened` 表示实际开启，以 `registered` 标明是否写入原版已读记录。锻造读原版配方和碎片费用，凭回执前后的实际材料与装备状态验收。
- 写操作使用 `observe` 返回的 `session_id`、`control_epoch` 和宿主生成的 `operation_id`。同一连接使用相同编号、参数重放回执，改变参数会返回 `operation_conflict`。

## 复跑

准备独立的游戏副本与空的 `XDG_CONFIG_HOME`，用独立回环端口。下面的 `STARDEW_GAME_DIR` 指副本中有游戏程序集的目录。构建生产模组和夹具，把各自的 DLL 及源码目录的 `manifest.json` 放入隔离的模组目录。AgentControl 的 `config.json` 设置 `{"Port":29889,"TakeoverButton":"F8"}`。夹具只在名为 `P10Test` 的专用档修改前置状态。

```bash
uv sync --locked --group dev
uv run --locked pytest -m 'not live'
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false
dotnet build tests/live/fixtures/p10/P10Fixture.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false
```

在标题界面创建专用档。在启动游戏进程前设置 `STARDEW_P10_FIXTURE_REQUEST`，向该路径写一行 `create` 即可请求夹具创建新档。游戏进程同时使用隔离的 `XDG_CONFIG_HOME` 和 `SMAPI_MODS_PATH`。等 `observe` 读到 `P10Test` 后，用同一个夹具路径运行下列命令。博物馆用例需要初始馆藏为空，建议每次整套复跑前新建测试档。

```bash
STARDEW_P10_LIVE=1 STARDEW_BRIDGE_PORT=29889 \
  STARDEW_P10_FIXTURE_REQUEST="$STARDEW_P10_FIXTURE_REQUEST" \
  uv run --locked pytest -m live tests/live/test_special_audit.py -v -rs
```

可设置 `STARDEW_P10_EVIDENCE` 将游戏回执保存到本地 JSON Lines。夹具准备地图、库存、站位、解锁标记或触发 SMAPI 的 F8 事件。家具、捐赠、锻造、上马和乘车等断言使用通过真实 MCP stdio 调用触发的原版操作。

离线回归 113 项通过，排除 72 项实机用例。AgentControl 和 P10Fixture 的 Release 构建均为 0 警告、0 错误。P10 的 9 个实机场景都取得通过记录。整组运行先通过 8 项，彩蛋节用例漏推进主持人串场对话，补上原版对话操作后用 `-k egg_festival` 单独复跑通过。生产模组在这两次运行之间保持相同。

PR #12 合入 `main` 的 `b3e2bb7` 后，离线回归 127 项通过，排除 85 项实机用例。AgentControl、P7Fixture 和 P10Fixture 的 Release 构建均为 0 警告、0 错误，关闭自动部署与打包。合并版本待在隔离存档复跑实机场景。

## 家具与布置

在农舍 `(5,7)` 以朝向 1 摆放 `(F)0`，选用物品格位清空。同号重放取得相同回执，改变朝向参数的同号请求返回 `operation_conflict`。第二张椅子因占用被拒，背包仍有该件。原椅旋到朝向 2 后拾回，同一家具实例从地图消失，背包件数恢复。使用 `(FL)77` 后地板登记变为 `77`。在卧室 `(6,1)` 使用 `(WP)20` 后墙面登记为 `20`，再挂上 `(F)1602`，回执确认家具落点和各自背包扣减。 [实机用例](../tests/live/test_special_audit.py)

## 博物馆

从柜台打开原版捐赠菜单，把 `(O)60` 从背包捐到 `ArchaeologyHouse (26,5)`，数量 2 → 1。尝试把 `(O)62` 捐到占用展格返回 `display_blocked`，仍有 2 件。把原馆藏移至 `(29,5)`，旧位置清空，`collection_check` 从 `not_registered` 变为 `registered`。该场景前后观测序号 39 → 42。 [实机用例](../tests/live/test_special_audit.py)

## 节日

在原版秋季集市通过摊位 `Temp (16,52)` 打开星星币商店，购买一株 `(F)1307`，星星币 200 → 100，物品入包。经弹弓摊位报名，核对原版小游戏启动与金币 2000 → 1950。本轮在小游戏中选择停止，原版读数为 0 分、星星币增加 0，回到集市。经边界选择离场，实际抵达 `Farm (64,15)` 且恢复控制。 [实机用例](../tests/live/test_special_audit.py)

在彩蛋节与刘易斯交互，选择报名并继续原版串场对话，进入 `eggHunt`。点按 `Temp (18,9)` 的指定彩蛋后该入口消失，分数 0 → 1。颁奖及其他赛事场景仍待补验。 [实机用例](../tests/live/test_special_audit.py)

节日快照还报告原版赛事计时、分数、当前小游戏及可观察奖品。集市钓鱼结束与大力士击打有专用入口，验证状态见覆盖表。 [P10 动作覆盖](../action-coverage.md#p10-动作)

## 街机

两台机器分别绑定酒吧坐标 `(33,17)`、`(35,17)` 与当前实例。草原之王开始后，600 毫秒右移使横坐标 384 → 492，300 毫秒向上射击使可见弹体 0 → 1。暂停与恢复标志随操作变化。长按过程中触发 F8 增加控制代次，随后的两次横坐标一致，退出后仍在酒吧且玩家恢复控制。祝尼魔赛车缺骷髅钥匙时返回 `not_unlocked`，解锁后选进度模式，等待 `input_ready` 后从标题进入赛道，按住跳跃时横坐标增加、读到比分 90，随后核对暂停、恢复与退出。 [实机用例](../tests/live/test_special_audit.py)

## 骑乘和交通

在 `Farm (65,15)` 核对上马与下马的原版骑乘状态。巴士锁定时返回 `not_unlocked`，在票价问答选「否」和司机不在时分别得到 `choice_cancelled` 和 `boarding_rejected`，钱包保持 2000。正常登车抵达 `Desert (47,25)`，钱包 2000 → 1500。巴士站矿车到 `Town (105,80)`，金币差为零。威利船从后舱到 `IslandSouth (21,43)`，金币 2000 → 1000。乘船夹具已设置看过首次旅程。 [实机用例](../tests/live/test_special_audit.py)

## 锻造

在火山 `Caldera (22,22)` 面向锻造台。用 `(W)4` 和 `(O)64` 请求锻造，零碎片时返回 `materials_insufficient` 且红宝石仍有 2 枚。准备 30 碎片后完成原版锻造动画，碎片 30 → 20、红宝石 2 → 1，武器回包，最大伤害 80 → 88。前后观测序号 50 → 52。 [实机用例](../tests/live/test_special_audit.py)

## 电视与信件

在农舍打开电视并选择 `Weather`，结果出现新的节目对话 ID。农场 `(68,16)` 的信箱打开原版 `spring_2_1`，正文可读且出现原版已读登记，随后无待读信件并可关闭信件界面。夹具另添加一封分页控制信件，通过原版信箱和翻页按钮从第一页到第二页，旧菜单 ID 返回 `stale_menu`，用新菜单 ID 可回第一页。 [实机用例](../tests/live/test_special_audit.py)

## 剩余场景

- 按 [动作覆盖表](../action-coverage.md) 逐项追踪未实现和未验证的手势，以及未盘点的地图或菜单。完成每条时保存目标游戏版本、场景、MCP 参数和原版前后态，单纯桥接响应只算离线证据。
- 带附件信件、博物馆奖品、锻造更多配方及逆锻造需要对应专用状态。不同节日的报名、奖励、商店货币、完成比赛与额外小游戏需要各自的活动复现。
- P7 已验证未修复的船被拒、付款前接管后选择取消，以及付款后接管仍继续航行。P10 的特殊菜单路径仍待验证船票取消和接管，首航演出及返程也需要独立用例。两台街机的自然通关结果与各屏幕退出需补验。Windows 待实机复跑。 [P7 船票证据](p7-social.md#macos-单人实机结果)
