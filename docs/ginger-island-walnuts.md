# 姜岛金核桃一键收集方案

为兼顾执行速度与可控性，姜岛 130 颗金核桃的收集分为两段：

1. **AI Agent 负责前置盘点与备货（极少轮次）**
   - 调用只读 MCP 工具 `walnut_status`，对照原版 1.6.15 全部 130 颗金核桃（`collectedNutTracker`、`limitedNutDrops` 与各区域标记）：
     - 自动识别并排除已收集的金核桃；
     - 核对玩家背包与所需工具/物品（如弹弓 + 弹药、锄头、斧头、水壶、炸弹、香蕉、宝石鸟宝石、长笛块、化石、鱼竿、十字镐、近战武器）；
     - 返回 `agent_recommendation`（`fetch_missing_items` / `ready_to_run` / `all_collected` / `unlock_island_first`）和精确的 `missing_items_fast_auto` / `missing_items_all` 清单。
   - 若有缺件，AI Agent 向玩家汇报缺件，或调用现有仓储/箱子工具（`storage_inspect`、`backpack_prepare`、`chest_transfer`）从箱子取出补齐，然后再次调用 `walnut_status` 确认齐备。

2. **本地确定性程序极速一键收集（零 LLM 往返）**
   - 齐备后，AI Agent 只需调用一次 MCP 工具 `walnut_collect`（或玩家直接运行命令行脚本 `stardew-walnuts`）：
     - 跳过已收集的金核桃，零多余移动；
     - 若不在姜岛且船已修好，自动经威利船舱登岛；
     - 按最优区域顺序（南部 → 东部/树屋/祭坛 → 北部/挖掘场/考古帐篷 → 西部/沉船/水晶洞/青蛙洞 → 东南部/海盗湾 → 火山锻造炉）推进；
     - 余额足够时按顺序自动解锁鹦鹉通道（树屋 1 → 西部海龟 10 → 断桥 10 → 农舍 20 → 度假村 20 → 鹦鹉快车 10）并自动炸开考古洞穴巨石；
     - 玩家随时可按 **F8** 或调用 `stop` 接管角色。

## 命令行快速入口

```sh
# 1. 只读检查当前进度与背包缺件
uv run --locked stardew-walnuts check

# 2. 预览本趟路线（不修改游戏）
uv run --locked stardew-walnuts run

# 3. 备齐物品后一键极速执行（缺件立即暂停可加 --strict-items）
uv run --locked stardew-walnuts run --execute --journal .local/walnuts-run.json
```

## 130 颗金核桃覆盖分层

| 层级 | 数量 | 说明 |
| --- | --- | --- |
| 确定性一键收集（`fast_auto`） | 约 69 颗 | 22 树丛、15 埋藏点、3 日记残页埋藏点、树屋砍树、北部弹弓树、西部打地鼠、海星潮汐池、香蕉祭坛 (3)、宝石鸟祭坛 (5)、水晶洞 (3)、雨天美人鱼长笛 (5)、考古帐篷问卷 (2) 与化石捐赠 (11)、海盗湾飞镖入口 (3) |
| 剧情/种植任务链（`quest_chain`） | 20 颗 | 饕餮青蛙 3 阶段 (15 颗，作物已成熟时自动一键验收；未种植时提示所需种子)、伯迪「海盗的妻子」交换链 (5 颗) |
| 重复掉落池（`farm_rng`） | 41 颗 | 贻贝矿石 (5)、姜岛钓鱼 (5)、姜岛收获作物 (5)、虎纹史莱姆 (1)、首颗金色椰子 (1)、火山地牢挖矿/打怪/木箱/宝箱 (17) + 锻造炉 2 树丛（已计入树丛） |

## 多人联机支持（房主与客机 farmhand）

- **能力与权限**：`AgentControl` 在多人联机模式下（房主 `is_host=true` 与客机 `is_host=false` 均支持，不含同进程分屏）默认开放 `walnut_action` 与 `island_depart`，`doctor` 的 `capabilities.commands` 会将两者上报为 `available`。
- **原版联机同步路径**：
  - 树丛、埋藏挖掘、树屋砍树、北部弹弓树、打沙地鼠、鹦鹉解锁、香蕉祭坛、美人鱼长笛、饕餮青蛙、海盗湾飞镖、贻贝/钓鱼/种植/虎纹史莱姆、火山地牢均沿原版 `NetEvent` / `NetMutex` / `RequestLimitedNutDrops` 路径执行，并在客机侧增加同步回执等待，避免提前结案或重复触发；
  - 宝石鸟祭坛兼容客机基座同步（从地图对象表读取基座并等待 `itemModifyMutex` 落定）；
  - 水晶洞记忆谜题在客机侧等待房主更新 `currentCrystalSequenceIndex` 后再敲下一颗；
  - 考古帐篷化石捐赠与领奖严格遵循原版 `safariGuyMutex` 互斥锁；
  - 首颗金色椰子经铁匠铺柜台与原版 `GeodeMenu`（`goldenCoconutMutex` + `GoldenCoconutCracked`）执行；
  - 共享钱包下 `island_depart` 允许队友在过场期间正常收支而不误报 `ticket_unverified`。
- **联机边界降级**：
  - `auto_sleep`（自动回床跨日）在联机客机或多名玩家在线时受原版多人机制限制（需全员上床），程序会自动跳过 `sleep_bed` 并在结果 `multiplayer_notices` 中给出明确提示，不阻断当日可收集金核桃的执行；单人或房主独自在线时仍可正常自动跨日。
  - 客机与房主断线时立即以 `multiplayer_host_unavailable` 安全暂停。
- **跨图过场保护**：C# 桥在跨图/坐船/进出火山/乘巴士的 `locationRequest` 过渡帧期间挂起等待，Python 运行器同时对 `island_walnuts` 与动作提交/轮询提供短暂 `save_not_loaded` 重试保护，避免切图瞬间误判中断。

## 模组构建提醒

本分支在 `mods/AgentControl/` 新增了单帧观测 `island_walnuts`（`IslandWalnuts.cs`）和游戏线程动作 `walnut_action`（`Control.IslandWalnuts.cs`）。实机运行前需重新构建并部署 `AgentControl` 模组到游戏的 `Mods/AgentControl` 目录。
