"""Sectors of one empire with member colonies (port of ref BuildSectorGroups / GetSectorsJson).

Linux 4.5.2 layouts:
    CCountry::owned_planets at country + 0x2690 (data@0, count@+0xC)
    CCountry::capital at country + 0x1520
    TPdxRef<CSector>::_pDatabase 0x5733AF8 (slots +0x18, 16 bytes, object at +8)
    CSector: name (CPersistentName) +0xE0 (key +0x18), systems ref_array +0x140
        (data@0, count@+0xC), owner +0x168, local_capital +0x16C, type pointer +0x170
        (key at type+0x20).
    CGalacticObject::colonies +0x4B0 (data@0, count@+0xC, TPdxRef ids)
    CPlanet/CColony/CPop* as in planets.py.

Colony -> planet is resolved by a cached scan of the planet database. Each colony carries
its pop count, colonising status, current construction card and outliner status alerts.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import planets, util

COUNTRY_OWNED_PLANETS = 0x2690
COUNTRY_CAPITAL = 0x1520
SECTOR_DB = 0x5733AF8
GALOBJ_DB = 0x572C2A0
PLANET_DB = planets.PLANET_DB
S_NAME = 0xE0
S_SYSTEMS, S_SYSTEMS_N = 0x140, 0x14C
S_OWNER, S_LOCAL_CAPITAL, S_TYPE = 0x168, 0x16C, 0x170
GO_COLONIES, GO_COLONIES_N = 0x4B0, 0x4BC
INVALID = 0xFFFFFFFF


def _loc():
    return util.loc()


def _slot_obj(link, base, rva, obj_id):
    return planets.slot_obj(link, base, rva, obj_id, 0x08)


def _id_list(link, addr):
    data = util.u64(link, addr)
    n = util.u32(link, addr + 0xC)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 <= n < 4096:
        return []
    out = []
    for i in range(n):
        v = util.u32(link, data + i * 4) & 0xFFFFFF
        if v != 0xFFFFFF:
            out.append(v)
    return out


def _sector_type(link, sec):
    p = util.u64(link, sec + S_TYPE)
    if p < 0x10000:
        return ""
    return link._string(p + 0x20)


def _sector_name(link, sec):
    name = util.persistent_name(link, sec + S_NAME)
    if name:
        return name
    key = link._string(sec + S_NAME + 0x18)
    if key:
        return _loc().get(key)
    return ""


def _colony_card(link, base, cid, capital_cid, planets_idx, country_id,
                 include_alerts=True):
    info = planets_idx.get(cid, {})
    p = info.get("ptr", 0)
    pid = info.get("planet_id")
    name = info.get("name") or ""
    key = info.get("name_key", "")
    cobj = planets.colony_obj(link, cid, base)
    total_raw = 0
    colonizing = INVALID
    groups = []
    if cobj:
        total_raw, colonizing, groups = planets.colony_pop_stats(link, base, cobj)
    is_colonizing = False
    if cobj and colonizing != INVALID:
        _sid, _sname, sp = planets.species_info(link, base, colonizing)
        is_colonizing = bool(sp)
    pops = round(total_raw / 100.0, 2)
    status = "colonizing" if is_colonizing else "established"
    cur_cons = planets.current_construction(link, base, p) if p else None
    alerts = []
    if cobj and not is_colonizing and include_alerts:
        try:
            alerts = planets.colony_alerts(link, base, p, cobj, pid or 0, cid, country_id)
        except ObsError:
            alerts = []
    sys_id = util.u32(link, p + planets.P_COORD + planets.COORD_ORIGIN) & 0xFFFFFF if p else None
    sys_name = planets.system_name(link, base, sys_id) if p else ""
    card = {
        # legacy keys
        "colony_id": cid,
        "planet_id": pid,
        "name_key": key,
        "name": name,
        "size": info.get("size"),
        "is_capital": cid == capital_cid,
        # ref GetSectorsJson colony fields
        "id": pid,
        "system_id": sys_id if sys_id != 0xFFFFFF else None,
        "system_name": sys_name,
        "pops": pops,
        "pops_raw": total_raw,
        "is_colonizing": is_colonizing,
        "status": status,
        "current_construction": cur_cons,
        "status_alerts": alerts,
        "status_alerts_count": len(alerts),
        "has_construction": cur_cons is not None,
    }
    if is_colonizing:
        card["colonization_progress"] = None
    return card


def read_sectors(link, include_alerts=True):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    own = int(country, 16)
    own_id = util.u32(link, own + 0x20) & 0xFFFFFF
    base = util.base_addr(link)
    colonies = _id_list(link, own + COUNTRY_OWNED_PLANETS)
    capital = util.u32(link, own + COUNTRY_CAPITAL) & 0xFFFFFF
    planets_idx = planets.colony_planet_index(link, base)
    loc = _loc()
    card_cache = {}

    def colony_json(cid):
        if cid not in card_cache:
            card_cache[cid] = _colony_card(link, base, cid, capital, planets_idx, own_id,
                                           include_alerts)
        return dict(card_cache[cid])

    db = util.u64(link, base + SECTOR_DB)
    sectors = []
    assigned = set()
    if db > 0x10000:
        arr = util.u64(link, db + 0x18)
        cap = util.u32(link, db + 0x20)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cap <= 65536:
            for sid in range(cap):
                sec = util.u64(link, arr + sid * 16 + 8)
                if sec < 0x10000:
                    continue
                if (util.u32(link, sec + S_OWNER) & 0xFFFFFF) != own_id:
                    continue
                systems = _id_list(link, sec + S_SYSTEMS)
                member_ids = []
                for sys_id in systems:
                    obj = _slot_obj(link, base, GALOBJ_DB, sys_id)
                    if not obj:
                        continue
                    for cid in _id_list(link, obj + GO_COLONIES):
                        if cid in colonies and cid not in assigned:
                            assigned.add(cid)
                            member_ids.append(cid)
                members = [colony_json(cid) for cid in member_ids]
                local_cap = util.u32(link, sec + S_LOCAL_CAPITAL) & 0xFFFFFF
                cap_info = planets_idx.get(local_cap, {}) if local_cap != 0xFFFFFF else {}
                type_key = _sector_type(link, sec)
                name_key = link._string(sec + S_NAME + 0x18)
                sectors.append({
                    "sector_id": sid,
                    "sector_name": _sector_name(link, sec),
                    "name_key": name_key,
                    "type_key": type_key or None,
                    "sector_type": type_key,
                    "is_core": type_key == "core_sector",
                    "local_capital_colony_id": local_cap,
                    "capital_planet_id": cap_info.get("planet_id"),
                    "capital_planet_name": cap_info.get("name") or "",
                    "auto_expand": bool(util.u8(link, sec + 852)),
                    "systems": systems,
                    "total_colonies": len(members),
                    "total_pops": round(sum(m["pops"] for m in members), 2),
                    "total_pops_raw": sum(m["pops_raw"] for m in members),
                    "colonies": members,
                })

    frontier = [colony_json(cid) for cid in colonies if cid not in assigned]
    return {
        "sectors": sectors,
        "unassigned_colonies": frontier,
        "total_sectors": len(sectors),
        "total_colonies": len(colonies),
        "note": "colony cards include pops, construction card and status alerts",
    }


def register(server, link):
    def handler(args):
        only = args.get("sector_id")
        if only is not None and not isinstance(only, int):
            raise ToolError("sector_id must be an integer")
        include_alerts = args.get("include_alerts")
        if include_alerts is None:
            include_alerts = True
        try:
            data = read_sectors(link, bool(include_alerts))
        except ObsError as e:
            raise ToolError(str(e))
        if only is not None and only >= 0:
            data = dict(data)
            data["sectors"] = [s for s in data["sectors"] if s["sector_id"] == only]
            data["unassigned_colonies"] = []
        return data

    server.add_tool(
        "stellaris_get_sectors",
        "The player's sectors: id, persistent name, core flag, type, capital planet, member "
        "system ids and colonies (colony/planet id, name, system, pops, size, capital, "
        "colonizing status, current construction card and outliner status alerts). Colonies "
        "outside a sector are listed separately. Optional include_alerts (default true).",
        {"type": "object",
         "properties": {"sector_id": {"type": "integer"},
                        "include_alerts": {"type": "boolean"}},
         "additionalProperties": False}, handler)
