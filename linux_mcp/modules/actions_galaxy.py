"""Galaxy / fleet / megastructure actions ported from ref mcp-452 (Linux 4.5.2)."""
from __future__ import annotations

import struct

from .. import engine
from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import galaxy, util

MEGA_TYPES_DB = 0x572F108
MEGA_TYPE_KEY = 0x20
MEGA_TYPE_BUILD_TYPE = 0x20C0
MEGA_TYPE_PLACEMENT_RULES = 0x1FC8
MEGA_UPGRADE_TO = 0x90
MEGA_UPGRADE_PROGRESS = 0x98
MEGA_UPGRADE_HALTED = 0xA0
MEGA_UPGRADE_ARRAY = 0x4D0
MEGA_UPGRADE_COUNT = 0x4DC
MEGA_TYPE_ECON_SCOPE = 0x218
COUNTRY_ECON_SCOPE = 0x3150
NDEFINES_CITADEL_RADIUS = 0x5773BE8
VT_CELESTIAL = 0x521F5B0
VT_FLEETPATH = 0x526E410
VT_FLEETPATH_NODES = 0x51DF368

FN_FLEET_GET_COORD = 0x2946440
FN_FLEETPATH_CREATE = 0x29885F0
FN_FLEETPATH_DAYS = 0x2988830
FN_CALC_FTL_POINT = 0x260D010
FN_MEGA_UPGRADABLE = 0x2A4F530
FN_MEGA_IN_MENU = 0x2A51910
FN_MEGA_BUILDABLE = 0x2A4E650
FN_PLACEMENT_POSSIBLE = 0x1E4EAB0
FN_COUNTRY_INTEL = 0x2376570
FN_HAS_SURVEYED = 0x237AC70
FN_AUTO_SURVEYED = 0x237AE60
FN_HABITABILITY = 0x26A8690
FN_CAN_COLONIZE = 0x2A68860

_PLANET_CACHE = {}
_OWNER_CACHE = {}


def _planets_by_system(link, base):
    key = (base, util.u64(link, base + util.PLANET_DB))
    db = key[1]
    if key in _PLANET_CACHE:
        return _PLANET_CACHE[key]
    out = {}
    if db > 0x10000:
        arr = util.u64(link, db + 0x18)
        cap = util.u32(link, db + 0x20)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cap <= 65536:
            raw = link.read_bytes(arr, cap * 16)
            for i in range(cap):
                if len(raw) < i * 16 + 16:
                    break
                p = int.from_bytes(raw[i * 16 + 8:i * 16 + 16], "little")
                if p < 0x10000:
                    continue
                try:
                    head = link.read_bytes(p + 0x18, 0x140)
                except ObsError:
                    continue
                if len(head) < 0x140:
                    continue
                pid = int.from_bytes(head[0x00:0x04], "little") & 0xFFFFFF
                if pid == 0xFFFFFF:
                    continue
                sid = int.from_bytes(head[0x38:0x3C], "little") & 0xFFFFFF
                if sid == 0xFFFFFF:
                    continue
                out.setdefault(sid, []).append((pid, p))
    _PLANET_CACHE.clear()
    _PLANET_CACHE[key] = out
    return out


def _planet_ids(link, base):
    return _planets_by_system(link, base)


def _system_owner_map(link, base):
    key = (base, util.u64(link, base + util.SYSTEM_DB))
    if key in _OWNER_CACHE:
        return _OWNER_CACHE[key]
    systems = galaxy._systems(link)
    owners = {sid: owner for sid, (_obj, owner) in systems.items()}
    _OWNER_CACHE.clear()
    _OWNER_CACHE[key] = owners
    return owners


def _system_obj(link, base, sid):
    p, _raw = util.ref_lookup(link, "system", sid)
    return p


def _system_name(link, p):
    return util.persistent_name(link, p + 0x438)


def _owned_fleet_ids(link):
    from . import fleets
    return {f["fleet_id"] for f in fleets.read_fleets(link)["fleets"]}


def _check_fleet_owned(link, fleet_id):
    if fleet_id not in _owned_fleet_ids(link):
        raise ObsError(f"fleet {fleet_id} is not one of the player's fleets")


def _survey_valid(link, fleet_id, system_id, planet_id=None):
    with engine.EngineCommand(link, "survey_planet_order") as cmd:
        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
        if planet_id is None:
            cmd.set_bytes("deposit_holder",
                          (3).to_bytes(4, "little") + (0xFFFFFFFF).to_bytes(4, "little"))
            cmd.set("galactic_object", util.ref_value(link, "system", system_id))
        else:
            cmd.set_bytes("deposit_holder",
                          (0).to_bytes(4, "little")
                          + util.ref_value(link, "planet", planet_id).to_bytes(4, "little"))
            cmd.set("galactic_object", 0xFFFFFFFF)
        cmd.set_bytes("queue", b"\x00")
        cmd.set_bytes("queue_to_front", b"\x00")
        ok, why = cmd.valid_reason()
        return ok, util.render_markup(why)


def _outpost_valid(link, fleet_id, system_id):
    with engine.EngineCommand(link, "build_orbital_station_order") as cmd:
        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
        cmd.set("galactic_object", util.ref_value(link, "system", system_id))
        cmd.set_bytes("class_", bytes([10]))
        cmd.set_bytes("queue", b"\x00")
        cmd.set_bytes("queue_to_front", b"\x00")
        ok, why = cmd.valid_reason()
        return ok, util.render_markup(why)


