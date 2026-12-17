"""One planet: full port of the ref outliner/galaxy planet details (Linux 4.5.2).

Linux 4.5.2 layouts (from CColony::WriteMembers/ReadMember and the live-verified offsets):

    TPdxRef<CPlanet>::_pDatabase 0x5733A08 (slots +0x18/16B, object at +8)
    CPlanet: id +0x18, coordinate +0x30 (origin +0x20 = system), owner +0xD0,
        controller +0x4A8, colony +0xE0, build_queue +0xE4, name CPersistentName +0xF0
        (key +0x18), planet_class +0x148 (key +0x28), planet_size i32 +0x150,
        deposits data +0x60 / count +0x6C, anomaly ptr +0x4D8, ground_support_stance
        +0xBA0, terraform_process +0xB98, binary_flags +0xCB4.
    CColony: id +0x10, pop_groups data +0x20 / count +0x2C, pop_jobs +0x38 / +0x44,
        colonizing_species +0x48, districts data +0x88 / count +0x94, governor +0xFC,
        final_designation ptr +0x100, designation ptr +0x108, ascension_tier +0x110,
        produced/upkeep/profits table pointers +0xE80/+0xEA0/+0xEC0,
        favorite-job map entries +0xEE0 / mask +0xEEC,
        cached: total_housing 0xF80, housing_usage 0xF88, free_housing 0xF90,
        free_amenities 0xF98, amenities 0xFA0, amenities_usage 0xFA8, stability 0xFB0,
        crime 0xFB8, num_sapient_pops 0xFC0, employable_pops 0xFC4, unemploy_pop 0xFC8,
        civilian 0xFCC, carrier variant 0xF70.
    CPopGroup DB 0x5733A78: id +0x10, species ref +0x198, category ptr +0x1A0,
        colony ref +0x1A8, size i32 +0x340, last_month_growth +0x344,
        month_start_size +0x348, habitability +0x800, amenities usage +0x820,
        housing usage +0x828.
    CPopJob DB 0x5733A80: id +0x10, type ptr +0x18 (key +0x20, flags +0x918),
        workforce +0x90, max +0x98, bonus +0xA0, limit +0xA8, pop_group +0xF0.
    CGrid: CDistrict DB 0x5733B10 (id +8, colony +0x18, type +0x20, zones +0x30/+0x3C,
        level +0x1B0), CZone DB 0x5733B18 (id +8, district +0x18, type +0x20,
        buildings +0x1A8/+0x1B4), CBuilding DB 0x5733B08 (id +8, zone +0x18, type +0x20).
    CConstructionQueue DB 0x57339E0, items +0x20/+0x2C; CConstructionQueueItem DB
        0x57339E8 (id +8, buildable +0x18, progress +0x28, total +0x30 u64 fixed).
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import util

PLANET_DB = 0x5733A08
COLONY_DB = 0x5732590
DEPOSIT_DB = 0x5733A70
DISTRICT_DB = 0x5733B10
ZONE_DB = 0x5733B18
BUILDING_DB = 0x5733B08
POP_GROUP_DB = 0x5733A78
POP_JOB_DB = 0x5733A80
QUEUE_DB = 0x57339E0
QUEUE_ITEM_DB = 0x57339E8
SYSTEM_DB = 0x572C2A0
SPECIES_DB = 0x5732598
COUNTRY_DB = 0x5732588
LEADER_DB = 0x5732978
SITE_DB = 0x5733910

# CPlanet
P_ID, P_COORD, P_OWNER, P_CONTROLLER = 0x18, 0x30, 0xD0, 0x4A8
P_COLONY, P_QUEUE, P_NAME = 0xE0, 0xE4, 0xF0
P_CLASS, P_SIZE = 0x148, 0x150
P_DEPOSITS, P_DEPOSITS_N = 0x60, 0x6C
P_ANOMALY, P_STANCE, P_TERRAFORM = 0x4D8, 0xBA0, 0xB98
P_FLAGS = 0xCB4
COORD_ORIGIN, NAME_KEY, CLASS_KEY, TYPE_KEY = 0x20, 0x18, 0x28, 0x20
CARRIER_BASE = 0x20

# CColony (4.5.2)
C_ID = 0x10
C_POP_GROUPS, C_POP_GROUPS_N = 0x20, 0x2C
C_POP_JOBS, C_POP_JOBS_N = 0x38, 0x44
C_COLONIZING = 0x48
C_DISTRICTS, C_DISTRICTS_N = 0x88, 0x94
C_GOVERNOR = 0xFC
C_FINAL_DESIG, C_DESIG, C_ASCENSION = 0x100, 0x108, 0x110
C_PRODUCED, C_UPKEEP, C_PROFITS = 0xE80, 0xEA0, 0xEC0
C_FAV_ENTRIES, C_FAV_MASK, C_FAV_CAP = 0xEE0, 0xEEC, 0xEF0
C_TOTAL_HOUSING, C_HOUSING_USAGE, C_FREE_HOUSING = 0xF80, 0xF88, 0xF90
C_FREE_AMENITIES, C_AMENITIES, C_AMENITIES_USAGE = 0xF98, 0xFA0, 0xFA8
C_STABILITY, C_CRIME = 0xFB0, 0xFB8
C_SAPIENT, C_EMPLOYABLE, C_UNEMPLOYED, C_CIVILIAN = 0xFC0, 0xFC4, 0xFC8, 0xFCC
C_ARMED_QUEUE = 0xC0

# CPopGroup
PG_ID, PG_SPECIES, PG_CATEGORY, PG_COLONY = 0x10, 0x198, 0x1A0, 0x1A8
PG_SIZE, PG_GROWTH, PG_MONTH_START = 0x340, 0x344, 0x348
PG_HABITABILITY, PG_AMEN_USAGE, PG_HOUSING_USAGE = 0x800, 0x820, 0x828

# CPopJob
J_ID, J_TYPE = 0x10, 0x18
J_WF, J_MAX, J_BONUS, J_LIMIT, J_GROUP = 0x90, 0x98, 0xA0, 0xA8, 0xF0
JT_KEY, JT_FLAGS = 0x20, 0x918

# CDistrict / CZone / CBuilding
D_ID, D_COLONY, D_TYPE, D_ZONES, D_ZONES_N, D_LEVEL = 8, 0x18, 0x20, 0x30, 0x3C, 0x1B0
Z_ID, Z_DISTRICT, Z_TYPE, Z_BUILDINGS, Z_BUILDINGS_N = 8, 0x18, 0x20, 0x1A8, 0x1B4
B_ID, B_ZONE, B_TYPE = 8, 0x18, 0x20

# CConstructionQueue / item
Q_ITEMS, Q_ITEMS_N = 0x20, 0x2C
QI_ID, QI_BUILDABLE, QI_PROGRESS, QI_TOTAL = 8, 0x18, 0x28, 0x30
QTYPE_KEY = 0x20

# World / DBs
GO_NAME = 0x438
INVALID = 0xFFFFFFFF
COUNTRY_CAPITAL = 0x1520
COUNTRY_FOUNDER = 0x153C
COUNTRY_NAME = 0x1428
SPECIES_NAME = 0x48
SPECIES_NAME_KEY = 0x60
SITE_LOC, SITE_TYPE = 0x98, 0xE0
META_TYPE, META_ID = 0x08, 0x0C
DEP_TYPE, DEP_SWAP = 0x18, 0x20
DEP_CAT, DEP_CLEAR_TIME, DEP_CLEAR_COST = 0x80, 0xA64, 0xA8
DEP_MOD_TYPES, DEP_MOD_TYPES_N = 0x858, 0x864
DEP_MOD_VALS, DEP_MOD_VALS_N = 0x880, 0x88C

VT_CLEAR_BLOCKER = 0x52171E8
VT_ZONE = 0x52170F0
VT_BUILDING = 0x52168F8
VT_UPGRADE = 0x5216D70
VT_SHIP1 = 0x5218A98
VT_SHIP2 = 0x5218908
FN_HABITABILITY = 0x26A8690
FN_STATUS_FRAME = 0x3495C50
FN_CALC_MAX_BUILDINGS = 0x285F960

_PLANET_INDEX = {}


def _loc():
    return util.loc()


def _base(link):
    return util.base_addr(link)


def _db(link, base, rva):
    db = util.u64(link, base + rva)
    if db < 0x10000:
        return 0, 0, 0
    arr = util.u64(link, db + 0x18)
    cap = util.u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
        return 0, 0, 0
    return db, arr, cap


def slot_obj(link, base, rva, obj_id, id_off=None):
    """TPdxRef DB lookup by low-24-bit id, with a capped scan fallback."""
    idx = int(obj_id) & 0xFFFFFF
    if idx == 0xFFFFFF:
        return 0
    db, arr, cap = _db(link, base, rva)
    if not arr:
        return 0
    if idx < cap:
        p = util.u64(link, arr + idx * 16 + 8)
        if p > 0x10000 and (id_off is None or (util.u32(link, p + id_off) & 0xFFFFFF) == idx):
            return p
    if id_off is None:
        return 0
    for i in range(min(cap, 8192)):
        p = util.u64(link, arr + i * 16 + 8)
        if p < 0x10000:
            continue
        if (util.u32(link, p + id_off) & 0xFFFFFF) == idx:
            return p
    return 0


def planet_obj(link, planet_id):
    base = _base(link)
    p = slot_obj(link, base, PLANET_DB, planet_id, P_ID)
    if not p:
        raise ObsError(f"planet {planet_id} not found")
    return base, p


def colony_obj(link, colony_id, base=None):
    base = base or _base(link)
    return slot_obj(link, base, COLONY_DB, colony_id, C_ID)


def planet_name(link, p):
    if not p:
        return ""
    name = util.persistent_name(link, p + P_NAME)
    if name:
        return name
    key = link._string(p + P_NAME + NAME_KEY)
    if key:
        loc = _loc()
        return loc.get(key)
    return ""


def planet_name_key(link, p):
    if not p:
        return ""
    return link._string(p + P_NAME + NAME_KEY)


def system_obj(link, base, sys_id):
    return slot_obj(link, base, SYSTEM_DB, sys_id, 0x08)


def system_name(link, base, sys_id):
    if sys_id is None or (sys_id & 0xFFFFFF) == 0xFFFFFF:
        return ""
    s = system_obj(link, base, sys_id)
    if not s:
        return ""
    name = util.persistent_name(link, s + GO_NAME)
    if name:
        return name
    return link._string(s + GO_NAME + NAME_KEY)


def country_obj(link, base, cid):
    return slot_obj(link, base, COUNTRY_DB, cid, 0x20)


def country_name(link, base, cid):
    if cid is None or (cid & 0xFFFFFF) == 0xFFFFFF:
        return ""
    c = country_obj(link, base, cid)
    if not c:
        return ""
    name = util.persistent_name(link, c + COUNTRY_NAME)
    if name:
        return name
    key = link._string(c + COUNTRY_NAME + NAME_KEY)
    return _loc().expand(key) if key else ""


def species_info(link, base, raw_id):
    """(low id, name, species object ptr) for a raw TPdxRef<CSpecies> value."""
    low = int(raw_id) & 0xFFFFFF
    if low == 0xFFFFFF:
        return None, "", 0
    sp = slot_obj(link, base, SPECIES_DB, low, 0x10)
    name = ""
    if sp:
        name = util.persistent_name(link, sp + SPECIES_NAME)
        if not name:
            key = link._string(sp + SPECIES_NAME_KEY)
            if key:
                loc = _loc()
                name = loc.get(key)
    return low, name or f"Species {low}", sp


def colony_planet_index(link, base):
    """colony_id -> {planet_id, name_key, size, owner_id, planet pointer, name}."""
    db, arr, cap = _db(link, base, PLANET_DB)
    key = (base, db)
    if key in _PLANET_INDEX:
        return _PLANET_INDEX[key]
    out = {}
    if arr:
        for i in range(cap):
            p = util.u64(link, arr + i * 16 + 8)
            if p < 0x10000:
                continue
            cid = util.u32(link, p + P_COLONY) & 0xFFFFFF
            if cid == 0xFFFFFF:
                continue
            out[cid] = {
                "planet_id": util.u32(link, p + P_ID) & 0xFFFFFF,
                "name_key": planet_name_key(link, p),
                "size": util.i32(link, p + P_SIZE),
                "owner_id": util.u32(link, p + P_OWNER) & 0xFFFFFF,
                "ptr": p,
                "name": planet_name(link, p),
            }
    _PLANET_INDEX.clear()
    _PLANET_INDEX[key] = out
    return out


def _safe_u32(link, addr, limit=2000000):
    try:
        v = util.u32(link, addr)
    except ObsError:
        return 0
    return v if v <= limit else 0


def _cnt(link, addr, maximum=512):
    v = util.u32(link, addr)
    return v if 0 < v <= maximum else 0


# ---- deposits / planetary features -------------------------------------------------------

def _deposit_modifiers(link, base, tptr, loc):
    out = []
    try:
        ptypes = util.u64(link, tptr + DEP_MOD_TYPES)
        n1 = util.u32(link, tptr + DEP_MOD_TYPES_N)
        pvals = util.u64(link, tptr + DEP_MOD_VALS)
        n2 = util.u32(link, tptr + DEP_MOD_VALS_N)
        if not (0x10000 < ptypes < 0x7FFFFFFFFFFF and 0 < n1 <= 32 and
                0x10000 < pvals < 0x7FFFFFFFFFFF):
            return out
        for m in range(min(n1, n2)):
            mtype = util.u32(link, ptypes + m * 4)
            raw = util.i64(link, pvals + m * 8)
            if abs(raw) > 10 ** 13:
                continue
            val = raw / 100000.0
            name = loc.get(f"modifier_{mtype}")
            key = f"modifier_{mtype}"
            fmt = (f"{name}: {val:+.0f}" if abs(val - round(val)) < 0.0001
                   else f"{name}: {val:+.2f}")
            out.append({"type_id": mtype, "key": key, "name": name, "value": val,
                        "formatted": fmt})
    except ObsError:
        pass
    return out


def _deposit_clear_cost(link, base, tptr, loc):
    cost = {}
    try:
        tbl = util.u64(link, tptr + DEP_CLEAR_COST)
        if tbl < 0x10000:
            return cost
        data = util.u64(link, tbl + 8)
        n = util.u32(link, tbl + 0x14)
        names = util.resource_names(link)
        if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n <= 256:
            return cost
        for r in range(min(n, len(names))):
            raw = util.i64(link, data + r * 8)
            if raw > 0 and names[r]:
                cost[names[r]] = raw / 100000.0
    except ObsError:
        pass
    return cost


def read_deposit_features(link, base, p, loc=None, with_details=True):
    loc = loc or _loc()
    out = []
    data = util.u64(link, p + P_DEPOSITS)
    n = util.u32(link, p + P_DEPOSITS_N)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 64):
        return out
    loc_ = loc
    for i in range(n):
        did = util.u32(link, data + i * 4) & 0xFFFFFF
        dep = slot_obj(link, base, DEPOSIT_DB, did, 0x10)
        if not dep:
            continue
        tptr = util.u64(link, dep + DEP_TYPE)
        if tptr < 0x10000:
            continue
        key = link._string(tptr + TYPE_KEY)
        cat_ptr = util.u64(link, tptr + DEP_CAT)
        cat = link._string(cat_ptr + TYPE_KEY) if cat_ptr > 0x10000 else ""
        is_blocker = cat.startswith("deposit_blockers") or "blocker" in cat
        clear_raw = util.u32(link, tptr + DEP_CLEAR_TIME)
        clear_time = 0 if clear_raw == 0xFFFFFFFF or clear_raw > 10000 else clear_raw
        row = {
            "deposit_id": did,
            "key": key,
            "name": loc_.get(key) if key else key,
            "description": loc_.get(key + "_desc") if key else "",
            "category": cat,
            "is_blocker": is_blocker,
            "is_queued": False,
            "can_clear": None,
            "clear_time": clear_time,
            "clear_cost": {},
            "modifiers": [],
            "swap_type": None,
            "status_text": "",
        }
        if with_details:
            row["clear_cost"] = _deposit_clear_cost(link, base, tptr, loc_)
            row["modifiers"] = _deposit_modifiers(link, base, tptr, loc_)
            try:
                swap_ptr = util.u64(link, dep + DEP_SWAP)
                if swap_ptr > 0x10000:
                    skey = link._string(swap_ptr + TYPE_KEY)
                    if skey:
                        row["swap_type"] = {
                            "key": skey,
                            "name": loc_.get(skey),
                            "description": loc_.get(skey + "_desc"),
                            "modifiers": _deposit_modifiers(link, base, swap_ptr, loc_),
                        }
            except ObsError:
                pass
        out.append(row)
    return out


# ---- construction queues -----------------------------------------------------------------

def item_buildable_info(link, base, act):
    """(type, key, display_name) for a CConstructionQueueItem buildable pointer."""
    if act < 0x10000:
        return "construction", "", ""
    try:
        vptr = util.u64(link, act)
    except ObsError:
        vptr = 0
    loc = _loc()
    if vptr in (base + VT_SHIP1, base + VT_SHIP2):
        itype = "colony_ship" if vptr == base + VT_SHIP2 else "ship"
        try:
            did = util.u32(link, act + 8 + 0x530)
        except ObsError:
            did = INVALID
        key = str(did)
        return itype, key, key
    if vptr == base + VT_CLEAR_BLOCKER:
        try:
            dep_id = util.u32(link, act + 8) & 0xFFFFFF
        except ObsError:
            dep_id = 0xFFFFFF
        dep = slot_obj(link, base, DEPOSIT_DB, dep_id, 0x10)
        key = ""
        if dep:
            tptr = util.u64(link, dep + DEP_TYPE)
            if tptr > 0x10000:
                key = link._string(tptr + TYPE_KEY)
        return "clear_blocker", key, loc.get(key) if key else key
    key = ""
    try:
        def_ptr = util.u64(link, act + 8)
        if def_ptr > 0x10000:
            key = link._string(def_ptr + QTYPE_KEY)
    except ObsError:
        key = ""
    if key.startswith("district_"):
        itype = "district"
    elif key.startswith("building_"):
        itype = "building"
    elif key.startswith("zone_"):
        itype = "zone_specialization"
    else:
        itype = "construction"
    return itype, key, loc.get(key) if key else key


def read_queue(link, base, queue_id, max_items=200):
    items = []
    if queue_id is None or (queue_id & 0xFFFFFF) == 0xFFFFFF:
        return items
    q = slot_obj(link, base, QUEUE_DB, queue_id, 0x08)
    if not q:
        return items
    data = util.u64(link, q + Q_ITEMS)
    cnt = util.u32(link, q + Q_ITEMS_N)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < cnt <= max_items):
        return items
    for i in range(cnt):
        iid = util.u32(link, data + i * 4)
        item = slot_obj(link, base, QUEUE_ITEM_DB, iid, QI_ID)
        if not item:
            continue
        prog = util.u64(link, item + QI_PROGRESS)
        tot = util.u64(link, item + QI_TOTAL)
        if prog > 10 ** 16 or tot > 10 ** 16:
            prog = util.u32(link, item + QI_PROGRESS)
            tot = util.u32(link, item + QI_TOTAL)
        act = util.u64(link, item + QI_BUILDABLE)
        itype, key, iname = item_buildable_info(link, base, act)
        remaining = tot - prog if tot > prog else 0
        percent = (prog / tot * 100.0) if tot else 0.0
        if tot >= 100000:
            disp_tot = tot // 100000
            disp_prog = prog // 100000
            disp_rem = (remaining + 99999) // 100000
        else:
            disp_tot, disp_prog, disp_rem = tot, prog, remaining
        items.append({
            "item_id": iid,
            "key": key,
            "item_name": iname,
            "type": itype,
            "progress": disp_prog,
            "total_days": disp_tot,
            "remaining_days": disp_rem,
            "progress_percent": round(percent, 2),
        })
    return items


def planet_queue_id(link, p):
    q = util.u32(link, p + P_QUEUE)
    return q if (q & 0xFFFFFF) != 0xFFFFFF else None


def queued_blocker_deposits(link, base, queue_id):
    out = set()
    if queue_id is None:
        return out
    q = slot_obj(link, base, QUEUE_DB, queue_id, 0x08)
    if not q:
        return out
    data = util.u64(link, q + Q_ITEMS)
    cnt = util.u32(link, q + Q_ITEMS_N)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < cnt <= 200):
        return out
    for i in range(cnt):
        iid = util.u32(link, data + i * 4)
        item = slot_obj(link, base, QUEUE_ITEM_DB, iid, QI_ID)
        if not item:
            continue
        act = util.u64(link, item + QI_BUILDABLE)
        if act < 0x10000:
            continue
        try:
            if util.u64(link, act) == base + VT_CLEAR_BLOCKER:
                out.add(util.u32(link, act + 8) & 0xFFFFFF)
        except ObsError:
            continue
    return out


def current_construction(link, base, p):
    qid = planet_queue_id(link, p)
    items = read_queue(link, base, qid, max_items=1)
    if not items:
        return None
    it = items[0]
    prog_raw = util.u64(link, slot_obj(link, base, QUEUE_ITEM_DB, it["item_id"], QI_ID) + QI_PROGRESS)
    tot_raw = util.u64(link, slot_obj(link, base, QUEUE_ITEM_DB, it["item_id"], QI_ID) + QI_TOTAL)
    if prog_raw > 10 ** 16 or tot_raw > 10 ** 16:
        prog_raw = it["progress"]
        tot_raw = it["total_days"]
    remaining = 0
    if tot_raw > prog_raw:
        remaining = (tot_raw - prog_raw) // 100000
    return {
        "type": it["type"],
        "name": it["item_name"],
        "key": it["key"],
        "progress": round(prog_raw / tot_raw, 2) if tot_raw else 0.0,
        "remaining_days": remaining,
    }


# ---- colony cached stats / pops / jobs ---------------------------------------------------

def colony_cached(link, cobj):
    """Cached colony KPIs; fields are guarded and sanity-checked."""
    def raw_i64(off):
        try:
            return util.i64(link, cobj + off)
        except ObsError:
            return 0

    def raw_u32(off):
        try:
            return util.u32(link, cobj + off)
        except ObsError:
            return 0

    def fixed(off):
        v = raw_i64(off)
        if abs(v) > 10 ** 16:
            return 0.0
        return round(v / 1000.0) / 100.0

    housing = fixed(C_FREE_HOUSING)
    amenities = fixed(C_FREE_AMENITIES)
    stability_raw = raw_i64(C_STABILITY)
    crime_raw = raw_i64(C_CRIME)
    stability = stability_raw / 100000.0 if abs(stability_raw) < 10 ** 14 else 0.0
    crime = crime_raw / 100000.0 if abs(crime_raw) < 10 ** 14 else 0.0
    sapient = raw_u32(C_SAPIENT)
    employable = raw_u32(C_EMPLOYABLE)
    unemployed = raw_u32(C_UNEMPLOYED)
    civilian = raw_u32(C_CIVILIAN)
    if sapient > 10 ** 7 or employable > 10 ** 7 or unemployed > 10 ** 7 or civilian > 10 ** 7:
        sapient = employable = unemployed = civilian = 0
    return {
        "stability_raw": stability,
        "crime_raw": crime,
        "housing": housing,
        "amenities": amenities,
        "total_housing": fixed(C_TOTAL_HOUSING),
        "housing_usage": fixed(C_HOUSING_USAGE),
        "free_housing": housing,
        "amenities_raw": fixed(C_AMENITIES),
        "amenities_usage": fixed(C_AMENITIES_USAGE),
        "free_amenities": amenities,
        "pop_groups": sapient,
        "pop_capacity": employable,
        "unemployed_raw": unemployed,
        "civilian_raw": civilian,
    }


def pop_groups(link, base, cobj):
    out = []
    if not cobj:
        return out
    data = util.u64(link, cobj + C_POP_GROUPS)
    n = util.u32(link, cobj + C_POP_GROUPS_N)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 512):
        return out
    fav = favorite_jobs(link, cobj)
    for i in range(n):
        handle = util.u32(link, data + i * 4)
        pg = slot_obj(link, base, POP_GROUP_DB, handle, PG_ID)
        if not pg:
            continue
        species_raw = util.u32(link, pg + PG_SPECIES)
        sid, sname, _sp = species_info(link, base, species_raw)
        cat_ptr = util.u64(link, pg + PG_CATEGORY)
        cat_key = ""
        if cat_ptr > 0x10000:
            cat_key = link._string(cat_ptr + TYPE_KEY) or link._string(cat_ptr + 0x10)
        size = util.i32(link, pg + PG_SIZE)
        growth = util.i32(link, pg + PG_GROWTH)
        month_start = util.i32(link, pg + PG_MONTH_START)
        hab_raw = util.u64(link, pg + PG_HABITABILITY)
        if hab_raw >= (1 << 63):
            hab_raw -= (1 << 64)
        habitability = round(hab_raw / 100000.0 * 100.0, 2) if abs(hab_raw) < 10 ** 14 else None
        amen_raw = util.u64(link, pg + PG_AMEN_USAGE)
        house_raw = util.u64(link, pg + PG_HOUSING_USAGE)
        if amen_raw >= (1 << 63):
            amen_raw -= (1 << 64)
        if house_raw >= (1 << 63):
            house_raw -= (1 << 64)
        out.append({
            "pop_group_id": int(handle) & 0xFFFFFF,
            "species_id": sid,
            "species_name": sname,
            "category_key": cat_key,
            "stratum": cat_key,
            "size_raw": size,
            "size": round(size / 100.0, 2),
            "last_month_growth_raw": growth,
            "growth": round(growth / 100.0, 2),
            "month_start_size_raw": month_start,
            "habitability_percent": habitability,
            "housing_usage": round(house_raw / 100000.0, 2) if abs(house_raw) < 10 ** 14 else None,
            "amenities_usage": round(amen_raw / 100000.0, 2) if abs(amen_raw) < 10 ** 14 else None,
            "happiness": None,
            "approval": None,
            "job_key": None,
        })
    return out


def favorite_jobs(link, cobj):
    """Prioritised jobs from the colony's favourite-job map."""
    entries = util.u64(link, cobj + C_FAV_ENTRIES) if cobj else 0
    mask = util.u32(link, cobj + C_FAV_MASK) if cobj else 0
    pairs = set()
    first_key = None
    if not (0x10000 < entries < 0x7FFFFFFFFFFF and 0 <= mask < 1024):
        return {"key": None, "pairs": pairs}
    for i in range(mask + 1):
        addr = entries + i * 24
        try:
            if util.u8(link, addr + 4) == 0:
                continue
            cat = util.u64(link, addr + 8)
            jt = util.u64(link, addr + 16)
        except ObsError:
            continue
        if jt < 0x10000:
            continue
        pairs.add((cat, jt))
        if first_key is None:
            key = link._string(jt + JT_KEY)
            if key and all(c.isalnum() or c == "_" for c in key.lower()):
                first_key = key
    return {"key": first_key, "pairs": pairs}


