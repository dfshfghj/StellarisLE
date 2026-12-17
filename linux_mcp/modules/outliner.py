"""Outliner summary (port of ref outliner_manager GetOutlinerSummaryJson and the category lists).

Linux 4.5.2 layouts:
    CCountry: capital +0x1520, owned fleets manager +0x2C80 (data@0, count@+0xC,
        entry 0x20, fleet ref +8), fleet template manager array data +0x2568,
        count +0x2574 (header fleet_template_manager 0x2618 - 0xC0 + 8 + 8/0x14).
    TPdxRef<CFleetTemplate>::_pDatabase 0x5733A58: fleet ref at template +0x88.
    CFleet DB 0x572D078: id +0x30, ship_class u8 +0x1278, military_power i64 +0x308,
        name CPersistentName +0x3F0.
    Colonies/sectors use the sectors/planets helpers (4.5.2 CColony cached stats,
    construction queue, status alerts).
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import armies, fleets, planets, sectors, util

COLONY_DB = planets.COLONY_DB
CIVILIAN_CLASSES = {"shipclass_constructor", "shipclass_colonizer",
                    "shipclass_science_ship", "shipclass_transport",
                    "shipclass_mining_station", "shipclass_research_station",
                    "shipclass_habitat_station", "shipclass_observation_station"}
MILITARY_CLASSES = {"shipclass_military", "shipclass_military_station",
                    "shipclass_military_special", "shipclass_gravity_snare",
                    "shipclass_entropy_conduit", "shipclass_starbase"}
TFT_DATA = 0x2568
TFT_COUNT = 0x2574
FT_FLEET = 0x88


def _loc():
    return util.loc()


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _fleet_template_military(link, base, light=False):
    """Military fleets listed through the country's fleet-template manager (ref behaviour)."""
    rows = []
    seen = set()
    country = link.country().get("country")
    if not country:
        return rows
    own = int(country, 16)
    try:
        data = util.u64(link, own + TFT_DATA)
        cnt = util.u32(link, own + TFT_COUNT)
    except ObsError:
        return rows
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < cnt < 512):
        return rows
    fleets_data = {}
    if not light:
        try:
            fleets_data = {f["fleet_id"]: f for f in fleets.read_fleets(link)["fleets"]}
        except ObsError:
            fleets_data = {}
    for i in range(cnt):
        try:
            tid = util.u32(link, data + i * 4) & 0xFFFFFF
        except ObsError:
            continue
        ft, _raw = util.ref_lookup(link, "fleet_template", tid)
        if not ft:
            continue
        try:
            fid = util.u32(link, ft + FT_FLEET) & 0xFFFFFF
        except ObsError:
            continue
        if fid == 0 or fid == 0xFFFFFF or fid in seen:
            continue
        seen.add(fid)
        fobj = fleets._fleet_obj(link, base, fid) if hasattr(fleets, "_fleet_obj") else 0
        row = fleets_data.get(fid) or {}
        power = row.get("military_power", 0.0) or 0.0
        name = row.get("name") or row.get("name_key") or ""
        if fobj:
            try:
                power = round(util.i64(link, fobj + fleets.F_POWER) / fleets.SCALE, 1)
            except ObsError:
                pass
            if light:
                name = link._string(fobj + fleets.F_NAME_KEY)
            else:
                try:
                    name = util.persistent_name(link, fobj + fleets.F_NAME)
                except ObsError:
                    name = row.get("name_key", "")
                if not name:
                    name = link._string(fobj + fleets.F_NAME_KEY)
        rows.append({
            "fleet_id": fid,
            "template_id": tid,
            "name": name,
            "military_power": power,
            "total_ships": row.get("total_ships"),
            "total_quota": row.get("total_quota"),
            "can_reinforce": row.get("can_reinforce"),
            "status": row.get("status"),
        })
    return rows


