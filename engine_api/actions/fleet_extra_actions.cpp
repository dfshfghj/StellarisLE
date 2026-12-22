// Fleet template, order and automation actions (4.5.2).
#include "actions/domain_helpers.hpp"

namespace le {

namespace {

// ---------------------------------------------------------------------------
// Fleet templates & ship design

ActionResult action_create_fleet_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    if (ps.empty() || !get_country(base, ps, &cp, &raw, &e)) return err_res(1, "expected country_id");
    Cmd cmd("create_new_fleet_template_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("is_human_request", 1);
    return finish_cmd(cmd, setok, "Fleet template created", "The game refused creating template");
}

ActionResult action_copy_fleet_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t tid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, tid))
        return err_res(1, "expected (country_id, template_id)");
    Cmd cmd("copy_fleet_template_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "template_", base, "fleet_template", tid);
    return finish_cmd(cmd, setok, "Fleet template copied", "The game refused copying template");
}

ActionResult action_destroy_fleet_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t tid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, tid))
        return err_res(1, "expected (country_id, template_id)");
    Cmd cmd("destroy_fleet_template_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "template_", base, "fleet_template", tid) && set_country(cmd, raw);
    return finish_cmd(cmd, setok, "Fleet template destroyed", "The game refused destroying template");
}

ActionResult action_split_fleet_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t tid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, tid))
        return err_res(1, "expected (country_id, template_id)");
    Cmd cmd("split_fleet_template_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "fleet_template", base, "fleet_template", tid);
    return finish_cmd(cmd, setok, "Fleet template split", "The game refused splitting template");
}

ActionResult action_set_ship_design_upgrade(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t design_id = 0;
    std::vector<uint32_t> ships;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, design_id) || !param_u32_array(ps, 2, ships))
        return err_res(1, "expected (country_id, design_id, ship_ids)");
    if (ships.empty()) return err_res(1, "ship_ids is required");
    std::vector<uint32_t> refs;
    uint32_t bad = collect_refs(base, "ship", ships, &refs);
    (void)bad;
    if (refs.empty()) return err_res(2, "no valid ships");
    Cmd cmd("set_ship_design_upgrade_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "design", base, "shipdesign", design_id) &&
                 set_ref_array(cmd, 40, refs);
    return finish_cmd(cmd, setok, "Ship design upgrade target set",
                      "The game refused setting upgrade target");
}

ActionResult action_configure_auto_ship_design(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t enabled = 0, owner_type = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, enabled))
        return err_res(1, "expected (country_id, enabled, ship_owner_type)");
    param_u32_opt(ps, 2, 0, owner_type);
    Cmd cmd("auto_ship_design_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("setting", enabled ? 1 : 0) &&
                 cmd.set_num("ship_owner_type", owner_type);
    return finish_cmd(cmd, setok, "Auto ship design setting updated",
                      "The game refused auto ship design setting");
}

// ---------------------------------------------------------------------------
// Fleet / home base

ActionResult action_set_home_base(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t tid = 0, sb_id = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, tid) || !param_u32(ps, 2, sb_id))
        return err_res(1, "expected (country_id, template_id, starbase_id)");
    Cmd cmd("set_home_base_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint32_t sb_raw = ref_value(base, "starbase", sb_id);
    if (sb_raw == 0xFFFFFFU) return err_res(2, "starbase not found");
    uint8_t orb[24];
    memset(orb, 0, sizeof(orb));
    memcpy(orb, &sb_raw, 4);
    orb[4] = 2;  // starbase orbitable
    bool setok = cmd.set_num("owner", (int64_t)(raw & 0xFFFFFFU)) &&
                 set_ref_field(cmd, "template_", base, "fleet_template", tid) &&
                 cmd.raw_write(40, orb, sizeof(orb)) && cmd.set_num("is_human_request", 1);
    return finish_cmd(cmd, setok, "Home base set", "The game refused setting home base");
}

