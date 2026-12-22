"""Path planning, supply/retry and formation helpers (A01 / A02 / A03).

These helpers produce Engine API action tuples in the same shape the policy
returns.  They are pure planners: the runner posts the actions and records the
engine's receipt.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .navigation import TrafficGraph, order_rows


def _has_order(fleet: dict, otype: str, target_id: int | None = None) -> bool:
    for o in order_rows(fleet):
        if o["type"] != otype:
            continue
        if target_id is None or o.get("target_id") == target_id:
            return True
    return False


def plan_move(orders: list[tuple], cid: int, fleet: dict, dest: int,
              graph: TrafficGraph, queue: bool = False, idempotent: bool = True) -> bool:
    """Append a move order; idempotent when the fleet is already there/ordered."""
    fid = int(fleet["fleet_id"])
    cur = int(fleet.get("system_id", -1))
    if dest == cur:
        return False
    if fleet.get("in_ftl"):
        return False
    if idempotent and (_has_order(fleet, "move_fleet", dest)
                       or _has_order(fleet, "jump_drive", dest)):
        return False
    hops = graph.hops(cur, dest)
    if hops is None:
        return False
    if hops >= 3 and fleet.get("has_jump_drive") and fleet.get("jump_ready") is not False:
        orders.append(("fleet_jump_drive",
                       [(0, cid), (0, fid), (0, int(dest)), (0, 1 if queue else 0)]))
    else:
        orders.append(("move_fleet",
                       [(0, cid), (0, fid), (0, int(dest)), (0, 1 if queue else 0)]))
    return True


def plan_follow(orders: list[tuple], cid: int, fleet: dict, target: dict | None,
                target_visible: bool, graph: TrafficGraph, attack: int = 0) -> str:
    """Follow only a currently visible target; lost contact returns 'hold'."""
    fid = int(fleet["fleet_id"])
    if target is None or not target_visible:
        return "hold"
    tid = int(target.get("fleet_id", -1))
    if tid < 0:
        return "hold"
    if fleet.get("in_ftl"):
        return "hold"
    if _has_order(fleet, "follow_fleet", tid):
        return "already_ordered"
    orders.append(("follow_fleet",
                   [(0, cid), (0, fid), (0, tid), (0, int(attack)), (0, 0)]))
    return "ordered"


def rendezvous_schedule(fleets: list[dict], staging_system: int, graph: TrafficGraph,
                        arrival_day: int, days_per_hop: int = 2) -> dict:
    """Stagger departures so three teams arrive together; never lists twice."""
    out = {"staging_system": int(staging_system), "teams": [], "orders": []}
    for f in fleets:
        sid = int(f.get("system_id", -1))
        hops = graph.hops(sid, staging_system)
        if hops is None:
            out["teams"].append({"fleet_id": int(f["fleet_id"]), "hops": None,
                                 "depart_day": None, "status": "unreachable"})
            continue
        depart = int(arrival_day) - int(hops) * int(days_per_hop)
        if sid == staging_system:
            status = "already_there"
        elif _has_order(f, "move_fleet", staging_system) or \
                _has_order(f, "jump_drive", staging_system):
            status = "already_ordered"
        else:
            status = "depart"
        out["teams"].append({"fleet_id": int(f["fleet_id"]), "hops": hops,
                             "depart_day": depart, "status": status,
                             "path": graph.shortest_path(sid, staging_system)})
    return out


@dataclass
class BaseInfo:
    starbase_id: int
    system_id: int
    can_repair: bool = True
    repair_rate: float | None = None
    dock_capacity: int = 1
    shipyard: bool = True
    reinforce_cost: dict = field(default_factory=dict)


class SupplyPlanner:
    """Repair and reinforcement are costed separately; no ship building in v1."""

    @staticmethod
    def plan(fleet: dict, bases: list[dict], graph: TrafficGraph,
             need_repair: bool, need_reinforce: bool, cid: int) -> dict:
        fid = int(fleet["fleet_id"])
        sid = int(fleet.get("system_id", -1))
        repair, reinforce = None, None
        if need_repair:
            cands = [b for b in bases if b.get("can_repair", True)]
            best = None
            for b in cands:
                h = graph.hops(sid, int(b["system_id"]))
                if h is not None and (best is None or h < best[0]):
                    best = (h, b)
            if best:
                b = best[1]
                repair = {
                    "kind": "repair", "fleet_id": fid, "base_id": int(b["starbase_id"]),
                    "system_id": int(b["system_id"]), "hops": best[0],
                    "repair_rate": b.get("repair_rate"),
                    # The engine chooses the actual port. The planned base is an ETA estimate.
                    "action": ("return_fleet", [(0, cid), (3, [fid]), (0, 0)]),
                }
            else:
                repair = {"kind": "repair", "fleet_id": fid, "available": False,
                          "reason": "no_repair_base"}
        if need_reinforce:
            cands = [b for b in bases if b.get("shipyard", False)
                     and int(b.get("dock_capacity", 0)) > 0]
            best = None
            for b in cands:
                h = graph.hops(sid, int(b["system_id"]))
                if h is not None and (best is None or h < best[0]):
                    best = (h, b)
            if best:
                b = best[1]
                cost = dict(b.get("reinforce_cost") or {})
                reinforce = {
                    "kind": "reinforce", "fleet_id": fid,
                    "base_id": int(b["starbase_id"]),
                    "system_id": int(b["system_id"]), "hops": best[0],
                    "dock_capacity": int(b.get("dock_capacity", 0)),
                    "cost_separate_from_repair": True,
                    "cost": cost, "affordable": cost.get("affordable", True),
                    "action": ("reinforce_fleet", [(0, cid), (0, fid)]),
                    "build_new_ships": False,
                }
            else:
                reinforce = {"kind": "reinforce", "fleet_id": fid, "available": False,
                             "reason": "no_shipyard_or_dock"}
        return {"repair": repair, "reinforce": reinforce}


@dataclass
class RetryState:
    cooldown_until: dict[tuple[int, str], int] = field(default_factory=dict)
    attempts: dict[tuple[int, str], int] = field(default_factory=dict)
    last_reason: dict[tuple[int, str], str] = field(default_factory=dict)
    default_cooldown: int = 10

    def note_refusal(self, fleet_id: int, action: str, day: int,
                     reason: str = "", cooldown_days: int | None = None) -> None:
        key = (int(fleet_id), str(action))
        self.attempts[key] = self.attempts.get(key, 0) + 1
        self.last_reason[key] = str(reason)
        cd = self.default_cooldown if cooldown_days is None else int(cooldown_days)
        if "cooldown" in str(reason).lower():
            cd = max(cd, 30)
        self.cooldown_until[key] = int(day) + max(1, cd)

    def note_success(self, fleet_id: int, action: str) -> None:
        key = (int(fleet_id), str(action))
        self.cooldown_until.pop(key, None)
        self.last_reason.pop(key, None)

    def allowed(self, fleet_id: int, action: str, day: int) -> bool:
        key = (int(fleet_id), str(action))
        return int(day) >= int(self.cooldown_until.get(key, -10**9))

    def reason(self, fleet_id: int, action: str) -> str | None:
        return self.last_reason.get((int(fleet_id), str(action)))


def reconcile_split(before_fleets: list[dict], after_fleets: list[dict],
                    parent_id: int, split_ship_ids: list[int]) -> dict:
    """Verify split receipt: locate the new fleet id from the next observation."""
    before_ids = {int(f["fleet_id"]) for f in before_fleets}
    split = set(int(x) for x in split_ship_ids)
    for f in after_fleets:
        fid = int(f.get("fleet_id", -1))
        if fid in before_ids or fid == int(parent_id):
            continue
        ships = {int(s["ship_id"]) for s in (f.get("ships") or [])
                 if isinstance(s, dict) and s.get("ship_id") is not None}
        if not split or split <= ships or split & ships:
            return {"new_fleet_id": fid, "status": "confirmed",
                    "moved_ship_ids": sorted(split & ships) if ships else sorted(split)}
    return {"new_fleet_id": None, "status": "pending", "moved_ship_ids": []}


def reconcile_merge(before_fleets: list[dict], after_fleets: list[dict],
                    source_id: int, target_id: int, moved_ship_ids: list[int]) -> dict:
    """Map old fleet ids after merge; partial failure keeps source alive."""
    after = {int(f["fleet_id"]): f for f in after_fleets}
    moved = [int(x) for x in moved_ship_ids]
    target = after.get(int(target_id))
    source = after.get(int(source_id))
    target_ships = {int(s["ship_id"]) for s in (target.get("ships") or [])
                    if isinstance(s, dict)} if target else set()
    arrived = [s for s in moved if s in target_ships]
    remaining = [s for s in moved if s not in target_ships]
    if moved and len(arrived) == len(moved) and not remaining:
        status = "complete"
    elif arrived:
        status = "partial"
    else:
        status = "failed"
    return {"status": status, "source_id": int(source_id), "target_id": int(target_id),
            "arrived_ship_ids": arrived, "remaining_ship_ids": remaining,
            "source_still_exists": source is not None,
            "old_id_map": {str(source_id): int(target_id)} if status == "complete" else {}}


def ground_task_options(has_ground_controller: bool, has_landing_units: bool) -> list[str]:
    """Without a ground controller only short non-landing fleet tasks are offered.

    Defeating a garrison is never treated as capturing the planet; capture requires
    a landing controller and is intentionally not in this action list.
    """
    tasks = ["blockade", "patrol_short", "escort_transport"]
    if has_ground_controller and has_landing_units:
        tasks.append("land_armies")
    return tasks
