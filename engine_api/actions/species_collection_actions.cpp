// Species, artifact, exhibit, auto-research and uplift actions (4.5.2).
#include "actions/domain_helpers.hpp"

namespace le {

namespace {

// ---------------------------------------------------------------------------
// Species / robots / artifacts

ActionResult action_set_default_species(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sid))
        return err_res(1, "expected (country_id, species_id)");
    Cmd cmd("set_default_species_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "species", base, "species", sid);
    return finish_cmd(cmd, setok, "Default species set", "The game refused setting default species");
}

ActionResult action_set_ai_robot_settings(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t can_build = 0;
    int64_t colonies = 0, free_colonies = 0;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, can_build) || !param_i64(ps, 2, colonies) || !param_i64(ps, 3, free_colonies))
        return err_res(1, "expected (country_id, can_build_robots, robot_colonies, robot_colonies_with_free_buildings)");
    Cmd cmd("set_ai_robot_settings_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("can_build_robots", can_build ? 1 : 0) &&
                 cmd.set_num("robot_colonies", colonies) &&
                 cmd.set_num("robot_colonies_with_free_buildings", free_colonies);
    return finish_cmd(cmd, setok, "AI robot settings updated", "The game refused robot settings");
}

ActionResult action_artifact_action(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string key;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_str(ps, 1, key))
        return err_res(1, "expected (country_id, artifact_action_key)");
    uintptr_t act = db_by_key(base, DB_ARTIFACT_ACTIONS, key);
    if (!act) return err_res(2, "unknown artifact action '" + key + "'");
    Cmd cmd("artifact_action_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("artifact_action", (int64_t)(uint64_t)act) && set_country(cmd, raw);
    return finish_cmd(cmd, setok, "Artifact action queued", "The game refused artifact action");
}

ActionResult action_activate_astral_action(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string key;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_str(ps, 1, key))
        return err_res(1, "expected (country_id, astral_action_key)");
    uintptr_t act = db_by_key(base, DB_ASTRAL_ACTIONS, key);
    if (!act) return err_res(2, "unknown astral action '" + key + "'");
    Cmd cmd("activate_astral_action_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("astral_action", (int64_t)(uint64_t)act) && set_country(cmd, raw);
    return finish_cmd(cmd, setok, "Astral action activated", "The game refused astral action");
}

ActionResult action_activate_accord(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t rel_id = 0;
    int64_t active = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, rel_id) || !param_i64(ps, 2, active))
        return err_res(1, "expected (country_id, relation_id, active_accord)");
    Cmd cmd("activate_accord_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "relation", base, "patron_relation", rel_id) &&
                 cmd.set_num("active_accord", active);
    return finish_cmd(cmd, setok, "Accord activated", "The game refused activating accord");
}

ActionResult action_unlock_exhibit(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    int64_t exhibition = 0, exhibit = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_i64(ps, 1, exhibition) || !param_i64(ps, 2, exhibit))
        return err_res(1, "expected (country_id, exhibition_index, exhibit_index)");
    Cmd cmd("unlock_exhibit");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("exhibition_index", exhibition) &&
                 cmd.set_num("exhibit_index", exhibit);
    return finish_cmd(cmd, setok, "Exhibit unlocked", "The game refused unlocking exhibit");
}

ActionResult action_specimen(uintptr_t base, const std::vector<Param>& ps, const char* cmd_name,
                            const char* okmsg) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t eid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, eid))
        return err_res(1, "expected (country_id, exhibit_id)");
    Cmd cmd(cmd_name);
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "exhibit", base, "exhibit", eid);
    return finish_cmd(cmd, setok, okmsg, "The game refused specimen action");
}

ActionResult action_sell_specimen(uintptr_t base, const std::vector<Param>& ps) {
    return action_specimen(base, ps, "sell_specimen", "Specimen sold");
}
ActionResult action_store_specimen(uintptr_t base, const std::vector<Param>& ps) {
    return action_specimen(base, ps, "move_specimen_to_storage", "Specimen stored");
}
ActionResult action_display_specimen(uintptr_t base, const std::vector<Param>& ps) {
    return action_specimen(base, ps, "move_specimen_from_storage", "Specimen displayed");
}

ActionResult action_auto_research(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string area;
    uint32_t enabled = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, area) || !param_u32(ps, 2, enabled))
        return err_res(1, "expected (country_id, area, enabled)");
    std::string a = lower_ascii(area);
    int code = 0;
    if (a == "physics" || a == "0") code = 0;
    else if (a == "society" || a == "1") code = 1;
    else if (a == "engineering" || a == "2") code = 2;
    else if (!parse_int_or(a, 0, &code)) return err_res(1, "area must be physics/society/engineering");
    Cmd cmd("auto_research_technology_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("tech_area", (uint8_t)code) &&
                 cmd.set_num("set_enabled", enabled ? 1 : 0);
    return finish_cmd(cmd, setok, "Auto research setting updated", "The game refused auto research setting");
}

