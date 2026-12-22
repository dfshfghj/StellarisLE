"""Exclusive fleet control and AI-lock verification (E02).

Each fleet must have exactly one controller.  Native AI orders can overwrite ours
unless the country AI is locked; when locking cannot be verified the episode is
recorded as ``lock_failed`` instead of silently mixing controllers.  New ship
sources are logged for both sides.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ControllerRegistry:
    assignments: dict[int, str] = field(default_factory=dict)
    violations: list[dict] = field(default_factory=list)
    ship_sources: list[dict] = field(default_factory=list)
    lock: dict = field(default_factory=dict)

    def assign(self, fleet_id: int, controller: str, day: int = 0) -> bool:
        fid = int(fleet_id)
        cur = self.assignments.get(fid)
        if cur is not None and cur != controller:
            self.violations.append({"day": int(day), "fleet_id": fid,
                                    "owner": cur, "other": controller})
            return False
        self.assignments[fid] = controller
        return True

    def record_command(self, fleet_id: int, controller: str, day: int, action: str) -> bool:
        ok = self.assign(fleet_id, controller, day)
        if not ok:
            self.violations.append({"day": int(day), "fleet_id": int(fleet_id),
                                    "controller": controller, "action": action,
                                    "reason": "multiple_controllers"})
        return ok

    def record_ship_source(self, day: int, side: str, source: str,
                           fleet_id: int | None = None, ship_ids: list[int] | None = None,
                           count: int | None = None) -> None:
        self.ship_sources.append({
            "day": int(day), "side": side, "source": source,
            "fleet_id": fleet_id, "ship_ids": list(ship_ids or []),
            "count": count if count is not None else len(ship_ids or []),
        })

    def check_native_overwrite(self, native_rows: list[dict], our_rows: list[dict],
                               same_day_only: bool = True) -> dict:
        ours = {(int(r["fleet_id"]), int(r["day"])) for r in our_rows
                if r.get("fleet_id") is not None}
        overdub = []
        for r in native_rows:
            fid = r.get("fleet_id")
            if fid is None:
                continue
            if same_day_only and (int(fid), int(r.get("day", -1))) not in ours:
                continue
            overdub.append({"fleet_id": int(fid), "day": r.get("day"),
                            "native_action": r.get("action")})
        per_fleet = {}
        for fid, ctrl in self.assignments.items():
            per_fleet[str(fid)] = ctrl
        return {"single_controller": len(overdub) == 0,
                "overwrites": overdub, "assignments": per_fleet,
                "lock_verified": bool(self.lock.get("verified"))}

    def configure_lock(self, player_ai_locked: bool | None, enemy_ai_locked: bool | None,
                       verified: bool, reason: str = "") -> dict:
        self.lock = {
            "player_ai_locked": player_ai_locked,
            "enemy_ai_locked": enemy_ai_locked,
            "verified": bool(verified),
            "lock_failed": not bool(verified),
            "reason": reason,
        }
        return dict(self.lock)

    def mark_lock_failed(self, sample_id: str, reason: str) -> dict:
        row = {"sample_id": sample_id, "status": "lock_failed", "reason": reason}
        self.lock.setdefault("failed_samples", []).append(row)
        return row

    def to_dict(self) -> dict:
        return {"assignments": self.assignments, "violations": self.violations,
                "ship_sources": self.ship_sources, "lock": self.lock}

    @classmethod
    def from_dict(cls, data: dict) -> "ControllerRegistry":
        r = cls()
        r.assignments = {int(k): v for k, v in (data.get("assignments") or {}).items()}
        r.violations = list(data.get("violations") or [])
        r.ship_sources = list(data.get("ship_sources") or [])
        r.lock = dict(data.get("lock") or {})
        return r