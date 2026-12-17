#include "engine/memory.hpp"

#include <algorithm>
#include <cstring>

#include "le_bridge_api.h"

namespace le {

bool valid_ptr(uintptr_t p) { return p > 0x10000UL && p < 0x800000000000UL; }

bool rd(uintptr_t a, void* dst, size_t n) {
    if (!n) return true;
    return le_bridge_mem_read(dst, a, n) == 1;
}

uint8_t u8(uintptr_t a) { uint8_t v = 0; rd(a, &v, 1); return v; }
uint16_t u16(uintptr_t a) { uint16_t v = 0; rd(a, &v, 2); return v; }
uint32_t u32(uintptr_t a) { uint32_t v = 0; rd(a, &v, 4); return v; }
int32_t i32(uintptr_t a) { int32_t v = 0; rd(a, &v, 4); return v; }
uint64_t u64(uintptr_t a) { uint64_t v = 0; rd(a, &v, 8); return v; }
int64_t i64(uintptr_t a) { int64_t v = 0; rd(a, &v, 8); return v; }

std::string sstr(uintptr_t addr) {
    // libstdc++ std::string: data @0, size @8, SSO buffer @0x10
    uint8_t head[32];
    if (!rd(addr, head, 32)) return "";
    uint64_t data = 0, n = 0;
    memcpy(&data, head, 8);
    memcpy(&n, head + 8, 8);
    if (n == 0 || n > 4096) return "";
    std::string out;
    out.resize((size_t)n);
    if (data == addr + 0x10) {
        memcpy(&out[0], head + 16, std::min<uint64_t>(n, 16));
        if (n > 16 && !rd(addr + 16, &out[0], (size_t)n)) return "";
    } else {
        if (!valid_ptr((uintptr_t)data) || !rd((uintptr_t)data, &out[0], (size_t)n)) return "";
    }
    while (!out.empty() && out.back() == '\0') out.pop_back();
    return out;
}

std::string pcstr(uintptr_t addr) {
    uint8_t head[48];
    if (!rd(addr, head, sizeof head)) return "";
    uint64_t data = 0, n = 0;
    memcpy(&data, head + 0x10, 8);
    memcpy(&n, head + 0x18, 8);
    if (n == 0 || n > 4096) return "";
    std::string out;
    out.resize((size_t)n);
    if (data == addr + 0x20) {
        memcpy(&out[0], head + 0x20, std::min<uint64_t>(n, 16));
        if (n > 16 && !rd(addr + 0x20, &out[0], (size_t)n)) return "";
    } else {
        if (!valid_ptr((uintptr_t)data) || !rd((uintptr_t)data, &out[0], (size_t)n)) return "";
    }
    while (!out.empty() && out.back() == '\0') out.pop_back();
    return out;
}

double fixed_i64(uintptr_t a) {
    int64_t v = i64(a);
    if (v > 1000000000000000LL || v < -1000000000000000LL) return 0.0;
    return (double)v / 100000.0;
}

std::vector<uint32_t> read_ref_array(uintptr_t addr) {
    std::vector<uint32_t> out;
    const uint32_t data_offs[2] = {0x00, 0x08};
    const uint32_t count_offs[2] = {0x0C, 0x14};
    for (int k = 0; k < 2; k++) {
        uintptr_t data = (uintptr_t)u64(addr + data_offs[k]);
        uint32_t n = u32(addr + count_offs[k]);
        if (!valid_ptr(data) || n >= 4096) continue;
        if (n == 0 && k == 0) return out;
        std::vector<uint8_t> raw((size_t)n * 4);
        if (!rd(data, raw.data(), raw.size())) continue;
        for (uint32_t i = 0; i < n; i++) {
            uint32_t v = 0;
            memcpy(&v, raw.data() + i * 4, 4);
            v &= 0xFFFFFFU;
            if (v != 0xFFFFFFU) out.push_back(v);
        }
        return out;
    }
    return out;
}

std::vector<Slot> scan_db(uintptr_t base, uint32_t rva, uint32_t max_cap) {
    std::vector<Slot> out;
    uintptr_t db = u64(base + rva);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = u64(db + 0x18);
    uint32_t cap = u32(db + 0x20);
    if (!valid_ptr(arr) || cap == 0 || cap > max_cap) return out;
    const uint32_t batch = 256;
    std::vector<uint8_t> raw;
    for (uint32_t off = 0; off < cap; off += batch) {
        uint32_t n = std::min<uint32_t>(batch, cap - off);
        raw.resize((size_t)n * 16);
        if (!rd(arr + (uintptr_t)off * 16, raw.data(), raw.size())) break;
        for (uint32_t j = 0; j < n; j++) {
            uint64_t p = 0;
            memcpy(&p, raw.data() + j * 16 + 8, 8);
            if (valid_ptr((uintptr_t)p)) out.push_back({(int)(off + j), (uintptr_t)p});
        }
    }
    return out;
}

uintptr_t slot_obj(uintptr_t base, uint32_t rva, uint32_t raw_id) {
    uintptr_t db = u64(base + rva);
    if (!valid_ptr(db)) return 0;
    uintptr_t arr = u64(db + 0x18);
    uint32_t cap = u32(db + 0x20);
    uint32_t idx = raw_id & 0xFFFFFFU;
    if (!valid_ptr(arr) || cap == 0 || cap > 65536 || idx >= cap) return 0;
    uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)idx * 16 + 8);
    return valid_ptr(p) ? p : 0;
}

