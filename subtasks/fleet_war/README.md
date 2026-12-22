# fleet_war — 舰队指挥战争子任务

目标：让 AI 只指挥若干舰队，在与敌国的战争中取胜。经济、科研、建造都不在动作空间里——玩家可以不动手，也可以由别的控制器代管。

与 `combat/` 的区别：`combat` 采集单场星系内战斗的轨迹；`fleet_war` 是有对手、有胜负、跨星系机动的完整战争剧本。

## 运行

```bash
cd <repo-root>
/opt/miniconda/envs/pubpy/bin/python -m subtasks fleet_war --enemy-country 7 --max-days 720
python -m subtasks.combat.run --help          # 看 combat 的参数做对照
```

常用参数：

| 参数 | 含义 |
|---|---|
| `--player-country` | 缺省 `-1`，用桥接报告的玩家国 |
| `--enemy-country` | 敌国 id（必填，按存档实际情况） |
| `--war-goal` | 开战目标，默认 `wg_humiliation` |
| `--no-declare-war` | 假设战争已在进行，不再 console 开战 |
| `--setup-command CMD` | 开战前执行一次 console（可重复），例如 `research_all_technologies 1` |
| `--decision-days` | 两次决策间隔，默认 **1** 天（战争结束后 `CWar` 会被立即回收，见下） |
| `--sample-days` | 采样间隔，默认 3 天 |
| `--policy` | `scripted`（默认）或 `hold`（只采数据不下令） |
| `--allow-split` | 允许基线策略在绝对优势时分兵 |
| `--no-emergency-ftl` | 禁止在必败战斗中紧急 FTL 撤退 |
| `--no-cloak` | 禁止开关隐身 |
| `--no-jump-drive` | 只用航道移动，不用跃迁 |
| `--jump-min-hops` | 航道跳数达到多少时优先跃迁，默认 3 |
| `--target-war-id` | 只绑定指定 `war_id`（0 = 绑定玩家与敌国之间的战争） |
| `--objective-system` | 剧本指定目标星系 id（可重复） |
| `--memory-days` | 过期敌舰队接触记忆保留天数（只作记忆，不可下令） |
| `--no-teacher-truth` | 不写单独的 `teacher.jsonl` 敌国真值日志 |
| `--init-save NAME` | setup/宣战之后、首次决策之前保存初始化存档 |
| `--branch-save NAME` | episode 结束时保存分支存档 |
| `--load-save PATH` | 直接载入分支存档，跳过 setup 与宣战，且不额外推进游戏日 |
| `--resume-state JSON` | 恢复之前的 `branch_state.json`（战争跟踪/记忆/订单/目标/损失/控制） |
| `--rng-mode` | `save_state`（可复现续跑）或 `resample`（不保留战斗随机种子的多次采样） |
| `--sample-id` / `--branch-id` | 复跑样本标识与分支标识 |

开战用的是 console（`war <我们> <敌人> <war_goal>`），和 `combat` 的 fixture 一样属于**剧本设定**，不是 AI 的作弊动作；episode 开始后 AI 只能通过 Engine API 动作下令。

## 动作空间（舰队域）

| 动作 | 用途 |
|---|---|
| `move_fleet` | 跨星系移动（引擎自动寻路，受 FTL 抑制影响） |
| `fleet_jump_drive` | 跃迁直达目标星系（跳过航道；引擎校验跃迁引擎/冷却/射程，拒绝则原地不动） |
| `fly_fleet_to_coordinates` | 星系内定点移动（x/y 为 CFixedPoint 原值，×100000） |
| `orbit_planet` | 环绕行星待机 |
| `follow_fleet(attack=1)` | 追击并接战（唯一"打某个舰队"的原语） |
| `fleet_emergency_ftl` | 战斗中紧急 FTL 撤离（逃往随机安全星系、带伤） |
| `fleet_set_cloaking` | 开/关隐身（无隐身装置或战斗中由引擎拒绝） |
| `split_fleet` | 分兵（新动作：`create_fleet` + `move_ships_to_fleet` 组合，回执带新舰队 id） |
| `merge_fleets` | 合并（同星系、同舰种） |
| `assign_leader` / `hire_and_assign_leader` | 指派/招募舰队司令（`assignment_type=2`） |
| `set_fleet_stance` | passive / aggressive / evasive |
| `set_fleet_ground_support_stance` | 轰炸姿态 |
| `return_fleet` / `reinforce_fleet` / `cancel_fleet_orders` | 撤退整补、补充编制、清除订单 |
| `land_armies` / `embark_all_armies` | 地面战争（打赢通常要占星系） |

