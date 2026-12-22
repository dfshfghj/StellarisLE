"""Contacts / known empires (port of ref stellaris_bridge/contacts_manager.cpp).

Linux layout (verified against the running game 2026-12-14):
    CCountry::relations_manager at country + 0x2B48 (0x2C08 - 0xC0):
        relation pointers  *(u64*)(base + 0x18)
        count              *(u32*)(base + 0x20)
    CRelation: owner u32 +0x8, country u32 +0xC (TPdxRef, id in low 24 bits),
        contact bits +0x120
        (byte0 & 0x08 = communications, byte2 & 0x01 = contact,
         byte1 bits 0x08/0x10/0x20 = commercial/research/migration pact)
    CCountry: id +0x20, name (CPersistentName) 0x1428 (key CString at +0x18),
        type pointer 0x2A38 (key CString at +0x20)
    country lookup: TPdxRefDatabase slots +0x18 (16 bytes, object at +8); slot index is the
        country id

The empire name is built by the engine (CPersistentName::BuildString) so generated names
match the game; the localisation key is the fallback.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

REL = 0x2C08 - 0xC0
REL_DATA = 0x18
REL_COUNT = 0x20
R_OWNER, R_COUNTRY, R_CONTACT = 0x08, 0x0C, 0x120
C_ID, C_NAME, C_NAME_KEY, C_TYPE = 0x20, 0x1428, 0x1428 + 0x18, 0x2A38
INVALID = 0xFFFFFFFF
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "prescripted_l_english.yml", "name_lists/prescripted_countries_names_l_english.yml",
         "random_names/formats_00_empire_names_l_english.yml")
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


def _country_ptr(link, cid):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + 0x5732588)
    if db < 0x10000:
        raise ObsError("country database is null")
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 <= cid < cap:
        return 0
    ptr = _u64(link, arr + cid * 16 + 8)
    return ptr if ptr > 0x10000 else 0


def _country_name(link, loc, other):
    name = util.persistent_name(link, other + C_NAME)
    if name:
        return name
    key = link._string(other + C_NAME_KEY)
    if key:
        return loc.get(key)
    return ""


def read_contacts(link, mode="all"):
    own = link.country().get("country")
    if not own:
        raise ObsError("no player country (front end?)")
    own = int(own, 16)
    own_id = _u32(link, own + C_ID)

    base_rel = own + REL
    data = _u64(link, base_rel + REL_DATA)
    count = _u32(link, base_rel + REL_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 <= count < 1000:
        raise ObsError("relation list not found")

    loc = _loc()
    empires, first = [], []
    for i in range(count):
        rel = _u64(link, data + i * 8)
        if rel < 0x10000:
            continue
        if _u32(link, rel + R_OWNER) != own_id:
            continue
        other_ref = _u32(link, rel + R_COUNTRY)
        other_id = other_ref & 0xFFFFFF
        if other_ref == own_id or other_id == INVALID or other_id == (own_id & 0xFFFFFF):
            continue

        bb = link.read_bytes(rel + R_CONTACT, 3)
        b0 = bb[0] if len(bb) > 0 else 0
        b1 = bb[1] if len(bb) > 1 else 0
        b2 = bb[2] if len(bb) > 2 else 0
        has_comm = bool(b0 & 0x08)
        has_contact = bool(b2 & 0x01)

        other = _country_ptr(link, other_id)
        if not other:
            continue
        key = link._string(other + C_NAME_KEY)
        name = _country_name(link, loc, other)
        ctype = ""
        ct = _u64(link, other + C_TYPE)
        if ct > 0x10000:
            ctype = link._string(ct + 0x20)

        if has_comm:
            empires.append({
                "country_id": other_id, "name": name, "name_key": key,
                "country_type": ctype or "default", "has_communications": True,
                "treaties": {"commercial_pact": bool(b1 & 0x08),
                             "research_agreement": bool(b1 & 0x10),
                             "migration_pact": bool(b1 & 0x20)},
            })
        elif has_contact:
            first.append({"country_id": other_id, "name": name, "name_key": key,
                          "country_type": ctype or "default",
                          "status": "first_contact_in_progress"})

    out = {"total_known_empires": len(empires),
           "pending_first_contacts_count": len(first)}
    if mode in ("all", "empires"):
        out["empires"] = empires
    if mode in ("all", "first_contacts"):
        out["first_contacts"] = first
    return out


def register(server, link):
    def handler(args):
        mode = (args.get("mode") or "all").lower()
        if mode not in ("all", "empires", "first_contacts"):
            raise ToolError("mode must be all, empires or first_contacts")
        try:
            return read_contacts(link, mode)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_contacts",
        "Known empires and first contacts: country id, localised name/name key, country type, "
        "communications, treaties (commercial/research/migration), first contact status. "
        "mode: all, empires or first_contacts.",
        {"type": "object",
         "properties": {"mode": {"type": "string", "enum": ["all", "empires", "first_contacts"]}},
         "additionalProperties": False},
        handler)

    def overview_handler(args):
        from ..engine_action_adapter import _client

        cid = args.get("country_id")
        if not isinstance(cid, int):
            cid = None
        try:
            client = _client()
            if cid is None:
                hello = client.hello()
                cid = hello.get("player_country_id")
            if cid in (None, 0xFFFFFFFF):
                raise ToolError("no player country (front end?)")
            obs = client.observe([int(cid)])
            names = {}
            treaties = {}
            try:
                known = read_contacts(link, "empires").get("empires") or []
                for e in known:
                    names[e.get("country_id")] = e.get("name", "")
                    treaties[e.get("country_id")] = e.get("treaties") or {}
            except Exception:
                pass
            for cou in obs.get("countries") or []:
                if cou.get("country_id") != int(cid):
                    continue
                dip = cou.get("diplomacy") or {"known_countries": []}
                rows = []
                for r in dip.get("known_countries") or []:
                    rid = r.get("country_id")
                    row = dict(r)
                    row["name"] = names.get(rid, "")
                    if rid in treaties:
                        row["treaties"] = treaties[rid]
                    rows.append(row)
                return {"success": True, "country_id": int(cid), "day": obs.get("day"),
                        "known_countries": rows, "count": len(rows)}
            raise ToolError("country %s is not present in the observation" % cid)
        except ToolError:
            raise
        except Exception as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_diplomacy_overview",
        "Engine observation diplomacy overview: every known country with communications/contact/"
        "at_war flags, packed pacts bitfield, localised name and commercial/research/migration "
        "treaty flags. Optional country_id defaults to the player country.",
        {"type": "object",
         "properties": {"country_id": {"type": "integer"}},
         "additionalProperties": False},
        overview_handler)