ActionResult action_disband_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, fid))
        return err_res(1, "expected (country_id, fleet_id)");
    uint32_t fr = ref_value(base, "fleet", fid);
    if (fr == 0xFFFFFFU) return err_res(2, "fleet not found");
    std::vector<uint32_t> refs{fr};
    Cmd cmd("disband_fleets_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_array(cmd, 40, refs) && cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU));
    return finish_cmd(cmd, setok, "Fleet disbanded", "The game refused disbanding fleet");
}

ActionResult action_terraform_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0, queue = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid))
        return err_res(1, "expected (country_id, fleet_id, planet_id)");
    param_u32_opt(ps, 3, 0, queue);
    Cmd cmd("terraform_fleet_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid) &&
                 set_ref_field(cmd, "planet", base, "planet", pid) &&
                 cmd.set_num("queue", queue);
    return finish_cmd(cmd, setok, "Terraform fleet order queued", "The game refused terraform fleet order");
}

ActionResult action_fauna_stance(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    std::string stance;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_str(ps, 2, stance))
        return err_res(1, "expected (country_id, fleet_id, stance)");
    std::string s = lower_ascii(stance);
    int val = 0;
    if (s == "controlled" || s == "0") val = 0;
    else if (s == "excessive" || s == "1") val = 1;
    else if (!parse_int_or(s, 0, &val)) return err_res(1, "stance must be controlled/excessive");
    Cmd cmd("switch_space_fauna_growth_stance_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid) && cmd.set_num("stance", val);
    return finish_cmd(cmd, setok, "Space fauna growth stance updated",
                      "The game refused space fauna stance");
}

ActionResult action_switch_fleet_mission(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    std::string mission;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_str(ps, 2, mission))
        return err_res(1, "expected (country_id, fleet_id, mission)");
    Cmd cmd("switch_mission_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid) && cmd.set_str("mission", mission);
    return finish_cmd(cmd, setok, "Fleet mission updated", "The game refused mission change");
}

ActionResult action_assist_detection(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, target = 0;
    std::string queue;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, target) || !param_str(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, target_fleet_id, queue)");
    Cmd cmd("assist_detection_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid) &&
                 set_ref_field(cmd, "target_fleet", base, "fleet", target) &&
                 cmd.set_num("queue", queue_mode_from_str(queue));
    return finish_cmd(cmd, setok, "Assist detection order queued", "The game refused assist detection");
}

ActionResult action_lock_bypass(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, bid = 0;
    std::string queue;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, bid) || !param_str(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, bypass_id, queue)");
    Cmd cmd("lock_bypass_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid) &&
                 set_ref_field(cmd, "bypass", base, "bypass", bid) &&
                 cmd.set_num("queue", queue_mode_from_str(queue));
    return finish_cmd(cmd, setok, "Bypass lock order queued", "The game refused bypass lock");
}

ActionResult action_active_reconnaissance(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0;
    std::string queue;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid) || !param_str(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, planet_id, queue)");
    Cmd cmd("active_reconnaissance_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid) &&
                 set_ref_field(cmd, "planet", base, "planet", pid) &&
                 cmd.set_num("queue_mode", queue_mode_from_str(queue));
    return finish_cmd(cmd, setok, "Active reconnaissance queued", "The game refused reconnaissance");
}

ActionResult action_set_fleet_automation(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    int64_t group = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_i64(ps, 1, group))
        return err_res(1, "expected (country_id, automation_group)");
    Cmd cmd("set_fleet_automation_default_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("fleet_automation_group", group);
    return finish_cmd(cmd, setok, "Fleet automation default updated",
                      "The game refused fleet automation setting");
}

ActionResult action_set_force_evasive(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, value = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, value))
        return err_res(1, "expected (country_id, fleet_id, enabled)");
    Cmd cmd("set_force_evasive_pathfinding_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid) && cmd.set_num("value", value ? 1 : 0);
    return finish_cmd(cmd, setok, "Evasive pathfinding setting updated",
                      "The game refused evasive pathfinding setting");
}

ActionResult action_rally_troops(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, fid))
        return err_res(1, "expected (country_id, fleet_id)");
    Cmd cmd("rally_troops_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "fleet", base, "fleet", fid);
    return finish_cmd(cmd, setok, "Troops rallied", "The game refused rallying troops");
}

