"""Paired native-opponent rollouts from a verified, shared war save."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import traceback
import time

from ..common.dataset import RunWriter
from ..common.harness import GameSession
from .branching import load_branch
from .collect_defense import FOLDER
from .command import choices, mobile
from .fronts import BASE, advance, fingerprint, stations
from .policy import military_fleets
from .tracking import DecisionJournal, result_summary
from .visibility import known_system_ids

PLANS = ("hold", "left", "right", "split")
ATTACKS = ("hold", "from_left", "from_right", "pincer")


def attacks(snap, home, lanes):
    # queue=0 replaces a cancellable return order. Keep non-interruptible
    # moves, FTL and combat locked. A hold never changes the existing orders.
    def reachable(f):
        return home in choices(snap, dict(f, orders=[]) if f.get("can_cancel_orders") else f)

    wings = [[(f["fleet_id"], home) for f in snap["fleets"]
              if mobile(f) and f["system_id"] == lane and reachable(f)]
             for lane in lanes]
    if not all(wings):
        raise ValueError("incomplete pincer")
    return dict(zip(ATTACKS, [[], wings[0], wings[1], wings[0]+wings[1]]))


def plans(snap, home, lanes):
    ready = sorted((f for f in snap["fleets"] if mobile(f) and f["system_id"] == home
                    and set(lanes) <= choices(snap, f).keys()),
                   key=lambda f: (-f["power"], f["fleet_id"]))
    if len(ready) < 2 or len(set(lanes)) != 2:
        raise ValueError("insufficient mobile fleets or approaches")
    left, right = lanes
    return {"hold": [], "left": [(f["fleet_id"], left) for f in ready],
            "right": [(f["fleet_id"], right) for f in ready],
            "split": [(f["fleet_id"], lanes[j % 2]) for j, f in enumerate(ready)]}


def measure(row, ids):
    forces = military_fleets(row)
    ships = {ship["ship_id"] for f in forces for ship in f["ships"]}
    if sum(f["ship_count"] for f in forces) != len(ships):
        raise ValueError("incomplete ship identities")
    return dict(remaining=len(ids & ships), added=len(ships-ids),
                power=round(sum(f["military_power"] for f in forces), 2),
                located_power=round(sum(f["military_power"] for f in forces
                                        if f["system_id"] < 0xffffffff), 2),
                engaged=any(f["in_combat"] for f in forces),
                unlocated=any(f["system_id"] == 0xffffffff for f in forces))


def rollout(s, m, savedir, plan, days, out, root, reverse=False):
    cid, enemy, home = m["cid"], m["enemy"], m["home"]
    lanes = m["lanes"]
    name = m["tag"]+".sav"
    save = savedir/name
    if not save.exists():
        shutil.copy2(root/name, save)
    if hashlib.sha256(save.read_bytes()).hexdigest() != m["sha256"]:
        raise ValueError("wrong save")
    load_branch(s, FOLDER+name, m["day"])
    if reverse:
        cid, enemy = enemy, cid
        s.console(f"play {cid}")
        deadline = time.monotonic()+10
        while s.hello()["player_country_id"] != cid:
            if time.monotonic() > deadline:
                raise TimeoutError("side switch")
            s.observe([cid])
    obs = s.observe([cid, enemy])
    if (s.hello()["player_country_id"] != cid or not obs[cid]["war"]["at_war"]
            or fingerprint(obs) != m["forces"]):
        raise ValueError(("reload mismatch", fingerprint(obs)))
    writer = RunWriter(out, binary=False)
    j = DecisionJournal(writer)
    ids = {c: {ship["ship_id"] for f in military_fleets(row) for ship in f["ships"]}
           for c, row in obs.items()}
    totals = dict(battle_days=0, lost_contact_days=0, home_pressure_days=0)
    confirmed, arrived = set(), set()
    try:
        for t in range(days+1):
            if t:
                advance(s)
                obs = s.observe([cid, enemy])
            own, foe = obs[cid], obs[enemy]
            if not own["war"]["at_war"]:
                raise RuntimeError("war ended before horizon")
            snap = j.log_observation(own, s.cur_day)
            j.log_teacher(foe, s.cur_day)
            us, them = measure(own, ids[cid]), measure(foe, ids[enemy])
            base_power = {c: {k: f["military_power"] for k, f in stations(row).items()}
                          for c, row in obs.items()}
            writer.append_jsonl("evaluation.jsonl", dict(day=s.cur_day, us=us, enemy=them,
                                                         bases=base_power))
            if not t:
                candidates = (attacks if reverse else plans)(snap, home, lanes)
                orders = dict(candidates[plan])
                visible_bases = {f["system_id"]: f["military_power"] for f in own["foreign_fleets"]
                                 if f["ship_class"] == BASE and f["system_id"] in known_system_ids(own)
                                 and f["owner_id"] == enemy}
                writer.append_jsonl("decision.jsonl", dict(day=s.cur_day, candidates=candidates,
                                    plan=plan, bases=visible_bases, history_end=s.cur_day))
                for fid, dest in orders.items():
                    response = result_summary(s.ec.execute_by_name("move_fleet",
                                              [(0, cid), (0, fid), (0, dest), (0, 0)]))
                    writer.append_jsonl("receipts.jsonl", dict(fid=fid, destination=dest, **response))
                    if not response["accepted"]:
                        raise RuntimeError(response)
                continue
            for f in snap["fleets"]:
                fid = f["fleet_id"]
                if fid not in orders:
                    continue
                if f["system_id"] == orders[fid]:
                    arrived.add(fid)
                if any(o.get("type") == "move_fleet" and o.get("ref_id") == orders[fid]
                       for o in f["orders"]):
                    confirmed.add(fid)
            totals["battle_days"] += int(us["engaged"] or them["engaged"])
            totals["lost_contact_days"] += int(them["unlocated"])
            totals["home_pressure_days"] += int(any(f["system_id"] == home
                for f in military_fleets(own if reverse else foe)))
        if set(orders) != confirmed | arrived:
            raise RuntimeError(("unverified movement", orders, confirmed, arrived))
        return dict(tag=m["tag"], sha256=m["sha256"], plan=plan, cid=cid, enemy_id=enemy,
                    days=days, orders=len(orders),
                    confirmed=len(confirmed), arrived=len(arrived), us=us, enemy=them,
                    initial=[len(ids[cid]), len(ids[enemy])], bases=base_power, **totals)
    finally:
        writer.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("savedir", type=Path)
    ap.add_argument("--worker", type=int, required=True)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--days", type=int, default=150)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--reverse", action="store_true")
    args = ap.parse_args()
    if not 0 <= args.worker < args.workers or min(args.days, args.repeats) < 1:
        ap.error("invalid schedule")
    s = GameSession(speed=5)
    nodes = sorted(args.root.glob("front_*.json"))
    failures = 0
    jobs = itertools.product(nodes, range(args.repeats), ATTACKS if args.reverse else PLANS)
    prefix = "reverse" if args.reverse else "runs"
    for n, (node, repeat, plan) in enumerate(jobs):
        if (n + (repeat if args.reverse else 0)) % args.workers != args.worker:
            continue
        m = json.loads(node.read_text())
        out = args.root/f"{prefix}_{args.days}"/m["tag"]/f"{plan}_{repeat}"
        result = out/"result.json"
        if result.exists():
            continue
        if args.limit is not None and args.limit <= 0:
            break
        print("START", out, flush=True)
        try:
            row = rollout(s, m, args.savedir, plan, args.days, out, args.root, args.reverse)
            row.update(repeat=repeat, worker=args.worker)
            tmp = result.with_suffix(".tmp")
            tmp.write_text(json.dumps(row))
            tmp.replace(result)
            print("DONE", out, row, flush=True)
        except Exception:
            failures += 1
            traceback.print_exc()
            if failures >= 2:
                raise
        if args.limit is not None:
            args.limit -= 1
    if failures:
        raise RuntimeError(f"{failures} branches failed")


if __name__ == "__main__":
    main()
