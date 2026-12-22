# Fleet War 训练接口与采集待办

状态更新（2026-12-20）：P0/P1 全部条目已落地到代码并通过离线回归（`tests/fleet_war_offline_test.py`，93 项通过）；每条下面列出实现位置和仍需实机确认的边界。此清单不改变正在运行的采集任务。

## P0 数据可信（已实现）

| 编号 | 实现 | 边界 / 验收 |
|---|---|---|
| R01 视野隔离 | `visibility.py`：策略只读己方观测的 `foreign_fleets`，并按已知星系与 `intel_level` 二次过滤；`ContactMemory` 保存过期接触但只作记忆、不可作为目标；`teacher.jsonl` 单独记录敌国真值，策略入参不含敌国观测。`policy.py` 候选与下令只使用当前可见敌舰队。 | 离线已验证：隐蔽敌军真值换位不改变策略输入或候选；隐形目标 ID 不进入命令；过期记忆仅保留 `ttl_days` 且不可追击。控制器侧仍沿用原生 intel + 隐身/隐藏过滤；新增可见外舰局部坐标及连续日位移，独立实例验证 90 天。仍缺出口局部坐标校准、可追击性与运动特征入模。新库尚未替换公共实例。 |
| R02 战争跟踪 | `war_tracker.py::WarTracker` 绑定 `(player, enemy)` 参战双方或显式 `target_war_id`；多场战争中旁战结束不影响目标战；终局事件缓存包含日期、双方、战争目标、结果与结束码。C++ `controller.cpp` 新增 `CWar::OnEnd` hook（第 13 个 hook）、`CWarGoal` 读取、`tracked_wars[].terminal` 与顶层 `war_terminals`。`run.py` 结束条件只认绑定战争。 | 离线已验证：两场战争中旁战和平不结束目标战；跨帧回收用 terminal 缓存判定；无结果记 `unknown`。C++ 已编译；新增 hook/字段待下一次独立游戏实例启动做实机验证。 |
| R03 训练日志 | `tracking.py::DecisionJournal` 流式写 `daily_observations.jsonl`（可见己方/敌方、已知星系、情报计数、当前订单、位置轨迹、舰船 ID）、`teacher.jsonl`、`decisions.jsonl`（decision_id、候选、拒绝原因、空动作、结构化参数）、`order_results.jsonl`（posted 与 accepted 分离、错误码/消息）、`feedback.jsonl`（次日舰队/系统/订单/战力变化）；支持 `reconstruct(decision_id)`。 | 离线已验证：参数结构化、posted≠accepted、候选/拒绝、次日反馈关联、空动作标记均可按 decision ID 重建。 |
| R04 航行与命令 | C++ `ObsFleet.orders` 输出己方舰队执行链与队列（type/vtable/type_id/ref_id/aux/executing）、`order_count`、`jump_ready`、`can_cancel_orders`；`navigation.py::OrderTracker` 追踪在途/在 FTL/改道/拒单/FTL 抑制、出发日、按键历史估计 ETA 与置信度、路径可达性与可取消标志。 | 离线已验证：同类型不同观测耗时分别计入历史；拒单、改道、FTL 抑制、正常在途可区分。订单偏移来自反编译，尚待实机观测验证；ETA 当前只给 `unknown/low/observed`，未接入引擎预测到达日。 |
| R05 战略目标 | `objectives.py` 区分主权 `owner_id`、有效控制 `controller_id/occupied`（缺省时以己方驻守事件推断）、争夺、占领未割让、据点失能与剧本指定目标；`ObjectiveTracker` 保留不可见系统的上次状态，不把失去可见性记作失守。 | 离线已验证：占领但未割让计分且 `ceded=false`；失去可见性不产生失守事件；观测到敌方重占才算失守；无敌方舰队但无己方驻守不算占领。当前控制者字段需 payload 提供，控制器暂用 starbase/fleet 映射近似控制权，主权/控制的完全分离仍待控制器补齐。 |
| E01 存档分支 | `branching.py`：`--init-save` 在 setup/宣战之后、首次决策之前存档；`--load-save` + `--resume-state` 载入分支、恢复战争跟踪/视野记忆/订单/目标/损失/控制状态；`revalidate_wars` 通过观测重校验 war_id；`load_branch` 校验到达日且记录 `days_advanced_after_load=0`；`visible_state_diff` 列出恢复后的可见差异；`rng_mode=save_state/resample` 区分可复现续跑与不保留战斗随机种子的多次采样；`--branch-save` 可在结束时存分支。 | 离线已验证：载入后不推进日、日期不匹配拒绝、状态往返恢复、可见差异列表、两种 RNG 标记隔离。`savegame` 为异步写盘，外部程序需待 `.sav` 落盘后再传 `--load-save`。 |

## P1 战场与指挥（已实现）

