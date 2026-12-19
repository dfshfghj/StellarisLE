"""Rebuild nested inputs only for the exact trajectory ticks used by train_states."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from subtasks.common.leb import iter_records
from subtasks.combat.opening_data import SIDES, ships

HULLS = ("corvette", "frigate", "destroyer", "cruiser", "battleship", "starbase_outpost")
GEOMETRY = ("attacker_radius", "defender_radius", "attacker_spread", "defender_spread",
            "distance", "cos_angle", "closing_speed")


def weapon(w):
    damage = (w["min_damage"] + w["max_damage"]) / 2
    return (np.log1p(damage) / 6, np.log1p(max(w["cooldown"], 0)) / 4,
            damage / w["cooldown"] / 20 if w["cooldown"] > 0 else 0,
            w["range"]/150, w["min_range"]/100, w["accuracy"], w["tracking"],
            w["armor_penetration"], w["shield_penetration"], w["hull_damage_mult"],
            w["armor_damage_mult"], w["shield_damage_mult"], w["size_damage_factor"],
            w["firing_arc_deg"]/360, w["aoe_range"]/100)


def ship(s, a):
    f = [float(s["ship_size"] == h) for h in HULLS]
    for k in ("hull", "shield", "armor"):
        cap = s[k+"_max"]
        f.extend([cap/4000, s[k]/4000, s[k]/max(1, cap), s[k+"_regen"]/10])
    f.extend([s["military_power"]/300, s["max_speed"]/15, a["evasion"],
              a["armor_hardening"], a["shield_hardening"]])
    return f


def build(job):
    path, dest = job
    target = dest / (path.name + ".npz")
    if target.exists():
        return
    with np.load(path/"states.npz") as data:
        m = data["meta"]
        geo = data["x"][:, [data["columns"].tolist().index(k) for k in GEOMETRY]]
        seed = int(data["seed"])
    geo /= [150, 150, 50, 50, 200, 1, 10]
    slots, designs, vectors, owners, ids = [], {}, [], [], []
    seen = set()
    for r, folder in enumerate([path, path/"replay_1", path/"replay_2"]):
        attrs = {a["ship_id"]: a for a in iter_records(folder/"ship_attributes.leb")}
        loadouts = {}
        wanted = {(int(m[i]["k"]), int(m[i]["arena"])): i for i in np.flatnonzero(m["replay"] == r)}
        for frame in iter_records(folder/"samples.leb"):
            k = frame["k"]
            for e in frame["engagements"]:
                i = wanted.get((k, e["arena"]))
                if i is None:
                    continue
                seen.add(i)
                for side, key in enumerate(SIDES):
                    for s in ships(e[key]):
                        a = attrs[s["ship_id"]]
                        if a["k"] > k or a["design_id"] != s["design_id"]:
                            raise ValueError((path, i, k))
                        # Identical design IDs can have different effective weapon stats.
                        sid = s["ship_id"]
                        if sid not in loadouts:
                            signature = tuple(weapon(w) for w in a["weapons"])
                            if signature not in designs:
                                designs[signature] = len(designs)
                                slots.extend([[designs[signature], *w] for w in signature])
                            loadouts[sid] = designs[signature]
                        vectors.append(ship(s, a))
                        owners.append(i*2 + side)
                        ids.append(loadouts[sid])
    if len(seen) != len(m) or len(set(owners)) != 2*len(m):
        raise ValueError(path)
    tmp = target.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, seed=seed, m=m, geo=geo, owners=np.int32(owners),
                        ids=np.int32(ids), ships=np.float32(vectors), slots=np.float32(slots),
                        designs=len(designs))
    tmp.replace(target)
    print(path.name, len(vectors), len(slots), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(16) as pool:
        list(pool.map(build, [(p.parent, args.dest) for p in sorted(args.root.glob("round_*/states.npz"))]))
