#include "engine/actions.hpp"

#include <stdint.h>

#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include "actions/action_util.hpp"
#include "engine/memory.hpp"
#include "engine/state.hpp"

namespace le {
namespace {

bool resolve_colony_planet(uintptr_t base, uint32_t planet_id, uintptr_t* out_planet,
                           uintptr_t* out_colony, uint32_t* out_colony_id,
                           ActionResult* err) {
    uintptr_t p = planet_ptr(base, planet_id);
    if (!p) {
        *err = err_res(2, "planet not found");
        return false;
    }
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) {
        *err = err_res(2, "planet has no colony");
        return false;
    }
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) {
        *err = err_res(2, "colony object not found");
        return false;
    }
    if (out_planet) *out_planet = p;
    if (out_colony) *out_colony = cobj;
    if (out_colony_id) *out_colony_id = colony;
    return true;
}

// Buildings are stored in CZone::buildings as TPdxRef<CBuilding> handles.
// The public action API uses the low 24-bit object id; native commands need
// the complete handle including its version byte.
bool find_colony_building(uintptr_t base, uintptr_t cobj, uint32_t building_id,
                          uint32_t* out_handle) {
    uint32_t want = building_id & 0xFFFFFFU;
    auto zones = colony_zones(base, cobj);
    for (const auto& z : zones) {
        uintptr_t bdata = (uintptr_t)u64(z.zobj + 0x1A8);
        uint32_t bn = u32(z.zobj + 0x1B4);
        if (!valid_ptr(bdata) || bn == 0 || bn >= 256) continue;
        std::vector<uint8_t> raw((size_t)bn * 4);
        if (!rd(bdata, raw.data(), raw.size())) continue;
        for (uint32_t i = 0; i < bn; i++) {
            uint32_t h = 0;
            memcpy(&h, raw.data() + i * 4, 4);
            if (h == 0xFFFFFFFFU) continue;
            if ((h & 0xFFFFFFU) == want) {
                if (out_handle) *out_handle = h;
                return true;
            }
        }
    }
    return false;
}

bool find_colony_job(uintptr_t base, uintptr_t cobj, const std::string& key,
                     uint32_t* out_handle, uintptr_t* out_type) {
    std::string want = lower_ascii(key);
    if (want.rfind("job_", 0) == 0) want = want.substr(4);
    std::vector<std::pair<uintptr_t, uintptr_t>> jobs;
    colony_jobs(base, cobj, jobs);
    for (const auto& j : jobs) {
        uintptr_t jt = j.second;
        if (valid_ptr(jt) && lower_ascii(sstr(jt + 0x20)) == want) {
            if (out_handle) *out_handle = (uint32_t)j.first;
            if (out_type) *out_type = jt;
            return true;
        }
    }
    return false;
}

ActionResult building_command(uintptr_t base, const std::vector<Param>& ps,
                              const char* command_name, const char* what) {
    uintptr_t cp;
    uint32_t raw;
    ActionResult e;
    uint32_t pid = 0, bid = 0;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_u32(ps, 2, bid))
        return err_res(1, std::string("expected (country_id, planet_id, building_id)"));
    uintptr_t cobj = 0;
    uint32_t colony = 0;
    if (!resolve_colony_planet(base, pid, nullptr, &cobj, &colony, &e)) return e;
    uint32_t bhandle = 0;
    if (!find_colony_building(base, cobj, bid, &bhandle))
        return err_res(2, "building is not in any zone of planet");
    Cmd cmd(command_name);
    if (!cmd.ok()) return err_res(5, "command unavailable");
    std::string r;
    if (!cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.set_num("building", (int64_t)bhandle) ||
        !cmd.set_num("building_owner", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? std::string("engine refused to ") + what : r);
    g_state_rev.fetch_add(1);
    return ok_res(what);
}

ActionResult action_downgrade_building(uintptr_t base, const std::vector<Param>& ps) {
    return building_command(base, ps, "downgrade_building_command", "building downgraded");
}

ActionResult action_destroy_building(uintptr_t base, const std::vector<Param>& ps) {
    return building_command(base, ps, "destroy_building_command", "building destroyed");
}

