"""Ship component catalogue (port of ref stellaris_bridge/ship_designer.cpp read path).

Linux 4.5.2 layout (live-verified):
    CShipDesignTemplatesDatabase::_pInstance  0x57A7A90
    database array/count: +0x20/+0x2C (engine variant; +0x50/+0x5C is tried too)
    CComponentSet: key CString body +0x18, display name +0x50, icon +0x80,
                   template vector data +0xB8, count +0xC4
    CComponentTemplate: key +0x1B0, size_kind / size_enum +0x1E0,
                        type_kind +0x1E1, power i64 fixed +0x2A8,
                        component set +0x828
    Linux vptrs (base + rva): CWeaponComponentTemplate 0x522B8A8,
        CUtilityComponentTemplate 0x522B950, CStrikeCraftComponentTemplate 0x522BA50
    CWeaponComponentTemplate (all fixed-point i64, value / 100000):
        min windup 0x1180, delta windup 0x1188, cooldown 0x1190, range 0x1198,
        min range 0x11A0, accuracy 0x11A8, tracking 0x11B0, firing arc 0x11C0,
        min damage 0x11C8, delta damage 0x11D0, hull mult 0x11D8, armor mult 0x11E0,
        shield mult 0x11E8, armor pen 0x11F0, shield pen 0x11F8,
        size damage factor 0x1200, aoe damage 0x1218, aoe range 0x1228
    CStrikeCraftComponentTemplate: craft_count i32 0x1178, cooldown 0x1188,
        engagement range 0x1198, accuracy 0x11A8, tracking 0x11B0,
        damage min 0x1200, damage second field 0x1208
    CUtilityComponentTemplate: sensor_range i32 0x1178, hyperlane_range i32 0x117C,
        ship_behavior CString body 0x1198; embedded CStaticModifier (CModifier) at
        +0x2B0: entries data +0x38, count +0x44, 16-byte entries
        {value i64 fixed @0, modifier type i32 @8}

Unlock validation uses the engine's CComponentTemplate::CanBeBuiltBy(CCountry&,
EDesignOwner) 0x22F4310 (bool return in al). Calls are guarded: on ObsError the
result is null and the unlocked_only filter is skipped rather than dropping sets.
The template exposes no build-cost table; cost is reported as null.
"""
from __future__ import annotations

import os
import re

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

DB = 0x57A7A90
ARR_CANDIDATES = ((0x20, 0x2C), (0x50, 0x5C))
SET_KEY, SET_NAME, SET_ICON = 0x18, 0x50, 0x80
SET_VEC, SET_COUNT = 0xB8, 0xC4
TMPL_KEY = 0x1B0
TMPL_SIZE_ENUM, TMPL_TYPE_KIND = 0x1E0, 0x1E1
TMPL_POWER = 0x2A8

VT_WEAPON = 0x522B8A8
VT_UTILITY = 0x522B950
VT_STRIKE = 0x522BA50

# CWeaponComponentTemplate (Linux offsets; Windows ref is +0x50)
W_MIN_WINDUP, W_DELTA_WINDUP = 0x1180, 0x1188
W_COOLDOWN, W_RANGE, W_MIN_RANGE = 0x1190, 0x1198, 0x11A0
W_ACCURACY, W_TRACKING = 0x11A8, 0x11B0
W_MIN_DAMAGE, W_DELTA_DAMAGE = 0x11C8, 0x11D0
W_HULL_MULT, W_ARMOR_MULT, W_SHIELD_MULT = 0x11D8, 0x11E0, 0x11E8
W_SHIELD_PEN, W_ARMOR_PEN = 0x11F8, 0x11F0
W_FIRING_ARC = 0x11C0
W_SIZE_DAMAGE_FACTOR = 0x1200
W_AOE_DAMAGE, W_AOE_RANGE = 0x1218, 0x1228

# CStrikeCraftComponentTemplate
S_CRAFT_COUNT = 0x1178
S_COOLDOWN, S_RANGE = 0x1188, 0x1198
S_ACCURACY, S_TRACKING = 0x11A8, 0x11B0
S_MIN_DAMAGE, S_SECOND_DAMAGE = 0x1200, 0x1208

# CUtilityComponentTemplate
U_SENSOR_RANGE, U_HYPERLANE_RANGE = 0x1178, 0x117C
U_BEHAVIOR = 0x1198  # CString body (CString object at +0x1188)
U_MODIFIER = 0x2B0
MOD_DATA, MOD_COUNT = 0x38, 0x44
MOD_STRIDE = 16
MOD_TYPE_OFF = 8

