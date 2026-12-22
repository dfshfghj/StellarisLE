"""Build compact, grouped training shards from completed combat fixtures."""
import argparse
from collections import Counter, defaultdict
import ctypes
import json
import math
import os
from pathlib import Path
import select

import numpy as np

from subtasks.combat.opening_data import SIDES, label, ships
from subtasks.common.leb import iter_records


def snapshot(e, attrs):
    """Use only the current state and equipment known at this tick."""
    x = {}
    centers = []
    for side in SIDES:
        force = e[side]
        fleet = ships(force)
        if not fleet or len(fleet) != force["ships"]:
            return None
        values = Counter(power=force["power"], count=len(fleet))
        for s in fleet:
            a = attrs.get(s["ship_id"])
            if not a or a["design_id"] != s["design_id"]:
                return None
            values[s["ship_size"]] += 1
            for key in ("hull", "armor", "shield", "hull_max", "armor_max", "shield_max",
                        "hull_regen", "armor_regen", "shield_regen"):
                if s.get(key) is None:
                    return None
                values[key] += s[key]
            for key in ("evasion", "armor_hardening", "shield_hardening"):
                values[key] += a[key]
            for w in a["weapons"]:
                if w["cooldown"] <= 0:
                    continue
                dps = (w["min_damage"] + w["max_damage"]) / (2 * w["cooldown"])
                values["dps"] += dps
                for key in ("range", "tracking", "accuracy", "armor_penetration",
                            "shield_penetration", "hull_damage_mult", "armor_damage_mult",
                            "shield_damage_mult", "size_damage_factor"):
                    values[key] += dps * w[key]
        mobile = [s for s in fleet if s["ship_size"] != "starbase_outpost"] or fleet
        cx, cy, vx, vy = [sum(s[k] for s in mobile) / len(mobile) for k in ("x", "y", "vx", "vy")]
        centers.append((cx, cy, vx, vy))
        values["radius"] = math.hypot(cx, cy)
        values["spread"] = sum(math.hypot(s["x"]-cx, s["y"]-cy) for s in mobile) / len(mobile)
        x.update({side + "_" + k: v for k, v in values.items()})
    (ax, ay, avx, avy), (bx, by, bvx, bvy) = centers
    x["distance"] = math.hypot(ax-bx, ay-by)
    x["cos_angle"] = (ax*bx + ay*by) / max(1e-6, math.hypot(ax, ay)*math.hypot(bx, by))
    x["closing_speed"] = ((ax-bx)*(bvx-avx) + (ay-by)*(bvy-avy)) / max(1e-6, x["distance"])
    return x


def trajectory(path, stride):
    battles = {b["arena"]: b for b in iter_records(path / "battles.leb")}
    known = defaultdict(list)
    for a in iter_records(path / "ship_attributes.leb"):
        known[a["k"]].append(a)
    attrs, ends, states = {}, {}, defaultdict(list)
    for frame in iter_records(path / "samples.leb"):
        k = frame["k"]
        for a in known.pop(k, []):
            attrs[a["ship_id"]] = a
        for e in frame["engagements"]:
            i = e["arena"]
            b = battles[i]
            if b["system_id"] != e["system_id"]:
                raise ValueError(f"arena mismatch {path} {i}")
            if frame["day"] == b["end_day"]:
                ends[i] = e
            if frame["day"] >= b["end_day"] or e.get("result"):
                continue
            if k and (k % stride or not e["in_combat"]):
                continue
            x = snapshot(e, attrs)
            if x is not None:
                states[i].append((k, x))
    for i, b in battles.items():
        y = label(b["outcome"], ends.get(i))
        yield i, b["system_id"], y, states[i]


def build(path, result, stride):
    rows, counts, systems = [], Counter(), {}
    for r, folder in enumerate([path] + [path / item["name"] for item in result["replays"]]):
        for i, system, y, states in trajectory(folder, stride):
            if systems.setdefault(i, system) != system:
                raise ValueError(f"replay system mismatch {folder} {i}")
            if y is None or not states:
                counts["excluded"] += 1
                continue
            counts["battles"] += 1
            for k, x in states:
                rows.append((i, r, k, y, 1 / len(states), x))
                counts["opening" if k == 0 else "mid"] += 1
    if not rows:
        raise ValueError(f"no usable states in {path}")
    columns = sorted(set().union(*(row[-1] for row in rows)))
    matrix = np.asarray([[row[-1].get(c, 0) for c in columns] for row in rows], dtype=np.float32)
    if not np.isfinite(matrix).all():
        raise ValueError(f"nonfinite features {path}")
    meta = np.array([row[:-1] for row in rows], dtype=[
        ("arena", "i4"), ("replay", "i4"), ("k", "i4"), ("y", "i1"), ("weight", "f4")])
    tmp = path / "states.tmp.npz"
    np.savez_compressed(tmp, seed=result["seed"], columns=columns, x=matrix, meta=meta)
    tmp.replace(path / "states.npz")
    print(path, dict(counts), flush=True)


def process(root, stride, workers=1):
    from concurrent.futures import ProcessPoolExecutor
    state = json.loads((root / "batch_state.json").read_text())
    jobs = []
    for num, ent in state["rounds"].items():
        path = root / f"round_{int(num):03d}"
        if ent.get("ok") and not (path / "states.npz").exists():
            jobs.append((path, json.loads((path / "result.json").read_text()), stride))
    if workers == 1:
        for job in jobs:
            build(*job)
    elif jobs:
        with ProcessPoolExecutor(workers) as pool:
            futures = [pool.submit(build, *job) for job in jobs]
            for future in futures:
                future.result()
    return "finished" in state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--stride", type=int, default=5)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--follow-pid", type=int, help="Linux: follow atomic batch_state updates")
    args = parser.parse_args()
    if args.stride < 1:
        parser.error("stride must be positive")
    if not args.follow_pid:
        process(args.root, args.stride, args.workers)
        return
    # Wait for rename events or runner exit, including abrupt termination.
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_CLOEXEC)
    if fd < 0 or libc.inotify_add_watch(fd, os.fsencode(args.root), 0x80) < 0:
        raise OSError(ctypes.get_errno(), "inotify")
    while not process(args.root, args.stride, args.workers):
        try:
            os.kill(args.follow_pid, 0)
        except ProcessLookupError:
            process(args.root, args.stride, args.workers)
            break
        # Older pubpy builds lack pidfd_open. Bound the wait to detect a crashed runner.
        if select.select([fd], [], [], 60)[0]:
            os.read(fd, 65536)


if __name__ == "__main__":
    main()
