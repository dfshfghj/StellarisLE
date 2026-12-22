// Starbase and construction-queue actions (4.5.2).
#include "actions/domain_helpers.hpp"

namespace le {

ActionResult build_colony_ship_action(uintptr_t base, const std::vector<Param>& ps);

namespace {

// ---------------------------------------------------------------------------
// Starbase components / construction

std::vector<uint8_t> starbase_buildable_blob(uintptr_t base, uint32_t vptr_rva, uintptr_t type_ptr,
                                             uint32_t starbase_raw, int32_t slot_index) {
    std::vector<uint8_t> blob(0x18, 0);
    uint64_t vptr = (uint64_t)(base + vptr_rva);
    uint64_t typ = (uint64_t)type_ptr;
    uint32_t sb = starbase_raw;
    int32_t slot = slot_index;
    memcpy(blob.data() + 0, &vptr, 8);
    memcpy(blob.data() + 8, &typ, 8);
    memcpy(blob.data() + 16, &sb, 4);
    memcpy(blob.data() + 20, &slot, 4);
    return blob;
}

ActionResult action_set_starbase_component(uintptr_t base, const std::vector<Param>& ps, bool module) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sb_id = 0;
    int64_t slot = -1;
    std::string key;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sb_id) || !param_str(ps, 2, key) || !param_i64(ps, 3, slot))
        return err_res(1, module ? "expected (country_id, starbase_id, component_id, slot_index)"
                                 : "expected (country_id, starbase_id, component_id, slot_index)");
    uintptr_t sb = 0;
    if (!ref_lookup(base, "starbase", sb_id, &sb, nullptr) || !sb)
        return err_res(2, "starbase not found");
    uintptr_t typ = db_by_key(base, module ? DB_STARBASE_MODULE : DB_STARBASE_BUILDING, key);
    if (!typ) return err_res(2, module ? "unknown starbase module '" + key + "'"
                                       : "unknown starbase building '" + key + "'");
    uint32_t sb_raw = ref_value(base, "starbase", sb_id);
    uintptr_t q = 0;
    if (!eng_invoke(RVA_STARBASE_MAIN_QUEUE, sb, 0, 0, 0, &q) || q == 0xFFFFFFFFU || q == 0)
        return err_res(3, "starbase has no main construction queue");
    uintptr_t b = alloc_buildable(base, starbase_buildable_blob(
        base, module ? VT_STARBASE_MODULE : VT_STARBASE_BUILDING, typ, sb_raw, (int32_t)slot));
    if (!b) return err_res(5, "could not allocate starbase buildable");
    std::string reason;
    if (!queue_buildable(base, (raw & 0xFFFFFFU), b, (uint32_t)q, true, reason))
        return err_res(3, reason.empty() ? "engine refused starbase component" : reason);
    g_state_rev.fetch_add(1);
    return ok_res(module ? "Starbase module queued" : "Starbase building queued");
}

ActionResult action_set_starbase_module(uintptr_t base, const std::vector<Param>& ps) {
    return action_set_starbase_component(base, ps, true);
}
ActionResult action_set_starbase_building(uintptr_t base, const std::vector<Param>& ps) {
    return action_set_starbase_component(base, ps, false);
}

