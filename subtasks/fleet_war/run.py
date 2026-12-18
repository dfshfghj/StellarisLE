"""Fleet-war subtask: command fleets, ignore the economy, win the war.

Run on the game host (Linux) next to the engine bridge:

    python -m subtasks fleet_war --enemy-country 7 --max-days 720

The episode loop is: observe the player and the enemy -> one policy decision every
`decision_days` -> `advance` -> sample -> stop on war end / fleet wipe / timeout.
Every order and sample is streamed to JSONL while the episode runs.
"""
from __future__ import annotations

import argparse
import traceback
from pathlib import Path

from subtasks.common.dataset import RunWriter, make_run_id, safe_tag
from subtasks.common.harness import GameSession

from . import policy as fleet_policy
from .config import WarConfig, add_arguments, from_args
from .policy import POLICIES, fleet_power, military_fleets

INVALID = 0xFFFFFFFF


def _apply_orders(sess: GameSession, orders: list[tuple],
                  writer: RunWriter, day: int) -> int:
    posted = 0
    for name, params in orders:
        fid = None
        if name in ("fleet_jump_drive", "fleet_emergency_ftl", "fleet_set_cloaking"):
            try:
                fid = int(params[1][1])
            except (IndexError, TypeError, ValueError):
                fid = None
        try:
            res = sess.ec.execute_by_name(name, params)
        except Exception as exc:  # keep the episode alive on a single bad order
            writer.append_jsonl("actions.jsonl",
                                {"day": day, "action": name, "params": str(params),
                                 "error": str(exc)})
            continue
        writer.append_jsonl("actions.jsonl", {
            "day": day, "action": name, "params": str(params),
            "status": res.get("status"), "error_code": res.get("error_code"),
            "message": res.get("message"), "instant_changes": res.get("instant_changes"),
        })
        posted += 1
        # Remember refusals so the policy stops retrying a jump/cloak the fleet can never
        # take (no drive, no cloaking module, out of range): the engine only says no.
        if fid is not None:
            ok = bool(res.get("ok", res.get("status") in ("APPLIED", "QUEUED")))
            if name == "fleet_jump_drive":
                fleet_policy.note_jump(fid, ok)
            elif name == "fleet_set_cloaking":
                fleet_policy.note_cloak(fid, ok)
    return posted


def _fleet_summary(country_obs: dict) -> dict:
    fleets = military_fleets(country_obs)
    return {
        "fleets": [{
            "fleet_id": int(f.get("fleet_id")),
            "system_id": int(f.get("system_id", -1)),
            "power": round(float(f.get("military_power") or 0.0), 2),
            "ships": int(f.get("ship_count") or 0),
            "in_combat": bool(f.get("in_combat")),
            "stance": f.get("stance"),
        } for f in fleets],
        "total_power": round(fleet_power(fleets), 2),
        "total_ships": sum(int(f.get("ship_count") or 0) for f in fleets),
    }


def _note_wars(tracked: dict[int, dict], country_obs: dict) -> None:
    """Remember every war we ever saw us in, so it can be replayed by id after it ends.

    CWar::OnEnd sets +0x138 and the war is dropped from all relations soon after, so an
    ended war can be invisible by the next observation; the id survives in `tracked` and
    the engine re-reads the object straight from the CWar database.
    """
    for w in (country_obs.get("war") or {}).get("wars") or []:
        wid = w.get("war_id")
        if wid is None:
            continue
        rec = tracked.setdefault(int(wid), {"war_id": int(wid), "side": None,
                                           "ended": False, "attacker_won": None,
                                           "defender_won": None, "outcome_for_us": None})
        if w.get("side") in ("attacker", "defender"):
            rec["side"] = w["side"]
        if w.get("ended") is not None:
            rec["ended"] = bool(w["ended"])
        if w.get("outcome_for_us"):
            rec["outcome_for_us"] = w["outcome_for_us"]


