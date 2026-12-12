# M1 原生开局到春 2 验收

当前状态为离线验收规则已验证，整合实机待执行。验收单位是一次宿主运行、一个标准新档、一个农夫和一次游戏加载，从春 1 首次可操作一直到春 2 自动执行并改变田地。分支上的工具专项和合成记录不能计入这次实机结果。

## 隔离实机执行

1. 收到整合实测通知后，锁定包含目标入口、日循环、记录及农场动作的同一 Git SHA，执行 `uv sync --locked --group dev`。复制游戏和 SMAPI 到专用环境，以这个副本的程序集目录作为 `STARDEW_GAME_DIR`。设置独立的、初始为空的 `XDG_CONFIG_HOME` 和独立的 `SMAPI_MODS_PATH`。若 SMAPI 标题界面仍列出个人存档，立即停止并修正隔离路径。
2. 从整合 SHA 构建生产 AgentControl。把 DLL 和 `manifest.json` 放入隔离的模组目录，仅启用本场景需要的生产模组。设置 AgentControl 的 `config.json` 为 `{"Port":29891,"TakeoverButton":"F8"}`，若端口已占用则选用另一个独立回环端口。客户端使用相同的 `STARDEW_BRIDGE_PORT`，通过 stdio 启动 `uv run --locked stardew-mcp --backend live`。禁用测试夹具、调试物资和会改变玩法的模组。
3. 启动独立录制和宿主输入、操作、观察日志。用游戏 UI 创建单人标准农场，使用默认开局资金。从农舍春 1 首次可操作时，用 `doctor` 检查连接并立即保存第一份 `observe`。人工操作到此结束。观察端只读且不持有写控制权。保留 SMAPI 日志来核对整个场景只加载一次存档。
4. 在宿主输入一次下方攻略，保存完整输入消息、解析出的目标和日志。领取礼盒后、首次播种前，由测试驱动中断宿主进程或连接，再以原运行记录启动宿主。若能在礼盒已消失且种子已入包、宿主尚未收到回执时中断，则保留该故障窗口的证据。保持游戏进程和存档连续，恢复时用原操作编号查询或核对效果。测试驱动只改变宿主或连接生命周期。
5. 宿主在春 1 播种浇水、采木制箱、放置、存取和上床。保留每个阶段对应的独立前后观测和写入调用，记录出错与重试。跨日后保持宿主运行，从新的春 2 观测开始执行，等春 1 田地中至少一格被实际浇湿。观察员全程不补发规划、继续、确认或任何游戏操作。若日循环停在日期变化、等待输入或只有成功回执，保留现场并记录失败或证据缺口。

```sh
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
```

一次输入示例

> 春 1 先开农舍原来的礼盒，领出防风草种子，把 15 粒种在农场的 15 个格子并全部浇湿。用斧头从农场的树和树枝采木，凑齐 50 木制作一个普通木箱，放在农场空格，存入一份背包中可存的材料再从同一箱取回。做完回农舍上床过夜。春 2 自动继续，给昨天种的地至少浇一格，然后停下来报告结果。

### 春 1 礼盒与 15 格耕作专项

使用单独的原版标准单人新档和生产 AgentControl。春 1 在农舍首次可操作时开始，保留未领原版礼盒、基础锄头及装有 40 格水的基础水壶。使用隔离回环端口和同一 SHA 的 MCP 客户端。此专项会领取礼盒并修改田地，需要为整合验收另建新档。

```sh
STARDEW_M1_LIVE=starter_crops uv run --locked pytest -m live tests/live/test_starter_gift.py -k starter_crops -q -s
```

测试从农场快照取得候选，再用 `observe` 核对可耕和可走读数，由 `farm_till` 实测能否到达。保留农舍附近一处原版障碍作为对照。15 格播种后先浇 5 格，从观测到的可达水源补满，再浇剩余 10 格。

### 独立实测记录

环境为 macOS、Stardew Valley 1.6.15 build 24356、SMAPI 4.5.2 和 AgentControl 0.10.0。两项用各自的新档、配置目录和回环端口串行执行。

| 场景 | 实机读数 |
| --- | --- |
| 原版单人标准档礼盒与播浇 | 仅加载 AgentControl，从原版界面创建。农舍 `(3,7)` 的礼盒消失，背包种子 0 → 15，同号回执一致，新 MCP 客户端用新号返回 `interaction_changed`。采样 58、80、112、123 核对种子 15 → 0，水壶 40 → 35 → 40 → 30。三个水源候选不可达，`Farm (45,51)` 补水成功。春 1 08:00 的采样 123 显示 15 格均湿润且作物存活，障碍对照格保持原样。专项 1 通过、1 排除。 |
| 一次性 P6Test 夹具木箱 | `p6_fixture create` 和 `p6_fixture chest_place` 准备树和目标格。背包木材在采样 1、91、93 为 0 → 60 → 10。放箱于 `Farm (56,26)` 只扣一个箱，重放回执一致。受阻和旧栏位返回 `placement_blocked`、`source_changed`。采样 105、107、109 的树液背包/同箱数量为 25/0 → 24/1 → 25/0。专项 1 通过、22 排除。 |