def colony_jobs(link, base, cobj):
    out = []
    if not cobj:
        return out
    data = util.u64(link, cobj + C_POP_JOBS)
    n = util.u32(link, cobj + C_POP_JOBS_N)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 256):
        return out
    fav = favorite_jobs(link, cobj)
    loc = _loc()
    for i in range(n):
        handle = util.u32(link, data + i * 4)
        job = slot_obj(link, base, POP_JOB_DB, handle, J_ID)
        if not job:
            continue
        wf_raw = util.i64(link, job + J_WF)
        max_raw = util.i64(link, job + J_MAX)
        bonus_raw = util.i64(link, job + J_BONUS)
        limit_raw = util.i64(link, job + J_LIMIT)
        if wf_raw <= 0 and max_raw <= 0:
            continue
        jt = util.u64(link, job + J_TYPE)
        if jt < 0x10000:
            continue
        key = link._string(jt + JT_KEY)
        if not key:
            continue
        group_handle = util.u32(link, job + J_GROUP)
        try:
            flags = util.u32(link, jt + JT_FLAGS)
        except ObsError:
            flags = 0
        can_prio = bool(flags & 1) and bool(flags & 2)
        jname = loc.get("job_" + key)
        if jname == "job_" + key:
            jname = key
        wf = wf_raw // 100000
        mx = max_raw // 100000 if 0 < max_raw < 10 ** 14 else wf
        bonus = bonus_raw // 100000
        lim = limit_raw // 100000 if 0 < limit_raw < 10 ** 14 else mx
        out.append({
            "job_key": key,
            "name": jname,
            "job_name": jname,
            "stratum": _job_stratum(key),
            "workforce": wf,
            "current_workforce": wf,
            "max_workforce": mx,
            "bonus_workforce": bonus,
            "effective_workforce": wf + bonus,
            "workforce_limit": lim,
            "is_prioritized": False,
            "can_prioritize": can_prio,
            "pop_group_id": int(group_handle) & 0xFFFFFF,
            "job_obj": job,
            "job_type": jt,
        })
    # mark prioritised jobs & map pop groups -> job
    prio_keys = set()
    for row in out:
        for cat, jt in fav["pairs"]:
            if row["job_type"] == jt:
                row["is_prioritized"] = True
                prio_keys.add(row["job_key"])
    return out


