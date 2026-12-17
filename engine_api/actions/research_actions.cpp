#include "engine/actions.hpp"

#include <stdint.h>
#include <pthread.h>

#include <algorithm>
#include <cstring>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "actions/action_util.hpp"
#include "engine/memory.hpp"
#include "engine/protocol.hpp"
#include "engine/state.hpp"
#include "engine/wire.hpp"
#include "le_bridge_api.h"

namespace le {
namespace {

pthread_mutex_t g_tech_mu = PTHREAD_MUTEX_INITIALIZER;
uintptr_t g_tech_db_key = 0;
std::unordered_map<std::string, uintptr_t> g_tech_map;

uintptr_t tech_ptr_by_key(uintptr_t base, const std::string& key) {
    uintptr_t db = u64(base + RVA_TECH_DB);
    if (!valid_ptr(db)) return 0;
    pthread_mutex_lock(&g_tech_mu);
    if (g_tech_db_key != db || g_tech_map.empty()) {
        g_tech_map.clear();
        auto techs = read_techs(base);
        g_tech_map.reserve(techs.size() * 2 + 16);
        for (const auto& t : techs) g_tech_map.emplace(t.key, t.ptr);
        g_tech_db_key = db;
    }
    auto it = g_tech_map.find(key);
    uintptr_t p = it == g_tech_map.end() ? 0 : it->second;
    pthread_mutex_unlock(&g_tech_mu);
    return p;
}

uintptr_t current_tech_ptr(uintptr_t cptr, int area) {
    uintptr_t tb = cptr + 0x15E0;
    uintptr_t queue = (uintptr_t)u64(tb + 0x50 + (uintptr_t)area * 0x18);
    uint32_t cnt = u32(tb + 0x5C + (uintptr_t)area * 0x18);
    if (!valid_ptr(queue) || cnt == 0) return 0;
    uintptr_t t = (uintptr_t)u64(queue + 0x18);
    if (!valid_ptr(t)) return 0;
    std::string k = sstr(t + 0x20);
    return k.rfind("tech_", 0) == 0 ? t : 0;
}

ActionResult run_country_string_cmd(uintptr_t base, const char* command,
                                   const char* str_field, uint32_t country_id,
                                   const std::string& key, const std::string& ok_msg) {
    uint32_t raw_id = 0;
    uintptr_t cptr = find_country(base, country_id, &raw_id);
    if (!cptr) return {2, "country not found"};
    Cmd cmd(command);
    if (!cmd.ok()) return {5, "command unavailable"};
    std::string r;
    if (!cmd.set_num("country", (int64_t)(raw_id & 0xFFFFFFU)) ||
        !cmd.set_str(str_field, key)) {
        return {4, "failed to set command fields"};
    }
    if (!cmd.valid(r)) return {3, std::string("engine rejected: ") + r};
    if (!cmd.post()) return {5, cmd.last_error().empty() ? "cmd_post failed" : cmd.last_error()};
    g_state_rev.fetch_add(1);
    return {0, ok_msg};
}

struct RightCategory {
    const char* name;
    uint32_t field;
    uint32_t changed;
    uint32_t db_rva;
};
const RightCategory* right_category(const std::string& name) {
    static const RightCategory cats[] = {
        {"citizenship", 0x10, 0xA4, 0x572EDF8},
        {"living_standards", 0x18, 0xA8, 0x572EE08},
        {"military_service", 0x20, 0xAC, 0x572EE18},
        {"slavery_type", 0x28, 0xB0, 0x572EE30},
        {"purge_type", 0x30, 0xB4, 0x572EE28},
        {"population_controls", 0x38, 0xB8, 0x572EE20},
        {"colonization_controls", 0x40, 0xBC, 0x572EE00},
        {"migration_controls", 0x48, 0xC0, 0x572EE10},
        {"subspecies_integration", 0x50, 0, 0x572EE38},
    };
    for (const auto& c : cats) if (name == c.name) return &c;
    return nullptr;
}

uintptr_t right_lookup_config(uintptr_t base, uintptr_t module, uintptr_t cp, uint32_t raw_id,
                              uintptr_t sp, int depth) {
    uint32_t founder = u32(cp + 0x153C);
    if (raw_id == founder) return module + 0x20;
    uint32_t built = u32(cp + 0x1558);
    if (raw_id == built) return module + 0xE8;
    uintptr_t entries = (uintptr_t)u64(module + 0x278);
    uint32_t mask = u32(module + 0x284);
    uint8_t overflow = u8(module + 0x288);
    if (valid_ptr(entries) && mask < 0x10000 && overflow < 256) {
        uint32_t lim = std::min<uint32_t>(mask + overflow + 1, 100000);
        for (uint32_t i = 0; i < lim; i++) {
            uintptr_t e = entries + (uintptr_t)i * 0xD8;
            uint8_t probe = u8(e + 4);
            if (probe == 0 || probe == 0xFF) continue;
            if (u32(e + 8) == raw_id) return e + 0x10;
        }
    }
    uint32_t base_ref = u32(sp + 0x38);
    if (base_ref != 0xFFFFFFFFU && (base_ref & 0xFFFFFFU) != (raw_id & 0xFFFFFFU) && depth < 8) {
        uintptr_t bsp = 0;
        uint32_t braw = 0;
        if (ref_lookup(base, "species", base_ref, &bsp, &braw) && bsp) {
            return right_lookup_config(base, module, cp, braw, bsp, depth + 1);
        }
    }
    return module + 0x1B0;
}

std::unordered_map<std::string, uintptr_t> trait_map_by_base(uintptr_t base) {
    std::unordered_map<std::string, uintptr_t> out;
    uintptr_t db = u64(base + 0x5759110);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = u64(db + 0x10);
    uint32_t n = u32(db + 0x1C);
    if (!valid_ptr(arr) || n == 0 || n >= 4000) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        std::string k = sstr(p + 0x148);
        if (!k.empty()) out.emplace(k, p);
    }
    return out;
}

std::vector<uintptr_t> species_trait_ptrs(uintptr_t sp) {
    std::vector<uintptr_t> out;
    uintptr_t set_addr = sp + 0x1B0;
    uintptr_t data = (uintptr_t)u64(set_addr + 0x10);
    uint32_t n = u32(set_addr + 0x1C);
    if (!valid_ptr(data) || n == 0 || n >= 64) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t t = (uintptr_t)u64(data + (uintptr_t)i * 8);
        if (valid_ptr(t)) out.push_back(t);
    }
    return out;
}

