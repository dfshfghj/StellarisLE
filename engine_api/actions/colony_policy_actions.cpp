#include "engine/actions.hpp"

#include <stdint.h>
#include <string>
#include <utility>
#include <vector>

#include "actions/action_util.hpp"
#include "engine/memory.hpp"
#include "engine/state.hpp"

namespace le {
namespace {

struct DbEntry {
    uintptr_t ptr = 0;
    std::string key;
};

std::vector<DbEntry> db_entries(uintptr_t base, uint32_t rva, uint32_t key_off) {
    std::vector<DbEntry> out;
    uintptr_t db = (uintptr_t)u64(base + rva);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = (uintptr_t)u64(db + 0x50);
    uint32_t n = u32(db + 0x5C);
    if (!valid_ptr(arr) || n == 0 || n > 20000) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        std::string k = sstr(p + key_off);
        if (!k.empty()) out.push_back({p, std::move(k)});
    }
    return out;
}

uintptr_t find_db_entry(uintptr_t base, uint32_t rva, uint32_t key_off,
                        const std::string& key) {
    for (const auto& e : db_entries(base, rva, key_off)) {
        if (e.key == key) return e.ptr;
    }
    return 0;
}

std::vector<DbEntry> policy_options(uintptr_t group) {
    std::vector<DbEntry> out;
    if (!valid_ptr(group)) return out;
    uintptr_t arr = (uintptr_t)u64(group + 0x2C0);
    uint32_t n = u32(group + 0x2CC);
    if (!valid_ptr(arr) || n == 0 || n > 256) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        std::string k = sstr(p + 0x20);
        if (!k.empty()) out.push_back({p, std::move(k)});
    }
    return out;
}

ActionResult action_set_colony_designation(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0;
    std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, planet_id, designation_key)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uintptr_t designation = find_db_entry(base, 0x572EDA0, 0x20, key);
    if (!designation) return err_res(2, "unknown colony designation '" + key + "'");
    Cmd cmd("set_colony_type_command");
    std::string r;
    if (!cmd.ok() ||
        !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("designation", (int64_t)designation) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused designation change" : r);
    g_state_rev.fetch_add(1);
    return ok_res("colony designation set to " + key);
}

ActionResult action_set_policy(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string pkey, okey;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, pkey) || !param_str(ps, 2, okey))
        return err_res(1, "expected (country_id, policy_key, option_key)");
    uintptr_t group = find_db_entry(base, 0x572F030, 0x20, pkey);
    if (!group) return err_res(2, "unknown policy group '" + pkey + "'");
    uintptr_t option = 0;
    for (const auto& o : policy_options(group)) {
        if (o.key == okey) {
            option = o.ptr;
            break;
        }
    }
    if (!option) return err_res(2, "unknown policy option '" + okey + "' for " + pkey);
    Cmd cmd("add_policy_command");
    std::string r;
    if (!cmd.ok() ||
        !cmd.set_num("policy", (int64_t)group) ||
        !cmd.set_num("option", (int64_t)option) ||
        !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused policy change" : r);
    g_state_rev.fetch_add(1);
    return ok_res("policy " + pkey + " set to " + okey);
}

}  // namespace

void register_colony_policy_actions(ActionRegistry& reg) {
    reg.add({66, "set_colony_designation", "Set colony designation",
             {{"country_id", 0}, {"planet_id", 0}, {"designation_key", 2}},
             action_set_colony_designation});
    reg.add({67, "set_policy", "Set empire policy",
             {{"country_id", 0}, {"policy_key", 2}, {"option_key", 2}},
             action_set_policy});
}

}  // namespace le
