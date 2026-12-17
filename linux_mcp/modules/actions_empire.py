"""Government / species / market / planetary actions (Linux 4.5.2)."""
from __future__ import annotations

import struct

from .. import actions, engine
from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import market, util

FN_TOTAL_CIVIC_POINTS = 0x2341E30
FN_CAN_CHANGE_GOV = 0x2380DA0
FN_REFORM_COST = 0x23811B0
CIVIC_DB = 0x572F130
COUNCIL = 0x18F0

FN_ACCESS_RIGHTS = 0x235EA50
FN_RIGHT_POTENTIAL = 0x1FF4DC0
FN_RIGHT_ALLOWED = 0x1FF5180
RIGHT_PRIMARY = 0x20
RIGHT_BUILT = 0xE8
RIGHT_DEFAULT = 0x1B0
RIGHT_MAP_ENTRIES = 0x278
RIGHT_MAP_MASK = 0x284
RIGHT_MAP_OVERFLOW = 0x288
RIGHT_MAP_STRIDE = 0xD8
RIGHTS_SIZE = 0xC8
RIGHT_CATEGORIES = {
    "citizenship": ("field", 0x10, 0xA4, 0x572EDF8),
    "living_standards": ("field", 0x18, 0xA8, 0x572EE08),
    "military_service": ("field", 0x20, 0xAC, 0x572EE18),
    "slavery_type": ("field", 0x28, 0xB0, 0x572EE30),
    "purge_type": ("field", 0x30, 0xB4, 0x572EE28),
    "population_controls": ("field", 0x38, 0xB8, 0x572EE20),
    "colonization_controls": ("field", 0x40, 0xBC, 0x572EE00),
    "migration_controls": ("field", 0x48, 0xC0, 0x572EE10),
    "subspecies_integration": ("field", 0x50, 0, 0x572EE38),
}
RIGHT_NAMES = {
    "citizenship": "citizenship", "living_standards": "living_standards",
    "military_service": "military_service", "slavery_type": "slavery_type",
    "purge_type": "purge_type", "population_controls": "population_controls",
    "colonization_controls": "colonization_controls",
    "migration_controls": "migration_controls",
    "subspecies_integration": "subspecies_integration",
}

FN_SPECIES_DTOR = 0x1A45320
FN_SPECIES_COPY = 0x1FC3790
FN_TRAITS_SET = 0x1FBE060
TRAIT_DB = 0x5759110
TRAIT_KEY = 0x148
PAIR_VTABLE = 0x520C510

DECISION_DB = 0x572EFB8
DECISION_KEY = 0x20
DECISION_DAYS = 0xB58

_trait_map_cache = {}


def _u32(link, a):
    return util.u32(link, a)


def _find_civic(link, base, key):
    db = util.u64(link, base + CIVIC_DB)
    if db < 0x10000:
        return 0
    arr = util.u64(link, db + 0x50)
    n = util.u32(link, db + 0x5C)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 10000:
        return 0
    for i in range(min(n, 4000)):
        p = util.u64(link, arr + i * 8)
        if p > 0x10000 and link._string(p + 0x20) == key:
            return p
    return 0


def _current_civics(link, country):
    council = util.u64(link, country + COUNCIL)
    if council < 0x10000:
        raise ObsError("council object is null (government not initialised yet)")
    data = util.u64(link, council + 0x28)
    n = util.u32(link, council + 0x30)
    civics = []
    if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 64:
        for i in range(n):
            p = util.u64(link, data + i * 8)
            if p > 0x10000:
                civics.append(p)
    return council, civics


def _reform_status(link, country):
    reason = util.make_cstring(link)
    try:
        can = bool(link.invoke(FN_CAN_CHANGE_GOV, country, reason) & 0xFF)
    except ObsError:
        can = False
    why = util.render_markup(util.read_cstring(link, reason))
    try:
        raw = link.invoke(FN_REFORM_COST, country)
        if raw >= (1 << 63):
            raw -= 1 << 64
    except ObsError:
        raw = 0
    try:
        unity = (link.resources().get("resources") or {}).get("unity", {}).get("stockpile", 0.0)
    except ObsError:
        unity = 0.0
    out = {"can_reform": can, "reform_cost_unity": round(raw / 100000.0, 2),
           "unity_stockpile": unity}
    if not can and why:
        out["reason"] = why
    return out