bool build_traits(uintptr_t base, uintptr_t source_sp, const std::vector<std::string>& keys,
                  std::vector<uintptr_t>& out, std::string& err) {
    auto tmap = trait_map_by_base(base);
    out.clear();
    bool has_pref = false;
    for (const auto& k : keys) if (k.find("_preference") != std::string::npos) has_pref = true;
    if (!has_pref) {
        for (uintptr_t t : species_trait_ptrs(source_sp)) {
            std::string k = sstr(t + 0x148);
            if (k.find("_preference") != std::string::npos) {
                auto it = tmap.find(k);
                out.push_back(it == tmap.end() ? t : it->second);
                break;
            }
        }
    }
    for (const auto& k : keys) {
        auto it = tmap.find(k);
        if (it == tmap.end()) {
            err = "Unknown trait key: " + k;
            return false;
        }
        if (std::find(out.begin(), out.end(), it->second) == out.end())
            out.push_back(it->second);
    }
    return true;
}

void set_species_names(uintptr_t embedded, const std::string& name) {
    const uint32_t offs[3] = {0x48, 0xA0, 0xF8};
    uint8_t one = 1;
    for (uint32_t off : offs) {
        uintptr_t pname = embedded + off;
        assign_cstring_obj(pname + 8, name);
        le_bridge_mem_write(pname + 0x38, &one, 1);
    }
}

bool fill_template_species(uintptr_t base, uintptr_t pointer, uintptr_t source_sp,
                           uint32_t base_raw, const std::string& name,
                           const std::vector<std::string>& trait_keys, std::string& err) {
    std::vector<uintptr_t> traits;
    if (!build_traits(base, source_sp, trait_keys, traits, err)) return false;
    if (!eng_invoke(0x1A45320UL, pointer, 0, 0, 0)) {
        err = "CSpecies destructor raised an exception";
        return false;
    }
    if (!eng_invoke(0x1FC3790UL, pointer, source_sp, 0, 0)) {
        err = "CSpecies copy constructor raised an exception";
        return false;
    }
    uint32_t br = base_raw;
    le_bridge_mem_write(pointer + 0x38, &br, 4);
    if (!name.empty()) set_species_names(pointer, name);
    if (!traits.empty()) {
        uintptr_t data = le_bridge_alloc(std::max<size_t>(4, traits.size() * 8));
        if (!data) {
            err = "alloc traits failed";
            return false;
        }
        for (size_t i = 0; i < traits.size(); i++) {
            uint64_t t = (uint64_t)traits[i];
            le_bridge_mem_write(data + (uintptr_t)i * 8, &t, 8);
        }
        uintptr_t arr = le_bridge_alloc(0x18);
        if (!arr) {
            err = "alloc trait array failed";
            return false;
        }
        uint64_t dp = (uint64_t)data;
        uint32_t cnt = (uint32_t)traits.size();
        le_bridge_mem_write(arr + 8, &dp, 8);
        le_bridge_mem_write(arr + 0x10, &cnt, 4);
        le_bridge_mem_write(arr + 0x14, &cnt, 4);
        if (!eng_invoke(0x1FBE060UL, pointer + 0x1B0, arr, 0, 0)) {
            err = "Failed to set traits on the species template";
            return false;
        }
    }
    return true;
}