_STRATA_CACHE = None


def _job_stratum_map():
    global _STRATA_CACHE
    if _STRATA_CACHE is not None:
        return _STRATA_CACHE
    import glob
    import os
    import re
    gamedir = os.environ.get("LE_GAMEDIR", "/game")
    top = re.compile(r'^([A-Za-z0-9_]+)\s*=\s*\{')
    cat = re.compile(r'^category\s*=\s*([A-Za-z0-9_]+)')
    mapping = {}
    for path in glob.glob(os.path.join(gamedir, "common", "pop_jobs", "*.txt")):
        try:
            lines = open(path, encoding="utf-8-sig", errors="replace").read().splitlines()
        except OSError:
            continue
        depth, cur = 0, None
        for raw in lines:
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if depth == 0:
                m = top.match(line)
                if m:
                    cur = m.group(1)
                    depth = 1
                continue
            if depth == 1 and cur:
                m = cat.match(line)
                if m and cur not in mapping:
                    mapping[cur] = m.group(1)
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                depth, cur = 0, None
    _STRATA_CACHE = mapping
    return mapping


def _job_stratum(key):
    return _job_stratum_map().get(key, "")


def workforce_summary(link, base, cobj):
    jobs = colony_jobs(link, base, cobj)
    cached = colony_cached(link, cobj) if cobj else {}
    loc = _loc()
    strata_map = {}
    order = ["ruler", "specialist", "worker", "civilian"]
    for s in order:
        strata_map[s] = {"stratum_key": s, "stratum_name": loc.get("pop_cat_" + s),
                         "workforce": 0, "effective_workforce": 0, "active_jobs_count": 0}
    total_wf = total_eff = 0
    for j in jobs:
        wf = j["workforce"]
        eff = j["effective_workforce"]
        total_wf += wf
        total_eff += eff
        sk = j["stratum"] or "worker"
        ent = strata_map.get(sk)
        if ent is None:
            ent = {"stratum_key": sk, "stratum_name": loc.get("pop_cat_" + sk),
                   "workforce": 0, "effective_workforce": 0, "active_jobs_count": 0}
            strata_map[sk] = ent
        ent["workforce"] += wf
        ent["effective_workforce"] += eff
        ent["active_jobs_count"] += 1
    strata = [strata_map[s] for s in order if strata_map[s]["active_jobs_count"] > 0]
    for k, v in strata_map.items():
        if k not in order and v["active_jobs_count"] > 0:
            strata.append(v)
    fav = favorite_jobs(link, cobj) if cobj else {"key": None}
    return {
        "total_employed_workforce": total_wf,
        "total_effective_workforce": total_eff,
        "unemployed": round(cached.get("unemployed_raw", 0) / 100.0, 2),
        "active_jobs_count": len(jobs),
        "prioritized_job": fav.get("key"),
        "prioritised_job": fav.get("key"),
        "strata": strata,
    }


