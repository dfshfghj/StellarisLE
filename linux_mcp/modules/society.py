"""Society: edicts and traditions (ported from ref stellaris_bridge/society_manager.cpp).

Linux offsets (CCountry fields are the SDK header offsets - 0xC0, verified live):
    CCountry::edicts                0x2888 - 0xC0 = 0x27C8
        (CPdxArray<SCountryActiveEdict>: data@0, count@+0xC, entries 0x20, edict ptr +0x10)
    CCountry::last_picked_tradition 0x3068 - 0xC0 = 0x2FA8
        adopted trees      data +0x10, count +0x1C
        unlocked traditions data +0x28, count +0x34
        ascension perks    data +0x40, count +0x4C
    keys are CStrings at *(ptr) + 0x20; a tradition's tree category at ptr + 0x50.
    CTraditionType EType at +0x48: 2 = ascension perk.
    CTraditionTypeDatabase global 0x572EFE0: types at +0x50, count at +0x5C.
    CAscensionPerkDatabase global 0x572F110: perks at +0x50, count at +0x5C.
    CEdictsDatabase global 0x572EFA8: edicts at +0x50, count at +0x5C.
    CTraditionCategory: adopt node +0x148, finisher +0x150, nodes +0x160/count +0x16C.

Reads that need engine-computed values (slots, next tradition cost, CanActivate, edict
cost/upkeep/fund, command validity) use link.invoke / EngineCommand and degrade to the
memory-derived fallback when the main-thread bridge is unavailable.
"""
from __future__ import annotations

import struct

from .. import engine
from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

EDICTS = 0x2888 - 0xC0
EDICT_SIZE = 0x20
EDICT_PTR = 0x10
TRAD = 0x3068 - 0xC0
TREES, TREES_COUNT = 0x10, 0x1C
UNLOCKED, UNLOCKED_COUNT = 0x28, 0x34
PERKS, PERKS_COUNT = 0x40, 0x4C
KEY = 0x20
TREE_OF = 0x50
ETYPE = 0x48
ETYPE_PERK = 2
TRAD_DB = 0x572EFE0
AP_DB = 0x572F110
EDICT_DB = 0x572EFA8
DB_ARR, DB_COUNT = 0x50, 0x5C
CAT_ADOPT, CAT_FINISHER = 0x148, 0x150
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "traditions_l_english.yml", "edicts_l_english.yml")
_LOC = None
_trad_db = {"ptr": 0, "types": {}, "cats": {}}
_ap_db = {"ptr": 0, "items": []}
_edict_db = {"ptr": 0, "items": []}
_res_cache = {"ptr": 0, "names": ()}

KNOWN_EDICTS = (
    "map_the_stars", "subsidize_farming", "subsidize_mining", "subsidize_energy",
    "subsidize_research", "extended_shifts", "peace_festivals", "information_quarantine",
    "fortify_the_border", "diplomatic_grants", "tracking_implants", "land_appropriation",
    "enhanced_surveillance", "evacuation_protocols",
)