ActionResult action_configure_auto_buy(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t enabled = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, enabled))
        return err_res(1, "expected (country_id, enabled)");
    Cmd cmd("update_auto_buy_settings");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("enabled", enabled ? 1 : 0);
    return finish_cmd(cmd, setok, "Auto buy setting updated", "The game refused auto buy setting");
}

ActionResult action_begin_uplifting(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sid))
        return err_res(1, "expected (country_id, species_id)");
    Cmd cmd("begin_uplifting_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "species", base, "species", sid);
    return finish_cmd(cmd, setok, "Uplifting started", "The game refused beginning uplifting");
}

ActionResult action_configure_auto_culling(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t enabled = 0;
    std::string key;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, enabled) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, enabled, ship_category_key)");
    uintptr_t cat = db_by_key(base, DB_SHIP_CATEGORY, key);
    if (!cat) return err_res(2, "unknown ship category '" + key + "'");
    Cmd cmd("update_auto_culling_settings");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("ship_category", (int64_t)(uint64_t)cat) &&
                 cmd.set_num("enabled", enabled ? 1 : 0);
    return finish_cmd(cmd, setok, "Auto culling setting updated", "The game refused auto culling setting");
}

// 4.5.2 command classes exist but the generated schema omits them:
// CCountrySetDefaultSpeciesRightsCommand factory 0x1ab8640 / IsValid 0x22b01b0
// (country ref +28, 200-byte CSpeciesRightsCountryConfiguration at +32);
// CCountryResetSpeciesRightsCommand factory 0x1ab86b0 / IsValid 0x22b0670
// (country ref +28, species ref +32).
ActionResult action_set_default_species_rights_raw(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp = 0, sp = 0;
    uint32_t raw = 0, raw_sp = 0, tid = 0;
    ActionResult e;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, tid))
        return err_res(1, "expected (country_id, template_species_id)");
    if (!ref_lookup(base, "species", tid, &sp, &raw_sp))
        return err_res(2, "unknown species");
    uintptr_t mod = 0, cfg = 0;
    if (!eng_invoke(0x2360210U, cp, 0, 0, 0, &mod) || !mod)
        return err_res(5, "species rights module unavailable");
    if (!eng_invoke(0x2007020U, mod, sp, 0, 0, &cfg))
        return err_res(5, "could not read species rights config");
    if (!cfg && (!eng_invoke(0x20070F0U, mod, sp, 0, 0, &cfg) || !cfg))
        return err_res(5, "no rights config for species");
    uint8_t body[4 + 200];
    memcpy(body, &raw, 4);
    if (le_bridge_mem_read(body + 4, cfg, 200) != 1)
        return err_res(5, "could not copy species rights config");
    return post_raw_cmd(0x1AB8640U, 0x22B01B0U, 28, body, sizeof body,
                        "Default species rights updated", "The game refused setting default species rights");
}

ActionResult action_reset_species_rights_raw(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp = 0, sp = 0;
    uint32_t raw = 0, raw_sp = 0, sid = 0;
    ActionResult e;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sid))
        return err_res(1, "expected (country_id, species_id)");
    if (!ref_lookup(base, "species", sid, &sp, &raw_sp))
        return err_res(2, "unknown species");
    uint32_t body[2] = { raw, raw_sp };
    return post_raw_cmd(0x1AB86B0U, 0x22B0670U, 28, body, sizeof body,
                        "Species rights reset", "The game refused resetting species rights");
}