const char* decision_alias(const std::string& key) {
    struct Alias { const char* k; const char* v; };
    static const Alias aliases[] = {
        {"luxuries", "decision_planet_luxuries_boost"},
        {"consumer_goods", "decision_planet_luxuries_boost"},
        {"food", "decision_planet_food_boost"},
        {"food_boost", "decision_planet_food_boost"},
        {"population_control", "decision_enact_population_control"},
        {"martial_law", "decision_declare_martial_law"},
        {"mastery_of_nature", "decision_mastery_of_nature"},
        {"consecrate_world", "decision_consecrated_worlds"},
    };
    for (const auto& a : aliases) if (key == a.k) return a.v;
    return nullptr;
}

ActionResult action_select_research(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t cid = 0, area = 0;
    std::string key;
    if (ps.size() != 3 || !param_u32(ps, 0, cid) || !param_u32(ps, 1, area) ||
        !param_str(ps, 2, key)) {
        return {1, "expected (country_id u32, area u32, tech_key str)"};
    }
    if (area > 2) return {1, "area must be 0..2"};
    uint32_t raw_id = 0;
    uintptr_t cptr = find_country(base, cid, &raw_id);
    if (!cptr) return {2, "country not found"};
    uint32_t cmd_country = raw_id & 0xFFFFFFU;
    uintptr_t cur = current_tech_ptr(cptr, (int)area);
    uintptr_t target = tech_ptr_by_key(base, key);
    if (!target) return {2, "unknown technology '" + key + "'"};
    if (cur && sstr(cur + 0x20) == key) {
        return {0, "already_researching"};
    }
    Cmd select("research_technology_command");
    if (!select.ok()) return {5, "research_technology_command unavailable"};
    std::string r;
    if (!select.set_num("country", (int64_t)cmd_country) ||
        !select.set_num("technology", (int64_t)target)) {
        return {5, "failed to set research command fields"};
    }
    if (!cur) {
        if (!select.valid(r)) {
            return {3, std::string("engine rejected research: ") + r};
        }
    }
    if (cur) {
        Cmd cancel("cancel_research_technology_command");
        if (!cancel.ok()) return {5, "cancel_research_technology_command unavailable"};
        std::string rc;
        if (!cancel.set_num("country", (int64_t)cmd_country) ||
            !cancel.set_num("technology", (int64_t)cur)) {
            return {5, "failed to set cancel command fields"};
        }
        if (!cancel.valid(rc)) {
            return {3, std::string("engine rejected cancel: ") + rc};
        }
        if (!cancel.post()) {
            return {5, cancel.last_error().empty() ? "cmd_post cancel failed" : cancel.last_error()};
        }
    }
    if (!select.post()) {
        return {5, select.last_error().empty() ? "cmd_post research failed" : select.last_error()};
    }
    g_state_rev.fetch_add(1);
    return {0, "ok"};
}

ActionResult action_cancel_research(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t cid = 0, area = 0;
    if (ps.size() != 2 || !param_u32(ps, 0, cid) || !param_u32(ps, 1, area)) {
        return {1, "expected (country_id u32, area u32)"};
    }
    if (area > 2) return {1, "area must be 0..2"};
    uint32_t raw_id = 0;
    uintptr_t cptr = find_country(base, cid, &raw_id);
    if (!cptr) return {2, "country not found"};
    uint32_t cmd_country = raw_id & 0xFFFFFFU;
    uintptr_t cur = current_tech_ptr(cptr, (int)area);
    if (!cur) return {2, "no active research in area"};
    Cmd cancel("cancel_research_technology_command");
    if (!cancel.ok()) return {5, "cancel_research_technology_command unavailable"};
    std::string reason;
    if (!cancel.set_num("country", (int64_t)cmd_country) ||
        !cancel.set_num("technology", (int64_t)cur)) {
        return {5, "failed to set cancel command fields"};
    }
    if (!cancel.valid(reason)) {
        return {3, std::string("engine rejected cancel: ") + reason};
    }
    if (!cancel.post()) {
        return {5, cancel.last_error().empty() ? "cmd_post cancel failed" : cancel.last_error()};
    }
    g_state_rev.fetch_add(1);
    return {0, "cancelled " + sstr(cur + 0x20)};
}

