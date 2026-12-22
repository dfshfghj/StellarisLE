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

// ---- fleet composition -----------------------------------------------------
// There is no single "split" command in the engine.  CCreateFleetCommand pulls
// one ship out into a brand-new fleet; CMoveShipsToFleetCommand then moves the
// rest of the selection into it.  split_fleet orchestrates those two posts and
// reports the new fleet id so the caller does not have to guess it.
std::vector<uint32_t> owned_fleet_ids(uintptr_t cptr) {
    std::vector<uint32_t> out;
    uintptr_t data = (uintptr_t)u64(cptr + 0x2C80);
    uint32_t n = u32(cptr + 0x2C8C);
    if (!valid_ptr(data) || n == 0 || n >= 20000) return out;
    std::vector<uint8_t> raw((size_t)n * 0x20);
    if (!rd(data, raw.data(), raw.size())) return out;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t fid = 0;
        memcpy(&fid, raw.data() + (size_t)i * 0x20 + 8, 4);
        fid &= 0xFFFFFFU;
        if (fid != 0xFFFFFFU) out.push_back(fid);
    }
    return out;
}

std::vector<uint32_t> fleet_ships(uintptr_t fobj) {
    if (!valid_ptr(fobj)) return {};
    return read_ref_array(fobj + 0x320);
}

uint32_t fleet_of_ship(uintptr_t base, uintptr_t cptr, uint32_t ship_id) {
    for (uint32_t fid : owned_fleet_ids(cptr)) {
        uintptr_t fobj = 0;
        if (!ref_lookup(base, "fleet", fid, &fobj, nullptr) || !fobj) continue;
        for (uint32_t s : fleet_ships(fobj)) {
            if (s == (ship_id & 0xFFFFFFU)) return fid;
        }
    }
    return 0xFFFFFFU;
}

bool post_move_ships(uintptr_t base, uint32_t raw, uint32_t target_fid,
                     const std::vector<uint32_t>& ship_ids, const std::string& name,
                     bool select, std::string& reason) {
    std::vector<uint32_t> refs;
    for (uint32_t s : ship_ids) {
        uint32_t rv = ref_value(base, "ship", s);
        if (rv != 0xFFFFFFU) refs.push_back(rv);
    }
    if (refs.empty()) {
        reason = "no valid ships";
        return false;
    }
    Cmd cmd("move_ships_to_fleet_command");
    if (!cmd.ok()) {
        reason = "command unavailable";
        return false;
    }
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("select", select ? 1 : 0) &&
                 set_ref_array(cmd, 40, refs);
    if (setok) {
        // A null fleet ref (0xFFFFFFFF) makes CMoveShipsToFleetCommand::Execute
        // create a new fleet from the first selected ship and split the selection
        // into it; that is how the vanilla UI splits a fleet.
        if (target_fid == 0xFFFFFFFFU) {
            setok = cmd.set_num("fleet", (int64_t)0xFFFFFFFFULL);
        } else {
            setok = cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", target_fid));
        }
    }
    if (setok && !name.empty()) setok = cmd.set_str("name", name);
    if (!setok || !cmd.valid(reason) || !cmd.post()) {
        if (reason.empty()) reason = "engine refused the ship transfer";
        return false;
    }
    return true;
}

ActionResult action_create_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sid))
        return err_res(1, "expected (country_id, ship_id)");
    uintptr_t sobj = 0; uint32_t sraw = 0;
    if (!ref_lookup(base, "ship", sid, &sobj, &sraw) || !sobj)
        return err_res(2, "ship not found");
    Cmd cmd("create_fleet_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("ship", (int64_t)sraw) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused the new fleet" : r);
    g_state_rev.fetch_add(1);
    uint32_t nf = fleet_of_ship(base, cp, sid);
    ActionResult res = ok_res(nf == 0xFFFFFFU ? "new fleet created (id not visible yet)"
                                              : "new fleet created");
    res.add_entity(ENTITY_FLEET, nf == 0xFFFFFFU ? INVALID_ID : nf, ENTITY_CREATED);
    return res;
}

