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

ActionResult action_start_terraforming(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string tclass; int64_t lidx = -1;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, tclass) || !param_i64(ps, 3, lidx))
        return err_res(1, "expected (country_id, planet_id, target_class, link_index)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    if (lidx < 0) {
        std::string want = lower_ascii(tclass);
        if (want.empty()) return err_res(1, "target_class or link_index is required");
        uintptr_t cls = (uintptr_t)u64(p + 0x148);
        uintptr_t db = u64(base + 0x5757218);
        uintptr_t arr = valid_ptr(db) ? (uintptr_t)u64(db + 0x10) : 0;
        uint32_t n = valid_ptr(db) ? u32(db + 0x1C) : 0;
        bool found = false;
        if (valid_ptr(cls) && valid_ptr(arr) && n > 0 && n < 2000) {
            for (uint32_t i = 0; i < n; i++) {
                uintptr_t ln = (uintptr_t)u64(arr + (uintptr_t)i * 8);
                if (!valid_ptr(ln) || u64(ln + 0x248) != (uint64_t)cls) continue;
                uintptr_t to = (uintptr_t)u64(ln + 0x250);
                if (!valid_ptr(to)) continue;
                std::string k = lower_ascii(sstr(to + 0x28));
                if (k == want || k == "pc_" + want) {
                    lidx = (int64_t)u32(ln + 0x3B8);
                    found = true;
                    break;
                }
            }
        }
        if (!found) return err_res(2, "no terraforming link to '" + tclass + "'");
    }
    Cmd cmd("start_terraformation");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("planet", (int64_t)ref_value(base, "planet", pid)) ||
        !cmd.set_num("terraform_link", lidx) ||
        !cmd.set_num("who", (int64_t)(raw & 0xFFFFFFU)) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("terraforming started");
}

ActionResult action_cancel_terraforming(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, pid))
        return err_res(1, "expected (country_id, planet_id)");
    if (!planet_ptr(base, pid)) return err_res(2, "planet not found");
    Cmd cmd("cancel_terraformation");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("planet", (int64_t)ref_value(base, "planet", pid)) ||
        !cmd.set_num("who", (int64_t)(raw & 0xFFFFFFU)) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("terraforming cancelled");
}

ActionResult action_ascend_colony(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, pid))
        return err_res(1, "expected (country_id, planet_id)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    Cmd cmd("increase_planetary_ascension_tier");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("ascended");
}

ActionResult action_set_job_priority(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, planet_id, job_key)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) return err_res(2, "colony object not found");
    std::string want = lower_ascii(key);
    if (want.rfind("job_", 0) == 0) want = want.substr(4);
    std::vector<std::pair<uintptr_t, uintptr_t>> jobs;
    colony_jobs(base, cobj, jobs);
    uintptr_t job_type = 0;
    for (auto& j : jobs) {
        uintptr_t jt = j.second;
        if (valid_ptr(jt) && lower_ascii(sstr(jt + 0x20)) == want) {
            job_type = jt;
            break;
        }
    }
    if (!job_type) return err_res(2, "job '" + key + "' not found on colony");
    Cmd cmd("set_favorite_job_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.set_num("job", (int64_t)job_type) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("job prioritized");
}

ActionResult action_set_job_workforce_limit(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string key; int64_t limit = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key) || !param_i64(ps, 3, limit))
        return err_res(1, "expected (country_id, planet_id, job_key, limit)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) return err_res(2, "colony object not found");
    std::string want = lower_ascii(key);
    if (want.rfind("job_", 0) == 0) want = want.substr(4);
    std::vector<std::pair<uintptr_t, uintptr_t>> jobs;
    colony_jobs(base, cobj, jobs);
    uintptr_t target_handle = 0;
    for (auto& j : jobs) {
        uintptr_t jt = j.second;
        if (valid_ptr(jt) && lower_ascii(sstr(jt + 0x20)) == want) {
            target_handle = j.first;
            break;
        }
    }
    if (!target_handle) return err_res(2, "job '" + key + "' not found on colony");
    Cmd cmd("change_job_priority_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("job", (int64_t)(target_handle & 0xFFFFFFU)) ||
        !cmd.set_num("amount", (int64_t)(limit * 100000)) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused" : r);
    g_state_rev.fetch_add(1);
    return ok_res("workforce limit set");
}

ActionResult action_build_district(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, planet_id, district_key)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (!colony_obj(base, colony)) return err_res(2, "planet has no colony");
    uint32_t q = 0;
    if (!planet_queue(p, &q)) return err_res(2, "planet has no construction queue");
    uintptr_t typ = db_by_key(base, DISTRICT_TYPE_DB, key);
    if (!typ) return err_res(2, "unknown district type '" + key + "'");
    auto blob = blob_q_q_i_i_i(base + VT_DISTRICT + 0x10, (uint64_t)typ, colony, 0, 0);
    blob.resize(0x18);
    uintptr_t addr = alloc_buildable(base, blob);
    std::string reason;
    if (!addr || !queue_buildable(base, (uint32_t)cp ? (raw & 0xFFFFFFU) : 0, addr, q, true, reason))
        return err_res(3, reason.empty() ? "engine refused district" : reason);
    return ok_res("district queued");
}

