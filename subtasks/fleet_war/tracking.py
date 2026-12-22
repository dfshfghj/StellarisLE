"""Structured observation / decision journal for the fleet-war subtask (R03).

Records written by the runner (all JSONL, streamed per line):
  daily_observations.jsonl  one row per decision day: visible own fleets, visible
                            enemies, known systems / intel counts, current orders,
                            position trajectory link and fleet ship IDs.
  teacher.jsonl             enemy truth kept outside the policy input (for analysis).
  decisions.jsonl           decision id, day, visible-state digest, structured params,
                            candidates, rejected reasons, empty decision marker.
  order_results.jsonl       one row per posted action with accepted/refused/queued/
                            applied and the engine error, written when the call returns.
  feedback.jsonl            next-day observable effect per decision (fleet/system/
                            order/power deltas).

Every record carries decision_id so a dataset consumer can rebuild what was visible
at decision time, which action was chosen, and what happened on the following day.
"""
from __future__ import annotations

import json
from hashlib import sha1
from pathlib import Path
from typing import Any

from .visibility import ContactMemory, known_system_ids, teacher_truth, visible_foreign_fleets


def structured_params(params: Any) -> Any:
    """Convert Engine API ``[(tag, value), ...]`` params to canonical JSON."""
    if isinstance(params, (list, tuple)):
        out = []
        for item in params:
            if (isinstance(item, (list, tuple)) and len(item) == 2
                    and isinstance(item[0], int)):
                tag, val = item
                out.append({"tag": int(tag), "value": structured_params(val)})
            else:
                out.append(structured_params(item))
        return out
    if isinstance(params, dict):
        return {str(k): structured_params(v) for k, v in params.items()}
    if isinstance(params, (str, int, float, bool)) or params is None:
        return params
    return str(params)


def result_summary(res: dict | None) -> dict:
    res = res or {}
    status = res.get("status")
    ok_raw = res.get("ok")
    accepted = bool(ok_raw) if ok_raw is not None else status in ("APPLIED", "QUEUED", "OK")
    return {
        "posted": True,
        "accepted": accepted,
        "status": status,
        "ok": ok_raw,
        "error_code": res.get("error_code"),
        "message": res.get("message"),
        "instant_changes": res.get("instant_changes"),
        "entities": res.get("entities") or res.get("entity_refs"),
        "raw_keys": sorted(res.keys()),
    }


def _orders_of(f: dict) -> list[dict]:
    out = []
    for o in f.get("orders") or []:
        if not isinstance(o, dict):
            continue
        out.append({
            "type": o.get("type"),
            "ref_id": o.get("ref_id"),
            "aux": o.get("aux"),
            "executing": bool(o.get("executing")),
            "vtable_rva": o.get("vtable_rva"),
            "type_id": o.get("type_id"),
        })
    return out


def _pos(f: dict):
    p = f.get("pos")
    if not isinstance(p, dict):
        return None
    return (float(p.get("x", 0.0)), float(p.get("y", 0.0)),
            float(p.get("z", 0.0)), p.get("origin"))


def fleet_records(obs: dict, day: int, prev_positions: dict[int, tuple] | None = None) -> list[dict]:
    prev_positions = prev_positions or {}
    out = []
    for f in obs.get("fleets") or []:
        if not isinstance(f, dict):
            continue
        fid = int(f.get("fleet_id", -1))
        pos = _pos(f)
        prev = prev_positions.get(fid)
        link = None
        if pos is not None and prev is not None:
            link = {
                "dx": round(pos[0] - prev[0], 1),
                "dy": round(pos[1] - prev[1], 1),
                "dz": round(pos[2] - prev[2], 1),
                "same_system_origin": pos[3] == prev[3],
            }
        out.append({
            "fleet_id": fid,
            "name_key": f.get("name_key"),
            "ship_class": f.get("ship_class"),
            "system_id": int(f.get("system_id", -1)),
            "power": round(float(f.get("military_power") or 0.0), 2),
            "ships": int(f.get("ship_count") or 0),
            "ship_ids": [int(s.get("ship_id")) for s in (f.get("ships") or [])
                         if isinstance(s, dict) and s.get("ship_id") is not None],
            "in_combat": bool(f.get("in_combat")),
            "in_ftl": bool(f.get("in_ftl")),
            "cloaked": bool(f.get("cloaked")),
            "stance": f.get("stance"),
            "pos": pos,
            "trajectory": link,
            "orders": _orders_of(f),
            "order_count": f.get("order_count", len(f.get("orders") or [])),
            "jump_ready": f.get("jump_ready"),
            "can_cancel_orders": f.get("can_cancel_orders"),
        })
    return out