def _planet_surveyed(link, country, sys_obj, planet_obj):
    try:
        if link.invoke(FN_AUTO_SURVEYED, country, sys_obj) & 0xFF:
            return True
    except ObsError:
        pass
    try:
        return bool(link.invoke(FN_HAS_SURVEYED, country, planet_obj + 0x20) & 0xFF)
    except ObsError:
        return False


def _system_surveyed(link, country, base, sid, sys_obj):
    planets = _planets_by_system(link, base).get(sid, [])
    if not planets:
        return True
    for _pid, p in planets:
        if not _planet_surveyed(link, country, sys_obj, p):
            return False
    return True


def _intel(link, country, sys_obj):
    try:
        lv = link.invoke(FN_COUNTRY_INTEL, country, sys_obj) & 0xFF
        return min(lv, 4)
    except ObsError:
        return 0


def _capital_system(link, country, base):
    cid = util.u32(link, country + 0x1520)
    if cid == 0xFFFFFFFF:
        return None
    for sid, planets in _planets_by_system(link, base).items():
        for pid, p in planets:
            if (util.u32(link, p + 0xE0) & 0xFFFFFF) == (cid & 0xFFFFFF):
                return sid
    return None


def _jumps(link, systems, start):
    from collections import deque
    dist = {start: 0}
    q = deque([start])
    while q:
        sid = q.popleft()
        if sid not in systems:
            continue
        obj = systems[sid][0]
        for to in galaxy._cells(link, obj):
            if to in systems and to not in dist:
                dist[to] = dist[sid] + 1
                q.append(to)
    return dist


def _basis_type_name(bt):
    return {0: "planet", 1: "inside_gravity_well", 2: "outside_gravity_well"}.get(bt, "unknown")


def _mega_types(link, base):
    db = util.u64(link, base + MEGA_TYPES_DB)
    if db < 0x10000:
        return []
    arr = util.u64(link, db + 0x50)
    n = util.u32(link, db + 0x5C)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 4096:
        return []
    out = []
    for i in range(n):
        p = util.u64(link, arr + i * 8)
        if p > 0x10000:
            out.append(p)
    return out


def _mega_type_key(link, t):
    return link._string(t + MEGA_TYPE_KEY)


def _mega_type_by_key(link, base, key):
    for t in _mega_types(link, base):
        if _mega_type_key(link, t) == key:
            return t
    return 0


def _mega_upgrades(link, base, country, mega):
    out = []
    for t in _mega_types(link, base):
        try:
            if link.invoke(FN_MEGA_UPGRADABLE, t, country, mega) & 0xFF:
                out.append(t)
        except ObsError:
            continue
    return out


def _open_space_point(link, base, sys_obj, toward_obj, build_type):
    out = link.alloc(0x40)
    util.write_mem(link, out, b"\0" * 0x40)
    try:
        link.invoke(FN_CALC_FTL_POINT, out, sys_obj, toward_obj + 0x408)
    except ObsError:
        return None
    try:
        x = int.from_bytes(link.read_bytes(out + 8, 8), "little", signed=True)
        y = int.from_bytes(link.read_bytes(out + 0x10, 8), "little", signed=True)
    except ObsError:
        return None
    if build_type == 1:
        try:
            pct = util.i64(link, base + NDEFINES_CITADEL_RADIUS)
        except ObsError:
            pct = 0
        if pct <= 0:
            return None
        x = x * pct // 100000
        y = y * pct // 100000
    return x, y


def collect_data(link, fleet_id, project_id=None, system_id=None, queue=False):
    _check_fleet_owned(link, fleet_id)
    if project_id is None and system_id is None:
        raise ObsError("Give project_id, or system_id of a system with a located special project")
    if project_id is None:
        p, _r = util.ref_lookup(link, "system", system_id)
        if not p:
            raise ObsError(f"unknown system id: {system_id}")
    with engine.EngineCommand(link, "collect_data_fleet_order_command") as cmd:
        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
        if project_id is not None:
            cmd.set("galactic_object", 0xFFFFFFFF)
            cmd.set("id", int(project_id))
        else:
            cmd.set("galactic_object", util.ref_value(link, "system", system_id))
            cmd.set("id", 0)
        cmd.set_bytes("queue", b"\x01" if queue else b"\x00")
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or
                           "The game refused: no special project there that this fleet can research")
        cmd.post()
    out = {"success": True, "fleet_id": fleet_id, "queued": bool(queue),
           "message": "Research order posted"}
    if project_id is not None:
        out["project_id"] = project_id
    else:
        out["system_id"] = system_id
    return out


def excavate_site(link, fleet_id, site_id, queue=False):
    _check_fleet_owned(link, fleet_id)
    site, raw = util.ref_lookup(link, "site", site_id)
    if not site:
        raise ObsError(f"unknown archaeological site id: {site_id}")
    with engine.EngineCommand(link, "excavate_archaeological_site_fleet_order_command") as cmd:
        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
        cmd.set("archaeological_site", raw)
        cmd.set_bytes("queue", b"\x01" if queue else b"\x00")
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or
                           "The game refused the excavation: the site has no chapters left, "
                           "or its potential trigger rejects this fleet")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "site_id": site_id, "queued": bool(queue),
            "message": "Excavation order posted"}