ActionResult action_move_ships_to_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    std::vector<uint32_t> ship_ids;
    std::string name;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32_array(ps, 2, ship_ids))
        return err_res(1, "expected (country_id, fleet_id, ship_ids, name)");
    if (ps.size() > 3) param_str(ps, 3, name);
    if (ship_ids.empty()) return err_res(1, "ship_ids is required");
    uintptr_t fobj = 0;
    if (!ref_lookup(base, "fleet", fid, &fobj, nullptr) || !fobj)
        return err_res(2, "fleet not found");
    std::string r;
    if (!post_move_ships(base, raw, fid, ship_ids, name, false, r))
        return err_res(3, r);
    g_state_rev.fetch_add(1);
    ActionResult res = ok_res("ships moved");
    res.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
    return res;
}

ActionResult action_split_fleet(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    std::vector<uint32_t> ship_ids;
    std::string name;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32_array(ps, 2, ship_ids))
        return err_res(1, "expected (country_id, fleet_id, ship_ids, name)");
    if (ps.size() > 3) param_str(ps, 3, name);
    if (ship_ids.empty()) return err_res(1, "ship_ids is required");
    uintptr_t fobj = 0;
    if (!ref_lookup(base, "fleet", fid, &fobj, nullptr) || !fobj)
        return err_res(2, "fleet not found");
    std::vector<uint32_t> have = fleet_ships(fobj);
    if (have.empty()) return err_res(2, "source fleet has no ships");
    for (uint32_t s : ship_ids) {
        if (std::find(have.begin(), have.end(), s & 0xFFFFFFU) == have.end())
            return err_res(2, "ship " + std::to_string(s) + " is not in that fleet");
    }
    if (ship_ids.size() >= have.size())
        return err_res(1, "cannot split off every ship; the source fleet would be empty");
    // One queued CMoveShipsToFleetCommand with a null target fleet ref: Execute()
    // calls CGameState::CreateNewFleet, copies the source fleet data and moves the
    // listed ships into the new fleet.
    std::string r;
    if (!post_move_ships(base, raw, 0xFFFFFFFFU, ship_ids, name, true, r))
        return err_res(3, "engine refused the split: " + r);
    g_state_rev.fetch_add(1);
    ActionResult res = ok_res("split ordered for " + std::to_string(ship_ids.size()) + " ships");
    res.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
    return res;
}

// ---- P1: jump drive / emergency FTL / cloaking -----------------------------
// RVAs from the 4.5.2 symbol table.  A jump drive move is not a command but a fleet
// order: build the CJumpDriveFleetOrder, let the engine validate it (IsPossible covers
// drive presence, cooldown, access and jump range), then hand it to the queue command.
static const uintptr_t RVA_JUMP_ORDER_CTOR = 0x29D0160UL;
static const uintptr_t RVA_JUMP_ORDER_IS_POSSIBLE = 0x29A1FA0UL;

ActionResult action_fleet_jump_drive(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, sid = 0, queue = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, fid) ||
        !param_u32(ps, 2, sid))
        return err_res(1, "expected (country_id, fleet_id, system_id[, queue])");
    if (ps.size() > 3 && !param_u32(ps, 3, queue))
        return err_res(1, "queue must be 0/1");
    uintptr_t fobj = 0, sobj = 0;
    uint32_t fraw = 0, sraw = 0;
    if (!ref_lookup(base, "fleet", fid, &fobj, &fraw)) return err_res(2, "unknown fleet");
    if (!ref_lookup(base, "system", sid, &sobj, &sraw)) return err_res(2, "unknown system");
    uintptr_t order = le_bridge_alloc(0x28);
    if (!order) return err_res(5, "out of memory");
    if (!eng_invoke(RVA_JUMP_ORDER_CTOR, order, (uintptr_t)sraw, 0, 0, nullptr))
        return err_res(5, "jump order constructor failed");
    uintptr_t possible = 0;
    if (!eng_invoke(RVA_JUMP_ORDER_IS_POSSIBLE, order, fobj, 0, 0, &possible))
        return err_res(5, "jump order validation crashed");
    if ((possible & 0xFFU) == 0)
        return err_res(4, "jump drive not possible (no drive, cooldown, access or out of range)");
    std::vector<uint32_t> refs;
    refs.push_back(fraw);
    Cmd cmd("queue_fleets_order_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint64_t op = (uint64_t)order;
    uint8_t qmode = queue ? 1 : 2;
    std::string r;
    bool setok = cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) &&
                 set_ref_array(cmd, 40, refs) && cmd.raw_write(28, &qmode, 1) &&
                 cmd.raw_write(64, &op, 8);
    if (!setok || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused the jump" : r);
    g_state_rev.fetch_add(1);
    return ok_res("jump drive order queued for fleet " + std::to_string(fid));
}

