"""Early campaign fixture for the stock 2200.01.11 map, in an isolated instance."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import time
import zipfile

from ..common.harness import GameSession
from .branching import load_branch
from .collect_defense import FOLDER
from .fronts import advance, stations
from .policy import military_fleets
from .scenario import spawn

SIDES = (0, 2)
TECH = ("tech_shields_2", "tech_ship_armor_2", "tech_lasers_2")


def environment(systems, game):
    # Only the class component. Do not substitute this for final combat modifiers.
    path = Path(game)/"common/star_classes/00_star_classes.txt"
    text = re.sub(r"#.*", "", path.read_text(encoding="utf-8-sig"))
    classes = {}
    for name, body in re.findall(r"(?ms)^(sc_\w+)\s*=\s*\{(.*?)^\}", text):
        block = re.search(r"(?m)^\s*modifier\s*=\s*\{([^{}]*)\}", body)
        classes[name] = {k: float(v) for k, v in re.findall(
            r"(\w+)\s*=\s*(-?[\d.]+)", block[1])} if block else {}
    return {x["system_id"]: dict(star_class=x["star_class"],
                                   class_modifiers=classes.get(x["star_class"]),
                                   effective_modifiers=None) for x in systems}


def fund(s, monthly):
    for cid, alloys in monthly.items():
        s.console(f"effect event_target:fw_owner{int(cid)} = {{ add_resource = {{ "
                  f"alloys = {int(alloys)} }} }}")


def deploy(s, cid, location, count, trait):
    before = s.observe([cid])[cid]
    old = {f["fleet_id"] for f in military_fleets(before)}
    leaders = {l["leader_id"] for l in before["leaders"]}
    s.console(f"effect event_target:{location} = {{ system_star = {{ save_global_event_target_as = fw_star }} }}")
    s.console("effect create_leader = { class = commander species = owner_main_species "
              f"name = random skill = 2 traits = {{ trait = {trait} }} }}")
    s.console(spawn(location, count, "fw_star", 65))
    advance(s)
    after = s.observe([cid])[cid]
    f, = [f for f in military_fleets(after) if f["fleet_id"] not in old]
    leader, = [l for l in after["leaders"] if l["leader_id"] not in leaders and trait in l["traits"]]
    result = s.ec.execute_by_name("assign_leader", [(0, v) for v in
                                  (cid, leader["leader_id"], 2, f["fleet_id"])])
    if not result["ok"]:
        raise RuntimeError(result)
    advance(s)
    return f["fleet_id"], leader["leader_id"]


def owner_bases(s, cid):
    if s.hello()["player_country_id"] != cid:
        raise ValueError("base inspection requires owner perspective")
    bases = {sid: s.get_system(sid)["starbase"] for sid in stations(s.observe([cid])[cid])}
    if not all(b and b["owner_id"] == cid for b in bases.values()):
        raise ValueError(("missing base metadata", bases))
    return bases


def setup(s, scale):
    load_branch(s, FOLDER+"2200.01.11.sav", 792010)
    s.console("communications")
    for cid in SIDES:
        if cid:
            s.console(f"play {cid}")
            advance(s)
        s.console(f"effect save_global_event_target_as = fw_owner{cid} capital_scope = {{ "
                  f"solar_system = {{ save_global_event_target_as = fw_cap{cid} }} }}")
        for tech in TECH:
            s.console("research_technology "+tech)
        s.console("effect add_resource = { alloys = 1200 energy = 2000 minerals = 1000 }")
        advance(s, 2)
    # The two capitals are four jumps apart. Preserve the natural lanes.
    for cid in SIDES:
        other = 2-cid
        s.console(f"effect event_target:fw_cap{cid} = {{ random_neighbor_system = {{ "
                  "limit = { any_neighbor_system = { any_neighbor_system = { any_neighbor_system = { "
                  f"is_same_value = event_target:fw_cap{other} }} }} }} }} "
                  f"save_global_event_target_as = fw_arm{cid} create_starbase = {{ "
                  f"owner = event_target:fw_owner{cid} size = starbase_starport module = shipyard }} }} }}")
        advance(s)
        s.console(f"effect event_target:fw_cap{cid} = {{ random_neighbor_system = {{ "
                  f"limit = {{ NOT = {{ is_same_value = event_target:fw_arm{cid} }} }} "
                  f"save_global_event_target_as = fw_side{cid} create_starbase = {{ "
                  f"owner = event_target:fw_owner{cid} size = starbase_outpost }} }} }}")
        advance(s)
    s.console("effect event_target:fw_arm0 = { random_neighbor_system = { "
              "limit = { any_neighbor_system = { is_same_value = event_target:fw_arm2 } } "
              "create_starbase = { owner = event_target:fw_owner0 size = starbase_outpost } } }")
    advance(s, 2)
    deployments, bases = {}, {}
    for cid in (2, 0):
        if not cid:
            s.console("play 0")
            advance(s)
        n = 6 + (scale if cid == 0 else -scale)
        deployments[cid] = [deploy(s, cid, f"fw_arm{cid}", n, "leader_trait_aggressive"),
                            deploy(s, cid, f"fw_side{cid}", 5, "leader_trait_fleet_logistician")]
        bases[cid] = owner_bases(s, cid)
    s.console("war 0 2 wg_humiliation")
    advance(s, 2)
    obs = s.observe(SIDES)
    areas = {c: sorted(stations(o)) for c, o in obs.items()}
    systems = obs[0]["galaxy"]["systems"]
    borders = [(x["system_id"], y) for x in systems if x["system_id"] in areas[0]
               for y in x["lanes"] if y in areas[2]]
    if not borders or len(areas[0]) != 4 or len(areas[2]) != 3 or not obs[0]["war"]["at_war"]:
        raise ValueError((areas, borders))
    report = dict(day=s.cur_day, borders=borders, areas=areas, requested_tech=TECH,
                  monthly_alloy_bonus={0: 50+10*scale, 2: 50-10*scale}, countries={})
    for c, o in obs.items():
        leaders = [l for l in o["leaders"] if l["class_key"] == "commander"]
        if not all(any(l["leader_id"] == lid and l["target_id"] == fid
                       and l["assignment_type"] == 2 for l in leaders) for fid, lid in deployments[c]):
            raise ValueError((deployments[c], leaders))
        report["countries"][c] = dict(leaders=leaders, resources=o["resources"],
            fleets=[[f["fleet_id"], f["system_id"], f["ship_count"]] for f in military_fleets(o)],
            bases=bases[c])
    return report, environment(systems, os.environ["LE_GAMEDIR"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("savedir", type=Path)
    ap.add_argument("--advantage", type=int, choices=(-3, 0, 3), default=0)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    tag = f"campaign_early_{args.advantage+3}"
    save = args.savedir/(tag+".sav")
    if save.exists() or (args.out/save.name).exists():
        raise FileExistsError(save)
    s = GameSession(speed=5)
    spec, env = setup(s, args.advantage)
    print(spec, flush=True)
    if not s.ec.savegame(tag).get("ok"):
        raise RuntimeError("save failed")
    deadline = time.monotonic()+30
    while not zipfile.is_zipfile(save):
        if time.monotonic() > deadline:
            raise TimeoutError(save)
        s.observe([0])
    shutil.copy2(save, args.out/save.name)
    (args.out/(tag+".json")).write_text(json.dumps(spec, indent=2))
    (args.out/(tag+"_systems.json")).write_text(json.dumps(env, indent=2))
    print("SAVED", tag, len(env), flush=True)


if __name__ == "__main__":
    main()