def _check_civics(link, country, cid, civics, post=False):
    council, _cur = _current_civics(link, country)
    authority = util.u64(link, council + 0x18)
    if authority < 0x10000:
        raise ObsError("government authority is not readable")
    data = link.alloc(max(4, len(civics) * 8))
    if civics:
        link._write(data, b"".join(int(p).to_bytes(8, "little") for p in civics))
    with engine.EngineCommand(link, "change_government") as cmd:
        cmd.set("country", cid)
        cmd.set("government", authority)
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 0x30, data.to_bytes(8, "little"))
        link._write(ptr + 0x38, len(civics).to_bytes(4, "little"))
        link._write(ptr + 0x3C, len(civics).to_bytes(4, "little"))
        ok, why = cmd.valid_reason()
        if ok and post:
            cmd.post()
        return ok, util.render_markup(why)


def change_civics(link, add, remove):
    base = util.base_addr(link)
    country = util.country_ptr(link)
    cid = util.country_id(link)
    add = [str(x) for x in (add or [])]
    remove = [str(x) for x in (remove or [])]
    if not add and not remove:
        raise ObsError("Nothing to change: give add and/or remove")
    _council, current = _current_civics(link, country)
    civics = list(current)
    for key in remove:
        c = _find_civic(link, base, key)
        if not c:
            raise ObsError(f"Civic '{key}' not found")
        if c not in civics:
            raise ObsError(f"Civic '{key}' is not adopted")
        civics.remove(c)
    for key in add:
        c = _find_civic(link, base, key)
        if not c:
            raise ObsError(f"Civic '{key}' not found")
        if c in civics:
            raise ObsError(f"Civic '{key}' is already adopted")
        civics.append(c)
    cost = sum(_u32(link, c + 0x48) for c in civics)
    try:
        pts = link.invoke(FN_TOTAL_CIVIC_POINTS, country) & 0xFFFFFFFF
        if pts >= 0x80000000:
            pts -= 0x100000000
    except ObsError:
        pts = 0
    if cost > pts:
        raise ObsError(f"Not enough civic points: the civics cost {cost}, the empire has {pts}")
    ok, why = _check_civics(link, country, cid, civics, post=True)
    if not ok:
        err = {"success": False,
               "error": "Government change rejected" + (": " + why if why else ""),
               "reform": _reform_status(link, country)}
        return err
    return {"success": True, "message": "Government reform posted",
            "civic_count": len(civics)}


def _right_lookup_config(link, module, country, raw_id, sp, depth=0):
    founder_raw = util.u32(link, country + 0x153C)
    if raw_id == founder_raw:
        return module + RIGHT_PRIMARY
    built_raw = util.u32(link, country + 0x1558)
    if raw_id == built_raw:
        return module + RIGHT_BUILT
    entries = util.u64(link, module + RIGHT_MAP_ENTRIES)
    mask = util.u32(link, module + RIGHT_MAP_MASK)
    overflow = util.u8(link, module + RIGHT_MAP_OVERFLOW)
    if 0x10000 < entries < 0x7FFFFFFFFFFF and mask < 0x10000 and overflow < 256:
        for i in range(min(mask + overflow + 1, 100000)):
            e = entries + i * RIGHT_MAP_STRIDE
            try:
                probe = util.u8(link, e + 4)
            except ObsError:
                break
            if probe in (0, 0xFF):
                continue
            if util.u32(link, e + 8) == raw_id:
                return e + 0x10
    base_ref = util.u32(link, sp + 0x38)
    if base_ref != 0xFFFFFFFF and (base_ref & 0xFFFFFF) != (raw_id & 0xFFFFFF) and depth < 8:
        bsp, braw = util.ref_lookup(link, "species", base_ref)
        if bsp:
            return _right_lookup_config(link, module, country, braw, bsp, depth + 1)
    return module + RIGHT_DEFAULT