def colony_pop_stats(link, base, cobj):
    """(total pop units, colonizing species raw, pop group list)."""
    if not cobj:
        return 0, INVALID, []
    groups = pop_groups(link, base, cobj)
    total = sum(g["size_raw"] for g in groups)
    if not groups:
        try:
            total = util.u32(link, cobj + C_SAPIENT)
        except ObsError:
            total = 0
    colonizing = util.u32(link, cobj + C_COLONIZING)
    return total, colonizing, groups


# ---- districts / zones / buildings -------------------------------------------------------

def colony_districts(link, base, cobj, country_ptr=0):
    """Districts with their zones and buildings, scanning the CDistrict/CZone/CBuilding DBs."""
    districts = []
    if not cobj:
        return districts
    _, darr, dcap = _db(link, base, DISTRICT_DB)
    _, zarr, zcap = _db(link, base, ZONE_DB)
    _, barr, bcap = _db(link, base, BUILDING_DB)
    if not darr:
        return districts
    loc = _loc()
    by_id = {}
    for ds in range(min(dcap, 65536)):
        d = util.u64(link, darr + ds * 16 + 8)
        if d < 0x10000:
            continue
        try:
            if util.u64(link, d + D_COLONY) != cobj:
                continue
        except ObsError:
            continue
        d_def = util.u64(link, d + D_TYPE)
        d_key = link._string(d_def + TYPE_KEY) if d_def > 0x10000 else ""
        d_id = util.u32(link, d + D_ID)
        d_built = util.u32(link, d + D_LEVEL)
        zdata = util.u64(link, d + D_ZONES)
        zn = util.u32(link, d + D_ZONES_N)
        zones = []
        zids = []
        if 0x10000 < zdata < 0x7FFFFFFFFFFF and 0 < zn < 64:
            zids = [util.u32(link, zdata + j * 4) for j in range(zn)]
        if zarr:
            # walk the district's zone slots in slot order
            for zhandle in zids:
                zslot = zhandle & 0xFFFFFF
                if zslot >= zcap:
                    continue
                z = util.u64(link, zarr + zslot * 16 + 8)
                if z < 0x10000 or util.u64(link, z + Z_DISTRICT) != d:
                    continue
                z_def = util.u64(link, z + Z_TYPE)
                z_key = link._string(z_def + TYPE_KEY) if z_def > 0x10000 else ""
                z_id = util.u32(link, z + Z_ID)
                # buildings are also kept in CZone
                bldgs = []
                bdata = util.u64(link, z + Z_BUILDINGS)
                bn = util.u32(link, z + Z_BUILDINGS_N)
                if barr and 0x10000 < bdata < 0x7FFFFFFFFFFF and 0 < bn < 64:
                    for j in range(bn):
                        bh = util.u32(link, bdata + j * 4)
                        bslot = bh & 0xFFFFFF
                        if bslot >= bcap:
                            continue
                        b = util.u64(link, barr + bslot * 16 + 8)
                        if b < 0x10000 or util.u64(link, b + B_ZONE) != z:
                            continue
                        b_def = util.u64(link, b + B_TYPE)
                        b_key = link._string(b_def + TYPE_KEY) if b_def > 0x10000 else ""
                        b_id = util.u32(link, b + B_ID)
                        is_cap = b_key.startswith("building_capital") or b_key == "building_colony_shelter"
                        bldgs.append({
                            "slot_index": len(bldgs),
                            "id": b_id,
                            "building_id": b_id,
                            "key": b_key,
                            "name": loc.get(b_key) if b_key else b_key,
                            "status": "built",
                            "is_capital": is_cap,
                            "zone_id": z_id,
                            "district_type": d_key,
                        })
                max_b = None
                if country_ptr:
                    try:
                        max_b = link.invoke(FN_CALC_MAX_BUILDINGS, cobj, z, 0, country_ptr)
                    except ObsError:
                        max_b = None
                zones.append({
                    "slot_index": z_id,
                    "zone_id": z_id,
                    "key": z_key,
                    "name": loc.get(z_key) if z_key else z_key,
                    "max_buildings": max_b,
                    "buildings": bldgs,
                })
        row = {
            "district_id": d_id,
            "type": d_key,
            "key": d_key,
            "name": loc.get(d_key) if d_key else d_key,
            "built": d_built,
            "level": d_built,
            "zone_slots": zn,
            "zones": zones,
        }
        districts.append(row)
        by_id[d_id] = row
    return districts


