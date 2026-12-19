"""Ship design / shipyard / fleet template actions (Linux 4.5.2)."""
from __future__ import annotations

import itertools
import struct

from .. import actions, engine
from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import galaxy, util

COMPONENT_DB = 0x57A7A90
STARBASE_QUEUE_REF = 0x2024FC0
FN_IMPL_CTOR = 0x2AFA3B0
FN_CREATE_SHIP_BUILDABLE = 0x217B570
FN_CREATE_COLONY_BUILDABLE = 0x217BA10
FN_SHIP_CALC_COST = 0x21A4A30
FN_SHIP_CALC_TIME = 0x21A5090
FN_COLONY_CALC_COST = 0x21A7FA0
FN_COLONY_CALC_TIME = 0x21A8600
FN_SHIP_DESIGN_CTOR = 0x431F860
FN_SET_COMPONENT = 0x2B15F80
FN_STAGE_UPDATE_RES = 0x2B14E10
FN_DESIGN_CALC_LONG_NAME = 0x2AEF730
FN_VALID_TO_SAVE = 0x2B12B70
COLONY_TYPE_NULL = 0x572CD88
DESIGN_ISVALID = 0x431FCD0

# Ship designer "new template" path (no existing design prototype needed):
#   CShipDesign::CShipDesign() + CreateGrowthStages(ship_size) -> empty design;
#   one CShipDesignSection(template, slot) per hull section slot;
#   required (core) components come from CCountry::AddRequiredComponentsToShipDesign.
SHIP_SIZE_DB = 0x572ED38
DESIGN_TEMPLATES_DB = 0x57A7A90
SHIP_SIZE_DESIGNABLE = 0xC8
SHIP_SIZE_SECTIONS = 0x830
SHIP_SIZE_SECTION_COUNT = 0x83C
SECTION_SLOT_STRIDE = 0x50
SECTION_SLOT_NAME_PTR = 0x10
SECTION_SLOT_ID = 0x30
TEMPLATE_KEY = 0x148
TEMPLATE_SIZE_DATA = 0x1E8
TEMPLATE_SIZE_COUNT = 0x1F4
TEMPLATE_ALL_SIZES = 0x1F8
TEMPLATE_SLOT_IDS_DATA = 0x208
TEMPLATE_SLOT_IDS_COUNT = 0x214
TEMPLATE_SLOT_ID_STRIDE = 56
TEMPLATE_SLOT_ID_OFF = 48
TEMPLATE_SLOTS_DATA = 0x178
TEMPLATE_SLOTS_COUNT = 0x184
TEMPLATE_SLOT_STRIDE = 0x98
TEMPLATE_SLOT_SIZE_KIND = 0x94
TEMPLATE_SLOT_TYPE_KIND = 0x95
SLOT_SIZE_NAMES = {
    1: "small", 2: "medium", 3: "large", 4: "torpedo", 5: "extra_large",
    6: "titanic", 7: "planet_killer", 8: "hangar", 9: "aux",
    10: "standard", 11: "any",
}
FN_DESIGN_DEFAULT_CTOR = 0x2AED780
FN_DESIGN_CREATE_STAGES = 0x2AF2E30
FN_DESIGN_DELETE = 0x2AEE770
FN_SECTION_CTOR = 0x2B167A0
FN_SECTION_ARRAY_INSERT = 0x1F5CEC0
FN_ADD_REQUIRED_COMPONENTS = 0x2340050
FN_SECTION_FITS_ON_SLOT = 0x1F45A40
FN_SECTION_COMPATIBLE_WITH_SIZE = 0x1F458A0
FN_SECTION_HAS_PREREQS = 0x1F458F0
FN_OPERATOR_NEW = 0x1825F20
FN_SHIP_DESIGN_REMOVE = 0x2AF3850
FN_DESIGN_IMPL_CTOR = 0x2AFA3B0
FN_DESIGN_MIL_POWER = 0x22A2520

STAGE_SHIP_SIZE = 0x8
STAGE_SECTIONS = 0x18
STAGE_SECTION_COUNT = 0x24
STAGE_CORES = 0x30
STAGE_CORE_COUNT = 0x3C
SECTION_TEMPLATE = 0x40
SECTION_COMP_DATA = 0x50
SECTION_COMP_COUNT = 0x5C
SECTION_NAME = 0x18
TEMPLATE_SLOTS = 0x178
TEMPLATE_SLOT_COUNT = 0x184
SLOT_STRIDE = 0x98
SLOT_NAME = 0x18
SLOT_SIZE_KIND = 0x94
SLOT_TYPE_KIND = 0x95
COMP_KEY = 0x1B0
COMP_SET = 0x828
COMP_SIZE_KIND = 0x1E0
COMP_TYPE_KIND = 0x1E1
ANY_SIZE = 0xB
ANY_TYPE = 4

_comp_index = {}


def _component_index(link, base):
    db = util.u64(link, base + COMPONENT_DB)
    if db < 0x10000:
        return {}
    key = (base, db)
    if key in _comp_index:
        return _comp_index[key]
    out = {}
    # 0x20/0x2C: component-set entries; their components are in the vector at +0xB8.
    arr = util.u64(link, db + 0x20)
    cnt = util.u32(link, db + 0x2C)
    if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 4096:
        for i in range(cnt):
            sp = util.u64(link, arr + i * 8)
            if sp < 0x10000:
                continue
            vec = util.u64(link, sp + 0xB8)
            n = util.u32(link, sp + 0xC4)
            if not (0x10000 < vec < 0x7FFFFFFFFFFF and 0 < n < 64):
                continue
            for j in range(n):
                tp = util.u64(link, vec + j * 8)
                if tp < 0x10000:
                    continue
                k = link._string(tp + COMP_KEY)
                if k:
                    out[k] = tp
    # 0x50/0x5C: flat component list.  Required/core templates (reactors, computers,
    # drives, thrusters, sensors...) are only here, not in the component-set entries;
    # without them _component() falls back to scanning every ship design (~14 s per key).
    arr = util.u64(link, db + 0x50)
    cnt = util.u32(link, db + 0x5C)
    if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 65536:
        for i in range(cnt):
            tp = util.u64(link, arr + i * 8)
            if tp < 0x10000:
                continue
            k = link._string(tp + COMP_KEY)
            if k:
                out.setdefault(k, tp)
    _comp_index.clear()
    _comp_index[key] = out
    return out