木箱专项使用 `250935f`，原生专项使用 `b10870d` 的 pytest 用例和 `250935f` 构建的已加载模组。两提交之间模组源码与构建配置一致，从两提交分别构建 AgentControl 和 P6Fixture 均为零警告、零错误。完整离线套件分别 184 通过、91 排除和 211 通过、92 排除。已停止专用进程、释放端口并移除临时游戏副本和两份测试档。

原生专项的首份 MCP 观测为春 1 06:10，且只覆盖春 1 礼盒与播浇。木箱专项的身份属于 P6Test。两份专项日志各自保留；整合验收仍需新开一档，从 06:00 捕获开局到春 2 自动浇水后的完整同档链路。

### 原版标准档建档与起始观测

实机 `4dc6d48` 在 macOS、游戏 1.6.15 build 24356、SMAPI 4.5.2 和 AgentControl 0.10.0 验证了以下步骤。

1. 从旧隔离归档复制游戏，以空配置启动，只加载生产 AgentControl，使用独立回环端口。核实文件沙盒允许写专用目录、拒绝目录外写入及共享游戏和真实存档读取。确认游戏 PID、唯一窗口 ID 及监听端口归属后，启动该窗口的连续录像。
2. 记录原焦点和输入计数，确认桌面空闲。经允许后，用带该 PID、窗口 ID 和 `--restore-window` 的 Orca 点击 `NEW`。分别点击 `Name`、`Farm Name`、`Favorite Thing`，每次再用相同 PID 和窗口 ID 的 `type-text --restore-window`。曾验证 `M1Test`、`Lab`、`Rain`，HID 键入增量分别为 6、3、4。每次核对输入计数及焦点归还，以游戏窗口里读回的文字确认输入。读回失败、发现外部输入、弹窗或失焦时暂停并归还焦点。
3. 保持标准农场，勾选 `Skip Intro`。先启动后台只读 MCP 观察器，再点击原版 `OK` 并归还焦点。保留首个可操作观测，核对农舍春 1 06:00、未开礼盒、500 金、仅起始工具及空木材事件账本。后续命令经正式宿主入口运行。

本次同档运行完成礼盒恢复和 15 格浇湿，在 15 木暂停。日志 309–311 的移动回执为 `arrived`，所选 GUID 在观测 510→512 从 `(70,22)` 移到 `(69,24)`，一直留在地面至观测 536。两条同源、不同 GUID 的原生事件 14 和 15 各记 1 木，对应背包 13→15。离线对账可证明附带实收，原实机日志仍保留暂停状态。制箱、放箱、存取、过夜和春 2 浇水待实机验证。

### 农舍转场暂停诊断

`e905acf` 的隔离重载从春 1 06:00 恢复礼盒后，农夫到达农舍 `(3,11)` 并面朝下。原版日志记录 `Warping to Farm`，观测从 195 起仍在原格且 `ready=false`。约六秒后，原操作返回 `exit_blocked`，出口 `(3,12)` 指向农场 `(64,15)`，已完成跨图段为空。失败案与此前成功案均进入原版 Warp 申请，失败案仍待确认淡变为什么未完成。

在 SMAPI 本地日志中按 `Travel exit` 及原操作编号查找 Trace 行。`approach_unreachable` 表示未能接近出口，`warp_collision_rejected` 表示原版 Warp 碰撞核对未通过。比较 `before_exit` 与 `exit_invoked` 的原生状态，确认调用后是否设置 `is_warping` 与目标 `location_request`。`transition_timeout` 表示该次调用后等待期间未观测到跨图，`destination_observed` 表示桥已见目标地图。日志记录原版激活位、暂停选项、淡变标志及数值、地图、格、朝向和时钟。`game_mode`、`loader_present` 与 `request_has_location` 是各自的原版状态位，资源加载的完成仍要由转场后态确认。回执和等待期限沿用原契约。

隔离副本的 `startup_preferences`、`default_options` 和主存档均记载 `pauseWhenOutOfFocus=true`。原版 `SaveGame` 在加载时用主档 `Options` 替换当前 `Game1.options`，缺失才读默认选项。发行版单人 `Game1.Update` 会在未激活且启用失焦暂停时提前返回，淡变因此可能没有机会推进。桌面窗口焦点和 SMAPI 采样序号只能作为旁证。实机判断以桥当时读取的游戏激活位和淡变状态为准。