# ---- production table / monthly population -----------------------------------------------

def resource_table(link, field_addr):
    out = {}
    try:
        tbl = util.u64(link, field_addr)
        if tbl < 0x10000:
            return out
        data = util.u64(link, tbl)
        n = util.u32(link, tbl + 0xC)
        if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n <= 256):
            return out
        names = util.resource_names(link)
        for i in range(min(n, len(names))):
            raw = util.i64(link, data + i * 8)
            if raw and names[i] and abs(raw) < 10 ** 15:
                out[names[i]] = round(raw / 1000.0) / 100.0
    except ObsError:
        pass
    return out


def population_breakdown(link, base, cobj):
    groups = pop_groups(link, base, cobj)
    if not groups:
        return []
    by_sp = {}
    total = 0
    for g in groups:
        sid = g["species_id"] if g["species_id"] is not None else 0
        ent = by_sp.setdefault(sid, {"species_id": sid, "species_name": g["species_name"],
                                     "pop_count": 0, "net_change": 0})
        ent["pop_count"] += g["size_raw"]
        ent["net_change"] += g["last_month_growth_raw"]
        total += g["size_raw"]
    out = []
    for ent in by_sp.values():
        count = ent["pop_count"]
        share = (count * 100.0 / total) if total else 100.0
        disp = f"{count / 1000.0:.1f}K" if count >= 1000 else str(count)
        out.append({
            "species_id": ent["species_id"],
            "species_name": ent["species_name"],
            "pop_count": count,
            "pop_count_display": disp,
            "share_percent": round(share * 10.0) / 10.0,
            "net_change": ent["net_change"],
            "portrait": "",
        })
    return out


