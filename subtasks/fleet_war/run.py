"""Fleet-war subtask: command fleets, ignore the economy, win the war.

Run on the game host (Linux) next to the engine bridge:

    python -m subtasks fleet_war --enemy-country 7 --max-days 720

Episode loop: observe our own country (and enemy truth only for the separate
teacher log) -> one policy decision every `decision_days` -> post orders ->
`advance` -> sample -> stop on the bound war ending / timeout.

All outputs are streamed to JSONL.  Policy input only uses our own observation
(``foreign_fleets`` for visible enemies); enemy truth is logged separately.
"""
from __future__ import annotations

import argparse
import traceback
from pathlib import Path

from subtasks.common.dataset import RunWriter, make_run_id, safe_tag
from subtasks.common.harness import GameSession

from . import policy as fleet_policy
from .branching import (BranchState, load_branch, revalidate_wars, rng_metadata,
                        save_initial, visible_state_diff)
from .config import WarConfig, add_arguments, from_args
from .control import ControllerRegistry
from .coordination import reconcile_split
from .losses import FleetLossTracker
from .navigation import OrderTracker, TrafficGraph
from .objectives import ObjectiveTracker
from .policy import POLICIES, fleet_power, military_fleets, scripted_details
from .tracking import DecisionJournal, structured_params, result_summary
from .visibility import ContactMemory, sanitize_own_observation, visible_foreign_fleets
from .war_tracker import WarTracker

INVALID = 0xFFFFFFFF


def _extract_fleet_id(params) -> int | None:
    try:
        v = params[1]
        if isinstance(v, (list, tuple)) and len(v) == 2:
            if v[0] == 3 and isinstance(v[1], (tuple, list)) and len(v[1]) == 1:
                return int(v[1][0])
            return int(v[1])
    except (IndexError, TypeError, ValueError):
        return None
    return None


def _apply_orders(sess: GameSession, orders: list[tuple], writer: RunWriter, day: int,
                  decision_id: int | None = None, order_tracker: OrderTracker | None = None,
                  controller: ControllerRegistry | None = None) -> tuple[int, list[dict]]:
    """Post orders.  ``posted`` only means the call returned; acceptance is separate."""
    posted = 0
    results: list[dict] = []
    for name, params in orders:
        fid = _extract_fleet_id(params)
        rec = {"action": name, "params": structured_params(params),
               "target_fleet_id": fid, "decision_id": decision_id, "day": int(day)}
        try:
            res = sess.ec.execute_by_name(name, params)
        except Exception as exc:  # keep the episode alive on a single bad order
            rec.update({"posted": False, "accepted": False, "error": str(exc)})
            writer.append_jsonl("actions.jsonl", rec)
            results.append(rec)
            if order_tracker is not None and fid is not None:
                order_tracker.note_result(fid, name, False, day, str(exc))
            continue
        summary = result_summary(res)
        rec.update(summary)
        writer.append_jsonl("actions.jsonl", rec)
        results.append(rec)
        posted += 1
        ok = bool(summary["accepted"])
        if controller is not None and fid is not None:
            controller.record_command(fid, "policy_scripted", day, name)
        if order_tracker is not None and fid is not None:
            order_tracker.note_result(fid, name, ok, day,
                                      str(summary.get("message") or ""),
                                      summary.get("status"))
        # Remember refusals with cooldown, not permanently.
        if fid is not None:
            if name == "fleet_jump_drive":
                fleet_policy.note_jump(fid, ok, day=day)
            elif name == "fleet_set_cloaking":
                fleet_policy.note_cloak(fid, ok, day=day)
    return posted, results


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
            "in_ftl": bool(f.get("in_ftl")),
            "cloaked": bool(f.get("cloaked")),
            "orders": f.get("orders") or [],
            "order_count": f.get("order_count", len(f.get("orders") or [])),
            "jump_ready": f.get("jump_ready"),
            "can_cancel_orders": f.get("can_cancel_orders"),
        } for f in fleets],
        "total_power": round(fleet_power(fleets), 2),
        "total_ships": sum(int(f.get("ship_count") or 0) for f in fleets),
    }


