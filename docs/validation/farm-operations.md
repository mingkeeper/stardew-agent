# 标准农场图纸作业验收

[玩家入口和分区矩阵](../farm-operations.md) · [路线图](../mcp-roadmap.md) · [示例计划](../examples/farm-shift.json)

本轮用 Stardew Valley 1.6.15、SMAPI 4.5.2 的本地程序集与原版 Content 数据核对 AgentControl 0.12.0。测试进程只构造临时对象和本地回环模拟桥，禁用模组部署和打包。没有连接游戏进程、访问真实存档或运行实机写入。单人及双端 LAN 由验收方另行完成。

## 离线复跑

2026 年 12 月 14 日 macOS 回归结果为 **2552 通过、0 失败、0 跳过**，另有 97 项 `live` 用例排除。首次未设置山湖夹具时跳过的原有测试已用下方原生地图导出补跑。新宿主专项 28 项通过，5 个实机场景只做收集检查。另用 `uv build --wheel --offline` 构建轮包，核对 `stardew-farm` 入口和三个新增 Python 模块。

在仓库根目录运行。构建需要支持 C# 12 的 SDK 以及项目所需的 .NET 6 目标包。无界面夹具使用与游戏程序集架构相同的 .NET 6 运行时。本轮用 SDK 10.0.405 和 .NET 6.0.36。将 `STARDEW_GAME_DIR` 指向游戏、SMAPI 程序集目录，`STARDEW_CONTENT_DIR` 指向包含 `Maps`、`Data` 的 Content 目录。macOS 通常是游戏目录相邻的 `../Resources/Content`。若 SDK 与运行时分开安装，执行 DLL 时使用对应运行时的完整 `dotnet` 路径。

```sh
uv sync --locked --group dev
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet build tests/bridge/FarmOperations/FarmOperations.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR"
dotnet tests/bridge/FarmOperations/bin/Release/net6.0/FarmOperations.dll "$STARDEW_GAME_DIR" "$STARDEW_CONTENT_DIR" "$PWD/mods/AgentControl/bin/Release/net6.0/AgentControl.dll"
dotnet build tests/bridge/FarmRoute/FarmRoute.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR"
dotnet tests/bridge/FarmRoute/bin/Release/net6.0/FarmRoute.dll "$STARDEW_GAME_DIR" "$PWD/mods/AgentControl/bin/Release/net6.0/AgentControl.dll"
uv run --locked pytest -m 'not live' tests/test_farm_operations.py tests/test_farm_cli.py tests/test_mcp_server.py tests/test_storage.py tests/test_agentcontrol_observe.py
```

完整回归中的一项原有山湖钓鱼用例需要额外的地图导出。使用本机忽略目录保存临时数据。

```sh
mkdir -p .local
dotnet build tests/bridge/FishingCast/FishingCast.csproj -c Release -p:GamePath="$STARDEW_GAME_DIR"
dotnet tests/bridge/FishingCast/bin/Release/net6.0/FishingCast.dll "$STARDEW_GAME_DIR" "$PWD/mods/AgentControl/bin/Release/net6.0/AgentControl.dll" "$STARDEW_CONTENT_DIR" > .local/mountain.json
STARDEW_MOUNTAIN_OBSERVATION_FIXTURE="$PWD/.local/mountain.json" uv run --locked pytest -m 'not live' -q -rs
```

| 证据 | 本轮结果与边界 |
| --- | --- |
| [原版地图和 ID](../../tests/bridge/FarmOperations/Program.cs) | 对照 80×65 农场和 20×24 温室，594 格露天田、120 格温室和 16 个候选箱位通过。逐格排除道路与水面相交。改变一格岸线或农场类型即拒绝。807 个普通物品 ID 集合完全相等，八色唯一，182 个大型制造物按限定 ID 归类。 |
| [实际程序集](../../tests/bridge/FarmOperations/NativeDepot.cs) | Release 与夹具均 0 警告、0 错误。真实 Chest、Inventory、NetMutex 与 Control 验证未标记和移位箱、左区、源堆替换、不同品质、先合堆、重复回执、锁冲突、接管后的迟到回调、石路及过期日期。核对湿地、已耕地、采液树、洒水器、鸡舍 4 格饲槽、鸡蛋、祭坛位置和传送阵目的地。 |
| 原生到位后处理器 | 晴天开门、雨天拒绝、重复补槽只扣 1 份草。磨坊面对 3 份小麦先拒绝 2 份额度，再接受整堆 3 份。小桶以 1 颗草莓启动，拒绝重复投料和提前收取。夹具把计时器推进到可取状态后，实际入包 1 瓶果酒，再取被拒。连续运行 3 次结果相同。 |
| [寻路](../../tests/bridge/FarmRoute/Program.cs) | 既有碰撞、工具、过时输入和牧草专项通过。半径 16 的 1090 格观测含碰撞中位数 2.40 ms，限定此测试机器与夹具。 |
| [调度](../../tests/test_farm_operations.py) | 合成快照覆盖满包回仓、补给后返回原室内、无库存留缺口、动物移动、最后 5 份库存并发争用、制作后占格、替代箱、收获补种、落地与入包、同品质异来源果酒、接管与跨日恢复。 |
| [安装命令](../../tests/test_farm_cli.py)和 [MCP](../../tests/test_mcp_server.py) | 实际子进程、模拟回环桥。预览零写入。第一次出货响应丢失后只查原号，5 瓶果酒出货 2 瓶，重启同一日志仍剩 3 瓶。 |

