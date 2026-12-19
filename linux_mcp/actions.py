"""Engine-backed actions (native commands posted on the game's main thread).

Command classes/factories/IsValid come from engine_cmds.json (generated from the Windows SDK
names + Linux symbols).  The payload offsets are Linux (WriteCommandMembers).
"""
from __future__ import annotations

from . import engine
from .game_link import ObsError
from .jsonrpc import ToolError
from .modules import planetary, tech

TECH_DB = 0x572ED20          # TGameDatabase<CTechnology>::_pInstance
TECH_KEY = 0x20
PLANET_DB = 0x5733A08
P_COLONY = 0xE0
_tech_index = {}

# TPdxRef databases and each entity's own id field (the command IsValid compares the RAW
# stored value, which for leaders/species carries a type tag in the high byte)
_REF_DB = {"country": 0x5732588, "planet": 0x5733A08, "colony": 0x5732590,
           "fleet": 0x572D078, "leader": 0x5732978, "system": 0x572C2A0,
           "species": 0x5732598, "army": 0x5733A68}
_REF_ID = {"country": 0x20, "planet": 0x18, "colony": 0x10, "fleet": 0x30,
           "leader": 0x20, "system": 0x08, "species": 0x10, "army": 0x10}

AREAS = ("physics", "society", "engineering")
ASSIGN_KIND = {1: 9, 2: 9, 3: 9, 6: 9, 8: 4}


def _u32(link, addr):
    return int.from_bytes(link.read_bytes(addr, 4), "little")


def _u64(link, addr):
    return int.from_bytes(link.read_bytes(addr, 8), "little")


def _country_id(link):
    c = link.country().get("country")
    if not c:
        raise ObsError("no player country (front end?)")
    return _u32(link, int(c, 16) + 0x20) & 0xFFFFFF


def _ref_lookup(link, kind, obj_id):
    """(object, raw id) for a TPdxRef entity id; the slot table is not necessarily id-indexed."""
    base = int(link.status()["base"], 16)
    db = _u64(link, base + _REF_DB[kind])
    if db < 0x10000:
        return 0, int(obj_id) & 0xFFFFFF
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
        return 0, int(obj_id) & 0xFFFFFF
    idx = int(obj_id) & 0xFFFFFF
    if idx < cap:
        p = _u64(link, arr + idx * 16 + 8)
        if p > 0x10000:
            raw = _u32(link, p + _REF_ID[kind])
            if (raw & 0xFFFFFF) == idx:
                return p, raw
    for i in range(cap):
        p = _u64(link, arr + i * 16 + 8)
        if p < 0x10000:
            continue
        raw = _u32(link, p + _REF_ID[kind])
        if (raw & 0xFFFFFF) == idx:
            return p, raw
    return 0, idx


def ref_value(link, kind, obj_id):
    """The raw TPdxRef value stored in the entity (commands compare it unmasked)."""
    _p, raw = _ref_lookup(link, kind, obj_id)
    return raw


def _colony_obj(link, colony_id):
    p, _raw = _ref_lookup(link, "colony", colony_id)
    return p


def _area(area):
    if isinstance(area, str):
        if area not in AREAS:
            raise ObsError("area must be physics, society or engineering")
        return AREAS.index(area)
    if not isinstance(area, int) or not 0 <= area <= 2:
        raise ObsError("area must be 0..2 or physics/society/engineering")
    return area


def tech_pointer(link, key):
    """CTechnology* for a technology key (cached index over TGameDatabase)."""
    base = int(link.status()["base"], 16)
    db = _u64(link, base + TECH_DB)
    if db < 0x10000:
        raise ObsError("technology database is null")
    cache_key = (base, db)
    index = _tech_index.get(cache_key)
    if index is None:
        arr = _u64(link, db + 0x50)
        n = _u32(link, db + 0x5C)
        index = {}
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < n < 5000:
            for i in range(n):
                p = _u64(link, arr + i * 8)
                if p < 0x10000:
                    continue
                k = link._string(p + TECH_KEY)
                if k:
                    index[k] = p
        _tech_index.clear()
        _tech_index[cache_key] = index
    ptr = index.get(key)
    if not ptr:
        raise ObsError(f"unknown technology '{key}'")
    return ptr


def _current_tech(link, area):
    item = tech.current_tech_ptr(link, area)
    return item


def select_research(link, area, tech_key):
    a = _area(area)
    target = tech_pointer(link, tech_key)
    cid = _country_id(link)
    cur = _current_tech(link, a)
    if cur:
        ckey = link._string(cur + TECH_KEY)
        if ckey == tech_key:
            return {"success": True, "area": AREAS[a], "tech_key": tech_key,
                    "already_researching": True}
    cancelled = None
    with engine.EngineCommand(link, "research_technology_command") as cmd:
        cmd.set("country", cid).set("technology", target)
        valid = cmd.valid()
        if not cur and not valid:
            raise ObsError("engine refused the technology selection")
        if cur:
            with engine.EngineCommand(link, "cancel_research_technology_command") as c2:
                c2.set("country", cid).set("technology", cur)
                if not c2.valid():
                    raise ObsError("engine refused to cancel the current research")
                c2.post()
            cancelled = link._string(cur + TECH_KEY)
            # the cancel runs first in the same batch, so the engine's own gate decides
        cmd.post()
    return {"success": True, "area": AREAS[a], "tech_key": tech_key,
            "cancelled_previous": cancelled}


def cancel_research(link, area):
    a = _area(area)
    cur = _current_tech(link, a)
    if not cur:
        raise ObsError(f"no active research in {AREAS[a]}")
    cid = _country_id(link)
    key = link._string(cur + TECH_KEY)
    with engine.EngineCommand(link, "cancel_research_technology_command") as cmd:
        cmd.set("country", cid).set("technology", cur)
        if not cmd.valid():
            raise ObsError("engine refused to cancel this research")
        cmd.post()
    return {"success": True, "area": AREAS[a], "cancelled_tech": key}


def hire_leader(link, candidate_id):
    cid = _country_id(link)
    with engine.EngineCommand(link, "hire_leader") as cmd:
        cmd.set("country", cid).set("leader", int(candidate_id) & 0xFFFFFF)
        if not cmd.valid():
            raise ObsError(f"engine refused to hire leader {candidate_id}")
        cmd.post()
    return {"success": True, "candidate_id": candidate_id}


def dismiss_leader(link, leader_id):
    cid = _country_id(link)
    with engine.EngineCommand(link, "fire_leader_command") as cmd:
        cmd.set("country", cid).set("leader", int(leader_id) & 0xFFFFFF)
        if not cmd.valid():
            raise ObsError(f"engine refused to dismiss leader {leader_id}")
        cmd.post()
    return {"success": True, "leader_id": leader_id}


def assign_leader(link, leader_id, assignment_type, target_id):
    import struct
    at = int(assignment_type)
    if at not in ASSIGN_KIND:
        raise ObsError("assignment_type must be 1, 2, 3, 6 or 8")
    kind = ASSIGN_KIND[at]
    with engine.EngineCommand(link, "assign_leader_command") as cmd:
        cmd.set("leader", ref_value(link, "leader", leader_id))
        loc = struct.pack("<BxxxII", at, kind, int(target_id))
        cmd.set_bytes("location", loc)
        if not cmd.valid():
            raise ObsError("engine refused the leader assignment")
        cmd.post()
    return {"success": True, "leader_id": leader_id, "assignment_type": at,
            "target_id": target_id}


def select_leader_trait(link, leader_id, trait_key):
    cid = _country_id(link)
    with engine.EngineCommand(link, "add_trait_from_pool_command") as cmd:
        cmd.set("leader", ref_value(link, "leader", leader_id))
        cmd.set("country", cid)
        cmd.set_string("trait", trait_key)
        if not cmd.valid():
            raise ObsError(f"trait '{trait_key}' is not offered to leader {leader_id}")
        cmd.post()
    return {"success": True, "leader_id": leader_id, "trait_key": trait_key}


def set_situation_approach(link, situation_id, approach_key):
    with engine.EngineCommand(link, "set_situation_approach_command") as cmd:
        cmd.set("situation", int(situation_id) & 0xFFFFFF)
        cmd.set_string("key", approach_key)
        if not cmd.valid():
            raise ObsError(f"engine refused approach '{approach_key}' for situation {situation_id}")
        cmd.post()
    return {"success": True, "situation_id": situation_id, "approach_key": approach_key}


