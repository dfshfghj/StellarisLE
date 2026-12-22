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

std::unordered_map<std::string, uintptr_t> component_index_by_base(uintptr_t base) {
    std::unordered_map<std::string, uintptr_t> out;
    uintptr_t db = u64(base + 0x57A7A90);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = 0;
    uint32_t cnt = 0;
    const uint32_t aoffs[2] = {0x20, 0x50};
    const uint32_t coffs[2] = {0x2C, 0x5C};
    for (int k = 0; k < 2; k++) {
        arr = (uintptr_t)u64(db + aoffs[k]);
        cnt = u32(db + coffs[k]);
        if (valid_ptr(arr) && cnt > 0 && cnt <= 4096) break;
    }
    if (!valid_ptr(arr) || cnt == 0 || cnt > 4096) return out;
    for (uint32_t i = 0; i < cnt; i++) {
        uintptr_t sp = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(sp)) continue;
        uintptr_t vec = (uintptr_t)u64(sp + 0xB8);
        uint32_t n = u32(sp + 0xC4);
        if (!valid_ptr(vec) || n == 0 || n >= 64) continue;
        for (uint32_t j = 0; j < n; j++) {
            uintptr_t tp = (uintptr_t)u64(vec + (uintptr_t)j * 8);
            if (!valid_ptr(tp)) continue;
            std::string k = sstr(tp + 0x1B0);
            if (!k.empty()) out.emplace(k, tp);
        }
    }
    return out;
}

std::vector<uint32_t> player_design_ids(uintptr_t base, uintptr_t cp) {
    (void)base;
    std::vector<uint32_t> out;
    uintptr_t data = (uintptr_t)u64(cp + 0x19C0 + 0x10);
    uint32_t count = u32(cp + 0x19C0 + 0x1C);
    if (!valid_ptr(data) || count == 0 || count > 4096) return out;
    std::vector<uint8_t> raw((size_t)count * 4);
    if (!rd(data, raw.data(), raw.size())) return out;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t v = 0;
        memcpy(&v, raw.data() + i * 4, 4);
        out.push_back(v & 0xFFFFFFU);
    }
    return out;
}

uintptr_t design_obj_by_id(uintptr_t base, uint32_t design_id) {
    uintptr_t p = 0;
    ref_lookup(base, "shipdesign", design_id, &p, nullptr);
    return p;
}

uintptr_t stage0_of(uintptr_t design) { return design ? (uintptr_t)u64(design + 0x20) : 0; }
uintptr_t size_of_stage(uintptr_t stage) { return stage ? (uintptr_t)u64(stage + 0x8) : 0; }

std::vector<uintptr_t> sections_of(uintptr_t stage) {
    std::vector<uintptr_t> out;
    uintptr_t data = (uintptr_t)u64(stage + 0x18);
    uint32_t n = u32(stage + 0x24);
    if (!valid_ptr(data) || n == 0 || n > 128) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(data + (uintptr_t)i * 8);
        if (valid_ptr(p)) out.push_back(p);
    }
    return out;
}

void cores_of(uintptr_t stage, uintptr_t* data_out, std::vector<uintptr_t>& cores) {
    cores.clear();
    uintptr_t data = (uintptr_t)u64(stage + 0x30);
    uint32_t n = u32(stage + 0x3C);
    if (data_out) *data_out = data;
    if (!valid_ptr(data) || n == 0 || n > 128) return;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(data + (uintptr_t)i * 8);
        cores.push_back(p);
    }
}

std::vector<uintptr_t> slots_of_section(uintptr_t section) {
    std::vector<uintptr_t> out;
    uintptr_t tpl = (uintptr_t)u64(section + 0x40);
    if (!valid_ptr(tpl)) return out;
    uintptr_t data = (uintptr_t)u64(tpl + 0x178);
    uint32_t n = u32(tpl + 0x184);
    if (!valid_ptr(data) || n == 0 || n > 128) return out;
    for (uint32_t i = 0; i < n; i++) out.push_back(data + (uintptr_t)i * 0x98);
    return out;
}

uintptr_t installed_component(uintptr_t section, uintptr_t slot) {
    uintptr_t data = (uintptr_t)u64(section + 0x50);
    uint32_t n = u32(section + 0x5C);
    if (!valid_ptr(data) || n == 0 || n > 128) return 0;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t e = data + (uintptr_t)i * 0x20;
        if (u64(e + 0x8) == (uint64_t)slot) return (uintptr_t)u64(e + 0x10);
    }
    return 0;
}

