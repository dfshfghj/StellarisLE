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

bool open_space_point(uintptr_t base, uintptr_t sys_obj, uintptr_t toward_obj, int bt,
                      int64_t* outx, int64_t* outy) {
    uintptr_t out = le_bridge_alloc(0x40);
    if (!out) return false;
    if (!eng_invoke(0x260D010UL, out, sys_obj, toward_obj + 0x408, 0)) return false;
    int64_t x = i64(out + 8);
    int64_t y = i64(out + 0x10);
    if (bt == 1) {
        int64_t pct = i64(base + 0x5773BE8UL);
        if (pct <= 0) return false;
        x = floor_div(x * pct, 100000);
        y = floor_div(y * pct, 100000);
    }
    *outx = x;
    *outy = y;
    return true;
}

ActionResult action_upgrade_megastructure(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t mid = 0; std::string type_key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, mid) || !param_str(ps, 2, type_key))
        return err_res(1, "expected (country_id, megastructure_id, type_key)");
    uintptr_t mega = 0;
    uint32_t mraw = 0;
    if (!ref_lookup(base, "megastructure", mid, &mega, &mraw) || !mega ||
        (u32(mega + 8) & 0xFFFFFFU) != (mid & 0xFFFFFFU))
        return err_res(2, "unknown megastructure id");
    if ((u32(mega + 0x1B8) & 0xFFFFFFU) != (raw & 0xFFFFFFU))
        return err_res(2, "megastructure is not one of the player's");
    uintptr_t mdb = u64(base + 0x572F108);
    uintptr_t arr = valid_ptr(mdb) ? (uintptr_t)u64(mdb + 0x50) : 0;
    uint32_t n = valid_ptr(mdb) ? u32(mdb + 0x5C) : 0;
    std::vector<uintptr_t> types;
    if (valid_ptr(arr) && n > 0 && n < 4096) {
        for (uint32_t i = 0; i < n; i++) {
            uintptr_t t = (uintptr_t)u64(arr + (uintptr_t)i * 8);
            if (valid_ptr(t)) types.push_back(t);
        }
    }
    std::vector<uintptr_t> ups;
    for (uintptr_t t : types) {
        uintptr_t r = 0;
        if (eng_invoke(0x2A4F530UL, t, cp, mega, 0, &r) && (r & 0xFF)) ups.push_back(t);
    }
    uintptr_t tptr = 0;
    if (type_key.empty()) {
        if (ups.size() != 1)
            return err_res(2, ups.empty() ? "This megastructure offers no upgrade"
                                          : "Several upgrades offered; pass type_key");
        tptr = ups[0];
    } else {
        for (uintptr_t t : ups) if (sstr(t + 0x20) == type_key) { tptr = t; break; }
        if (!tptr) return err_res(2, "Not an upgrade this megastructure offers: " + type_key);
    }
    Cmd cmd("upgrade_megastructure_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("paying_country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("object", (int64_t)mraw) || !cmd.set_num("type", (int64_t)tptr) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the upgrade" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Upgrade started");
}