// Fill an embedded CShipDesignImplementation in a command via its native
// (TPdxRef<CShipDesign>, growth_stage) constructor at off (32).
bool build_design_impl(uintptr_t base, uintptr_t cmd, uint32_t off,
                       uint32_t design_id, int64_t growth_stage) {
    uint32_t rv = ref_value(base, "shipdesign", design_id);
    if (rv == 0xFFFFFFU) return false;
    return eng_invoke(RVA_SHIP_DESIGN_IMPL_CTOR, cmd + off, (uintptr_t)rv,
                      (uintptr_t)(int32_t)growth_stage, 0, nullptr);
}

ActionResult action_remove_fleet_template_ship(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t tid = 0, did = 0, tid_alias = 0;
    int64_t count = 1, growth_stage = 0;
    if (ps.size() < 3 || !param_u32(ps, 1, tid) || !param_u32(ps, 2, did))
        return err_res(1, "expected (country_id, fleet_template_id, design_id, count, growth_stage)");
    if ((ps.size() > 5 && !param_u32(ps, 5, tid_alias)) ||
        (ps.size() > 3 && !param_i64(ps, 3, count)) ||
        (ps.size() > 4 && !param_i64(ps, 4, growth_stage)))
        return err_res(1, "invalid count/growth_stage");
    if (tid == 0 && tid_alias) tid = tid_alias;
    if (count < 1) count = 1;
    Cmd cmd("remove_design_from_fleet_template_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    if (!set_ref_field(cmd, "fleet_template", base, "fleet_template", tid))
        return err_res(2, "unknown fleet template");
    uintptr_t p = cmd.raw_ptr();
    if (!p) return err_res(5, "command materialization failed");
    if (!build_design_impl(base, p, 32, did, growth_stage))
        return err_res(2, "unknown ship design");
    uint8_t human = 1;
    int32_t n = (int32_t)count;
    bool setok = cmd.raw_write(1368, &human, 1) && cmd.raw_write(1372, &n, 4);
    return finish_cmd(cmd, setok, "Fleet template ship removed", "The game refused removing template design");
}

ActionResult action_retrofit_template_design(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t tid = 0, from_id = 0, to_id = 0;
    int64_t from_stage = 0, to_stage = 0;
    if (ps.size() < 4 || !param_u32(ps, 1, tid) || !param_u32(ps, 2, from_id) ||
        !param_u32(ps, 3, to_id) ||
        (ps.size() > 4 && !param_i64(ps, 4, from_stage)) ||
        (ps.size() > 5 && !param_i64(ps, 5, to_stage)))
        return err_res(1, "expected (country_id, template_id, from_design_id, to_design_id, from_growth_stage, to_growth_stage)");
    Cmd cmd("retrofit_design_from_fleet_template");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    if (!set_ref_field(cmd, "fleet_template", base, "fleet_template", tid))
        return err_res(2, "unknown fleet template");
    uintptr_t p = cmd.raw_ptr();
    if (!p) return err_res(5, "command materialization failed");
    if (!build_design_impl(base, p, 32, from_id, from_stage) ||
        !build_design_impl(base, p, 1368, to_id, to_stage))
        return err_res(2, "unknown ship design");
    uint8_t human = 1;
    bool setok = cmd.raw_write(2704, &human, 1);
    return finish_cmd(cmd, setok, "Fleet template design retrofitted", "The game refused retrofitting template design");
}

}  // namespace

