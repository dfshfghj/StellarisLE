# Fleet War 训练交接与执行计划

更新于 2026-12-20。面向接手 StellarisLE 的实现、采集、训练和评测 agent。本文中的路径未注明时均相对于仓库根目录。**接手先做第 1、2 节和任务 A。首个里程碑是从现成均势档跑通有补给、有生产、可续跑、能判定终局的战争。**

## 0. 目标与现状

目标是在公平视野、同等资源规则和可比操作权限下，用舰队指挥策略稳定击败内建 AI。模型管理舰队、军事生产和维修，暂由固定规则管理民政、科研、外交与和平接受。优势局追求低损耗快速获胜，劣势局力争反击、保卫关键目标和争取有利和平。用户希望训练、实机模拟和数据均在 `aiphy_server`，同档复跑时不保留随机种子，已有 10 实例并行经验。

**已做到的部分包括**早期接壤帝国存档、原生 AI 对手的同档换边短分支、舰队可见运动记录、移动与保持的图模型、离线出发预测和方案排序。**待完成的部分包括**中后期生成、全动作学习策略、长战争批量闭环、内建 AI 双边可控采集、循环 PPO、联赛、自博弈、证明超过内建 AI。没有需要接续的本轮游戏进程。下文规模、网络和门槛为建议起点，按实际吞吐和误差修订，记录调整依据。

| 实验 | 远端目录（相对 `out/subtasks/fleet_war/`） | 复用方式与限制 |
|---|---|---|
| 早期图模型 | `smoke_v2.pt`、`course1/defense.pt` | 两层图消息传递 + GRU。仅移动或保持。旧防守模型曾因过于保守在实战落后，模仿准确率不能作为晋级依据 |
| 多敌国 | `course2/{nation,personality}.pt` 及对应 JSON、`fixtures/` | 60 局 × 150 天，4 国 3 种性格。敌国 3、4 性格相同。主要预测收益来自脚本夹击。旧日志缺外舰局部位置，禁止拿教师坐标补输入 |
| 同档分支 | `course3/{rank,departures,motion}.json`、`runs_150/`、`reverse_150/` | 同一银河的 3 个首都区域，6 场景 × 2 时点 × 2 视角 × 4 方案 × 3 次 = 288 条。255 条交战，558 条移动全部抵达，142 条截止仍在战斗。8 天目录只做预检 |
| 最新原型 | `course4/campaign_early_{0,3,6}.sav`、同名 JSON、`*_systems.json`、`verify.log` | 玩家 0、敌国 2，宣战已完成。编号 0/3/6 分别对应 --advantage -3/0/3，舰船 11:17、14:14、17:11。先用 3。JSON 含双方真值，仅供验收 |

完整分支实验按首都区域整体留出。5,600 个可见样本的 30 天出发预测 Brier 分数为基础 0.0972、加位置 0.0553、再加运动历史 0.0509，越低越好。提前 30 天的径向位置命中 112/128，外推 116/128，**仅统计确实跃迁、可见且目的地属于已知多出口候选的样本**。方案排序平均遗憾值 0.0536，保持原令 0.0710，均匀随机 0.0981。前沿方 12 个验证节点全选保持。标签为第 150 天双方初始舰船幸存比例之差。两个 JSON 中的回归权重都未接入在线策略，不能直接传给 --checkpoint。

## 1. 接手预检与运行约定

- 本地 Windows 工作区 `D:\dfshfghj\StellarisLE`，本地 Python 用 uv，远端用 conda 环境 pubpy。遵守根目录 AGENTS.md。禁止随意写 sleep，日志从开始就流式落盘。等待就绪以进程、引擎响应、日期、文件完整性或文件事件为依据，设超时并记录失败原因。
- 交接时本地 HEAD 为 `58f1df7`，大量代码处于工作区修改或未跟踪状态。先看 git status，保留现有改动。远端 `/tmp/aiphy452/repo` 不含 Git 元数据，不能靠 checkout 还原。部署前比较实际文件，按需 scp 变更文件并核对摘要。若换工作区，先确认未跟踪的模块、测试和 C++ 修改也已带上。
- 远端 `/tmp` 路径可能失效。保留 course1–4，另建输出根。新实验记录源码摘要、游戏与控制器版本、起始档 SHA256、随机模式、对手、策略、数据切分、命令及硬件。禁止覆盖同名存档、公共游戏库、其他任务日志或正在运行的实例。

