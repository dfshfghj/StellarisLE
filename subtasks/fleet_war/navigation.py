"""Navigation, order state and traffic graph helpers (R04 / R07 / A01).

The engine observation exposes per-fleet kinematics and the order list; this
module turns them into explicit order state (type, target, queue, segment,
departure/arrival estimates, cancellability, cooldown) and a conservative traffic
graph built only from systems our country knows.  Unknown/special channels are
disabled by default: wormholes, gateways and bypasses are not assumed passable.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .visibility import known_system_ids

MOVE_TYPES = ("move_fleet", "fly_fleet_to_coordinates", "jump_drive", "return_fleet")
FOLLOW_TYPES = ("follow_fleet",)
ALL_ORDER_TYPES = MOVE_TYPES + FOLLOW_TYPES + (
    "orbit_planet", "survey", "collect_data", "research_anomaly", "colonize",
    "land_armies", "merge_fleets")


def order_rows(fleet: dict) -> list[dict]:
    out = []
    for i, o in enumerate(fleet.get("orders") or []):
        if not isinstance(o, dict):
            continue
        out.append({
            "index": i,
            "type": str(o.get("type") or "unknown"),
            "target_id": o.get("ref_id", o.get("target_id")),
            "aux": o.get("aux"),
            "executing": bool(o.get("executing")),
            "cooldown": o.get("cooldown"),
        })
    return out


def current_order(fleet: dict) -> dict | None:
    rows = order_rows(fleet)
    for o in rows:
        if o["executing"]:
            return o
    return rows[0] if rows else None


class TrafficGraph:
    """Known hyperlane graph; unknown systems are not usable and special links off."""

    def __init__(self, obs: dict, blocked_edges: set[tuple[int, int]] | None = None,
                 suppressed_systems: set[int] | None = None,
                 allow_wormholes: bool = False, allow_gateways: bool = False,
                 allow_bypasses: bool = False):
        self.allow_special = bool(allow_wormholes or allow_gateways or allow_bypasses)
        self.known = known_system_ids(obs)
        self.blocked = set()
        for a, b in (blocked_edges or set()):
            self.blocked.add((int(a), int(b)))
            self.blocked.add((int(b), int(a)))
        self.suppressed = {int(x) for x in (suppressed_systems or set())}
        self.adj: dict[int, list[int]] = {}
        for s in ((obs.get("galaxy") or {}).get("systems") or []):
            sid = int(s.get("system_id", s.get("id", -1)))
            if sid < 0:
                continue
            if self.known and sid not in self.known:
                continue
            nbrs = []
            for n in s.get("lanes") or []:
                n = int(n)
                if self.known and n not in self.known:
                    continue
                if (sid, n) in self.blocked:
                    continue
                if n in self.suppressed:
                    continue
                nbrs.append(n)
            self.adj[sid] = nbrs
            for n in nbrs:
                self.adj.setdefault(n, [])
        # special links are intentionally NOT added to the lane graph by default
        self.special_links: list[dict] = []
        if self.allow_special:
            for link in (obs.get("galaxy") or {}).get("special_links") or []:
                self.special_links.append(link)

    def reachable(self, start: int) -> set[int]:
        if int(start) not in self.adj:
            return set()
        seen = {int(start)}
        q = deque([int(start)])
        while q:
            cur = q.popleft()
            for nxt in self.adj.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        return seen

    def shortest_path(self, start: int, goal: int) -> list[int] | None:
        start, goal = int(start), int(goal)
        if start == goal:
            return [start]
        if start not in self.adj or goal not in self.adj:
            return None
        prev = {start: None}
        q = deque([start])
        while q:
            cur = q.popleft()
            for nxt in self.adj.get(cur, ()):
                if nxt in prev:
                    continue
                prev[nxt] = cur
                if nxt == goal:
                    path = [goal]
                    while prev[path[-1]] is not None:
                        path.append(prev[path[-1]])
                    return list(reversed(path))
                q.append(nxt)
        return None

    def hops(self, start: int, goal: int) -> int | None:
        p = self.shortest_path(start, goal)
        return None if p is None else len(p) - 1

    def exit_ports(self, system_id: int) -> list[int]:
        return list(self.adj.get(int(system_id), ()))

    def dead_end(self, system_id: int) -> bool:
        return len(self.adj.get(int(system_id), ())) <= 1


@dataclass
class FleetOrderState:
    fleet_id: int
    system_id: int = -1
    state: str = "idle"            # idle | in_transit | in_ftl | refused | ftl_suppressed | rerouted
    order_type: str | None = None
    target_id: int | None = None
    queue_len: int = 0
    executing: bool = False
    departure_day: int | None = None
    estimated_arrival_day: int | None = None
    eta_confidence: str = "unknown"  # observed | low | unknown
    cancellable: bool | None = None
    jump_ready: bool | None = None
    cooldown: bool | None = None
    last_path: list[int] = field(default_factory=list)
    reachable: bool | None = None
    since_system: int | None = None

    def to_dict(self) -> dict:
        return dict(self.__dict__)


class OrderTracker:
    """Track own-fleet orders across observation days and infer travel durations."""

    def __init__(self, graph: TrafficGraph | None = None):
        self.states: dict[int, FleetOrderState] = {}
        self.leg_durations: dict[str, list[int]] = {}  # key order type -> observed days
        self._in_transit_since: dict[int, tuple[str, int, int | None, int]] = {}
        self._last_system: dict[int, int] = {}
        self._last_order: dict[int, tuple[str | None, int | None]] = {}

    def note_result(self, fleet_id: int, action: str, accepted: bool, day: int,
                    message: str = "", status: str | None = None) -> FleetOrderState:
        st = self.states.setdefault(int(fleet_id), FleetOrderState(int(fleet_id)))
        if action in ("fleet_jump_drive", "move_fleet", "follow_fleet",
                      "fleet_emergency_ftl"):
            if not accepted:
                msg = f"{status or ''} {message or ''}".lower()
                if "cooldown" in msg:
                    st.state = "refused"
                    st.cooldown = True
                elif any(k in msg for k in ("suppress", "inhibitor", "blocked", "ftl")):
                    st.state = "ftl_suppressed"
                else:
                    st.state = "refused"
            elif st.state in ("refused", "ftl_suppressed"):
                st.state = "in_transit"
        return st

    def update(self, obs: dict, day: int, graph: TrafficGraph | None = None) -> list[dict]:
        out = []
        for f in obs.get("fleets") or []:
            if not isinstance(f, dict) or f.get("fleet_id") is None:
                continue
            fid = int(f["fleet_id"])
            sid = int(f.get("system_id", -1))
            orders = order_rows(f)
            cur = next((o for o in orders if o["executing"]), orders[0] if orders else None)
            otype = cur["type"] if cur else None
            target = cur["target_id"] if cur else None
            st = self.states.setdefault(fid, FleetOrderState(fid))
            prev_cur = self._last_order.get(fid)
            prev_sys = self._last_system.get(fid)
            st.system_id = sid
            st.queue_len = len(orders)
            st.executing = bool(cur and cur["executing"])
            st.order_type = otype
            st.target_id = int(target) if isinstance(target, int) else None
            st.cancellable = f.get("can_cancel_orders")
            st.jump_ready = f.get("jump_ready")
            if st.cooldown is None:
                st.cooldown = None if f.get("jump_ready") is None else not bool(f.get("jump_ready"))
            if graph is not None:
                if st.system_id in graph.adj and target is not None:
                    st.reachable = graph.hops(st.system_id, int(target)) is not None
                    p = graph.shortest_path(st.system_id, int(target))
                    st.last_path = p or []
                else:
                    st.reachable = None

            # arrival: system changed since last day while a move/jump was active
            if prev_sys is not None and sid != prev_sys:
                tr = self._in_transit_since.pop(fid, None)
                if tr is not None:
                    key, dep_day, dep_sys, _ = tr
                    dur = max(0, int(day) - int(dep_day))
                    if dur > 0:
                        self.leg_durations.setdefault(key, []).append(dur)
                st.state = "idle"
                st.departure_day = None
                st.estimated_arrival_day = None
                st.eta_confidence = "observed"
            elif otype in MOVE_TYPES or otype in FOLLOW_TYPES:
                if bool(f.get("in_ftl")) or otype == "jump_drive":
                    st.state = "in_ftl"
                elif st.state not in ("refused", "ftl_suppressed"):
                    st.state = "in_transit"
                if fid not in self._in_transit_since or prev_cur != (otype, target):
                    self._in_transit_since[fid] = (str(otype), int(day), sid, target)
                    st.departure_day = int(day)
                    st.estimated_arrival_day = None
                    st.eta_confidence = "unknown"
                    # route changed to a new target while already moving (not when a jump just
                    # started or the fleet is already in FTL)
                    was_moving = prev_cur is not None and prev_cur[0] in (MOVE_TYPES + FOLLOW_TYPES)
                    if (not bool(f.get("in_ftl")) and otype != "jump_drive" and was_moving
                            and (prev_cur[0] != otype or prev_cur[1] != target)):
                        st.state = "rerouted"
                else:
                    _, dep_day, _, _ = self._in_transit_since[fid]
                    st.departure_day = dep_day
                # ETA from observed durations of the same order type when available
                hist = self.leg_durations.get(str(otype)) or []
                if hist and st.departure_day is not None:
                    st.estimated_arrival_day = int(st.departure_day) + int(round(sum(hist) / len(hist)))
                    st.eta_confidence = "observed"
            else:
                if st.state not in ("refused", "ftl_suppressed"):
                    st.state = "idle"
                self._in_transit_since.pop(fid, None)
                st.departure_day = None
                st.estimated_arrival_day = None

            # carry over a rejection one tick if no order exists yet
            self._last_system[fid] = sid
            self._last_order[fid] = (otype, target)
            out.append(st.to_dict())
        self._last_day = int(day)
        return out

    def describe(self, fleet_id: int) -> dict | None:
        st = self.states.get(int(fleet_id))
        return st.to_dict() if st else None

    def to_dict(self) -> dict:
        return {
            "states": {str(k): v.to_dict() for k, v in self.states.items()},
            "leg_durations": self.leg_durations,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "OrderTracker":
        t = cls()
        for k, v in (data.get("states") or {}).items():
            f = FleetOrderState(int(k))
            for fk, fv in v.items():
                if hasattr(f, fk):
                    setattr(f, fk, fv)
            t.states[int(k)] = f
        t.leg_durations = {str(k): list(v) for k, v in (data.get("leg_durations") or {}).items()}
        return t