# Engine function RVAs (Stellaris 4.5.2 ELF .text, verified by IDA/objdump).
FN_TRAD_COST = 0x20EEEB0            # CTraditionType::CalcCost(CResourceTable&, CCountry const*, CString*)
FN_CAN_ACTIVATE = 0x20F0A70         # CTraditionType::CanActivate(CCountry const*, bool, CString*)
FN_CAN_AFFORD_PERK = 0x20F0B10      # CTraditionType::CanAffordAscensionPerk(CCountry const*, CString*)
FN_CAT_IS_POSSIBLE = 0x20E8750      # CTraditionCategory::IsPossible(CCountry const*)
FN_HAS_COMPLETED_TREE = 0x23AF5C0   # CCountry::HasCompletedTraditionCategory(CTraditionCategory const*)
FN_TOTAL_AP = 0x23B0310             # CCountry::CalcTotalAscensionPerkPoints() const
FN_FREE_AP = 0x23B03B0              # CCountry::CalcFreeAscensionPerkPoints() const
FN_EDICT_COST = 0x2398290           # CCountry::CalcEdictCost(CResourceTable&, CEdict const*, CString*)
FN_EDICT_UPKEEP = 0x235E000         # CCountry::CalcEdictUpkeep(CResourceTable&, CEdict const*, CString*)
FN_EDICT_UPKEEP_SUM = 0x2398860     # CCountry::CalcEdictUpkeepSum(CResourceTable&, CString*)
FN_EDICT_FUND = 0x2399680           # CCountry::CalcEdictFund(CString*) -> CFixedPoint
FN_EDICT_LENGTH = 0x24F3980         # CEdict::GetLengthInDays(CCountry const*)
FN_LOCKIN_MONTHS = 0x2399620         # CCountry::CalcMonthsRemainingOfLockinPeriod(CEdict const*)
FN_RES_DB = 0x57542A0               # CStrategicResourceDatabase::_pInstance
FN_RES_COUNT_OFF = 0x14
VTB_RES_TABLE = 0x51F4990           # vtable for CPdxPreAllocatedAllocator<CFixedPoint,int>+0x10
# NDefines::NGameplay::TRADITION_CATEGORIES_MAX / ASCENSION_PERKS_SLOTS
DEF_MAX_TREES = 0x57782D0
DEF_AP_SLOTS = 0x57775F8
# Command factories/validators (from linux_mcp/engine_cmds.json)
EDICT_CMD_COUNTRY_OFF = 80
EDICT_CMD_NAME_OFF = 32

LIMIT = 0x7FFFFFFFFFFF


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _u32(link, a):
    return util.u32(link, a)


def _u64(link, a):
    return util.u64(link, a)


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


def _next_tradition_cost_legacy(unlocked_count):
    if unlocked_count == 0:
        return 300.0
    exp_factor = (unlocked_count * 8.0) ** 1.8
    return round((300.0 + exp_factor) * 100.0) / 100.0


def _db_entries(link, rva):
    """(database ptr, [(object ptr, key), ...]) for a TGameDatabase."""
    base = util.base_addr(link)
    db = _u64(link, base + rva)
    if db < 0x10000:
        return 0, []
    arr, count = _u64(link, db + DB_ARR), _u32(link, db + DB_COUNT)
    out = []
    if 0x10000 < arr < LIMIT and 0 < count < 2048:
        for i in range(min(count, 512)):
            p = _u64(link, arr + i * 8)
            if p < 0x10000:
                continue
            key = _key(link, p)
            if key:
                out.append((p, key))
    return db, out


def _load_trad_db(link):
    db, items = _db_entries(link, TRAD_DB)
    if not db or db == _trad_db["ptr"]:
        return _trad_db
    types, cats = {}, {}
    for p, key in items:
        cp = _u64(link, p + TREE_OF)
        cat = _key(link, cp) if cp > 0x10000 else ""
        etype = _u32(link, p + ETYPE)
        info = {"ptr": p, "key": key, "cat_key": cat, "cat_ptr": cp if cp > 0x10000 else 0,
                "etype": etype, "kind": "tradition"}
        types[key] = info
        if cat:
            c = cats.setdefault(cat, {"key": cat, "ptr": cp, "adopt_ptr": 0, "finisher_ptr": 0,
                                      "nodes": []})
            c["nodes"].append(p)
    for cat, c in cats.items():
        cp = c["ptr"]
        if cp > 0x10000:
            adopt = _u64(link, cp + CAT_ADOPT)
            finish = _u64(link, cp + CAT_FINISHER)
            c["adopt_ptr"] = adopt if adopt > 0x10000 else 0
            c["finisher_ptr"] = finish if finish > 0x10000 else 0
            for t in types.values():
                if t["cat_ptr"] == cp:
                    if t["ptr"] == c["adopt_ptr"]:
                        t["kind"] = "adopt"
                    elif t["ptr"] == c["finisher_ptr"]:
                        t["kind"] = "finisher"
                    else:
                        t["kind"] = "tradition"
            if not c["adopt_ptr"]:
                stem = cat[10:] if cat.startswith("tradition_") else cat
                guess = types.get("tr_" + stem + "_adopt")
                if guess:
                    c["adopt_ptr"] = guess["ptr"]
    _trad_db.update({"ptr": db, "types": types, "cats": cats})
    return _trad_db


