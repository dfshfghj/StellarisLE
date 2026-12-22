"""Strategic objective tracking (R05).

Distinguishes sovereignty (owner_id), actual control/occupation when the payload
provides it, contested systems, valid war-goal systems and loss of garrison.
Temporary rule per gap list: script-designated objective systems + confirmed
friendly garrison events.  Losing visibility never counts as losing a system;
defeating a garrison (no friendly fleet/control evidence) never counts as capture.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .visibility import visible_foreign_fleets


def _sid(s: dict) -> int:
    return int(s.get("system_id", s.get("id", -1)))


def _own_fleets_in(obs: dict, sid: int) -> list[dict]:
    out = []
    for f in obs.get("fleets") or []:
        if not isinstance(f, dict):
            continue
        cls = str(f.get("ship_class") or "")
        if cls.startswith("shipclass_military") and int(f.get("ship_count") or 0) > 0 \
                and int(f.get("system_id", -1)) == int(sid):
            out.append(f)
    return out


def _enemy_fleets_in(obs: dict, sid: int) -> list[dict]:
    return [f for f in visible_foreign_fleets(obs)
            if int(f.get("system_id", -1)) == int(sid)]


def system_status(s: dict, obs: dict, cid: int, enemy_cid: int,
                  objective_systems: set[int] | None = None) -> dict:
    sid = _sid(s)
    owner = s.get("owner_id")
    owner = None if owner is None else int(owner)
    intel = s.get("intel_level")
    intel = None if intel is None else int(intel)
    controller = s.get("controller_id", s.get("effective_controller"))
    controller = None if controller is None else int(controller)
    occupation = s.get("occupied")
    contested = bool(_enemy_fleets_in(obs, sid)) and bool(_own_fleets_in(obs, sid))
    if s.get("contested") is True:
        contested = True
    own_here = _own_fleets_in(obs, sid)
    enemy_here = _enemy_fleets_in(obs, sid)
    held_by_us = bool(own_here) and not enemy_here
    effective = controller if controller is not None else (cid if held_by_us else None)
    if occupation is True and effective is None:
        effective = enemy_cid
    observed = intel is None or intel > 0 or bool(s.get("is_own"))
    if owner == cid:
        status = "owned"
    elif owner == enemy_cid:
        status = "enemy"
    elif owner is not None:
        status = "third_party"
    else:
        status = "unknown"
    if effective == cid and owner != cid:
        status = "occupied_by_us"
    elif effective == enemy_cid and owner != enemy_cid:
        status = "occupied_by_enemy"
    if contested:
        status = "contested"
    if intel is not None and intel <= 0 and not s.get("is_own"):
        observed = False
        if not own_here and not enemy_here:
            status = "unknown"
    disabled = bool(s.get("garrison_disabled") or s.get("defense_disabled")
                    or s.get("disabled"))
    is_objective = sid in (objective_systems or set())
    return {
        "system_id": sid,
        "sovereign_owner_id": owner,
        "controller_id": effective,
        "intel_level": intel,
        "observed": observed,
        "status": status,
        "contested": contested,
        "held_by_us": held_by_us,
        "garrison_disabled": disabled,
        "objective": is_objective,
        "ceded": bool(owner == cid),
        "occupation_score": 1.0 if status == "occupied_by_us" else 0.0,
        "starbase_owner_ignored": True,
    }


def evaluate_systems(obs: dict, cid: int, enemy_cid: int,
                     objective_systems: set[int] | None = None) -> dict[int, dict]:
    out = {}
    for s in ((obs.get("galaxy") or {}).get("systems") or []):
        if not isinstance(s, dict):
            continue
        st = system_status(s, obs, cid, enemy_cid, objective_systems)
        out[st["system_id"]] = st
    return out


@dataclass
class ObjectiveTracker:
    cid: int
    enemy_cid: int
    objective_systems: set[int] = field(default_factory=set)
    memory: dict[int, dict] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)

    def update(self, obs: dict, day: int) -> dict:
        current = evaluate_systems(obs, self.cid, self.enemy_cid, self.objective_systems)
        lost = []
        captured = []
        for sid, st in current.items():
            prev = self.memory.get(sid)
            # invisible systems do not count as lost
            if not st["observed"] and prev is not None:
                kept = dict(prev)
                kept["observed"] = False
                kept["stale"] = True
                current[sid] = kept
                continue
            if prev is not None:
                if prev.get("held_by_us") and st["observed"] and not st["held_by_us"]:
                    ev = {"day": int(day), "type": "lost_hold", "system_id": sid,
                          "status": st["status"]}
                    lost.append(ev)
                    self.events.append(ev)
                if not prev.get("held_by_us") and st["held_by_us"]:
                    ev = {"day": int(day), "type": "confirmed_hold", "system_id": sid,
                          "status": st["status"], "ceded": st["ceded"]}
                    captured.append(ev)
                    self.events.append(ev)
            self.memory[sid] = dict(st)
        # keep objective systems that vanished from observation as stale memory
        for sid in self.objective_systems:
            if sid not in current and sid in self.memory:
                kept = dict(self.memory[sid])
                kept["observed"] = False
                kept["stale"] = True
                current[sid] = kept
        score = 0.0
        for sid, st in current.items():
            if st.get("status") == "occupied_by_us":
                score += 1.0
            elif st.get("held_by_us") and self.objective_systems and sid in self.objective_systems:
                score += 0.5
        return {
            "day": int(day),
            "systems": current,
            "newly_lost": lost,
            "newly_held": captured,
            "score": round(score, 3),
        }

    def to_dict(self) -> dict:
        return {"cid": self.cid, "enemy_cid": self.enemy_cid,
                "objective_systems": sorted(self.objective_systems),
                "memory": self.memory, "events": self.events}

    @classmethod
    def from_dict(cls, data: dict) -> "ObjectiveTracker":
        t = cls(int(data["cid"]), int(data["enemy_cid"]),
                objective_systems={int(x) for x in (data.get("objective_systems") or [])})
        t.memory = {int(k): dict(v) for k, v in (data.get("memory") or {}).items()}
        t.events = list(data.get("events") or [])
        return t