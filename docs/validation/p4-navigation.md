# P4 跨图导航与菜单验收

实机环境为 macOS 26.6.2、星露谷物语 1.6.15 build 24356、SMAPI 4.5.2、AgentControl 0.3.0。通过独立 MCP stdio 客户端连接回环桥。测试使用隔离的游戏副本和新建的春季第 1 天标准单人农场。准备阶段设置时间和农场起点，开始调用 MCP 后由原版移动、地图切换和菜单逻辑执行操作。

## 实机证据

| 场景 | 通过条件与实得结果 |
| --- | --- |
| 营业往返 | 09:50 从 `Farm (64,15)` 出发，经 `BusStop`、`Town` 到 `SeedShop (6,29)`。离店按相反顺序返回 `Farm (64,15)`，结束时 11:00。同一存档、同一会话，观测序号从 1 增至 10。 |
| 原版柜台 | 同一柜台的 `(4,18)` 和 `(5,18)` 使用原版 `Buy General` 动作，观测 ID 可单独指认。直接走上 `(4,18)` 返回 `unreachable`。交互会走到 `(4,19)`，打开 `shop` 菜单。关闭后观测为无菜单。 |
| 无效与过期选项 | 在柜台菜单尝试 `buy` 返回 `invalid_option`，菜单 ID 和背包内容相同。随后打开背包升级面板，观测到购买和「以后再说」两个可用选项。用前一菜单 ID 调用返回 `stale_menu`。直接关闭问答返回 `menu_not_ready`，用当前菜单选「以后再说」返回 `menu_closed`。全程背包内容相同，钱包为 500 → 500。 |
| 目标预检 | 请求 `SeedShop (-1,29)` 返回 `out_of_bounds`，农夫仍在出发格 `Farm (64,15)`。 |
| 跨图中断 | 返程后再次发起跨图走路，在农夫已从 `Farm (64,15)` 走到 `(65,15)` 时调用 `stop`。在途回执为 `cancelled / stopped`，随后观测仍在同一格，控制代次增加。 |
| 杂货店关门 | 从农场经巴士站和镇走到杂货店门外，回执为 `exit_closed`，最后位置 `Town (43,57)`，被阻入口 `Town (43,56)`，已知目的地 `SeedShop (6,29)`，入口状态为不可用。 |
| 过场 | 在原版事件的暂停段调用 `travel_to`，返回 `player_busy`，农夫维持在 `Farm (64,15)`。 |
| 双页原版对话 | 在测试存档打开原版 `DialogueBox` 两页。继续后回执为 `menu_changed`，菜单页 ID 变化。重用第一页选项返回 `stale_menu`。关闭第二页后回到世界。 |

## 构建与回归

P4 的营业往返、关门、双页对话和过场 4 个独立实机用例均通过。AgentControl Release 构建为 0 警告、0 错误。离线回归 91 项通过，NPC 标识和坐标不匹配、非跨图操作的地图隔离均有离线断言。既有实机只读、CLI 和 MCP 回归共 7 项通过，2 项需显式开启的 P3 写入用例跳过。

## 复跑

用 SMAPI 加载 AgentControl 0.3.0 和专用标准农场，配置 `STARDEW_GAME_DIR` 和 `STARDEW_BRIDGE_PORT`。营业场景在非周三 09:30 左右从农场室外开始，关门场景在 06:00 左右从相同位置开始。每次复跑前重新准备起点。

```sh
uv run --locked pytest -m 'not live'
STARDEW_P4_LIVE=open uv run --locked pytest -m live tests/live/test_navigation.py -k open -s
STARDEW_P4_LIVE=closed uv run --locked pytest -m live tests/live/test_navigation.py -k closed -s
# 在专用存档中先打开至少两页的原版对话。
STARDEW_P4_LIVE=pages uv run --locked pytest -m live tests/live/test_navigation.py -k expires -s
# 在专用存档中进入无菜单的过场暂停段。
STARDEW_P4_LIVE=cutscene uv run --locked pytest -m live tests/live/test_navigation.py -k cutscene -s
```

本轮实机范围为 macOS。Windows 复验和 P2-05 的实体 F8 键接管保留在后续验证范围。

[P4 路线图](../mcp-roadmap.md#p4) · [能力表](../capabilities.md)