ActionResult action_toggle_edict(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t cid = 0, enabled = 0;
    std::string key;
    if (ps.size() != 3 || !param_u32(ps, 0, cid) || !param_str(ps, 1, key) ||
        !param_u32(ps, 2, enabled)) {
        return {1, "expected (country_id u32, edict_key str, enabled u32)"};
    }
    if (enabled > 1) return {1, "enabled must be 0 or 1"};
    return run_country_string_cmd(base, enabled ? "add_edict_command" : "remove_edict_command",
                                  "name", cid, key,
                                  enabled ? ("enabled " + key) : ("disabled " + key));
}

ActionResult action_set_council_agenda(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t cid = 0;
    std::string key;
    if (ps.size() != 2 || !param_u32(ps, 0, cid) || !param_str(ps, 1, key)) {
        return {1, "expected (country_id u32, agenda_key str)"};
    }
    return run_country_string_cmd(base, "set_council_agenda_command", "name", cid, key,
                                  "agenda set to " + key);
}

ActionResult action_activate_relic(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t cid = 0;
    std::string key;
    if (ps.size() != 2 || !param_u32(ps, 0, cid) || !param_str(ps, 1, key)) {
        return {1, "expected (country_id u32, relic_key str)"};
    }
    return run_country_string_cmd(base, "activate_relic_command", "relic", cid, key,
                                  "activated relic " + key);
}

ActionResult action_launch_council_agenda(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    if (ps.size() != 1 || !get_country(base, ps, &cp, &raw, &e))
        return err_res(1, "expected (country_id)");
    Cmd cmd("early_finish_agenda_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "there is no ready agenda to launch" : r);
    g_state_rev.fetch_add(1);
    return ok_res("agenda launched");
}

ActionResult action_adopt_tradition(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string key;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_str(ps, 1, key))
        return err_res(1, "expected (country_id, tradition_key)");
    uintptr_t typ = db_by_key(base, 0x572EFE0, key);
    if (!typ) return err_res(2, "unknown tradition '" + key + "'");
    Cmd cmd("activate_tradition_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("object", (int64_t)typ) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused tradition" : r);
    g_state_rev.fetch_add(1);
    return ok_res("tradition adopted");
}

ActionResult action_change_civics(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string add_s, rem_s;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, add_s) || !param_str(ps, 2, rem_s))
        return err_res(1, "expected (country_id, add_csv, remove_csv)");
    auto add = split_csv(add_s), rem = split_csv(rem_s);
    if (add.empty() && rem.empty()) return err_res(1, "Nothing to change: give add and/or remove");
    uintptr_t council = (uintptr_t)u64(cp + 0x18F0);
    if (!valid_ptr(council)) return err_res(2, "council object is null");
    uintptr_t cdata = (uintptr_t)u64(council + 0x28);
    uint32_t cn = u32(council + 0x30);
    std::vector<uintptr_t> civics;
    if (valid_ptr(cdata) && cn > 0 && cn < 64) {
        for (uint32_t i = 0; i < cn; i++) {
            uintptr_t p = (uintptr_t)u64(cdata + (uintptr_t)i * 8);
            if (valid_ptr(p)) civics.push_back(p);
        }
    }
    for (const auto& key : rem) {
        uintptr_t c = db_by_key(base, 0x572F130, key);
        if (!c) return err_res(2, "Civic '" + key + "' not found");
        auto it = std::find(civics.begin(), civics.end(), c);
        if (it == civics.end()) return err_res(2, "Civic '" + key + "' is not adopted");
        civics.erase(it);
    }
    for (const auto& key : add) {
        uintptr_t c = db_by_key(base, 0x572F130, key);
        if (!c) return err_res(2, "Civic '" + key + "' not found");
        if (std::find(civics.begin(), civics.end(), c) != civics.end())
            return err_res(2, "Civic '" + key + "' is already adopted");
        civics.push_back(c);
    }
    uint64_t cost = 0;
    for (auto c : civics) cost += u32(c + 0x48);
    uintptr_t pts_raw = 0;
    int64_t pts = 0;
    if (eng_invoke(0x2341E30UL, cp, 0, 0, 0, &pts_raw)) {
        pts = (int32_t)(pts_raw & 0xFFFFFFFFULL);
    }
    if ((int64_t)cost > pts)
        return err_res(3, "Not enough civic points: civics cost " + std::to_string(cost) +
                              ", empire has " + std::to_string(pts));
    uintptr_t authority = (uintptr_t)u64(council + 0x18);
    if (!valid_ptr(authority)) return err_res(2, "government authority is not readable");
    size_t bytes = std::max<size_t>(4, civics.size() * 8);
    uintptr_t data = le_bridge_alloc(bytes);
    if (!data) return err_res(5, "alloc failed");
    for (size_t i = 0; i < civics.size(); i++) {
        uint64_t p = (uint64_t)civics[i];
        le_bridge_mem_write(data + (uintptr_t)i * 8, &p, 8);
    }
    Cmd cmd("change_government");
    if (!cmd.ok()) return err_res(5, "change_government unavailable");
    uint64_t dp = (uint64_t)data;
    uint32_t sz = (uint32_t)civics.size();
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("government", (int64_t)authority) &&
                 cmd.raw_write(0x30, &dp, 8) && cmd.raw_write(0x38, &sz, 4) &&
                 cmd.raw_write(0x3C, &sz, 4);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, "Government change rejected" + (r.empty() ? "" : ": " + r));
    g_state_rev.fetch_add(1);
    return ok_res("Government reform posted");
}

