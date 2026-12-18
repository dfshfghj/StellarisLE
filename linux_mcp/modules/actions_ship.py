"""Ship design / shipyard / fleet template actions (Linux 4.5.2)."""
from __future__ import annotations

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
    arr = 0
    cnt = 0
    for aoff, coff in ((0x20, 0x2C), (0x50, 0x5C)):
        arr = util.u64(link, db + aoff)
        cnt = util.u32(link, db + coff)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cnt <= 4096:
            break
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
    _comp_index.clear()
    _comp_index[key] = out
    return out


def _component(link, base, key):
    comp = _component_index(link, base).get(key)
    if not comp:
        raise ObsError(f"Component key '{key}' not found (see stellaris_get_ship_design_catalog)")
    return comp


def _player_design_ids(link):
    country = util.country_ptr(link)
    data = util.u64(link, country + 0x19C0 + 0x10)
    count = util.u32(link, country + 0x19C0 + 0x1C)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count <= 4096:
        return []
    return [util.u32(link, data + i * 4) & 0xFFFFFF for i in range(count)]


def _design_obj(link, design_id):
    p, raw = util.ref_lookup(link, "shipdesign", design_id)
    return p


def _stage0(link, design):
    return util.u64(link, design + 0x20)


def _size_of(link, stage):
    return util.u64(link, stage + STAGE_SHIP_SIZE) if stage else 0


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


def _post_design(link, base, source, name, slots_json, cores_json, is_new, core_ptrs=None):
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
            for did in _player_design_ids(link):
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


def create_ship_design(link, ship_size, name, slots=None, core_components=None):
    base = util.base_addr(link)
    if not ship_size:
        raise ObsError("ship_size is required (a designable hull, e.g. corvette)")
    own = [_design_obj(link, d) for d in _player_design_ids(link)]
    own = [d for d in own if d]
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
                       "cannot build it yet, or it is not designable)")
    if not name:
        raise ObsError("name is required (a new, unique design name)")
    for d in own:
        if link._string(d + 0x50) == name:
            raise ObsError(f"You already have a design named '{name}' (saving would replace it; "
                           "use stellaris_update_ship_design)")
    changes = _post_design(link, base, proto, name, slots or [], core_components or [], True)
    return {"success": True, "ship_size": ship_size, "name": name,
            "message": f"Design posted ({changes} component change(s)); it appears in "
                       "stellaris_get_ship_designs with its id on the next call"}


def update_ship_design(link, design_id, name=None, slots=None, core_components=None):
    base = util.base_addr(link)
    design = 0
    for did in _player_design_ids(link):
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
    changes = _post_design(link, base, design, "", slots or [], core_components or [], False)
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

    server.add_tool("stellaris_create_ship_design",
                    "Creates a new ship design the way the game's ship designer saves one.",
                    {"type": "object",
                     "properties": {"ship_size": {"type": "string"},
                                    "name": {"type": "string"},
                                    "slots": {"type": "array", "items": {"type": "object"}},
                                    "core_components": {"type": "array",
                                                        "items": {"type": "string"}}},
                     "required": ["ship_size", "name"], "additionalProperties": False},
                    wrap(lambda a: create_ship_design(link, a["ship_size"], a["name"],
                                                      a.get("slots"), a.get("core_components")),
                         ["ship_size", "name"]))

    server.add_tool("stellaris_update_ship_design",
                    "Changes components of one of your ship designs the way the ship designer "
                    "re-saves it.",
                    {"type": "object",
                     "properties": {"design_id": {"type": "integer"},
                                    "name": {"type": "string"},
                                    "slots": {"type": "array", "items": {"type": "object"}},
                                    "core_components": {"type": "array",
                                                        "items": {"type": "string"}}},
                     "required": ["design_id"], "additionalProperties": False},
                    wrap(lambda a: update_ship_design(link, int(a["design_id"]), a.get("name"),
                                                      a.get("slots"), a.get("core_components")),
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