基线策略（`policy.py`）的用法：必败战斗（战力 < 0.55× 当面敌军）走 `fleet_emergency_ftl`；撤退时先 `fleet_set_cloaking(1)` 再移动，接战前解隐；航道 ≥3 跳且有跃迁引擎时优先 `fleet_jump_drive`；已有同目标移动/追击订单或已在 FTL 时不重复下令。引擎拒绝进入冷却重试（跃迁 10 天、隐身 5 天），不再整局禁用。策略只读取己方观测：可见敌舰队来自 `foreign_fleets`，路线图只使用已知星系；敌国真值只写入独立的 `teacher.jsonl`。

## 观测

`Observation v3` 的舰队子集，另外用到这些新字段：

- `fleets[].ships[]`：己方舰队的船级清单（`ship_id`、`design_id`），`split_fleet` 的选船依据；
- `fleets[].pos{x,y,z,origin}`：星系内坐标（`fleet+0x580`，固定点/1e5），给 `fly_fleet_to_coordinates` 做闭环；
- `fleets[].in_ftl` / `cloaked` / `has_jump_drive` / `jump_range`：FTL 中、隐身中、有无跃迁引擎与射程（只对己方舰队输出）；
- `fleets[].orders[]` / `order_count` / `jump_ready` / `can_cancel_orders`：己方舰队当前执行订单与队列、跃迁冷却是否就绪、是否可取消；
- `war`：`{"at_war","count","wars":[{"war_id","side","started_year","ended","outcome","outcome_for_us","our_exhaustion","attackers":[...],"defenders":[...],"attacker_goal","defender_goal","opponents":[...]}]}`，`at_war` = 存在我们参与且未结束的战争；
- `tracked_wars`（顶层）：请求里带 `war_ids` 时按 id 回放 `{war_id,present,ended,attacker_won,defender_won,started_year,attackers[],defenders[],attacker_goal,defender_goal,terminal}`；
- `war_terminals`（顶层）：`CWar::OnEnd`/观测缓存的终局事件（日期、双方、目标、结果、结束码），对象被回收后仍可判定。

敌方舰队只给聚合信息（power / ship_count / system_id / in_combat），遵守原生 AI 的可见性模型（`intel>0` 且未被隐身过滤）。

## 输出

每次运行一个 run 目录（默认 `runs/fleet_war_<ts>`）：

- `run.json`：配置、双方 id、开局基线兵力、视野与 RNG 模式
- `samples.jsonl`：逐采样的双方舰队明细、可见敌舰队、`war`、`tracked_wars`、`war_terminals`、`power_ratio`、`exhaustion_delta`
- `actions.jsonl` / `order_results.jsonl`：命令参数（结构化）、引擎回执（posted 与 accepted 分开、status / error_code / message）
- `daily_observations.jsonl` / `teacher.jsonl`：每日可见状态（舰队、订单、轨迹、星图、情报计数）与独立敌国真值
- `decisions.jsonl` / `feedback.jsonl`：按 `decision_id` 的候选、拒绝原因、空动作与次日执行反馈
- `orders.jsonl` / `objectives.jsonl` / `losses.jsonl` / `formation.jsonl`：订单状态、目标评估、战损/MIA、分合舰回执
- `branch.json` / `branch_state.json` / `branch_saves.jsonl`：分支载入差异、可恢复状态与存档记录
- `result.json`：`end_reason`、`verdict`、`war_result`、`tracked_wars`、`war_terminals`、`lost_contact_war_ids`、目标/损失/控制摘要、天数与终局兵力
- `run.log`：进度与异常