| 编号 | 实现 | 边界 / 验收 |
|---|---|---|
| R06 战场修正 | `battlefield.py` 只从显式 `environment` 字段读取护盾/航速/射程/平台/空间站/维修/跃迁惩罚，缺失项标记 `None`；明确记录 `star_class_used_for_modifiers=false`；支持同编成不同环境对比与已知平台修正计算。 | 离线已验证：同 `star_class` 不同环境能区分修正；缺环境时全部缺失且不套用星体类别；已知空间站修正生效。控制器尚未输出真实星系环境修正，后续需补观测字段。 |
| R07 交通图 | `navigation.py::TrafficGraph` 只使用已知星系（`known_systems`/`intel_level>0`）建图，未知节点不可用；支持封锁边、抑制星系、入口/出口列表、最短路/跳数/可达性/死路；虫洞/星门/特殊通道默认禁用，不把敌国路径当真值。 | 离线已验证：未知系统阻断、封锁边绕路或不可达、特殊通道默认关闭、出口与死路识别。尚无引擎无命令寻路预检接口，当前用己方已知图预检。 |
| R08 战损与情报 | `losses.py::FleetLossTracker` 记录接敌/战斗结束、增援、紧急 FTL/MIA、消失与重现、舰船转移、分合舰映射、维修；敌舰队失联仅记 `unknown_loss`；己方舰船无确认只记 `unknown`，有显式确认才记 `permanent_loss`。 | 离线已验证：战斗消失记 MIA 而非死亡、重现记录、敌情不明不记击毁、显式确认才永久损失、舰船转移映射、维修事件（需 payload 提供 health）。控制器尚未输出 health/confirmed_lost_ship_ids，当前为可选字段接入。 |
| A01 路径与协同 | `coordination.py`：`plan_move` 支持队列追加/覆盖、逐跳路径检查、已到达/在 FTL/已有同目标订单不重复下令；`plan_follow` 对不可见目标返回 `hold`，失联不追击；`rendezvous_schedule` 按跳数分批出发、已到/已有订单不重列。`policy.py` 对已有移动/追击订单幂等跳过。 | 离线已验证：长航跳驱动、重复订单去重、不可见目标 hold、三队集结分批与不重复清单、未知路径不发单。`fly_fleet_to_coordinates`/`cancel_fleet_orders` 未接入策略，仅保留现有 API。 |
| A02 补给与机动 | `coordination.py::SupplyPlanner` 分别计算最近维修基地与船坞补员（成本、容量、是否可支付），首版不补造舰船；`RetryState` 按拒绝原因设置冷却，冷却后可重试；`policy.py` 的跃迁/隐身拒绝改为冷却重试（跃迁 10 天、隐身 5 天）而非整局禁用。 | 离线已验证：维修/补员分开核算、冷却内禁止冷却后允许、成功清除拦截、跃迁/隐身冷却后重试。维修完成与可用船坞数量仍需控制器/观测补齐，当前由调用方传入基地信息。 |
| A03 编队和地面目标 | `coordination.py`：`reconcile_split` 通过下一次观测找新舰队 ID；`reconcile_merge` 处理旧 ID 映射与部分失败；`ground_task_options` 无地面控制器时不给 `land_armies`，仅短期不依赖登陆任务；`run.py` 记录 split 回执、新舰队来源与控制归属。 | 离线已验证：split 新 ID 确认、merge 完整/部分失败、无地面控制器排除登陆、不把击败守军当占领。策略尚未自动发起 merge/登陆，helper 与回执链路已就绪。 |
| E02 双方控制 | `control.py::ControllerRegistry` 约束每支舰队仅一个控制器，冲突记 violation；`check_native_overwrite` 检出原生 AI 同日覆盖我方命令；`configure_lock`/`mark_lock_failed` 将未验证 AI 锁记入 `lock_failed` 样本；双方新增舰船来源写入 `ship_sources`。 | 离线已验证：多控制器冲突、原生覆盖检出、未验证锁标记、双方舰船来源记录。当前控制器没有可靠的原生 AI 锁探测，`run.py` 实测都标 `lock_failed` 并单列；后续接入真实锁定探针后再放开。 |

## 运行入口

- [runner](run.py)、[策略](policy.py)、[配置](config.py)、[公共会话](../common/harness.py)、[离线测试](../../tests/fleet_war_offline_test.py)
- 新增模块：`visibility.py`、`war_tracker.py`、`tracking.py`、`navigation.py`、`objectives.py`、`battlefield.py`、`losses.py`、`coordination.py`、`control.py`、`branching.py`
- [观测序列化与情报过滤](../../engine_api/core/controller.cpp)、[舰队命令](../../engine_api/actions/fleet_actions.cpp)、[客户端](../../rl/engine_client.py)
- [舰战接口审计](../../docs/report-49-fleet-war-subtask-audit.md)、[真实战争结果](../../docs/report-51-fleet-war-p1-and-true-war-result.md)、[训练方案](TRAINING.md)

运行示例：

```bash
python -m subtasks fleet_war --enemy-country 7 --max-days 720 \
  --init-save fw_init --branch-save fw_end --target-war-id 0
# 之后从分支继续（不重复 setup / 不额外推日子）：
python -m subtasks fleet_war --enemy-country 7 --max-days 720 \
  --load-save "save games/.../fw_init.sav" \
  --resume-state runs/<run>/branch_state.json --rng-mode save_state
```

输出文件：`run.json`、`result.json`、`samples.jsonl`、`actions.jsonl`、`orders.jsonl`、`objectives.jsonl`、`losses.jsonl`、`formation.jsonl`、`daily_observations.jsonl`、`teacher.jsonl`、`decisions.jsonl`、`order_results.jsonl`、`feedback.jsonl`、`branch.json`、`branch_state.json`、`branch_saves.jsonl`。