def _right_type_by_key(link, base, category, key):
    rva = RIGHT_CATEGORIES[category][3]
    db = util.u64(link, base + rva)
    if db < 0x10000:
        return 0
    arr = util.u64(link, db + 0x50)
    n = util.u32(link, db + 0x5C)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 256:
        return 0
    for i in range(n):
        p = util.u64(link, arr + i * 8)
        if p > 0x10000 and link._string(p + 0x20) == key:
            return p
    return 0


def set_species_rights(link, species_id, category, right_value):
    base = util.base_addr(link)
    country = util.country_ptr(link)
    cid = util.country_id(link)
    if category not in RIGHT_CATEGORIES:
        raise ObsError("Invalid rights category: '" + str(category) + "'. Valid categories: " +
                       ", ".join(RIGHT_CATEGORIES.keys()))
    sp, raw_id = util.species_raw(link, species_id)
    try:
        module = link.invoke(FN_ACCESS_RIGHTS, country)
    except ObsError:
        module = 0
    if not module:
        raise ObsError("Species rights manager not found on country")
    new_type = _right_type_by_key(link, base, category, right_value)
    if not new_type:
        raise ObsError(f"Right value '{right_value}' not found in category '{category}' catalog")
    cur = _right_lookup_config(link, module, country, raw_id, sp)
    _tag, field, changed, _db = RIGHT_CATEGORIES[category]
    if changed:
        next_change = util.u32(link, cur + changed)
        cur_hour = util.gs_hours(link)
        if next_change > 0 and cur_hour > 0 and cur_hour < next_change:
            rem_days = (next_change - cur_hour) // 24
            raise ObsError(f"Rights category '{category}' is on cooldown for {rem_days} more days")
    right_base = new_type + 0x40
    try:
        ok = link.invoke(FN_RIGHT_POTENTIAL, right_base, country, sp) & 0xFF
    except ObsError:
        ok = 0
    if not ok:
        raise ObsError(f"Right '{right_value}' is not available for this species in this empire")
    reason = util.make_cstring(link)
    try:
        allowed = link.invoke(FN_RIGHT_ALLOWED, right_base, country, sp, reason) & 0xFF
    except ObsError:
        allowed = 0
    why = util.render_markup(util.read_cstring(link, reason))
    if not allowed:
        raise ObsError(f"Right '{right_value}' is not allowed" + (": " + why if why else ""))
    buf = bytearray(link.read_bytes(cur, RIGHTS_SIZE))
    if len(buf) != RIGHTS_SIZE:
        raise ObsError("Failed to copy current rights buffer")
    buf[field:field + 8] = int(new_type).to_bytes(8, "little")
    with engine.EngineCommand(link, "set_species_right_command") as cmd:
        cmd.set("country", cid)
        cmd.set("species", raw_id)
        ptr = link.cmd_ptr(cmd.handle)
        util.write_mem(link, ptr + 0x28, bytes(buf))
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "Rights change rejected")
        cmd.post()
    return {"success": True, "species_id": species_id, "category": category,
            "right_value": right_value,
            "message": "Species right modification command dispatched successfully"}


def _trait_map(link, base):
    db = util.u64(link, base + TRAIT_DB)
    key = (base, db)
    if key in _trait_map_cache:
        return _trait_map_cache[key]
    out = {}
    if db > 0x10000:
        arr = util.u64(link, db + 0x10)
        n = util.u32(link, db + 0x1C)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < n < 4000:
            for i in range(n):
                p = util.u64(link, arr + i * 8)
                if p < 0x10000:
                    continue
                k = link._string(p + TRAIT_KEY)
                if k:
                    out[k] = p
    _trait_map_cache.clear()
    _trait_map_cache[key] = out
    return out


def _species_trait_ptrs(link, sp):
    out = []
    set_addr = sp + 0x1B0
    data = util.u64(link, set_addr + 0x10)
    n = util.u32(link, set_addr + 0x1C)
    if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 64:
        for i in range(n):
            t = util.u64(link, data + i * 8)
            if t > 0x10000:
                out.append(t)
    return out


def _build_traits(link, base, source_sp, trait_keys):
    tmap = _trait_map(link, base)
    out = []
    if not any("_preference" in str(k) for k in (trait_keys or [])):
        for t in _species_trait_ptrs(link, source_sp):
            k = link._string(t + TRAIT_KEY)
            if "_preference" in k:
                out.append(tmap.get(k, t))
                break
    for k in (trait_keys or []):
        t = tmap.get(k)
        if not t:
            raise ObsError(f"Unknown trait key: {k}")
        if t not in out:
            out.append(t)
    return out


