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

ActionResult action_research_anomalies(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, sid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, sid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, system_id, queue)");
    Cmd cmd("research_anomalies");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("system", (int64_t)ref_value(base, "system", sid)) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("anomaly research ordered");
}

ActionResult action_colonize(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, planet_id, queue)");
    Cmd cmd("colonize_planet_order");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("planet", (int64_t)ref_value(base, "planet", pid)) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.set_num("queue_to_front", 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("colonization ordered");
}

ActionResult action_land_armies(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, planet_id, queue)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    Cmd cmd("fleet_land_armies_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.set_num("queue_to_front", 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("landing ordered");
}

ActionResult action_claim_system(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0, remove = 0; int64_t count = -1;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sid) || !param_u32(ps, 2, remove) || !param_i64(ps, 3, count))
        return err_res(1, "expected (country_id, system_id, remove, count)");
    uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
    uint32_t today = valid_ptr(gs) ? u32(gs + 0xC0) : 0;
    Cmd cmd(remove ? "remove_system_claim_command" : "add_system_claim_command");
    std::string r;
    bool setok = cmd.ok() && cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("system", (int64_t)ref_value(base, "system", sid));
    if (setok && count >= 0) setok = cmd.set_num("claims", count);
    if (setok && !remove) setok = cmd.set_num("date", (int64_t)today);
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res(remove ? "claim removed" : "claim added");
}

ActionResult action_move_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, sid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, sid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, system_id, queue)");
    Cmd cmd("fleet_send_to_location");
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.set_num("queue_to_front", 0))
        return err_res(5, "fleet_send_to_location unavailable");
    // coordinate is an embedded CCelestialCoordinate at +0x20 with the factory-initialized
    // header at +0; only write x (+8), y (+0x10) and origin (+0x20).
    int64_t zero = 0;
    uint32_t sref = ref_value(base, "system", sid);
    bool setok = cmd.raw_write(32 + 8, &zero, 8) &&
        cmd.raw_write(32 + 0x10, &zero, 8) &&
        cmd.raw_write(32 + 0x20, &sref, 4);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("move ordered");
}

ActionResult action_orbit_planet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, planet_id, queue)");
    if (!planet_ptr(base, pid)) return err_res(2, "planet not found");
    uint8_t orbitable[20] = {0};
    uint32_t pref = ref_value(base, "planet", pid);
    memcpy(orbitable, &pref, 4);
    orbitable[4] = 1;
    Cmd cmd("fleet_orbit_planet");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_bytes("orbitable", orbitable, sizeof orbitable) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.set_num("queue_to_front", 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("orbit ordered");
}

ActionResult action_follow_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, tfid = 0, attack = 0, queue = 0;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, tfid) ||
        !param_u32(ps, 3, attack) || !param_u32(ps, 4, queue))
        return err_res(1, "expected (country_id, fleet_id, target_fleet_id, attack, queue)");
    Cmd cmd("follow_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("target_fleet", (int64_t)ref_value(base, "fleet", tfid)) ||
        !cmd.set_num("attack", attack ? 1 : 0) || !cmd.set_num("cancelled", 0) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.set_num("queue_to_front", 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("follow ordered");
}

ActionResult action_survey(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, queue = 0; int64_t sid = -1, pid = -1;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_i64(ps, 2, sid) ||
        !param_i64(ps, 3, pid) || !param_u32(ps, 4, queue))
        return err_res(1, "expected (country_id, fleet_id, system_id, planet_id, queue)");
    if (sid < 0 && pid < 0) return err_res(1, "system_id or planet_id is required");
    uint32_t htype = 0, hid = 0, galobj = 0xFFFFFFFFU;
    if (pid >= 0) {
        htype = 0;
        hid = ref_value(base, "planet", (uint32_t)pid);
    } else {
        htype = 3;
        hid = 0xFFFFFFFFU;
        galobj = ref_value(base, "system", (uint32_t)sid);
    }
    uint8_t holder[8];
    memcpy(holder, &htype, 4);
    memcpy(holder + 4, &hid, 4);
    Cmd cmd("survey_planet_order");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.raw_write(40, holder, sizeof holder) ||
        !cmd.set_num("galactic_object", (int64_t)galobj) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.set_num("queue_to_front", 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("survey ordered");
}

ActionResult action_set_fleet_stance(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0; std::string stance;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_str(ps, 2, stance))
        return err_res(1, "expected (country_id, fleet_id, stance)");
    int idx = -1;
    if (stance == "passive") idx = 0;
    else if (stance == "aggressive") idx = 1;
    else if (stance == "evasive") idx = 2;
    if (idx < 0) return err_res(1, "stance must be passive, aggressive or evasive");
    Cmd cmd("switch_fleet_stance_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("stance", idx) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("stance set");
}

ActionResult action_build_outpost(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, sid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, sid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, system_id, queue)");
    Cmd cmd("build_orbital_station_order");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("galactic_object", (int64_t)ref_value(base, "system", sid)) ||
        !cmd.set_num("class_", 10) || !cmd.set_num("queue", queue ? 1 : 0) ||
        !cmd.set_num("queue_to_front", 0) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("outpost ordered");
}

