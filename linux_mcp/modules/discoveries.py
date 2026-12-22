"""Discoveries: relics, astral actions, artifact actions (ref discoveries_manager.cpp).

Linux globals (batch table):
    TGameDatabase_CRelicsDatabase_pInstance         0x572F1B0
    TGameDatabase_CArtifactActionsDatabase_pInstance 0x572F1B8
    TGameDatabase_CAstralActionsDatabase_pInstance  0x572F1C0
TGameDatabase stores its array at +0x50 and count at +0x5C; the Linux wrapper is discovered
once per database (data/count candidate pairs, validated by element keys at +0x20).

Held relics are a CPdxArray<CRelic*> whose object starts at CCountry+0x2FF8: data pointer
+0x3000, count +0x300C (verified from CCountry::AddRelic/HasRelic disassembly at
0x23B4BD0/0x23B5560; ref's Windows offsets are +0x30F0/+0x30FC).

can_activate is evaluated by the engine's own CActivateRelicCommand::IsValid (payload not
posted); when the probe is unavailable it stays null with blocked_reason explaining why.
"""
from __future__ import annotations

from .. import engine
from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import read_collections, util

DBS = {
    "relics": 0x572F1B0,
    "astral_actions": 0x572F1C0,
    "artifact_actions": 0x572F1B8,
    "specimens": 0x572F008,
}
VEC_CANDIDATES = ((0x50, 0x5C), (0x00, 0x0C), (0x08, 0x14), (0x08, 0x10), (0x18, 0x20))
OWNED_RELICS, OWNED_RELICS_COUNT = 0x3000, 0x300C
RELIC_KEY = 0x20
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "technology_l_english.yml", "ancient_relics_l_english.yml",
         "astral_planes_l_english.yml", "grand_archive_l_english.yml")
_cache = {}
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


def _db_vector(link, base, rva):
    db = _u64(link, base + rva)
    if db < 0x10000:
        return 0, 0
    key = (db, rva)
    if key in _cache:
        return _cache[key]
    for data_off, count_off in VEC_CANDIDATES:
        data = _u64(link, db + data_off)
        count = _u32(link, db + count_off)
        if not 0x10000 < data < 0x7FFFFFFFFFFF or not 1 <= count <= 4096:
            continue
        hits = 0
        for i in range(min(count, 5)):
            p = _u64(link, data + i * 8)
            if p > 0x10000 and link._string(p + RELIC_KEY):
                hits += 1
        if hits:
            _cache[key] = (data, count)
            return _cache[key]
    return 0, 0


def _entries(link, data, count, loc, limit=4096):
    out = []
    for i in range(min(count, limit)):
        p = _u64(link, data + i * 8)
        if p < 0x10000:
            continue
        key = link._string(p + RELIC_KEY)
        if not key:
            continue
        out.append({"key": key, "name": loc.get(key),
                    "description": loc.get(key + "_desc")})
    return out


def _probe_activate(link, cid, relic_key):
    """Ask the engine's CActivateRelicCommand::IsValid without posting."""
    try:
        with engine.EngineCommand(link, "activate_relic_command") as cmd:
            cmd.set("country", cid)
            cmd.set_string("relic", relic_key)
            ok, why = cmd.valid_reason()
        return bool(ok), util.render_markup(why) if why else ""
    except (ObsError, ValueError, TypeError) as e:
        return None, str(e)


def read_discoveries(link, tab="all"):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    cid = _u32(link, country + 0x20) & 0xFFFFFF
    base = int(link.status()["base"], 16)
    loc = _loc()
    out = {"tab": tab}

    if tab in ("all", "relics"):
        data, count = _db_vector(link, base, DBS["relics"])
        held_data = _u64(link, country + OWNED_RELICS)
        held_cnt = _u32(link, country + OWNED_RELICS_COUNT)
        held = []
        if 0x10000 < held_data < 0x7FFFFFFFFFFF and 0 < held_cnt <= 256:
            for i in range(held_cnt):
                p = _u64(link, held_data + i * 8)
                if p < 0x10000:
                    continue
                key = link._string(p + RELIC_KEY)
                if not key:
                    continue
                can_activate, why = _probe_activate(link, cid, key)
                item = {
                    "key": key,
                    "name": loc.get(key),
                    "description": loc.get(key + "_desc"),
                    "passive_effects": loc.get(key + "_passive"),
                    "triumph_effects": loc.get(key + "_triumph"),
                    "can_activate": can_activate,
                }
                if can_activate is None:
                    item["blocked_reason"] = why or "engine validation unavailable"
                elif not can_activate and why:
                    item["blocked_reason"] = why
                held.append(item)
        out["relics"] = {
            "held_count": len(held),
            "total_galaxy_relics": count,
            "can_activate_any": any(r["can_activate"] is True for r in held),
            "held_relics": held,
        }

    for tab_name in ("astral_actions", "artifact_actions"):
        if tab in ("all", tab_name):
            data, count = _db_vector(link, base, DBS[tab_name])
            items = _entries(link, data, count, loc) if data else []
            out[tab_name] = {"total_actions": len(items), "actions": items}

    if tab in ("all", "specimens"):
        data, count = _db_vector(link, base, DBS["specimens"])
        items = _entries(link, data, count, loc) if data else []
        try:
            owned = read_collections.read_exhibits(link, only_player=True)
            exhibits = owned.get("exhibits", [])
        except ObsError:
            exhibits = []
        out["specimens"] = {
            "total_specimens": len(items),
            "specimens": items,
            "owned_exhibits_count": len(exhibits),
            "owned_exhibits": exhibits,
        }

    return out


def register(server, link):
    def handler(args):
        tab = (args.get("tab") or "all").lower()
        if tab not in ("all", "relics", "astral_actions", "artifact_actions", "specimens"):
            raise ToolError("tab must be all, relics, astral_actions, artifact_actions or specimens")
        try:
            return read_discoveries(link, tab)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_discoveries",
        "Discoveries: held relics (key/name/description/passive/triumph effects, "
        "can_activate from the engine command check with blocked_reason), total relics in the "
        "galaxy, astral actions, artifact actions and Grand Archive specimens (catalog plus "
        "owned exhibits with state/specimen ref). "
        "tab: all, relics, astral_actions, artifact_actions or specimens.",
        {"type": "object",
         "properties": {"tab": {"type": "string",
                                "enum": ["all", "relics", "astral_actions", "artifact_actions", "specimens"]}},
         "additionalProperties": False},
        handler)
