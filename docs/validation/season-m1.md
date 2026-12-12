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

测试从农场快照取得候选，再用 `observe` 核对可耕和可走读数，由 `farm_till` 实测能否到达。保留农舍附近一处原版障碍作为对照。15 格播种后先浇 5 格，从观测到的可达水源补满，再浇剩余 10 格。记录逐格坐标、种子差额、湿润状态、水壶读数和采样编号。专项实机待执行。

## 导出与采证

将原始材料放在工作树外。保留从创建新档到结束的连续录像、完整宿主输入与动作日志、SMAPI 加载日志、版本和整合分支 SHA。验收人员根据这些材料导出一个 UTF-8 JSON 给 [验收器](../../tests/season_m1_acceptance.py)。导出只供验收，可从现有宿主日志投影，保留日志原件。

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
