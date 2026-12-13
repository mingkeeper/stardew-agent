# 矿井宿主监管入口

`stardew_agent.season_mine_supervisor.supervise_mine_descent` 由用户启动的宿主前台调用。它用现有 `MineDescentLoop` 和原 SQLite 日志处理矿井操作。连接异常时，它先等待当前 stdio 子进程退出，再以相同参数启动 MCP 子进程。超过本次任务的重连预算、被用户取消或遇到需要确认的状态时，调用结束。

宿主应持有已建立的矿井保护授权，并把原有的 `STARDEW_MCP_CONTROL_OWNER` 随 MCP 连接参数传给监管入口。只配置已运行游戏的 MCP 连接。下面的接线保留调用方原有的目标、预算、控制凭据和日志。

```python
import sys
from pathlib import Path

from mcp import StdioServerParameters
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_mine_descent import MineDescentLimits
from stardew_agent.season_mine_supervisor import supervise_mine_descent


async def run_current_mine_task(
    journal: Path,
    plan: SeasonPlan,
    limits: MineDescentLimits,
    run_id: str,
    owner: str,
    bridge_env: dict[str, str],
):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-m", "stardew_agent.mcp_server", "--backend", "live", "--bridge", "agentcontrol"],
        env={**bridge_env, "STARDEW_MCP_CONTROL_OWNER": owner},
    )
    return await supervise_mine_descent(
        server, journal, plan, limits, run_id=run_id,
    )
```

- 每个日志只由一个监管入口管理。接入前关闭直接使用同一日志的其他执行器。监管入口独占同目录的 `.supervisor-lock`，每次建连前核对业务日志的 SQLite 写锁。原业务日志仍由 `MineDescentLoop` 维护。
- `.supervisor` 保存任务与连接配置的摘要、关闭确认和累计重连次数。保留它与原日志。自动重连的退避依次为 1、2、4 秒，进程重开时沿用原计数。若已完成日志的矿井结果仍成立，直接返回，省去 MCP 连接。
- 重连接到的新进程先读取 `observe`。它核对存档、农夫、日期、会话、控制代次、楼层访问、租约和补给授权。上下层不一致时，只有绑定原意图及新访问的已存原生到层回执允许进入原日志核验。若到层后已立即接敌，沿用原循环的到层核验，并把刚核验的接敌帧交回原循环结案。缺失该帧且代次已跳到战后时需要人工核实。核验通过后，原策略重读并选择新操作。
- 未存回执的意图保留待核验。当前矿井工具缺少独立的只读回执查询，所以即使看到目标石头消失或人已到下层，宿主也会暂停。已存回执交给原循环，原循环拒绝的部分执行或未知结果同样保留待核验。
- 遇玩家接管、撤离、过期或改动的授权、无新证据的重复卡点，宿主返回暂停结果。它沿用调用方提供的控制凭据，桥端继续负责验证所有者并执行写操作的授权检查。
- 若监管进程被强制结束，或 stdio 关闭失败，日志侧的 `active` 标记会阻止下一次启动。此时需要操作方先独立确认旧进程与控制权状态。关闭标记只由确认退出的 stdio 生命周期清除。

离线回归通过真的 MCP stdio 子进程模拟断线，以及同一模拟游戏状态与日志的接续。

```sh
uv run --locked --offline pytest -q tests/test_mine_supervisor_stdio.py
```
