# 季度参考宿主

在仓库根运行 `uv sync --locked`，并用 `codex login status` 检查已有 Codex CLI 会话。宿主通过客户端提交攻略，结果写到本地。先把下面任意一段攻略保存为 UTF-8 的 `strategy.txt`。

**春季示例**

> 第一年春 1 先领农舍礼盒的 15 颗防风草种子，只领一次。当天播种 15 格并把这些格都浇湿。攒够 50 木做一个普通木箱并放置，往箱里存 5 木再取回。正常上床睡觉，春 2 醒来后给昨天种的地至少浇一格，然后停下来报告。不得透支或卖工具。蓝帽协议先搁置。

**秋季示例**

> 第二年秋 5 开始，秋 7 结束。头等大事是秋 6 结束前播种至少 8 格蔓越莓。秋 7 结束前把其中至少 8 格浇湿。留 300 金，商店关门就先锄地，避免购买工具。紫色备忘录的符号无法解释。

```sh
uv run --locked stardew-season plan strategy.txt --game-date 'Spring 1, Year 1' > spring-plan.json
uv run --locked stardew-season progress spring-plan.json --game-date 'Spring 1, Year 1'
```

使用秋季攻略时，将日期和文件名分别改为 `Fall 5, Year 2` 和 `fall-plan.json`。秋季目标会保留，并显示为当前 M1 执行器未支持。日期上下文可省略。`plan -` 从标准输入读入攻略。首次生成后保留计划文件，后续查询直接读取它。

计划包含原文 `source_text`、目标 `goals`、约束 `constraints`、未识别项 `unrecognized` 和可确定的季程范围。每项目标的 `id` 在计划内唯一，`deadline` 采用游戏观测的日期格式，未知时为 `null`。`priority` 从 1 起，数字越小越优先。`prerequisites` 与 `alternatives` 保存前置条件和允许的替代方案。`success` 是一组 `metric`、`operator`、`value` 条件。`eq` 要求值与类型相同，`gte` 和 `lte` 比较整数。请核对未识别条目和模型推断出的条件。

### 可选春季采购目标

明确种子、目标背包量、预算、保留金和春季期限时，计划可包含 `shopping`。例如“春 2 结束前把背包马铃薯种子补到 2 颗，预算 180 金，至少保留 100 金”对应下列采购参数。其中 `buy_spring_seeds` 是 `goals` 中的目标 ID，采购直接使用它的 `deadline`。

```json
{"shopping":{"targets":{"(O)475":2},"budget":180,"reserve_gold":100,"goal_id":"buy_spring_seeds"}}
```

`targets` 当前接受青豆种子 `(O)473`、花椰菜种子 `(O)474` 和马铃薯种子 `(O)475`。数量是包含已有库存的正整数背包目标。预算和最低保留金均使用非负整数金币。数量等信息含糊时，保留原文和 `unrecognized` 中的未定项，计划省略 `shopping`。旧计划也可省略该字段。采购调度按运行和目标派生稳定轮次 ID，交易操作仍由执行器单笔编号。当前 `run` 的执行范围见下节。

## 只读购种预览

运行 `uv run --locked stardew-season preview-shopping input.json`。这个命令读取本地 JSON，并把分配、预计支出与余额输出到标准输出。预览是可选步骤，现有计划和采购入口照常可用。

| 输入字段 | 含义 |
| --- | --- |
| `farm`、`shop` | 两次 MCP `observe` 的 `observation` 对象。先在农场按目标格观测，再读取皮埃尔商店的金币报价。两次采样须属于同一存档、农夫、日期、游戏会话与控制代次。 |
| `plots` | 调用方已核对当天能到达且完成播浇的空闲格，每项提供农场坐标 `x`、`y`。需要耕作的格也须计入当天能力。`trellis: true` 单独声明不会阻挡后续路线的青豆架位。 |
| `explicit_targets`、`flexible` | 明确的背包目标映射及数量未指定的种子 ID 列表。明确数量优先。可行时每个灵活品种先占一格，之后把余量给灵活清单中的马铃薯。 |
| `budget`、`reserve_gold`、`goal_id` | 采购上限、钱包保护余额及现有计划中的春季目标 ID。留款包含已确定的夏季购种金。 |

已有种子计入分配，也占用地块。预览合并计算共用背包空栏，显示每种的已有量、新购量、报价和格坐标。有短缺或证据不足时，查看 `shortfalls` 或 `reason`。结果中的 `shopping` 可直接交给引用相同目标的显式计划。报价或地块变化后可重跑预览。

