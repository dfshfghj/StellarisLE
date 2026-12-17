"""Leaders (port of ref stellaris_bridge/leader_manager.cpp, full read parity).

Linux 4.5.2 runtime layout (verified by disassembling the 4.5.2 binary):

    TPdxRef<CLeader>::_pDatabase 0x5732978: slots +0x18 (16 bytes, object at +8),
        capacity +0x20
    CCountry (runtime = header offset - 0xC0):
        ruler u32 (TPdxRef)             country + 0x1AE0   (CCountry::GetRuler/D1)
        owned_leaders data / count      country + 0x2660 / +0x266C  (RepairLeaders,
                                                            CalcUsedLeaderCap)
        leader module pointer           country + 0x2A58   (AccessLeaderModule;
                                                            = type(0x2A38) + 0x20)
    CStandardLeaderCountryModule:
        pool CPdxArray {vptr@0x20, data@0x28, cap@0x30, count@0x34}  (u32 TPdxRef ids)
        enabled bool @0x50 (the Windows +0x50 "capacity" offset is a bool here; the
        overall leader cap is the sum of CLeaderClass::max_leaders (+0x184) from
        CLeaderClassDatabase, i.e. CCountry::CalcOverallLeaderCap at 0x23A3930)
    CLeader:
        id u32 0x20 (TPdxRef, low 24 bits are the canonical id)
        SLeaderName 0x28 -> CPersistentName 0x38 (key std::string 0x50,
                           vars data 0x38+0x48, count 0x38+0x54)
        gender u8 0xD0, species 0xD4, country 0xD8
        class (CLeaderDesign*) 0xE0 (key std::string +0x20)
        experience CFixedPoint i64 0xF0
        age u32 0x108
        location 0x110: type u8 +0, envoy/slot kind u32 +4 (0x114), target u32 +8
                        (0x118), i32 +0xC (0x11C)
        council location 0x120: type u8, target u32 +8 (0x128)  (IsOnCouncil)
        job (CJobType*) 0x6C8 (key +0x20), ethic (CEthic*) 0x6D0 (key +0x20)
        available_trait_selections i32 0x73C
        available_trait data 0x748 / count 0x754
        available_trait_2 data 0x760 / count 0x76C
        traits data 0x9A8 / count 0x9B4
        level i32 0x9D0, bonus_skill_level 0x9D4
        date (CGameDate) 0x9D8 (used as best-effort hire_date), leader_terms 0xC28

Trait key: CTrait CString at +0x138 -> std::string at +0x148.  Names are resolved with
SLeaderName::GetLocalizedLeaderName (0x1DB84C0, sret CString ABI) or
CPersistentName::BuildString; both are main-thread engine calls and guarded.
"""
from __future__ import annotations

import math

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

DB = 0x5732978
DB_SLOTS, DB_CAP = 0x18, 0x20

L_ID, L_GENDER, L_SPECIES, L_COUNTRY = 0x20, 0xD0, 0xD4, 0xD8
L_CLASS = 0xE0
L_XP = 0xF0
L_AGE = 0x108
L_ASSIGN, L_ASSIGN_KIND, L_ASSIGN_TARGET = 0x110, 0x114, 0x118
L_COUNCIL_LOC, L_COUNCIL_TARGET = 0x120, 0x128
L_JOB, L_ETHIC = 0x6C8, 0x6D0
L_SELECTIONS = 0x73C
L_OPTIONS, L_OPTIONS_COUNT = 0x748, 0x748 + 0xC
L_UPGRADES, L_UPGRADES_COUNT = 0x760, 0x760 + 0xC
L_TRAITS, L_TRAITS_COUNT = 0x9A8, 0x9A8 + 0xC
L_LEVEL = 0x9D0
L_HIRE_DATE = 0x9D8
L_NAME_OBJ = 0x38
L_NAME_KEY = 0x38 + 0x18
TRAIT_KEY = 0x148