def _component(link, base, key):
    index = _component_index(link, base)
    comp = index.get(key)
    if comp:
        return comp
    # Some required/core templates (reactors, jump drives, computers...) are not in the
    # component-set catalogue vector; look them up on live designs of any country.
    cache_key = (base, key)
    hit = _live_comp_cache.get(cache_key)
    if hit:
        return hit
    db = util.u64(link, base + util.SHIPDESIGN_DB)
    if db > 0x10000:
        arr = util.u64(link, db + 0x18)
        cap = util.u32(link, db + 0x20)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cap <= 65536:
            for i in range(min(cap, 4096)):
                d = util.u64(link, arr + i * 16 + 8)
                if d < 0x10000:
                    continue
                if (util.u32(link, d + 0x10) & 0xFFFFFF) != i:
                    continue
                stage = _stage0(link, d)
                if not stage:
                    continue
                try:
                    _data, cores = _cores(link, stage)
                except Exception:
                    cores = []
                for cp in cores:
                    if cp > 0x10000 and link._string(cp + COMP_KEY) == key:
                        _live_comp_cache[cache_key] = cp
                        return cp
                try:
                    secs = _sections(link, stage)
                except Exception:
                    secs = []
                for sec in secs:
                    try:
                        slots = _slots_of(link, sec)
                    except Exception:
                        slots = []
                    for slot in slots:
                        try:
                            cp = _installed(link, sec, slot)
                        except Exception:
                            cp = 0
                        if cp > 0x10000 and link._string(cp + COMP_KEY) == key:
                            _live_comp_cache[cache_key] = cp
                            return cp
    raise ObsError(f"Component key '{key}' not found (see stellaris_get_ship_design_catalog)")


_live_comp_cache = {}


def _country_by_id(link, country_id=None):
    if country_id is None:
        return util.country_ptr(link)
    cid = int(country_id)
    p, _raw = util.ref_lookup(link, "country", cid)
    if not p:
        raise ObsError(f"Country {cid} not found")
    return p


def _country_design_ids(link, country):
    data = util.u64(link, country + 0x19C0 + 0x10)
    count = util.u32(link, country + 0x19C0 + 0x1C)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count <= 4096:
        return []
    return [util.u32(link, data + i * 4) & 0xFFFFFF for i in range(count)]


def _player_design_ids(link):
    return _country_design_ids(link, util.country_ptr(link))


def _design_obj(link, design_id):
    p, raw = util.ref_lookup(link, "shipdesign", design_id)
    return p


def _stage0(link, design):
    return util.u64(link, design + 0x20)


def _size_of(link, stage):
    return util.u64(link, stage + STAGE_SHIP_SIZE) if stage else 0


def _raw_cstr(link, addr):
    if not 0x10000 < addr < 0x7FFFFFFFFFFF:
        return ""
    out = bytearray()
    while len(out) < 96:
        try:
            chunk = link.read_bytes(addr + len(out), 32)
        except Exception:
            break
        if not chunk:
            break
        z = chunk.find(b"\0")
        if z >= 0:
            out += chunk[:z]
            break
        out += chunk
        if len(chunk) < 32:
            break
    return out.decode("utf-8", errors="replace")


def _ship_size_entries(link, base):
    db = util.u64(link, base + SHIP_SIZE_DB)
    if db < 0x10000:
        raise ObsError("ship size database is null")
    arr = util.u64(link, db + 0x50)
    cnt = util.u32(link, db + 0x5C)
    if not (0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 4096):
        arr = util.u64(link, db + 0x20)
        cnt = util.u32(link, db + 0x2C)
    if not (0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 4096):
        raise ObsError("ship size database array not found")
    out = []
    for i in range(cnt):
        p = util.u64(link, arr + i * 8)
        if 0x10000 < p < 0x7FFFFFFFFFFF:
            out.append(p)
    return out


def _ship_size_obj(link, base, ship_size):
    want = str(ship_size or "").strip().lower()
    if not want:
        raise ObsError("ship_size is required")
    for p in _ship_size_entries(link, base):
        try:
            key = link._string(p + 0x20)
        except Exception:
            continue
        if key.lower() == want:
            return p
    raise ObsError(f"Unknown ship size '{ship_size}'")


def _hull_slots(link, size_obj):
    data = util.u64(link, size_obj + SHIP_SIZE_SECTIONS)
    n = util.u32(link, size_obj + SHIP_SIZE_SECTION_COUNT)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n <= 16):
        raise ObsError("hull has no section slots")
    out = []
    for i in range(n):
        sp = data + i * SECTION_SLOT_STRIDE
        out.append({
            "slot_index": i,
            "slot_id": util.u32(link, sp + SECTION_SLOT_ID),
            "slot_name": _raw_cstr(link, util.u64(link, sp + SECTION_SLOT_NAME_PTR)),
            "ptr": sp,
        })
    return out


def _section_templates(link, base):
    db = util.u64(link, base + DESIGN_TEMPLATES_DB)
    if db < 0x10000:
        raise ObsError("ship design template database is null")
    arr = util.u64(link, db + 0x8)
    cnt = util.u32(link, db + 0x14)
    if not (0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 4096):
        for aoff, coff in ((0x20, 0x2C), (0x50, 0x5C)):
            arr = util.u64(link, db + aoff)
            cnt = util.u32(link, db + coff)
            if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 4096:
                break
    if not (0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 4096):
        raise ObsError("ship design template array not found")
    out = []
    for i in range(cnt):
        p = util.u64(link, arr + i * 8)
        if 0x10000 < p < 0x7FFFFFFFFFFF:
            out.append(p)
    return out


def _tpl_key(link, tpl):
    try:
        return link._string(tpl + TEMPLATE_KEY)
    except Exception:
        return ""


def _tpl_fits_slot(link, tpl, slot_id):
    data = util.u64(link, tpl + TEMPLATE_SLOT_IDS_DATA)
    n = util.u32(link, tpl + TEMPLATE_SLOT_IDS_COUNT)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n <= 128):
        return False
    for k in range(n):
        if util.u32(link, data + k * TEMPLATE_SLOT_ID_STRIDE + TEMPLATE_SLOT_ID_OFF) == slot_id:
            return True
    return False


def _tpl_compatible(link, tpl, size_obj):
    if util.u8(link, tpl + TEMPLATE_ALL_SIZES):
        return True
    n = util.u32(link, tpl + TEMPLATE_SIZE_COUNT)
    if n <= 0 or n > 256:
        return False
    data = util.u64(link, tpl + TEMPLATE_SIZE_DATA)
    if not 0x10000 < data < 0x7FFFFFFFFFFF:
        return False
    for k in range(n):
        if util.u64(link, data + k * 8) == size_obj:
            return True
    return False


