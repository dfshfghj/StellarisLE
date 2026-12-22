// Persistent-name rename actions (4.5.2).
#include "actions/domain_helpers.hpp"

namespace le {

namespace {

// ---------------------------------------------------------------------------
// Rename actions

ActionResult rename_single_common(uintptr_t base, const std::vector<Param>& ps, const char* cmd_name,
                                 const char* kind, const char* field, uint32_t name_off,
                                 uint32_t ref_param_idx, const std::string& okmsg) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t oid = 0;
    std::string text;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, oid) || !param_str(ps, 2, text))
        return err_res(1, "expected (country_id, id, new_name)");
    Cmd cmd(cmd_name);
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, field, base, kind, oid);
    if (setok) setok = set_persistent(cmd, name_off, text);
    return finish_cmd(cmd, setok, okmsg.c_str(), "The game refused renaming");
}

ActionResult action_rename_fleet(uintptr_t base, const std::vector<Param>& ps) {
    return rename_single_common(base, ps, "change_fleet_name_command", "fleet", "fleet", 40, 1, "Fleet renamed");
}
ActionResult action_rename_ship(uintptr_t base, const std::vector<Param>& ps) {
    return rename_single_common(base, ps, "change_ship_name_command", "ship", "ship", 40, 1, "Ship renamed");
}
ActionResult action_rename_system(uintptr_t base, const std::vector<Param>& ps) {
    return rename_single_common(base, ps, "rename_system_command", "system", "system", 40, 1, "System renamed");
}
ActionResult action_rename_leader(uintptr_t base, const std::vector<Param>& ps) {
    return rename_single_common(base, ps, "change_leader_name_command", "leader", "leader", 40, 1, "Leader renamed");
}
ActionResult action_rename_army(uintptr_t base, const std::vector<Param>& ps) {
    return rename_single_common(base, ps, "change_army_name_command", "army", "army", 40, 1, "Army renamed");
}
ActionResult action_rename_sector(uintptr_t base, const std::vector<Param>& ps) {
    return rename_single_common(base, ps, "set_sector_name_command", "sector", "sector", 40, 1, "Sector renamed");
}
ActionResult action_rename_waystation(uintptr_t base, const std::vector<Param>& ps) {
    return rename_single_common(base, ps, "set_waystation_network_name_command", "waystation_network",
                                "waystation_network", 40, 1, "Waystation network renamed");
}

ActionResult action_rename_planet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0;
    std::string text;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, text))
        return err_res(1, "expected (country_id, planet_id, new_name)");
    Cmd cmd("change_planet_name_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "planet", base, "planet", pid);
    if (setok) setok = set_persistent(cmd, 40, text);
    return finish_cmd(cmd, setok, "Planet renamed", "The game refused renaming planet");
}

ActionResult action_rename_country(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string text;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_str(ps, 1, text))
        return err_res(1, "expected (country_id, new_name)");
    Cmd cmd("rename_country_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) && set_persistent(cmd, 32, text);
    return finish_cmd(cmd, setok, "Country renamed", "The game refused renaming country");
}

ActionResult action_rename_species(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0;
    std::string name, plural, adj;
    if (ps.size() < 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sid) || !param_str(ps, 2, name) ||
        !param_str(ps, 3, plural) || !param_str(ps, 4, adj))
        return err_res(1, "expected (country_id, species_id, new_name, new_plural, new_adjective)");
    Cmd cmd("rename_species_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "species", base, "species", sid);
    if (setok) setok = set_persistent(cmd, 32, name);
    if (setok) setok = set_persistent(cmd, 120, plural);
    if (setok) setok = set_persistent(cmd, 208, adj);
    return finish_cmd(cmd, setok, "Species renamed", "The game refused renaming species");
}

ActionResult action_rename_faction(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    std::string text;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_str(ps, 2, text))
        return err_res(1, "expected (country_id, faction_id, new_name)");
    Cmd cmd("change_faction_name_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "faction", base, "faction", fid) && set_persistent(cmd, 32, text);
    return finish_cmd(cmd, setok, "Faction renamed", "The game refused renaming faction");
}

ActionResult action_rename_ruler_titles(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string male, female;
    uint32_t heir = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, male) || !param_str(ps, 2, female))
        return err_res(1, "expected (country_id, male_title, female_title, heir)");
    param_u32_opt(ps, 3, 0, heir);
    Cmd cmd("change_ruler_titles_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw);
    if (setok) setok = set_persistent(cmd, 32, male);
    if (setok) setok = set_persistent(cmd, 120, female);
    if (setok) setok = cmd.set_num("heir", heir ? 1 : 0);
    return finish_cmd(cmd, setok, "Ruler titles updated", "The game refused ruler title update");
}

ActionResult action_rename_council_titles(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pos_id = 0;
    std::string male, female;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pos_id) || !param_str(ps, 2, male) || !param_str(ps, 3, female))
        return err_res(1, "expected (country_id, council_position_id, male_title, female_title)");
    Cmd cmd("change_council_position_titles_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "council_position", base, "council_position", pos_id) &&
                 cmd.set_str("male", male) && cmd.set_str("female", female);
    return finish_cmd(cmd, setok, "Council titles updated", "The game refused council title update");
}

}  // namespace

void register_naming_actions(ActionRegistry& reg) {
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

    add(168, "rename_fleet", "Rename a fleet",
        {{"country_id", 0}, {"fleet_id", 0}, {"new_name", 2}}, action_rename_fleet);
    add(169, "rename_ship", "Rename a ship",
        {{"country_id", 0}, {"ship_id", 0}, {"new_name", 2}}, action_rename_ship);
    add(170, "rename_planet", "Rename a planet",
        {{"country_id", 0}, {"planet_id", 0}, {"new_name", 2}}, action_rename_planet);
    add(171, "rename_system", "Rename a system",
        {{"country_id", 0}, {"system_id", 0}, {"new_name", 2}}, action_rename_system);
    add(172, "rename_leader", "Rename a leader",
        {{"country_id", 0}, {"leader_id", 0}, {"new_name", 2}}, action_rename_leader);
    add(173, "rename_country", "Rename the actor country",
        {{"country_id", 0}, {"new_name", 2}}, action_rename_country);
    add(174, "rename_species", "Rename a species",
        {{"country_id", 0}, {"species_id", 0}, {"new_name", 2}, {"new_plural", 2}, {"new_adjective", 2}},
        action_rename_species);
    add(175, "rename_army", "Rename an army",
        {{"country_id", 0}, {"army_id", 0}, {"new_name", 2}}, action_rename_army);
    add(176, "rename_sector", "Rename a sector",
        {{"country_id", 0}, {"sector_id", 0}, {"new_name", 2}}, action_rename_sector);
    add(177, "rename_faction", "Rename a faction",
        {{"country_id", 0}, {"faction_id", 0}, {"new_name", 2}}, action_rename_faction);
    add(178, "rename_ruler_titles", "Rename ruler titles",
        {{"country_id", 0}, {"male_title", 2}, {"female_title", 2}, {"heir", 0}}, action_rename_ruler_titles);
    add(179, "rename_council_titles", "Rename council position titles",
        {{"country_id", 0}, {"council_position_id", 0}, {"male_title", 2}, {"female_title", 2}},
        action_rename_council_titles);
    add(180, "rename_waystation_network", "Rename a waystation network",
        {{"country_id", 0}, {"waystation_network_id", 0}, {"new_name", 2}}, action_rename_waystation);
}

}  // namespace le