FN_CAN_BE_BUILT_BY = 0x22F4310
OWNER_COUNTRY = 0

MODIFIER_NAMES = {
    30: "hull_add", 34: "hull_regen", 36: "armor_add", 41: "armor_regen",
    46: "shield_add", 51: "shield_regen", 59: "weapon_range_mult",
    64: "fire_rate_mult", 73: "evasion_add", 74: "evasion_mult",
    75: "accuracy_add", 79: "base_speed_mult", 80: "speed_mult",
}
SIZE_BY_ENUM = {
    1: "small", 2: "medium", 3: "large", 4: "torpedo", 5: "extra_large",
    6: "titanic", 7: "planet_killer", 8: "hangar", 9: "aux",
}
SHIP_SIZES = [
    "corvette", "frigate", "destroyer", "cruiser", "battleship", "titan",
    "colossus", "juggernaut", "military_station_small", "ion_cannon",
]
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "ship_browser_l_english.yml", "ship_sections_l_english.yml")
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _str(link, addr):
    if not addr or addr < 0x10000:
        return ""
    try:
        return link._string(addr)
    except Exception:
        return ""


def _u32(link, a):
    try:
        raw = link.read_bytes(a, 4)
        return int.from_bytes(raw, "little") if len(raw) == 4 else 0
    except Exception:
        return 0


def _i32(link, a):
    try:
        raw = link.read_bytes(a, 4)
        return int.from_bytes(raw, "little", signed=True) if len(raw) == 4 else 0
    except Exception:
        return 0


def _u64(link, a):
    try:
        raw = link.read_bytes(a, 8)
        return int.from_bytes(raw, "little") if len(raw) == 8 else 0
    except Exception:
        return 0


def _i64(link, a):
    try:
        raw = link.read_bytes(a, 8)
        return int.from_bytes(raw, "little", signed=True) if len(raw) == 8 else 0
    except Exception:
        return 0


def _u8(link, a):
    try:
        raw = link.read_bytes(a, 1)
        return raw[0] if raw else 0
    except Exception:
        return 0


def _fix(link, a):
    return _i64(link, a) / 100000.0


def _ptr_ok(p):
    return 0x10000 < p < 0x7FFFFFFFFFFF


def _size_of(key):
    """Catalog size class from the component key prefix (ref catalog helper)."""
    for prefix, name in (("SMALL_", "small"), ("MEDIUM_", "medium"),
                         ("LARGE_", "large"), ("AUX_", "aux")):
        if key.startswith(prefix):
            return name
    return "standard"


def _size_name(size_enum, key):
    """Ref GetComponentDetailsJson size mapping (enum first, key heuristics)."""
    name = SIZE_BY_ENUM.get(size_enum)
    if name:
        return name
    if key.startswith("SMALL_"):
        return "small"
    if key.startswith("MEDIUM_"):
        return "medium"
    if key.startswith("LARGE_"):
        return "large"
    if key.startswith("AUX_"):
        return "aux"
    if "TITAN" in key or "ION" in key:
        return "titanic"
    return "standard"


def _db_vector(link, db):
    for data_off, count_off in ARR_CANDIDATES:
        arr = _u64(link, db + data_off)
        count = _u32(link, db + count_off)
        if not _ptr_ok(arr) or not 0 < count <= 4096:
            continue
        first = _u64(link, arr)
        if _ptr_ok(first) and _str(link, first + SET_KEY):
            return arr, count
    return 0, 0


_UNLOCK_CACHE = {}


def _unlock_checker(link):
    """Return a guarded CComponentTemplate::CanBeBuiltBy(comp, country, 0) checker."""
    country = 0
    try:
        country = util.country_ptr(link)
    except ObsError:
        country = 0
    state = {"available": bool(country), "country": country}

    def check(comp):
        if not state["available"] or not _ptr_ok(comp):
            return None
        try:
            # include researched-tech count so console/research changes invalidate
            tech_count = _u32(link, state["country"] + 0x15E0 + 0x2C)
        except ObsError:
            tech_count = 0
        ck = (state["country"], comp, tech_count)
        if ck in _UNLOCK_CACHE:
            return _UNLOCK_CACHE[ck]
        try:
            val = bool(link.invoke(FN_CAN_BE_BUILT_BY, comp, state["country"],
                                   OWNER_COUNTRY) & 0xFF)
            _UNLOCK_CACHE[ck] = val
            return val
        except ObsError:
            state["available"] = False
            return None

    return check