`end_reason`：`war_ended`（跟踪的战争已结束）、`not_at_war`（从未观察到在战）、`timeout`。

`verdict`：`win` / `loss` / `draw` / `unknown`，**取引擎自己的和平结果，不用兵力变化推断**：

- `CPeaceOffer::AcceptOffer` 按接受方是否为攻击方写 `CWar+0x137`（攻击方胜）或 `+0x136`（防守方胜），随后 `CWar::OnEnd` 置 `+0x138`（已结束）；
- status quo 和平两个胜利标志都是 0 ⇒ `draw`；
- 我方胜负 = 按 `side` 取对应标志（攻方看 `attacker_won`，守方看 `defender_won`）；
- `CWar::ToBeKilled()` 在 `+0x138` 置位后即为真，战争对象会被立刻回收，所以 runner 把见过的 `war_id` 一直带在请求里回放；若某场战争在我们读到结果前就被回收（`present:false` 且没有 `ended`），记 `lost_contact_war_ids` 并如实返回 `unknown`，绝不退回兵力启发式。

退出码 0=`win`、1=非 `win`、2=异常。

## 接入 LLM

`policy.py::POLICIES` 里一个策略就是 `(player_obs, enemy_obs, cfg, cid, enemy_cid) -> [(action_name, params)]`。
要接 LLM，把同一个 observation 摘要喂给模型、让它输出同样形状的动作列表即可；runner 不关心里面是规则还是模型。

## 待办

- 离线回归 `tests/fleet_war_offline_test.py`（93 项）通过；C++ 控制器已在 Linux 侧编译通过
- 仍需实机启动独立实例验证：新增 `CWar::OnEnd` hook、`CWarGoal`/`war_terminals` 字段、己方 `orders/jump_ready/can_cancel_orders` 字段
- 控制器尚未输出外舰队运动状态、星系真实环境修正、舰船 health/确认损失与原生 AI 锁探针；对应模块已按缺失标记/`lock_failed` 兜底
- P1：敌方经济锁定（否则胜负混入对手造船能力）
- P2：星图回放渲染、更多基线策略（集中兵力 / 分兵包抄 / 袭扰后方），策略自动使用 merge/登陆

## 学习型指挥策略

[训练框架](TRAINING.md) 与 [接口待办](GAPS.md) 记录下一阶段设计。策略接口仍为 `(player_obs, enemy_obs, cfg, cid, enemy_cid)`，但默认只读 `player_obs`（即己方观测 + `foreign_fleets`）；`enemy_obs` 仅在显式 `omniscient=True` 的离线对照中可用。公平评估与训练均使用己方可见观测，敌国真值只写入 `teacher.jsonl`。

## 第一轮图模型 smoke

新增 advance（示范）和 learned（模型）策略。tracking 每日保存己方已知星系与航道、舰队类别；模型只读 snapshot。teacher.jsonl 仅用于离线构造未来 10/30/60 天各节点的敌军占用和有敌军时的战力标签。时间窗越界和没有可定位敌舰的教师日不作负例。当前只支持正常的逐日、单敌国轨迹。

learning.WarNet 使用两层航道消息传递和按星系 ID 对齐的 GRU。输入含情报、可见主权、航道度、己方/可见敌军兵力、舰数及战斗状态。舰队目标评分使用当前星系、候选星系、预测占用分数、航道距离和舰队规模。仅在可达已知节点与保持之间选择，暂时独立为每舰队打分。执行中的移动订单由执行器继续维持，不重复模仿。占用正例加权，因此 forecasts.jsonl 中的 score 只是排序分数，未经概率校准。

在 aiphy_server 的 /tmp/aiphy452/repo 使用 conda pubpy，已完成的产物位于 out/subtasks/fleet_war。独立实例已退出。下面两条命令可离线复现训练、检查原实机记录，不依赖正在运行的游戏。

~~~bash
export PATH=/opt/miniconda/envs/pubpy/bin:$PATH OMP_NUM_THREADS=3 OPENBLAS_NUM_THREADS=1
d=out/subtasks/fleet_war
python -u -m subtasks.fleet_war.learning "$d/smoke_advance" --out "$d/repro.pt" --epochs 14 >"$d/repro.log" 2>&1
python -u -m subtasks.fleet_war.check_smoke "$d/smoke_advance" "$d/smoke_live_v2" "$d/smoke_v2.pt" >"$d/repro_check.log" 2>&1
~~~

