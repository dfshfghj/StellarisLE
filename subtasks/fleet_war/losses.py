"""Battle loss / reinforcement / intelligence tracking (R08).

Only fleet-visible facts are recorded.  A vanished ship or enemy contact is not
called destroyed unless the observation supplies explicit confirmation:
  * own emergency-FTL / in-combat disappearance -> MIA (reappearance tracked);
  * own ship ID disappearing from a fleet -> unknown loss (transfers mapped);
  * enemy contact disappearing -> unknown, never "destroyed";
  * combat start/end timestamps come from in_combat transitions/combat_stats.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .visibility import visible_foreign_fleets


def _ship_ids(fleet: dict) -> set[int]:
    return {int(s["ship_id"]) for s in (fleet.get("ships") or [])
            if isinstance(s, dict) and s.get("ship_id") is not None}


@dataclass
class FleetLossTracker:
    events: list[dict] = field(default_factory=list)
    last_fleets: dict[int, dict] = field(default_factory=dict)
    last_enemy_contacts: dict[int, dict] = field(default_factory=dict)
    ship_to_fleet: dict[int, int] = field(default_factory=dict)
    missing_own: dict[str, dict] = field(default_factory=dict)  # key fleet:ship
    disappeared_fleets: dict[int, dict] = field(default_factory=dict)
    active_combats: set[int] = field(default_factory=set)
    last_health: dict[int, float] = field(default_factory=dict)

    def _emit(self, day: int, kind: str, **fields) -> dict:
        ev = {"day": int(day), "type": kind}
        ev.update(fields)
        self.events.append(ev)
        return ev

    def record(self, obs: dict, day: int, actions: list[tuple] | None = None) -> list[dict]:
        start = len(self.events)
        own = {int(f["fleet_id"]): f for f in (obs.get("fleets") or [])
               if isinstance(f, dict) and f.get("fleet_id") is not None}
        enemies = {int(f["fleet_id"]): f for f in visible_foreign_fleets(obs)}

        # emergency FTL command issued this day counts as a precursor for MIA inference
        eftl = set()
        for name, params in actions or []:
            if name == "fleet_emergency_ftl":
                try:
                    eftl.add(int(params[1][1]))
                except (IndexError, TypeError, ValueError):
                    pass

        # own fleet disappearances / reappearances
        for fid, prev in self.last_fleets.items():
            if fid in own:
                continue
            combat_recent = fid in self.active_combats or bool(prev.get("in_combat"))
            mia = combat_recent or bool(prev.get("in_ftl")) or fid in eftl
            rec = {"fleet_id": fid, "system_id": prev.get("system_id"),
                   "ships": sorted(_ship_ids(prev)), "status": "mia" if mia else "unknown",
                   "during_combat": combat_recent}
            self.disappeared_fleets[fid] = rec
            self._emit(day, "own_fleet_disappeared", **rec)
        for fid, cur in own.items():
            if fid in self.disappeared_fleets:
                prev = self.disappeared_fleets.pop(fid)
                self._emit(day, "own_fleet_reappeared", fleet_id=fid,
                           system_id=int(cur.get("system_id", -1)),
                           days_absent=int(day) - int(prev.get("day", day)),
                           ships=sorted(_ship_ids(cur)), inferred_prior="mia")

        # ship-level mapping and losses/transfers/merge/split
        cur_ship_map: dict[int, int] = {}
        for fid, f in own.items():
            for s in _ship_ids(f):
                cur_ship_map[s] = fid
        for sid, old_fid in list(self.ship_to_fleet.items()):
            new_fid = cur_ship_map.get(sid)
            if new_fid is None:
                prev_fleet = self.last_fleets.get(old_fid) or {}
                key = f"{old_fid}:{sid}"
                if old_fid in self.disappeared_fleets:
                    # fleet went MIA; not a permanent loss
                    continue
                if old_fid in own:
                    status = "unknown"
                    cur_fleet = own.get(old_fid) or {}
                    explicit = set(prev_fleet.get("confirmed_lost_ship_ids") or []) | \
                        set(cur_fleet.get("confirmed_lost_ship_ids") or [])
                    if sid in explicit:
                        status = "permanent_loss"
                    self.missing_own[key] = {"ship_id": sid, "former_fleet": old_fid,
                                              "day": int(day), "status": status}
                    self._emit(day, "own_ship_missing", ship_id=sid, former_fleet=old_fid,
                               status=status, during_combat=old_fid in self.active_combats)
            elif new_fid != old_fid:
                kind = "own_ship_merged_or_transferred"
                self._emit(day, kind, ship_id=sid, from_fleet=old_fid, to_fleet=new_fid)
        # reappearing missing ships
        for key, rec in list(self.missing_own.items()):
            if rec["ship_id"] in cur_ship_map:
                self._emit(day, "own_ship_reappeared", ship_id=rec["ship_id"],
                           fleet_id=cur_ship_map[rec["ship_id"]],
                           days_missing=int(day) - int(rec["day"]))
                del self.missing_own[key]
        # reinforcement detection using explicit new ship ids or new IDs not previously known
        for fid, f in own.items():
            prev = self.last_fleets.get(fid)
            if prev is None:
                hp0 = f.get("health")
                if isinstance(hp0, (int, float)):
                    self.last_health[fid] = float(hp0)
                continue
            added = sorted(_ship_ids(f) - _ship_ids(prev))
            if added:
                # only call reinforcement when at a system, not from split (new fleet) —
                # caller can still distinguish via fleet IDs in events.
                self._emit(day, "reinforcement_or_split", fleet_id=fid, new_ship_ids=added,
                           status="observed")
            hp_now = f.get("health")
            hp_prev = self.last_health.get(fid)
            if isinstance(hp_now, (int, float)) and isinstance(hp_prev, (int, float)):
                if float(hp_now) > float(hp_prev):
                    self._emit(day, "repair", fleet_id=fid, before=float(hp_prev),
                               after=float(hp_now),
                               repair_per_day=f.get("repair_per_day"))
            if isinstance(hp_now, (int, float)):
                self.last_health[fid] = float(hp_now)

        # combat start / end
        for fid, f in own.items():
            fighting = bool(f.get("in_combat"))
            if fighting and fid not in self.active_combats:
                cs = f.get("combat_stats") if isinstance(f.get("combat_stats"), dict) else {}
                self._emit(day, "engagement_start", fleet_id=fid,
                           system_id=int(f.get("system_id", -1)),
                           date=cs.get("date"), enemy_contact_ids=sorted(enemies))
            elif not fighting and fid in self.active_combats:
                cs = f.get("combat_stats") if isinstance(f.get("combat_stats"), dict) else {}
                self._emit(day, "engagement_end", fleet_id=fid,
                           system_id=int(f.get("system_id", -1)),
                           date=cs.get("date"), end_reason=cs.get("end_reason"))
            if fighting:
                self.active_combats.add(fid)
            else:
                self.active_combats.discard(fid)

        # enemy contacts: lost contact is unknown, never destroyed
        for eid, prev in self.last_enemy_contacts.items():
            if eid not in enemies:
                self._emit(day, "enemy_contact_lost", fleet_id=eid,
                           last_system=prev.get("system_id"), status="unknown_loss",
                           enemy_strength_known=False)
        self.last_fleets = {fid: dict(f) for fid, f in own.items()}
        self.last_enemy_contacts = {eid: dict(f) for eid, f in enemies.items()}
        self.ship_to_fleet = cur_ship_map
        return self.events[start:]

    def summary(self) -> dict:
        return {
            "events": len(self.events),
            "active_combats": sorted(self.active_combats),
            "mia_fleets": [r for r in self.disappeared_fleets.values() if r["status"] == "mia"],
            "unknown_losses": [r for r in self.missing_own.values() if r["status"] == "unknown"],
            "permanent_losses": [r for r in self.missing_own.values()
                                 if r["status"] == "permanent_loss"],
        }

    def to_dict(self) -> dict:
        return {
            "events": self.events,
            "last_fleets": {str(k): v for k, v in self.last_fleets.items()},
            "last_enemy_contacts": {str(k): v for k, v in self.last_enemy_contacts.items()},
            "ship_to_fleet": {str(k): v for k, v in self.ship_to_fleet.items()},
            "missing_own": self.missing_own,
            "disappeared_fleets": {str(k): v for k, v in self.disappeared_fleets.items()},
            "active_combats": sorted(self.active_combats),
            "last_health": self.last_health,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FleetLossTracker":
        t = cls()
        t.events = list(data.get("events") or [])
        t.last_fleets = {int(k): dict(v) for k, v in (data.get("last_fleets") or {}).items()}
        t.last_enemy_contacts = {int(k): dict(v)
                                 for k, v in (data.get("last_enemy_contacts") or {}).items()}
        t.ship_to_fleet = {int(k): int(v) for k, v in (data.get("ship_to_fleet") or {}).items()}
        t.missing_own = dict(data.get("missing_own") or {})
        t.disappeared_fleets = {int(k): dict(v)
                                for k, v in (data.get("disappeared_fleets") or {}).items()}
        t.active_combats = set(data.get("active_combats") or [])
        t.last_health = {int(k): float(v) for k, v in (data.get("last_health") or {}).items()}
        return t