#include "engine/state.hpp"

#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "engine/memory.hpp"
#include "le_bridge_api.h"

namespace le {

std::atomic<uint64_t> g_state_rev{0};

void eng_log(const char* fmt, ...) {
    const char* path = getenv("LE_ENGINE_LOG");
    if (!path || !*path) path = getenv("LE_OBS_LOG");
    if (!path || !*path) return;
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd < 0) return;
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    if (n > 0) {
        ssize_t w = write(fd, buf, (size_t)n);
        (void)w;
    }
    close(fd);
}

MetaState read_meta(uintptr_t base) {
    MetaState m;
    uintptr_t idler = le_bridge_idler();
    uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
    if (!valid_ptr(gs) || !valid_ptr(idler)) return m;
    m.raw_date = u32(gs + 0xC0);
    if (m.raw_date == 0) return m;
    m.in_game = true;
    const uint32_t epoch = 43800000U;
    if (m.raw_date >= epoch) {
        uint32_t days = (m.raw_date - epoch) / 24U;
        uint32_t rem = days % 360U;
        m.game_day = days;
        m.year = (uint16_t)(days / 360U);
        m.month = (uint8_t)(rem / 30U + 1U);
        m.day = (uint8_t)(rem % 30U + 1U);
    }
    m.speed = u32(idler + 0x590);
    m.paused = u8(idler + 0x594);
    m.popup = u8(idler + 0x5C8);
    uintptr_t c = le_bridge_player_country();
    if (valid_ptr(c)) {
        m.player_country_id = u32(c + 0x20) & 0xFFFFFFU;
    }
    return m;
}

uint64_t world_version(const MetaState& m) {
    uint64_t rev = g_state_rev.load();
    return ((uint64_t)m.game_day << 32) | (rev & 0xFFFFFFFFULL);
}

uint64_t current_state_version(uintptr_t base) {
    return world_version(read_meta(base));
}

std::vector<ResourceAmount> read_country_resources(uintptr_t base, uint32_t country_id) {
    std::vector<ResourceAmount> out;
    uintptr_t cp = find_country(base, country_id, nullptr);
    if (!cp) return out;
    std::vector<double> vals;
    if (!read_country_stocks(cp, vals)) return out;
    out.reserve(vals.size());
    for (size_t i = 0; i < vals.size(); i++) {
        out.push_back({(uint32_t)i, vals[i]});
    }
    return out;
}

}  // namespace le