def explore_bypass(link, fleet_id, bypass_id, queue=False):
    _check_fleet_owned(link, fleet_id)
    b, raw = util.ref_lookup(link, "bypass", bypass_id)
    if not b:
        raise ObsError(f"unknown bypass id: {bypass_id}")
    with engine.EngineCommand(link, "explore_bypass_command") as cmd:
        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
        cmd.set("bypass", raw)
        cmd.set_bytes("queue", b"\x01" if queue else b"\x00")
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "The game refused the exploration")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "bypass_id": bypass_id,
            "queued": bool(queue), "message": "Bypass exploration order posted"}


def use_bypass(link, fleet_id, bypass_id, to_system_id, queue=False):
    _check_fleet_owned(link, fleet_id)
    b, raw_b = util.ref_lookup(link, "bypass", bypass_id)
    if not b:
        raise ObsError(f"unknown bypass id: {bypass_id}")
    sys_obj, raw_sys = util.ref_lookup(link, "system", to_system_id)
    if not sys_obj:
        raise ObsError(f"unknown system id: {to_system_id}")
    there = galaxy._ids_ref(link, sys_obj + 0x5B0)
    links = list(galaxy._ids_ref(link, b + 0x40))
    linked = util.u32(link, b + 0x18)
    if linked != 0xFFFFFFFF:
        links.append(linked & 0xFFFFFF)
    dest_low = None
    for l in links:
        if (l & 0xFFFFFF) in there:
            dest_low = l & 0xFFFFFF
            break
    if dest_low is None:
        raise ObsError("This bypass does not lead to that system (see leads_to in stellaris_get_system)")
    dest_obj, raw_dest = util.ref_lookup(link, "bypass", dest_low)
    if not dest_obj:
        raise ObsError("This bypass does not lead to that system")
    with engine.EngineCommand(link, "use_bypass_command") as cmd:
        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
        cmd.set("bypass", raw_b)
        cmd.set("destination", raw_dest)
        cmd.set_bytes("queue", b"\x01" if queue else b"\x00")
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "The game refused the jump")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "bypass_id": bypass_id,
            "destination_bypass_id": dest_low, "to_system_id": to_system_id,
            "to_system": _system_name(link, sys_obj), "queued": bool(queue),
            "message": "Bypass jump order posted (the fleet flies to the bypass first)"}


def find_path(link, fleet_id, to_system_id):
    from . import fleets
    _check_fleet_owned(link, fleet_id)
    fobj, _raw = util.ref_lookup(link, "fleet", fleet_id)
    if not fobj:
        raise ObsError(f"unknown fleet id: {fleet_id}")
    sys_obj, _rs = util.ref_lookup(link, "system", to_system_id)
    if not sys_obj:
        raise ObsError(f"unknown system id: {to_system_id}")
    base = util.base_addr(link)
    path = link.alloc(0x40)
    util.write_mem(link, path, b"\0" * 0x40)
    link._write(path, (base + VT_FLEETPATH + 0x10).to_bytes(8, "little"))
    link._write(path + 8, (base + VT_FLEETPATH_NODES + 0x10).to_bytes(8, "little"))
    try:
        coord = link.invoke(FN_FLEET_GET_COORD, fobj)
    except ObsError:
        raise ObsError("Could not read the fleet's position")
    from_id = util.u32(link, coord + 0x20) & 0xFFFFFF
    to_coord = link.alloc(0x40)
    util.write_mem(link, to_coord, b"\0" * 0x40)
    link._write(to_coord, (base + VT_CELESTIAL + 0x10).to_bytes(8, "little"))
    link._write(to_coord + 0x20, int(to_system_id).to_bytes(4, "little"))
    try:
        link.invoke(FN_FLEETPATH_CREATE, path, coord, to_coord, fobj)
    except ObsError:
        raise ObsError("The engine path finder raised")
    nodes = util.u64(link, path + 0x10)
    n = util.i32(link, path + 0x1C)
    if n > 0 and 0x10000 < nodes < 0x7FFFFFFFFFFF:
        raw_nodes = link.read_bytes(nodes, n * 0x30)
        node_system = []
        node_jump = []
        node_bypass = []
        for i in range(n):
            nb = raw_nodes[i * 0x30:(i + 1) * 0x30]
            if len(nb) < 0x30:
                node_system.append(0xFFFFFFFF)
                node_jump.append(0)
                node_bypass.append(0xFFFFFFFF)
                continue
            node_system.append(int.from_bytes(nb[0x20:0x24], "little") & 0xFFFFFF)
            node_jump.append(int.from_bytes(nb[0x28:0x2C], "little"))
            node_bypass.append(int.from_bytes(nb[0x2C:0x30], "little"))
        per = link.alloc(max(1, n) * 8)
        util.write_mem(link, per, b"\0" * (max(1, n) * 8))
        try:
            total = link.invoke(FN_FLEETPATH_DAYS, path, fobj, per)
            if total >= (1 << 63):
                total -= 1 << 64
            timed = True
            pb = link.read_bytes(per, n * 8)
            per_node = [int.from_bytes(pb[i * 8:i * 8 + 8], "little", signed=True)
                        for i in range(n)]
        except ObsError:
            timed = False
            total = 0
            per_node = [0] * n
    else:
        n = 0
        node_system = node_jump = node_bypass = []
        per_node = []
        total = 0
        timed = False
    if n == 0:
        return {"fleet_id": fleet_id, "from_system_id": from_id, "to_system_id": to_system_id,
                "reachable": False,
                "note": "The game finds no route for this fleet (no hyperlane connection it may use, "
                        "or it cannot move)"}
    owners = _system_owner_map(link, base)

    def days(v):
        return round(v / 100000.0 * 10.0) / 10.0

    sys_rows = []

    def add_system(sid, arrival, via=None, bypass_id=0xFFFFFFFF):
        obj = _system_obj(link, base, sid)
        owner = owners.get(sid)
        known = owner is not None and (owner == util.country_id(link) or
                                       (obj and _intel(link, util.country_ptr(link), obj) >= 1))
        row = {"id": sid, "name": _system_name(link, obj) if obj else "",
               "owner_id": owner if known else None, "arrival_days": arrival}
        if via:
            row["via"] = via
        if bypass_id != 0xFFFFFFFF:
            bobj, _rb = util.ref_lookup(link, "bypass", bypass_id)
            if bobj:
                tptr = util.u64(link, bobj + 0x50)
                key = link._string(tptr + 0x28) if tptr > 0x10000 else ""
                if not key and tptr > 0x10000:
                    key = link._string(tptr + 0x20)
                if key:
                    bj = {"key": key}
                    nm = util.loc().get(key)
                    if nm and nm != key:
                        bj["name"] = nm
                    row["bypass"] = bj
        sys_rows.append(row)

    add_system(from_id, 0.0)
    for i in range(n):
        sid = node_system[i]
        if sid == 0xFFFFFFFF or sid == sys_rows[-1]["id"]:
            continue
        arrival = None
        if timed:
            arrival = days(per_node[i + 1] if i + 1 < n else total)
        jm = node_jump[i]
        via = "hyperlane" if jm == 0 else "bypass" if jm == 1 else "unknown"
        add_system(sid, arrival, via, node_bypass[i] if jm == 1 else 0xFFFFFFFF)
    out = {"fleet_id": fleet_id, "from_system_id": from_id, "to_system_id": to_system_id,
           "reachable": True, "jumps": len(sys_rows) - 1, "systems": sys_rows,
           "estimated_days": days(total) if timed else None}
    return out