## 启动与恢复

提交一次攻略并保存生成的计划。`run` 使用同一安装的 MCP 服务，经 stdio 连接已载入的 AgentControl 存档。`STARDEW_GAME_DIR` 和 `STARDEW_BRIDGE_PORT` 沿用 MCP 的连接设置。为这次运行选择新的日志路径和运行 ID。

```sh
uv run --locked stardew-season run spring-plan.json --journal spring.sqlite --run-id spring-01
```

中断后，在同一个游戏存档上使用原运行 ID 和日志恢复。已有开始记录时，入口从日志加载原计划。若首次观测失败且日志尚无计划，重用原计划文件即可。

```sh
uv run --locked stardew-season run --journal spring.sqlite --run-id spring-01
```

实机运行同时保存一个私有的 `.sqlite.owner` 文件。它绑定运行 ID，只在启动本机 MCP 子进程时传递控制身份。保留该文件和对应的 SQLite 日志。已有日志的身份文件缺失、无效或属于另一运行时，入口以 `control_owner_unavailable` 暂停。

人工接管后，确认交还控制权再带 `--resume-control` 运行。执行器核对同一存档、农夫、日期及未结动作的后态。如果需要查旧采购回执，将由执行器按原参数调用只读 `shop_buy_receipt`。证据不足时保持暂停，保留原操作编号。

`run` 默认使用 `live`，离线演示可指定 `--backend fake`。内置假农场适合单日播种，状态随 MCP 进程退出而清除。恢复同一日志时保持后端一致。报告的 `execution` 显示执行器状态，`progress` 显示已核实目标、未支持目标和记录来源。退出码 `0` 表示执行轮结束，`3` 表示暂停并保留断点，`2` 表示输入或本地配置错误。

带 `shopping` 的计划会在春 2 的农务结束后按已观测的报价和计划预算采购，执行范围显示为 `m1_shopping`。离店时背包仍有缺额，执行以 `purchase_targets_unmet` 暂停并保留已核实的交易。只包含开局农务的旧计划沿用 `m1`。整季状态继续显示 `not_evaluated`。

计划明确要求从威利处领取竹竿时，入口把 `bamboo_pole_received eq true` 交给春 2 组合策略。该范围显示为 `m1_willy`，计划同时含有采购时显示为 `m1_willy_shopping`。进度核对同档的威利事件动作、竹竿入包和可操控的后态。已有竹竿会显示 `already_owned`，仅读信或看过剧情会保留待验状态。

`run` 和 `progress` 共用 `shopping` 核验结果。它从同一运行的结账快照与去重后的已核实交易核对目标背包量、预算、保留金与期限。结账之后的独立动作不会改变已经核实的采购结果。旧日志可用完成快照，已有库存达标时需要起点与完成快照支持零支出。`shopping_targets_met` 只表达这些采购条件，目标的额外条件继续独立核验。

## 新购春种播浇

原攻略明确要求把同轮新购春种种下并浇水，且计划另有有效 `shopping` 时，`plan` 可生成独立的 `purchased_spring_crops_planted_and_watered eq true` 目标。当前在春 2 核实采购与离店后原路返回，再按观测地块逐格播种和核实湿润。播种量来自已核实轮次的背包净增量。仅有库存目标时执行采购即可。库存原已达标且没有买入时，播浇目标没有可核实的批次，仍待完成。过期目标不安排播浇。

续跑仍使用原运行 ID 和日志。断线后对账已买和已播的操作，使用同一批次继续。采购进度以结账后态为准，播种消耗不会撤销采购证据。播浇进度将同轮净买入量、每格播种观测及批次结束时的湿润状态联立核实。只有额外包含春 5 首批防风草目标的计划会继续跨日。

## 从春 2 续到春 5

原攻略明确要求春 5 收齐春 1 原格的首批防风草时，`plan` 可生成独立的 `spring_5_original_parsnips_harvested eq true` 目标，期限为 `Spring 5, Year 1`。原格来自同一日志内春 1 的播种后态。首次运行继续使用同一条 `run` 命令，报告范围为 `m2_farm`。春 2 的浇水、可选领竿和采购处理结束后，宿主经观测到的出口回农场，再照料原格。春 5 按农务收获后态完成当前执行范围。

连续过夜依赖 `observe` 及 `farm_details(section=shipping)` 提供的床、结算菜单和当日信息，由 `farm_sleep` 核对次日后态、`farm_settle` 处理结算。断线时用原日志及运行 ID 继续，现有执行器先核对未结操作。手动跨日会触发日期保护。已完成的旧 M1 日志保留原记录和原计划。若旧日志内已经有新指标但运行在春 2 结束，会报告 `legacy_m1_completed`。