def _weapon_stats(link, p):
    min_d = _fix(link, p + W_MIN_DAMAGE)
    delta_d = _fix(link, p + W_DELTA_DAMAGE)
    rng = _fix(link, p + W_RANGE)
    min_w = _fix(link, p + W_MIN_WINDUP)
    delta_w = _fix(link, p + W_DELTA_WINDUP)
    return {
        "min_damage": min_d,
        "max_damage": min_d + delta_d,
        "range": rng,
        "max_range": rng,
        "min_range": _fix(link, p + W_MIN_RANGE),
        "cooldown": _fix(link, p + W_COOLDOWN),
        "accuracy": _fix(link, p + W_ACCURACY),
        "tracking": _fix(link, p + W_TRACKING),
        "shield_mult": _fix(link, p + W_SHIELD_MULT),
        "armor_mult": _fix(link, p + W_ARMOR_MULT),
        "hull_mult": _fix(link, p + W_HULL_MULT),
        "shield_penetration": _fix(link, p + W_SHIELD_PEN),
        "armor_penetration": _fix(link, p + W_ARMOR_PEN),
        "firing_arc_rad": _fix(link, p + W_FIRING_ARC),
        "size_damage_factor": _fix(link, p + W_SIZE_DAMAGE_FACTOR),
        "min_windup": min_w,
        "max_windup": min_w + delta_w,
        "aoe_damage": _fix(link, p + W_AOE_DAMAGE),
        "aoe_range": _fix(link, p + W_AOE_RANGE),
    }


def _strike_craft_stats(link, p):
    return {
        "craft_count": _i32(link, p + S_CRAFT_COUNT),
        "engagement_range": _fix(link, p + S_RANGE),
        "min_damage": _fix(link, p + S_MIN_DAMAGE),
        "max_damage": _fix(link, p + S_SECOND_DAMAGE),
        "cooldown": _fix(link, p + S_COOLDOWN),
        "accuracy": _fix(link, p + S_ACCURACY),
        "tracking": _fix(link, p + S_TRACKING),
    }


_COMP_MODIFIERS = None
_BLOCK_OPEN = re.compile(r'^\s*([A-Za-z0-9_.\-]+)\s*=\s*\{')
_KEY_LINE = re.compile(r'^\s*key\s*=\s*"([^"]+)"')
_ASSIGN = re.compile(r'^\s*([A-Za-z0-9_.\-]+)\s*=')


def _script_modifier_names():
    """Component key -> modifier names in script order (from common/component_templates)."""
    global _COMP_MODIFIERS
    if _COMP_MODIFIERS is not None:
        return _COMP_MODIFIERS
    out = {}
    gamedir = os.environ.get("LE_GAMEDIR", "/game")
    root = os.path.join(gamedir, "common", "component_templates")
    try:
        files = []
        for d, _subs, names in os.walk(root):
            for n in names:
                if n.endswith(".txt"):
                    files.append(os.path.join(d, n))
        for path in sorted(files):
            try:
                with open(path, encoding="utf-8-sig", errors="replace") as f:
                    lines = f.read().splitlines()
            except OSError:
                continue
            stack = []
            cur_key = None
            collecting = None
            for raw in lines:
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                m = _BLOCK_OPEN.match(line)
                if m and "}" not in line:
                    name = m.group(1)
                    stack.append(name)
                    if name == "utility_component_template":
                        cur_key = None
                    elif (name == "modifier" and len(stack) == 2
                          and stack[0] == "utility_component_template"):
                        collecting = [] if cur_key else None
                    continue
                if line.startswith("}"):
                    closed = stack.pop() if stack else None
                    if closed == "modifier" and collecting is not None and cur_key:
                        out[cur_key] = collecting
                    if closed == "utility_component_template":
                        cur_key = None
                    if collecting is not None and (not stack or stack[-1] != "modifier"):
                        collecting = None
                    continue
                if stack and stack[-1] == "utility_component_template":
                    km = _KEY_LINE.match(line)
                    if km:
                        cur_key = km.group(1)
                    continue
                if collecting is not None and stack and stack[-1] == "modifier":
                    am = _ASSIGN.match(line)
                    if am:
                        collecting.append(am.group(1))
    except OSError:
        pass
    _COMP_MODIFIERS = out
    return out