def _set_species_names(link, embedded, name):
    for off in (0x48, 0xA0, 0xF8):
        pname = embedded + off
        util.assign_cstring(link, pname + 0x8, name)
        link._write(pname + 0x38, b"\x01")


def _fill_template_species(link, base, pointer, source_sp, base_raw, name, trait_keys):
    trait_ptrs = _build_traits(link, base, source_sp, trait_keys)
    try:
        link.invoke(FN_SPECIES_DTOR, pointer)
    except ObsError:
        raise ObsError("CSpecies destructor raised an exception")
    try:
        link.invoke(FN_SPECIES_COPY, pointer, source_sp)
    except ObsError:
        raise ObsError("CSpecies copy constructor raised an exception")
    link._write(pointer + 0x38, int(base_raw).to_bytes(4, "little"))
    if name:
        _set_species_names(link, pointer, name)
    if trait_ptrs:
        data = link.alloc(max(4, len(trait_ptrs) * 8))
        util.write_mem(link, data, b"".join(int(t).to_bytes(8, "little") for t in trait_ptrs))
        arr = link.alloc(0x18)
        link._write(arr, b"\0" * 0x18)
        link._write(arr + 8, data.to_bytes(8, "little"))
        link._write(arr + 0x10, len(trait_ptrs).to_bytes(4, "little"))
        link._write(arr + 0x14, len(trait_ptrs).to_bytes(4, "little"))
        try:
            link.invoke(FN_TRAITS_SET, pointer + 0x1B0, arr)
        except ObsError:
            raise ObsError("Failed to set traits on the species template")


def create_species_template(link, base_species_id, name, traits):
    base = util.base_addr(link)
    cid = util.country_id(link)
    base_sp, raw_id = util.species_raw(link, base_species_id)
    with engine.EngineCommand(link, "create_species_mod_template_command") as cmd:
        cmd.set("country", cid)
        cmd.set("species", raw_id)
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 0x560, b"\x00")
        _fill_template_species(link, base, ptr + 0x28, base_sp, raw_id, name or "", traits or [])
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "Species template creation rejected")
        cmd.post()
    eff = name or link._string(base_sp + 0x60) or "(inherited)"
    return {"success": True, "base_species_id": base_species_id, "name": eff,
            "inherited_name": not bool(name), "traits_count": len(traits or []),
            "message": "Species modification template created successfully"}


def modify_species_template(link, template_species_id, name, traits):
    base = util.base_addr(link)
    cid = util.country_id(link)
    sp, raw_id = util.species_raw(link, template_species_id)
    base_raw = util.u32(link, sp + 0x38)
    with engine.EngineCommand(link, "update_species_mod_template_command") as cmd:
        cmd.set("country", cid)
        cmd.set("species", raw_id)
        ptr = link.cmd_ptr(cmd.handle)
        _fill_template_species(link, base, ptr + 0x28, sp, base_raw, name or "", traits or [])
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "Species template modification rejected")
        cmd.post()
    eff = name or link._string(sp + 0x60) or "(unchanged)"
    return {"success": True, "template_species_id": template_species_id, "name": eff,
            "traits_count": len(traits or []),
            "message": "Species template modified; the engine replaces the template with a new "
                       "species id (re-read get_species)"}


def delete_species_template(link, species_id):
    cid = util.country_id(link)
    sp, raw_id = util.species_raw(link, species_id)
    with engine.EngineCommand(link, "delete_species_mod_template_command") as cmd:
        cmd.set("country", cid)
        cmd.set("species", raw_id)
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or
                           "Template cannot be deleted (not owned, or living pops of it exist)")
        cmd.post()
    return {"success": True, "species_id": species_id,
            "message": "Species template deleted successfully"}