C_RULER = 0x1AE0
C_OWNED_LEADERS = 0x2720 - 0xC0          # 0x2660 data pointer
C_OWNED_LEADERS_COUNT = 0x272C - 0xC0    # 0x266C count
C_LEADER_MODULE = 0x2AF8 - 0xC0 + 0x20   # 0x2A58 (type + 0x20)
MGR_POOL_DATA, MGR_POOL_COUNT = 0x28, 0x34
MGR_CAPACITY = 0x50                      # bool enabled on Linux (kept for reference)

LEADER_CLASS_DB = 0x572ECE8
DB_ARR, DB_COUNT = 0x50, 0x5C
CLASS_CAP = 0x184

FN_GET_LOCALIZED_LEADER_NAME = 0x1DB84C0
INVALID = 0xFFFFFFFF
LIMIT = 0x7FFFFFFFFFFF
HIRE_COST = 200.0

FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "leaders_l_english.yml", "megacorp_l_english.yml", "paragon_1_l_english.yml", "paragon_2_l_english.yml",
         "paragon_3_l_english.yml", "paragon_4_l_english.yml",
         "origins_l_english.yml", "civic_and_origin_concepts_l_english.yml",
         "name_lists/name_list_HUMAN1_l_english.yml",
         "name_lists/name_list_MAM4_l_english.yml",
         "name_lists/common_names_l_english.yml")
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _u8(link, a):
    b = link.read_bytes(a, 1)
    return b[0] if b else 0


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _i32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little", signed=True)


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _valid_ptr(p):
    return 0x10000 < p < LIMIT


def _localize(loc, key):
    if not key:
        return ""
    return loc.get(key)


def _var_text(loc, key):
    name = loc.get(key)
    if name != key:
        return name
    for prefix in (":", "_CHR_"):
        at = key.find(prefix)
        if at >= 0:
            return key[at + len(prefix):]
    if key.startswith("NAME_"):
        return key[5:]
    return key


def _strip_name_tags(name):
    """Drop '&!' grammar tag lists the way ref StripNameTags does."""
    out = name
    at = out.find("&!")
    while at >= 0:
        end = at + 2
        while end < len(out) and (out[end].isalnum() or out[end] in "_,"):
            end += 1
        out = out[:at] + out[end:]
        at = out.find("&!", at)
    return out


def _engine_localized_name(link, p):
    try:
        return util._call_string(link, FN_GET_LOCALIZED_LEADER_NAME, p + L_NAME_OBJ, 0)
    except ObsError:
        return ""


def _leader_name(link, loc, p):
    """Key plus the localized name, with the ref's variable-array fallback."""
    key = link._string(p + L_NAME_KEY)
    name = ""
    if 0x10000 < p < LIMIT:
        name = _engine_localized_name(link, p)
        if not name or name == key:
            pn = util.persistent_name(link, p + L_NAME_OBJ)
            if pn and pn != key:
                name = pn
    if not name or name == key:
        obj = p + L_NAME_OBJ
        data = _u64(link, obj + 0x48)
        count = _u32(link, obj + 0x54)
        parts = []
        if _valid_ptr(data) and 0 < count <= 4:
            for i in range(count):
                val = _u64(link, data + i * 0x40 + 0x38)
                if val < 0x10000:
                    continue
                vkey = link._string(val + 0x18)
                if vkey:
                    parts.append(_var_text(loc, vkey))
        if len(parts) == 2:
            text = parts[0] + " " + parts[1]
            if any(ord(c) > 127 for c in text):
                text = parts[1] + parts[0]
            name = text
        elif len(parts) == 1:
            name = parts[0]
    if not name:
        name = loc.get(key) if key else ""
    return key, _strip_name_tags(name)


def _read_trait_array(link, loc, p, field, count_field):
    traits = []
    data = _u64(link, p + field)
    count = _u32(link, p + count_field)
    if not _valid_ptr(data) or not 0 < count <= 16:
        return traits
    for i in range(min(count, 16)):
        t = _u64(link, data + i * 8)
        if not _valid_ptr(t):
            continue
        key = link._string(t + TRAIT_KEY)
        if not key:
            continue
        if "_3" in key:
            tier = 3
        elif "_2" in key:
            tier = 2
        else:
            tier = 1
        traits.append({"key": key, "name": _localize(loc, key), "tier": tier})
    return traits