ActionResult action_toggle_building_enabled(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp;
    uint32_t raw;
    ActionResult e;
    uint32_t pid = 0, bid = 0;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_u32(ps, 2, bid))
        return err_res(1, "expected (country_id, planet_id, building_id)");
    uintptr_t cobj = 0;
    uint32_t colony = 0;
    if (!resolve_colony_planet(base, pid, nullptr, &cobj, &colony, &e)) return e;
    uint32_t bhandle = 0;
    if (!find_colony_building(base, cobj, bid, &bhandle))
        return err_res(2, "building is not in any zone of planet");
    Cmd cmd("toggle_building_enabled_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    std::string r;
    if (!cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.set_num("building", (int64_t)bhandle) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused to toggle building" : r);
    g_state_rev.fetch_add(1);
    return ok_res("building enabled state toggled");
}

ActionResult action_set_job_automated_workforce_limit(uintptr_t base,
                                                       const std::vector<Param>& ps) {
    uintptr_t cp;
    uint32_t raw;
    ActionResult e;
    uint32_t pid = 0;
    std::string key;
    int64_t limit = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key) || !param_i64(ps, 3, limit))
        return err_res(1, "expected (country_id, planet_id, job_key, limit)");
    uintptr_t cobj = 0;
    if (!resolve_colony_planet(base, pid, nullptr, &cobj, nullptr, &e)) return e;
    uint32_t handle = 0;
    if (!find_colony_job(base, cobj, key, &handle, nullptr))
        return err_res(2, "job '" + key + "' not found on colony");
    Cmd cmd("change_job_automated_workforce_limit_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    std::string r;
    if (!cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("job", (int64_t)(handle & 0xFFFFFFU)) ||
        !cmd.set_num("amount", (int64_t)(limit * 100000)) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused automated workforce limit" : r);
    g_state_rev.fetch_add(1);
    return ok_res("automated workforce limit set");
}

ActionResult action_set_job_favorite(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp;
    uint32_t raw;
    ActionResult e;
    uint32_t pid = 0, enabled = 0;
    std::string key;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key) || !param_u32(ps, 3, enabled))
        return err_res(1, "expected (country_id, planet_id, job_key, enabled)");
    uintptr_t cobj = 0;
    uint32_t colony = 0;
    if (!resolve_colony_planet(base, pid, nullptr, &cobj, &colony, &e)) return e;
    uint32_t handle = 0;
    uintptr_t job_type = 0;
    if (!find_colony_job(base, cobj, key, &handle, &job_type))
        return err_res(2, "job '" + key + "' not found on colony");
    bool want = enabled != 0;
    bool is_favorite = false;
    uintptr_t category = (uintptr_t)u64(job_type + 0xA90);
    if (valid_ptr(category)) {
        uintptr_t fav = 0;
        if (eng_invoke(0x288A2D0UL, cobj, category, 0, 0, &fav))
            is_favorite = (fav == job_type);
    }
    if (is_favorite == want)
        return ok_res(want ? "job already prioritized" : "job already not prioritized");
    Cmd cmd("set_favorite_job_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    std::string r;
    if (!cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.set_num("job", (int64_t)job_type) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused job priority change" : r);
    g_state_rev.fetch_add(1);
    return ok_res(want ? "job prioritized" : "job priority cleared");
}

ActionResult action_assign_governor(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp;
    uint32_t raw;
    ActionResult e;
    uint32_t pid = 0, lid = 0;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_u32(ps, 2, lid))
        return err_res(1, "expected (country_id, planet_id, leader_id)");
    uint32_t colony = 0;
    if (!resolve_colony_planet(base, pid, nullptr, nullptr, &colony, &e)) return e;
    uintptr_t leader = 0;
    uint32_t leader_raw = 0xFFFFFFU;
    if (!ref_lookup(base, "leader", lid, &leader, &leader_raw) || !leader)
        return err_res(2, "leader not found");
    Cmd cmd("assign_leader_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint8_t loc[12] = {0};
    uint32_t kind = 9;
    uint32_t colony_ref = ref_value(base, "colony", colony);
    loc[0] = 1;  // governor
    memcpy(loc + 4, &kind, 4);
    memcpy(loc + 8, &colony_ref, 4);
    std::string r;
    if (!cmd.set_num("leader", (int64_t)leader_raw) ||
        !cmd.set_bytes("location", loc, sizeof loc) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused governor assignment" : r);
    g_state_rev.fetch_add(1);
    return ok_res("governor assigned");
}

}  // namespace

void register_colony_actions(ActionRegistry& reg) {
    reg.add({77, "downgrade_building", "Downgrade colony building",
             {{"country_id", 0}, {"planet_id", 0}, {"building_id", 0}},
             action_downgrade_building});
    reg.add({78, "destroy_building", "Destroy colony building",
             {{"country_id", 0}, {"planet_id", 0}, {"building_id", 0}},
             action_destroy_building});
    reg.add({79, "toggle_building_enabled", "Toggle colony building enabled state",
             {{"country_id", 0}, {"planet_id", 0}, {"building_id", 0}},
             action_toggle_building_enabled});
    reg.add({80, "set_job_automated_workforce_limit",
             "Set job automated workforce limit",
             {{"country_id", 0}, {"planet_id", 0}, {"job_key", 2}, {"limit", 1}},
             action_set_job_automated_workforce_limit});
    reg.add({81, "set_job_favorite", "Explicitly prioritize or clear a colony job",
             {{"country_id", 0}, {"planet_id", 0}, {"job_key", 2}, {"enabled", 0}},
             action_set_job_favorite});
    reg.add({82, "assign_governor", "Assign a governor to a colony",
             {{"country_id", 0}, {"planet_id", 0}, {"leader_id", 0}},
             action_assign_governor});
}

}  // namespace le