// CCreateSpeciesModAndStartSpecialProjectCommand factory 0x431f7d0 /
// IsValid 0x431f220: country ref +28, embedded CSpecies at +32 (copy ctor
// 0x1fc3790), CPdxArray<SSpeciesColonyPair,int> at +1368 (data ptr at +1376,
// capacity +1384, count +1388; element 16 bytes: vptr 0x520c510 + species/
// colony refs at +8/+12).
ActionResult action_create_and_apply_species_template_base(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp = 0, sp = 0, col = 0;
    uint32_t raw = 0, raw_sp = 0, raw_col = 0;
    uint32_t source_colony_id = 0, species_id = 0, source_species_id = 0;
    ActionResult e;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, source_colony_id) || !param_u32(ps, 2, species_id) ||
        !param_u32(ps, 3, source_species_id))
        return err_res(1, "expected (country_id, source_colony_id, species_id, source_species_id)");
    if (!ref_lookup(base, "colony", source_colony_id, &col, &raw_col))
        return err_res(2, "unknown colony");
    if (!ref_lookup(base, "species", species_id, &sp, &raw_sp))
        return err_res(2, "unknown species");
    uintptr_t src_sp = 0;
    uint32_t raw_src = 0;
    if (!ref_lookup(base, "species", source_species_id, &src_sp, &raw_src))
        return err_res(2, "unknown source species");
    uintptr_t h = 0;
    if (le_bridge_cmd_new(0x431F7D0U, &h) != 1 || !h)
        return err_res(5, "command unavailable");
    uintptr_t p = le_bridge_cmd_ptr(h);
    if (!p) { le_bridge_cmd_free(h); return err_res(5, "command allocation failed"); }
    if (le_bridge_mem_write(p + 28, &raw, 4) != 1 ||
        !eng_invoke(0x1FC3790U, p + 32, src_sp, 0, 0, nullptr)) {
        le_bridge_cmd_free(h);
        return err_res(5, "could not build species template");
    }
    uintptr_t arr = le_bridge_alloc(16);
    if (!arr) { le_bridge_cmd_free(h); return err_res(5, "array allocation failed"); }
    uint8_t elem[16] = {0};
    uint64_t vptr = 0x520C510ULL;
    uint32_t pair[2] = { raw_sp, raw_col };
    memcpy(elem, &vptr, 8);
    memcpy(elem + 8, pair, 8);
    if (le_bridge_mem_write(arr, elem, 16) != 1 ||
        le_bridge_mem_write(p + 1376, &arr, 8) != 1) {
        le_bridge_cmd_free(h);
        return err_res(5, "could not attach colony/species pair");
    }
    uint32_t one = 1;
    if (le_bridge_mem_write(p + 1384, &one, 4) != 1 ||
        le_bridge_mem_write(p + 1388, &one, 4) != 1) {
        le_bridge_cmd_free(h);
        return err_res(5, "could not set array size");
    }
    int ok = 0;
    char buf[256] = {0};
    if (le_bridge_cmd_valid(h, 0x431F220U, &ok, buf, sizeof buf) != 1 || !ok) {
        std::string reason = buf[0] ? std::string(buf) : std::string("The game refused species template");
        le_bridge_cmd_free(h);
        return err_res(3, reason);
    }
    if (le_bridge_cmd_post(h) != 1)
        return err_res(3, "The game refused species template");
    g_state_rev.fetch_add(1);
    return ok_res("Species modification project started");
}

}  // namespace

void register_species_collection_actions(ActionRegistry& reg) {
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

    add(181, "set_default_species", "Set the country default species",
        {{"country_id", 0}, {"species_id", 0}}, action_set_default_species);
    add(182, "set_ai_robot_settings", "Set AI robot colonization settings",
        {{"country_id", 0}, {"can_build_robots", 0}, {"robot_colonies", 1},
         {"robot_colonies_with_free_buildings", 1}}, action_set_ai_robot_settings);
    add(183, "artifact_action", "Activate an artifact action",
        {{"country_id", 0}, {"artifact_action_key", 2}}, action_artifact_action);
    add(184, "activate_astral_action", "Activate an astral action",
        {{"country_id", 0}, {"astral_action_key", 2}}, action_activate_astral_action);
    add(185, "activate_accord", "Set active accord on a patron relation",
        {{"country_id", 0}, {"relation_id", 0}, {"active_accord", 1}}, action_activate_accord);
    add(186, "unlock_exhibit", "Unlock an exhibit at exhibition/exhibit index",
        {{"country_id", 0}, {"exhibition_index", 1}, {"exhibit_index", 1}}, action_unlock_exhibit);
    add(187, "sell_specimen", "Sell a specimen exhibit",
        {{"country_id", 0}, {"exhibit_id", 0}, {"expected_specimen_key", 2}}, action_sell_specimen);
    add(188, "store_specimen", "Move a specimen exhibit to storage",
        {{"country_id", 0}, {"exhibit_id", 0}, {"expected_specimen_key", 2}}, action_store_specimen);
    add(189, "display_specimen", "Move a specimen exhibit from storage",
        {{"country_id", 0}, {"exhibit_id", 0}, {"expected_specimen_key", 2}}, action_display_specimen);
    add(206, "auto_research", "Configure auto research for a tech area",
        {{"country_id", 0}, {"area", 2}, {"enabled", 0}}, action_auto_research);
    add(207, "configure_auto_buy", "Configure auto buy",
        {{"country_id", 0}, {"enabled", 0}}, action_configure_auto_buy);
    add(211, "uplift_species", "Begin uplifting a species",
        {{"country_id", 0}, {"species_id", 0}}, action_begin_uplifting);
    add(218, "configure_auto_culling", "Configure automatic culling for a ship category",
        {{"country_id", 0}, {"enabled", 0}, {"ship_category_key", 2}}, action_configure_auto_culling);
    add(222, "set_default_species_rights", "Copy a species' current rights config as the country default",
        {{"country_id", 0}, {"template_species_id", 0}}, action_set_default_species_rights_raw);
    add(223, "reset_species_rights", "Reset a species' rights to the country default",
        {{"country_id", 0}, {"species_id", 0}}, action_reset_species_rights_raw);
    add(224, "create_and_apply_species_template", "Copy a source species into a new template and start applying it to a colony species",
        {{"country_id", 0}, {"source_colony_id", 0}, {"species_id", 0}, {"source_species_id", 0}},
        action_create_and_apply_species_template_base);
}

}  // namespace le