void register_fleet_extra_actions(ActionRegistry& reg) {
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

    add(109, "set_system_restriction", "Toggle restricted system setting for the actor",
        {{"country_id", 0}, {"system_id", 0}, {"setting", 0}}, [](uintptr_t base, const std::vector<Param>& ps) {
            uintptr_t cp; uint32_t raw; ActionResult e; uint32_t sid = 0, setting = 0;
            if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
                !param_u32(ps, 1, sid) || !param_u32(ps, 2, setting))
                return err_res(1, "expected (country_id, system_id, setting)");
            Cmd cmd("toggle_restricted_system_command");
            if (!cmd.ok()) return err_res(5, "command unavailable");
            bool setok = set_country(cmd, raw) && set_ref_field(cmd, "system", base, "system", sid) &&
                         cmd.set_num("setting", setting ? 1 : 0);
            return finish_cmd(cmd, setok, "System restriction updated", "The game refused toggling restricted system");
        });
    add(110, "create_fleet_template", "Create a new fleet template",
        {{"country_id", 0}}, action_create_fleet_template);
    add(111, "copy_fleet_template", "Copy a fleet template",
        {{"country_id", 0}, {"template_id", 0}}, action_copy_fleet_template);
    add(112, "destroy_fleet_template", "Destroy a fleet template",
        {{"country_id", 0}, {"template_id", 0}}, action_destroy_fleet_template);
    add(120, "configure_auto_ship_design", "Configure auto ship design",
        {{"country_id", 0}, {"enabled", 0}, {"ship_owner_type", 0}}, action_configure_auto_ship_design);
    add(121, "set_ship_design_upgrade_target", "Set ship design upgrade target for ships",
        {{"country_id", 0}, {"design_id", 0}, {"ship_ids", 3}}, action_set_ship_design_upgrade);
    add(190, "set_home_base", "Set a fleet template home base",
        {{"country_id", 0}, {"template_id", 0}, {"starbase_id", 0}}, action_set_home_base);
    add(191, "disband_fleet", "Disband a fleet",
        {{"country_id", 0}, {"fleet_id", 0}}, action_disband_fleet);
    add(192, "split_fleet_template", "Split a fleet template",
        {{"country_id", 0}, {"template_id", 0}}, action_split_fleet_template);
    add(194, "terraform_fleet", "Order a terraform fleet to terraform a planet",
        {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 0}}, action_terraform_fleet);
    add(199, "set_space_fauna_growth_stance", "Set space fauna growth stance",
        {{"country_id", 0}, {"fleet_id", 0}, {"stance", 2}}, action_fauna_stance);
    add(200, "switch_fleet_mission", "Switch observation-station fleet mission (4.5.2)",
        {{"country_id", 0}, {"fleet_id", 0}, {"mission", 2}}, action_switch_fleet_mission);
    add(201, "assist_detection", "Order a fleet to assist detection",
        {{"country_id", 0}, {"fleet_id", 0}, {"target_fleet_id", 0}, {"queue", 2}}, action_assist_detection);
    add(202, "lock_bypass", "Order a fleet to lock a bypass",
        {{"country_id", 0}, {"fleet_id", 0}, {"bypass_id", 0}, {"queue", 2}}, action_lock_bypass);
    add(203, "active_reconnaissance", "Order active reconnaissance of a planet",
        {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 2}}, action_active_reconnaissance);
    add(204, "set_fleet_automation", "Set country fleet automation default for a group",
        {{"country_id", 0}, {"automation_group", 1}}, action_set_fleet_automation);
    add(205, "set_force_evasive_pathfinding", "Set force evasive pathfinding on a fleet",
        {{"country_id", 0}, {"fleet_id", 0}, {"enabled", 0}}, action_set_force_evasive);
    add(212, "toggle_fleet_rally_troops", "Rally troops to a fleet",
        {{"country_id", 0}, {"fleet_id", 0}}, action_rally_troops);
    add(220, "remove_fleet_template_ship", "Remove ships of a design/growth stage from a fleet template",
        {{"country_id", 0}, {"fleet_template_id", 0}, {"design_id", 0}, {"count", 0},
         {"growth_stage", 0}, {"template_id", 0}}, action_remove_fleet_template_ship);
    add(221, "retrofit_template_design", "Retrofit one design/growth stage to another in a fleet template",
        {{"country_id", 0}, {"template_id", 0}, {"from_design_id", 0}, {"to_design_id", 0},
         {"from_growth_stage", 0}, {"to_growth_stage", 0}}, action_retrofit_template_design);
}

}  // namespace le