def find_systems(link, purpose, from_system_id=None, limit=10, fleet_id=None,
                 species_id=None, resource=""):
    base = util.base_addr(link)
    country = util.country_ptr(link)
    own_id = util.country_id(link)
    systems = galaxy._systems(link)
    if from_system_id is None:
        from_system_id = _capital_system(link, country, base)
        if from_system_id is None:
            raise ObsError("Could not determine the capital system")
    if from_system_id not in systems:
        raise ObsError(f"unknown system id: {from_system_id}")
    limit = max(1, min(int(limit), 50))
    dist = _jumps(link, systems, from_system_id)
    order = sorted(dist.items(), key=lambda kv: (kv[1], kv[0]))
    own_systems = {sid for sid, (_o, own) in systems.items()
                   if own is not None and (own & 0xFFFFFF) == own_id}

    def sys_name(sid):
        return _system_name(link, systems[sid][0])

    def owner_known(sid):
        owner = systems[sid][1]
        if owner is None:
            return None
        known = (owner & 0xFFFFFF) == own_id or _intel(link, country, systems[sid][0]) >= 1
        return owner if known else None

    def base_row(sid, d):
        return {"id": sid, "name": sys_name(sid), "jumps": d,
                "intel": _intel(link, country, systems[sid][0]),
                "owner_id": owner_known(sid)}

    if purpose == "unsurveyed":
        if fleet_id is None:
            from . import fleets
            fl = fleets.read_fleets(link)["fleets"]
            for f in fl:
                if f["ship_class"] == "shipclass_science_ship":
                    fleet_id = f["fleet_id"]
                    break
        out = []
        skipped = {}
        for sid, d in order:
            if len(out) >= limit:
                break
            obj = systems[sid][0]
            if _system_surveyed(link, country, base, sid, obj):
                continue
            if fleet_id is not None:
                ok, why = _survey_valid(link, fleet_id, sid)
                if not ok:
                    key_reason = why or "rejected by the game"
                    skipped[key_reason] = skipped.get(key_reason, 0) + 1
                    continue
            out.append(base_row(sid, d))
        res = {"purpose": purpose, "from_system_id": from_system_id, "systems": out,
               "checked_with_fleet_id": fleet_id}
        if skipped:
            res["not_surveyable"] = skipped
        return res

    if purpose == "outpost":
        if fleet_id is None:
            from . import fleets
            fl = fleets.read_fleets(link)["fleets"]
            for f in fl:
                if f["ship_class"] == "shipclass_constructor":
                    fleet_id = f["fleet_id"]
                    break
        out = []
        for sid, d in order:
            if len(out) >= limit:
                break
            obj = systems[sid][0]
            owner = systems[sid][1]
            if owner is not None:
                continue
            borders = any(l in own_systems for l in galaxy._cells(link, obj))
            row = base_row(sid, d)
            row["surveyed"] = _system_surveyed(link, country, base, sid, obj)
            row["borders_own_space"] = borders
            if fleet_id is not None:
                ok, why = _outpost_valid(link, fleet_id, sid)
                row["can_build"] = ok
                if not ok:
                    row["reason"] = why
            out.append(row)
        return {"purpose": purpose, "from_system_id": from_system_id, "systems": out,
                "checked_with_fleet_id": fleet_id}

    if purpose == "deposit":
        want = (resource or "").lower()
        out = []
        planets = _planets_by_system(link, base)
        ddb = util.u64(link, base + 0x5733A70)
        darr = util.u64(link, ddb + 0x18) if ddb > 0x10000 else 0
        dcap = util.u32(link, ddb + 0x20) if ddb > 0x10000 else 0
        for sid, d in order:
            if len(out) >= limit:
                break
            obj = systems[sid][0]
            found = []
            for pid, p in planets.get(sid, []):
                if not _planet_surveyed(link, country, obj, p):
                    continue
                data = util.u64(link, p + 0x60)
                cnt = util.u32(link, p + 0x6C)
                if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < cnt < 64:
                    continue
                for j in range(cnt):
                    did = util.u32(link, data + j * 4) & 0xFFFFFF
                    dep = 0
                    if 0x10000 < darr < 0x7FFFFFFFFFFF and did < dcap:
                        dep = util.u64(link, darr + did * 16 + 8)
                    if dep < 0x10000:
                        continue
                    t = util.u64(link, dep + 0x18)
                    key = link._string(t + 0x20) if t > 0x10000 else ""
                    if not key or (want and want not in key.lower()):
                        continue
                    found.append({"planet_id": pid, "key": key,
                                  "name": util.loc().get(key)})
            if not found:
                continue
            row = base_row(sid, d)
            row["deposits"] = found
            out.append(row)
        return {"purpose": purpose, "from_system_id": from_system_id, "systems": out}

    if purpose == "colonizable":
        if species_id is None:
            raw_sp = util.u32(link, country + 0x153C)
            sp, raw_id = util.ref_lookup(link, "species", raw_sp & 0xFFFFFF)
            species_id = raw_sp & 0xFFFFFF
        else:
            sp, raw_id = util.species_raw(link, species_id)
        if not sp:
            raise ObsError(f"unknown species id: {species_id}")
        planets = _planets_by_system(link, base)
        cands = []
        for sid, d in order:
            obj = systems[sid][0]
            if _intel(link, country, obj) < 2:
                continue
            sys_owner = systems[sid][1]
            if sys_owner is not None and (sys_owner & 0xFFFFFF) != own_id:
                continue
            for pid, p in planets.get(sid, []):
                if (util.u32(link, p + 0xD0) & 0xFFFFFF) != 0xFFFFFF:
                    continue
                if (util.u32(link, p + 0xE0) & 0xFFFFFF) != 0xFFFFFF:
                    continue
                if not _planet_surveyed(link, country, obj, p):
                    continue
                try:
                    hab_raw = link.invoke(FN_HABITABILITY, sp, p + 0x20, country, 0)
                    if hab_raw >= (1 << 63):
                        hab_raw -= 1 << 64
                    hab = hab_raw / 100000.0
                except ObsError:
                    continue
                if hab <= 0:
                    continue
                cptr = util.u64(link, p + 0x148)
                ckey = link._string(cptr + 0x28) if cptr > 0x10000 else ""
                pname = util.persistent_name(link, p + 0xF0)
                reason = util.make_cstring(link)
                try:
                    can = bool(link.invoke(FN_CAN_COLONIZE, p, country, reason) & 0xFF)
                except ObsError:
                    can = False
                why = util.render_markup(util.read_cstring(link, reason))
                row = {"planet_id": pid, "planet": pname, "class": ckey,
                       "class_name": util.loc().get(ckey), "size": util.i32(link, p + 0x150),
                       "habitability_percent": round(hab * 1000.0) / 10.0,
                       "system_id": sid, "system": sys_name(sid), "jumps": d,
                       "system_owned": sys_owner is not None and (sys_owner & 0xFFFFFF) == own_id,
                       "can_colonize": can}
                if not can and why:
                    row["reason"] = why
                cands.append((hab, d, row))
        cands.sort(key=lambda c: (-c[0], c[1]))
        return {"purpose": purpose, "from_system_id": from_system_id, "species_id": species_id,
                "planets": [c[2] for c in cands[:limit]],
                "note": "Habitability for the species with the player's modifiers; systems owned "
                        "by other empires are left out. can_colonize is the game's CPlanet::CanColonize "
                        "for the player now (reason when not); colonizing also needs a colony ship."}
    raise ObsError("purpose must be one of: unsurveyed, outpost, deposit, colonizable")