def toggle_edict(link, edict_key, enabled):
    cid = _country_id(link)
    name = "add_edict_command" if enabled else "remove_edict_command"
    with engine.EngineCommand(link, name) as cmd:
        cmd.set("country", cid)
        cmd.set_string("name", edict_key)
        if not cmd.valid():
            raise ObsError(f"engine refused to {'enable' if enabled else 'disable'} edict '{edict_key}'")
        cmd.post()
    return {"success": True, "edict_key": edict_key, "enabled": bool(enabled)}


def _planet_ptr(link, planet_id):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + PLANET_DB)
    if db < 0x10000:
        raise ObsError("planet database is null")
    arr = _u64(link, db + 0x18)
    cap = _u32(link, db + 0x20)
    idx = int(planet_id) & 0xFFFFFF
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or idx >= cap:
        raise ObsError(f"planet {planet_id} not found")
    p = _u64(link, arr + idx * 16 + 8)
    if p < 0x10000:
        raise ObsError(f"planet {planet_id} not found")
    return p


def start_terraforming(link, planet_id, target_class=None, link_index=None):
    _planet_ptr(link, planet_id)
    opts = planetary.read_terraforming_options(link, planet_id)
    if link_index is None:
        want = (target_class or "").lower()
        if not want:
            raise ObsError("target_class or link_index is required")
        matches = [o for o in opts["options"]
                   if o["target_planet_class"].lower() == want
                   or o["target_planet_class"].lower() == "pc_" + want]
        if not matches:
            raise ObsError(f"no terraforming link from {opts['current_planet_class']} to '{target_class}'")
        link_index = matches[0]["link_index"]
    with engine.EngineCommand(link, "start_terraformation") as cmd:
        cmd.set("planet", ref_value(link, "planet", planet_id))
        cmd.set("terraform_link", int(link_index))
        cmd.set("who", _country_id(link))
        if not cmd.valid():
            raise ObsError("engine refused to start terraforming")
        cmd.post()
    return {"success": True, "planet_id": planet_id, "link_index": link_index}


def cancel_terraforming(link, planet_id):
    _planet_ptr(link, planet_id)
    with engine.EngineCommand(link, "cancel_terraformation") as cmd:
        cmd.set("planet", ref_value(link, "planet", planet_id))
        cmd.set("who", _country_id(link))
        if not cmd.valid():
            raise ObsError("engine refused to cancel terraforming")
        cmd.post()
    return {"success": True, "planet_id": planet_id}


def ascend_colony(link, planet_id):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    with engine.EngineCommand(link, "increase_planetary_ascension_tier") as cmd:
        cmd.set("colony", ref_value(link, "colony", colony))
        if not cmd.valid():
            raise ObsError("engine refused the ascension")
        cmd.post()
    return {"success": True, "planet_id": planet_id, "colony_id": colony}


