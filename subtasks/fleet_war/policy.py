"""Baseline fleet-command policies for the fleet-war subtask.

A policy is a pure function of the observation; it returns a list of
(action_name, params) pairs the runner posts through the Engine API.  This keeps
the baseline honest (no console, no memory writes) and makes it easy to swap in
an LLM or a learned policy later: anything that produces the same shape works.
"""
from __future__ import annotations

from collections import deque


MILITARY_CLASSES = ("shipclass_military", "shipclass_military_special")

# Long hauls worth a jump: a jump crosses `jump_range` in one go but leaves the fleet
# on cooldown, so it only pays off when the lane path is meaningfully longer.
JUMP_MIN_HOPS = 3
# Refusal memory. The engine validates jump eligibility (drive present, charge ready,
# range covers the target) and cloaking (module present, not in combat); it only says no.
# Two refusals on a jump and one on a cloak are enough to stop asking for this run.
_JUMP_FAILS: dict[int, int] = {}
_CLOAK_FAILS: dict[int, int] = {}


def note_jump(fleet_id: int, ok: bool) -> None:
    """Record the engine verdict on a `fleet_jump_drive` order for one fleet."""
    if ok:
        _JUMP_FAILS.pop(int(fleet_id), None)
    else:
        _JUMP_FAILS[int(fleet_id)] = _JUMP_FAILS.get(int(fleet_id), 0) + 1


def note_cloak(fleet_id: int, ok: bool) -> None:
    """Record the engine verdict on a `fleet_set_cloaking` order for one fleet."""
    if ok:
        _CLOAK_FAILS.pop(int(fleet_id), None)
    else:
        _CLOAK_FAILS[int(fleet_id)] = _CLOAK_FAILS.get(int(fleet_id), 0) + 1


def reset_refusals() -> None:
    """Clear refusal memory (a new run, or after the fleet composition changed)."""
    _JUMP_FAILS.clear()
    _CLOAK_FAILS.clear()


def military_fleets(country_obs: dict) -> list[dict]:
    """Mobile war fleets only: stations/starbases share the `shipclass_military` prefix
    (`shipclass_military_station`, `shipclass_starbase`) but cannot take move orders."""
    out = []
    for f in country_obs.get("fleets") or []:
        if str(f.get("ship_class") or "") not in MILITARY_CLASSES:
            continue
        if int(f.get("ship_count") or 0) <= 0:
            continue
        out.append(f)
    return out


def fleet_power(fleets: list[dict]) -> float:
    return sum(float(f.get("military_power") or 0.0) for f in fleets)


def _system_id(s: dict) -> int:
    return int(s.get("system_id", s.get("id", -1)))


def _lane_graph(galaxy: dict) -> dict:
    graph = {}
    for s in galaxy.get("systems") or []:
        graph[_system_id(s)] = [int(x) for x in s.get("lanes") or []]
    return graph


def _distances(graph: dict, start: int, limit: int = 64) -> dict:
    dist = {start: 0}
    q = deque([start])
    while q:
        cur = q.popleft()
        if dist[cur] >= limit:
            continue
        for nxt in graph.get(cur, ()):
            if nxt not in dist:
                dist[nxt] = dist[cur] + 1
                q.append(nxt)
    return dist


def nearest(enemy_list: list[dict], fleet: dict, graph: dict):
    """Nearest enemy fleet by hyperlane hops; None when unreachable/unknown."""
    start = fleet.get("system_id")
    if start is None or int(start) < 0:
        return None
    dist = _distances(graph, int(start))
    best, best_d = None, 1 << 30
    for e in enemy_list:
        sid = int(e.get("system_id", -1))
        d = dist.get(sid)
        if d is None:
            continue
        if d < best_d:
            best, best_d = e, d
    return (best, best_d) if best else None


def _our_systems(systems: list[dict], cid: int) -> set:
    return {_system_id(s) for s in systems if int(s.get("owner_id", -1)) == cid}


