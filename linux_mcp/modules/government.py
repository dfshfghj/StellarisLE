"""Government and civics (port of ref stellaris_bridge/government_manager.cpp, read parity).

Linux 4.5.2 runtime layout (verified against the 4.5.2 binary):

    council = *(CCountry + 0x18F0)             (CCountry::government 0x19B0 - 0xC0)
    CGovernment: vtable +0x0, country +0x8, type ptr +0x10, authority ptr +0x18,
        civics CPdxArray {vptr@0x20, data@0x28, cap@0x30, count@0x34},
        council positions CPdxArray {vptr@0x38, data@0x40, cap@0x48, count@0x4C},
        origin ptr +0x50, heir ref +0x58,
        agenda ptr +0x60, agenda progress i64 fixed point +0x68
    keys are CString fields (std::string at ptr + 0x20)
    ethics: data *(CCountry + 0x1570), count u32 at +0x1578
    ruler: u32 TPdxRef at CCountry + 0x1AE0 (CCountry::GetRuler)
    council positions: TPdxRef<CCouncilPosition> DB 0x57339D8, slots +0x18 (stride 16,
        object at +8; fallback stride 8); country +0x18, leader +0x1C, type +0x20
    CGovernmentCivicType DB 0x572F130 (arr +0x50, count +0x5C); key +0x20, cost (+0x48)
    CCouncilAgenda DB 0x572EFB0 (arr +0x50, count +0x5C); key +0x20
    CCouncilAgenda::GetCost 0x2323C30 (this=agenda, country, CString* reason) -> i64 rax
    CCountry::CalcTotalCivicPoints 0x2341E30 (country) -> int eax
    SEthicGovernmentConfiguration ctor(CCountry const*) 0x253F0F0 / dtor 0x1C15820
    CGovernmentCivicType::IsPossible 0x1C2A6E0 (civic, config, flags, country, reason)

Engine calls for agenda cost, civic points, civic requirements and agenda validation are
guarded: when the main-thread hook / engine is unavailable they report null/false (or
fall back to the unfiltered agenda list) instead of failing the read.
"""
from __future__ import annotations

import math

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

COUNCIL = 0x18F0
G_TYPE, G_AUTH, G_ORIGIN = 0x10, 0x18, 0x50
CIVICS, CIVICS_COUNT = 0x28, 0x34
AGENDA, AGENDA_PROGRESS = 0x60, 0x68
ETHICS, ETHICS_COUNT = 0x1570, 0x1578
CIVIC_DB = 0x572F130
AGENDA_DB = 0x572EFB0
DB_ARR, DB_COUNT = 0x50, 0x5C
CIVIC_KEY, CIVIC_COST = 0x20, 0x48
CP_DB = 0x57339D8
CP_COUNTRY, CP_LEADER, CP_TYPE = 0x18, 0x1C, 0x20
RULER_FIELD = 0x1AE0
SCALE = 100000.0

FN_AGENDA_COST = 0x2323C30
FN_TOTAL_CIVIC_POINTS = 0x2341E30
# The bridge's `invoke` only passes 4 registers (rdi..rcx), so IsPossible's 5th
# argument (r8 = CString* reason) cannot be supplied directly.  Replicate its body with
# the same engine helpers (all <= 4 args): restrictions (+0x1e0) check, Moddable::CanAdd
# (this = civic + 0x1f0), and restrictions (+0x1e8) check.
FN_RESTRICTIONS_MET = 0x1C359E0
FN_CIVIC_CAN_ADD = 0x1C24440
FN_CIVIC_CAN_REMOVE = 0x1C248E0
CIVIC_RESTRICTIONS_1 = 0x1E0
CIVIC_RESTRICTIONS_2 = 0x1E8
CIVIC_MODDABLE = 0x1F0
FN_ETHIC_CFG_CTOR = 0x253F0F0
FN_ETHIC_CFG_DTOR = 0x1C15820
FN_CAN_CHANGE_GOV = 0x2380DA0
FN_REFORM_COST = 0x23811B0

