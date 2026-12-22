"""Offline regression for the fleet-war subtask (R01-R08, A01-A03, E01-E02).

    python tests/fleet_war_offline_test.py

No game and no bridge.  Covers war binding/verdicts, own-side visibility,
structured decision logs, order tracking, objectives, battlefield modifiers,
traffic graph, losses/MIA, coordination/supply/retry/formation, branching and
exclusive control.  Exit 1 on failure.
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from subtasks.fleet_war import policy as pol                        # noqa: E402
from subtasks.fleet_war.battlefield import compare_pair, effective_fleet_combat, extract_environment  # noqa: E402
from subtasks.fleet_war.branching import (BranchState, load_branch, rng_metadata, visible_state_diff)  # noqa: E402
from subtasks.fleet_war.config import WarConfig                     # noqa: E402
from subtasks.fleet_war.control import ControllerRegistry           # noqa: E402
from subtasks.fleet_war.coordination import (SupplyPlanner, RetryState, ground_task_options, plan_follow, plan_move, reconcile_merge, reconcile_split, rendezvous_schedule)  # noqa: E402
from subtasks.fleet_war.losses import FleetLossTracker              # noqa: E402
from subtasks.fleet_war.navigation import OrderTracker, TrafficGraph  # noqa: E402
from subtasks.fleet_war.objectives import ObjectiveTracker          # noqa: E402
from subtasks.fleet_war.policy import scripted_details             # noqa: E402
from subtasks.fleet_war.run import _note_tracked, _note_wars, _verdict  # noqa: E402
from subtasks.fleet_war.tracking import DecisionJournal, structured_params  # noqa: E402
from subtasks.fleet_war.visibility import ContactMemory, visible_foreign_fleets  # noqa: E402
from subtasks.fleet_war.war_tracker import WarTracker               # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAILS.append(name)


# ---- verdict: the engine's own result fields -------------------------------------------
def war_block(**kw):
    row = {"war_id": 11, "side": "attacker", "ended": False, "outcome": None,
           "outcome_for_us": None}
    row.update(kw)
    return {"at_war": True, "count": 1, "wars": [row]}


def verdict_from(rows=None, war=None):
    tracked = {}
    if war is not None:
        _note_wars(tracked, {"war": war})
    if rows is not None:
        _note_tracked(tracked, rows)
    return _verdict(tracked)


v, rec = verdict_from(war=war_block(ended=True, outcome="attacker_win", outcome_for_us="win"))
check("attacker_victory_is_a_win", v == "win", v)
v, rec = verdict_from(war=war_block(side="defender", ended=True,
                                    outcome="attacker_win", outcome_for_us="loss"))
check("attacker_victory_is_a_loss_for_the_defender", v == "loss", v)
v, rec = verdict_from(rows=[{"war_id": 11, "present": True, "ended": True,
                             "attacker_won": False, "defender_won": False}])
check("status_quo_peace_is_a_draw", v == "draw", v)
v, rec = verdict_from(rows=[{"war_id": 11, "present": True, "ended": True,
                             "attacker_won": True, "defender_won": False}],
                      war=war_block(side="defender"))
check("tracked_flags_use_our_side", v == "loss", v)
v, rec = verdict_from(rows=[{"war_id": 11, "present": True, "ended": False,
                             "attacker_won": False, "defender_won": False}])
check("live_war_has_no_verdict", v == "unknown" and rec is None, v)
tracked = {}
_note_wars(tracked, {"war": war_block()})
_note_tracked(tracked, [{"war_id": 11, "present": False}])
v, rec = verdict_from()
check("reaped_war_is_unknown_and_flagged",
      v == "unknown" and tracked[11].get("lost_contact") is True, v)


# ---- R02: multi-war binding and terminal cache ----------------------------------------
w_a = {"war_id": 11, "side": "attacker", "ended": False, "attackers": [1],
       "defenders": [2], "started_year": 2200}
w_b = {"war_id": 22, "side": "attacker", "ended": True, "attacker_won": True,
       "defender_won": False, "attackers": [1], "defenders": [7], "started_year": 2199}
wt = WarTracker(1, 7)
wt.note_observation({"war": {"at_war": True, "wars": [w_a, w_b]}}, day=10)
check("multi_war_binds_pair_not_unrelated", wt.bound_war_id == 22, str(wt.bound_war_id))
check("bound_war_verdict_is_win", wt.verdict()[0] == "win", wt.verdict()[0])
wt2 = WarTracker(1, 2, target_war_id=11)
wt2.note_observation({"war": {"at_war": True, "wars": [w_a, w_b]}}, day=10)
check("target_war_id_overrides_pair", wt2.bound_war_id == 11)
check("unrelated_ended_war_does_not_end_episode", wt2.bound_ended() is False)
wt2.note_tracked([{"war_id": 11, "present": False,
                   "terminal": {"war_id": 11, "attacker_won": False, "defender_won": False,
                                "day": 12, "attackers": [1], "defenders": [2],
                                "attacker_goal": "wg_humiliation", "defender_goal": "x",
                                "status": 0}}])
check("reaped_war_uses_terminal_cache", wt2.bound_ended() and wt2.verdict()[0] == "draw",
      wt2.verdict()[0])
check("terminal_event_has_date_and_goals",
      wt2.terminals[11].get("day") == 12 and wt2.terminals[11].get("attacker_goal") == "wg_humiliation")


# ---- policy / visibility ---------------------------------------------------------------
def galaxy(lanes, owners=None):
    owners = owners or {}
    systems = []
    for sid, nbrs in lanes.items():
        systems.append({"id": sid, "system_id": sid, "owner_id": owners.get(sid, 1),
                        "intel_level": 1, "lanes": nbrs})
    return {"systems": systems}


LANES = {1: [2], 2: [1, 3], 3: [2, 4], 4: [3, 5], 5: [4], 9: [9]}
OWNERS = {5: 2}


def own_fleet(**kw):
    f = {"fleet_id": 100, "ship_class": "shipclass_military", "ship_count": 10,
         "military_power": 500.0, "system_id": 1, "in_combat": False, "cloaked": False,
         "in_ftl": False, "has_jump_drive": True, "jump_ready": True, "orders": [],
         "ships": []}
    f.update(kw)
    return f


def enemy_fleet(**kw):
    f = {"fleet_id": 200, "owner_id": 2, "ship_class": "shipclass_military",
         "ship_count": 5, "military_power": 100.0, "system_id": 5, "is_own": False}
    f.update(kw)
    return f


def observe(fleets, lanes, enemies=None):
    return {"country_id": 1, "fleets": fleets,
            "foreign_fleets": list(enemies or []),
            "galaxy": galaxy(lanes, OWNERS)}


cfg = WarConfig()
pol.reset_refusals()
orders = pol.scripted(observe([own_fleet()], LANES), None, cfg, 1, 2)
names = [o[0] for o in orders]
check("long_haul_uses_the_jump_drive", names == ["fleet_jump_drive"], str(names))
check("jump_targets_the_far_enemy_system",
      orders and orders[0][1][2] == (0, 5), str(orders))
check("jump_carries_the_fleet_id", orders and orders[0][1][1] == (0, 100), str(orders))

# hidden enemy in teacher truth only: never targets fleet id 200
pol.reset_refusals()
truth = observe([], LANES, enemies=[]) | {"fleets": [enemy_fleet(system_id=2)]}
own_hidden = observe([own_fleet(system_id=1)], LANES, enemies=[])
d1 = scripted_details(own_hidden, truth, cfg, 1, 2, day=0)
moved_truth = observe([], LANES, enemies=[]) | {"fleets": [enemy_fleet(system_id=4)]}
d2 = scripted_details(own_hidden, moved_truth, cfg, 1, 2, day=0)
check("hidden_enemy_truth_does_not_change_policy_input",
      [o[0] for o in d1["orders"]] == [o[0] for o in d2["orders"]]
      and all(o[0] != "follow_fleet" for o in d1["orders"]),
      str([o[0] for o in d1["orders"]]))
check("invisible_fleet_id_never_appears_in_orders",
      "200" not in json.dumps(d1["orders"]))
check("visible_foreign_fleets_requires_known_system",
      visible_foreign_fleets({"foreign_fleets": [enemy_fleet(system_id=77)],
                              "galaxy": galaxy({1: []})}) == [])

# refusal cooldown, not permanent ban
pol.reset_refusals()
pol.note_jump(100, False, day=0)
pol.note_jump(100, False, day=0)
orders = pol.scripted(observe([own_fleet()], LANES), None, cfg, 1, 2)
check("refused_jumps_fall_back_to_a_move", [o[0] for o in orders] == ["move_fleet"],
      str([o[0] for o in orders]))
orders = pol.scripted(observe([own_fleet()], LANES), None, cfg, 1, 2, day=10)
check("jump_retries_after_cooldown", [o[0] for o in orders] == ["fleet_jump_drive"],
      str([o[0] for o in orders]))

pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(has_jump_drive=False)], LANES), None, cfg, 1, 2)
check("no_jump_drive_means_a_lane_move", [o[0] for o in orders] == ["move_fleet"])
cfg_nojump = WarConfig(use_jump_drive=False)
orders = pol.scripted(observe([own_fleet()], LANES), None, cfg_nojump, 1, 2)
check("--no-jump-drive_keeps_lane_moves", [o[0] for o in orders] == ["move_fleet"])

pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(in_combat=True, military_power=50.0, system_id=5)],
                              LANES, [enemy_fleet(system_id=5, military_power=400.0)]),
                      None, cfg, 1, 2)
check("losing_fight_takes_emergency_ftl", [o[0] for o in orders] == ["fleet_emergency_ftl"],
      str([o[0] for o in orders]))

pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(in_combat=True, military_power=900.0, system_id=4,
                                         cloaked=True)], LANES,
                              [enemy_fleet(system_id=5)]), None, cfg, 1, 2)
check("winning_fight_keeps_fighting", "fleet_emergency_ftl" not in [o[0] for o in orders],
      str([o[0] for o in orders]))

pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(system_id=3)], LANES,
                              [enemy_fleet(system_id=4, military_power=5000.0)]), None, cfg, 1, 2)
names = [o[0] for o in orders]
check("retreat_cloaks_first", names[:1] == ["fleet_set_cloaking"] and "move_fleet" in names,
      str(names))
check("retreat_moves_away_from_border",
      any(o[0] == "move_fleet" and o[1][2] == (0, 2) for o in orders), str(orders))

pol.reset_refusals()
pol.note_cloak(100, False, day=0)
orders = pol.scripted(observe([own_fleet(system_id=3)], LANES,
                              [enemy_fleet(system_id=4, military_power=5000.0)]), None, cfg, 1, 2)
check("refused_cloak_is_not_retried", [o[0] for o in orders] == ["move_fleet"],
      str([o[0] for o in orders]))
orders = pol.scripted(observe([own_fleet(system_id=3)], LANES,
                              [enemy_fleet(system_id=4, military_power=5000.0)]), None, cfg, 1, 2, day=5)
check("cloak_retries_after_cooldown", [o[0] for o in orders][:1] == ["fleet_set_cloaking"],
      str([o[0] for o in orders]))

# idempotent movement: existing order to same target is not reissued
pol.reset_refusals()
fleet_busy = own_fleet(orders=[{"type": "jump_drive", "ref_id": 5, "executing": True}])
orders = pol.scripted(observe([fleet_busy], LANES), None, cfg, 1, 2)
check("existing_order_is_not_reissued", orders == [], str(orders))
fleet_ftl = own_fleet(in_ftl=True)
orders = pol.scripted(observe([fleet_ftl], LANES), None, cfg, 1, 2)
check("in_ftl_fleet_is_not_given_new_move", orders == [], str(orders))

# R07 known graph: unknown lane path is not used
pol.reset_refusals()
own_limited = observe([own_fleet(system_id=1)], LANES)
own_limited["galaxy"]["systems"] = [s for s in own_limited["galaxy"]["systems"] if s["id"] != 3]
orders = pol.scripted(own_limited, None, cfg, 1, 2)
check("unknown_system_blocks_path", orders == [], str(orders))

# visibility memory: stale contact remembered but not targetable
mem = ContactMemory(ttl_days=5)
mem.update(observe([own_fleet()], LANES, [enemy_fleet()]), day=1)
mem.update(observe([own_fleet()], LANES, []), day=3)
check("stale_contact_is_memory_only",
      mem.remembered() and mem.remembered()[0]["stale"] is True
      and mem.targetable(observe([own_fleet()], LANES, []), 3) == [])
mem.update(observe([own_fleet()], LANES, []), day=9)
check("memory_expires_after_ttl", mem.remembered() == [])


# ---- R03 structured journal ------------------------------------------------------------
class FakeWriter:
    def __init__(self):
        self.rows = {}

    def append_jsonl(self, name, obj):
        self.rows.setdefault(name, []).append(obj)


motion_journal = DecisionJournal(FakeWriter())


def motion_contact(day, x, sid=5, origin=5):
    contact = enemy_fleet(system_id=sid, pos={"x": x, "y": 2, "origin": origin},
                          orders=[{"target": 99}])
    snap = motion_journal.log_observation(observe([], LANES, [contact]), day)
    return snap["visible_enemies"][0]


first_contact = motion_contact(1, 1)
check("first_contact_no_orders_or_velocity",
      "orders" not in first_contact and first_contact["velocity_per_day"] is None)
check("contact_local_velocity", motion_contact(2, 3.5)["velocity_per_day"] == (2.5, 0., 0.))
check("new_system_resets_velocity", motion_contact(3, 20, 4, 4)["velocity_per_day"] is None)
check("skip_day_resets_velocity", motion_contact(5, 10, 4, 4)["velocity_per_day"] is None)
check("wrong_origin_masks_coordinate", motion_contact(6, 1, 4, 5)["pos"] is None)
motion_contact(7, 1)
motion_journal.log_observation(observe([], LANES, []), 8)
check("contact_loss_resets_velocity", motion_contact(9, 10)["velocity_per_day"] is None)

fw = FakeWriter()
j = DecisionJournal(fw)
obs1 = observe([own_fleet(ships=[{"ship_id": 1, "design_id": 2}])], LANES, [enemy_fleet()])
snap = j.log_observation(obs1, 10)
orders = [("move_fleet", [(0, 1), (0, 100), (0, 2), (0, 0)])]
did = j.record_decision(10, obs1, orders, [{"fleet_id": 100, "candidate": "move_objective"}],
                        [{"fleet_id": 100, "candidate": "follow", "reason": "invisible"}], snap)
j.note_order_results(did, 10, [{"action": "move_fleet", "posted": True, "accepted": False,
                                "target_fleet_id": 100, "status": "REFUSED"}])
obs2 = observe([own_fleet(system_id=2, orders=[{"type": "move_fleet", "ref_id": 2,
                                               "executing": True}])], LANES, [])
j.note_feedback(11, obs2)
check("structured_params_are_records",
      structured_params(orders[0][1])[1] == {"tag": 0, "value": 100})
row = fw.rows["decisions.jsonl"][-1]
check("decision_log_has_candidates_and_rejections",
      row["decision_id"] == did and row["candidates"][0]["candidate"] == "move_objective"
      and row["rejected"][0]["reason"] == "invisible" and row["empty"] is False)
check("posted_differs_from_accepted",
      fw.rows["order_results.jsonl"][-1]["posted"] is True
      and fw.rows["order_results.jsonl"][-1]["accepted"] is False)
fb = fw.rows["feedback.jsonl"][-1]
check("next_day_feedback_links_decision",
      fb["decision_id"] == did and fb["fleet_deltas"]["100"]["system_after"] == 2)
check("daily_observation_has_visibility_orders_trajectory",
      "visible_enemies" in snap and "intel_counts" in snap)


# ---- R04 order tracking ---------------------------------------------------------------
tr = OrderTracker()
g = TrafficGraph(observe([], LANES))
tr.update(observe([own_fleet(system_id=1, orders=[{"type": "move_fleet", "ref_id": 5,
                                                   "executing": True}])], LANES), 1, g)
st = tr.describe(100)
check("order_state_in_transit_has_route_and_eta_unknown",
      st["state"] == "in_transit" and st["target_id"] == 5 and st["departure_day"] == 1
      and st["estimated_arrival_day"] is None and st["eta_confidence"] == "unknown",
      str(st))
tr.update(observe([own_fleet(system_id=2, orders=[{"type": "move_fleet", "ref_id": 5,
                                                   "executing": True}])], LANES), 3, g)
st = tr.describe(100)
check("arrival_learns_observed_duration", tr.leg_durations.get("move_fleet") == [2], str(tr.leg_durations))
tr.update(observe([own_fleet(system_id=2, orders=[{"type": "move_fleet", "ref_id": 3,
                                                   "executing": True}])], LANES), 4, g)
tr.update(observe([own_fleet(system_id=3, orders=[{"type": "move_fleet", "ref_id": 5,
                                                   "executing": True}])], LANES), 7, g)
tr.update(observe([own_fleet(system_id=3, orders=[{"type": "move_fleet", "ref_id": 5,
                                                   "executing": True}])], LANES), 8, g)
tr.update(observe([own_fleet(system_id=3, orders=[{"type": "move_fleet", "ref_id": 4,
                                                   "executing": True}])], LANES), 9, g)
st = tr.describe(100)
check("same_type_observed_durations_distinguished",
      len(tr.leg_durations.get("move_fleet", [])) >= 2 and len(set(tr.leg_durations["move_fleet"])) >= 2,
      str(tr.leg_durations))
tr.update(observe([own_fleet(system_id=3, orders=[{"type": "jump_drive", "ref_id": 5,
                                                   "executing": True}], in_ftl=True)], LANES), 10, g)
check("jump_in_ftl_state", tr.describe(100)["state"] == "in_ftl", tr.describe(100)["state"])
tr.update(observe([own_fleet(system_id=3, orders=[{"type": "move_fleet", "ref_id": 4,
                                                   "executing": True}])], LANES), 11, g)
check("reroute_detected_when_target_changes", tr.describe(100)["state"] == "rerouted",
      tr.describe(100)["state"])
tr.note_result(100, "fleet_jump_drive", False, 12, "FTL inhibited", "REFUSED")
check("ftl_suppression_distinguished", tr.describe(100)["state"] == "ftl_suppressed")
tr.note_result(100, "fleet_jump_drive", False, 13, "cooldown", "REFUSED")
check("cooldown_refusal_has_flag", tr.describe(100)["cooldown"] is True)


# ---- R05 objectives -------------------------------------------------------------------
obj = ObjectiveTracker(1, 2, objective_systems={5})
obs_occ = observe([own_fleet(system_id=5)], LANES, [])
obs_occ["galaxy"]["systems"] = [dict(s) for s in obs_occ["galaxy"]["systems"]]
for s in obs_occ["galaxy"]["systems"]:
    if s["id"] == 5:
        s["intel_level"] = 1
res = obj.update(obs_occ, 1)
st5 = res["systems"][5]
check("occupied_but_not_ceded_counts", st5["status"] == "occupied_by_us"
      and st5["ceded"] is False and res["score"] > 0, str(st5))
# lose visibility (intel 0, no fleets) -> not lost
obs_hidden = observe([], LANES, [])
for s in obs_hidden["galaxy"]["systems"]:
    if s["id"] == 5:
        s["intel_level"] = 0
obs_hidden["galaxy"]["systems"] = [s for s in obs_hidden["galaxy"]["systems"] if s["id"] != 5]
res2 = obj.update(obs_hidden, 2)
check("lost_visibility_is_not_lost_hold",
      res2["newly_lost"] == [] and res2["systems"][5]["observed"] is False
      and res2["systems"][5]["held_by_us"] is True, str(res2["newly_lost"]))
# enemy observed retaking -> lost event
obs_retake = observe([], LANES, [enemy_fleet(system_id=5)])
for s in obs_retake["galaxy"]["systems"]:
    if s["id"] == 5:
        s["owner_id"] = 2
res3 = obj.update(obs_retake, 3)
check("observed_retake_counts_as_lost", len(res3["newly_lost"]) == 1, str(res3["newly_lost"]))
# enemy fleet gone but no friendly fleet/control -> not captured
obj2 = ObjectiveTracker(1, 2, objective_systems={5})
res4 = obj2.update(observe([], LANES, []), 1)
check("defeated_garrison_without_hold_is_not_capture",
      res4["newly_held"] == [] and res4["systems"][5]["held_by_us"] is False)


# ---- R06 battlefield ------------------------------------------------------------------
s_star = {"system_id": 5, "star_class": "star_black_hole"}
env_a = {"system_id": 5, "star_class": "star_black_hole",
         "environment": {"weapon_range_mult": 0.8, "shield_mult": 0.5, "repair_per_day": 2,
                         "sublight_speed_mult": 0.9, "platform_power_mult": 1.2,
                         "station_power_mult": 1.1}}
env_b = {"system_id": 5, "star_class": "star_black_hole",
         "environment": {"weapon_range_mult": 1.0, "shield_mult": 1.0, "repair_per_day": 0,
                         "sublight_speed_mult": 1.0, "platform_power_mult": 1.0,
                         "station_power_mult": 1.0}}
cmp = compare_pair({"galaxy": {"systems": [env_a]}}, {"galaxy": {"systems": [env_b]}}, 5)
check("same_star_class_different_environment_detected",
      cmp["same_star_class"] and "weapon_range_mult" in cmp["modifier_diff"])
ex = extract_environment(s_star)
check("star_class_not_used_as_modifier",
      ex["known"] is False and ex["star_class_used_for_modifiers"] is False
      and ex["weapon_range_mult"] is None)
eff_unknown = effective_fleet_combat({"military_power": 100, "ship_class": "shipclass_military"}, ex)
check("missing_environment_marks_unknown",
      eff_unknown["effective_power"] is None and len(eff_unknown["unknown_modifiers"]) > 0)
eff_station = effective_fleet_combat({"military_power": 100,
                                      "ship_class": "shipclass_military_station"},
                                     extract_environment(env_b | {"environment": {"station_power_mult": 1.5}}))
check("known_station_modifier_applied", eff_station["effective_power"] == 150.0, str(eff_station))


# ---- R07 traffic graph ----------------------------------------------------------------
obs_t = observe([own_fleet()], LANES)
g = TrafficGraph(obs_t)
obs_unknown = observe([], LANES)
obs_unknown["galaxy"]["systems"] = [s for s in obs_unknown["galaxy"]["systems"] if s["id"] != 3]
g_unk = TrafficGraph(obs_unknown)
check("traffic_graph_excludes_unknown_nodes",
      g_unk.hops(1, 5) is None and g_unk.hops(1, 2) == 1)
g_blocked = TrafficGraph(obs_t, blocked_edges={(2, 3)})
check("blocked_lane_forces_detour_or_none", g_blocked.hops(1, 5) is None)
# special links are not usable by default
obs_special = observe([own_fleet()], LANES)
obs_special["galaxy"]["special_links"] = [{"from": 1, "to": 5, "kind": "gateway"}]
check("special_channels_disabled_by_default", TrafficGraph(obs_special).hops(1, 5) == 4)
check("exit_ports_listed", g.exit_ports(2) == [1, 3])
check("dead_end_detected", g.dead_end(1) is True and g.dead_end(3) is False)


# ---- R08 losses / MIA ----------------------------------------------------------------
lt = FleetLossTracker()
f1 = own_fleet(system_id=1, in_combat=True,
               ships=[{"ship_id": 11, "design_id": 1}, {"ship_id": 12, "design_id": 1}])
lt.record(observe([f1], LANES, [enemy_fleet(system_id=1)]), 1)
ev = lt.record(observe([f1], LANES, [enemy_fleet(system_id=1)]), 2)
check("engagement_tracked", any(e["type"] == "engagement_start" for e in lt.events))
ev3 = lt.record(observe([], LANES, []), 3)
check("combat_disappearance_is_mia_not_dead",
      any(e["type"] == "own_fleet_disappeared" and e["status"] == "mia" for e in ev3))
ev4 = lt.record(observe([own_fleet(system_id=2, in_combat=False,
                                   ships=[{"ship_id": 11, "design_id": 1},
                                          {"ship_id": 12, "design_id": 1}])], LANES, []), 5)
check("mia_fleet_reappears_tracked", any(e["type"] == "own_fleet_reappeared" for e in ev4))
check("enemy_contact_loss_is_unknown_not_destroyed",
      any(e["type"] == "enemy_contact_lost" and e["status"] == "unknown_loss"
          for e in lt.events))
# missing own ship without explicit confirmation -> unknown; with explicit -> permanent
lt2 = FleetLossTracker()
lt2.record(observe([own_fleet(ships=[{"ship_id": 1}, {"ship_id": 2}])], LANES, []), 1)
ev = lt2.record(observe([own_fleet(ships=[{"ship_id": 1}])], LANES, []), 2)
check("vanished_ship_is_unknown_until_confirmed",
      any(e["type"] == "own_ship_missing" and e["status"] == "unknown" for e in ev))
lt3 = FleetLossTracker()
lt3.record(observe([own_fleet(ships=[{"ship_id": 1}, {"ship_id": 2}])], LANES, []), 1)
ev = lt3.record(observe([own_fleet(ships=[{"ship_id": 1}],
                                   confirmed_lost_ship_ids=[2])], LANES, []), 2)
check("explicit_confirmation_gives_permanent_loss",
      any(e["type"] == "own_ship_missing" and e["status"] == "permanent_loss" for e in ev))
# ship transfer / merge mapping
lt4 = FleetLossTracker()
lt4.record(observe([own_fleet(fleet_id=100, ships=[{"ship_id": 7}]),
                    own_fleet(fleet_id=101, system_id=2, ships=[{"ship_id": 8}])], LANES, []), 1)
ev = lt4.record(observe([own_fleet(fleet_id=100, ships=[{"ship_id": 7}]),
                        own_fleet(fleet_id=101, system_id=2,
                                  ships=[{"ship_id": 8}, {"ship_id": 7}])], LANES, []), 2)
check("ship_transfer_mapped", any(e["type"] == "own_ship_merged_or_transferred"
                                  and e["from_fleet"] == 100 and e["to_fleet"] == 101 for e in ev))
# repair from health fields
lt5 = FleetLossTracker()
lt5.record(observe([own_fleet(health=0.5)], LANES, []), 1)
ev = lt5.record(observe([own_fleet(health=0.8, repair_per_day=0.1)], LANES, []), 2)
check("repair_event_emitted", any(e["type"] == "repair" for e in ev))


# ---- A01/A02/A03 coordination ---------------------------------------------------------
o = []
g = TrafficGraph(observe([own_fleet()], LANES))
f = own_fleet(system_id=1, has_jump_drive=True, jump_ready=True)
check("plan_move_emits_jump_on_long_haul",
      plan_move(o, 1, f, 5, g) and o[-1][0] == "fleet_jump_drive", str(o))
o2 = []
check("plan_move_idempotent_when_already_ordered",
      plan_move(o2, 1, f | {"orders": [{"type": "jump_drive", "ref_id": 5}]}, 5, g) is False)
o3 = []
ret = plan_follow(o3, 1, f, {"fleet_id": 200}, False, g, attack=1)
check("follow_invisible_target_returns_hold", ret == "hold" and o3 == [])
ret = plan_follow(o3, 1, f, {"fleet_id": 200}, True, g, attack=1)
check("follow_visible_target_emits_order", ret == "ordered" and o3[-1][0] == "follow_fleet")
ret = plan_follow(o3, 1, f | {"orders": [{"type": "follow_fleet", "ref_id": 200}]},
                  {"fleet_id": 200}, True, g)
check("follow_idempotent", ret == "already_ordered")
sched = rendezvous_schedule(
    [own_fleet(fleet_id=100, system_id=1), own_fleet(fleet_id=101, system_id=3),
     own_fleet(fleet_id=102, system_id=3, orders=[{"type": "move_fleet", "ref_id": 3}])],
    3, g, arrival_day=10)
statuses = {t["fleet_id"]: t["status"] for t in sched["teams"]}
check("rendezvous_staggers_departures",
      statuses[100] == "depart" and statuses[101] == "already_there"
      and statuses[102] == "already_there", str(statuses))
check("rendezvous_depart_day_accounts_hops",
      next(t for t in sched["teams"] if t["fleet_id"] == 100)["depart_day"] < 10)

supply = SupplyPlanner.plan(
    own_fleet(system_id=1), [
        {"starbase_id": 9, "system_id": 2, "can_repair": True, "repair_rate": 0.1,
         "shipyard": False, "dock_capacity": 0},
        {"starbase_id": 10, "system_id": 4, "can_repair": True, "repair_rate": 0.05,
         "shipyard": True, "dock_capacity": 2, "reinforce_cost": {"alloy": 50}}],
    g, need_repair=True, need_reinforce=True, cid=1)
check("return_fleet_uses_array_and_queue_flag",
      supply["repair"]["action"] == ("return_fleet", [(0, 1), (3, [100]), (0, 0)]))
check("repair_and_reinforce_computed_separately",
      supply["repair"]["base_id"] == 9 and supply["reinforce"]["base_id"] == 10
      and supply["reinforce"]["cost_separate_from_repair"] is True
      and supply["reinforce"]["cost"]["alloy"] == 50)
rs = RetryState(default_cooldown=10)
rs.note_refusal(100, "fleet_jump_drive", day=5, reason="cooldown")
check("retry_blocked_during_cooldown", rs.allowed(100, "fleet_jump_drive", 10) is False)
check("retry_allowed_after_cooldown", rs.allowed(100, "fleet_jump_drive", 35) is True)
rs.note_success(100, "fleet_jump_drive")
check("success_clears_retry_block", rs.allowed(100, "fleet_jump_drive", 10) is True)

before = [own_fleet(fleet_id=100, ships=[{"ship_id": 1}, {"ship_id": 2}, {"ship_id": 3}])]
after = before + [own_fleet(fleet_id=105, system_id=1, ships=[{"ship_id": 2}, {"ship_id": 3}])]
sp = reconcile_split(before, after, 100, [2, 3])
check("split_receipt_finds_new_fleet_id", sp["status"] == "confirmed" and sp["new_fleet_id"] == 105,
      str(sp))
after_m = [own_fleet(fleet_id=100, ships=[{"ship_id": 1}]),
           own_fleet(fleet_id=102, system_id=2, ships=[{"ship_id": 2}, {"ship_id": 3}])]
mg = reconcile_merge(before, after_m, 100, 102, [2, 3])
check("merge_maps_old_id_on_complete", mg["status"] == "complete" and mg["old_id_map"]["100"] == 102)
mg_part = reconcile_merge(before, after_m, 100, 102, [2, 3, 4])
check("merge_partial_failure_reported", mg_part["status"] == "partial"
      and 4 in mg_part["remaining_ship_ids"])
tasks_no_ground = ground_task_options(False, True)
check("no_ground_controller_excludes_landing",
      "land_armies" not in tasks_no_ground and "blockade" in tasks_no_ground)
check("ground_controller_allows_landing", "land_armies" in ground_task_options(True, True))


# ---- E01 branch / E02 control ---------------------------------------------------------
r1 = rng_metadata("save_state", "a")
r2 = rng_metadata("resample", "b")
check("rng_modes_distinguished",
      r1["reproducible_continuation"] is True and r2["reproducible_continuation"] is False)


class FakeEC:
    def __init__(self):
        self.calls = []
        self.res = {"loaded": True, "day": 42}

    def loadsave(self, path, wait_ms=0):
        self.calls.append(("loadsave", path, wait_ms))
        return dict(self.res)

    def hello(self):
        return {"game_day": 42}


class FakeSess:
    def __init__(self):
        self.ec = FakeEC()
        self.cur_day = 0


fs = FakeSess()
li = load_branch(fs, "save games/x/init.sav", expected_day=42, wait_ms=30000)
check("load_branch_verifies_day_without_advance",
      li["loaded"] and fs.cur_day == 42 and li["days_advanced_after_load"] == 0
      and len(fs.ec.calls) == 1)
try:
    load_branch(fs, "save games/x/init.sav", expected_day=41)
    check("load_branch_rejects_day_mismatch", False)
except RuntimeError:
    check("load_branch_rejects_day_mismatch", True)

obs_a = observe([own_fleet()], LANES, [])
obs_b = observe([own_fleet(system_id=2)], LANES, [])
diff = visible_state_diff(obs_a, obs_b)
check("visible_state_diff_lists_field_change",
      any(d["kind"] == "fleet_field" and d["field"] == "system_id" for d in diff))

st = BranchState.capture(policy="scripted", journal_seq=3, last_observation=obs_a, last_day=10,
                         rng=r2)
with tempfile.TemporaryDirectory() as td:
    p = os.path.join(td, "branch_state.json")
    st.save(p)
    st2 = BranchState.load(p)
    check("branch_state_roundtrip",
          st2.journal_seq == 3 and st2.last_day == 10 and st2.last_observation["country_id"] == 1)
    comps = st2.restore(1, 2)
    check("branch_state_restore_components",
          comps["war_tracker"].cid == 1 and comps["memory"].ttl_days == 5)

reg = ControllerRegistry()
reg.assign(100, "policy_scripted", 1)
ok_other = reg.assign(100, "native_ai", 2)
check("exclusive_fleet_controller_violation",
      ok_other is False and len(reg.violations) == 1)
chk = reg.check_native_overwrite([{"fleet_id": 100, "day": 1, "action": "move"}],
                                 [{"fleet_id": 100, "day": 1, "action": "follow"}])
check("native_overwrite_detected", chk["single_controller"] is False)
lock = reg.configure_lock(None, None, verified=False, reason="not_probed")
check("unverified_lock_marked_lock_failed", lock["lock_failed"] is True)
row = reg.mark_lock_failed("sample-1", "ai_lock_unverified")
check("lock_failed_sample_listed", row["status"] == "lock_failed")
reg.record_ship_source(5, "ours", "split_fleet", fleet_id=105, ship_ids=[2, 3])
reg.record_ship_source(5, "enemy", "reinforce", fleet_id=200, count=2)
check("both_sides_ship_sources_logged", len(reg.ship_sources) == 2)

from subtasks.fleet_war.forks import attacks, plans
from subtasks.fleet_war.rank_forks import encode, attrition


def wing(fid, sid):
    return dict(fleet_id=fid, ship_class="shipclass_military", ships=4, power=80.,
                in_ftl=False, in_combat=False, system_id=sid, orders=[])


front = dict(systems=[dict(system_id=k, lanes=v) for k, v in LANES.items()],
             fleets=[wing(12, 2), wing(13, 2)], visible_enemies=[])
menu = plans(front, 2, [1, 3])
check("four_distinct_joint_plans", len({tuple(x) for x in menu.values()}) == 4)
check("hold_keeps_orders", not menu["hold"])
check("stronger_base_reduces_margin",
      encode(front, {1: 100}, menu["left"], 3)[3] > encode(front, {1: 300}, menu["left"], 3)[3])
check("missing_base_is_masked", encode(front, {}, menu["left"], 3)[5] == 1)
front["fleets"] = [wing(20, 1), wing(21, 3)]
front["fleets"][0].update(orders=[dict(type="move_fleet", executing=True, ref_id=5)],
                          can_cancel_orders=True)
check("replace_native_return", attacks(front, 2, [1, 3])["pincer"] == [(20, 2), (21, 2)])
check("return_order_unchanged", front["fleets"][0]["orders"][0]["ref_id"] == 5)
for lock in ("in_ftl", "in_combat", "can_cancel_orders"):
    f = dict(front["fleets"][0], **{lock: lock != "can_cancel_orders"})
    try:
        attacks(dict(front, fleets=[f, wing(21, 3)]), 2, [1, 3])
        blocked = False
    except ValueError:
        blocked = True
    check("attack_lock_" + lock, blocked)
check("attrition_counts_missing_survivors", attrition(dict(initial=[8, 4],
      us=dict(remaining=6, unlocated=True), enemy=dict(remaining=2))) == .25)

from subtasks.fleet_war.motion_audit import bearings, transitions


def flight(day, sid, ftl):
    return dict(day=day, fleets=[dict(wing(3, sid), in_ftl=ftl)])


track = [flight(1, 2, False), flight(2, 0xffffffff, True), flight(3, 3, False)]
check("track_transit_endpoints", list(transitions(track)) == [(3, 2, 2, 3, 3)])
track[1] = flight(2, 0xffffffff, False)
check("unlocated_without_ftl_is_not_departure", not list(transitions(track)))
directions = bearings({1: (0, 1), 2: (0, 0), 3: (1, 0)}, 2, [1, 3],
                      dict(pos=[0, 330, 0, 2], velocity_per_day=[0, 0, 0]))
check("stationary_at_exit_no_velocity_vote", directions == {"position": 1, "projected": 1})

print("\n%d failure(s)" % len(FAILS))
sys.exit(1 if FAILS else 0)
