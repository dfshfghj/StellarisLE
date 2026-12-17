#include "engine/snapshot.hpp"

#include <unordered_map>
#include <cstring>
#include <vector>

#include "engine/memory.hpp"
#include "engine/protocol.hpp"
#include "engine/state.hpp"
#include "engine/wire.hpp"

namespace le {

std::vector<uint8_t> make_snapshot_payload(uintptr_t base, uint64_t static_version) {
    std::vector<uint8_t> payload;
    MetaState m = read_meta(base);
    StrTable st;
    std::vector<Table> tables;

    std::vector<std::string> rnames = resource_names(base);
    std::unordered_map<std::string, int> rindex;
    for (size_t i = 0; i < rnames.size(); i++) rindex[rnames[i]] = (int)i;
    static const char* selected_res[] = {
        "energy", "minerals", "food", "consumer_goods", "alloys", "influence", "unity",
        "trade", "physics_research", "society_research", "engineering_research",
        "volatile_motes", "exotic_gases", "rare_crystals",
    };
    const int n_res = (int)(sizeof(selected_res) / sizeof(selected_res[0]));
    int res_col_idx[32];
    for (int i = 0; i < n_res; i++) {
        auto it = rindex.find(selected_res[i]);
        res_col_idx[i] = it == rindex.end() ? -1 : it->second;
    }

    // ---- countries + fleet owner map + research rows ----
    std::vector<Slot> cslots = scan_db(base, RVA_COUNTRY_DB, 2048);
    std::unordered_map<uint32_t, uint32_t> fleet_owner;
    std::vector<uint32_t> c_id, c_cap_col, c_colonies, c_fleets, c_empire;
    std::vector<std::string> c_name, c_type;
    std::vector<std::vector<double>> c_res(n_res);
    std::vector<uint32_t> r_country, r_area;
    std::vector<uint8_t> r_active;
    std::vector<std::string> r_area_name, r_tech;
    std::vector<uint32_t> r_tier;
    std::vector<uint64_t> r_cost;
    static const char* area_names[3] = {"physics", "society", "engineering"};
    for (const Slot& s : cslots) {
        uintptr_t p = s.ptr;
        uint32_t raw_id = u32(p + 0x20);
        if (raw_id == INVALID_ID) continue;
        uint32_t id = raw_id & 0xFFFFFFU;
        if (id == 0xFFFFFFU) continue;
        uint64_t name_key = p + 0x1428 + 0x18;
        c_id.push_back(id);
        c_name.push_back(sstr((uintptr_t)name_key));
        uintptr_t tp = (uintptr_t)u64(p + 0x2A38);
        c_type.push_back(valid_ptr(tp) ? sstr(tp + 0x20) : "");
        c_cap_col.push_back(u32(p + 0x1520));
        uint32_t cols = u32(p + 0x2690 + 0xC);
        uint32_t fl = u32(p + 0x2C80 + 0xC);
        c_colonies.push_back(cols < 100000 ? cols : 0);
        c_fleets.push_back(fl < 100000 ? fl : 0);
        c_empire.push_back(u32(p + 0x2F48));
        std::vector<double> stocks;
        read_country_stocks(p, stocks);
        for (int k = 0; k < n_res; k++) {
            int idx = res_col_idx[k];
            c_res[k].push_back(idx >= 0 && (size_t)idx < stocks.size() ? stocks[(size_t)idx]
                                                                         : 0.0);
        }
        // owned fleets -> fleet_owner
        uintptr_t fdata = (uintptr_t)u64(p + 0x2C80);
        uint32_t fn = u32(p + 0x2C80 + 0xC);
        if (valid_ptr(fdata) && fn > 0 && fn < 5000) {
            std::vector<uint8_t> raw((size_t)fn * 0x20);
            if (rd(fdata, raw.data(), raw.size())) {
                for (uint32_t j = 0; j < fn; j++) {
                    uint32_t fid = 0;
                    memcpy(&fid, raw.data() + j * 0x20 + 8, 4);
                    fid &= 0xFFFFFFU;
                    if (fid != 0xFFFFFFU) fleet_owner.emplace(fid, id);
                }
            }
        }
        // current research per area: country + 0x15E0
        uintptr_t tb = p + 0x15E0;
        for (int a = 0; a < 3; a++) {
            uintptr_t queue = (uintptr_t)u64(tb + 0x50 + (uintptr_t)a * 0x18);
            uint32_t cnt = u32(tb + 0x5C + (uintptr_t)a * 0x18);
            uintptr_t tech = 0;
            if (valid_ptr(queue) && cnt > 0) {
                tech = (uintptr_t)u64(queue + 0x18);
            }
            std::string key;
            uint32_t tier = 0;
            uint64_t cost = 0;
            uint8_t active = 0;
            if (valid_ptr(tech)) {
                key = sstr(tech + 0x20);
                if (key.rfind("tech_", 0) == 0) {
                    active = 1;
                    tier = u32(tech + 0x60);
                    cost = u64(tech + 0x68) / 50000ULL;
                } else {
                    key.clear();
                }
            }
            r_country.push_back(id);
            r_area.push_back((uint32_t)a);
            r_area_name.push_back(area_names[a]);
            r_active.push_back(active);
            r_tech.push_back(key);
            r_tier.push_back(tier);
            r_cost.push_back(cost);
        }
    }
    {
        Table t;
        t.kind = TK_COUNTRIES;
        t.rows = (uint32_t)c_id.size();
        col_u32(t, st, "id", c_id);
        col_str(t, st, "name_key", c_name);
        col_str(t, st, "type_key", c_type);
        col_u32(t, st, "capital_colony", c_cap_col);
        col_u32(t, st, "colonies", c_colonies);
        col_u32(t, st, "fleets", c_fleets);
        col_u32(t, st, "empire_size", c_empire);
        for (int i = 0; i < n_res; i++) col_f64(t, st, selected_res[i], c_res[i]);
        tables.push_back(std::move(t));
    }
    {
        Table t;
        t.kind = TK_RESEARCH;
        t.rows = (uint32_t)r_country.size();
        col_u32(t, st, "country_id", r_country);
        std::vector<uint8_t> area_u8;
        area_u8.reserve(r_area.size());
        for (auto x : r_area) area_u8.push_back((uint8_t)x);
        col_u8(t, st, "area", area_u8);
        col_str(t, st, "area_name", r_area_name);
        col_u8(t, st, "active", r_active);
        col_str(t, st, "tech_key", r_tech);
        col_u32(t, st, "tier", r_tier);
        col_u64(t, st, "cost", r_cost);
        tables.push_back(std::move(t));
    }

    // ---- systems + hyperlanes ----
    std::vector<Slot> sslots = scan_db(base, RVA_SYSTEM_DB, 131072);
    std::vector<uint32_t> sys_id, sys_owner;
    std::vector<std::string> sys_name, sys_star;
    std::vector<double> sys_x, sys_y;
    std::vector<uint32_t> lane_from, lane_to;
    std::vector<double> lane_len;
    for (const Slot& s : sslots) {
        uintptr_t p = s.ptr;
        uint32_t id = u32(p + 0x08) & 0xFFFFFFU;
        if (id == 0xFFFFFFU) continue;
        std::string name_key = sstr(p + 0x438 + 0x18);
        uintptr_t sp = (uintptr_t)u64(p + 0x430);
        std::string star = valid_ptr(sp) ? sstr(sp + 0x20) : "";
        uint32_t owner = INVALID_ID;
        for (uint32_t sb_id : read_ref_array(p + 0x570)) {
            uintptr_t sb = slot_obj(base, RVA_STARBASE_DB, sb_id);
            if (!sb) continue;
            uint32_t station = u32(sb + 0x98) & 0xFFFFFFU;
            uintptr_t ship = slot_obj(base, RVA_SHIP_DB, station);
            if (!ship) continue;
            uint32_t fleet = u32(ship + 0x9C0) & 0xFFFFFFU;
            auto it = fleet_owner.find(fleet);
            if (it != fleet_owner.end()) {
                owner = it->second;
                break;
            }
        }
        sys_id.push_back(id);
        sys_name.push_back(name_key);
        sys_star.push_back(star);
        sys_x.push_back(fixed_i64(p + 0x408 + 0x08));
        sys_y.push_back(fixed_i64(p + 0x408 + 0x10));
        sys_owner.push_back(owner);
        uintptr_t ldata = (uintptr_t)u64(p + 0x590);
        uint32_t ln = u32(p + 0x59C);
        if (valid_ptr(ldata) && ln > 0 && ln < 64) {
            std::vector<uint8_t> raw((size_t)ln * 0x20);
            if (rd(ldata, raw.data(), raw.size())) {
                for (uint32_t i = 0; i < ln; i++) {
                    uint32_t to = 0;
                    memcpy(&to, raw.data() + i * 0x20 + 0x08, 4);
                    to &= 0xFFFFFFU;
                    if (to == 0xFFFFFFU) continue;
                    int64_t lv = 0;
                    memcpy(&lv, raw.data() + i * 0x20 + 0x10, 8);
                    if (id < to) {
                        lane_from.push_back(id);
                        lane_to.push_back(to);
                        lane_len.push_back((double)lv / 100000.0);
                    }
                }
            }
        }
    }
    {
        Table t;
        t.kind = TK_SYSTEMS;
        t.rows = (uint32_t)sys_id.size();
        col_u32(t, st, "id", sys_id);
        col_str(t, st, "name_key", sys_name);
        col_str(t, st, "star_class", sys_star);
        col_f64(t, st, "x", sys_x);
        col_f64(t, st, "y", sys_y);
        col_u32(t, st, "owner", sys_owner);
        tables.push_back(std::move(t));
    }
    {
        Table t;
        t.kind = TK_HYPERLANES;
        t.rows = (uint32_t)lane_from.size();
        col_u32(t, st, "from_system", lane_from);
        col_u32(t, st, "to_system", lane_to);
        col_f64(t, st, "length", lane_len);
        tables.push_back(std::move(t));
    }

    // ---- planets / colonies ----
    std::vector<Slot> pslots = scan_db(base, RVA_PLANET_DB, 131072);
    std::vector<uint32_t> p_id, p_colony, p_owner, p_system, p_size, p_districts,
        p_popgroups, p_jobs;
    std::vector<int32_t> p_size_i;
    std::vector<std::string> p_name, p_class;
    std::vector<double> p_stab, p_crime, p_pops, p_employable, p_unemployed, p_civilian,
        p_free_housing, p_free_amenities;
    for (const Slot& s : pslots) {
        uintptr_t p = s.ptr;
        uint32_t pid = u32(p + 0x18) & 0xFFFFFFU;
        if (pid == 0xFFFFFFU) continue;
        uint32_t owner = u32(p + 0xD0) & 0xFFFFFFU;
        if (owner == 0xFFFFFFU) owner = INVALID_ID;
        uint32_t sid = u32(p + 0x50) & 0xFFFFFFU;
        if (sid == 0xFFFFFFU) sid = INVALID_ID;
        uintptr_t cp = (uintptr_t)u64(p + 0xE0);
        uint32_t cid = INVALID_ID;
        double free_h = 0, free_a = 0, stab = 0, crime = 0, pops = 0, emp = 0,
               unemp = 0, civ = 0;
        uint32_t dcount = 0, pgcount = 0, jcount = 0;
        if (valid_ptr(cp)) {
            uint32_t c_id = u32(cp + 0x10) & 0xFFFFFFU;
            if (c_id != 0xFFFFFFU) {
                cid = c_id;
                free_h = fixed_i64(cp + 0xF90);
                free_a = fixed_i64(cp + 0xF98);
                stab = fixed_i64(cp + 0xFB0);
                crime = fixed_i64(cp + 0xFB8);
                uint32_t sp = u32(cp + 0xFC0);
                uint32_t ep = u32(cp + 0xFC4);
                uint32_t up = u32(cp + 0xFC8);
                uint32_t cv = u32(cp + 0xFCC);
                if (sp < 10000000U) pops = sp / 100.0;
                if (ep < 10000000U) emp = ep / 100.0;
                if (up < 10000000U) unemp = up / 100.0;
                if (cv < 10000000U) civ = cv / 100.0;
                dcount = u32(cp + 0x94);
                pgcount = u32(cp + 0x2C);
                jcount = u32(cp + 0x44);
            }
        }
        uintptr_t clsp = (uintptr_t)u64(p + 0x148);
        p_id.push_back(pid);
        p_colony.push_back(cid);
        p_name.push_back(sstr(p + 0xF0 + 0x18));
        p_owner.push_back(owner);
        p_system.push_back(sid);
        p_class.push_back(valid_ptr(clsp) ? sstr(clsp + 0x28) : "");
        int32_t psz = i32(p + 0x150);
        p_size_i.push_back(psz);
        p_size.push_back(psz < 0 ? 0U : (uint32_t)psz);
        p_free_housing.push_back(free_h);
        p_free_amenities.push_back(free_a);
        p_stab.push_back(stab);
        p_crime.push_back(crime);
        p_pops.push_back(pops);
        p_employable.push_back(emp);
        p_unemployed.push_back(unemp);
        p_civilian.push_back(civ);
        p_districts.push_back(dcount);
        p_popgroups.push_back(pgcount);
        p_jobs.push_back(jcount);
    }
    (void)p_size;
    {
        Table t;
        t.kind = TK_PLANETS;
        t.rows = (uint32_t)p_id.size();
        col_u32(t, st, "planet_id", p_id);
        col_u32(t, st, "colony_id", p_colony);
        col_str(t, st, "name_key", p_name);
        col_u32(t, st, "owner", p_owner);
        col_u32(t, st, "system_id", p_system);
        col_str(t, st, "planet_class", p_class);
        col_i32(t, st, "planet_size", p_size_i);
        col_f64(t, st, "free_housing", p_free_housing);
        col_f64(t, st, "free_amenities", p_free_amenities);
        col_f64(t, st, "stability", p_stab);
        col_f64(t, st, "crime", p_crime);
        col_f64(t, st, "pops", p_pops);
        col_f64(t, st, "employable_pops", p_employable);
        col_f64(t, st, "unemployed", p_unemployed);
        col_f64(t, st, "civilian", p_civilian);
        col_u32(t, st, "districts", p_districts);
        col_u32(t, st, "pop_group_count", p_popgroups);
        col_u32(t, st, "job_count", p_jobs);
        tables.push_back(std::move(t));
    }

    // ---- fleets ----
    std::vector<Slot> fslots = scan_db(base, RVA_FLEET_DB, 8192);
    std::vector<uint32_t> f_id, f_owner, f_shipcount;
    std::vector<std::string> f_name, f_class_key;
    std::vector<uint8_t> f_class;
    std::vector<double> f_power;
    for (const Slot& s : fslots) {
        uintptr_t p = s.ptr;
        uint32_t id = u32(p + 0x30) & 0xFFFFFFU;
        if (id == 0xFFFFFFU) continue;
        uint32_t owner = INVALID_ID;
        auto it = fleet_owner.find(id);
        if (it != fleet_owner.end()) owner = it->second;
        uint8_t cls = u8(p + 0x1278);
        f_id.push_back(id);
        f_name.push_back(sstr(p + 0x3F0 + 0x18));
        f_owner.push_back(owner);
        f_class.push_back(cls);
        f_class_key.push_back(ship_class_key(cls));
        f_power.push_back((double)i64(p + 0x308) / 100000.0);
        uint32_t sc = u32(p + 0x32C);
        f_shipcount.push_back(sc < 100000 ? sc : 0);
    }
    {
        Table t;
        t.kind = TK_FLEETS;
        t.rows = (uint32_t)f_id.size();
        col_u32(t, st, "fleet_id", f_id);
        col_str(t, st, "name_key", f_name);
        col_u32(t, st, "owner", f_owner);
        col_u8(t, st, "ship_class", f_class);
        col_str(t, st, "ship_class_key", f_class_key);
        col_f64(t, st, "military_power", f_power);
        col_u32(t, st, "ship_count", f_shipcount);
        tables.push_back(std::move(t));
    }

    put_u32(payload, SCHEMA_VERSION);
    put_u64(payload, world_version(m));
    put_u64(payload, static_version);
    put_u32(payload, m.game_day);
    put_u16(payload, m.year);
    put_u8(payload, m.month);
    put_u8(payload, m.day);
    put_u32(payload, m.raw_date);
    put_u32(payload, m.speed);
    put_u8(payload, m.paused);
    put_u8(payload, m.popup);
    put_u8(payload, m.in_game ? 1 : 0);
    put_u8(payload, 0);
    put_u32(payload, m.player_country_id);
    serialize_tables(payload, st, tables);
    return payload;
}

}  // namespace le
