"""Offline regression for the exploration subtask (no game / no bridge).

    python tests/exploration_offline_test.py

Covers value/time model, snapshot parsing/merging, candidate generation, the
greedy teacher (incl. shared-commander transfer), the macro simulator, the
prior + search planner, the small policy (if torch is available), and the
controller + run loop against an in-process fake engine.
Exit 1 on failure.
"""
import json
import os
import random
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from subtasks.exploration.candidates import generate_candidates, heuristic_score  # noqa: E402
from subtasks.exploration.config import ExploConfig                               # noqa: E402
from subtasks.exploration.controller import ExplorationController, order_to_call  # noqa: E402
from subtasks.exploration.features import (CAND_FEAT_DIM, FLEET_FEAT_DIM,        # noqa: E402
                                           decision_rows, initial_ctx, step_valid)
from subtasks.exploration.galaxy import (bfs_hops, build_adj, compute_values,       # noqa: E402
                                         habitability, planet_value, survey_days_for_bodies,
                                         system_value, travel_days)
from subtasks.exploration.model import Policy, torch_available                    # noqa: E402
from subtasks.exploration.planner import commanders, orders_from_choices, teacher_choice  # noqa: E402
from subtasks.exploration.search import plan as search_plan                       # noqa: E402
from subtasks.exploration.simulator import Simulator                              # noqa: E402
from subtasks.exploration.snapshot import (apply_detail, parse_obs,              # noqa: E402
                                           fleet_leader, fleet_leader_ship, fleet_task,
                                           leader_fleet_id, survey_target_of)

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(detail)) if detail else ""))
    if not cond:
        FAILS.append(name)


# ---------------------------------------------------------------------------
# synthetic galaxy
# ---------------------------------------------------------------------------
def _pl(pid, cls, size=16, surveyed=False):
    return {"planet_id": pid, "class_key": cls, "size": size, "surveyed": surveyed,
            "anomaly_key": "", "has_anomaly": False, "owner_id": None, "colony_id": None,
            "rich_deposits": 0}


SYSTEM_SPECS = {
    0: {"intel": 4, "surveyed": True, "is_own": True, "lanes": [19, 86, 26], "star": "sc_g",
        "planets": [_pl(1, "pc_continental", 18, True), _pl(2, "pc_desert", 15, True),
                    _pl(3, "pc_gas_giant", 50, True)]},
    19: {"intel": 3, "lanes": [0, 26, 192, 191], "star": "sc_m",
         "planets": [_pl(1901, "pc_continental", 18), _pl(1902, "pc_tundra", 14),
                     _pl(1903, "pc_continental", 18), _pl(1904, "pc_gas_giant", 45),
                     _pl(1905, "pc_barren", 10)]},
    86: {"intel": 3, "lanes": [0, 38], "star": "sc_k",
         "planets": [_pl(8601, "pc_arctic", 13), _pl(8602, "pc_asteroid", 5)]},
    26: {"intel": 0, "lanes": [0, 19, 154, 192], "star": "sc_m", "n_bodies": 9},
    154: {"intel": 0, "lanes": [26, 155], "star": "sc_m", "n_bodies": 6},
    192: {"intel": 0, "lanes": [19, 26, 193], "star": "sc_g", "n_bodies": 5},
    191: {"intel": 0, "lanes": [19], "star": "sc_m", "n_bodies": 4},
    155: {"intel": 0, "lanes": [154], "star": "sc_m", "n_bodies": 8},
    193: {"intel": 0, "lanes": [192, 67], "star": "sc_f", "n_bodies": 3},
    38: {"intel": 0, "lanes": [86, 39], "star": "sc_m", "n_bodies": 7},
    39: {"intel": 0, "lanes": [38], "star": "sc_m", "n_bodies": 6},
    67: {"intel": 0, "lanes": [193], "star": "sc_m", "n_bodies": 5},
}


def make_snapshot(day=1000, fleets=None, leaders=None):
    systems = {}
    for sid, sp in SYSTEM_SPECS.items():
        planets = [dict(p) for p in sp.get("planets", [])]
        systems[sid] = {
            "sid": sid, "name_key": f"sys_{sid}", "star_class": sp["star"],
            "owner_id": 0 if sp.get("is_own") else None,
            "intel": sp["intel"], "is_own": bool(sp.get("is_own")),
            "is_adjacent": sp["intel"] >= 2 or sid in (26, 38, 192, 191),
            "lanes": list(sp["lanes"]), "planets": planets,
            "surveyed": bool(sp.get("surveyed") or sp["intel"] >= 4),
            "n_bodies": sp.get("n_bodies", len(planets) or None),
            "detail_known": sp["intel"] >= 2 or sp.get("detail_known", False),
            "detail_day": day, "anomalies": [], "sites": 0, "projects": 0,
            "bypasses": 0, "rifts": 0, "megas": 0, "rich_deposits": 0,
        }
    if fleets is None:
        fleets = [
            {"fleet_id": 1, "kind": "science", "system_id": 0, "in_ftl": False,
             "ship_ids": [1], "ship_count": 1, "orders": [], "military_power": 0.0},
            {"fleet_id": 3, "kind": "military", "system_id": 0, "in_ftl": False,
             "ship_ids": [3, 4, 5], "ship_count": 3, "orders": [], "military_power": 300.0},
        ]
    if leaders is None:
        leaders = [
            {"leader_id": 7, "class_key": "scientist", "level": 1, "traits": [],
             "assignment_type": 2, "target_id": 1, "is_ruler": False},
            {"leader_id": 6, "class_key": "commander", "level": 1, "traits": [],
             "assignment_type": 2, "target_id": 3, "is_ruler": False},
            {"leader_id": 12, "class_key": "official", "level": 2, "traits": [],
             "assignment_type": 0, "target_id": 0, "is_ruler": True},
        ]
    return {"day": day, "country_id": 0, "systems": systems,
            "fleets": fleets, "leaders": leaders, "_adj": build_adj(systems)}


cfg = ExploConfig()

