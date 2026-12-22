from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

from subtasks.common.dataset import RunWriter, make_run_id, safe_tag
from subtasks.common.harness import GameSession, run_loader
from .config import CombatConfig, add_arguments, from_args
from . import random_plan

INVALID_SYSTEM = 4294967295
SAVE_FOLDER = "unitednationsofearth_-15512622"

# Naval-capacity (size_multiplier) points from common/scripted_variables/03_scripted_variables_ships.txt
SHIP_CAPACITY = {
    "corvette": 5,
    "frigate": 8,
    "destroyer": 10,
    "cruiser": 20,
    "battleship": 40,
}
COMPOSITION_ALIASES = {
    "torpedo": "frigate",
    "torpedo_frigate": "frigate",
    "torpedoes": "frigate",
    "bb": "battleship",
    "ca": "cruiser",
    "dd": "destroyer",
    "ff": "frigate",
    "cv": "corvette",
}
BATTLESHIP_COMPUTERS = {
    "x_artillery": "COMBAT_COMPUTER_ARTILLERY_SAPIENT",
    "x_line": "COMBAT_COMPUTER_LINE_SAPIENT",
}


def parse_fleet_composition(spec: str, capacity: int) -> dict[str, int]:
    """Resolve a composition like 'battleship:1,corvette:1' to deterministic ship counts.

    Weights are shares of the naval-capacity budget; every named ship size gets at
    least one hull when it fits, then remaining capacity is distributed toward each
    size's weighted capacity share.
    """
    text = str(spec or "").strip()
    if not text:
        return {}
    cap = int(capacity)
    if cap <= 0:
        raise ValueError("fleet_capacity must be > 0")
    order: list[str] = []
    weights: dict[str, float] = {}
    for raw in text.replace(";", ",").split(","):
        part = raw.strip().lower()
        if not part:
            continue
        if ":" in part:
            name, wtext = part.split(":", 1)
            weight = float(wtext)
        else:
            name, weight = part, 1.0
        name = COMPOSITION_ALIASES.get(name.strip(), name.strip())
        if name not in SHIP_CAPACITY:
            raise ValueError(f"unknown ship size {name!r} in fleet_composition (want one of "
                             f"{sorted(SHIP_CAPACITY)} or alias torpedo)")
        if weight <= 0:
            raise ValueError(f"weight for {name!r} must be > 0")
        if name not in weights:
            order.append(name)
            weights[name] = 0.0
        weights[name] += weight
    if not order:
        return {}
    total_w = sum(weights.values())
    counts = {name: 0 for name in order}
    used = 0
    for name in order:
        c = SHIP_CAPACITY[name]
        if used + c <= cap:
            counts[name] += 1
            used += c
    desired = {name: cap * weights[name] / total_w for name in order}

    def deficit(name: str) -> float:
        return desired[name] - counts[name] * SHIP_CAPACITY[name]

    while True:
        fitting = [name for name in order if used + SHIP_CAPACITY[name] <= cap]
        if not fitting:
            break
        # Prefer the size furthest below its weighted capacity share; stable order on ties.
        best = max(fitting, key=lambda n: (deficit(n), -order.index(n)))
        counts[best] += 1
        used += SHIP_CAPACITY[best]
    return {name: counts[name] for name in order if counts[name] > 0}


def parse_custom_designs(spec: str, countries: list[int]) -> dict[int, list[dict]]:
    """Parse JSON file path or inline JSON of per-country blank-template design specs."""
    text = str(spec or "").strip()
    if not text:
        return {}
    if text.startswith("{") or text.startswith("["):
        data = json.loads(text)
    else:
        path = Path(text)
        if not path.is_file():
            raise ValueError(f"custom_designs file not found: {text}")
        data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        data = {"0": data}
    if not isinstance(data, dict):
        raise ValueError("custom_designs must be a JSON object mapping country id to designs")
    out: dict[int, list[dict]] = {}
    all_cids = sorted(set([0] + [int(c) for c in countries]))
    for key, val in data.items():
        lk = str(key).strip().lower()
        specs = val if isinstance(val, list) else [val]
        for s in specs:
            if not isinstance(s, dict):
                raise ValueError(f"custom design for {key!r} must be an object")
            if not s.get("ship_size"):
                raise ValueError(f"custom design for {key!r} is missing ship_size")
            if s.get("sections") is None:
                raise ValueError(f"custom design for {key!r} ({s.get('ship_size')}) requires "
                                 "sections (blank-template path)")
        if lk in ("all", "*"):
            targets = all_cids
        elif lk in ("enemies", "ai"):
            targets = list(countries)
        else:
            try:
                targets = [int(key)]
            except (TypeError, ValueError):
                raise ValueError(f"unknown custom_designs country key {key!r}")
        for cid in targets:
            out.setdefault(cid, []).extend(specs)
    return out


def parse_reinforcements(spec: str, cfg: CombatConfig) -> list[dict]:
    """Parse ';'-separated timed reinforcement waves ('day=10,side=attacker,...')."""
    text = str(spec or "").strip()
    if not text:
        return []
    allowed = {"day", "side", "fleets", "method", "size", "composition",
               "capacity", "fraction", "distance", "angle"}
    waves: list[dict] = []
    for raw_wave in text.split(";"):
        raw_wave = raw_wave.strip()
        if not raw_wave:
            continue
        kv: dict[str, str] = {}
        for part in raw_wave.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                raise ValueError(f"reinforcement token {part!r} must be key=value")
            key, val = part.split("=", 1)
            key = key.strip().lower()
            if key in kv:
                raise ValueError(f"duplicate reinforcement key {key!r} in {raw_wave!r}")
            if key not in allowed:
                raise ValueError(f"unknown reinforcement key {key!r} (allowed: {sorted(allowed)})")
            kv[key] = val.strip()
        if "day" not in kv:
            raise ValueError(f"reinforcement wave {raw_wave!r} is missing day=")
        day = int(kv["day"])
        if day < 0:
            raise ValueError("reinforcement day must be >= 0")
        side = kv.get("side", "attacker").lower()
        if side not in ("attacker", "defender", "both"):
            raise ValueError("reinforcement side must be attacker|defender|both")
        fleets = int(kv.get("fleets", "1"))
        if fleets < 1:
            raise ValueError("reinforcement fleets must be >= 1")
        method = kv.get("method", cfg.fleet_method).lower()
        if method not in ("balanced", "naval_cap"):
            raise ValueError("reinforcement method must be balanced|naval_cap")
        size = int(kv.get("size", cfg.fleet_size))
        capacity = int(kv.get("capacity", cfg.fleet_capacity))
        fraction = float(kv.get("fraction", cfg.naval_fraction))
        if "composition" in kv:
            comp_spec = kv["composition"]
            if comp_spec.lower() in ("none", ""):
                comp_spec = ""
        elif "method" not in kv:
            comp_spec = cfg.fleet_composition
        else:
            comp_spec = ""
        comp_counts = parse_fleet_composition(comp_spec, capacity) if comp_spec else {}
        distance = int(kv["distance"]) if "distance" in kv else None
        angle = int(kv["angle"]) if "angle" in kv else None
        waves.append({
            "wave": len(waves), "day": day, "side": side, "fleets": fleets,
            "method": method, "size": size, "composition": comp_spec,
            "capacity": capacity, "composition_counts": comp_counts,
            "fraction": fraction, "distance": distance, "angle": angle,
            "spec": raw_wave,
        })
    return waves


def build_spawn_statement(cfg: CombatConfig, arena_i: int, name: str, fleet_idx: int,
                          nfleets: int, side: int, base_angle: float, distance: int,
                          comp_counts: dict[str, int], method: str, size: int,
                          fraction: float, event_target: str,
                          design_names: dict[str, str] | None = None) -> str:
    off = (fleet_idx - (nfleets - 1) / 2.0) * float(cfg.spawn_side_spread_step_deg)
    angle = (base_angle + off) if side == 0 else (base_angle - off)
    angle_i = int(round(angle)) % 360
    loc = ("set_location = { target = event_target:arena_star_%d distance = %d angle = %d }"
           % (arena_i, int(distance), angle_i))
    fleet_order = f"save_global_event_target_as = {event_target}"
    stance = "aggressive"
    if comp_counts:
        # while = { count = N ... } keeps the statement short enough for the console's
        # 4095-character limit even for 200-ship rosters
        ships = " ".join(
            "while = { count = %d create_ship = { random_existing_design = %s } }"
            % (int(count), sz) for sz, count in comp_counts.items())
        stmt = ("create_fleet = { name = \"%s\" effect = { set_owner = prev %s "
                "set_fleet_stance = %s %s } }" % (name, ships, stance, loc))
        return f"{stmt} last_created_fleet = {{ {fleet_order} }}"
    if method == "balanced":
        stmt = ("create_balanced_fleet = { name = \"%s\" size = %d effect = { %s "
                "set_fleet_stance = %s } }" % (name, int(size), loc, stance))
        return f"{stmt} last_created_fleet = {{ {fleet_order} }}"
    return ("create_fleet_from_naval_cap = { fraction = %s ship_owner_type = country } "
            "last_created_fleet = { %s set_fleet_stance = %s %s }"
            % (fraction, loc, stance, fleet_order))


def _design_rows(designs_json) -> list[dict]:
    if isinstance(designs_json, dict):
        rows = designs_json.get("designs")
        if isinstance(rows, list):
            return rows
    return designs_json if isinstance(designs_json, list) else []


def _design_xl_slot(design: dict):
    """Return (section_index, section_dict, slot_dict) for a battleship X slot, if any."""
    for si, sec in enumerate(design.get("sections") or []):
        for sl in sec.get("slots") or []:
            if sl.get("slot_name") == "EXTRA_LARGE_01" or sl.get("size_kind") == 5 \
                    or sl.get("size") == "extra_large":
                return si, sec, sl
    return None


def _find_xl_battleship_design(designs: dict):
    for cid_key, dj in (designs or {}).items():
        for d in _design_rows(dj):
            if d.get("ship_size") != "battleship":
                continue
            hit = _design_xl_slot(d)
            if hit:
                si, sec, sl = hit
                return int(d.get("design_id")), si, sl.get("slot_name") or "EXTRA_LARGE_01"
    return None


def _fleet_is_military(row: dict) -> bool:
    cls = str(row.get("ship_class") or "")
    return cls.startswith("shipclass_military")


def _sum_lost(cs_fleet: dict | None) -> int:
    if not cs_fleet:
        return 0
    return sum(int(x.get("count") or 0) for x in (cs_fleet.get("lost") or []))


def _sum_roster(cs_fleet: dict | None) -> int:
    if not cs_fleet:
        return 0
    return sum(int(x.get("count") or 0) for x in (cs_fleet.get("roster") or []))


def _sum_damage(rows) -> float:
    total = 0.0
    for r in rows or []:
        for v in r.get("v") or []:
            try:
                total += float(v)
            except Exception:
                pass
    return round(total, 3)


def _sum_hits(rows) -> dict:
    out = {"hits": 0, "misses": 0, "evades": 0}
    for r in rows or []:
        for k in out:
            out[k] += int(r.get(k) or 0)
    return out