INVALID = 0xFFFFFFFF
LIMIT = 0x7FFFFFFFFFFF

FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "technology_l_english.yml", "federations_l_english.yml", "leaders_l_english.yml",
         "paragon_1_l_english.yml", "paragon_2_l_english.yml", "paragon_3_l_english.yml",
         "paragon_4_l_english.yml", "origins_l_english.yml",
         "civic_and_origin_concepts_l_english.yml",
         "name_lists/name_list_HUMAN1_l_english.yml",
         "name_lists/name_list_MAM4_l_english.yml",
         "name_lists/common_names_l_english.yml")
_LOC = None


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
    return link._string(ptr + 0x20) if ptr > 0x10000 else ""


def _node(link, loc, ptr):
    key = _key(link, ptr)
    return {"key": key, "name": loc.get(key) if key else None}


def _pairs(link, loc, data, count):
    out = []
    if 0x10000 < data < LIMIT and 0 < count < 64:
        for i in range(count):
            p = _u64(link, data + i * 8)
            if p > 0x10000:
                out.append(_node(link, loc, p))
    return out


def _agenda_name(loc, key):
    if not key:
        return ""
    loc_key = "council_agenda_" + key + "_name"
    name = loc.get(loc_key)
    return key if name == loc_key else name


def _fixed_to_2(raw):
    if raw >= 0:
        return math.floor(raw / 1000.0 + 0.5) / 100.0
    return -math.floor(-raw / 1000.0 + 0.5) / 100.0


def _agenda_raw_cost(link, agenda, country):
    try:
        raw = link.invoke(FN_AGENDA_COST, agenda, country, 0)
        if raw >= (1 << 63):
            raw -= 1 << 64
        return raw
    except ObsError:
        return None


def _civic_points_total(link, country):
    try:
        v = link.invoke(FN_TOTAL_CIVIC_POINTS, country) & 0xFFFFFFFF
        if v >= 0x80000000:
            v -= 0x100000000
        return v
    except ObsError:
        return None


def _ethic_config(link, country):
    try:
        cfg = link.alloc(0x100)
        util.write_mem(link, cfg, b"\0" * 0x100)
        link.invoke(FN_ETHIC_CFG_CTOR, cfg, country)
        return cfg
    except ObsError:
        return 0


def _civic_possible(link, civic, cfg, country, reason_ptr=0, flags=1):
    """CGovernmentCivicType::IsPossible equivalent within the 4-arg bridge limit."""
    if not cfg or not civic:
        return None
    r1 = _u64(link, civic + CIVIC_RESTRICTIONS_1)
    if 0x10000 < r1 < LIMIT:
        try:
            if not (link.invoke(FN_RESTRICTIONS_MET, r1, cfg, country, reason_ptr) & 0xFF):
                return False
        except ObsError:
            return None
    if flags & 1:
        try:
            if not (link.invoke(FN_CIVIC_CAN_ADD, civic + CIVIC_MODDABLE, country,
                                reason_ptr) & 0xFF):
                return False
        except ObsError:
            return None
    if flags & 2:
        try:
            if not (link.invoke(FN_CIVIC_CAN_REMOVE, civic + CIVIC_MODDABLE, country,
                                reason_ptr) & 0xFF):
                return False
        except ObsError:
            return None
    r2 = _u64(link, civic + CIVIC_RESTRICTIONS_2)
    if 0x10000 < r2 < LIMIT:
        try:
            if not (link.invoke(FN_RESTRICTIONS_MET, r2, cfg, country, reason_ptr) & 0xFF):
                return False
        except ObsError:
            return None
    return True