ActionResult action_set_species_rights(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0; std::string category, right_value;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sid) || !param_str(ps, 2, category) ||
        !param_str(ps, 3, right_value))
        return err_res(1, "expected (country_id, species_id, category, right_value)");
    const RightCategory* cat = right_category(category);
    if (!cat) return err_res(1, "Invalid rights category: '" + category + "'");
    uintptr_t sp = 0;
    uint32_t raw_id = 0;
    if (!ref_lookup(base, "species", sid, &sp, &raw_id) || !sp)
        return err_res(2, "species not found");
    uintptr_t module = 0;
    if (!eng_invoke(0x235EA50UL, cp, 0, 0, 0, &module) || !valid_ptr(module))
        return err_res(2, "Species rights manager not found on country");
    uintptr_t new_type = db_by_key(base, cat->db_rva, right_value);
    if (!new_type) return err_res(2, "Right value '" + right_value + "' not found in catalog");
    uintptr_t cur = right_lookup_config(base, module, cp, raw_id, sp, 0);
    if (cat->changed) {
        uint32_t next_change = u32(cur + cat->changed);
        uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
        uint32_t cur_hour = valid_ptr(gs) ? u32(gs + 0xC0) : 0;
        if (next_change > 0 && cur_hour > 0 && cur_hour < next_change) {
            return err_res(3, "Rights category is on cooldown for " +
                                   std::to_string((next_change - cur_hour) / 24) + " more days");
        }
    }
    uintptr_t right_base = new_type + 0x40;
    uintptr_t pot = 0;
    if (!eng_invoke(0x1FF4DC0UL, right_base, cp, sp, 0, &pot) || !(pot & 0xFF))
        return err_res(3, "Right '" + right_value + "' is not available for this species");
    uintptr_t reason = make_cstring_obj();
    uintptr_t allowed = 0;
    if (!eng_invoke(0x1FF5180UL, right_base, cp, sp, reason, &allowed) || !(allowed & 0xFF)) {
        std::string why = reason ? read_cstring_obj(reason) : "";
        return err_res(3, "Right '" + right_value + "' is not allowed" +
                               (why.empty() ? "" : ": " + why));
    }
    uint8_t buf[0xC8];
    if (!rd(cur, buf, sizeof buf)) return err_res(5, "Failed to copy current rights buffer");
    uint64_t nt = (uint64_t)new_type;
    if (cat->field + 8 > sizeof buf) return err_res(5, "bad rights field");
    memcpy(buf + cat->field, &nt, 8);
    Cmd cmd("set_species_right_command");
    if (!cmd.ok()) return err_res(5, "set_species_right_command unavailable");
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("species", (int64_t)raw_id) &&
                 cmd.raw_write(0x28, buf, sizeof buf);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "Rights change rejected" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Species right modification dispatched");
}

ActionResult action_create_species_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t base_sp_id = 0; std::string name, traits_s;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, base_sp_id) || !param_str(ps, 2, name) || !param_str(ps, 3, traits_s))
        return err_res(1, "expected (country_id, base_species_id, name, traits_csv)");
    uintptr_t base_sp = 0;
    uint32_t raw_id = 0;
    if (!ref_lookup(base, "species", base_sp_id, &base_sp, &raw_id) || !base_sp)
        return err_res(2, "species not found");
    Cmd cmd("create_species_mod_template_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uintptr_t ptr = cmd.raw_ptr();
    uint8_t zero = 0;
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("species", (int64_t)raw_id) &&
                 (ptr && le_bridge_mem_write(ptr + 0x560, &zero, 1) == 1);
    uintptr_t reason = make_cstring_obj();
    (void)reason;
    std::string err;
    if (setok && !fill_template_species(base, ptr + 0x28, base_sp, raw_id, name,
                                        split_csv(traits_s), err))
        return err_res(3, err);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "Species template creation rejected" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Species template created");
}