ActionResult action_fleet_emergency_ftl(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, fid))
        return err_res(1, "expected (country_id, fleet_id)");
    uintptr_t fobj = 0;
    uint32_t fraw = 0;
    if (!ref_lookup(base, "fleet", fid, &fobj, &fraw)) return err_res(2, "unknown fleet");
    Cmd cmd("fleet_combat_emergency_ftl_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)fraw) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused the emergency FTL" : r);
    g_state_rev.fetch_add(1);
    return ok_res("emergency FTL ordered for fleet " + std::to_string(fid));
}

ActionResult action_fleet_set_cloaking(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, enabled = 1;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, fid))
        return err_res(1, "expected (country_id, fleet_id[, enabled])");
    if (ps.size() > 2 && !param_u32(ps, 2, enabled))
        return err_res(1, "enabled must be 0/1");
    uintptr_t fobj = 0;
    uint32_t fraw = 0;
    if (!ref_lookup(base, "fleet", fid, &fobj, &fraw)) return err_res(2, "unknown fleet");
    Cmd cmd(enabled ? "activate_fleet_cloaking_command" : "deactivate_cloaking");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)fraw) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused the cloaking change" : r);
    g_state_rev.fetch_add(1);
    return ok_res(enabled ? "cloaking activated" : "cloaking deactivated");
}

ActionResult action_build_mining_or_research_station(uintptr_t base,
                                                     const std::vector<Param>& ps,
                                                     uint32_t ship_class,
                                                     const char* what) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, planet_id, queue)");
    uintptr_t pobj = 0;
    uint32_t praw = 0;
    if (!ref_lookup(base, "planet", pid, &pobj, &praw) || !pobj)
        return err_res(2, "planet not found");
    // CFleetBuildOrbitalStationCommand embeds CMetaRef<CDepositHolder> at +0x20;
    // +0x20 is its vtable (factory-initialized, must not overwrite), while +0x28 holds
    // packed { u32 type = 0 (planet); u32 raw id }. class_ 5 = mining, 6 = research.
    uint8_t holder[8] = {0};
    uint32_t htype = 0;
    memcpy(holder, &htype, 4);
    memcpy(holder + 4, &praw, 4);
    Cmd cmd("build_orbital_station_order");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.raw_write(0x28, holder, sizeof holder) ||
        !cmd.set_num("galactic_object", (int64_t)0xFFFFFFFFLL) ||
        !cmd.set_num("class_", (int64_t)ship_class) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.set_num("queue_to_front", 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? std::string("engine refused the ") + what : r);
    g_state_rev.fetch_add(1);
    return ok_res(std::string(what) + " ordered");
}

ActionResult action_build_mining_station(uintptr_t base, const std::vector<Param>& ps) {
    return action_build_mining_or_research_station(base, ps, 5, "mining station");
}

ActionResult action_build_research_station(uintptr_t base, const std::vector<Param>& ps) {
    return action_build_mining_or_research_station(base, ps, 6, "research station");
}

ActionResult action_build_observation_station(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, pid = 0;
    std::string queue = "replace";
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, pid) ||
        (ps.size() > 3 && !param_str(ps, 3, queue)))
        return err_res(1, "expected (country_id, fleet_id, planet_id[, queue])");
    std::string q = lower_ascii(queue);
    if (!q.empty() && q != "replace" && q != "first" && q != "last")
        return err_res(1, "queue must be replace, first or last");
    uintptr_t pobj = 0;
    uint32_t praw = 0;
    if (!ref_lookup(base, "planet", pid, &pobj, &praw) || !pobj)
        return err_res(2, "planet not found");
    uint8_t holder[8] = {0};
    uint32_t htype = 0;
    memcpy(holder, &htype, 4);
    memcpy(holder + 4, &praw, 4);
    Cmd cmd("build_orbital_station_order");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.raw_write(0x28, holder, sizeof holder) ||
        !cmd.set_num("galactic_object", (int64_t)0xFFFFFFFFLL) ||
        !cmd.set_num("class_", 9) ||
        !cmd.set_num("queue", q != "replace" ? 1 : 0) ||
        !cmd.set_num("queue_to_front", q == "first" ? 1 : 0) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused the observation station" : r);
    g_state_rev.fetch_add(1);
    return ok_res("observation station ordered");
}

