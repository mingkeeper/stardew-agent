# 隔离测试返回标题

`exit_to_title` 仅通过 AgentControl 的 live MCP 提供。请在独立游戏和数据目录中启动单人专用测试档，使用独立回环端口。桥默认禁用该操作。启用时，在隔离模组的 `config.json` 中将 `ExitToTitleSavePath` 设为运行中 SMAPI 看到的这个测试档目录的完整绝对路径。它应指向隔离数据目录中已经写盘的专用存档副本。将 `ExitToTitleControlOwner` 设为专用的 32 位小写十六进制标识，并在该 MCP 进程中以 `STARDEW_MCP_CONTROL_OWNER` 传入相同标识。

在操作者明确同意丢弃当前未保存进度后，经 `tools/call` 调用 `exit_to_title`。从最近一次 `observe` 复制 `observation.save_key`、`observation.player.farmer_id`、`observation.map_id`、`observation.session_id` 与 `observation.control_epoch`。为这次操作生成新编号。

```json
{
  "session_id": "从 observe 复制",
  "control_epoch": 0,
  "operation_id": "isolated-reset-01",
  "save_key": "从 observe 复制",
  "farmer_id": "从 observe 复制",
  "map_id": "Farm",
  "confirm_discard_unsaved": true
}
```

桥核对配置目录、存档、农夫、地图、单人主实例和控制代次。保存、载入、跨图、菜单、事件、工具动画或未完成的桥动作会拒绝提交。没有可核对终态的旧桥动作也会阻止提交。常见拒绝原因包括 `exit_disabled`、`control_owner_mismatch`、`stale_control`、`isolated_save_required`、`save_identity_mismatch`、`world_transition`、`map_transition`、`player_busy` 和 `control_busy`。

原版退出页面的 Exit To Title 分支调用 `Game1.ExitToTitle`，退出桌面走独立的 `Game1.quit` 分支。桥直接调用标题路径，丢弃当天未保存的变化。季度宿主保留原有运行策略，测试档的下一次载入由操作者在原版标题页执行。

成功回执为 `status: succeeded`、`reason: returned_to_title`，且 `after.title_reached` 和 `after.session_invalidated` 均为 `true`。桥等待原版清理完成、SMAPI 清除旧会话且原版标题菜单到达。回执可在标题页跨连接查询，使用同一控制标识和完整原参数。此时 `observe` 返回 `save_not_loaded`，桥仍可连接。手动载入同档后，`observe` 返回新会话，旧请求返回 `stale_session`。

收到 `unknown` 时保留同号和原参数以继续核对。桥在当前会话只会调用一次原版退出。若标题迟迟没有确认，暂停测试并由操作者检查界面及桥日志。桥在不确定的退出期间拒绝后续世界命令，直至标题到达或游戏进入新会话。

## 验收

离线校验覆盖 MCP 显式确认、丢失响应后的同号查询、标题页仍可连接、重载后的旧会话失效，以及生产退出状态机的回执冲突、超时和原版调用异常。Release 编译使用隔离副本引用，并设置 `EnableModDeploy=false` 和 `EnableModZip=false`。生产状态机测试读取生成的程序集。

```sh
uv sync --locked --group dev
uv run --locked pytest tests/test_mcp_server.py -k exit_to_title
uv run --locked pytest -m "not live"
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$ISOLATED_GAME_REFERENCES" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet run --project tests/bridge/TitleExit -c Release -- mods/AgentControl/bin/Release/net6.0/AgentControl.dll
```

实机待验时记录桥与游戏版本、起始存档和会话、实际标题页及回执。先核对错误身份、活动桥动作和未确认请求的拒绝，再在隔离档制造一项可观察的当天变化，确认调用后游戏进程仍存活且存档文件哈希一致。最后由操作者载入同档，核对未保存变化已丢弃、新会话可观测和旧会话请求被拒绝。
