"""Player ship designs (port of ref ship_designer.cpp GetShipDesignsJson).

Linux 4.5.2 layout (live-verified offsets, see HANDOFF.md 3.15):
    CCountry::ship_design_collection at country + 0x19C0:
        ship_design CPdxArray data +0x10, count +0x1C
    TPdxRef<CShipDesign>::_pDatabase 0x5733AD0: slots +0x18 (16 bytes, object at +8),
        capacity +0x20
    CShipDesign: id +0x10, stages (growth stage 0) +0x20, name CPersistentName +0x38
        (key CString body +0x18 -> design + 0x50)
    CShipGrowthStage: ship_size +0x8, sections data +0x18 / count +0x24,
        required components data +0x30 / count +0x3C
    CShipSize: key +0x20, flags +0xC8 (bit 1 = is_designable)
    CShipDesignSection: section/template name +0x18, template pointer +0x40,
        installed components data +0x50 / count +0x5C (stride 0x20,
        slot pointer +0x8, component template +0x10)
    CSectionTemplate: slots data +0x178 / count +0x184 (inline CComponentSlot,
        stride 0x98), key CString body +0x148
    CComponentSlot: name +0x18, size_kind +0x94, type_kind +0x95
    CComponentTemplate: key +0x1B0, component set +0x828, size_kind +0x1E0,
        type_kind +0x1E1, power i64 fixed point +0x2A8

Names are built through CPersistentName::BuildString (util.persistent_name) with the
localised name_key as fallback. Non-designable hulls are skipped like the ship designer.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import actions_ship, util

DB = util.SHIPDESIGN_DB
COLLECTION = 0x1A80 - 0xC0
D_ID, D_NAME, D_NAME_KEY = 0x10, 0x38, 0x50
INVALID = 0xFFFFFFFF
STAGE_SHIP_SIZE = actions_ship.STAGE_SHIP_SIZE
STAGE_SECTIONS = actions_ship.STAGE_SECTIONS
STAGE_SECTION_COUNT = actions_ship.STAGE_SECTION_COUNT
STAGE_CORES = actions_ship.STAGE_CORES
STAGE_CORE_COUNT = actions_ship.STAGE_CORE_COUNT
SECTION_NAME = actions_ship.SECTION_NAME
SECTION_TEMPLATE = actions_ship.SECTION_TEMPLATE
SECTION_TEMPLATE_KEY = 0x148
SECTION_COMP_DATA = actions_ship.SECTION_COMP_DATA
SECTION_COMP_COUNT = actions_ship.SECTION_COMP_COUNT
SLOT_NAME = actions_ship.SLOT_NAME
SLOT_SIZE_KIND = actions_ship.SLOT_SIZE_KIND
SLOT_TYPE_KIND = actions_ship.SLOT_TYPE_KIND
COMP_KEY = actions_ship.COMP_KEY
COMP_SET = actions_ship.COMP_SET
COMP_SIZE_KIND = actions_ship.COMP_SIZE_KIND
COMP_TYPE_KIND = actions_ship.COMP_TYPE_KIND
COMP_POWER = 0x2A8
SHIP_SIZE_KEY = 0x20
SHIP_SIZE_FLAGS = 0xC8
DESIGNABLE_FLAG = 1 << 1
VT_WEAPON = 0x522B8A8
VT_UTILITY = 0x522B950
VT_STRIKE = 0x522BA50
SET_KEY = 0x18
FILES = ("main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
         "technology_l_english.yml", "ship_browser_l_english.yml",
         "ship_sections_l_english.yml",
         "name_lists/name_list_HUMAN1_l_english.yml",
         "name_lists/initializers_names_l_english.yml",
         "name_lists/common_names_l_english.yml")
SLOT_SIZE_NAMES = {
    1: "small", 2: "medium", 3: "large", 4: "torpedo", 5: "extra_large",
    6: "titanic", 7: "planet_killer", 8: "hangar", 9: "aux",
    10: "standard", 11: "any",
}
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _str(link, addr):
    if not addr or addr < 0x10000:
        return ""
    try:
        return link._string(addr)
    except Exception:
        return ""


def _u8(link, a):
    try:
        raw = link.read_bytes(a, 1)
        return raw[0] if raw else 0
    except Exception:
        return 0


def _u32(link, a):
    try:
        raw = link.read_bytes(a, 4)
        return int.from_bytes(raw, "little") if len(raw) == 4 else 0
    except Exception:
        return 0


def _u64(link, a):
    try:
        raw = link.read_bytes(a, 8)
        return int.from_bytes(raw, "little") if len(raw) == 8 else 0
    except Exception:
        return 0


def _i64(link, a):
    try:
        raw = link.read_bytes(a, 8)
        return int.from_bytes(raw, "little", signed=True) if len(raw) == 8 else 0
    except Exception:
        return 0


def _ptr_ok(p):
    return 0x10000 < p < 0x7FFFFFFFFFFF


def _slot_size_name(code):
    return SLOT_SIZE_NAMES.get(code, "standard")


def _comp_type(link, comp, base):
    vt = _u64(link, comp) - base
    if vt == VT_WEAPON:
        return "weapon"
    if vt == VT_STRIKE:
        return "strike_craft"
    if vt == VT_UTILITY:
        return "utility"
    return "other"


def _component_info(link, loc, comp, base):
    if not _ptr_ok(comp):
        return None
    key = _str(link, comp + COMP_KEY)
    if not key:
        return None
    name = loc.expand(key) if key else ""
    set_ptr = _u64(link, comp + COMP_SET)
    set_key = _str(link, set_ptr + SET_KEY) if _ptr_ok(set_ptr) else ""
    size_kind = _u8(link, comp + COMP_SIZE_KIND)
    type_kind = _u8(link, comp + COMP_TYPE_KIND)
    return {
        "component_key": key,
        "component_name": name,
        "name": name,
        "size": _slot_size_name(size_kind),
        "size_kind": size_kind,
        "type_kind": type_kind,
        "type": _comp_type(link, comp, base),
        "power": _i64(link, comp + COMP_POWER) / 100000.0,
        "set_key": set_key,
    }


def _design(link, arr, cap, did):
    idx = did & 0xFFFFFF
    if not arr or idx >= cap:
        return 0
    try:
        p = _u64(link, arr + idx * 16 + 8)
        if _ptr_ok(p) and (_u32(link, p + D_ID) & 0xFFFFFF) == idx:
            return p
    except Exception:
        return 0
    return 0


def _read_slots(link, sec, loc, base):
    out = []
    try:
        slots = actions_ship._slots_of(link, sec)
    except Exception:
        slots = []
    for k, slot in enumerate(slots):
        try:
            if not _ptr_ok(slot):
                continue
            slot_name = _str(link, slot + SLOT_NAME)
            size_kind = _u8(link, slot + SLOT_SIZE_KIND)
            type_kind = _u8(link, slot + SLOT_TYPE_KIND)
            try:
                comp_ptr = actions_ship._installed(link, sec, slot)
            except Exception:
                comp_ptr = 0
            info = _component_info(link, loc, comp_ptr, base)
            ckey = info["component_key"] if info else ""
            cname = info["component_name"] if info else ""
            out.append({
                "slot_index": k,
                "slot_name": slot_name,
                "name": slot_name,
                "key": slot_name,
                "size_kind": size_kind,
                "type_kind": type_kind,
                "size": _slot_size_name(size_kind),
                "component_key": ckey,
                "component_name": cname,
                "component": info,
            })
        except Exception:
            continue
    return out


def _read_sections(link, stage, loc, base):
    out = []
    try:
        sections = actions_ship._sections(link, stage)
    except Exception:
        sections = []
    for sec in sections:
        try:
            if not _ptr_ok(sec):
                continue
            name = _str(link, sec + SECTION_NAME)
            tpl = _u64(link, sec + SECTION_TEMPLATE)
            tpl_key = _str(link, tpl + SECTION_TEMPLATE_KEY) if _ptr_ok(tpl) else ""
            tpl_name = loc.get(tpl_key) if tpl_key else ""
            out.append({
                "name": name,
                "template_key": tpl_key,
                "template_name": tpl_name,
                "slots": _read_slots(link, sec, loc, base),
            })
        except Exception:
            continue
    return out


def _read_cores(link, stage, loc, base):
    out = []
    try:
        _data, cores = actions_ship._cores(link, stage)
    except Exception:
        cores = []
    for i, comp_ptr in enumerate(cores):
        try:
            info = _component_info(link, loc, comp_ptr, base)
            key = info["component_key"] if info else ""
            name = info["component_name"] if info else ""
            row = {
                "index": i,
                "component_key": key,
                "component_name": name,
                "component": info,
            }
            if info:
                row.update({
                    "size": info["size"],
                    "size_kind": info["size_kind"],
                    "type_kind": info["type_kind"],
                    "type": info["type"],
                    "power": info["power"],
                    "set_key": info["set_key"],
                })
            out.append(row)
        except Exception:
            continue
    return out


def _read_design(link, design, loc, base):
    did = _u32(link, design + D_ID)
    stage = actions_ship._stage0(link, design)
    size = actions_ship._size_of(link, stage) if stage else 0
    if not _ptr_ok(size):
        return None
    if not (_u64(link, size + SHIP_SIZE_FLAGS) & DESIGNABLE_FLAG):
        return None
    size_key = _str(link, size + SHIP_SIZE_KEY)
    size_name = loc.get(size_key) if size_key else ""
    name_key = _str(link, design + D_NAME_KEY)
    name = util.persistent_name(link, design + D_NAME)
    if not name:
        name = loc.get(name_key) if name_key else ""
    return {
        "design_id": did,
        "name": name,
        "name_key": name_key,
        "ship_size": size_key,
        "ship_size_name": size_name,
        "sections": _read_sections(link, stage, loc, base),
        "core_components": _read_cores(link, stage, loc, base),
    }


def read_designs(link, only=None):
    country = util.country_ptr(link)
    base = util.base_addr(link)

    data = _u64(link, country + COLLECTION + 0x10)
    count = _u32(link, country + COLLECTION + 0x1C)
    if not _ptr_ok(data) or not 0 < count <= 4096:
        raise ObsError("ship design collection is empty or unavailable")

    db = _u64(link, base + DB)
    if db < 0x10000:
        raise ObsError("ship design database is null")
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)

    loc = _loc()
    designs = []
    for i in range(count):
        did = _u32(link, data + i * 4) & 0xFFFFFF
        if did == 0xFFFFFF or (only is not None and did != (only & 0xFFFFFF)):
            continue
        p = _design(link, arr, cap, did)
        if not p:
            try:
                p = actions_ship._design_obj(link, did)
            except Exception:
                p = 0
        if not p:
            continue
        try:
            row = _read_design(link, p, loc, base)
        except Exception:
            row = None
        if row:
            designs.append(row)
    return {
        "count": len(designs),
        "designs": designs,
        "note": ("names via CPersistentName::BuildString with localised name_key fallback; "
                 "hull, sections, slots, installed components and required components read "
                 "from CShipDesign; only designable hulls are listed"),
    }


def register(server, link):
    def handler(args):
        only = args.get("design_id")
        if only is not None and not isinstance(only, int):
            raise ToolError("design_id must be an integer")
        try:
            return read_designs(link, only)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_ship_designs",
        "Your designable ship designs (the hulls the ship designer offers): for each, the "
        "ship size/hull, sections with every slot (slot_index, slot_name, size/type kinds, "
        "equipped component key/name/details or empty), and the required components "
        "(reactor, FTL drive, thrusters, sensor, combat computer, aura ... as the hull "
        "defines them). Use the slot and component keys with stellaris_create_ship_design "
        "/ stellaris_update_ship_design. Optional design_id returns only that design.",
        {"type": "object",
         "properties": {"design_id": {"type": "integer"}},
         "additionalProperties": False}, handler)