def monthly_population_summary(link, base, cobj):
    groups = pop_groups(link, base, cobj)
    if not groups:
        return {"net_change": 0, "growth": 0, "migration": 0, "assembly": 0,
                "categories": {}, "demographics": []}
    demographics = []
    total = 0
    net = 0
    for g in groups:
        total += g["size_raw"]
        net += (g["size_raw"] - g["month_start_size_raw"])
    by_sp = {}
    for g in groups:
        sid = g["species_id"] if g["species_id"] is not None else 0
        ent = by_sp.setdefault(sid, {"species_id": sid, "species_name": g["species_name"],
                                     "count": 0})
        ent["count"] += g["size_raw"]
    for ent in by_sp.values():
        share = (ent["count"] * 100.0 / total) if total else 100.0
        demographics.append({
            "species_id": ent["species_id"],
            "species_name": ent["species_name"],
            "count": ent["count"],
            "share_percent": round(share * 10.0) / 10.0,
        })
    return {"net_change": net, "growth": net, "migration": 0, "assembly": 0,
            "categories": {}, "demographics": demographics}


def colony_ascension(link, base, cobj, cid):
    if not cobj:
        return {"tier": 0, "tier_name": "Planet has not ascended.",
                "designation_multiplier_percent": 0.0, "can_ascend": False,
                "description": "Raise this colony's potential for future generations.",
                "status_desc": "Planet has not ascended."}
    try:
        tier = util.i32(link, cobj + C_ASCENSION)
    except ObsError:
        tier = 0
    if tier < 0 or tier > 100:
        tier = 0
    mult = tier * 25.0
    can = False
    if cid is not None and (cid & 0xFFFFFF) != 0xFFFFFF:
        try:
            from .. import engine
            with engine.EngineCommand(link, "increase_planetary_ascension_tier") as cmd:
                cmd.set("colony", util.ref_value(link, "colony", cid))
                can, _why = cmd.valid_reason()
        except ObsError:
            can = False
    tier_name = "Planet has not ascended." if tier <= 0 else f"Ascension tier: {tier}"
    status = ("Planet has not ascended." if tier <= 0 else
              f"Planet ascended to tier {tier}; designation effects +{int(mult)}%.")
    return {
        "tier": tier,
        "tier_name": tier_name,
        "designation_multiplier_percent": mult,
        "can_ascend": bool(can),
        "description": "Raise this colony's potential for future generations.",
        "status_desc": status,
    }


# ---- status alerts -----------------------------------------------------------------------

def _localize_param(loc, key, param_name, value):
    text = loc.get(key)
    if text == key:
        return f"{param_name}: {value}"
    return text.replace("$" + param_name + "$", str(value))


def colony_alerts(link, base, p, cobj, planet_id, colony_id, country_id):
    alerts = []
    loc = _loc()

    def add(aid, key, name="", desc=""):
        if not name:
            name = loc.get(key)
        if not desc:
            d = loc.get(key + "_DESC")
            desc = "" if d == key + "_DESC" else d
        alerts.append({"id": aid, "name": name, "desc": desc})

    # crisis states
    try:
        stance = util.u64(link, p + P_STANCE)
        base = util.base_addr(link)
        null_stance = util.u64(link, base + 0x572CDA0)
    except ObsError:
        stance = 0
        null_stance = 0
    if stance > 0x10000 and stance != null_stance:
        who = "?"
        desc = ""
        try:
            skey = link._string(stance + TYPE_KEY)
            if skey:
                desc = loc.get("bombardment_" + skey)
                sd = loc.get("bombardment_" + skey + "_desc")
                if sd != "bombardment_" + skey + "_desc":
                    desc += "\n" + sd
        except ObsError:
            pass
        add("blockaded", "OUTLINER_PLANET_BLOCKADED",
            _localize_param(loc, "OUTLINER_PLANET_BLOCKADED", "BLOCKADER", who), desc)

    try:
        owner = util.u32(link, p + P_OWNER)
        controller = util.u32(link, p + P_CONTROLLER)
    except ObsError:
        owner = controller = INVALID
    if (owner & 0xFFFFFF) != 0xFFFFFF and (controller & 0xFFFFFF) != 0xFFFFFF and controller != owner:
        cname = country_name(link, base, controller) or "?"
        add("occupied", "OUTLINER_PLANET_OCCUPIED",
            _localize_param(loc, "OUTLINER_PLANET_OCCUPIED", "OCCUPIER", cname), "")

    # outliner status frames: derived from the colony's cached stats (the engine's
    # COutlinerPlanetStatusController::ShouldShowStatusFrame needs a 5-argument call that
    # the observation bridge cannot pass, so the states are derived from the same data).
    if cobj:
        cached = colony_cached(link, cobj)
        if cached["unemployed_raw"] > 0:
            add("unemployment", "OUTLINER_PLANET_UNEMPLOYMENT_PRESENT")
        total_housing = cached.get("total_housing", 0.0)
        housing_usage = cached.get("housing_usage", 0.0)
        if (total_housing > 0 and housing_usage > total_housing) or cached.get("free_housing", 0.0) < 0:
            add("overcrowding", "OUTLINER_PLANET_OVERCROWDING_PRESENT")
        if 0 < cached.get("stability_raw", 0.0) < 25.0:
            add("low_stability", "OUTLINER_PLANET_LOW_STABILITY")

    # clearable, not queued blocker
    try:
        from . import planetary
        blockers = planetary.read_clearable_blockers(link, planet_id).get("blockers", [])
        for bl in blockers:
            if bl.get("can_clear") and not bl.get("is_queued"):
                add("blocker_available", "OUTLINER_PLANET_BLOCKER_AVAILABLE")
                break
    except ObsError:
        pass
    return alerts


