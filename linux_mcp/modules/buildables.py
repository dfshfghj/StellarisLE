"""Engine-checked buildable reads (districts/buildings) using the same CBuildable objects and
CAddBuildableToQueueCommand validation as the actions.
"""
from __future__ import annotations

from .. import actions
from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser

FILES = ("main_1_l_english.yml", "main_2_l_english.yml",
         "name_lists/initializers_names_l_english.yml")
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _planet_colony(link, planet_id):
    p = actions._planet_ptr(link, planet_id)
    colony = actions._u32(link, p + actions.P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    cobj = actions._colony_obj(link, colony)
    if not cobj:
        raise ObsError(f"colony {colony} object not found")
    q = actions.planet_queue(link, p)
    if q is None:
        raise ObsError("planet has no construction queue")
    return p, colony, cobj, q


def read_buildable_districts(link, planet_id, only_key=None):
    p, colony, cobj, q = _planet_colony(link, planet_id)
    base = int(link.status()["base"], 16)
    db = actions._u64(link, base + actions.DISTRICT_DB)
    arr = actions._u64(link, db + 0x50) if db > 0x10000 else 0
    n = actions._u32(link, db + 0x5C) if db > 0x10000 else 0
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 20000:
        raise ObsError("district type database not readable")
    loc = _loc()
    rows = []
    for i in range(n):
        typ = actions._u64(link, arr + i * 8)
        if typ < 0x10000:
            continue
        key = link._string(typ + 0x20)
        if not key:
            continue
        if only_key and key != only_key:
            continue
        import struct
        blob = struct.pack("<Q Q I I", base + actions.VT_DISTRICT + 0x10, typ, colony, 0)
        addr = actions._alloc_buildable(link, blob)
        ok, reason = actions._queue_buildable(link, addr, q, post=False)
        rows.append({"key": key, "name": loc.get(key), "can_build": ok,
                     "reason": None if ok else reason})
    return {"planet_id": planet_id, "colony_id": colony,
            "districts": rows, "count": len(rows)}


def read_buildable_buildings(link, planet_id, building_key=None, zone_id=None):
    p, colony, cobj, q = _planet_colony(link, planet_id)
    base = int(link.status()["base"], 16)
    db = actions._u64(link, base + actions.BUILDING_DB)
    arr = actions._u64(link, db + 0x50) if db > 0x10000 else 0
    n = actions._u32(link, db + 0x5C) if db > 0x10000 else 0
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 20000:
        raise ObsError("building type database not readable")
    zones = actions.colony_zones(link, cobj)
    if zone_id is not None:
        zones = [z for z in zones if z["zone_id"] == zone_id]
    loc = _loc()
    import struct
    out = []
    for z in zones:
        rows = []
        for i in range(n):
            typ = actions._u64(link, arr + i * 8)
            if typ < 0x10000:
                continue
            key = link._string(typ + 0x20)
            if not key:
                continue
            if building_key and key != building_key:
                continue
            blob = actions._buildable_building(base + actions.VT_BUILDING + 0x10, typ,
                                               colony, z["zone_id"])
            addr = actions._alloc_buildable(link, blob)
            ok, reason = actions._queue_buildable(link, addr, q, post=False)
            if ok or building_key:
                rows.append({"key": key, "name": loc.get(key), "can_build": ok,
                             "reason": None if ok else reason})
        out.append({"zone_id": z["zone_id"], "zone": z["zone_key"],
                    "district": z["district_key"], "buildable": rows})
    return {"planet_id": planet_id, "colony_id": colony, "zones": out}


DISTRICT_DB_ENT = 0x5733B10


def read_available_zones(link, planet_id, district_type=None, include_blocked=False):
    import struct
    p, colony, cobj, q = _planet_colony(link, planet_id)
    base = int(link.status()["base"], 16)
    ddb = actions._u64(link, base + DISTRICT_DB_ENT)
    darr = actions._u64(link, ddb + 0x18) if ddb > 0x10000 else 0
    dcap = actions._u32(link, ddb + 0x20) if ddb > 0x10000 else 0
    zdb = actions._u64(link, base + actions.ZONE_DB)
    zarr = actions._u64(link, zdb + 0x18) if zdb > 0x10000 else 0
    zcap = actions._u32(link, zdb + 0x20) if zdb > 0x10000 else 0
    tdb = actions._u64(link, base + actions.ZONE_TYPE_DB)
    tarr = actions._u64(link, tdb + 0x50) if tdb > 0x10000 else 0
    tn = actions._u32(link, tdb + 0x5C) if tdb > 0x10000 else 0
    if not (0x10000 < darr < 0x7FFFFFFFFFFF and 0 < dcap < 65536):
        raise ObsError("district database not readable")
    if not (0x10000 < tarr < 0x7FFFFFFFFFFF and 0 < tn < 4096):
        raise ObsError("zone type database not readable")
    loc = _loc()
    districts = []
    for i in range(min(dcap, 100000)):
        d = actions._u64(link, darr + i * 16 + 8)
        if d < 0x10000 or actions._u64(link, d + 0x18) != cobj:
            continue
        dtype = actions._u64(link, d + 0x20)
        dkey = link._string(dtype + 0x20) if dtype > 0x10000 else ""
        if district_type and dkey != district_type and dkey != "district_" + district_type:
            continue
        did = actions._u32(link, d + 8)
        zdata = actions._u64(link, d + 0x30)
        zn = actions._u32(link, d + 0x3C)
        slots = []
        if 0x10000 < zdata < 0x7FFFFFFFFFFF and 0 < zn < 64:
            for slot in range(zn):
                zid = actions._u32(link, zdata + slot * 4) & 0xFFFFFF
                cur = None
                if zid != 0xFFFFFF and 0x10000 < zarr < 0x7FFFFFFFFFFF and zid < zcap:
                    zobj = actions._u64(link, zarr + zid * 16 + 8)
                    if zobj > 0x10000:
                        zt = actions._u64(link, zobj + 0x20)
                        cur = link._string(zt + 0x20) if zt > 0x10000 else ""
                buildable, blocked = [], []
                for t in range(tn):
                    typ = actions._u64(link, tarr + t * 8)
                    if typ < 0x10000:
                        continue
                    key = link._string(typ + 0x20)
                    if not key:
                        continue
                    blob = struct.pack("<Q Q I I i I", base + actions.VT_ZONE + 0x10,
                                       typ, colony, did, slot, 0)
                    addr = actions._alloc_buildable(link, blob)
                    ok, reason = actions._queue_buildable(link, addr, q, post=False)
                    if ok:
                        buildable.append({"zone": key, "name": loc.get(key)})
                    elif include_blocked:
                        blocked.append({"zone": key, "reason": reason})
                sj = {"slot": slot, "zone_id": zid if zid != 0xFFFFFF else None,
                      "zone": cur, "buildable_zones": buildable}
                if include_blocked:
                    sj["blocked_zones"] = blocked
                slots.append(sj)
        districts.append({"district_id": did, "district_type": dkey,
                          "district_name": loc.get(dkey), "slots": slots})
    return {"success": True, "planet_id": planet_id, "colony_id": colony,
            "districts": districts}


def register(server, link):
    def districts(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        only = args.get("district_key") or None
        try:
            return read_buildable_districts(link, pid, only)
        except ObsError as e:
            raise ToolError(str(e))

    def buildings(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return read_buildable_buildings(link, pid, args.get("building_key"),
                                            args.get("zone_id"))
        except ObsError as e:
            raise ToolError(str(e))

    def zones(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return read_available_zones(link, pid, args.get("district_type"),
                                        bool(args.get("include_blocked")))
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_buildable_districts",
        "District types and whether the game accepts one more on the planet now (engine "
        "CAddBuildableToQueueCommand validation), with the engine's reason when refused.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "district_key": {"type": "string"}},
         "required": ["planet_id"], "additionalProperties": False}, districts)
    server.add_tool(
        "stellaris_get_buildable_buildings",
        "Building types the game accepts in each zone of the planet now (engine validation), "
        "with reasons. building_key checks one type per zone; zone_id limits to one zone.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "building_key": {"type": "string"},
                        "zone_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, buildings)
    server.add_tool(
        "stellaris_get_available_district_zones",
        "Zone slots of the colony's districts and the zone types the game accepts in each slot "
        "(engine validation); include_blocked also lists refused zones with the engine's reason.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "district_type": {"type": "string"},
                        "include_blocked": {"type": "boolean"}},
         "required": ["planet_id"], "additionalProperties": False}, zones)
