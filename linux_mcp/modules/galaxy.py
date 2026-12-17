"""Galaxy topology, map and system details (port of ref stellaris_bridge/galaxy_manager.cpp).

Linux 4.5.2 layout (live-verified where noted; see HANDOFF.md 3.15 / module notes):
    TPdxRef<CGalacticObject>::_pDatabase 0x572C2A0 (slots +0x18, 16 bytes, object at +8)
    CGalacticObject: id +0x08, coordinate +0x408 (x +0x08, y +0x10, origin +0x20),
        star_class ptr +0x430 (key CString at +0x20), name CPersistentName +0x438
        (key CString at +0x18), megastructures ref_array +0x510, astral_rifts +0x540,
        claims ref_array +0x558 (count +0x564, 0x18-byte CClaim entries: owner +0x8,
        date +0xC, claims +0x10), starbases ref_array +0x570, hyperlane +0x590 (data@0,
        count +0x59C, entries 0x20: to +0x08 (TPdxRef, id in low 24 bits), length +0x10),
        bypasses ref_array +0x5B0, initializer CString +0xFB0 (std::string +0x10),
        fleet_presence ref_array +0x1038
    TPdxRef<CPlanet>::_pDatabase 0x5733A08: id +0x18, coordinate +0x30 (origin +0x20),
        deposits ref_array +0x60 (data@0, count +0x6C, 4-byte TPdxRef ids), owner +0xD0,
        colony +0xE0, name CPersistentName +0xF0 (key +0x18), planet_class ptr +0x148
        (key CString at +0x28), planet_size i32 +0x150, anomaly ptr +0x4D8 (key at +0x20)
    TPdxRef<CDeposit>::_pDatabase 0x5733A70: type ptr +0x18 (key at +0x20)
    TPdxRef<CMegaStructure>::_pDatabase 0x5733AE0: id +0x08, name +0x120, type +0x178
        (key at +0x20), coordinate +0x190, owner +0x1B8, planet +0x6B0, is_dismantling +0xC0D
    TPdxRef<CBypass>::_pDatabase 0x5733AE8: linked_to +0x18, active_connections ref_array
        +0x40, type +0x50 (key at +0x28), active +0x68, lock_country +0x6C
    TPdxRef<CAstralRift>::_pDatabase 0x5733918: coordinate +0x80, name +0x128 (CPersistentName),
        explorer_fleet +0x180, type +0x1F0 (key +0x20), clues +0x414, difficulty +0x41C,
        explorable_by ref_array +0x528
    TPdxRef<CDebris>::_pDatabase 0x5733AA8: id +0x20, country +0x34, from_country +0x38,
        coordinate +0x70, killed +0xFC
    TPdxRef<CArchaeologicalSite>::_pDatabase 0x5733910: id +0x08, index +0x78,
        location meta ref +0x98 (type +0x08, id +0x0C), excavator_fleet +0xAC,
        visible_to ref_array +0xD0, type +0xE0 (key +0x20), clues +0xE8, difficulty +0xF4,
        locked +0x170
    TPdxRef<CNaturalWormhole>::_pDatabase 0x5733AF0: coordinate +0x38
    CStarbase: station +0x98 (TPdxRef<CShip>), level ptr +0x890 (key +0x20); CShip: name
        CPersistentName +0x110, fleet +0x9C0
    CPlanet owner of the system: derived by inverting every country's owned-fleet vector
        (CCountry runtime +0x2C80: data@0, size +0xC, entry 0x20, fleet ref +0x8): system
        starbases (+0x570) -> CStarbase::station -> CShip::fleet -> country (0x1370 is not
        the owner on Linux, see HANDOFF 3.15)
    CCountry runtime offsets (header offset - 0xC0): id +0x20, capital colony +0x1520,
        name CPersistentName +0x1428 (key +0x18), events manager +0x2448 (special_project
        +0x60 count +0x6C, anomalies ref_array +0xF8: data +0x08, count +0x14)
    Engine calls (guarded; fall back to 0 / false): CCountry::GetIntelLevel 0x2376570,
        HasAutoSurveyedSystem 0x237AE60, HasSurveyedDepositHolder 0x237AC70,
        CFleet::GetCoordinate 0x2946440; CPersistentName::BuildString 0x1E41FE0 via
        util.persistent_name.
    Starbase level display name: CStarbaseLevelTypeDatabase 0x572F168 /
        CShipSizeDatabase 0x572ED38 (TGameDatabase array +0x50, count +0x5C).
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import util
from . import fleets as fleet_mod

DB = 0x572C2A0
GO_ID, GO_HYPER, GO_HYPER_N = 0x08, 0x590, 0x59C
LANE_SIZE, LANE_TO, LANE_LEN = 0x20, 0x08, 0x10
INVALID = 0xFFFFFFFF
COUNTRY_DB = 0x5732588
OWNED_FLEETS = 0x2C80
OWNED_ENTRY, OWNED_FLEET = 0x20, 0x08
COUNTRY_ID_OFF, COUNTRY_CAPITAL, COUNTRY_NAME = 0x20, 0x1520, 0x1428
STARBASE_DB = 0x5733A18
SHIP_DB = 0x5732980
SB_STATION, SB_LEVEL, SHIP_FLEET, SHIP_NAME = 0x98, 0x890, 0x9C0, 0x110
STB_LEVEL_DB, SHIPSIZE_DB = 0x572F168, 0x572ED38
PLANET_DB = 0x5733A08
P_ID, P_COORD, P_OWNER, P_COLONY, P_NAME = 0x18, 0x30, 0xD0, 0xE0, 0xF0
P_CLASS, P_SIZE, P_DEPOSITS, P_DEPOSITS_N = 0x148, 0x150, 0x60, 0x6C
P_ANOMALY, P_DEPOSIT_HOLDER = 0x4D8, 0x20
CLASS_KEY, NAME_KEY, TYPE_KEY = 0x28, 0x18, 0x20
DEPOSIT_DB, D_TYPE = 0x5733A70, 0x18
MEGA_DB = 0x5733AE0
M_ID, M_NAME, M_TYPE, M_COORD, M_OWNER, M_PLANET, M_DISMANTLE = (
    0x08, 0x120, 0x178, 0x190, 0x1B8, 0x6B0, 0xC0D)
BYPASS_DB = 0x5733AE8
B_LINKED, B_ACTIVE_CONN, B_TYPE, B_ACTIVE, B_LOCK = 0x18, 0x40, 0x50, 0x68, 0x6C
BYPASS_TYPE_KEY = 0x28
RIFT_DB = 0x5733918
R_ID, R_COORD, R_NAME, R_EXPLORER, R_TYPE = 0x08, 0x80, 0x128, 0x180, 0x1F0
R_CLUES, R_DIFF, R_EXPLORABLE = 0x414, 0x41C, 0x528
DEBRIS_DB = 0x5733AA8
D_ID, D_COUNTRY, D_FROM, D_COORD, D_KILLED = 0x20, 0x34, 0x38, 0x70, 0xFC
SITE_DB = 0x5733910
A_ID, A_INDEX, A_LOC, A_EXCAVATOR, A_VISIBLE = 0x08, 0x78, 0x98, 0xAC, 0xD0
A_TYPE, A_CLUES, A_DIFF, A_LOCKED = 0xE0, 0xE8, 0xF4, 0x170
META_TYPE, META_ID = 0x08, 0x0C
NW_DB, NW_COORD = 0x5733AF0, 0x38
FLEET_DB = 0x572D078
F_ID, F_POWER, F_NAME, F_STANCE, F_CLASS = 0x30, 0x308, 0x3F0, 0x460, 0x1278
EVENTS = 0x2448
SP_DATA, SP_COUNT = 0x60, 0x6C
SP_ID, SP_DAYS, SP_TYPE, SP_DEBRIS, SP_COORD = 0x18, 0x1C, 0x20, 0x28, 0x30
EVENTS_ANOM, ANOM_DATA, ANOM_COUNT = 0xF8, 0x08, 0x14
GO_COORD, GO_STAR, GO_NAME = 0x408, 0x430, 0x438
GO_MEGA, GO_RIFT, GO_CLAIMS, GO_CLAIMS_N = 0x510, 0x540, 0x558, 0x564
GO_SB, GO_BYPASS, GO_INIT, GO_FLEET = 0x570, 0x5B0, 0xFB0, 0x1038
GO_CLAIM_STRIDE, CLAIM_OWNER, CLAIM_COUNT = 0x18, 0x08, 0x10
COORD_X, COORD_Y, COORD_ORIGIN = 0x08, 0x10, 0x20

FN_COUNTRY_INTEL = 0x2376570
FN_HAS_SURVEYED = 0x237AC70
FN_AUTO_SURVEYED = 0x237AE60
FN_FLEET_GET_COORD = 0x2946440

INTEL_NAMES = ("none", "low", "medium", "high", "full")
STANCES = ("passive", "aggressive", "evasive")
SHIP_CLASS_KEYS = {
    0: "shipclass_military", 1: "shipclass_constructor", 2: "shipclass_colonizer",
    3: "shipclass_science_ship", 4: "shipclass_transport", 5: "shipclass_mining_station",
    6: "shipclass_research_station", 7: "shipclass_military_station",
    8: "shipclass_habitat_station", 9: "shipclass_observation_station",
    10: "shipclass_starbase", 11: "shipclass_military_special",
    12: "shipclass_gravity_snare", 13: "shipclass_entropy_conduit",
}
SPATIAL_PLANET, SPATIAL_FLEET, SPATIAL_SYSTEM = 2, 3, 4
SPATIAL_DEBRIS, SPATIAL_MEGA, SPATIAL_WORMHOLE, SPATIAL_RIFT = 5, 6, 7, 9

_owners_cache = {}
_planet_cache = {}
_name_cache = {"db": None, "names": {}}
_level_off_cache = {}


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _i32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little", signed=True)


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _u8(link, a):
    b = link.read_bytes(a, 1)
    return b[0] if b else 0


def _fixed(v):
    return round(v / 100000.0, 2)


def _pname(link, pname_ptr):
    """CPersistentName text via the engine; fallback to the raw key CString at +0x18."""
    if not pname_ptr:
        return ""
    try:
        name = util.persistent_name(link, pname_ptr)
        if name:
            return name
    except ObsError:
        pass
    try:
        key = link._string(pname_ptr + NAME_KEY)
        if key and key.isprintable() and len(key) < 128:
            return key
    except ObsError:
        pass
    return ""


def _key_of(link, ptr, key_off=TYPE_KEY):
    try:
        return link._string(ptr + key_off) if ptr > 0x10000 else ""
    except ObsError:
        return ""


def _db_slots(link, base, rva, max_cap=65536):
    """Yield (slot_index, object_ptr) for a TPdxRefDatabase, 16 slots per bridge read."""
    db = _u64(link, base + rva)
    if db < 0x10000:
        return
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= max_cap:
        return
    off = 0
    while off < cap:
        count = min(16, cap - off)
        try:
            raw = link.read_bytes(arr + off * 16, count * 16)
        except ObsError:
            break
        if not raw:
            break
        got = len(raw) // 16
        for j in range(got):
            p = int.from_bytes(raw[j * 16 + 8:j * 16 + 16], "little")
            if p > 0x10000:
                yield off + j, p
        if got < count:
            break
        off += count


def _slot_obj(link, base, rva, obj_id):
    db = _u64(link, base + rva)
    if db < 0x10000:
        return 0
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    idx = obj_id & 0xFFFFFF
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or idx >= cap:
        return 0
    p = _u64(link, arr + idx * 16 + 8)
    return p if p > 0x10000 else 0


def _lanes(link, obj):
    """Hyperlanes of a system as [(to_system_id, length)]."""
    try:
        data = _u64(link, obj + GO_HYPER)
        n = _u32(link, obj + GO_HYPER_N)
    except ObsError:
        return []
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 64:
        return []
    try:
        raw = link.read_bytes(data, n * LANE_SIZE)
    except ObsError:
        return []
    out = []
    for i in range(min(n, len(raw) // LANE_SIZE)):
        base = i * LANE_SIZE
        to = int.from_bytes(raw[base + LANE_TO:base + LANE_TO + 4], "little") & 0xFFFFFF
        if to == 0xFFFFFF:
            continue
        length = int.from_bytes(raw[base + LANE_LEN:base + LANE_LEN + 8], "little",
                                signed=True)
        out.append((to, _fixed(length)))
    return out


def _cells(link, obj):
    return [to for to, _length in _lanes(link, obj)]


def _coords(link, obj):
    try:
        x = _i64(link, obj + GO_COORD + COORD_X)
        y = _i64(link, obj + GO_COORD + COORD_Y)
    except ObsError:
        return 0.0, 0.0
    return _fixed(x), _fixed(y)


def _ids_ref(link, addr):
    for data_off, count_off in ((0x00, 0x0C), (0x08, 0x14)):
        data = _u64(link, addr + data_off)
        n = _u32(link, addr + count_off)
        if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 <= n < 4096:
            continue
        if n == 0 and data_off == 0x00:
            return []  # engine ref_array layout: empty arrays still keep a data pointer
        ids = []
        for i in range(n):
            v = _u32(link, data + i * 4) & 0xFFFFFF
            if v != 0xFFFFFF:
                ids.append(v)
        return ids
    return []


def _player(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    ptr = int(country, 16)
    return ptr, _u32(link, ptr + COUNTRY_ID_OFF) & 0xFFFFFF


def _owned_fleet_ids(link, country):
    data = _u64(link, country + OWNED_FLEETS)
    n = _u32(link, country + OWNED_FLEETS + 0xC)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 5000:
        return set()
    out = set()
    for i in range(n):
        fid = _u32(link, data + i * OWNED_ENTRY + OWNED_FLEET) & 0xFFFFFF
        if fid != 0xFFFFFF:
            out.add(fid)
    return out


def _fleet_owners(link, base):
    key = (base, _u64(link, base + COUNTRY_DB))
    if key in _owners_cache:
        return _owners_cache[key]
    owners = {}
    for _i, p in _db_slots(link, base, COUNTRY_DB, 65536):
        cid = _u32(link, p + COUNTRY_ID_OFF) & 0xFFFFFF
        data = _u64(link, p + OWNED_FLEETS)
        n = _u32(link, p + OWNED_FLEETS + 0xC)
        if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 500:
            continue
        for j in range(n):
            fid = _u32(link, data + j * OWNED_ENTRY + OWNED_FLEET) & 0xFFFFFF
            if fid != 0xFFFFFF:
                owners.setdefault(fid, cid)
    _owners_cache.clear()
    _owners_cache[key] = owners
    return owners


def _owner_of(link, base, obj, owners):
    for sb_id in _ids_ref(link, obj + GO_SB):
        sb = _slot_obj(link, base, STARBASE_DB, sb_id)
        if not sb:
            continue
        station = _u32(link, sb + SB_STATION)
        ship = _slot_obj(link, base, SHIP_DB, station)
        if not ship:
            continue
        fleet = _u32(link, ship + SHIP_FLEET) & 0xFFFFFF
        if fleet in owners:
            return owners[fleet]
    return None


def _systems(link):
    base = util.base_addr(link)
    if _u64(link, base + DB) < 0x10000:
        raise ObsError("galactic object database is null")
    owners = _fleet_owners(link, base)
    out = {}
    for idx, p in _db_slots(link, base, DB):
        out[idx] = (p, _owner_of(link, base, p, owners))
    if not out:
        # distinguish "database null" from "array unavailable"
        db = _u64(link, base + DB)
        arr = _u64(link, db + 0x18)
        cap = _u32(link, db + 0x20)
        if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
            raise ObsError("galactic object array is not available")
    return out


def _planet_index(link, base):
    """(by_system, by_id) planet maps, cached per planet database pointer."""
    ptr = _u64(link, base + PLANET_DB)
    key = (base, ptr)
    if _planet_cache.get("key") == key:
        return _planet_cache["by_system"], _planet_cache["by_id"]
    by_system, by_id = {}, {}
    if ptr > 0x10000:
        for _idx, p in _db_slots(link, base, PLANET_DB, 65536):
            raw = link.read_bytes(p + P_ID, 0x40)
            if len(raw) < 0x3C:
                continue
            pid = int.from_bytes(raw[0x00:0x04], "little") & 0xFFFFFF
            if pid == 0xFFFFFF:
                continue
            sid = int.from_bytes(raw[0x38:0x3C], "little") & 0xFFFFFF
            if sid == 0xFFFFFF:
                continue
            by_system.setdefault(sid, []).append((pid, p))
            by_id[pid] = p
    _planet_cache.clear()
    _planet_cache.update({"key": key, "by_system": by_system, "by_id": by_id})
    return by_system, by_id


def _country_intel_flags(link, country):
    """CCountry type flags byte used by GetIntelLevel/HasAutoSurveyedSystem."""
    typep = util.u64(link, country + 0x2A38)
    return util.u8(link, typep + 0x4A) if typep > 0x10000 else 0


def _intel(link, country, sys_obj, owner=None):
    """Direct read of CCountry highest_intel_level array (+0x60/+0x6c), falling back to
    CCountry::GetIntelLevel when the country has non-player flags."""
    try:
        if _country_intel_flags(link, country) & 0x20:
            data = util.u64(link, country + 0x60)
            n = util.u32(link, country + 0x6C)
            sid = _u32(link, sys_obj + GO_ID) & 0xFFFFFF
            if 0x10000 < data < 0x7FFFFFFFFFFF and sid < n:
                lv = util.u8(link, data + sid)
                return 4 if lv > 4 else lv
    except ObsError:
        pass
    try:
        lv = link.invoke(FN_COUNTRY_INTEL, country, sys_obj) & 0xFF
        return 4 if lv > 4 else lv
    except ObsError:
        return 0


def _auto_surveyed(link, country, sys_obj, owner=None):
    try:
        flags = _country_intel_flags(link, country)
        if flags & 0x20:
            if owner is None:
                base = util.base_addr(link)
                owner = _owner_of(link, base, sys_obj, _fleet_owners(link, base))
            own_id = _u32(link, country + 0x20) & 0xFFFFFF
            return owner == own_id
        return True
    except ObsError:
        try:
            return bool(link.invoke(FN_AUTO_SURVEYED, country, sys_obj) & 0xFF)
        except ObsError:
            return False


def _has_surveyed_deposit(link, country, planet_obj):
    """Direct binary search in CCountry visited deposit-holder pairs (+0x1958/+0x1964);
    planet deposit holders use type 0 and the planet id."""
    try:
        data = util.u64(link, country + 0x1958)
        count = util.u32(link, country + 0x1964)
        pid = _u32(link, planet_obj + P_ID) & 0xFFFFFF
        if 0x10000 < data < 0x7FFFFFFFFFFF and 0 <= count < 65536:
            lo, hi = 0, count - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                e = data + mid * 16
                t = util.u32(link, e + 0x8)
                i = util.u32(link, e + 0xC)
                if t == 0 and i == pid:
                    return True
                if (t, i) < (0, pid):
                    lo = mid + 1
                else:
                    hi = mid - 1
            return False
    except ObsError:
        pass
    try:
        return bool(link.invoke(FN_HAS_SURVEYED, country,
                                planet_obj + P_DEPOSIT_HOLDER) & 0xFF)
    except ObsError:
        return False


def _planet_surveyed(link, country, sys_obj, planet_obj, auto=None, owner=None):
    if auto is None:
        auto = _auto_surveyed(link, country, sys_obj, owner)
    if auto:
        return True
    return _has_surveyed_deposit(link, country, planet_obj)


def _system_surveyed(link, country, sys_obj, planets, auto=None, owner=None):
    if not planets:
        return True
    if auto is None:
        auto = _auto_surveyed(link, country, sys_obj, owner)
    if auto:
        return True
    for _pid, p in planets:
        if not _has_surveyed_deposit(link, country, p):
            return False
    return True


def _system_name(link, base, sid, obj):
    db = _u64(link, base + DB)
    if _name_cache["db"] != db:
        _name_cache["names"].clear()
        _name_cache["db"] = db
    names = _name_cache["names"]
    if sid not in names:
        names[sid] = _pname(link, obj + GO_NAME)
    return names[sid]


def _country_ptr(link, base, cid):
    if cid == 0xFFFFFF:
        return 0
    return _slot_obj(link, base, COUNTRY_DB, cid)


def _country_name(link, base, cid):
    if cid is None or cid == 0xFFFFFF:
        return ""
    p = _country_ptr(link, base, cid)
    if not p:
        return ""
    name = _pname(link, p + COUNTRY_NAME)
    if name:
        return name
    try:
        key = link._string(p + COUNTRY_NAME + NAME_KEY)
    except ObsError:
        key = ""
    if not key:
        return ""
    return util.loc().get(key) or key


def _capital_system(link, base, country, by_system):
    cid = _u32(link, country + COUNTRY_CAPITAL) & 0xFFFFFF
    if cid == 0xFFFFFF:
        return None
    for sid, planets in by_system.items():
        for _pid, p in planets:
            if (_u32(link, p + P_COLONY) & 0xFFFFFF) == cid:
                return sid
    return None


def _claims_by(link, obj, cid):
    """The player's claims on a system (CGalacticObject claims array: CClaim entries)."""
    try:
        data = _u64(link, obj + GO_CLAIMS)
        n = _i32(link, obj + GO_CLAIMS_N)
        if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 4096:
            return 0
        for i in range(n):
            ent = data + i * GO_CLAIM_STRIDE
            if (_u32(link, ent + CLAIM_OWNER) & 0xFFFFFF) == cid:
                return _i32(link, ent + CLAIM_COUNT)
    except ObsError:
        return 0
    return 0