# ---- planet details ----------------------------------------------------------------------

def read_planet(link, planet_id):
    """Legacy compact planet record (kept schema compatible)."""
    base, p = planet_obj(link, planet_id)
    loc = _loc()
    nkey = planet_name_key(link, p)
    cptr = util.u64(link, p + P_CLASS)
    ckey = link._string(cptr + CLASS_KEY) if cptr > 0x10000 else ""
    col = util.u32(link, p + P_COLONY) & 0xFFFFFF
    own = util.u32(link, p + P_OWNER) & 0xFFFFFF
    sys_id = util.u32(link, p + P_COORD + COORD_ORIGIN) & 0xFFFFFF
    pname = planet_name(link, p)
    if not pname and nkey:
        pname = loc.get(nkey)
    return {
        "planet_id": planet_id,
        "name_key": nkey,
        "name": pname or None,
        "class_key": ckey,
        "class_name": loc.get(ckey) if ckey else None,
        "size": util.i32(link, p + P_SIZE),
        "owner_id": own if own != 0xFFFFFF else None,
        "owner_name": country_name(link, base, own) or None,
        "colony_id": col if col != 0xFFFFFF else None,
        "system_id": sys_id if sys_id != 0xFFFFFF else None,
        "system_name": system_name(link, base, sys_id) or None,
    }


def _habitability(link, base, country, p):
    try:
        founder_raw = util.u32(link, country + COUNTRY_FOUNDER)
        sid, _sname, sp = species_info(link, base, founder_raw)
        if not sp:
            return None, sid
        raw = link.invoke(FN_HABITABILITY, sp, p + CARRIER_BASE, country, 0)
        if raw >= (1 << 63):
            raw -= (1 << 64)
        hab = raw / 100000.0
        if hab < -1 or hab > 10:
            return None, sid
        return round(hab * 1000.0) / 10.0, sid
    except ObsError:
        return None, None


def _governor(link, base, gov_raw):
    if gov_raw is None or (gov_raw & 0xFFFFFF) == 0xFFFFFF:
        return None
    leader = slot_obj(link, base, LEADER_DB, gov_raw, 0x20)
    if not leader:
        return None
    loc = _loc()
    cls = util.u64(link, leader + 0xE0)
    ckey = link._string(cls + TYPE_KEY) if cls > 0x10000 else ""
    name = ""
    try:
        from . import leaders as leaders_mod
        _k, name = leaders_mod._leader_name(link, loc, leader)
    except (ObsError, Exception):
        name = None
    return {
        "id": util.u32(link, leader + 0x20) & 0xFFFFFF,
        "name": name,
        "title": None,
        "class_key": ckey,
        "class_name": loc.get(ckey) if ckey else None,
        "background_job": None,
        "background_job_name": None,
        "level": util.u32(link, leader + 0x9D0),
        "experience": None,
        "age": util.u32(link, leader + 0x108),
        "ethic_key": None,
        "ethic_name": None,
        "assignment_type": util.u8(link, leader + 0x110),
        "assignment_type_name": None,
        "assignment_target": util.u32(link, leader + 0x118),
        "traits": [],
        "has_unspent_trait_points": None,
        "is_councilor": False,
    }


def _armies_summary(link, base, p, cobj, cid):
    defense = assault = 0
    depot = []
    if cid is not None and (cid & 0xFFFFFF) != 0xFFFFFF:
        try:
            from . import armies as armies_mod
            for a in armies_mod._all_armies(link):
                if a.get("colony_id") != cid:
                    continue
                depot.append(a)
                if a.get("is_defense"):
                    defense += 1
                else:
                    assault += 1
        except ObsError:
            pass
    deploy = False
    try:
        deploy = bool(util.u8(link, p + P_FLAGS) & 0x40)
    except ObsError:
        pass
    include = False
    try:
        include = bool(util.u8(link, cobj + 0x1060) & 0x08) if cobj else False
    except ObsError:
        pass
    queue_cnt = 0
    if cobj:
        try:
            qid = util.u32(link, cobj + C_ARMED_QUEUE)
            if (qid & 0xFFFFFF) != 0xFFFFFF:
                qobj = slot_obj(link, base, QUEUE_DB, qid, 0x08)
                if qobj:
                    queue_cnt = util.u32(link, qobj + Q_ITEMS_N)
        except ObsError:
            pass
    return {
        "total_stationed_armies": defense + assault,
        "garrison_power": 0.0,
        "assault_power": 0.0,
        "total_power": 0.0,
        "defense_armies_count": defense,
        "assault_armies_count": assault,
        "deploy_in_orbit": deploy,
        "include_in_builder": include,
        "recruitment_queue_count": queue_cnt,
    }