ActionResult action_upgrade_starbase(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sb_id = 0;
    std::string level_key;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sb_id) || !param_str(ps, 2, level_key))
        return err_res(1, "expected (country_id, starbase_id, target_level)");
    uintptr_t sb = 0;
    if (!ref_lookup(base, "starbase", sb_id, &sb, nullptr) || !sb)
        return err_res(2, "starbase not found");
    uintptr_t lvl = db_by_key(base, DB_STARBASE_LEVEL, level_key);
    if (!lvl) return err_res(2, "unknown starbase level '" + level_key + "'");
    uint32_t sb_raw = ref_value(base, "starbase", sb_id);
    uintptr_t q = 0;
    if (!eng_invoke(RVA_STARBASE_MAIN_QUEUE, sb, 0, 0, 0, &q) || q == 0xFFFFFFFFU || q == 0)
        return err_res(3, "starbase has no main construction queue");
    uintptr_t b = alloc_buildable(base, starbase_buildable_blob(base, VT_STARBASE_UPGRADE, lvl, sb_raw, -1));
    if (!b) return err_res(5, "could not allocate starbase upgrade buildable");
    std::string reason;
    if (!queue_buildable(base, (raw & 0xFFFFFFU), b, (uint32_t)q, true, reason))
        return err_res(3, reason.empty() ? "engine refused starbase upgrade" : reason);
    g_state_rev.fetch_add(1);
    return ok_res("Starbase upgrade queued");
}

ActionResult action_dismantle_starbase(uintptr_t base, const std::vector<Param>& ps, const char* cmd_name,
                                      const char* okmsg) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sb_id = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sb_id))
        return err_res(1, "expected (country_id, starbase_id)");
    Cmd cmd(cmd_name);
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "starbase", base, "starbase", sb_id) &&
                 cmd.set_num("actor", (int64_t)(raw & 0xFFFFFFU));
    return finish_cmd(cmd, setok, okmsg, "The game refused starbase command");
}

ActionResult action_dismantle_starbase_command(uintptr_t base, const std::vector<Param>& ps) {
    return action_dismantle_starbase(base, ps, "dismantle_starbase_command", "Starbase dismantled");
}
ActionResult action_downgrade_starbase_command(uintptr_t base, const std::vector<Param>& ps) {
    return action_dismantle_starbase(base, ps, "downgrade_starbase_command", "Starbase downgraded");
}

ActionResult action_dismantle_starbase_component(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sb_id = 0, ctype = 0;
    int64_t slot = -1;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sb_id) || !param_u32(ps, 2, ctype) || !param_i64(ps, 3, slot))
        return err_res(1, "expected (country_id, starbase_id, type, slot)");
    Cmd cmd("dismantle_starbase_component_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "starbase", base, "starbase", sb_id) &&
                 cmd.set_num("type", ctype) && cmd.set_num("slot", slot);
    return finish_cmd(cmd, setok, "Starbase component dismantled", "The game refused dismantling component");
}

ActionResult action_defensive_platforms_upgrade(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sb_id = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sb_id))
        return err_res(1, "expected (country_id, starbase_id)");
    Cmd cmd("defensive_platforms_upgrade_design");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "starbase", base, "starbase", sb_id);
    return finish_cmd(cmd, setok, "Defense platforms upgrade design updated",
                      "The game refused defense platform upgrade");
}

ActionResult action_reorder_construction(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t item_id = 0;
    std::string priority;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, item_id) || !param_str(ps, 2, priority))
        return err_res(1, "expected (country_id, queue_item_id, priority)");
    std::string pr = lower_ascii(priority);
    const char* cname = nullptr;
    if (pr == "raise_once" || pr == "up") cname = "increase_once_buildable_priority_command";
    else if (pr == "raise_max") cname = "increase_max_buildable_priority_command";
    else if (pr == "lower_once" || pr == "down") cname = "decrease_once_buildable_priority_command";
    else if (pr == "lower_max") cname = "decrease_max_buildable_priority_command";
    else return err_res(1, "priority must be raise_once/raise_max/lower_once/lower_max");
    Cmd cmd(cname);
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint32_t c = raw & 0xFFFFFFU;
    bool setok = cmd.raw_write(28, &c, 4) && cmd.raw_write(32, &item_id, 4);
    return finish_cmd(cmd, setok, "Construction priority updated", "The game refused reordering");
}