春 5 农务范围支持原格防风草。整季状态仍为 `not_evaluated`。

## 社区中心开场与卷轴

明确要求完成社区中心开场并确认开放时，`plan` 使用 `community_center_intro_completed eq true`。明确要求调查首张卷轴时，另用 `community_center_scroll_completed eq true`。分别保留原攻略的期限。单独提出卷轴目标时，须已开放社区中心。两个目标与已委托的早期任务和春 5 防风草收获可使用同一日志。剧情执行范围显示为 `community_center`。

开场核对原版事件已看、门禁开放和恢复操控；卷轴核对首卷轴已调查、巫师邀请已排程、到信箱或已读，以及菜单关闭并恢复操控。`run` 与 `progress` 使用同一运行、存档、农夫及日期的后态，按各自期限标出待办、逾期或晚于期限达成。卷轴及邀请保留为对应剧情证据。巫师到访及解读有独立目标，献祭仍显示为未支持。

符合条件时从巴士站原版入口进镇，开场窗口为春 5 起的晴天 08:00 至 13:00。遇到雨天或错过窗口时，只有计划有明确期限、次晨仍在期限内且同一日志已核实其他待办，宿主才会授权回家过夜。未完成的农务、到期钓鱼、未结算的鱼获出货、未决操作，以及在候选日内到期或无期限的未支持目标都会阻止授权。日期较晚的未支持目标仍保留在计划里。

宿主只在已验证的顺延次晨等待开场，等待期间会重新核对现场与待办。时钟冻结时保存待办并暂停。卷轴回执已入日志时，断线恢复会先校验现场，再继续关闭已打开的菜单；回执缺失且无法独立核实效果时保留原操作并暂停。

## 应邀见巫师并解读卷轴

攻略明确要求应邀见巫师、完成原版剧情并解读时，`plan` 单列 `community_center_wizard_intro_completed eq true`。该目标以当前农夫的事件 112 标志、卷轴解读标志和恢复操控为证，使用自己的期限。首卷轴和邀请的观测继续用于原卷轴目标。

社区中心因天气顺延的过夜与等待已排程巫师信的过夜分开授权。第一晚按开场及卷轴期限计算，尚未到期的巫师目标可留给后续。当天到期或已过期且仍未完成的巫师目标会阻止过夜。读取邀请所需的过夜须满足巫师目标期限及计划上限，并由同一日志证明当日农务和鱼获已处理。已排程的邀请只允许等待一个经核实的夜晚。邮箱按顺序读取，若邀请不是首封，入口暂停，处理前信后可用原日志继续。

## 首次入矿

攻略明确要求到达矿井首层时，`plan` 可单列 `mine_first_floor_entered eq true`，并保留原期限。入口沿现场出口接近矿井，核对原版事件 100162 已完成、恢复操控及生锈的剑入包，然后按观测到的大厅入口进首层。已有行程会核对同一运行、存档及农夫的访问标识、实际楼层和入层回执。铜矿和煤的采集仍为独立目标。

明确委托的春 5 收获先于入矿。农务结束时如果社区中心的晴天开场窗口已开放，先处理明确委托的开场。混合剧情计划在首层核实后经观测出口回农场一侧，再处理仍待完成的开场、卷轴或巫师邀请。当天待完成的首次入矿会阻止剧情过夜。单独入矿计划完成时留在首层。路由、现场开门证据或入层回执缺失时暂停，保留原操作编号与未完成进度。

明确委托首层采集时，`mining` 指定独立的 `entry_goal_id` 与 `materials_goal_id`。采集目标须有日期期限，使用 `mine_copper_ore_collected` 和／或 `mine_coal_collected` 的正整数下限。只有攻略也写明 `max_hits`（总敲击上限）、`return_by`（最晚返大厅的游戏 HHMM）及 `stamina_reserve`（体力留量）才生成行程。数量或界限未定时保留原文及未定项。

同一日志分别核对首层、清障敲击、原版回执与背包净增、以及当日返大厅。完成采集目标须满足实收下限和返厅期限。旧库存不计；缺额撤离后的恢复保留实收和缺额，避免再次入矿。缺少写操作回执时暂停核查。未配置 `mining` 的计划仍按原来的首层目标执行。

## 山湖钓鱼

