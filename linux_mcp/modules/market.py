"""Market (port of ref stellaris_bridge/market_manager.cpp, read-only GetMarketInfo/GetSummary).

Linux 4.5.2 layout (from sdk_linux_ent_452.hpp + targeted_452.cpp):
    CGameState::AccessMarket()      *(void**)(gs + 0xAD8)
    CStrategicResourceDatabase::_pInstance 0x57542A0: array +8, count +0x14
    CStrategicResource: name std::string +0x30, base stockpile cap i64 +0x110
        (negative = uncapped), trade batch amount i64 +0x158, base price i64 +0x160
        (CMarket::CalcResourceTradeAmount reads res+0x158, CalcResourcePriceForAmount
        reads +0x158/+0x160 -- same offsets as the Windows build)
    CMarket::enabled (galactic market founded) u8 +0x128
        (CMarket::IsGalacticMarketEnabled returns *(u8*)(this+296))
    CMarket::monthly_trades 0x50 (CPdxArray: data@field, count@field+0xC, items 0x30)
    SMonthlyTradeData: trade_data 0x8, amount 0x20, price 0x24, id 0x28
    STradeData: resource 0x8, trade_type 0x10, country 0x14
    stockpile: *(*(country + 0x2A50) + 0x28) table (via link.resources())

Unlock filter (ref IsResourceUnlocked): the 5 core resources are always unlocked; the 6
strategic resources need their tech.  Linux CTechnologyStatus lives at country + 0x15E0
(header tech_status 0x16A0 - 0xC0): researched array data *(u64*)(base+0x20), count
u32(base+0x2C), 0x28-byte entries with CTechnology* at entry+0x10 and its key at +0x20.
If that array cannot be read the filter is skipped (unlock_filter=false) instead of
hiding every strategic resource.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import util

GS_RVA = 0x5733568
MARKET_ACCESS = 0xAD8
RES_DB_RVA = 0x57542A0
CM_ENABLED = 0x128
CM_MONTHLY = 0x50
ITEM_SIZE = 0x30
M_TRADE_DATA, M_AMOUNT, M_PRICE, M_ID = 0x08, 0x20, 0x24, 0x28
T_RESOURCE, T_TYPE, T_COUNTRY = 0x08, 0x10, 0x14
RES_NAME = 0x30
RES_BASE_MAX, RES_BATCH_AMOUNT, RES_BATCH_PRICE = 0x110, 0x158, 0x160
CC_TECH_STATUS = 0x16A0 - 0xC0
TS_RESEARCHED_DATA, TS_RESEARCHED_COUNT = 0x20, 0x2C
TECH_ENTRY_SIZE, TECH_ENTRY_PTR, TECH_KEY = 0x28, 0x10, 0x20
FEE = 0.30
SCALE = 100000.0
CORE_RESOURCES = ("energy", "minerals", "food", "consumer_goods", "alloys")
STRATEGIC_TECH = {
    "volatile_motes": "volatile_motes",
    "exotic_gases": "exotic_gases",
    "rare_crystals": "rare_crystals",
    "sr_living_metal": "living_metal",
    "sr_zro": "zro",
    "sr_dark_matter": "dark_matter",
}


def _u8(link, a):
    b = link.read_bytes(a, 1)
    return b[0] if b else 0


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _market(link):
    base = int(link.status()["base"], 16)
    gs = _u64(link, base + GS_RVA)
    if gs < 0x10000:
        raise ObsError("no game state (front end?)")
    m = _u64(link, gs + MARKET_ACCESS)
    if m < 0x10000:
        raise ObsError("market pointer is null")
    return m


def _res_db(link):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + RES_DB_RVA)
    if db < 0x10000:
        return 0, 0
    arr = _u64(link, db + 0x08)
    count = _u32(link, db + 0x14)
    return arr, count


def _enabled(link, market):
    """CMarket::IsGalacticMarketEnabled (enabled flag at CMarket+0x128)."""
    if market < 0x10000:
        return False
    try:
        return bool(_u8(link, market + CM_ENABLED))
    except ObsError:
        return False


def _researched_tech_keys(link, country):
    """Script keys of the country's researched technologies (CTechnologyStatus)."""
    base = country + CC_TECH_STATUS
    data = _u64(link, base + TS_RESEARCHED_DATA)
    count = _u32(link, base + TS_RESEARCHED_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count <= 8192:
        return None
    keys = []
    for i in range(min(count, 2048)):
        tech = _u64(link, data + i * TECH_ENTRY_SIZE + TECH_ENTRY_PTR)
        if tech > 0x10000:
            key = link._string(tech + TECH_KEY)
            if key:
                keys.append(key)
    return keys if keys else None


def _is_unlocked(key, tech_keys):
    if key in CORE_RESOURCES:
        return True
    if tech_keys is None:
        return True  # cannot read researched list: keep the resource visible
    req = STRATEGIC_TECH.get(key)
    if not req:
        return False
    return any(req in t for t in tech_keys)


def _monthly(link, market, own_id):
    data = _u64(link, market + CM_MONTHLY)
    count = _u32(link, market + CM_MONTHLY + 0x0C)
    out = []
    if data < 0x10000 or not 0 < count <= 4096:
        return out
    loc = util.loc()
    for i in range(count):
        item = data + i * ITEM_SIZE
        trade = item + M_TRADE_DATA
        if _u32(link, trade + T_COUNTRY) != own_id:
            continue
        res = _u64(link, trade + T_RESOURCE)
        key = link._string(res + RES_NAME) if res > 0x10000 else ""
        ttype = _u32(link, trade + T_TYPE)
        out.append({"order_id": _u32(link, item + M_ID), "resource": key,
                    "localized_name": loc.expand(key) if key else "",
                    "action": "buy" if ttype == 0 else "sell" if ttype == 1 else "unknown",
                    "amount": _u32(link, item + M_AMOUNT),
                    "max_unit_price": _u32(link, item + M_PRICE)})
    return out


def get_summary(link):
    """MarketManager::GetSummaryJson equivalent."""
    country = link.country().get("country")
    country = int(country, 16) if country else 0
    market = 0
    try:
        market = _market(link) if country else 0
    except ObsError:
        market = 0
    is_gm = _enabled(link, market)
    normal_count = 0
    if country:
        tech_keys = None
        try:
            tech_keys = _researched_tech_keys(link, country)
        except ObsError:
            tech_keys = None
        normal_count = len(CORE_RESOURCES)
        if tech_keys is not None:
            for key in STRATEGIC_TECH:
                if _is_unlocked(key, tech_keys):
                    normal_count += 1
    return {
        "is_galactic_market": is_gm,
        "market_fee_percent": FEE * 100.0,
        "settlement_currency": "trade",
        "normally_tradable_commodities_count": normal_count,
    }


def read_market(link):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    country = int(country, 16)
    own_id = _u32(link, country + 0x20)
    market = _market(link)
    arr, count = _res_db(link)
    loc = util.loc()

    tech_keys = None
    try:
        tech_keys = _researched_tech_keys(link, country)
    except ObsError:
        tech_keys = None
    unlock_filter = tech_keys is not None

    stocks = (link.resources().get("resources") or {})
    resources = []
    for i in range(min(count, 256)):
        res = _u64(link, arr + i * 8) if arr > 0x10000 else 0
        if res < 0x10000:
            continue
        amt = _i64(link, res + RES_BATCH_AMOUNT)
        price = _i64(link, res + RES_BATCH_PRICE)
        if amt <= 0 or price <= 0:
            continue
        key = link._string(res + RES_NAME)
        if not key:
            continue
        if not _is_unlocked(key, tech_keys):
            continue
        batch_size = round(amt / SCALE, 6)
        batch_price = round(price / SCALE, 6)
        unit = batch_price / batch_size if batch_size else 1.0
        resources.append({
            "key": key,
            "localized_name": loc.expand(key),
            "batch_size": batch_size,
            "unit_base_price": round(unit, 6),
            "buy_price_per_unit": round(unit * (1 + FEE), 6),
            "sell_price_per_unit": round(unit * (1 - FEE), 6),
            "stockpile": (stocks.get(key) or {}).get("stockpile", 0.0),
        })

    monthly = _monthly(link, market, own_id)
    summary = {
        "is_galactic_market": _enabled(link, market),
        "market_fee_percent": FEE * 100.0,
        "settlement_currency": "trade",
        "normally_tradable_commodities_count": len(CORE_RESOURCES) + sum(
            1 for k in STRATEGIC_TECH if tech_keys is not None and _is_unlocked(k, tech_keys)),
    }
    return {
        "is_galactic_market": summary["is_galactic_market"],
        "market_fee_percent": FEE * 100.0,
        "settlement_currency": "trade",
        "tradable_resources_count": len(resources),
        "resources": resources,
        "active_monthly_trades_count": len(monthly),
        "monthly_trades": monthly,
        "summary": summary,
        "unlock_filter": unlock_filter,
    }


def register(server, link):
    def handler(_args):
        try:
            return read_market(link)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_market",
        "Market state: tradable resources (key, localized_name, batch size, unit base price, "
        "buy/sell price with 30% fee, stockpile), the player's monthly trade orders, galactic "
        "market flag, and the ref-style summary. Locked strategic resources are filtered out "
        "using the country's researched technologies (CMarket/CTechnologyStatus).",
        {"type": "object", "additionalProperties": False},
        handler)