ActionResult action_modify_species_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sp_id = 0; std::string name, traits_s;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sp_id) || !param_str(ps, 2, name) || !param_str(ps, 3, traits_s))
        return err_res(1, "expected (country_id, template_species_id, name, traits_csv)");
    uintptr_t sp = 0;
    uint32_t raw_id = 0;
    if (!ref_lookup(base, "species", sp_id, &sp, &raw_id) || !sp)
        return err_res(2, "species not found");
    uint32_t base_raw = u32(sp + 0x38);
    Cmd cmd("update_species_mod_template_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uintptr_t ptr = cmd.raw_ptr();
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("species", (int64_t)raw_id);
    std::string err;
    if (setok && !fill_template_species(base, ptr + 0x28, sp, base_raw, name,
                                        split_csv(traits_s), err))
        return err_res(3, err);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "Species template modification rejected" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Species template modified");
}

ActionResult action_delete_species_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sp_id = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sp_id))
        return err_res(1, "expected (country_id, species_id)");
    uintptr_t sp = 0;
    uint32_t raw_id = 0;
    if (!ref_lookup(base, "species", sp_id, &sp, &raw_id) || !sp)
        return err_res(2, "species not found");
    Cmd cmd("delete_species_mod_template_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("species", (int64_t)raw_id) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "Template cannot be deleted" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Species template deleted");
}

ActionResult action_apply_species_template(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sp_id = 0; std::string colony_csv;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sp_id) || !param_str(ps, 2, colony_csv))
        return err_res(1, "expected (country_id, template_species_id, colony_ids_csv)");
    uintptr_t sp = 0;
    uint32_t raw_id = 0;
    if (!ref_lookup(base, "species", sp_id, &sp, &raw_id) || !sp)
        return err_res(2, "species not found");
    uint32_t base_raw = u32(sp + 0x38);
    if (base_raw == 0xFFFFFFFFU || (base_raw & 0xFFFFFFU) == (raw_id & 0xFFFFFFU))
        base_raw = raw_id;
    std::vector<uint32_t> targets;
    if (!colony_csv.empty()) {
        auto toks = split_csv(colony_csv);
        for (const auto& t : toks) {
            uint32_t cid = (uint32_t)strtoul(t.c_str(), nullptr, 0);
            targets.push_back(ref_value(base, "colony", cid));
        }
    } else {
        uintptr_t data = (uintptr_t)u64(cp + 0x2690);
        uint32_t cnt = u32(cp + 0x2690 + 0xC);
        if (valid_ptr(data) && cnt > 0 && cnt < 1000) {
            std::vector<uint8_t> rawbytes((size_t)cnt * 4);
            if (rd(data, rawbytes.data(), rawbytes.size())) {
                for (uint32_t i = 0; i < cnt; i++) {
                    uint32_t v = 0;
                    memcpy(&v, rawbytes.data() + i * 4, 4);
                    if (v != 0xFFFFFFFFU) targets.push_back(v);
                }
            }
        }
    }
    if (targets.empty()) return err_res(2, "No colonies found to apply template to");
    uintptr_t pairs = le_bridge_alloc(targets.size() * 0x10);
    if (!pairs) return err_res(5, "alloc pairs failed");
    for (size_t i = 0; i < targets.size(); i++) {
        uint64_t vt = (uint64_t)(base + 0x520C510ULL);
        uint32_t br = base_raw;
        uint32_t cidv = targets[i];
        le_bridge_mem_write(pairs + (uintptr_t)i * 0x10, &vt, 8);
        le_bridge_mem_write(pairs + (uintptr_t)i * 0x10 + 8, &br, 4);
        le_bridge_mem_write(pairs + (uintptr_t)i * 0x10 + 12, &cidv, 4);
    }
    Cmd cmd("create_species_mod_special_project");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint64_t pp = (uint64_t)pairs;
    uint32_t cnt = (uint32_t)targets.size();
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("template_", (int64_t)raw_id) &&
                 cmd.raw_write(0x30, &pp, 8) && cmd.raw_write(0x38, &cnt, 4) &&
                 cmd.raw_write(0x3C, &cnt, 4);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "Species modification project rejected" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Species modification special project initiated");
}