def _tpl_slot_rows(link, tpl):
    data = util.u64(link, tpl + TEMPLATE_SLOTS_DATA)
    n = util.u32(link, tpl + TEMPLATE_SLOTS_COUNT)
    if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n <= 128):
        return []
    rows = []
    for i in range(n):
        sp = data + i * TEMPLATE_SLOT_STRIDE
        try:
            name = link._string(sp + 0x18)
        except Exception:
            name = ""
        sk = util.u8(link, sp + TEMPLATE_SLOT_SIZE_KIND)
        rows.append({
            "slot_index": i,
            "slot_name": name,
            "size_kind": sk,
            "size": SLOT_SIZE_NAMES.get(sk, "standard"),
            "type_kind": util.u8(link, sp + TEMPLATE_SLOT_TYPE_KIND),
        })
    return rows


def _tpl_prereqs_ok(link, tpl, country):
    try:
        return bool(int(link.invoke(FN_SECTION_HAS_PREREQS, tpl, country)) & 0xFF)
    except ObsError:
        return None


_SECTION_LOC = None


def _section_loc():
    global _SECTION_LOC
    if _SECTION_LOC is None:
        from ..localise import Localiser
        _SECTION_LOC = Localiser(files=(
            "ship_sections_l_english.yml", "main_1_l_english.yml",
            "main_2_l_english.yml", "main_3_l_english.yml"))
    return _SECTION_LOC


def _design_row(link, design, base):
    did = util.u32(link, design + 0x10)
    stage = _stage0(link, design)
    sz = _size_of(link, stage)
    size_key = link._string(sz + 0x20) if sz > 0x10000 else ""
    return {"design_id": did,
            "name": util.persistent_name(link, design + 0x38),
            "ship_size": size_key,
            "ship_size_name": util.loc().get(size_key) if size_key else ""}


def _ship_buildable(link, base, design_id, starbase_id, species_id=None):
    impl = link.alloc(0x600)
    util.write_mem(link, impl, b"\0" * 0x600)
    link.invoke(FN_IMPL_CTOR, impl, int(design_id), 0)
    ship_class = util.u8(link, impl + 0x468)
    is_colony = ship_class == 2
    orbit = link.alloc(0x18)
    link._write(orbit, b"\0" * 0x18)
    link._write(orbit, int(starbase_id).to_bytes(4, "little"))
    link._write(orbit + 4, b"\x02")
    out = link.alloc(8)
    link._write(out, b"\0" * 8)
    if is_colony:
        country = util.country_ptr(link)
        if species_id is None:
            species_id = util.u32(link, country + 0x153C)
        else:
            species_id = util.ref_value(link, "species", species_id)
        col = link.alloc(0x20)
        link._write(col, b"\0" * 0x20)
        designation = util.u64(link, base + COLONY_TYPE_NULL)
        link._write(col + 0x8, designation.to_bytes(8, "little"))
        link._write(col + 0x10, (int(species_id) & 0xFFFFFFFF).to_bytes(4, "little"))
        link._write(col + 0x14, b"\x00")
        link.invoke(FN_CREATE_COLONY_BUILDABLE, out, orbit, impl, col)
        species_used = species_id
    else:
        link.invoke(FN_CREATE_SHIP_BUILDABLE, out, orbit, impl)
        species_used = species_id
    b = util.u64(link, out)
    if b < 0x10000:
        raise ObsError(f"the game makes no buildable for design {design_id} (owner type)")
    return b, is_colony, species_used


def _buildable_cost(link, buildable, is_colony):
    tbl = util.make_cost_table(link)
    other = util.make_cost_table(link)
    reason = util.make_cstring(link)
    cost_fn = FN_COLONY_CALC_COST if is_colony else FN_SHIP_CALC_COST
    time_fn = FN_COLONY_CALC_TIME if is_colony else FN_SHIP_CALC_TIME
    out = {"cost": {}, "build_days": 0.0}
    try:
        link.invoke(cost_fn, buildable, tbl, other, reason)
        out["cost"] = util.read_cost_table(link, tbl)
    except ObsError:
        pass
    try:
        days_raw = link.invoke(time_fn, buildable, reason)
        if days_raw >= (1 << 63):
            days_raw -= 1 << 64
        out["build_days"] = round(days_raw / 100000.0, 2)
    except ObsError:
        pass
    return out


def _queue_buildable(link, buildable, queue_id, dispatch=True):
    with engine.EngineCommand(link, "add_buildable_to_queue_command") as cmd:
        cmd.set("country", util.country_id(link))
        cmd.set("queue", int(queue_id))
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 0x20, int(buildable).to_bytes(8, "little"))
        ok, why = cmd.valid_reason()
        if ok and dispatch:
            cmd.post()
        return ok, util.render_markup(why)


def _shipyard_of(link, starbase_id, system_id):
    base = util.base_addr(link)
    if starbase_id is None:
        if system_id is None:
            raise ObsError("Pass starbase_id, or system_id of a system with a starbase")
        sys_obj, _rs = util.ref_lookup(link, "system", system_id)
        if not sys_obj:
            raise ObsError("Pass starbase_id, or system_id of a system with a starbase")
        ids = galaxy._ids_ref(link, sys_obj + 0x570)
        if not ids:
            raise ObsError(f"System {system_id} has no starbase")
        starbase_id = ids[0]
    sb, _rb = util.ref_lookup(link, "starbase", starbase_id)
    if not sb:
        raise ObsError(f"Starbase {starbase_id} not found")
    try:
        queue = link.invoke(STARBASE_QUEUE_REF, sb)
    except ObsError:
        queue = 0xFFFFFFFF
    if queue == 0xFFFFFFFF or queue > 0xFFFFFF:
        raise ObsError(f"Starbase {starbase_id} has no shipyard queue")
    return starbase_id, queue


def _queue_items(link, base, queue_id):
    out = []
    qdb = util.u64(link, base + 0x57339E0)
    idb = util.u64(link, base + 0x57339E8)
    if qdb < 0x10000 or idb < 0x10000:
        return out
    qarr = util.u64(link, qdb + 0x18)
    qcap = util.u32(link, qdb + 0x20)
    slot = queue_id & 0xFFFFFF
    if not 0x10000 < qarr < 0x7FFFFFFFFFFF or slot >= qcap:
        return out
    qobj = util.u64(link, qarr + slot * 16 + 8)
    if qobj < 0x10000:
        return out
    data = util.u64(link, qobj + 0x20)
    cnt = util.u32(link, qobj + 0x2C)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < cnt < 256:
        return out
    iarr = util.u64(link, idb + 0x18)
    icap = util.u32(link, idb + 0x20)
    if not 0x10000 < iarr < 0x7FFFFFFFFFFF:
        return out
    for i in range(cnt):
        iid = util.u32(link, data + i * 4)
        islot = iid & 0xFFFFFF
        if islot >= icap:
            continue
        io = util.u64(link, iarr + islot * 16 + 8)
        if io < 0x10000:
            continue
        prog = util.u32(link, io + 0x28)
        tot = util.u32(link, io + 0x30)
        act = util.u64(link, io + 0x18)
        item_type = "construction"
        key = ""
        if act > 0x10000:
            vptr = util.u64(link, act)
            if vptr in (base + 0x5218A98, base + 0x5218908):
                item_type = "colony_ship" if vptr == base + 0x5218908 else "ship"
                did = util.u32(link, act + 0x8 + 0x530)
                key = str(did)
            else:
                def_ptr = util.u64(link, act + 8)
                if def_ptr > 0x10000:
                    key = link._string(def_ptr + 0x20)
                if key.startswith("district_"):
                    item_type = "district"
                elif key.startswith("building_"):
                    item_type = "building"
                elif key.startswith("zone_"):
                    item_type = "zone_specialization"
        remaining = max(0, tot - prog)
        scale = 100000 if tot >= 100000 else 1
        out.append({"item_id": iid, "key": key,
                    "item_name": util.loc().get(key) if key else "",
                    "type": item_type,
                    "progress": prog // scale,
                    "total_days": tot // scale,
                    "remaining_days": (remaining + scale - 1) // scale,
                    "progress_percent": round(prog / tot * 100.0, 1) if tot else 0.0})
    return out


