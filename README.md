# 星露谷物语 MCP 服务

在支持本地 MCP 的 AI 客户端里问“我在哪里，背包还剩多少防风草种子”，客户端就能调用 `stardew-mcp` 读取游戏。模型选择、对话和任务规划由客户端负责。本仓库交付 Python stdio 服务、游戏适配器和一组能单独验证的工具。

**开发从本仓库的 `main` 开始。** 主线包含 DSH 的离线农场、StarDojo 适配器、AgentControl 模组，以及 Codex 的 MCP 入口。上一级的 `stardew-anima-main` 和 `stardew-anima-dev` 是参考项目。各阶段的工具和验收记录见下文。[路线图](docs/mcp-roadmap.md) · [DSH 成果与实机记录](docs/validation/2026-12-02-t2.md)

## 连接客户端

在仓库根目录安装依赖，复制第二条命令输出的绝对路径。

```powershell
uv sync --locked
(Resolve-Path '.venv/Scripts/stardew-mcp.exe').Path
```

在客户端添加名为 `stardew` 的本地 **stdio** 服务。将“命令”设为上述路径，“参数”填为两个独立的值 `--backend` 和 `fake`。启动后让客户端列出工具并调用 `observe`。离线示例应显示地图 `Farm`、农夫坐标 `(64, 15)`、防风草种子 15 颗，结果标有 `backend: fake`。

使用 `mcpServers` JSON 配置的客户端，可以在同一仓库运行下面的 PowerShell，直接生成带本机路径的配置段。它只打印配置。

```powershell
$serverPath = (Resolve-Path '.venv/Scripts/stardew-mcp.exe').Path
@{
    mcpServers = @{
        stardew = @{
            command = $serverPath
            args = @('--backend', 'fake')
        }
    }
} | ConvertTo-Json -Depth 5
```

连接真实游戏时，将 `fake` 改为 `live`，在客户端的服务环境中设置 `STARDEW_GAME_DIR` 和 `STARDEW_BRIDGE_PORT`。通过 SMAPI 加载 AgentControl 和存档后先调用 `doctor`。省略 `--backend` 时 MCP 默认连接 `live`，游戏关闭时也能查看诊断。

**真实游戏默认使用 AgentControl。** 它在一次游戏更新中读取农夫、目标格和背包。使用上游 StarDojo 模组时，在 MCP 或调试 CLI 的参数中加 `--bridge stardojo`，也可在宿主中设置 `STARDEW_BRIDGE=stardojo`。命令行参数优先。两种模组各自监听回环端口，同时加载时要给它们分配不同端口，客户端连接所选模组的端口。