def activate_relic(link, relic_key):
    with engine.EngineCommand(link, "activate_relic_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set_string("relic", relic_key)
        if not cmd.valid():
            raise ObsError(f"engine refused to activate relic '{relic_key}'")
        cmd.post()
    return {"success": True, "relic_key": relic_key}


def set_council_agenda(link, agenda_key):
    with engine.EngineCommand(link, "set_council_agenda_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set_string("name", agenda_key)
        if not cmd.valid():
            raise ObsError(f"engine refused agenda '{agenda_key}'")
        cmd.post()
    return {"success": True, "agenda_key": agenda_key}


def research_anomalies(link, fleet_id, system_id, queue=False):
    with engine.EngineCommand(link, "research_anomalies") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set("system", ref_value(link, "system", system_id))
        cmd.set("queue", 1 if queue else 0)
        if not cmd.valid():
            raise ObsError("engine refused the anomaly research order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "system_id": system_id}


def colonize(link, fleet_id, planet_id, queue=False):
    with engine.EngineCommand(link, "colonize_planet_order") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set("planet", ref_value(link, "planet", planet_id))
        cmd.set("queue", 1 if queue else 0)
        cmd.set("queue_to_front", 0)
        if not cmd.valid():
            raise ObsError("engine refused the colonization order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "planet_id": planet_id}


def land_armies(link, fleet_id, planet_id, queue=False):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    with engine.EngineCommand(link, "fleet_land_armies_command") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set("colony", ref_value(link, "colony", colony))
        cmd.set("queue", 1 if queue else 0)
        cmd.set("queue_to_front", 0)
        if not cmd.valid():
            raise ObsError("engine refused the landing order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "planet_id": planet_id,
            "colony_id": colony}


def claim_system(link, system_id, remove=False, count=None):
    base = int(link.status()["base"], 16)
    gs = _u64(link, base + 0x5733568)
    today = _u32(link, gs + 0xC0) if gs > 0x10000 else 0
    sysref = ref_value(link, "system", system_id)
    name = "remove_system_claim_command" if remove else "add_system_claim_command"
    with engine.EngineCommand(link, name) as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("system", sysref)
        if count is not None:
            cmd.set("claims", int(count))
        if not remove:
            cmd.set("date", today)
        if not cmd.valid():
            raise ObsError("engine refused the claim change")
        cmd.post()
    return {"success": True, "system_id": system_id, "action": "remove" if remove else "add",
            "count": count}


def delete_ship_design(link, design_id):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + 0x5733AD0)
    design = 0
    if db > 0x10000:
        arr = _u64(link, db + 0x18)
        cap = _u32(link, db + 0x20)
        idx = int(design_id) & 0xFFFFFF
        if idx < cap:
            p = _u64(link, arr + idx * 16 + 8)
            if p > 0x10000:
                design = _u32(link, p + 0x10)
    if not design:
        raise ObsError(f"design {design_id} not found")
    with engine.EngineCommand(link, "remove_ship_design") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("design", design)
        if not cmd.valid():
            raise ObsError("engine refused to delete the design (core designs cannot be deleted)")
        cmd.post()
    return {"success": True, "design_id": design_id}


def _colony_jobs(link, colony_obj):
    base = int(link.status()["base"], 16)
    jdb = _u64(link, base + 0x5733A80)
    arr = _u64(link, jdb + 0x18) if jdb > 0x10000 else 0
    cap = _u32(link, jdb + 0x20) if jdb > 0x10000 else 0
    data = _u64(link, colony_obj + 0x38) if colony_obj else 0
    n = _u32(link, colony_obj + 0x44)
    if not colony_obj or not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n < 256 or not arr:
        return []
    out = []
    for i in range(n):
        h = _u32(link, data + i * 4)
        slot = h & 0xFFFFFF
        if slot >= cap:
            continue
        p = _u64(link, arr + slot * 16 + 8)
        if p < 0x10000:
            continue
        out.append((h, p, _u64(link, p + 0x18)))
    return out


def set_job_priority(link, planet_id, job_key):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    want = job_key.lower()
    if want.startswith("job_"):
        want = want[4:]
    cobj = _colony_obj(link, colony)
    if not cobj:
        raise ObsError(f"colony {colony} object not found")
    job_type = 0
    for _h, _p, jt in _colony_jobs(link, cobj):
        if jt > 0x10000 and link._string(jt + 0x20).lower() == want:
            job_type = jt
            break
    if not job_type:
        raise ObsError(f"job '{job_key}' not found on colony {colony}")
    with engine.EngineCommand(link, "set_favorite_job_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("colony", ref_value(link, "colony", colony))
        cmd.set("job", job_type)
        if not cmd.valid():
            raise ObsError("engine refused to prioritize the job")
        cmd.post()
    return {"success": True, "planet_id": planet_id, "job_key": job_key}


def set_job_workforce_limit(link, planet_id, job_key, limit):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    want = job_key.lower()
    if want.startswith("job_"):
        want = want[4:]
    cobj = _colony_obj(link, colony)
    if not cobj:
        raise ObsError(f"colony {colony} object not found")
    target = None
    for h, _p, jt in _colony_jobs(link, cobj):
        if jt > 0x10000 and link._string(jt + 0x20).lower() == want:
            target = h
            break
    if target is None:
        raise ObsError(f"job '{job_key}' not found on colony {colony}")
    with engine.EngineCommand(link, "change_job_priority_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("job", target & 0xFFFFFF)
        cmd.set("amount", int(limit) * 100000)
        if not cmd.valid():
            raise ObsError("engine refused the workforce limit")
        cmd.post()
    return {"success": True, "planet_id": planet_id, "job_key": job_key, "limit": limit}


def move_fleet(link, fleet_id, system_id, queue=False):
    import struct
    coord = struct.pack("<qq", 0, 0)  # x, y at coordinate +8/+0x10
    with engine.EngineCommand(link, "fleet_send_to_location") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set_bytes("coordinate", b"\0" * 8 + coord + b"\0" * 8 +
                      int(0).to_bytes(8, "little") +
                      int(ref_value(link, "system", system_id)).to_bytes(4, "little"))
        cmd.set("queue", 1 if queue else 0)
        cmd.set("queue_to_front", 0)
        if not cmd.valid():
            raise ObsError("engine refused the move order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "system_id": system_id}


def orbit_planet(link, fleet_id, planet_id, queue=False):
    with engine.EngineCommand(link, "fleet_orbit_planet") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set_bytes("orbitable", int(ref_value(link, "planet", planet_id)).to_bytes(4, "little")
                      + b"\x01" + b"\0" * 3 + b"\0" * 12)
        cmd.set("queue", 1 if queue else 0)
        cmd.set("queue_to_front", 0)
        if not cmd.valid():
            raise ObsError("engine refused the orbit order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "planet_id": planet_id}


def follow_fleet(link, fleet_id, target_fleet_id, attack=False, queue=False):
    with engine.EngineCommand(link, "follow_command") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set("target_fleet", ref_value(link, "fleet", target_fleet_id))
        cmd.set("attack", 1 if attack else 0)
        cmd.set("cancelled", 0)
        cmd.set("queue", 1 if queue else 0)
        cmd.set("queue_to_front", 0)
        if not cmd.valid():
            raise ObsError("engine refused the follow order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "target_fleet_id": target_fleet_id}


def survey(link, fleet_id, system_id=None, planet_id=None, queue=False):
    if system_id is None and planet_id is None:
        raise ObsError("system_id or planet_id is required")
    if planet_id is not None:
        holder_type, holder_id = 0, ref_value(link, "planet", planet_id)
        galobj = 0xFFFFFFFF
    else:
        holder_type, holder_id = 3, 0xFFFFFFFF
        galobj = ref_value(link, "system", system_id)
    with engine.EngineCommand(link, "survey_planet_order") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set_bytes("deposit_holder",
                      holder_type.to_bytes(4, "little") + holder_id.to_bytes(4, "little"))
        cmd.set("galactic_object", galobj)
        cmd.set("queue", 1 if queue else 0)
        cmd.set("queue_to_front", 0)
        if not cmd.valid():
            raise ObsError("engine refused the survey order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "system_id": system_id,
            "planet_id": planet_id}


STANCES = ("passive", "aggressive", "evasive")


def set_fleet_stance(link, fleet_id, stance):
    if stance not in STANCES:
        raise ObsError("stance must be passive, aggressive or evasive")
    with engine.EngineCommand(link, "switch_fleet_stance_command") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set("stance", STANCES.index(stance))
        if not cmd.valid():
            raise ObsError("this fleet has no stances (civilian or a station)")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "stance": stance}


def build_outpost(link, fleet_id, system_id, queue=False):
    with engine.EngineCommand(link, "build_orbital_station_order") as cmd:
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set("galactic_object", ref_value(link, "system", system_id))
        cmd.set("class_", 10)  # EShipClass::Starbase
        cmd.set("queue", 1 if queue else 0)
        cmd.set("queue_to_front", 0)
        if not cmd.valid():
            raise ObsError("engine refused the outpost order")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "system_id": system_id}


BUILDING_DB = 0x572EDD8
DISTRICT_DB = 0x572EDF0
ZONE_TYPE_DB = 0x572EDE0
ARMY_TYPE_DB = 0x572ED48
ZONE_DB = 0x5733B18
VT_BUILDING = 0x52168F8
VT_UPGRADE = 0x5216D70
VT_CLEAR_BLOCKER = 0x52171E8
VT_ZONE = 0x52170F0
VT_DISTRICT = 0x5216F30
VT_ARMY = 0x5261D88
ADD_BUILDABLE = 0x5261F70  # factory is in engine_cmds.json; kept for reference


def db_by_key(link, db_rva, key):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + db_rva)
    if db < 0x10000:
        return 0
    arr = _u64(link, db + 0x50)
    n = _u32(link, db + 0x5C)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 20000:
        return 0
    for i in range(n):
        p = _u64(link, arr + i * 8)
        if p > 0x10000 and link._string(p + 0x20) == key:
            return p
    return 0


def planet_queue(link, planet):
    q = _u32(link, planet + 0xE4)
    return q if q != 0xFFFFFFFF else None


def colony_zones(link, cobj):
    """Zones of a colony (CZone +8 id, +0x18 district, +0x20 type; district +0x18 colony)."""
    base = int(link.status()["base"], 16)
    zdb = _u64(link, base + ZONE_DB)
    out = []
    if zdb < 0x10000:
        return out
    arr = _u64(link, zdb + 0x18)
    cap = _u32(link, zdb + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
        return out
    for i in range(cap):
        z = _u64(link, arr + i * 16 + 8)
        if z < 0x10000:
            continue
        d = _u64(link, z + 0x18)
        if d < 0x10000 or _u64(link, d + 0x18) != cobj:
            continue
        zt = _u64(link, z + 0x20)
        dt = _u64(link, d + 0x20)
        out.append({
            "zone_id": _u32(link, z + 8),
            "zone_key": link._string(zt + 0x20) if zt > 0x10000 else "",
            "district_id": _u32(link, d + 8),
            "district_key": link._string(dt + 0x20) if dt > 0x10000 else "",
        })
    return out


def _alloc_buildable(link, blob):
    addr = link.alloc(len(blob))
    link._write(addr, blob)
    return addr


def _queue_buildable(link, buildable, queue_id, post=True):
    with engine.EngineCommand(link, "add_buildable_to_queue_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("queue", queue_id)
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 0x20, buildable.to_bytes(8, "little"))
        ok, reason = cmd.valid_reason()
        if ok and post:
            cmd.post()
        return ok, reason


def _buildable_building(vt, type_ptr, colony, zone_id, building_id=0xFFFFFFFF):
    import struct
    return struct.pack("<Q Q I I I", vt, type_ptr, colony, zone_id, building_id)


def build_district(link, planet_id, district_key):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    cobj = _colony_obj(link, colony)
    if not cobj:
        raise ObsError(f"planet {planet_id} has no colony")
    q = planet_queue(link, p)
    if q is None:
        raise ObsError("planet has no construction queue")
    typ = db_by_key(link, DISTRICT_DB, district_key)
    if not typ:
        raise ObsError(f"unknown district type '{district_key}'")
    base = int(link.status()["base"], 16)
    blob = _buildable_building(base + VT_DISTRICT + 0x10, typ, colony, 0, 0)[:0x18]
    addr = _alloc_buildable(link, blob)
    ok, reason = _queue_buildable(link, addr, q)
    if not ok:
        raise ObsError(reason or "engine refused the district")
    return {"success": True, "planet_id": planet_id, "district_key": district_key}


def clear_blocker(link, planet_id, deposit_id=None, deposit_key=None):
    from .modules import planetary
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    q = planet_queue(link, p)
    if q is None:
        raise ObsError("planet has no construction queue")
    if deposit_id is None:
        if not deposit_key:
            raise ObsError("deposit_id or deposit_key is required")
        feats = planetary.read_features(link, planet_id)["features"]
        hit = next((f for f in feats if f["key"] == deposit_key and f["is_blocker"]), None)
        if not hit:
            raise ObsError(f"blocker '{deposit_key}' not found on planet {planet_id}")
        deposit_id = hit["deposit_id"]
    import struct
    base = int(link.status()["base"], 16)
    blob = struct.pack("<Q I I", base + VT_CLEAR_BLOCKER + 0x10, int(deposit_id), colony)
    addr = _alloc_buildable(link, blob)
    ok, reason = _queue_buildable(link, addr, q)
    if not ok:
        raise ObsError(reason or "engine refused to clear the blocker")
    return {"success": True, "planet_id": planet_id, "deposit_id": deposit_id}


def build_building(link, planet_id, building_key, zone_id=None):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    cobj = _colony_obj(link, colony)
    if not cobj:
        raise ObsError(f"planet {planet_id} has no colony")
    q = planet_queue(link, p)
    if q is None:
        raise ObsError("planet has no construction queue")
    typ = db_by_key(link, BUILDING_DB, building_key)
    if not typ:
        raise ObsError(f"unknown building type '{building_key}'")
    base = int(link.status()["base"], 16)
    zones = colony_zones(link, cobj)
    if zone_id is not None:
        zones = [z for z in zones if z["zone_id"] == zone_id]
        if not zones:
            raise ObsError(f"zone {zone_id} is not on planet {planet_id}")
    last = ""
    for z in zones:
        blob = _buildable_building(base + VT_BUILDING + 0x10, typ, colony, z["zone_id"])
        addr = _alloc_buildable(link, blob)
        ok, reason = _queue_buildable(link, addr, q, post=False)
        if ok:
            _queue_buildable(link, addr, q, post=True)
            return {"success": True, "planet_id": planet_id, "building_key": building_key,
                    "zone_id": z["zone_id"]}
        last = reason
    raise ObsError(last or "engine refused the building in every zone")


def recruit_army(link, planet_id, army_key, species_id=None):
    import struct
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    q = planet_queue(link, p)
    if q is None:
        raise ObsError("planet has no construction queue")
    typ = db_by_key(link, ARMY_TYPE_DB, army_key)
    if not typ:
        raise ObsError(f"unknown army type '{army_key}'")
    if species_id is None:
        species_id = _u32(link, int(link.country()["country"], 16) + 0x153C)
    else:
        species_id = ref_value(link, "species", species_id)
    base = int(link.status()["base"], 16)
    blob = struct.pack("<Q Q I I I I I I", base + VT_ARMY + 0x10, typ, int(species_id), 0,
                       colony, 0, 0xFFFFFFFF, 0)
    addr = _alloc_buildable(link, blob)
    ok, reason = _queue_buildable(link, addr, q)
    if not ok:
        raise ObsError(reason or "engine refused the army")
    return {"success": True, "planet_id": planet_id, "army_key": army_key}


RESOURCE_DB = 0x57542A0


def _resource_ptr(link, key):
    base = int(link.status()["base"], 16)
    db = _u64(link, base + RESOURCE_DB)
    if db < 0x10000:
        return 0, 0.0
    arr = _u64(link, db + 0x08)
    n = _u32(link, db + 0x14)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 256:
        return 0, 0.0
    for i in range(n):
        p = _u64(link, arr + i * 8)
        if p > 0x10000 and link._string(p + 0x30) == key:
            return p, 0.0
    return 0, 0.0


def market_trade(link, resource, action, units=None):
    import struct
    act = (action or "").lower()
    if act not in ("buy", "sell"):
        raise ObsError("action must be buy or sell")
    res_ptr, _ = _resource_ptr(link, resource)
    if not res_ptr:
        raise ObsError(f"unknown tradable resource '{resource}'")
    batches = 1
    if units:
        # one market batch is the resource's batch size; default to units as batches if unknown
        batches = max(1, int(round(float(units) / 100.0)))
    name = "market_buy_resource_command" if act == "buy" else "market_sell_resource_command"
    with engine.EngineCommand(link, name) as cmd:
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 32 + 8, int(res_ptr).to_bytes(8, "little"))
        link._write(ptr + 32 + 0x10, (0 if act == "buy" else 1).to_bytes(4, "little"))
        link._write(ptr + 32 + 0x14, _country_id(link).to_bytes(4, "little"))
        cmd.set("multiplier", batches)
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "engine refused the trade")
        cmd.post()
    return {"success": True, "resource": resource, "action": act, "batches": batches}


def demolish_district(link, planet_id, district_key):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    typ = db_by_key(link, DISTRICT_DB, district_key)
    if not typ:
        raise ObsError(f"unknown district type '{district_key}'")
    with engine.EngineCommand(link, "destroy_district_command") as cmd:
        cmd.set("colony", ref_value(link, "colony", colony))
        cmd.set("district", typ)
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "engine refused to demolish the district")
        cmd.post()
    return {"success": True, "planet_id": planet_id, "district_key": district_key}


def set_district_zone(link, planet_id, district_id, slot, zone_key):
    import struct
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    q = planet_queue(link, p)
    if q is None:
        raise ObsError("planet has no construction queue")
    typ = db_by_key(link, ZONE_TYPE_DB, zone_key)
    if not typ:
        raise ObsError(f"unknown zone type '{zone_key}'")
    base = int(link.status()["base"], 16)
    blob = struct.pack("<Q Q I I i I", base + VT_ZONE + 0x10, typ, colony,
                       int(district_id), int(slot), 0)
    addr = _alloc_buildable(link, blob)
    ok, reason = _queue_buildable(link, addr, q)
    if not ok:
        raise ObsError(reason or "engine refused the zone")
    return {"success": True, "planet_id": planet_id, "district_id": district_id,
            "slot": slot, "zone_key": zone_key}


def launch_council_agenda(link):
    with engine.EngineCommand(link, "early_finish_agenda_command") as cmd:
        cmd.set("country", _country_id(link))
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "there is no ready agenda to launch")
        cmd.post()
    return {"success": True}


TRAD_DB = 0x572EFE0
AP_DB = 0x572F110


def adopt_tradition(link, tradition_key):
    typ = db_by_key(link, TRAD_DB, tradition_key)
    if not typ:
        raise ObsError(f"unknown tradition '{tradition_key}'")
    with engine.EngineCommand(link, "activate_tradition_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("object", typ)
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "engine refused the tradition")
        cmd.post()
    return {"success": True, "tradition_key": tradition_key}


def activate_ascension_perk(link, perk_key):
    perk = db_by_key(link, AP_DB, perk_key)
    if not perk:
        raise ObsError(f"unknown ascension perk '{perk_key}'")
    with engine.EngineCommand(link, "activate_ascension_perk_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("object", perk)
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "engine refused the ascension perk")
        cmd.post()
    return {"success": True, "perk_key": perk_key}


def _set_ref_array(link, cmd, field_off, ids):
    """CPdxArray<TPdxRef<T>> payload used by the engine command serializers: data at the field
    itself, capacity at +0x8, size at +0xC (verified in CFleetCancelOrdersCommand)."""
    data = link.alloc(max(4, len(ids) * 4))
    link._write(data, b"".join(int(i & 0xFFFFFFFF).to_bytes(4, "little") for i in ids))
    ptr = link.cmd_ptr(cmd.handle)
    link._write(ptr + field_off, data.to_bytes(8, "little"))
    link._write(ptr + field_off + 0x8, len(ids).to_bytes(4, "little"))
    link._write(ptr + field_off + 0xC, len(ids).to_bytes(4, "little"))


def fleet_mia(link, fleet_ids, kind="return_home"):
    mia = {"emergency_ftl": 0, "return_home": 1}.get(kind)
    if mia is None:
        raise ObsError("type must be return_home or emergency_ftl")
    refs = [ref_value(link, "fleet", f) for f in fleet_ids]
    with engine.EngineCommand(link, "mia_command") as cmd:
        _set_ref_array(link, cmd, 40, refs)
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 0x38, mia.to_bytes(4, "little"))
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "none of these fleets can go missing in action now")
        cmd.post()
    return {"success": True, "fleet_ids": list(fleet_ids), "type": kind}