def read_outliner(link, include_alerts=True, light=False):
    country = link.country().get("country")
    if not country:
        raise ObsError("no player country (front end?)")
    base = util.base_addr(link)
    own = int(country, 16)
    own_id = util.u32(link, own + 0x20) & 0xFFFFFF
    capital_cid = util.u32(link, own + 0x1520) & 0xFFFFFF

    sec_data = sectors.read_sectors(link, include_alerts and not light)
    sectors_list = []
    all_colonies = []
    for sec in sec_data["sectors"]:
        cols = []
        for col in sec["colonies"]:
            all_colonies.append(col)
            cols.append({
                "colony_id": col["colony_id"],
                "planet_id": col["planet_id"],
                "name": col["name"],
                "size": col["size"],
                "is_capital": col["is_capital"],
                "is_colonizing": col["is_colonizing"],
                "pops": col["pops"],
                "status": col["status"],
                "has_construction": col["has_construction"],
                "status_alerts_count": col["status_alerts_count"],
            })
        sectors_list.append({
            "sector_id": sec["sector_id"],
            "sector_name": sec["sector_name"],
            "capital_planet_id": sec["capital_planet_id"],
            "capital_planet_name": sec["capital_planet_name"],
            "is_core": sec["is_core"],
            "colonies_count": len(cols),
            "total_pops": sec["total_pops"],
            "total_pops_raw": sec["total_pops_raw"],
            "colonies_summary": cols,
            "colonies": sec["colonies"],
        })
    frontier = sec_data["unassigned_colonies"]
    all_colonies.extend(frontier)

    total_pops = round(sum(c["pops"] for c in all_colonies), 2)
    total_pops_raw = sum(c["pops_raw"] for c in all_colonies)
    capital = next((c for c in all_colonies if c["is_capital"]), None)
    capital_system = ""
    if capital:
        sys_id = capital.get("system_id")
        if sys_id is not None:
            capital_system = planets.system_name(link, base, sys_id)

    # Military fleets: fleet-template list first (ref), fall back to owned fleets.
    mil_rows = _fleet_template_military(link, base, light=light)
    try:
        fl = (fleets.read_fleets_light(link) if light else fleets.read_fleets(link))["fleets"]
    except ObsError:
        fl = []
    if not mil_rows:
        for f in fl:
            if f.get("ship_class") in MILITARY_CLASSES:
                mil_rows.append({
                    "fleet_id": f.get("fleet_id"),
                    "template_id": f.get("fleet_template_id"),
                    "name": f.get("name") or f.get("name_key", ""),
                    "military_power": f.get("military_power", 0.0),
                    "total_ships": None,
                    "total_quota": None,
                    "can_reinforce": None,
                    "status": None,
                })
    military_total_power = round(sum(float(r.get("military_power") or 0.0) for r in mil_rows), 1)

    # Civilian fleets grouped by class (ref GetCivilianFleetsJson)
    science_ships, construction_ships, colony_ships, transport_fleets = [], [], [], []
    for f in fl:
        cls = f.get("ship_class")
        if cls not in CIVILIAN_CLASSES:
            continue
        entry = {"fleet_id": f.get("fleet_id"),
                 "name": f.get("name") or f.get("name_key", ""),
                 "ship_class": cls, "status": None}
        if cls == "shipclass_science_ship":
            science_ships.append(entry)
        elif cls == "shipclass_constructor":
            construction_ships.append(entry)
        elif cls == "shipclass_colonizer":
            colony_ships.append(entry)
        elif cls == "shipclass_transport":
            transport_fleets.append(entry)
    civilian_count = sum(1 for f in fl if f.get("ship_class") in CIVILIAN_CLASSES)

    # Armies: garrison (stationed) vs embarked on transports
    try:
        ar = (armies._all_armies(link, light=True) if light
              else armies.read_armies(link)["armies"])
    except ObsError:
        ar = []
    garrison_list = [a for a in ar if not a.get("embarked")]
    transport_list = [a for a in ar if a.get("embarked")]

    return {
        "sectors_summary": {
            "total_sectors": len(sectors_list),
            "total_colonies": len(all_colonies),
            "total_pops": total_pops,
            "total_pops_raw": total_pops_raw,
            "capital_system": capital_system,
            "capital_colony_id": capital["colony_id"] if capital else None,
            "capital_planet_id": capital["planet_id"] if capital else None,
            "capital_planet_name": capital["name"] if capital else None,
            "sectors": sectors_list,
            "unassigned_colonies": frontier,
        },
        "military_fleets_summary": {
            "military_fleets_count": len(mil_rows),
            "total_military_power": military_total_power,
            "fleets": mil_rows,
        },
        "civilian_fleets_summary": {
            "civilian_fleets_count": civilian_count,
            "science_ships_count": len(science_ships),
            "science_ships": science_ships,
            "construction_ships_count": len(construction_ships),
            "construction_ships": construction_ships,
            "colony_ships_count": len(colony_ships),
            "colony_ships": colony_ships,
            "transport_fleets_count": len(transport_fleets),
            "transport_fleets": transport_fleets,
        },
        "armies_summary": {
            "garrison_armies_count": len(garrison_list),
            "transport_armies_count": len(transport_list),
            "total_armies": len(ar),
            "garrison_armies": garrison_list,
            "transport_armies": transport_list,
        },
        "note": "colony cards include construction/alerts; military fleets via fleet templates",
    }


def register(server, link):
    def handler(args):
        include = args.get("include_alerts")
        if include is None:
            include = True
        try:
            return read_outliner(link, bool(include))
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_outliner",
        "Outliner summary: sectors with colonies (planet, name, size, capital, pops, "
        "colonizing status, construction card, alert counts and alerts), military fleets via "
        "the fleet-template manager (count, total power, per-fleet rows), civilian fleets "
        "grouped by science/construction/colony/transport, and garrison/transport armies "
        "(counts and lists). Optional include_alerts (default true).",
        {"type": "object",
         "properties": {"include_alerts": {"type": "boolean"}},
         "additionalProperties": False}, handler)
