"""Generate two occupied approaches to a capital in isolated exercise instances."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import time
import zipfile

from ..common.harness import GameSession
from ..common.dataset import RunWriter
from .branching import load_branch
from .collect_defense import FOLDER
from .policy import military_fleets
from .scenario import spawn
from .tracking import DecisionJournal

FRONTS = [(0, 1), (1, 2), (3, 4), (0, 4), (1, 3), (3, 2)]
BASE = "shipclass_starbase"


def stations(obs):
    return {f["system_id"]: f for f in obs["fleets"] if f["ship_class"] == BASE}


def fingerprint(obs):
    return sorted([c, f["fleet_id"], f["system_id"], f["ship_count"],
                   sorted(ship["ship_id"] for ship in f.get("ships", [])),
                   [[o.get("type"), o.get("ref_id")] for o in f.get("orders", [])]]
                  for c, row in obs.items()
                  for f in military_fleets(row) + list(stations(row).values()))


def advance(s, n=1):
    target = s.cur_day+n
    for _ in range(3):
        actual = s.advance(target-s.cur_day)
        if actual == target:
            return
        if actual > target:
            break
        s.dismiss_events()
    raise RuntimeError(f"unexpected calendar step {actual}, expected {target}")


def setup(s, index):
    cid, enemy = FRONTS[index]
    load_branch(s, FOLDER+"2200.01.11.sav", 792010)
    if cid:
        s.console(f"play {cid}")
        advance(s)
    s.console("communications")
    home, = stations(s.observe([cid])[cid])
    s.console("effect capital_scope = { solar_system = { "
              "system_star = { save_global_event_target_as = fw_home } "
              "random_neighbor_system = { save_global_event_target_as = fw_lane "
              "system_star = { save_global_event_target_as = fw_gate } } "
              "random_neighbor_system = { limit = { NOT = { is_same_value = event_target:fw_lane } } "
              "save_global_event_target_as = fw_lane2 system_star = { save_global_event_target_as = fw_alt } } } }")
    s.console(f"play {enemy}")
    advance(s)
    rear, = stations(s.observe([enemy])[enemy])
    if index >= 3:
        s.console("research_technology tech_starbase_3")
        advance(s, 2)
    s.console("effect save_global_event_target_as = fw_invader")
    sizes = ["outpost", "starport" if index < 3 else "starhold"]
    for lane, size in zip(["fw_lane", "fw_lane2"], sizes):
        s.console(f"effect event_target:{lane} = {{ create_starbase = {{ "
                  f"owner = event_target:fw_invader size = starbase_{size} }} }}")
    advance(s, 2)
    s.console(f"play {cid}")
    advance(s)
    both = s.observe([cid, enemy])
    neighbors = next(x["lanes"] for x in both[cid]["galaxy"]["systems"] if x["system_id"] == home)
    bases = stations(both[enemy])
    lanes = sorted(set(bases)-{rear}, key=lambda x: bases[x]["fleet_id"])
    if len(lanes) != 2 or not set(lanes) <= set(neighbors):
        raise ValueError(("expected two occupied approaches", lanes, neighbors))
    s.console(f"war {cid} {enemy} wg_humiliation")
    advance(s, 2)
    for j, n in enumerate([(8, 10, 13)[index % 3], 8+index]):
        s.console(spawn(f"Guard{j}", n, "fw_home", (37*index+170*j)%360))
    advance(s)
    s.console(f"play {enemy}")
    advance(s)
    for j, gate in enumerate(["fw_gate", "fw_alt"]):
        s.console(spawn(f"Wing{j}", (5+index, 7-index%3)[j], gate, (50+173*j+index*19)%360))
    advance(s)
    s.console(f"play {cid}")
    advance(s)
    both = s.observe([cid, enemy])
    if (not both[cid]["war"]["at_war"] or len(military_fleets(both[cid])) < 3
            or not set(lanes) <= {f["system_id"] for f in military_fleets(both[enemy])}):
        raise RuntimeError(fingerprint(both))
    return dict(index=index, cid=cid, enemy=enemy, home=home, lanes=lanes, sizes=sizes,
                initial_base_power=[bases[x]["military_power"] for x in lanes])


def generate(root, index, savedir):
    s = GameSession(speed=5)
    spec = setup(s, index)
    print(spec, flush=True)
    writer = RunWriter(root/f"history_{index}", binary=False)
    journal = DecisionJournal(writer)
    for step in range(41):
        obs = s.observe([spec["cid"], spec["enemy"]])
        journal.log_observation(obs[spec["cid"]], s.cur_day)
        journal.log_teacher(obs[spec["enemy"]], s.cur_day)
        if step in (0, 40):
            tag = f"front_v2_{index}_{step}"
            if s.hello()["player_country_id"] != spec["cid"]:
                raise RuntimeError("unexpected player")
            save = savedir/(tag+".sav")
            if save.exists():
                raise FileExistsError(save)
            if not s.ec.savegame(tag).get("ok"):
                raise RuntimeError("save failed")
            meta = dict(spec, tag=tag, day=s.cur_day, step=step, forces=fingerprint(obs))
            deadline = time.monotonic()+30
            while not zipfile.is_zipfile(save):
                if time.monotonic() > deadline:
                    raise TimeoutError(save)
                s.observe([spec["cid"]])
            with zipfile.ZipFile(save) as z:
                if z.testzip() or "gamestate" not in z.namelist():
                    raise ValueError("invalid save")
            target = root/(tag+".sav")
            if target.exists():
                raise FileExistsError(target)
            shutil.copy2(save, target)
            meta["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
            (root/(tag+".json")).write_text(json.dumps(meta, indent=2))
            print("SAVED", tag, flush=True)
        if step < 40:
            advance(s)
    writer.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("index", type=int, choices=range(len(FRONTS)))
    ap.add_argument("savedir", type=Path)
    args = ap.parse_args()
    generate(args.root, args.index, args.savedir)
