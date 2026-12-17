"""Armies (port of ref stellaris_bridge/army_access.cpp, read side).

Linux 4.5.2 layout (taken from the binary's own code: TPdxRefDatabase<CArmy>,
CArmy::IsAlive, CArmy::CalcMaxMorale, CArmy::CalcMoralePercentage,
CArmy::CalcMilitaryPower, CArmy::Initialize):

    TPdxRef<CArmy>::_pDatabase 0x5733A68: slots +0x18 (16 bytes, object at +8),
        capacity +0x20
    CArmy: id +0x10, name (CPersistentName) +0xE0 (raw key CString at +0xF8),
        type +0x138, health i64 +0x140, max_health i64 +0x148, morale (CFixedPoint)
        +0x158, species +0x168, owner +0x16C, colony +0x170, ship +0x174,
        embedded CModifier +0x358 (what CArmy::CalcMaxMorale / CalcMoralePercentage
        pass to CArmyType::CalcMorale; the serialized-index 0x190 is a CPersistent
        token, not this modifier), alive +0x2B9
    CArmyType: key +0x20, occupation +0x351, defensive +0x352, has_morale +0x355

Engine calls (Itanium ABI, main-thread task queue through the bridge):
    CArmy::CalcMilitaryPower() const 0x2235860
        rdi = sret CFixedPoint*, rsi = army; result written to [rdi]
    CArmyType::CalcMorale(CModifier const*) const 0x223BAD0
        rdi = type, rsi = modifier; CFixedPoint returned in rax

Both engine calls are guarded: on a bridge error power / max_morale are null.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

DB = 0x5733A68
A_ID, A_NAME, A_TYPE, A_HP, A_MAXHP = 0x10, 0xE0, 0x138, 0x140, 0x148
A_MORALE = 0x158
A_SPECIES, A_OWNER, A_COLONY, A_SHIP = 0x168, 0x16C, 0x170, 0x174
A_MODIFIER = 0x358
A_ALIVE = 0x2B9
A_NAME_KEY = A_NAME + 0x18
T_KEY, T_OCCUPATION, T_DEFENSIVE, T_MORALE = 0x20, 0x351, 0x352, 0x355
FN_CALC_POWER = 0x2235860
FN_CALC_MORALE = 0x223BAD0
SCALE = 100000.0
INVALID = 0xFFFFFFFF
MAX_SLOTS = 1000000
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "technology_l_english.yml")
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _u8(link, a):
    b = link.read_bytes(a, 1)
    return b[0] if b else 0


def _i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _calc_power(link, p):
    """CArmy::CalcMilitaryPower() const -> CFixedPoint in [rdi] (sret), None on failure."""
    try:
        scratch = link.alloc(0x10)
        link._write(scratch, b"\0" * 0x10)
        link.invoke(FN_CALC_POWER, scratch, p)
        return _i64(link, scratch) / SCALE
    except ObsError:
        return None


def _calc_max_morale(link, tptr, mod_ptr):
    """CArmyType::CalcMorale(CModifier const*) const -> CFixedPoint in rax, None on failure."""
    try:
        raw = link.invoke(FN_CALC_MORALE, tptr, mod_ptr)
    except ObsError:
        return None
    if raw >= 1 << 63:
        raw -= 1 << 64
    return raw / SCALE


def _r1(v):
    return round(v * 10.0) / 10.0


def _pct(v, mx):
    return round(v * 1000.0 / mx) / 10.0 if mx and mx > 0 else 0.0


def _army_row(link, p, loc, light=False):
    tptr = _u64(link, p + A_TYPE)
    if tptr < 0x10000:
        return None
    key = link._string(tptr + T_KEY)
    if not key:
        return None
    hp = _i64(link, p + A_HP) / SCALE
    maxhp = _i64(link, p + A_MAXHP) / SCALE
    has_morale = bool(_u8(link, tptr + T_MORALE))
    power = None if light else _calc_power(link, p)
    row = {
        "army_id": _u32(link, p + A_ID),
        "name": "" if light else util.persistent_name(link, p + A_NAME),
        "name_key": link._string(p + A_NAME_KEY),
        "type_key": key,
        "type_name": loc.get(key),
        "is_defense": bool(_u8(link, tptr + T_DEFENSIVE)),
        "is_occupation": bool(_u8(link, tptr + T_OCCUPATION)),
        "has_morale": has_morale,
        "power": _r1(power) if power is not None else None,
        "health": _r1(hp),
        "max_health": _r1(maxhp),
        "health_percent": _pct(hp, maxhp),
        "species_id": _u32(link, p + A_SPECIES) & 0xFFFFFF,
        "colony_id": _u32(link, p + A_COLONY) & 0xFFFFFF,
        "embarked": _u32(link, p + A_SHIP) != INVALID,
    }
    if has_morale:
        if light:
            row["morale"] = None
            row["max_morale"] = None
            row["morale_percent"] = None
        else:
            morale = _i64(link, p + A_MORALE) / SCALE
            max_morale = _calc_max_morale(link, tptr, p + A_MODIFIER)
            row["morale"] = _r1(morale)
            row["max_morale"] = _r1(max_morale) if max_morale is not None else None
            row["morale_percent"] = (_pct(morale, max_morale)
                                     if max_morale is not None else None)
    return row


def _all_armies(link, light=False):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    own_id = _u32(link, int(country, 16) + 0x20)
    base = int(link.status()["base"], 16)
    db = _u64(link, base + DB)
    if db < 0x10000:
        raise ObsError("army database is null")
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= MAX_SLOTS:
        raise ObsError("army database array is not available")
    loc = _loc()
    armies = []
    table = link.read_bytes(arr, cap * 16)
    for i in range(len(table) // 16):
        slot = table[i * 16:i * 16 + 16]
        p = int.from_bytes(slot[8:16], "little")
        if p < 0x10000 or p >= 0x800000000000:
            continue
        if _u32(link, p + A_OWNER) != own_id:
            continue
        if not _u8(link, p + A_ALIVE):
            continue
        row = _army_row(link, p, loc, light)
        if row is None or row["army_id"] == INVALID:
            continue
        armies.append(row)
    return armies


def read_armies(link):
    armies = _all_armies(link)
    return {"count": len(armies), "armies": armies,
            "note": "name is the engine-rendered persistent name; power via "
                    "CArmy::CalcMilitaryPower, max_morale via CArmyType::CalcMorale "
                    "(CModifier at army+0x358)"}


def read_planet_armies(link, planet_id):
    from .planets import read_planet
    planet = read_planet(link, planet_id)
    colony = planet.get("colony_id")
    if colony is None:
        return {"planet_id": planet_id, "count": 0, "armies": [], "note": "planet has no colony"}
    armies = [a for a in _all_armies(link) if a["colony_id"] == colony]
    return {"planet_id": planet_id, "colony_id": colony, "count": len(armies),
            "armies": armies}


def register(server, link):
    def handler(_args):
        try:
            return read_armies(link)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_armies",
        "The player's ground armies: id, engine-rendered name, type key and localized "
        "type name, defensive/occupation/morale flags, combat power (engine call), "
        "health/max/percent, current morale/max/percent for types with morale, species, "
        "colony and whether embarked.",
        {"type": "object", "additionalProperties": False}, handler)

    def planet_armies(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return read_planet_armies(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_planet_armies",
        "Armies stationed on one planet (resolved through its colony id): id, "
        "engine-rendered name, type key/name, flags, combat power, health, morale "
        "(when the type has morale), species, embarked.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, planet_armies)
