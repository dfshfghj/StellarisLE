"""Balanced fleet war collection. Requires an isolated player-0 instance per worker."""
import argparse
import itertools
import json
from pathlib import Path
import random
import subprocess
import sys
import traceback

from .scenario import spawn
from .branching import load_branch
from .policy import military_fleets
from ..common.harness import GameSession

FOLDER = "save games/unitednationsofearth_-15512622/"
MODES = ("native_home", "native_border", "pursuit", "pincer")


def schedule(seed):
    jobs = []
    for enemy, mode, tier in itertools.product(range(1, 5), MODES, range(3)):
        rng = random.Random(f"{seed}-{enemy}-{mode}-{tier}")
        n = rng.randint(2, 6)
        count = round((3+n)*(.55, .95, 1.5)[tier])
        jobs.append(dict(enemy=enemy, mode=mode, tier=tier, reserve=n, foe=count,
                         angle=rng.randrange(360), split="test" if enemy == 4 else "train"))
    random.Random(seed).shuffle(jobs)
    return jobs


def setup(spec, tag):
    s = GameSession(speed=5)
    load_branch(s, FOLDER+"2200.01.11.sav")
    if s.cur_day != 792010 or s.hello()["player_country_id"] != 0:
        raise ValueError("incorrect base fixture")
    enemy, mode = spec["enemy"], spec["mode"]
    if mode == "native_defender":
        s.console("communications")
        s.advance(2)
        s.console(f"war 0 {enemy} wg_humiliation")
        s.advance(2)
        s.console(f"play {enemy}")
        s.advance(1)
        s.console("effect capital_scope = { solar_system = { system_star = { save_global_event_target_as = fw_defender } } }")
        s.console(spawn("LocalGuard", spec["foe"], "fw_defender", spec["angle"]))
        s.advance(1)
        s.console("play 0")
        s.advance(1)
        s.console(spawn("Expedition", spec["reserve"], "fw_defender", (spec["angle"]+180)%360))
        s.advance(1)
        return verify(s, enemy, tag, 1)
    scripted = mode in ("pursuit", "pincer")
    s.console("communications")
    if scripted:
        s.console("ai")
    s.console("effect capital_scope = { solar_system = { system_star = { save_global_event_target_as = fw_home } random_neighbor_system = { save_global_event_target_as = fw_lane system_star = { save_global_event_target_as = fw_gate } } random_neighbor_system = { limit = { NOT = { is_same_value = event_target:fw_lane } } system_star = { save_global_event_target_as = fw_alt } } } }")
    s.console(spawn("Reserve", spec["reserve"], "fw_home", spec["angle"]) +
              " last_created_fleet = { save_global_event_target_as = fw_reserve }")
    s.advance(2)
    s.console(f"war 0 {enemy} wg_humiliation")
    s.advance(2)
    s.console(f"play {enemy}")
    s.advance(1)
    counts = [spec["foe"]]
    if mode == "pincer":
        counts = [counts[0] // 2, counts[0] - counts[0] // 2]
    for j, count in enumerate(counts):
        gate = "fw_home" if mode == "native_home" else ("fw_alt" if j else "fw_gate")
        s.console(spawn(f"Raid{j}", count, gate, (spec["angle"]+180+60*j)%360) +
                  f" last_created_fleet = {{ save_global_event_target_as = fw_raid{j} }}")
    s.advance(1)
    if scripted:
        for j in range(len(counts)):
            s.console(f"effect event_target:fw_raid{j} = {{ auto_follow_fleet = {{ target = event_target:fw_reserve attack_fleet = yes }} }}")
    s.console("play 0")
    s.advance(1)
    return verify(s, enemy, tag, len(counts))


def verify(s, enemy, tag, count):
    both = s.observe([0, enemy])
    forces = [[(f["fleet_id"], f["system_id"], f["ship_count"]) for f in military_fleets(both[c])]
              for c in (0, enemy)]
    print("forces", forces, flush=True)
    if not both[0]["war"]["at_war"] or len(forces[0]) < 2 or len(forces[1]) < 1+count:
        raise RuntimeError("incomplete initialization")
    if not s.ec.savegame(tag).get("ok"):
        raise RuntimeError("save failed")
    return forces


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--worker", type=int, required=True)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=73)
    ap.add_argument("--days", type=int, default=150)
    ap.add_argument("--reverse", action="store_true")
    args = ap.parse_args()
    if not 0 <= args.worker < args.workers:
        ap.error("invalid worker")
    jobs = schedule(args.seed)
    if args.reverse:
        jobs = [dict(spec, mode="native_defender", foe=3, reserve=(5, 10, 16)[spec["tier"]])
                for spec in jobs if spec["mode"] == "native_home"]
    for j, spec in enumerate(jobs):
        if j % args.workers != args.worker:
            continue
        name = f"def_{args.seed}_{j:03d}"
        path = args.root/name
        if (path/"result.json").exists():
            continue
        path.mkdir(parents=True, exist_ok=True)
        print(name, spec, flush=True)
        try:
            spec["initial"] = setup(spec, name)
            (path/"scenario.json").write_text(json.dumps(spec))
            with (path/"driver.log").open("w") as log:
                proc = subprocess.run([sys.executable, "-u", "-m", "subtasks", "fleet_war",
                    "--player-country", "0", "--enemy-country", str(spec["enemy"]),
                    "--policy", "defend", "--no-declare-war", "--max-days", str(args.days),
                    "--out-dir", str(path)], stdout=log, stderr=subprocess.STDOUT, timeout=600)
            if proc.returncode not in (0, 1) or not (path/"result.json").exists():
                raise RuntimeError(f"runner exit {proc.returncode}")
            print("DONE", name, flush=True)
        except Exception:
            traceback.print_exc()


if __name__ == "__main__":
    main()