def cancel_fleet_orders(link, fleet_ids):
    refs = [ref_value(link, "fleet", f) for f in fleet_ids]
    with engine.EngineCommand(link, "fleet_cancel_orders") as cmd:
        cmd.set("country", _country_id(link))
        _set_ref_array(link, cmd, 40, refs)
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "none of these fleets has an order to cancel")
        cmd.post()
    return {"success": True, "fleet_ids": list(fleet_ids)}


def upgrade_fleet(link, fleet_id, starbase_id=None):
    with engine.EngineCommand(link, "fleet_upgrade_design_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("fleet", ref_value(link, "fleet", fleet_id))
        cmd.set("construction_queue", 0xFFFFFFFF if starbase_id is None else int(starbase_id))
        cmd.post()
    return {"success": True, "fleet_id": fleet_id}


def reinforce_fleet(link, fleet_id):
    fobj, _raw = _ref_lookup(link, "fleet", fleet_id)
    if not fobj:
        raise ObsError(f"fleet {fleet_id} not found")
    tid = _u32(link, fobj + 0x3D0)
    if tid == 0xFFFFFFFF:
        raise ObsError(f"fleet {fleet_id} has no fleet template")
    with engine.EngineCommand(link, "reinforce_fleet_command") as cmd:
        cmd.set("country", _country_id(link))
        cmd.set("fleet_template", tid)
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "engine refused the reinforcement")
        cmd.post()
    return {"success": True, "fleet_id": fleet_id, "fleet_template_id": tid}


