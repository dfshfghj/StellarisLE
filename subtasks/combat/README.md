# Fleet Combat Subtask

在一个游戏进程内、多个无主星系并行运行星系内舰队战斗，收集可复现的逐日轨迹与最终结果，供 AI 训练/评测使用。

## 流程

1. 可选 `--reload`：调用 `--loader-script` 指定的脚本重载干净 fixture。
2. 玩家与每个目标 AI 国家执行 `research_all_technologies <tech_args>`，推进 `--design-days` 天让 AI 自动生成设计；给每个 AI 国家打本轮唯一 country flag。
3. 用 `ordered_system = { limit = { has_owner = no num_planets_in_system > 0 } ... }` 选择无主星系并保存为 `event_target:arena_i`。
4. 无主星系筛选条件：`has_owner = no`、`NOT = { has_presence = yes }`（排除有舰队/空间站/殖民/野怪的星系）、`num_planets_in_system > 0`；数量不足会报错。
5. `communications` + `war 0 <cid> wg_humiliation`（自动重试直到 `at_war` 全为 true）。
6. 在玩家控制台用 `create_balanced_fleet`（或 `create_fleet_from_naval_cap`）直接 `set_location` 到 arena_i；攻击方为玩家，守方通过 `every_country = { limit = { has_country_flag = ... } ... }` 生成，**开战后不再切 `play`**。同类舰队以确定性小幅偏移分布在原 `(distance=100, angle=0)` 附近：每对攻守间隔 2°、舰队对间隔 8°、每对距离递增 4（`distance=100+4k`, `angle=(2k-(n-1))*4 ± 2`），避免所有舰队完全重叠；布局参数写入 `run.json` 的 `spawn_layout`。
7. 逐日 `EngineClient.observe` 采样（含每船运动学）：
   - `in_combat` 由原生 `CFleet::HasCombat()` 读取；
   - 战斗中同时采样 `combat_stats`（`SFleetCombatStatsData` 解析结果，战后引擎会清空）；
   - 开局/结束事件：`combat_started`、`combat_ended:<outcome>`；不做任何补攻击命令，等待自然结束。
8. 落盘并渲染：每个 battle 单独输出 `battle_<arena>.gif/.mp4`（含每船位置、速度、朝向与历史轨迹），以及总览 `summary.png`。

## 运行

```bash
cd <repo-root>
/opt/miniconda/envs/pubpy/bin/python -m subtasks combat \
  --reload --out-root out/subtasks/combat \
  --countries 1,2,3,4 --fleet-method balanced --fleet-size 10 \
  --max-days 120 --video both --fps 4
```

参数说明：
- `--fleet-method balanced --fleet-size N`：`create_balanced_fleet` 混编（默认 size=10，实测 5 舰）
- `--fleet-method naval_cap --naval-fraction 0.5`：`create_fleet_from_naval_cap` 整编舰队
- `--max-days`（默认 300）、`--video-max`（默认 8，0=全部渲染）
- `--benchmark-days N` / `--benchmark-only`：刷完舰队后直接连续推进 N 天，测 speed=5 纯模拟 days/s，输出 `benchmark.json`（不逐日采样/渲染）
- `--reload` / `--loader-script` / `--loader-timeout`：每次从干净存档起跑
- `--video both|gif|mp4|none`，`--fps`，`--keep-raw`
- `--no-ship-kinematics`：关闭每船位置/速度/朝向采样（默认开启）
- `--arena-position-base`、`--spawn-days`、`--sample-interval`、`--speed`、`--tech-args`

重新渲染已有 run：

```bash
/opt/miniconda/envs/pubpy/bin/python -m subtasks.combat.render out/subtasks/combat/<run_id> --video both --fps 4
```

## 输出文件（run 目录）

