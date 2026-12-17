"""Society: edicts and traditions (port of ref stellaris_bridge/society_manager.cpp).

Linux offsets (CCountry fields are the SDK header offsets - 0xC0, verified live):
    CCountry::edicts                0x2888 - 0xC0 = 0x27C8
        (CPdxArray<SCountryActiveEdict>: data@0, count@+0xC, entries 0x20, edict ptr +0x10)
    CCountry::last_picked_tradition 0x3068 - 0xC0 = 0x2FA8
        adopted trees      data +0x10, count +0x1C
        unlocked traditions data +0x28, count +0x34
        ascension perks    data +0x40, count +0x4C
    keys are CStrings at *(ptr) + 0x20; a tradition's tree category at ptr + 0x50.
    CTraditionTypeDatabase global 0x572EFE0: types at +0x50, count at +0x5C.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser

EDICTS = 0x2888 - 0xC0
EDICT_SIZE = 0x20
EDICT_PTR = 0x10
TRAD = 0x3068 - 0xC0
TREES, TREES_COUNT = 0x10, 0x1C
UNLOCKED, UNLOCKED_COUNT = 0x28, 0x34
PERKS, PERKS_COUNT = 0x40, 0x4C
KEY = 0x20
TREE_OF = 0x50
TRAD_DB = 0x572EFE0
TRAD_DB_ARR, TRAD_DB_COUNT = 0x50, 0x5C
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "traditions_l_english.yml")
_LOC = None
_trad_db = {"ptr": 0, "types": {}, "cats": {}}

KNOWN_EDICTS = (
    "map_the_stars", "subsidize_farming", "subsidize_mining", "subsidize_energy",
    "subsidize_research", "extended_shifts", "peace_festivals", "information_quarantine",
    "fortify_the_border", "diplomatic_grants", "tracking_implants", "land_appropriation",
    "enhanced_surveillance", "evacuation_protocols",
)


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _key(link, ptr):
    return link._string(ptr + KEY) if ptr > 0x10000 else ""


def _node(link, loc, ptr):
    key = _key(link, ptr)
    return {"key": key, "name": loc.get(key) if key else None}


def _can_unlock_tradition(link):
    """Alert 17 (alert_unlock_tradition) is active, as in ref SocietyManager::GetSummary."""
    try:
        from . import events
        return any(a.get("alert_id") == 17 for a in events.get_alerts(link))
    except (ObsError, ValueError, TypeError, KeyError):
        return False


def _next_tradition_cost(unlocked_count):
    if unlocked_count == 0:
        return 300.0
    exp_factor = (unlocked_count * 8.0) ** 1.8
    return round((300.0 + exp_factor) * 100.0) / 100.0


def _load_trad_db(link):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + TRAD_DB)
    if db < 0x10000 or db == _trad_db["ptr"]:
        return _trad_db
    arr = _u64(link, db + TRAD_DB_ARR)
    count = _u32(link, db + TRAD_DB_COUNT)
    types, cats = {}, {}
    if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < count < 1000:
        for i in range(min(count, 512)):
            p = _u64(link, arr + i * 8)
            if p < 0x10000:
                continue
            key = _key(link, p)
            if not key:
                continue
            cp = _u64(link, p + TREE_OF)
            cat = _key(link, cp) if cp > 0x10000 else ""
            types[key] = cat
            if cat:
                cats[cat] = True
    _trad_db.update({"ptr": db, "types": types, "cats": cats})
    return _trad_db


def _vec(link, data, count, limit=256):
    out = []
    if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < count <= 65536:
        for i in range(min(count, limit)):
            p = _u64(link, data + i * 8)
            if p > 0x10000:
                out.append(p)
    return out


def read_edicts(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    loc = _loc()

    data = _u64(link, country + EDICTS)
    count = _u32(link, country + EDICTS + 0x0C)
    active = []
    active_keys = set()
    if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < count < 64:
        for i in range(count):
            p = _u64(link, data + i * EDICT_SIZE + EDICT_PTR)
            if p < 0x10000:
                continue
            key = _key(link, p)
            if key:
                active_keys.add(key)
                active.append({"key": key, "name": loc.get(key)})

    available = [{"key": k, "name": loc.get(k), "is_active": k in active_keys}
                 for k in KNOWN_EDICTS]
    return {"summary": {"active_edicts_count": len(active), "edict_fund": 0.0},
            "active_edicts": active, "available_edicts": available}


def read_traditions(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    loc = _loc()

    trees_data = _u64(link, country + TRAD + TREES)
    trees_raw = _u32(link, country + TRAD + TREES_COUNT)
    trees = [_node(link, loc, p)
             for p in _vec(link, trees_data, trees_raw, 16)]

    unlocked_raw = _u32(link, country + TRAD + UNLOCKED_COUNT)
    unlocked_data = _u64(link, country + TRAD + UNLOCKED)
    unlocked, counts = [], {}
    for p in _vec(link, unlocked_data, unlocked_raw, 128):
        cp = _u64(link, p + TREE_OF)
        tree = _key(link, cp) if cp > 0x10000 else ""
        if tree:
            counts[tree] = counts.get(tree, 0) + 1
        tkey = _key(link, p)
        unlocked.append({"key": tkey, "name": loc.get(tkey),
                         "tree_key": tree, "tree_name": loc.get(tree) if tree else None})
    for t in trees:
        t["unlocked_count"] = counts.get(t["key"], 0)
        t["is_finished"] = t["unlocked_count"] >= 6

    perks_data = _u64(link, country + TRAD + PERKS)
    perks_raw = _u32(link, country + TRAD + PERKS_COUNT)
    perks = [_node(link, loc, p) for p in _vec(link, perks_data, perks_raw, 16)]

    adopted = {t["key"] for t in trees}
    db = _load_trad_db(link)
    available = []
    for cat in db["cats"]:
        if not cat or cat == "tradition_dummy" or cat in adopted:
            continue
        stem = cat[10:] if cat.startswith("tradition_") else cat
        adopt = "tr_" + stem + "_adopt"
        if adopt in db["types"]:
            available.append({"key": cat, "name": loc.get(cat),
                              "adopt_tradition_key": adopt,
                              "adopt_tradition_name": loc.get(adopt)})

    finished_trees = sum(1 for t in trees if t["is_finished"])
    available_perk_slots = max(0, finished_trees - len(perks))
    adopted_count = trees_raw if 0 <= trees_raw <= 65536 else len(trees)
    unlocked_count = unlocked_raw if 0 <= unlocked_raw <= 65536 else len(unlocked)
    can_unlock = _can_unlock_tradition(link)

    return {
        "summary": {
            "can_unlock_tradition": can_unlock,
            "next_tradition_cost": _next_tradition_cost(unlocked_count),
            "adopted_trees_count": adopted_count,
            "max_trees_count": 7,
            "unlocked_traditions_count": unlocked_count,
            "ascension_perk_slots_available": available_perk_slots,
        },
        "adopted_trees": trees,
        "unlocked_traditions": unlocked,
        "available_trees": available,
        "ascension_perks": {"adopted": perks, "total_slots": 8,
                            "available_slots": available_perk_slots},
    }


def register(server, link):
    def edicts(_args):
        try:
            return read_edicts(link)
        except ObsError as e:
            raise ToolError(str(e))

    def traditions(_args):
        try:
            return read_traditions(link)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_edicts",
        "Active edicts (key + localised name) and the standard edict catalogue with is_active; "
        "summary has active_edicts_count and edict_fund.",
        {"type": "object", "additionalProperties": False}, edicts)
    server.add_tool(
        "stellaris_get_traditions",
        "Traditions: summary (can_unlock_tradition, next_tradition_cost, adopted/unlocked "
        "counts, max_trees_count 7, ascension_perk_slots_available), adopted trees "
        "(unlocked_count/is_finished), unlocked traditions (tree key/name), available trees "
        "and ascension perks (adopted, total_slots 8, available_slots).",
        {"type": "object", "additionalProperties": False}, traditions)