def _reform_status(link, country):
    try:
        reason = util.make_cstring(link)
    except ObsError:
        return {"can_reform": None, "reform_cost_unity": None, "unity_stockpile": None}
    try:
        can = bool(link.invoke(FN_CAN_CHANGE_GOV, country, reason) & 0xFF)
    except ObsError:
        can = None
    why = util.render_markup(util.read_cstring(link, reason))
    try:
        raw = link.invoke(FN_REFORM_COST, country)
        if raw >= (1 << 63):
            raw -= 1 << 64
    except ObsError:
        raw = None
    try:
        unity = (link.resources().get("resources") or {}).get("unity", {}).get("stockpile")
    except ObsError:
        unity = None
    if raw is None:
        cost = None
    else:
        cost = round(raw / 100000.0, 2)
    out = {"can_reform": can, "reform_cost_unity": cost, "unity_stockpile": unity}
    if can is False and why:
        out["reason"] = why
    return out


def _leader_subset(d, full=False):
    if not d:
        return None
    out = {
        "id": d["id"],
        "name": d["name"],
        "class_key": d["class"],
        "class_name": d["class_name"],
        "level": d["level"],
        "age": d["age"],
        "ethic_key": d["ethic"],
        "ethic_name": d["ethic_name"],
    }
    if full:
        out["traits"] = d["traits"]
        out["trait_selections_available"] = d["trait_selections_available"]
        out["trait_options"] = d["trait_options"]
        out["trait_upgrade_options"] = d["trait_upgrade_options"]
    return out


def _council_seats(link, country, own_id, ruler_raw, loc, base_addr):
    from . import leaders as leaders_mod
    dbt = leaders_mod.leader_db_info(link, base_addr)

    ruler_assigned = ruler_raw != INVALID
    ruler_detail = None
    if ruler_assigned:
        ruler_detail = leaders_mod.read_leader_by_id(link, dbt, ruler_raw, ruler_raw, loc)
    seats = [{
        "seat_index": 0,
        "position_key": "ruler",
        "position_name": loc.get("RULER"),
        "leader_id": (ruler_raw & 0xFFFFFF) if ruler_assigned else INVALID,
        "leader_raw_id": ruler_raw if ruler_assigned else INVALID,
        "is_ruler": True,
        "is_assigned": ruler_assigned,
        "leader": _leader_subset(ruler_detail, full=True),
    }]

    db = _u64(link, base_addr + CP_DB)
    if db < 0x10000:
        return seats, ruler_detail
    for stride, add, data_off in ((16, 8, 0x18), (8, 0, 0x08)):
        data = _u64(link, db + data_off)
        cap = _u32(link, db + 0x20)
        if not 0x10000 < data < LIMIT or not 0 < cap <= 65536:
            continue
        found = []
        for i in range(cap):
            pos = _u64(link, data + i * stride + add)
            if pos < 0x10000 or _u32(link, pos + CP_COUNTRY) != own_id:
                continue
            tptr = _u64(link, pos + CP_TYPE)
            key = _key(link, tptr) if tptr > 0x10000 else ""
            leader_raw = _u32(link, pos + CP_LEADER)
            assigned = leader_raw != INVALID
            detail = None
            if assigned:
                detail = leaders_mod.read_leader_by_id(link, dbt, leader_raw, ruler_raw, loc)
            found.append({
                "seat_index": len(seats) + len(found),
                "position_key": key,
                "position_name": loc.get(key) if key else None,
                "leader_id": (leader_raw & 0xFFFFFF) if assigned else INVALID,
                "leader_raw_id": leader_raw,
                "is_ruler": False,
                "is_assigned": assigned,
                "leader": _leader_subset(detail, full=True),
            })
        if found:
            seats.extend(found)
            break
    return seats, ruler_detail


