#include "engine/actions.hpp"

#include <stdint.h>
#include <pthread.h>

#include <algorithm>
#include <cstring>
#include <string>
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

constexpr uint32_t RVA_BOMBARDMENT_STANCE_DB = 0x572EDA8;
constexpr uint32_t RVA_ASCENSION_PERK_DB = 0x572F110;

uintptr_t db_lookup_key_object(uintptr_t base, uint32_t db_rva, const std::string& key) {
    uintptr_t db = (uintptr_t)u64(base + db_rva);
    if (!valid_ptr(db)) return 0;
    uintptr_t arr = (uintptr_t)u64(db + 0x50);
    uint32_t n = u32(db + 0x5C);
    if (!valid_ptr(arr) || n == 0 || n > 20000) return 0;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        if (sstr(p + 0x20) == key) return p;
    }
    return 0;
}

ActionResult action_resettle_population(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pop_id = 0, planet_id = 0;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pop_id) || !param_u32(ps, 2, planet_id))
        return err_res(1, "expected (country_id, pop_id, target_planet_id)");
    uintptr_t p = planet_ptr(base, planet_id);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "target planet has no colony");
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) return err_res(2, "target colony not found");
    uintptr_t popobj = 0;
    uint32_t popraw = 0;
    if (!ref_lookup(base, "popgroup", pop_id, &popobj, &popraw) || !popobj)
        return err_res(2, "pop group not found");
    uint32_t crawl = u32(cobj + 0x10);
    Cmd cmd("resettle_pop_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("pop", (int64_t)popraw) ||
        !cmd.set_num("target", (int64_t)crawl) ||
        !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("pop resettlement ordered");
}

ActionResult action_research_anomaly(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, planet_id, queue)");
    Cmd cmd("research_anomaly_command");
    std::string r;
    // EQueueMode: 2 clears existing orders (replace); 0/1 append.
    uint32_t mode = queue ? 0 : 2;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("planet", (int64_t)ref_value(base, "planet", pid)) ||
        !cmd.set_num("queue", (int64_t)mode) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("anomaly research ordered");
}

ActionResult action_research_special_project(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    int64_t project_id = -1;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_i64(ps, 1, project_id) || project_id < 0)
        return err_res(1, "expected (country_id, project_id)");
    Cmd cmd("research_special_project_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("project", project_id) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("special project research ordered");
}

ActionResult action_cancel_research_special_project(uintptr_t base,
                                                   const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    int64_t project_id = -1;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_i64(ps, 1, project_id) || project_id < 0)
        return err_res(1, "expected (country_id, project_id)");
    Cmd cmd("cancel_research_special_project_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("project", project_id) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("special project research cancelled");
}

ActionResult action_fly_fleet_to_coordinates(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, sid = 0, queue = 0, front = 0;
    int64_t x = 0, y = 0;
    if (ps.size() != 7 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, sid) ||
        !param_i64(ps, 3, x) || !param_i64(ps, 4, y) ||
        !param_u32(ps, 5, queue) || !param_u32(ps, 6, front))
        return err_res(1, "expected (country_id, fleet_id, system_id, x, y, queue, queue_to_front)");
    uint32_t sref = ref_value(base, "system", sid);
    if (sref == 0xFFFFFFU) return err_res(2, "system not found");
    Cmd cmd("fleet_fly_to_coordinates");
    std::string r;
    uint8_t q = queue ? 1 : 0, qf = front ? 1 : 0;
    bool setok = cmd.ok() &&
        cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) &&
        cmd.set_num("queue", (int64_t)q) && cmd.set_num("queue_to_front", (int64_t)qf);
    // Coordinate lives at command+32: x at +8, y at +0x10, origin ref at +0x20.
    if (setok) setok = cmd.raw_write(40, &x, 8) && cmd.raw_write(48, &y, 8) &&
                       cmd.raw_write(64, &sref, 4);
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("fly-to-coordinates ordered");
}

ActionResult action_merge_fleets(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::vector<uint32_t> ids;
    uint32_t mia = 0, cancel = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32_array(ps, 1, ids) || !param_u32(ps, 2, mia) || !param_u32(ps, 3, cancel))
        return err_res(1, "expected (country_id, fleet_ids, mia_reinforce, cancel_orders)");
    if (ids.empty()) return err_res(1, "fleet_ids is required");
    std::vector<uint32_t> refs;
    for (uint32_t f : ids) {
        uint32_t rv = ref_value(base, "fleet", f);
        if (rv != 0xFFFFFFU) refs.push_back(rv);
    }
    if (refs.empty()) return err_res(2, "no valid fleets");
    Cmd cmd("merge_fleets_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint8_t mv = mia ? 1 : 0, cv = cancel ? 1 : 0;
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 set_ref_array(cmd, 40, refs) &&
                 cmd.raw_write(56, &mv, 1) && cmd.raw_write(57, &cv, 1);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("fleets merged");
}

ActionResult action_set_fleet_ground_support_stance(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0; std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, fleet_id, stance_key)");
    uintptr_t stance = db_lookup_key_object(base, RVA_BOMBARDMENT_STANCE_DB, key);
    if (!stance) return err_res(2, "unknown ground support stance '" + key + "'");
    Cmd cmd("set_fleet_ground_support_stance_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("ground_support_stance", (int64_t)stance) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("ground support stance set");
}

