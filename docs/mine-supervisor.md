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
    *,
    renew_lease_seconds: int | None = None,
):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-m", "stardew_agent.mcp_server", "--backend", "live", "--bridge", "agentcontrol"],
        env={**bridge_env, "STARDEW_MCP_CONTROL_OWNER": owner},
    )
    return await supervise_mine_descent(
        server, journal, plan, limits, run_id=run_id,
        renew_lease_seconds=renew_lease_seconds,
    )
```

- 每个日志只由一个监管入口管理。接入前关闭直接使用同一日志的其他执行器。监管入口独占同目录的 `.supervisor-lock`，每次建连前核对业务日志的 SQLite 写锁。原业务日志仍由 `MineDescentLoop` 维护。
- `.supervisor` 保存任务与连接配置的摘要、关闭确认和累计重连次数。保留它与原日志。自动重连的退避依次为 1、2、4 秒，进程重开时沿用原计数。若已完成日志的矿井结果仍成立，直接返回，省去 MCP 连接。
- 重连接到的新进程先读取 `observe`。它核对存档、农夫、日期、会话、控制代次、楼层访问、租约和补给授权。上下层不一致时，只有绑定原意图及新访问的已存原生到层回执允许进入原日志核验。若到层后已立即接敌，沿用原循环的到层核验，并把刚核验的接敌帧交回原循环结案。缺失该帧且代次已跳到战后时需要人工核实。核验通过后，原策略重读并选择新操作。
- 未存回执的意图保留待核验。当前矿井工具缺少独立的只读回执查询，所以即使看到目标石头消失或人已到下层，宿主也会暂停。已存回执交给原循环，原循环拒绝的部分执行或未知结果同样保留待核验。
- 遇玩家接管、撤离、过期或改动的授权、无新证据的重复卡点，宿主返回暂停结果。它沿用调用方提供的控制凭据，桥端继续负责验证所有者并执行写操作的授权检查。
- 若监管进程被强制结束，或 stdio 关闭失败，日志侧的 `active` 标记会阻止下一次启动。此时需要操作方先独立确认旧进程与控制权状态。关闭标记只由确认退出的 stdio 生命周期清除。

## 显式续租

宿主收到 `mine_survival_lease_short` 后可以交还给用户。用户明确授权一次续租时，用原日志、计划、预算、`run_id`、连接配置及所有者再次调用。

```python
result = await run_current_mine_task(
    journal, plan, limits, run_id, owner, bridge_env,
    renew_lease_seconds=120,
)
```

`renew_lease_seconds` 只在 live 模式接受 26 至 120 的整数，每次调用最多提交一次。监管先重读，核对上次确为租期不足、原租约仍生效、访问和控制代次未变，并由原日志核实没有待决矿井写入。随后用同一 MCP 连接发出 `mine_survival(mode="renew")`。如果重读恰逢同访的自然接敌，监管最多只读等待 24 秒或原租约剩余时长。它从同一连接亲自读取连续的接敌和恢复帧，核对补给后的背包与控制代次，再在原租约到期前提交续期。缺帧、接管、撤离或过期时暂停。直接调用 `MineDescentLoop.run` 不会提交续期。

日志会保留续租意图和原生回执。只有操作号、会话、代次与原请求一致，且新帧同时满足原身份、补给授权和回执所证租期，才会用这个真实新帧建立锚点并继续。断线时可用已落盘的回执完成只读核验，丢失回执则保持待核验。续租沿用原有执行与重连预算，外部租期增长仍会暂停。

## 可选的硬壳用镐预算

宿主在初次调用 `mine_survival(mode="enable")` 时可显式传入
`shell_pickaxe={"max_hits":2,"stamina_reserve":10}`。省略该字段时硬壳用镐关闭。
`max_hits` 接受 1 至 10 的整数，`stamina_reserve` 接受 0 至 270 的整数。续租沿用原配置及累计用量。

同一个任务在 `MineDescentLimits` 中应带上对应的预算，例如
`shell_pickaxe=ShellPickaxeLimits(max_hits=2, stamina_reserve=10)`。
`ShellPickaxeLimits` 可从 `stardew_agent.season_mine_descent` 导入。子预算从总镐击额度中预留，例如总额 14、硬壳预留 2 时，普通采矿最多可用 12 击。硬壳保留体力必须至少达到任务的体力保留量。

宿主按同一原生 `authorization_id` 核对只能追加的实击历史。每击必须对应原生调用、壳值恰减 1，并证明操作后仍满足保留体力。零耗镐击仍占一击。
硬壳实击计入总镐击账本，矿物收入仍以原采矿与拾取证据核算。重连和续租沿用原子预算。重新启用产生新授权，原任务会暂停核验。效果不明或证据缺失也会交还。

离线回归通过真的 MCP stdio 子进程模拟断线，以及同一模拟游戏状态与日志的接续。

```sh
uv run --locked --offline pytest -q tests/test_mine_supervisor_stdio.py tests/test_mine_supervisor_renewal_stdio.py tests/test_mine_shell_pickaxe.py
```
