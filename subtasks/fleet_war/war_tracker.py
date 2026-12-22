"""War binding and terminal-event cache for the fleet-war subtask (R02).

A country can be in several wars at once.  The episode only ends on the war that
binds our country and the designated enemy country (or an explicitly supplied
``war_id``).  Terminal events are cached with date, both sides, war goals and the
engine result so a war that is reaped between observations is still judgeable; if
the result was never observable the verdict is ``unknown``.
"""
from __future__ import annotations

from dataclasses import dataclass, field


def classify_result(rec: dict, side: str | None) -> str:
    if not rec or rec.get("ended") is None:
        return "unknown"
    if not rec.get("ended"):
        return "ongoing"
    aw, dw = rec.get("attacker_won"), rec.get("defender_won")
    if aw is None and dw is None:
        outcome = rec.get("outcome_for_us")
        return outcome if outcome in ("win", "loss", "draw") else "unknown"
    if not aw and not dw:
        return "draw"
    if side not in ("attacker", "defender"):
        return "unknown"
    our_win = aw if side == "attacker" else dw
    return "win" if our_win else "loss"


def _pair_matches(rec: dict, cid: int, enemy_cid: int) -> bool:
    attackers = {int(x) & 0xFFFFFF for x in (rec.get("attackers") or [])}
    defenders = {int(x) & 0xFFFFFF for x in (rec.get("defenders") or [])}
    if not attackers and not defenders:
        return False
    c, e = int(cid) & 0xFFFFFF, int(enemy_cid) & 0xFFFFFF
    return (c in attackers and e in defenders) or (c in defenders and e in attackers)


def side_of(rec: dict, cid: int) -> str | None:
    c = int(cid) & 0xFFFFFF
    if c in {int(x) & 0xFFFFFF for x in (rec.get("attackers") or [])}:
        return "attacker"
    if c in {int(x) & 0xFFFFFF for x in (rec.get("defenders") or [])}:
        return "defender"
    return None