ActionResult action_build_building(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string key; int64_t zone_id = -1;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key) || !param_i64(ps, 3, zone_id))
        return err_res(1, "expected (country_id, planet_id, building_key, zone_id)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) return err_res(2, "planet has no colony");
    uint32_t q = 0;
    if (!planet_queue(p, &q)) return err_res(2, "planet has no construction queue");
    uintptr_t typ = db_by_key(base, BUILDING_TYPE_DB, key);
    if (!typ) return err_res(2, "unknown building type '" + key + "'");
    auto zones = colony_zones(base, cobj);
    if (zone_id >= 0) {
        std::vector<ZoneRef> filtered;
        for (auto& z : zones) if ((int64_t)z.zone_id == zone_id) filtered.push_back(z);
        zones = filtered;
    }
    std::string last;
    for (auto& z : zones) {
        auto blob = blob_q_q_i_i_i(base + VT_BUILDING + 0x10, (uint64_t)typ, colony,
                                   z.zone_id, 0xFFFFFFFFU);
        uintptr_t addr = alloc_buildable(base, blob);
        std::string reason;
        if (addr && queue_buildable(base, raw & 0xFFFFFFU, addr, q, false, reason)) {
            if (queue_buildable(base, raw & 0xFFFFFFU, addr, q, true, reason))
                return ok_res("building queued");
        }
        if (last.empty()) last = reason;
    }
    return err_res(3, last.empty() ? "engine refused building in every zone" : last);
}

ActionResult action_clear_blocker(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; int64_t did = -1; std::string dkey;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_i64(ps, 2, did) || !param_str(ps, 3, dkey))
        return err_res(1, "expected (country_id, planet_id, deposit_id, deposit_key)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uint32_t q = 0;
    if (!planet_queue(p, &q)) return err_res(2, "planet has no construction queue");
    if (did < 0) {
        if (dkey.empty()) return err_res(1, "deposit_id or deposit_key is required");
        uintptr_t data = (uintptr_t)u64(p + 0x60);
        uint32_t n = u32(p + 0x6C);
        bool found = false;
        if (valid_ptr(data) && n > 0 && n < 64) {
            std::vector<uint8_t> rawbytes((size_t)n * 4);
            if (rd(data, rawbytes.data(), rawbytes.size())) {
                for (uint32_t i = 0; i < n; i++) {
                    uint32_t id = 0;
                    memcpy(&id, rawbytes.data() + i * 4, 4);
                    id &= 0xFFFFFFU;
                    uintptr_t dep = slot_obj(base, 0x5733A70, id);
                    if (!dep) continue;
                    uintptr_t tptr = (uintptr_t)u64(dep + 0x18);
                    if (!valid_ptr(tptr)) continue;
                    std::string k = sstr(tptr + 0x20);
                    if (k != dkey) continue;
                    uintptr_t catp = (uintptr_t)u64(tptr + 0x80);
                    std::string cat = valid_ptr(catp) ? sstr(catp + 0x20) : "";
                    if (cat.find("blocker") != std::string::npos) {
                        did = (int64_t)id;
                        found = true;
                        break;
                    }
                }
            }
        }
        if (!found) return err_res(2, "blocker '" + dkey + "' not found on planet");
    }
    std::vector<uint8_t> blob;
    put_u64(blob, base + VT_CLEAR_BLOCKER + 0x10);
    put_u32(blob, (uint32_t)did);
    put_u32(blob, colony);
    uintptr_t addr = alloc_buildable(base, blob);
    std::string reason;
    if (!addr || !queue_buildable(base, raw & 0xFFFFFFU, addr, q, true, reason))
        return err_res(3, reason.empty() ? "engine refused to clear blocker" : reason);
    return ok_res("blocker queued");
}