def _utility_stats(link, p, key=""):
    out = {}
    mod = p + U_MODIFIER
    entries = _u64(link, mod + MOD_DATA)
    count = _u32(link, mod + MOD_COUNT)
    names = _script_modifier_names().get(key) if key else None
    if _ptr_ok(entries) and 0 < count < 32:
        for i in range(count):
            e = entries + i * MOD_STRIDE
            val = _fix(link, e)
            if names and i < len(names):
                name = names[i]
            else:
                mtype = _i32(link, e + MOD_TYPE_OFF)
                name = MODIFIER_NAMES.get(mtype, f"mod_{mtype}")
            out[name] = val
    sensor = _i32(link, p + U_SENSOR_RANGE)
    hyper = _i32(link, p + U_HYPERLANE_RANGE)
    if sensor > 0:
        out["sensor_range"] = sensor
    if hyper > 1:
        out["hyperlane_range"] = hyper
    behavior = _str(link, p + U_BEHAVIOR)
    if behavior:
        out["ship_behavior"] = behavior
    return out


def _variant_info(link, p, loc, check_unlock, base):
    key = _str(link, p + TMPL_KEY)
    s_enum = _u8(link, p + TMPL_SIZE_ENUM)
    size = _size_name(s_enum, key)
    name = loc.expand(key) if key else ""
    power = _i64(link, p + TMPL_POWER) / 100000.0
    unlock = check_unlock(p)
    vj = {
        "component_key": key,
        "name": name,
        "size": size,
        "size_enum": s_enum,
        "size_kind": s_enum,
        "type_kind": _u8(link, p + TMPL_TYPE_KIND),
        "power": power,
        "is_unlocked": unlock,
        "cost": None,
    }
    vt = _u64(link, p) - base
    if vt == VT_WEAPON:
        vj["type"] = "weapon"
        vj["weapon_stats"] = _weapon_stats(link, p)
    elif vt == VT_STRIKE:
        vj["type"] = "strike_craft"
        vj["strike_craft_stats"] = _strike_craft_stats(link, p)
    elif vt == VT_UTILITY:
        vj["type"] = "utility"
        vj["utility_stats"] = _utility_stats(link, p, key)
    else:
        vj["type"] = "other"
    return vj


def _set_info(link, s, loc, check_unlock, base):
    set_key = _str(link, s + SET_KEY)
    loc_name = _str(link, s + SET_NAME)
    icon = _str(link, s + SET_ICON)
    set_loc = loc.expand(set_key) if set_key else ""
    if not set_loc or set_loc == set_key:
        set_loc = loc_name or set_key
    variants = []
    vec = _u64(link, s + SET_VEC)
    n = _u32(link, s + SET_COUNT)
    if _ptr_ok(vec) and 0 < n <= 4096:
        for j in range(n):
            p = _u64(link, vec + j * 8)
            if not _ptr_ok(p):
                continue
            try:
                if not _str(link, p + TMPL_KEY):
                    continue
                variants.append(_variant_info(link, p, loc, check_unlock, base))
            except Exception:
                continue
    return set_key, set_loc, icon, variants


def read_catalog(link, unlocked_only=True, category=None):
    try:
        base = util.base_addr(link)
    except ObsError:
        raise
    db = _u64(link, base + DB)
    if db < 0x10000:
        raise ObsError("component database is null")
    arr, count = _db_vector(link, db)
    if not arr:
        raise ObsError("component sets array not found")

    loc = _loc()
    check_unlock = _unlock_checker(link)
    components = []
    for i in range(count):
        s = _u64(link, arr + i * 8)
        if not _ptr_ok(s):
            continue
        try:
            set_key, set_loc, icon, variants = _set_info(
                link, s, loc, check_unlock, base)
        except Exception:
            continue
        if not set_key and not variants:
            continue
        if unlocked_only:
            variants = [v for v in variants if v.get("is_unlocked") is not False]
        if not variants:
            continue
        components.append({
            "set_key": set_key,
            "localized_name": set_loc or set_key,
            "icon": icon,
            "variants": variants,
        })

    # legacy compact "sets" view (kept for compatibility with the earlier subset)
    legacy_sets = []
    for c in components:
        legacy_sets.append({
            "set_key": c["set_key"],
            "localized_name": c["localized_name"],
            "icon": c["icon"],
            "variants": [{
                "component_key": v["component_key"],
                "name": v["name"],
                "size": v["size"],
                "is_unlocked": v["is_unlocked"],
            } for v in c["variants"]],
        })

    return {
        "total_component_sets": len(components),
        "components": components,
        "ship_sizes": list(SHIP_SIZES),
        "count": len(components),
        "sets": legacy_sets,
        "note": ("is_unlocked via CComponentTemplate::CanBeBuiltBy (null and no filter "
                 "when the engine check is unavailable); per-component cost is not "
                 "exposed by the template (null)"),
    }