def visible_enemy_records(obs: dict, previous=None) -> list[dict]:
    out = []
    for f in visible_foreign_fleets(obs):
        pos = _pos(f) if {"x", "y", "origin"}.issubset(f.get("pos") or {}) else None
        if pos and pos[3] != f.get("system_id"):
            pos = None
        key = (f.get("owner_id"), f.get("fleet_id"))
        prev = (previous or {}).get(key)
        velocity = None
        if pos and prev and pos[3] == prev[3]:
            velocity = tuple(round(pos[i] - prev[i], 1) for i in range(3))
        out.append({
            "pos": pos,
            "velocity_per_day": velocity,
            "fleet_id": int(f.get("fleet_id", -1)),
            "system_id": int(f.get("system_id", -1)),
            "owner_id": f.get("owner_id"),
            "ship_class": f.get("ship_class"),
            "power": round(float(f.get("military_power") or 0.0), 2),
            "ships": int(f.get("ship_count") or 0),
            "in_combat": bool(f.get("in_combat")),
            "at_war": f.get("at_war"),
        })
    return out


def intel_counts(obs: dict) -> list[int]:
    counts = [0, 0, 0, 0, 0]
    for s in ((obs.get("galaxy") or {}).get("systems") or []):
        lv = int(s.get("intel_level") or 0)
        if 0 <= lv <= 4:
            counts[lv] += 1
    return counts


def observation_snapshot(obs: dict, day: int,
                         prev_positions: dict[int, tuple] | None = None,
                         previous_contacts=None) -> dict:
    fleets = fleet_records(obs, day, prev_positions)
    enemies = visible_enemy_records(obs, previous_contacts)
    known = known_system_ids(obs)
    systems = []
    for s in (obs.get("galaxy") or {}).get("systems") or []:
        sid = s.get("system_id", s.get("id"))
        if sid not in known:
            continue
        intel = int(s.get("intel_level") or 0)
        systems.append({"system_id": sid, "intel": intel,
                        "owner": s.get("owner_id") if intel or s.get("is_own") else None,
                        "lanes": [v for v in s.get("lanes") or [] if v in known]})
    return {
        "day": int(day),
        "country_id": obs.get("country_id"),
        "fleets": fleets,
        "visible_enemies": enemies,
        "known_system_ids": sorted(known),
        "systems": systems,
        "intel_counts": intel_counts(obs),
        "fleet_ids": [f["fleet_id"] for f in fleets],
        "enemy_contact_ids": [e["fleet_id"] for e in enemies],
    }


def state_digest(snapshot: dict) -> str:
    blob = json.dumps({
        "fleets": snapshot.get("fleets"),
        "visible_enemies": snapshot.get("visible_enemies"),
        "known_systems": snapshot.get("known_system_ids"),
    }, sort_keys=True, ensure_ascii=False)
    return sha1(blob.encode("utf-8")).hexdigest()[:16]