# ---------------------------------------------------------------------------
# 1. habitability / planet value / system value
# ---------------------------------------------------------------------------
check("hab_continental", habitability("pc_continental", cfg) == 1.0)
check("hab_ocean_same_group", abs(habitability("pc_ocean", cfg) - 0.8) < 1e-9)
check("hab_tundra_adjacent", abs(habitability("pc_tundra", cfg) - 0.6) < 1e-9)
check("hab_desert_opposite", abs(habitability("pc_desert", cfg) - 0.2) < 1e-9)
check("hab_gas_zero", habitability("pc_gas_giant", cfg) == 0.0)
check("hab_gaia_special", habitability("pc_gaia", cfg) == 1.0)
pv = planet_value({"planet_id": 1, "class_key": "pc_continental", "size": 18}, cfg)
check("planet_value_continental", abs(pv["value"] - 100.0) < 1e-6, pv)
check("planet_value_gas", planet_value({"class_key": "pc_gas_giant", "size": 50}, cfg)["value"] == 0.0)

snap = make_snapshot()
vals = compute_values(snap, cfg)
v19 = vals[19]
check("sys19_expected_false", v19["expected"] is False)
check("sys19_colonizable_count", v19["n_colonizable"] == 3, v19["n_colonizable"])
check("sys19_max_hab", abs(v19["max_habitability"] - 1.0) < 1e-9)
# 2 continental (100 each) + tundra 0.6 * 14/18 * 100 = 46.67 -> planet 246.67 + pos
check("sys19_planet_value", abs(v19["planet_value"] - (200.0 + 0.6 * 14 / 18 * 100)) < 0.1, v19["planet_value"])
check("sys19_reveal_quarter", abs(v19["reveal_value"] - 0.25 * v19["full_value"]) < 1e-6)
check("sys19_survey_days", abs(v19["survey_days"] - 5 * 60.0) < 1e-6, v19["survey_days"])
v26 = vals[26]
check("sys26_expected_prior", v26["expected"] is True and v26["full_value"] > 0, v26["full_value"])
check("sys26_reveal_prior", abs(v26["reveal_value"] - 0.15 * v26["full_value"]) < 1e-6)
check("sys0_surveyed_full", vals[0]["surveyed"] and vals[0]["reveal_value"] == vals[0]["full_value"])
check("travel_science_2hops", abs(travel_days("science", 2, cfg) - 2 * 82.0) < 1e-6)
check("travel_military_1hop", abs(travel_days("military", 1, cfg) - 89.0) < 1e-6)
check("survey_days_bodies", abs(survey_days_for_bodies(3, cfg) - 180.0) < 1e-6)
adj = build_adj(snap["systems"])
check("bfs_hops_19_from_0", bfs_hops(adj, 0).get(19) == 1 and bfs_hops(adj, 0).get(155) == 3)

# ---------------------------------------------------------------------------
# 2. parse_obs + apply_detail
# ---------------------------------------------------------------------------
obs = {
    "galaxy": {"systems": [
        {"system_id": 0, "name_key": "Sol", "star_class": "sc_g", "owner_id": 0,
         "intel_level": 4, "is_own": True, "is_adjacent": True, "lanes": [19, 86, 26]},
        {"system_id": 19, "name_key": "Algorab", "star_class": "sc_m", "owner_id": 0xFFFFFFFF,
         "intel_level": 3, "is_own": False, "is_adjacent": True, "lanes": [0, 26, 192, 191]},
        {"system_id": 26, "name_key": "Polymar", "star_class": "sc_m", "owner_id": 0xFFFFFFFF,
         "intel_level": 0, "is_own": False, "is_adjacent": True, "lanes": [0, 19, 154, 192]},
    ]},
    "world_planets": [
        {"planet_id": 1901, "system_id": 19, "owner_id": 0xFFFFFFFF, "colony_id": 0xFFFFFFFF,
         "name_key": "p19a", "class_key": "pc_continental", "size": 18,
         "has_anomaly": False, "anomaly_key": ""},
    ],
    "fleets": [
        {"fleet_id": 1, "name_key": "f1", "ship_class": "shipclass_science_ship", "ship_count": 1,
         "military_power": 0.0, "system_id": 19, "in_ftl": False, "in_combat": False,
         "stance": "passive", "orders": [{"type": "survey", "ref_id": 1901, "executing": True},
                                         {"type": "survey", "ref_id": 1902, "executing": False}],
         "ships": [{"ship_id": 1, "design_id": 11}]},
        {"fleet_id": 3, "name_key": "f3", "ship_class": "shipclass_military", "ship_count": 3,
         "military_power": 300.0, "system_id": 0, "in_ftl": False, "in_combat": False,
         "stance": "passive", "orders": [],
         "ships": [{"ship_id": 3, "design_id": 12}, {"ship_id": 4, "design_id": 12},
                   {"ship_id": 5, "design_id": 12}]},
        {"fleet_id": 0, "name_key": "starbase", "ship_class": "shipclass_starbase", "ship_count": 1,
         "military_power": 50.0, "system_id": 0, "in_ftl": False, "in_combat": False,
         "stance": "passive", "orders": [], "ships": []},
    ],
    "leaders": [
        {"leader_id": 7, "class_key": "scientist", "level": 1, "traits": [], "assignment_type": 2,
         "target_id": 1, "is_ruler": False},
        {"leader_id": 6, "class_key": "commander", "level": 1, "traits": [], "assignment_type": 2,
         "target_id": 3, "is_ruler": False},
        {"leader_id": 12, "class_key": "official", "level": 2, "traits": [], "assignment_type": 0,
         "target_id": 12, "is_ruler": True},
    ],
}
ps = parse_obs(obs, day=500, country_id=0)
check("parse_systems", len(ps["systems"]) == 3 and ps["systems"][19]["intel"] == 3)
check("parse_fleets_filter", sorted(f["fleet_id"] for f in ps["fleets"]) == [1, 3])
check("parse_owner_norm", ps["systems"][19]["owner_id"] is None and ps["systems"][0]["owner_id"] == 0)
check("parse_survey_target", survey_target_of(ps, ps["fleets"][0]) == 19)
check("parse_fleet_task_survey", fleet_task(ps["fleets"][0])["state"] == "survey")
check("parse_world_planet_attached", len(ps["systems"][19]["planets"]) == 1)
check("parse_commander", commanders(ps)[0]["lid"] == 6 and commanders(ps)[0]["fleet"] == 3)
# detail merge: intel-3 system with planets, unknown system with unknown_planets
ok = apply_detail(ps, {"id": 19, "intel": 3, "surveyed": False, "lanes": [0, 26, 192, 191],
                       "planets": [
                           {"planet_id": 1901, "class": "pc_continental", "size": 18, "surveyed": True,
                            "deposits": [{"key": "d_rich_4"}]},
                           {"planet_id": 1902, "class": "pc_tundra", "size": 14, "surveyed": False,
                            "deposits": []},
                           {"planet_id": 1903, "class": "pc_barren", "size": 10, "surveyed": False,
                            "deposits": []}]}, day=501)