实机从 2200.01.11.sav 进入，先用 communications、intel 设为全图情报并对 1 国宣战。scripted 连续 90 天未下令，续局改用 advance 并在首次决策前保存 fw_bc_demo。该存档已归档在 smoke_fixture/fw_bc_demo.sav。再次实机推理时将其复制到独立实例的对应游戏存档目录，设置该实例的 LE_OBS_SOCK 和 LE_ENGINE_SOCK 并使用新的输出目录。

~~~bash
python -u -m subtasks fleet_war --player-country 0 --enemy-country 1 --policy learned --checkpoint "$d/smoke_v2.pt" --load-save "save games/unitednationsofearth_-15512622/fw_bc_demo.sav" --no-declare-war --no-teacher-truth --max-days 96 --out-dir "$d/repro_live" >"$d/repro_live.log" 2>&1
~~~

本轮仅验证训练和执行。145 天示范中只有一条独立移动命令，第二次下令时已有执行中的同目标订单，已剔除。模型在相同开局读档运行 96 天，移动订单次日确认执行，途经 0、86，超时结果 unknown。未到达目标的记录不能证明已完成指挥任务。尚未训练战争价值、分支排序、联合调度或 PPO。后续需多地图、多种候选动作与正常视野下的轨迹，并按存档族留出验证。

### 多敌国防守训练 course2

服务器目录为 /tmp/aiphy452/repo/out/subtasks/fleet_war/course2。使用 pubpy 和 2200.01.11.sav，每个采集进程占用独立的游戏实例、存档目录和 LE_OBS_SOCK、LE_ENGINE_SOCK。普通批次分配 worker 0 到 5，反向批次分配 0 到 2。以下采集命令每个实例只选对应的一条，w 是该批次内的编号。每局初态另存为 def_*.sav，本轮已将 60 个存档集中到 fixtures/。

~~~bash
export PATH=/opt/miniconda/envs/pubpy/bin:$PATH OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 LE_GAMEDIR=/tmp/stellaris452
d=out/subtasks/fleet_war/course2
mkdir -p "$d"
python -u -m subtasks.fleet_war.collect_defense "$d" --worker "$w" >"$d/main_$w.log" 2>&1
python -u -m subtasks.fleet_war.collect_defense "$d" --seed 74 --reverse --workers 3 --worker "$w" >"$d/reverse_$w.log" 2>&1
~~~

采集完成后在仓库根目录运行。训练按 --holdout 重新划分，scenario.json 的 split 仅对应默认按国家留出。两次从 course1 仅训练过敌国 1 的模型独立初始化。每批最多拼接 9 张互不连通的图，训练日志 days 是拼接后的时间步数。每局保留移动、开始等待及每 10 天的等待动作，非反向场景另采样 8 个合成开局用于模仿学习。

~~~bash
python -u -m subtasks.fleet_war.coverage_report "$d" /tmp/aiphy452/2200.01.11.sav >"$d/coverage.log" 2>&1
python -u -m subtasks.fleet_war.train_defense "$d" --initial "$d/../course1/defense.pt" --out "$d/nation.pt" --holdout 4 >"$d/nation.log" 2>&1
python -u -m subtasks.fleet_war.train_defense "$d" --initial "$d/../course1/defense.pt" --out "$d/personality.pt" --holdout 3 4 >"$d/personality.log" 2>&1
~~~

每国 15 局，五种场景各三档兵力，每局 150 天。我方使用 defend。原生 AI 在我方首都、邻星、敌方首都三类场景各有 4、0、12 局交战。另有脚本追击、夹击各 12 局全部交战。交战以敌方初始机动舰队曾进入战斗为准。25 局有至少一支初始敌舰队位置无效的天数超过一半。敌国 1、2 分别为 slaving_despots、evangelising_zealots，3 和 4 同为 hegemonic_imperialists。性格只用于分组，模型未输入性格标签。

