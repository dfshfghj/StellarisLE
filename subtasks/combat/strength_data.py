"""Align on-field mobile fleet strength at each tick and the actual end day."""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys
import numpy as np

from subtasks.common.leb import iter_records
from subtasks.combat.opening_data import SIDES, label


def strength(e):
    fleets = [[f for f in e[t]["fleets"] if f["ship_class"] == "shipclass_military"]
              for t in SIDES]
    return [sum(f[key] for f in side) for key in ("military_power", "ship_count") for side in fleets]


def extract(job):
    cache, root = job
    with np.load(cache) as data:
        m, seed = data["m"], int(data["seed"])
    current = np.full((len(m), 4), np.nan)
    final = current.copy()
    for r in range(3):
        path = root / cache.stem
        if r:
            path /= f"replay_{r}"
        battles = {b["arena"]: b for b in iter_records(path/"battles.leb")}
        ticks = {(m[i]["arena"], m[i]["k"]): i for i in np.flatnonzero(m["replay"] == r)}
        for frame in iter_records(path/"samples.leb"):
            for e in frame["engagements"]:
                a = e["arena"]
                b = battles[a]
                if (a, frame["k"]) in ticks:
                    current[ticks[a, frame["k"]]] = strength(e)
                if frame["day"] == b["end_day"]:
                    mask = (m["arena"] == a) & (m["replay"] == r)
                    if mask.any():
                        if not np.all(m["y"][mask] == label(b["outcome"], e)):
                            raise ValueError((path, a))
                        final[mask] = strength(e)
    if not np.isfinite(current + final).all():
        raise ValueError(cache)
    print(cache.name, len(m), flush=True)
    return np.full(len(m), seed), m, current, final


if __name__ == "__main__":
    root, cache, dest = map(Path, sys.argv[1:])
    with ProcessPoolExecutor(16) as pool:
        results = pool.map(extract, [(p, root) for p in sorted(cache.glob("round_???.npz"))])
        g, m, cur, end = map(np.concatenate, zip(*results))
    np.savez_compressed(dest, groups=g, m=m, current=cur, final=end)
    for mask in (m["k"] == 0, m["k"] > 0):
        print("range", cur[mask].min(0), cur[mask].mean(0), end[mask].mean(0),
              (end[mask]>cur[mask]).sum(0), (end[mask]/np.maximum(cur[mask],1)).max(0))
