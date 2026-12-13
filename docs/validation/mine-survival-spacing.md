# 矿井实时防御的距离回放

| 脱敏实测片段 | 原行为 |
| --- | --- |
| 首次行程 81 层，采样 13–19 | 防御开始记录农夫 `(10, 11)`、史莱姆 `(13, 11)` 和 100 HP。515 ms 后双方同在 `(12, 11)`，80 HP。随后保护等待战斗超时再避让，第一次避让读数为 63 HP。 |
| 首次行程 82 层，采样 72–75 | 防御开始记录农夫 `(9, 8)` 和 63 HP。516 ms 后与暗影暴徒同在 `(9, 10)`，43 HP，随后进入低血撤退。 |
| 第二次行程 82 层，采样 33–45 | 防御曾继续靠近，约 2.064 秒后观察到 82 HP。一次避让后发布 watching，82 ms 后又对同一史莱姆开始防御。 |
| 第二次行程 83 层，采样 70–74 | 熔岩蝙蝠被打到 2 HP 后，农夫从 `(10, 21)` 移至 `(12, 21)`。下一帧蝙蝠消失，农夫由 82 降为 67 HP。采样未记录精确攻击帧。 |
| 第二次行程 84 层，采样 88–91 | 防御开始记录农夫 `(19, 8)`、史莱姆 `(16, 8)` 和 67 HP。548 ms 后双方同在 `(17, 8)`，52 HP，随后撤退。 |

保护每个游戏更新读取原版怪物碰撞框。地面和飞行目标分别使用 256、320 像素边缘距离启动，并用最近帧的有界位移估算近前方区域。站位内只使用原版近战挥击。进入贴身风险时优先尝试一格躲避，筛除会穿过任何已观测怪物当前或短时预计范围的步子，并在实际步进前重读。没有安全步子时保留站位或原版近身挥击，当前为低血时仍优先尝试原版返厅。保护发起的撤退给原有寻路增加临时占位检查。

安全半径比进入半径多 64 像素。清空风险连续 450 ms 且当前挥击结束后，才发布原有 `watching` 和恢复代次。单次险情仍只按原约定标记开始、恢复。租期、接管、原操作回执和宿主合同沿用现有规则。

无界面回放使用隔离原版程序集的矩形碰撞类型及构建后的桥策略，把两次实测的坐标样本转为合成像素框。在 81 层的 515 ms 样本，旧位置重叠一次，保持原位的合成对照重叠零次。81 和 84 层各保留 80 像素合成框边距。另覆盖预测地面接近、飞行较早触发、残血击退后不追、多个威胁、已选步被占用、无安全步、低血和恢复代次。接触代理只用于比较站位。攻击伤害、目标转向、原版动画和完整游戏更新间隔留待独立实机验收。

```sh
dotnet build mods/AgentControl/AgentControl.csproj -c Release -p:GamePath="$ISOLATED_GAME_REFERENCES" -p:EnableModDeploy=false -p:EnableModZip=false
dotnet build tests/bridge/MineCombat -c Release -p:GamePath="$ISOLATED_GAME_REFERENCES"
dotnet tests/bridge/MineCombat/bin/Release/net6.0/MineCombat.dll mods/AgentControl/bin/Release/net6.0/AgentControl.dll
dotnet run --project tests/bridge/MineSurvival -c Release -- "$PWD/mods/AgentControl/bin/Release/net6.0/AgentControl.dll"
```