**合作会话按本地角色接入。** 需要自动控制的客户端安装 AgentControl 和配套 MCP，升级 DLL 和 manifest 后重启 SMAPI，从「合作」载入存档。不同电脑可使用相同的默认端口 `10783`，同一台电脑上的多个独立游戏进程需要为各个桥分配不同端口，分别设置 `STARDEW_BRIDGE_PORT`。用 `doctor` 核实版本和当前可用工具。合作出行和钓鱼从 0.7.0 起支持，见[复跑记录](docs/validation/p8-fishing.md#合作会话)。

**多人联机、单人下矿需要 AgentControl 0.11.0 或以上。** 真人房主正常开房即可。AI 帮手在自己的客户端加入房间，到矿井大厅后启动[自主冲层](docs/mine-supervisor.md)。其他玩家可以在农场或不同矿层活动。同层出现队友时，帮手停止自动操作。见[联机实测和限制](docs/validation/mine-coop.md)。

**按图经营标准农场** 使用 AgentControl 0.12.0 和 [`stardew-farm`](docs/farm-operations.md)。帮手本机自动识别右侧池塘上方的仓储候选格，按明确额度整理备货、耕作、照料动物、续产和出货。可先运行 `uv run --locked stardew-farm docs/examples/farm-shift.json` 只读预览。[隔离验收](docs/validation/farm-operations.md)列出已通过的离线检查和待验实机场景。

## 当前工具

| 工具 | 输入 | 输出 |
| --- | --- | --- |
| `doctor` | `{}` | 所选后端的就绪情况。真实模式分别报告游戏进程、桥连接、存档和可见字段。 |
| `observe` | `{}` 或 `{"targets":[{"map_id":"Farm","x":64,"y":16}]}` | 农夫、游戏时间、背包、地块、地图出口、可交互对象和当前菜单。目标使用同图绝对坐标，每次最多 16 格。`watered: null` 表示水分未知。 |
| `move_to` | `target` | 当前地图内寻路，返回农夫实际坐标。 |
| `travel_to` | `target` | 沿原版出口到达另一地图的指定格，返回已走出口和最后坐标。 |
| `interact` | `target`、`object_id` | 走近 `observe.interactions` 中的对象并交互，返回已打开的菜单或地图变化。 |
| `menu_choose` | `menu_id`、`option_id` | 选择当前对话页中可用的选项，返回新页或关闭结果。 |
| `menu_close` | `menu_id` | 在游戏允许时关闭该菜单。 |
| `stop` | 写操作公共参数 | 停止本客户端的在途操作并更新控制代次。 |
| `exit_to_title` | 写操作公共参数、存档和农夫标识、地图、`confirm_discard_unsaved: true` | 在显式启用的隔离单人档丢弃未保存进度并回到标题。[配置与回执](docs/validation/exit-to-title.md) |
| `farm_till` | `target` | 用基础锄头锄一格并读回耕地标志。 |
| `farm_plant` | `target`、`seed_id: "(O)472"` | 春季播一颗防风草种子，核对作物与种子总数。 |
| `farm_water` | `target` | 用基础水壶浇一格，读回湿润状态与水量。 |
| `inventory_move` | 源格、目的格、物品 ID、品质、数量 | 在背包内移动、拆分或合并物品。 |
| `inventory_equip`、`inventory_use` | 源格、物品 ID、品质，穿戴时另传装备槽 | 穿戴装备或食用一件可消耗品。 |
| `chest_transfer` | 当前菜单 ID、箱子坐标、方向、源格、物品 ID、品质、数量 | 在背包与打开的箱子间存取，回执包含实际数量及两端差额。 |
| `shop_buy`、`shop_sell` | 当前菜单 ID、交易数量、观测单价，另传报价 ID 或背包物品信息 | 在原版菜单按报价交易，核对金额、背包与有限库存。 |
| `shop_buy_receipt` | AgentControl 原 `shop_buy` 请求的完整参数 | 查询原购种回执。stdio 重启须由宿主恢复原控制标识。[恢复约定](docs/validation/m4-spring13-recovery.md#mcp-stdio-重启) |
| `farm_snapshot`、`crop_info` | 分页游标或种子 ID | 查询农场区域和作物资料。修改农场后从首页重读。 |
| `farm_details` | `production`、`animals`、`recipes`、`orders`、`shipping`、`layout` 或 `operations` | 读取加工机、动物、配方、订单、床铺和出货，或核对图纸与当前作业现场。 |
| `farm_work` | 当天日序、目标、`work` | 按图纸边界执行一次操作。结果不明时仅以原参数加 `receipt_only: true` 复查，`travel_to` 同样支持只查回执。 |
| `farm_clear`、`farm_fill`、`farm_fertilize`、`farm_harvest`、`farm_batch` | 同图目标格或明确地块清单 | 清理、装水、施肥、收获或有界批量照料。 |
| `farm_craft`、`machine_load`、`machine_collect` | 已学配方或设备与物品标识 | 按原版规则制作、烹饪、加工与取货。 |
| `animal_pet`、`animal_feed`、`animal_collect` | 当前日序、个体或饲槽 | 核对抚摸、饲槽和所得产物。 |
| `farm_build_order`、`tool_upgrade_order`、`tool_upgrade_collect` | 当前菜单、报价与目标项目 | 核对建造和工具升级订单。 |
| `farm_ship`、`farm_sleep`、`farm_settle` | 当前日序、物品与预期出货量，或床铺和结算菜单 | 出货、进入夜间和确认次日结算。 |

写操作还需传入最近一次 `observe` 返回的 `session_id`、`control_epoch`，以及宿主为这次动作生成的 `operation_id`。结果不明时保持同一个编号和原参数，`farm_work` 和 `travel_to` 只加 `receipt_only: true` 复查。下一格或下一种动作使用新编号。游戏中按 **F8** 可接管，接管键可在模组的 `config.json` 中通过 `TakeoverButton` 修改。停止、接管或控制权过期后重新观测。

`fake` 在同一个 MCP 进程内保留农场状态。实机写操作需要 AgentControl。跨图与菜单工具需要 AgentControl 0.3.0，物品和交易工具需要 **AgentControl 0.4.0**，跨日农场工具需要 **AgentControl 0.5.0**。连接旧版时可通过 `observe` 返回的能力表确认缺口。StarDojo 提供只读观测。可从以下提示开始。

> 在农场附近选三块可达、可耕、没有作物的地，逐格锄地、种防风草并浇水。保留第四块作对照。最后读取四块地和背包，列出完成格、剩余格和种子消耗。

[可复跑的 MVP 验收](docs/validation/p1-p3-mvp.md) · [P4 跨图与菜单验收](docs/validation/p4-navigation.md) · [P5 物品与交易验收](docs/validation/p5-economy.md) · [P6 跨日农场验收](docs/validation/p6-homestead.md)

## 季度参考宿主

`stardew-season` 通过已登录的 Codex CLI 把一份中文攻略保存为可校验的季目标。`run` 经 MCP stdio 执行 M1 目标，使用本地运行日志恢复，并根据执行证据显示进度。先运行 `uv sync --locked`，再按[季度宿主启动说明](docs/season-host.md)解析和执行攻略。解析和查询进度可在游戏关闭时运行。

在普通矿井大厅，可以用[自主冲层命令](docs/mine-supervisor.md)指定已解锁的起点和目标电梯层。每次进矿启动一次，命令控制角色处理战斗、补给、清障、领奖和下梯。[单人 80 至 120 层实机记录](docs/validation/mine-unattended.md)覆盖五个游戏日，回家和过夜由玩家负责。

## CLI 诊断与测试

已有的 `stardew-agent` 命令可以单独检查游戏适配器。

```powershell
uv sync --locked --group dev
uv run --locked stardew-agent --backend fake observe
```

真实模式使用本机游戏桥实际监听的端口。以下为 Windows Steam 示例。

```powershell
$env:STARDEW_GAME_DIR = 'C:\Program Files (x86)\Steam\steamapps\common\Stardew Valley'
$env:STARDEW_BRIDGE_PORT = '10783'
uv run --locked stardew-agent --backend live doctor   # 分别报告进程、桥、存档、字段缺口
uv run --locked stardew-agent --backend live observe  # 打印带地图 ID 的绝对格快照
```

CLI 的 `doctor` 用退出码 0 表示真实观测就绪，退出码 2 的原因写在 `status` 中。运行 `uv run --locked pytest -m "not live"` 验证离线功能。通过 SMAPI 载入专用测试存档后，运行 `uv run --locked pytest -m live -rs` 验证真实桥、CLI 和 MCP。

从源码编译游戏桥需要 .NET SDK 和已安装 SMAPI 的游戏目录。以下命令在仓库内生成 Release 文件，可将生成的 `AgentControl.dll` 和模组的 `manifest.json` 放入游戏的 `Mods/AgentControl/`。

```powershell
dotnet build mods/AgentControl/AgentControl.csproj -c Release "-p:GamePath=$env:STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
```