def scripted(player_obs: dict, enemy_obs: dict, cfg, cid: int, enemy_cid: int) -> list[tuple]:
    """Press the attack where we are stronger, disengage where we are not.

    Rules, in priority order per fleet:
      1. already fighting -> emergency FTL out if we are losing, otherwise leave it alone
      2. enemy fleet in our system or next door, and we out-power it -> follow & attack
         (cloak dropped first so the engagement is not cancelled by the cloak)
      3. enemy fleet adjacent with a big advantage over us -> clamp down the cloak if we
         have one and fall back to our nearest owned system
      4. otherwise -> move to the nearest enemy-held system with no visible enemy fleet
         (a system we know about); if none, mass at our strongest own system
      5. long hauls (>= JUMP_MIN_HOPS) go through the jump drive when the fleet has one;
         a refusal falls back to a normal lane move, and a fleet that was refused twice
         stops trying for the rest of the run
    """
    orders: list[tuple] = []
    own = military_fleets(player_obs)
    enemy = military_fleets(enemy_obs)
    if not own:
        return orders
    graph = _lane_graph(player_obs.get("galaxy") or {})
    systems = (player_obs.get("galaxy") or {}).get("systems") or []
    ours = _our_systems(systems, cid)
    enemy_systems = [_system_id(s) for s in systems
                     if int(s.get("owner_id", -1)) == enemy_cid]
    enemy_total = fleet_power(enemy)
    my_total = fleet_power(own)
    enemy_by_system: dict[int, float] = {}
    for e in enemy:
        sid = int(e.get("system_id", -1))
        enemy_by_system[sid] = enemy_by_system.get(sid, 0.0) + float(e.get("military_power") or 0.0)

    # opportunistic split: one stack far stronger than everything the enemy has
    if cfg.allow_split and len(own) == 1 and enemy_total > 0 and my_total > 0:
        solo = own[0]
        ships = [int(s["ship_id"]) for s in (solo.get("ships") or [])]
        if (my_total >= cfg.split_ratio * enemy_total and len(ships) >= cfg.min_split_ships):
            half = len(ships) // 2
            orders.append(("split_fleet",
                           [(0, cid), (0, int(solo["fleet_id"])), (3, ships[:half]), (2, "task force")]))

    for f in own:
        fid = int(f["fleet_id"])
        power = float(f.get("military_power") or 0.0)
        here = int(f.get("system_id", -1))
        if f.get("in_combat"):
            # Emergency FTL is a one-way trip to a random safe system, so only take it
            # when the fight is already lost; the engine validates combat state itself.
            engaged = enemy_by_system.get(here, 0.0) or enemy_total
            if getattr(cfg, "use_emergency_ftl", True) and power < cfg.retreat_ratio * engaged:
                orders.append(("fleet_emergency_ftl", [(0, cid), (0, fid)]))
            continue
        near = nearest(enemy, f, graph)
        if near:
            target, hops = near
            ratio = power / max(1e-6, float(target.get("military_power") or 0.0))
            if hops <= 1 and ratio >= cfg.engage_ratio:
                if f.get("cloaked"):
                    orders.append(("fleet_set_cloaking", [(0, cid), (0, fid), (0, 0)]))
                orders.append(("follow_fleet",
                               [(0, cid), (0, fid), (0, int(target["fleet_id"])), (0, 1), (0, 0)]))
                continue
            if hops <= 2 and ratio < cfg.retreat_ratio and ours:
                dist = _distances(graph, int(f.get("system_id", -1)))
                safe = min(ours, key=lambda sid: dist.get(sid, 1 << 30))
                if dist.get(safe, 1 << 30) < 1 << 30:
                    if getattr(cfg, "use_cloak", True) and not f.get("cloaked") and \
                            not f.get("in_ftl") and _CLOAK_FAILS.get(fid, 0) < 1:
                        orders.append(("fleet_set_cloaking", [(0, cid), (0, fid), (0, 1)]))
                    _emit_move(orders, graph, cfg, cid, fid, f, int(safe))
                    continue
        # advance: nearest enemy-held system without a visible enemy fleet
        held = [sid for sid in enemy_systems if sid not in
                {int(e.get("system_id", -1)) for e in enemy}]
        start = int(f.get("system_id", -1))
        if held and start >= 0:
            dist = _distances(graph, start)
            reachable = [sid for sid in held if sid in dist]
            if reachable:
                dest = min(reachable, key=lambda sid: dist[sid])
                _emit_move(orders, graph, cfg, cid, fid, f, int(dest))
    return orders


def _emit_move(orders: list[tuple], graph: dict, cfg, cid: int, fid: int, fleet: dict,
               dest: int) -> None:
    """Prefer the jump drive on long hauls; always keep a lane move as the fallback."""
    hops = _distances(graph, int(fleet.get("system_id", -1))).get(dest, 1 << 30)
    min_hops = getattr(cfg, "jump_min_hops", JUMP_MIN_HOPS)
    can_jump = (getattr(cfg, "use_jump_drive", True) and fleet.get("has_jump_drive") and
                not fleet.get("in_ftl") and hops >= min_hops and _JUMP_FAILS.get(fid, 0) < 2)
    if can_jump:
        orders.append(("fleet_jump_drive",
                       [(0, cid), (0, fid), (0, int(dest)), (0, 0)]))
        return
    orders.append(("move_fleet", [(0, cid), (0, fid), (0, int(dest)), (0, 0)]))


def hold(player_obs: dict, enemy_obs: dict, cfg, cid: int, enemy_cid: int) -> list[tuple]:
    return []


POLICIES = {"scripted": scripted, "hold": hold}