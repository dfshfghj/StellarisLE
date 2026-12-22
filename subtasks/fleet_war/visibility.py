"""Own-side visibility model for the fleet-war subtask (R01).

The policy must only consume what our country could observe: own fleets plus the
controller's filtered ``foreign_fleets`` list.  Enemy truth may exist in the runner
for teacher logs, but never enters the policy input or candidate set.

The controller currently filters foreign fleets by native system intel + hidden
checks; this module adds a conservative second filter and distinguishes:
  * currently visible & targetable fleets (fresh sensor contact),
  * remembered contacts (last seen snapshot; memory only, never ordered against).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

MILITARY_CLASSES = ("shipclass_military", "shipclass_military_special")


def is_military_fleet(row: dict) -> bool:
    return (str(row.get("ship_class") or "") in MILITARY_CLASSES
            and int(row.get("ship_count") or 0) > 0)


def known_system_ids(obs: dict) -> set[int]:
    """Systems we have at least level-1 intel on (or own).

    If the observation has no intel metadata (synthetic/older payloads), treat all
    entries in ``galaxy.systems`` as known so offline callers remain usable.
    """
    gal = obs.get("galaxy") or {}
    known = set()
    for s in gal.get("known_systems") or []:
        sid = s.get("system_id", s.get("id"))
        if sid is not None:
            known.add(int(sid))
    have_intel = False
    for s in gal.get("systems") or []:
        sid = s.get("system_id", s.get("id"))
        if sid is None:
            continue
        lv = s.get("intel_level")
        if lv is None and "intel_level" not in s:
            known.add(int(sid))
            continue
        have_intel = True
        if s.get("is_own") or int(lv or 0) > 0:
            known.add(int(sid))
    return known


def visible_foreign_fleets(obs: dict) -> list[dict]:
    """Fresh, targetable foreign fleets from our own observation only.

    ``obs`` must be a single-country observation (our country), not an enemy truth
    observation.  Only the ``foreign_fleets`` channel is read: any ``fleets`` block
    with ``is_own == False`` is intentionally ignored so leakage is impossible.
    """
    known = known_system_ids(obs)
    out = []
    for f in obs.get("foreign_fleets") or []:
        if not isinstance(f, dict):
            continue
        if f.get("is_own") is True:
            continue
        if not is_military_fleet(f):
            continue
        try:
            sid = int(f.get("system_id", -1))
        except (TypeError, ValueError):
            continue
        if sid < 0:
            continue
        # system must be known to us; remember: no target ID from invisible fleets.
        if known and sid not in known:
            continue
        out.append(dict(f))
    return out


def sanitize_own_observation(obs: dict) -> dict:
    """A copy of our observation with any stray non-own fleet rows removed."""
    out = dict(obs or {})
    own = []
    for f in (obs or {}).get("fleets") or []:
        if isinstance(f, dict) and f.get("is_own") is False:
            continue
        own.append(f)
    out["fleets"] = own
    out["foreign_fleets"] = visible_foreign_fleets(obs or {})
    return out


@dataclass
class ContactMemory:
    """Last-seen snapshots of foreign fleets.  Memory never authorizes an order."""
    ttl_days: int = 5
    contacts: dict[int, dict] = field(default_factory=dict)

    def update(self, obs: dict, day: int) -> None:
        seen = set()
        for f in visible_foreign_fleets(obs):
            fid = int(f["fleet_id"])
            seen.add(fid)
            prev = self.contacts.get(fid) or {}
            self.contacts[fid] = {
                "fleet_id": fid,
                "system_id": int(f.get("system_id", -1)),
                "ship_class": f.get("ship_class"),
                "military_power": float(f.get("military_power") or 0.0),
                "ship_count": int(f.get("ship_count") or 0),
                "first_seen_day": prev.get("first_seen_day", day),
                "last_seen_day": day,
                "stale": False,
            }
        for fid, rec in self.contacts.items():
            if fid not in seen:
                rec["stale"] = True
        # drop contacts older than ttl
        self.contacts = {
            fid: rec for fid, rec in self.contacts.items()
            if day - int(rec.get("last_seen_day", day)) <= self.ttl_days
        }

    def targetable(self, obs: dict, day: int) -> list[dict]:
        """Only fleets visible in the current observation (never stale memory)."""
        return visible_foreign_fleets(obs)

    def remembered(self) -> list[dict]:
        return [dict(r) for r in self.contacts.values()]

    def to_dict(self) -> dict:
        return {"ttl_days": self.ttl_days, "contacts": self.contacts}

    @classmethod
    def from_dict(cls, data: dict | None) -> "ContactMemory":
        data = data or {}
        return cls(ttl_days=int(data.get("ttl_days", 5)),
                   contacts={int(k): dict(v) for k, v in (data.get("contacts") or {}).items()})


def teacher_truth(enemy_obs: dict | None) -> dict:
    """Enemy truth kept strictly outside policy input (teacher/log only)."""
    if not enemy_obs:
        return {}
    return {
        "fleets": [dict(f) for f in (enemy_obs.get("fleets") or []) if isinstance(f, dict)],
        "systems": [dict(s) for s in ((enemy_obs.get("galaxy") or {}).get("systems") or [])
                    if isinstance(s, dict)],
    }


def separate_observation_payload(country_obs: dict, enemy_obs: dict | None) -> dict:
    """Split an observation bundle into policy-visible input and teacher truth."""
    return {
        "visible": sanitize_own_observation(country_obs or {}),
        "teacher": teacher_truth(enemy_obs),
    }