ActionResult action_cancel_army_recruitment(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t colony = 0, item_id = 0;
    std::string army_type;
    uint32_t species = 0;
    if (ps.size() < 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, colony) || !param_u32(ps, 2, item_id) ||
        !param_str(ps, 3, army_type) || !param_u32(ps, 4, species))
        return err_res(1, "expected (country_id, source_colony_id, item_id, army_type, species_id)");
    Cmd cmd("remove_buildable_from_queue_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("item", (int64_t)item_id);
    return finish_cmd(cmd, setok, "Army recruitment cancelled", "The game refused cancelling recruitment");
}

ActionResult action_repair_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, queue = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, fid))
        return err_res(1, "expected (country_id, fleet_id, queue)");
    param_u32_opt(ps, 2, 0, queue);
    uintptr_t order = le_bridge_alloc(0x40);
    if (!order) return err_res(5, "out of memory");
    if (!eng_invoke(RVA_REPAIR_FLEET_ORDER_CTOR, order, 0, 0, 0, nullptr))
        return err_res(5, "repair order constructor failed");
    Cmd cmd("queue_fleet_order_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint64_t op = (uint64_t)order;
    uint32_t qmode = queue ? 1 : 0;
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "fleet", base, "fleet", fid) &&
                 cmd.raw_write(28, &qmode, 4) && cmd.raw_write(40, &op, 8);
    return finish_cmd(cmd, setok, "Repair order queued", "The game refused repair order");
}

}  // namespace

void register_starbase_actions(ActionRegistry& reg) {
    auto add = [&](uint32_t id, const char* name, const char* desc,
                   std::vector<ParamSpec> params, ActionHandler h) {
        ActionDef d;
        d.id = id;
        d.name = name;
        d.description = desc;
        d.params = std::move(params);
        d.handler = std::move(h);
        d.country_param = 0;
        reg.add(std::move(d));
    };

    add(122, "cancel_army_recruitment", "Cancel a queued army recruitment item",
        {{"country_id", 0}, {"source_colony_id", 0}, {"item_id", 0}, {"army_type", 2}, {"species_id", 0}},
        action_cancel_army_recruitment);
    add(123, "set_starbase_module", "Install a starbase module at a slot",
        {{"country_id", 0}, {"starbase_id", 0}, {"component_id", 2}, {"slot_index", 1}},
        action_set_starbase_module);
    add(124, "set_starbase_building", "Install a starbase building at a slot",
        {{"country_id", 0}, {"starbase_id", 0}, {"component_id", 2}, {"slot_index", 1}},
        action_set_starbase_building);
    add(125, "repair_fleet", "Queue a repair fleet order",
        {{"country_id", 0}, {"fleet_id", 0}, {"queue", 0}}, action_repair_fleet);
    add(126, "upgrade_starbase", "Queue a starbase upgrade to a target level",
        {{"country_id", 0}, {"starbase_id", 0}, {"target_level", 2}}, action_upgrade_starbase);
    add(127, "build_colony_ship", "Queue a colony ship at a shipyard starbase",
        {{"country_id", 0}, {"shipyard_starbase_id", 0}, {"design_id", 0}, {"species_id", 0}, {"queue", 0}},
        build_colony_ship_action);
    add(193, "upgrade_defense_platforms", "Upgrade defense platform design at a starbase",
        {{"country_id", 0}, {"starbase_id", 0}}, action_defensive_platforms_upgrade);
    add(195, "reorder_construction", "Reorder a construction queue item",
        {{"country_id", 0}, {"queue_item_id", 0}, {"priority", 2}}, action_reorder_construction);
    add(196, "dismantle_starbase", "Dismantle a starbase",
        {{"country_id", 0}, {"starbase_id", 0}}, action_dismantle_starbase_command);
    add(197, "downgrade_starbase", "Downgrade a starbase",
        {{"country_id", 0}, {"starbase_id", 0}}, action_downgrade_starbase_command);
    add(198, "dismantle_starbase_component", "Dismantle a starbase component from a slot",
        {{"country_id", 0}, {"starbase_id", 0}, {"type", 0}, {"slot", 1}},
        action_dismantle_starbase_component);
}

}  // namespace le