def _colony_armies(link, colony):
    from .modules import armies as armies_mod
    try:
        rows = armies_mod.read_armies(link)["armies"]
    except ObsError:
        return []
    return [a for a in rows if a.get("colony_id") == colony]


def disband_planet_army(link, planet_id, army_id):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    handle = ref_value(link, "army", army_id)
    with engine.EngineCommand(link, "disband_army_command") as cmd:
        _set_ref_array(link, cmd, 0x20, [handle])
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "army cannot be disbanded")
        cmd.post()
    return {"success": True, "planet_id": planet_id, "army_id": army_id}


def embark_all_armies(link, planet_id):
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    if colony == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no colony")
    rows = _colony_armies(link, colony)
    handles = [ref_value(link, "army", a["army_id"]) for a in rows
               if not a.get("is_defense") and not a.get("embarked")]
    if not handles:
        raise ObsError("no assault armies on the planet to embark")
    with engine.EngineCommand(link, "move_army_to_orbit_command") as cmd:
        _set_ref_array(link, cmd, 40, handles)
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 56, b"\0")
        ok, reason = cmd.valid_reason()
        if not ok:
            raise ObsError(reason or "armies cannot embark")
        cmd.post()
    return {"success": True, "planet_id": planet_id, "embarked_count": len(handles)}


def upgrade_building(link, planet_id, building_id, upgrade_to_key=None):
    import struct
    p = _planet_ptr(link, planet_id)
    colony = _u32(link, p + P_COLONY) & 0xFFFFFF
    cobj = _colony_obj(link, colony)
    if not cobj:
        raise ObsError(f"planet {planet_id} has no colony")
    q = planet_queue(link, p)
    if q is None:
        raise ObsError("planet has no construction queue")
    # locate the building's zone
    zone_id = None
    for z in colony_zones(link, cobj):
        zobj = None
        # re-find zone object by id for the building array
        base = int(link.status()["base"], 16)
        zdb = _u64(link, base + ZONE_DB)
        arr = _u64(link, zdb + 0x18)
        cap = _u32(link, zdb + 0x20)
        for i in range(cap):
            cand = _u64(link, arr + i * 16 + 8)
            if cand > 0x10000 and _u32(link, cand + 8) == z["zone_id"]:
                d = _u64(link, cand + 0x18)
                if d > 0x10000 and _u64(link, d + 0x18) == cobj:
                    zobj = cand
                break
        if not zobj:
            continue
        bdata = _u64(link, zobj + 0x1A8)
        bn = _u32(link, zobj + 0x1B4)
        if 0x10000 < bdata < 0x7FFFFFFFFFFF and 0 < bn < 64:
            for j in range(bn):
                if (_u32(link, bdata + j * 4) & 0xFFFFFF) == (int(building_id) & 0xFFFFFF):
                    zone_id = z["zone_id"]
                    break
        if zone_id is not None:
            break
    if zone_id is None:
        raise ObsError(f"building {building_id} is not in any zone of planet {planet_id}")
    if upgrade_to_key:
        typ = db_by_key(link, BUILDING_DB, upgrade_to_key)
        if not typ:
            raise ObsError(f"unknown building type '{upgrade_to_key}'")
    else:
        raise ObsError("upgrade_to_key is required")
    base = int(link.status()["base"], 16)
    blob = struct.pack("<Q Q I I I I", base + VT_UPGRADE + 0x10, typ, colony, zone_id,
                       int(building_id), 0)
    addr = _alloc_buildable(link, blob)
    ok, reason = _queue_buildable(link, addr, q)
    if not ok:
        raise ObsError(reason or "engine refused the building upgrade")
    return {"success": True, "planet_id": planet_id, "building_id": building_id}


