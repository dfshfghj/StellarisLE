"""Baseline fleet-command policies for the fleet-war subtask.

A policy is a pure function of the observation; it returns a list of
(action_name, params) pairs the runner posts through the Engine API.  The policy
reads only our own observation: visible enemy fleets come from ``foreign_fleets``
(the controller's filtered channel), never from an enemy truth payload.

R01/R04/R07/A01/A02 notes:
  * invisible enemies are absent from policy input and candidate generation;
  * the route graph is restricted to systems we know about;
  * existing orders are respected (no re-listing the same target every day);
  * jump/cloak refusals are retried only after a cooldown, never banned forever.
"""
from __future__ import annotations

from collections import deque

from .visibility import known_system_ids, visible_foreign_fleets

MILITARY_CLASSES = ("shipclass_military", "shipclass_military_special")

JUMP_MIN_HOPS = 3
JUMP_RETRY_DAYS = 10
CLOAK_RETRY_DAYS = 5
# (fleet_id) -> {"until": day, "count": n}
_JUMP_FAILS: dict[int, dict] = {}
_CLOAK_FAILS: dict[int, dict] = {}


def note_jump(fleet_id: int, ok: bool, day: int = 0, cooldown: int = JUMP_RETRY_DAYS) -> None:
    fid = int(fleet_id)
    if ok:
        _JUMP_FAILS.pop(fid, None)
    else:
        prev = _JUMP_FAILS.get(fid) or {}
        _JUMP_FAILS[fid] = {"until": int(day) + max(1, int(cooldown)),
                            "count": int(prev.get("count", 0)) + 1}


def note_cloak(fleet_id: int, ok: bool, day: int = 0, cooldown: int = CLOAK_RETRY_DAYS) -> None:
    fid = int(fleet_id)
    if ok:
        _CLOAK_FAILS.pop(fid, None)
    else:
        prev = _CLOAK_FAILS.get(fid) or {}
        _CLOAK_FAILS[fid] = {"until": int(day) + max(1, int(cooldown)),
                             "count": int(prev.get("count", 0)) + 1}


def _blocked(table: dict[int, dict], fid: int, day: int) -> bool:
    rec = table.get(int(fid))
    return bool(rec and int(day) < int(rec.get("until", -10**9)))


def reset_refusals() -> None:
    _JUMP_FAILS.clear()
    _CLOAK_FAILS.clear()


def military_fleets(country_obs: dict) -> list[dict]:
    """Mobile war fleets only: stations/starbases share `shipclass_military`."""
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


def _known_galaxy(galaxy: dict) -> dict:
    galaxy = galaxy or {}
    known = known_system_ids({"galaxy": galaxy})
    systems = []
    for s in galaxy.get("systems") or []:
        sid = _system_id(s)
        if sid < 0:
            continue
        if known and sid not in known:
            continue
        systems.append({"id": sid, "system_id": sid,
                        "lanes": [int(x) for x in s.get("lanes") or []],
                        "owner_id": s.get("owner_id"),
                        "intel_level": s.get("intel_level")})
    return {"systems": systems}


def _lane_graph(galaxy: dict) -> dict:
    graph = {}
    for s in _known_galaxy(galaxy).get("systems") or []:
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


def _has_order(fleet: dict, types: tuple[str, ...], target: int | None = None) -> bool:
    for o in fleet.get("orders") or []:
        if not isinstance(o, dict):
            continue
        if str(o.get("type")) not in types:
            continue
        if target is None or o.get("ref_id") == target:
            return True
    return False


def _visible_enemy_fleets(player_obs: dict, enemy_obs: dict | None, cfg) -> list[dict]:
    if getattr(cfg, "omniscient", False) and isinstance(enemy_obs, dict):
        rows = enemy_obs.get("fleets") or []
    else:
        rows = visible_foreign_fleets(player_obs)
    return [f for f in rows if isinstance(f, dict)
            and str(f.get("ship_class") or "") in MILITARY_CLASSES
            and int(f.get("ship_count") or 0) > 0]


