// Safe game-memory access helpers and engine object/database readers.
#ifndef LE_ENGINE_MEMORY_HPP
#define LE_ENGINE_MEMORY_HPP

#include <cstdint>
#include <cstddef>
#include <string>
#include <vector>

namespace le {

// Linux 4.5.2 engine addresses (relative to the game executable base).
constexpr uint32_t RVA_GS = 0x5733568;
constexpr uint32_t RVA_RES_DB = 0x57542A0;
constexpr uint32_t RVA_TECH_DB = 0x572ED20;
constexpr uint32_t RVA_COUNTRY_DB = 0x5732588;
constexpr uint32_t RVA_PLANET_DB = 0x5733A08;
constexpr uint32_t RVA_FLEET_DB = 0x572D078;
constexpr uint32_t RVA_SYSTEM_DB = 0x572C2A0;
constexpr uint32_t RVA_STARBASE_DB = 0x5733A18;
constexpr uint32_t RVA_SHIP_DB = 0x5732980;
constexpr uint32_t RVA_SPECIES_DB = 0x5732598;
constexpr uint32_t RVA_LEADER_DB = 0x5732978;
constexpr uint32_t RVA_ARMY_DB = 0x5733A68;
constexpr uint32_t RVA_SHIPDESIGN_DB = 0x5733AD0;
constexpr uint32_t RVA_FLEET_TEMPLATE_DB = 0x5733A58;
constexpr uint32_t RVA_MEGASTRUCTURE_DB = 0x5733AE0;
constexpr uint32_t RVA_BYPASS_DB = 0x5733AE8;
constexpr uint32_t RVA_SITE_DB = 0x5733910;
constexpr uint32_t RVA_FN_GETPLAYER = 0x3005FC0;

bool valid_ptr(uintptr_t p);
bool rd(uintptr_t a, void* dst, size_t n);
uint8_t u8(uintptr_t a);
uint16_t u16(uintptr_t a);
uint32_t u32(uintptr_t a);
int32_t i32(uintptr_t a);
uint64_t u64(uintptr_t a);
int64_t i64(uintptr_t a);
std::string sstr(uintptr_t addr);
// Paradox CString object: data ptr at +0x10, size at +0x18, inline buffer at +0x20.
// (Distinct from libstdc++ std::string used by sstr.)
std::string pcstr(uintptr_t addr);
double fixed_i64(uintptr_t a);
std::vector<uint32_t> read_ref_array(uintptr_t addr);

struct Slot {
    int index;
    uintptr_t ptr;
};
std::vector<Slot> scan_db(uintptr_t base, uint32_t rva, uint32_t max_cap = 65536);
uintptr_t slot_obj(uintptr_t base, uint32_t rva, uint32_t raw_id);

uintptr_t find_country(uintptr_t base, uint32_t want, uint32_t* out_raw);
bool read_country_stocks(uintptr_t cptr, std::vector<double>& out);

std::vector<std::string> resource_names(uintptr_t base);

struct TechRow {
    std::string key;
    uint32_t tier;
    uint64_t cost;
    uintptr_t ptr;
};
std::vector<TechRow> read_techs(uintptr_t base);
const char* ship_class_key(uint8_t cls);

}  // namespace le

#endif