def _load_ap_db(link):
    db, items = _db_entries(link, AP_DB)
    if not db or db == _ap_db["ptr"]:
        return _ap_db
    _ap_db.update({"ptr": db, "items": items})
    return _ap_db


def _load_edict_db(link):
    db, items = _db_entries(link, EDICT_DB)
    if not db or db == _edict_db["ptr"]:
        return _edict_db
    _edict_db.update({"ptr": db, "items": items})
    return _edict_db


def _resource_names(link):
    base = util.base_addr(link)
    db = _u64(link, base + FN_RES_DB)
    if db < 0x10000:
        return ()
    if _res_cache["ptr"] != db:
        arr = _u64(link, db + 0x08)
        count = _u32(link, db + FN_RES_COUNT_OFF)
        names = []
        if 0x10000 < arr < LIMIT and 0 < count < 256:
            for i in range(count):
                p = _u64(link, arr + i * 8)
                names.append(link._string(p + 0x30) if p > 0x10000 else "")
        _res_cache.update({"ptr": db, "names": tuple(names)})
    return _res_cache["names"]


def _new_resource_table(link):
    """Allocate and initialise a CResourceTable fixed-point accumulator in game memory."""
    names = _resource_names(link)
    maxn = len(names) if names else 64
    table = link.alloc(0x38)
    data = link.alloc(max(8, maxn * 8))
    util.write_mem(link, data, b"\0" * (max(8, maxn * 8)))
    base = util.base_addr(link)
    blob = struct.pack("<QQIIQQQII", table + 8, data, maxn, maxn,
                       table + 0x20, base + VTB_RES_TABLE, data, maxn, 0)
    util.write_mem(link, table, blob)
    return {"table": table, "data": data, "maxn": maxn, "names": names}


def _clear_resource_table(link, tbl):
    util.write_mem(link, tbl["data"], b"\0" * (tbl["maxn"] * 8))