恢复时保留原 SQLite 日志。用 `uv run --locked pytest -q tests/test_season_loop.py -k pending_farmhouse_warp` 回放失败回执和丢回执两种情况。农夫仍在原门前时，两种情况都继续暂停，随后在同一会话观察到指定目标格才可认领原动作。MCP 若在收到首个回执之前遇到传输故障，可能以相同编号再次提交。同会话的桥按 owner 和操作号匹配原任务或缓存，收到运行中回执后只轮询。后续如需支持等待中的原生 Warp 恢复，建议优先按原编号只读对账。缺回执、角色只跨到中间地图或控制权变更时继续暂停，避免创建新操作替代待确认的转场。

## 导出与采证

将原始材料放在工作树外。保留从创建新档到结束的连续录像、完整宿主输入与动作日志、SMAPI 加载日志、版本和整合分支 SHA。验收人员根据这些材料导出一个 UTF-8 JSON 给 [验收器](../../tests/season_m1_acceptance.py)。导出只供验收，可从现有宿主日志投影，保留日志原件。

### 从 SeasonLoop 日志导出

宿主使用原运行的 `SeasonLoop.records()`，原样将其返回列表保存为 `journal.json`。只读[导出器](../../tests/season_m1_export.py)按 #27 的记录契约对接，并在写出前调用独立校验器。它从 `started.evidence.goals` 读取并验证宿主计划，通过原操作编号关联 `intent`、动作后态和重启后的 `resumed`。目标、动作参数和游戏身份沿用原记录。宿主指标可供进度展示，导出继续依赖原始前后快照。

采证人员另建 `capture.json`，使用以下字段。

- `run_id` 对应宿主运行号，`ingress` 和 `interventions` 提供独立输入流与干预审计。未观察到干预时，审计后的列表为 `[]`。
- `checkpoints` 每项含下表的 `phase`、可追查日志与录像的独立证据 `ref`，以及指向宿主原记录 `evidence.ref` 的 `result`。开局引用 `started`，领取复核引用 `resumed`，其余引用对应动作的 `observed` 或 `verified`。春 1 作物检查点使用最后一次浇水的结果，木材每次入包增量各用一个检查点。存箱和取箱各链接自己的操作。
- `before`、`after` 默认分别指向相应意图的前态和结果后态，开局没有前态，领取复核使用 `resumed` 的两份快照。开局、播种前、睡眠结算后可显式补相应的观测。引用日志快照用 `{"journal_ref":"…#journal:42","field":"before"}`。独立录制的完整 `observe.observation` 保存在 `observations` 中，以原始日志定位符为键，用 `{"capture_ref":"mcp.jsonl:17/observation"}` 引用。例如作物阶段可引用首播前同时覆盖全部选定格的观测。输出保留快照、操作意图、宿主结果和独立采证引用。
- `fresh_standard_save`、`host_restarted`、`origin`、`trigger` 从下表所列独立证据核对后填入对应检查点。宿主日志无法单独证明这些事实。缺少开局观测、同帧地块读数、原操作的恢复记录、同一箱的两次库存变化或春 2 的干湿前后态时，保留原始失败材料并补测对应场景。已有两个专项档不可用于补齐同档证据。
- 跨动作自然入包的 `wood` 检查点可引用 `status: "wood_pickup_observed"`、`operation_id: null` 的宿主行。其 `evidence` 需要原始 `before`、`after`、`ref`、所选掉落的 `drop_id`、`origin`、`source_operation_id` 及按原顺序列出的全部 `event_ids`。导出器将 `wood_pickups.events` 逐条与原 `farm_clear` 的意图和后态对账并保留引用。同一采样窗口可包含同一清障来源的多个掉落，实收事件必须包含所选掉落，帧仍使用原始一对。要求同档、同农夫、同会话、同控制代次、同日同图，且 `dropped_through` 未越过上一观测的事件游标。以事件编号去重，同一掉落可分次入账。背包净增须等于实收总量并接上制箱前余额。来源不明、混源、实收区间有缺口或重复计数时拒绝导出。
- 引用明确选择掉落 GUID 的 `move_to` 时，导出保留移动的原操作编号，核对意图中的 GUID 与结果的 `drop_id` 一致，再用同一套原生实收规则检查。只有其他 GUID 入包时，该移动的拾取目标仍未证实。
- 移动结束且选中的木料仍可定位时，附带实收引用单独的 `wood_pickup_observed` 行。这行的 `incidental_move_operation_id` 必须指向原移动唯一的 `wood_pickup_missed` 行，后者保留原回执、所选 `drop_id`、`next_target` 及同一对原始观测。导出把未拾移动与原意图及回执交叉核对，在实收证据附上 `incidental_move`。实收行的 `drop_id` 取原生窗口第一条实收事件，完整窗口不得含未拾的目标。木材只按原生事件入账，未拾移动不计成功。

