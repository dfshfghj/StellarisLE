"""One megastructure (port of ref stellaris_bridge/galaxy_manager.cpp GetMegastructureJson).

Linux 4.5.2 layout (live-verified where noted):
    TPdxRef<CMegaStructure>::_pDatabase 0x5733AE0 (slots +0x18, 16 bytes, object at +8)
    CMegaStructure: id +0x08, name CPersistentName +0x120 (key CString +0x18),
        type ptr +0x178 (key CString at +0x20), SMegaStructureUpgrade embedded at +0x88
        (upgrade_to ptr +0x90, progress i64 fixed +0x98, halted i32 +0xA0),
        coordinate +0x190 (x +0x08, y +0x10, origin +0x20 = system id), owner +0x1B8,
        planet +0x6B0, dismantle_progress i64 +0x6B8, days i32 +0xC08,
        is_dismantling u8 +0xC0D, economic_scope +0x218
    CPlanet: name CPersistentName +0xF0 (DB 0x5733A08, sparse: searched by id)
    CCountry: name CPersistentName runtime +0x1428 (0x14E8 - 0xC0, key CString +0x18)
    Upgrades: CMegaStructureType::IsPotentiallyUpgradableFrom 0x2A4F530 (via
        actions_galaxy._mega_upgrades), upgrade cost CalcTable<0> 0x22C0D30 scoped to
        the megastructure (util.mega_cost with scope mega+0x218), validation with the
        native upgrade_megastructure_command IsValid (guarded; possible is null on error).
"""
from __future__ import annotations

from .. import engine
from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import galaxy, util

DB = 0x5733AE0
M_ID, M_NAME, M_TYPE = 0x08, 0x120, 0x178
M_UPGRADE_TO, M_UPGRADE_PROGRESS, M_UPGRADE_HALTED = 0x90, 0x98, 0xA0
M_COORD, M_OWNER, M_PLANET = 0x190, 0x1B8, 0x6B0
M_DISMANTLE, M_DAYS, M_DISMANTLING, M_ECON_SCOPE = 0x6B8, 0xC08, 0xC0D, 0x218
PLANET_DB = 0x5733A08
P_ID, P_NAME = 0x18, 0xF0
COORD_X, COORD_Y, COORD_ORIGIN = 0x08, 0x10, 0x20
TYPE_KEY, NAME_KEY = 0x20, 0x18
INVALID = 0xFFFFFF


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _i32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little", signed=True)


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _u8(link, a):
    b = link.read_bytes(a, 1)
    return b[0] if b else 0


def _key(link, ptr, key_off=TYPE_KEY):
    try:
        return link._string(ptr + key_off) if ptr > 0x10000 else ""
    except ObsError:
        return ""


def _find(link, base, mid):
    db = _u64(link, base + DB)
    if db < 0x10000:
        return 0
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
        return 0
    idx = mid & 0xFFFFFF
    if idx < cap:
        p = _u64(link, arr + idx * 16 + 8)
        if p > 0x10000 and (_u32(link, p + M_ID) & 0xFFFFFF) == idx:
            return p
    return 0


def _planet_name(link, base, planet_id):
    p = galaxy._slot_obj(link, base, PLANET_DB, planet_id)
    if not p or (_u32(link, p + P_ID) & 0xFFFFFF) != planet_id:
        _by_system, by_id = galaxy._planet_index(link, base)
        p = by_id.get(planet_id, 0)
    if not p:
        return ""
    return galaxy._pname(link, p + P_NAME)