def get_buildable_ships(link, starbase_id=None, system_id=None, design_id=None,
                        species_id=None):
    base = util.base_addr(link)
    sb_id, queue_id = _shipyard_of(link, starbase_id, system_id)
    only = design_id
    buildable = []
    refused = []
    for did in _player_design_ids(link):
        design = _design_obj(link, did)
        if not design:
            continue
        row = _design_row(link, design, base)
        if only is not None and row["design_id"] != only:
            continue
        try:
            b, colony, used_species = _ship_buildable(link, base, did, sb_id, species_id)
        except ObsError as e:
            row["can_build"] = False
            row["reason"] = str(e)
            refused.append(row)
            continue
        if colony:
            row["colony_ship"] = True
        cost = _buildable_cost(link, b, colony)
        ok, why = _queue_buildable(link, b, queue_id, dispatch=False)
        row["can_build"] = ok
        if ok:
            row.update(cost)
            buildable.append(row)
        else:
            row["reason"] = why or "The game does not build it at this shipyard (no reason given)"
            refused.append(row)
    out = {"success": True, "starbase_id": sb_id, "queue_id": queue_id,
           "queue": _queue_items(link, base, queue_id), "buildable": buildable}
    if only is not None:
        out["refused"] = refused
    else:
        out["refused_count"] = len(refused)
    return out


def build_ship(link, design_id, starbase_id=None, system_id=None, count=1,
               species_id=None):
    base = util.base_addr(link)
    design = _design_obj(link, design_id)
    if not design:
        raise ObsError(f"Ship design {design_id} not found (see stellaris_get_buildable_ships)")
    sb_id, queue_id = _shipyard_of(link, starbase_id, system_id)
    count = max(1, min(int(count or 1), 10))
    cost = None
    queued = 0
    colony = False
    used_species = species_id
    why = ""
    for i in range(count):
        try:
            b, colony, used_species = _ship_buildable(link, base, design_id, sb_id, species_id)
        except ObsError as e:
            why = str(e)
            break
        if i == 0:
            cost = _buildable_cost(link, b, colony)
        ok, reason = _queue_buildable(link, b, queue_id, dispatch=True)
        if not ok:
            why = reason or "The game refused the ship"
            break
        queued += 1
    row = _design_row(link, design, base)
    row.update({"starbase_id": sb_id, "queue_id": queue_id, "queued": queued,
                "success": queued > 0})
    if colony:
        row["colony_ship"] = True
        row["species_id"] = used_species if used_species is not None else util.u32(
            link, util.country_ptr(link) + 0x153C)
    if cost:
        row.update(cost)
    if queued < count:
        row["error"] = why or "The game refused the ship"
    return row


