"""Offline test for the fleet-war subtask: verdict from real war fields + P1 policy use.

    python tests/fleet_war_offline_test.py

No game and no bridge: the war bookkeeping and the scripted policy are plain functions of
the observation, so the win/loss/draw decision (engine result fields, not force ratios) and
the jump / emergency-FTL / cloaking orders can be checked here. Exit 1 on failure.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from subtasks.fleet_war import policy as pol                # noqa: E402
from subtasks.fleet_war.config import WarConfig             # noqa: E402
from subtasks.fleet_war.run import _note_tracked, _note_wars, _verdict  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAILS.append(name)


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


# ---- verdict: the engine's own result fields -------------------------------------------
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

# war reaped before the result was readable: honest unknown, never a force-based guess
tracked = {}
_note_wars(tracked, {"war": war_block()})
_note_tracked(tracked, [{"war_id": 11, "present": False}])
v, rec = verdict_from()
check("reaped_war_is_unknown_and_flagged",
      v == "unknown" and tracked[11].get("lost_contact") is True, v)


# ---- policy: jump drive / emergency FTL / cloaking --------------------------------------
def galaxy(lanes):
    systems = []
    for sid, nbrs in lanes.items():
        systems.append({"id": sid, "owner_id": 1, "lanes": nbrs})
    return {"systems": systems}


LANES = {1: [2], 2: [1, 3], 3: [2, 4], 4: [3, 5], 5: [4], 9: [9]}


def own_fleet(**kw):
    f = {"fleet_id": 100, "ship_class": "shipclass_military", "ship_count": 10,
         "military_power": 500.0, "system_id": 1, "in_combat": False, "cloaked": False,
         "in_ftl": False, "has_jump_drive": True, "ships": []}
    f.update(kw)
    return f


def enemy_fleet(**kw):
    f = {"fleet_id": 200, "ship_class": "shipclass_military", "ship_count": 5,
         "military_power": 100.0, "system_id": 5}
    f.update(kw)
    return f


def observe(fleets, lanes):
    return {"fleets": fleets, "galaxy": {"systems": [
        {"id": sid, "owner_id": (2 if sid == 5 else 1), "lanes": nbrs}
        for sid, nbrs in lanes.items()]}}


cfg = WarConfig()
pol.reset_refusals()
orders = pol.scripted(observe([own_fleet()], LANES), observe([], LANES), cfg, 1, 2)
names = [o[0] for o in orders]
check("long_haul_uses_the_jump_drive", names == ["fleet_jump_drive"], str(names))
check("jump_targets_the_far_enemy_system",
      orders and orders[0][1][2] == (0, 5), str(orders))
check("jump_carries_the_fleet_id", orders and orders[0][1][1] == (0, 100), str(orders))

# engine refused the jump twice -> fall back to a lane move for this fleet
pol.reset_refusals()
pol.note_jump(100, False)
pol.note_jump(100, False)
orders = pol.scripted(observe([own_fleet()], LANES), observe([], LANES), cfg, 1, 2)
check("refused_jumps_fall_back_to_a_move", [o[0] for o in orders] == ["move_fleet"],
      str([o[0] for o in orders]))

# no drive at all -> plain move
pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(has_jump_drive=False)], LANES),
                      observe([], LANES), cfg, 1, 2)
check("no_jump_drive_means_a_lane_move", [o[0] for o in orders] == ["move_fleet"])

# jump disabled by config
pol.reset_refusals()
cfg_nojump = WarConfig(use_jump_drive=False)
orders = pol.scripted(observe([own_fleet()], LANES), observe([], LANES), cfg_nojump, 1, 2)
check("--no-jump-drive_keeps_lane_moves", [o[0] for o in orders] == ["move_fleet"])

# losing fight -> emergency FTL, and nothing else
pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(in_combat=True, military_power=50.0, system_id=5)],
                             LANES),
                      observe([enemy_fleet(system_id=5, military_power=400.0)], LANES),
                      cfg, 1, 2)
check("losing_fight_takes_emergency_ftl", [o[0] for o in orders] == ["fleet_emergency_ftl"],
      str([o[0] for o in orders]))

# winning fight -> press the attack (cloak dropped first when we were hidden)
pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(in_combat=True, military_power=900.0, system_id=4,
                                         cloaked=True)], LANES),
                      observe([enemy_fleet(system_id=5)], LANES), cfg, 1, 2)
check("winning_fight_keeps_fighting", "fleet_emergency_ftl" not in [o[0] for o in orders],
      str([o[0] for o in orders]))

# outgunned next door -> cloak on the way out
pol.reset_refusals()
orders = pol.scripted(observe([own_fleet(system_id=3)], LANES),
                      observe([enemy_fleet(system_id=4, military_power=5000.0)], LANES),
                      cfg, 1, 2)
names = [o[0] for o in orders]
check("retreat_cloaks_first", names[:1] == ["fleet_set_cloaking"] and "move_fleet" in names,
      str(names))

# cloak refused once -> stopping asking, still retreating
pol.reset_refusals()
pol.note_cloak(100, False)
orders = pol.scripted(observe([own_fleet(system_id=3)], LANES),
                      observe([enemy_fleet(system_id=4, military_power=5000.0)], LANES),
                      cfg, 1, 2)
check("refused_cloak_is_not_retried", [o[0] for o in orders] == ["move_fleet"],
      str([o[0] for o in orders]))

print("\n%d failure(s)" % len(FAILS))
sys.exit(1 if FAILS else 0)