bool same_components(uintptr_t a, uintptr_t b) {
    uintptr_t sa = stage0_of(a), sb = stage0_of(b);
    if (!sa || !sb || size_of_stage(sa) != size_of_stage(sb)) return false;
    std::vector<uintptr_t> ca, cb;
    cores_of(sa, nullptr, ca);
    cores_of(sb, nullptr, cb);
    if (ca != cb) return false;
    auto xa = sections_of(sa), xb = sections_of(sb);
    if (xa.size() != xb.size()) return false;
    for (size_t i = 0; i < xa.size(); i++) {
        if (u64(xa[i] + 0x40) != u64(xb[i] + 0x40)) return false;
        for (uintptr_t slot : slots_of_section(xa[i])) {
            if (installed_component(xa[i], slot) != installed_component(xb[i], slot)) return false;
        }
    }
    return true;
}

void set_design_name(uintptr_t design, const std::string& name) {
    uintptr_t pname = design + 0x38;
    assign_cstring_obj(pname + 8, name);
    uint8_t flag = name.find("_SHIP_") == std::string::npos ? 1 : 0;
    le_bridge_mem_write(pname + 0x38, &flag, 1);
    eng_invoke(0x2AEF730UL, design, 0, 0, 0);
}

bool apply_design_edits(uintptr_t base, uintptr_t design,
                        const std::vector<std::string>& slots_entries,
                        const std::vector<std::string>& core_keys,
                        int* changes_out, std::string& err) {
    uintptr_t stage = stage0_of(design);
    if (!stage) {
        err = "The design has no growth stage";
        return false;
    }
    auto comps = component_index_by_base(base);
    auto sections = sections_of(stage);
    int changes = 0;
    for (const auto& line : slots_entries) {
        std::vector<std::string> f;
        {
            std::string cur;
            for (char c : line) {
                if (c == '\t') { f.push_back(cur); cur.clear(); }
                else cur.push_back(c);
            }
            f.push_back(cur);
        }
        while (f.size() < 5) f.push_back("");
        std::string key = f[0];
        int want_sec = atoi(f[1].c_str());
        std::string sec_name = f[2];
        int want_slot = atoi(f[3].c_str());
        std::string slot_name = f[4];
        auto itc = comps.find(key);
        if (itc == comps.end()) {
            err = "Component key '" + key + "' not found";
            return false;
        }
        uintptr_t comp = itc->second;
        uintptr_t sec_hit = 0, slot_hit = 0;
        for (size_t si = 0; si < sections.size(); si++) {
            if (want_sec >= 0 && (int)si != want_sec) continue;
            std::string sname = sstr(sections[si] + 0x18);
            if (!sec_name.empty() && sname != sec_name) continue;
            auto slots = slots_of_section(sections[si]);
            for (size_t k = 0; k < slots.size(); k++) {
                std::string sl = sstr(slots[k] + 0x18);
                bool match = false;
                if (want_slot >= 0 && (int)k == want_slot && slot_name.empty()) match = true;
                if (!slot_name.empty() && sl == slot_name) match = true;
                if (match) {
                    sec_hit = sections[si];
                    slot_hit = slots[k];
                    break;
                }
            }
            if (slot_hit) break;
        }
        if (!slot_hit) {
            err = "No such slot for component '" + key + "'";
            return false;
        }
        uint8_t ss = u8(slot_hit + 0x94), st = u8(slot_hit + 0x95);
        uint8_t cs = u8(comp + 0x1E0), ct = u8(comp + 0x1E1);
        if (!(((ss == cs) || (ss == 0xB)) && ((st == ct) || (st == 4)))) {
            err = "'" + key + "' does not fit slot " + sstr(slot_hit + 0x18);
            return false;
        }
        uintptr_t before = installed_component(sec_hit, slot_hit);
        if (!eng_invoke(0x2B15F80UL, sec_hit, comp, slot_hit, 0)) {
            err = "'" + key + "' cannot be installed in that slot";
            return false;
        }
        if (installed_component(sec_hit, slot_hit) != comp) {
            err = "'" + key + "' does not fit that slot";
            return false;
        }
        if (before != comp) changes++;
    }
    for (const auto& key : core_keys) {
        auto itc = comps.find(key);
        if (itc == comps.end()) {
            err = "Component key '" + key + "' not found";
            return false;
        }
        uintptr_t comp = itc->second;
        uintptr_t cset = (uintptr_t)u64(comp + 0x828);
        uintptr_t data = 0;
        std::vector<uintptr_t> cores;
        cores_of(stage, &data, cores);
        int hit = -1;
        for (size_t i = 0; i < cores.size(); i++) {
            if ((uintptr_t)u64(cores[i] + 0x828) == cset) {
                hit = (int)i;
                break;
            }
        }
        if (hit < 0 || !data) {
            err = "This hull has no required slot for '" + key + "'";
            return false;
        }
        if (cores[hit] != comp) {
            uint64_t cpv = (uint64_t)comp;
            le_bridge_mem_write(data + (uintptr_t)hit * 8, &cpv, 8);
            changes++;
        }
    }
    eng_invoke(0x2B14E10UL, stage, 0, 0, 0);
    *changes_out = changes;
    return true;
}