def apply_species_template(link, template_species_id, colony_ids=None):
    base = util.base_addr(link)
    country = util.country_ptr(link)
    cid = util.country_id(link)
    sp, raw_id = util.species_raw(link, template_species_id)
    base_raw = util.u32(link, sp + 0x38)
    if base_raw == 0xFFFFFFFF or (base_raw & 0xFFFFFF) == (raw_id & 0xFFFFFF):
        base_raw = raw_id
    targets = []
    if colony_ids:
        targets = [int(c) for c in colony_ids]
    else:
        data = util.u64(link, country + 0x2690)
        cnt = util.u32(link, country + 0x2690 + 0xC)
        if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < cnt < 1000:
            buf = link.read_bytes(data, cnt * 4)
            for i in range(cnt):
                v = int.from_bytes(buf[i * 4:i * 4 + 4], "little")
                if v != 0xFFFFFFFF:
                    targets.append(v)
    if not targets:
        raise ObsError("No colonies found to apply template to")
    pairs = link.alloc(len(targets) * 0x10)
    blob = bytearray()
    for t in targets:
        blob += int(base + PAIR_VTABLE).to_bytes(8, "little")
        blob += int(base_raw & 0xFFFFFFFF).to_bytes(4, "little")
        blob += (int(t) & 0xFFFFFFFF).to_bytes(4, "little")
    util.write_mem(link, pairs, bytes(blob))
    with engine.EngineCommand(link, "create_species_mod_special_project") as cmd:
        cmd.set("country", cid)
        cmd.set("template_", raw_id)
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 0x30, pairs.to_bytes(8, "little"))
        link._write(ptr + 0x38, len(targets).to_bytes(4, "little"))
        link._write(ptr + 0x3C, len(targets).to_bytes(4, "little"))
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "Species modification project rejected")
        cmd.post()
    return {"success": True, "template_species_id": template_species_id,
            "base_species_id": base_raw, "colonies_affected": len(targets),
            "message": "Species modification special project initiated successfully"}


def set_monthly_trade(link, resource="", action="buy", amount=0, price_limit=0.0,
                      cancel=False, order_id=-1):
    if cancel:
        if order_id is None or int(order_id) < 0:
            raise ObsError("cancel requires order_id (the monthly trade order to remove)")
        m = market._market(link)
        data = util.u64(link, m + market.CM_MONTHLY)
        count = util.u32(link, m + market.CM_MONTHLY + 0xC)
        if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count <= 4096:
            raise ObsError(f"No monthly trade order with id {order_id}")
        found = None
        country_id = util.country_id(link)
        for i in range(count):
            item = data + i * market.ITEM_SIZE
            trade = item + market.M_TRADE_DATA
            if util.u32(link, trade + market.T_COUNTRY) != country_id:
                continue
            if util.u32(link, item + market.M_ID) == int(order_id):
                found = (util.u64(link, trade + market.T_RESOURCE),
                         util.u32(link, trade + market.T_TYPE),
                         util.u32(link, trade + market.T_COUNTRY),
                         util.i32(link, item + market.M_AMOUNT),
                         util.i32(link, item + market.M_PRICE),
                         util.i32(link, item + market.M_ID))
                break
        if not found:
            raise ObsError(f"No monthly trade order with id {order_id}")
        res_ptr, ttype, ctry, amt, price, oid = found
        name = "remove_monthly_trade_command"
    else:
        if not resource:
            raise ObsError("Resource key is required when creating an order")
        if not amount or float(amount) <= 0:
            raise ObsError("amount must be positive when creating an order")
        res_ptr, _ = actions._resource_ptr(link, resource)
        if not res_ptr:
            raise ObsError(f"Resource '{resource}' not found in tradable database")
        act = (action or "buy").lower()
        if act not in ("buy", "sell"):
            raise ObsError("action must be buy or sell")
        ttype = 0 if act == "buy" else 1
        ctry = util.country_id(link)
        amt = int(round(float(amount)))
        price = int(round(float(price_limit or 0)))
        oid = -1
        name = "add_monthly_trade_command"
    with engine.EngineCommand(link, name) as cmd:
        ptr = link.cmd_ptr(cmd.handle)
        link._write(ptr + 0x30, int(res_ptr).to_bytes(8, "little"))
        link._write(ptr + 0x38, int(ttype).to_bytes(4, "little"))
        link._write(ptr + 0x3C, int(ctry).to_bytes(4, "little"))
        link._write(ptr + 0x40, int(amt).to_bytes(4, "little", signed=True))
        link._write(ptr + 0x44, int(price).to_bytes(4, "little", signed=True))
        link._write(ptr + 0x48, int(oid).to_bytes(4, "little", signed=True))
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or "The engine refused the monthly trade order")
        cmd.post()
    if cancel:
        return {"success": True, "message": f"Successfully removed monthly trade order {order_id}"}
    return {"success": True,
            "message": f"Successfully created monthly {act} order of {amt} {resource}"}