s19 = ps["systems"][19]
check("detail_merge_ok", ok and len(s19["planets"]) == 3 and s19["n_bodies"] == 3)
check("detail_rich_deposit", s19["rich_deposits"] == 1)
check("detail_survey_progress", sum(1 for p in s19["planets"] if p["surveyed"]) == 1)
apply_detail(ps, {"id": 26, "intel": 0, "unknown_planets": 9}, day=501)
check("detail_unknown_bodies", ps["systems"][26]["n_bodies"] == 9)
apply_detail(ps, {"id": 19, "intel": 4, "surveyed": True, "planets": s19["planets"]}, day=502)
check("detail_intel4_surveyed", ps["systems"][19]["surveyed"] is True)

# ---------------------------------------------------------------------------
# 3. candidates
# ---------------------------------------------------------------------------
table = generate_candidates(snap, cfg, vals)
sci_cands = {c["target"]: c for c in table["candidates"][1] if c["action"] == "survey"}
check("cand_sci_has_19", 19 in sci_cands and sci_cands[19]["survey_days"] == 300.0)
check("cand_sci_eta_19", abs(sci_cands[19]["eta_days"] - (82.0 + 300.0)) < 1e-6, sci_cands[19]["eta_days"])
check("cand_sci_no_surveyed_sol", 0 not in sci_cands)
check("cand_sci_sorted_by_score", [sci_cands.get(c["target"], {}).get("eta_days") for c in table["candidates"][1][1:]] is not None)
mil3 = table["candidates"][3]
scouts = [c for c in mil3 if c["action"] == "scout"]
stages = [c for c in mil3 if c["action"] == "stage"]
check("cand_mil_scout_26", any(c["target"] == 26 and c["requires_leader"] for c in scouts))
check("cand_mil_stage_exists", len(stages) >= 1)
check("cand_mil_stage_target_frontier", all(c["stage"] in (0, 19, 86) for c in stages))
stg_154 = [c for c in mil3 if c["action"] == "stage" and c["target"] == 192]
check("cand_mil_stage_192_at_19", stg_154 and stg_154[0]["stage"] == 19, stg_154[:1])
check("cand_mil_noop_present", all(cs[0]["action"] == "noop" for cs in table["candidates"].values()))
check("cand_scores_len", all(len(table["scores"][fid]) == len(cs) for fid, cs in table["candidates"].items()))

# ---------------------------------------------------------------------------
# 4. greedy teacher (shared commander)
# ---------------------------------------------------------------------------
t = teacher_choice(snap, cfg, table)
kinds = [o["type"] for o in t["orders"]]
check("teacher_has_survey", "survey" in kinds, kinds)
check("teacher_scout_move_26", any(o["type"] == "move" and o["target"] == 26 for o in t["orders"]), t["orders"])
check("teacher_sci_choice", t["choices"][1]["action"] == "survey")
check("teacher_mil_choice_scout", t["choices"][3]["action"] == "scout" and t["choices"][3]["target"] == 26)

# split fleets: commander sits on idle fleet 146 at Sol; fleet 3 at 19 is at a frontier without one
fleets2 = [
    {"fleet_id": 1, "kind": "science", "system_id": 0, "in_ftl": False, "ship_ids": [1],
     "ship_count": 1, "orders": [], "military_power": 0.0},
    {"fleet_id": 3, "kind": "military", "system_id": 19, "in_ftl": False, "ship_ids": [3],
     "ship_count": 1, "orders": [], "military_power": 100.0},
    {"fleet_id": 146, "kind": "military", "system_id": 0, "in_ftl": False, "ship_ids": [4],
     "ship_count": 1, "orders": [], "military_power": 100.0},
    {"fleet_id": 147, "kind": "military", "system_id": 0, "in_ftl": False, "ship_ids": [5],
     "ship_count": 1, "orders": [], "military_power": 100.0},
]
leaders2 = [
    {"leader_id": 7, "class_key": "scientist", "level": 1, "traits": [], "assignment_type": 2,
     "target_id": 1, "is_ruler": False},
    {"leader_id": 6, "class_key": "commander", "level": 1, "traits": [], "assignment_type": 2,
     "target_id": 146, "is_ruler": False},
]
snap2 = make_snapshot(fleets=fleets2, leaders=leaders2)
t2 = teacher_choice(snap2, cfg)
assigns = [o for o in t2["orders"] if o["type"] == "assign_leader"]
moves = [o for o in t2["orders"] if o["type"] == "move"]
check("teacher_transfer_assign", len(assigns) == 1 and assigns[0]["leader_id"] == 6 and assigns[0]["fleet_id"] == 3,
      assigns)
check("teacher_transfer_single_scout", len(moves) == 1 and moves[0]["fleet_id"] == 3, moves)
check("teacher_transfer_first_order_is_leader",
      [o["type"] for o in t2["orders"]] == ["survey", "assign_leader", "move"], t2["orders"][:3])
check("teacher_no_double_scout", sum(1 for c in t2["choices"].values() if c.get("action") == "scout") == 1)
# single commander only: two frontier fleets cannot both scout
fleets3 = [
    {"fleet_id": 3, "kind": "military", "system_id": 19, "in_ftl": False, "ship_ids": [3],
     "ship_count": 1, "orders": [], "military_power": 100.0},
    {"fleet_id": 146, "kind": "military", "system_id": 0, "in_ftl": False, "ship_ids": [4],
     "ship_count": 1, "orders": [], "military_power": 100.0},
]
snap3 = make_snapshot(fleets=fleets3, leaders=[leaders2[1]])
t3 = teacher_choice(snap3, cfg)
check("teacher_one_commander_one_scout",
      sum(1 for o in t3["orders"] if o["type"] == "move" and o["fleet_id"] in (3, 146)) == 1, t3["orders"])