def _format_set(link, s, loc, check_unlock, base):
    set_key, set_loc, icon, variants = _set_info(link, s, loc, check_unlock, base)
    return {
        "set_key": set_key,
        "localized_name": set_loc,
        "icon": icon,
        "total_variants": len(variants),
        "variants": variants,
    }


def read_components(link, query):
    query = (query or "").strip()
    if not query:
        raise ObsError("Missing required parameter 'key' (set_key or component_key)")
    q = query.upper()
    base = util.base_addr(link)
    db = _u64(link, base + DB)
    if db < 0x10000:
        raise ObsError("component database is null")
    arr, count = _db_vector(link, db)
    if not arr:
        raise ObsError("component sets array not found")
    loc = _loc()
    check_unlock = _unlock_checker(link)

    sets = []
    for i in range(count):
        s = _u64(link, arr + i * 8)
        if not _ptr_ok(s):
            continue
        sets.append(s)

    def single(s):
        res = _format_set(link, s, loc, check_unlock, base)
        # legacy keys (kept for compatibility with the earlier subset)
        res["query"] = query
        res["matches"] = [{
            "set_key": res["set_key"],
            "localized_name": res["localized_name"],
            "icon": res["icon"],
            "variants": res["variants"],
        }]
        return res

    # Priority 1: exact match on set_key
    for s in sets:
        set_key = _str(link, s + SET_KEY)
        if set_key.upper() == q:
            return single(s)

    # Priority 2: exact match on component_key
    for s in sets:
        vec = _u64(link, s + SET_VEC)
        n = _u32(link, s + SET_COUNT)
        if not (_ptr_ok(vec) and 0 < n <= 4096):
            continue
        for j in range(n):
            p = _u64(link, vec + j * 8)
            if not _ptr_ok(p):
                continue
            if _str(link, p + TMPL_KEY).upper() == q:
                return single(s)

    # Priority 3: prefix/substring match on set_key
    matched = []
    for s in sets:
        set_key = _str(link, s + SET_KEY)
        if q in set_key.upper():
            matched.append(s)
    if len(matched) == 1:
        return single(matched[0])
    if len(matched) > 1:
        rows = [_format_set(link, s, loc, check_unlock, base) for s in matched]
        return {
            "query": query,
            "matched_count": len(rows),
            "matching_sets": rows,
            "matches": rows,
        }

    raise ObsError(f"Component or component set not found: {query}")


def register(server, link):
    def handler(args):
        uo = args.get("unlocked_only", True)
        if not isinstance(uo, bool):
            raise ToolError("unlocked_only must be a boolean")
        category = args.get("category")
        if category is not None and not isinstance(category, str):
            raise ToolError("category must be a string")
        try:
            return read_catalog(link, unlocked_only=uo, category=category)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_ship_design_catalog",
        "Component catalogue: each component set (set_key, localised name, icon) with its "
        "size variants (component_key, name, size/size class, power, unlocked status and "
        "detailed weapon / strike craft / utility stats) plus standard ship sizes.",
        {"type": "object",
         "properties": {"unlocked_only": {"type": "boolean"},
                        "category": {"type": "string"}},
         "additionalProperties": False}, handler)

    def component(args):
        key = args.get("key")
        if not isinstance(key, str) or not key:
            key = args.get("component_key")
        if not isinstance(key, str) or not key:
            key = args.get("set_key")
        if not isinstance(key, str) or not key:
            raise ToolError("key is required (set_key or component_key)")
        try:
            return read_components(link, key)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_component_details",
        "One component set or component variant by key (case-insensitive): set info and "
        "variants with size class, size/type enum, power, unlock status and detailed "
        "weapon / strike craft / utility stats; a prefix matching several sets returns "
        "matching_sets.",
        {"type": "object",
         "properties": {"key": {"type": "string"},
                        "component_key": {"type": "string"},
                        "set_key": {"type": "string"}},
         "required": ["key"], "additionalProperties": False}, component)
