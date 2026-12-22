"""Train a small, paired attrition baseline. Never use enemy truth for features."""
import argparse
from itertools import combinations
import json
import math
from pathlib import Path
from statistics import mean, stdev

from .command import mobile
from .forks import ATTACKS, PLANS

FEATURES = ("moves", "targets", "committed", "weakest_margin", "visible_opposition",
            "unknown_bases", "exposed_source", "overmatch", "enemy_mobile", "ships")


def encode(snap, bases, commands, enemy):
    fleets = {f["fleet_id"]: f for f in snap["fleets"] if mobile(f)}
    assigned = {}
    for fid, dest in commands:
        assigned[dest] = assigned.get(dest, 0.) + fleets[fid]["power"]
    if not assigned:
        return [0.] * len(FEATURES)
    contacts = {}
    for f in snap["visible_enemies"]:
        if f["owner_id"] == enemy and mobile(f):
            sid = f["system_id"]
            contacts[sid] = contacts.get(sid, 0.) + f["power"]
    moving = {fid for fid, _ in commands}
    sources = {fleets[fid]["system_id"] for fid in moving}
    reserve = sum(f["power"] for fid, f in fleets.items()
                  if fid not in moving and f["system_id"] in sources)
    opposition = {k: bases.get(k, 0.) + contacts.get(k, 0.) for k in assigned}
    margins = [math.log((v+20)/(opposition[k]+20)) for k, v in assigned.items()]
    return [len(commands)/3, len(assigned)/2, sum(assigned.values())/400, min(margins),
            sum(opposition.values())/400, sum(k not in bases for k in assigned),
            1/(1+reserve/100), sum(v > 0 for v in margins)/len(margins),
            sum(contacts.get(k, 0.) for k in assigned)/200,
            sum(fleets[fid]["ships"] for fid in moving)/20]


def first(path):
    with path.open() as stream:
        return json.loads(next(stream))


def attrition(r):
    us, enemy = r["initial"]
    return r["us"]["remaining"]/us - r["enemy"]["remaining"]/enemy


def group(root, meta, reverse, days, repeats):
    prefix, names = ("reverse", ATTACKS) if reverse else ("runs", PLANS)
    folder = root/f"{prefix}_{days}"/meta["tag"]
    files = [folder/f"{name}_{i}"/"result.json" for name in names for i in range(repeats)]
    if not all(p.exists() for p in files):
        return None
    scores = {name: [] for name in names}
    seen = None
    battles = engaged = orders = arrivals = 0
    for p in files:
        r = json.loads(p.read_text())
        row = first(p.parent/"daily_observations.jsonl")
        d = first(p.parent/"decision.jsonl")
        signature = (row["state_digest"], d["candidates"], d["bases"], r["initial"])
        if seen is None:
            seen = signature
        cid, enemy = (meta["enemy"], meta["cid"]) if reverse else (meta["cid"], meta["enemy"])
        if (signature != seen or row["day"] != meta["day"] or row["snapshot"]["country_id"] != cid
                or r["sha256"] != meta["sha256"] or r["days"] != days
                or r["plan"] != d["plan"] or p.parent.name != f"{r['plan']}_{r['repeat']}"
                or len(d["candidates"][r["plan"]]) != r["orders"]):
            raise ValueError(f"inconsistent branch {p}")
        scores[r["plan"]].append(attrition(r))
        battles += int(r["battle_days"] > 0)
        engaged += int(r["us"]["engaged"] or r["enemy"]["engaged"])
        orders += r["orders"]
        arrivals += r["arrived"]
    bases = {int(k): v for k, v in d["bases"].items()}
    return dict(tag=meta["tag"], home=meta["home"], side=prefix, plans=list(names),
                battles=battles, engaged=engaged, orders=orders, arrivals=arrivals,
                features=[encode(row["snapshot"], bases, d["candidates"][name], enemy) for name in names],
                returns=list(scores.values()), means=[mean(v) for v in scores.values()],
                std=[stdev(v) for v in scores.values()])


def fit(groups):
    import numpy as np
    X, y = [], []
    for g in groups:
        for i, j in combinations(range(len(g["plans"])), 2):
            se2 = sum(g["std"][k]**2/len(g["returns"][k]) for k in (i, j))
            weight = 1/math.sqrt(1+se2/0.05**2)
            X.append((np.array(g["features"][i])-g["features"][j])*weight)
            y.append((g["means"][i]-g["means"][j])*weight)
    x = np.array(X)
    return np.linalg.solve(x.T@x + np.eye(len(FEATURES)), x.T@np.array(y)).tolist()


def evaluate(groups):
    results = []
    for home in sorted({g["home"] for g in groups}):
        weights = fit([g for g in groups if g["home"] != home])
        for g in groups:
            if g["home"] != home:
                continue
            scores = [sum(a*b for a, b in zip(x, weights)) for x in g["features"]]
            pick = scores.index(max(scores))
            vals = g["means"]
            results.append(dict(tag=g["tag"], side=g["side"], home=home,
                                choice=g["plans"][pick], regret=max(vals)-vals[pick],
                                hold_regret=max(vals)-vals[0], uniform_regret=max(vals)-mean(vals)))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--days", type=int, default=150)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--partial", action="store_true")
    args = ap.parse_args()
    nodes = sorted(args.root.glob("front_*.json"))
    groups = []
    for node in nodes:
        for reverse in (False, True):
            g = group(args.root, json.loads(node.read_text()), reverse, args.days, args.repeats)
            if g:
                groups.append(g)
                print(g["tag"], g["side"], [round(v, 3) for v in g["means"]], flush=True)
    if not groups or (not args.partial and len(groups) != 2*len(nodes)):
        raise RuntimeError("incomplete collection")
    report = dict(groups=groups, features=FEATURES, weights=fit(groups),
                  summary={k: sum(g[k] for g in groups) for k in ("battles","engaged","orders","arrivals")})
    if len({g["home"] for g in groups}) >= 2:
        report["evaluation"] = results = evaluate(groups)
        for k in ("regret","hold_regret","uniform_regret"):
            report["summary"][k] = mean(r[k] for r in results)
    print(report["summary"], flush=True)
    target = args.root/("rank_partial.json" if args.partial else "rank.json")
    target.write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