ActionResult action_recruit_planet_army(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string key; int64_t species_id = -1;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key) || !param_i64(ps, 3, species_id))
        return err_res(1, "expected (country_id, planet_id, army_key, species_id)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uint32_t q = 0;
    if (!planet_queue(p, &q)) return err_res(2, "planet has no construction queue");
    uintptr_t typ = db_by_key(base, ARMY_TYPE_DB, key);
    if (!typ) return err_res(2, "unknown army type '" + key + "'");
    uint32_t sp;
    if (species_id < 0) sp = u32(cp + 0x153C);
    else sp = ref_value(base, "species", (uint32_t)species_id);
    std::vector<uint8_t> blob;
    put_u64(blob, base + VT_ARMY + 0x10);
    put_u64(blob, (uint64_t)typ);
    put_u32(blob, sp);
    put_u32(blob, 0);
    put_u32(blob, colony);
    put_u32(blob, 0);
    put_u32(blob, 0xFFFFFFFFU);
    put_u32(blob, 0);
    uintptr_t addr = alloc_buildable(base, blob);
    std::string reason;
    if (!addr || !queue_buildable(base, raw & 0xFFFFFFU, addr, q, true, reason))
        return err_res(3, reason.empty() ? "engine refused army" : reason);
    return ok_res("army queued");
}

ActionResult action_demolish_district(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; std::string key;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, planet_id, district_key)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uintptr_t typ = db_by_key(base, DISTRICT_TYPE_DB, key);
    if (!typ) return err_res(2, "unknown district type '" + key + "'");
    Cmd cmd("destroy_district_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
        !cmd.set_num("district", (int64_t)typ) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused to demolish district" : r);
    g_state_rev.fetch_add(1);
    return ok_res("district demolished");
}

ActionResult action_set_district_zone(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0, district_id = 0; int64_t slot = 0; std::string key;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_u32(ps, 2, district_id) ||
        !param_i64(ps, 3, slot) || !param_str(ps, 4, key))
        return err_res(1, "expected (country_id, planet_id, district_id, slot, zone_key)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uint32_t q = 0;
    if (!planet_queue(p, &q)) return err_res(2, "planet has no construction queue");
    uintptr_t typ = db_by_key(base, ZONE_TYPE_DB, key);
    if (!typ) return err_res(2, "unknown zone type '" + key + "'");
    std::vector<uint8_t> blob;
    put_u64(blob, base + VT_ZONE + 0x10);
    put_u64(blob, (uint64_t)typ);
    put_u32(blob, colony);
    put_u32(blob, district_id);
    put_i32(blob, (int32_t)slot);
    put_u32(blob, 0);
    uintptr_t addr = alloc_buildable(base, blob);
    std::string reason;
    if (!addr || !queue_buildable(base, raw & 0xFFFFFFU, addr, q, true, reason))
        return err_res(3, reason.empty() ? "engine refused zone" : reason);
    return ok_res("zone queued");
}

ActionResult action_upgrade_building(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0, bid = 0; std::string key;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_u32(ps, 2, bid) || !param_str(ps, 3, key))
        return err_res(1, "expected (country_id, planet_id, building_id, upgrade_to_key)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) return err_res(2, "planet has no colony");
    uint32_t q = 0;
    if (!planet_queue(p, &q)) return err_res(2, "planet has no construction queue");
    if (key.empty()) return err_res(1, "upgrade_to_key is required");
    int64_t zone_id = -1;
    auto zones = colony_zones(base, cobj);
    for (auto& z : zones) {
        uintptr_t bdata = (uintptr_t)u64(z.zobj + 0x1A8);
        uint32_t bn = u32(z.zobj + 0x1B4);
        if (!valid_ptr(bdata) || bn == 0 || bn >= 64) continue;
        std::vector<uint8_t> rawbytes((size_t)bn * 4);
        if (!rd(bdata, rawbytes.data(), rawbytes.size())) continue;
        for (uint32_t j = 0; j < bn; j++) {
            uint32_t x = 0;
            memcpy(&x, rawbytes.data() + j * 4, 4);
            if ((x & 0xFFFFFFU) == (bid & 0xFFFFFFU)) {
                zone_id = (int64_t)z.zone_id;
                break;
            }
        }
        if (zone_id >= 0) break;
    }
    if (zone_id < 0) return err_res(2, "building is not in any zone of planet");
    uintptr_t typ = db_by_key(base, BUILDING_TYPE_DB, key);
    if (!typ) return err_res(2, "unknown building type '" + key + "'");
    std::vector<uint8_t> blob;
    put_u64(blob, base + VT_UPGRADE + 0x10);
    put_u64(blob, (uint64_t)typ);
    put_u32(blob, colony);
    put_u32(blob, (uint32_t)zone_id);
    put_u32(blob, bid);
    put_u32(blob, 0);
    uintptr_t addr = alloc_buildable(base, blob);
    std::string reason;
    if (!addr || !queue_buildable(base, raw & 0xFFFFFFU, addr, q, true, reason))
        return err_res(3, reason.empty() ? "engine refused building upgrade" : reason);
    return ok_res("building upgrade queued");
}

