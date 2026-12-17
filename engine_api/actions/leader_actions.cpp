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

ActionResult action_hire_leader(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t candidate = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, candidate))
        return e.code ? e : err_res(1, "expected (country_id, candidate_id)");
    Cmd cmd("hire_leader");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("leader", (int64_t)(candidate & 0xFFFFFFU)) || !cmd.valid(r) ||
        !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("hired");
}

ActionResult action_dismiss_leader(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t lid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, lid))
        return e.code ? e : err_res(1, "expected (country_id, leader_id)");
    Cmd cmd("fire_leader_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("leader", (int64_t)(lid & 0xFFFFFFU)) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("dismissed");
}

ActionResult action_assign_leader(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t lid = 0, at = 0, tid = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, lid) || !param_u32(ps, 2, at) || !param_u32(ps, 3, tid))
        return err_res(1, "expected (country_id, leader_id, assignment_type, target_id)");
    int kind = 0;
    switch (at) {
        case 1: case 2: case 3: case 6: kind = 9; break;
        case 8: kind = 4; break;
        default: return err_res(1, "assignment_type must be 1, 2, 3, 6 or 8");
    }
    Cmd cmd("assign_leader_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint8_t loc[12] = {0};
    loc[0] = (uint8_t)at;
    memcpy(loc + 4, &kind, 4);
    memcpy(loc + 8, &tid, 4);
    uint32_t lraw = ref_value(base, "leader", lid);
    std::string r;
    if (!cmd.set_num("leader", (int64_t)lraw) || !cmd.set_bytes("location", loc, sizeof loc) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("assigned");
}

ActionResult action_select_leader_trait(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t lid = 0; std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, lid) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, leader_id, trait_key)");
    Cmd cmd("add_trait_from_pool_command");
    std::string r;
    uint32_t lraw = ref_value(base, "leader", lid);
    if (!cmd.ok() || !cmd.set_num("leader", (int64_t)lraw) ||
        !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_str("trait", key) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("trait selected");
}

}  // namespace

void register_leader_actions(ActionRegistry& reg) {
    reg.add({6, "hire_leader", "Hire leader",
             {{"country_id", 0}, {"candidate_id", 0}}, action_hire_leader});
    reg.add({7, "dismiss_leader", "Dismiss leader",
             {{"country_id", 0}, {"leader_id", 0}}, action_dismiss_leader});
    reg.add({8, "assign_leader", "Assign leader",
             {{"country_id", 0}, {"leader_id", 0}, {"assignment_type", 0}, {"target_id", 0}},
             action_assign_leader});
    reg.add({9, "select_leader_trait", "Select leader trait",
             {{"country_id", 0}, {"leader_id", 0}, {"trait_key", 2}},
             action_select_leader_trait});
}

}  // namespace le
