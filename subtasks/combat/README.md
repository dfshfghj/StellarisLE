# Fleet Combat Subtask

在一个游戏进程内、多个无主星系并行运行星系内舰队战斗，收集可复现的逐日轨迹与最终结果，供 AI 训练/评测使用。

## 流程

1. 可选 `--reload`：调用 `--loader-script` 指定的脚本重载干净 fixture。
   - 可选 `--setup-save PATH`：setup 完成后把游戏存档保存为 `PATH` 的文件名（如 `out/subtasks/combat/fixture_5x` 会保存 `fixture_5x.sav`），并把 arena/舰队映射、designs、布局等写入 `PATH.json`。
   - 可选 `--setup-load PATH`：通过现存 `EngineClient.loadsave` 直接加载 `PATH.json` 指向的存档并跳过整个 setup（避免反复支付研究/生成舰队/console 校验开销）；只需保留 `PATH.json` 与存档文件。
2. 玩家与每个目标 AI 国家执行 `research_all_technologies <tech_args>`，推进 `--design-days` 天让 AI 自动生成设计；给每个 AI 国家打本轮唯一 country flag。
   - 可选 `--custom-designs FILE_OR_JSON`：用引擎船坞“新建空白模板”路径自定义配船（不依赖已有设计做原型）：对指定国家按 `ship_size` 枚举 section slot 兼容的 section 模板（`stellaris_get_ship_section_options`），选定 section 组合创建空模板，再装组件/核心组件并保存（`stellaris_create_ship_design(sections=...)`）。默认 `replace_existing=true` 会关闭该国设计的自动生成开关（`stellaris_set_ship_design_autogen`）并删除同船体的旧设计，使 `random_existing_design = <ship_size>` 稳定命中自定义设计；`all`/`enemies` 可作为国家键。格式示例：
     ```json
     {"0": [{"name": "MyBB", "ship_size": "battleship",
             "sections": ["BATTLESHIP_BOW_L1M1S2", "BATTLESHIP_MID_L2M2", "BATTLESHIP_STERN_L1"],
             "slots": [{"section_index": 0, "slot_index": 0, "slot_name": "LARGE_GUN_01",
                        "component_key": "LARGE_RED_LASER"}],
             "core_components": ["COMBAT_COMPUTER_ARTILLERY_SAPIENT"],
             "replace_existing": true}],
      "1": [{"name": "EnemyCv", "ship_size": "corvette",
             "sections": ["CORVETTE_MID_S3"],
             "slots": [{"section_index": 0, "slot_name": "SMALL_GUN_01",
                        "component_key": "SMALL_RED_LASER"}]}]}
     ```
     `sections` 也可用对象按 slot 名/id 映射（如 `{"bow": "...", "mid": "...", "stern": "..."}`）；`slots` 中给 `slot_name` 或 `slot_index` 均可，`core_components` 省略时由引擎自动选最佳基础组件。设计创建/删除记录写入 `custom_designs.json`。
   - 实测 4.5.2 中 AI 自动设计可能选带 X 槽的舰首布局却把 `EXTRA_LARGE_01` 留空（例如 Artillery 电脑 + `BATTLESHIP_BOW_M2S4`，X 槽 `component_key` 为空），而选择 Broadside 舰首时本来就没有 X 槽；这是 AI 自动设计本身的行为，保持 AI 设计原样不改。
   - 玩家国家：`--battleship-template x_artillery|x_line`（默认 `x_artillery`）复制一个带 XL 舰首的战列舰布局到玩家，装上 X 槽武器并设置对应战斗电脑（`COMBAT_COMPUTER_ARTILLERY_SAPIENT` / `COMBAT_COMPUTER_LINE_SAPIENT`），随后删除玩家旧的战列舰设计，保证后续 `random_existing_design = battleship` 唯一命中该模板；`none` 关闭。若 `--custom-designs` 也给出玩家战列舰且 `replace_existing=true`，自定义设计在它之后执行并会清理旧模板。
