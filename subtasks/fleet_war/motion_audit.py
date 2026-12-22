"""Audit directions of visible, native AI departures. Conditional on departure, not intent."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import zipfile

from .command import mobile

INVALID = 0xffffffff


def map_positions(save):
    # Static geometry only. At scoring time restrict to the observed lane list.
    with zipfile.ZipFile(save) as z:
        text = z.read("gamestate").decode(errors="replace")
    section = re.search(r"(?ms)^galactic_object=\s*\{(.*?)^\}", text)
    if not section:
        raise ValueError("no map geometry")
    return {int(i): (float(x), float(y)) for i, x, y in re.findall(
        r"(?m)^\t(\d+)=\s*\{\s*coordinate=\s*\{\s*x=([-\d.]+)\s*y=([-\d.]+)", section[1])}


def bearings(coords, origin, lanes, contact):
    if not contact.get("pos") or contact["pos"][3] != origin:
        return {}
    x, y = contact["pos"][:2]
    vectors = {"position": (x, y)}
    if contact.get("velocity_per_day") is not None:
        u, v = contact["velocity_per_day"][:2]
        vectors.update(velocity=(u, v), projected=(x+30*u, y+30*v))
    x0, y0 = coords[origin]
    unit = {}
    for sid in lanes:
        a, b = coords[sid]
        norm = math.hypot(a-x0, b-y0)
        if norm == 0:
            return {}
        unit[sid] = ((a-x0)/norm, (b-y0)/norm)
    return {name: max(sorted(unit), key=lambda sid: unit[sid][0]*u + unit[sid][1]*v)
            for name, (u, v) in vectors.items() if math.hypot(u, v) > .2}


def transitions(rows):
    last, transit = {}, {}
    for row in rows:
        day = row["day"]
        present = set()
        for f in row["fleets"]:
            if not mobile(f):
                continue
            fid, sid = f["fleet_id"], f["system_id"]
            present.add(fid)
            if sid == INVALID:
                if f["in_ftl"] and fid in last:
                    transit.setdefault(fid, day)
                else:
                    last.pop(fid, None)
                    transit.pop(fid, None)
                continue
            start = transit.pop(fid, None)
            if start is not None and sid != last[fid]:
                yield fid, start, last[fid], sid, day
            last[fid] = sid
        for fid in last.keys()-present:
            last.pop(fid)
            transit.pop(fid, None)


def events(folder, enemy, coords, counts):
    with (folder/"teacher.jsonl").open() as stream:
        hops = list(transitions(map(json.loads, stream)))
    counts["ftl_hops"] += len(hops)
    if not hops:
        return
    frames = {}
    with (folder/"daily_observations.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            frames[row["day"]] = row["snapshot"]
    for fid, day, src, dst, arrival in hops:
        for lag in (1, 5, 15, 30):
            snap = frames.get(day-lag)
            if not snap:
                continue
            contact = next((f for f in snap["visible_enemies"] if f["fleet_id"] == fid
                            and f["system_id"] == src and f["owner_id"] == enemy), None)
            if not contact:
                continue
            lanes = next(s["lanes"] for s in snap["systems"] if s["system_id"] == src)
            if len(lanes) < 2 or dst not in lanes:
                continue
            preds = bearings(coords, src, lanes, contact)
            if preds:
                yield dict(lag=lag, source=src, target=dst, lanes=sorted(lanes), fleet=fid,
                           day=day-lag, arrival=arrival, pos=contact["pos"],
                           velocity=contact["velocity_per_day"], predictions=preds)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--days", type=int, default=150)
    args = ap.parse_args()
    counts = Counter()
    seen = set()
    with (args.root/"motion.jsonl").open("w", buffering=1) as out:
        for node in sorted(args.root.glob("front_*.json")):
            meta = json.loads(node.read_text())
            coords = map_positions(node.with_suffix(".sav"))
            for side in ("runs", "reverse"):
                enemy = meta["enemy"] if side == "runs" else meta["cid"]
                for file in sorted((args.root/f"{side}_{args.days}"/node.stem).glob("*/result.json")):
                    counts["branches"] += 1
                    for ev in events(file.parent, enemy, coords, counts):
                        key = json.dumps([meta["index"], side, ev["fleet"], ev["day"],
                                          ev["source"], ev["lanes"], ev["pos"], ev["velocity"],
                                          ev["lag"], ev["target"]])
                        if key in seen:
                            continue
                        seen.add(key)
                        print(json.dumps(dict(branch=str(file.parent), **ev)), file=out)
                        if "position" in ev["predictions"]:
                            lag = ev["lag"]
                            counts[f"n_{lag}"] += 1
                            counts[f"chance_{lag}"] += 1/len(ev["lanes"])
                            for name, pred in ev["predictions"].items():
                                counts[f"{name}_{lag}"] += int(pred == ev["target"])
                                counts[f"{name}_coverage_{lag}"] += 1
                print(node.stem, side, dict(counts), flush=True)
    (args.root/"motion.json").write_text(json.dumps(counts, indent=2))


if __name__ == "__main__":
    main()
