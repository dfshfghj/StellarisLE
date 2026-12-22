"""Read-only Grand Archive exhibit views for Stellaris 4.5.2.

CExhibit layout from 4.5.2 decompilation (Init / WriteMembers):
  object id at +8; state byte +20; state flag byte +21; SOwnedSpecimen at +24
  (specimen ref id at +32); owner country raw id at +408 (+0x198).
Exhibit DB instance pointer 0x5733B38 (slots array +0x18, capacity +0x20).
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import util

EXHIBIT_DB = 0x5733B38


def _ptr_ok(v):
    return 0x10000 < v < 0x7FFFFFFFFFFF


def read_exhibits(link, only_player=True):
    country = link.country().get("country")
    own_id = None
    if country:
        own_id = util.u32(link, int(country, 16) + 0x20) & 0xFFFFFF
    target_owner = own_id if only_player else None
    base = util.base_addr(link)
    db = util.u64(link, base + EXHIBIT_DB)
    if not _ptr_ok(db):
        return {"exhibits": [], "total_exhibits": 0}
    arr = util.u64(link, db + 0x18)
    cap = util.u32(link, db + 0x20)
    if not _ptr_ok(arr) or not 0 < cap <= 65536:
        return {"exhibits": [], "total_exhibits": 0}
    rows = []
    for i in range(cap):
        obj = util.u64(link, arr + i * 16 + 8)
        if not _ptr_ok(obj):
            continue
        eid = util.u32(link, obj + 8) & 0xFFFFFF
        owner = util.u32(link, obj + 408) & 0xFFFFFF
        if target_owner is not None and owner != target_owner:
            continue
        rows.append({
            "exhibit_id": eid,
            "owner_country_id": None if owner == 0xFFFFFF else owner,
            "state_raw": util.u8(link, obj + 20),
            "state_flag": bool(util.u8(link, obj + 21)),
            "specimen_raw_id": util.u32(link, obj + 32) & 0xFFFFFF,
        })
    return {"exhibits": rows, "total_exhibits": len(rows)}


def register(server, link):
    def handler(args):
        try:
            only = args.get("only_player")
            return read_exhibits(link, True if only is None else bool(only))
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_exhibits",
        "Grand Archive exhibits (4.5.2 CExhibit DB): exhibit id, owner country id, state byte/flag, "
        "specimen ref id. only_player defaults true.",
        {"type": "object",
         "properties": {"only_player": {"type": "boolean"}},
         "additionalProperties": False},
        handler)