ActionResult action_leave_archaeological_site(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, sid))
        return err_res(1, "expected (country_id, site_id)");
    uintptr_t site = 0;
    uint32_t sraw = 0;
    if (!ref_lookup(base, "site", sid, &site, &sraw) || !site)
        return err_res(2, "unknown archaeological site id");
    Cmd cmd("leave_archaeological_site_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("archaeological_site", (int64_t)sraw) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused leaving the excavation" : r);
    g_state_rev.fetch_add(1);
    return ok_res("archaeological site left");
}

ActionResult action_explore_astral_rift(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0, rid = 0, queue = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_u32(ps, 2, rid) || !param_u32(ps, 3, queue))
        return err_res(1, "expected (country_id, fleet_id, rift_id, queue)");
    uintptr_t r = 0;
    uint32_t rraw = 0;
    if (!ref_lookup(base, "astral_rift", rid, &r, &rraw) || !r)
        return err_res(2, "unknown astral rift id");
    Cmd cmd("explore_astral_rift_fleet_order_command");
    std::string rreason;
    if (!cmd.ok() || !cmd.set_num("fleet", (int64_t)ref_value(base, "fleet", fid)) ||
        !cmd.set_num("astral_rift", (int64_t)rraw) ||
        !cmd.set_num("queue", queue ? 1 : 0) || !cmd.valid(rreason) || !cmd.post())
        return err_res(3, rreason.empty() ? "The game refused the rift exploration" : rreason);
    g_state_rev.fetch_add(1);
    return ok_res("Astral rift exploration order posted");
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
    reg.add({83, "create_fleet", "Create a new fleet from one ship",
             {{"country_id", 0}, {"ship_id", 0}}, action_create_fleet});
    reg.add({84, "move_ships_to_fleet", "Move ships into an existing fleet",
             {{"country_id", 0}, {"fleet_id", 0}, {"ship_ids", 3}, {"name", 2}},
             action_move_ships_to_fleet});
    reg.add({85, "split_fleet", "Split ships off into a new fleet",
             {{"country_id", 0}, {"fleet_id", 0}, {"ship_ids", 3}, {"name", 2}},
             action_split_fleet});
    reg.add({86, "fleet_jump_drive", "Jump a fleet to a system with its jump drive",
             {{"country_id", 0}, {"fleet_id", 0}, {"system_id", 0}, {"queue", 0}},
             action_fleet_jump_drive});
    reg.add({87, "fleet_emergency_ftl", "Order an in-combat fleet to emergency FTL out",
             {{"country_id", 0}, {"fleet_id", 0}}, action_fleet_emergency_ftl});
    reg.add({88, "fleet_set_cloaking", "Activate or deactivate fleet cloaking",
             {{"country_id", 0}, {"fleet_id", 0}, {"enabled", 0}},
             action_fleet_set_cloaking});
    reg.add({89, "build_mining_station", "Build mining station on a planet deposit",
             {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 0}},
             action_build_mining_station});
    reg.add({90, "build_research_station", "Build research station on a planet deposit",
             {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 0}},
             action_build_research_station});
    reg.add({91, "leave_archaeological_site", "Clear excavator from an archaeological site",
             {{"country_id", 0}, {"site_id", 0}},
             action_leave_archaeological_site});
    reg.add({92, "explore_astral_rift", "Order a science ship to explore an astral rift",
             {{"country_id", 0}, {"fleet_id", 0}, {"rift_id", 0}, {"queue", 0}},
             action_explore_astral_rift});
    reg.add({219, "build_observation_station", "Build an observation station above a primitive planet",
             {{"country_id", 0}, {"fleet_id", 0}, {"planet_id", 0}, {"queue", 2}},
             action_build_observation_station});
}

}  // namespace le