def _note_tracked(tracked: dict[int, dict], rows) -> None:
    for row in rows or []:
        wid = row.get("war_id")
        if wid is None:
            continue
        if not row.get("present"):
            # CWar::ToBeKilled() is true the moment +0x138 flips, so the object can be gone
            # before any observation sees the result; say so instead of guessing.
            rec = tracked.get(int(wid))
            if rec is not None and not rec.get("ended"):
                rec["lost_contact"] = True
            continue
        rec = tracked.setdefault(int(wid), {"war_id": int(wid), "side": None,
                                           "ended": False, "attacker_won": None,
                                           "defender_won": None, "outcome_for_us": None})
        rec["ended"] = bool(row.get("ended"))
        rec["attacker_won"] = row.get("attacker_won")
        rec["defender_won"] = row.get("defender_won")


def _verdict(tracked: dict[int, dict]) -> tuple[str, dict | None]:
    """Win/loss/draw straight from the war object's own result fields.

    CPeaceOffer::AcceptOffer writes +0x136 (defender_victory) / +0x137 (attacker_victory)
    from the side that accepted the peace, and CWar::OnEnd then sets +0x138 (ended);
    a status quo peace leaves both victory flags clear.  No force heuristic: if the war
    was reaped before we read it, the verdict is honestly `unknown`.
    """
    ended = [r for r in tracked.values() if r.get("ended")]
    if not ended:
        return "unknown", None
    rec = ended[-1]
    attacker_won, defender_won = rec.get("attacker_won"), rec.get("defender_won")
    if attacker_won is not None or defender_won is not None:
        if not attacker_won and not defender_won:
            return "draw", rec
        if rec.get("side") not in ("attacker", "defender"):
            return "unknown", rec
        our_win = attacker_won if rec["side"] == "attacker" else defender_won
        return ("win" if our_win else "loss"), rec
    # The dedicated tracked-war read did not answer (war already reaped); fall back to
    # the verdict the war block itself reported for our side before it vanished.
    if rec.get("outcome_for_us") in ("win", "loss", "draw"):
        return rec["outcome_for_us"], rec
    return "unknown", rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="subtasks fleet_war",
                                 description="Command fleets in a war and log the episode.")
    add_arguments(ap)
    cfg: WarConfig = from_args(ap.parse_args(argv))

    run_id = make_run_id("fleet_war")
    if cfg.tag:
        run_id += "_" + safe_tag(cfg.tag)
    out_dir = Path(cfg.out_dir) if cfg.out_dir else Path("runs") / run_id
    writer = RunWriter(out_dir)
    writer.log(f"run_id={run_id} out={out_dir}")

    sess = GameSession(speed=cfg.speed)
    try:
        hello = sess.hello()
        cid = int(cfg.player_country)
        if cid < 0:
            cid = int(hello.get("player_country_id", INVALID))
        if cid == INVALID:
            raise RuntimeError("bridge reports no player country (front-end screen?)")
        enemy_cid = int(cfg.enemy_country)
        writer.log(f"player={cid} enemy={enemy_cid} policy={cfg.policy}")

        for cmd in cfg.setup_commands:
            sess.console(cmd)
        # Console commands are queued and only run on the next day tick.
        if cfg.setup_commands:
            sess.advance(2)

        start_day = sess.cur_day
        tracked: dict[int, dict] = {}
        obs = sess.observe([cid, enemy_cid])
        if cid not in obs or enemy_cid not in obs:
            raise RuntimeError("observation missing a country; check ids")

        if cfg.declare_war:
            for _ in range(6):
                if ((obs.get(cid) or {}).get("war") or {}).get("at_war"):
                    break
                sess.console(f"war {cid} {enemy_cid} {cfg.war_goal}")
                sess.advance(2)
                obs = sess.observe([cid, enemy_cid])
            start_day = sess.cur_day

        war = obs[cid].get("war") or {}
        _note_wars(tracked, obs[cid])
        if not war.get("at_war"):
            writer.log("WARNING: not at war after the fixture; the episode will end immediately")

        baseline = {
            "day": start_day,
            "our_power": _fleet_summary(obs[cid])["total_power"],
            "enemy_power": _fleet_summary(obs[enemy_cid])["total_power"],
        }
        writer.write_json("run.json", {
            "run_id": run_id, "player_country": cid, "enemy_country": enemy_cid,
            "war_goal": cfg.war_goal, "policy": cfg.policy,
            "config": cfg.__dict__, "start_day": start_day, "baseline": baseline,
            "status": "running",
        })

        policy = POLICIES.get(cfg.policy) or POLICIES["scripted"]
        fleet_policy.reset_refusals()
        next_sample = sess.cur_day
        end_reason = None
        last_war = war

        while sess.cur_day - start_day < cfg.max_days:
            our = _fleet_summary(obs[cid])
            enemy = _fleet_summary(obs[enemy_cid])
            last_war = obs[cid].get("war") or last_war
            _note_wars(tracked, obs[cid])
            _note_tracked(tracked, sess.last_tracked_wars)
            if sess.cur_day >= next_sample:
                writer.append_jsonl("samples.jsonl", {
                    "day": sess.cur_day, "our": our, "enemy": enemy, "war": last_war,
                    "tracked_wars": list(tracked.values()),
                    "score": {
                        "power_ratio": round(our["total_power"] /
                                             max(1e-6, enemy["total_power"]), 3),
                        "exhaustion_delta": _exhaustion_delta(last_war),
                    },
                })
                next_sample = sess.cur_day + cfg.sample_days

            if any(r.get("ended") for r in tracked.values()):
                end_reason = "war_ended"
                break
            if not tracked and not last_war.get("at_war"):
                end_reason = "not_at_war"
                break

            orders = policy(obs[cid], obs[enemy_cid], cfg, cid, enemy_cid)
            posted = _apply_orders(sess, orders, writer, sess.cur_day)
            if orders:
                writer.log(f"day={sess.cur_day} orders={posted}")

            sess.advance(cfg.decision_days)
            obs = sess.observe([cid, enemy_cid], war_ids=list(tracked))
            if cid not in obs:
                break
            _note_wars(tracked, obs[cid])
            _note_tracked(tracked, sess.last_tracked_wars)

        our = _fleet_summary(obs.get(cid) or {})
        enemy = _fleet_summary(obs.get(enemy_cid) or {})
        war = (obs.get(cid) or {}).get("war") or last_war
        if not end_reason:
            end_reason = "timeout"
        verdict, decided = _verdict(tracked)
        lost = [wid for wid, r in tracked.items() if r.get("lost_contact")]
        result = {
            "status": "done", "end_reason": end_reason, "verdict": verdict,
            "war_result": decided,
            "tracked_wars": list(tracked.values()),
            "lost_contact_war_ids": lost,
            "start_day": start_day, "end_day": sess.cur_day,
            "days": sess.cur_day - start_day,
            "final": {"our": our, "enemy": enemy, "war": war},
            "score": {
                "power_ratio": round(our["total_power"] / max(1e-6, enemy["total_power"]), 3),
                "exhaustion_delta": _exhaustion_delta(war),
                "enemy_power_lost_pct": round(
                    100.0 * (1 - enemy["total_power"] / max(1e-6, baseline["enemy_power"])), 1),
            },
        }
        writer.write_json("result.json", result)
        writer.log(f"end_reason={end_reason} verdict={verdict} days={result['days']} "
                   f"power_ratio={result['score']['power_ratio']}")
        return 0 if verdict == "win" else 1
    except Exception:
        writer.log(traceback.format_exc())
        writer.write_json("result.json", {"status": "error", "traceback": traceback.format_exc()})
        return 2
    finally:
        sess.close()
        writer.close()


def _exhaustion_delta(war: dict):
    try:
        ours = float(war.get("our_exhaustion"))
    except (TypeError, ValueError):
        return None
    vals = [float(o.get("exhaustion")) for o in (war.get("opponents") or [])
            if o.get("exhaustion") is not None]
    if not vals:
        return None
    return round(ours - sum(vals) / len(vals), 2)


if __name__ == "__main__":
    raise SystemExit(main())