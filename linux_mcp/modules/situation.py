"""Situation log (port of ref stellaris_bridge/situation_log_manager.cpp).

Linux offsets (sdk_linux_ent_452.hpp; CCountry fields are header - 0xC0):
    CCountry::events at country + 0x2448, a CCountryEventManager
    CCountryEventManager::special_project 0x60 (CPdxArray: data@field, count@+0xC)
    CCountryEventManager::anomalies       0xF8 (ref_array: data@+8, count@+0x14)
    TPdxRef<CSituation>::_pDatabase 0x5733A10: slots +0x18 (16 bytes, object at +8),
        capacity +0x20
    CSituation: id +0x08, target (CPersistentName) +0x1D8, country +0x204,
        type +0x208 (key at +0x20), approach +0x210 (key at +0x18),
        progress +0x218, last_month_progress +0x220, stage +0x570
    CSpecialProjectInstance: id +0x18, days_left +0x1C, type ptr +0x20 (key +0x18),
        debris ref +0x28, coordinate +0x30 {type +0x8, id +0xC}, convert_to +0x1C8
        kind predicates: CSpecialProjectInstance::IsSpeciesModification 0x1F9A810,
        IsUplift 0x1F9A7B0
    CDebris DB 0x5733AA8: slots +0x18, cap +0x20, id +0x20,
        coordinate +0x70 (origin +0x20)
    CPlanet DB 0x5733A08: id +0x18, name (CPersistentName) +0xF0 (key +0x18),
        coordinate +0x30 (origin +0x20), anomaly pointer +0x4D8 (key at +0x20)
    CSpecies: name (CPersistentName) +0x48 (key +0x18)
    CGalacticObject (system): name (CPersistentName) +0x438 (key +0x18)

Persistent names are built through the engine (util.persistent_name) with the localisation
key as fallback, so generated names (species/system/planet) match what the game shows.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

EVENTS = 0x2508 - 0xC0
PROJECTS, PROJECTS_COUNT = 0x60, 0x0C
ANOMALIES, ANOM_DATA, ANOM_COUNT = 0xF8, 0x08, 0x14
SP_ID, SP_DAYS, SP_TYPE, SP_DEBRIS, SP_COORD = 0x18, 0x1C, 0x20, 0x28, 0x30
SP_CONVERT = 0x1C8
TYPE_KEY = 0x18
SPATIAL_TYPE, SPATIAL_ID = 0x08, 0x0C
SIT_DB = 0x5733A10
SIT_ID, SIT_TARGET, SIT_COUNTRY = 0x08, 0x1D8, 0x204
SIT_TYPE, SIT_APPROACH = 0x208, 0x210
SIT_PROGRESS, SIT_MONTHLY, SIT_STAGE = 0x218, 0x220, 0x570
PLANET_DB = 0x5733A08
PLANET_ID, PLANET_COORD, PLANET_NAME, PLANET_ANOMALY = 0x18, 0x30, 0xF0, 0x4D8
ORIGIN = 0x20
ANOMALY_KEY = 0x20
DEBRIS_DB = 0x5733AA8
DEBRIS_ID, DEBRIS_COORD = 0x20, 0x70
SPECIES_NAME = 0x48
SYS_NAME = 0x438
PNAME_KEY = 0x18
FN_IS_SPECIES_MOD = 0x1F9A810
FN_IS_UPLIFT = 0x1F9A7B0
INVALID = 0xFFFFFFFF
SPATIAL_PLANET, SPATIAL_SYSTEM, SPATIAL_DEBRIS = 2, 4, 5
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "situations_l_english.yml", "first_contact_situations_l_english.yml",
         "projects_1_l_english.yml", "projects_2_l_english.yml",
         "projects_3_l_english.yml", "projects_4_l_english.yml",
         "projects_5_l_english.yml")
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _i32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little", signed=True)


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _type_key(link, ptr):
    for off in (TYPE_KEY, 0x20):
        k = link._string(ptr + off)
        if k:
            return k
    return ""


def _persistent_or_key(link, loc, pname_ptr):
    name = util.persistent_name(link, pname_ptr)
    if name:
        return name
    key = link._string(pname_ptr + PNAME_KEY)
    return loc.get(key) if key else ""


def _loc_param(loc, key, param, value):
    text = loc.get(key)
    if text == key:
        return key
    return text.replace("$" + param + "$", value or "")


def _system_name(link, loc, system_id):
    if system_id in (0, INVALID, 0xFFFFFF):
        return ""
    obj, _raw = util.ref_lookup(link, "system", system_id)
    if not obj:
        return ""
    return _persistent_or_key(link, loc, obj + SYS_NAME)


def _debris_obj(link, base, debris_id):
    if debris_id == INVALID:
        return 0
    db = _u64(link, base + DEBRIS_DB)
    if db < 0x10000:
        return 0
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    idx = debris_id & 0xFFFFFF
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536 or idx >= cap:
        return 0
    p = _u64(link, arr + idx * 16 + 8)
    if p < 0x10000:
        return 0
    raw = _u32(link, p + DEBRIS_ID)
    return p if raw == debris_id else 0


def _species_name(link, loc, raw_id):
    if raw_id == INVALID:
        return ""
    sp, _raw = util.ref_lookup(link, "species", raw_id)
    if not sp:
        return ""
    return _persistent_or_key(link, loc, sp + SPECIES_NAME)


def _predicate(link, rva, ptr):
    try:
        return bool(link.invoke(rva, ptr) & 0xFF)
    except (ObsError, ValueError, TypeError):
        return False


def _spatial_names(link, base, loc, ltype, lid):
    out = {}
    if lid == INVALID or ltype == INVALID:
        return out
    if ltype == SPATIAL_PLANET:
        planet, _raw = util.ref_lookup(link, "planet", lid)
        if planet:
            name = _persistent_or_key(link, loc, planet + PLANET_NAME)
            if name:
                out["location_name"] = name
                out["planet_name"] = name
            sid = _u32(link, planet + PLANET_COORD + ORIGIN)
            if sid not in (0, INVALID, 0xFFFFFF):
                out["system_id"] = sid
                sname = _system_name(link, loc, sid)
                if sname:
                    out["system_name"] = sname
    elif ltype == SPATIAL_SYSTEM:
        name = _system_name(link, loc, lid)
        if name:
            out["location_name"] = name
            out["system_name"] = name
    elif ltype == SPATIAL_DEBRIS:
        debris = _debris_obj(link, base, lid)
        if debris:
            sid = _u32(link, debris + DEBRIS_COORD + ORIGIN)
            name = _system_name(link, loc, sid)
            if name:
                out["location_name"] = name
                out["system_name"] = name
    return out


def _situations(link, base, own_id, loc, player_only):
    db = _u64(link, base + SIT_DB)
    if db < 0x10000:
        return []
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 8192:
        return []
    out = []
    for i in range(min(cap, 2048)):
        p = _u64(link, arr + i * 16 + 8)
        if p < 0x10000:
            continue
        owner = _u32(link, p + SIT_COUNTRY)
        is_player = owner == own_id
        if player_only and not is_player:
            continue
        tptr = _u64(link, p + SIT_TYPE)
        key = _type_key(link, tptr) if tptr > 0x10000 else ""
        aptr = _u64(link, p + SIT_APPROACH)
        akey = link._string(aptr + 0x18) if aptr > 0x10000 else ""
        target_name = _persistent_or_key(link, loc, p + SIT_TARGET)
        out.append({
            "id": _u32(link, p + SIT_ID),
            "key": key,
            "name": loc.get(key) if key else None,
            "current_approach": akey,
            "current_approach_name": loc.get(akey) if akey else None,
            "progress": round(_i64(link, p + SIT_PROGRESS) / 100000.0, 2),
            "monthly_change": round(_i64(link, p + SIT_MONTHLY) / 100000.0, 2),
            "stage": _i32(link, p + SIT_STAGE),
            "target_name": target_name or None,
            "owner_country_id": owner,
            "is_player": is_player,
        })
    return out


def _special_projects(link, country, base, loc):
    projects = []
    data = _u64(link, country + EVENTS + PROJECTS)
    count = _u32(link, country + EVENTS + PROJECTS + PROJECTS_COUNT)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < count < 1000):
        return projects
    for i in range(count):
        p = _u64(link, data + i * 8)
        if p < 0x10000:
            continue
        sid = _u32(link, p + SP_ID)
        days_left = _i32(link, p + SP_DAYS)
        tptr = _u64(link, p + SP_TYPE)
        key = _type_key(link, tptr) if tptr > 0x10000 else ""
        debris_id = _u32(link, p + SP_DEBRIS)
        ltype = _u32(link, p + SP_COORD + SPATIAL_TYPE)
        lid = _u32(link, p + SP_COORD + SPATIAL_ID)

        species_mod = _predicate(link, FN_IS_SPECIES_MOD, p)
        uplift = (not species_mod) and _predicate(link, FN_IS_UPLIFT, p)
        rec = {"id": sid}
        species_id = INVALID
        if species_mod or uplift:
            kind = "species_modification" if species_mod else "uplift"
            species_id = _u32(link, p + SP_CONVERT)
            key = "MOD_TRAIT_PROJECT" if species_mod else "UPLIFT_PROJECT"
            species = _species_name(link, loc, species_id)
            name = _loc_param(loc, key, "TEMPLATE" if species_mod else "SPECIES",
                              species)
            rec.update({"key": key, "name": name, "kind": kind})
        else:
            debris = _debris_obj(link, base, debris_id) if debris_id != INVALID else 0
            if debris:
                kind = "debris"
                sys_id = _u32(link, debris + DEBRIS_COORD + ORIGIN)
                system = _system_name(link, loc, sys_id)
                key = "SPECIAL_PROJECT_DEBRIS"
                name = _loc_param(loc, key, "SYSTEM", system)
                rec.update({"key": key, "name": name, "kind": kind,
                            "debris_id": debris_id})
            else:
                kind = "project"
                rec.update({"key": key, "name": loc.get(key) if key else "",
                            "kind": kind})
        if days_left >= 0:
            rec["days_left"] = days_left
        if species_id != INVALID:
            rec["species_id"] = species_id
        rec["location_type"] = ltype
        rec["location_id"] = lid
        rec.update(_spatial_names(link, base, loc, ltype, lid))
        projects.append(rec)
    return projects


def _anomalies(link, country, loc):
    anomalies = []
    arr = country + EVENTS + ANOMALIES
    adata = _u64(link, arr + ANOM_DATA)
    acount = _u32(link, arr + ANOM_COUNT)
    if not (0x10000 < adata < 0x7FFFFFFFFFFF and 0 < acount < 4096):
        return anomalies
    for i in range(acount):
        planet_ref = _u32(link, adata + i * 4)
        if planet_ref == INVALID:
            continue
        planet, _raw = util.ref_lookup(link, "planet", planet_ref)
        if not planet:
            continue
        anomaly = _u64(link, planet + PLANET_ANOMALY)
        if anomaly < 0x10000:
            continue
        key = link._string(anomaly + ANOMALY_KEY)
        if not key:
            continue
        planet_name = _persistent_or_key(link, loc, planet + PLANET_NAME)
        rec = {"planet_id": planet_ref, "planet_name": planet_name,
               "key": key, "name": loc.get(key)}
        sys_id = _u32(link, planet + PLANET_COORD + ORIGIN)
        if sys_id not in (0, INVALID, 0xFFFFFF):
            rec["system_id"] = sys_id
            sname = _system_name(link, loc, sys_id)
            if sname:
                rec["system_name"] = sname
        anomalies.append(rec)
    return anomalies


def read_situation_log(link, player_only=True):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    own_id = _u32(link, country + 0x20)
    base = int(link.status()["base"], 16)
    loc = _loc()

    projects = _special_projects(link, country, base, loc)
    anomalies = _anomalies(link, country, loc)
    situations = _situations(link, base, own_id, loc, player_only)
    return {
        "summary": {
            "situations_count": sum(1 for s in situations if s["is_player"]),
            "special_projects_count": len(projects),
            "anomalies_count": len(anomalies),
        },
        "situations": situations,
        "special_projects": projects,
        "anomalies": anomalies,
        "player_only_filter": bool(player_only),
    }


def register(server, link):
    def handler(args):
        po = args.get("player_only", True)
        if not isinstance(po, bool):
            raise ToolError("player_only must be a boolean")
        try:
            return read_situation_log(link, po)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_situation_log",
        "Situation log: situations (id, key/name, approach, progress, monthly change, stage, "
        "target, owner), special projects (kind project/species_modification/uplift/debris, "
        "localised name, days left, species, location) and discovered unresearched anomalies "
        "(planet id/name, anomaly key/name). Optional player_only (default true) filters "
        "situations to the player's own.",
        {"type": "object",
         "properties": {"player_only": {"type": "boolean"}},
         "additionalProperties": False}, handler)