uintptr_t find_country(uintptr_t base, uint32_t want, uint32_t* out_raw) {
    uint32_t w = want & 0xFFFFFFU;
    std::vector<Slot> cs = scan_db(base, RVA_COUNTRY_DB, 2048);
    for (const Slot& s : cs) {
        uint32_t raw = u32(s.ptr + 0x20);
        if (raw == 0xFFFFFFFFU) continue;
        if ((raw & 0xFFFFFFU) == w || raw == want) {
            if (out_raw) *out_raw = raw;
            return s.ptr;
        }
    }
    return 0;
}

bool read_country_stocks(uintptr_t cptr, std::vector<double>& out) {
    out.clear();
    uintptr_t mod = (uintptr_t)u64(cptr + 0x2A50);
    if (!valid_ptr(mod)) return false;
    uintptr_t wrap = (uintptr_t)u64(mod + 0x28);
    if (!valid_ptr(wrap)) return false;
    uintptr_t data = (uintptr_t)u64(wrap);
    uint32_t sz = u32(wrap + 0xC);
    if (!valid_ptr(data) || sz == 0 || sz > 64) return false;
    std::vector<int64_t> raw(sz);
    if (!rd(data, raw.data(), (size_t)sz * 8)) return false;
    out.resize(sz);
    for (uint32_t k = 0; k < sz; k++) out[k] = (double)raw[k] / 100000.0;
    return true;
}

std::vector<std::string> resource_names(uintptr_t base) {
    std::vector<std::string> out;
    uintptr_t rdb = u64(base + RVA_RES_DB);
    if (!valid_ptr(rdb)) return out;
    uintptr_t arr = u64(rdb + 0x08);
    uint32_t n = u32(rdb + 0x14);
    if (!valid_ptr(arr) || n == 0 || n > 256) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        out.push_back(valid_ptr(p) ? sstr(p + 0x30) : "");
    }
    return out;
}

std::vector<TechRow> read_techs(uintptr_t base) {
    std::vector<TechRow> out;
    uintptr_t db = u64(base + RVA_TECH_DB);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = u64(db + 0x50);
    uint32_t n = u32(db + 0x5C);
    if (!valid_ptr(arr) || n == 0 || n > 10000) return out;
    out.reserve(n);
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        TechRow r;
        r.key = sstr(p + 0x20);
        r.tier = u32(p + 0x60);
        r.cost = u64(p + 0x68) / 50000ULL;
        r.ptr = p;
        if (!r.key.empty()) out.push_back(std::move(r));
    }
    return out;
}

const char* ship_class_key(uint8_t cls) {
    static const char* keys[] = {
        "shipclass_military", "shipclass_constructor", "shipclass_colonizer",
        "shipclass_science_ship", "shipclass_transport", "shipclass_mining_station",
        "shipclass_research_station", "shipclass_military_station",
        "shipclass_habitat_station", "shipclass_observation_station",
        "shipclass_starbase", "shipclass_military_special", "shipclass_gravity_snare",
        "shipclass_entropy_conduit",
    };
    if (cls < sizeof(keys) / sizeof(keys[0])) return keys[cls];
    return "shipclass_unknown";
}

}  // namespace le