# Legacy dict helpers kept for the original offline test; the runner uses WarTracker.
def _note_wars(tracked: dict[int, dict], country_obs: dict) -> None:
    for w in (country_obs.get("war") or {}).get("wars") or []:
        wid = w.get("war_id")
        if wid is None:
            continue
        rec = tracked.setdefault(int(wid), {"war_id": int(wid), "side": None,
                                           "ended": False, "attacker_won": None,
                                           "defender_won": None, "outcome_for_us": None,
                                           "attackers": [], "defenders": [],
                                           "attacker_goal": None, "defender_goal": None,
                                           "lost_contact": False})
        for k in ("side", "ended", "attacker_won", "defender_won", "outcome",
                  "outcome_for_us", "started_year", "attackers", "defenders",
                  "attacker_goal", "defender_goal", "attacker_goal_accomplished",
                  "defender_goal_accomplished"):
            if k in w and w[k] is not None:
                rec[k] = w[k]


def _note_tracked(tracked: dict[int, dict], rows) -> None:
    for row in rows or []:
        wid = row.get("war_id")
        if wid is None:
            continue
        wid = int(wid)
        rec = tracked.setdefault(wid, {"war_id": wid, "side": None, "ended": False,
                                       "attacker_won": None, "defender_won": None,
                                       "outcome_for_us": None, "attackers": [],
                                       "defenders": [], "attacker_goal": None,
                                       "defender_goal": None, "lost_contact": False})
        term = row.get("terminal")
        if isinstance(term, dict):
            rec["ended"] = True
            rec["attacker_won"] = term.get("attacker_won")
            rec["defender_won"] = term.get("defender_won")
            rec["terminal"] = term
            rec["attackers"] = term.get("attackers") or rec.get("attackers") or []
            rec["defenders"] = term.get("defenders") or rec.get("defenders") or []
        if not row.get("present"):
            if not rec.get("ended"):
                rec["lost_contact"] = True
            continue
        for k in ("ended", "attacker_won", "defender_won", "started_year",
                  "attackers", "defenders", "attacker_goal", "defender_goal",
                  "attacker_goal_accomplished", "defender_goal_accomplished"):
            if k in row:
                rec[k] = row[k]


def _verdict(tracked: dict[int, dict], target_war_id: int | None = None) -> tuple[str, dict | None]:
    rows = list(tracked.values())
    if target_war_id:
        rows = [r for r in rows if int(r.get("war_id", -1)) == int(target_war_id)]
    ended = [r for r in rows if r.get("ended")]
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
    if rec.get("outcome_for_us") in ("win", "loss", "draw"):
        return rec["outcome_for_us"], rec
    return "unknown", rec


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