攻略明确给出第一年春 2 至春 5 中的一天和正数鱼获目标时，`plan` 可生成独立的 `mountain_lake_fish_caught gte N` 目标与 `fishing` 配置。配置引用该目标的 `goal_id` 并固定 `outing_date`。抛竿次数、只给期限的愿望以及未定日期或数量保留在原文和未定项中。钓鱼使用背包中已有的可用鱼竿。入口采用 22:00 返场、至少预留 240 游戏分钟回程、24:00 停止当日动作的保守边界。

只有攻略明确要求出货多余鱼获，配置才启用 `ship_surplus`。出货只选本轮可核实的多余鱼获并保留每种至少一条。已核实的混合结算显示全箱到账金额 `shipping_income`，鱼获单独收入 `fish_income` 保持未知。出货后的结算可以延至次晨。

同一运行和目标使用稳定行程编号。断线时按原操作状态恢复，`run` 和 `progress` 以实际鱼获回执及入包增量计数。时间不足时可以在安全处把行动交回农务，鱼获仍待办或逾期。混合计划先处理行程及必要结算，再进入已委托的社区中心或矿井任务。

第一年春 2 至春 4 有两天或三天的明示行程时，使用 `fishing_itinerary` 列表。每项分别引用该日的鱼获目标，填写确切日期及该日的 `ship_surplus`。多日行程与单日 `fishing` 互斥。累计鱼获愿望、未定日期或数量保留为未定项。

多日进度按日期列出独立行程编号、已核实鱼获和结算，前一日超额不抵补后一天。次日先核实上一日的出货，再进行新一天的农务。跨日沿用已有的农务和出货结算许可，计划无法合法推进到下一预约日时暂停。旧单日行程及其日志保留原字段和编号。

## 执行证据与进度

游戏动作、日调度与恢复由执行器负责，通过 MCP 获取后态。当前开局和春 5 农务的执行指标如下。

| 指标 | 核实依据 |
| --- | --- |
| `parsnip_seeds_claimed` | 原版礼盒消失与背包种子增加 |
| `parsnip_tiles_planted`、`parsnip_tiles_watered` | 春 1 同帧定点快照的防风草和湿润状态 |
| `wood_chests_crafted`、`wood_chests_placed` | 木材和箱子背包差额、目标格的普通箱交互 |
| `chest_round_trips` | 同一个新箱与背包之间同品质同数量物品存取守恒 |
| `spring_2_reached` | 原版床铺过夜后的春 2 可操作状态，值为布尔型 |
| `spring_2_parsnip_tiles_watered` | 春 1 所种的地块在春 2 的干湿变化 |
| `spring_5_original_parsnips_harvested` | 春 1 原格逐格核对春 5 成熟作物消失且防风草入包，汇总全部不同原格的操作证据 |

进度读取 JSONL 时，用 `run_id`、`save_id` 和 `farmer_id` 选择这次运行。`save_id` 使用实际观测的 `save_key`，`farmer_id` 使用 `player.farmer_id`。`observed` 行保存采样后的 `evidence.after`。普通指标读取 `verified` 的 `evidence.metrics`，春 5 收获从对应的原格操作与观测后态推导。执行器从后态核实指标后，可以追加类似下面的记录。请使用计划文件中的实际目标 ID。

```json
{"run_id":"season-01","save_id":"save-01","farmer_id":"farmer-01","game_date":"Spring 1, Year 1","goal_id":"plant_parsnips","operation_id":"plant-window-01","status":"verified","mode":"synthetic","evidence":{"metrics":{"parsnip_tiles_planted":15}}}
```

```sh
uv run --locked stardew-season progress spring-plan.json --records evidence.jsonl \
  --run-id season-01 --save-id save-01 --farmer-id farmer-01 --game-date 'Spring 1, Year 1'
```

一条 `verified` 后态记录须覆盖该目标的全部条件。进度将按期达成、逾期达成、待验、已过期和未支持分别显示。`achieved` 统计按期达成的目标，`next_deadline` 指向尚未到期且受支持的未达目标。日期由调用方提供为当前观测。查询历史进度时，晚于该观测的记录不计入。

JSONL 中每条证据可携带自己的 `mode`。`synthetic` 表示模拟。`live` 表示记录声明来自实机且 `evidence.ref` 能定位原始记录，由验收人员复核。缺少这些信息的记录标为 `unverified`，仍可查询普通目标进度。存在多种来源时，`evidence_mode` 为 `mixed`。`live_acceptance` 始终为 `not_evaluated`，实机验收由[独立验收流程](validation/season-m1.md)核对原始材料。