def upgrade_megastructure(link, megastructure_id, type_key=""):
    base = util.base_addr(link)
    country = util.country_ptr(link)
    cid = util.country_id(link)
    mega, _rm = util.ref_lookup(link, "megastructure", megastructure_id)
    if not mega or (util.u32(link, mega + 8) & 0xFFFFFF) != (int(megastructure_id) & 0xFFFFFF):
        raise ObsError(f"unknown megastructure id: {megastructure_id}")
    if (util.u32(link, mega + 0x1B8) & 0xFFFFFF) != cid:
        raise ObsError(f"megastructure {megastructure_id} is not one of the player's")
    ups = _mega_upgrades(link, base, country, mega)
    if not type_key:
        if len(ups) != 1:
            raise ObsError("This megastructure offers no upgrade" if not ups else
                           "Several upgrades are offered: pass type (stellaris_get_megastructure)")
        tptr = ups[0]
    else:
        tptr = next((t for t in ups if _mega_type_key(link, t) == type_key), 0)
        if not tptr:
            raise ObsError("Not an upgrade this megastructure offers: " + type_key)
    key = _mega_type_key(link, tptr)
    try:
        cost = util.mega_cost(link, tptr, country, mega + MEGA_TYPE_ECON_SCOPE)
    except ObsError:
        cost = {}
    with engine.EngineCommand(link, "upgrade_megastructure_command") as cmd:
        cmd.set("paying_country", cid)
        cmd.set("object", _rm)
        cmd.set("type", tptr)
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "The game refused the upgrade")
        cmd.post()
    return {"success": True, "megastructure_id": megastructure_id, "upgrade_to": key,
            "upgrade_name": util.loc().get(key), "cost": cost,
            "message": "Upgrade started; stellaris_get_megastructure shows its progress"}