def _round2(raw):
    """CFixedPoint (1/100000) -> rounded double with 2 decimals (ref rounding)."""
    if raw >= 0:
        return math.floor(raw / 1000.0 + 0.5) / 100.0
    return -math.floor(-raw / 1000.0 + 0.5) / 100.0


def _assignment(assign, class_key, is_councilor, is_ruler):
    if is_ruler:
        return "ruler", "总统", True
    if assign == 0:
        return "unassigned", "未指派", is_councilor
    if assign == 1:
        return "governor", ("国务卿" if is_councilor else "星区总督"), is_councilor
    if assign == 2:
        return "fleet", ("首席科学家" if class_key == "scientist" else "舰队司令"), is_councilor
    if assign == 3:
        return "army", "陆军将领", is_councilor
    if assign == 6:
        return "council", "内阁官员", True
    if assign == 8:
        return "envoy", "特使", is_councilor
    return "unknown", "领袖", is_councilor


def leader_db_info(link, base):
    db = _u64(link, base + DB)
    if db < 0x10000:
        return 0, 0, 0
    arr = _u64(link, db + DB_SLOTS)
    cap = _u32(link, db + DB_CAP)
    if not _valid_ptr(arr) or not 0 < cap <= 65536:
        return 0, 0, 0
    return db, arr, cap


def find_leader_ptr(link, dbt, leader_id):
    """(object ptr, raw TPdxRef id) for a leader id (raw or low-24-bit canonical)."""
    _db, arr, cap = dbt
    if not arr or not cap:
        return 0, 0
    want = int(leader_id)
    if want in (0, INVALID):
        return 0, 0

    def matches(raw):
        return raw == want or (raw & 0xFFFFFF) == (want & 0xFFFFFF)

    seen = set()
    for idx in (want & 0xFFFF, want & 0xFFFFFF):
        if idx in seen or idx >= cap:
            continue
        seen.add(idx)
        p = _u64(link, arr + idx * 16 + 8)
        if _valid_ptr(p):
            raw = _u32(link, p + L_ID)
            if matches(raw):
                return p, raw
    for i in range(min(cap, 4096)):
        if i in seen:
            continue
        p = _u64(link, arr + i * 16 + 8)
        if not _valid_ptr(p):
            continue
        raw = _u32(link, p + L_ID)
        if matches(raw):
            return p, raw
    return 0, 0


def read_leader(link, p, raw_id, ruler_raw, loc):
    """Full leader record (ref HiredLeaderDetail shape plus legacy aliases)."""
    name_key, name = _leader_name(link, loc, p)

    cls = _u64(link, p + L_CLASS)
    class_key = link._string(cls + 0x20) if _valid_ptr(cls) else ""
    class_name = _localize(loc, class_key)

    job_ptr = _u64(link, p + L_JOB)
    bg_key = link._string(job_ptr + 0x20) if _valid_ptr(job_ptr) else ""
    bg_name = _localize(loc, "job_" + bg_key) if bg_key else ""

    ethic_ptr = _u64(link, p + L_ETHIC)
    ethic_key = link._string(ethic_ptr + 0x20) if _valid_ptr(ethic_ptr) else ""
    ethic_name = _localize(loc, ethic_key)

    level = _u32(link, p + L_LEVEL) & 0xFFFFFFFF
    experience = _round2(_i64(link, p + L_XP))
    age = _u32(link, p + L_AGE)
    gender = _u8(link, p + L_GENDER)
    species_id = _u32(link, p + L_SPECIES) & 0xFFFFFF

    assign = _u8(link, p + L_ASSIGN)
    assign_kind = _u32(link, p + L_ASSIGN_KIND)
    target = _u32(link, p + L_ASSIGN_TARGET)
    hire_date = _u32(link, p + L_HIRE_DATE)

    is_ruler = bool(ruler_raw) and (
        raw_id == ruler_raw or (raw_id & 0xFFFFFF) == (ruler_raw & 0xFFFFFF))
    council_loc_type = _u8(link, p + L_COUNCIL_LOC)
    council_loc_target = _u32(link, p + L_COUNCIL_TARGET)
    on_council_loc = council_loc_type == 9 and council_loc_target != INVALID
    is_councilor = bool(assign == 6 or is_ruler or on_council_loc)
    assign_name, title, is_councilor = _assignment(assign, class_key, is_councilor, is_ruler)

    traits = _read_trait_array(link, loc, p, L_TRAITS, L_TRAITS_COUNT)
    options = _read_trait_array(link, loc, p, L_OPTIONS, L_OPTIONS_COUNT)
    upgrades = _read_trait_array(link, loc, p, L_UPGRADES, L_UPGRADES_COUNT)
    selections = _i32(link, p + L_SELECTIONS)
    has_unspent = selections > 0 and (bool(options) or bool(upgrades))

    lid = raw_id & 0xFFFFFF
    return {
        "id": lid,
        "name": name if name else name_key,
        "name_key": name_key,
        "title": title,
        "class": class_key,
        "class_name": class_name,
        "background_job": bg_key,
        "background_job_name": bg_name,
        "level": level,
        "experience": experience,
        "age": age,
        "ethic": ethic_key,
        "ethic_name": ethic_name,
        "assignment_type": assign_name,
        "target_id": target,
        "hire_date": hire_date,
        "is_councilor": bool(is_councilor),
        "has_unspent_trait_points": bool(has_unspent),
        "traits": traits,
        "trait_selections_available": selections,
        "trait_options": options,
        "trait_upgrade_options": upgrades,
        # legacy aliases kept for compatibility with the earlier Linux output
        "leader_id": lid,
        "class_key": class_key,
        "assignment_type_id": assign,
        "assignment_kind": assign_kind,
        "gender": gender,
        "species_id": species_id,
        "tier": 0,
    }