ActionResult action_build_megastructure(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, queue = 0; std::string type_key;
    int64_t pid = -1, sid = -1, toward = -1;
    if (ps.size() != 7 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_str(ps, 2, type_key) ||
        !param_i64(ps, 3, pid) || !param_i64(ps, 4, sid) ||
        !param_i64(ps, 5, toward) || !param_u32(ps, 6, queue))
        return err_res(1, "expected (country_id, fleet_id, type_key, planet_id, system_id, toward_system_id, queue)");
    uintptr_t mdb = u64(base + 0x572F108);
    uintptr_t arr = valid_ptr(mdb) ? (uintptr_t)u64(mdb + 0x50) : 0;
    uint32_t n = valid_ptr(mdb) ? u32(mdb + 0x5C) : 0;
    uintptr_t tptr = 0;
    if (valid_ptr(arr) && n > 0 && n < 4096) {
        for (uint32_t i = 0; i < n; i++) {
            uintptr_t t = (uintptr_t)u64(arr + (uintptr_t)i * 8);
            if (valid_ptr(t) && sstr(t + 0x20) == type_key) { tptr = t; break; }
        }
    }
    if (!tptr) return err_res(2, "Unknown megastructure type: " + type_key);
    int bt = i32(tptr + 0x20C0);
    int mode = queue ? 1 : 2;
    uintptr_t planet_obj = 0;
    uint32_t planet_ref = 0xFFFFFFFFU;
    int64_t ox = 0, oy = 0;
    if (bt == 0) {
        if (pid < 0) return err_res(1, "this type is built at a planet: pass planet_id");
        uint32_t praw = 0;
        if (!ref_lookup(base, "planet", (uint32_t)pid, &planet_obj, &praw) || !planet_obj)
            return err_res(2, "planet not found");
        planet_ref = praw;
    } else {
        if (sid < 0 || toward < 0)
            return err_res(1, "this type is built in open space: pass system_id and toward_system_id");
        uintptr_t sys_obj = 0, toward_obj = 0;
        uint32_t sr = 0, tr = 0;
        if (!ref_lookup(base, "system", (uint32_t)sid, &sys_obj, &sr) || !sys_obj)
            return err_res(2, "system not found");
        if (!ref_lookup(base, "system", (uint32_t)toward, &toward_obj, &tr) || !toward_obj)
            return err_res(2, "toward system not found");
        bool lane = false;
        uintptr_t ldata = (uintptr_t)u64(sys_obj + 0x590);
        uint32_t ln = u32(sys_obj + 0x59C);
        if (valid_ptr(ldata) && ln > 0 && ln < 64) {
            std::vector<uint8_t> rawb((size_t)ln * 0x20);
            if (rd(ldata, rawb.data(), rawb.size())) {
                for (uint32_t i = 0; i < ln; i++) {
                    uint32_t to = 0;
                    memcpy(&to, rawb.data() + i * 0x20 + 8, 4);
                    if ((to & 0xFFFFFFU) == ((uint32_t)toward & 0xFFFFFFU)) {
                        lane = true;
                        break;
                    }
                }
            }
        }
        if (!lane || !open_space_point(base, sys_obj, toward_obj, bt, &ox, &oy))
            return err_res(2, "no valid open-space placement toward that system");
    }
    Cmd cmd("build_megastructure_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) &&
                 cmd.set_num("type", (int64_t)tptr) && cmd.set_num("queue", mode);
    if (setok) {
        if (bt == 0) {
            setok = cmd.set_num("planet", (int64_t)planet_ref);
        } else {
            setok = cmd.set_num("planet", 0xFFFFFFFFLL);
            if (setok) {
                setok = cmd.raw_write(0x38, &ox, 8) &&
                        cmd.raw_write(0x40, &oy, 8);
                uint32_t sysid32 = (uint32_t)sid;
                if (setok) setok = cmd.raw_write(0x50, &sysid32, 4);
            }
        }
    }
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the construction" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Build order posted");
}

ActionResult action_dismantle_megastructure_common(uintptr_t base,
                                                  const std::vector<Param>& ps,
                                                  const char* cmd_name,
                                                  const char* success_msg) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t mid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, mid))
        return err_res(1, "expected (country_id, megastructure_id)");
    uintptr_t mega = 0;
    uint32_t mraw = 0;
    if (!ref_lookup(base, "megastructure", mid, &mega, &mraw) || !mega ||
        (u32(mega + 8) & 0xFFFFFFU) != (mid & 0xFFFFFFU))
        return err_res(2, "unknown megastructure id");
    if ((u32(mega + 0x1B8) & 0xFFFFFFU) != (raw & 0xFFFFFFU))
        return err_res(2, "megastructure is not one of the player's");
    Cmd cmd(cmd_name);
    std::string r;
    if (!cmd.ok() || !cmd.set_num("megastructure", (int64_t)mraw) ||
        !cmd.set_num("actor", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the megastructure command" : r);
    g_state_rev.fetch_add(1);
    return ok_res(success_msg);
}

ActionResult action_dismantle_megastructure(uintptr_t base, const std::vector<Param>& ps) {
    return action_dismantle_megastructure_common(base, ps, "dismantle_megastructure_command",
                                                 "megastructure dismantle started");
}

ActionResult action_abort_dismantle_megastructure(uintptr_t base,
                                                 const std::vector<Param>& ps) {
    return action_dismantle_megastructure_common(base, ps, "abort_dismantle_megastructure_command",
                                                 "megastructure dismantle aborted");
}

ActionResult action_overclock_megastructure(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t mid = 0; std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, mid) || !param_str(ps, 2, key) || key.empty())
        return err_res(1, "expected (country_id, megastructure_id, overclock_key)");
    uintptr_t mega = 0;
    uint32_t mraw = 0;
    if (!ref_lookup(base, "megastructure", mid, &mega, &mraw) || !mega ||
        (u32(mega + 8) & 0xFFFFFFU) != (mid & 0xFFFFFFU))
        return err_res(2, "unknown megastructure id");
    if ((u32(mega + 0x1B8) & 0xFFFFFFU) != (raw & 0xFFFFFFU))
        return err_res(2, "megastructure is not one of the player's");
    // TGameDatabase<COverclockTypeDatabase>::_pInstance at 0x572FA18.
    uintptr_t odb = u64(base + 0x572FA18);
    uintptr_t oarr = valid_ptr(odb) ? (uintptr_t)u64(odb + 0x50) : 0;
    uint32_t on = valid_ptr(odb) ? u32(odb + 0x5C) : 0;
    uintptr_t tptr = 0;
    if (valid_ptr(oarr) && on > 0 && on < 4096) {
        for (uint32_t i = 0; i < on; i++) {
            uintptr_t t = (uintptr_t)u64(oarr + (uintptr_t)i * 8);
            if (valid_ptr(t) && sstr(t + 0x20) == key) { tptr = t; break; }
        }
    }
    if (!tptr) return err_res(2, "Unknown overclock type: " + key);
    Cmd cmd("overclock_megastructure_command");
    std::string r;
    uint64_t optr = (uint64_t)tptr;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("megastructure", (int64_t)mraw) ||
        !cmd.raw_write(40, &optr, sizeof optr) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the overclock" : r);
    g_state_rev.fetch_add(1);
    return ok_res("megastructure overclock changed");
}