def compact_combat_summary(cs: dict | None) -> dict | None:
    if not cs:
        return None
    own = cs.get("own") or {}
    enemies = []
    for f in cs.get("fleets") or []:
        enemies.append({
            "fleet_id": f.get("fleet_id"),
            "owner_id": f.get("owner_id"),
            "fleet_name": f.get("fleet_name"),
            "lost_total": _sum_lost(f),
            "roster_total": _sum_roster(f),
        })
    return {
        "date": cs.get("date"),
        "end_reason": cs.get("end_reason"),
        "own_fleet_id": own.get("fleet_id"),
        "lost_total": _sum_lost(own),
        "roster_total": _sum_roster(own),
        "lost": own.get("lost") or [],
        "roster": own.get("roster") or [],
        "enemies": enemies,
        "damage_out_total": _sum_damage(cs.get("damage_out")),
        "damage_in_total": _sum_damage(cs.get("damage_in")),
        "hits_out": _sum_hits(cs.get("hits_out")),
        "hits_in": _sum_hits(cs.get("hits_in")),
    }


def fleet_view(row: dict, ships: list[dict] | None = None) -> dict:
    v = {
        "fleet_id": row.get("fleet_id"),
        "owner_id": row.get("owner_id"),
        "ship_class": row.get("ship_class"),
        "military_power": round(float(row.get("military_power") or 0.0), 2),
        "ship_count": row.get("ship_count"),
        "system_id": row.get("system_id"),
        "stance": row.get("stance"),
        "in_combat": bool(row.get("in_combat")),
        "ships": ships or [],
    }
    cs = row.get("combat_stats")
    if cs:
        v["combat"] = compact_combat_summary(cs)
    return v


def side_view(rows: list[dict], ship_reader=None, ships_by_fleet=None) -> dict:
    if ships_by_fleet is None:
        ships_by_fleet = {}
        if ship_reader is not None:
            for x in rows:
                fid = x.get("fleet_id")
                if fid is None:
                    continue
                ships_by_fleet[int(fid)] = ship_reader.read_fleet_ships(int(fid))
    return {
        "power": round(sum(float(x.get("military_power") or 0.0) for x in rows), 2),
        "ships": sum(int(x.get("ship_count") or 0) for x in rows),
        "in_combat": any(bool(x.get("in_combat")) for x in rows),
        "fleets": [fleet_view(x, (ships_by_fleet or {}).get(int(x.get("fleet_id") or -1)))
                   for x in rows],
    }


def tracked_states(fleets, ids: list[int], arena_system: int) -> dict:
    if isinstance(fleets, dict):
        by_id = fleets
    else:
        by_id = {int(x.get("fleet_id")): x for x in (fleets or []) if x.get("fleet_id") is not None}
    out = {}
    for fid in ids:
        row = by_id.get(int(fid))
        if not row:
            out[str(fid)] = "gone"
            continue
        sysid = row.get("system_id")
        if sysid == arena_system:
            out[str(fid)] = "in_arena"
        elif sysid == INVALID_SYSTEM:
            out[str(fid)] = "mia"
        else:
            out[str(fid)] = f"elsewhere:{sysid}"
    return out