3. 用 `ordered_system = { limit = { has_owner = no num_planets_in_system > 0 } ... }` 选择无主星系并保存为 `event_target:arena_i`。
4. 无主星系筛选条件：`has_owner = no`、`NOT = { has_presence = yes }`（排除有舰队/空间站/殖民/野怪的星系）、`num_planets_in_system > 0`；数量不足会报错。
5. `communications` + `war 0 <cid> wg_humiliation`（自动重试直到 `at_war` 全为 true）。
6. 在玩家控制台生成舰队并 `set_location` 到 arena_i；攻击方为玩家，守方通过 `every_country = { limit = { has_country_flag = ... } ... }` 生成，**开战后不再切 `play`**。
   - 默认（`--fleet-composition` 为空）沿用 `create_balanced_fleet` / `create_fleet_from_naval_cap`。
   - 指定 `--fleet-composition` 时用 `create_fleet` + 每舰一条 `create_ship = { random_existing_design = <ship_size> }`：可选舰种 `corvette/frigate/destroyer/cruiser/battleship`，`torpedo` 是 `frigate` 的别名（玩家默认鱼雷护卫 `Rana`）。`--fleet-capacity` 是该舰队的总舰容（默认 80 点；每艘占用舰容：corvette 5、frigate 8、destroyer 10、cruiser 20、battleship 40）；冒号后的数字是**舰容占比权重**。例如 `battleship` -> 2 战列（80 点），`corvette` -> 16 护卫，`torpedo` -> 10 鱼雷护卫，`battleship:1,corvette:1` -> 1 战列 + 8 护卫（40+40）。
   - 初始位置：**攻击方在左（`set_location angle=90`）、防守方在右（`angle=270`）**（引擎角度 0=+y、90=-x、270=+x）。同侧舰队沿垂直方向按 `--spawn-side-spread-step`（默认 30°）展开，距离从 `--spawn-base-distance`（默认 200）按 `--spawn-distance-step`（默认 8）递增；同 index 的攻守舰队 y 对齐，双方沿 x 轴左右分开约 400+。生成后通过 `auto_follow_fleet = { target = <敌方舰队> attack_fleet = yes }` 给双方下发互相攻击指令，舰队会从左右两侧自动接战，不依赖贴近出生点。布局参数写入 `run.json` 的 `spawn_layout`。
7. 逐日 `EngineClient.observe_fleets` 采样（含每船运动学与修正后属性）：
   - `in_combat` 由原生 `CFleet::HasCombat()` 读取；
   - 战斗中同时采样 `combat_stats`（`SFleetCombatStatsData` 解析结果，战后引擎会清空）；
   - 开局/结束事件：`combat_started`、`combat_ended:<outcome>`；不做任何补攻击命令，等待自然结束；
   - 可选中途增援 `--reinforcements`：运行到指定采样日偏移时用控制台在活跃 arena 刷一批新舰队（见下）。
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
- `--fleet-method balanced --fleet-size N`：`create_balanced_fleet` 混编（默认 size=10，实测每个舰队 5 舰；5× 即每边 5 支舰队 = 25 舰，双方共 50 舰）
- `--fleet-composition SPEC --fleet-capacity N`：按舰容自定义编成（覆盖 `fleet_method`）；SPEC 如 `battleship`、`corvette`、`torpedo`、`battleship:1,corvette:1`
- `--setup-naval-cap-add N`（默认 `1000000`，0 关闭）：setup 时给每个参战国加 `add_modifier = { modifier = gdf_naval_cap multiplier = ceil(N/1000) days = -1 }`（`gdf_naval_cap` 为 `country_naval_cap_add = 1000`）；数值给得足够大，引擎会把舰容自动截到 `NAVAL_CAPACITY_MAX=9999`，避免测试舰队超舰容导致维护费暴涨/短缺影响战斗。`--setup-load` 旧 fixture（无 `combat_modifiers_applied` 标记）会自动给 fixture 内各国补加一次。
- `--reinforcements SPEC`：中途增援波次，`;` 分隔多波，每波 `key=value` 逗号分隔：
  - `day=N`（必填）：相对**首个采样日**的偏移天数；到达该采样日时刷兵并下发攻击指令。
  - `side=attacker|defender|both`（默认 `attacker`）、`fleets=1`（每活跃 arena 每侧舰队数）。
  - `method=balanced|naval_cap`、`size=10`、`composition=...`、`capacity=80`、`fraction=0.5`：缺省继承主配置；显式给 `method` 时不再继承主 `--fleet-composition`，显式给 `composition=`（或 `composition=none`）可覆盖。
  - `distance=N`、`angle=DEG`：可选；默认按初始布局向后错开一排（`base_distance + (initial_fleets + wave*fleets + k) * distance_step`），`angle` 为攻击方基准角（默认 90，守方自动 +180）。
  - 行为：在 `advance` 前用控制台批量刷兵并保存 `event_target:arena_r<wave>_<a|d>_<arena>_<k>`；推进到目标日后按舰队名匹配新舰队 ID，加入该 arena 对应侧的追踪 ID 列表，并对每支新舰队下发 `auto_follow_fleet = { target = <对方存活舰队 event_target> attack_fleet = yes }` 手动攻击指令（优先选择正在交战的对手）。已结束的 arena 跳过。结果写入 `reinforcements.jsonl`、样本 `events`（`reinforcement_w0:attacker:N`）和 `battles.jsonl` 的 `reinforcements` 字段。
  - `--setup-load` 时会沿用 fixture 的 country flag 前缀（新 fixture 保存 `flag_prefix`，旧 fixture 由 `config.run_id` 推导），守方增援的 `has_country_flag` 才能匹配加载后的国家。
  - 示例：`--reinforcements "day=3,side=attacker,method=balanced,size=10;day=4,side=defender,composition=corvette,capacity=40"`