def _decision_db(link, base):
    db = util.u64(link, base + DECISION_DB)
    if db < 0x10000:
        return 0, 0
    arr = util.u64(link, db + 0x50)
    n = util.u32(link, db + 0x5C)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 4096:
        return 0, 0
    return arr, n


def get_planetary_decisions(link, planet_id):
    base = util.base_addr(link)
    p = actions._planet_ptr(link, planet_id)
    cid = util.u32(link, p + 0xE0) & 0xFFFFFF
    planet_name = util.persistent_name(link, p + 0xF0)
    arr, n = _decision_db(link, base)
    decisions = []
    country_id = util.country_id(link)
    if arr:
        for i in range(n):
            dec = util.u64(link, arr + i * 8)
            if dec < 0x10000:
                continue
            key = link._string(dec + DECISION_KEY)
            if not key:
                continue
            raw_days = util.i32(link, dec + DECISION_DAYS)
            days = raw_days if raw_days > 0 else 0
            try:
                with engine.EngineCommand(link, "enact_decision_planet_command") as cmd:
                    cmd.set("decision", dec)
                    cmd.set("carrier", int(planet_id))
                    cmd.set("country", country_id)
                    can = cmd.valid()
            except ObsError:
                can = False
            decisions.append({"key": key, "name": util.loc().get(key), "days": days,
                              "can_enact": can})
    return {"planet_id": planet_id, "colony_id": cid if cid != 0xFFFFFF else None,
            "planet_name": planet_name, "decisions_count": len(decisions),
            "decisions": decisions}


_DECISION_ALIASES = {
    "luxuries": "decision_planet_luxuries_boost",
    "consumer_goods": "decision_planet_luxuries_boost",
    "发放奢侈品": "decision_planet_luxuries_boost",
    "奢侈品": "decision_planet_luxuries_boost",
    "food": "decision_planet_food_boost",
    "food_boost": "decision_planet_food_boost",
    "发放食物补贴": "decision_planet_food_boost",
    "食物补贴": "decision_planet_food_boost",
    "population_control": "decision_enact_population_control",
    "鼓励生育": "decision_enact_population_control",
    "控制人口": "decision_enact_population_control",
    "martial_law": "decision_declare_martial_law",
    "戒严令": "decision_declare_martial_law",
    "mastery_of_nature": "decision_mastery_of_nature",
    "掌握自然": "decision_mastery_of_nature",
    "consecrate_world": "decision_consecrated_worlds",
    "祝圣世界": "decision_consecrated_worlds",
}


def enact_planetary_decision(link, planet_id, decision_key):
    base = util.base_addr(link)
    p = actions._planet_ptr(link, planet_id)
    cid = util.u32(link, p + 0xE0) & 0xFFFFFF
    country_id = util.country_id(link)
    arr, n = _decision_db(link, base)
    if not arr:
        raise ObsError("Decisions database not found or empty")
    norm = _DECISION_ALIASES.get(decision_key, decision_key)
    target = 0
    matched = ""
    for i in range(n):
        dec = util.u64(link, arr + i * 8)
        if dec < 0x10000:
            continue
        k = link._string(dec + DECISION_KEY)
        if k == norm or k == decision_key:
            target = dec
            matched = k
            break
    if not target:
        raise ObsError("Decision not found in database: " + decision_key)
    with engine.EngineCommand(link, "enact_decision_planet_command") as cmd:
        cmd.set("decision", target)
        cmd.set("carrier", int(planet_id))
        cmd.set("country", country_id)
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or
                           "Decision cannot be enacted (conditions not met, already active, "
                           "or insufficient resources)")
        cmd.post()
    return {"success": True, "is_valid": True, "planet_id": planet_id,
            "colony_id": cid if cid != 0xFFFFFF else None, "decision_key": matched,
            "decision_name": util.loc().get(matched), "country_id": country_id}