def _read_resource_table(link, tbl):
    n = tbl["maxn"]
    raw = link.read_bytes(tbl["data"], n * 8)
    names = tbl["names"]
    out = {}
    for i in range(min(n, len(raw) // 8)):
        v = int.from_bytes(raw[i * 8:i * 8 + 8], "little", signed=True)
        if v:
            name = names[i] if i < len(names) and names[i] else f"res_{i}"
            out[name] = round(v / 100000.0, 4)
    return out


def _safe_invoke(link, rva, *args):
    try:
        return link.invoke(rva, *args)
    except ObsError:
        return None


def _reset_cstring(link, s):
    """Reuse a reason CString: keep its heap buffer, set length 0 and NUL-terminate."""
    if not s:
        return
    data = _u64(link, s + 0x10)
    if data > 0x10000:
        link._write(data, b"\0")
    util.write_mem(link, s + 0x18, (0).to_bytes(8, "little"))


def _read_cstring_nofree(link, s):
    data = _u64(link, s + 0x10)
    size = _u64(link, s + 0x18)
    if data < 0x10000 or size == 0 or size > 32768:
        return ""
    raw = link.read_bytes(data, size)
    return raw[:size].decode("utf-8", errors="replace") if len(raw) >= size else ""


def _can_activate(link, typ, country, scratch=0):
    """(can_activate, reason) via CTraditionType::CanActivate; (None, None) if unavailable."""
    if not typ or typ < 0x10000:
        return False, None
    own = 0
    try:
        if not scratch:
            own = scratch = util.make_cstring(link)
        else:
            _reset_cstring(link, scratch)
        ok = bool(link.invoke(FN_CAN_ACTIVATE, typ, country, 1, scratch) & 0xFF)
        why = util.render_markup(_read_cstring_nofree(link, scratch))
        return ok, (why or None)
    except ObsError:
        return None, None


def _cat_possible(link, cat_ptr, country):
    if not cat_ptr or cat_ptr < 0x10000:
        return None
    try:
        return bool(link.invoke(FN_CAT_IS_POSSIBLE, cat_ptr, country) & 0xFF)
    except ObsError:
        return None


def _edict_validity(link, country, keys, command_name):
    """Map key -> (valid, reason) using one reused native command handle."""
    if not keys:
        return {}
    try:
        spec = engine.spec(command_name)
        f_country = spec["fields"]["country"]["off"]
        f_name = spec["fields"]["name"]["off"]
        isvalid = spec["isvalid_rva"]
        cid = _u32(link, country + 0x20) & 0xFFFFFF
        handle = link.cmd_new(spec["factory_rva"])
    except (ObsError, KeyError, TypeError):
        return {}
    out = {}
    try:
        link.cmd_set(handle, f_country, cid.to_bytes(4, "little"))
        for key in keys:
            try:
                link.cmd_setstr(handle, f_name, key)
                out[key] = link.cmd_valid_reason(handle, isvalid)
            except ObsError:
                out[key] = (None, None)
    finally:
        try:
            link.cmd_free(handle)
        except ObsError:
            pass
    return out


def _edict_summary_cost(link, country, fn, edict_ptr, tbl):
    """Run CCountry::CalcEdictCost / CalcEdictUpkeep into a cleared table."""
    _clear_resource_table(link, tbl)
    try:
        link.invoke(fn, country, tbl["table"], edict_ptr, 0)
    except ObsError:
        return None
    return _read_resource_table(link, tbl)


def read_edicts(link, detailed=False, edict_key=None):
    """Read edicts. Per-edict engine cost/upkeep/validity is expensive on the main-thread
    bridge (one round-trip per field), so default returns the full catalogue with static
    fields; pass detailed=True (all entries) or edict_key=... (one entry) to compute them."""
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    loc = _loc()

    data = _u64(link, country + EDICTS)
    count = _u32(link, country + EDICTS + 0x0C)
    active = []
    active_by_key = {}
    if 0x10000 < data < LIMIT and 0 < count < 64:
        for i in range(count):
            p = _u64(link, data + i * EDICT_SIZE + EDICT_PTR)
            if p < 0x10000:
                continue
            key = _key(link, p)
            if not key:
                continue
            lockin = _safe_invoke(link, FN_LOCKIN_MONTHS, country, p)
            if lockin is not None:
                lockin &= 0xFFFFFFFF
                if lockin >= 0x80000000:
                    lockin -= 0x100000000
            item = {"key": key, "name": loc.get(key), "ptr": p,
                    "can_disable": bool(lockin is not None and lockin <= 0),
                    "lockin_remaining_months": lockin}
            active.append(item)
            active_by_key[key] = item

    # Full catalogue from CEdictsDatabase; fall back to the static base list if unavailable.
    db = _load_edict_db(link)
    catalogue = [(p, k) for p, k in db["items"]]
    if not catalogue:
        catalogue = [(0, k) for k in KNOWN_EDICTS]

    detail_all = bool(detailed)
    detail_keys = ({k for _, k in catalogue} if detail_all
                   else ({edict_key} if isinstance(edict_key, str) and edict_key else set()))

    tbl = cost_tbl = None
    if detail_keys:
        try:
            tbl = _new_resource_table(link)
            cost_tbl = _new_resource_table(link)
        except ObsError:
            tbl = cost_tbl = None

    add_valid, remove_valid = {}, {}
    if detail_keys:
        add_keys = [k for k in detail_keys if k not in active_by_key]
        rem_keys = [k for k in detail_keys if k in active_by_key]
        add_valid = _edict_validity(link, country, add_keys, "add_edict_command")
        remove_valid = _edict_validity(link, country, rem_keys, "remove_edict_command")

    available = []
    for p, key in catalogue:
        is_active = key in active_by_key
        want_detail = key in detail_keys
        cost = upkeep = duration_days = None
        perpetual = None
        raw_len = 0
        if p:
            raw_len = int.from_bytes(link.read_bytes(p + 0x49C, 4), "little", signed=True)
            perpetual = raw_len < 0
        if want_detail and p:
            if tbl is not None:
                cost = _edict_summary_cost(link, country, FN_EDICT_COST, p, tbl)
                upkeep = _edict_summary_cost(link, country, FN_EDICT_UPKEEP, p, cost_tbl)
            if raw_len > 0:
                try:
                    duration_days = int(link.invoke(FN_EDICT_LENGTH, p, country))
                except ObsError:
                    pass

        entry = {
            "key": key, "name": loc.get(key), "is_active": is_active,
            "is_perpetual": perpetual, "duration_days": duration_days,
            "cost": cost, "upkeep": upkeep,
        }
        if is_active:
            rem_ok, rem_reason = remove_valid.get(key, (None, None))
            entry["can_disable"] = bool(rem_ok) if rem_ok is not None else active_by_key[key].get("can_disable")
            if rem_reason:
                entry["disable_reason"] = util.render_markup(rem_reason)
            entry["lockin_remaining_months"] = active_by_key[key].get("lockin_remaining_months")
        else:
            add_ok, add_reason = add_valid.get(key, (None, None))
            entry["can_enable"] = add_ok
            if add_reason:
                entry["enable_reason"] = util.render_markup(add_reason)
        available.append(entry)

    # Summary edict fund (fixed point) and total upkeep table.
    fund = None
    raw_fund = _safe_invoke(link, FN_EDICT_FUND, country, 0)
    if raw_fund is not None:
        if raw_fund >= (1 << 63):
            raw_fund -= 1 << 64
        fund = round(raw_fund / 100000.0, 4)
    total_upkeep = {} if not active else None
    if active and tbl is None:
        try:
            tbl = _new_resource_table(link)
        except ObsError:
            tbl = None
    if active and tbl is not None:
        _clear_resource_table(link, tbl)
        try:
            link.invoke(FN_EDICT_UPKEEP_SUM, country, tbl["table"], 0)
            total_upkeep = _read_resource_table(link, tbl)
        except ObsError:
            pass

    summary = {"active_edicts_count": len(active), "edict_fund": fund,
               "catalogue_count": len(available), "total_upkeep": total_upkeep,
               "detailed": detail_all or bool(detail_keys)}
    return {"summary": summary, "active_edicts": active, "available_edicts": available}


def read_traditions(link, detailed=False):
    """Read traditions/perks. Engine CanActivate/category checks are expensive one-call-per-item
    bridge round-trips, so can_activate/reason are filled only with detailed=True; slots, cost
    and all catalogues are always returned."""
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    loc = _loc()

    trees_data = _u64(link, country + TRAD + TREES)
    trees_raw = _u32(link, country + TRAD + TREES_COUNT)
    adopted_ptrs = _vec(link, trees_data, trees_raw, 32)
    trees = [_node(link, loc, p) for p in adopted_ptrs]

    unlocked_raw = _u32(link, country + TRAD + UNLOCKED_COUNT)
    unlocked_data = _u64(link, country + TRAD + UNLOCKED)
    unlocked, counts, unlocked_ptrs = [], {}, set()
    for p in _vec(link, unlocked_data, unlocked_raw, 256):
        unlocked_ptrs.add(p)
        cp = _u64(link, p + TREE_OF)
        tree = _key(link, cp) if cp > 0x10000 else ""
        if tree:
            counts[tree] = counts.get(tree, 0) + 1
        tkey = _key(link, p)
        unlocked.append({"key": tkey, "name": loc.get(tkey),
                         "tree_key": tree, "tree_name": loc.get(tree) if tree else None})

    db = _load_trad_db(link)
    # Fill exact finish/finisher info on adopted trees (finisher pointer is in unlocked array).
    for t in trees:
        cat = db["cats"].get(t["key"], {})
        fin = cat.get("finisher_ptr", 0)
        t["unlocked_count"] = counts.get(t["key"], 0)
        t["is_finished"] = bool(fin and fin in unlocked_ptrs)
        if fin:
            fkey = _key(link, fin)
            t["finisher_key"] = fkey
            t["finisher_name"] = loc.get(fkey) if fkey else None

    perks_data = _u64(link, country + TRAD + PERKS)
    perks_raw = _u32(link, country + TRAD + PERKS_COUNT)
    perk_ptrs = _vec(link, perks_data, perks_raw, 32)
    perks = [_node(link, loc, p) for p in perk_ptrs]
    perk_keys = {p["key"] for p in perks}

    want_detail = bool(detailed)
    scratch = 0
    if want_detail:
        try:
            scratch = util.make_cstring(link)
        except ObsError:
            scratch = 0

    adopted = {t["key"] for t in trees}
    available_trees = []
    tree_status = {}
    cat_status = {}
    for cat_key, cat in db["cats"].items():
        if not cat_key or cat_key == "tradition_dummy":
            continue
        if cat_key in adopted:
            continue
        adopt_ptr = cat.get("adopt_ptr", 0)
        adopt_key = _key(link, adopt_ptr) if adopt_ptr else ""
        if not adopt_key:
            stem = cat_key[10:] if cat_key.startswith("tradition_") else cat_key
            adopt_key = "tr_" + stem + "_adopt"
            guess = db["types"].get(adopt_key)
            adopt_ptr = guess["ptr"] if guess else 0
            if not adopt_ptr:
                continue
        if want_detail:
            can_act, why = _can_activate(link, adopt_ptr, country, scratch)
            cpos = _cat_possible(link, cat.get("ptr", 0), country)
        else:
            can_act, why, cpos = None, None, None
        item = {
            "key": cat_key, "name": loc.get(cat_key),
            "adopt_tradition_key": adopt_key,
            "adopt_tradition_name": loc.get(adopt_key),
            "can_activate": can_act,
            "reason": why,
            "category_possible": cpos,
        }
        available_trees.append(item)
        tree_status[adopt_key] = (can_act, why)
        cat_status[cat_key] = cpos

    # Complete unowned tradition-node list (includes tree adopt nodes and regular nodes).
    available_traditions = []
    for tkey, info in db["types"].items():
        if info["etype"] == ETYPE_PERK:
            continue
        p = info["ptr"]
        if p in unlocked_ptrs:
            continue
        cat_key = info["cat_key"]
        kind = info["kind"]
        if kind == "adopt":
            can_act, why = tree_status.get(tkey, (None, None))
        elif cat_key in adopted:
            can_act, why = (_can_activate(link, p, country, scratch) if want_detail
                            else (None, None))
        else:
            can_act, why = False, "tree_not_adopted"
        available_traditions.append({
            "key": tkey, "name": loc.get(tkey), "tree_key": cat_key,
            "tree_name": loc.get(cat_key) if cat_key else None,
            "kind": kind, "is_tree_adopt": kind == "adopt",
            "can_activate": can_act, "reason": why,
            "category_possible": cat_status.get(cat_key) if kind == "adopt" else None,
        })

    # Complete ascension perk catalogue.
    apdb = _load_ap_db(link)
    perk_catalog = []
    items = apdb["items"] if apdb["items"] else [(0, k) for k in sorted(perk_keys)]
    for p, key in items:
        if not key:
            continue
        owned = key in perk_keys
        if owned:
            can_act, why = False, "already_adopted"
        elif want_detail and p:
            can_act, why = _can_activate(link, p, country, scratch)
        else:
            can_act, why = None, None
        perk_catalog.append({"key": key, "name": loc.get(key), "adopted": owned,
                             "can_activate": can_act, "reason": why})

    # Exact engine slot/cost/max-tree values, with fallbacks when the main-thread bridge is down.
    total_raw = _safe_invoke(link, FN_TOTAL_AP, country)
    free_raw = _safe_invoke(link, FN_FREE_AP, country)
    total_slots = int(total_raw) if total_raw is not None else 8
    if free_raw is not None:
        fs = int(free_raw) & 0xFFFFFFFF
        if fs >= 0x80000000:
            fs -= 0x100000000
        available_perk_slots = max(0, fs)
    else:
        finished_trees = sum(1 for t in trees if t["is_finished"])
        available_perk_slots = max(0, finished_trees - len(perks))

    base = util.base_addr(link)
    max_trees = None
    try:
        max_trees = _u32(link, base + DEF_MAX_TREES)
    except ObsError:
        pass
    max_trees = max_trees if max_trees and 0 < max_trees < 64 else 7
    ape_slots = None
    try:
        ape_slots = _u32(link, base + DEF_AP_SLOTS)
    except ObsError:
        pass
    if total_raw is not None and ape_slots and 0 < ape_slots < 64:
        total_slots = min(total_slots, ape_slots)

    next_cost = None
    try:
        tbl = _new_resource_table(link)
        _clear_resource_table(link, tbl)
        link.invoke(FN_TRAD_COST, tbl["table"], country, 0)
        vals = _read_resource_table(link, tbl)
        if "unity" in vals:
            next_cost = float(vals["unity"])
    except ObsError:
        next_cost = None
    unlocked_count = unlocked_raw if 0 <= unlocked_raw <= 65536 else len(unlocked)
    if next_cost is None:
        next_cost = _next_tradition_cost_legacy(unlocked_count)

    adopted_count = trees_raw if 0 <= trees_raw <= 65536 else len(trees)
    can_unlock = _can_unlock_tradition(link)

    return {
        "summary": {
            "can_unlock_tradition": can_unlock,
            "next_tradition_cost": round(next_cost, 4) if next_cost is not None else None,
            "adopted_trees_count": adopted_count,
            "max_trees_count": max_trees,
            "unlocked_traditions_count": unlocked_count,
            "ascension_perk_slots_available": available_perk_slots,
            "detailed": want_detail,
        },
        "adopted_trees": trees,
        "unlocked_traditions": unlocked,
        "available_trees": available_trees,
        "available_traditions": available_traditions,
        "ascension_perks": {"adopted": perks, "total_slots": total_slots,
                            "spent_slots": len(perks),
                            "available_slots": available_perk_slots,
                            "catalog": perk_catalog},
    }


def _vec(link, data, count, limit=256):
    out = []
    if 0x10000 < data < LIMIT and 0 < count <= 65536:
        for i in range(min(count, limit)):
            p = _u64(link, data + i * 8)
            if p > 0x10000:
                out.append(p)
    return out


def register(server, link):
    def edicts(args):
        try:
            a = args if isinstance(args, dict) else {}
            return read_edicts(link, detailed=bool(a.get("detailed")),
                               edict_key=a.get("edict_key"))
        except ObsError as e:
            raise ToolError(str(e))

    def traditions(args):
        try:
            a = args if isinstance(args, dict) else {}
            return read_traditions(link, detailed=bool(a.get("detailed")))
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_edicts",
        "Edicts: summary (active count, edict_fund, catalogue_count, total_upkeep), "
        "active_edicts (key/name/can_disable/lockin_remaining_months), and full engine "
        "catalogue in available_edicts (key/name/is_active/is_perpetual/can_enable or "
        "can_disable). Per-edict cost/upkeep/duration/reason require main-thread engine "
        "calls: default returns them as null; pass edict_key=\"...\" for one entry or "
        "detailed=true for all entries.",
        {"type": "object", "properties": {
            "detailed": {"type": "boolean", "description": "Compute cost/upkeep/duration/reason for every edict (slow)."},
            "edict_key": {"type": "string", "description": "Compute detailed fields for this one edict key only."}},
         "additionalProperties": False}, edicts)
    server.add_tool(
        "stellaris_get_traditions",
        "Traditions and ascension perks: summary (can_unlock_tradition, exact "
        "next_tradition_cost, counts, max_trees_count, ascension_perk_slots_available), "
        "adopted_trees (is_finished/finisher), unlocked_traditions, available_trees, "
        "available_traditions (all unowned nodes with kind/is_tree_adopt), and "
        "ascension_perks (adopted, slots, full catalog). can_activate/reason and "
        "category_possible require one engine call per item: null in default mode, "
        "computed when detailed=true.",
        {"type": "object", "properties": {
            "detailed": {"type": "boolean", "description": "Call engine CanActivate for every tree/tradition/perk (slow)."}},
         "additionalProperties": False}, traditions)