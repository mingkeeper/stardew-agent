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

使用秋季攻略时，将日期和文件名分别改为 `Fall 5, Year 2` 和 `fall-plan.json`。日期上下文可省略。`plan -` 从标准输入读入攻略。首次生成后保留计划文件，后续查询直接读取它。

计划包含原文 `source_text`、目标 `goals`、约束 `constraints`、未识别项 `unrecognized` 和可确定的季程范围。每项目标的 `id` 在计划内唯一，`deadline` 采用游戏观测的日期格式，未知时为 `null`。`priority` 从 1 起，数字越小越优先。`prerequisites` 与 `alternatives` 保存前置条件和允许的替代方案。`success` 是一组 `metric`、`operator`、`value` 条件。`eq` 要求值与类型相同，`gte` 和 `lte` 比较整数。请核对未识别条目和模型推断出的条件。

## 执行证据与进度

当前入口支持攻略解析和进度查询。游戏动作、日调度与恢复由执行器负责，通过 MCP 获取后态；模型生成的条件本身不会触发动作。进度读取 JSONL 时，用 `run_id`、`save_id` 和 `farmer_id` 选择这次运行。`save_id` 使用实际观测的 `save_key`，`farmer_id` 使用 `player.farmer_id`。执行器从后态核实目标指标后，可以追加类似下面的记录。指标名以计划文件中该目标的 `success` 为准。

```json
{"run_id":"season-01","save_id":"save-01","farmer_id":"farmer-01","game_date":"Fall 6, Year 2","goal_id":"plant_cranberries","operation_id":"plant-window-01","status":"verified","evidence":{"metrics":{"cranberry_tiles_planted":8}}}
```

```sh
uv run --locked stardew-season progress fall-plan.json --records evidence.jsonl \
  --run-id season-01 --save-id save-01 --farmer-id farmer-01 --game-date 'Fall 6, Year 2'
```

一条 `verified` 后态记录须覆盖该目标的全部条件。进度将按期达成、逾期达成、待验和已过期分别显示。`achieved` 统计按期达成的目标，`next_deadline` 指向尚未到期的未达目标。日期由调用方提供为当前观测；查询使用历史记录时，晚于该观测的记录不会计入。