def read_leader_by_id(link, dbt, leader_id, ruler_raw, loc):
    p, raw = find_leader_ptr(link, dbt, leader_id)
    if not p:
        return None
    try:
        return read_leader(link, p, raw, ruler_raw, loc)
    except ObsError:
        return None


def _summary(link, base, country, hired):
    total = None
    cnt = _u32(link, country + C_OWNED_LEADERS_COUNT)
    data = _u64(link, country + C_OWNED_LEADERS)
    if _valid_ptr(data) and cnt <= 4096:
        total = cnt
    if total is None:
        total = len(hired)

    mgr = _u64(link, country + C_LEADER_MODULE)
    pool_count = 0
    pool_data = 0
    if _valid_ptr(mgr):
        pool_data = _u64(link, mgr + MGR_POOL_DATA)
        n = _u32(link, mgr + MGR_POOL_COUNT)
        if 0 <= n <= 4096:
            pool_count = n
    else:
        mgr = 0

    capacity = 0
    try:
        db = _u64(link, base + LEADER_CLASS_DB)
        if _valid_ptr(db):
            arr = _u64(link, db + DB_ARR)
            n = _u32(link, db + DB_COUNT)
            if _valid_ptr(arr) and 0 < n <= 64:
                s = 0
                ok = True
                for i in range(n):
                    cp = _u64(link, arr + i * 8)
                    if not _valid_ptr(cp):
                        ok = False
                        break
                    s += _u32(link, cp + CLASS_CAP)
                if ok:
                    capacity = s
    except ObsError:
        capacity = 0

    has_unspent = any(d.get("has_unspent_trait_points") for d in hired)
    return {
        "total_hired": total,
        "leader_capacity": capacity,
        "pool_count": pool_count,
        "has_unspent_trait_points": bool(has_unspent),
    }, mgr, pool_data, pool_count


def _pool_candidates(link, dbt, loc, ruler_raw, mgr, pool_data, pool_count):
    out = []
    if not _valid_ptr(mgr) or not _valid_ptr(pool_data):
        return out
    if not 0 < pool_count <= 4096:
        return out
    for i in range(min(pool_count, 64)):
        raw = _u32(link, pool_data + i * 4)
        if raw in (0, INVALID):
            continue
        p, raw_id = find_leader_ptr(link, dbt, raw)
        if not p:
            continue
        try:
            d = read_leader(link, p, raw_id, ruler_raw, loc)
        except ObsError:
            continue
        if not d["class"]:
            continue
        out.append({
            "id": d["id"],
            "name": d["name"],
            "name_key": d["name_key"],
            "class": d["class"],
            "class_name": d["class_name"],
            "level": d["level"],
            "age": d["age"],
            "hire_cost": HIRE_COST,
            "ethic": d["ethic"],
            "ethic_name": d["ethic_name"],
        })
    return out