def _anomalies(link, base, country, by_id):
    """Unresearched anomalies of the player: [{planet_id, key, name}]."""
    try:
        data = _u64(link, country + EVENTS + EVENTS_ANOM + ANOM_DATA)
        n = _u32(link, country + EVENTS + EVENTS_ANOM + ANOM_COUNT)
    except ObsError:
        return []
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 4096:
        return []
    loc = util.loc()
    out = []
    for i in range(n):
        pid = _u32(link, data + i * 4) & 0xFFFFFF
        if pid == 0xFFFFFF:
            continue
        p = by_id.get(pid)
        if not p:
            continue
        aptr = _u64(link, p + P_ANOMALY)
        if aptr < 0x10000:
            continue
        key = _key_of(link, aptr, TYPE_KEY)
        if not key:
            continue
        out.append({"planet_id": pid, "key": key, "name": loc.get(key)})
    return out


def _special_projects(link, base, country):
    try:
        data = _u64(link, country + EVENTS + SP_DATA)
        n = _u32(link, country + EVENTS + SP_COUNT)
    except ObsError:
        return []
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 1000:
        return []
    loc = util.loc()
    out = []
    for i in range(n):
        p = _u64(link, data + i * 8)
        if p < 0x10000:
            continue
        try:
            tptr = _u64(link, p + SP_TYPE)
            key = link._string(tptr + 0x18) if tptr > 0x10000 else ""
            debris = _u32(link, p + SP_DEBRIS) & 0xFFFFFF
            if debris != 0xFFFFFF and not _slot_obj(link, base, DEBRIS_DB, debris):
                debris = 0xFFFFFF
            row = {
                "id": _u32(link, p + SP_ID),
                "key": key,
                "name": loc.get(key) if key else "",
                "kind": "debris" if debris != 0xFFFFFF else "project",
                "days_left": _i32(link, p + SP_DAYS),
                "location_type": _u32(link, p + SP_COORD + META_TYPE),
                "location_id": _u32(link, p + SP_COORD + META_ID),
            }
            if debris != 0xFFFFFF:
                row["debris_id"] = debris
        except ObsError:
            continue
        if row["days_left"] < 0:
            del row["days_left"]
        out.append(row)
    return out