class CombatSubtaskRunner:
    def __init__(self, cfg: CombatConfig):
        self.cfg = cfg
        self.run_id = cfg.run_id or make_run_id("combat")
        self.run_tag = safe_tag(self.run_id, 20)
        self.out_dir = Path(cfg.out_root) / self.run_id
        self.writer = RunWriter(self.out_dir)
        self.session: GameSession | None = None
        self.flag_prefix = f"stc_{self.run_tag}"
        self.setup_day = None
        self._custom_replace: dict[int, tuple[set[str], set[str]]] = {}
        self._random_materials = None
        self._random_created_by_cid: dict[int, list[dict]] = {}
        self.arena_loadouts: list[dict] = []
        self.dataset_meta: dict = {}

    def con(self, cmd: str) -> None:
        assert self.session is not None
        t0 = time.perf_counter()
        res = self.session.console(cmd)
        dt = time.perf_counter() - t0
        self.writer.log(f"CON> {cmd}" + (f"   [{dt:.2f}s]" if dt >= 0.30 else ""))
        self.writer.append_jsonl("setup.jsonl", {"day": self.session.cur_day, "cmd": cmd})
        if isinstance(res, dict) and not res.get("ok", True):
            self.writer.log(f"  console warning: {str(res)[:200]}")

    def con_effects(self, stmts, limit: int = 3500) -> int:
        """Send several effect statements in as few console calls as possible.

        Every console `effect` command re-validates the whole trigger database
        (CTriggerDatabase::PostValidate, ~0.4 s per call), so spawning 200
        fleets one command at a time spends ~90 s in validation alone.  `effect a b c`
        (statements separated by spaces, no braces around the whole block) parses them
        all in one go.
        """
        sent = 0
        buf: list[str] = []
        size = 0
        for st in stmts:
            if buf and size + len(st) + 1 > limit:
                self.con("effect " + " ".join(buf))
                sent += 1
                buf, size = [], 0
            buf.append(st)
            size += len(st) + 1
        if buf:
            self.con("effect " + " ".join(buf))
            sent += 1
        return sent

    def adv(self, days: int = 1, speed: int | None = None) -> int:
        assert self.session is not None
        # Setup advances run at cfg.setup_speed so the day count is exact (the 5 ms poll in the
        # engine API overshoots by a day at speed 5 in the empty early galaxy, which would make
        # two runs of the same config land on different days and break A/B reproducibility).
        if speed is None:
            speed = getattr(self.cfg, "setup_speed", self.cfg.speed) or self.cfg.speed
        t0 = time.perf_counter()
        r = self.session.advance(days=days, speed=speed)
        dt = time.perf_counter() - t0
        if dt >= 0.5:
            self.writer.log(f"[timing] adv {days}d at speed {speed} took {dt:.2f}s")
        return r

    def run(self) -> int:
        cfg = self.cfg
        self.writer.log(f"[combat] run_id={self.run_id} out={self.out_dir}")
        for stale in ("error.json",):
            sp = self.out_dir / stale
            if sp.exists():
                sp.unlink()
        self.writer.write_json("config.json", cfg.to_dict())
        try:
            if cfg.reload:
                if not Path(cfg.loader_script).exists():
                    raise FileNotFoundError(f"loader script not found: {cfg.loader_script}")
                self.writer.log(f"[combat] reloading fixture via {cfg.loader_script}")
                rc = run_loader(cfg.loader_script, self.out_dir / "loader.log", cfg.loader_timeout)
                if rc != 0:
                    raise RuntimeError(f"loader failed rc={rc}; see loader.log")
                self.writer.log("[combat] loader finished")
            self.session = GameSession(timeout=120.0, engine_timeout=90.0, speed=cfg.speed,
                                       echo_console=False)
            self.writer.log(f"[combat] connected day={self.session.cur_day} hello={self.session.hello().get('version_string')}")
            self._run()
            return 0
        except Exception as exc:
            self.writer.log(f"[combat] ERROR: {exc!r}")
            self.writer.log(traceback.format_exc())
            self.writer.write_json("error.json", {"error": repr(exc), "trace": traceback.format_exc()})
            return 1
        finally:
            if self.session is not None:
                self.session.close()
            self.writer.close()

    def _initial_fleet_target_map(self, arena_rows: list[dict], name_reader) -> dict[int, str]:
        """Map initial arena fleet ids to the event targets saved at spawn time."""
        mapping: dict[int, str] = {}
        all_ids = []
        for a in arena_rows:
            for key in ("attacker_fleet_ids", "defender_fleet_ids"):
                all_ids.extend(int(x) for x in (a.get(key) or []))
        names = {}
        if name_reader is not None and all_ids:
            try:
                names = name_reader.read_fleet_names(sorted(set(all_ids)))
            except Exception as exc:
                self.writer.log(f"[combat] warning: initial fleet name read failed: {exc!r}")
        for a in arena_rows:
            i = int(a["arena"])
            for key, et_prefix, name_prefix in (
                    ("attacker_fleet_ids", f"arena_atk_{i}_", "ATK_"),
                    ("defender_fleet_ids", f"arena_def_{i}_", "DEF_")):
                ids = [int(x) for x in (a.get(key) or [])]
                cnt = len(ids)
                matched: dict[int, int] = {}
                for fid in ids:
                    nm = names.get(fid, "")
                    if not nm or not nm.startswith(name_prefix):
                        continue
                    for k in range(cnt):
                        suffix = f"_{i}_{k}" if cnt > 1 else f"_{i}"
                        if nm.endswith(suffix) and k not in matched:
                            matched[k] = fid
                            break
                remaining = [fid for fid in ids if fid not in matched.values()]
                for k in range(cnt):
                    if k not in matched and remaining:
                        matched[k] = remaining.pop(0)
                for k, fid in matched.items():
                    mapping[fid] = f"{et_prefix}{k}"
        return mapping

    def _spawn_reinforcement_wave(self, w: dict, engagements: list[dict],
                                  initial_nfleets: int) -> None:
        cfg = self.cfg
        s = self.session
        assert s is not None
        wi = int(w["wave"])
        wf = int(w["fleets"])
        base_angle = float(w["angle"]) if w.get("angle") is not None else 90.0
        sides = []
        if w["side"] in ("attacker", "both"):
            sides.append((0, "attacker", "a", base_angle))
        if w["side"] in ("defender", "both"):
            sides.append((1, "defender", "d", base_angle + 180.0))
        planned: dict[int, dict] = {}
        stmts: list[str] = []
        skipped = 0
        for eng in engagements:
            if eng["ended"]:
                skipped += 1
                continue
            i = int(eng["arena"])
            cid = int(eng["defender_country_id"])
            p: dict[str, list[dict]] = {}
            for side, side_name, code, side_base in sides:
                plist = []
                for k in range(wf):
                    name = (f"R{wi}{code}_{self.run_tag}_{i}" if wf == 1
                            else f"R{wi}{code}_{self.run_tag}_{i}_{k}")
                    et = f"arena_r{wi}_{code}_{i}_{k}"
                    if w.get("distance") is not None:
                        dist = int(w["distance"]) + k * int(cfg.spawn_distance_step)
                    else:
                        dist = int(cfg.spawn_base_distance + (initial_nfleets + wi * wf + k)
                                   * cfg.spawn_distance_step)
                    inner = build_spawn_statement(
                        cfg, i, name, k, wf, side, side_base, dist,
                        w["composition_counts"], w["method"], int(w["size"]),
                        float(w["fraction"]), et)
                    if side == 1:
                        stmt = (f"every_country = {{ limit = {{ has_country_flag = "
                                f"{self.flag_prefix}_{cid} }} {inner} }}")
                    else:
                        stmt = inner
                    stmts.append(stmt)
                    plist.append({"k": k, "event_target": et, "name": name,
                                  "distance": dist})
                p[side_name] = plist
            planned[i] = p
        w["spawned"] = True
        w["spawn_issue_day"] = s.cur_day
        w["planned"] = planned
        w["skipped_ended_arenas"] = skipped
        if not stmts:
            self.writer.log(f"[combat] reinforcement w{wi}: no active arenas to reinforce")
            return
        self._prune_custom_designs_late(s)
        ncmd = self.con_effects(stmts)
        self.writer.log(
            f"[combat] reinforcement w{wi}: spawn side={w['side']} fleets/side/arena={wf} "
            f"in {len(planned)} active arenas, {len(stmts)} statements in {ncmd} console calls "
            f"(skipped ended arenas={skipped})")

    def _order_reinforcement_wave(self, w: dict, engagements: list[dict],
                                  sys_fleets: dict, fid_to_et: dict[int, str],
                                  known_fids: set[int], name_reader, day: int) -> None:
        wi = int(w["wave"])
        planned_all = w.get("planned") or {}
        wave_records: dict[int, dict] = {}
        order_stmts: list[str] = []
        for eng in engagements:
            i = int(eng["arena"])
            planned_i = planned_all.get(i)
            if not planned_i:
                continue
            sysid = eng["system_id"]
            cid = int(eng["defender_country_id"])
            for side_name, ocid in (("attacker", 0), ("defender", cid)):
                plist = planned_i.get(side_name) or []
                if not plist:
                    continue
                rows = sys_fleets.get((ocid, sysid), [])
                cand_rows = [r for r in rows
                             if _fleet_is_military(r)
                             and int(r.get("fleet_id") or -1) not in known_fids]
                expected = {p["name"]: p for p in plist}
                matched: dict[int, dict] = {}
                names = {}
                if cand_rows and name_reader is not None:
                    try:
                        names = name_reader.read_fleet_names(
                            [int(r["fleet_id"]) for r in cand_rows])
                    except Exception as exc:
                        self.writer.log(
                            f"[combat] warning: reinforcement name read failed: {exc!r}")
                for r in cand_rows:
                    fid = int(r["fleet_id"])
                    p = expected.get(names.get(fid, ""))
                    if p is None and names.get(fid):
                        for pn, cand_p in expected.items():
                            if cand_p["k"] not in matched and names[fid].endswith(
                                    f"_{i}_{cand_p['k']}"):
                                p = cand_p
                                break
                    if p is not None and p["k"] not in matched:
                        matched[p["k"]] = r
                if len(matched) < len(plist):
                    remaining_p = [p for p in plist if p["k"] not in matched]
                    matched_fids = {int(x["fleet_id"]) for x in matched.values()}
                    remaining_r = [r for r in sorted(
                        cand_rows, key=lambda x: int(x["fleet_id"]))
                        if int(r["fleet_id"]) not in matched_fids]
                    if len(remaining_p) == len(remaining_r):
                        for p, r in zip(remaining_p, remaining_r):
                            matched[p["k"]] = r
                    else:
                        self.writer.log(
                            f"[combat] warning: reinforcement w{wi} arena {i} {side_name}: "
                            f"expected {len(plist)} fleets, detected {len(cand_rows)} "
                            f"(named {len(matched)})")
                recs = []
                fus_list = (eng["attacker_fleet_ids"] if side_name == "attacker"
                            else eng["defender_fleet_ids"])
                for p in plist:
                    r = matched.get(p["k"])
                    if not r:
                        continue
                    fid = int(r["fleet_id"])
                    et = p["event_target"]
                    fid_to_et[fid] = et
                    known_fids.add(fid)
                    if fid not in fus_list:
                        fus_list.append(fid)
                    recs.append({
                        "fleet_id": fid,
                        "event_target": et,
                        "name": p["name"],
                        "ship_count": r.get("ship_count"),
                        "military_power": round(float(r.get("military_power") or 0.0), 2),
                    })
                if recs:
                    wave_records.setdefault(i, {})[side_name] = recs
                    eng.setdefault("pending_events", []).append(
                        f"reinforcement_w{wi}:{side_name}:{len(recs)}")
                    eng.setdefault("reinforcement_log", []).append({
                        "wave": wi,
                        "side": side_name,
                        "day": day,
                        "trigger_day": w["trigger_day"],
                        "spawn_issue_day": w["spawn_issue_day"],
                        "fleets": [dict(x) for x in recs],
                    })
        # Manual attack orders: reinforcements spawn idle/far from the line and need an
        # explicit auto_follow_fleet order against a live opposing fleet.
        for eng in engagements:
            i = int(eng["arena"])
            rec_side = wave_records.get(i) or {}
            if not rec_side:
                continue
            sysid = eng["system_id"]
            cid = int(eng["defender_country_id"])
            for side_name, recs in rec_side.items():
                opp_ocid = cid if side_name == "attacker" else 0
                opp_rows = sys_fleets.get((opp_ocid, sysid), [])
                targets = []
                for r in opp_rows:
                    if not _fleet_is_military(r):
                        continue
                    fid = int(r.get("fleet_id") or -1)
                    et = fid_to_et.get(fid)
                    if not et:
                        continue
                    targets.append((not bool(r.get("in_combat")),
                                    -float(r.get("military_power") or 0.0), fid, et))
                targets.sort()
                if not targets:
                    self.writer.log(
                        f"[combat] warning: no live opposing fleet in arena {i} for "
                        f"reinforcement w{wi} {side_name}")
                    continue
                target_et = targets[0][3]
                for rec in recs:
                    rec["attack_target_event_target"] = target_et
                    order_stmts.append(
                        f"event_target:{rec['event_target']} = {{ auto_follow_fleet = {{ "
                        f"target = event_target:{target_et} attack_fleet = yes }} }}")
        if order_stmts:
            ncmd = self.con_effects(order_stmts)
            self.writer.log(
                f"[combat] reinforcement w{wi}: {len(order_stmts)} auto_follow attack "
                f"orders in {ncmd} console calls at day {day}")
        w["arrival_day"] = day
        w["ordered_day"] = day
        w["fleets_by_arena"] = wave_records
        w["attack_orders"] = len(order_stmts)
        self.writer.append_jsonl("reinforcements.jsonl", {
            "wave": wi,
            "side": w["side"],
            "day": w["day"],
            "trigger_day": w["trigger_day"],
            "spawn_issue_day": w["spawn_issue_day"],
            "arrival_day": day,
            "ordered_day": day,
            "fleets_per_side_per_arena": w["fleets"],
            "method": w["method"],
            "size": w["size"],
            "composition": w["composition"],
            "capacity": w["capacity"],
            "fraction": w["fraction"],
            "attack_orders": len(order_stmts),
            "arenas": {str(k): v for k, v in wave_records.items()},
        })

    def _run(self) -> None:
        cfg = self.cfg
        s = self.session
        assert s is not None
        state = self._load_state(cfg.setup_load) if cfg.setup_load else self._setup_state()
        countries = state["countries"]
        all_cids = [0] + countries
        n = state["num_arenas"]
        start_day = state["start_day"]
        if cfg.setup_load and not state.get("combat_modifiers_applied"):
            self._grant_combat_modifiers_loaded(s, countries)
        arena_rows = state["arenas"]
        spawn_layout = state["spawn_layout"]
        designs = state["designs"]
        arena_loadouts = state.get("arena_loadouts") or []
        dataset_meta = state.get("dataset") or {}
        self.arena_loadouts = arena_loadouts
        self.dataset_meta = dataset_meta
        self.setup_day = state.get("setup_day", start_day)
        self.writer.write_json("designs.json", designs)
        if arena_loadouts:
            self.writer.write_json("arena_loadouts.json", {
                "dataset": dataset_meta, "arenas": arena_loadouts})

        run_meta = {
            "subtask": "fleet_combat",
            "version": 1,
            "run_id": self.run_id,
            "config": cfg.to_dict(),
            "start_day": start_day,
            "first_sample_day": s.cur_day,
            "countries": countries,
            "num_arenas": n,
            "spawn_layout": spawn_layout,
            "arenas": arena_rows,
            "arena_loadouts": arena_loadouts,
            "dataset": dataset_meta,
            "files": {
                "designs": "designs.json",
                "samples": "samples.leb",
                "battles": "battles.leb",
                "combat_stats": "combat_stats.leb",
                "setup": "setup.leb",
                "log": "run.log",
                **({"arena_loadouts": "arena_loadouts.json"} if arena_loadouts else {}),
            },
        }
        self.writer.write_json("run.json", run_meta)

        # ---- optional pure-simulation benchmark ----
        if int(cfg.benchmark_days) > 0:
            bd0 = s.cur_day
            btarget = bd0 + int(cfg.benchmark_days)
            bt0 = time.perf_counter()
            popups = 0
            attempts = 0
            while s.cur_day < btarget and attempts < 50:
                attempts += 1
                rem = btarget - s.cur_day
                res = s.ec.advance(days=rem, timeout_ms=max(120000, rem * 60000),
                                   speed=cfg.speed)
                nd = int(res.get("day", s.cur_day))
                popup = res.get("popup")
                if popup and nd <= s.cur_day:
                    s.dismiss_events()
                    popups += 1
                    continue
                s.cur_day = nd
                if s.cur_day >= btarget:
                    break
                if popup:
                    s.dismiss_events()
                    popups += 1
                    continue
                if nd <= bd0:
                    break
            bwall = max(1e-9, time.perf_counter() - bt0)
            bdays = s.cur_day - bd0
            bench = {
                "arenas": n,
                "speed": cfg.speed,
                "days_requested": int(cfg.benchmark_days),
                "days_advanced": bdays,
                "wall_seconds": round(bwall, 4),
                "days_per_sec": round(bdays / bwall, 3),
                "popups_dismissed": popups,
                "start_day": bd0,
                "end_day": s.cur_day,
            }
            self.writer.write_json("benchmark.json", bench)
            self.writer.log(f"[benchmark] arenas={n} days={bdays} wall={bwall:.3f}s "
                            f"days/s={bench['days_per_sec']:.3f} speed={cfg.speed}")
            run_meta["benchmark"] = bench
            run_meta["first_sample_day"] = s.cur_day
            self.writer.write_json("run.json", run_meta)
            if cfg.benchmark_only:
                self.writer.log("[combat] benchmark_only done")
                return

        # ---- sampling / state machine ----
        start_sample_day = s.cur_day
        reinforce_waves = parse_reinforcements(cfg.reinforcements, cfg)
        ship_reader = None
        attr_reader = None
        if cfg.record_ships:
            try:
                from subtasks.common.ship_kinematics import ShipKinematicsReader
                ship_reader = ShipKinematicsReader()
                self.writer.log("[combat] ship kinematics enabled")
            except Exception as exc:
                self.writer.log(f"[combat] ship kinematics disabled: {exc!r}")
        if ship_reader is not None and getattr(cfg, "record_ship_attrs", True):
            try:
                from subtasks.common.ship_attributes import ShipAttributeReader
                attr_reader = ShipAttributeReader(ship_reader)
                run_meta.setdefault("files", {})["ship_attributes"] = "ship_attributes.leb"
                self.writer.log("[combat] ship attribute snapshot enabled (once per ship)")
            except Exception as exc:
                self.writer.log(f"[combat] ship attributes disabled: {exc!r}")
        # ship id -> design id: the engine reuses a destroyed ship's id for a new ship, so
        # record the attributes again when the design behind an id changes
        seen_ship_ids: dict[int, int] = {}
        ship_attr_engine: bool | None = None
        name_reader = ship_reader
        if reinforce_waves and name_reader is None:
            try:
                from subtasks.common.ship_kinematics import ShipKinematicsReader
                name_reader = ShipKinematicsReader()
            except Exception as exc:
                self.writer.log(f"[combat] reinforcement name reader unavailable: {exc!r}")
        engagements = []
        for a in arena_rows:
            engagements.append({
                **a,
                "ever_in_combat": False,
                "first_combat_day": None,
                "ended": False,
                "end_day": None,
                "result": None,
                "last_active_sample": None,
                "last_summary": None,
                "pending_events": [],
                "reinforcement_log": [],
            })
        initial_nfleets = max(
            [1] + [len(e.get("attacker_fleet_ids") or []) for e in engagements])

        fid_to_et: dict[int, str] = {}
        known_fids: set[int] = set()
        for a in arena_rows:
            known_fids.update(int(x) for x in (a.get("attacker_fleet_ids") or []))
            known_fids.update(int(x) for x in (a.get("defender_fleet_ids") or []))
        if reinforce_waves:
            fid_to_et = self._initial_fleet_target_map(arena_rows, name_reader)
            for w in reinforce_waves:
                w.update({
                    "trigger_day": start_sample_day + int(w["day"]),
                    "spawned": False,
                    "spawn_issue_day": None,
                    "arrival_day": None,
                    "ordered_day": None,
                    "fleets_by_arena": {},
                    "planned": {},
                })
            self.writer.log("[combat] reinforcement waves: " + "; ".join(
                f"w{w['wave']} day+{w['day']} side={w['side']} fleets={w['fleets']} "
                f"method={w['method']} size={w['size']} comp={w['composition'] or '-'}"
                for w in reinforce_waves))
            run_meta["reinforcements"] = [
                {k: v for k, v in w.items() if k not in ("planned", "fleets_by_arena")}
                for w in reinforce_waves
            ]
            run_meta.setdefault("files", {})["reinforcements"] = "reinforcements.jsonl"
            self.writer.write_json("run.json", run_meta)

        max_days = int(cfg.max_days)
        interval = max(1, int(cfg.sample_interval))
        k = 0
        timing = {"advance_s": 0.0, "sample_s": 0.0, "ship_s": 0.0, "observe_s": 0.0,
                  "ship_attr_s": 0.0, "reinforce_s": 0.0}
        for k in range(0 if cfg.sample_opening else 1, max_days + 1):
            due_waves = []
            if k and reinforce_waves:
                elapsed = s.cur_day - start_sample_day
                for w in reinforce_waves:
                    if not w["spawned"] and elapsed + interval >= int(w["day"]):
                        due_waves.append(w)
                if due_waves:
                    t_reinf = time.perf_counter()
                    for w in due_waves:
                        self._spawn_reinforcement_wave(w, engagements, initial_nfleets)
                    timing["reinforce_s"] += time.perf_counter() - t_reinf
            t0 = time.perf_counter()
            day = self.adv(interval, speed=self.cfg.speed) if k else start_sample_day
            t_adv = time.perf_counter()
            t_obs = time.perf_counter()
            by = s.observe_fleets(all_cids)
            timing["observe_s"] += time.perf_counter() - t_obs
            o0 = by.get(0, {})
            sys_fleets = {}
            by_id_maps = {}
            for ocid in all_cids:
                fl = by.get(ocid, {}).get("fleets") or []
                idx_map = {}
                for x in fl:
                    fid = x.get("fleet_id")
                    if fid is not None:
                        idx_map[int(fid)] = x
                    sys_fleets.setdefault((ocid, x.get("system_id")), []).append(x)
                by_id_maps[ocid] = idx_map
            if due_waves:
                t_reinf = time.perf_counter()
                for w in due_waves:
                    self._order_reinforcement_wave(
                        w, engagements, sys_fleets, fid_to_et, known_fids,
                        name_reader, day)
                timing["reinforce_s"] += time.perf_counter() - t_reinf
            ship_cache = {}
            if ship_reader is not None:
                t_ship = time.perf_counter()
                all_fids = sorted({int(x.get("fleet_id")) for ocid in all_cids
                                   for x in (by.get(ocid, {}).get("fleets") or [])
                                   if x.get("fleet_id") is not None})
                ship_cache = ship_reader.read_many_fleets(all_fids)
                timing["ship_s"] += time.perf_counter() - t_ship
            if attr_reader is not None:
                t_attr = time.perf_counter()
                arena_sys = {int(e["system_id"]) for e in engagements}
                arena_fids = set()
                for ocid in all_cids:
                    for x in (by.get(ocid, {}).get("fleets") or []):
                        fid = x.get("fleet_id")
                        if fid is not None and x.get("system_id") in arena_sys:
                            arena_fids.add(int(fid))
                new_pairs = []
                for fid in sorted(arena_fids):
                    for ship in ship_cache.get(fid, []) or []:
                        sid = int(ship.get("ship_id", -1))
                        did = int(ship.get("design_id", -1))
                        if sid >= 0 and seen_ship_ids.get(sid) != did:
                            seen_ship_ids[sid] = did
                            new_pairs.append((sid, int(fid)))
                if new_pairs:
                    attrs = {}
                    engine_used = False
                    req_ids = [sid for sid, _ in new_pairs]
                    if ship_attr_engine is not False:
                        try:
                            resp = s.ec.ship_attributes(req_ids)
                            if isinstance(resp, dict) and resp.get("ok"):
                                for rec in resp.get("ships") or []:
                                    rid = int(rec.get("ship_id", -1))
                                    if rid >= 0:
                                        attrs[rid] = rec
                                engine_used = True
                                if ship_attr_engine is None:
                                    self.writer.log(
                                        "[combat] ship attributes: Engine API OP_SHIP_ATTRIBUTES")
                                ship_attr_engine = True
                            elif ship_attr_engine is None:
                                self.writer.log(
                                    f"[combat] Engine ship_attributes unavailable "
                                    f"({str(resp)[:160]}); using Python fallback")
                                ship_attr_engine = False
                        except Exception as exc:
                            if ship_attr_engine is None:
                                self.writer.log(
                                    f"[combat] Engine ship_attributes error: {exc!r}; "
                                    "using Python fallback")
                            ship_attr_engine = False
                    if not engine_used:
                        try:
                            attrs = attr_reader.read_many_ships(req_ids)
                        except Exception as exc:
                            attrs = {}
                            self.writer.log(f"[combat] warning: ship attributes failed: {exc!r}")
                    for sid, fid in new_pairs:
                        rec = attrs.get(sid)
                        if rec:
                            rec["day"] = day
                            rec["k"] = k
                            rec["fleet_id"] = fid
                            self.writer.append_jsonl("ship_attributes.jsonl", rec)
                timing["ship_attr_s"] += time.perf_counter() - t_attr
            sample = {"day": day, "k": k, "engagements": []}
            all_ended = True
            for eng in engagements:
                i = eng["arena"]
                cid = eng["defender_country_id"]
                sysid = eng["system_id"]
                acid = int(eng.get("attacker_country_id", 0))
                atk_rows = sys_fleets.get((acid, sysid), [])
                def_rows = sys_fleets.get((cid, sysid), [])
                atk_side = side_view(atk_rows, ships_by_fleet=ship_cache)
                def_side = side_view(def_rows, ships_by_fleet=ship_cache)
                in_combat = bool(atk_side["in_combat"] or def_side["in_combat"])
                events = list(eng.get("pending_events") or [])
                eng["pending_events"] = []
                if in_combat:
                    if not eng["ever_in_combat"]:
                        eng["ever_in_combat"] = True
                        eng["first_combat_day"] = day
                        events.append("combat_started")
                    eng["last_active_sample"] = {"day": day, "k": k,
                                                 "attacker": atk_side, "defender": def_side}
                if eng["ever_in_combat"] and not eng["ended"] and not in_combat:
                    eng["ended"] = True
                    eng["end_day"] = day
                    atk_present = bool(atk_rows)
                    def_present = bool(def_rows)
                    atk_states = tracked_states(by_id_maps[acid], eng["attacker_fleet_ids"], sysid)
                    def_states = tracked_states(by_id_maps[cid], eng["defender_fleet_ids"], sysid)
                    if atk_present and not def_present:
                        outcome, winner, loser_side, loser_states = "attacker_win", 0, "defender", def_states
                    elif def_present and not atk_present:
                        outcome, winner, loser_side, loser_states = "defender_win", cid, "attacker", atk_states
                    elif not atk_present and not def_present:
                        outcome, winner, loser_side, loser_states = "both_left", None, "both", {**atk_states, **def_states}
                    else:
                        outcome, winner, loser_side, loser_states = "stalemate", None, None, {}
                    if loser_states:
                        vals = set(loser_states.values())
                        if any(v == "mia" for v in vals):
                            loser_status = "mia"
                        elif all(v == "gone" for v in vals):
                            loser_status = "destroyed_or_gone"
                        else:
                            loser_status = "left_arena"
                    else:
                        loser_status = "none"
                    eng["result"] = {
                        "outcome": outcome,
                        "winner_country_id": winner,
                        "loser_side": loser_side,
                        "loser_status": loser_status,
                        "end_day": day,
                        "duration_days": day - (eng["first_combat_day"] or day),
                    }
                    events.append("combat_ended:" + outcome)
                phase = "ended" if eng["ended"] else ("fighting" if eng["ever_in_combat"] else "preparing")
                atk_states = tracked_states(by_id_maps[acid], eng["attacker_fleet_ids"], sysid)
                def_states = tracked_states(by_id_maps[cid], eng["defender_fleet_ids"], sysid)
                eng_row = {
                    "arena": i,
                    "system_id": sysid,
                    "defender_country_id": cid,
                    "phase": phase,
                    "in_combat": in_combat,
                    "events": events,
                    "attacker": atk_side,
                    "defender": def_side,
                    "attacker_tracked": atk_states,
                    "defender_tracked": def_states,
                }
                if eng["result"]:
                    eng_row["result"] = eng["result"]
                eng["last_summary"] = {
                    "attacker": atk_side,
                    "defender": def_side,
                    "attacker_tracked": atk_states,
                    "defender_tracked": def_states,
                }
                sample["engagements"].append(eng_row)
                # raw combat stats stream
                for side, rows in (("attacker", atk_rows), ("defender", def_rows)):
                    for row in rows:
                        cs = row.get("combat_stats")
                        if cs:
                            self.writer.append_jsonl("combat_stats.jsonl", {
                                "day": day, "k": k, "arena": i, "country_id": cid,
                                "side": side, "fleet_id": row.get("fleet_id"),
                                "combat_stats": cs,
                            })
                if not eng["ended"]:
                    all_ended = False
            self.writer.append_jsonl("samples.jsonl", sample)
            timing["advance_s"] += t_adv - t0
            timing["sample_s"] += time.perf_counter() - t_adv
            if len(sample["engagements"]) <= 8:
                summary = " | ".join(
                    "A%d %s P%.0f/%.0f S%d/%d IC=%s" % (
                        e["arena"], e["phase"][:4],
                        e["attacker"]["power"], e["defender"]["power"],
                        e["attacker"]["ships"], e["defender"]["ships"],
                        e["in_combat"]) for e in sample["engagements"])
            else:
                ph = {"fighting": 0, "ended": 0, "preparing": 0}
                ap = dp = 0.0
                ic = 0
                for e in sample["engagements"]:
                    ph[e["phase"]] = ph.get(e["phase"], 0) + 1
                    ap += e["attacker"]["power"]
                    dp += e["defender"]["power"]
                    if e["in_combat"]:
                        ic += 1
                summary = (f"arenas={len(sample['engagements'])} fighting={ph['fighting']} "
                           f"ended={ph['ended']} pre={ph['preparing']} in_combat={ic} "
                           f"atk_power={ap:.0f} def_power={dp:.0f}")
            self.writer.log(f"[day {day} k={k}] {summary}")
            if all_ended:
                self.writer.log(f"[combat] all engagements ended at day {day} k={k}")
                break

        # ---- finalize battle records ----
        end_day = s.cur_day
        battles = []
        for eng in engagements:
            if not eng["ended"]:
                eng["ended"] = True
                eng["end_day"] = end_day
                eng["result"] = {
                    "outcome": "timeout",
                    "winner_country_id": None,
                    "loser_side": None,
                    "loser_status": "unresolved",
                    "end_day": end_day,
                    "duration_days": (end_day - eng["first_combat_day"]) if eng["first_combat_day"] else 0,
                }
            last = eng["last_summary"] or {}
            rec = {
                "subtask": "fleet_combat",
                "run_id": self.run_id,
                "arena": eng["arena"],
                "system_id": eng["system_id"],
                "system_owner_id": eng["system_owner_id"],
                "attacker_country_id": eng.get("attacker_country_id", 0),
                "defender_country_id": eng["defender_country_id"],
                "attacker_fleet_ids": eng["attacker_fleet_ids"],
                "defender_fleet_ids": eng["defender_fleet_ids"],
                "start_day": start_sample_day,
                "first_combat_day": eng["first_combat_day"],
                "end_day": eng["end_day"],
                "duration_days": eng["result"]["duration_days"],
                "outcome": eng["result"]["outcome"],
                "winner_country_id": eng["result"]["winner_country_id"],
                "loser_side": eng["result"]["loser_side"],
                "loser_status": eng["result"]["loser_status"],
                "attacker_final": last.get("attacker"),
                "defender_final": last.get("defender"),
                "attacker_tracked": last.get("attacker_tracked"),
                "defender_tracked": last.get("defender_tracked"),
                "reinforcements": eng.get("reinforcement_log") or [],
                "last_active_sample": eng["last_active_sample"],
            }
            battles.append(rec)
            self.writer.append_jsonl("battles.jsonl", rec)
        if reinforce_waves:
            run_meta["reinforcements"] = [
                {k: v for k, v in w.items() if k != "planned"}
                for w in reinforce_waves
            ]
        run_meta.update({
            "end_day": end_day,
            "days_sampled": k,
            "ship_attributes_source": ("engine_api" if ship_attr_engine else
                                       ("python_fallback" if ship_attr_engine is False else None)),
            "outcomes": [
                {"arena": b["arena"], "system_id": b["system_id"],
                 "defender_country_id": b["defender_country_id"],
                 "outcome": b["outcome"], "winner_country_id": b["winner_country_id"],
                 "loser_status": b["loser_status"], "duration_days": b["duration_days"]}
                for b in battles
            ],
        })
        total_s = timing["advance_s"] + timing["sample_s"]
        days_done = end_day - start_sample_day
        run_meta["timing"] = {
            "days_sampled": k,
            "days_advanced": days_done,
            "advance_s": round(timing["advance_s"], 4),
            "sample_s": round(timing["sample_s"], 4),
            "observe_s": round(timing["observe_s"], 4),
            "ship_s": round(timing["ship_s"], 4),
            "ship_attr_s": round(timing["ship_attr_s"], 4),
            "reinforce_s": round(timing["reinforce_s"], 4),
            "total_s": round(total_s, 4),
            "days_per_sec_advance": round(days_done / timing["advance_s"], 3) if timing["advance_s"] > 0 else None,
            "days_per_sec_sampled": round(days_done / total_s, 3) if total_s > 0 else None,
        }
        self.writer.log(f"[timing] days={days_done} advance={timing['advance_s']:.2f}s "
                        f"sample={timing['sample_s']:.2f}s (observe={timing['observe_s']:.2f}s "
                        f"ship={timing['ship_s']:.2f}s attr={timing['ship_attr_s']:.2f}s) "
                        f"days/s_adv={run_meta['timing']['days_per_sec_advance']} "
                        f"days/s_sampled={run_meta['timing']['days_per_sec_sampled']}")
        self.writer.write_json("run.json", run_meta)
        for b in battles:
            self.writer.log(f"[result] arena#{b['arena']} sys={b['system_id']} c{b['defender_country_id']} "
                            f"outcome={b['outcome']} loser={b['loser_side']}:{b['loser_status']} days={b['duration_days']}")

        # ---- render ----
        if cfg.video != "none":
            try:
                from .render import render_run
                rendered = render_run(self.out_dir, fps=cfg.fps, video=cfg.video,
                                      keep_raw=cfg.keep_raw, max_battles=cfg.video_max,
                                      trail_days=cfg.video_trail_days)
                run_meta["video"] = rendered
                self.writer.write_json("run.json", run_meta)
                self.writer.log(f"[combat] rendered: {rendered}")
            except Exception as exc:
                self.writer.log(f"[combat] render failed: {exc!r}")
                self.writer.log(traceback.format_exc())
        self.writer.log(f"[combat] done run_dir={self.out_dir}")


    def _claim_arenas(self, s: GameSession, arena_cids: list[int], n: int) -> dict[int, int]:
        """Give each arena system an owner before the war declaration.

        A fleet sitting in a system it does not own and cannot path home from is flagged
        MIA by CAIInteriorMinister::HandleShipsLostInSpace().  Owning the arena removes
        that failure mode on both sides: the defender stands on friendly soil (fleet
        origin owner == self -> skipped early), and the attacker stands in enemy
        territory while at war (GetTargetSystem()/IsAtWarWith() -> skipped too).

        Order matters: own -> declare war -> spawn.  Owning after spawning would leave
        the non-owning side already flagged, and declaring war after owning keeps the
        ownership change out of the war-onset AI sweep.
        """
        size = self.cfg.arena_starbase_size
        stmts = [
            f"event_target:arena_{i} = {{ create_starbase = {{ owner = "
            f"event_target:{self.flag_prefix}_cty_{arena_cids[i]} size = {size} }} }}"
            for i in range(n)
        ]
        ncmd = self.con_effects(stmts)
        self.adv(1)
        owners: dict[int, int] = {}
        by = s.observe([0])
        for row in ((by.get(0, {}).get("galaxy") or {}).get("systems") or []):
            sid = row.get("system_id")
            if sid is not None:
                owners[int(sid)] = int(row.get("owner_id") or -1)
        part = set(arena_cids)
        owned = sum(1 for o in owners.values() if o in part)
        self.writer.log(f"[combat] arena claim: {n} x {size} in {ncmd} console calls; "
                        f"{owned} systems held by participants")
        return owners


    def _apply_custom_designs_country(self, s: GameSession, cid: int,
                                      specs: list[dict]):
        """Create blank-template designs for one country via the ship designer path."""
        from linux_mcp.game_link import GameLink
        from linux_mcp.modules import actions_ship, util
        link = GameLink()
        try:
            country = actions_ship._country_by_id(link, cid)
            existing_names = set()
            for did in actions_ship._country_design_ids(link, country):
                d = actions_ship._design_obj(link, did)
                if d:
                    nm = link._string(d + 0x50)
                    if nm:
                        existing_names.add(nm)
            created = []
            replace_sizes = set()
            custom_names = set()
            if any(bool(spec.get("replace_existing", True)) for spec in specs):
                try:
                    actions_ship.set_auto_generate_ship_designs(link, cid, False)
                except Exception as exc:
                    self.writer.log(f"[combat] warning: disable autogen for country {cid} "
                                    f"failed: {exc!r}")
            for idx, spec in enumerate(specs):
                ship_size = str(spec.get("ship_size") or "")
                sections = spec.get("sections")
                if not ship_size or sections is None:
                    raise RuntimeError(f"custom design spec missing ship_size/sections: {spec!r}")
                name = str(spec.get("name") or f"Custom_{ship_size}_{cid}_{idx + 1}")
                base_name = name
                n = 2
                while name in existing_names:
                    name = f"{base_name}_{n}"
                    n += 1
                try:
                    res = actions_ship.create_ship_design(
                        link, ship_size, name, slots=spec.get("slots"),
                        core_components=spec.get("core_components"), sections=sections,
                        country_id=cid)
                except Exception as exc:
                    raise RuntimeError(
                        f"custom design '{name}' ({ship_size}) for country {cid} failed: {exc}") from exc
                existing_names.add(name)
                custom_names.add(name)
                created.append({"name": name, "ship_size": ship_size, "result": res})
                if bool(spec.get("replace_existing", True)):
                    replace_sizes.add(ship_size)
            return created, replace_sizes, custom_names
        finally:
            try:
                link.close()
            except Exception:
                pass

    def _prune_custom_designs(self, s: GameSession, cid: int, replace_sizes: set[str],
                              custom_names: set[str]) -> list[int]:
        """Remove other designs of replaced ship sizes so random_existing_design picks ours."""
        if not replace_sizes:
            return []
        s.advance(1)
        from linux_mcp.game_link import GameLink
        from linux_mcp.modules import actions_ship
        link = GameLink()
        deleted = []
        try:
            country = actions_ship._country_by_id(link, cid)
            old = []
            for did in actions_ship._country_design_ids(link, country):
                d = actions_ship._design_obj(link, did)
                if not d:
                    continue
                stage = actions_ship._stage0(link, d)
                sz = actions_ship._size_of(link, stage)
                hull = link._string(sz + 0x20) if sz else ""
                nm = link._string(d + 0x50)
                if hull in replace_sizes and nm not in custom_names:
                    old.append((int(did), nm))
            for did, nm in old:
                try:
                    if actions_ship.remove_design_from_collection(link, did, cid):
                        deleted.append(did)
                    else:
                        self.writer.log(f"[combat] warning: prune design {did} ({nm}) "
                                        f"country {cid} not found")
                except Exception as exc:
                    self.writer.log(f"[combat] warning: prune design {did} ({nm}) "
                                    f"country {cid} failed: {exc!r}")
        finally:
            try:
                link.close()
            except Exception:
                pass
        return deleted

    def _prune_custom_designs_late(self, s: GameSession) -> None:
        """Re-prune just before spawn: AI designers can regenerate designs in the war days."""
        if not self._custom_replace:
            return
        from linux_mcp.game_link import GameLink
        from linux_mcp.modules import actions_ship, util
        link = GameLink()
        try:
            for cid, (sizes, names) in sorted(self._custom_replace.items()):
                country = actions_ship._country_by_id(link, cid)
                old = []
                for did in actions_ship._country_design_ids(link, country):
                    d = actions_ship._design_obj(link, did)
                    if not d:
                        continue
                    stage = actions_ship._stage0(link, d)
                    sz = actions_ship._size_of(link, stage)
                    key = link._string(sz + 0x20) if sz else ""
                    nm = link._string(d + 0x50)
                    if key in sizes and nm not in names:
                        old.append((int(did), nm))
                if not old:
                    continue
                deleted = []
                for did, nm in old:
                    try:
                        ok = actions_ship.remove_design_from_collection(link, did, cid)
                        if ok:
                            deleted.append(did)
                        else:
                            self.writer.log(f"[combat] warning: late prune design {did} "
                                            f"({nm}) country {cid} not found")
                    except Exception as exc:
                        self.writer.log(f"[combat] warning: late prune design {did} "
                                        f"({nm}) country {cid} failed: {exc!r}")
                self.writer.log(f"[combat] custom design late prune country {cid}: "
                                f"deleted={deleted} names={[nm for _d, nm in old]}")
        finally:
            try:
                link.close()
            except Exception:
                pass

    def _apply_random_designs_country(self, s: GameSession, cid: int):
        """Create one random blank-template design per hull for a country."""
        from linux_mcp.game_link import GameLink
        from linux_mcp.modules import actions_ship, util
        hulls = [h.strip().lower() for h in str(self.cfg.random_hulls).split(",") if h.strip()]
        seed = int(self.cfg.random_designs_seed)
        link = GameLink()
        try:
            base = util.base_addr(link)
            if self._random_materials is None:
                self._random_materials = random_plan.collect_materials(link, base, hulls)
            try:
                actions_ship.set_auto_generate_ship_designs(link, cid, False)
            except Exception as exc:
                self.writer.log(f"[combat] warning: disable autogen for country {cid} failed: "
                                f"{exc!r}")
            t0 = time.perf_counter()
            created, replace_sizes, custom_names = random_plan.random_designs_for_country(
                link, cid, hulls, seed, f"DS{seed}", self._random_materials,
                variants=int(getattr(self.cfg, "random_variants", 1) or 1))
            self.writer.log(f"[timing] random designs country {cid}: {len(created)} designs "
                            f"in {time.perf_counter() - t0:.1f}s")
            return created, replace_sizes, custom_names
        finally:
            try:
                link.close()
            except Exception:
                pass

    def _compute_design_powers(self) -> dict:
        from linux_mcp.game_link import GameLink
        from linux_mcp.modules import actions_ship
        powers: dict[int, dict] = {}
        link = GameLink()
        try:
            for cid, specs in sorted(self._random_created_by_cid.items()):
                country = actions_ship._country_by_id(link, cid)
                by_name = {}
                for did in actions_ship._country_design_ids(link, country):
                    d = actions_ship._design_obj(link, did)
                    if not d:
                        continue
                    nm = link._string(d + 0x50)
                    stage = actions_ship._stage0(link, d)
                    sz = actions_ship._size_of(link, stage)
                    hull = link._string(sz + 0x20) if sz else ""
                    by_name[nm] = (int(did), hull)
                for spec in specs:
                    nm = spec["name"]
                    hull = spec["ship_size"]
                    row = by_name.get(nm)
                    if not row:
                        raise RuntimeError(f"random design '{nm}' ({hull}) not visible after creation")
                    did = row[0]
                    pw = actions_ship.design_military_power(link, did)
                    powers.setdefault(int(cid), {}).setdefault(hull, []).append({
                        "name": nm, "design_id": did, "power": round(float(pw), 4),
                    })
        finally:
            try:
                link.close()
            except Exception:
                pass
        return powers

    def _build_dataset_loadouts(self, arena_cids: list[int]) -> None:
        hulls = [h.strip().lower() for h in str(self.cfg.random_hulls).split(",") if h.strip()]
        powers = self._compute_design_powers()
        seed = int(self.cfg.random_designs_seed)
        # rotate the attacker country too (never the same country as the defender)
        all_cids = sorted(set([0] + [int(c) for c in self.cfg.countries]))
        attacker_cids = []
        for i, d in enumerate(arena_cids):
            cands = [c for c in all_cids if c != int(d)]
            attacker_cids.append(cands[i % len(cands)] if cands else 0)
        loadouts = random_plan.generate_arena_loadouts(
            arena_cids, powers, hulls, seed,
            target_capacity=float(self.cfg.dataset_target_capacity),
            target_capacity_min=int(getattr(self.cfg, "dataset_target_capacity_min", 0) or 0),
            target_capacity_max=int(getattr(self.cfg, "dataset_target_capacity_max", 0) or 0),
            capacity_tolerance=float(self.cfg.dataset_capacity_tolerance),
            power_sigma=float(self.cfg.dataset_power_sigma),
            plan_candidates=int(self.cfg.dataset_plan_candidates),
            attacker_cids=attacker_cids)
        summary = random_plan.summarize_loadouts(loadouts)
        self.arena_loadouts = loadouts
        self.dataset_meta = {
            "seed": seed,
            "hulls": hulls,
            "attacker_cids": attacker_cids,
            "target_capacity": int(self.cfg.dataset_target_capacity),
            "capacity_tolerance": float(self.cfg.dataset_capacity_tolerance),
            "power_sigma": float(self.cfg.dataset_power_sigma),
            "plan_candidates": int(self.cfg.dataset_plan_candidates),
            "summary": summary,
            "powers": {str(cid): powers[cid] for cid in sorted(powers)},
        }
        self.writer.log(f"[combat] dataset loadouts: {summary}")

    def _apply_player_battleship_template(self, s: GameSession, designs: dict) -> None:
        """Clone an XL-bow battleship layout into country 0 and make it the only BB design.

        The AI-generated player battleship is usually a Broadside bow with no
        EXTRA_LARGE slot.  We copy an XL-bow design (from any country) into country 0
        using the same engine design command as the ship designer, install the chosen
        X weapon and combat computer, then delete the old player battleship designs so
        `random_existing_design = battleship` deterministically selects this template.
        """
        if self.cfg.battleship_template == "none":
            return
        source = _find_xl_battleship_design(designs)
        if not source:
            self.writer.log("[combat] warning: no XL-bow battleship design found; "
                            "custom player battleship template skipped")
            return
        source_id, sec_idx, slot_name = source
        d0 = _design_rows(s.get_ship_designs())
        names = {str(d.get("name") or "") for d in d0}
        base_name = "XLBattleship"
        new_name = base_name
        n = 2
        while new_name in names:
            new_name = f"{base_name}_{n}"
            n += 1
        computer = BATTLESHIP_COMPUTERS.get(self.cfg.battleship_template)
        if not computer:
            self.writer.log(f"[combat] warning: unknown battleship_template "
                            f"{self.cfg.battleship_template!r}; template skipped")
            return
        try:
            from linux_mcp.game_link import GameLink
            from linux_mcp.modules import actions_ship, util
            link = GameLink()
            try:
                base = util.base_addr(link)
                src = actions_ship._design_obj(link, source_id)
                if not src:
                    raise RuntimeError(f"source battleship design {source_id} not found")
                slots = [{
                    "section_index": sec_idx,
                    "slot_name": slot_name,
                    "component_key": self.cfg.battleship_x_weapon,
                }]
                # Combat-computer components are not always present in the generic component
                # catalog used by _component(); locate a live component pointer from any known
                # design that already uses the requested computer.
                comp_ptr = 0
                for dj in (designs or {}).values():
                    for row in _design_rows(dj):
                        cores = row.get("core_components") or []
                        if not any(c.get("component_key") == computer for c in cores):
                            continue
                        d = actions_ship._design_obj(link, int(row.get("design_id") or 0))
                        if not d:
                            continue
                        stage = actions_ship._stage0(link, d)
                        if not stage:
                            continue
                        _data, core_list = actions_ship._cores(link, stage)
                        for cp in core_list:
                            if cp and link._string(cp + actions_ship.COMP_KEY) == computer:
                                comp_ptr = cp
                                break
                        if comp_ptr:
                            break
                    if comp_ptr:
                        break
                if not comp_ptr:
                    raise RuntimeError(f"no live component pointer for computer {computer}")
                actions_ship._post_design(
                    link, base, src, new_name, slots, [], True, core_ptrs=[comp_ptr])
            finally:
                try:
                    link.close()
                except Exception:
                    pass
        except Exception as exc:
            self.writer.log(f"[combat] warning: player battleship template failed: {exc!r}")
            return
        s.advance(1)
        d0 = _design_rows(s.get_ship_designs())
        new_row = next((d for d in d0 if d.get("name") == new_name
                        and d.get("ship_size") == "battleship"), None)
        if not new_row:
            self.writer.log(f"[combat] warning: player battleship template '{new_name}' "
                            "not visible after creation")
            return
        new_id = int(new_row["design_id"])
        old_ids = [int(d["design_id"]) for d in d0
                   if d.get("ship_size") == "battleship" and int(d["design_id"]) != new_id]
        for did in old_ids:
            try:
                res = s.ec.execute(18, [(0, 0), (0, did)])
                if not isinstance(res, dict) or not res.get("ok"):
                    self.writer.log(f"[combat] warning: delete old battleship design {did}: {res!r}")
            except Exception as exc:
                self.writer.log(f"[combat] warning: delete old battleship design {did} failed: {exc!r}")
        s.advance(1)
        designs["0"] = s.get_ship_designs()
        self.writer.log(
            f"[combat] player battleship template: '{new_name}' id={new_id} "
            f"x={self.cfg.battleship_x_weapon} computer={computer} old_deleted={old_ids}")

    def _combat_modifier_effects(self) -> list[str]:
        cfg = self.cfg
        add = int(getattr(cfg, "setup_naval_cap_add", 1000000) or 0)
        if add <= 0:
            return []
        # gdf_naval_cap = { country_naval_cap_add = 1000 }; multiplier scales it.
        # The engine clamps final naval capacity to NAVAL_CAPACITY_MAX=9999, so any
        # sufficiently large value saturates the cap.
        mult = max(1, (add + 999) // 1000)
        return [f"add_modifier = {{ modifier = gdf_naval_cap multiplier = {mult} days = -1 }}"]

    # Nanite Swarmer needs tr_nanotech_4, Nanite Interdictor tr_nanotech_5
    # (common/ship_sizes/02_event_ships.txt: potential_country has_tradition).
    NANOTECH_TRADITIONS = ("tr_nanotech_1", "tr_nanotech_2", "tr_nanotech_3",
                           "tr_nanotech_4", "tr_nanotech_5")

    # Grand Archive ship categories (common/ship_categories/ship_categories.txt)
    FAUNA_CATEGORIES = ("space_amoeba", "tiyanki", "voidworm", "cutholoid",
                        "crystalline_entity")

    def _grant_traditions(self) -> None:
        """Unlock the tradition-gated hulls (nanite swarm) for the current player country."""
        for tr in self.NANOTECH_TRADITIONS:
            self.con(f"activate_tradition {tr}")

    def _grant_fauna_dna(self) -> None:
        """Grand Archive DNA: fauna ship sizes need has_dna = { ship_category = ... }."""
        for cat in self.FAUNA_CATEGORIES:
            self.con(f"effect give_dna = {{ ship_category = {cat} }}")

    def _grant_combat_modifiers(self, s: GameSession, scope: str) -> None:
        effects = self._combat_modifier_effects()
        if not effects:
            return
        ncmd = self.con_effects(effects)
        self.adv(0)
        self.writer.log(f"[combat] combat modifiers ({scope}): {'; '.join(effects)} "
                        f"({ncmd} console calls)")

    def _grant_combat_modifiers_loaded(self, s: GameSession, countries: list[int]) -> None:
        effects = self._combat_modifier_effects()
        if not effects:
            return
        stmts = []
        for cid in [0] + list(countries):
            inner = " ".join(effects)
            stmts.append(
                f"every_country = {{ limit = {{ has_country_flag = {self.flag_prefix}_{cid} }} "
                f"{inner} }}")
        ncmd = self.con_effects(stmts)
        self.adv(0)
        self.writer.log(f"[combat] combat modifiers re-applied to loaded fixture countries "
                        f"{[0] + list(countries)} ({ncmd} console calls)")

    def _grant_resources(self, s: GameSession, energy: int, alloys: int) -> None:
        """Top up energy/alloys so test-fleet upkeep cannot push a country into deficit.

        The spawned fleets cost far more upkeep than a 2200 economy supports; once a
        stockpile goes negative the country takes economic-deficit modifiers, which
        changes fleet behaviour and pollutes the combat data.  Stockpiles are capped by
        the game, so a large grant simply fills them to the cap.
        """
        amount_e, amount_a = int(energy), int(alloys)
        if amount_e <= 0 and amount_a <= 0:
            return
        self.con(f"effect add_resource = {{ energy = {amount_e} alloys = {amount_a} }}")
        self.adv(0)
        try:
            mk = s.call("get_market")
            st = {str(r.get("key")): r.get("stockpile")
                  for r in (mk.get("resources") or [])}
            self.writer.log(f"[combat] stockpile after grant: energy={st.get('energy')} "
                            f"alloys={st.get('alloys')}")
        except Exception as exc:
            self.writer.log(f"[combat] warning: stockpile read failed: {exc!r}")

    def _setup_state(self) -> dict:
        cfg = self.cfg
        s = self.session
        assert s is not None
        countries_cfg = [int(c) for c in cfg.countries]
        countries = sorted(set(countries_cfg))
        n = int(cfg.num_arenas) if int(cfg.num_arenas) > 0 else len(countries_cfg)
        arena_cids = [countries_cfg[i % len(countries_cfg)] for i in range(n)]
        start_day = s.cur_day
        self.setup_day = start_day

        # ---- designs / tech ----
        designs = {}
        dataset_mode = int(getattr(cfg, "random_designs_seed", -1)) >= 0
        custom_by_cid = {} if dataset_mode else parse_custom_designs(
            getattr(cfg, "custom_designs", ""), countries)
        custom_results = {}
        self._random_created_by_cid = {}
        self.arena_loadouts = []
        self.dataset_meta = {}
        self._random_materials = None
        self._custom_replace = {}
        self.con(f"research_all_technologies {cfg.tech_args}")
        self.adv(cfg.design_days)
        designs["0"] = s.get_ship_designs()
        for cid in countries:
            self.con(f"play {cid}")
            self.adv(2)
            if int(s.hello().get("player_country_id", -1)) != cid:
                raise RuntimeError(f"play {cid} failed")
            self.con(f"research_all_technologies {cfg.tech_args}")
            self.adv(cfg.design_days)
            # one `effect ...` command for all per-country grants: every console call
            # re-validates the trigger database (~0.4 s), so batching the traditions,
            # DNA, flag, resources and naval-cap modifier saves ~10 calls per country
            fx: list[str] = []
            if dataset_mode:
                fx += [f"activate_tradition {tr}" for tr in self.NANOTECH_TRADITIONS]
                fx += [f"give_dna = {{ ship_category = {cat} }}"
                       for cat in self.FAUNA_CATEGORIES]
            fx.append(f"set_country_flag = {self.flag_prefix}_{cid} "
                      f"save_global_event_target_as = {self.flag_prefix}_cty_{cid}")
            amount_e, amount_a = int(cfg.setup_energy), int(cfg.setup_alloys)
            if amount_e > 0 or amount_a > 0:
                fx.append(f"add_resource = {{ energy = {amount_e} alloys = {amount_a} }}")
            fx += self._combat_modifier_effects()
            ncmd = self.con_effects(fx)
            self.writer.log(f"[combat] setup effects country {cid}: {len(fx)} statements "
                            f"in {ncmd} console call(s)")
            self.adv(1)
            if dataset_mode:
                created, replace_sizes, custom_names = self._apply_random_designs_country(s, cid)
                deleted = self._prune_custom_designs(s, cid, replace_sizes, custom_names)
                s.advance(1)
                if replace_sizes:
                    self._custom_replace[int(cid)] = (set(replace_sizes), set(custom_names))
                self._random_created_by_cid[int(cid)] = [
                    {"name": c["name"], "ship_size": c["ship_size"]} for c in created]
                custom_results[str(cid)] = {
                    "created": [{"name": c["name"], "ship_size": c["ship_size"],
                                 "sections": c.get("sections")} for c in created],
                    "deleted": deleted, "template": "blank_random"}
                self.writer.log(f"[combat] random designs country {cid}: "
                                f"created={[c['name'] for c in created]} hulls="
                                f"{[c['ship_size'] for c in created]} deleted={deleted}")
            elif cid in custom_by_cid:
                created, replace_sizes, custom_names = self._apply_custom_designs_country(
                    s, cid, custom_by_cid[cid])
                deleted = self._prune_custom_designs(s, cid, replace_sizes, custom_names)
                s.advance(1)
                if replace_sizes:
                    self._custom_replace[int(cid)] = (set(replace_sizes), set(custom_names))
                custom_results[str(cid)] = {"created": created, "deleted": deleted}
                self.writer.log(f"[combat] custom designs country {cid}: "
                                f"created={[c['name'] for c in created]} deleted={deleted}")
            dj = s.get_ship_designs()
            designs[str(cid)] = dj
        self.con("play 0")
        self.adv(2)
        if int(s.hello().get("player_country_id", -1)) != 0:
            raise RuntimeError("failed to return to player country 0")
        if not dataset_mode:
            self._apply_player_battleship_template(s, designs)
        if dataset_mode:
            self._grant_traditions()
            self._grant_fauna_dna()
            created, replace_sizes, custom_names = self._apply_random_designs_country(s, 0)
            deleted = self._prune_custom_designs(s, 0, replace_sizes, custom_names)
            s.advance(1)
            if replace_sizes:
                self._custom_replace[0] = (set(replace_sizes), set(custom_names))
            self._random_created_by_cid[0] = [
                {"name": c["name"], "ship_size": c["ship_size"]} for c in created]
            custom_results["0"] = {
                "created": [{"name": c["name"], "ship_size": c["ship_size"],
                             "sections": c.get("sections")} for c in created],
                "deleted": deleted, "template": "blank_random"}
            self.writer.log(f"[combat] random designs country 0: "
                            f"created={[c['name'] for c in created]} hulls="
                            f"{[c['ship_size'] for c in created]} deleted={deleted}")
            designs["0"] = s.get_ship_designs()
        elif 0 in custom_by_cid:
            created, replace_sizes, custom_names = self._apply_custom_designs_country(
                s, 0, custom_by_cid[0])
            deleted = self._prune_custom_designs(s, 0, replace_sizes, custom_names)
            s.advance(1)
            if replace_sizes:
                self._custom_replace[0] = (set(replace_sizes), set(custom_names))
            custom_results["0"] = {"created": created, "deleted": deleted}
            self.writer.log(f"[combat] custom designs country 0: "
                            f"created={[c['name'] for c in created]} deleted={deleted}")
            designs["0"] = s.get_ship_designs()
        if custom_results:
            self.writer.write_json("custom_designs.json", custom_results)
        self.con(f"effect set_country_flag = {self.flag_prefix}_0 save_global_event_target_as = {self.flag_prefix}_cty_0")
        self._grant_resources(s, cfg.setup_energy, cfg.setup_alloys)
        self._grant_combat_modifiers(s, "country 0")
        self.adv(1)
        self.writer.write_json("designs.json", designs)
        self.writer.log(f"[combat] designs captured for {list(designs.keys())}")
        if dataset_mode:
            self._build_dataset_loadouts(arena_cids)
            self.writer.write_json("arena_loadouts.json", {
                "dataset": self.dataset_meta, "arenas": self.arena_loadouts})

        # ---- select safe unowned arenas (no fleets/stations/colonies/presence) ----
        arena_stmts = []
        for i in range(n):
            pos = int(cfg.arena_position_base) + i
            arena_stmts.append(
                "ordered_system = { limit = { has_owner = no NOT = { has_presence = yes } "
                "num_planets_in_system > 0 } "
                f"position = {pos} order_by = trigger:num_planets_in_system inverse = yes "
                f"save_global_event_target_as = arena_{i} }}")
        ncmd = self.con_effects(arena_stmts)
        self.writer.log(f"[combat] arena selection: {n} systems in {ncmd} console calls")
        # Save each arena's primary star (a planet-scope object inside the system).
        # set_location copies the target's coordinate; a star system object itself has no
        # in-system origin, which makes the teleported fleet "in system state but missing
        # origin" and it goes MIA on the next daily tick.
        star_stmts = [
            f"event_target:arena_{i} = {{ system_star = {{ save_global_event_target_as = arena_star_{i} }} }}"
            for i in range(n)
        ]
        self.con_effects(star_stmts)

        # ---- own the arenas before the war (own -> war -> spawn) ----
        self._claim_arenas(s, arena_cids, n)

        # ---- war declarations ----
        self.con("communications")
        self.adv(1)
        for attempt in range(5):
            by = s.observe([0])
            o0 = by.get(0, {})
            dipl = (o0.get("diplomacy") or {}).get("known_countries") or []
            at_war = {int(r.get("country_id")) for r in dipl if r.get("at_war")}
            missing = [cid for cid in countries if cid not in at_war]
            if not missing:
                break
            for cid in missing:
                self.con(f"war 0 {cid} wg_humiliation")
            self.adv(2)
        by = s.observe([0])
        dipl = ((by.get(0, {}).get("diplomacy") or {}).get("known_countries") or [])
        at_war = {int(r.get("country_id")) for r in dipl if r.get("at_war")}
        missing = [cid for cid in countries if cid not in at_war]
        if missing:
            raise RuntimeError(f"war declaration failed for countries {missing}")
        self.writer.log(f"[combat] at war with {countries}")
        # Let each AI country's weekly military-minister sweep process the war-onset
        # conflict transition before test fleets exist.  That sweep forces every AI
        # military fleet to return home; one without a valid return path goes MIA.
        self.adv(8)
        self._prune_custom_designs_late(s)

        # ---- spawn attackers / defenders ----
        all_cids = [0] + countries
        before = {}
        by0 = s.observe(all_cids)
        for cid in all_cids:
            before[cid] = {int(f.get("fleet_id")) for f in (by0.get(cid, {}).get("fleets") or [])
                           if f.get("fleet_id") is not None}

        nfleets = max(1, int(getattr(cfg, "fleets_per_arena", 1)))
        comp_counts = (parse_fleet_composition(cfg.fleet_composition, cfg.fleet_capacity)
                       if cfg.fleet_composition else {})
        if comp_counts:
            self.writer.log(
                f"[combat] fleet composition '{cfg.fleet_composition}' capacity={cfg.fleet_capacity} "
                f"-> counts={comp_counts} total_capacity="
                f"{sum(comp_counts[k] * SHIP_CAPACITY[k] for k in comp_counts)}")
        if self.arena_loadouts and nfleets != 1:
            self.writer.log("[combat] warning: fleets_per_arena>1 with arena loadouts multiplies "
                            "each side's roster per fleet")

        defender_radius = cfg.spawn_base_distance if cfg.defender_radius is None else cfg.defender_radius
        angles = (cfg.attacker_angle % 360, (cfg.attacker_angle + cfg.relative_angle) % 360)

        def spawn_expr(arena_i: int, name: str | None, fleet_idx: int = 0,
                       side: int = 0, side_comp: dict | None = None,
                       side_designs: dict | None = None) -> str:
            # Each side has its own polar origin; fleet index adds the configured spread.
            et = f"arena_atk_{arena_i}_{fleet_idx}" if side == 0 else f"arena_def_{arena_i}_{fleet_idx}"
            radius = defender_radius if side else cfg.spawn_base_distance
            distance = int(radius + fleet_idx * cfg.spawn_distance_step)
            cc = comp_counts if side_comp is None else side_comp
            return build_spawn_statement(
                cfg, arena_i, name or "", fleet_idx, nfleets, side,
                angles[side], distance, cc,
                cfg.fleet_method, cfg.fleet_size, cfg.naval_fraction, et,
                design_names=side_designs)

        spawn_stmts = []
        for i in range(n):
            cid = arena_cids[i]
            if self.arena_loadouts:
                ld = self.arena_loadouts[i]
                if int(ld.get("defender_country_id", cid)) != int(cid):
                    raise RuntimeError(
                        f"arena {i} loadout defender {ld.get('defender_country_id')} != "
                        f"arena_cids {cid}")
                a_comp = ld["attacker"]["composition"]
                d_comp = ld["defender"]["composition"]
                a_designs = {h: v["name"] for h, v in (ld["attacker"].get("designs") or {}).items()}
                d_designs = {h: v["name"] for h, v in (ld["defender"].get("designs") or {}).items()}
            else:
                a_comp = d_comp = comp_counts
                a_designs = d_designs = None
            atk_cid = int(ld["attacker"].get("country_id", 0)) if self.arena_loadouts else 0
            for k in range(nfleets):
                aname = f"ATK_{self.run_tag}_{i}" if nfleets == 1 else f"ATK_{self.run_tag}_{i}_{k}"
                dname = f"DEF_{self.run_tag}_{i}" if nfleets == 1 else f"DEF_{self.run_tag}_{i}_{k}"
                astmt = spawn_expr(i, aname, k, 0, a_comp, a_designs)
                if atk_cid != 0:
                    # attacker country is not the player country: run the statement in its
                    # country scope (same mechanism as the defender)
                    astmt = (f"every_country = {{ limit = {{ has_country_flag = "
                             f"{self.flag_prefix}_{atk_cid} }} {astmt} }}")
                spawn_stmts.append(astmt)
                inner = spawn_expr(i, dname, k, 1, d_comp, d_designs)
                spawn_stmts.append(
                    f"every_country = {{ limit = {{ has_country_flag = {self.flag_prefix}_{cid} }} "
                    f"{inner} }}")
        if self.arena_loadouts:
            self.writer.log(
                f"[combat] spawn loadouts: {len(self.arena_loadouts)} arenas, per-side rosters "
                f"from random_plan (target_capacity={cfg.dataset_target_capacity})")
        ncmd = self.con_effects(spawn_stmts)
        self.writer.log(f"[combat] spawn: {len(spawn_stmts)} statements in {ncmd} console calls")

        self.adv(cfg.spawn_days)
        # Auto-move flags are computed during the fleet's first daily update, so issue the
        # attack orders only after spawn_days has advanced at least once.
        order_stmts = []
        for i in range(n):
            # a fleet over the fleet command limit is split by the engine, so order every
            # fleet in the arena system (not just the last_created_fleet event target)
            atk_cid = (int(self.arena_loadouts[i]["attacker"].get("country_id", 0))
                       if self.arena_loadouts else 0)
            def_cid = int(arena_cids[i])
            for ocid, target in ((atk_cid, f"arena_def_{i}_0"), (def_cid, f"arena_atk_{i}_0")):
                order_stmts.append(
                    f"every_country = {{ limit = {{ has_country_flag = {self.flag_prefix}_{ocid} }} "
                    f"every_owned_fleet = {{ limit = {{ solar_system = {{ is_same_value = "
                    f"event_target:arena_{i} }} }} "
                    f"auto_follow_fleet = {{ target = event_target:{target} attack_fleet = yes }} }} }}")
        self.con_effects(order_stmts)
        self.writer.log(f"[combat] attack orders: {len(order_stmts)} auto_follow_fleet statements")
        arena_rows = None
        last_err = ""
        for wait_i in range(4):
            by = s.observe(all_cids)
            o0 = by.get(0, {})
            galaxy_sys = (o0.get("galaxy") or {}).get("systems") or []
            sys_owner = {int(x.get("system_id")): x.get("owner_id") for x in galaxy_sys
                         if x.get("system_id") is not None}

            # the attacker country rotates per arena, so collect new fleets from every country
            attackers_new = []
            for ac in [0] + list(countries):
                for x in (by.get(ac, {}).get("fleets") or []):
                    if int(x.get("fleet_id") or -1) not in before[ac] and _fleet_is_military(x):
                        attackers_new.append((ac, x))
            def_pairs = []
            for cid in countries:
                for x in (by.get(cid, {}).get("fleets") or []):
                    if int(x.get("fleet_id") or -1) not in before[cid] and _fleet_is_military(x):
                        def_pairs.append((cid, x))
            atk_by_sys = {}
            for ac, x in attackers_new:
                atk_by_sys.setdefault(x.get("system_id"), []).append((ac, x))
            def_by_sys = {}
            for cid, x in def_pairs:
                def_by_sys.setdefault(x.get("system_id"), []).append((cid, x))
            if len(atk_by_sys) != n or len(def_by_sys) != n:
                dbg = [(cid, x.get("fleet_id"), x.get("system_id")) for cid, x in def_pairs]
                last_err = (
                    f"arena spawn incomplete: expected {n} systems, got atk={len(atk_by_sys)} "
                    f"({len(attackers_new)} fleets) def={len(def_by_sys)} ({len(def_pairs)} fleets); "
                    f"def_detail={dbg}; "
                    "safe unowned arena count may be insufficient or spawn_days too small")
                if wait_i < 3:
                    self.writer.log(f"[combat] spawn not ready (try {wait_i + 1}): {last_err}; advancing 1 day")
                    self.adv(1)
                    continue
                raise RuntimeError(last_err)
            try:
                rows = []
                for sysid in sorted(atk_by_sys.keys()):
                    # the arena system is owned by its defender country; every new military
                    # fleet in it belongs to either the attacker or the defender
                    owner_c = sys_owner.get(sysid)
                    drows = [t for t in (def_by_sys.get(sysid) or [])
                             if int(t[0]) == int(owner_c)]
                    arows = [t for t in (atk_by_sys.get(sysid) or [])
                             if int(t[0]) != int(owner_c)]
                    if len(arows) < nfleets or len(drows) < nfleets:
                        raise RuntimeError(
                            f"arena sys {sysid}: atk fleets={len(arows)} def fleets={len(drows)}"
                            f" (want at least {nfleets} per side)")
                    if len(arows) > nfleets or len(drows) > nfleets:
                        # the engine splits a fleet that exceeds the fleet command limit
                        # (capacity up to 800 does that); keep every split fleet
                        self.writer.log(
                            f"[combat] arena sys {sysid}: fleet split atk={len(arows)} "
                            f"def={len(drows)} (expected {nfleets} per side)")
                    owner = sys_owner.get(sysid)
                    if owner != int(drows[0][0]):
                        self.writer.log(f"[combat] warning: arena system {sysid} owner={owner} "
                                        f"!= defender c{drows[0][0]}")
                    rows.append({
                        "arena": len(rows),
                        "system_id": int(sysid),
                        "system_owner_id": owner,
                        "defender_country_id": int(drows[0][0]),
                        "attacker_country_id": int(arows[0][0]),
                        "attacker_fleet_ids": [int(x.get("fleet_id")) for _, x in arows],
                        "defender_fleet_ids": [int(x.get("fleet_id")) for _, x in drows],
                    })
                arena_rows = rows
                break
            except RuntimeError as exc:
                last_err = str(exc)
                if wait_i < 3:
                    self.writer.log(f"[combat] spawn mismatch (try {wait_i + 1}): {last_err}; advancing 1 day")
                    self.adv(1)
                    continue
                raise
        if arena_rows is None:
            raise RuntimeError(last_err)
        self.writer.log("[combat] arenas: " + (", ".join(
            f"#{a['arena']} sys={a['system_id']} atk={a['attacker_fleet_ids']} def=c{a['defender_country_id']}:{a['defender_fleet_ids']}"
            for a in arena_rows[:12]) + (f" ... ({len(arena_rows)} total)" if len(arena_rows) > 12 else "")))

        spawn_layout = {
            "layout": ("left_right" if angles == (90, 270) and defender_radius == cfg.spawn_base_distance
                       else "polar"),
            "base_distance": int(cfg.spawn_base_distance),
            "distance_step": int(cfg.spawn_distance_step),
            "defender_radius": defender_radius,
            "attacker_angle_deg": angles[0],
            "defender_angle_deg": angles[1],
            "relative_angle_deg": cfg.relative_angle % 360,
            "side_spread_step_deg": int(cfg.spawn_side_spread_step_deg),
            "direction": "angle",
            "attack_order": "auto_follow_fleet",
        }
        if cfg.post_save:
            # Snapshot exactly at battle start (fleets spawned on their sides, attack orders
            # issued) so the very same fight can be replayed from one save.
            stem = Path(cfg.post_save).name
            res = s.ec.savegame(stem)
            if not isinstance(res, dict) or not res.get("ok"):
                raise RuntimeError(f"post save failed: {res!r}")
            snap = {"save_path": f"save games/{SAVE_FOLDER}/{stem}.sav", "day": s.cur_day,
                    "arenas": arena_rows, "spawn_layout": spawn_layout,
                    "fleet_composition": comp_counts, "countries": countries,
                    "arena_loadouts": self.arena_loadouts,
                    "dataset": self.dataset_meta}
            Path(str(cfg.post_save) + ".json").write_text(
                json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
            self.writer.log(f"[combat] battle-start save: {snap['save_path']} day={s.cur_day}")
        state = {
            "countries": countries,
            "num_arenas": n,
            "start_day": start_day,
            "flag_prefix": self.flag_prefix,
            "combat_modifiers_applied": True,
            "arenas": arena_rows,
            "spawn_layout": spawn_layout,
            "designs": designs,
            "battleship_template": {
                "kind": cfg.battleship_template,
                "x_weapon": cfg.battleship_x_weapon,
                "computer": BATTLESHIP_COMPUTERS.get(cfg.battleship_template),
            },
            "fleet_composition": {
                "spec": cfg.fleet_composition,
                "capacity": int(cfg.fleet_capacity),
                "counts": comp_counts,
                "ship_capacity": SHIP_CAPACITY,
            },
            "arena_loadouts": self.arena_loadouts,
            "dataset": self.dataset_meta,
        }
        if cfg.setup_save:
            prefix = Path(cfg.setup_save)
            stem = prefix.name
            res = s.ec.savegame(stem)
            if not isinstance(res, dict) or not res.get("ok"):
                raise RuntimeError(f"setup save failed: {res!r}")
            fixture = dict(state)
            fixture["setup_day"] = self.setup_day
            fixture["first_sample_day"] = s.cur_day
            fixture["save_path"] = f"save games/{SAVE_FOLDER}/{stem}.sav"
            fixture["config"] = cfg.to_dict()
            meta_path = Path(str(prefix) + ".json")
            meta_path.parent.mkdir(parents=True, exist_ok=True)
            meta_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2), encoding="utf-8")
            self.writer.log(f"[combat] setup saved: {fixture['save_path']} meta={meta_path}")
        return state

    def _load_state(self, prefix: str) -> dict:
        s = self.session
        assert s is not None
        p = Path(prefix)
        meta_path = p if p.suffix == ".json" else Path(str(p) + ".json")
        fixture = json.loads(meta_path.read_text(encoding="utf-8"))
        if fixture.get("flag_prefix"):
            self.flag_prefix = str(fixture["flag_prefix"])
        else:
            old_run_id = (fixture.get("config") or {}).get("run_id")
            if old_run_id:
                # Country flags survive in the save; reuse the setup run's flag prefix so
                # ``every_country = { limit = { has_country_flag = ... } }`` still matches.
                self.flag_prefix = f"stc_{safe_tag(old_run_id, 20)}"
        res = s.ec.loadsave(fixture["save_path"], wait_ms=30000)
        if not isinstance(res, dict) or not res.get("loaded"):
            raise RuntimeError(f"setup load failed: {res!r}")
        s.cur_day = int(res.get("day", fixture.get("first_sample_day", s.cur_day)))
        self.setup_day = fixture.get("setup_day", fixture.get("start_day"))
        try:
            from linux_mcp.game_link import GameLink
            GameLink().raw("blockexts .dds,.mesh,.anim,.asset,.ogg,.bank")
        except Exception as exc:
            self.writer.log(f"[combat] re-block assets warning: {exc!r}")
        self.writer.log(f"[combat] setup loaded: {fixture['save_path']} day={s.cur_day} meta={meta_path}")
        return fixture


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m subtasks combat",
                                     description="Fleet combat training-data subtask.")
    add_arguments(parser)
    args = parser.parse_args(argv)
    cfg = from_args(args)
    return CombatSubtaskRunner(cfg).run()


if __name__ == "__main__":
    raise SystemExit(main())
