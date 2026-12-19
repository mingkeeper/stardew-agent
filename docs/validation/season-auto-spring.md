# 无节日整季自动经营（春 1 → 夏 1）实机与离线验证记录

## 环境与隔离边界

- 操作系统：macOS (arm64)
- 游戏与模组：Stardew Valley `1.6.15 build 24356`、SMAPI `4.5.2`、`AgentControl 0.12.0`（含本分支新增的 `LevelUpMenu` 支持，.NET 10.0.405 构建零警告、零错误）
- 隔离配置：
  - APFS 克隆独立游戏目录至临时工作区外路径（未改动 Steam 共享游戏）
  - 独立初始为空的 `XDG_CONFIG_HOME` 与 `SMAPI_MODS_PATH`（Load 界面仅可见专用测试档 `NeonRun / Test Farm`，未读取或修改任何真实个人存档）
  - 独立回环端口 `127.0.0.1:29895`（未使用默认端口及默认 MCP）
  - 隔离测试档配置 `<pauseWhenOutOfFocus>false</pauseWhenOutOfFocus>`，全程后台运行、零前台抢占；测试完成后已停止专用进程并确认端口 `29895` 释放

## 实际达到日期与阶段实机证据（同档 `save_key=457350761`）

- 实际达到日期：**`Summer 1, Year 1` (`06:20`, `FarmHouse`, `wallet=990`, `menu=None`, 保留 `(O)24` 防风草 1 个)**

| 阶段 | 实机运行范围 | 实机结果与核心证据 |
| --- | --- | --- |
| 检查点 1：春 1 → 春 2 | `Spring 1, Year 1` 06:00 → `Spring 2, Year 1` | 经真实 MCP stdio 自动完成领礼盒（含中途暂停后同日志恢复不重复领）、关对话、15 格锄地/播种/浇水、回农舍上床睡觉；50 次写操作全部核实，耗时 42s，`checkpoints.spring_2=true`。 |
| 检查点 2：春 2 → 春 5 | `Spring 2, Year 1` → `Spring 5, Year 1` | 春 2 浇水 15 格并过夜；**春 3 实机检测到雨天 (`weather_raining=true`) 自动跳过浇水直接过夜**；春 4 浇水 10 格后水壶见底，实机找到池塘补水 (`farm_fill: 1`) 再浇余下 5 格并过夜到达春 5。 |
| 检查点 3：春 5 → 春 20 | `Spring 5, Year 1` → `Spring 20, Year 1`（`stardew-season auto-spring` 中文攻略入口） | 春 5 收获全部 15 颗成熟防风草 (`farm_harvest: 15`)、保留 1 颗出货 14 颗 (`farm_ship: 1`) 并睡眠；**春 6 自动关闭 `LevelUpMenu`（Farming Level 1，`menu_choose: 1`）并自动结算 `ShippingMenu`（`farm_settle: 1`, `settled_income=490`, 钱包 `500 → 990`），等待 `SaveGameMenu` 落盘后继续**；连续自动推进春 6 至春 19（**春 13 彩蛋节当天按普通农场日处理并正常睡眠，无节日活动**）。 |
| 终态检查点：春 20 → 夏 1 | `Spring 20, Year 1` → `Summer 1, Year 1`（`stardew-season auto-spring`） | **春 20 自动通过 `event_choose`（6 步）处理 Marnie 宠物晨间剧情（`event_id=1590166`），安全绕开无 MCP 文本输入支持的命名框**；连续自动推进春 21 至春 28（**春 24 花舞节按普通农场日处理并正常睡眠**）；春 28 正常睡眠后读回 `Summer 1, Year 1`（`EXIT_CODE=0`，`checkpoints` 四项全 `true`）。 |

## 实机暴露并已修复的真实缺口

1. **过夜 `SaveGameMenu` 误判完成**：实机 `farm_sleep` 在日期切到 `day+1`、时钟归 `600` 时会短暂显示 `SaveGameMenu`，原 `SeasonLoop._observed_effect` 误判睡眠已完成导致下步遇 `SaveGameMenu` 暂停。已修复 `season_loop.py` 与 `season_runner.py`，等待 `SaveGameMenu` 消失后再进入结算或当日流程。
2. **过夜 `LevelUpMenu` 无 MCP 关闭能力**：春 5 收获 15 颗防风草触发 Farming 1 级，实机在春 6 过夜弹出 `LevelUpMenu`（且排在 `ShippingMenu` 之前），原 `AgentControl/Navigation.cs` 返回 `closable=false, options=[]`。已在 `mods/AgentControl/Navigation.cs` 补齐 `LevelUpMenu` 读取与 `okButtonClicked()` / 职业分支点击支持，并在 `season_runner.py` 串联 `LevelUpMenu → ShippingMenu → SaveGameMenu`。
3. **晨间剧情 `event_choose` 参数名与等待窗口**：春 20 触发 Marnie 宠物剧情时暴露 `event_choose` Schema 字段为 `choice_id`（非 `option_id`）及 NPC 走位动画等待窗口不足。已修正 `season/intraday.py` 与 `season_loop.py` 并在实机春 20 验证通过。

## 离线回归与已覆盖断线不重复扣物场景

- `tests/test_season_runner.py`：春 1→春 2/春 5、春 1→春 28 结算→夏 1 读回（含雨天与春 13/24 节日普通工作信号）、`farm_sleep`/`farm_settle`/`farm_ship`/`shop_buy`/`shop_sell`/`inventory_use` 断线丢回执恢复不重复扣物、`farm_ship` 未生效丢回执拒绝重出、`plan=None` 恢复、真实 MCP stdio 桥接。
- `tests/test_auto_spring.py`：中文攻略编译、`choose_profitable_spring_seed` 收益/剩余天数/留款动态重排、单次中文攻略驱动春 1→夏 1（含 `SaveGameMenu`、普通升级与 5 级职业 `LevelUpMenu`、`ShippingMenu`、多轮复购、雨天/周三/节日避让）、`event_choose(choice_id=...)` 与 `stardew-season auto-spring` CLI。

## 仍待补齐的实机验证缺口

- 本轮实机验证虽已在同一隔离档 `457350761` 覆盖春 1 至夏 1 全 28 日，但因中途修复上述三项实机缺口分段衔接执行；尚未在全新春 1 档做一次零重启连续跑到夏 1 的整程录证。
- 实机春 7 至春 23 在晨间 06:10 完成农务后未原地等待至皮埃尔 09:00 开门，因此动态进店复购种子 (`shop_buy`) 在离线整季模拟中已通过，实机仅验证了春 5 收获出货与春 6 到账结算，实机多轮进店复购留待后续补测。