| 文件 | 内容 |
|---|---|
| `run.json` | 配置、arena/系统/国家映射、开始/结束日、outcomes、视频路径、`timing`（advance/sample/observe/ship 耗时与 days/s） |
| `benchmark.json` | `--benchmark-days` 的纯模拟基准（arenas/days/wall_seconds/days_per_sec） |
| `samples.jsonl` | 每个采样日一行：各 arena 的 attacker/defender 聚合、逐舰队状态、`in_combat`、紧凑 `combat` 摘要、追踪状态（`in_arena`/`mia`/`gone`/`elsewhere`）、事件、结果 |
| `combat_stats.jsonl` | 战斗中每个 fleet 每天的完整 `SFleetCombatStatsData` 解析结果 |
| `battles.jsonl` | 每场战斗一行（训练标签/汇总）：初始/最终状态、outcome、winner、loser_side、loser_status、duration、最后一次战斗中快照 |
| `designs.json` | 各国家 `get_ship_designs` 快照（组件/舰种） |
| `setup.jsonl` / `run.log` / `loader.log` | setup 控制台命令、流式日志、加载日志 |
| `battle_<arena>.gif` / `battle_<arena>.mp4` / `battle_<arena>_last.png` | 每个 battle 独立轨迹视频（地图轨迹 + 舰船朝向/速度向量 + 侧栏状态/结果） |
| `summary.png` | 全部 arena 最终结果总览 |

### outcome 约定

- `attacker_win` / `defender_win`：另一方舰队离开 arena（`mia` 或 `destroyed_or_gone`）
- `both_left`：双方都离开 arena（渲染为 `DRAW`，不会再出现双方 `LOSS`）
- `stalemate`：双方仍在 arena 但 `in_combat` 已全部 false
- `timeout`：到 `--max-days` 仍未结束（`loser_status=unresolved`）

`loser_status`：`mia`（system_id=4294967295，失踪返回）、`destroyed_or_gone`（舰队对象消失）、`left_arena`（移到别处）。

## 注意

- `combat_stats` 是战斗期数据，战斗结束 `OnCombatEnded` 后会被引擎清零；要保留最终统计请用最后一次 `in_combat=true` 快照（`battles.jsonl.last_active_sample`）。
- 开战后不要切 `play`，否则玩家国家交给 AI 会调动/合并无主星系中的舰队；AI 守军通过 country flag + `every_country` 生成。
- 每轮 country flag 用 `stc_<run_tag>_<cid>` 唯一标记，避免同一进程多轮时误匹配旧国家。
- 真实战斗通常由脱战 / 紧急 FTL 结束，不应等待一方全灭或补下攻击命令。


## 每船运动学数据（samples.jsonl）

每个 `fleet` 行的 `ships` 数组（来自 `CShip` 内存 + `GameLink`）：

- 坐标：`x, y, z`（`ship+0xa10` 的 `CCelestialCoordinate`，CFixedPoint /100000；`origin` 为星系 id）
- 速度：`speed`（`ship+0xa38`，/100000），`vx, vy, vz = forward * speed`
- 朝向：`forward_x, forward_y, forward_z`（`ship+0xa40` 单位朝向向量），
  `rotation`（`ship+0xa50` 旋转角，弧度/100000），`heading_deg = atan2(forward_y, forward_x)`
- 未记录到/已消失的舰船不出现在当前帧 `ships` 中；渲染视频会在最后已知位置画 `X` 标记。


## 大规模并行实测

- 100 个安全无主星系并行（4 个 AI 国家轮询当守方）：`--num-arenas 100 --reload`
- `speed=5` 纯模拟（`--benchmark-days 20 --benchmark-only`）：20 天 / 8.710s = **2.296 days/s**
- **战斗性能优化后（同配置，80 天基准）**：

  | 配置 | days/s |
  |---|---|
  | 基线 | 2.533 |
  | + `ship_parallel_chunk=16` + `combat_no_copy`（`run_inside.sh` 的 `COMBAT_PATCHES`，默认开） | **6.16–7.09** |
  | 再关帧节流（`LE_HEADLESS_FPS=0`） | **7.711** |

  两个补丁改的是并行块大小（5 舰舰队的索敌表并行区改为串行）和每舰的战斗参与者拷贝；
  结果与分块无关（逐舰随机数在并行区前按舰船下标预生成）。
  setup 的 `effect` 命令已批量发送（100→7、200→15 条；每条 `effect` 会重验证整个触发器库 ≈0.4s）。
- 3 天逐日采样（含 1000 艘舰船位置/速度/朝向记录）：
  `advance=1.53s`（1.958 days/s），`sample=4.33s`（observe 3.55s、ship 0.71s），端到端 **0.511 days/s**
- 100 arena 实测 `samples.jsonl` ≈0.47MB/天、`combat_stats.jsonl` ≈0.47MB/天（含 ships），300 天约 300MB；大数据量可按需用
  `--sample-interval` 或 `--no-ship-kinematics` 降低采样开销。