def _available_agendas(link, base, loc, country, country_id):
    entries = []
    db = _u64(link, base + AGENDA_DB)
    if db < 0x10000:
        return [], False
    items = _u64(link, db + DB_ARR)
    count = _u32(link, db + DB_COUNT)
    if not 0x10000 < items < LIMIT or not 0 < count <= 4096:
        return [], False
    for i in range(min(count, 512)):
        p = _u64(link, items + i * 8)
        if p < 0x10000:
            continue
        key = _key(link, p)
        if key:
            entries.append((p, key))
    if not entries:
        return [], False

    validated = True
    chosen = entries
    try:
        from .. import engine
        chosen = []
        for p, key in entries:
            with engine.EngineCommand(link, "set_council_agenda_command") as cmd:
                cmd.set("country", country_id)
                cmd.set_string("name", key)
                if cmd.valid():
                    chosen.append((p, key))
    except ObsError:
        validated = False
        chosen = entries
    except Exception:
        validated = False
        chosen = entries

    out = []
    for p, key in chosen:
        item = {"key": key, "name": _agenda_name(loc, key), "possible": True if validated else None}
        if validated:
            raw = _agenda_raw_cost(link, p, country)
            if raw is not None:
                item["cost"] = _fixed_to_2(raw)
        out.append(item)
    return out, validated