ActionResult action_disband_planet_army(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0, aid = 0;
    if (ps.size() != 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_u32(ps, 2, aid))
        return err_res(1, "expected (country_id, planet_id, army_id)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) return err_res(2, "planet has no active colony");
    uintptr_t arr = (uintptr_t)u64(cobj + 0xD0);
    uint32_t n = u32(cobj + 0xDC);
    uint32_t handle = 0;
    bool found = false;
    if (valid_ptr(arr) && n > 0 && n < 4096) {
        std::vector<uint8_t> raw((size_t)n * 4);
        if (rd(arr, raw.data(), raw.size())) {
            for (uint32_t i = 0; i < n; i++) {
                uint32_t h = 0;
                memcpy(&h, raw.data() + i * 4, 4);
                if ((h & 0xFFFFFFU) == (aid & 0xFFFFFFU) || h == aid) {
                    handle = h;
                    found = true;
                    break;
                }
            }
        }
    }
    if (!found) return err_res(2, "army is not stationed on that planet");
    Cmd cmd("disband_army_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    std::vector<uint32_t> ids{handle};
    std::string r;
    if (!set_ref_array(cmd, 40, ids) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "army cannot be disbanded" : r);
    g_state_rev.fetch_add(1);
    return ok_res("army disbanded");
}

ActionResult action_embark_all_armies(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, pid))
        return err_res(1, "expected (country_id, planet_id)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    if (colony == 0xFFFFFFU) return err_res(2, "planet has no colony");
    std::vector<uint32_t> handles;
    auto slots = scan_db(base, 0x5733A68, 65536);
    for (const auto& s : slots) {
        uintptr_t a = s.ptr;
        if (u8(a + 0x2B9) == 0) continue;
        if ((u32(a + 0x170) & 0xFFFFFFU) != colony) continue;
        if ((u32(a + 0x174) & 0xFFFFFFU) != 0xFFFFFFU) continue;  // embarked
        uintptr_t tp = (uintptr_t)u64(a + 0x138);
        if (!valid_ptr(tp) || u8(tp + 0x352)) continue;  // defense
        uint32_t aid = u32(a + 0x10);
        handles.push_back(ref_value(base, "army", aid));
    }
    if (handles.empty()) return err_res(2, "no assault armies on the planet to embark");
    Cmd cmd("move_army_to_orbit_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint8_t zero = 0;
    std::string r;
    if (!set_ref_array(cmd, 40, handles) || !cmd.raw_write(56, &zero, 1) ||
        !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "armies cannot embark" : r);
    g_state_rev.fetch_add(1);
    return ok_res("armies embarked");
}

ActionResult action_set_planet_army_settings(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pid = 0; int64_t deploy = -1, builder = -1;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pid) || !param_i64(ps, 2, deploy) || !param_i64(ps, 3, builder))
        return err_res(1, "expected (country_id, planet_id, deploy_in_orbit, include_in_builder)");
    uintptr_t p = planet_ptr(base, pid);
    if (!p) return err_res(2, "planet not found");
    uint32_t colony = u32(p + 0xE0) & 0xFFFFFFU;
    uintptr_t cobj = colony_obj(base, colony);
    if (!cobj) return err_res(2, "Planet has no active colony");
    bool cur_deploy = (u8(p + 0xCB4) & 0x40) != 0;
    bool cur_builder = (u8(cobj + 0x1060) & 0x08) != 0;
    if (deploy >= 0 && ((deploy != 0) != cur_deploy)) {
        Cmd cmd("toggle_deploy_in_orbit_command");
        std::string r;
        if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
            !cmd.set_num("planet", (int64_t)ref_value(base, "planet", pid)) ||
            !cmd.valid(r) || !cmd.post())
            return err_res(3, r.empty() ? "game refused army setting" : r);
        g_state_rev.fetch_add(1);
    }
    if (builder >= 0 && ((builder != 0) != cur_builder)) {
        Cmd cmd("toggle_include_in_army_builder_command");
        std::string r;
        if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
            !cmd.set_num("colony", (int64_t)ref_value(base, "colony", colony)) ||
            !cmd.valid(r) || !cmd.post())
            return err_res(3, r.empty() ? "game refused army setting" : r);
        g_state_rev.fetch_add(1);
    }
    return ok_res("Planet army settings updated");
}