bool post_design(uintptr_t base, uintptr_t cp, uintptr_t source, const std::string& name,
                 const std::vector<std::string>& slots_entries,
                 const std::vector<std::string>& core_keys, bool is_new,
                 std::string& err) {
    Cmd cmd("create_or_update_ship_design");
    if (!cmd.ok()) {
        err = "command unavailable";
        return false;
    }
    uintptr_t ptr = cmd.raw_ptr();
    uint32_t cid_raw = u32(cp + 0x20);
    if (!eng_invoke(0x431F860UL, ptr, source, cid_raw, 0)) {
        err = "design ctor failed";
        return false;
    }
    uintptr_t copy = ptr + 0x20;
    uint32_t inv = 0xFFFFFFFFU;
    le_bridge_mem_write(copy + 0x10, &inv, 4);
    if (!name.empty()) set_design_name(copy, name);
    int changes = 0;
    if (!apply_design_edits(base, copy, slots_entries, core_keys, &changes, err)) return false;
    eng_invoke(0x2AEF730UL, copy, 0, 0, 0);
    uintptr_t stage = stage0_of(copy);
    uintptr_t reason = make_cstring_obj();
    uintptr_t ok_save = 0;
    if (!eng_invoke(0x2B12B70UL, stage, 0, cp, reason, &ok_save)) {
        err = "the engine's design check failed";
        return false;
    }
    if (!(ok_save & 0xFF)) {
        std::string why = reason ? read_cstring_obj(reason) : "";
        err = why.empty() ? "The game refused the design" : why;
        return false;
    }
    if (is_new) {
        for (uint32_t did : player_design_ids(base, cp)) {
            uintptr_t other = design_obj_by_id(base, did);
            if (other && same_components(copy, other)) {
                err = "Identical to your design '" + sstr(other + 0x50) + "' (" +
                      std::to_string(did) + ")";
                return false;
            }
        }
    }
    std::string r;
    if (!cmd.valid(r) || !cmd.post()) {
        err = r.empty() ? "The game refused the design" : r;
        return false;
    }
    g_state_rev.fetch_add(1);
    return true;
}

bool ship_buildable(uintptr_t base, uint32_t design_id, uint32_t starbase_id,
                    int64_t species_id, uintptr_t* out_buildable, bool* out_colony,
                    uint32_t* out_species, std::string& err) {
    uintptr_t impl = le_bridge_alloc(0x600);
    if (!impl) {
        err = "alloc failed";
        return false;
    }
    if (!eng_invoke(0x2AFA3B0UL, impl, design_id, 0, 0)) {
        err = "design implementation ctor failed";
        return false;
    }
    uint8_t ship_class = u8(impl + 0x468);
    bool is_colony = ship_class == 2;
    uintptr_t orbit = le_bridge_alloc(0x18);
    if (!orbit) {
        err = "alloc failed";
        return false;
    }
    uint32_t sb = starbase_id;
    uint8_t two = 2;
    le_bridge_mem_write(orbit, &sb, 4);
    le_bridge_mem_write(orbit + 4, &two, 1);
    uintptr_t out = le_bridge_alloc(8);
    if (!out) {
        err = "alloc failed";
        return false;
    }
    uint32_t species_used = 0;
    if (is_colony) {
        uintptr_t cp = le_bridge_player_country();
        if (species_id < 0) species_used = cp ? u32(cp + 0x153C) : 0;
        else species_used = ref_value(base, "species", (uint32_t)species_id);
        uintptr_t col = le_bridge_alloc(0x20);
        if (!col) {
            err = "alloc failed";
            return false;
        }
        uint64_t designation = u64(base + 0x572CD88UL);
        le_bridge_mem_write(col + 0x8, &designation, 8);
        le_bridge_mem_write(col + 0x10, &species_used, 4);
        uint8_t zero = 0;
        le_bridge_mem_write(col + 0x14, &zero, 1);
        if (!eng_invoke(0x217BA10UL, out, orbit, impl, col)) {
            err = "colony buildable ctor failed";
            return false;
        }
    } else {
        if (!eng_invoke(0x217B570UL, out, orbit, impl, 0)) {
            err = "ship buildable ctor failed";
            return false;
        }
    }
    uintptr_t b = (uintptr_t)u64(out);
    if (!valid_ptr(b)) {
        err = "the game makes no buildable for this design";
        return false;
    }
    if (out_buildable) *out_buildable = b;
    if (out_colony) *out_colony = is_colony;
    if (out_species) *out_species = species_used;
    return true;
}

