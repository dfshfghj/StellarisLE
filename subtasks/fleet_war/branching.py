"""Save branching / resume for the fleet-war subtask (E01).

Supports:
  * initial fixture save after setup (before the first decision),
  * loading a branch save into a fresh simulator + restoring memory / command
    history / war ids, re-validating tracked war ids by observation (without
    advancing a game day), and comparing the visible state before/after,
  * distinguishing a reproducible continuation (same engine save state) from
    repeated samples from one branch (combat RNG not preserved across reloads).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .control import ControllerRegistry
from .losses import FleetLossTracker
from .navigation import OrderTracker
from .objectives import ObjectiveTracker
from .visibility import ContactMemory
from .war_tracker import WarTracker


def rng_metadata(mode: str, sample_id: str = "") -> dict:
    mode = str(mode or "save_state")
    if mode == "resample":
        return {"mode": mode, "sample_id": str(sample_id),
                "reproducible_continuation": False,
                "note": "repeated samples from one branch do not preserve combat RNG"}
    return {"mode": "save_state", "sample_id": str(sample_id),
            "reproducible_continuation": True,
            "note": "same save state continuation; comparisons require identical inputs"}


def save_initial(sess, name: str, path_hint: str = "") -> dict:
    """Request the fixture save; the engine writes it asynchronously."""
    res = sess.ec.savegame(name) or {}
    return {"name": str(name), "ok": bool(res.get("ok", True)),
            "path": res.get("path") or path_hint or str(name),
            "response": res}


def load_branch(sess, path: str, expected_day: int | None = None,
                wait_ms: int = 30000) -> dict:
    """Load a save; verify the loaded day; never advances a day afterwards."""
    res = sess.ec.loadsave(path, wait_ms=int(wait_ms)) or {}
    if not res.get("loaded", False):
        raise RuntimeError(f"loadsave failed: {res}")
    day = res.get("day")
    if day is None:
        day = int(sess.ec.hello().get("game_day", 0))
    day = int(day)
    if expected_day is not None and day != int(expected_day):
        raise RuntimeError(f"branch day mismatch: expected {expected_day}, loaded {day}")
    sess.cur_day = day
    return {"path": str(path), "loaded": True, "day": day,
            "days_advanced_after_load": 0, "response": res}


def visible_state_diff(before: dict, after: dict) -> list[dict]:
    """Difference between two visible own-country observation snapshots."""
    diffs = []

    def fleets(obs):
        out = {}
        for f in (obs or {}).get("fleets") or []:
            if isinstance(f, dict) and f.get("fleet_id") is not None:
                out[int(f["fleet_id"])] = f
        return out

    def enemies(obs):
        return sorted((int(f.get("fleet_id", -1)), int(f.get("system_id", -1)),
                       round(float(f.get("military_power") or 0.0), 2))
                      for f in (obs or {}).get("foreign_fleets") or []
                      if isinstance(f, dict))

    bf, af = fleets(before), fleets(after)
    for fid in sorted(set(bf) | set(af)):
        if fid not in bf:
            diffs.append({"kind": "fleet_added", "fleet_id": fid})
            continue
        if fid not in af:
            diffs.append({"kind": "fleet_missing", "fleet_id": fid})
            continue
        for key in ("system_id", "military_power", "ship_count", "in_combat",
                    "in_ftl", "cloaked", "orders"):
            if bf[fid].get(key) != af[fid].get(key):
                diffs.append({"kind": "fleet_field", "fleet_id": fid, "field": key,
                              "before": bf[fid].get(key), "after": af[fid].get(key)})
    if enemies(before) != enemies(after):
        diffs.append({"kind": "foreign_fleets", "before": enemies(before),
                      "after": enemies(after)})
    return diffs


@dataclass
class BranchState:
    """Everything needed to resume decisions after loading a branch save."""
    policy: str = "scripted"
    war_ids: list[int] = field(default_factory=list)
    war_tracker: dict | None = None
    visibility_memory: dict | None = None
    objective_tracker: dict | None = None
    order_tracker: dict | None = None
    loss_tracker: dict | None = None
    controller: dict | None = None
    journal_seq: int = 0
    command_history: list[dict] = field(default_factory=list)
    pending_split: dict | None = None
    rng: dict | None = None
    sample_id: str = ""
    branch_id: str = ""
    last_observation: dict | None = None
    last_day: int = 0

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict) -> "BranchState":
        allowed = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (data or {}).items() if k in allowed})

    def restore(self, cid: int, enemy_cid: int):
        tracker = (WarTracker.from_dict(self.war_tracker)
                   if self.war_tracker else WarTracker(cid, enemy_cid))
        if tracker.cid != int(cid) or tracker.enemy_cid != int(enemy_cid):
            self.war_tracker = None
            tracker = WarTracker(cid, enemy_cid)
        return {
            "war_tracker": tracker,
            "memory": ContactMemory.from_dict(self.visibility_memory),
            "objectives": (ObjectiveTracker.from_dict(self.objective_tracker)
                           if self.objective_tracker else ObjectiveTracker(cid, enemy_cid)),
            "orders": OrderTracker.from_dict(self.order_tracker or {}),
            "losses": FleetLossTracker.from_dict(self.loss_tracker or {}),
            "controller": ControllerRegistry.from_dict(self.controller or {}),
        }

    @classmethod
    def capture(cls, **parts) -> "BranchState":
        st = cls()
        wt = parts.get("war_tracker")
        if wt is not None:
            st.war_tracker = wt.to_dict() if hasattr(wt, "to_dict") else wt
            st.war_ids = wt.tracked_ids()
        mem = parts.get("memory")
        st.visibility_memory = mem.to_dict() if hasattr(mem, "to_dict") else mem
        for name in ("objectives", "orders", "losses", "controller"):
            obj = parts.get(name)
            key = {"objectives": "objective_tracker", "orders": "order_tracker",
                   "losses": "loss_tracker"}.get(name, name)
            setattr(st, key, obj.to_dict() if hasattr(obj, "to_dict") else obj)
        for name in ("policy", "journal_seq", "command_history", "pending_split",
                     "rng", "sample_id", "branch_id", "last_observation", "last_day"):
            if name in parts:
                setattr(st, name, parts[name])
        return st

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                              encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "BranchState":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def revalidate_wars(sess, tracker: WarTracker, cid: int, enemy_cid: int) -> dict:
    """Observe tracked war ids after load to confirm they still resolve."""
    ids = tracker.tracked_ids()
    obs = sess.observe([cid], war_ids=ids)
    tracker.note_observation(obs.get(cid) or {})
    tracker.note_tracked(getattr(sess, "last_tracked_wars", None))
    tracker.note_terminals(getattr(sess, "last_war_terminals", None))
    missing = [wid for wid in ids if not any(
        int(r.get("war_id", -1)) == wid and r.get("present") for r in sess.last_tracked_wars)
        and wid not in tracker.terminals]
    return {"revalidated_war_ids": ids, "missing_war_ids": missing,
            "bound_war_id": tracker.bound_war_id,
            "observation": obs.get(cid) or {}}