def read_government(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    loc = _loc()
    base_addr = int(link.status()["base"], 16)

    council = _u64(link, country + COUNCIL)
    if council < 0x10000:
        raise ObsError("council object is null (government not initialised yet)")

    gt = _node(link, loc, _u64(link, council + G_TYPE))
    auth = _node(link, loc, _u64(link, council + G_AUTH))
    origin = _node(link, loc, _u64(link, council + G_ORIGIN))
    civics = _pairs(link, loc, _u64(link, council + CIVICS),
                    _u32(link, council + CIVICS_COUNT))
    ethics = _pairs(link, loc, _u64(link, country + ETHICS), _u32(link, country + ETHICS_COUNT))

    agenda_ptr = _u64(link, council + AGENDA)
    agenda = _node(link, loc, agenda_ptr)
    agenda["name"] = _agenda_name(loc, agenda["key"]) if agenda["key"] else agenda["name"]
    raw_progress = int.from_bytes(link.read_bytes(council + AGENDA_PROGRESS, 8),
                                  "little", signed=True)
    progress = _fixed_to_2(raw_progress)
    raw_cost = None
    if 0x10000 < agenda_ptr < LIMIT:
        raw_cost = _agenda_raw_cost(link, agenda_ptr, country)
    agenda_cost = _fixed_to_2(raw_cost) if raw_cost is not None else None
    agenda_ready = bool(raw_cost is not None and raw_progress >= raw_cost)

    own_id = _u32(link, country + 0x20)
    ruler_raw = _u32(link, country + RULER_FIELD)
    seats, ruler_detail = _council_seats(link, country, own_id, ruler_raw, loc, base_addr)
    available_agendas, _agendas_validated = _available_agendas(
        link, base_addr, loc, country, own_id)

    return {
        "summary": {
            "ruler_name": ruler_detail["name"] if ruler_detail else "",
            "active_agenda": agenda["key"],
            "active_agenda_name": agenda["name"],
            "agenda_progress": progress,
            "agenda_cost": agenda_cost,
            "agenda_ready": agenda_ready,
            "councilor_count": len(seats),
        },
        "government_type": gt,
        "government_type_name": gt["name"],
        "authority": auth,
        "authority_name": auth["name"],
        "origin": origin,
        "origin_name": origin["name"],
        "civics": civics,
        "ethics": ethics,
        "ruler": _leader_subset(ruler_detail),
        "agenda": {
            "key": agenda["key"],
            "name": agenda["name"],
            "progress": progress,
            "cost": agenda_cost,
            "is_ready": agenda_ready,
        },
        "available_agendas": available_agendas,
        "council_seats": seats,
    }


def read_government_summary(link):
    """Memory-only summary fields for get_status (no agenda validation/catalog loops)."""
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    loc = _loc()
    base_addr = int(link.status()["base"], 16)
    council = _u64(link, country + COUNCIL)
    if council < 0x10000:
        raise ObsError("council object is null (government not initialised yet)")
    agenda_ptr = _u64(link, council + AGENDA)
    agenda_key = _key(link, agenda_ptr)
    agenda_name = _agenda_name(loc, agenda_key) if agenda_key else ""
    raw_progress = int.from_bytes(link.read_bytes(council + AGENDA_PROGRESS, 8),
                                  "little", signed=True)
    raw_cost = _agenda_raw_cost(link, agenda_ptr, country) if 0x10000 < agenda_ptr < LIMIT else None
    agenda_cost = _fixed_to_2(raw_cost) if raw_cost is not None else None
    agenda_ready = bool(raw_cost is not None and raw_progress >= raw_cost)
    own_id = _u32(link, country + 0x20)
    ruler_raw = _u32(link, country + RULER_FIELD)
    ruler_name = ""
    if ruler_raw != INVALID:
        from . import leaders as leaders_mod
        dbt = leaders_mod.leader_db_info(link, base_addr)
        d = leaders_mod.read_leader_by_id(link, dbt, ruler_raw, ruler_raw, loc)
        if d:
            ruler_name = d.get("name") or ""
    councilors = 1 if ruler_raw != INVALID else 0
    db = _u64(link, base_addr + CP_DB)
    if db >= 0x10000:
        for stride, add_off, data_off in ((16, 8, 0x18), (8, 0, 0x08)):
            data = _u64(link, db + data_off)
            cap = _u32(link, db + 0x20)
            if not 0x10000 < data < LIMIT or not 0 < cap <= 65536:
                continue
            n = 0
            for i in range(cap):
                pos = _u64(link, data + i * stride + add_off)
                if pos < 0x10000:
                    continue
                if _u32(link, pos + CP_COUNTRY) == own_id and _u32(link, pos + CP_LEADER) != INVALID:
                    n += 1
            if n:
                councilors += n
                break
    return {
        "ruler_name": ruler_name,
        "active_agenda": agenda_key,
        "active_agenda_name": agenda_name,
        "agenda_progress": _fixed_to_2(raw_progress),
        "agenda_cost": agenda_cost,
        "agenda_ready": agenda_ready,
        "councilor_count": councilors,
    }


def read_civics(link, civic_key=None):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    loc = _loc()
    base = int(link.status()["base"], 16)

    council = _u64(link, country + COUNCIL)
    if council < 0x10000:
        raise ObsError("council object is null (government not initialised yet)")
    current = []
    data = _u64(link, council + CIVICS)
    count = _u32(link, council + CIVICS_COUNT)
    if 0x10000 < data < LIMIT and 0 < count < 32:
        for i in range(count):
            p = _u64(link, data + i * 8)
            if p < 0x10000:
                continue
            key = _key(link, p)
            current.append({"key": key, "name": loc.get(key),
                            "cost": _u32(link, p + CIVIC_COST)})
    adopted = {c["key"] for c in current}
    used = sum(c["cost"] for c in current)
    total = _civic_points_total(link, country)
    free = (total - used) if total is not None else None
    reform = _reform_status(link, country)
    can_reform = reform.get("can_reform")

    raw_catalog = []
    db = _u64(link, base + CIVIC_DB)
    if db > 0x10000:
        arr = _u64(link, db + DB_ARR)
        n = _u32(link, db + DB_COUNT)
        if 0x10000 < arr < LIMIT and 0 < n < 10000:
            for i in range(min(n, 1000)):
                p = _u64(link, arr + i * 8)
                if p < 0x10000:
                    continue
                key = _key(link, p)
                if key:
                    raw_catalog.append((p, key, _u32(link, p + CIVIC_COST)))

    config = _ethic_config(link, country) if raw_catalog else 0
    catalog = []
    broken = not config
    civic_detail = None
    try:
        for p, key, cost in raw_catalog:
            is_adopted = key in adopted
            is_possible = None
            if not broken:
                is_possible = _civic_possible(link, p, config, country, 0)
                if is_possible is None:
                    broken = True
            reason = None
            if is_adopted:
                can_adopt = False
                reason = "already adopted"
            elif free is not None and cost > free:
                can_adopt = False
                reason = f"not enough civic points ({free} free, costs {cost})"
            elif is_possible is False:
                can_adopt = False
                reason = "civic requirements not met"
            elif is_possible is None:
                can_adopt = None
            elif can_reform is False:
                can_adopt = False
                reason = "government reform not possible now"
                if reform.get("reason"):
                    reason += ": " + reform["reason"]
            else:
                can_adopt = True
            entry = {
                "key": key,
                "name": loc.get(key),
                "cost": cost,
                "is_adopted": is_adopted,
                "is_possible": is_possible,
                "can_adopt": can_adopt,
            }
            if reason:
                entry["reason"] = reason
            catalog.append(entry)
            if civic_key and key == civic_key:
                requirements = None
                met = is_possible
                if config:
                    try:
                        reason_cs = util.make_cstring(link)
                        ok = _civic_possible(link, p, config, country, reason_cs)
                        text = util.render_markup(util.read_cstring(link, reason_cs))
                        if ok is not None:
                            met = ok
                        if text:
                            requirements = text
                    except ObsError:
                        pass
                detail = {
                    "key": key,
                    "name": loc.get(key),
                    "cost": cost,
                    "is_adopted": is_adopted,
                    "is_possible": met,
                    "can_adopt": can_adopt,
                }
                if requirements:
                    detail["requirements"] = requirements
                if can_adopt is False:
                    blockers = []
                    if is_adopted:
                        blockers.append("already adopted")
                    if free is not None and cost > free:
                        blockers.append(
                            f"not enough civic points ({free} free, costs {cost})")
                    if met is False:
                        blockers.append("civic requirements not met (see requirements)")
                    if can_reform is False:
                        blockers.append("government reform not possible now" +
                                        (": " + reform["reason"]
                                         if reform.get("reason") else ""))
                    if reason and reason not in blockers:
                        blockers.append(reason)
                    if blockers:
                        detail["blocked_by"] = blockers
                civic_detail = detail
    finally:
        if config:
            try:
                link.invoke(FN_ETHIC_CFG_DTOR, config)
            except ObsError:
                pass

    adoptable = [{"key": c["key"], "name": c["name"], "cost": c["cost"]}
                 for c in catalog if c.get("can_adopt") is True]
    out = {
        "success": True,
        "civics": current,
        "civic_points": {"total": total, "used": used, "free": free},
        "reform": reform,
        "available_civics": catalog,
        "adoptable_civics": adoptable,
    }
    if civic_key:
        if civic_detail is None:
            out["civic"] = {"key": civic_key, "found": False}
        else:
            out["civic"] = civic_detail
    return out


def register(server, link):
    def handler(_args):
        try:
            return read_government(link)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_government",
        "Government and Council state: type/authority/origin (key + localized name), "
        "civics, ethics, ruler leader details, active council agenda (key, localized name, "
        "progress, cost and ready flag from the engine when available), available agendas, "
        "and every council seat with its assigned leader's class, level, age, ethic, "
        "traits and trait options.",
        {"type": "object", "additionalProperties": False},
        handler)

    def civics(args):
        key = args.get("civic_key")
        if key is not None and not isinstance(key, str):
            raise ToolError("civic_key must be a string")
        try:
            return read_civics(link, key or None)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_civics",
        "Adopted civics (key/name/cost), civic points (total/used/free), reform status, "
        "and the civic catalogue with is_adopted, is_possible (engine requirement check) "
        "and can_adopt; adoptable_civics lists what the game would accept now. Optional "
        "civic_key returns a focused `civic` entry with its requirements text and "
        "blocked_by reasons.",
        {"type": "object",
         "properties": {"civic_key": {"type": "string",
                                      "description": "Optional civic key to inspect in detail"}},
         "additionalProperties": False},
        civics)