ActionResult action_megastructure_scripted_action(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t mid = 0, ttype = 0, tid = 0; std::string key;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, mid) || !param_str(ps, 2, key) || key.empty() ||
        !param_u32(ps, 3, ttype) || !param_u32(ps, 4, tid))
        return err_res(1, "expected (country_id, megastructure_id, action_key, target_type, target_id)");
    if (ttype > 2) return err_res(1, "target_type must be 0=fleet, 1=planet, 2=system");
    uintptr_t mega = 0;
    uint32_t mraw = 0;
    if (!ref_lookup(base, "megastructure", mid, &mega, &mraw) || !mega ||
        (u32(mega + 8) & 0xFFFFFFU) != (mid & 0xFFFFFFU))
        return err_res(2, "unknown megastructure id");
    if ((u32(mega + 0x1B8) & 0xFFFFFFU) != (raw & 0xFFFFFFU))
        return err_res(2, "megastructure is not one of the player's");
    uintptr_t mtype = (uintptr_t)u64(mega + 0x178);
    uintptr_t arr = valid_ptr(mtype) ? (uintptr_t)u64(mtype + 0x518) : 0;
    uint32_t n = valid_ptr(mtype) ? u32(mtype + 0x524) : 0;
    uintptr_t infoptr = 0;
    if (valid_ptr(arr) && n > 0 && n < 256) {
        for (uint32_t i = 0; i < n; i++) {
            uintptr_t info = (uintptr_t)u64(arr + (uintptr_t)i * 8);
            if (valid_ptr(info) && sstr(info + 0x20) == key) { infoptr = info; break; }
        }
    }
    if (!infoptr) return err_res(2, "Unknown scripted action for this megastructure: " + key);
    static const char* kinds[3] = {"fleet", "planet", "system"};
    uint32_t target_raw = ref_value(base, kinds[ttype], tid);
    if (target_raw == 0xFFFFFFU) return err_res(2, std::string("unknown target ") + kinds[ttype]);
    uint64_t variant = (uint64_t)target_raw | ((uint64_t)ttype << 32);
    uint64_t iptr = (uint64_t)infoptr;
    Cmd cmd("megastructure_scripted_action");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("actor", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("megastructure", (int64_t)mraw) ||
        !cmd.raw_write(36, &variant, sizeof variant) ||
        !cmd.raw_write(48, &iptr, sizeof iptr) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the scripted action" : r);
    g_state_rev.fetch_add(1);
    return ok_res("megastructure scripted action launched");
}

}  // namespace

void register_galaxy_actions(ActionRegistry& reg) {
    reg.add({57, "upgrade_megastructure", "Upgrade megastructure",
             {{"country_id", 0}, {"megastructure_id", 0}, {"type_key", 2}},
             action_upgrade_megastructure});
    reg.add({58, "build_megastructure", "Build megastructure",
             {{"country_id", 0}, {"fleet_id", 0}, {"type_key", 2}, {"planet_id", 1},
              {"system_id", 1}, {"toward_system_id", 1}, {"queue", 0}},
             action_build_megastructure});
    reg.add({94, "dismantle_megastructure", "Start dismantling a megastructure",
             {{"country_id", 0}, {"megastructure_id", 0}},
             action_dismantle_megastructure});
    reg.add({95, "abort_dismantle_megastructure", "Abort dismantling a megastructure",
             {{"country_id", 0}, {"megastructure_id", 0}},
             action_abort_dismantle_megastructure});
    reg.add({96, "overclock_megastructure", "Switch a megastructure to an overclock type",
             {{"country_id", 0}, {"megastructure_id", 0}, {"overclock_key", 2}},
             action_overclock_megastructure});
    reg.add({97, "megastructure_scripted_action",
             "Launch a megastructure scripted action at a target",
             {{"country_id", 0}, {"megastructure_id", 0}, {"action_key", 2},
              {"target_type", 0}, {"target_id", 0}},
             action_megastructure_scripted_action});
}

}  // namespace le