## 隔离实机复跑

只在独立游戏目录、独立配置与可丢弃的标准农场副本上验收。先备好各场景起始副本，每个场景从对应副本恢复。真人房主在隔离局正常开房，不安装 AgentControl。AI 帮手的独立客户端运行已编译的模组和本地 MCP。单人另从同一布局副本复跑。记录游戏与模组版本、角色类型、入口、操作编号、序号和两端物品差额，公开时删除存档标识、角色名、私人路径和日志控制标识。

通过 `doctor` 核对端口和版本，用 `observe` 取本次 `save_key` 与 `session_id`。下列测试在写入前另行核对两项并固定日期与控制代次。重新载入后应使用新会话标识。五个场景均从 `Farm` 室外开始。缺任一环境变量时跳过，标识不匹配时断言失败。仅 `layout` 全程只读。

```sh
export STARDEW_BRIDGE_PORT=19783
export STARDEW_FARM_TEST_SAVE="<专用副本的 save_key>"
export STARDEW_FARM_TEST_SESSION="<本次测试会话的 session_id>"
STARDEW_FARM_PROFILE=layout uv run --locked pytest -m live -s -rs tests/live/test_farm_operations.py
```

按下表更换 `STARDEW_FARM_PROFILE`，不要把实机脚本接到正在游玩的世界。每个成功写入立即用 `receipt_only` 重查完整原请求，并要求回执完全一致、后续采样序号递增。

| 场景 | 起始状态 | 通过条件 |
| --- | --- | --- |
| `layout` | 标准农场、无菜单。可放两间鸡舍检查同名建筑 | 布局返回八类、16 个右侧候选格、594 格田，建筑 GUID 与室内地图对应。观察缺建和移位建筑的 `kind`。 |
| `storage` | 没有受管箱。留空东区通道与箱位。携带 50 木材、2 颗普通防风草、至少两空格，学会普通箱配方，无现成木箱。可另放未标记的空箱和私人箱 | 西区 `(62,20)` 扩仓被拒。东区仅制作 1 箱，扣 50 木头。两颗入箱，取一颗后背包和箱内各 1 颗，私人箱保持原样。 |
| `crops` | 春季晴天，`(54,19)` 为可达未耕空地。备锄头、普通非无底水壶、基础肥、防风草种子 | 锄地、施肥、播种、浇水依次核对，湿润为真，水量减少 1。 |
| `animals` | 晴天 17 点前，在 `(32,38)` 有已建普通鸡舍，门关闭、空饲槽、地上有白鸡蛋。带普通干草和空位 | 开动物门，经实测入口进鸡舍。补一格饲槽并取得一枚鸡蛋。另行用宿主验证抚摸、挤奶、剪毛和移动重读。 |
| `production` | 西黄区 `(62,20)` 有可收取果酒的小桶，背包有 1 颗普通草莓和空格，设备上方无自动进料器 | 取出果酒，确认空闲后投入草莓。设备进入加工中，草莓减少 1。 |

### 仍需双端核验的场景

1. 以[示例计划](../examples/farm-shift.json)为起点，逐次限定材料与动作数，先预览后执行。满包时只归仓已授权物和已核实的新产物，补给后回原建筑。原地重复使用同一日志，检查 `.jsonl`、背包、箱子、设备、出货箱，耗材与操作编号不能重复。
2. 另一端持锁、移走来源最后一堆、占住制箱候选格或阻塞通道。检查有限重读或换候选。区满时无新箱、无扣料。两个 AI 同时扩同一类时检查唯一落点、颜色、扣料总量及两端同步。该项必须用真实 LAN 判定。
3. 分别在寻路、等箱锁和调用后回执传输期间按 F8、断开宿主或让房主离线。检查旧代次拒绝和迟到回调。只在原会话按原号复查，结果不明时停止。
4. 逐区检查 4×5、5×5、7×7、温室、雨天、洒水器漏浇、再生作物、祝尼魔产物箱、粮仓、产物采集器、鱼塘、史莱姆池和磨坊跨日。隔离档次日重新建立作业日志。取货后确认设备是否已按原版规则自行续产。
5. 在可还原的专用起点显式检查祭祖信、传送阵、自有马匹及房屋出入口。检查没有献祭、命名、换帽、喂胡萝卜或进入私人仓储。聚餐区只核对通行。

无界面夹具直接调用到位后的处理器，省略走路、音效、设备动画和首次入包提示，保留原版配方、库存和动作验证。它没有模拟完整 SMAPI 更新、图形菜单、原版跨图动画和网络复制。磨坊、自动采集器等普通库存没有原生箱锁，邻近农夫检查不能排除网络延迟导致的同帧竞争。以上各项目前未标为实机通过。