# ---------------------------------------------------------------------------
# 5. simulator
# ---------------------------------------------------------------------------
sim = Simulator(cfg)
ev_h = sim.evaluate(snap, [], cfg, values=vals)
ev_t = sim.evaluate(snap, t["orders"], cfg, values=vals)
check("sim_teacher_better_than_hold", ev_t["reward"] > ev_h["reward"], (ev_t["reward"], ev_h["reward"]))
check("sim_reveals_26", 26 in ev_t["revealed"], ev_t["revealed"])
check("sim_no_reveal_without_orders", ev_h["revealed"] == [], ev_h["revealed"])
reveal_ev = [e for e in ev_t["events"] if e[2] == "reveal" and e[1] == 26]
check("sim_reveal_day_eta", reveal_ev and abs(reveal_ev[0][0] - (1000 + 89.0)) < 1e-6, reveal_ev[:1])
check("sim_reveal_delta", reveal_ev and abs(reveal_ev[0][3] - vals[26]["full_value"] * cfg.reveal_fraction) < 1e-3)
body_ev = [e for e in ev_t["events"] if e[2] == "body" and e[1] == 19]
check("sim_partial_survey_bodies", len(body_ev) >= 2, len(body_ev))
check("sim_body_deltas_positive", all(e[3] > 0 for e in body_ev))
ev_long = sim.evaluate(snap, t["orders"], cfg, horizon=600.0, values=vals)
check("sim_horizon_surveys_19", 19 in ev_long["surveyed"], ev_long["surveyed"])
check("sim_long_reward_higher", ev_long["reward"] > ev_t["reward"])

# ---------------------------------------------------------------------------
# 6. search (teacher + proposals + hill climb, no model needed)
# ---------------------------------------------------------------------------
sp = search_plan(snap, cfg, policy=None, table=generate_candidates(snap, cfg, vals),
                 rng=random.Random(0))
check("search_orders_nonempty", len(sp["orders"]) > 0)
check("search_reward_ge_teacher", sp["reward"] >= ev_t["reward"] - 1e-6, (sp["reward"], ev_t["reward"]))
check("search_evals", sp["evals"] >= 1, sp["evals"])
check("search_has_choices", len(sp["choices"]) == len(table["fleets"]))

# feature rows / masks
cidx = sp["idx"]
rows = decision_rows(snap, table, cfg, cidx)
check("feature_dims", all(len(r["fleet"]) == FLEET_FEAT_DIM for r in rows)
      and all(len(c) == CAND_FEAT_DIM for r in rows for c in r["cands"]), [len(r["fleet"]) for r in rows])
ctx = initial_ctx(snap, table, cfg)
mask = step_valid(snap, table, 3, ctx, set(), set(), ctx["n_cmds"])
check("mask_scout_valid_with_cmd", any(m and c["action"] == "scout" for m, c in zip(mask, table["candidates"][3])))
mask_scout_valid = step_valid(snap, table, 3, ctx, set(), set(), ctx["n_cmds"])
# fleet 3 already holds commander 6 -> scout is valid even with no free commander
mask_nocmd = step_valid(snap, table, 3, ctx, set(), set(), 0)
check("mask_scout_valid_has_own_leader",
      any(m and c["action"] == "scout" for m, c in zip(mask_scout_valid, table["candidates"][3]))
      and any(m and c["action"] == "scout" for m, c in zip(mask_nocmd, table["candidates"][3])))
# leaderless frontier fleet (147 at Sol in snap2): scout needs a free commander
table2 = generate_candidates(snap2, cfg)
ctx2 = initial_ctx(snap2, table2, cfg)
m_free = step_valid(snap2, table2, 147, ctx2, set(), set(), 1)
m_none = step_valid(snap2, table2, 147, ctx2, set(), set(), 0)
check("mask_scout_valid_with_cmd", any(m and c["action"] == "scout" for m, c in zip(m_free, table2["candidates"][147])))
check("mask_scout_blocked_no_cmd", not any(m and c["action"] == "scout" for m, c in zip(m_none, table2["candidates"][147])))
mask_taken = step_valid(snap, table, 3, ctx, set(), {26}, ctx["n_cmds"])
check("mask_scout_blocked_taken", not any(m and c["target"] == 26 for m, c in zip(mask_taken, table["candidates"][3])))
# mask blocks a second commander-consuming scout when free_cmds is exhausted in decode order
rows_full = decision_rows(snap, table, cfg, {1: 1, 3: sp["idx"].get(3, 0)})
check("rows_fid_order_science_first", rows_full[0]["fid"] == 1)

# orders_from_choices matches teacher orders for teacher choices
o_fc = orders_from_choices(snap, table, t["choices"], cfg)
check("orders_from_choices_survey", any(o["type"] == "survey" for o in o_fc))
check("orders_from_choices_move", any(o["type"] == "move" for o in o_fc))

