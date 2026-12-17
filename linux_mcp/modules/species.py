"""Species (full port of ref stellaris_bridge/species_manager.cpp read subset).

Linux 4.5.2 layouts (see HANDOFF §3.9/§3.15):
    TPdxRef<CSpecies>::_pDatabase 0x5732598: slots +0x18 (16 bytes, object at +8),
        slot count +0x20, live objects +0x24
    CSpecies: id 0x10 (TPdxRef raw, id in low 24 bits), base_ref 0x38,
        name (CPersistentName) 0x48, plural 0xA0, adjective 0xF8,
        portrait (CString) 0x180, traits (CTraitSet) 0x1B0
    CPersistentName key: CString at field+0x8 -> std::string text at field+0x18
    CString portrait: std::string text at 0x180+0x10 (0x190)
    CTraitSet: data 0x10, count 0x1C; CTrait key std::string at trait+0x148
    CCountry runtime offsets (header -0xC0): founder_species_ref 0x153C,
        built_species_ref 0x1558, owned_planets 0x2690 (data@0/count@+0xC),
        species_templates_ref 0x3648 (data@0/count@+0xC)
    CSpeciesRightsModule: primary 0x20 / built 0xE8 / default 0x1B0 /
        map entries 0x278 + mask 0x284 + overflow 0x288, stride 0xD8
    Rights category databases: TGameDatabase ptr at base + RVA, items +0x50,
        count +0x5C; right type key std::string at type+0x20
    CCountry::CalcAllPops RVA 0x23A2BF0
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import actions_empire, util

DB = 0x5732598
S_ID, S_BASE, S_NAME = 0x10, 0x38, 0x48
S_PLURAL, S_ADJ, S_PORTRAIT, S_TRAITS = 0xA0, 0xF8, 0x180, 0x1B0
S_NAME_KEY = S_NAME + 0x18
S_PLURAL_KEY = S_PLURAL + 0x18
S_ADJ_KEY = S_ADJ + 0x18
S_PORTRAIT_TEXT = S_PORTRAIT + 0x10
TRAIT_KEY = 0x148
TS_DATA, TS_COUNT = 0x10, 0x1C
C_FOUNDER = 0x153C
C_BUILT = 0x1558
C_OWNED_PLANETS = 0x2690
C_SPECIES_TEMPLATES = 0x3648
C_RIGHTS_MODULE = 0x2A80
FN_CALC_ALL_POPS = 0x23A2BF0
INVALID = 0xFFFFFFFF
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "prescripted_l_english.yml",
         "name_lists/common_names_l_english.yml",
         "name_lists/prescripted_countries_names_l_english.yml")
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _string(link, addr):
    try:
        return link._string(addr)
    except ObsError:
        return ""


def _printable(text):
    return bool(text) and len(text) <= 128 and all(32 <= ord(ch) <= 126 for ch in text)


def _portrait(link, sp):
    # CSpecies::portrait is a CString object at +0x180; its std::string text is at +0x10.
    # Fall back to a direct std::string read at +0x180 in case the layout differs.
    for off in (S_PORTRAIT_TEXT, S_PORTRAIT):
        text = _string(link, sp + off)
        if _printable(text):
            return text
    return ""


def _species_db(link, base):
    db = util.u64(link, base + DB)
    if db < 0x10000:
        raise ObsError("species database is null")
    arr = util.u64(link, db + 0x18)
    cap = util.u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 8192:
        raise ObsError("species database array is not available")
    return db, arr, cap


def _slot(link, arr, i):
    p = util.u64(link, arr + i * 16 + 8)
    return p if p > 0x10000 else 0


def _find_species(link, arr, cap, species_id):
    idx = int(species_id) & 0xFFFFFF
    limit = min(cap, 1024)
    if idx < limit:
        p = _slot(link, arr, idx)
        if p and (util.u32(link, p + S_ID) & 0xFFFFFF) == idx:
            return p
    for i in range(limit):
        p = _slot(link, arr, i)
        if p and (util.u32(link, p + S_ID) & 0xFFFFFF) == idx:
            return p
    return 0


def _count_db_species(link, arr, cap):
    n = 0
    for i in range(min(cap, 1024)):
        p = _slot(link, arr, i)
        if p and util.u32(link, p + S_ID) != INVALID:
            n += 1
    return n


def _rights_module(link, country):
    try:
        module = link.invoke(actions_empire.FN_ACCESS_RIGHTS, country)
        if module > 0x10000:
            return module
    except ObsError:
        pass
    try:
        module = util.u64(link, country + C_RIGHTS_MODULE)
        if module > 0x10000:
            return module
    except ObsError:
        pass
    return 0


def _lookup_rights(link, module, country, sp, depth=0):
    """(rights configuration ptr, is_specific) - direct-read port of
    CSpeciesRightsModule::CalcSpeciesRights / ref LookupSpeciesRights, including the
    base-species fallback for templates/subspecies without their own configuration."""
    if not module or not sp:
        return 0, False
    raw_id = util.u32(link, sp + S_ID)
    if raw_id == INVALID:
        return 0, False
    if raw_id == util.u32(link, country + C_FOUNDER):
        return module + actions_empire.RIGHT_PRIMARY, True
    if raw_id == util.u32(link, country + C_BUILT):
        return module + actions_empire.RIGHT_BUILT, True
    entries = util.u64(link, module + actions_empire.RIGHT_MAP_ENTRIES)
    mask = util.u32(link, module + actions_empire.RIGHT_MAP_MASK)
    overflow = util.u8(link, module + actions_empire.RIGHT_MAP_OVERFLOW)
    if 0x10000 < entries < 0x7FFFFFFFFFFF and mask < 0x10000 and overflow < 256:
        for i in range(min(mask + overflow + 1, 100000)):
            e = entries + i * actions_empire.RIGHT_MAP_STRIDE
            if util.u8(link, e + 4) in (0, 0xFF):
                continue
            if util.u32(link, e + 8) == raw_id:
                return e + 0x10, True
    base_ref = util.u32(link, sp + S_BASE)
    if base_ref != INVALID and (base_ref & 0xFFFFFF) != (raw_id & 0xFFFFFF) and depth < 8:
        base_sp, _raw = util.ref_lookup(link, "species", base_ref)
        if base_sp:
            cfg, _specific = _lookup_rights(link, module, country, base_sp, depth + 1)
            return cfg, False
    return module + actions_empire.RIGHT_DEFAULT, False


def _read_rights(link, module, country, sp):
    rloc = util.loc()
    rights = {}
    max_change = 0
    cfg = 0
    if module and sp:
        cfg, _specific = _lookup_rights(link, module, country, sp)
    for cat, (_tag, field, changed, _rva) in actions_empire.RIGHT_CATEGORIES.items():
        key = ""
        if cfg:
            type_obj = util.u64(link, cfg + field)
            if type_obj > 0x10000:
                key = _string(link, type_obj + 0x20)
            if changed:
                h = util.u32(link, cfg + changed)
                if h > max_change:
                    max_change = h
        rights[cat] = {"key": key, "name": rloc.get(key) if key else ""}
    cur_hour = util.gs_hours(link)
    if max_change > 0 and cur_hour > 0 and cur_hour < max_change:
        rights["cooldown_remaining_days"] = (max_change - cur_hour) // 24
    else:
        rights["cooldown_remaining_days"] = 0
    return rights


def _trait_objects(link, sp):
    out = []
    set_addr = sp + S_TRAITS
    data = util.u64(link, set_addr + TS_DATA)
    n = util.u32(link, set_addr + TS_COUNT)
    if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 64:
        for i in range(n):
            t = util.u64(link, data + i * 8)
            if t > 0x10000:
                out.append(t)
    return out


def _read_traits(link, sp, loc):
    traits = []
    for t in _trait_objects(link, sp):
        key = _string(link, t + TRAIT_KEY)
        if not key:
            continue
        traits.append({"key": key, "name": loc.get(key)})
    return traits


def _rights_catalog(link, base):
    rloc = util.loc()
    catalog = {}
    for cat, (_tag, _field, _changed, rva) in actions_empire.RIGHT_CATEGORIES.items():
        db = util.u64(link, base + rva)
        if db < 0x10000:
            continue
        arr = util.u64(link, db + 0x50)
        n = util.u32(link, db + 0x5C)
        if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 100000:
            continue
        opts = []
        for i in range(min(n, 100)):
            p = util.u64(link, arr + i * 8)
            if p < 0x10000:
                continue
            key = _string(link, p + 0x20)
            if key:
                opts.append({"key": key, "name": rloc.get(key)})
        if opts:
            catalog[cat] = opts
    return catalog


def _calc_all_pops(link, country):
    try:
        raw = link.invoke(FN_CALC_ALL_POPS, country) & 0xFFFFFFFF
    except ObsError:
        return 0
    if raw >= 0x80000000:
        raw -= 0x100000000
    return raw if raw > 0 else 0


def _colonies_count(link, base, country):
    try:
        data = util.u64(link, country + C_OWNED_PLANETS)
        cnt = util.u32(link, country + C_OWNED_PLANETS + 0xC)
        if 0 <= cnt < 10000 and (cnt == 0 or 0x10000 < data < 0x7FFFFFFFFFFF):
            return cnt
    except ObsError:
        pass
    try:
        db = util.u64(link, base + util.COLONY_DB)
        if db < 0x10000:
            return 0
        arr = util.u64(link, db + 0x18)
        cap = util.u32(link, db + 0x20)
        if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
            return 0
        n = 0
        for i in range(min(cap, 4096)):
            p = util.u64(link, arr + i * 16 + 8)
            if p > 0x10000 and util.u32(link, p + 0x10) != INVALID:
                n += 1
        return n
    except ObsError:
        return 0


def _owned_templates(link, country):
    out = []
    seen = set()
    try:
        data = util.u64(link, country + C_SPECIES_TEMPLATES)
        cnt = util.u32(link, country + C_SPECIES_TEMPLATES + 0xC)
        if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < cnt < 256:
            return out
        buf = link.read_bytes(data, cnt * 4)
        for t in range(min(cnt, len(buf) // 4)):
            tsid = int.from_bytes(buf[t * 4:t * 4 + 4], "little")
            if tsid != INVALID and tsid not in seen:
                seen.add(tsid)
                out.append(tsid)
    except ObsError:
        pass
    return out


def read_species(link, mode="empire", species_id=None):
    base = util.base_addr(link)
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    db, arr, cap = _species_db(link, base)

    founder_raw = util.u32(link, country + C_FOUNDER)
    founder_low = founder_raw & 0xFFFFFF
    founder_sp = 0
    founder_name = ""
    if founder_raw != INVALID:
        founder_sp = _find_species(link, arr, cap, founder_raw)
        if founder_sp:
            fkey = _string(link, founder_sp + S_NAME_KEY)
            if fkey:
                founder_name = _loc().get(fkey)

    galaxy_mode = isinstance(mode, str) and mode == "galaxy"
    right_module = _rights_module(link, country)

    selected = []
    seen = set()

    def add(p):
        if p and p not in seen:
            seen.add(p)
            selected.append(p)

    if species_id is not None:
        sp = _find_species(link, arr, cap, species_id)
        if sp:
            add(sp)
    elif galaxy_mode:
        for i in range(min(cap, 1024)):
            p = _slot(link, arr, i)
            if p and util.u32(link, p + S_ID) != INVALID:
                add(p)
    else:
        if founder_sp:
            add(founder_sp)
        owned = _owned_templates(link, country)
        owned_set = set(owned)
        for i in range(min(cap, 1024)):
            p = _slot(link, arr, i)
            if not p:
                continue
            sid = util.u32(link, p + S_ID)
            if sid == INVALID or sid == founder_raw:
                continue
            base_raw = util.u32(link, p + S_BASE)
            is_template = base_raw != INVALID and base_raw != sid
            include = False
            if is_template:
                include = sid in owned_set
            elif right_module:
                _cfg, specific = _lookup_rights(link, right_module, country, p)
                include = specific
            if include:
                add(p)
        for tsid in owned:
            if tsid == founder_raw:
                continue
            p = _find_species(link, arr, cap, tsid)
            if p:
                add(p)

    nloc = _loc()
    tloc = util.loc()
    species = []
    for sp in selected:
        raw_sid = util.u32(link, sp + S_ID)
        sid = raw_sid & 0xFFFFFF
        base_raw = util.u32(link, sp + S_BASE)
        base_low = base_raw & 0xFFFFFF
        raw_name = _string(link, sp + S_NAME_KEY)
        raw_plural = _string(link, sp + S_PLURAL_KEY)
        raw_adj = _string(link, sp + S_ADJ_KEY)
        is_founder = raw_sid == founder_raw
        species.append({
            "species_id": sid,
            "base_species_id": base_low if base_low != 0xFFFFFF else None,
            "is_template": base_raw != INVALID and base_raw != raw_sid,
            "key": raw_name,
            "name_key": raw_name,
            "name": nloc.get(raw_name),
            "plural": nloc.get(raw_plural),
            "adjective": nloc.get(raw_adj),
            "class": _portrait(link, sp),
            "is_founder": is_founder,
            "founder": is_founder,
            "traits": _read_traits(link, sp, tloc),
            "rights": _read_rights(link, right_module, country, sp),
        })

    try:
        live = util.u32(link, db + 0x24)
    except ObsError:
        live = 0
    if not 0 < live < 100000:
        live = _count_db_species(link, arr, cap)

    return {
        "success": True,
        "mode": "galaxy" if galaxy_mode else "empire",
        "founder_species_id": founder_low,
        "founder_species_name": founder_name,
        "total_empire_pops": _calc_all_pops(link, country),
        "empire_colonies_count": _colonies_count(link, base, country),
        "total_species_in_galaxy": live,
        "species_count": len(species),
        "count": len(species),
        "species": species,
        "available_rights_catalog": _rights_catalog(link, base),
    }


def register(server, link):
    def handler(args):
        mode = args.get("mode")
        sid = args.get("species_id")
        if isinstance(sid, bool) or not isinstance(sid, int) or sid < 0:
            sid = None
        try:
            return read_species(link, mode if isinstance(mode, str) else "empire", sid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_species",
        "Species details in the player's empire (default) or across the galaxy: founder and "
        "owned species, ids, name/plural/adjective, portrait class, traits, 9-category rights "
        "with cooldown days, empire pop/colony counts and the available rights catalog. "
        "Optional mode ('empire'|'galaxy') and species_id to select one species.",
        {"type": "object",
         "properties": {"mode": {"type": "string", "enum": ["empire", "galaxy"]},
                        "species_id": {"type": "integer"}},
         "additionalProperties": False}, handler)
