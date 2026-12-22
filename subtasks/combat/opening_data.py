"""Build verified one-row-per-arena opening features on aiphy_server."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
from math import log
from pathlib import Path

from subtasks.common.leb import iter_records

try:
    from orjson import loads
except ImportError:
    from json import loads

SIDES = ("attacker", "defender")


def records(path, name):
    # Legacy batches have JSONL copies, faster for scanning large trajectories.
    source = path / (name + ".jsonl")
    if source.exists() and source.stat().st_size:
        with source.open("rb") as stream:
            for line in stream:
                yield loads(line)
    else:
        yield from iter_records(path / (name + ".leb"))


def ships(side):
    return [s for f in side["fleets"] for s in f["ships"]]


def label(outcome, end):
    if outcome in ("attacker_win", "defender_win"):
        return int(outcome == "attacker_win")
    if outcome == "stalemate":
        d = ships(end["defender"])
        if (end["attacker"]["ships"] and not end["in_combat"]
                and end["defender"]["ships"] == len(d) == 1
                and d[0]["ship_size"] == "starbase_outpost"
                and d[0]["hull"] <= .1 * d[0]["hull_max"]):
            return 1
    return None


def features(e, plan, attrs, distance):
    x = {"distance": distance}
    for side in SIDES:
        values = Counter()
        values["power"] = plan[side]["power_est"]
        values["capacity"] = plan[side]["capacity"]
        for s in ships(e[side]):
            a = attrs[s["ship_id"]]
            values[s["ship_size"]] += 1
            for key in ("hull_max", "armor_max", "shield_max"):
                values[key] += s[key]
            for key in ("evasion", "shield_hardening", "armor_hardening"):
                values[key] += a[key]
            for w in a["weapons"]:
                if w["cooldown"] <= 0:
                    continue
                damage = (w["min_damage"] + w["max_damage"]) / (2 * w["cooldown"])
                values["dps"] += damage
                for key in ("accuracy", "tracking", "range", "hull_damage_mult",
                            "armor_damage_mult", "shield_damage_mult",
                            "armor_penetration", "shield_penetration",
                            "size_damage_factor"):
                    values[key] += damage * w[key]
        x.update({side + "_" + key: v for key, v in values.items()})
    for key in ("power", "dps", "hull_max", "armor_max", "shield_max"):
        x[key + "_ratio"] = log((1 + x.get("attacker_" + key, 0)) /
                                (1 + x.get("defender_" + key, 0)))
    return x


def extract(path):
    result = loads((path / "result.json").read_bytes())
    if not result.get("ok"):
        return []
    config = loads((path / "config.json").read_bytes())
    if config.get("reinforcements"):
        raise ValueError(f"reinforcements unsupported in {path}")
    plans = loads((path / "arena_loadouts.json").read_bytes())["arenas"]
    battles = {b["arena"]: b for b in records(path, "battles")}
    samples = records(path, "samples")
    opening = next(samples)
    attrs = {a["ship_id"]: a for a in records(path, "ship_attributes")
             if a["k"] == opening["k"] and a["day"] == opening["day"]}
    ends = {}
    pending = {(b["end_day"], i) for i, b in battles.items() if b["outcome"] == "stalemate"}
    for frame in samples:
        if not pending:
            break
        for e in frame["engagements"]:
            key = frame["day"], e["arena"]
            if key in pending:
                ends[e["arena"]] = e
                pending.remove(key)
    if pending or len(battles) != len(plans) or len(opening["engagements"]) != len(plans):
        raise ValueError(f"incomplete trajectory {path}")
    rows = []
    for e in opening["engagements"]:
        i = e["arena"]
        b = battles[i]
        if b["system_id"] != e["system_id"]:
            raise ValueError(f"system mismatch {path} arena {i}")
        y = label(b["outcome"], ends.get(i))
        row = dict(batch=path.parent.name, seed=result["seed"], arena=i, k=opening["k"],
                   engaged=e["in_combat"], outcome=b["outcome"], y=y)
        rows.append(row)
        if y is None:
            row["skip"] = b["outcome"]
            continue
        roster = {t: Counter(s["ship_size"] for s in ships(e[t])
                            if s["ship_size"] != "starbase_outpost") for t in SIDES}
        matches = [p for p in plans if p["defender_country_id"] == e["defender_country_id"]
                   and all(p[t]["composition"] == roster[t] for t in SIDES)]
        if len(matches) != 1:
            row["skip"] = "ambiguous" if matches else "roster"
            continue
        plan = matches[0]
        if any(len(ships(e[t])) != e[t]["ships"] for t in SIDES) or any(
                s["ship_id"] not in attrs or attrs[s["ship_id"]]["design_id"] != s["design_id"]
                or (s["ship_size"] != "starbase_outpost" and
                    plan[t]["designs"][s["ship_size"]]["design_id"] != s["design_id"])
                for t in SIDES for s in ships(e[t])):
            row["skip"] = "attributes"
            continue
        row["plan_arena"] = plan["arena"]
        row["x"] = features(e, plan, attrs, config["spawn_base_distance"])
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = sorted(p.parent for root in args.roots for p in root.glob("round_*/result.json"))
    counts = Counter()
    seen = set()
    with args.output.open("w", buffering=1) as out, ProcessPoolExecutor(4) as pool:
        for path, rows in zip(paths, pool.map(extract, paths)):
            for row in rows:
                key = row["seed"], row["arena"]
                if key in seen:
                    raise ValueError(f"duplicate {key}")
                seen.add(key)
                counts[row.get("skip", str(row["y"]))] += 1
                print(json.dumps(row, allow_nan=False), file=out)
            print(path, len(rows), dict(counts), flush=True)


if __name__ == "__main__":
    main()
