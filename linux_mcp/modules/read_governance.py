"""Read-only governance views for Stellaris 4.5.2: policies, factions, elections.

Layouts from 4.5.2 decompilation:
  * CCountry policy data: CPdxArray<SPolicyData,int> at +0x1B60, data ptr +0x1B68,
    count u32 +0x1B74; SPolicyData is 32 bytes (group ptr +8, option ptr +16).
    CPolicyGroupDB 0x572F030 (db+0x50 array / +0x5C count, key +0x20); options at
    group+0x2C0 array / +0x2CC count, key +0x20.  (CSetPolicyCommand / ChangePolicy)
  * CPopFaction DB 0x5733AD8; country ref +0x20, type ptr +0x18, cached support
    +0x28 and approval +0x38 (CFixedPoint), CPersistentName +0x58.
    (Initialize / UpdateCachedValues / RandomizeName)
  * CCountry election pointer +0x1900, next election date raw +0x18FC; ruler +0x1AE0.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import government, util

POLICY_GROUP_DB = 0x572F030
POLICY_OPTIONS_DATA, POLICY_OPTIONS_N = 0x2C0, 0x2CC
POLICY_DATA_PTR, POLICY_DATA_N = 0x1B68, 0x1B74
FACTION_DB = 0x5733AD8
INVALID = 0xFFFFFF


def _fixed(v):
    return round(v / 65536.0, 4)


def _ptr_ok(v):
    return 0x10000 < v < 0x7FFFFFFFFFFF


def _db_entries(link, base, rva, key_off=0x20):
    db = util.u64(link, base + rva)
    if not _ptr_ok(db):
        return []
    arr = util.u64(link, db + 0x50)
    n = util.u32(link, db + 0x5C)
    if not _ptr_ok(arr) or not 0 < n <= 20000:
        return []
    out = []
    for i in range(n):
        p = util.u64(link, arr + i * 8)
        if not _ptr_ok(p):
            continue
        try:
            key = link._string(p + key_off)
        except Exception:
            key = ""
        if key:
            out.append((p, key))
    return out


def _policy_options(link, group):
    arr = util.u64(link, group + POLICY_OPTIONS_DATA)
    n = util.u32(link, group + POLICY_OPTIONS_N)
    if not _ptr_ok(arr) or not 0 < n <= 512:
        return []
    out = []
    for i in range(n):
        p = util.u64(link, arr + i * 8)
        if not _ptr_ok(p):
            continue
        try:
            key = link._string(p + 0x20)
        except Exception:
            key = ""
        if key:
            out.append((p, key))
    return out


def read_policies(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    cp = int(country, 16)
    base = util.base_addr(link)
    groups = _db_entries(link, base, POLICY_GROUP_DB)
    active_by_ptr = {}
    arr = util.u64(link, cp + POLICY_DATA_PTR)
    n = util.u32(link, cp + POLICY_DATA_N)
    if _ptr_ok(arr) and 0 < n <= 512:
        for i in range(n):
            item = arr + i * 32
            g = util.u64(link, item + 8)
            o = util.u64(link, item + 16)
            if g and o:
                active_by_ptr[g] = o
    rows = []
    active = []
    for gp, gkey in groups:
        opts = _policy_options(link, gp)
        active_ptr = active_by_ptr.get(gp)
        active_key = None
        option_rows = []
        for op, okey in opts:
            is_active = bool(active_ptr and op == active_ptr)
            if is_active:
                active_key = okey
            option_rows.append({"key": okey, "is_active": is_active})
        if active_key:
            active.append({"policy_key": gkey, "option_key": active_key})
        rows.append({
            "key": gkey,
            "current_option_key": active_key,
            "options": option_rows,
        })
    known = {gp for gp, _ in groups}
    opt_keys = {}
    for gp, gkey in groups:
        for op, okey in _policy_options(link, gp):
            opt_keys[op] = (gkey, okey)
    for gp, op in active_by_ptr.items():
        if gp not in known and op in opt_keys:
            gkey, okey = opt_keys[op]
            active.append({"policy_key": gkey, "option_key": okey})
    return {
        "active_policies": active,
        "policies": rows,
        "total_policies": len(rows),
    }


def read_factions(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    cp = int(country, 16)
    own_id = util.u32(link, cp + 0x20) & 0xFFFFFF
    base = util.base_addr(link)
    db = util.u64(link, base + FACTION_DB)
    if not _ptr_ok(db):
        return {"factions": [], "total_factions": 0}
    arr = util.u64(link, db + 0x18)
    cap = util.u32(link, db + 0x20)
    if not _ptr_ok(arr) or not 0 < cap <= 65536:
        return {"factions": [], "total_factions": 0}
    loc = util.loc()
    out = []
    for i in range(cap):
        f = util.u64(link, arr + i * 16 + 8)
        if not _ptr_ok(f):
            continue
        if (util.u32(link, f + 0x20) & 0xFFFFFF) != own_id:
            continue
        fid = util.u32(link, f + 0x8) & 0xFFFFFF
        type_key = ""
        tp = util.u64(link, f + 0x18)
        if _ptr_ok(tp):
            try:
                type_key = link._string(tp + 0x20)
            except Exception:
                type_key = ""
        name = ""
        try:
            name = util.persistent_name(link, f + 0x58)
        except Exception:
            name = ""
        if not name:
            try:
                key = link._string(f + 0x58 + 0x18)
                name = loc.get(key, key) if key else ""
            except Exception:
                name = ""
        support_raw = util.i64(link, f + 0x28)
        approval_raw = util.i64(link, f + 0x38)
        out.append({
            "faction_id": fid,
            "name": name,
            "type_key": type_key or None,
            "support_raw": support_raw,
            "support": _fixed(support_raw),
            "approval_raw": approval_raw,
            "approval": _fixed(approval_raw),
            "country_id": own_id,
        })
    return {"factions": out, "total_factions": len(out)}


def read_elections(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    cp = int(country, 16)
    ep = util.u64(link, cp + 0x1900)
    in_election = bool(ep)
    ruler = util.u32(link, cp + government.RULER_FIELD) & 0xFFFFFF
    election_date_raw = util.u32(link, cp + 0x18FC)
    obj_date_raw = None
    if _ptr_ok(ep):
        try:
            obj_date_raw = util.u32(link, ep + 0x14)
        except Exception:
            obj_date_raw = None
    return {
        "in_election": in_election,
        "election_ptr": ep if in_election else 0,
        "next_election_date_raw": election_date_raw,
        "election_date_raw": obj_date_raw,
        "ruler_leader_id": None if ruler == INVALID else ruler,
        "candidates_note": "4.5.2 candidate array not exposed until CElection layout is decompiled; use get_government for council/leaders",
    }


def register(server, link):
    def _wrap(fn):
        def handler(args):
            try:
                return fn(args)
            except ObsError as e:
                raise ToolError(str(e))
        return handler

    server.add_tool(
        "stellaris_get_policies",
        "Empire policies: policy groups (key), option list with active flags, and active_policies "
        "derived from the 4.5.2 CCountry policy array.",
        {"type": "object", "additionalProperties": False},
        _wrap(lambda a: read_policies(link)))

    server.add_tool(
        "stellaris_get_factions",
        "The player's political factions: id, name, type key, cached support and approval "
        "(CFixedPoint raw + normalized).",
        {"type": "object", "additionalProperties": False},
        _wrap(lambda a: read_factions(link)))

    server.add_tool(
        "stellaris_get_elections",
        "Election state: active election pointer flag, next election date raw value, ruler leader id. "
        "Candidate list is not exposed in 4.5.2 yet (see candidates_note).",
        {"type": "object", "additionalProperties": False},
        _wrap(lambda a: read_elections(link)))