ActionResult action_fleet_mia(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::vector<uint32_t> ids; std::string kind;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32_array(ps, 1, ids) || !param_str(ps, 2, kind))
        return err_res(1, "expected (country_id, fleet_ids, type)");
    uint32_t mia = 0;
    if (kind == "emergency_ftl") mia = 0;
    else if (kind == "return_home") mia = 1;
    else return err_res(1, "type must be return_home or emergency_ftl");
    std::vector<uint32_t> refs;
    for (uint32_t f : ids) refs.push_back(ref_value(base, "fleet", f));
    Cmd cmd("mia_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_array(cmd, 40, refs) && cmd.raw_write(0x38, &mia, 4);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "none of these fleets can go MIA" : r);
    g_state_rev.fetch_add(1);
    return ok_res("mia ordered");
}

ActionResult action_cancel_fleet_orders(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::vector<uint32_t> ids;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32_array(ps, 1, ids))
        return err_res(1, "expected (country_id, fleet_ids)");
    std::vector<uint32_t> refs;
    for (uint32_t f : ids) refs.push_back(ref_value(base, "fleet", f));
    Cmd cmd("fleet_cancel_orders");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 set_ref_array(cmd, 40, refs);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "none of these fleets has an order to cancel" : r);
    g_state_rev.fetch_add(1);
    return ok_res("orders cancelled");
}

ActionResult action_upgrade_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0; int64_t starbase_id = -1;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_i64(ps, 2, starbase_id))
        return err_res(1, "expected (country_id, fleet_id, starbase_id)");
    uintptr_t fobj = 0;
    if (!ref_lookup(base, "fleet", fid, &fobj, nullptr) || !fobj)
        return err_res(2, "fleet not found");
    Cmd cmd("fleet_upgrade_design_command");
    std::string r;
    int64_t cq = starbase_id < 0 ? 0xFFFFFFFFLL : starbase_id;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("construction_queue", cq) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused upgrade" : r);
    g_state_rev.fetch_add(1);
    return ok_res("fleet upgrade ordered");
}

ActionResult action_reinforce_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, fid))
        return err_res(1, "expected (country_id, fleet_id)");
    uintptr_t fobj = 0;
    ref_lookup(base, "fleet", fid, &fobj, nullptr);
    if (!fobj) return err_res(2, "fleet not found");
    uint32_t tid = u32(fobj + 0x3D0);
    if (tid == 0xFFFFFFFFU) return err_res(2, "fleet has no fleet template");
    Cmd cmd("reinforce_fleet_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("fleet_template", (int64_t)tid) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused reinforcement" : r);
    g_state_rev.fetch_add(1);
    return ok_res("reinforcement ordered");
}

ActionResult action_collect_data(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, queue = 0; int64_t project_id = -1, system_id = -1;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_i64(ps, 2, project_id) ||
        !param_i64(ps, 3, system_id) || !param_u32(ps, 4, queue))
        return err_res(1, "expected (country_id, fleet_id, project_id, system_id, queue)");
    if (project_id < 0 && system_id < 0)
        return err_res(1, "Give project_id, or system_id of a system with a special project");
    if (project_id < 0) {
        uintptr_t p = 0;
        if (!ref_lookup(base, "system", (uint32_t)system_id, &p, nullptr) || !p)
            return err_res(2, "unknown system id");
    }
    Cmd cmd("collect_data_fleet_order_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid));
    if (setok) {
        if (project_id >= 0) {
            setok = cmd.set_num("galactic_object", 0xFFFFFFFFLL) &&
                    cmd.set_num("id", project_id);
        } else {
            setok = cmd.set_num("galactic_object",
                                (int64_t)ref_value(base, "system", (uint32_t)system_id)) &&
                    cmd.set_num("id", 0);
        }
    }
    if (setok) setok = cmd.set_num("queue", queue ? 1 : 0);
    std::string r;
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the research order" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Research order posted");
}

ActionResult action_excavate_site(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, sid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, sid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, site_id, queue)");
    uintptr_t site = 0;
    uint32_t sraw = 0;
    if (!ref_lookup(base, "site", sid, &site, &sraw) || !site)
        return err_res(2, "unknown archaeological site id");
    Cmd cmd("excavate_archaeological_site_fleet_order_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("archaeological_site", (int64_t)sraw) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the excavation" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Excavation order posted");
}

ActionResult action_explore_bypass(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, bid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, bid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, bypass_id, queue)");
    uintptr_t b = 0;
    uint32_t braw = 0;
    if (!ref_lookup(base, "bypass", bid, &b, &braw) || !b)
        return err_res(2, "unknown bypass id");
    Cmd cmd("explore_bypass_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("bypass", (int64_t)braw) || !cmd.set_num("queue", queue ? 1 : 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the exploration" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Bypass exploration order posted");
}