def read_planet_details(link, planet_id):
    base, p = planet_obj(link, planet_id)
    loc = _loc()
    country = 0
    try:
        c = link.country().get("country")
        country = int(c, 16) if c else 0
    except (ObsError, ValueError):
        country = 0
    country_id = util.u32(link, country + 0x20) & 0xFFFFFF if country else 0xFFFFFF
    capital_cid = util.u32(link, country + COUNTRY_CAPITAL) & 0xFFFFFF if country else 0xFFFFFF

    cid_raw = util.u32(link, p + P_COLONY) & 0xFFFFFF
    cid = None if cid_raw == 0xFFFFFF else cid_raw
    cobj = colony_obj(link, cid, base) if cid is not None else 0
    sys_id = util.u32(link, p + P_COORD + COORD_ORIGIN) & 0xFFFFFF
    sys_name = system_name(link, base, sys_id)
    pname = planet_name(link, p)
    nkey = planet_name_key(link, p)
    class_ptr = util.u64(link, p + P_CLASS)
    ckey = link._string(class_ptr + CLASS_KEY) if class_ptr > 0x10000 else ""
    class_name = loc.get(ckey) if ckey else ""
    size = util.i32(link, p + P_SIZE)
    own_raw = util.u32(link, p + P_OWNER) & 0xFFFFFF
    owner_id = None if own_raw == 0xFFFFFF else own_raw

    desig_key = ""
    desig_tier = 0
    gov_id = INVALID
    if cobj:
        for off in (C_FINAL_DESIG, C_DESIG):
            dptr = util.u64(link, cobj + off)
            if dptr > 0x10000:
                k = link._string(dptr + TYPE_KEY)
                if k:
                    desig_key = k
                    break
        try:
            desig_tier = util.i32(link, cobj + C_ASCENSION)
            if desig_tier < 0 or desig_tier > 100:
                desig_tier = 0
        except ObsError:
            desig_tier = 0
        gov_id = util.u32(link, cobj + C_GOVERNOR)

    cached = colony_cached(link, cobj) if cobj else {
        "stability_raw": 0.0, "crime_raw": 0.0, "housing": 0.0, "amenities": 0.0,
        "free_housing": 0.0, "free_amenities": 0.0, "pop_groups": 0, "pop_capacity": 0,
        "unemployed_raw": 0, "civilian_raw": 0,
    }
    pop_groups_val = cached["pop_groups"]
    pop_cap = cached["pop_capacity"]
    pop_disp = (f"{pop_groups_val / 1000.0:.1f}K" if pop_groups_val >= 1000
                else str(pop_groups_val))
    amenities_val = cached["amenities"]
    amenities_disp = (f"{amenities_val / 1000.0:.1f}K" if abs(amenities_val) >= 1000.0
                      else f"{amenities_val:.1f}")

    hab_pct, hab_sid = _habitability(link, base, country, p) if country else (None, None)

    districts = colony_districts(link, base, cobj, country) if cobj else []
    buildings = []
    for d in districts:
        for z in d.get("zones", []):
            for b in z.get("buildings", []):
                row = dict(b)
                row["district_key"] = d["key"]
                row["zone_key"] = z["key"]
                buildings.append(row)

    queue_id = planet_queue_id(link, p)
    queue = read_queue(link, base, queue_id) if cid is not None else []

    produced = resource_table(link, cobj + C_PRODUCED) if cobj else {}
    upkeep = resource_table(link, cobj + C_UPKEEP) if cobj else {}
    net = resource_table(link, cobj + C_PROFITS) if cobj else {}

    blockers = []
    features_json = {"summary": {"total_features": 0, "blockers_count": 0,
                                 "natural_features_count": 0,
                                 "clearable_blockers_count": 0,
                                 "queued_blockers_count": 0},
                     "features": []}
    if cid is not None:
        try:
            from . import planetary
            blockers = planetary.read_clearable_blockers(link, planet_id).get("blockers", [])
            features_json = planetary.read_features(link, planet_id)
        except ObsError:
            pass

    alerts = colony_alerts(link, base, p, cobj, planet_id, cid, country_id) if cobj else []

    pop_bd = population_breakdown(link, base, cobj) if cobj else []
    monthly_pop = monthly_population_summary(link, base, cobj) if cobj else {
        "net_change": 0, "growth": 0, "migration": 0, "assembly": 0,
        "categories": {}, "demographics": []}
    ascension = colony_ascension(link, base, cobj, cid)
    wf = workforce_summary(link, base, cobj) if cobj else {
        "total_employed_workforce": 0, "total_effective_workforce": 0, "unemployed": 0,
        "active_jobs_count": 0, "prioritized_job": None, "prioritised_job": None,
        "strata": []}
    army_sum = _armies_summary(link, base, p, cobj, cid)

    anomaly = None
    try:
        aptr = util.u64(link, p + P_ANOMALY)
        if aptr > 0x10000:
            akey = link._string(aptr + TYPE_KEY)
            if akey:
                anomaly = {"key": akey, "name": loc.get(akey)}
    except ObsError:
        pass

    site = None
    try:
        _, sarr, scap = _db(link, base, SITE_DB)
        if sarr:
            for i in range(min(scap, 512)):
                a = util.u64(link, sarr + i * 16 + 8)
                if a < 0x10000:
                    continue
                ltype = util.u32(link, a + SITE_LOC + META_TYPE)
                lid = util.u32(link, a + SITE_LOC + META_ID)
                if ltype != 2 or (lid & 0xFFFFFF) != planet_id:
                    continue
                tptr = util.u64(link, a + SITE_TYPE)
                tkey = link._string(tptr + TYPE_KEY) if tptr > 0x10000 else ""
                site = {"id": util.u32(link, a + 0x08) & 0xFFFFFF, "type": tkey,
                        "type_name": loc.get(tkey), "chapter": util.i32(link, a + 0x78),
                        "clues": util.i32(link, a + 0xE8),
                        "difficulty": util.i32(link, a + 0xF4),
                        "locked": bool(util.u8(link, a + 0x170))}
                break
    except ObsError:
        pass

    out = {
        "planet_id": planet_id,
        # legacy keys
        "name_key": nkey,
        "name": pname or (loc.get(nkey) if nkey else None),
        "class_key": ckey,
        "class_name": class_name or None,
        "size": size,
        "owner_id": owner_id,
        "owner_name": country_name(link, base, owner_id) if owner_id is not None else None,
        "colony_id": cid,
        "system_id": sys_id if sys_id != 0xFFFFFF else None,
        # ref GetPlanetDetailsJson fields
        "system_name": sys_name,
        "is_capital": cid is not None and cid == capital_cid,
        "designation": loc.get(desig_key) if desig_key else "",
        "designation_key": desig_key,
        "designation_tier": desig_tier,
        "governor": _governor(link, base, gov_id) if cobj else None,
        "overview": {
            "planet_type": class_name,
            "habitability_percent": hab_pct,
            "habitability_species_id": hab_sid,
            "colony_date": None,
            "planet_size": size,
        },
        "kpi": {
            "stability_percent": int(round(cached["stability_raw"])),
            "pop_groups": pop_groups_val,
            "pop_display": pop_disp,
            "pop_capacity": pop_cap,
            "crime_percent": int(round(cached["crime_raw"])),
            "housing": cached["housing"],
            "amenities": amenities_val,
            "amenities_display": amenities_disp,
            "unemployed": cached["unemployed_raw"],
            "growth": cached["civilian_raw"],
        },
        "districts": districts,
        "buildings": buildings,
        "monthly_production": {"produced": produced, "upkeep": upkeep, "net": net},
        "construction_queue": queue,
        "blockers": blockers,
        "planetary_features": features_json,
        "population_breakdown": pop_bd,
        "monthly_population_summary": monthly_pop,
        "colony_ascension": ascension,
        "workforce_summary": wf,
        "armies_summary": army_sum,
        "status_alerts": alerts,
        "deposits": features_json.get("features", []),
        "anomaly": anomaly,
        "archaeological_site": site,
        "note": "full planet details; legacy keys preserved",
    }
    return out


def register(server, link):
    def handler(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return read_planet_details(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_planet_details",
        "One planet with full details: name (persistent with key fallback), class, size, owner, "
        "colony, system, designation, governor, habitability, KPI (stability, pops, housing, "
        "amenities, crime, unemployment), districts/zones/buildings, deposits/features, "
        "blockers, construction queue, monthly production, population breakdown, workforce, "
        "ascension, armies and status alerts. Legacy compact keys are kept.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, handler)