def get_buildable_megastructures(link, fleet_id, system_id=None):
    base = util.base_addr(link)
    country = util.country_ptr(link)
    cid = util.country_id(link)
    _check_fleet_owned(link, fleet_id)
    fobj, _rf = util.ref_lookup(link, "fleet", fleet_id)
    if not fobj:
        raise ObsError(f"unknown fleet id: {fleet_id}")
    systems = galaxy._systems(link)
    if system_id is not None and system_id not in systems:
        raise ObsError(f"unknown system id: {system_id}")
    sys_obj = systems[system_id][0] if system_id is not None else 0
    planets = _planets_by_system(link, base) if system_id is not None else {}
    out_list = []
    for t in _mega_types(link, base):
        try:
            if not (link.invoke(FN_MEGA_IN_MENU, t, country, fobj) & 0xFF):
                continue
            if not (link.invoke(FN_MEGA_BUILDABLE, t, country, fobj) & 0xFF):
                continue
        except ObsError:
            continue
        key = _mega_type_key(link, t)
        bt = util.i32(link, t + MEGA_TYPE_BUILD_TYPE)
        try:
            cost = util.mega_cost_for_build(link, t, country)
        except ObsError:
            cost = {}
        row = {"type": key, "name": util.loc().get(key), "placement": _basis_type_name(bt),
               "cost": cost}
        if system_id is not None:
            sites = []
            refused = {}
            any_place = False
            if bt == 0:
                for pid, p in planets.get(system_id, []):
                    try:
                        okp = link.invoke(FN_PLACEMENT_POSSIBLE, t + MEGA_TYPE_PLACEMENT_RULES,
                                          p, country, 0) & 0xFF
                    except ObsError:
                        okp = 0
                    if not okp:
                        continue
                    any_place = True
                    with engine.EngineCommand(link, "build_megastructure_command") as cmd:
                        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
                        cmd.set("type", t)
                        cmd.set("planet", util.ref_value(link, "planet", pid))
                        cmd.set("queue", 2)
                        ok, why = cmd.valid_reason()
                    if ok:
                        sites.append({"planet_id": pid,
                                      "name": util.persistent_name(link, p + 0xF0)})
                    else:
                        reason = util.render_markup(why) or "refused"
                        refused[reason] = refused.get(reason, 0) + 1
            elif bt in (1, 2):
                for toward in galaxy._cells(link, sys_obj):
                    if toward not in systems:
                        continue
                    pt = _open_space_point(link, base, sys_obj, systems[toward][0], bt)
                    if not pt:
                        continue
                    x, y = pt
                    any_place = True
                    with engine.EngineCommand(link, "build_megastructure_command") as cmd:
                        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
                        cmd.set("type", t)
                        cmd.set("planet", 0xFFFFFFFF)
                        cmd.set("queue", 2)
                        ptr = link.cmd_ptr(cmd.handle)
                        link._write(ptr + 0x38, int(x).to_bytes(8, "little", signed=True))
                        link._write(ptr + 0x40, int(y).to_bytes(8, "little", signed=True))
                        link._write(ptr + 0x50, int(system_id).to_bytes(4, "little"))
                        ok, why = cmd.valid_reason()
                    if ok:
                        sites.append({"toward_system_id": toward,
                                      "toward": _system_name(link, systems[toward][0])})
                    else:
                        reason = util.render_markup(why) or "refused"
                        refused[reason] = refused.get(reason, 0) + 1
            row["sites"] = sites
            if not sites:
                if refused:
                    row["reason"] = max(refused.items(), key=lambda kv: kv[1])[0]
                elif not any_place:
                    row["reason"] = ("No planet or star in this system meets its placement rules"
                                     if bt == 0 else "No place in this system to build it")
        out_list.append(row)
    out = {"fleet_id": fleet_id, "megastructures": out_list}
    if system_id is not None:
        out["system_id"] = system_id
    if not out_list:
        out["note"] = ("This fleet's build menu lists no megastructures (not a construction ship, "
                       "or none unlocked)")
    return out