ActionResult action_cancel_construction(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t item_id = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, item_id))
        return err_res(1, "expected (country_id, item_id)");
    Cmd cmd("remove_buildable_from_queue_command");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("item", (int64_t)item_id) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused to cancel item" : r);
    g_state_rev.fetch_add(1);
    return ok_res("Construction item removed from its queue");
}

}  // namespace

void register_planet_actions(ActionRegistry& reg) {
    reg.add({11, "start_terraforming", "Start terraforming",
             {{"country_id", 0}, {"planet_id", 0}, {"target_class", 2}, {"link_index", 1}},
             action_start_terraforming});
    reg.add({12, "cancel_terraforming", "Cancel terraforming",
             {{"country_id", 0}, {"planet_id", 0}}, action_cancel_terraforming});
    reg.add({13, "ascend_colony", "Raise ascension tier",
             {{"country_id", 0}, {"planet_id", 0}}, action_ascend_colony});
    reg.add({19, "set_job_priority", "Prioritize job",
             {{"country_id", 0}, {"planet_id", 0}, {"job_key", 2}},
             action_set_job_priority});
    reg.add({20, "set_job_workforce_limit", "Set job workforce limit",
             {{"country_id", 0}, {"planet_id", 0}, {"job_key", 2}, {"limit", 1}},
             action_set_job_workforce_limit});
    reg.add({27, "build_district", "Queue district",
             {{"country_id", 0}, {"planet_id", 0}, {"district_key", 2}},
             action_build_district});
    reg.add({28, "build_building", "Queue building",
             {{"country_id", 0}, {"planet_id", 0}, {"building_key", 2}, {"zone_id", 1}},
             action_build_building});
    reg.add({29, "clear_blocker", "Clear planet blocker",
             {{"country_id", 0}, {"planet_id", 0}, {"deposit_id", 1}, {"deposit_key", 2}},
             action_clear_blocker});
    reg.add({30, "recruit_planet_army", "Recruit planet army",
             {{"country_id", 0}, {"planet_id", 0}, {"army_key", 2}, {"species_id", 1}},
             action_recruit_planet_army});
    reg.add({31, "demolish_district", "Demolish district",
             {{"country_id", 0}, {"planet_id", 0}, {"district_key", 2}},
             action_demolish_district});
    reg.add({32, "set_district_zone", "Set district zone slot",
             {{"country_id", 0}, {"planet_id", 0}, {"district_id", 0}, {"slot", 1},
              {"zone_key", 2}}, action_set_district_zone});
    reg.add({35, "upgrade_building", "Queue building upgrade",
             {{"country_id", 0}, {"planet_id", 0}, {"building_id", 0}, {"upgrade_to_key", 2}},
             action_upgrade_building});
    reg.add({41, "disband_planet_army", "Disband planet army",
             {{"country_id", 0}, {"planet_id", 0}, {"army_id", 0}},
             action_disband_planet_army});
    reg.add({42, "embark_all_armies", "Embark all assault armies",
             {{"country_id", 0}, {"planet_id", 0}}, action_embark_all_armies});
    reg.add({51, "set_planet_army_settings", "Toggle planet army settings",
             {{"country_id", 0}, {"planet_id", 0}, {"deploy_in_orbit", 1},
              {"include_in_builder", 1}}, action_set_planet_army_settings});
    reg.add({52, "cancel_construction", "Cancel construction queue item",
             {{"country_id", 0}, {"item_id", 0}}, action_cancel_construction});
}

}  // namespace le
