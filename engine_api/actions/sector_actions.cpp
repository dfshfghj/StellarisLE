// Sector, capital and colony-automation actions (4.5.2).
#include "actions/domain_helpers.hpp"

namespace le {

namespace {

// ---------------------------------------------------------------------------
// Colony automation / sectors

ActionResult action_set_colony_automation(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t colony_id = 0, enabled = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, colony_id) || !param_u32(ps, 2, enabled))
        return err_res(1, "expected (country_id, colony_id, enabled)");
    Cmd cmd("set_automated_development_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint32_t cobj = ref_value(base, "colony", colony_id);
    if (cobj == 0xFFFFFFU) return err_res(2, "colony not found");
    bool setok = cmd.set_num("colony", cobj) && set_country(cmd, raw) &&
                 cmd.set_num("automated_development", enabled ? 1 : 0);
    return finish_cmd(cmd, setok, "Colony automation updated", "The game refused colony automation");
}

ActionResult action_set_pending_colony_designation(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t ship_id = 0, automation = 0;
    std::string designation;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, ship_id) || !param_str(ps, 2, designation) ||
        !param_u32(ps, 3, automation))
        return err_res(1, "expected (country_id, ship_id, designation, automation)");
    uintptr_t des = db_by_key(base, DB_COLONY_DESIGNATION, designation);
    if (!des) return err_res(2, "unknown colony designation '" + designation + "'");
    Cmd cmd("set_pending_colony_designation_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "ship", base, "ship", ship_id) &&
                 cmd.set_num("designation", (int64_t)(uint64_t)des) &&
                 cmd.set_num("automation", automation ? 1 : 0);
    return finish_cmd(cmd, setok, "Pending colony designation updated",
                      "The game refused pending colony designation");
}

ActionResult action_create_sector(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t colony_id = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, colony_id))
        return err_res(1, "expected (country_id, colony_id)");
    Cmd cmd("create_sector_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "capital", base, "colony", colony_id);
    return finish_cmd(cmd, setok, "Sector created", "The game refused creating sector");
}

ActionResult action_sector_planet(uintptr_t base, const std::vector<Param>& ps, const char* cmd_name,
                                 const char* okmsg) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t colony_id = 0, sector_id = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, colony_id) || !param_u32(ps, 2, sector_id))
        return err_res(1, "expected (country_id, colony_id, sector_id)");
    uint32_t sys = colony_to_system(base, colony_id);
    if (sys == 0xFFFFFFU) return err_res(2, "could not resolve colony system");
    Cmd cmd(cmd_name);
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "sector", base, "sector", sector_id) &&
                 set_country(cmd, raw) && set_ref_field(cmd, "system", base, "system", sys);
    return finish_cmd(cmd, setok, okmsg, "The game refused sector membership change");
}

ActionResult action_add_planet_to_sector(uintptr_t base, const std::vector<Param>& ps) {
    return action_sector_planet(base, ps, "add_to_sector_command", "System added to sector");
}
ActionResult action_remove_planet_from_sector(uintptr_t base, const std::vector<Param>& ps) {
    return action_sector_planet(base, ps, "remove_from_sector_command", "System removed from sector");
}

ActionResult action_toggle_sector_auto_expand(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sector_id = 0, enabled = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sector_id) || !param_u32(ps, 2, enabled))
        return err_res(1, "expected (country_id, sector_id, enabled)");
    Cmd cmd("toggle_auto_expand_sector_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "sector", base, "sector", sector_id) &&
                 set_country(cmd, raw) && cmd.set_num("enabled", enabled ? 1 : 0);
    if (!setok) {
        // 4.5.2 toggle command may not expose enabled; still try post with sector/country only
        Cmd c2("toggle_auto_expand_sector_command");
        bool ok2 = c2.ok() && set_ref_field(c2, "sector", base, "sector", sector_id) && set_country(c2, raw);
        return finish_cmd(c2, ok2, "Sector auto-expand toggled", "The game refused sector auto-expand");
    }
    return finish_cmd(cmd, setok, "Sector auto-expand updated", "The game refused sector auto-expand");
}

ActionResult action_move_sector_capital(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t colony_id = 0, sector_id = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, colony_id) || !param_u32(ps, 2, sector_id))
        return err_res(1, "expected (country_id, colony_id, sector_id)");
    Cmd cmd("move_sector_capital_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "sector", base, "sector", sector_id) && set_country(cmd, raw) &&
                 set_ref_field(cmd, "capital", base, "colony", colony_id);
    return finish_cmd(cmd, setok, "Sector capital moved", "The game refused moving sector capital");
}

ActionResult action_delete_sector(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sector_id = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sector_id))
        return err_res(1, "expected (country_id, sector_id)");
    Cmd cmd("delete_sector_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "sector", base, "sector", sector_id) && set_country(cmd, raw);
    return finish_cmd(cmd, setok, "Sector deleted", "The game refused deleting sector");
}

ActionResult action_move_capital(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t colony_id = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, colony_id))
        return err_res(1, "expected (country_id, colony_id)");
    Cmd cmd("move_capital_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "colony", base, "colony", colony_id);
    return finish_cmd(cmd, setok, "Empire capital moved", "The game refused moving capital");
}

}  // namespace

void register_sector_actions(ActionRegistry& reg) {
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

    add(159, "set_colony_automation", "Enable or disable colony automation",
        {{"country_id", 0}, {"colony_id", 0}, {"enabled", 0}}, action_set_colony_automation);
    add(160, "set_pending_colony_designation", "Set pending colony designation and automation",
        {{"country_id", 0}, {"ship_id", 0}, {"designation", 2}, {"automation", 0}},
        action_set_pending_colony_designation);
    add(161, "create_sector", "Create a sector with a capital colony",
        {{"country_id", 0}, {"colony_id", 0}}, action_create_sector);
    add(162, "add_planet_to_sector", "Add a colony's system to a sector",
        {{"country_id", 0}, {"colony_id", 0}, {"sector_id", 0}}, action_add_planet_to_sector);
    add(163, "remove_planet_from_sector", "Remove a colony's system from a sector",
        {{"country_id", 0}, {"colony_id", 0}, {"sector_id", 0}}, action_remove_planet_from_sector);
    add(164, "set_sector_auto_expand", "Toggle sector auto-expand",
        {{"country_id", 0}, {"sector_id", 0}, {"enabled", 0}}, action_toggle_sector_auto_expand);
    add(165, "move_sector_capital", "Move a sector capital to a colony",
        {{"country_id", 0}, {"colony_id", 0}, {"sector_id", 0}}, action_move_sector_capital);
    add(166, "delete_sector", "Delete a sector",
        {{"country_id", 0}, {"sector_id", 0}}, action_delete_sector);
    add(167, "move_capital", "Move the empire capital to a colony",
        {{"country_id", 0}, {"colony_id", 0}}, action_move_capital);
}

}  // namespace le