@dataclass
class WarTracker:
    cid: int
    enemy_cid: int
    target_war_id: int | None = None
    bound_war_id: int | None = None
    wars: dict[int, dict] = field(default_factory=dict)
    terminals: dict[int, dict] = field(default_factory=dict)

    def _ensure(self, wid: int) -> dict:
        return self.wars.setdefault(wid, {
            "war_id": wid, "side": None, "ended": None, "attacker_won": None,
            "defender_won": None, "outcome_for_us": None, "outcome": None,
            "started_year": None, "attackers": [], "defenders": [],
            "attacker_goal": None, "defender_goal": None,
            "attacker_goal_accomplished": None, "defender_goal_accomplished": None,
            "lost_contact": False, "bound": False, "terminal": None,
        })

    def _bind(self, wid: int, rec: dict) -> None:
        if self.bound_war_id is not None:
            if self.bound_war_id == wid:
                rec["bound"] = True
            return
        if self.target_war_id is not None:
            if wid == int(self.target_war_id):
                self.bound_war_id = wid
                rec["bound"] = True
            return
        if _pair_matches(rec, self.cid, self.enemy_cid):
            self.bound_war_id = wid
            rec["bound"] = True

    def note_observation(self, country_obs: dict, day: int | None = None) -> None:
        for row in ((country_obs or {}).get("war") or {}).get("wars") or []:
            wid = row.get("war_id")
            if wid is None:
                continue
            wid = int(wid)
            rec = self._ensure(wid)
            if row.get("side") in ("attacker", "defender"):
                rec["side"] = row["side"]
            for k in ("ended", "attacker_won", "defender_won", "outcome",
                      "outcome_for_us", "started_year", "attackers", "defenders",
                      "attacker_goal", "defender_goal", "attacker_goal_accomplished",
                      "defender_goal_accomplished"):
                if k in row and row[k] is not None:
                    rec[k] = row[k]
            if day is not None:
                rec["last_seen_day"] = int(day)
            self._bind(wid, rec)
            if rec.get("ended"):
                self._cache_terminal(rec)
        # Older/minimal war blocks may omit participant arrays.  If there is only
        # one war row for our country, bind it; multiple ambiguous wars stay unbound.
        if (self.bound_war_id is None and self.target_war_id is None
                and len(self.wars) == 1):
            only = next(iter(self.wars))
            self.bound_war_id = int(only)
            self.wars[only]["bound"] = True

    def note_tracked(self, rows: list[dict] | None, day: int | None = None) -> None:
        for row in rows or []:
            wid = row.get("war_id")
            if wid is None:
                continue
            wid = int(wid)
            rec = self._ensure(wid)
            term = row.get("terminal")
            if isinstance(term, dict):
                self._merge_terminal(wid, term)
            if not row.get("present"):
                if rec.get("ended") is None and not rec.get("terminal"):
                    rec["lost_contact"] = True
                continue
            for k in ("ended", "attacker_won", "defender_won", "started_year",
                      "attackers", "defenders", "attacker_goal", "defender_goal",
                      "attacker_goal_accomplished", "defender_goal_accomplished"):
                if k in row:
                    rec[k] = row[k]
            if rec.get("side") is None:
                rec["side"] = side_of(rec, self.cid)
            if day is not None:
                rec["last_seen_day"] = int(day)
            self._bind(wid, rec)
            if rec.get("ended"):
                self._cache_terminal(rec)

    def note_terminals(self, rows: list[dict] | None) -> None:
        for term in rows or []:
            wid = term.get("war_id")
            if wid is not None:
                self._merge_terminal(int(wid), term)

    def _merge_terminal(self, wid: int, term: dict) -> None:
        if wid not in self.terminals:
            self.terminals[wid] = dict(term)
        rec = self._ensure(wid)
        rec["terminal"] = dict(self.terminals[wid])
        if rec.get("side") is None:
            rec["side"] = side_of(term, self.cid)
        rec["ended"] = True
        for k in ("attacker_won", "defender_won", "started_year", "attackers", "defenders",
                  "attacker_goal", "defender_goal", "attacker_goal_accomplished",
                  "defender_goal_accomplished"):
            if rec.get(k) in (None, []) and term.get(k) is not None:
                rec[k] = term[k]
        self._bind(wid, rec)

    def _cache_terminal(self, rec: dict) -> None:
        wid = int(rec["war_id"])
        if wid in self.terminals or rec.get("ended") is not True:
            return
        term = {
            "war_id": wid,
            "ended": True,
            "attacker_won": rec.get("attacker_won"),
            "defender_won": rec.get("defender_won"),
            "started_year": rec.get("started_year"),
            "attackers": list(rec.get("attackers") or []),
            "defenders": list(rec.get("defenders") or []),
            "attacker_goal": rec.get("attacker_goal"),
            "defender_goal": rec.get("defender_goal"),
            "attacker_goal_accomplished": rec.get("attacker_goal_accomplished"),
            "defender_goal_accomplished": rec.get("defender_goal_accomplished"),
            "day": rec.get("last_seen_day"),
            "status": -1,
        }
        self.terminals[wid] = term
        rec["terminal"] = term

    def bound(self) -> dict | None:
        if self.bound_war_id is None:
            return None
        return self.wars.get(int(self.bound_war_id))

    def tracked_ids(self) -> list[int]:
        ids = set(self.wars) | set(self.terminals)
        return sorted(ids)

    def bound_ended(self) -> bool:
        rec = self.bound()
        return bool(rec and (rec.get("ended") is True or rec.get("terminal")))

    def war_ended(self) -> bool:
        return self.bound_ended()

    def verdict(self) -> tuple[str, dict | None]:
        rec = self.bound()
        if rec is None:
            return "unknown", None
        if rec.get("ended") is not True and not rec.get("terminal"):
            return "unknown", None
        side = rec.get("side") or side_of(rec, self.cid)
        result = classify_result(rec, side)
        if result == "ongoing":
            return "unknown", None
        return result, rec

    def to_dict(self) -> dict:
        return {"cid": self.cid, "enemy_cid": self.enemy_cid,
                "target_war_id": self.target_war_id,
                "bound_war_id": self.bound_war_id,
                "wars": self.wars, "terminals": self.terminals}

    @classmethod
    def from_dict(cls, data: dict) -> "WarTracker":
        t = cls(int(data["cid"]), int(data["enemy_cid"]),
                target_war_id=data.get("target_war_id"))
        t.bound_war_id = data.get("bound_war_id")
        t.wars = {int(k): dict(v) for k, v in (data.get("wars") or {}).items()}
        t.terminals = {int(k): dict(v) for k, v in (data.get("terminals") or {}).items()}
        return t