- `--battleship-template x_artillery|x_line|none`、`--battleship-x-weapon KEY`：玩家战列舰 X 槽模板（默认 `x_artillery` + `ENERGY_LANCE_2`）
- `--custom-designs FILE_OR_JSON`：按国家自定义空白模板配船（JSON 路径或内联 JSON；见流程第 2 步）。`replace_existing` 默认 true：关闭该国自动设计并删除同船体旧设计，保证生成的测试舰队使用自定义设计
- `--spawn-base-distance` / `--spawn-distance-step` / `--spawn-side-spread-step`：左右阵营初始位置与散开幅度
- `--fleet-method naval_cap --naval-fraction 0.5`：`create_fleet_from_naval_cap` 整编舰队
- `--max-days`（默认 300）、`--video-max`（默认 8，0=全部渲染）
- `--benchmark-days N` / `--benchmark-only`：刷完舰队后直接连续推进 N 天，测 speed=5 纯模拟 days/s，输出 `benchmark.json`（不逐日采样/渲染）
- `--reload` / `--loader-script` / `--loader-timeout`：每次从干净存档起跑
- `--setup-save PATH`：setup 后保存游戏存档与 `PATH.json` 元数据；`--setup-load PATH`：加载已保存 fixture 跳过 setup
- `--video both|gif|mp4|none`，`--fps`，`--keep-raw`
- `--no-ship-kinematics`：关闭每船位置/速度/朝向采样（默认开启）
- `--no-ship-attributes`：关闭每船一次性修正后属性快照（默认开启，写入 `ship_attributes.jsonl`）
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
| `battles.jsonl` | 每场战斗一行（训练标签/汇总）：初始/最终状态、outcome、winner、loser_side、loser_status、duration、最后一次战斗中快照、`reinforcements`（各增援波次/舰队 ID/攻击目标） |
| `reinforcements.jsonl` | 每波中途增援一行：触发/到达日、编成、各 arena 新舰队 ID/名称/event_target/攻击目标 |
| `ship_attributes.jsonl` | 每艘船**首次出现时**记录一行（不逐日采样）：`evasion`、`shield_hardening`、`armor_hardening` 及逐武器修正后属性（射程/射角/伤害/冷却/精度/追踪/伤害倍率/穿透等）；增援新船也会在首次出现时补记 |
| `designs.json` | 各国家 `get_ship_designs` 快照（组件/舰种） |
| `custom_designs.json` | `--custom-designs` 创建/删除结果（各国 created 设计的 section/组件，deleted 旧设计 ID） |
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
- **修正后属性**（`CShip::RecalcAllCachedValues` 缓存，不记录修正列表；CFixedPoint /100000）：
  - 当前值：`hull, shield, armor`（`ship+0xa68/+0xa70/+0xa78`）
  - 上限：`hull_max, shield_max, armor_max`（`ship+0xf20/+0xf28/+0xf30`）
  - 性能：`max_speed`（`+0xf78`）、`military_power`（`+0xf80`）、`sensor_range`（`+0xfb0`，整数，与原生 `CalcSensorRange` 一致）
  - 回复：`hull_regen, armor_regen, shield_regen`（`+0xf90/+0xf98/+0xfa0`）
  - 说明：引擎没有现成 MCP/Engine 公开读取接口，这里由 `ShipKinematicsReader` 通过 GameLink 批量读取 `CShip` 缓存字段；`evasion` 等未缓存的属性未纳入逐日采样。
- 未记录到/已消失的舰船不出现在当前帧 `ships` 中；渲染视频会在最后已知位置画 `X` 标记。

## 每船修正后属性快照（ship_attributes.jsonl）

这些属性受修正影响但变化慢，不逐日采样：每艘船首次出现在采样中时记录一次（`day`、`k`、`fleet_id`、`ship_id`、`design_id`、`ship_size`）。默认通过 Engine API `OP_SHIP_ATTRIBUTES`（`EngineClient.ship_attributes`）在主线程内调用引擎原生 getter 批量计算；旧库不支持该 op 时才回退到 `subtasks/common/ship_attributes.py` 的 Python 版（`run.json.ship_attributes_source` 记录 `engine_api` / `python_fallback`）：