def read_leaders_summary(link):
    """Light summary for get_status: no localized-name engine calls."""
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    base = int(link.status()["base"], 16)
    ruler_raw = _u32(link, country + C_RULER)
    data = _u64(link, country + C_OWNED_LEADERS)
    count = _u32(link, country + C_OWNED_LEADERS_COUNT)
    total = count if (_valid_ptr(data) and count <= 4096) else 0
    mgr = _u64(link, country + C_LEADER_MODULE)
    pool_count = 0
    if _valid_ptr(mgr):
        n = _u32(link, mgr + MGR_POOL_COUNT)
        if 0 <= n <= 4096:
            pool_count = n
    capacity = 0
    try:
        db = _u64(link, base + LEADER_CLASS_DB)
        if _valid_ptr(db):
            arr = _u64(link, db + DB_ARR)
            n = _u32(link, db + DB_COUNT)
            if _valid_ptr(arr) and 0 < n <= 64:
                s = 0
                ok = True
                for i in range(n):
                    cp = _u64(link, arr + i * 8)
                    if not _valid_ptr(cp):
                        ok = False
                        break
                    s += _u32(link, cp + CLASS_CAP)
                if ok:
                    capacity = s
    except ObsError:
        capacity = 0
    has_unspent = False
    dbt = leader_db_info(link, base)
    if _valid_ptr(data) and 0 < count <= 4096:
        for i in range(min(count, 256)):
            raw = _u32(link, data + i * 4)
            if raw in (0, INVALID) or (raw & 0xFFFFFF) == (ruler_raw & 0xFFFFFF):
                continue
            p, _raw = find_leader_ptr(link, dbt, raw)
            if not p:
                continue
            sel = _i32(link, p + L_SELECTIONS)
            if sel > 0 and (_u32(link, p + L_OPTIONS_COUNT) > 0
                            or _u32(link, p + L_UPGRADES_COUNT) > 0):
                has_unspent = True
                break
    return {
        "total_hired": total,
        "leader_capacity": capacity,
        "pool_count": pool_count,
        "has_unspent_trait_points": has_unspent,
    }


def read_leaders(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    base = int(link.status()["base"], 16)
    loc = _loc()
    dbt = leader_db_info(link, base)
    ruler_raw = _u32(link, country + C_RULER)

    data = _u64(link, country + C_OWNED_LEADERS)
    count = _u32(link, country + C_OWNED_LEADERS_COUNT)
    hired = []
    if _valid_ptr(data) and 0 < count <= 4096:
        for i in range(min(count, 256)):
            raw = _u32(link, data + i * 4)
            if raw in (0, INVALID):
                continue
            try:
                d = read_leader_by_id(link, dbt, raw, ruler_raw, loc)
            except ObsError:
                d = None
            if d is not None:
                hired.append(d)

    summary, mgr, pool_data, pool_count = _summary(link, base, country, hired)
    pool = _pool_candidates(link, dbt, loc, ruler_raw, mgr, pool_data, pool_count)

    return {
        "summary": summary,
        "hired_leaders": hired,
        "pool_candidates": pool,
        "count": len(hired),
        "leaders": hired,
    }


def register(server, link):
    def handler(_args):
        try:
            return read_leaders(link)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_leaders",
        "Player leaders with full detail: summary (total_hired, leader_capacity, "
        "pool_count, has_unspent_trait_points), hired_leaders (id, localized name, "
        "name_key, title, class, background job, level, experience, age, ethic, "
        "assignment_type/target_id, hire_date, is_councilor, traits and level-up trait "
        "options/upgrades) and the recruitment pool_candidates (id, name, class, level, "
        "age, hire_cost, ethic).",
        {"type": "object", "additionalProperties": False}, handler)