def _sections(link, stage):
    data = util.u64(link, stage + STAGE_SECTIONS)
    n = util.u32(link, stage + STAGE_SECTION_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n <= 128:
        return []
    return [util.u64(link, data + i * 8) for i in range(n)]


def _cores(link, stage):
    data = util.u64(link, stage + STAGE_CORES)
    n = util.u32(link, stage + STAGE_CORE_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n <= 128:
        return data, []
    return data, [util.u64(link, data + i * 8) for i in range(n)]


def _slots_of(link, section):
    tpl = util.u64(link, section + SECTION_TEMPLATE)
    if tpl < 0x10000:
        return []
    data = util.u64(link, tpl + TEMPLATE_SLOTS)
    n = util.u32(link, tpl + TEMPLATE_SLOT_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n <= 128:
        return []
    return [data + i * SLOT_STRIDE for i in range(n)]


def _installed(link, section, slot):
    data = util.u64(link, section + SECTION_COMP_DATA)
    n = util.u32(link, section + SECTION_COMP_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < n <= 128:
        return 0
    for i in range(n):
        e = data + i * 0x20
        if util.u64(link, e + 0x8) == slot:
            return util.u64(link, e + 0x10)
    return 0


def _same_components(link, a, b):
    sa, sb = _stage0(link, a), _stage0(link, b)
    if not sa or not sb or _size_of(link, sa) != _size_of(link, sb):
        return False
    _da, ca = _cores(link, sa)
    _db, cb = _cores(link, sb)
    if ca != cb:
        return False
    xa, xb = _sections(link, sa), _sections(link, sb)
    if len(xa) != len(xb):
        return False
    for sea, seb in zip(xa, xb):
        if util.u64(link, sea + SECTION_TEMPLATE) != util.u64(link, seb + SECTION_TEMPLATE):
            return False
        for slot in _slots_of(link, sea):
            if _installed(link, sea, slot) != _installed(link, seb, slot):
                return False
    return True


def _set_design_name(link, design, name):
    pname = design + 0x38
    util.assign_cstring(link, pname + 0x8, name)
    link._write(pname + 0x38, b"\x01" if "_SHIP_" not in name else b"\x00")
    try:
        link.invoke(FN_DESIGN_CALC_LONG_NAME, design)
    except ObsError:
        pass


def _apply_design_edits(link, base, design, slots_json, cores_json, core_ptrs=None):
    stage = _stage0(link, design)
    if not stage:
        raise ObsError("The design has no growth stage")
    sections = _sections(link, stage)
    changes = 0
    for item in (slots_json or []):
        if not isinstance(item, dict):
            raise ObsError("each slots entry must be an object")
        key = item.get("component_key") or ""
        comp = _component(link, base, key)
        want_sec = item.get("section_index", -1)
        sec_name = item.get("section_name") or ""
        want_slot = item.get("slot_index", -1)
        slot_name = item.get("slot_name") or ""
        sec_hit = slot_hit = 0
        for si, sec in enumerate(sections):
            if want_sec is not None and int(want_sec) >= 0 and si != int(want_sec):
                continue
            sname = link._string(sec + SECTION_NAME)
            if sec_name and sname != sec_name:
                continue
            for k, slot in enumerate(_slots_of(link, sec)):
                sl = link._string(slot + SLOT_NAME)
                if ((want_slot is not None and int(want_slot) >= 0 and k == int(want_slot)
                     and not slot_name) or (slot_name and sl == slot_name)):
                    sec_hit, slot_hit = sec, slot
                    break
            if slot_hit:
                break
        if not slot_hit:
            raise ObsError("No such slot (give section_index or section_name, and slot_index or "
                           "slot_name from stellaris_get_ship_designs)")
        ss = util.u8(link, slot_hit + SLOT_SIZE_KIND)
        st = util.u8(link, slot_hit + SLOT_TYPE_KIND)
        cs = util.u8(link, comp + COMP_SIZE_KIND)
        ct = util.u8(link, comp + COMP_TYPE_KIND)
        if not ((ss == cs or ss == ANY_SIZE) and (st == ct or st == ANY_TYPE)):
            sl = link._string(slot_hit + SLOT_NAME)
            raise ObsError(f"'{key}' does not fit slot {sl} (wrong size or type)")
        before = _installed(link, sec_hit, slot_hit)
        try:
            link.invoke(FN_SET_COMPONENT, sec_hit, comp, slot_hit)
        except ObsError:
            raise ObsError(f"'{key}' cannot be installed in that slot")
        if _installed(link, sec_hit, slot_hit) != comp:
            raise ObsError(f"'{key}' does not fit that slot")
        if before != comp:
            changes += 1
    for key in (cores_json or []):
        if not isinstance(key, str):
            continue
        comp = _component(link, base, key)
        cset = util.u64(link, comp + COMP_SET)
        data, cores = _cores(link, stage)
        hit = -1
        for i, c in enumerate(cores):
            if util.u64(link, c + COMP_SET) == cset:
                hit = i
                break
        if hit < 0 or not data:
            raise ObsError(f"This hull has no required slot for '{key}'")
        if cores[hit] != comp:
            link._write(data + hit * 8, comp.to_bytes(8, "little"))
            changes += 1
    for comp in (core_ptrs or []):
        comp = int(comp)
        if comp < 0x10000:
            continue
        cset = util.u64(link, comp + COMP_SET)
        data, cores = _cores(link, stage)
        hit = -1
        for i, c in enumerate(cores):
            if util.u64(link, c + COMP_SET) == cset:
                hit = i
                break
        if hit < 0 or not data:
            raise ObsError(f"This hull has no required slot for component @{comp:x}")
        if cores[hit] != comp:
            link._write(data + hit * 8, comp.to_bytes(8, "little"))
            changes += 1
    try:
        link.invoke(FN_STAGE_UPDATE_RES, stage)
    except ObsError:
        pass
    return changes


def _post_design(link, base, source, name, slots_json, cores_json, is_new, core_ptrs=None,
                 country=None):
    if country is None:
        country = util.country_ptr(link)
    cid = util.u32(link, country + 0x20)
    with engine.EngineCommand(link, "create_or_update_ship_design") as cmd:
        ptr = link.cmd_ptr(cmd.handle)
        link.invoke(FN_SHIP_DESIGN_CTOR, ptr, source, cid)
        copy = ptr + 0x20
        link._write(copy + 0x10, (0xFFFFFFFF).to_bytes(4, "little"))
        if name:
            _set_design_name(link, copy, name)
        changes = _apply_design_edits(link, base, copy, slots_json, cores_json, core_ptrs)
        try:
            link.invoke(FN_DESIGN_CALC_LONG_NAME, copy)
        except ObsError:
            pass
        stage = _stage0(link, copy)
        reason = util.make_cstring(link)
        try:
            ok_save = link.invoke(FN_VALID_TO_SAVE, stage, 0, country, reason) & 0xFF
        except ObsError:
            raise ObsError("the engine's design check failed")
        why = util.render_markup(util.read_cstring(link, reason))
        if not ok_save:
            raise ObsError(why or "The game refused the design")
        if is_new:
            for did in _country_design_ids(link, country):
                other = _design_obj(link, did)
                if other and _same_components(link, copy, other):
                    oname = link._string(other + 0x50)
                    raise ObsError(f"Identical to your design '{oname}' ({did}); the game would "
                                   "replace it. Change at least one component.")
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(why or "The game refused the design")
        cmd.post()
    return changes


def get_ship_section_options(link, ship_size=None, unlocked_only=False):
    base = util.base_addr(link)
    if not ship_size:
        rows = []
        for p in _ship_size_entries(link, base):
            try:
                key = link._string(p + 0x20)
            except Exception:
                continue
            if not key:
                continue
            rows.append({
                "ship_size": key,
                "name": util.loc().get(key),
                "designable": bool(util.u64(link, p + SHIP_SIZE_DESIGNABLE) & 2),
            })
        rows.sort(key=lambda r: (not r["designable"], r["ship_size"]))
        return {
            "ship_sizes": rows,
            "count": len(rows),
            "note": "Pass ship_size to list its section slots and compatible section templates.",
        }
    size_obj = _ship_size_obj(link, base, ship_size)
    if not (util.u64(link, size_obj + SHIP_SIZE_DESIGNABLE) & 2):
        raise ObsError(f"Hull '{ship_size}' is not designable")
    hull_slots = _hull_slots(link, size_obj)
    country = util.country_ptr(link)
    templates = _section_templates(link, base)
    loc = _section_loc()
    slot_rows = []
    for slot in hull_slots:
        opts = []
        for tpl in templates:
            if not _tpl_fits_slot(link, tpl, slot["slot_id"]):
                continue
            if not _tpl_compatible(link, tpl, size_obj):
                continue
            key = _tpl_key(link, tpl)
            if not key:
                continue
            avail = _tpl_prereqs_ok(link, tpl, country)
            if unlocked_only and avail is False:
                continue
            slots = _tpl_slot_rows(link, tpl)
            opts.append({
                "template_key": key,
                "localized_name": loc.expand(key),
                "available": avail,
                "slots": slots,
                "slot_count": len(slots),
            })
        opts.sort(key=lambda r: (r["available"] is False, r["template_key"]))
        slot_rows.append({
            "slot_index": slot["slot_index"],
            "slot_id": slot["slot_id"],
            "slot_name": slot["slot_name"],
            "templates": opts,
            "template_count": len(opts),
        })
    total = 1
    for s in slot_rows:
        total *= len(s["templates"])
    combos = []
    truncated = False
    if slot_rows and all(s["templates"] for s in slot_rows):
        for combo in itertools.product(*[s["templates"] for s in slot_rows]):
            if len(combos) >= 64:
                truncated = True
                break
            combos.append({
                "keys": [t["template_key"] for t in combo],
                "names": [t["localized_name"] for t in combo],
            })
    return {
        "ship_size": ship_size,
        "ship_size_name": util.loc().get(ship_size),
        "designable": True,
        "section_slots": slot_rows,
        "combination_count": total,
        "combinations": combos,
        "combinations_truncated": truncated or total > len(combos),
        "note": ("Choose one template_key per HULL_SECTION slot and pass them to "
                 "stellaris_create_ship_design(sections=...) with component keys from "
                 "stellaris_get_ship_design_catalog; the new blank-template path does not need "
                 "an existing design of this hull as a prototype."),
    }


def _norm_sections_input(sections, hull_slots):
    by_name = {s["slot_name"].lower(): s for s in hull_slots if s["slot_name"]}
    by_id = {str(s["slot_id"]): s for s in hull_slots}

    def lookup_slot(sel):
        if isinstance(sel, int) and not isinstance(sel, bool):
            if 0 <= sel < len(hull_slots):
                return hull_slots[sel]
            for s in hull_slots:
                if s["slot_id"] == sel:
                    return s
            raise ObsError(f"No hull section slot matches index/id {sel}")
        txt = str(sel).strip()
        if txt.lower() in by_name:
            return by_name[txt.lower()]
        if txt in by_id:
            return by_id[txt]
        if txt.isdigit() and 0 <= int(txt) < len(hull_slots):
            return hull_slots[int(txt)]
        raise ObsError(f"No hull section slot named '{sel}'")

    chosen = {}
    if isinstance(sections, dict):
        items = list(sections.items())
        for sel, val in items:
            slot = lookup_slot(sel)
            if isinstance(val, dict):
                key = (val.get("template_key") or val.get("key") or val.get("template")
                       or val.get("section_template") or val.get("section"))
            else:
                key = val
            if slot["slot_index"] in chosen:
                raise ObsError(f"Section slot '{slot['slot_name']}' selected more than once")
            chosen[slot["slot_index"]] = (slot, key)
    elif isinstance(sections, list):
        if all(isinstance(x, str) for x in sections):
            if len(sections) != len(hull_slots):
                names = [s["slot_name"] for s in hull_slots]
                raise ObsError(f"sections has {len(sections)} entries but hull has "
                               f"{len(hull_slots)} section slots {names}; pass one template_key "
                               "per slot in that order, or objects with slot_name + template_key")
            for slot, key in zip(hull_slots, sections):
                chosen[slot["slot_index"]] = (slot, key)
        else:
            for item in sections:
                if isinstance(item, str):
                    raise ObsError("Do not mix strings and objects in sections; use all strings "
                                   "in hull slot order or all objects with slot_name/slot_id")
                if not isinstance(item, dict):
                    raise ObsError("each sections entry must be a string or an object")
                sel = item.get("slot_name")
                if sel is None:
                    sel = item.get("slot")
                if sel is None and item.get("slot_id") is not None:
                    sel = int(item["slot_id"])
                if sel is None and item.get("slot_index") is not None:
                    sel = int(item["slot_index"])
                if sel is None:
                    raise ObsError("section entry needs slot_name, slot_id or slot_index")
                key = (item.get("template_key") or item.get("key") or item.get("template")
                       or item.get("section_template") or item.get("section"))
                if not key:
                    raise ObsError("section entry needs template_key")
                slot = lookup_slot(sel)
                if slot["slot_index"] in chosen:
                    raise ObsError(f"Section slot '{slot['slot_name']}' selected more than once")
                chosen[slot["slot_index"]] = (slot, key)
    else:
        raise ObsError("sections must be an array or an object mapping slot to template_key")
    missing = [s for s in hull_slots if s["slot_index"] not in chosen]
    if missing:
        desc = ", ".join(f"{s['slot_name']}#{s['slot_index']}" for s in missing)
        raise ObsError(f"missing section template for hull slot(s): {desc}")
    return [chosen[s["slot_index"]] for s in hull_slots]


def _resolve_sections(link, base, size_obj, hull_slots, sections, country):
    pairs = _norm_sections_input(sections, hull_slots)
    by_key = {}
    for tpl in _section_templates(link, base):
        key = _tpl_key(link, tpl)
        if key:
            by_key[key.lower()] = (tpl, key)
    resolved = []
    for slot, raw_key in pairs:
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ObsError(f"slot '{slot['slot_name']}': template_key must be a non-empty string")
        hit = by_key.get(raw_key.strip().lower())
        if not hit:
            raise ObsError(f"Unknown section template '{raw_key}' (see "
                           "stellaris_get_ship_section_options for valid template_key values)")
        tpl, key = hit
        if not _tpl_fits_slot(link, tpl, slot["slot_id"]):
            raise ObsError(f"Section template '{key}' does not fit hull slot "
                           f"'{slot['slot_name']}'")
        if not _tpl_compatible(link, tpl, size_obj):
            raise ObsError(f"Section template '{key}' is not compatible with this hull")
        try:
            if not (int(link.invoke(FN_SECTION_FITS_ON_SLOT, tpl, slot["ptr"])) & 0xFF):
                raise ObsError(f"Section template '{key}' does not fit hull slot "
                               f"'{slot['slot_name']}'")
        except ObsError:
            raise
        try:
            if not (int(link.invoke(FN_SECTION_COMPATIBLE_WITH_SIZE, tpl, size_obj)) & 0xFF):
                raise ObsError(f"Section template '{key}' is not compatible with this hull")
        except ObsError:
            raise
        avail = _tpl_prereqs_ok(link, tpl, country)
        if avail is False:
            raise ObsError(f"Section template '{key}' prerequisites are not met by this country")
        resolved.append((slot, tpl, key))
    return resolved


def _game_new(link, n):
    try:
        p = int(link.invoke(FN_OPERATOR_NEW, n))
        if 0x10000 < p < 0x7FFFFFFFFFFF:
            return p
    except ObsError:
        pass
    return link.alloc(n)


def _build_blank_design(link, base, size_obj, resolved, country):
    design = _game_new(link, 0x208)
    if not design:
        raise ObsError("failed to allocate ship design")
    ok = False
    try:
        link.invoke(FN_DESIGN_DEFAULT_CTOR, design)
        link.invoke(FN_DESIGN_CREATE_STAGES, design, size_obj)
        link.invoke(FN_ADD_REQUIRED_COMPONENTS, country, design, 0)
        stage = _stage0(link, design)
        if not stage:
            raise ObsError("blank design has no growth stage")
        up = link.alloc(8)
        for idx, (slot, tpl, key) in enumerate(resolved):
            sec = _game_new(link, 0x60)
            if not sec:
                raise ObsError("failed to allocate design section")
            link.invoke(FN_SECTION_CTOR, sec, tpl, slot["ptr"])
            util.write_mem(link, up, int(sec).to_bytes(8, "little"))
            link.invoke(FN_SECTION_ARRAY_INSERT, stage + 0x10, idx, up)
        try:
            link.invoke(FN_STAGE_UPDATE_RES, stage)
        except ObsError:
            pass
        ok = True
        return design
    finally:
        if not ok:
            try:
                link.invoke(FN_DESIGN_DELETE, design)
            except ObsError:
                pass


def _delete_design(link, design):
    if design:
        try:
            link.invoke(FN_DESIGN_DELETE, design)
        except ObsError:
            pass


def set_auto_generate_ship_designs(link, country_id=None, enabled=False):
    """Toggle a country's design collection auto-generation flag."""
    country = _country_by_id(link, country_id)
    coll = country + 0x19C0
    util.write_mem(link, coll + 0x20, b"\x01" if enabled else b"\x00")
    return {
        "success": True,
        "country_id": util.u32(link, country + 0x20) & 0xFFFFFF,
        "auto_generate": bool(enabled),
    }


def remove_design_from_collection(link, design_id, country_id=None):
    """Synchronously remove a design from a country's collection (no command queue)."""
    country = _country_by_id(link, country_id)
    design = _design_obj(link, int(design_id))
    if not design:
        return False
    link.invoke(FN_SHIP_DESIGN_REMOVE, country + 0x19C0, design)
    return True


def design_military_power(link, design_id=None, design_ptr=None):
    """Native NCombatRules::CalcMilitaryPower(CShipDesignImplementation) for a design."""
    if design_ptr is None:
        design_ptr = _design_obj(link, int(design_id))
    if not design_ptr:
        raise ObsError(f"Design {design_id} not found")
    raw = util.u32(link, design_ptr + 0x10)
    impl = link.alloc(0x580)
    link.invoke(FN_DESIGN_IMPL_CTOR, impl, raw, 0)
    out = link.alloc(8)
    link.invoke(FN_DESIGN_MIL_POWER, out, impl)
    return util.i64(link, out) / 100000.0


def create_ship_design(link, ship_size, name, slots=None, core_components=None,
                       sections=None, country_id=None, core_ptrs=None):
    base = util.base_addr(link)
    if not ship_size:
        raise ObsError("ship_size is required (a designable hull, e.g. corvette)")
    country = _country_by_id(link, country_id)
    own = [_design_obj(link, d) for d in _country_design_ids(link, country)]
    own = [d for d in own if d]
    if not name:
        raise ObsError("name is required (a new, unique design name)")
    for d in own:
        if link._string(d + 0x50) == name:
            raise ObsError(f"You already have a design named '{name}' (saving would replace it; "
                           "use stellaris_update_ship_design)")
    if sections is not None:
        size_obj = _ship_size_obj(link, base, ship_size)
        if not (util.u64(link, size_obj + SHIP_SIZE_DESIGNABLE) & 2):
            raise ObsError(f"Hull '{ship_size}' is not designable")
        hull_slots = _hull_slots(link, size_obj)
        resolved = _resolve_sections(link, base, size_obj, hull_slots, sections, country)
        design = _build_blank_design(link, base, size_obj, resolved, country)
        try:
            changes = _post_design(link, base, design, name, slots or [],
                                   core_components or [], True, country=country,
                                   core_ptrs=core_ptrs)
        finally:
            _delete_design(link, design)
        return {
            "success": True,
            "ship_size": ship_size,
            "name": name,
            "template": "blank",
            "sections": [{"slot_name": s["slot_name"], "slot_id": s["slot_id"],
                          "template_key": key} for s, _tpl, key in resolved],
            "message": (f"Blank-template design posted ({changes} component change(s)); it "
                        "appears in stellaris_get_ship_designs with its id on the next call"),
        }
    proto = 0
    for d in own:
        stage = _stage0(link, d)
        sz = _size_of(link, stage)
        if not sz:
            continue
        if link._string(sz + 0x20) == ship_size and (util.u64(link, sz + 0xC8) & 2):
            proto = d
            break
    if not proto:
        raise ObsError(f"You have no design of hull '{ship_size}' to start from (the empire "
                       "cannot build it yet, or it is not designable). Pass sections (see "
                       "stellaris_get_ship_section_options) to create a blank template without "
                       "an existing design prototype.")
    changes = _post_design(link, base, proto, name, slots or [], core_components or [], True,
                           country=country)
    return {"success": True, "ship_size": ship_size, "name": name,
            "message": f"Design posted ({changes} component change(s)); it appears in "
                       "stellaris_get_ship_designs with its id on the next call"}


def update_ship_design(link, design_id, name=None, slots=None, core_components=None,
                       country_id=None):
    base = util.base_addr(link)
    country = _country_by_id(link, country_id)
    design = 0
    for did in _country_design_ids(link, country):
        if did == (int(design_id) & 0xFFFFFF):
            design = _design_obj(link, did)
            break
    if not design:
        raise ObsError(f"Design {design_id} is not one of your designs")
    stage = _stage0(link, design)
    sz = _size_of(link, stage)
    if not sz or not (util.u64(link, sz + 0xC8) & 2):
        raise ObsError(f"Design {design_id} is not a customizable ship design")
    current = link._string(design + 0x50)
    if name and name != current:
        raise ObsError("Renaming is not supported: the game matches the design it replaces by "
                       "name. Create a new design with stellaris_create_ship_design instead.")
    changes = _post_design(link, base, design, "", slots or [], core_components or [], False,
                           country=country)
    return {"success": True, "replaced_design_id": design_id,
            "name": util.persistent_name(link, design + 0x38),
            "message": f"Design update posted ({changes} component change(s)); the game saves it "
                       "as a new design with a new id that replaces this one and refits fleet "
                       "templates using it"}


def set_fleet_template_quota(link, fleet_id, design_id, target_quota):
    base = util.base_addr(link)
    fobj, _rf = util.ref_lookup(link, "fleet", fleet_id)
    ft = 0
    tids = []
    if fobj:
        tid = util.u32(link, fobj + 0x3D0) & 0xFFFFFF
        if tid != 0xFFFFFF:
            tids.append(tid)
    db = util.u64(link, base + util.FLEET_TEMPLATE_DB)
    if db > 0x10000:
        arr = util.u64(link, db + 0x18)
        cap = util.u32(link, db + 0x20)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cap <= 65536:
            for i in range(min(cap, 4096)):
                p = util.u64(link, arr + i * 16 + 8)
                if p < 0x10000:
                    continue
                tid = util.u32(link, p + 0x8) & 0xFFFFFF
                assoc = util.u32(link, p + 0x88) & 0xFFFFFF
                if tid == (int(fleet_id) & 0xFFFFFF) or assoc == (int(fleet_id) & 0xFFFFFF):
                    if tid not in tids:
                        tids.append(tid)
                    if assoc == (int(fleet_id) & 0xFFFFFF) and not ft:
                        ft = p
    if not ft and tids:
        ft, _rt = util.ref_lookup(link, "fleet_template", tids[0])
    if not ft:
        raise ObsError(f"Could not find fleet template for fleet ID {fleet_id}")
    designs = util.u64(link, ft + 0x28)
    cnt = util.u32(link, ft + 0x34)
    if designs < 0x10000 or not 0 < cnt <= 64:
        raise ObsError("Fleet template has no design entries")
    target = 0
    for d in range(cnt):
        e = designs + d * 0x560
        did = util.u32(link, e + 0x550) & 0xFFFFFF
        if did == (int(design_id) & 0xFFFFFF):
            target = e
            break
    if not target:
        raise ObsError(f"Design ID {design_id} not found in template")
    link._write(target + 0x558, (int(target_quota) & 0xFFFFFFFF).to_bytes(4, "little"))
    return {"success": True, "fleet_id": fleet_id, "design_id": design_id,
            "target_quota": target_quota,
            "message": f"Fleet template quota updated to {target_quota} for design {design_id}"}


def register(server, link):
    def wrap(fn, needed):
        def handler(args):
            for k in needed:
                if k not in args or args[k] is None:
                    raise ToolError(f"{k} is required")
            try:
                return fn(args)
            except ObsError as e:
                raise ToolError(str(e))
        return handler

    server.add_tool("stellaris_get_buildable_ships",
                    "Ships a starbase's shipyard can build now.",
                    {"type": "object",
                     "properties": {"starbase_id": {"type": "integer"},
                                    "system_id": {"type": "integer"},
                                    "design_id": {"type": "integer"},
                                    "species_id": {"type": "integer"}},
                     "additionalProperties": False},
                    wrap(lambda a: get_buildable_ships(link, a.get("starbase_id"),
                                                       a.get("system_id"), a.get("design_id"),
                                                       a.get("species_id")), []))

    server.add_tool("stellaris_build_ship",
                    "Queues ships of a design at a starbase's shipyard.",
                    {"type": "object",
                     "properties": {"design_id": {"type": "integer"},
                                    "starbase_id": {"type": "integer"},
                                    "system_id": {"type": "integer"},
                                    "count": {"type": "integer"},
                                    "species_id": {"type": "integer"}},
                     "required": ["design_id"], "additionalProperties": False},
                    wrap(lambda a: build_ship(link, int(a["design_id"]), a.get("starbase_id"),
                                              a.get("system_id"), a.get("count", 1),
                                              a.get("species_id")), ["design_id"]))

    def section_options(args):
        try:
            return get_ship_section_options(link, args.get("ship_size"),
                                            bool(args.get("unlocked_only", False)))
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool("stellaris_get_ship_section_options",
                    "Ship designer new-template options: with no ship_size lists designable "
                    "hulls; with ship_size lists the hull's section slots, every compatible "
                    "section template per slot (template_key, localised name, prerequisite "
                    "availability, component slots) and up to 64 section combinations.",
                    {"type": "object",
                     "properties": {"ship_size": {"type": "string"},
                                    "unlocked_only": {"type": "boolean"}},
                     "additionalProperties": False},
                    section_options)

    def design_autogen(args):
        if "enabled" not in args or not isinstance(args["enabled"], bool):
            raise ToolError("enabled (boolean) is required")
        try:
            return set_auto_generate_ship_designs(link, args.get("country_id"),
                                                  bool(args["enabled"]))
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool("stellaris_set_ship_design_autogen",
                    "Enables/disables the ship designer's auto-generation flag for a country "
                    "(default: your country). Disable it before installing custom designs so "
                    "the AI designer does not recreate auto-generated designs.",
                    {"type": "object",
                     "properties": {"enabled": {"type": "boolean"},
                                    "country_id": {"type": "integer"}},
                     "required": ["enabled"], "additionalProperties": False},
                    design_autogen)

    server.add_tool("stellaris_create_ship_design",
                    "Creates a new ship design the way the game's ship designer saves one. "
                    "With sections (list of section template keys in hull slot order, or "
                    "objects with slot_name + template_key) it builds a blank template from "
                    "the hull with those sections (no existing design prototype needed); "
                    "without sections it clones an existing own design of the hull.",
                    {"type": "object",
                     "properties": {"ship_size": {"type": "string"},
                                    "name": {"type": "string"},
                                    "slots": {"type": "array", "items": {"type": "object"}},
                                    "core_components": {"type": "array",
                                                        "items": {"type": "string"}},
                                    "sections": {"oneOf": [
                                        {"type": "array", "items": {"oneOf": [
                                            {"type": "string"},
                                            {"type": "object"}]}},
                                        {"type": "object"}]},
                                    "country_id": {"type": "integer"}},
                     "required": ["ship_size", "name"], "additionalProperties": False},
                    wrap(lambda a: create_ship_design(link, a["ship_size"], a["name"],
                                                      a.get("slots"), a.get("core_components"),
                                                      a.get("sections"), a.get("country_id")),
                         ["ship_size", "name"]))

    server.add_tool("stellaris_update_ship_design",
                    "Changes components of one of your ship designs the way the ship designer "
                    "re-saves it.",
                    {"type": "object",
                     "properties": {"design_id": {"type": "integer"},
                                    "name": {"type": "string"},
                                    "slots": {"type": "array", "items": {"type": "object"}},
                                    "core_components": {"type": "array",
                                                        "items": {"type": "string"}},
                                    "country_id": {"type": "integer"}},
                     "required": ["design_id"], "additionalProperties": False},
                    wrap(lambda a: update_ship_design(link, int(a["design_id"]), a.get("name"),
                                                      a.get("slots"), a.get("core_components"),
                                                      a.get("country_id")),
                         ["design_id"]))

    server.add_tool("stellaris_set_fleet_template_quota",
                    "Sets the target ship quota for a specific ship design in a fleet template.",
                    {"type": "object",
                     "properties": {"fleet_id": {"type": "integer"},
                                    "design_id": {"type": "integer"},
                                    "target_quota": {"type": "integer"}},
                     "required": ["fleet_id", "design_id", "target_quota"],
                     "additionalProperties": False},
                    wrap(lambda a: set_fleet_template_quota(link, int(a["fleet_id"]),
                                                            int(a["design_id"]),
                                                            int(a["target_quota"])),
                         ["fleet_id", "design_id", "target_quota"]))
