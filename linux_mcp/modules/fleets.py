"""Fleets (port of ref stellaris_bridge/fleet_access.cpp + fleet_manager.cpp, read side).

Linux 4.5.2 layout (live-verified where noted; template manager/design fields taken
from the binary itself: CCountry::CCountry, CFleet::BuildFleetTemplateCountString,
CFleet::GetShipsWithDesign, CFleetTemplateDesign ctor/GetDesign):

    TPdxRef<CFleet>::_pDatabase 0x572D078: slots +0x18 (16 bytes, object at +8),
        capacity +0x20
    CCountry::CCountryFleetsManager at country + 0x2C50, owned_fleets +0x30
        (country + 0x2C80): CPdxArray {data@+0, size@+0xC}; entries 0x20, fleet
        TPdxRef at +0x8
    CCountry::CFleetTemplateManager embedded at country + 0x2558: template array
        {data@+0x10, size@+0x1C} (country + 0x2568 / + 0x2574), raw
        TPdxRef<CFleetTemplate> ids
    CFleet: id 0x30, ship_class u8 0x1278, military_power i64 0x308,
        fleet_template ref 0x3D0, name (CPersistentName) 0x3F0 (raw key CString at
        0x408), ships array 0x320 / count 0x32C (raw TPdxRef<CShip>, 4 bytes each)
    TPdxRef<CFleetTemplate>::_pDatabase 0x5733A58: slots +0x18/16B/obj+8/cap+0x20;
        CFleetTemplate: id 0x8, associated fleet ref 0x88, designs data 0x28 /
        count 0x34
    CFleetTemplateDesign entries (stride 0x560): embedded CShipDesignImplementation
        at +0x20, base design ref u32 +0x550, target quota u32 +0x558
    TPdxRef<CShip>::_pDatabase 0x5732980: slots +0x18/16B/obj+8/cap+0x20; ship id
        +0x18, embedded design implementation +0x480 -> base design ref +0x9B0
    TPdxRef<CShipDesign>::_pDatabase 0x5733AD0: slots +0x18; design id +0x10,
        name (CPersistentName) +0x38

Engine calls (Itanium ABI, main-thread task queue through the bridge):
    CPersistentName::BuildString 0x1E41FE0         rdi = sret CString, rsi = name obj
    CFleet::BuildOrdersString(bool, bool) 0x293FFA0 rdi = sret CString, rsi = fleet,
        edx = true, ecx = false (the call the ref's OrdersText makes)

The per-fleet design breakdown mirrors ref FleetManager::GetFleets: template design
entries with design id, name, target quota and deficit; actual_count is counted live
from the fleet's ship refs (the Linux template entry has no cached actual count at
the Windows offsets), and total_ships/total_quota/can_reinforce follow from it.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import util

DB = 0x572D078
SHIP_DB = 0x5732980
FLEET_TEMPLATE_DB = util.FLEET_TEMPLATE_DB      # 0x5733A58
SHIP_DESIGN_DB = util.SHIPDESIGN_DB             # 0x5733AD0
COUNTRY_OWNED_FLEETS = 0x2C80                   # fleets_manager 0x2D10 - 0xC0 + 0x30
COUNTRY_FLEET_TEMPLATE_MGR = 0x2558             # embedded CFleetTemplateManager
MGR_TEMPLATES_DATA, MGR_TEMPLATES_COUNT = 0x10, 0x1C
F_ID, F_CLASS, F_POWER, F_TEMPLATE = 0x30, 0x1278, 0x308, 0x3D0
F_NAME = 0x3F0                                  # CPersistentName
F_NAME_KEY = F_NAME + 0x18
F_SHIPS, F_SHIP_COUNT = 0x320, 0x32C
FT_ID, FT_FLEET, FT_DESIGNS, FT_DESIGN_COUNT = 0x8, 0x88, 0x28, 0x34
FT_DESIGN_STRIDE, FT_DESIGN_REF, FT_DESIGN_QUOTA = 0x560, 0x550, 0x558
SHIP_ID, SHIP_DESIGN_REF = 0x18, 0x9B0
DESIGN_ID, DESIGN_NAME = 0x10, 0x38
FN_BUILD_ORDERS = 0x293FFA0
ENTRY_SIZE, ENTRY_ID = 0x20, 0x08
SCALE = 100000.0
INVALID = 0xFFFFFFFF
MAX_FLEETS = 2000
MAX_TEMPLATES = 256
MAX_SHIPS = 4096
MAX_DESIGN_ENTRIES = 64

CLASS_KEYS = {
    0: "shipclass_military", 1: "shipclass_constructor", 2: "shipclass_colonizer",
    3: "shipclass_science_ship", 4: "shipclass_transport", 5: "shipclass_mining_station",
    6: "shipclass_research_station", 7: "shipclass_military_station",
    8: "shipclass_habitat_station", 9: "shipclass_observation_station", 10: "shipclass_starbase",
    11: "shipclass_military_special", 12: "shipclass_gravity_snare",
    13: "shipclass_entropy_conduit",
}
MILITARY = {"shipclass_military", "shipclass_military_station", "shipclass_military_special",
            "shipclass_gravity_snare", "shipclass_entropy_conduit", "shipclass_starbase"}
CIVILIAN = {"shipclass_constructor", "shipclass_colonizer", "shipclass_science_ship",
            "shipclass_transport", "shipclass_mining_station", "shipclass_research_station",
            "shipclass_habitat_station", "shipclass_observation_station"}
# ref fleets::IsCivilianShip: constructor, colonizer, science ship, transport only
REF_CIVILIAN = {"shipclass_constructor", "shipclass_colonizer",
                "shipclass_science_ship", "shipclass_transport"}


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _i32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little", signed=True)


def _u8(link, a):
    b = link.read_bytes(a, 1)
    return b[0] if b else 0


def _i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _db(link):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + DB)
    if db < 0x10000:
        return 0, 0, 0
    return db, _u64(link, db + 0x18), _u32(link, db + 0x20)


def _fleet(link, fid):
    db, arr, cap = _db(link)
    idx = fid & 0xFFFFFF
    if not arr or idx >= cap:
        return 0
    p = _u64(link, arr + idx * 16 + 8)
    if p > 0x10000 and (_u32(link, p + F_ID) & 0xFFFFFF) == idx:
        return p
    return 0


def _tpdx_object(link, base, db_rva, raw, id_off):
    """Resolve a TPdxRef raw id through TPdxRef<T>::_pDatabase (slots +0x18, cap +0x20)."""
    if raw == INVALID:
        return 0
    db = _u64(link, base + db_rva)
    if db < 0x10000:
        return 0
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    idx = raw & 0xFFFFFF
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or idx >= cap:
        return 0
    p = _u64(link, arr + idx * 16 + 8)
    if p > 0x10000 and (_u32(link, p + id_off) & 0xFFFFFF) == idx:
        return p
    return 0


def _fleet_obj(link, base, fid):
    if fid == INVALID:
        return 0
    return _tpdx_object(link, base, DB, fid, F_ID)


def _orders_text(link, p):
    """CFleet::BuildOrdersString(fleet, true, false) via sret ABI; "" on failure."""
    try:
        return util.render_markup(util._call_string(link, FN_BUILD_ORDERS, p, 1, 0))
    except ObsError:
        return ""


def _design_name(link, base, design_raw, cache):
    if design_raw == INVALID:
        return ""
    if design_raw in cache:
        return cache[design_raw]
    p = _tpdx_object(link, base, SHIP_DESIGN_DB, design_raw, DESIGN_ID)
    name = util.persistent_name(link, p + DESIGN_NAME) if p else ""
    cache[design_raw] = name
    return name


def _fleet_ship_design_refs(link, base, fleet_p):
    """Base CShipDesign refs of the ships currently in the fleet (fleet +0x320/+0x32C)."""
    if not fleet_p:
        return []
    data = _u64(link, fleet_p + F_SHIPS)
    count = _i32(link, fleet_p + F_SHIP_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count <= MAX_SHIPS:
        return []
    out = []
    for i in range(count):
        raw = _u32(link, data + i * 4)
        if raw == INVALID:
            continue
        ship = _tpdx_object(link, base, SHIP_DB, raw, SHIP_ID)
        if not ship:
            continue
        dref = _u32(link, ship + SHIP_DESIGN_REF)
        if dref != INVALID:
            out.append(dref)
    return out


def _count_design(ship_refs, design_raw):
    """Ships flying a design: exact raw ref match, else low-24-bit id match."""
    idx = design_raw & 0xFFFFFF
    exact = sum(1 for ref in ship_refs if ref == design_raw)
    if exact:
        return exact
    return sum(1 for ref in ship_refs if (ref & 0xFFFFFF) == idx)


def _template_designs(link, base, ft, fleet_p, name_cache, with_names=True):
    """(designs, total_ships, total_quota, can_reinforce) for a CFleetTemplate."""
    designs_arr = _u64(link, ft + FT_DESIGNS)
    count = _u32(link, ft + FT_DESIGN_COUNT)
    designs, total_ships, total_quota, can_reinforce = [], 0, 0, False
    if not 0x10000 < designs_arr < 0x7FFFFFFFFFFF or not 0 < count <= 1024:
        return designs, total_ships, total_quota, can_reinforce
    ship_refs = _fleet_ship_design_refs(link, base, fleet_p)
    for d in range(min(count, MAX_DESIGN_ENTRIES)):
        e = designs_arr + d * FT_DESIGN_STRIDE
        did = _u32(link, e + FT_DESIGN_REF)
        quota = _u32(link, e + FT_DESIGN_QUOTA)
        actual = _count_design(ship_refs, did) if did != INVALID else 0
        deficit = int(quota) - int(actual)
        if deficit > 0:
            can_reinforce = True
        if with_names:
            dname = _design_name(link, base, did, name_cache) or f"Design #{did}"
        else:
            dname = ""
        designs.append({
            "design_id": did,
            "design_name": dname,
            "actual_count": actual,
            "target_quota": quota,
            "deficit": deficit,
        })
        total_ships += actual
        total_quota += quota
    return designs, total_ships, total_quota, can_reinforce


def _owned_fleet_ids(link, country):
    data = _u64(link, country + COUNTRY_OWNED_FLEETS)
    count = _u32(link, country + COUNTRY_OWNED_FLEETS + 0xC)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count <= MAX_FLEETS:
        raise ObsError("owned-fleet vector not found")
    ids = []
    for i in range(count):
        fid = _u32(link, data + i * ENTRY_SIZE + ENTRY_ID) & 0xFFFFFF
        if fid != INVALID:
            ids.append(fid)
    return ids


def _player_template_ids(link, country):
    """Raw TPdxRef<CFleetTemplate> ids in the player's CFleetTemplateManager."""
    data = _u64(link, country + COUNTRY_FLEET_TEMPLATE_MGR + MGR_TEMPLATES_DATA)
    count = _u32(link, country + COUNTRY_FLEET_TEMPLATE_MGR + MGR_TEMPLATES_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count <= MAX_TEMPLATES:
        return []
    return [_u32(link, data + i * 4) for i in range(min(count, MAX_TEMPLATES))]


def _template_info(link, base, template_id, fleet_p, name_cache):
    ft = _tpdx_object(link, base, FLEET_TEMPLATE_DB, template_id, FT_ID)
    if not ft:
        return [], 0, 0, False
    return _template_designs(link, base, ft, fleet_p, name_cache)


def _pdx_cstring(link, addr):
    try:
        data = _u64(link, addr + 0x10)
        n = _u64(link, addr + 0x18)
        if n and n < 256 and 0x10000 < data < 0x7fffffffffff:
            return link.read_bytes(data, int(n)).decode('utf-8', 'replace').rstrip('\x00')
    except Exception:
        pass
    return ''


def fleet_in_combat(link, p):
    try:
        if not p:
            return False
        mgr = p + 0x790
        if _u32(link, mgr + 0x1c) == 0:
            return False
        other = _u64(link, mgr + 0x78)
        if not (0x10000 < other < 0x7fffffffffff):
            return False
        return _u32(link, other + 0x32c) != 0
    except Exception:
        return False


def fleet_combat_stats(link, p):
    try:
        if not p:
            return None
        S = p + 0x988
        own_fid = _i32(link, S + 0xb8 + 8)
        fd = _u64(link, S + 0x18)
        fc = _u32(link, S + 0x24)
        any_fleets = 0x10000 < fd < 0x7fffffffffff and 0 < fc <= 32
        if own_fid == -1 and not any_fleets:
            return None
        out = {'date': _i32(link, S + 8), 'end_reason': _u32(link, S + 0xc)}

        def pair(e, nb, cb):
            nd = _u64(link, e + nb + 8)
            nc = _u32(link, e + nb + 0x14)
            cd = _u64(link, e + cb + 8)
            cc = _u32(link, e + cb + 0x14)
            res = []
            if 0x10000 < nd < 0x7fffffffffff and 0 < nc < 64:
                for i in range(nc):
                    nm = _pdx_cstring(link, nd + i * 0x30)
                    cv = _i32(link, cd + i * 4) if (0x10000 < cd < 0x7fffffffffff and i < cc) else 0
                    if nm or cv:
                        res.append({'ship_class': nm, 'count': cv})
            return res

        def sf(e):
            cls = _u8(link, e + 0xc)
            return {
                'fleet_id': _i32(link, e + 8),
                'owner_id': _u32(link, e + 0x10) & 0xFFFFFF,
                'class_id': cls,
                'class_key': CLASS_KEYS.get(cls, 'none'),
                'owner_name': _pdx_cstring(link, e + 0x270),
                'fleet_name': _pdx_cstring(link, e + 0x2a0),
                'lost': pair(e, 0x5d0, 0x618),
                'roster': pair(e, 0x5e8, 0x600),
            }

        out['own'] = sf(S + 0xb8) if own_fid != -1 else None
        fleets = []
        if any_fleets:
            for i in range(fc):
                fleets.append(sf(fd + i * 1584))
        out['fleets'] = fleets

        def dmg(base):
            d = _u64(link, S + base + 8)
            n = _u32(link, S + base + 0x14)
            res = []
            if 0x10000 < d < 0x7fffffffffff and 0 < n < 128:
                for i in range(n):
                    e = d + i * 72
                    vals = [round(_i64(link, e + 24 + 8 * k) / 100000.0, 4) for k in range(6)]
                    res.append({'fleet_index': _i32(link, e + 16), 'v': vals})
            return res

        def hits(base):
            d = _u64(link, S + base + 8)
            n = _u32(link, S + base + 0x14)
            res = []
            if 0x10000 < d < 0x7fffffffffff and 0 < n < 128:
                for i in range(n):
                    e = d + i * 40
                    res.append({'fleet_index': _i32(link, e + 0x18), 'hits': _i32(link, e + 0x1c),
                                'misses': _i32(link, e + 0x20), 'evades': _i32(link, e + 0x24)})
            return res

        def tgt(base):
            d = _u64(link, S + base + 8)
            n = _u32(link, S + base + 0x14)
            res = []
            if 0x10000 < d < 0x7fffffffffff and 0 < n < 128:
                for i in range(n):
                    e = d + i * 24
                    res.append({'fleet_index': _i32(link, e + 8), 'a': _i32(link, e + 0xc),
                                'b': _i32(link, e + 0x10)})
            return res

        out['damage_out'] = dmg(0x28)
        out['damage_in'] = dmg(0x40)
        out['hits_out'] = hits(0x58)
        out['hits_in'] = hits(0x70)
        out['targets_out'] = tgt(0x88)
        out['targets_in'] = tgt(0xa0)
        if out['own'] is None and not any(out[k] for k in (
                'fleets', 'damage_out', 'damage_in', 'hits_out', 'hits_in',
                'targets_out', 'targets_in')):
            return None
        return out
    except Exception:
        return None


def _fleet_row(link, base, fid, p, template_cache, name_cache):
    cls = _u8(link, p + F_CLASS)
    ship_class = CLASS_KEYS.get(cls, "none")
    template_id = _u32(link, p + F_TEMPLATE)
    orders = _orders_text(link, p)
    designs, total_ships, total_quota, can_reinforce = [], 0, 0, False
    if template_id != INVALID:
        key = (template_id, fid)
        if key not in template_cache:
            template_cache[key] = _template_info(link, base, template_id, p, name_cache)
        designs, total_ships, total_quota, can_reinforce = template_cache[key]
    if not designs and ship_class in REF_CIVILIAN:
        # ref FleetManager::GetFleets: civilian entries report 1/1
        total_ships, total_quota = 1, 1
    row = {
        "fleet_id": fid,
        "name": util.persistent_name(link, p + F_NAME),
        "name_key": link._string(p + F_NAME_KEY),
        "ship_class": ship_class,
        "military_power": round(_i64(link, p + F_POWER) / SCALE, 1),
        "fleet_template_id": template_id,
        "template_id": template_id,
        "total_ships": total_ships,
        "total_quota": total_quota,
        "can_reinforce": can_reinforce,
        "designs": designs,
        "orders": orders,
        "status": orders,
        "in_combat": fleet_in_combat(link, p),
    }
    cs = fleet_combat_stats(link, p)
    if cs is not None:
        row["combat_stats"] = cs
    return row


def _fleet_summary(link, country, base, owned_rows, name_cache):
    """Ref FleetManager::GetFleetSummary over the player's fleet templates + owned fleets."""
    template_ids = _player_template_ids(link, country)
    if not template_ids:
        seen = set()
        for row in owned_rows:
            tid = row["template_id"]
            if tid != INVALID and tid not in seen:
                seen.add(tid)
                template_ids.append(tid)
    military_count, reinforceable = 0, 0
    total_power = 0.0
    for tid in template_ids:
        ft = _tpdx_object(link, base, FLEET_TEMPLATE_DB, tid, FT_ID)
        if not ft:
            continue
        military_count += 1
        assoc = _u32(link, ft + FT_FLEET)
        fp = _fleet_obj(link, base, assoc)
        if fp:
            total_power += _i64(link, fp + F_POWER) / SCALE
        _designs, _ships, _quota, can_reinforce = _template_designs(
            link, base, ft, fp, name_cache)
        if can_reinforce:
            reinforceable += 1
    civilian_count = sum(1 for r in owned_rows if r["ship_class"] in REF_CIVILIAN)
    return {
        "military_fleets_count": military_count,
        "civilian_fleets_count": civilian_count,
        "total_military_power": round(total_power, 1),
        "total_reinforceable_fleets": reinforceable,
    }


def read_fleet_summary(link):
    """Light memory-only fleet counts/power for get_status (no names/orders invokes)."""
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    base = util.base_addr(link)
    owned_rows = []
    all_power = 0.0
    for fid in _owned_fleet_ids(link, country):
        p = _fleet_obj(link, base, fid)
        if not p:
            continue
        pw = _i64(link, p + F_POWER) / SCALE
        all_power += pw
        owned_rows.append({
            "fleet_id": fid,
            "ship_class": CLASS_KEYS.get(_u8(link, p + F_CLASS), "none"),
            "military_power": pw,
            "fleet_template_id": _u32(link, p + F_TEMPLATE),
        })
    template_ids = _player_template_ids(link, country)
    if not template_ids:
        seen = set()
        for row in owned_rows:
            tid = row["fleet_template_id"]
            if tid != INVALID and tid not in seen:
                seen.add(tid)
                template_ids.append(tid)
    military_count = 0
    reinforceable = 0
    total_power = 0.0
    for tid in template_ids:
        ft = _tpdx_object(link, base, FLEET_TEMPLATE_DB, tid, FT_ID)
        if not ft:
            continue
        military_count += 1
        assoc = _u32(link, ft + FT_FLEET)
        fp = _fleet_obj(link, base, assoc)
        if fp:
            total_power += _i64(link, fp + F_POWER) / SCALE
        _designs, _ships, _quota, can_reinforce = _template_designs(
            link, base, ft, fp, {}, with_names=False)
        if can_reinforce:
            reinforceable += 1
    civilian_count = sum(1 for r in owned_rows if r["ship_class"] in REF_CIVILIAN)
    return {
        "military_fleets_count": military_count,
        "civilian_fleets_count": civilian_count,
        "total_military_power": round(total_power, 1),
        "total_reinforceable_fleets": reinforceable,
        "fleet_count": len(owned_rows),
        "all_military_power": round(all_power, 1),
    }


def read_fleets_light(link):
    """Rows without persistent names/orders for lightweight outliner/status summaries."""
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    base = util.base_addr(link)
    rows = []
    for fid in _owned_fleet_ids(link, country):
        p = _fleet_obj(link, base, fid)
        if not p:
            continue
        rows.append({
            "fleet_id": fid,
            "name": "",
            "name_key": link._string(p + F_NAME_KEY),
            "ship_class": CLASS_KEYS.get(_u8(link, p + F_CLASS), "none"),
            "military_power": round(_i64(link, p + F_POWER) / SCALE, 1),
            "fleet_template_id": _u32(link, p + F_TEMPLATE),
            "template_id": _u32(link, p + F_TEMPLATE),
            "orders": "", "status": "",
            "designs": [], "total_ships": 0, "total_quota": 0,
            "can_reinforce": False,
        })
    return {"count": len(rows), "fleets": rows}


def read_fleets(link, include_civilian=True, fleet_id=None):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    base = int(link.status()["base"], 16)

    template_cache, name_cache = {}, {}
    rows = []
    for fid in _owned_fleet_ids(link, country):
        p = _fleet_obj(link, base, fid)
        if not p:
            continue
        rows.append(_fleet_row(link, base, fid, p, template_cache, name_cache))

    summary = _fleet_summary(link, country, base, rows, name_cache)

    if fleet_id is not None:
        want = int(fleet_id)
        rows = [r for r in rows if r["fleet_id"] == want or r["template_id"] == want]
    if not include_civilian:
        rows = [r for r in rows if r["ship_class"] not in REF_CIVILIAN]

    return {
        "count": len(rows),
        "fleet_count": len(rows),
        "fleets_count": len(rows),
        "fleets": rows,
        "summary": summary,
        "military_fleets_count": summary["military_fleets_count"],
        "civilian_fleets_count": summary["civilian_fleets_count"],
        "total_military_power": summary["total_military_power"],
        "total_reinforceable_fleets": summary["total_reinforceable_fleets"],
        "note": ("name is the engine-rendered persistent name; orders/status come from "
                 "CFleet::BuildOrdersString; designs/actual counts come from the fleet's "
                 "template and its ships; summary mirrors ref FleetManager::GetFleetSummary "
                 "(civilian_fleets_count counts civilian ships only, not stations)"),
    }


def register(server, link):
    schema = {
        "type": "object",
        "properties": {
            "fleet_id": {"type": "integer",
                         "description": "Only the fleet or template with this id."},
            "include_civilian": {"type": "boolean",
                                 "description": "Include civilian ships (default true)."},
        },
        "additionalProperties": False,
    }

    def handler(args):
        fleet_id = args.get("fleet_id")
        if fleet_id is not None and not isinstance(fleet_id, int):
            raise ToolError("fleet_id must be an integer")
        include_civilian = args.get("include_civilian", True)
        if not isinstance(include_civilian, bool):
            raise ToolError("include_civilian must be a boolean")
        try:
            return read_fleets(link, include_civilian=include_civilian, fleet_id=fleet_id)
        except ObsError as e:
            raise ToolError(str(e))

    def filtered(kinds, extra_total_key=None):
        def h(_args):
            try:
                data = read_fleets(link)
            except ObsError as e:
                raise ToolError(str(e))
            rows = [f for f in data["fleets"] if f["ship_class"] in kinds]
            out = {"count": len(rows), "fleets": rows,
                   "summary": data["summary"],
                   "note": "name/orders are engine-rendered; designs are the fleet "
                           "template's entries with live ship counts"}
            if extra_total_key:
                out[extra_total_key] = len(rows)
            return out
        return h

    server.add_tool(
        "stellaris_get_fleets",
        "The player's fleets with full fleet-manager detail: id, rendered name (+ raw "
        "name key), ship class, military power, template id, current orders/status, and "
        "the fleet template's design breakdown (design id/name, actual ship count, target "
        "quota, deficit, total_ships/total_quota/can_reinforce), plus the fleet summary "
        "(military/civilian counts, total power, reinforceable fleets). Optional fleet_id "
        "and include_civilian (default true) match the ref get_fleets filters.",
        schema, handler)
    server.add_tool(
        "stellaris_get_military_fleets",
        "The player's military fleets (warships, military stations, starbases): id, "
        "rendered name, ship class, military power, template id, orders/status, and the "
        "template design breakdown with live ship counts and reinforcement deficits.",
        {"type": "object", "additionalProperties": False},
        filtered(MILITARY, "total_military_fleets"))
    server.add_tool(
        "stellaris_get_civilian_fleets",
        "The player's civilian fleets and stations (construction, colony, science, "
        "transport, mining/research/habitat/observation stations): id, rendered name, "
        "ship class, power, template id and orders/status.",
        {"type": "object", "additionalProperties": False}, filtered(CIVILIAN))
