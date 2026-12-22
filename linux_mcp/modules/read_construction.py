"""Read-only starbase and construction-queue views for Stellaris 4.5.2.

Layouts from 4.5.2 decompilation:
  * CStarbase: station ship +0x98, main build queue u32 +0x880, ships queue u32
    +0x884, level ptr +0x890 (key +0x20).  (CStarbase ctor / queue getters)
  * Planet queues via planets.read_queue; starbase queues share the same
    CConstructionQueue DB.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import galaxy, planets, sectors, util

STARBASE_MAIN_QUEUE = 0x880
STARBASE_SHIP_QUEUE = 0x884
INVALID = 0xFFFFFF


def _ptr_ok(v):
    return 0x10000 < v < 0x7FFFFFFFFFFF


def _starbase_queue(link, base, sb, off):
    qid = util.u32(link, sb + off)
    if (qid & 0xFFFFFF) == INVALID:
        return qid & 0xFFFFFF, []
    return qid & 0xFFFFFF, planets.read_queue(link, base, qid, max_items=200)


def read_starbases(link, starbase_id=None, include_queues=True):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    cp = int(country, 16)
    own_id = util.u32(link, cp + 0x20) & 0xFFFFFF
    base = util.base_addr(link)
    loc = util.loc()
    systems = galaxy._systems(link)
    target = None if starbase_id is None else int(starbase_id)
    rows = []
    for sid, (sys_obj, owner) in systems.items():
        if target is None and owner != own_id:
            continue
        sb_ids = galaxy._ids_ref(link, sys_obj + galaxy.GO_SB)
        if target is not None:
            sb_ids = [x for x in sb_ids if target in (x & 0xFFFFFF, x)]
        if not sb_ids:
            continue
        sys_name = galaxy._system_name(link, base, sid, sys_obj)
        for raw_id in sb_ids:
            sbid = raw_id & 0xFFFFFF
            sb = galaxy._slot_obj(link, base, galaxy.STARBASE_DB, sbid)
            if not sb:
                continue
            info = galaxy._starbase_info(link, base, sbid) or {}
            main_qid, main_items = (None, [])
            ships_qid, ship_items = (None, [])
            if include_queues:
                main_qid, main_items = _starbase_queue(link, base, sb, STARBASE_MAIN_QUEUE)
                ships_qid, ship_items = _starbase_queue(link, base, sb, STARBASE_SHIP_QUEUE)
            station_ship = util.u32(link, sb + 0x98) & 0xFFFFFF
            row = {
                "starbase_id": sbid,
                "name": info.get("name", ""),
                "level": info.get("level", ""),
                "level_name": info.get("level_name", ""),
                "system_id": sid,
                "system_name": sys_name,
                "owner_country_id": owner,
                "station_ship_id": None if station_ship == INVALID else station_ship,
                "main_build_queue_id": main_qid,
                "main_build_queue": main_items,
                "ships_build_queue_id": ships_qid,
                "ships_build_queue": ship_items,
                "level_display": loc.get(info.get("level", "")) if info.get("level") else "",
            }
            rows.append(row)
    if target is not None and not rows:
        raise ObsError("starbase %s not found in player systems" % target)
    return {"starbases": rows, "total_starbases": len(rows), "country_id": own_id}


def read_construction_queues(link, include_empty=False):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    cp = int(country, 16)
    own_id = util.u32(link, cp + 0x20) & 0xFFFFFF
    base = util.base_addr(link)
    out = {"planets": [], "starbases": [], "country_id": own_id}
    colonies = sectors._id_list(link, cp + sectors.COUNTRY_OWNED_PLANETS)
    pidx = planets.colony_planet_index(link, base)
    for cid in colonies:
        info = pidx.get(cid, {})
        p = info.get("ptr", 0)
        if not p:
            continue
        qid = planets.planet_queue_id(link, p)
        items = planets.read_queue(link, base, qid, max_items=200) if (qid & 0xFFFFFF) != INVALID else []
        if items or include_empty:
            out["planets"].append({
                "colony_id": cid,
                "planet_id": info.get("planet_id"),
                "planet_name": info.get("name") or "",
                "queue_id": qid & 0xFFFFFF,
                "items": items,
                "count": len(items),
            })
    systems = galaxy._systems(link)
    for sid, (sys_obj, owner) in systems.items():
        if owner != own_id:
            continue
        sys_name = galaxy._system_name(link, base, sid, sys_obj)
        for raw_id in galaxy._ids_ref(link, sys_obj + galaxy.GO_SB):
            sbid = raw_id & 0xFFFFFF
            sb = galaxy._slot_obj(link, base, galaxy.STARBASE_DB, sbid)
            if not sb:
                continue
            info = galaxy._starbase_info(link, base, sbid) or {}
            main_qid, main_items = _starbase_queue(link, base, sb, STARBASE_MAIN_QUEUE)
            ships_qid, ship_items = _starbase_queue(link, base, sb, STARBASE_SHIP_QUEUE)
            if include_empty or main_items or ship_items:
                out["starbases"].append({
                    "starbase_id": sbid,
                    "name": info.get("name", ""),
                    "level": info.get("level", ""),
                    "system_id": sid,
                    "system_name": sys_name,
                    "main_build_queue_id": main_qid,
                    "main_build_queue": main_items,
                    "ships_build_queue_id": ships_qid,
                    "ships_build_queue": ship_items,
                    "count": len(main_items) + len(ship_items),
                })
    return out


def register(server, link):
    def _wrap(fn):
        def handler(args):
            try:
                return fn(args)
            except ObsError as e:
                raise ToolError(str(e))
        return handler

    def starbases(args):
        sid = args.get("starbase_id")
        if sid is not None and not isinstance(sid, int):
            raise ToolError("starbase_id must be an integer")
        inc = args.get("include_queues")
        return read_starbases(link, sid, True if inc is None else bool(inc))

    server.add_tool(
        "stellaris_get_starbases",
        "Player starbases with system id/name, level and display name, station ship id, and "
        "main/ships construction queues (starbase_id optional; include_queues default true).",
        {"type": "object",
         "properties": {"starbase_id": {"type": "integer"},
                        "include_queues": {"type": "boolean"}},
         "additionalProperties": False},
        _wrap(starbases))

    def queues(args):
        inc = args.get("include_empty")
        return read_construction_queues(link, True if inc is None else bool(inc))

    server.add_tool(
        "stellaris_get_construction_queues",
        "Global construction queues across player colonies (planet queues) and starbases "
        "(main build queue + shipyard queue), with item ids/types/names. include_empty default true.",
        {"type": "object",
         "properties": {"include_empty": {"type": "boolean"}},
         "additionalProperties": False},
        _wrap(queues))