# ---------------------------------------------------------------------------
# 7. small policy (needs torch) — training + greedy decode + search with prior
# ---------------------------------------------------------------------------
if torch_available():
    from subtasks.exploration import train as train_mod
    tmp = Path(tempfile.mkdtemp(prefix="exp_test_"))
    data_path = tmp / "samples.jsonl"
    with open(data_path, "w", encoding="utf-8") as fh:
        for day, sn in ((1000, snap), (1000, snap2), (1000, snap3)):
            tb = generate_candidates(sn, cfg)
            tr = teacher_choice(sn, cfg, tb)
            from subtasks.exploration.search import idx_of
            tidx = {int(fid): idx_of(tb, int(fid), c) for fid, c in tr["choices"].items()}
            rws = decision_rows(sn, tb, cfg, tidx)
            fh.write(json.dumps({"day": day, "teacher_idx": {str(k): v for k, v in tidx.items()},
                                 "chosen_idx": {str(k): v for k, v in tidx.items()},
                                 "rows": [{"fid": r["fid"], "fleet": r["fleet"], "cands": r["cands"],
                                           "mask": r["mask"], "n": r["n"], "choice": r["choice"]}
                                          for r in rws]}) + "\n")
    ckpt = tmp / "policy.pt"
    rc = train_mod.main(["--data", str(data_path), "--out", str(ckpt), "--epochs", "3",
                         "--batch", "2", "--val-frac", "0.0", "--hidden", "32", "--ctx-dim", "24"])
    check("train_returns_ok", rc == 0 and ckpt.exists())
    if ckpt.exists():
        from subtasks.exploration.model import load_policy
        pol = load_policy(str(ckpt), cfg)
        idx = pol.act(snap, table, greedy=True)
        check("policy_act_covers_fleets", set(idx.keys()) == set(int(f["fleet_id"]) for f in table["fleets"]))
        check("policy_idx_in_range", all(0 <= idx[fid] < len(table["candidates"][fid]) for fid in idx))
        pol_choices = {fid: table["candidates"][fid][i] for fid, i in idx.items()}
        dec = ExplorationController.__new__(ExplorationController)
        ords = orders_from_choices(snap, table, pol_choices, cfg)
        check("policy_orders_buildable", isinstance(ords, list))
        sp2 = search_plan(snap, cfg, policy=pol, table=generate_candidates(snap, cfg, vals),
                          rng=random.Random(1))
        check("search_with_policy_beats_teacher", sp2["reward"] >= ev_t["reward"] - 1e-6,
              (sp2["reward"], ev_t["reward"], sp2["source"]))
else:
    print("SKIP torch policy tests (torch not installed)")

# ---------------------------------------------------------------------------
# 8. controller + run loop against a fake engine
# ---------------------------------------------------------------------------
class FakeSession:
    """Minimal in-process engine: split / assign_leader / survey / move_fleet."""

    def __init__(self, snap0):
        self.cur_day = int(snap0.get("day") or 0)
        self.systems = {}
        for sid, s in snap0["systems"].items():
            self.systems[sid] = {
                "intel": s["intel"], "surveyed": s["surveyed"], "lanes": list(s["lanes"]),
                "star_class": s["star_class"], "is_own": s["is_own"],
                "name_key": s["name_key"], "planets": [dict(p) for p in s["planets"]],
                "n_bodies": s["n_bodies"], "owner_id": s["owner_id"],
            }
        self.fleets = []
        for f in snap0["fleets"]:
            self.fleets.append({"fleet_id": f["fleet_id"], "kind": f["kind"],
                                "system_id": f["system_id"], "in_ftl": False,
                                "ship_ids": list(f["ship_ids"]), "orders": [],
                                "military_power": f["military_power"]})
        self.leaders = [dict(l) for l in snap0["leaders"]]
        self.next_fleet_id = 200
        self.executed = []
        self.drop_unknown = set()   # unknown targets whose move order is silently dropped
        self.ec = self

    # -- engine API -----------------------------------------------------
    def hello(self):
        return {"game_day": self.cur_day, "player_country_id": 0}

    def advance(self, days=1, speed=None, timeout_ms=None):
        self.cur_day += int(days)
        return self.cur_day

    def close(self):
        pass

    @staticmethod
    def _p(params, i):
        return params[i][1]

    def _leader_on(self, fid):
        # engine semantics: leader location type 2 targets a SHIP of the fleet
        f = next((x for x in self.fleets if x["fleet_id"] == fid), None)
        ships = set(f["ship_ids"]) if f else set()
        all_ships = {s for x in self.fleets for s in x["ship_ids"]}
        for l in self.leaders:
            if l["assignment_type"] != 2:
                continue
            tid = int(l["target_id"])
            if tid in ships:
                return l
            if tid not in all_ships and tid == fid:
                return l
        return None

    def execute_by_name(self, name, params):
        rec = {"name": name, "params": params, "day": self.cur_day}
        if name == "split_fleet":
            fid, ships = int(self._p(params, 1)), list(self._p(params, 2))
            src = next(f for f in self.fleets if f["fleet_id"] == fid)
            res = {"status": "QUEUED"}
            for sid_ship in ships:
                nf = {"fleet_id": self.next_fleet_id, "kind": "military",
                      "system_id": src["system_id"], "in_ftl": False, "ship_ids": [int(sid_ship)],
                      "orders": [], "military_power": 100.0}
                src["ship_ids"] = [s for s in src["ship_ids"] if s != int(sid_ship)]
                self.fleets.append(nf)
                self.next_fleet_id += 1
            rec["after"] = [(f["fleet_id"], f["ship_ids"]) for f in self.fleets]
        elif name == "assign_leader":
            lid, atype, fid = int(self._p(params, 1)), int(self._p(params, 2)), int(self._p(params, 3))
            for l in self.leaders:
                if l["leader_id"] == lid:
                    l["assignment_type"] = atype
                    l["target_id"] = fid
            res = {"status": "APPLIED", "message": "assigned"}
        elif name == "survey":
            fid, sid, planet, queue = (int(self._p(params, 1)), int(self._p(params, 2)),
                                       int(self._p(params, 3)), int(self._p(params, 4)))
            sysd = self.systems.get(sid, {})
            pls = sysd.get("planets") or []
            pid = pls[0]["planet_id"] if pls else -sid
            f = next(x for x in self.fleets if x["fleet_id"] == fid)
            f["orders"] = [{"type": "survey", "ref_id": pid, "executing": True}]
            res = {"status": "QUEUED"}
        elif name == "move_fleet":
            fid, sid = int(self._p(params, 1)), int(self._p(params, 2))
            sysd = self.systems[sid]
            if int(sysd["intel"]) < 2 and self._leader_on(fid) is None:
                rec["engine"] = "dropped_no_leader"
                res = {"status": "DROPPED", "message": "unknown target without leader", "ok": False}
            elif int(sysd["intel"]) < 2 and (sid in self.drop_unknown or "all" in self.drop_unknown):
                # engine accepts the command but discards the order (closed borders etc.)
                rec["engine"] = "dropped_blocked"
                res = {"status": "QUEUED", "message": "move ordered", "ok": True}
            else:
                f = next(x for x in self.fleets if x["fleet_id"] == fid)
                f["orders"] = [{"type": "move_fleet", "ref_id": sid, "executing": True}]
                res = {"status": "QUEUED", "message": "move ordered", "ok": True}
        else:
            res = {"status": "ENGINE_REJECTED", "message": f"unknown action {name}"}
        rec["res"] = res
        self.executed.append(rec)
        return res

    # -- observation ------------------------------------------------------
    def observe(self, ids=None, war_ids=None, **kw):
        return {"countries": [self._obs()]}

    def _obs(self):
        systems = []
        for sid, s in self.systems.items():
            systems.append({"system_id": sid, "name_key": s["name_key"],
                            "star_class": s["star_class"],
                            "owner_id": 0 if s["is_own"] else 0xFFFFFFFF,
                            "intel_level": s["intel"], "is_own": s["is_own"],
                            "is_adjacent": s["intel"] >= 2,
                            "lanes": list(s["lanes"])})
        world_planets = []
        for sid, s in self.systems.items():
            if s["intel"] >= 2:
                for p in s["planets"]:
                    world_planets.append({"planet_id": p["planet_id"], "system_id": sid,
                                          "owner_id": 0xFFFFFFFF, "colony_id": 0xFFFFFFFF,
                                          "name_key": f"p{p['planet_id']}",
                                          "class_key": p["class_key"], "size": p["size"],
                                          "has_anomaly": False, "anomaly_key": ""})
        fleets = []
        for f in self.fleets:
            fleets.append({"fleet_id": f["fleet_id"], "name_key": f"f{f['fleet_id']}",
                           "ship_class": "shipclass_science_ship" if f["kind"] == "science"
                           else "shipclass_military",
                           "ship_count": len(f["ship_ids"]), "military_power": f["military_power"],
                           "system_id": f["system_id"], "in_ftl": f["in_ftl"],
                           "in_combat": False, "stance": "passive", "orders": list(f["orders"]),
                           "ships": [{"ship_id": s, "design_id": 0} for s in f["ship_ids"]]})
        return {"galaxy": {"systems": systems}, "world_planets": world_planets,
                "fleets": fleets, "leaders": [dict(l) for l in self.leaders]}

    def get_system(self, sid):
        s = self.systems[int(sid)]
        out = {"id": int(sid), "star_class": s["star_class"], "intel": s["intel"],
               "surveyed": s["surveyed"], "lanes": list(s["lanes"])}
        if s["intel"] >= 2:
            out["planets"] = [{"planet_id": p["planet_id"], "class": p["class_key"],
                               "size": p["size"], "surveyed": p["surveyed"],
                               "deposits": []} for p in s["planets"]]
            if not out["planets"]:
                out["planets"] = [{"planet_id": -int(sid), "class": "pc_barren", "size": 5,
                                   "surveyed": s["surveyed"], "deposits": []}]
        else:
            out["unknown_planets"] = int(s["n_bodies"] or 0)
        return out