ActionResult action_hire_and_assign_leader(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t lid = 0, at = 0, tid = 0xFFFFFFFFU, rc = 1;
    if (ps.size() < 4 || ps.size() > 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, lid) || !param_u32(ps, 2, at))
        return err_res(1, "expected (country_id, leader_id, assignment_type, target_id, reset_cooldown)");
    param_u32(ps, 3, tid);
    if (ps.size() == 5) param_u32(ps, 4, rc);
    int kind = 0;
    switch (at) {
        case 1: case 2: case 3: case 6: kind = 9; break;
        case 8: kind = 4; break;
        default: return err_res(1, "assignment_type must be 1, 2, 3, 6 or 8");
    }
    Cmd cmd("hire_and_assign_leader");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint8_t loc[16] = {0};
    loc[0] = (uint8_t)at;
    memcpy(loc + 4, &kind, 4);
    memcpy(loc + 8, &tid, 4);
    uint32_t lraw = ref_value(base, "leader", lid);
    uint8_t rcb = rc ? 1 : 0;
    std::string r;
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("leader", (int64_t)lraw) &&
                 cmd.raw_write(36, loc, sizeof loc) &&
                 cmd.raw_write(52, &rcb, 1);
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("leader hired and assigned");
}

ActionResult action_return_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::vector<uint32_t> ids;
    uint32_t queue = 0;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32_array(ps, 1, ids) || !param_u32(ps, 2, queue))
        return err_res(1, "expected (country_id, fleet_ids, queue)");
    if (ids.empty()) return err_res(1, "fleet_ids is required");
    std::vector<uint32_t> refs;
    for (uint32_t f : ids) {
        uint32_t rv = ref_value(base, "fleet", f);
        if (rv != 0xFFFFFFU) refs.push_back(rv);
    }
    if (refs.empty()) return err_res(2, "no valid fleets");
    uintptr_t order = le_bridge_alloc(0x30);
    if (!order) return err_res(5, "out of memory");
    if (!eng_invoke(0x29b1660UL, order, 0, 0, 0, nullptr))
        return err_res(5, "return order constructor failed");
    Cmd cmd("queue_fleets_order_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint64_t op = (uint64_t)order;
    uint8_t qmode = queue ? 1 : 2;
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 set_ref_array(cmd, 40, refs) &&
                 cmd.raw_write(28, &qmode, 1) &&
                 cmd.raw_write(64, &op, 8);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("return order queued");
}

ActionResult action_activate_ascension_perk(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string key;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_str(ps, 1, key))
        return err_res(1, "expected (country_id, perk_key)");
    uintptr_t perk = db_lookup_key_object(base, RVA_ASCENSION_PERK_DB, key);
    if (!perk) return err_res(2, "unknown ascension perk '" + key + "'");
    Cmd cmd("activate_ascension_perk_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("object", (int64_t)perk) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("ascension perk activated");
}

}  // namespace

void register_extra_actions(ActionRegistry& reg) {
    reg.add({68, "resettle_population", "Resettle pop group to another colony",
             {{"country_id", 0}, {"pop_id", 0}, {"target_planet_id", 0}},
             action_resettle_population});
    reg.add({69, "research_anomaly", "Order anomaly research at a planet",
             {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 0}},
             action_research_anomaly});
    reg.add({70, "research_special_project", "Research a country special project",
             {{"country_id", 0}, {"project_id", 1}}, action_research_special_project});
    reg.add({71, "fly_fleet_to_coordinates",
             "Move fleet to system coordinates",
             {{"country_id", 0}, {"fleet_id", 0}, {"system_id", 0}, {"x", 1},
              {"y", 1}, {"queue", 0}, {"queue_to_front", 0}},
             action_fly_fleet_to_coordinates});
    reg.add({72, "merge_fleets", "Merge fleets into one",
             {{"country_id", 0}, {"fleet_ids", 3}, {"mia_reinforce", 0},
              {"cancel_orders", 0}}, action_merge_fleets});
    reg.add({73, "set_fleet_ground_support_stance",
             "Set fleet ground support (bombardment) stance",
             {{"country_id", 0}, {"fleet_id", 0}, {"stance_key", 2}},
             action_set_fleet_ground_support_stance});
    reg.add({74, "hire_and_assign_leader", "Hire and assign a leader",
             {{"country_id", 0}, {"leader_id", 0}, {"assignment_type", 0},
              {"target_id", 0}, {"reset_cooldown", 0}},
             action_hire_and_assign_leader});
    reg.add({75, "activate_ascension_perk", "Activate an ascension perk",
             {{"country_id", 0}, {"perk_key", 2}}, action_activate_ascension_perk});
    reg.add({76, "return_fleet", "Order fleets to return to a friendly base",
             {{"country_id", 0}, {"fleet_ids", 3}, {"queue", 0}}, action_return_fleet});
    reg.add({93, "cancel_research_special_project",
             "Cancel research on a country special project",
             {{"country_id", 0}, {"project_id", 1}},
             action_cancel_research_special_project});
}

}  // namespace le