本地 PowerShell 预检。交接时有 113 项离线检查通过，新增后按实际数量更新。

~~~powershell
git status --short
uv run --no-project python -m compileall -q subtasks/fleet_war
uv run --no-project python -u tests/fleet_war_offline_test.py *> "$env:TEMP\fleet_war_offline.log"
if ($LASTEXITCODE -ne 0) { Get-Content "$env:TEMP\fleet_war_offline.log" -Tail 50; throw "offline failure" }
Get-Content "$env:TEMP\fleet_war_offline.log" -Tail 3
ssh aiphy_server
~~~

远端 Bash 预检，后续命令沿用这些变量。重新登录需重新设置。

~~~bash
cd /tmp/aiphy452/repo || exit 1
export PATH=/opt/miniconda/envs/pubpy/bin:$PATH
export LE_GAMEDIR=/tmp/stellaris452 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
fw=out/subtasks/fleet_war
run=$(mktemp -d "$fw/course5_XXXXXXXX") || exit 1
echo "$run"
python -V
df -h /tmp
ls -lh /tmp/aiphy452/2200.01.11.sav "$fw"/course4/*.sav
sha256sum "$fw"/course4/*.sav subtasks/fleet_war/*.py >"$run/inputs.sha256"
python -u -m subtasks fleet_war --help >"$run/cli.log" 2>&1
python -u -c 'import torch,numpy; print(torch.__version__, torch.cuda.is_available())' >"$run/env.log" 2>&1
~~~

## 2. 先复现可控的单实例

### 2.1 独立实例启动

接手后建议先把启动和清理流程封装成 `subtasks/fleet_war/worker.py`（待实现）。可直接复用以下已跑过的流程。不要用 combat 的完整 run_round，它会启动另一种战斗驱动。

1. 参考 [batch_runner.py](../combat/batch_runner.py) 的 `prepare_instance`、`run_round` 中 bwrap 启动段、`obs` 和 `stop_instance`。根文件系统 `/tmp/u2404`，游戏 `/tmp/stellaris452`。用新编号 w，检查 CPU 亲和性、显示号、socket 和目录无冲突。**prepare_instance 会清空同编号的 game 和 home**，必须先确认 `/tmp/ls_ds_w{w}` 不存在。旧编号 148–158 留有数据，不要直接复用。
2. 传入 display_base、cpu_base、worker_offset、cpus_per_worker、base_save、replays。上轮 display_base=200、每实例 4 个 CPU、worker_offset 为首个编号、base_save=None、replays=True。核对返回的 env 中 `LE_RANDOMSEED=""`，父进程启动参数不含 `-loadrandomseed`。启动脚本在变量未设置时反而默认加该参数。CLI 的 --rng-mode resample 只记元数据，不能代替启动设置。
3. **替换新实例私有目录中的库**。默认 prepare_instance 优先复制 `engine_api/lible_obs.so.fix`，可能缺可见外舰运动。上轮实测库为 `/tmp/fw_motion.zEbDK0/engine_api/lible_obs.so`，SHA256 为 `0a17a1f80039c1e72dc4d7f0aa75cf8d563a18d190d1b190af5c1d926f27bb44`。若不存在或已改代码，把本地 engine_api 与 native/le_obs 同步到独立临时根，在其根执行 `bash engine_api/build.sh >build.log 2>&1`。只把新库复制到 `info["test"]/lible_obs.so`。编译脚本会重建 build 目录。
4. 将 info 中的 home、GAME_BASE、test 分别 bind 到 /root、/base_game、/game，沿用 batch_runner 的 taskset、bwrap、env 和 start_new_session。记录 PID、实例号、日志和 socket，检查 `obs(sock,"screen")` 为 ingame 且 gstate 日期稳定，再执行 `python -u runtime/headless_apply.py --fps 0`。新 shell 也要导出对应 socket。校验 GameSession.hello 和实际玩家、日期、舰队、可见外舰 pos。关停仅对自己创建的 socket 发 quitapp 并检查进程退出。
5. 初次只启 1 个实例。跑通再扩 2 个、最后按资源扩到 10 个。每实例独占存档目录、两个 socket 和输出目录。各 worker 通过完整结果文件断点续采，临时文件不能算完成。短局曾出现日期推进异常，保留异常目录，整条从原档重跑。

以下 Bash 示例供首次启动用。先设置空闲编号 w 和连续 4 个可用 CPU 的起点 cpu，确认 display、socket 不被占用。示例使用上轮库。重新编译后将库路径和预期摘要一起更新。

~~~bash
: "${w:?设置空闲实例编号}" "${cpu:?设置可用 CPU 起点}"
export LE_OBS_SOCK=le_obs_ds$w LE_ENGINE_SOCK=le_engine_ds$w
python -u - "$w" "$cpu" "$run" >"$run/launch_$w.log" 2>&1 <<'PY'
from pathlib import Path
from types import SimpleNamespace
import hashlib, os, shutil, subprocess, sys
from subtasks.combat.batch_runner import prepare_instance, ROOTFS, GAME_BASE

w, cpu = map(int, sys.argv[1:3])
run = Path(sys.argv[3])
lib = Path("/tmp/fw_motion.zEbDK0/engine_api/lible_obs.so")
if hashlib.sha256(lib.read_bytes()).hexdigest() != "0a17a1f80039c1e72dc4d7f0aa75cf8d563a18d190d1b190af5c1d926f27bb44":
    raise RuntimeError("check controller version")
if not set(range(cpu, cpu+4)) <= os.sched_getaffinity(0):
    raise ValueError("CPU range")
for path in (f"/tmp/.X{200+w}-lock", f"/tmp/.X11-unix/X{200+w}"):
    if os.path.lexists(path):
        raise FileExistsError(path)
Path(f"/tmp/ls_ds_w{w}").mkdir()  # 独占新目录，已存在则失败
args = SimpleNamespace(display_base=200, cpu_base=cpu, worker_offset=w,
                       cpus_per_worker=4, base_save=None, replays=True)
info = prepare_instance(w, args)
shutil.copy2(lib, info["test"]/"lible_obs.so")
if info["env"].get("LE_RANDOMSEED") != "":
    raise ValueError("expected resampling")
cmd = ["taskset", "-c", info["cpus"], "bwrap", "--bind", ROOTFS, "/",
       "--bind", str(info["home"]), "/root", "--bind", GAME_BASE, "/base_game",
       "--bind", str(info["test"]), "/game", "--dev", "/dev", "--proc", "/proc",
       "--dev-bind", "/dev/dri", "/dev/dri", "--unshare-user", "--uid", "0",
       "--gid", "0", "/bin/bash", "/game/run_inside.sh"]
with (run/f"game{w}.log").open("xb") as log:
    p = subprocess.Popen(cmd, env=info["env"], stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
print(p.pid, info["sock"], info["esock"], info["inst"], flush=True)
PY
cat "$run/launch_$w.log"
~~~

确认上一段成功，再检查启动状态。不要在尚未进入游戏时执行下令脚本。

~~~bash
python -u - >"$run/ready_$w.log" 2>&1 <<'PY'
import os, re, time
from subtasks.combat.batch_runner import obs
sock = os.environ["LE_OBS_SOCK"]
deadline, previous = time.monotonic()+180, None
while time.monotonic() < deadline:
    if "screen=ingame" not in (obs(sock, "screen") or ""):
        continue
    m = re.search(r"date=([0-9.]+)", obs(sock, "gstate") or "")
    if m and m[1] == previous:
        print("ready", previous)
        break
    previous = m[1] if m else None
else:
    raise TimeoutError(sock)
PY
grep -q '^ready ' "$run/ready_$w.log" || exit 1
python -u runtime/headless_apply.py --fps 0 >"$run/fps_$w.log" 2>&1
~~~

### 2.2 已启动独立实例后，直接复用均势档

下面的 w 是上一步**实际创建**的编号。该命令只验证读档和移动链路，未启用月补给或全动作。若游戏进程已从底档加载，直接把 archived save 复制到对应存档目录即可。

~~~bash
: "${w:?请先设置本实例编号}"
export LE_OBS_SOCK=le_obs_ds$w LE_ENGINE_SOCK=le_engine_ds$w
folder=save\ games/unitednationsofearth_-15512622
sd="/tmp/ls_ds_w$w/home/.local/share/Paradox Interactive/Stellaris/$folder"
test -d "$sd" || exit 1
save=campaign_early_3.sav
cp -n "$fw/course4/$save" "$sd/$save"
cmp "$fw/course4/$save" "$sd/$save" || exit 1
rc=0
python -u -m subtasks fleet_war --player-country 0 --enemy-country 2 \
  --load-save "$folder/$save" --no-declare-war --policy defend \
  --decision-days 1 --max-days 30 --rng-mode resample \
  --out-dir "$run/smoke" >"$run/smoke.log" 2>&1 || rc=$?
echo "exit=$rc"
tail -n 8 "$run/smoke.log"
cat "$run/smoke/result.json"
~~~

`run.py` 胜利返回 0，其他正常结果也可能返回 1。读 result.json 的 status、end_reason、verdict 和目标战争记录，不能只看退出码。--load-save 用游戏内相对路径，勿重复宣战、发资源或创建舰队。读档后核对玩家，当前 run.py 会在加载前读取玩家编号。--target-war-id 0 在 CLI 中表示自动绑定双方，真实 war_id 也可能恰为 0，勿用真假判断丢掉它。载入现有档时检查 BranchState.restore 是否采纳新指定目标和目标星系。

## 3. 实施任务与验收

下列新文件名为建议。A 和 B 先冻结日志和动作格式，C 可同时开发。D 依赖 A/B/C，E 可先用 course3 验证，F 依赖 D/E，G 在 F 能稳定执行后开始。多人并行时指定一人合并 run.py、tracking.py 和公共数据结构，其他人先用离线样例开发。

### A. 长战争驱动、资源与终局（第一优先）

**入口** [campaign.py](campaign.py)、[run.py](run.py)、[branching.py](branching.py)、[war_tracker.py](war_tracker.py)、[control.py](control.py)、[harness.py](../common/harness.py)。建议新增 campaign_runner.py，复用已有跟踪器和命令回执。

1. 读取 course4 场景清单，按哈希锁定存档。首帧均势档应为 day 792032、0 国和 2 国、双方各 14 艘机动舰船，边界 192–34。保存所有初始舰船 ID、订单、参战方和目标 war_id。丢失目标战争、保存失败、意外换国都要显式报错。
2. 每日观察、核对前一日命令和战争终局，策略可按事件或每隔数日下令。用开战、发现敌舰、进入或脱离战斗、抵达、订单失败、维修完成、可增援等触发。记录实际日期差。日期停住时按引擎状态处理弹窗并有界重试，跨过需观测的日期就隔离该轨迹。
3. 从 JSON 读取 monthly_alloy_bonus，键转换为整数。每个游戏月首次跨界向双方各注入一次资源，复用 campaign.fund。游戏每月 30 天，先用 gstate 核对月界。记录发放前后库存、自然收支、开支和未确认操作，达到上限时记录实际到账。将每国上次发放月、待确认标志写进分支状态，跨月读档不重复发放。已有存档只含初始库存，单独运行不会自动发放。均势 50/50，劣势 20/80，优势 80/20，均为每月额外合金。
4. 先实现双方一致的和平处理与战争目标规则。现档用羞辱战争，扩展到占领目标时需单独记录宣称、目标控制、占领与和约。确认真人侧不会因没人回应和平事件无限拖延。禁止用控制台强制胜利制造训练标签。
5. 使用 tracked_wars、war_terminals 与绑定战争的结束事件，实测胜、负、维持现状、旁战先结束、战争对象被回收、读档续局。保留原始结局及双方视角，不能把失联、超时、维持现状一律记负。当前 AI 锁验证不足，run.py 仍写 no_engine_ai_lock_probe。核实玩家侧是否有原生 AI 覆盖命令，双边控制未验收前不得把 hold 回合称为 AI 对 AI。
6. 分级跑 30 天、跨 3 次月界、720 天和至少一次真实终局。长局可按 360 天存检查点、初始安全上限 3600 天，按真实终局比例延长或续跑。上限是截断，末帧可用才 bootstrap。交付每局 result.json、命令执行率、补贴账本、终局证据、模拟天/秒和异常率。

**验收** 从月界前一日和战斗中各存档一次，续跑与连续运行使用一致的资金和控制规则；同档换边不重复初始化；目标战争真实结束能正确归因。未能结束时先定位和平处理、事件窗口、战争绑定或战局僵持，不要直接放大采集。

### B. 统一舰队动作和合法掩码

**入口** [command.py](command.py)、[coordination.py](coordination.py)、[navigation.py](navigation.py)、[losses.py](losses.py)、[tracking.py](tracking.py)、[policy.py](policy.py)、[引擎动作目录](../../engine_api/actions/)。当前 learned 只会选择保持或移动。建议新增 action_space.py 和 executor.py，让规则、录制和模型共用一套候选、校验、回执和冷却逻辑。

| 行为 | 接口及必须检查的事项 |
|---|---|
| 保留、调动、跟随、改令 | 保留原令不发命令。move_fleet、follow_fleet、cancel_fleet_orders。只追当前可见目标，检查路径、FTL、战斗锁、重复目标、是否允许打断。可取消返航能用 queue=0 替换 |
| 拆分、转移、合并 | split_fleet、move_ships_to_fleet、merge_fleets。按 ship_id 追踪新旧舰队及领袖，检查容量、同地、可用舰船。把单个 pending_split 改为按决策和舰队保存，不能把换编当战损 |
| 回港与维修 | return_fleet 输入 country_id、fleet_ids 数组、queue。如 [(0,cid),(3,[fid]),(0,0)]。引擎选港。若要指定基地，另测 move_fleet 到站和自动修复。分别核实抵达、实际船体/装甲恢复与离港，不能只看战力变化 |
| 补员与造船 | reinforce_fleet 用国家和舰队 ID，先验证模板。build_ship 参数见下。检查归属、船坞、设计、预算、队列、完工日期、会合和合编。补员消耗与无成本维修分开记账 |
| 升级、跃迁、脱离 | upgrade_fleet、fleet_jump_drive、fleet_emergency_ftl、use_bypass。区分常规超空间与主动跳跃。装备、射程、冷却、可达性、战斗天数、惩罚可用时才开放；未知条件显式标记。实测成功及被拒两条路径 |
| 领袖 | assign_leader 的舰队 assignment_type=2。检查实际 target_id、级别、特质和换任冷却。初期允许固定分配，之后再开放调整 |

已实测的造船调用形状，设计和基地 ID 必须从当前局取得。starbase_id 与基地舰队 fleet_id 不通用。

~~~python
params = [(0, cid), (0, design_id), (1, starbase_id), (1, system_id),
          (0, count), (1, -1)]
receipt = sess.ec.execute_by_name("build_ship", params)
~~~

第一个实测前沿船坞造出 1 艘护卫舰，驻防从 6 艘增至 7 艘。回港只验证到队列与执行中订单。现有 _extract_fleet_id 默认第二参数是舰队，造船和领袖命令会误记设计或领袖 ID，多舰队命令也需另行建模。按动作类型记录受影响对象，分清 posted、accepted、开始执行、实际完成、被覆盖、被拒和超时。

**验收** 每个开放动作有离线合法/非法样例和实机后置条件。失联敌军不出现在追击候选，拆合后舰船守恒，建造要有真实扣款和新增舰船，返航要能看到修复证据。未验收的动作先屏蔽并报告原因。

### C. 场景、地图、科技和环境

1. 用下列命令在新实例、全新输出目录复现现有三档。脚本只支持指定 2200 底图，第二次同名生成会拒绝。中后期不要直接扩大护卫舰数量。

~~~bash
mkdir -p "$run/early"
for a in -3 0 3; do
  python -u -m subtasks.fleet_war.campaign "$run/early" "$sd" --advantage "$a" \
    >"$run/early/setup_$a.log" 2>&1 || break
done
~~~

2. 把国家编号、首都选择、扩张、兵力和科技从 campaign.setup 抽成配置。读取图后选择双方首都和连通的领土集合，保留天然航道，先建基地确认控制权再宣战和部署。敌舰放在无归属且无返航路径的星系可能被原生 AI 置为 MIA。验证多通道、咽喉、绕后、援军到达时间差及后方船坞。清单记录实际星系、星港模块、领袖和舰队，不信任控制台命令返回值。
3. course4 原型额外发放 1200 合金、2000 能量、1000 矿物，额外授予 tech_shields_2、tech_ship_armor_2、tech_lasers_2。每方新增两名二级 commander，带 aggressive 和 fleet_logistician，游戏还会生成其他特质、领袖。按实际分配统计。先解锁对应科技再建高级基地，例如星垒需要 tech_starbase_3。授予科技后检查实际舰船设计、组件和跃迁引擎，旧设计不自动代表新科技。
4. 建议分层采样如下。先在每个时期各打通 1 个均势场景再铺开。规模受海军容量、指挥上限、维护费和吞吐约束，记录最终实际编组。

| 时期 | 每方星系 / 机动舰队 / 舰船 | 军事生产与技术 |
|---|---|---|
| 前期 | 4–10 / 2–4 / 10–40 | 1–2 个船坞星系，护卫舰、驱逐舰，前哨和星港 |
| 中期 | 12–25 / 4–8 / 40–150 | 2–4 个船坞星系，巡洋舰与混编，强化星垒 |
| 后期 | 25–50 / 6–15 / 150–500 | 4–8 个船坞星系，战列舰、特殊通道、部分场景可跃迁 |

5. 独立控制开局有效战力比、经济增量、基地优势和科技优势。第一批可用 0.65、1、1.55 三档战力比。固定同一地图、布局和对手后只改变一个变量，再做混合优势。现有三个原型随机邻星不同，无法当作严格配对。训练、验证、测试按独立银河种子预切分，至少有未见的整张地图用于验收。
6. 每局保存静态星图与逐日动态环境变化。当前 campaign.environment 从 common/star_classes/00_star_classes.txt 读类型修正，197 个星系中 12 个有静态修正。effective_modifiers 仍为空。补星系事件、风暴、基地光环、舰船免疫与实际生效修正。参考 [battlefield.py](battlefield.py) 的 unknown 语义，严禁将静态效果再叠加到已修正数值。用同配置舰队的成对实验核实护盾、速度、脱离和 ETA。

**验收** 生成后读档逐项检查帝国连通性、接壤、可交战、资源、实际科技、舰队编成、领袖绑定和造船能力。owner_bases 需在所属国视角运行，玩家视野中的敌后基地可能返回空。全图清单不得直送策略。

### D. 数据采集与同档分支

1. 先做 3 档 × 双方换边 × 3 次的 18 局长战预检。对手池含原生 AI、规则策略、冻结旧模型。若做纯内建 AI 对战，先验证双方确实自主发令、可被独立观察；切观察者或托管后确认外交与战争仍正常。全局 ai 开关可能同时关闭两边，切勿照搬 course2 的脚本进攻设置。将敌国性格从存档解析，按性格、地图和时期报告覆盖。不要用国家编号代替策略类型。
2. 独立记录策略流、教师流和评估流。每条轨迹带 map_seed、family_id、parent_save_sha256、branch_id、repeat、side、war_id、版本与配置。每个决策记录当日可见图、候选和掩码、选择顺序、参数、行为策略 log_prob、旧价值、回执、执行状态、奖励分项、下一决策日期、terminated、truncated、失效原因。逐日观察保留轨迹、领袖、库存、队列和星系控制。先用已有 JSONL 链路验收，放大后可用 common/leb 的显式 schema，做逐字段往返测试。记录磁盘吞吐，course3 约 2.7 GB。
3. 从自然战局抽取岔路、集结、兵力接近、基地攻防、战后退修、船坞选择、跃迁时机等节点。存引擎档和同日 BranchState，补齐预算、最后补贴月、生产队列、待解析拆合操作、可见历史和循环状态。不要把分支后才得到的信息写进父状态。重载核对玩家、日期、目标战争、军舰身份、位置、原令、库存和可见摘要。换边前重建该视角自己的记忆。
4. 参考 [fronts.py](fronts.py) 和 [forks.py](forks.py)。每节点选 3–5 个可执行的联合方案，含不改令。只改变首个方案，后续控制器、预算和决策频率一致。每方案无保种读档至少 3 次，记录每次结果；接近时增加复跑或保留软标签。避免选择方案与某个 worker 永久绑定。150 天只作短期窗口，维修、造船、会合要延长到事件结束，另抽样追踪至战争终局。**现有 forks.rollout 把提前结束战争当异常，扩展时改为保存真实终局**。
5. 每轮先检查 1 个节点的全部方案，核对随机差异、完整性和执行率，再扩并行。先按银河和存档族分组后切分，换边、复跑、相邻窗口、同一战争的分支禁止跨集合。评估按父战局聚类。教师缺失和 MIA 不等于死亡，订单接受不等于到达，缺少后续观测不等于停留。

**验收** 分支组初始可见输入一致、摘要可追溯、每条命令能核对后果、同一名义方案有足够复跑。提交拒单、重发、失联、交战、未完成战斗、异常断流、战争终局和各场景覆盖报告。

### E. 敌情、战斗评估和分支价值学习

- **出发与方向**。复用 [departures.py](departures.py)、[motion_audit.py](motion_audit.py)。每舰队用 owner_id 与 fleet_id 关联，编码近 30 天可见星系序列、局部坐标、速度、5/10 天径向变化、最后接触年龄、战斗、兵力与已知出口朝向。跨星系、失联、缺帧、身份变化时重置局部速度，静止在出口不应被忽略。可用 get_system 的已知星系坐标，禁止读敌方订单。先预测是否在 10/30/60 天出发，再输出下一跳分布、预计抵达时间和目标兵力。分别报告 Brier、NLL、校准、方向 Top-1、ETA 误差、样本分母和覆盖。比较静止、几何外推、现有逻辑回归和历史模型。
- **战斗预测**。先核对 [combat](../combat/) 的 checkpoint、特征版本及训练分布。给定预计会合时间、星系环境、双方舰船和基地，评估胜率、剩余战力、损失与置信度。训练时真值可作标签，推理只用己方及估计敌情。基地、增援、修正或舰种超出训练支持时要显式标未知，不能把代理输出当真实收益。
- **联合方案评分**。从 [rank_forks.py](rank_forks.py) 的线性基线开始，扩展为共享舰队 GRU、星系图消息传递、舰队与星系注意力、全局记忆和候选动作编码。预测各时间尺度的舰船不可逆损失、目标控制、可用战力、维修时间、增援成本与战争结果。对同一节点的方案做成对排序或回报分布拟合，按复跑方差降低不确定标签权重。内建 AI 数据用于预测与探索起点，不把它的命令直接当最优解。
- **评测**。比较保持、简单集中推进、规则防守和均匀随机。遗憾值为同节点最佳方案平均回报减模型所选方案平均回报。分攻防、时期、优劣势报告，检查是否全部保持。先验证留出存档族收益，再让模型实机执行一小批未见局。离线提升不自动替换在线基线。

复现 course3 时，三个程序都会写输入目录。可在新目录通过符号链接复用只读输入，避免覆盖原报告。专用脚本依赖原始文件命名和四方案结构，扩展新数据时需适配。

~~~bash
r="$run/repro3"
mkdir "$r" || exit 1
src=$(realpath "$fw/course3")
for item in "$src"/front_*.json "$src"/front_*.sav "$src"/runs_150 "$src"/reverse_150; do
  ln -s "$item" "$r/"
done
for m in rank_forks departures motion_audit; do
  python -u -m "subtasks.fleet_war.$m" "$r" >"$r/$m.log" 2>&1 || break
done
~~~

### F. 循环 PPO 与真实战争训练

1. 在 [learning.py](learning.py) 旁独立实现新策略和 learner，保留旧 checkpoint 加载方式。推荐先用共享实体编码器 + 航道 GNN + GRU。监督预热出发、方向和价值头，规则示范只用于初期动作可用性。按场景逐步开放调动、合拆、维修、造船、特殊移动。
2. 自回归采样任务类型、舰队或船坞、目标、数量和结束下令。每步刷新合法掩码、已分配舰队、资源和队列占用，记录各条件概率。区分保持与结束本轮。更新时重放同一掩码和选择次序，合计联合 log_prob。先做短 rollout，确认回放旧策略概率一致、无非法采样、无 NaN、可从 checkpoint 恢复。
3. 终局用目标战争的真实结果和和约，建议胜平负 +1/0/−1。按战争目标设计有界势函数，包含关键星系实际控制、战备与不可逆战损。按天折扣，间隔 Δ 天时用 γ^Δ，塑形项为 γ^Δ Φ(next) − Φ(now)，终局势清零。期间奖励逐日折扣累积。造船不能反复刷奖励，维修不算新船，失联不计消灭。优势局看达成目标用时及代价，劣势局看守住目标、逆转及和约质量，避免按存活天数无限发奖。时间截断和真正终局分别处理。
4. 建议小批先验证一次更新，再用每批 2048 个有效决策、16 天记忆预热、32 个决策反传、学习率 3e-4、clip 0.2、每批 4 轮起步。按真实战局跨度选折扣，检查终局信号能传到前期。PPO 只用当前行为版本在线轨迹；历史对局和同档分支走辅助监督。记录熵、KL、裁剪率、价值误差、动作分布、拒单率、吞吐与模型版本。
5. 模型、优化器、归一化统计、特征和动作版本、对手池、随机状态与配置一起保存。评估进程固定权重。先做固定补给，再测自主造船。检查早期守株待兔、全军自杀、反复拆合、来回改令、耗尽预算和故意拖延。

### G. 对手联赛、晋级与交付

先对原生 AI 和规则池打通，再加入历史快照、当前策略自博弈和专攻主策略弱点的对手。参考 [AlphaStar 论文](https://doi.org/10.1038/s41586-019-1724-z) 的实体建模、自回归和联赛思路。仅在异步策略滞后确有问题时评估 V-trace。

固定独立测试池，同档换边、多次复跑、预算与情报规则对齐。报告总局数、真实胜平负、维持现状、超时、异常、胜利耗时、目标控制、净战损、造船支出、未归队时间。按地图或母档聚类计算配对收益差和置信区间。若胜率只算已结束对局，同时列全局分母。只有未见地图上的实际对战稳定优于内建 AI，且结果不靠更高补贴、全知或超时筛选，才能宣称超过它。

每阶段交付代码与测试、精确启动命令、服务器相对路径、运行清单、指标分母、失败例子、尚未验证的边界和下一步。长任务记录 PID、socket、日志位置、成功标志与续跑方式。旧权重可回退，新模型先作为 challenger，禁止无评测覆盖基线。

## 4. 查阅顺序

- [README.md](README.md) 保存历史命令和实验。[TRAINING.md](TRAINING.md) 说明原始架构。[GAPS.md](GAPS.md) 记录接口审计。旧文档有阶段性描述，实际支持以当前代码、--help 和实机后置条件为准。
- [离线回归](../../tests/fleet_war_offline_test.py)、[Engine API](../../docs/engine-api.md)、[终局与战争跟踪](../../docs/report-51-fleet-war-p1-and-true-war-result.md)。
- 接手第一份报告应说明均势档能否跨月正确补贴、至少一个生产与维修闭环能否核账、战争结束后能否拿到可信的终局。任何一项失败都应先记录具体证据并修复，再扩大训练。