def build_megastructure(link, fleet_id, type_key, planet_id=None, system_id=None,
                        toward_system_id=None, queue=False):
    base = util.base_addr(link)
    country = util.country_ptr(link)
    cid = util.country_id(link)
    _check_fleet_owned(link, fleet_id)
    t = _mega_type_by_key(link, base, type_key)
    if not t:
        raise ObsError("Unknown megastructure type: " + type_key)
    bt = util.i32(link, t + MEGA_TYPE_BUILD_TYPE)
    mode = 1 if queue else 2
    out = {"fleet_id": fleet_id, "type": type_key, "name": util.loc().get(type_key),
           "placement": _basis_type_name(bt), "queued": bool(queue)}
    coord = None
    if bt == 0:
        p = 0
        if planet_id is not None:
            p, _rp = util.ref_lookup(link, "planet", planet_id)
        if p:
            out["planet_id"] = planet_id
            out["planet"] = util.persistent_name(link, p + 0xF0)
        else:
            raise ObsError("This type is built at a planet or star: pass planet_id "
                           "(stellaris_get_megastructure sites)")
    else:
        systems = galaxy._systems(link)
        sys_obj = systems[system_id][0] if system_id in systems else 0
        toward_obj = systems[toward_system_id][0] if toward_system_id in systems else 0
        lane = bool(sys_obj and toward_obj and toward_system_id in galaxy._cells(link, sys_obj))
        if lane:
            pt = _open_space_point(link, base, sys_obj, toward_obj, bt)
            if pt:
                coord = pt
                out["system_id"] = system_id
                out["toward_system_id"] = toward_system_id
        if coord is None:
            raise ObsError("This type is built in open space: pass system_id and toward_system_id, "
                           "a hyperlane neighbour (stellaris_get_buildable_megastructures sites)")
    try:
        out["cost"] = util.mega_cost_for_build(link, t, country)
    except ObsError:
        out["cost"] = {}
    with engine.EngineCommand(link, "build_megastructure_command") as cmd:
        cmd.set("fleet", util.ref_value(link, "fleet", fleet_id))
        cmd.set("type", t)
        cmd.set("queue", mode)
        if bt == 0:
            cmd.set("planet", util.ref_value(link, "planet", planet_id))
        else:
            cmd.set("planet", 0xFFFFFFFF)
            ptr = link.cmd_ptr(cmd.handle)
            x, y = coord
            link._write(ptr + 0x38, int(x).to_bytes(8, "little", signed=True))
            link._write(ptr + 0x40, int(y).to_bytes(8, "little", signed=True))
            link._write(ptr + 0x50, int(system_id).to_bytes(4, "little"))
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "The game refused the construction")
        cmd.post()
    out["success"] = True
    out["message"] = "Build order posted: the ship travels there and starts the construction site"
    return out