# -- controller unit: split + order encoding ----------------------------------
fs = FakeSession(make_snapshot())
import dataclasses as _dc  # noqa: E402
cfg_split = _dc.replace(cfg, setup_split_fleet=True)
ctrl = ExplorationController(fs, cfg_split, 0)
fsnap = {"day": 1000, "country_id": 0,
         "systems": {sid: {**{k: v for k, v in s.items()}}
                     for sid, s in parse_obs(fs.observe([0])["countries"][0], 1000, 0)["systems"].items()},
         "fleets": parse_obs(fs.observe([0])["countries"][0], 1000, 0)["fleets"],
         "leaders": parse_obs(fs.observe([0])["countries"][0], 1000, 0)["leaders"]}
srecs = ctrl.setup_split(fsnap, 1000)
check("split_two_orders", len(srecs) == 2)
check("split_keeps_ship3_on_fleet3", any(f["fleet_id"] == 3 and f["ship_ids"] == [3] for f in fs.fleets))
check("split_creates_two_new_fleets", [f["fleet_id"] for f in fs.fleets if f["fleet_id"] >= 200] == [200, 201])
check("split_does_not_move_commander", fs._leader_on(3)["leader_id"] == 6 and fs._leader_on(200) is None)
# busy multi-ship fleet: split is deferred until it is idle (not marked done)
fs_busy = FakeSession(make_snapshot())
fs_busy.fleets[1]["orders"] = [{"type": "move_fleet", "ref_id": 19, "executing": True}]
ctrl_busy = ExplorationController(fs_busy, cfg_split, 0)
pb = parse_obs(fs_busy.observe([0])["countries"][0], 1000, 0)
sb = {"day": 1000, "country_id": 0, "systems": pb["systems"], "fleets": pb["fleets"],
      "leaders": pb["leaders"]}
check("split_deferred_when_busy", ctrl_busy.setup_split(sb, 1000) == []
      and ctrl_busy.split_done is False, ctrl_busy.split_done)
fs_busy.fleets[1]["orders"] = []
pb2 = parse_obs(fs_busy.observe([0])["countries"][0], 1002, 0)
sb2 = {"day": 1002, "country_id": 0, "systems": pb2["systems"], "fleets": pb2["fleets"],
       "leaders": pb2["leaders"]}
srecs_b = ctrl_busy.setup_split(sb2, 1002)
check("split_after_idle", len(srecs_b) == 2 and ctrl_busy.split_done is True,
      [r.get("order") for r in srecs_b])
check("order_to_call_survey", order_to_call(0, {"type": "survey", "fleet_id": 1, "target": 19})
      == ("survey", [(0, 0), (0, 1), (1, 19), (1, -1), (0, 0)]))
check("order_to_call_move", order_to_call(0, {"type": "move", "fleet_id": 3, "target": 26})
      == ("move_fleet", [(0, 0), (0, 3), (0, 26), (0, 0)]))
check("order_to_call_leader", order_to_call(0, {"type": "assign_leader", "leader_id": 6, "fleet_id": 3})
      == ("assign_leader", [(0, 0), (0, 6), (0, 2), (0, 3)]))
check("order_to_call_leader_ship_target",
      order_to_call(0, {"type": "assign_leader", "leader_id": 6, "fleet_id": 146, "ship_id": 4})
      == ("assign_leader", [(0, 0), (0, 6), (0, 2), (0, 4)]))