| 留出 | 训练/验证局数 | 移动命中（旧→新） | 60 天前线命中（旧→新，位置不变基线） |
|---|---|---|---|
| 4 | 45/15 | 12→12 / 16 | 217→173 / 336，208 |
| 3、4 | 30/30 | 19→19 / 30 | 430→582 / 772，429 |

nation.json、personality.json 的 by_mode 按场景汇总。front_top1_hits_total_persistence 依次为 10、30、60 天的模型命中数、可评分天数、沿用当前可见最大敌军位置的命中数。只在非敌占星系有敌军且该范围标签完整时评分。留出 3、4 时三个原生场景均无合格天数，60 天夹击从 182/353 提升到 342/353，追击从 248/419 降至 240/419。相邻日高度相关，不能据此推断不同原生 AI 的战略或胜率。两版在 def_73_031 读档各跑 150 天，各有 4 条移动命令获接受，均超时未判胜负。保留 course1 基线。

### course3 双通道与同档对照

服务器产物位于 /tmp/aiphy452/repo/out/subtasks/fleet_war/course3。控制器使用包含外舰局部坐标的新编译版本，本轮仅部署在独立实例。每个实例独占一个存档目录及一对 LE_OBS_SOCK / LE_ENGINE_SOCK，启动时设置 LE_RANDOMSEED 为空以省略 -loadrandomseed。保留原生 AI，战局设置和换边只在独立演习环境运行。所有命令在仓库根目录、pubpy 环境执行。

1. fronts.py 在同一银河底图的 3 个首都区域各建 2 局。先由对方在两条邻接航道建前哨和星港或星垒（后者解锁 tech_starbase_3），再宣战、双方增兵。观察到引擎会把大编队拆开，按实际舰队与舰船 ID 记录。每局开局及 40 天后保存带校验和的节点，history_N 只取不晚于该节点的观测。脚本拒绝复用已有存档名，重建使用新实例与新目录。
2. forks.py 读取同一节点，切换角色不推进日期。对比国家、日期、开战状态、舰船、基地、位置所在星系及订单类型和目标。首都方可保留原令、集中向第一或第二条航道、分兵。前沿方可保留原令、第一路或第二路单独进攻、夹击。允许替换可取消的返航订单，后续不再手动改令。每方案独立读档 3 次，逐日保存 0–150 天。result.json 只在回执、移动确认及整段轨迹通过后发布。训练只读取完整四方案组，8 天预检目录不混入正式数据。
3. rank_forks.py 按同一节点和视角的 12 次初始观测摘要、可见候选、基地和存档哈希对齐。标签是第 150 天双方初始舰船幸存比例之差，保留仍在途或失联但 ID 存在的舰船。重复实验波动大时降低方案对的权重，训练线性岭回归。regret 为最佳方案平均分减所选方案平均分，越低越好。结果仅限损耗，不含占领收益和战争胜负。敌方教师数据、行动后观测仅供监督。两个视角和两决策点不独立，按首都区域整体留出，不能宣称跨银河泛化。
4. departures.py 每五天从可见接触取样，以未来 30 天是否进入 FTL 为标签，目标丢失且无法标注时跳过。同一场景、日期、舰队和可见特征的重复样本取平均标签。比较基础特征、加入位置和航道朝向、再加入速度及 5/10 天径向变化的逻辑回归。新读档没有运动历史时先积累可见帧。静态坐标来自存档星图，只查询观测中的已知邻接边。在线应用前还需要同口径星图坐标接口。
5. motion_audit.py 只评估教师已确认的 FTL 前后星系转移，原星系有至少两条已知航道且实际目的地在候选中。按倒数 1、5、15、30 天比较径向位置、速度、30 天直线外推，按相同可见接触及目的地去重。速度接近零时无投票，分母看各方法 coverage。方向命中率以实际出发为条件，不能替代出发概率。lost_contact_days 记录教师中任一机动舰队星系无效的天数，可能是正常 FTL。