- `evasion`：原生 `CShip::CalcEvasion` 返回值 /100000（小数，0.63052 = 63.052%）。
- `shield_hardening` / `armor_hardening`：原生 `CShip::BuildDefenseInfo` 输出（含 `MOD_SHIP_SHIELD/ARMOR_HARDENING_ADD` 与船级硬化；小数，0.05 = 5%）。
- `weapons[]`（按 section/slot 列出每件武器）：
  - `component_key`、`section`、`slot`、`index`
  - `range` / `min_range`：射程（`MOD_SHIP_WEAPON_RANGE_MULT` 只作用于最大射程；与原生 `CalcAttackRange` 一致）
  - `firing_arc_deg`：射角（模板存储为整张射角弧度；`0` 表示 360° 全向；能量长矛 0.43638 rad = 25°）
  - `min_damage` / `max_damage`：修正后的单发伤害（含 `MOD_SHIP_WEAPON_DAMAGE`、船级伤害修正、武器 tag 的 `*_weapon_damage_mult`）
  - `cooldown`、`min_windup`、`max_windup`：按射速倍率修正（`1 + MOD_SHIP_FIRE_RATE_MULT + MOD_OWNED_SHIP_FIRE_RATE_MULT + 武器 tag 的 *_fire_rate_mult + ...`）
  - `accuracy`、`tracking`：原生 `CalcAccuracy` / `CalcTracking`（含舰队 alignment，使用 `CFleet::GetControllerAlignmentToSystemOwner`）
  - `hull_damage_mult` / `armor_damage_mult` / `shield_damage_mult`：基础倍率 × `(1 + MOD_SHIP_*_DAMAGE_MULT)`
  - `armor_penetration`：`(base_armor_pen + MOD_SHIP_ARMOR_PENETRATION_ADD) × (1 + MOD_SHIP_ARMOR_PENETRATION_MULT)`；`shield_penetration` 同理（注意模板 `0x11F0` 是装甲穿透，`0x11F8` 是护盾穿透）
  - `size_damage_factor`、`aoe_damage`、`aoe_range`
- 说明：未记录 modifier 列表本身；Engine API 端点对闪避/硬化/射程/命中/追踪直接调用引擎原生函数，武器伤害/射速/穿透按反编译公式组合引擎原生 `GetModifierValue`/`GetTagValueFromModifier` 结果；目标相关的动态加成不在静态属性里。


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

## 随机配船与战力配平数据集模式

`--random-designs-seed S`（`>=0` 开启）会在 setup 阶段：

1. 对 `0 + --countries` 的每个国家、`--random-hulls`（默认 `corvette,frigate,destroyer,cruiser,battleship`）每个船体，用空白模板路径随机生成 1 个设计：随机 section 组合、逐组件槽从 component 目录随机选组件、核心组件从现有设计里选功率最高的模板；创建后关闭该国自动设计并清理同船体旧设计，保证 `random_existing_design = <hull>` 命中自定义设计。
2. 用原生 `NCombatRules::CalcMilitaryPower(CShipDesignImplementation)`（`actions_ship.design_military_power`，/100000）计算每个设计的单舰战力。
3. 为每个 arena 生成两套随机编成（单舰种/双舰种/混编）：攻击方舰队容量约 `--dataset-target-capacity`（默认 200）；防守方在 `--dataset-capacity-tolerance`（默认 ±25%）内调整舰容逼近攻击方总战力；每 arena 生成 `--dataset-plan-candidates`（默认 24）个候选，按 `exp(-(score/--dataset-power-sigma)^2)` 加权采样，使战力相近的对局被更多采样。
4. 结果写入 `arena_loadouts.json`（每 arena 双方 `composition`/`capacity`/`power_est`/设计名与 id，以及 `power_ratio_def_over_atk`、`dataset.summary`）；`--setup-save` 同时保存 setup `.json` 与游戏 `.sav`，可配合 `--setup-load` 复跑该轮。

批量采集器 `subtasks/combat/batch_runner.py`（在 aiphy 宿主机运行）：

```bash
cd /tmp/aiphy452/repo
nohup /opt/miniconda/envs/pubpy/bin/python subtasks/combat/batch_runner.py \
  --total-rounds 100 --workers 4 --arenas 20 --target-capacity 200 \
  --capacity-tolerance 0.25 --max-days 120 --seed-base 1000 \
  --output-root out/subtasks/combat/dataset \
  > /tmp/aiphy452/combat_dataset_batch.out 2>&1 < /dev/null &
```

- 每个 worker 使用独立 `/tmp/ls_ds_w<k>/{game,home}`、sockets `le_obs_ds<k>`/`le_engine_ds<k>`、Xvfb display `:110+k` 和 CPU 集（默认 8 核/worker，避开生产 watcher 的 0-7）。
- 每轮完成一个独立 stellaris 进程（20 arenas、无增援），结果目录 `out/subtasks/combat/dataset/round_XXX/`，setup fixture 归档在 `dataset/fixtures/round_XXX.{json,sav}`；`batch_state.json` 记录进度支持断点续跑。
- 每轮任务结束后才接下一轮（每个 worker 串行，多个 worker 并行）。