ActionResult action_use_bypass(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, bid = 0, to_sid = 0, queue = 0;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, bid) ||
        !param_u32(ps, 3, to_sid) || !param_u32(ps, 4, queue))
        return err_res(1, "expected (country_id, fleet_id, bypass_id, to_system_id, queue)");
    uintptr_t b = 0;
    uint32_t raw_b = 0;
    if (!ref_lookup(base, "bypass", bid, &b, &raw_b) || !b)
        return err_res(2, "unknown bypass id");
    uintptr_t sys_obj = 0;
    uint32_t raw_sys = 0;
    if (!ref_lookup(base, "system", to_sid, &sys_obj, &raw_sys) || !sys_obj)
        return err_res(2, "unknown system id");
    auto there = read_ref_array(sys_obj + 0x5B0);
    auto links = read_ref_array(b + 0x40);
    uint32_t linked = u32(b + 0x18);
    if (linked != 0xFFFFFFFFU) links.push_back(linked & 0xFFFFFFU);
    uint32_t dest_low = 0xFFFFFFFFU;
    for (uint32_t l : links) {
        if (std::find(there.begin(), there.end(), l & 0xFFFFFFU) != there.end()) {
            dest_low = l & 0xFFFFFFU;
            break;
        }
    }
    if (dest_low == 0xFFFFFFFFU) return err_res(2, "This bypass does not lead to that system");
    uintptr_t dest_obj = 0;
    uint32_t raw_dest = 0;
    if (!ref_lookup(base, "bypass", dest_low, &dest_obj, &raw_dest) || !dest_obj)
        return err_res(2, "destination bypass not found");
    Cmd cmd("use_bypass_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("bypass", (int64_t)raw_b) || !cmd.set_num("destination", (int64_t)raw_dest) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the jump" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Bypass jump order posted");
}

}  // namespace

void register_fleet_actions(ActionRegistry& reg) {
    reg.add({14, "research_anomalies", "Order anomaly research",
             {{"country_id", 0}, {"fleet_id", 0}, {"system_id", 0}, {"queue", 0}},
             action_research_anomalies});
    reg.add({15, "colonize", "Order colonization",
             {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 0}},
             action_colonize});
    reg.add({16, "land_armies", "Order army landing",
             {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 0}},
             action_land_armies});
    reg.add({17, "claim_system", "Add/remove system claim",
             {{"country_id", 0}, {"system_id", 0}, {"remove", 0}, {"count", 1}},
             action_claim_system});
    reg.add({21, "move_fleet", "Move fleet to system",
             {{"country_id", 0}, {"fleet_id", 0}, {"system_id", 0}, {"queue", 0}},
             action_move_fleet});
    reg.add({22, "orbit_planet", "Orbit fleet around planet",
             {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 0}},
             action_orbit_planet});
    reg.add({23, "follow_fleet", "Follow fleet",
             {{"country_id", 0}, {"fleet_id", 0}, {"target_fleet_id", 0},
              {"attack", 0}, {"queue", 0}}, action_follow_fleet});
    reg.add({24, "survey", "Survey system/planet",
             {{"country_id", 0}, {"fleet_id", 0}, {"system_id", 1}, {"planet_id", 1},
              {"queue", 0}}, action_survey});
    reg.add({25, "set_fleet_stance", "Set fleet stance",
             {{"country_id", 0}, {"fleet_id", 0}, {"stance", 2}}, action_set_fleet_stance});
    reg.add({26, "build_outpost", "Build outpost",
             {{"country_id", 0}, {"fleet_id", 0}, {"system_id", 0}, {"queue", 0}},
             action_build_outpost});
    reg.add({37, "fleet_mia", "Send fleets MIA",
             {{"country_id", 0}, {"fleet_ids", 3}, {"type", 2}}, action_fleet_mia});
    reg.add({38, "cancel_fleet_orders", "Cancel fleet orders",
             {{"country_id", 0}, {"fleet_ids", 3}}, action_cancel_fleet_orders});
    reg.add({39, "upgrade_fleet", "Upgrade fleet",
             {{"country_id", 0}, {"fleet_id", 0}, {"starbase_id", 1}}, action_upgrade_fleet});
    reg.add({40, "reinforce_fleet", "Reinforce fleet",
             {{"country_id", 0}, {"fleet_id", 0}}, action_reinforce_fleet});
    reg.add({53, "collect_data", "Order special project research",
             {{"country_id", 0}, {"fleet_id", 0}, {"project_id", 1}, {"system_id", 1},
              {"queue", 0}}, action_collect_data});
    reg.add({54, "excavate_site", "Order archaeological excavation",
             {{"country_id", 0}, {"fleet_id", 0}, {"site_id", 0}, {"queue", 0}},
             action_excavate_site});
    reg.add({55, "explore_bypass", "Explore bypass",
             {{"country_id", 0}, {"fleet_id", 0}, {"bypass_id", 0}, {"queue", 0}},
             action_explore_bypass});
    reg.add({56, "use_bypass", "Use bypass to system",
             {{"country_id", 0}, {"fleet_id", 0}, {"bypass_id", 0}, {"to_system_id", 0},
              {"queue", 0}}, action_use_bypass});
}

}  // namespace le
