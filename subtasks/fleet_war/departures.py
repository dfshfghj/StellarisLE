"""Fit and compare 30-day FTL forecasts with visible contact history only."""
import argparse
import json
import math
from pathlib import Path

import numpy as np

from .command import mobile
from .motion_audit import INVALID, map_positions

BASE = ("power", "ships", "engaged", "owned", "hostile", "exits")
POSITION = ("radius", "alignment", "at_edge")
MOTION = ("speed", "outward", "radial5", "radial10", "missing5", "missing10")


def features(f, system, coords, enemy, history):
    x, y = f["pos"][:2]
    r = math.hypot(x, y)
    sid = f["system_id"]
    ox, oy = coords[sid]
    def alignment(dest):
        a, b = coords[dest]
        dx, dy = a-ox, b-oy
        return (x*dx+y*dy)/max(1e-6, r*math.hypot(dx, dy))
    cosine = max(map(alignment, system["lanes"]), default=0.)
    u, v = f["velocity_per_day"][:2]
    past = [frame.get(f["fleet_id"]) for frame in history]
    return [math.log1p(f["power"]), f["ships"], int(f["in_combat"]),
            int(system["owner"] == enemy), int(system["owner"] not in (None, enemy, INVALID)),
            len(system["lanes"]), r/300, cosine, int(r >= 300),
            math.hypot(u, v), (x*u+y*v)/max(1., r),
            *((r-p[1])/20 if p and p[0] == sid else 0. for p in past),
            *(int(not p or p[0] != sid) for p in past)]


def label(future, fid, sid):
    for row in future:
        if fid not in row:
            return None
        system, ftl = row[fid]
        if ftl:
            return 1
        if system != sid:
            return None
    return 0


def examples(folder, enemy, coords):
    with (folder/"teacher.jsonl").open() as stream:
        teacher = {r["day"]: {f["fleet_id"]: (f["system_id"], f["in_ftl"])
                              for f in r["fleets"] if mobile(f)} for r in map(json.loads, stream)}
    memory = {}
    with (folder/"daily_observations.jsonl").open() as stream:
        for record in map(json.loads, stream):
            day, snap = record["day"], record["snapshot"]
            if day+30 > max(teacher):
                break
            visible = [f for f in snap["visible_enemies"] if f["owner_id"] == enemy and f["pos"]]
            memory[day] = {f["fleet_id"]: (f["system_id"], math.hypot(*f["pos"][:2])) for f in visible}
            if (day-min(teacher)) % 5:
                continue
            systems = {s["system_id"]: s for s in snap["systems"]}
            for f in visible:
                fid, sid = f["fleet_id"], f["system_id"]
                if f["velocity_per_day"] is None or sid not in systems:
                    continue
                y = label((teacher.get(i, {}) for i in range(day+1, day+31)), fid, sid)
                if y is not None:
                    x = features(f, systems[sid], coords, enemy,
                                 [memory.get(day-t, {}) for t in (5, 10)])
                    yield day, fid, sid, x, y


def sigmoid(x):
    return 1/(1+np.exp(-np.clip(x, -35, 35)))


def fit(x, y):
    avg = x.mean(axis=0)
    scale = np.maximum(.01, x.std(axis=0))
    z = np.column_stack([np.ones(len(x)), (x-avg)/scale])
    w = np.zeros(z.shape[1])
    penalty = np.eye(len(w))*5
    penalty[0, 0] = 1e-5
    for _ in range(30):
        p = sigmoid(z@w)
        h = z.T@((p*(1-p))[:, None]*z) + penalty
        delta = np.linalg.solve(h, z.T@(p-y)+penalty@w)
        w -= delta
        if np.linalg.norm(delta) < 1e-7:
            break
    return avg, scale, w


def benchmark(rows):
    home, x, y = map(np.asarray, zip(*rows))
    scores = {}
    for name, n in (("base", len(BASE)), ("position", len(BASE+POSITION)), ("history", x.shape[1])):
        pred = np.zeros_like(y, dtype=float)
        for site in np.unique(home):
            test = home == site
            avg, scale, w = fit(x[~test, :n], y[~test])
            pred[test] = sigmoid(w[0] + (x[test, :n]-avg)/scale@w[1:])
        scores[name] = dict(brier=float(np.mean((pred-y)**2)),
                            nll=float(-np.mean(y*np.log(pred)+(1-y)*np.log1p(-pred))))
    return scores


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--days", type=int, default=150)
    args = ap.parse_args()
    data = {}
    for node in sorted(args.root.glob("front_*.json")):
        m = json.loads(node.read_text())
        coords = map_positions(node.with_suffix(".sav"))
        for side in ("runs", "reverse"):
            enemy = m["enemy"] if side == "runs" else m["cid"]
            for result in sorted((args.root/f"{side}_{args.days}"/node.stem).glob("*/result.json")):
                for day, fid, sid, x, y in examples(result.parent, enemy, coords):
                    # One total weight per identical contact, even across paired repetitions.
                    key = (m["index"], side, day, fid, sid, tuple(x))
                    data.setdefault(key, [m["home"], x, []])[2].append(y)
        print(node.stem, len(data), flush=True)
    rows = [(site, x, sum(labels)/len(labels)) for site, x, labels in data.values()]
    if len({site for site, _, _ in rows}) < 2:
        raise ValueError("insufficient distinct fronts")
    scores = benchmark(rows)
    _, x, y = map(np.asarray, zip(*rows))
    avg, scale, w = fit(x, y)
    report = dict(features=BASE+POSITION+MOTION, mean=avg.tolist(), scale=scale.tolist(),
                  weights=w.tolist(), n=len(rows), rate=float(y.mean()), heldout=scores)
    print(len(rows), report["rate"], scores, flush=True)
    (args.root/"departures.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
