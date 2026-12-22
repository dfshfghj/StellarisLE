#!/usr/bin/env python3
"""Multi-process batch runner for the combat training dataset.

Run on the aiphy host (where /tmp/aiphy452, /tmp/u2404, /tmp/stellaris452 exist):

    /opt/miniconda/envs/pubpy/bin/python \
        /tmp/aiphy452/repo/subtasks/combat/batch_runner.py \
        --total-rounds 100 --workers 4

Each round launches an isolated headless Stellaris bwrap instance with its own
save/home, sockets, Xvfb display and CPU set, runs ``python -m subtasks combat``
with random blank-template designs (20 arenas, ~200 naval capacity each side,
no reinforcements), saves the setup fixture (.json + .sav), then shuts the
instance down and records the result.  Workers process rounds in parallel;
each worker waits for its round to finish before taking the next pending round.
Progress is written to ``batch_state.json`` and the runner resumes safely.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# The runner is launched by path (`python subtasks/combat/batch_runner.py`), so make the repo
# root importable for the shared modules (subtasks.common.leb).
_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

BASE = "/tmp/aiphy452"
ROOTFS = "/tmp/u2404"
GAME_BASE = "/tmp/stellaris452"
REPO = BASE + "/repo"
PY = "/opt/miniconda/envs/pubpy/bin/python"
SAVE_FOLDER = "unitednationsofearth_-15512622"
BASE_SAVE = BASE + "/2200.01.11.sav"


def obs(sock, cmd, timeout=2.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(b"\0" + sock.encode())
        s.sendall((cmd + "\n").encode())
        out = b""
        while True:
            try:
                b = s.recv(8192)
            except socket.timeout:
                break
            if not b:
                break
            out += b
            if len(b) < 8192:
                break
        return out.decode(errors="replace").strip()
    except OSError:
        return ""
    finally:
        s.close()


class BatchLogger:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(path, "a", encoding="utf-8", buffering=1)

    def log(self, msg: str):
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
        with self.lock:
            print(line, flush=True)
            try:
                self.fh.write(line + "\n")
                self.fh.flush()
            except Exception:
                pass

    def close(self):
        try:
            self.fh.close()
        except Exception:
            pass


# live game process per worker: kept across rounds so a new round only reloads the base
# save (engine API loadsave) instead of paying the full cold start again
_LIVE: dict[int, dict] = {}


def reload_base_save(info, logger, tag, wait_ms=120000):
    """Load the base 2200 save into the still-running worker instance."""
    from rl.engine_client import EngineClient
    path = f"save games/{SAVE_FOLDER}/2200.01.11.sav"
    ec = EngineClient(name=info["esock"], timeout=180.0)
    try:
        t0 = time.time()
        res = ec.loadsave(path, wait_ms=wait_ms)
        logger.log(f"{tag} loadsave {path} took {time.time() - t0:.1f}s -> {res}")
        return res
    finally:
        try:
            ec.close()
        except Exception:
            pass


def prepare_instance(worker: int, args):
    inst = Path(f"/tmp/ls_ds_w{worker}")
    test = inst / "game"
    home = inst / "home"
    for p in (test, home):
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
    udir = home / ".local/share/Paradox Interactive/Stellaris"
    (udir / "save games" / SAVE_FOLDER).mkdir(parents=True, exist_ok=True)
    (udir / "logs").mkdir(parents=True, exist_ok=True)
    test.mkdir(parents=True, exist_ok=True)
    excluded = {"lible_obs.so", "run_inside.sh", "obs.log", "game.pid", "game.rc",
                "console_history.txt"}
    gb = Path(GAME_BASE)
    for f in gb.iterdir():
        if f.name in excluded:
            continue
        try:
            os.symlink("/base_game/" + f.name, test / f.name)
        except FileExistsError:
            pass
    lib_src = Path(REPO) / "engine_api/lible_obs.so.fix"
    if not lib_src.exists():
        lib_src = Path(REPO) / "engine_api/lible_obs.so.save"
    if not lib_src.exists():
        lib_src = Path(GAME_BASE) / "lible_obs.so"
    shutil.copy2(lib_src, test / "lible_obs.so")
    display = int(args.display_base) + worker
    first = args.cpu_base + (worker - args.worker_offset) * args.cpus_per_worker
    cpus = f"{first}-{first + args.cpus_per_worker - 1}"
    script = (gb / "run_inside.sh").read_text(encoding="utf-8")
    script = script.replace("LE_OBS_SOCK=le_obs ", "LE_OBS_SOCK=${LE_OBS_SOCK:-le_obs} ")
    script = script.replace("DISPLAY=:97", f"DISPLAY=:{display}")
    script = script.replace("/tmp/.X97-lock /tmp/.X11-unix/X97",
                            f"/tmp/.X{display}-lock /tmp/.X11-unix/X{display}")
    script = script.replace("Xvfb :97", f"Xvfb :{display}")
    script = script.replace("/tmp/xvfb97.log", f"/tmp/xvfb{display}.log")
    script = script.replace("taskset -c 0-7", f"taskset -c {cpus}")
    run_inside = test / "run_inside.sh"
    run_inside.write_text(script, encoding="utf-8")
    run_inside.chmod(0o755)
    root_ud = Path(ROOTFS) / "root/.local/share/Paradox Interactive/Stellaris"
    settings = root_ud / "settings.txt"
    if settings.exists():
        shutil.copy2(settings, udir / "settings.txt")
    acc = root_ud / "account"
    if acc.exists():
        shutil.copytree(acc, udir / "account", dirs_exist_ok=True)
    shutil.copy2(args.base_save or BASE_SAVE,
                 udir / "save games" / SAVE_FOLDER / "2200.01.11.sav")
    (udir / "continue_game.json").write_text(
        '{\n\t"title":\t"save games/' + SAVE_FOLDER + '/2200.01.11",\n'
        '\t"desc":\t"2200.01.11",\n\t"date":\t""\n}\n', encoding="utf-8")
    env = dict(os.environ)
    if args.replays:
        # run_inside.sh uses ${LE_RANDOMSEED--loadrandomseed}: unset enables it.
        env["LE_RANDOMSEED"] = ""
    env["LE_OBS_SOCK"] = f"le_obs_ds{worker}"
    env["LE_ENGINE_SOCK"] = f"le_engine_ds{worker}"
    env["LE_OBS_LOG"] = "/game/obs.log"
    env["LE_HEADLESS_FPS"] = "10"
    env["LE_GAMEDIR"] = GAME_BASE
    return {
        "inst": inst, "test": test, "home": home, "udir": udir, "display": display,
        "cpus": cpus, "sock": f"le_obs_ds{worker}",
        "esock": f"le_engine_ds{worker}", "env": env,
    }


def stop_instance(p, sock, info, logger, round_tag):
    try:
        obs(sock, "quitapp", timeout=3)
        obs(sock, "quitgame", timeout=3)
    except Exception:
        pass
    deadline = time.time() + 12
    while time.time() < deadline and p.poll() is None:
        time.sleep(0.5)
    if p.poll() is None:
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception:
            try:
                p.terminate()
            except Exception:
                pass
        time.sleep(2)
    if p.poll() is None:
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGKILL)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        time.sleep(1)
    logger.log(f"{round_tag} instance stopped rc={p.poll()}")


def summarize_round(run_dir: Path):
    info = {}
    rj = run_dir / "run.json"
    if rj.exists():
        try:
            data = json.loads(rj.read_text(encoding="utf-8"))
            info["outcomes"] = data.get("outcomes")
            info["timing"] = data.get("timing")
            info["num_arenas"] = data.get("num_arenas")
            ds = data.get("dataset") or {}
            info["dataset_summary"] = ds.get("summary")
            info["arena_loadouts"] = len(data.get("arena_loadouts") or [])
        except Exception as exc:
            info["run_json_error"] = repr(exc)
    battles = []
    bj = run_dir / "battles.jsonl"
    bleb = run_dir / "battles.leb"
    if bleb.exists():
        try:
            from subtasks.common.leb import iter_records
            battles = list(iter_records(bleb))
        except Exception as exc:
            info["battles_error"] = repr(exc)
    elif bj.exists():
        try:
            for line in bj.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    battles.append(json.loads(line))
        except Exception as exc:
            info["battles_error"] = repr(exc)
    info["battles"] = len(battles)
    counts = {}
    for b in battles:
        out = (b.get("result") or {}).get("outcome") if isinstance(b.get("result"), dict) else b.get("outcome")
        out = out or "unknown"
        counts[str(out)] = counts.get(str(out), 0) + 1
    info["outcome_counts"] = counts
    return info


def run_driver(cmd, env, directory, timeout):
    directory.mkdir(parents=True, exist_ok=True)
    log = directory / "driver.log"
    with log.open("w", encoding="utf-8") as df:
        sp = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=df,
                              stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = sp.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(sp.pid, signal.SIGKILL)
            sp.wait()
            raise
    if rc:
        raise RuntimeError(f"{directory} rc={rc}: {log.read_text(errors='replace')[-2000:]}")
    summary = summarize_round(directory)
    if not summary["battles"] or summary["battles"] != summary.get("num_arenas"):
        raise RuntimeError(f"incomplete battles in {directory}: {summary.get('battles_error')}")
    return summary


def run_round(worker: int, round_no: int, args, logger: BatchLogger):
    tag = f"[w{worker} round {round_no:03d}]"
    out_root_rel = args.output_root
    run_id = f"round_{round_no:03d}"
    run_dir = Path(REPO) / out_root_rel / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    fixture_rel = f"{out_root_rel}/fixtures/{run_id}"
    fixture_dir = Path(REPO) / out_root_rel / "fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    seed = int(args.seed_base) + int(round_no)
    geometry = ["--spawn-base-distance", str(args.spawn_base_distance)]
    if args.random_geometry:
        rng = random.Random(f"geometry-{seed}")
        geometry = ["--spawn-base-distance", str(rng.randint(40, 200)),
                    "--defender-radius", str(rng.randint(40, 200)),
                    "--attacker-angle", str(rng.randrange(360)),
                    "--relative-angle", str(rng.randint(20, 180))]
    last_err = None
    for attempt in range(int(args.retries) + 1):
        t0 = time.time()
        live = _LIVE.get(worker)
        reuse = bool(live and live["p"].poll() is None)
        game_log_path = run_dir / f"game.log" if attempt == 0 else run_dir / f"game_retry{attempt}.log"
        if reuse:
            p = live["p"]
            info = live["info"]
            sock = info["sock"]
            esock = info["esock"]
            env = info["env"]
            game_log = open(game_log_path, "ab")
            logger.log(f"{tag} attempt={attempt} reuse display=:{info['display']} "
                       f"cpus={info['cpus']} sock={sock}/{esock} seed={seed}")
            try:
                res = reload_base_save(info, logger, tag)
                if not (isinstance(res, dict) and res.get("loaded")):
                    raise RuntimeError(f"base save reload failed: {res!r}")
                logger.log(f"{tag} base save reloaded at {time.time() - t0:.1f}s")
                subprocess.run([PY, REPO + "/runtime/headless_apply.py", "--fps", "0"],
                               env=env, check=False, capture_output=True, text=True, timeout=30)
            except Exception as exc:
                logger.log(f"{tag} reuse failed: {exc!r}; relaunching")
                stop_instance(p, sock, info, logger, tag)
                _LIVE.pop(worker, None)
                try:
                    game_log.close()
                except Exception:
                    pass
                reuse = False
        if not reuse:
            info = prepare_instance(worker, args)
            sock = info["sock"]
            esock = info["esock"]
            env = info["env"]
            game_log = open(game_log_path, "wb")
            cmd = ["taskset", "-c", info["cpus"], "bwrap", "--bind", ROOTFS, "/", "--bind", str(info["home"]), "/root",
                   "--bind", GAME_BASE, "/base_game", "--bind", str(info["test"]), "/game",
                   "--dev", "/dev", "--proc", "/proc", "--dev-bind", "/dev/dri", "/dev/dri",
                   "--unshare-user", "--uid", "0", "--gid", "0",
                   "/bin/bash", "/game/run_inside.sh"]
            logger.log(f"{tag} attempt={attempt} launch display=:{info['display']} "
                       f"cpus={info['cpus']} sock={sock}/{esock} seed={seed}")
            p = subprocess.Popen(cmd, stdout=game_log, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, env=env, start_new_session=True)
            _LIVE[worker] = {"p": p, "info": info}
            try:
                deadline = time.time() + int(args.load_timeout)
                last = None
                loaded = False
                while time.time() < deadline:
                    if p.poll() is not None:
                        raise RuntimeError(f"game exited early rc={p.returncode}")
                    if "screen=ingame" in obs(sock, "screen"):
                        t = obs(sock, "gstate")
                        m = re.search(r"date=([0-9.]+)", t or "")
                        if m:
                            if m.group(1) == last:
                                loaded = True
                                break
                            last = m.group(1)
                    time.sleep(1.0)
                if not loaded:
                    raise RuntimeError(f"game load timeout after {args.load_timeout}s")
                logger.log(f"{tag} loaded at {time.time() - t0:.1f}s")
                subprocess.run([PY, REPO + "/runtime/headless_apply.py", "--fps", "0"],
                               env=env, check=False, capture_output=True, text=True, timeout=30)
            except Exception as exc:
                last_err = exc
                logger.log(f"{tag} ERROR attempt={attempt}: {exc!r}")
                logger.log(f"{tag} traceback:\n{traceback.format_exc()}")
                stop_instance(p, sock, info, logger, tag)
                _LIVE.pop(worker, None)
                try:
                    game_log.close()
                except Exception:
                    pass
                time.sleep(2)
                continue
        try:
            sub_cmd = [
                PY, "-m", "subtasks", "combat",
                "--out-root", out_root_rel,
                "--run-id", run_id,
                "--countries", str(args.countries),
                "--num-arenas", str(args.arenas),
                "--fleets-per-arena", "1",
                *geometry,
                "--sample-interval", str(args.sample_interval),
                "--speed", str(args.speed),
                "--setup-speed", str(args.setup_speed),
                "--max-days", str(args.max_days),
                "--video", "none",
                "--battleship-template", "none",
            ]
            if args.sample_opening:
                sub_cmd.append("--sample-opening")
            if args.reinforcements:
                sub_cmd += ["--reinforcements", str(args.reinforcements)]
            setup_cmd = sub_cmd + [
                "--random-designs-seed", str(seed),
                "--dataset-target-capacity", str(args.target_capacity),
                "--dataset-target-capacity-min", str(getattr(args, "target_capacity_min", 0)),
                "--dataset-target-capacity-max", str(getattr(args, "target_capacity_max", 0)),
                "--dataset-capacity-tolerance", str(args.capacity_tolerance),
                "--dataset-power-sigma", str(args.power_sigma),
                "--dataset-plan-candidates", str(args.plan_candidates),
                "--setup-save", fixture_rel]
            summary = run_driver(setup_cmd, env, run_dir, args.round_timeout)
            logger.log(f"{tag} original {geometry} outcomes={summary['outcome_counts']}")
            # archive setup save (.sav) next to metadata .json
            src_sav = info["udir"] / "save games" / SAVE_FOLDER / f"{run_id}.sav"
            dst_sav = fixture_dir / f"{run_id}.sav"
            if src_sav.exists():
                shutil.copy2(src_sav, dst_sav)
            else:
                logger.log(f"{tag} warning: setup save not found at {src_sav}")
            meta_json = fixture_dir / f"{run_id}.json"
            if meta_json.exists():
                try:
                    md = json.loads(meta_json.read_text(encoding="utf-8"))
                    md["archived_sav"] = str(dst_sav)
                    md["archived_sav_in_game_folder"] = f"save games/{SAVE_FOLDER}/{run_id}.sav"
                    meta_json.write_text(json.dumps(md, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
                except Exception as exc:
                    logger.log(f"{tag} warning: fixture metadata update failed: {exc!r}")
            summary["replays"] = []
            for index in range(1, args.replays + 1):
                name = f"replay_{index}"
                cmd = sub_cmd.copy()
                cmd[cmd.index("--run-id") + 1] = name
                cmd[cmd.index("--out-root") + 1] = str(run_dir)
                cmd += ["--setup-load", fixture_rel]
                replay = run_driver(cmd, env, run_dir / name, args.round_timeout)
                replay.update(ok=True, seed=seed, replay=index, run_id=name)
                (run_dir / name / "result.json").write_text(json.dumps(replay, indent=2))
                summary["replays"].append(dict(name=name, outcomes=replay["outcome_counts"]))
                logger.log(f"{tag} {name} outcomes={replay['outcome_counts']}")
            # Count direct binary output as well as converted legacy streams.
            try:
                from subtasks.common.leb import convert_tree
                leb_res = convert_tree(run_dir)
                files = sorted(run_dir.rglob("*.leb"))
                summary["leb_files"] = [str(p.relative_to(run_dir)) for p in files]
                summary["leb_bytes"] = sum(p.stat().st_size for p in files)
                summary["leb_json_bytes"] = sum(r["json_bytes"] for r in leb_res)
                logger.log(f"{tag} leb: {len(files)} files {summary['leb_bytes']} bytes")
            except Exception as exc:
                logger.log(f"{tag} warning: leb conversion failed: {exc!r}")
            summary.update({
                "ok": True, "round": round_no, "seed": seed, "run_id": run_id,
                "worker": worker, "wall_seconds": round(time.time() - t0, 1),
                "fixture_json": str(meta_json),
                "fixture_sav": str(dst_sav),
            })
            (run_dir / "result.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            logger.log(f"{tag} DONE wall={summary['wall_seconds']}s outcomes="
                       f"{summary.get('outcome_counts')} dataset={summary.get('dataset_summary')}")
            # keep the instance alive: the next round reloads the base save instead of
            # relaunching the game (saves the cold start)
            game_log.close()
            return summary
        except Exception as exc:
            last_err = exc
            logger.log(f"{tag} ERROR attempt={attempt}: {exc!r}")
            logger.log(f"{tag} traceback:\n{traceback.format_exc()}")
            stop_instance(p, sock, info, logger, tag)
            _LIVE.pop(worker, None)
            try:
                game_log.close()
            except Exception:
                pass
            time.sleep(2)
    summary = {
        "ok": False, "round": round_no, "seed": seed, "run_id": run_id,
        "worker": worker, "error": repr(last_err),
    }
    (run_dir / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    logger.log(f"{tag} FAILED after retries: {last_err!r}")
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description="Multi-worker combat dataset batch runner")
    ap.add_argument("--total-rounds", type=int, default=100)
    ap.add_argument("--start-round", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--arenas", type=int, default=20)
    ap.add_argument("--countries", default="1,2,3,4")
    ap.add_argument("--target-capacity", type=int, default=200)
    ap.add_argument("--target-capacity-min", type=int, default=0,
                    help="min per-arena target capacity (0 = fixed --target-capacity)")
    ap.add_argument("--target-capacity-max", type=int, default=0,
                    help="max per-arena target capacity (0 = fixed --target-capacity)")
    ap.add_argument("--capacity-tolerance", type=float, default=0.25)
    ap.add_argument("--power-sigma", type=float, default=0.20)
    ap.add_argument("--plan-candidates", type=int, default=24)
    ap.add_argument("--max-days", type=int, default=120)
    ap.add_argument("--sample-interval", type=int, default=1)
    ap.add_argument("--sample-opening", action="store_true")
    ap.add_argument("--random-geometry", action="store_true")
    ap.add_argument("--replays", type=int, default=0, help="Additional loads per setup save")
    ap.add_argument("--worker-offset", type=int, default=0,
                    help="First instance index for sockets, temporary paths, CPUs and displays")
    ap.add_argument("--speed", type=int, default=5)
    ap.add_argument("--setup-speed", type=int, default=5)
    ap.add_argument("--spawn-base-distance", type=int, default=60)
    ap.add_argument("--seed-base", type=int, default=1000)
    ap.add_argument("--output-root", default="out/subtasks/combat/dataset")
    ap.add_argument("--base-save", default=BASE_SAVE)
    ap.add_argument("--reinforcements", default="")
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("--load-timeout", type=int, default=300)
    ap.add_argument("--round-timeout", type=int, default=2400)
    ap.add_argument("--display-base", type=int, default=110)
    ap.add_argument("--cpu-base", type=int, default=8)
    ap.add_argument("--cpus-per-worker", type=int, default=8)
    ap.add_argument("--keep-instance-files", action="store_true")
    args = ap.parse_args(argv)
    if args.replays < 0 or args.worker_offset < 0 or args.workers < 1:
        ap.error("invalid replay count, worker offset or worker count")

    out_dir = Path(REPO) / args.output_root
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "batch.log"
    logger = BatchLogger(log_path)
    state_path = out_dir / "batch_state.json"
    state_lock = threading.Lock()
    state = {"args": vars(args), "rounds": {}, "started": time.time()}
    if state_path.exists():
        try:
            old = json.loads(state_path.read_text(encoding="utf-8"))
            state["rounds"] = old.get("rounds") or {}
            state["started"] = old.get("started", state["started"])
        except Exception:
            pass

    def save_state():
        with state_lock:
            state["updated"] = time.time()
            tmp = state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(state_path)

    rounds = list(range(int(args.start_round),
                        int(args.start_round) + int(args.total_rounds)))
    pending = []
    for r in rounds:
        ent = state["rounds"].get(str(r)) or {}
        result_path = out_dir / f"round_{r:03d}" / "result.json"
        if ent.get("ok") and result_path.exists():
            try:
                previous = json.loads(result_path.read_text(encoding="utf-8"))
                if (previous.get("ok") and len(previous.get("replays", [])) == args.replays
                        and all((result_path.parent / item["name"] / "battles.leb").exists()
                                for item in previous.get("replays", []))):
                    continue
            except Exception:
                pass
        pending.append(r)
    logger.log(f"batch start: total={len(rounds)} pending={len(pending)} workers={args.workers} "
               f"arenas={args.arenas} target_capacity={args.target_capacity} max_days={args.max_days}")
    if not pending:
        logger.log("nothing to do")
        logger.close()
        return 0
    queue = list(pending)
    queue_lock = threading.Lock()

    def next_round():
        with queue_lock:
            if not queue:
                return None
            return queue.pop(0)

    def worker_loop(worker_id):
        while True:
            r = next_round()
            if r is None:
                return
            with state_lock:
                state["rounds"][str(r)] = {"status": "running", "worker": worker_id,
                                           "started": time.time()}
            save_state()
            summary = run_round(worker_id, r, args, logger)
            with state_lock:
                state["rounds"][str(r)] = {
                    "status": "done" if summary.get("ok") else "failed",
                    "worker": worker_id, "finished": time.time(),
                    "ok": bool(summary.get("ok")), "summary": summary,
                }
            save_state()

    with ThreadPoolExecutor(max_workers=int(args.workers)) as ex:
        futs = [ex.submit(worker_loop, args.worker_offset + w) for w in range(int(args.workers))]
        for f in futs:
            try:
                f.result()
            except Exception as exc:
                logger.log(f"worker crashed: {exc!r}\n{traceback.format_exc()}")
    ok = sum(1 for r in rounds if (state["rounds"].get(str(r)) or {}).get("ok"))
    failed = [r for r in rounds if not (state["rounds"].get(str(r)) or {}).get("ok")]
    state["finished"] = time.time()
    save_state()
    logger.log(f"batch finished: ok={ok}/{len(rounds)} failed={failed}")
    logger.close()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