def set_planet_army_settings(link, planet_id, deploy_in_orbit=None, include_in_builder=None):
    p = actions._planet_ptr(link, planet_id)
    cid = util.u32(link, p + 0xE0) & 0xFFFFFF
    colony = actions._colony_obj(link, cid) if cid != 0xFFFFFF else 0
    if not colony:
        raise ObsError("Planet has no active colony")
    country_id = util.country_id(link)
    cur_deploy = bool(util.u8(link, p + 0xCB4) & 0x40)
    cur_builder = bool(util.u8(link, colony + 0x1060) & 0x08)
    if deploy_in_orbit is not None and bool(deploy_in_orbit) != cur_deploy:
        with engine.EngineCommand(link, "toggle_deploy_in_orbit_command") as cmd:
            cmd.set("country", country_id)
            cmd.set("planet", util.ref_value(link, "planet", planet_id))
            ok, why = cmd.valid_reason()
            if not ok:
                raise ObsError(util.render_markup(why) or "The game refused the army setting")
            cmd.post()
    if include_in_builder is not None and bool(include_in_builder) != cur_builder:
        with engine.EngineCommand(link, "toggle_include_in_army_builder_command") as cmd:
            cmd.set("country", country_id)
            cmd.set("colony", util.ref_value(link, "colony", cid))
            ok, why = cmd.valid_reason()
            if not ok:
                raise ObsError(util.render_markup(why) or "The game refused the army setting")
            cmd.post()
    return {"success": True, "planet_id": planet_id, "colony_id": cid,
            "deploy_in_orbit": bool(deploy_in_orbit) if deploy_in_orbit is not None else cur_deploy,
            "include_in_builder": bool(include_in_builder) if include_in_builder is not None else cur_builder,
            "message": "Planet army settings updated successfully"}


def cancel_construction(link, item_id):
    with engine.EngineCommand(link, "remove_buildable_from_queue_command") as cmd:
        cmd.set("country", util.country_id(link))
        cmd.set("item", int(item_id))
        ok, why = cmd.valid_reason()
        if not ok:
            raise ObsError(util.render_markup(why) or
                           f"The game refused to cancel item {item_id}")
        cmd.post()
    return {"success": True, "item_id": item_id,
            "message": "Construction item removed from its queue"}