def _spatial_system(link, base, ltype, lid, by_id):
    """System id an ESpatialObjectType reference points into (INVALID when unknown)."""
    lid = lid & 0xFFFFFF
    try:
        if ltype == SPATIAL_SYSTEM:
            return lid
        if ltype == SPATIAL_PLANET:
            p = by_id.get(lid)
            return (_u32(link, p + P_COORD + COORD_ORIGIN) & 0xFFFFFF) if p else INVALID
        if ltype == SPATIAL_DEBRIS:
            d = _slot_obj(link, base, DEBRIS_DB, lid)
            return (_u32(link, d + D_COORD + COORD_ORIGIN) & 0xFFFFFF) if d else INVALID
        if ltype == SPATIAL_MEGA:
            m = _slot_obj(link, base, MEGA_DB, lid)
            return (_u32(link, m + M_COORD + COORD_ORIGIN) & 0xFFFFFF) if m else INVALID
        if ltype == SPATIAL_WORMHOLE:
            w = _slot_obj(link, base, NW_DB, lid)
            return (_u32(link, w + NW_COORD + COORD_ORIGIN) & 0xFFFFFF) if w else INVALID
        if ltype == SPATIAL_RIFT:
            r = _slot_obj(link, base, RIFT_DB, lid)
            return (_u32(link, r + R_COORD + COORD_ORIGIN) & 0xFFFFFF) if r else INVALID
        if ltype == SPATIAL_FLEET:
            f = _slot_obj(link, base, FLEET_DB, lid)
            if not f:
                return INVALID
            coord = link.invoke(FN_FLEET_GET_COORD, f)
            if coord < 0x10000:
                return INVALID
            return _u32(link, coord + COORD_ORIGIN) & 0xFFFFFF
    except ObsError:
        return INVALID
    return INVALID