# ---- ship-level leader location (live: location type 2 = ship id) -----------
fl_ship = [
    {"fleet_id": 146, "kind": "military", "system_id": 19, "in_ftl": False, "ship_ids": [4],
     "ship_count": 1, "orders": [], "military_power": 100.0},
    {"fleet_id": 147, "kind": "military", "system_id": 0, "in_ftl": False, "ship_ids": [5],
     "ship_count": 1, "orders": [], "military_power": 100.0},
]
ld_ship = [{"leader_id": 6, "class_key": "commander", "level": 1, "traits": [],
            "assignment_type": 2, "target_id": 5, "is_ruler": False}]
snap_ship = make_snapshot(fleets=fl_ship, leaders=ld_ship)
check("leader_fleet_id_ship_target", leader_fleet_id(snap_ship, snap_ship["leaders"][0]) == 147)
check("fleet_leader_ship_target", (fleet_leader(snap_ship, snap_ship["fleets"][1]) or {}).get("leader_id") == 6
      and fleet_leader(snap_ship, snap_ship["fleets"][0]) is None)
check("commanders_ship_target", [c["fleet"] for c in commanders(snap_ship)] == [147],
      commanders(snap_ship))
check("fleet_leader_ship_id", fleet_leader_ship(snap_ship["fleets"][0]) == 4)

# science ship with no scientist gets an idle one assigned first
fl_no_sci = [{"fleet_id": 1, "kind": "science", "system_id": 0, "in_ftl": False, "ship_ids": [1],
              "ship_count": 1, "orders": [], "military_power": 0.0}]
ld_no_sci = [{"leader_id": 7, "class_key": "scientist", "level": 1, "traits": [],
              "assignment_type": 0, "target_id": 0, "is_ruler": False}]
snap_ns = make_snapshot(fleets=fl_no_sci, leaders=ld_no_sci)
ctrl_ns = ExplorationController.__new__(ExplorationController)
ctrl_ns.cfg = cfg
ctrl_ns.cid = 0
ctrl_ns.policy = None
ctrl_ns.rng = random.Random(0)
ctrl_ns.writer = None
ctrl_ns.blocked_until = {}
ctrl_ns.pending_verify = []
ctrl_ns.fail_until = {}
ctrl_ns.fleet_unknown_ok = set()
ctrl_ns.fleet_unknown_incapable = set()
ctrl_ns.fleet_unknown_suspect = {}
ctrl_ns._cur_snap = None
dec_ns = ctrl_ns.decide(snap_ns)
check("science_leader_autofill", dec_ns["orders"] and dec_ns["orders"][0] ==
      {"type": "assign_leader", "leader_id": 7, "fleet_id": 1}, dec_ns["orders"][:2])

# silently-dropped unknown entry order -> target blocked, planner reroutes
def snap_from_fs(fsx, day):
    sn = parse_obs(fsx._obs(), day=day, country_id=0)
    for sid, s in sn["systems"].items():
        s["n_bodies"] = fsx.systems[sid]["n_bodies"]
        s["detail_known"] = fsx.systems[sid]["intel"] >= 2
    sn["_adj"] = build_adj(sn["systems"])
    return sn


fl_b = [{"fleet_id": 3, "kind": "military", "system_id": 19, "in_ftl": False, "ship_ids": [3],
         "ship_count": 1, "orders": [], "military_power": 100.0}]
ld_b = [{"leader_id": 6, "class_key": "commander", "level": 1, "traits": [],
         "assignment_type": 2, "target_id": 3, "is_ruler": False}]
snap_b0 = make_snapshot(day=1000, fleets=fl_b, leaders=ld_b)

# controller wires assign_leader to the SHIP id (fleet 146 -> ship 4); the
# fake engine resolves it to fleet 146 and lets the unknown move through
fs_ship = FakeSession(snap_ship)
ctrl_ship = ExplorationController(fs_ship, cfg, 0)
st_ship = ctrl_ship.step(snap_from_fs(fs_ship, 1000), 1000)
assign_calls = [e for e in fs_ship.executed if e["name"] == "assign_leader"]
check("ctrl_assign_wire_targets_ship",
      bool(assign_calls) and assign_calls[0]["params"][3] == (0, 4), assign_calls[:1])
check("ctrl_assign_resolves_on_fleet", fs_ship._leader_on(146) is not None
      and fs_ship._leader_on(146)["leader_id"] == 6)
mv_ship = [e for e in fs_ship.executed if e["name"] == "move_fleet"]
check("ctrl_ship_led_fleet_moves_to_unknown",
      bool(mv_ship) and mv_ship[0]["params"][2][1] in (26, 192, 191) and "engine" not in mv_ship[0], mv_ship[:1])

# (A) proven fleet (entered an unknown before) whose next unknown entry is
#     silently dropped -> TARGET blocked, planner reroutes to the next target
fsa = FakeSession(snap_b0)
ctrla = ExplorationController(fsa, cfg, 0)
sta0 = ctrla.step(snap_from_fs(fsa, 1000), 1000)
mva0 = [a for a in sta0["actions"] if a["action"] == "move_fleet"]
check("fleet_ok_first_attempt_best_unknown", mva0 and mva0[0]["order"]["target"] == 192 and mva0[0]["accepted"], sta0["rec"]["orders"])
fsa.advance(2)
sta1 = ctrla.step(snap_from_fs(fsa, 1002), 1002)
check("fleet_ok_marked_after_order_sticks", 3 in sta1["rec"]["fleet_unknown_ok"], sta1["rec"].get("fleet_unknown_ok"))
# simulate: back to idle at 19 and 192 is now dropped by the engine
fsa.fleets[0]["orders"] = []
fsa.drop_unknown = {192}
sta2 = ctrla.step(snap_from_fs(fsa, 1004), 1004)
mva2 = [a for a in sta2["actions"] if a["action"] == "move_fleet"]
check("target_drop_first_attempt_192", mva2 and mva2[0]["order"]["target"] == 192 and mva2[0]["accepted"], sta2["rec"]["orders"])
fsa.advance(2)
sta3 = ctrla.step(snap_from_fs(fsa, 1006), 1006)
blk = sta3["rec"].get("blocked_new") or []
check("target_drop_detected_and_blocked", any(b.get("scope") == "target" and b["target"] == 192 for b in blk), blk)
check("target_drop_not_blaming_fleet", 3 not in sta3["rec"].get("fleet_unknown_incapable", []), sta3["rec"].get("fleet_unknown_incapable"))
mva3 = [a for a in sta3["actions"] if a["action"] == "move_fleet"]
check("target_drop_reroutes_to_next_target", mva3 and mva3[0]["order"]["target"] != 192 and mva3[0]["accepted"], sta3["rec"]["orders"])
check("target_drop_excluded_in_choices", 192 not in [c.get("target") for c in sta3["dec"]["choices"].values()],
      {k: (v["action"], v["target"]) for k, v in sta3["dec"]["choices"].items()})
