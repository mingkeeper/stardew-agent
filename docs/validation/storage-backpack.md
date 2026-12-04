# 仓储与背包验收

环境为 macOS、Stardew Valley 1.6.15 build 24356、SMAPI 4.5.2 和 AgentControl 0.8.0。所有写入使用隔离的标准农场存档。双端场景使用原版 LAN 房主和另一独立游戏进程的帮手，各自连接本机 MCP 桥。AgentControl Release 构建为 0 警告、0 错误，离线回归 105 项通过。

## 使用入口

- 通过 `storage_configure` 由房主指定 `area` 的地图与矩形坐标。`area` 为 `null` 时只更新当前农夫的常驻保留清单。`storage_inspect` 返回已配置区域、箱子及其代表物品 ID。
- 农夫到达仓储区所在地图后，`storage_sort` 逐箱盘点和归仓，回执列出未移动的物品、剩余位置和按 ID、品质核对的总量差额。`backpack_prepare` 接受 `carry`、`keep` 和 `empty_slots`，回执同时给出实际携带量、空格数和缺口。
- `move_to` 和 `fish_once` 可传 `pickup` 指定本次任务的 `carry` 和额外 `keep`。两种操作也遵守农夫的常驻保留清单。常见候选为树液、木头和石头，整格售价上限 25 金。旧堆只在确认取得新物后进入原版垃圾桶。
- 帮手经房主确认同一原版掉落实体后，才可替换并拾取。控制权取消会停止新替换。效果不明确的回执保留实际已知后态，该会话暂停自动丢弃。

## 实机证据

| 场景 | 核对结果 |
| --- | --- |
| 分类与配包 | 两只混装箱含鱼、矿石及不同品质物品。整理前后逐品质总量一致。背包鱼饵从 7 补到 20，重复配包新增取用为零，至少保留 4 格。 |
| 大箱制作与归仓 | 满鱼箱追加一只大箱。原版配方扣 120 木头与 2 铜锭，后续存 6 条鱼使用新箱。相同操作编号返回原回执。通过 `storage_sort` 发起归仓也会按需创建大箱。 |
| 配方缺料与落点变化 | 缺 2 铜锭时返回缺料数。测试夹具在扣料后占用落点，背包仍有一只成品大箱。清除阻挡后直接摆放成品，回执中无第二次制作。 |
| 仓储设置与图标 | 保存重载后，存档标识不变、会话编号变化，仓储区和常驻保留仍可读。两只鱼箱继续返回 `(O)145` 图标。 |
| 合作取用 | 房主和帮手并发配包，来源最后 5 个鱼饵恰好进入两人背包，来源箱为空。帮手重新加入后仍可读取同一仓储区和自己的保留清单。 |
| 合作扩仓 | 同类请求共享同一落点与大箱，只扣一份材料。两名农夫各存入 6 条鱼，新箱实收 12 条。不同类别的并发请求各占一格，从两端观测到鱼和矿石对应的图标。扩仓期间由房主按区域协调摆放。 |
| 帮手领取地面掉落 | 房主按原版掉落 GUID 确认同一物品。帮手拾取 1 颗钻石并获 1 金返金，房主端也确认该掉落消失。房主先捡走钻石时，帮手的树液和钱包保持原值，回执没有记录过时的待领物。 |
| 出门途中换物 | 农场和矿井第 10 层拾取 1 颗钻石，只丢 1 份树液，铱制垃圾桶返 1 金。999 个木头与低售价古物保留。同号重试返回原回执。树液列为常驻保留时，钻石仍待拾取，钱包和原背包保持原值。 |
| 受控钓鱼和接管 | 原版钓鱼宝箱只替换 1 份树液。满包受保护时保留原版待领菜单。移动期间触发 SMAPI F8、调用 `stop` 或令控制租约过期，均保留树液及钱包，F8 和 `stop` 后另用人工经过掉落点复核。 |

## 复跑

构建 `mods/AgentControl/AgentControl.csproj` 和 `tests/live/fixtures/storage/StorageFixture.csproj` 的 Release 版本，并在隔离副本中加载相应模组。钓鱼场景另需 `tests/live/fixtures/p8/P8Fixture.csproj`。使用 SMAPI 控制台在专用标准农场运行 `storage_fixture sort`、`storage_fixture expand`、`storage_fixture pickup`、`storage_fixture protected` 或 `storage_fixture mine_pickup`，再用对应模式跑测试。

```bash
uv run --locked pytest -m 'not live'
STARDEW_STORAGE_LIVE=sort STARDEW_BRIDGE_PORT=19783 \
  uv run --locked pytest -m live tests/live/test_storage.py -k sort_and_backpack
```

LAN 场景分别运行房主的 `storage_fixture peer_take`、帮手的 `storage_fixture peer_bag`，并设置 `STARDEW_STORAGE_LIVE=peer_take`、`STARDEW_BRIDGE_PORT` 与 `STARDEW_STORAGE_GUEST_PORT`。帮手通过原版 LAN 菜单加入，或在自动化夹具里用 `Game1.multiplayer.InitClient` 初始化原版客户端，让 SMAPI 安装联机消息钩子。

`storage_fixture save_reload` 通过游戏保存并重载专用存档。用 `storage_fixture blocked` 验证制作后落点被占，设置 `STARDEW_STORAGE_FIXTURE_REQUEST` 供测试清除阻挡。钓鱼和接管沿用 P8 文件请求夹具。[P8 夹具说明](p8-fishing.md)

地面换物覆盖能由原版掉落集合唯一指认的单实体。Windows 实机与分屏副画面仍待验证。