def _level_ship_size_field(link, base):
    """The CStarbaseLevelType pointer field that points into the ship size database."""
    if base in _level_off_cache:
        return _level_off_cache[base]

    def items(rva):
        db = _u64(link, base + rva)
        if db < 0x10000:
            return []
        arr = _u64(link, db + 0x50)
        n = _u32(link, db + 0x5C)
        if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 5000:
            return []
        raw = link.read_bytes(arr, n * 8)
        return [int.from_bytes(raw[i * 8:i * 8 + 8], "little")
                for i in range(min(n, len(raw) // 8))
                if int.from_bytes(raw[i * 8:i * 8 + 8], "little") > 0x10000]

    levels = items(STB_LEVEL_DB)
    sizes = set(items(SHIPSIZE_DB))
    found = -1
    if levels and sizes:
        hits = {}
        span = 0x7D8  # 0x28 .. 0x7F8
        for lv in levels:
            raw = link.read_bytes(lv + 0x28, span)
            for j in range(len(raw) // 8):
                v = int.from_bytes(raw[j * 8:j * 8 + 8], "little")
                if v in sizes:
                    off = 0x28 + j * 8
                    hits[off] = hits.get(off, 0) + 1
        best = [off for off, n in hits.items() if n == len(levels)]
        if len(best) == 1:
            found = best[0]
    _level_off_cache[base] = found
    return found


def _starbase_info(link, base, sb_id):
    sb = _slot_obj(link, base, STARBASE_DB, sb_id)
    if not sb:
        return None
    lptr = _u64(link, sb + SB_LEVEL)
    level = _key_of(link, lptr, TYPE_KEY)
    size_key = ""
    off = _level_ship_size_field(link, base)
    if off >= 0 and lptr > 0x10000:
        sptr = _u64(link, lptr + off)
        size_key = _key_of(link, sptr, TYPE_KEY)
    loc = util.loc()
    info = {"id": sb_id, "level": level,
            "level_name": loc.get(size_key) if size_key else ""}
    station = _u32(link, sb + SB_STATION)
    ship = _slot_obj(link, base, SHIP_DB, station)
    if ship:
        name = _pname(link, ship + SHIP_NAME)
        if name:
            info["name"] = name
    return info


def _star_class(link, obj):
    ptr = _u64(link, obj + GO_STAR)
    return _key_of(link, ptr, TYPE_KEY)


def read_overview(link):
    base = util.base_addr(link)
    country, own_id = _player(link)
    systems = _systems(link)
    by_system, by_id = _planet_index(link, base)
    intel_counts = [0, 0, 0, 0, 0]
    surveyed = 0
    lanes = 0
    frontier = 0
    owned = 0
    empires = {}
    player_systems = set()
    for sid, (obj, owner) in systems.items():
        intel = _intel(link, country, obj, owner)
        intel_counts[intel] += 1
        lanes += len(_lanes(link, obj))
        if owner is not None and owner == own_id:
            owned += 1
            player_systems.add(sid)
        elif owner is not None and owner != 0xFFFFFF and intel >= 1:
            empires[owner] = empires.get(owner, 0) + 1
        auto = _auto_surveyed(link, country, obj, owner)
        if _system_surveyed(link, country, obj, by_system.get(sid, []), auto, owner):
            surveyed += 1
    for sid, (obj, owner) in systems.items():
        if owner is not None:
            continue
        for to, _length in _lanes(link, obj):
            if to in player_systems:
                frontier += 1
                break
    capital = _capital_system(link, base, country, by_system)
    capital_name = ""
    if capital is not None and capital in systems:
        capital_name = _system_name(link, base, capital, systems[capital][0])
    known = sorted(empires.items(), key=lambda kv: -kv[1])
    known_empires = [{"country_id": cid, "name": _country_name(link, base, cid),
                      "known_systems": n} for cid, n in known]
    anomalies = _anomalies(link, base, country, by_id)
    return {
        "systems_total": len(systems),
        "hyperlanes_total": lanes // 2,
        "topology_version": f"{len(systems)}-{lanes}",
        "player": {
            "country_id": own_id,
            "capital_system_id": capital if capital is not None else INVALID,
            "capital_system": capital_name,
            "owned_systems": owned,
        },
        "intel": {INTEL_NAMES[i]: intel_counts[i] for i in range(5)},
        "surveyed_systems": surveyed,
        "unsurveyed_systems": len(systems) - surveyed,
        "unclaimed_frontier_systems": frontier,
        "known_empires": known_empires,
        "unresearched_anomalies": len(anomalies),
        "note": "names/intel/survey come from persistent names and guarded engine calls; "
                "owner is derived from the outpost starbase's country",
    }


def read_topology_summary(link):
    """Cheap memory-only topology counts for get_status (no per-system engine checks)."""
    base = util.base_addr(link)
    country, own_id = _player(link)
    systems = _systems(link)
    lanes = sum(len(_cells(link, obj)) for obj, _owner in systems.values())
    owned = sum(1 for _obj, owner in systems.values() if owner == own_id)
    return {
        "systems_total": len(systems),
        "hyperlanes_total": lanes // 2,
        "player": {"country_id": own_id, "owned_systems": owned},
    }


def read_map(link, center=None, jumps=3):
    base = util.base_addr(link)
    country, own_id = _player(link)
    systems = _systems(link)
    by_system, by_id = _planet_index(link, base)
    jumps = max(0, min(int(jumps), 12))

    if center is None or center == INVALID:
        center = _capital_system(link, base, country, by_system)
        if center is None:
            if not systems:
                raise ObsError("no systems")
            center = next(iter(systems))
    if center not in systems:
        raise ObsError(f"unknown system id {center}")

    dist = {center: 0}
    order, queue = [], [center]
    while queue:
        sid = queue.pop(0)
        order.append(sid)
        if dist[sid] >= jumps:
            continue
        for to in _cells(link, systems[sid][0]):
            if to in systems and to not in dist:
                dist[to] = dist[sid] + 1
                queue.append(to)

    anomalies = _anomalies(link, base, country, by_id)
    anomaly_planets = {a["planet_id"] for a in anomalies}
    own_fleets = _owned_fleet_ids(link, country)

    rows = []
    systems_rows = []
    owner_counts = {}
    owners = {}
    for sid in order:
        obj, owner = systems[sid]
        intel = _intel(link, country, obj, owner)
        owner_known = owner is not None and (owner == own_id or intel >= 1)
        lanes = _lanes(link, obj)
        planets = by_system.get(sid, [])
        auto = _auto_surveyed(link, country, obj, owner)
        surveyed = _system_surveyed(link, country, obj, planets, auto, owner)
        flags = "S" if surveyed else ""
        colony = False
        anomaly = False
        for pid, p in planets:
            col = _u32(link, p + P_COLONY) & 0xFFFFFF
            pown = _u32(link, p + P_OWNER) & 0xFFFFFF
            if col != 0xFFFFFF and (intel >= 2 or pown == own_id):
                colony = True
            if pid in anomaly_planets:
                anomaly = True
        if colony:
            flags += "C"
        starbase = any(_slot_obj(link, base, STARBASE_DB, sb)
                       for sb in _ids_ref(link, obj + GO_SB))
        if starbase and (intel >= 1 or (owner is not None and owner == own_id)):
            flags += "B"
        if any(f in own_fleets for f in _ids_ref(link, obj + GO_FLEET)):
            flags += "F"
        if anomaly:
            flags += "A"
        if _claims_by(link, obj, own_id) > 0:
            flags += "K"
        if intel >= 2 or (owner is not None and owner == own_id):
            if _ids_ref(link, obj + GO_MEGA):
                flags += "M"
            if _ids_ref(link, obj + GO_BYPASS):
                flags += "G"
        if owner_known:
            key = str(owner)
            if key not in owners:
                owners[key] = _country_name(link, base, owner)
            owner_counts[key] = owner_counts.get(key, 0) + 1
        x, y = _coords(link, obj)
        name = _system_name(link, base, sid, obj)
        owner_out = owner if owner_known else None
        rows.append([sid, name, x, y, owner_out, intel, dist[sid], flags])
        systems_rows.append({
            "system_id": sid, "name": name, "x": x, "y": y,
            "owner_id": owner_out, "intel": intel, "jumps": dist[sid],
            "flags": flags, "surveyed": surveyed,
            "lanes": [to for to, _length in lanes],
        })

    hyperlanes = []
    for sid in order:
        for to, length in _lanes(link, systems[sid][0]):
            if sid < to and to in dist:
                hyperlanes.append([sid, to, length])

    return {
        "center_system_id": center,
        "jumps": jumps,
        "count": len(rows),
        "columns": ["id", "name", "x", "y", "owner_id", "intel", "jumps", "flags"],
        "rows": rows,
        "hyperlanes": hyperlanes,
        "owners": owners,
        "legend": {
            "intel": "0 none, 1 low, 2 medium, 3 high, 4 full",
            "flags": "S surveyed, C colonized, B starbase, F own fleet present, "
                     "A unresearched anomaly, K claimed by the player, M megastructure, "
                     "G gateway / wormhole / relay (bypass)",
            "survey": "S means every planet is surveyed by the player "
                      "(CCountry::HasAutoSurveyedSystem / HasSurveyedDepositHolder); "
                      "planets inside another empire's borders cannot be surveyed without access",
            "owner_id": "null: unowned or not known to the player",
        },
        "systems": systems_rows,
        "owner_counts": owner_counts,
        "note": "owner is derived from the outpost starbase's country; names via persistent "
                "names, intel/survey via guarded engine calls",
    }


def read_system(link, system_id):
    base = util.base_addr(link)
    country, own_id = _player(link)
    systems = _systems(link)
    if system_id not in systems:
        raise ObsError(f"unknown system id {system_id}")
    obj, owner = systems[system_id]
    by_system, by_id = _planet_index(link, base)
    loc = util.loc()
    intel = _intel(link, country, obj, owner)
    owner_known = owner is not None and (owner == own_id or intel >= 1)

    lanes = _lanes(link, obj)
    hyperlanes = []
    for to, length in lanes:
        tname = ""
        if to in systems:
            tname = _system_name(link, base, to, systems[to][0])
        hyperlanes.append({"to": to, "name": tname, "length": length})

    starbase = None
    starbase_ids = _ids_ref(link, obj + GO_SB)
    if owner_known:
        for sb_id in starbase_ids:
            info = _starbase_info(link, base, sb_id)
            if info:
                info["owner_id"] = owner
                starbase = info
                break

    anomalies = {a["planet_id"]: a for a in _anomalies(link, base, country, by_id)}
    planets = []
    all_surveyed = True
    hidden = 0
    system_planets = by_system.get(system_id, [])
    auto = None
    if system_planets:
        auto = _auto_surveyed(link, country, obj, owner)
    for pid, p in system_planets:
        surveyed = _planet_surveyed(link, country, obj, p, auto, owner)
        all_surveyed = all_surveyed and surveyed
        pown = _u32(link, p + P_OWNER) & 0xFFFFFF
        if intel < 2 and not surveyed and pown != own_id:
            hidden += 1
            continue
        ckey = _key_of(link, _u64(link, p + P_CLASS), CLASS_KEY)
        row = {
            "id": pid,
            "planet_id": pid,
            "name": _pname(link, p + P_NAME),
            "class": ckey,
            "class_name": loc.get(ckey) if ckey else "",
            "size": _i32(link, p + P_SIZE),
            "surveyed": surveyed,
            "owner_id": pown if pown != 0xFFFFFF else None,
        }
        col = _u32(link, p + P_COLONY) & 0xFFFFFF
        if col != 0xFFFFFF:
            row["colony_id"] = col
        if surveyed:
            row["deposits"] = _planet_deposits(link, base, p, loc)
        an = anomalies.get(pid)
        if an:
            row["anomaly"] = {"key": an["key"], "name": an["name"]}
        planets.append(row)

    own_fleets = _owned_fleet_ids(link, country)
    fleet_rows = []
    for fid in _ids_ref(link, obj + GO_FLEET):
        own = fid in own_fleets
        if not own and intel < 3:
            continue
        f = _slot_obj(link, base, FLEET_DB, fid)
        if not f:
            continue
        cls = SHIP_CLASS_KEYS.get(_u8(link, f + F_CLASS), "none")
        fname = _pname(link, f + F_NAME)
        if not fname:
            try:
                fname = link._string(f + F_NAME + NAME_KEY)
            except ObsError:
                fname = ""
        frow = {
            "id": fid,
            "name": fname,
            "own": own,
            "ship_class": cls,
            "military_power": round(_i64(link, f + F_POWER) / 100000.0, 1),
            "in_combat": fleet_mod.fleet_in_combat(link, f),
        }
        if own:
            st = _u32(link, f + F_STANCE)
            if st < len(STANCES):
                frow["stance"] = STANCES[st]
        cs = fleet_mod.fleet_combat_stats(link, f)
        if cs is not None:
            frow["combat_stats"] = cs
        fleet_rows.append(frow)

    see_objects = intel >= 2 or (owner is not None and owner == own_id)
    megas, bypasses, rifts, debris = [], [], [], []
    mega_ids = _ids_ref(link, obj + GO_MEGA)
    if see_objects:
        for mid in mega_ids:
            m = _slot_obj(link, base, MEGA_DB, mid)
            if not m:
                continue
            mtype = _key_of(link, _u64(link, m + M_TYPE), TYPE_KEY)
            mrow = {"id": mid, "type": mtype,
                    "type_name": loc.get(mtype) if mtype else ""}
            mname = _pname(link, m + M_NAME)
            if mname:
                mrow["name"] = mname
            mown = _u32(link, m + M_OWNER) & 0xFFFFFF
            if mown != 0xFFFFFF:
                mrow["owner_id"] = mown
            mplanet = _u32(link, m + M_PLANET) & 0xFFFFFF
            if mplanet != 0xFFFFFF:
                mrow["planet_id"] = mplanet
            if _u8(link, m + M_DISMANTLE):
                mrow["dismantling"] = True
            megas.append(mrow)

        bypass_system = {}
        for other_sid, (other_obj, _o) in systems.items():
            for b in _ids_ref(link, other_obj + GO_BYPASS):
                bypass_system[b] = other_sid
        for bid in _ids_ref(link, obj + GO_BYPASS):
            b = _slot_obj(link, base, BYPASS_DB, bid)
            if not b:
                continue
            btype = _key_of(link, _u64(link, b + B_TYPE), BYPASS_TYPE_KEY)
            if not btype:
                btype = _key_of(link, _u64(link, b + B_TYPE), TYPE_KEY)
            to = []

            def add_to(other_bypass, to=to, bypass_system=bypass_system):
                other_sid = bypass_system.get(other_bypass & 0xFFFFFF)
                if other_sid is not None and other_sid != system_id and other_sid not in to:
                    to.append(other_sid)

            add_to(_u32(link, b + B_LINKED))
            for c in _ids_ref(link, b + B_ACTIVE_CONN):
                add_to(c)
            leads = []
            for tsid in to[:12]:
                tn = _system_name(link, base, tsid, systems[tsid][0]) if tsid in systems else ""
                leads.append({"id": tsid, "name": tn})
            bname = loc.get(btype) if btype else ""
            brow = {"id": bid, "type": btype, "active": bool(_u8(link, b + B_ACTIVE)),
                    "leads_to": leads}
            if bname and bname != btype:
                brow["type_name"] = bname
            if len(to) > 12:
                brow["leads_to_total"] = len(to)
            lock = _u32(link, b + B_LOCK) & 0xFFFFFF
            if lock != 0xFFFFFF:
                brow["locked_by"] = lock
            bypasses.append(brow)

        for rid in _ids_ref(link, obj + GO_RIFT):
            r = _slot_obj(link, base, RIFT_DB, rid)
            if not r:
                continue
            rtype = _key_of(link, _u64(link, r + R_TYPE), TYPE_KEY)
            rrow = {
                "id": rid, "type": rtype,
                "type_name": loc.get(rtype) if rtype else "",
                "name": _pname(link, r + R_NAME),
                "clues": _i32(link, r + R_CLUES),
                "difficulty": _i32(link, r + R_DIFF),
            }
            ex = _u32(link, r + R_EXPLORER) & 0xFFFFFF
            if ex != 0xFFFFFF:
                rrow["explorer_fleet_id"] = ex
            rrow["explorable_by_player"] = own_id in _ids_ref(link, r + R_EXPLORABLE)
            rifts.append(rrow)

        projects = _special_projects(link, base, country)
        debris_project = {}
        for pr in projects:
            did = pr.get("debris_id")
            if did is not None:
                debris_project[did] = pr["id"]
        for _slot, d in _db_slots(link, base, DEBRIS_DB, 65536):
            origin = _u32(link, d + D_COORD + COORD_ORIGIN) & 0xFFFFFF
            if origin != system_id:
                continue
            if _u8(link, d + D_KILLED):
                continue
            did = _u32(link, d + D_ID) & 0xFFFFFF
            drow = {"id": did}
            if did in debris_project:
                drow["project_id"] = debris_project[did]
            frm = _u32(link, d + D_FROM) & 0xFFFFFF
            if frm != 0xFFFFFF:
                drow["from_country_id"] = frm
            cty = _u32(link, d + D_COUNTRY) & 0xFFFFFF
            if cty != 0xFFFFFF:
                drow["country_id"] = cty
            debris.append(drow)

    sites = []
    for _slot, a in _db_slots(link, base, SITE_DB, 65536):
        ltype = _u32(link, a + A_LOC + META_TYPE)
        lid = _u32(link, a + A_LOC + META_ID)
        if _spatial_system(link, base, ltype, lid, by_id) != system_id:
            continue
        if own_id not in _ids_ref(link, a + A_VISIBLE):
            continue
        stype = _key_of(link, _u64(link, a + A_TYPE), TYPE_KEY)
        srow = {
            "id": _u32(link, a + A_ID) & 0xFFFFFF,
            "type": stype,
            "type_name": loc.get(stype) if stype else "",
            "chapter": _i32(link, a + A_INDEX),
            "clues": _i32(link, a + A_CLUES),
            "difficulty": _i32(link, a + A_DIFF),
            "locked": bool(_u8(link, a + A_LOCKED)),
        }
        if ltype == SPATIAL_PLANET:
            srow["planet_id"] = lid & 0xFFFFFF
        ex = _u32(link, a + A_EXCAVATOR) & 0xFFFFFF
        if ex != 0xFFFFFF:
            srow["excavator_fleet_id"] = ex
        sites.append(srow)

    projects_out = []
    for pr in _special_projects(link, base, country):
        if pr["location_type"] == INVALID:
            continue
        if _spatial_system(link, base, pr["location_type"], pr["location_id"],
                           by_id) != system_id:
            continue
        prow = {"id": pr["id"], "name": pr["name"], "kind": pr["kind"]}
        if "key" in pr:
            prow["key"] = pr["key"]
        if "days_left" in pr:
            prow["days_left"] = pr["days_left"]
        projects_out.append(prow)

    x, y = _coords(link, obj)
    star = _star_class(link, obj)
    try:
        initializer = link._string(obj + GO_INIT + 0x10)
    except ObsError:
        initializer = ""
    out = {
        "id": system_id,
        "system_id": system_id,
        "name": _system_name(link, base, system_id, obj),
        "key": initializer,
        "initializer": initializer,
        "star_class": star,
        "star_class_name": loc.get(star) if star else "",
        "x": x,
        "y": y,
        "intel": intel,
        "intel_name": INTEL_NAMES[intel],
        "owner_id": owner if owner_known else None,
        "owner_name": _country_name(link, base, owner) if owner_known else "",
        "surveyed": all_surveyed,
        "hyperlanes": hyperlanes,
        "lanes": [to for to, _length in lanes],
        "starbase": starbase,
        "starbase_ids": starbase_ids,
        "megastructure_ids": mega_ids,
        "planets": planets,
        "fleets": fleet_rows,
        "player_claims": _claims_by(link, obj, own_id),
    }
    if megas:
        out["megastructures"] = megas
    if bypasses:
        out["bypasses"] = bypasses
    if rifts:
        out["astral_rifts"] = rifts
    if debris:
        out["debris"] = debris
    if sites:
        out["archaeological_sites"] = sites
    if projects_out:
        out["special_projects"] = projects_out
    if hidden:
        out["unknown_planets"] = hidden
    out["note"] = ("owner derived from the outpost starbase's country; names via persistent "
                   "names; intel/survey gated by guarded engine calls")
    return out


def _planet_deposits(link, base, planet, loc):
    data = _u64(link, planet + P_DEPOSITS)
    n = _u32(link, planet + P_DEPOSITS_N)
    out = []
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 64:
        return out
    for i in range(n):
        did = _u32(link, data + i * 4) & 0xFFFFFF
        dep = _slot_obj(link, base, DEPOSIT_DB, did)
        if not dep:
            continue
        dptr = _u64(link, dep + D_TYPE)
        key = _key_of(link, dptr, TYPE_KEY)
        if not key:
            continue
        out.append({"key": key, "name": loc.get(key)})
    return out


def register(server, link):
    def overview(_args):
        try:
            return read_overview(link)
        except ObsError as e:
            raise ToolError(str(e))

    def gmap(args):
        try:
            center = args.get("center_system_id")
            jumps = args.get("jumps")
            return read_map(link, int(center) if center is not None else None,
                            3 if jumps is None else int(jumps))
        except ObsError as e:
            raise ToolError(str(e))

    def system(args):
        sid = args.get("system_id")
        if not isinstance(sid, int):
            raise ToolError("system_id is required")
        try:
            return read_system(link, sid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_galaxy_overview",
        "Galaxy overview (Layer 1): system and hyperlane totals, a topology_version, the "
        "player's capital and owned systems, per-intel-level system counts, surveyed / "
        "unsurveyed systems, unclaimed systems bordering the player's space, known empires "
        "with their visible system counts, and unresearched anomalies.",
        {"type": "object", "additionalProperties": False}, overview)
    server.add_tool(
        "stellaris_get_galaxy_map",
        "Galaxy map around a system (Layer 1.5): systems within `jumps` hyperlane jumps of "
        "center_system_id (default: the player's capital) as rows [id, name, x, y, owner_id, "
        "intel, jumps, flags] plus hyperlanes [a, b, length], owner names and legend. flags: "
        "S surveyed, C colonized, B starbase, F own fleet present, A unresearched anomaly, "
        "K claimed by the player, M megastructure, G bypass.",
        {"type": "object",
         "properties": {"center_system_id": {"type": "integer"},
                        "jumps": {"type": "integer", "minimum": 0, "maximum": 12}},
         "additionalProperties": False}, gmap)
    server.add_tool(
        "stellaris_get_system",
        "One star system (Layer 2): position, intel, owner, survey state, hyperlanes, "
        "starbase (level), planets (class/size/owner/colony, deposits when surveyed, "
        "anomaly), fleets (own always with stance, others with high intel) and, with medium "
        "intel or in own space, megastructures, bypasses, astral rifts and debris; visible "
        "archaeological sites and special projects, player_claims, unknown_planets.",
        {"type": "object",
         "properties": {"system_id": {"type": "integer"}},
         "required": ["system_id"], "additionalProperties": False}, system)