~~~bash
export PATH=/opt/miniconda/envs/pubpy/bin:$PATH LE_GAMEDIR=/tmp/stellaris452
d=out/subtasks/fleet_war/course3
mkdir -p "$d"
# sd 指向本实例的 save games/unitednationsofearth_-15512622。生成阶段 w 为 0..5。
python -u -m subtasks.fleet_war.fronts "$d" "$w" "$sd" >"$d/generate_$w.log" 2>&1
# 全部节点就绪后分别分配 6 个首都方和 4 个前沿方实例，w 各自从 0 开始。
python -u -m subtasks.fleet_war.forks "$d" "$sd" --worker "$w" --workers 6 >"$d/home_$w.log" 2>&1
python -u -m subtasks.fleet_war.forks "$d" "$sd" --worker "$w" --workers 4 --reverse >"$d/away_$w.log" 2>&1
# 两侧均完成后运行。中途查看排名时使用 --partial。
for m in rank_forks departures motion_audit; do
  python -u -m subtasks.fleet_war.$m "$d" >"$d/$m.log" 2>&1 || break
done
~~~

#### course3 实测记录

288 条正式分支全部通过，逐条校验 151 帧连续日期。共 255 条交战，142 条在末日仍交战。558 条移动命令全部抵达。96 个同档同方案组里有 84 个组的 3 次损耗分数不完全相同。一次日历异常剔除后从原档重跑。独立实例已关闭。

按首都区域留出，5,600 个去重后的可见样本上，预测 30 天内进入 FTL 的 Brier 分数分别为 0.0972（基础）、0.0553（位置与出口方向）、0.0509（再加运动历史）。319 次教师 FTL 转移中，提前 30 天符合已知岔路和可见位置条件的去重记录 128 条，径向位置命中 112 条，外推命中 116 条。提前 15 天径向位置命中 128/128。已知目的地在候选中且实际出发才参与方向评测，不能解释为全局预测准确率。

方案排序平均遗憾值 0.0536，保持原令 0.0710，等概率选方案 0.0981。首都方为 0.0638 对 0.0985，前沿方 12 个验证节点均选择保留原令（0.0435），未学会主动进攻。三个区域中一个区域弱于保持原令。首轮权重保存在服务器 rank.json、departures.json，方向统计在 motion.json。当前仅作离线基线，不替换在线策略。

### course4 接壤帝国原型

campaign.py 使用 2200.01.11.sav 的国家 0 和 2，仅适用于这一底图。两个首都之间保留 0–86–192–34–63 天然通道，分别控制 4 和 3 个星系。两侧各有母星星港、新造前沿船坞星港、至少一个前哨。初始库存增加 1200 合金、2000 能量和 1000 矿物，生成期间仍有正常收支。授予二级护盾、装甲、激光科技。舰队使用已有护卫舰设计，授予科技不保证自动换装。各新增两名二级指挥官，指定 aggressive 与 fleet_logistician 特质，游戏还可能生成其他特质或额外领袖。

独立实例使用 pubpy，先设置 LE_GAMEDIR、LE_OBS_SOCK、LE_ENGINE_SOCK，sd 为该实例的联合国存档目录。使用新输出目录，保留已有存档，禁止重复使用同一名称。每档从底档重置。可选邻接星系随机，三个档位只能用于课程采样，不能当作严格配对因果实验。

~~~bash
d=out/subtasks/fleet_war/course4
mkdir -p "$d"
for a in -3 0 3; do
  python -u -m subtasks.fleet_war.campaign "$d" "$sd" --advantage "$a" >"$d/setup$a.log" 2>&1 || break
done
~~~

服务器已生成 campaign_early_0、campaign_early_3、campaign_early_6，三档双方机动舰船数分别为 11/17、14/14、17/11。所有 197 个星系附恒星类型的静态修正，完整环境、动态风暴、舰船免疫等实际结算修正未接入。场景清单含双方真值，仅供验收。monthly_alloy_bonus 是每月额外注资配置，fund 可由外部驱动每月调用一次，存档单独运行不会自动注资。长期战争驱动需持久化最后发放月份、跟踪指定战争的终局并隔离双方视野。现有 learned 策略仍仅控制保持和移动。return_fleet 由引擎选择实际返航基地，须另行验证到站和恢复。