def register(server, link):
    def wrap(fn, needed=()):
        def handler(args):
            for k in needed:
                if k not in args or args[k] is None:
                    raise ToolError(f"{k} is required")
            try:
                res = fn(args)
                if isinstance(res, dict) and res.get("success") is False:
                    raise ToolError(res.get("error") or "action failed")
                return res
            except ObsError as e:
                raise ToolError(str(e))
        return handler

    server.add_tool("stellaris_change_civics",
                    "Reforms the government's civics via native CChangeGovernmentCommand.",
                    {"type": "object",
                     "properties": {"add": {"type": "array", "items": {"type": "string"}},
                                    "remove": {"type": "array", "items": {"type": "string"}}},
                     "additionalProperties": False},
                    wrap(lambda a: change_civics(link, a.get("add"), a.get("remove"))))

    server.add_tool("stellaris_set_species_rights",
                    "Modifies a species' rights configuration via native CSetSpeciesRightCommand.",
                    {"type": "object",
                     "properties": {"species_id": {"type": "integer"},
                                    "category": {"type": "string"},
                                    "right_value": {"type": "string"}},
                     "required": ["species_id", "category", "right_value"],
                     "additionalProperties": False},
                    wrap(lambda a: set_species_rights(link, int(a["species_id"]), a["category"],
                                                      a["right_value"]),
                         ["species_id", "category", "right_value"]))

    server.add_tool("stellaris_create_species_template",
                    "Creates a new subspecies modification template with custom traits.",
                    {"type": "object",
                     "properties": {"base_species_id": {"type": "integer"},
                                    "name": {"type": "string"},
                                    "traits": {"type": "array", "items": {"type": "string"}}},
                     "required": ["base_species_id", "traits"], "additionalProperties": False},
                    wrap(lambda a: create_species_template(link, int(a["base_species_id"]),
                                                           a.get("name") or "",
                                                           a.get("traits") or []),
                         ["base_species_id"]))

    server.add_tool("stellaris_modify_species_template",
                    "Modifies an existing subspecies modification template.",
                    {"type": "object",
                     "properties": {"template_species_id": {"type": "integer"},
                                    "name": {"type": "string"},
                                    "traits": {"type": "array", "items": {"type": "string"}}},
                     "required": ["template_species_id", "traits"], "additionalProperties": False},
                    wrap(lambda a: modify_species_template(link, int(a["template_species_id"]),
                                                           a.get("name") or "",
                                                           a.get("traits") or []),
                         ["template_species_id"]))

    server.add_tool("stellaris_delete_species_template",
                    "Deletes an existing owned subspecies modification template.",
                    {"type": "object",
                     "properties": {"species_id": {"type": "integer"}},
                     "required": ["species_id"], "additionalProperties": False},
                    wrap(lambda a: delete_species_template(link, int(a["species_id"])),
                         ["species_id"]))

    server.add_tool("stellaris_apply_species_template",
                    "Applies a subspecies modification template to pops on owned colonies.",
                    {"type": "object",
                     "properties": {"template_species_id": {"type": "integer"},
                                    "colony_ids": {"type": "array",
                                                   "items": {"type": "integer"}}},
                     "required": ["template_species_id"], "additionalProperties": False},
                    wrap(lambda a: apply_species_template(link, int(a["template_species_id"]),
                                                          a.get("colony_ids") or []),
                         ["template_species_id"]))

    server.add_tool("stellaris_set_monthly_trade",
                    "Creates or cancels a recurring monthly market trade order.",
                    {"type": "object",
                     "properties": {"resource": {"type": "string"},
                                    "action": {"type": "string"},
                                    "amount": {"type": "number"},
                                    "price_limit": {"type": "number"},
                                    "cancel": {"type": "boolean"},
                                    "order_id": {"type": "integer"}},
                     "additionalProperties": False},
                    wrap(lambda a: set_monthly_trade(link, a.get("resource") or "",
                                                     a.get("action") or "buy",
                                                     a.get("amount") or 0,
                                                     a.get("price_limit") or 0.0,
                                                     bool(a.get("cancel")),
                                                     a.get("order_id", -1))))

    server.add_tool("stellaris_get_planetary_decisions",
                    "Queries planetary decisions for a given planet or colony.",
                    {"type": "object",
                     "properties": {"planet_id": {"type": "integer"}},
                     "required": ["planet_id"], "additionalProperties": False},
                    wrap(lambda a: get_planetary_decisions(link, int(a["planet_id"])),
                         ["planet_id"]))

    server.add_tool("stellaris_enact_planetary_decision",
                    "Enacts a planetary decision on a colony using native CEnactDecisionCommand.",
                    {"type": "object",
                     "properties": {"planet_id": {"type": "integer"},
                                    "decision_key": {"type": "string"}},
                     "required": ["planet_id", "decision_key"], "additionalProperties": False},
                    wrap(lambda a: enact_planetary_decision(link, int(a["planet_id"]),
                                                            a["decision_key"]),
                         ["planet_id", "decision_key"]))

    server.add_tool("stellaris_set_planet_army_settings",
                    "Controls planet army status settings in Stellaris 4.5.0 Cygnus.",
                    {"type": "object",
                     "properties": {"planet_id": {"type": "integer"},
                                    "deploy_in_orbit": {"type": "boolean"},
                                    "include_in_builder": {"type": "boolean"}},
                     "required": ["planet_id"], "additionalProperties": False},
                    wrap(lambda a: set_planet_army_settings(link, int(a["planet_id"]),
                                                            a.get("deploy_in_orbit"),
                                                            a.get("include_in_builder")),
                         ["planet_id"]))

    server.add_tool("stellaris_cancel_construction",
                    "Removes one item from a construction queue.",
                    {"type": "object",
                     "properties": {"item_id": {"type": "integer"}},
                     "required": ["item_id"], "additionalProperties": False},
                    wrap(lambda a: cancel_construction(link, int(a["item_id"])),
                         ["item_id"]))