def _sync_trackers(tracker: WarTracker, sess: GameSession, own_obs: dict,
                   day: int | None = None) -> None:
    tracker.note_observation(own_obs, day)
    tracker.note_tracked(getattr(sess, "last_tracked_wars", None), day)
    tracker.note_terminals(getattr(sess, "last_war_terminals", None))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="subtasks fleet_war",
                                 description="Command fleets in a war and log the episode.")
    add_arguments(ap)
    cfg: WarConfig = from_args(ap.parse_args(argv))

    run_id = make_run_id("fleet_war")
    if cfg.tag:
        run_id += "_" + safe_tag(cfg.tag)
    out_dir = Path(cfg.out_dir) if cfg.out_dir else Path("runs") / run_id
    writer = RunWriter(out_dir, binary=False)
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

        state = BranchState.load(cfg.resume_state) if cfg.resume_state else BranchState()
        restored = False
        load_info = None
        if cfg.load_save:
            expected_day = state.last_day if state.last_day else None
            load_info = load_branch(sess, cfg.load_save, expected_day=expected_day,
                                    wait_ms=30000)
            writer.log(f"loaded branch save day={load_info['day']} (no advance)")
            comps = state.restore(cid, enemy_cid)
            tracker = comps["war_tracker"]
            memory = comps["memory"]
            objectives = comps["objectives"]
            order_tracker = comps["orders"]
            losses = comps["losses"]
            controller = comps["controller"]
            restored = True
        else:
            for cmd in cfg.setup_commands:
                sess.console(cmd)
            if cfg.setup_commands:
                sess.advance(2)
            tracker = WarTracker(cid, enemy_cid,
                                 target_war_id=cfg.target_war_id or None)
            memory = ContactMemory(ttl_days=cfg.memory_days)
            objectives = ObjectiveTracker(cid, enemy_cid, set(cfg.objective_systems))
            order_tracker = OrderTracker()
            losses = FleetLossTracker()
            controller = ControllerRegistry()
            for cmd in cfg.setup_commands:
                controller.record_ship_source(
                    sess.cur_day, "ours", "setup_console_command",
                    count=None, ship_ids=[])

        start_day = sess.cur_day
        war_ids = tracker.tracked_ids()
        obs = sess.observe([cid, enemy_cid], war_ids=war_ids)
        if cid not in obs or enemy_cid not in obs:
            raise RuntimeError("observation missing a country; check ids")
        if not restored and cfg.declare_war:
            for _ in range(6):
                if ((obs.get(cid) or {}).get("war") or {}).get("at_war"):
                    break
                sess.console(f"war {cid} {enemy_cid} {cfg.war_goal}")
                sess.advance(2)
                obs = sess.observe([cid, enemy_cid], war_ids=tracker.tracked_ids())
            start_day = sess.cur_day
        if restored:
            reval = revalidate_wars(sess, tracker, cid, enemy_cid)
            obs = sess.observe([cid, enemy_cid], war_ids=tracker.tracked_ids())
            diff = (visible_state_diff(state.last_observation, obs.get(cid) or {})
                    if state.last_observation else [])
            writer.write_json("branch.json", {
                "branch_id": cfg.branch_id or run_id,
                "loaded": load_info, "revalidation": {
                    "revalidated_war_ids": reval["revalidated_war_ids"],
                    "missing_war_ids": reval["missing_war_ids"],
                    "bound_war_id": reval["bound_war_id"]},
                "restored_from_state": bool(cfg.resume_state),
                "visible_state_diff": diff,
                "days_advanced_after_load": 0,
            })
            writer.log(f"branch restored war_ids={reval['revalidated_war_ids']} "
                       f"visible_diffs={len(diff)}")

        # E02: AI lock cannot be proven from this observation alone; record honestly.
        lock_ok = False
        controller.configure_lock(None, None, verified=lock_ok,
                                  reason="not_probed" if not cfg.verify_ai_lock else
                                  "no_engine_ai_lock_probe")
        if cfg.verify_ai_lock and cfg.sample_id:
            controller.mark_lock_failed(cfg.sample_id, "ai_lock_unverified")

        _sync_trackers(tracker, sess, obs.get(cid) or {}, sess.cur_day)
        own_obs = sanitize_own_observation(obs.get(cid) or {})
        enemy_obs = obs.get(enemy_cid) or {}
        journal = DecisionJournal(writer, memory=memory)
        journal.seq = state.journal_seq
        pending_split = state.pending_split

        if cfg.init_save:
            save_info = save_initial(sess, cfg.init_save, cfg.save_path)
            writer.append_jsonl("branch_saves.jsonl", {"day": sess.cur_day,
                                                       "kind": "init_save", **save_info})
            writer.log(f"init save requested: {save_info['name']} ok={save_info['ok']}")

        baseline = {
            "day": start_day,
            "our_power": _fleet_summary(own_obs)["total_power"],
            # teacher truth: eval only; never part of policy input or samples
            "enemy_power_teacher": _fleet_summary(enemy_obs)["total_power"],
        }
        rng_info = rng_metadata(cfg.rng_mode, cfg.sample_id)
        writer.write_json("run.json", {
            "run_id": run_id, "player_country": cid, "enemy_country": enemy_cid,
            "war_goal": cfg.war_goal, "policy": cfg.policy,
            "config": cfg.__dict__, "start_day": start_day, "baseline": baseline,
            "visibility": "own country observation + foreign_fleets only",
            "teacher_truth_separate": bool(cfg.teacher_truth),
            "rng": rng_info, "status": "running",
        })

        if not ((obs.get(cid) or {}).get("war") or {}).get("at_war"):
            writer.log("WARNING: not at war after the fixture; the episode may end immediately")

        policy_fn = POLICIES.get(cfg.policy) or POLICIES["scripted"]
        commander = None
        if cfg.policy in ("advance", "defend", "learned"):
            from .command import Commander
            commander = Commander(cfg, cid, enemy_cid)
        fleet_policy.reset_refusals()
        next_sample = sess.cur_day
        end_reason = None
        last_war = (obs.get(cid) or {}).get("war") or {}
        last_actions: list[tuple] = []
        decision_count = 0

        while sess.cur_day - start_day < cfg.max_days:
            own_raw = obs.get(cid) or {}
            enemy_raw = obs.get(enemy_cid) or {}
            own_obs = sanitize_own_observation(own_raw)
            _sync_trackers(tracker, sess, own_raw, sess.cur_day)

            if journal.has_pending():
                journal.note_feedback(sess.cur_day, own_obs)
            snap = journal.log_observation(own_obs, sess.cur_day)
            if cfg.teacher_truth:
                journal.log_teacher(enemy_raw, sess.cur_day)

            graph = TrafficGraph(own_obs)
            order_states = order_tracker.update(own_obs, sess.cur_day, graph)
            writer.append_jsonl("orders.jsonl", {"day": sess.cur_day,
                                                 "states": order_states})
            obj_res = objectives.update(own_obs, sess.cur_day)
            writer.append_jsonl("objectives.jsonl", obj_res)
            loss_events = losses.record(own_obs, sess.cur_day, last_actions)
            if loss_events:
                writer.append_jsonl("losses.jsonl", {"day": sess.cur_day,
                                                     "events": loss_events})

            if pending_split:
                rec = reconcile_split(
                    pending_split.get("before_fleets") or [], own_obs.get("fleets") or [],
                    pending_split.get("parent_id"), pending_split.get("ship_ids") or [])
                writer.append_jsonl("formation.jsonl", {"day": sess.cur_day,
                                                        "kind": "split", **rec})
                if rec["status"] == "confirmed" and rec.get("new_fleet_id") is not None:
                    controller.assign(int(rec["new_fleet_id"]), "policy_scripted",
                                      sess.cur_day)
                    controller.record_ship_source(
                        sess.cur_day, "ours", "split_fleet",
                        fleet_id=int(rec["new_fleet_id"]),
                        ship_ids=rec.get("moved_ship_ids") or [])
                    pending_split = None

            our = _fleet_summary(own_obs)
            enemy_summary = _fleet_summary(enemy_raw)
            last_war = own_raw.get("war") or last_war
            if sess.cur_day >= next_sample:
                vis_enemies = visible_foreign_fleets(own_obs)
                visible_enemy_power = fleet_power(
                    [f for f in vis_enemies
                     if str(f.get("ship_class") or "") in fleet_policy.MILITARY_CLASSES])
                writer.append_jsonl("samples.jsonl", {
                    "day": sess.cur_day, "our": our,
                    "visible_enemies": vis_enemies,
                    "enemy_teacher_ref": "teacher.jsonl" if cfg.teacher_truth else None,
                    "war": last_war,
                    "tracked_wars": list(tracker.wars.values()),
                    "war_terminals": list(tracker.terminals.values()),
                    "score": {
                        # policy-visible score; teacher enemy truth is not in samples
                        "power_ratio": round(our["total_power"] /
                                             max(1e-6, visible_enemy_power), 3),
                        "exhaustion_delta": _exhaustion_delta(last_war),
                    },
                })
                next_sample = sess.cur_day + cfg.sample_days

            if tracker.bound_ended():
                end_reason = "war_ended"
                break
            if not tracker.wars and not last_war.get("at_war"):
                end_reason = "not_at_war"
                break

            if commander is not None:
                orders, candidates = commander.decide(snap)
                if commander.model is not None:
                    writer.append_jsonl("forecasts.jsonl", {
                        "day": sess.cur_day, "top_systems": commander.model.forecasts()})
                rejected = []
            elif cfg.policy == "scripted":
                details = scripted_details(own_obs, enemy_raw if cfg.omniscient else None,
                                           cfg, cid, enemy_cid, day=sess.cur_day)
                orders = details["orders"]
                candidates = details["candidates"]
                rejected = details["rejected"]
            else:
                orders = policy_fn(own_obs, None, cfg, cid, enemy_cid, day=sess.cur_day)
                candidates, rejected = [], []

            decision_id = journal.record_decision(sess.cur_day, own_obs, orders,
                                                  candidates, rejected, snap)
            decision_count += 1
            if orders:
                prev_fleets = own_obs.get("fleets") or []
                # capture split expectation before posting
                for name, params in orders:
                    if name == "split_fleet":
                        try:
                            ship_ids = [int(x) for x in params[2][1]]
                            pending_split = {
                                "parent_id": int(params[1][1]),
                                "ship_ids": ship_ids,
                                "before_fleets": [dict(f) for f in prev_fleets],
                            }
                        except (IndexError, TypeError, ValueError):
                            pass
            posted, results = _apply_orders(
                sess, orders, writer, sess.cur_day, decision_id=decision_id,
                order_tracker=order_tracker, controller=controller)
            journal.note_order_results(decision_id, sess.cur_day, results)
            if commander is not None:
                commander.feedback(results)
            last_actions = list(orders)
            if orders:
                writer.log(f"day={sess.cur_day} orders_posted={posted} accepted="
                           f"{sum(1 for r in results if r.get('accepted'))}")

            sess.advance(cfg.decision_days)
            obs = sess.observe([cid, enemy_cid], war_ids=tracker.tracked_ids())
            if cid not in obs:
                break
            _sync_trackers(tracker, sess, obs.get(cid) or {}, sess.cur_day)

        own_obs = sanitize_own_observation(obs.get(cid) or {})
        if journal.has_pending():
            journal.note_feedback(sess.cur_day, own_obs)
        our = _fleet_summary(own_obs)
        enemy = _fleet_summary(obs.get(enemy_cid) or {})
        war = (obs.get(cid) or {}).get("war") or last_war
        if not end_reason:
            end_reason = "timeout"
        verdict, decided = tracker.verdict()
        lost = [wid for wid, r in tracker.wars.items() if r.get("lost_contact")]
        branch_save = None
        if cfg.branch_save:
            save_res = sess.save_game(cfg.branch_save)
            branch_save = {"name": cfg.branch_save, "ok": bool(save_res.get("ok", True)),
                           "response": save_res}
            writer.append_jsonl("branch_saves.jsonl", {"day": sess.cur_day,
                                                       "kind": "branch_save", **branch_save})
        branch_state = BranchState.capture(
            policy=cfg.policy, war_tracker=tracker, memory=memory,
            objectives=objectives, orders=order_tracker, losses=losses,
            controller=controller, journal_seq=journal.seq,
            command_history=[], pending_split=pending_split,
            rng=rng_info, sample_id=cfg.sample_id, branch_id=cfg.branch_id or run_id,
            last_observation=own_obs, last_day=sess.cur_day)
        branch_state.save(out_dir / "branch_state.json")
        result = {
            "status": "done", "end_reason": end_reason, "verdict": verdict,
            "war_result": decided,
            "tracked_wars": list(tracker.wars.values()),
            "war_terminals": list(tracker.terminals.values()),
            "lost_contact_war_ids": lost,
            "start_day": start_day, "end_day": sess.cur_day,
            "days": sess.cur_day - start_day,
            "decisions": decision_count,
            "final": {"our": our, "enemy_teacher": enemy,
                      "enemy_truth_for_eval_only": True, "war": war},
            "objectives": {"score": objectives.update(own_obs, sess.cur_day)["score"],
                           "events": objectives.events},
            "loss_summary": losses.summary(),
            "controller": {"violations": controller.violations,
                           "lock": controller.lock,
                           "ship_sources": controller.ship_sources[-20:]},
            "branch": {"branch_id": cfg.branch_id or run_id,
                       "load": load_info, "save": branch_save,
                       "state_file": str(out_dir / "branch_state.json"),
                       "rng": rng_info},
            "score": {
                "power_ratio": round(our["total_power"] /
                                     max(1e-6, enemy["total_power"]), 3),
                "exhaustion_delta": _exhaustion_delta(war),
                "enemy_power_lost_pct": round(
                    100.0 * (1 - enemy["total_power"] /
                             max(1e-6, baseline["enemy_power_teacher"])), 1),
            },
        }
        writer.write_json("result.json", result)
        writer.log(f"end_reason={end_reason} verdict={verdict} days={result['days']} "
                   f"power_ratio={result['score']['power_ratio']} decisions={decision_count}")
        return 0 if verdict == "win" else 1
    except Exception:
        writer.log(traceback.format_exc())
        writer.write_json("result.json", {"status": "error", "traceback": traceback.format_exc()})
        return 2
    finally:
        sess.close()
        writer.close()


if __name__ == "__main__":
    raise SystemExit(main())
