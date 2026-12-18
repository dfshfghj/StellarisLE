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

基线策略（`policy.py`）的用法：必败战斗（战力 < 0.55× 当面敌军）走 `fleet_emergency_ftl`；撤退时先 `fleet_set_cloaking(1)` 再移动，接战前解隐；航道 ≥3 跳且有跃迁引擎时优先 `fleet_jump_drive`。引擎拒绝会记进 `_JUMP_FAILS`/`_CLOAK_FAILS`：跃迁连拒 2 次、隐身拒 1 次后该舰队本轮不再尝试，改回航道移动，避免每轮空转。

## 观测

`Observation v3` 的舰队子集，另外用到这些新字段：

- `fleets[].ships[]`：己方舰队的船级清单（`ship_id`、`design_id`），`split_fleet` 的选船依据；
- `fleets[].pos{x,y,z,origin}`：星系内坐标（`fleet+0x580`，固定点/1e5），给 `fly_fleet_to_coordinates` 做闭环；
- `fleets[].in_ftl` / `cloaked` / `has_jump_drive` / `jump_range`：FTL 中、隐身中、有无跃迁引擎与射程（只对己方舰队输出）；
- `war`：`{"at_war","count","wars":[{"war_id","side","started_year","ended","outcome","outcome_for_us","our_exhaustion","opponents":[...]}]}`，`at_war` = 存在我们参与且未结束的战争；
- `tracked_wars`（顶层）：请求里带 `war_ids` 时按 id 回放 `{war_id,present,ended,attacker_won,defender_won,started_year,attackers[],defenders[]}`。

敌方舰队只给聚合信息（power / ship_count / system_id / in_combat），遵守原生 AI 的可见性模型（`intel>0` 且未被隐身过滤）。

## 输出

每次运行一个 run 目录（默认 `runs/fleet_war_<ts>`）：

- `run.json`：配置、双方 id、开局基线兵力
- `samples.jsonl`：逐采样的双方舰队明细、`war`、`tracked_wars`、`power_ratio`、`exhaustion_delta`
- `actions.jsonl`：每条命令的参数、引擎回执（status / error_code / message）
- `result.json`：`end_reason`、`verdict`、`war_result`、`tracked_wars`、`lost_contact_war_ids`、天数、终局兵力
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

- 离线验证已做（`tests/fleet_war_offline_test.py`：胜负判定 + 跃迁/紧急 FTL/隐身用法）；引擎侧 C++ 已用本机 `g++` 编译通过（21/22 TU，`server.cpp` 仅因 Windows 缺 `sys/socket.h`），**但仍未实机跑过**
- 残余风险：战争结束到对象回收之间只有一帧量级的窗口，`decision_days=1` 也可能漏读；彻底解决要 DLL 侧逐帧抓 `+0x138` 并缓存（idler 钩子），当前用 id 回放 + `lost_contact_war_ids` 如实标记
- P1：敌方经济锁定（否则胜负混入对手造船能力）
- P2：星图回放渲染、更多基线策略（集中兵力 / 分兵包抄 / 袭扰后方）