bool shipyard_of(uintptr_t base, int64_t starbase_id, int64_t system_id,
                 uint32_t* out_sb, uint32_t* out_queue, std::string& err) {
    if (starbase_id < 0) {
        if (system_id < 0) {
            err = "Pass starbase_id, or system_id of a system with a starbase";
            return false;
        }
        uintptr_t sys_obj = 0;
        if (!ref_lookup(base, "system", (uint32_t)system_id, &sys_obj, nullptr) || !sys_obj) {
            err = "system not found";
            return false;
        }
        auto ids = read_ref_array(sys_obj + 0x570);
        if (ids.empty()) {
            err = "System has no starbase";
            return false;
        }
        starbase_id = ids[0];
    }
    uintptr_t sb = 0;
    if (!ref_lookup(base, "starbase", (uint32_t)starbase_id, &sb, nullptr) || !sb) {
        err = "Starbase not found";
        return false;
    }
    uintptr_t queue = 0;
    if (!eng_invoke(0x2024FC0UL, sb, 0, 0, 0, &queue) || queue == 0xFFFFFFFFU ||
        queue > 0xFFFFFFU) {
        err = "Starbase has no shipyard queue";
        return false;
    }
    if (out_sb) *out_sb = (uint32_t)starbase_id;
    if (out_queue) *out_queue = (uint32_t)queue;
    return true;
}

ActionResult action_delete_ship_design(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t did = 0;
    if (ps.size() != 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, did))
        return err_res(1, "expected (country_id, design_id)");
    uintptr_t design = 0;
    uint32_t dr = 0;
    ref_lookup(base, "shipdesign", did, &design, &dr);
    uint32_t design_val = design ? u32(design + 0x10) : 0;
    if (!design_val) return err_res(2, "design not found");
    Cmd cmd("remove_ship_design");
    std::string r;
    if (!cmd.ok() || !cmd.set_num("country", (int64_t)(raw & 0xFFFFFFU)) ||
        !cmd.set_num("design", (int64_t)design_val) || !cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "engine refused to delete design" : r);
    g_state_rev.fetch_add(1);
    return ok_res("design deleted");
}

ActionResult action_build_ship(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t design_id = 0, count = 1; int64_t sb_id = -1, sys_id = -1, species_id = -1;
    if (ps.size() != 6 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, design_id) || !param_i64(ps, 2, sb_id) ||
        !param_i64(ps, 3, sys_id) || !param_u32(ps, 4, count) ||
        !param_i64(ps, 5, species_id))
        return err_res(1, "expected (country_id, design_id, starbase_id, system_id, count, species_id)");
    uintptr_t design = design_obj_by_id(base, design_id);
    if (!design) return err_res(2, "Ship design not found");
    uint32_t sb = 0, queue = 0;
    std::string err;
    if (!shipyard_of(base, sb_id, sys_id, &sb, &queue, err)) return err_res(2, err);
    if (count < 1) count = 1;
    if (count > 10) count = 10;
    uint32_t queued = 0;
    for (uint32_t i = 0; i < count; i++) {
        uintptr_t b = 0;
        bool colony = false;
        uint32_t sp = 0;
        if (!ship_buildable(base, design_id, sb, species_id, &b, &colony, &sp, err)) break;
        if (!queue_buildable(base, raw & 0xFFFFFFU, b, queue, true, err)) break;
        queued++;
    }
    if (queued == 0) return err_res(3, err.empty() ? "The game refused the ship" : err);
    return ok_res("queued " + std::to_string(queued) + " ship(s)");
}