def register(server, link):
    def research(args):
        try:
            area = args.get("area")
            key = args.get("tech_key")
            if not isinstance(key, str) or not key:
                raise ToolError("tech_key is required")
            return select_research(link, area, key)
        except ObsError as e:
            raise ToolError(str(e))

    def cancel(args):
        try:
            return cancel_research(link, args.get("area"))
        except ObsError as e:
            raise ToolError(str(e))

    def hire(args):
        cid = args.get("candidate_id")
        if not isinstance(cid, int):
            raise ToolError("candidate_id is required")
        try:
            return hire_leader(link, cid)
        except ObsError as e:
            raise ToolError(str(e))

    def dismiss(args):
        lid = args.get("leader_id")
        if not isinstance(lid, int):
            raise ToolError("leader_id is required")
        try:
            return dismiss_leader(link, lid)
        except ObsError as e:
            raise ToolError(str(e))

    def assign(args):
        lid = args.get("leader_id")
        at = args.get("assignment_type")
        tid = args.get("target_id")
        if not isinstance(lid, int) or not isinstance(at, int) or not isinstance(tid, int):
            raise ToolError("leader_id, assignment_type and target_id are required")
        try:
            return assign_leader(link, lid, at, tid)
        except ObsError as e:
            raise ToolError(str(e))

    def trait(args):
        lid = args.get("leader_id")
        key = args.get("trait_key")
        if not isinstance(lid, int) or not isinstance(key, str):
            raise ToolError("leader_id and trait_key are required")
        try:
            return select_leader_trait(link, lid, key)
        except ObsError as e:
            raise ToolError(str(e))

    def approach(args):
        sid = args.get("situation_id", 0)
        key = args.get("approach_key")
        if not isinstance(sid, int) or not isinstance(key, str):
            raise ToolError("approach_key is required")
        try:
            return set_situation_approach(link, sid, key)
        except ObsError as e:
            raise ToolError(str(e))

    def edict(args):
        key = args.get("edict_key")
        enabled = args.get("enabled")
        if not isinstance(key, str) or not isinstance(enabled, bool):
            raise ToolError("edict_key and enabled are required")
        try:
            return toggle_edict(link, key, enabled)
        except ObsError as e:
            raise ToolError(str(e))

    def terraform(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return start_terraforming(link, pid, args.get("target_class"),
                                      args.get("link_index"))
        except ObsError as e:
            raise ToolError(str(e))

    def cancel_terraform(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return cancel_terraforming(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    def ascend(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return ascend_colony(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    def relic(args):
        key = args.get("relic_key")
        if not isinstance(key, str):
            raise ToolError("relic_key is required")
        try:
            return activate_relic(link, key)
        except ObsError as e:
            raise ToolError(str(e))

    def agenda(args):
        key = args.get("agenda_key")
        if not isinstance(key, str):
            raise ToolError("agenda_key is required")
        try:
            return set_council_agenda(link, key)
        except ObsError as e:
            raise ToolError(str(e))

    def anomalies(args):
        fid, sid = args.get("fleet_id"), args.get("system_id")
        if not isinstance(fid, int) or not isinstance(sid, int):
            raise ToolError("fleet_id and system_id are required")
        try:
            return research_anomalies(link, fid, sid, bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def colony(args):
        fid, pid = args.get("fleet_id"), args.get("planet_id")
        if not isinstance(fid, int) or not isinstance(pid, int):
            raise ToolError("fleet_id and planet_id are required")
        try:
            return colonize(link, fid, pid, bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def land(args):
        fid, pid = args.get("fleet_id"), args.get("planet_id")
        if not isinstance(fid, int) or not isinstance(pid, int):
            raise ToolError("fleet_id and planet_id are required")
        try:
            return land_armies(link, fid, pid, bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def claim(args):
        sid = args.get("system_id")
        if not isinstance(sid, int):
            raise ToolError("system_id is required")
        try:
            return claim_system(link, sid, bool(args.get("remove")), args.get("count"))
        except ObsError as e:
            raise ToolError(str(e))

    def delete_design(args):
        did = args.get("design_id")
        if not isinstance(did, int):
            raise ToolError("design_id is required")
        try:
            return delete_ship_design(link, did)
        except ObsError as e:
            raise ToolError(str(e))

    def job_priority(args):
        pid, key = args.get("planet_id"), args.get("job_key")
        if not isinstance(pid, int) or not isinstance(key, str):
            raise ToolError("planet_id and job_key are required")
        try:
            return set_job_priority(link, pid, key)
        except ObsError as e:
            raise ToolError(str(e))

    def job_limit(args):
        pid, key, limit = args.get("planet_id"), args.get("job_key"), args.get("limit")
        if not isinstance(pid, int) or not isinstance(key, str) or not isinstance(limit, int):
            raise ToolError("planet_id, job_key and limit are required")
        try:
            return set_job_workforce_limit(link, pid, key, limit)
        except ObsError as e:
            raise ToolError(str(e))

    def move(args):
        fid, sid = args.get("fleet_id"), args.get("system_id")
        if not isinstance(fid, int) or not isinstance(sid, int):
            raise ToolError("fleet_id and system_id are required")
        try:
            return move_fleet(link, fid, sid, bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def orbit(args):
        fid, pid = args.get("fleet_id"), args.get("planet_id")
        if not isinstance(fid, int) or not isinstance(pid, int):
            raise ToolError("fleet_id and planet_id are required")
        try:
            return orbit_planet(link, fid, pid, bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def follow(args):
        fid, tid = args.get("fleet_id"), args.get("target_fleet_id")
        if not isinstance(fid, int) or not isinstance(tid, int):
            raise ToolError("fleet_id and target_fleet_id are required")
        try:
            return follow_fleet(link, fid, tid, bool(args.get("attack")), bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def survey_cmd(args):
        fid = args.get("fleet_id")
        if not isinstance(fid, int):
            raise ToolError("fleet_id is required")
        try:
            return survey(link, fid, args.get("system_id"), args.get("planet_id"),
                          bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def stance(args):
        fid, st = args.get("fleet_id"), args.get("stance")
        if not isinstance(fid, int) or not isinstance(st, str):
            raise ToolError("fleet_id and stance are required")
        try:
            return set_fleet_stance(link, fid, st)
        except ObsError as e:
            raise ToolError(str(e))

    def outpost(args):
        fid, sid = args.get("fleet_id"), args.get("system_id")
        if not isinstance(fid, int) or not isinstance(sid, int):
            raise ToolError("fleet_id and system_id are required")
        try:
            return build_outpost(link, fid, sid, bool(args.get("queue")))
        except ObsError as e:
            raise ToolError(str(e))

    def district(args):
        pid, key = args.get("planet_id"), args.get("district_key")
        if not isinstance(pid, int) or not isinstance(key, str):
            raise ToolError("planet_id and district_key are required")
        try:
            return build_district(link, pid, key)
        except ObsError as e:
            raise ToolError(str(e))

    def building(args):
        pid, key = args.get("planet_id"), args.get("building_key")
        if not isinstance(pid, int) or not isinstance(key, str):
            raise ToolError("planet_id and building_key are required")
        try:
            return build_building(link, pid, key, args.get("zone_id"))
        except ObsError as e:
            raise ToolError(str(e))

    def blocker(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return clear_blocker(link, pid, args.get("deposit_id"), args.get("deposit_key"))
        except ObsError as e:
            raise ToolError(str(e))

    def army(args):
        pid, key = args.get("planet_id"), args.get("army_key")
        if not isinstance(pid, int) or not isinstance(key, str):
            raise ToolError("planet_id and army_key are required")
        try:
            return recruit_army(link, pid, key, args.get("species_id"))
        except ObsError as e:
            raise ToolError(str(e))

    def demolish(args):
        pid, key = args.get("planet_id"), args.get("district_key")
        if not isinstance(pid, int) or not isinstance(key, str):
            raise ToolError("planet_id and district_key are required")
        try:
            return demolish_district(link, pid, key)
        except ObsError as e:
            raise ToolError(str(e))

    def district_zone(args):
        pid = args.get("planet_id")
        did = args.get("district_id")
        slot = args.get("slot")
        key = args.get("zone_key")
        if not all(isinstance(x, int) for x in (pid, did, slot)) or not isinstance(key, str):
            raise ToolError("planet_id, district_id, slot and zone_key are required")
        try:
            return set_district_zone(link, pid, did, slot, key)
        except ObsError as e:
            raise ToolError(str(e))

    def launch_agenda(_args):
        try:
            return launch_council_agenda(link)
        except ObsError as e:
            raise ToolError(str(e))

    def market(args):
        res, act = args.get("resource"), args.get("action")
        if not isinstance(res, str) or act not in ("buy", "sell"):
            raise ToolError("resource and action (buy/sell) are required")
        try:
            return market_trade(link, res, act, args.get("units"))
        except ObsError as e:
            raise ToolError(str(e))

    def upgrade(args):
        pid, bid = args.get("planet_id"), args.get("building_id")
        if not isinstance(pid, int) or not isinstance(bid, int):
            raise ToolError("planet_id and building_id are required")
        try:
            return upgrade_building(link, pid, bid, args.get("upgrade_to_key"))
        except ObsError as e:
            raise ToolError(str(e))

    def tradition(args):
        key = args.get("tradition_key")
        if not isinstance(key, str):
            raise ToolError("tradition_key is required")
        try:
            return adopt_tradition(link, key)
        except ObsError as e:
            raise ToolError(str(e))

    def ascension_perk(args):
        key = args.get("perk_key")
        if not isinstance(key, str):
            raise ToolError("perk_key is required")
        try:
            return activate_ascension_perk(link, key)
        except ObsError as e:
            raise ToolError(str(e))

    def mia(args):
        ids = args.get("fleet_ids")
        if not isinstance(ids, list) or not ids:
            raise ToolError("fleet_ids is required")
        try:
            return fleet_mia(link, ids, args.get("type") or "return_home")
        except ObsError as e:
            raise ToolError(str(e))

    def cancel_orders(args):
        ids = args.get("fleet_ids")
        if not isinstance(ids, list) or not ids:
            raise ToolError("fleet_ids is required")
        try:
            return cancel_fleet_orders(link, ids)
        except ObsError as e:
            raise ToolError(str(e))

    def upgrade_fleet_cmd(args):
        fid = args.get("fleet_id")
        if not isinstance(fid, int):
            raise ToolError("fleet_id is required")
        try:
            return upgrade_fleet(link, fid, args.get("starbase_id"))
        except ObsError as e:
            raise ToolError(str(e))

    def reinforce(args):
        fid = args.get("fleet_id")
        if not isinstance(fid, int):
            raise ToolError("fleet_id is required")
        try:
            return reinforce_fleet(link, fid)
        except ObsError as e:
            raise ToolError(str(e))

    def disband_army(args):
        pid, aid = args.get("planet_id"), args.get("army_id")
        if not isinstance(pid, int) or not isinstance(aid, int):
            raise ToolError("planet_id and army_id are required")
        try:
            return disband_planet_army(link, pid, aid)
        except ObsError as e:
            raise ToolError(str(e))

    def embark(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return embark_all_armies(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    area_schema = {"type": ["integer", "string"]}
    server.add_tool(
        "stellaris_select_research",
        "Selects a technology for a research area (0/1/2 or physics/society/engineering). "
        "Cancels the current research first (points go to stored research), then posts the native "
        "CResearchTechnologyCommand.",
        {"type": "object",
         "properties": {"area": area_schema, "tech_key": {"type": "string"}},
         "required": ["area", "tech_key"], "additionalProperties": False}, research)
    server.add_tool(
        "stellaris_cancel_research",
        "Cancels the active research of an area via the engine's CCancelResearchTechnologyCommand.",
        {"type": "object",
         "properties": {"area": area_schema},
         "required": ["area"], "additionalProperties": False}, cancel)
    server.add_tool(
        "stellaris_hire_leader",
        "Hires a leader candidate from the pool via the native CHireLeaderCommand.",
        {"type": "object",
         "properties": {"candidate_id": {"type": "integer"}},
         "required": ["candidate_id"], "additionalProperties": False}, hire)
    server.add_tool(
        "stellaris_dismiss_leader",
        "Dismisses a hired leader via the native CFireLeaderCommand (the engine rejects the ruler).",
        {"type": "object",
         "properties": {"leader_id": {"type": "integer"}},
         "required": ["leader_id"], "additionalProperties": False}, dismiss)
    server.add_tool(
        "stellaris_assign_leader",
        "Assigns a leader (1 governor, 2 fleet/science, 3 army, 6 council, 8 envoy) via the native "
        "CAssignLeaderCommand.",
        {"type": "object",
         "properties": {"leader_id": {"type": "integer"},
                        "assignment_type": {"type": "integer"},
                        "target_id": {"type": "integer"}},
         "required": ["leader_id", "assignment_type", "target_id"],
         "additionalProperties": False}, assign)
    server.add_tool(
        "stellaris_select_leader_trait",
        "Picks a level-up trait for a leader via the native CAddTraitFromPoolCommand (the engine "
        "rejects traits that are not currently offered).",
        {"type": "object",
         "properties": {"leader_id": {"type": "integer"},
                        "trait_key": {"type": "string"}},
         "required": ["leader_id", "trait_key"], "additionalProperties": False}, trait)
    server.add_tool(
        "stellaris_set_situation_approach",
        "Selects an approach for a situation via the native CSetSituationApproachCommand.",
        {"type": "object",
         "properties": {"situation_id": {"type": "integer"},
                        "approach_key": {"type": "string"}},
         "required": ["approach_key"], "additionalProperties": False}, approach)
    server.add_tool(
        "stellaris_toggle_edict",
        "Enables or disables an edict via CAddEdictCommand / CRemoveEdictCommand.",
        {"type": "object",
         "properties": {"edict_key": {"type": "string"},
                        "enabled": {"type": "boolean"}},
         "required": ["edict_key", "enabled"], "additionalProperties": False}, edict)
    server.add_tool(
        "stellaris_start_terraforming",
        "Starts terraforming a planet via CStartTerraformationCommand (target_class or link_index "
        "from stellaris_get_terraforming_options).",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "target_class": {"type": "string"},
                        "link_index": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, terraform)
    server.add_tool(
        "stellaris_cancel_terraforming",
        "Cancels a planet's terraforming via CCancelTerraformationCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, cancel_terraform)
    server.add_tool(
        "stellaris_ascend_colony",
        "Raises a colony's ascension tier via CIncreasePlanetaryAscensionTierCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, ascend)
    server.add_tool(
        "stellaris_activate_relic",
        "Activates an owned relic via CActivateRelicCommand.",
        {"type": "object",
         "properties": {"relic_key": {"type": "string"}},
         "required": ["relic_key"], "additionalProperties": False}, relic)
    server.add_tool(
        "stellaris_set_council_agenda",
        "Starts a council agenda via CSetCouncilAgendaCommand.",
        {"type": "object",
         "properties": {"agenda_key": {"type": "string"}},
         "required": ["agenda_key"], "additionalProperties": False}, agenda)
    server.add_tool(
        "stellaris_research_anomalies",
        "Orders a science ship to research a system's anomalies via CFleetResearchAnomaliesCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "system_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "system_id"], "additionalProperties": False}, anomalies)
    server.add_tool(
        "stellaris_colonize",
        "Orders a colony ship to colonize a planet via CFleetColonizePlanetCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "planet_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "planet_id"], "additionalProperties": False}, colony)
    server.add_tool(
        "stellaris_land_armies",
        "Orders an army fleet to land on a colonised planet via CFleetLandArmiesCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "planet_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "planet_id"], "additionalProperties": False}, land)
    server.add_tool(
        "stellaris_claim_system",
        "Adds or removes claims on a system via CAddSystemClaimCommand / CRemoveSystemClaimCommand.",
        {"type": "object",
         "properties": {"system_id": {"type": "integer"},
                        "remove": {"type": "boolean"},
                        "count": {"type": "integer"}},
         "required": ["system_id"], "additionalProperties": False}, claim)
    server.add_tool(
        "stellaris_delete_ship_design",
        "Deletes a player ship design via CRemoveShipDesignCommand (core designs are refused).",
        {"type": "object",
         "properties": {"design_id": {"type": "integer"}},
         "required": ["design_id"], "additionalProperties": False}, delete_design)
    server.add_tool(
        "stellaris_set_job_priority",
        "Prioritizes a job on a colony via CSetFavoriteJobCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "job_key": {"type": "string"}},
         "required": ["planet_id", "job_key"], "additionalProperties": False}, job_priority)
    server.add_tool(
        "stellaris_set_job_workforce_limit",
        "Sets a job's workforce limit (fixed point amount) via CChangeJobWorkforceLimitCommand; "
        "-1 means the job's maximum.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "job_key": {"type": "string"},
                        "limit": {"type": "integer"}},
         "required": ["planet_id", "job_key", "limit"], "additionalProperties": False}, job_limit)
    server.add_tool(
        "stellaris_move_fleet",
        "Moves a fleet to a system via CSendFleetToLocationCommand (coordinate at the system centre).",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "system_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "system_id"], "additionalProperties": False}, move)
    server.add_tool(
        "stellaris_orbit_planet",
        "Orbits a fleet around a planet via CFleetOrbitPlanetCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "planet_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "planet_id"], "additionalProperties": False}, orbit)
    server.add_tool(
        "stellaris_follow_fleet",
        "Makes a fleet follow another fleet via CFollowFleetCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "target_fleet_id": {"type": "integer"},
                        "attack": {"type": "boolean"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "target_fleet_id"], "additionalProperties": False}, follow)

    def _engine_only(label):
        def handler(_args):
            raise ToolError("%s runs through the Engine API bridge; the legacy memory path "
                            "has no implementation for it" % label)
        return handler

    server.add_tool(
        "stellaris_fleet_jump_drive",
        "Jumps a fleet straight to a system via CJumpDriveFleetOrder queued on "
        "CQueueFleetsOrderCommand; the engine refuses the order when the fleet has no jump "
        "drive, is on cooldown (fleet+0x1260 bit 0x20) or the target is out of range.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "system_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "system_id"], "additionalProperties": False},
        _engine_only("stellaris_fleet_jump_drive"))
    server.add_tool(
        "stellaris_fleet_emergency_ftl",
        "Forces a fleet into emergency FTL via CFleetCombatEmergencyFTLCommand: it leaves "
        "combat to a random safe system and arrives with damage. Only valid while the fleet is "
        "actually fighting.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"}},
         "required": ["fleet_id"], "additionalProperties": False},
        _engine_only("stellaris_fleet_emergency_ftl"))
    server.add_tool(
        "stellaris_fleet_set_cloaking",
        "Activates or deactivates fleet cloaking via CActivateFleetCloakingCommand / "
        "CDeactivateFleetCloakingCommand; the engine refuses activation without a cloaking "
        "module or while the fleet is in combat.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "enabled": {"type": "boolean"}},
         "required": ["fleet_id", "enabled"], "additionalProperties": False},
        _engine_only("stellaris_fleet_set_cloaking"))
    server.add_tool(
        "stellaris_split_fleet",
        "Splits ships off a fleet into a new fleet. The engine has no single split command, so "
        "this posts CCreateFleetCommand for the first ship and CMoveShipsToFleetCommand for the "
        "rest; the reply carries the new fleet id when it is immediately visible.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "ship_ids": {"type": "array", "items": {"type": "integer"}},
                        "name": {"type": "string"}},
         "required": ["fleet_id", "ship_ids"], "additionalProperties": False},
        _engine_only("stellaris_split_fleet"))
    server.add_tool(
        "stellaris_move_ships_to_fleet",
        "Moves ships into an existing fleet via CMoveShipsToFleetCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "ship_ids": {"type": "array", "items": {"type": "integer"}},
                        "name": {"type": "string"}},
         "required": ["fleet_id", "ship_ids"], "additionalProperties": False},
        _engine_only("stellaris_move_ships_to_fleet"))
    server.add_tool(
        "stellaris_create_fleet",
        "Creates a one-ship fleet from an existing ship via CCreateFleetCommand. Useful after a "
        "split when the new fleet id was not returned yet.",
        {"type": "object",
         "properties": {"ship_id": {"type": "integer"}},
         "required": ["ship_id"], "additionalProperties": False},
        _engine_only("stellaris_create_fleet"))
    server.add_tool(
        "stellaris_merge_fleets",
        "Merges fleets in the same system into one via CMergeFleetsCommand.",
        {"type": "object",
         "properties": {"fleet_ids": {"type": "array", "items": {"type": "integer"}},
                        "mia_reinforce": {"type": "boolean"},
                        "cancel_orders": {"type": "boolean"}},
         "required": ["fleet_ids"], "additionalProperties": False},
        _engine_only("stellaris_merge_fleets"))
    server.add_tool(
        "stellaris_fly_fleet_to_coordinates",
        "Moves a fleet to raw in-system coordinates (CFixedPoint, x100000) via "
        "CFleetFlyToCoordinatesCommand; use 0,0 for the star.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "system_id": {"type": "integer"},
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "queue": {"type": "boolean"},
                        "queue_to_front": {"type": "boolean"}},
         "required": ["fleet_id", "system_id", "x", "y"], "additionalProperties": False},
        _engine_only("stellaris_fly_fleet_to_coordinates"))
    server.add_tool(
        "stellaris_return_fleet",
        "Orders fleets home to repair/refit via CReturnFleetOrder queued on "
        "CQueueFleetsOrderCommand.",
        {"type": "object",
         "properties": {"fleet_ids": {"type": "array", "items": {"type": "integer"}},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_ids"], "additionalProperties": False},
        _engine_only("stellaris_return_fleet"))
    server.add_tool(
        "stellaris_set_fleet_ground_support_stance",
        "Sets a fleet's orbital bombardment stance (bombardment_stance key) via "
        "CSetFleetGroundSupportStanceCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "stance_key": {"type": "string"}},
         "required": ["fleet_id", "stance_key"], "additionalProperties": False},
        _engine_only("stellaris_set_fleet_ground_support_stance"))
    server.add_tool(
        "stellaris_hire_and_assign_leader",
        "Hires a leader candidate and assigns it in one command via CHireAndAssignLeaderCommand "
        "(assignment_type: 1 governor, 2 fleet/science, 3 army, 6 council, 8 envoy).",
        {"type": "object",
         "properties": {"leader_id": {"type": "integer"},
                        "assignment_type": {"type": "integer"},
                        "target_id": {"type": "integer"},
                        "reset_cooldown": {"type": "boolean"}},
         "required": ["leader_id", "assignment_type", "target_id"],
         "additionalProperties": False},
        _engine_only("stellaris_hire_and_assign_leader"))
    server.add_tool(
        "stellaris_survey",
        "Orders a science ship to survey a system (or one planet) via CFleetSurveyDepositHolderCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "system_id": {"type": "integer"},
                        "planet_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id"], "additionalProperties": False}, survey_cmd)
    server.add_tool(
        "stellaris_set_fleet_stance",
        "Sets a fleet's stance (passive/aggressive/evasive) via CSwitchFleetStanceCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "stance": {"type": "string", "enum": ["passive", "aggressive", "evasive"]}},
         "required": ["fleet_id", "stance"], "additionalProperties": False}, stance)
    server.add_tool(
        "stellaris_build_outpost",
        "Orders a construction ship to build an outpost starbase via "
        "CFleetBuildOrbitalStationCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "system_id": {"type": "integer"},
                        "queue": {"type": "boolean"}},
         "required": ["fleet_id", "system_id"], "additionalProperties": False}, outpost)
    server.add_tool(
        "stellaris_build_district",
        "Queues a district on a colony via CBuildableDistrict + CAddBuildableToQueueCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "district_key": {"type": "string"}},
         "required": ["planet_id", "district_key"], "additionalProperties": False}, district)
    server.add_tool(
        "stellaris_build_building",
        "Queues a building in one of the colony's zones via CBuildableBuilding + "
        "CAddBuildableToQueueCommand (zone_id optional; the first zone the engine accepts wins).",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "building_key": {"type": "string"},
                        "zone_id": {"type": "integer"}},
         "required": ["planet_id", "building_key"], "additionalProperties": False}, building)
    server.add_tool(
        "stellaris_clear_blocker",
        "Clears a deposit blocker via CBuildableClearDepositBlocker + CAddBuildableToQueueCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "deposit_id": {"type": "integer"},
                        "deposit_key": {"type": "string"}},
         "required": ["planet_id"], "additionalProperties": False}, blocker)
    server.add_tool(
        "stellaris_recruit_planet_army",
        "Recruits an army on a colony via CBuildableArmy + CAddBuildableToQueueCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "army_key": {"type": "string"},
                        "species_id": {"type": "integer"}},
         "required": ["planet_id", "army_key"], "additionalProperties": False}, army)
    server.add_tool(
        "stellaris_demolish_district",
        "Demolishes one district of a type via CDestroyDistrictCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "district_key": {"type": "string"}},
         "required": ["planet_id", "district_key"], "additionalProperties": False}, demolish)
    server.add_tool(
        "stellaris_set_district_zone",
        "Sets a district's zone in a slot via CBuildableZone + CAddBuildableToQueueCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "district_id": {"type": "integer"},
                        "slot": {"type": "integer"},
                        "zone_key": {"type": "string"}},
         "required": ["planet_id", "district_id", "slot", "zone_key"],
         "additionalProperties": False}, district_zone)
    server.add_tool(
        "stellaris_launch_council_agenda",
        "Launches a ready council agenda via CEarlyFinishAgendaCommand.",
        {"type": "object", "additionalProperties": False}, launch_agenda)
    server.add_tool(
        "stellaris_market_trade",
        "Buys or sells a resource on the galactic market via CMarketBuy/SellResourceCommand.",
        {"type": "object",
         "properties": {"resource": {"type": "string"},
                        "action": {"type": "string", "enum": ["buy", "sell"]},
                        "units": {"type": "integer"}},
         "required": ["resource", "action"], "additionalProperties": False}, market)
    server.add_tool(
        "stellaris_upgrade_building",
        "Upgrades an existing building in its zone via CBuildableUpgradeBuilding + "
        "CAddBuildableToQueueCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "building_id": {"type": "integer"},
                        "upgrade_to_key": {"type": "string"}},
         "required": ["planet_id", "building_id", "upgrade_to_key"],
         "additionalProperties": False}, upgrade)
    server.add_tool(
        "stellaris_adopt_tradition",
        "Adopts a tradition tree or unlocks a tradition via CCountryActivateTraditionCommand.",
        {"type": "object",
         "properties": {"tradition_key": {"type": "string"}},
         "required": ["tradition_key"], "additionalProperties": False}, tradition)
    server.add_tool(
        "stellaris_activate_ascension_perk",
        "Activates an ascension perk via CCountryActivateAscensionPerkCommand "
        "(perk_key from stellaris_get_traditions.ascension_perks.catalog).",
        {"type": "object",
         "properties": {"perk_key": {"type": "string"}},
         "required": ["perk_key"], "additionalProperties": False}, ascension_perk)
    server.add_tool(
        "stellaris_fleet_mia",
        "Sends fleets MIA via CGoMIACommand (return_home or emergency_ftl).",
        {"type": "object",
         "properties": {"fleet_ids": {"type": "array", "items": {"type": "integer"}},
                        "type": {"type": "string", "enum": ["return_home", "emergency_ftl"]}},
         "required": ["fleet_ids"], "additionalProperties": False}, mia)
    server.add_tool(
        "stellaris_cancel_fleet_orders",
        "Cancels the current orders of fleets via CFleetCancelOrdersCommand.",
        {"type": "object",
         "properties": {"fleet_ids": {"type": "array", "items": {"type": "integer"}}},
         "required": ["fleet_ids"], "additionalProperties": False}, cancel_orders)
    server.add_tool(
        "stellaris_upgrade_fleet",
        "Upgrades a fleet's ships to their latest designs via CFleetUpgradeDesignCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"},
                        "starbase_id": {"type": "integer"}},
         "required": ["fleet_id"], "additionalProperties": False}, upgrade_fleet_cmd)
    server.add_tool(
        "stellaris_reinforce_fleet",
        "Reinforces a fleet from its fleet template via CReinforceFleetCommand.",
        {"type": "object",
         "properties": {"fleet_id": {"type": "integer"}},
         "required": ["fleet_id"], "additionalProperties": False}, reinforce)
    server.add_tool(
        "stellaris_disband_planet_army",
        "Disbands one army on a colony via CDisbandArmyCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "army_id": {"type": "integer"}},
         "required": ["planet_id", "army_id"], "additionalProperties": False}, disband_army)
    server.add_tool(
        "stellaris_embark_all_armies",
        "Embarks all assault armies of a colony via CMoveArmyToOrbitCommand.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, embark)