def register(server, link):
    def wrap(fn, needed):
        def handler(args):
            for k in needed:
                if k not in args or args[k] is None:
                    raise ToolError(f"{k} is required")
            try:
                return fn(args)
            except ObsError as e:
                raise ToolError(str(e))
        return handler

    server.add_tool("stellaris_collect_data",
                    "Orders a player science ship to research a located special project "
                    "(native CCollectDataFleetOrderCommand).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "project_id": {"type": "integer"},
                                    "system_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id"], "additionalProperties": False},
                    wrap(lambda a: collect_data(link, int(a["fleet_id"]), a.get("project_id"),
                                                a.get("system_id"), bool(a.get("queue"))),
                         ["fleet_id"]))

    server.add_tool("stellaris_excavate_site",
                    "Orders a player science ship to excavate an archaeological site "
                    "(native CExcavateArchaeologicalSiteFleetOrderCommand).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "site_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "site_id"], "additionalProperties": False},
                    wrap(lambda a: excavate_site(link, int(a["fleet_id"]), int(a["site_id"]),
                                                 bool(a.get("queue"))),
                         ["fleet_id", "site_id"]))

    server.add_tool("stellaris_use_bypass",
                    "Orders a player fleet to jump through a bypass (native CUseBypassCommand) "
                    "to one of the systems it leads to.",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "bypass_id": {"type": "integer"},
                                    "to_system_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "bypass_id", "to_system_id"],
                     "additionalProperties": False},
                    wrap(lambda a: use_bypass(link, int(a["fleet_id"]), int(a["bypass_id"]),
                                              int(a["to_system_id"]), bool(a.get("queue"))),
                         ["fleet_id", "bypass_id", "to_system_id"]))

    server.add_tool("stellaris_explore_bypass",
                    "Orders a player science ship to explore a bypass such as a natural wormhole "
                    "or an unexplored gateway (native CExploreBypassCommand).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "bypass_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "bypass_id"], "additionalProperties": False},
                    wrap(lambda a: explore_bypass(link, int(a["fleet_id"]), int(a["bypass_id"]),
                                                  bool(a.get("queue"))),
                         ["fleet_id", "bypass_id"]))

    server.add_tool("stellaris_find_path",
                    "The route the game's own path finder plans for one of your fleets and the "
                    "travel time in days.",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "to_system_id": {"type": "integer"}},
                     "required": ["fleet_id", "to_system_id"], "additionalProperties": False},
                    wrap(lambda a: find_path(link, int(a["fleet_id"]), int(a["to_system_id"])),
                         ["fleet_id", "to_system_id"]))

    server.add_tool("stellaris_find_systems",
                    "Finds systems for a purpose, nearest first by hyperlane jumps from "
                    "from_system_id (default: the capital).",
                    {"type": "object",
                     "properties": {"purpose": {"type": "string"},
                                    "species_id": {"type": "integer"},
                                    "from_system_id": {"type": "integer"},
                                    "limit": {"type": "integer"},
                                    "fleet_id": {"type": "integer"},
                                    "resource": {"type": "string"}},
                     "required": ["purpose"], "additionalProperties": False},
                    wrap(lambda a: find_systems(link, a["purpose"], a.get("from_system_id"),
                                                a.get("limit", 10), a.get("fleet_id"),
                                                a.get("species_id"), a.get("resource") or ""),
                         ["purpose"]))

    server.add_tool("stellaris_upgrade_megastructure",
                    "Starts an upgrade of one of the player's megastructures "
                    "(native CCountryUpgradeMegaStructureCommand).",
                    {"type": "object",
                     "properties": {"megastructure_id": {"type": "integer"},
                                    "type": {"type": "string"}},
                     "required": ["megastructure_id"], "additionalProperties": False},
                    wrap(lambda a: upgrade_megastructure(link, int(a["megastructure_id"]),
                                                         a.get("type") or ""),
                         ["megastructure_id"]))

    server.add_tool("stellaris_get_buildable_megastructures",
                    "A construction ship's megastructure build menu; with system_id also the sites "
                    "there the game accepts.",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "system_id": {"type": "integer"}},
                     "required": ["fleet_id"], "additionalProperties": False},
                    wrap(lambda a: get_buildable_megastructures(link, int(a["fleet_id"]),
                                                                a.get("system_id")),
                         ["fleet_id"]))

    server.add_tool("stellaris_build_megastructure",
                    "Orders a player construction ship to build a megastructure "
                    "(native CBuildMegaStructureCommand).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "type": {"type": "string"},
                                    "planet_id": {"type": "integer"},
                                    "system_id": {"type": "integer"},
                                    "toward_system_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "type"], "additionalProperties": False},
                    wrap(lambda a: build_megastructure(link, int(a["fleet_id"]), a["type"],
                                                       a.get("planet_id"), a.get("system_id"),
                                                       a.get("toward_system_id"),
                                                       bool(a.get("queue"))),
                         ["fleet_id", "type"]))

    server.add_tool("stellaris_build_mining_station",
                    "Orders a construction ship to build a mining station on a planet's deposit "
                    "(native CFleetBuildOrbitalStationCommand, class 5).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "planet_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "planet_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("build_mining_station"), ["fleet_id", "planet_id"]))

    server.add_tool("stellaris_build_research_station",
                    "Orders a construction ship to build a research station on a planet's deposit "
                    "(native CFleetBuildOrbitalStationCommand, class 6).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "planet_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "planet_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("build_research_station"), ["fleet_id", "planet_id"]))

    server.add_tool("stellaris_research_special_project",
                    "Orders research of a country special project "
                    "(native CResearchSpecialProjectCommand). project_id comes from "
                    "stellaris_get_situation_log special_projects[].id.",
                    {"type": "object",
                     "properties": {"project_id": {"type": "integer"}},
                     "required": ["project_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("research_special_project"), ["project_id"]))

    server.add_tool("stellaris_cancel_research_special_project",
                    "Cancels research of a country special project "
                    "(native CCancelResearchSpecialProjectCommand).",
                    {"type": "object",
                     "properties": {"project_id": {"type": "integer"}},
                     "required": ["project_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("cancel_research_special_project"), ["project_id"]))

    server.add_tool("stellaris_research_anomaly",
                    "Orders a science ship to research one planet's anomaly "
                    "(native CFleetResearchAnomalyCommand).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "planet_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "planet_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("research_anomaly"), ["fleet_id", "planet_id"]))

    server.add_tool("stellaris_leave_archaeological_site",
                    "Clears the science ship excavating an archaeological site "
                    "(native CLeaveArchaeologicalSiteCommand).",
                    {"type": "object",
                     "properties": {"site_id": {"type": "integer"}},
                     "required": ["site_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("leave_archaeological_site"), ["site_id"]))

    server.add_tool("stellaris_explore_astral_rift",
                    "Orders a science ship to explore an astral rift "
                    "(native CExploreAstralRiftFleetOrderCommand).",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "rift_id": {"type": "integer"},
                                    "queue": {"type": "boolean"}},
                     "required": ["fleet_id", "rift_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("explore_astral_rift"), ["fleet_id", "rift_id"]))

    server.add_tool("stellaris_dismantle_megastructure",
                    "Starts dismantling one of the player's megastructures "
                    "(native CDismantleMegastructureCommand).",
                    {"type": "object",
                     "properties": {"megastructure_id": {"type": "integer"}},
                     "required": ["megastructure_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("dismantle_megastructure"), ["megastructure_id"]))

    server.add_tool("stellaris_abort_dismantle_megastructure",
                    "Aborts dismantling one of the player's megastructures "
                    "(native CAbortDismantleMegastructureCommand).",
                    {"type": "object",
                     "properties": {"megastructure_id": {"type": "integer"}},
                     "required": ["megastructure_id"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("abort_dismantle_megastructure"), ["megastructure_id"]))

    server.add_tool("stellaris_overclock_megastructure",
                    "Switches one of the player's megastructures to an overclock type listed in its "
                    "overclock catalog (native CCountryOverclockMegaStructureCommand).",
                    {"type": "object",
                     "properties": {"megastructure_id": {"type": "integer"},
                                    "overclock_key": {"type": "string"}},
                     "required": ["megastructure_id", "overclock_key"], "additionalProperties": False},
                    wrap(lambda a: _engine_only("overclock_megastructure"),
                         ["megastructure_id", "overclock_key"]))

    server.add_tool("stellaris_megastructure_scripted_action",
                    "Launches a scripted action of a player's megastructure at a target "
                    "(native CLaunchMegastructureScriptedActionCommand). target_type: "
                    "0=fleet, 1=planet, 2=system.",
                    {"type": "object",
                     "properties": {"megastructure_id": {"type": "integer"},
                                    "action_key": {"type": "string"},
                                    "target_type": {"type": "integer"},
                                    "target_id": {"type": "integer"}},
                     "required": ["megastructure_id", "action_key", "target_type", "target_id"],
                     "additionalProperties": False},
                    wrap(lambda a: _engine_only("megastructure_scripted_action"),
                         ["megastructure_id", "action_key", "target_type", "target_id"]))


def _engine_only(action_name):
    raise ToolError(f"{action_name} requires the Engine API adapter")
