# 星露谷物语 MCP 服务

在支持本地 MCP 的 AI 客户端里问“我在哪里，背包还剩多少防风草种子”，客户端就能调用 `stardew-mcp` 读取游戏。模型选择、对话和任务规划由客户端负责。本仓库交付 Python stdio 服务、游戏适配器和一组能单独验证的工具。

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

连接真实游戏时，将 `fake` 改为 `live`，在客户端的服务环境中设置 `STARDEW_GAME_DIR` 和 `STARDEW_BRIDGE_PORT`，通过 SMAPI 加载游戏桥和单人存档后先调用 `doctor`。省略 `--backend` 默认连接 `live`。游戏关闭时也可以连接 MCP 并查看诊断。

## 当前工具

| 工具 | 输入 | 输出 |
| --- | --- | --- |
| `doctor` | `{}` | 所选后端的就绪情况。真实模式分别报告游戏进程、桥连接、存档和可见字段。 |
| `observe` | `{}` 或 `{"targets":[{"map_id":"Farm","x":64,"y":16}]}` | 农夫、游戏时间、背包、附近地块及按需补读的目标格。目标使用同图绝对坐标，每次最多 16 格。`watered: null` 表示水分未知。 |

这两个工具都是只读的。当前进度是 MCP 客户端已能读取离线农场，真实存档验收、移动和耕作按路线图推进。[开发路线图](docs/mcp-roadmap.md) · [AI 开发手册](AGENTS.md)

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

CLI 的 `doctor` 用退出码 0 表示真实观测就绪，退出码 2 的原因写在 `status` 中。运行 `uv run --locked pytest -m "not live"` 验证离线功能，其中包括客户端启动独立 MCP 进程、列出工具、读取农场和检查失败返回的测试。实机观测用 `uv run --locked pytest -m live -rs tests/live/test_observe.py` 验证。