ActionResult action_create_ship_design(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string ship_size, name, slots_s, cores_s;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, ship_size) || !param_str(ps, 2, name) ||
        !param_str(ps, 3, slots_s) || !param_str(ps, 4, cores_s))
        return err_res(1, "expected (country_id, ship_size, name, slots, core_components)");
    if (ship_size.empty()) return err_res(1, "ship_size is required");
    uintptr_t proto = 0;
    for (uint32_t did : player_design_ids(base, cp)) {
        uintptr_t d = design_obj_by_id(base, did);
        if (!d) continue;
        uintptr_t stage = stage0_of(d);
        uintptr_t sz = size_of_stage(stage);
        if (!sz) continue;
        if (sstr(sz + 0x20) == ship_size && (u64(sz + 0xC8) & 2)) {
            proto = d;
            break;
        }
    }
    if (!proto) return err_res(2, "You have no design of hull '" + ship_size + "' to start from");
    if (name.empty()) return err_res(1, "name is required");
    for (uint32_t did : player_design_ids(base, cp)) {
        uintptr_t d = design_obj_by_id(base, did);
        if (d && sstr(d + 0x50) == name)
            return err_res(2, "You already have a design named '" + name + "'");
    }
    std::vector<std::string> slots, cores;
    if (!slots_s.empty()) slots = split_csv_keep(slots_s, ';');
    if (!cores_s.empty()) cores = split_csv(cores_s);
    std::string err;
    if (!post_design(base, cp, proto, name, slots, cores, true, err))
        return err_res(3, err);
    return ok_res("Design posted");
}

ActionResult action_update_ship_design(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t design_id = 0; std::string name, slots_s, cores_s;
    if (ps.size() != 5 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, design_id) || !param_str(ps, 2, name) ||
        !param_str(ps, 3, slots_s) || !param_str(ps, 4, cores_s))
        return err_res(1, "expected (country_id, design_id, name, slots, core_components)");
    uintptr_t design = 0;
    for (uint32_t did : player_design_ids(base, cp)) {
        if (did == (design_id & 0xFFFFFFU)) {
            design = design_obj_by_id(base, did);
            break;
        }
    }
    if (!design) return err_res(2, "Design is not one of your designs");
    uintptr_t stage = stage0_of(design);
    uintptr_t sz = size_of_stage(stage);
    if (!sz || !(u64(sz + 0xC8) & 2))
        return err_res(2, "Design is not a customizable ship design");
    std::string current = sstr(design + 0x50);
    if (!name.empty() && name != current)
        return err_res(1, "Renaming is not supported");
    std::vector<std::string> slots, cores;
    if (!slots_s.empty()) slots = split_csv_keep(slots_s, ';');
    if (!cores_s.empty()) cores = split_csv(cores_s);
    std::string err;
    if (!post_design(base, cp, design, "", slots, cores, false, err))
        return err_res(3, err);
    return ok_res("Design update posted");
}