def read_megastructure(link, mid):
    base = util.base_addr(link)
    country, own_id = galaxy._player(link)
    p = _find(link, base, mid)
    if not p:
        raise ObsError(f"megastructure {mid} not found")
    loc = util.loc()

    owner_id = _u32(link, p + M_OWNER) & 0xFFFFFF
    owner = owner_id if owner_id != INVALID else None
    system_id = _u32(link, p + M_COORD + COORD_ORIGIN) & 0xFFFFFF
    sys_obj = 0
    if system_id != INVALID:
        try:
            sys_obj = util.ref_lookup(link, "system", system_id)[0]
        except ObsError:
            sys_obj = 0
    intel = galaxy._intel(link, country, sys_obj) if sys_obj else 0
    if owner != own_id and (not sys_obj or intel < 2):
        raise ObsError(f"megastructure {mid} is not visible to the player")

    tkey = _key(link, _u64(link, p + M_TYPE))
    out = {"id": mid, "type": tkey,
           "type_name": loc.get(tkey) if tkey else None}
    name = galaxy._pname(link, p + M_NAME)
    if name:
        out["name"] = name
    try:
        x = _i64(link, p + M_COORD + COORD_X)
        y = _i64(link, p + M_COORD + COORD_Y)
        out["x"] = round(x / 100000.0, 2)
        out["y"] = round(y / 100000.0, 2)
    except ObsError:
        pass
    if system_id != INVALID:
        out["system_id"] = system_id
        if sys_obj:
            sname = galaxy._system_name(link, base, system_id, sys_obj)
            out["system"] = sname
            out["system_name"] = sname
    if owner is not None:
        out["owner_id"] = owner
        oname = galaxy._country_name(link, base, owner)
        out["owner"] = oname
        out["owner_name"] = oname
    planet_id = _u32(link, p + M_PLANET) & 0xFFFFFF
    if planet_id != INVALID:
        out["planet_id"] = planet_id
        pname = _planet_name(link, base, planet_id)
        if pname:
            out["planet"] = pname
            out["planet_name"] = pname
    if _u8(link, p + M_DISMANTLING):
        out["dismantling"] = True

    to_key = _key(link, _u64(link, p + M_UPGRADE_TO))
    if to_key:
        try:
            progress = _i64(link, p + M_UPGRADE_PROGRESS)
            halted = _i32(link, p + M_UPGRADE_HALTED) != 0
        except ObsError:
            progress, halted = 0, False
        to_name = loc.get(to_key)
        out["upgrading"] = {
            "to": to_key,
            "to_name": to_name,
            "progress_days": float(round(progress / 100000.0)),
            "halted": halted,
        }
        out["upgrade_name"] = to_name

    # legacy keys (kept for compatibility with the earlier numeric subset)
    out["days"] = _i32(link, p + M_DAYS)
    try:
        out["dismantle_progress"] = round(
            _i64(link, p + M_DISMANTLE) / 100000.0, 2)
    except ObsError:
        out["dismantle_progress"] = 0.0
    out["upgrade_type"] = to_key or None

    if owner != own_id:
        out["note"] = ("only the owner's megastructures list the upgrades it offers; "
                       "names via persistent names, costs/validation via guarded engine calls")
        return out

    ups = []
    try:
        from . import actions_galaxy
        types = actions_galaxy._mega_upgrades(link, base, country, p)
    except ObsError:
        actions_galaxy = None
        types = []
    mega_obj, mega_raw = 0, mid
    if actions_galaxy is not None:
        try:
            mega_obj, mega_raw = util.ref_lookup(link, "megastructure", mid)
        except ObsError:
            mega_obj, mega_raw = 0, mid
    for t in types:
        key = actions_galaxy._mega_type_key(link, t)
        row = {"type": key, "name": loc.get(key) if key else ""}
        try:
            row["cost"] = util.mega_cost(link, t, country, p + M_ECON_SCOPE)
        except ObsError:
            row["cost"] = {}
        try:
            with engine.EngineCommand(link, "upgrade_megastructure_command") as cmd:
                cmd.set("paying_country", own_id)
                cmd.set("object", mega_raw if mega_obj else mid)
                cmd.set("type", t)
                ok, why = cmd.valid_reason()
            row["possible"] = bool(ok)
            if why:
                row["reason"] = util.render_markup(why)
        except ObsError:
            row["possible"] = None
        ups.append(row)
    out["upgrades"] = ups
    out["note"] = ("names via persistent names; upgrading cost via CalcTable<0>; "
                   "possible/reason via the native upgrade command's IsValid (null when "
                   "the engine check is unavailable)")
    return out


def register(server, link):
    def handler(args):
        mid = args.get("megastructure_id")
        if not isinstance(mid, int):
            raise ToolError("megastructure_id is required")
        try:
            return read_megastructure(link, mid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_megastructure",
        "One megastructure (Layer 2): type, name, owner, system, planet, an upgrade under "
        "way (target, days done, halted) and, for the player's own, the upgrades its view "
        "offers with the engine's cost, possible and the game's reason when not.",
        {"type": "object",
         "properties": {"megastructure_id": {"type": "integer"}},
         "required": ["megastructure_id"], "additionalProperties": False}, handler)