class DecisionJournal:
    def __init__(self, writer, memory: ContactMemory | None = None):
        self.writer = writer
        self.memory = memory or ContactMemory()
        self.seq = 0
        self.prev_positions: dict[int, tuple] = {}
        self._contact_day = None
        self._contact_positions = {}
        self._last_fleets: dict[int, dict] = {}
        self._pending_feedback: dict[int, dict] = {}

    def log_observation(self, obs: dict, day: int) -> dict:
        previous = self._contact_positions if self._contact_day == day - 1 else None
        snap = observation_snapshot(obs, day, self.prev_positions, previous)
        self._contact_day = day
        self._contact_positions = {(f["owner_id"], f["fleet_id"]): f["pos"]
                                   for f in snap["visible_enemies"] if f["pos"] is not None}
        for f in snap["fleets"]:
            if f.get("pos") is not None:
                self.prev_positions[f["fleet_id"]] = tuple(f["pos"])
        self.memory.update(obs, day)
        self.writer.append_jsonl("daily_observations.jsonl", {
            "day": int(day), "state_digest": state_digest(snap),
            "snapshot": snap,
            "visible_enemy_ids": snap["enemy_contact_ids"],
            "remembered_contacts": self.memory.remembered(),
        })
        self._last_fleets = {f["fleet_id"]: f for f in snap["fleets"]}
        return snap

    def log_teacher(self, obs_enemy: dict | None, day: int) -> None:
        if not obs_enemy:
            return
        self.writer.append_jsonl("teacher.jsonl", {
            "day": int(day),
            "teacher": teacher_truth(obs_enemy),
            "fleets": fleet_records(obs_enemy, day),
        })

    def record_decision(self, day: int, obs: dict, actions: list[tuple],
                        candidates: list[dict], rejected: list[dict],
                        snap: dict | None = None) -> int:
        self.seq += 1
        did = self.seq
        snap = snap or observation_snapshot(obs, day, self.prev_positions)
        rows = [{
            "action": name,
            "params": structured_params(params),
            "target_fleet_id": _extract_fleet_id(params),
        } for name, params in actions]
        rec = {
            "decision_id": did,
            "day": int(day),
            "state_digest": state_digest(snap),
            "visible_enemy_ids": snap.get("enemy_contact_ids"),
            "fleet_ids": snap.get("fleet_ids"),
            "actions": rows,
            "empty": len(rows) == 0,
            "candidates": candidates or [],
            "rejected": rejected or [],
        }
        self.writer.append_jsonl("decisions.jsonl", rec)
        self._pending_feedback[did] = {
            "decision_id": did, "day": int(day), "actions": rows,
            "fleets": {f["fleet_id"]: f for f in snap.get("fleets") or []},
        }
        return did

    def note_order_results(self, decision_id: int, day: int, results: list[dict]) -> None:
        for i, r in enumerate(results):
            row = {"decision_id": int(decision_id), "day": int(day), "index": i}
            row.update(r)
            self.writer.append_jsonl("order_results.jsonl", row)

    def note_feedback(self, day: int, obs: dict) -> None:
        """Compare next observed fleets against the decision-time snapshot."""
        if not self._pending_feedback:
            return
        now = {int(f["fleet_id"]): f for f in (obs.get("fleets") or [])
               if isinstance(f, dict) and f.get("fleet_id") is not None}
        for did, pend in list(self._pending_feedback.items()):
            affected = sorted({a["target_fleet_id"] for a in pend["actions"]
                               if a.get("target_fleet_id") is not None})
            deltas = {}
            for fid in affected:
                before = (pend["fleets"] or {}).get(fid) or {}
                after = now.get(fid)
                if after is None:
                    deltas[str(fid)] = {"present": False, "before_system": before.get("system_id")}
                    continue
                deltas[str(fid)] = {
                    "present": True,
                    "system_before": before.get("system_id"),
                    "system_after": int(after.get("system_id", -1)),
                    "orders_after": _orders_of(after),
                    "in_ftl_after": bool(after.get("in_ftl")),
                    "power_before": before.get("power"),
                    "power_after": round(float(after.get("military_power") or 0.0), 2),
                    "ship_count_after": int(after.get("ship_count") or 0),
                }
            self.writer.append_jsonl("feedback.jsonl", {
                "decision_id": did, "decision_day": pend["day"],
                "observed_day": int(day), "days_elapsed": int(day) - pend["day"],
                "fleet_deltas": deltas,
            })
            del self._pending_feedback[did]

    def has_pending(self) -> bool:
        return bool(self._pending_feedback)

    def reconstruct(self, decision_id: int, out_dir: str | Path | None = None) -> dict | None:
        """Rebuild one decision record with its order results and feedback.

        Reads the streamed files when ``out_dir`` is provided, otherwise uses the
        in-memory pending record only.
        """
        decision = None
        if out_dir is not None:
            base = Path(out_dir)
            for line in (base / "decisions.jsonl").read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                if int(r.get("decision_id", -1)) == int(decision_id):
                    decision = r
                    break
            results, feedback = [], None
            p = base / "order_results.jsonl"
            if p.exists():
                for line in p.read_text(encoding="utf-8").splitlines():
                    r = json.loads(line)
                    if int(r.get("decision_id", -1)) == int(decision_id):
                        results.append(r)
            p = base / "feedback.jsonl"
            if p.exists():
                for line in p.read_text(encoding="utf-8").splitlines():
                    r = json.loads(line)
                    if int(r.get("decision_id", -1)) == int(decision_id):
                        feedback = r
                        break
            if decision is not None:
                decision = dict(decision)
                decision["order_results"] = results
                decision["feedback"] = feedback
        return decision


def _extract_fleet_id(params) -> int | None:
    try:
        v = params[1]
        if isinstance(v, (list, tuple)) and len(v) == 2:
            return int(v[1])
    except (IndexError, TypeError, ValueError):
        return None
    return None