ActionResult action_set_monthly_trade(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string resource, action; int64_t amount = 0, price_limit = 0, order_id = -1;
    uint32_t cancel = 0;
    if (ps.size() != 7 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, resource) || !param_str(ps, 2, action) ||
        !param_i64(ps, 3, amount) || !param_i64(ps, 4, price_limit) ||
        !param_u32(ps, 5, cancel) || !param_i64(ps, 6, order_id))
        return err_res(1, "expected (country_id, resource, action, amount, price_limit, cancel, order_id)");
    uintptr_t res_ptr = 0;
    uint32_t ttype = 0, ctry = 0, amt = 0, price = 0;
    int32_t oid = -1;
    const char* name = nullptr;
    if (cancel) {
        if (order_id < 0) return err_res(1, "cancel requires order_id");
        uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
        uintptr_t market = valid_ptr(gs) ? (uintptr_t)u64(gs + 0xAD8) : 0;
        if (!valid_ptr(market)) return err_res(2, "market pointer is null");
        uintptr_t data = (uintptr_t)u64(market + 0x50);
        uint32_t count = u32(market + 0x5C);
        if (!valid_ptr(data) || count == 0 || count > 4096)
            return err_res(2, "No monthly trade order with id " + std::to_string(order_id));
        bool found = false;
        uint32_t cid_lo = raw & 0xFFFFFFU;
        for (uint32_t i = 0; i < count; i++) {
            uintptr_t item = data + (uintptr_t)i * 0x30;
            uintptr_t trade = item + 0x08;
            if (u32(trade + 0x14) != cid_lo) continue;
            if (u32(item + 0x28) == (uint32_t)order_id) {
                res_ptr = (uintptr_t)u64(trade + 0x08);
                ttype = u32(trade + 0x10);
                ctry = u32(trade + 0x14);
                amt = (uint32_t)i32(item + 0x20);
                price = (uint32_t)i32(item + 0x24);
                oid = i32(item + 0x28);
                found = true;
                break;
            }
        }
        if (!found) return err_res(2, "No monthly trade order with id " + std::to_string(order_id));
        name = "remove_monthly_trade_command";
    } else {
        if (resource.empty()) return err_res(1, "Resource key is required");
        if (amount <= 0) return err_res(1, "amount must be positive");
        res_ptr = resource_ptr_by_key(base, resource);
        if (!res_ptr) return err_res(2, "Resource '" + resource + "' not found");
        std::string act = lower_ascii(action.empty() ? "buy" : action);
        if (act != "buy" && act != "sell") return err_res(1, "action must be buy or sell");
        ttype = act == "buy" ? 0 : 1;
        ctry = raw & 0xFFFFFFU;
        amt = (uint32_t)amount;
        price = (uint32_t)price_limit;
        oid = -1;
        name = "add_monthly_trade_command";
    }
    Cmd cmd(name);
    if (!cmd.ok()) return err_res(5, "monthly trade command unavailable");
    uint64_t rp = (uint64_t)res_ptr;
    int32_t a32 = (int32_t)amt, p32 = (int32_t)price;
    bool setok = cmd.raw_write(0x30, &rp, 8) && cmd.raw_write(0x38, &ttype, 4) &&
                 cmd.raw_write(0x3C, &ctry, 4) && cmd.raw_write(0x40, &a32, 4) &&
                 cmd.raw_write(0x44, &p32, 4) && cmd.raw_write(0x48, &oid, 4);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused monthly trade order" : r);
    g_state_rev.fetch_add(1);
    return ok_res(cancel ? "monthly trade order removed" : "monthly trade order created");
}

ActionResult action_market_trade(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string res, act; int64_t units = -1;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, res) || !param_str(ps, 2, act) || !param_i64(ps, 3, units))
        return err_res(1, "expected (country_id, resource, action, units)");
    act = lower_ascii(act);
    if (act != "buy" && act != "sell") return err_res(1, "action must be buy or sell");
    uintptr_t rp = resource_ptr_by_key(base, res);
    if (!rp) return err_res(2, "unknown tradable resource '" + res + "'");
    long long batches = 1;
    if (units > 0) {
        batches = (units + 50) / 100;
        if (batches < 1) batches = 1;
    }
    Cmd cmd(act == "buy" ? "market_buy_resource_command" : "market_sell_resource_command");
    if (!cmd.ok()) return err_res(5, "market command unavailable");
    uint64_t rp64 = (uint64_t)rp;
    uint32_t side = act == "buy" ? 0 : 1;
    uint32_t cc = raw & 0xFFFFFFU;
    bool setok = cmd.raw_write(40, &rp64, 8) && cmd.raw_write(48, &side, 4) &&
                 cmd.raw_write(52, &cc, 4) && cmd.set_num("multiplier", batches);
    std::string reason;
    if (!setok || !cmd.valid(reason) || !cmd.post())
        return err_res(3, reason.empty() ? "engine refused trade" : reason);
    g_state_rev.fetch_add(1);
    return ok_res("trade ordered");
}