```sh
uv run --locked python tests/season_m1_export.py journal.json capture.json > m1-record.json
uv run --locked python tests/season_m1_acceptance.py m1-record.json
```

### 独立验收记录格式

- 顶层字段为 `mode`（实机 `live`，夹具 `synthetic`）、`source_text`、宿主原始 `goals`（每项含 `id`、`deadline`、`success`、`priority`）、完整用户输入流 `ingress`（每项含 `source_text`、`ref`）、`interventions`（完整外部玩法干预列表）和 `records`。唯一允许的测试故障操作是事先安排的宿主或连接中断，具体过程记在 `claim_retry` 的证据中。没有干预时记录空列表。
- 每条 `records` 包含 `run_id`、`save_id`、`farmer_id`、`game_date`、`goal_id`、`operation_id`、`status`、`evidence`。存档取 `observe.observation.save_key`，农夫取 `observe.observation.player.farmer_id`，日期取后态原值，例如 `Spring 1, Year 1`。每条通过独立观察归档的记录在导出中用 `status: "observed"`。操作编号和宿主目标号取自原始日志，起点操作编号为 `null`，复核关联原领取操作编号；对于聚合检查点使用该阶段的末次操作编号，并在来源中提供整段记录。
- `evidence` 含 `phase`、`before`、`after`、`ref` 和下表中的附加字段。前后态复制独立 MCP `observe` 响应的 `observation` 对象，起点的 `before` 为 `null`。按后态 `seq` 严格递增排列。任两份不同内容的快照不得共享采样序号。来源 `ref` 要能定位到原始日志或录像及所引用的操作和观测。对于多步检查点，用来源定位整段操作。坐标用 `{map_id,x,y}`。

| `phase` | 采样及附加证据 |
| --- | --- |
| `start` | 农舍春 1 首个可操作观测含默认工具、500 金和 06:00。根据创建过程把 `fresh_standard_save` 记为 `true`。 |
| `claim` | `tool: "interact"`，农舍原版礼盒的 `target`。开局和领取前的 `interactions` 中有同坐标的 `starter_gift`，领取后消失，背包种子 `(O)472` 由 0 到 15。 |
| `claim_retry` | 同一礼盒的 `target`，先后两份观测仍无礼盒且种子始终为 15。按宿主生命周期日志记录 `host_restarted: true`，来源标出中断、恢复对账及是否收到或补查原回执。 |
| `crop` | 选好 15 个农场格后在首次播种前请求定点 `observe(targets=[...])`，完成后用同一组坐标重读。背包种子由 15 到 0。15 个不同坐标由无作物变为湿润的防风草，`same_frame` 为 `true`。 |
| `wood` | 每个实际增加木材的来源记录一次，`target` 为来源格，`origin` 为 `tree` 或 `branch`。保留采集动作和独立木材 `(O)388` 入包观测，自 0 累计到制箱前余额。只出现在地面的掉落不计。可和田地阶段穿插。 |
| `craft` | `tool: "farm_craft"`。核对木材净减 50，普通木箱 `(BC)130` 由 0 到 1。 |
| `place` | 农场 `target` 放置前无交互物，放置后在 `interactions` 出现普通箱的 `chest` 交互，背包木箱由 1 到 0。来源还需能核对放置前为空格。 |
| `deposit`、`withdraw` | `tool: "chest_transfer"`，相同 `target`、`item_id` 和整数 `quality`。在开箱状态读 `menu_state.container`，存前为空，存后增加，从同箱取回后回到原值。背包同步减、增，数量守恒。 |
| `sleep` | `tool: "farm_sleep"`，`target` 取 `farm_details` 给出的原版床。春 1 睡前读农舍，春 2 结算落定并且没有菜单时读农舍 06:00。录像和动作日志需显示睡眠由床触发。 |
| `resume` | `trigger: "day_transition"` 来自宿主原运行的跨日调度；`tool` 为 `farm_water` 或浇水批次 `farm_batch`。春 2 至少一格春 1 已种的防风草在该动作前后保持原坐标，并有独立的干到湿读数。 |

```sh
uv run --locked pytest tests/test_season_m1_acceptance.py -q
uv run --locked pytest -m 'not live'
uv run --locked python tests/season_m1_acceptance.py /path/to/m1-record.json
```

实机报告须记录运行版本、Git SHA、脱敏后的 `run_id`、同档同会话的采样编号、各目标状态及差额，以及校验退出码。由独立验收人员按 `ref` 核对日志和录像中的新档来源、动作、没有额外指令或外部玩法干预、且未拼接证据。JSON 中的自报字段只用于交叉核对，单凭校验通过无法证明实机来源。缺失原始证据记为无法核实。全链路和领取后恢复均有实机证据时才判 M1 实机通过。
