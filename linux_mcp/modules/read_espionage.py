"""Read-only espionage views for Stellaris 4.5.2.

CSpyNetwork layout from 4.5.2 decompilation (GetOwner/GetTarget/GetName):
  object id +8; owner country ref +24 (+0x18); target country ref +28 (+0x1c);
  assigned leader ref +32 (+0x20).
  CalcCurrentLevel() 0x2017840, CalcMaxSpyNetworkLevel() 0x2017830.
TPdxRef<CSpyNetwork>::_pDatabase 0x5733B28: slots +0x18 (stride 16, object at +8),
  capacity +0x20.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import util

SPY_NETWORK_DB = 0x5733B28
FN_CURRENT_LEVEL = 0x2017840
FN_MAX_LEVEL = 0x2017830
INVALID = 0xFFFFFF


def _ptr_ok(v):
    return 0x10000 < v < 0x7FFFFFFFFFFF


def read_spy_networks(link, only_player=True):
    country = link.country().get("country")
    own_id = None
    if country:
        own_id = util.u32(link, int(country, 16) + 0x20) & 0xFFFFFF
    target_owner = own_id if only_player else None
    base = util.base_addr(link)
    db = util.u64(link, base + SPY_NETWORK_DB)
    if not _ptr_ok(db):
        return {"spy_networks": [], "total_spy_networks": 0}
    arr = util.u64(link, db + 0x18)
    cap = util.u32(link, db + 0x20)
    if not _ptr_ok(arr) or not 0 < cap <= 65536:
        return {"spy_networks": [], "total_spy_networks": 0}
    rows = []
    for i in range(cap):
        obj = util.u64(link, arr + i * 16 + 8)
        if not _ptr_ok(obj):
            continue
        sid = util.u32(link, obj + 8) & 0xFFFFFF
        owner = util.u32(link, obj + 24) & 0xFFFFFF
        if target_owner is not None and owner != target_owner:
            continue
        target = util.u32(link, obj + 28) & 0xFFFFFF
        leader = util.u32(link, obj + 32) & 0xFFFFFF
        level = None
        max_level = None
        try:
            level = link.invoke(FN_CURRENT_LEVEL, obj)
            max_level = link.invoke(FN_MAX_LEVEL, obj)
            if level is not None:
                level = int(level) & 0xFFFFFFFF
            if max_level is not None:
                max_level = int(max_level) & 0xFFFFFFFF
        except Exception:
            pass
        rows.append({
            "spy_network_id": sid,
            "owner_country_id": None if owner == INVALID else owner,
            "target_country_id": None if target == INVALID else target,
            "leader_id": None if leader == INVALID else leader,
            "level": level,
            "max_level": max_level,
        })
    return {"spy_networks": rows, "total_spy_networks": len(rows)}


def register(server, link):
    def handler(args):
        try:
            only = args.get("only_player")
            return read_spy_networks(link, True if only is None else bool(only))
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_spy_networks",
        "Espionage spy networks (4.5.2 CSpyNetwork DB): network id, owner/target country ids, "
        "assigned leader id, current and max network level. only_player defaults true.",
        {"type": "object",
         "properties": {"only_player": {"type": "boolean"}},
         "additionalProperties": False},
        handler)