def scripted_details(player_obs: dict, enemy_obs: dict | None, cfg, cid: int,
                     enemy_cid: int, day: int = 0) -> dict:
    """Like ``scripted`` but also returns candidates / rejected reasons."""
    orders: list[tuple] = []
    candidates: list[dict] = []
    rejected: list[dict] = []
    own = military_fleets(player_obs)
    enemy = _visible_enemy_fleets(player_obs, enemy_obs, cfg)
    if not own:
        return {"orders": orders, "candidates": candidates, "rejected": rejected}
    galaxy = player_obs.get("galaxy") or {}
    known_galaxy = _known_galaxy(galaxy)
    graph = _lane_graph(galaxy)
    systems = known_galaxy.get("systems") or []
    ours = _our_systems(systems, cid)
    enemy_systems = [_system_id(s) for s in systems
                     if s.get("owner_id") is not None
                     and int(s.get("owner_id")) == enemy_cid]
    enemy_total = fleet_power(enemy)
    my_total = fleet_power(own)
    enemy_sids = {int(e.get("system_id", -1)) for e in enemy}
    enemy_by_system: dict[int, float] = {}
    for e in enemy:
        sid = int(e.get("system_id", -1))
        enemy_by_system[sid] = enemy_by_system.get(sid, 0.0) + float(e.get("military_power") or 0.0)

    if cfg.allow_split and len(own) == 1 and enemy_total > 0 and my_total > 0:
        solo = own[0]
        ships = [int(s["ship_id"]) for s in (solo.get("ships") or [])]
        if my_total >= cfg.split_ratio * enemy_total and len(ships) >= cfg.min_split_ships:
            candidates.append({"fleet_id": int(solo["fleet_id"]), "candidate": "split",
                               "score": round(my_total / max(1e-6, enemy_total), 2),
                               "chosen": True})
            orders.append(("split_fleet",
                           [(0, cid), (0, int(solo["fleet_id"])), (3, ships[:len(ships) // 2]),
                            (2, "task force")]))

    for f in own:
        fid = int(f["fleet_id"])
        power = float(f.get("military_power") or 0.0)
        here = int(f.get("system_id", -1))
        if f.get("in_combat"):
            engaged = enemy_by_system.get(here, 0.0) or enemy_total
            losing = power < cfg.retreat_ratio * engaged
            candidates.append({"fleet_id": fid, "candidate": "emergency_ftl",
                               "score": round(power / max(1e-6, engaged), 3),
                               "chosen": bool(getattr(cfg, "use_emergency_ftl", True) and losing)})
            if getattr(cfg, "use_emergency_ftl", True) and losing:
                orders.append(("fleet_emergency_ftl", [(0, cid), (0, fid)]))
            else:
                rejected.append({"fleet_id": fid, "candidate": "emergency_ftl",
                                 "reason": "winning_or_disabled"})
            continue
        near = nearest(enemy, f, graph)
        if near:
            target, hops = near
            ratio = power / max(1e-6, float(target.get("military_power") or 0.0))
            if hops <= 1 and ratio >= cfg.engage_ratio:
                chosen = _has_order(f, ("follow_fleet",), int(target["fleet_id"]))
                candidates.append({"fleet_id": fid, "candidate": "follow_attack",
                                   "target": int(target["fleet_id"]), "hops": hops,
                                   "score": round(ratio, 3), "chosen": True})
                if chosen:
                    rejected.append({"fleet_id": fid, "candidate": "follow_attack",
                                     "reason": "already_ordered"})
                    continue
                if f.get("cloaked"):
                    if _blocked(_CLOAK_FAILS, fid, day):
                        rejected.append({"fleet_id": fid, "candidate": "uncloak",
                                         "reason": "cloak_cooldown"})
                    else:
                        orders.append(("fleet_set_cloaking", [(0, cid), (0, fid), (0, 0)]))
                orders.append(("follow_fleet",
                               [(0, cid), (0, fid), (0, int(target["fleet_id"])), (0, 1), (0, 0)]))
                continue
            if hops <= 2 and ratio < cfg.retreat_ratio and ours:
                dist = _distances(graph, here)
                reachable_ours = [sid for sid in ours if sid in dist]
                if not reachable_ours:
                    rejected.append({"fleet_id": fid, "candidate": "retreat",
                                     "reason": "no_known_safe_system"})
                    continue
                safe_choices = [sid for sid in reachable_ours
                                if sid != here and sid not in enemy_sids] or reachable_ours
                safe = min(safe_choices, key=lambda sid: dist[sid])
                candidates.append({"fleet_id": fid, "candidate": "retreat",
                                   "target": int(safe), "hops": dist[safe],
                                   "score": round(ratio, 3), "chosen": True})
                reason = _emit_move(orders, graph, cfg, cid, fid, f, int(safe), day,
                                    rejected)
                if reason != "ordered":
                    continue
                if getattr(cfg, "use_cloak", True) and not f.get("cloaked") and \
                        not f.get("in_ftl"):
                    if _blocked(_CLOAK_FAILS, fid, day):
                        rejected.append({"fleet_id": fid, "candidate": "cloak",
                                         "reason": "cloak_cooldown"})
                    else:
                        orders.insert(len(orders) - 1,
                                      ("fleet_set_cloaking", [(0, cid), (0, fid), (0, 1)]))
                continue
            rejected.append({"fleet_id": fid, "candidate": "engage",
                             "reason": "ratio_or_distance", "ratio": round(ratio, 3),
                             "hops": hops})
        # advance: nearest known enemy-held system without a visible enemy fleet
        enemy_sids = {int(e.get("system_id", -1)) for e in enemy}
        held = [sid for sid in enemy_systems if sid not in enemy_sids]
        start = int(f.get("system_id", -1))
        if held and start >= 0:
            dist = _distances(graph, start)
            reachable = [sid for sid in held if sid in dist]
            if reachable:
                dest = min(reachable, key=lambda sid: dist[sid])
                candidates.append({"fleet_id": fid, "candidate": "move_objective",
                                   "target": int(dest), "hops": dist[dest], "chosen": True})
                _emit_move(orders, graph, cfg, cid, fid, f, int(dest), day, rejected)
            else:
                rejected.append({"fleet_id": fid, "candidate": "move_objective",
                                 "reason": "unreachable_in_known_graph"})
        else:
            rejected.append({"fleet_id": fid, "candidate": "move_objective",
                             "reason": "no_visible_objective"})
    return {"orders": orders, "candidates": candidates, "rejected": rejected}


def scripted(player_obs: dict, enemy_obs: dict | None, cfg, cid: int,
             enemy_cid: int, day: int = 0) -> list[tuple]:
    """Press the attack where we are stronger, disengage where we are not."""
    return scripted_details(player_obs, enemy_obs, cfg, cid, enemy_cid, day)["orders"]


def _emit_move(orders: list[tuple], graph: dict, cfg, cid: int, fid: int, fleet: dict,
               dest: int, day: int = 0, rejected: list[dict] | None = None) -> str:
    """Prefer the jump drive on long hauls; respect an existing movement order."""
    cur = int(fleet.get("system_id", -1))
    if cur == dest:
        return "already_there"
    if fleet.get("in_ftl"):
        if rejected is not None:
            rejected.append({"fleet_id": fid, "candidate": "move", "reason": "in_ftl"})
        return "in_ftl"
    if _has_order(fleet, ("move_fleet", "jump_drive"), dest):
        if rejected is not None:
            rejected.append({"fleet_id": fid, "candidate": "move",
                             "reason": "already_ordered", "target": dest})
        return "already_ordered"
    if _has_order(fleet, ("move_fleet", "jump_drive")):
        if rejected is not None:
            rejected.append({"fleet_id": fid, "candidate": "move",
                             "reason": "busy_with_other_order"})
        return "busy"
    hops = _distances(graph, cur).get(dest, 1 << 30)
    min_hops = getattr(cfg, "jump_min_hops", JUMP_MIN_HOPS)
    jump_blocked = _blocked(_JUMP_FAILS, fid, day)
    jump_ready = fleet.get("jump_ready")
    can_jump = (getattr(cfg, "use_jump_drive", True) and fleet.get("has_jump_drive")
                and not jump_blocked and jump_ready is not False and hops >= min_hops)
    if can_jump:
        orders.append(("fleet_jump_drive",
                       [(0, cid), (0, fid), (0, int(dest)), (0, 0)]))
        return "ordered"
    if getattr(cfg, "use_jump_drive", True) and fleet.get("has_jump_drive") and hops >= min_hops:
        if rejected is not None:
            why = "jump_ready_false" if jump_ready is False else (
                "jump_retry_cooldown" if jump_blocked else "jump_disabled")
            rejected.append({"fleet_id": fid, "candidate": "jump_drive",
                             "reason": why, "target": int(dest)})
    orders.append(("move_fleet", [(0, cid), (0, fid), (0, int(dest)), (0, 0)]))
    return "ordered"


def hold(player_obs: dict, enemy_obs: dict | None, cfg, cid: int, enemy_cid: int,
         day: int = 0) -> list[tuple]:
    return []


POLICIES = {"scripted": scripted, "hold": hold}