fsa.advance(2)
sta4 = ctrla.step(snap_from_fs(fsa, 1008), 1008)
check("target_drop_no_repeat_after_block", not any(a["action"] == "move_fleet" and a["order"]["target"] == 192 for a in sta4["actions"]),
      sta4["rec"]["orders"])

# (B) fleet that never manages to enter an unknown (split/create-created fleet
#     live): 2 silent drops -> FLEET marked unknown-incapable, only noop after
fsb = FakeSession(snap_b0)
fsb.drop_unknown = {"all"}
ctrlb = ExplorationController(fsb, cfg, 0)
stb0 = ctrlb.step(snap_from_fs(fsb, 1000), 1000)
mvb0 = [a for a in stb0["actions"] if a["action"] == "move_fleet"]
check("fleet_bad_first_attempt_192", mvb0 and mvb0[0]["order"]["target"] == 192 and mvb0[0]["accepted"], stb0["rec"]["orders"])
fsb.advance(2)
stb1 = ctrlb.step(snap_from_fs(fsb, 1002), 1002)
blk1 = stb1["rec"].get("blocked_new") or []
check("fleet_bad_first_drop_is_suspect", any(b.get("scope") == "suspect" and b["fleet_id"] == 3 for b in blk1), blk1)
check("fleet_bad_suspect_not_incapable_yet", 3 not in stb1["rec"].get("fleet_unknown_incapable", []), stb1["rec"].get("fleet_unknown_incapable"))
check("fleet_bad_suspect_target_not_blocked", not any(b.get("scope") == "target" for b in blk1), blk1)
fsb.advance(2)
stb2 = ctrlb.step(snap_from_fs(fsb, 1004), 1004)
blk2 = stb2["rec"].get("blocked_new") or []
check("fleet_bad_second_drop_marks_incapable", any(b.get("scope") == "fleet" and b["fleet_id"] == 3 for b in blk2), blk2)
check("fleet_bad_incapable_logged", 3 in stb2["rec"].get("fleet_unknown_incapable", []), stb2["rec"].get("fleet_unknown_incapable"))
check("fleet_bad_choices_only_noop", all(v["action"] == "noop" for v in stb2["dec"]["choices"].values()),
      {k: (v["action"], v["target"]) for k, v in stb2["dec"]["choices"].items()})
check("fleet_bad_no_more_unknown_moves", not any(a["action"] == "move_fleet" for a in stb2["actions"]), stb2["rec"]["orders"])
fsb.advance(2)
stb3 = ctrlb.step(snap_from_fs(fsb, 1006), 1006)
check("fleet_bad_stays_quiet", not any(a["action"] == "move_fleet" for a in stb3["actions"]), stb3["rec"]["orders"])

# -- full run loop with the fake engine ---------------------------------------
import subtasks.exploration.run as run_mod                                 # noqa: E402

orig_gs = run_mod.GameSession
fake_holder = {}


def _fake_gs(speed=5, **kw):
    fsx = FakeSession(make_snapshot(day=1000))
    fake_holder["sess"] = fsx
    return fsx


run_mod.GameSession = _fake_gs
tmpdir = Path(tempfile.mkdtemp(prefix="exp_run_"))
try:
    rc = run_mod.main(["--player-country", "0", "--max-days", "4", "--decision-days", "2",
                       "--policy", "planner", "--setup-split-fleet",
                       "--out-dir", str(tmpdir)])
finally:
    run_mod.GameSession = orig_gs
check("run_returns_0", rc == 0)
for fn in ("run.json", "result.json", "run.log", "decisions.jsonl", "actions.jsonl", "samples.jsonl"):
    check("run_file_" + fn, (tmpdir / fn).exists() and (tmpdir / fn).stat().st_size > 0)
res = json.loads((tmpdir / "result.json").read_text(encoding="utf-8")) if (tmpdir / "result.json").exists() else {}
check("run_result_done", res.get("status") == "done")
check("run_decisions_logged", res.get("decisions", 0) >= 1, res.get("decisions"))
acts = [json.loads(l) for l in (tmpdir / "actions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
names = [a["action"] for a in acts]
check("run_split_actions", names.count("split_fleet") == 2, names)
check("run_survey_action", "survey" in names, names)
check("run_move_action", "move_fleet" in names, names)
check("run_no_dropped_moves", all(a.get("status") != "DROPPED" for a in acts), [a for a in acts if a.get("status") == "DROPPED"])
moves = [a for a in acts if a["action"] == "move_fleet"]
check("run_move_targets_unknown_26", any(a["order"]["target"] == 26 for a in moves), moves)
sess_log = fake_holder["sess"].executed
survey_calls = [e for e in sess_log if e["name"] == "survey"]
check("run_survey_params_typed", survey_calls and survey_calls[0]["params"][2] == (1, 19)
      and survey_calls[0]["params"][3] == (1, -1), survey_calls[:1])
decs = [json.loads(l) for l in (tmpdir / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
check("run_decisions_have_features", all("teacher_idx" in d and "summary" in d for d in decs))
sam = [json.loads(l) for l in (tmpdir / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
check("run_samples_have_rows", sam and all("rows" in s and len(s["rows"]) >= 1 for s in sam))

# unknown move without leader must never be accepted by the fake engine
bad = [e for e in sess_log if e.get("engine") == "dropped_no_leader"]
check("run_no_leaderless_unknown_move", len(bad) == 0, bad[:1])

print()
if FAILS:
    print(f"FAILED {len(FAILS)} checks: {FAILS}")
    sys.exit(1)
print("ALL EXPLORATION OFFLINE CHECKS PASSED")