ActionResult action_enact_planetary_decision(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string dkey;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, dkey))
        return err_res(1, "expected (country_id, planet_id, decision_key)");
    if (!planet_ptr(base, pid)) return err_res(2, "planet not found");
    uintptr_t db = u64(base + 0x572EFB8);
    uintptr_t arr = valid_ptr(db) ? (uintptr_t)u64(db + 0x50) : 0;
    uint32_t n = valid_ptr(db) ? u32(db + 0x5C) : 0;
    if (!valid_ptr(arr) || n == 0 || n >= 4096)
        return err_res(2, "Decisions database not found or empty");
    std::string norm = dkey;
    if (const char* al = decision_alias(dkey)) norm = al;
    uintptr_t target = 0;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t dec = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(dec)) continue;
        std::string k = sstr(dec + 0x20);
        if (k == norm || k == dkey) {
            target = dec;
            break;
        }
    }
    if (!target) return err_res(2, "Decision not found in database: " + dkey);
    Cmd cmd("enact_decision_planet_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("decision", (int64_t)target) &&
                 cmd.set_num("carrier", (int64_t)pid) &&
                 cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU));
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "Decision cannot be enacted" : r);
    g_state_rev.fetch_add(1);
    return ok_res("decision enacted");
}

ActionResult action_set_situation_approach(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0; std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sid) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, situation_id, approach_key)");
    Cmd cmd("set_situation_approach_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("situation", (int64_t)(sid & 0xFFFFFFU)) ||
        !cmd.set_str("key", key) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("approach set");
}

}  // namespace

void register_research_actions(ActionRegistry& reg) {
    reg.add({1, "select_research", "Select a research technology for an empire research area",
         {{"country_id", 0}, {"area", 0}, {"tech_key", 2}}, action_select_research});
    reg.add({2, "cancel_research", "Cancel active research in an area",
         {{"country_id", 0}, {"area", 0}}, action_cancel_research});
    reg.add({3, "toggle_edict", "Enable or disable an edict",
         {{"country_id", 0}, {"edict_key", 2}, {"enabled", 0}}, action_toggle_edict});
    reg.add({4, "set_council_agenda", "Set the active council agenda",
         {{"country_id", 0}, {"agenda_key", 2}}, action_set_council_agenda});
    reg.add({5, "activate_relic", "Activate a relic",
         {{"country_id", 0}, {"relic_key", 2}}, action_activate_relic});
    reg.add({10, "set_situation_approach", "Set situation approach",
             {{"country_id", 0}, {"situation_id", 0}, {"approach_key", 2}},
             action_set_situation_approach});
    reg.add({33, "launch_council_agenda", "Launch ready council agenda",
             {{"country_id", 0}}, action_launch_council_agenda});
    reg.add({34, "market_trade", "Buy/sell resource",
             {{"country_id", 0}, {"resource", 2}, {"action", 2}, {"units", 1}},
             action_market_trade});
    reg.add({36, "adopt_tradition", "Adopt tradition",
             {{"country_id", 0}, {"tradition_key", 2}}, action_adopt_tradition});
    reg.add({43, "change_civics", "Change government civics",
             {{"country_id", 0}, {"add", 2}, {"remove", 2}}, action_change_civics});
    reg.add({44, "set_species_rights", "Change species rights",
             {{"country_id", 0}, {"species_id", 0}, {"category", 2}, {"right_value", 2}},
             action_set_species_rights});
    reg.add({45, "create_species_template", "Create species template",
             {{"country_id", 0}, {"base_species_id", 0}, {"name", 2}, {"traits", 2}},
             action_create_species_template});
    reg.add({46, "modify_species_template", "Modify species template",
             {{"country_id", 0}, {"template_species_id", 0}, {"name", 2}, {"traits", 2}},
             action_modify_species_template});
    reg.add({47, "delete_species_template", "Delete species template",
             {{"country_id", 0}, {"species_id", 0}}, action_delete_species_template});
    reg.add({48, "apply_species_template", "Apply species template to colonies",
             {{"country_id", 0}, {"template_species_id", 0}, {"colony_ids", 2}},
             action_apply_species_template});
    reg.add({49, "set_monthly_trade", "Create/remove monthly trade order",
             {{"country_id", 0}, {"resource", 2}, {"action", 2}, {"amount", 1},
              {"price_limit", 1}, {"cancel", 0}, {"order_id", 1}}, action_set_monthly_trade});
    reg.add({50, "enact_planetary_decision", "Enact planetary decision",
             {{"country_id", 0}, {"planet_id", 0}, {"decision_key", 2}},
             action_enact_planetary_decision});
}

}  // namespace le
