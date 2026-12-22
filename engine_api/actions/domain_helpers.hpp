// Shared helpers for domain-specific action modules (4.5.2).
#ifndef LE_ACTIONS_DOMAIN_HELPERS_HPP
#define LE_ACTIONS_DOMAIN_HELPERS_HPP

#include <stdint.h>
#include <stdlib.h>

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "actions/action_util.hpp"
#include "engine/actions.hpp"
#include "engine/execution.hpp"
#include "engine/memory.hpp"
#include "engine/protocol.hpp"
#include "engine/state.hpp"
#include "le_bridge_api.h"

namespace le {
namespace {

constexpr uint32_t RVA_GS = 0x5733568;
constexpr uint32_t DB_DIPLO_ACTION_TYPE = 0x572EFC8;
constexpr uint32_t DB_ESPIONAGE_OPERATION_TYPE = 0x572F220;
constexpr uint32_t DB_RESOLUTION_TYPE = 0x572EFF0;
constexpr uint32_t DB_ARTIFACT_ACTIONS = 0x572F1B8;
constexpr uint32_t DB_ASTRAL_ACTIONS = 0x572F1C0;
constexpr uint32_t DB_STARBASE_BUILDING = 0x572F160;
constexpr uint32_t DB_STARBASE_MODULE = 0x572F158;
constexpr uint32_t DB_STARBASE_LEVEL = 0x572F168;
constexpr uint32_t DB_COUNCILOR_TYPE = 0x572F138;
constexpr uint32_t DB_COLONY_DESIGNATION = 0x572EDA0;
constexpr uint32_t DB_SHIP_CATEGORY = 0x572ED30;
constexpr uint32_t DB_WAR_GOAL_TYPE = 0x572F178;
constexpr uint32_t RVA_CREATE_DIPLOMATIC_ACTION = 0x24BCAC0;
constexpr uint32_t RVA_PERSISTENT_NAME_CTOR = 0x1E41410;
constexpr uint32_t RVA_REPAIR_FLEET_ORDER_CTOR = 0x29B1720;
constexpr uint32_t RVA_STARBASE_MAIN_QUEUE = 0x2024F40;
constexpr uint32_t RVA_SHIP_DESIGN_IMPL_CTOR = 0x2AFA3B0;
constexpr uint32_t VT_STARBASE_BUILDING = 0x521A150;
constexpr uint32_t VT_STARBASE_MODULE = 0x521A230;
constexpr uint32_t VT_STARBASE_UPGRADE = 0x521A310;
constexpr uint32_t PLANET_DB = 0x5733A08;

inline ActionResult finish_cmd(Cmd& cmd, bool setok, const char* okmsg, const char* failmsg) {
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? std::string(failmsg) : r);
    g_state_rev.fetch_add(1);
    return ok_res(okmsg);
}

// Post a command that has no generated schema entry, using its native factory
// and IsValid RVAs directly through the bridge. The factory-initialized
// Command header is preserved; `body` is written starting at `off`.
inline ActionResult post_raw_cmd(uint32_t factory, uint32_t isvalid, uint32_t off,
                                 const void* body, uint32_t len,
                                 const char* okmsg, const char* failmsg) {
    uintptr_t h = 0;
    if (le_bridge_cmd_new(factory, &h) != 1 || !h)
        return err_res(5, "command unavailable");
    uintptr_t p = le_bridge_cmd_ptr(h);
    if (!p || (len && le_bridge_mem_write(p + off, body, len) != 1)) {
        le_bridge_cmd_free(h);
        return err_res(5, "failed to set command fields");
    }
    int ok = 0;
    char buf[256] = {0};
    if (le_bridge_cmd_valid(h, isvalid, &ok, buf, sizeof buf) != 1 || !ok) {
        std::string reason = buf[0] ? std::string(buf) : std::string(failmsg);
        le_bridge_cmd_free(h);
        return err_res(3, reason);
    }
    if (le_bridge_cmd_post(h) != 1)
        return err_res(3, failmsg);
    g_state_rev.fetch_add(1);
    return ok_res(okmsg);
}

inline bool set_country(Cmd& cmd, uint32_t raw) {
    return cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU));
}

inline bool set_ref_field(Cmd& cmd, const char* field, uintptr_t base, const char* kind, uint32_t id) {
    uint32_t v = ref_value(base, kind, id);
    if (v == 0xFFFFFFU) return false;
    return cmd.set_num(field, (int64_t)v);
}

inline bool set_persistent(Cmd& cmd, uint32_t off, const std::string& text) {
    uintptr_t p = cmd.raw_ptr();
    if (!p) return false;
    return eng_invoke(RVA_PERSISTENT_NAME_CTOR, p + off, (uintptr_t)text.c_str(), 0, 0, nullptr);
}

inline bool find_country_raw(uintptr_t base, uint32_t id, uintptr_t* cp, uint32_t* raw) {
    return ref_lookup(base, "country", id, cp, raw);
}

inline bool param_u32_opt(const std::vector<Param>& ps, size_t i, uint32_t def, uint32_t& out) {
    if (i >= ps.size()) { out = def; return true; }
    return param_u32(ps, i, out);
}

inline bool param_str_opt(const std::vector<Param>& ps, size_t i, const char* def, std::string& out) {
    if (i >= ps.size()) { out = def; return true; }
    return param_str(ps, i, out);
}

inline uint32_t queue_mode_from_str(const std::string& s) {
    std::string l = lower_ascii(s);
    if (l == "first") return 1;
    if (l == "last") return 2;
    if (l == "replace" || l.empty()) return 0;
    return 0;
}

inline bool parse_int_or(const std::string& s, int def, int* out) {
    if (s.empty()) { *out = def; return true; }
    char* end = nullptr;
    long v = strtol(s.c_str(), &end, 10);
    if (end == s.c_str() || (end && *end)) return false;
    *out = (int)v;
    return true;
}

// Resolve a colony's planet -> star system id (CGalacticObject ref).
inline uint32_t colony_to_system(uintptr_t base, uint32_t colony_id) {
    uintptr_t db = u64(base + PLANET_DB);
    if (!valid_ptr(db)) return 0xFFFFFFU;
    uintptr_t arr = u64(db + 0x18);
    uint32_t cap = u32(db + 0x20);
    if (!valid_ptr(arr) || cap == 0 || cap > 65536) return 0xFFFFFFU;
    uint32_t want = colony_id & 0xFFFFFFU;
    for (uint32_t i = 0; i < cap; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 16 + 8);
        if (!valid_ptr(p)) continue;
        if ((u32(p + 0xE0) & 0xFFFFFFU) == want) {
            uint32_t sid = u32(p + 0x50) & 0xFFFFFFU;
            if (sid != 0xFFFFFFU && sid != 0) return sid;
        }
    }
    return 0xFFFFFFU;
}

inline uint32_t collect_refs(uintptr_t base, const char* kind, const std::vector<uint32_t>& ids,
                             std::vector<uint32_t>* out) {
    uint32_t bad = 0;
    out->clear();
    for (uint32_t id : ids) {
        uint32_t rv = ref_value(base, kind, id);
        if (rv == 0xFFFFFFU) bad++;
        else out->push_back(rv);
    }
    return bad;
}

}  // namespace
}  // namespace le

#endif
