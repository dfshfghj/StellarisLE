"""Technology / research state (port of ref stellaris_bridge/tech_manager.cpp).

Linux layout (from CTechnologyStatus::WriteMembers and IsResearchingTechnology(ETechArea),
verified against the running game on 2026-12-14):

    base = CCountry + 0x15E0          (CTechnologyStatus::this; 0x16A0 - 0xC0)
    queue area:  data  *(base + 0x50 + area*0x18)
                 count  *(u32)(base + 0x5C + area*0x18)
                 item i: 0x28 bytes, technology pointer at item+0x00
    candidates:  *(base + 0x108 + area*0x18) pointer array, count at +0x14
    CTechnology: key std::string at +0x20, tier u32 at +0x60, cost u64 at +0x68 (/50000)

area order is 0 physics, 1 society, 2 engineering.  The output fields match the ref
GetResearchStateJson (area, area_name, current{is_researching,key,name,tier,cost},
candidates[key,name,tier,cost]).  Actions (select/cancel research) are exposed through
linux_mcp/actions.py (stellaris_select_research / stellaris_cancel_research).
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser

BASE = 0x15E0
QUEUE = 0x50
QUEUE_COUNT = 0x5C
STRIDE = 0x18
ITEM_SIZE = 0x28
ITEM_TECH = 0x18
CAND = 0x108
CAND_DATA = 0x08
CAND_COUNT = 0x14
TECH_KEY = 0x20
TECH_TIER = 0x60
TECH_COST = 0x68
COST_SCALE = 50000

AREAS = ("physics", "society", "engineering")
FILES = ("technology_l_english.yml",)
_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=FILES)
    return _LOC


def _u32(link, addr):
    return int.from_bytes(link.read_bytes(addr, 4), "little")


def _u64(link, addr):
    return int.from_bytes(link.read_bytes(addr, 8), "little")


def _tech(link, ptr, loc):
    key = link._string(ptr + TECH_KEY)
    return {
        "key": key,
        "name": loc.get(key) if key else None,
        "tier": _u32(link, ptr + TECH_TIER),
        "cost": _u64(link, ptr + TECH_COST) // COST_SCALE,
    }


def current_tech_ptr(link, area):
    """CTechnology* of the area's active research, or 0."""
    country = link.country().get("country")
    if not country:
        return 0
    base = int(country, 16) + BASE
    queue = _u64(link, base + QUEUE + area * STRIDE)
    count = _u32(link, base + QUEUE_COUNT + area * STRIDE)
    if queue < 0x10000 or count <= 0:
        return 0
    ptr = _u64(link, queue + ITEM_TECH)
    if ptr > 0x10000 and link._string(ptr + TECH_KEY).startswith("tech_"):
        return ptr
    return 0


def read_state(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    base = int(country, 16) + BASE
    loc = _loc()
    out = {}
    for area, name in enumerate(AREAS):
        queue = _u64(link, base + QUEUE + area * STRIDE)
        count = _u32(link, base + QUEUE_COUNT + area * STRIDE)
        cur = {"is_researching": False, "key": None, "name": None, "tier": 0, "cost": 0}
        if queue > 0x10000 and count > 0:
            ptr = _u64(link, queue + ITEM_TECH)
            if ptr > 0x10000 and link._string(ptr + TECH_KEY).startswith("tech_"):
                cur = {"is_researching": True, **_tech(link, ptr, loc)}

        cand_data = _u64(link, base + CAND + CAND_DATA + area * STRIDE)
        cand_count = _u32(link, base + CAND + CAND_COUNT + area * STRIDE)
        cards = []
        if cand_data > 0x10000 and 0 < cand_count < 32:
            for i in range(cand_count):
                ptr = _u64(link, cand_data + i * 8)
                if ptr > 0x10000:
                    cards.append(_tech(link, ptr, loc))
        out[name] = {"area": area, "area_name": name, "current": cur, "candidates": cards}
    return out


def register(server, link):
    def handler(_args):
        try:
            return read_state(link)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_research_state",
        "Current research and the candidate card pool for all three departments "
        "(physics, society, engineering): area/area_name, current research "
        "(is_researching, key, localised name, tier, cost) and candidates (key/name/tier/cost).",
        {"type": "object", "additionalProperties": False},
        handler)
