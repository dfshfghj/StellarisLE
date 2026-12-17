// Engine execution state: meta clock, world version and country resources.
#ifndef LE_ENGINE_STATE_HPP
#define LE_ENGINE_STATE_HPP

#include <atomic>
#include <cstdint>
#include <string>
#include <vector>

namespace le {

extern std::atomic<uint64_t> g_state_rev;

void eng_log(const char* fmt, ...);

struct MetaState {
    bool in_game = false;
    uint32_t game_day = 0;
    uint16_t year = 0;
    uint8_t month = 0, day = 0;
    uint32_t raw_date = 0;
    uint32_t speed = 0;
    uint8_t paused = 1, popup = 0;
    uint32_t player_country_id = 0xFFFFFFFFU;
};

MetaState read_meta(uintptr_t base);
uint64_t world_version(const MetaState& m);
uint64_t current_state_version(uintptr_t base);

struct ResourceAmount {
    uint32_t index = 0;  // catalog resource_id
    double value = 0.0;
};

// All resource stock values (catalog index -> stockpile) for a country.
std::vector<ResourceAmount> read_country_resources(uintptr_t base, uint32_t country_id);

}  // namespace le

#endif