ActionResult action_set_fleet_template_quota(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fleet_id = 0, design_id = 0, target_quota = 0;
    if (ps.size() != 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fleet_id) || !param_u32(ps, 2, design_id) ||
        !param_u32(ps, 3, target_quota))
        return err_res(1, "expected (country_id, fleet_id, design_id, target_quota)");
    uintptr_t ft = 0;
    uintptr_t fobj = 0;
    ref_lookup(base, "fleet", fleet_id, &fobj, nullptr);
    std::vector<uint32_t> tids;
    if (fobj) {
        uint32_t tid = u32(fobj + 0x3D0) & 0xFFFFFFU;
        if (tid != 0xFFFFFFU) tids.push_back(tid);
    }
    uintptr_t db = u64(base + 0x5733A58);
    uintptr_t arr = valid_ptr(db) ? (uintptr_t)u64(db + 0x18) : 0;
    uint32_t cap = valid_ptr(db) ? u32(db + 0x20) : 0;
    if (valid_ptr(arr) && cap > 0 && cap <= 65536) {
        uint32_t lim = std::min<uint32_t>(cap, 4096);
        for (uint32_t i = 0; i < lim; i++) {
            uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 16 + 8);
            if (!valid_ptr(p)) continue;
            uint32_t tid = u32(p + 0x8) & 0xFFFFFFU;
            uint32_t assoc = u32(p + 0x88) & 0xFFFFFFU;
            if (tid == (fleet_id & 0xFFFFFFU) || assoc == (fleet_id & 0xFFFFFFU)) {
                if (std::find(tids.begin(), tids.end(), tid) == tids.end()) tids.push_back(tid);
                if (assoc == (fleet_id & 0xFFFFFFU) && !ft) ft = p;
            }
        }
    }
    if (!ft && !tids.empty()) ref_lookup(base, "fleet_template", tids[0], &ft, nullptr);
    if (!ft) return err_res(2, "Could not find fleet template for fleet ID");
    uintptr_t designs = (uintptr_t)u64(ft + 0x28);
    uint32_t cnt = u32(ft + 0x34);
    if (!valid_ptr(designs) || cnt == 0 || cnt > 64)
        return err_res(2, "Fleet template has no design entries");
    uintptr_t target = 0;
    for (uint32_t d = 0; d < cnt; d++) {
        uintptr_t eaddr = designs + (uintptr_t)d * 0x560;
        uint32_t did = u32(eaddr + 0x550) & 0xFFFFFFU;
        if (did == (design_id & 0xFFFFFFU)) {
            target = eaddr;
            break;
        }
    }
    if (!target) return err_res(2, "Design ID not found in template");
    uint32_t q = target_quota;
    le_bridge_mem_write(target + 0x558, &q, 4);
    g_state_rev.fetch_add(1);
    return ok_res("Fleet template quota updated");
}

}  // namespace

ActionResult build_colony_ship_action(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t sb_id = 0, design_id = 0, species_id = 0xFFFFFFFFU, queue_opt = 0;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, sb_id) || !param_u32(ps, 2, design_id) ||
        !param_u32(ps, 3, species_id))
        return err_res(1, "expected (country_id, shipyard_starbase_id, design_id, species_id)");
    if (ps.size() > 4) param_u32(ps, 4, queue_opt);
    uint32_t sb = 0, queue = 0;
    std::string err;
    if (!shipyard_of(base, (int64_t)sb_id, -1, &sb, &queue, err))
        return err_res(2, err.empty() ? "shipyard not found" : err);
    int64_t sp = (species_id == 0xFFFFFFFFU || species_id == 0) ? -1 : (int64_t)species_id;
    uintptr_t b = 0; bool is_colony = false; uint32_t used_sp = 0;
    if (!ship_buildable(base, design_id, sb, sp, &b, &is_colony, &used_sp, err))
        return err_res(3, err.empty() ? "cannot build colony ship" : err);
    if (!is_colony) return err_res(2, "design is not a colony ship design");
    std::string reason;
    if (!queue_buildable(base, (raw & 0xFFFFFFU), b, queue, true, reason))
        return err_res(3, reason.empty() ? "engine refused colony ship" : reason);
    g_state_rev.fetch_add(1);
    return ok_res("Colony ship queued");
}

void register_ship_actions(ActionRegistry& reg) {
    reg.add({18, "delete_ship_design", "Delete ship design",
             {{"country_id", 0}, {"design_id", 0}}, action_delete_ship_design});
    reg.add({59, "build_ship", "Queue ship construction",
             {{"country_id", 0}, {"design_id", 0}, {"starbase_id", 1}, {"system_id", 1},
              {"count", 0}, {"species_id", 1}}, action_build_ship});
    reg.add({60, "create_ship_design", "Create ship design",
             {{"country_id", 0}, {"ship_size", 2}, {"name", 2}, {"slots", 2}, {"cores", 2}},
             action_create_ship_design});
    reg.add({61, "update_ship_design", "Update ship design",
             {{"country_id", 0}, {"design_id", 0}, {"name", 2}, {"slots", 2}, {"cores", 2}},
             action_update_ship_design});
    reg.add({62, "set_fleet_template_quota", "Set fleet template quota",
             {{"country_id", 0}, {"fleet_id", 0}, {"design_id", 0}, {"target_quota", 0}},
             action_set_fleet_template_quota});
}

}  // namespace le
