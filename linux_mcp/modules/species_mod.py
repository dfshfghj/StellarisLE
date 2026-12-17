"""Species genetic-modification info: current traits with engine costs, free points/picks and the
trait catalog (port of ref species_manager GetSpeciesModificationInfoJson).

    TPdxRef<CSpecies>::_pDatabase 0x5732598 (slots +0x18)
    CSpecies: id 0x10, base_ref 0x38, name 0x48 (CPersistentName key std::string at +0x18 ->
        0x60), portrait (CString) 0x180 (std::string text at +0x10 -> 0x190),
        traits (CTraitSet) 0x1B0
    CTraitSet: data 0x10, count 0x1C; CTrait key std::string at +0x148
    CTraitDatabase: traits data 0x10, count 0x1C
    CTrait::GetCost(trait, country)        0x20F5240
    NSpeciesModification::HasFreeSpeciesTraitPoints(country, species, int* points, int* picks)
                                            0x1FDF850
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

SPECIES_DB = 0x5732598
TRAIT_DB = 0x5759110
S_ID, S_BASE, S_TRAITS = 0x10, 0x38, 0x1B0
S_NAME_KEY = 0x48 + 0x18
S_PORTRAIT, S_PORTRAIT_TEXT = 0x180, 0x180 + 0x10
TS_DATA, TS_COUNT = 0x10, 0x1C
TRAIT_KEY = 0x148
DB_DATA, DB_COUNT = 0x10, 0x1C
FN_TRAIT_COST = 0x20F5240
FN_FREE_POINTS = 0x1FDF850
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "prescripted_l_english.yml",
         "name_lists/common_names_l_english.yml")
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
    for off in (S_PORTRAIT_TEXT, S_PORTRAIT):
        text = _string(link, sp + off)
        if _printable(text):
            return text
    return ""


def _species(link, base, sid):
    db = util.u64(link, base + SPECIES_DB)
    if db < 0x10000:
        return 0
    arr = util.u64(link, db + 0x18)
    cap = util.u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
        return 0
    idx = sid & 0xFFFFFF
    limit = min(cap, 1024)
    if idx < limit:
        p = util.u64(link, arr + idx * 16 + 8)
        if p > 0x10000 and (util.u32(link, p + S_ID) & 0xFFFFFF) == idx:
            return p
    for i in range(limit):
        p = util.u64(link, arr + i * 16 + 8)
        if p > 0x10000 and (util.u32(link, p + S_ID) & 0xFFFFFF) == idx:
            return p
    return 0


def _trait_key(link, trait):
    return _string(link, trait + TRAIT_KEY)


_COST_CACHE = {}


def _trait_cost(link, trait, country):
    ck = (country, trait)
    if ck in _COST_CACHE:
        return _COST_CACHE[ck]
    try:
        raw = link.invoke(FN_TRAIT_COST, trait, country)
    except ObsError:
        return None
    v = raw & 0xFFFFFFFF
    v = v - 0x100000000 if v >= 0x80000000 else v
    _COST_CACHE[ck] = v
    return v


def read_modification_info(link, species_id):
    st = link.status()
    if not st.get("base"):
        raise ObsError("observation bridge is not ready")
    base = int(st["base"], 16)
    c = link.country().get("country")
    if not c:
        raise ObsError("no player country (front end?)")
    country = int(c, 16)
    species = _species(link, base, species_id)
    if not species:
        raise ObsError(f"species {species_id} not found")
    loc = _loc()

    raw_name = _string(link, species + S_NAME_KEY)
    portrait_class = _portrait(link, species)
    base_low = util.u32(link, species + S_BASE) & 0xFFFFFF
    is_template = (base_low != 0xFFFFFF and base_low != (species_id & 0xFFFFFF))

    traits = []
    current_traits = []
    set_addr = species + S_TRAITS
    data = util.u64(link, set_addr + TS_DATA)
    n = util.u32(link, set_addr + TS_COUNT)
    points_used = picks_used = 0
    if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 64:
        for i in range(n):
            t = util.u64(link, data + i * 8)
            if t < 0x10000:
                continue
            key = _trait_key(link, t)
            if not key:
                continue
            cost = _trait_cost(link, t, country)
            if cost is None:
                cost = 0
            points_used += cost
            if cost:
                picks_used += 1
            name = loc.get(key)
            current_traits.append({"key": key, "name": name, "cost": cost})
            # legacy shape (kept for backward compatibility)
            traits.append({"key": key, "name": name, "cost": cost, "trait_id": t})

    # free points / picks from the engine (as the species view shows them)
    points_free = picks_free = None
    try:
        scratch = link.alloc(8)
        link.invoke(FN_FREE_POINTS, country, species, scratch, scratch + 4)
        buf = link.read_bytes(scratch, 8)
        if len(buf) == 8:
            points_free = int.from_bytes(buf[0:4], "little", signed=True)
            picks_free = int.from_bytes(buf[4:8], "little", signed=True)
    except ObsError:
        pass

    # trait catalog
    catalog = []
    db = util.u64(link, base + TRAIT_DB)
    if db > 0x10000:
        arr = util.u64(link, db + DB_DATA)
        cnt = util.u32(link, db + DB_COUNT)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt < 4000:
            for i in range(cnt):
                t = util.u64(link, arr + i * 8)
                if t < 0x10000:
                    continue
                key = _trait_key(link, t)
                if key:
                    cost = _trait_cost(link, t, country)
                    catalog.append({"key": key, "name": loc.get(key),
                                    "cost": 0 if cost is None else cost})

    points_total = (points_free + points_used) if points_free is not None else None
    picks_total = (picks_free + picks_used) if picks_free is not None else None
    return {
        "success": True,
        "species_id": species_id,
        "name": loc.get(raw_name),
        "key": raw_name,
        "class": portrait_class,
        "base_species_id": base_low if base_low != 0xFFFFFF else None,
        "is_template": is_template,
        "points_total": points_total,
        "points_used": points_used,
        "points_free": points_free,
        "picks_total": picks_total,
        "picks_used": picks_used,
        "picks_free": picks_free,
        "current_traits": current_traits,
        "traits": traits,
        "available_traits_catalog_count": len(catalog),
        "available_traits_catalog": catalog,
        "available_traits_count": len(catalog),
        "available_traits": catalog,
    }


def register(server, link):
    def handler(args):
        sid = args.get("species_id")
        if not isinstance(sid, int):
            raise ToolError("species_id is required")
        try:
            return read_modification_info(link, sid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_species_modification_info",
        "Genetic modification info of a species: name/key/class, base species and template "
        "flag, current traits with engine costs, points/picks used/free/total (engine call) "
        "and the available traits catalog with costs.",
        {"type": "object",
         "properties": {"species_id": {"type": "integer"}},
         "required": ["species_id"], "additionalProperties": False}, handler)
