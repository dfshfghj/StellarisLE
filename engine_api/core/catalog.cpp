#include "engine/snapshot.hpp"

#include <string>
#include <vector>

#include "engine/memory.hpp"
#include "engine/protocol.hpp"
#include "engine/state.hpp"
#include "engine/wire.hpp"

namespace le {

std::vector<uint8_t> make_catalog_payload(uintptr_t base) {
    std::vector<uint8_t> payload;
    StrTable st;
    std::vector<Table> tables;
    std::vector<std::string> rnames = resource_names(base);
    std::vector<uint32_t> ridx;
    for (uint32_t i = 0; i < rnames.size(); i++) ridx.push_back(i);
    {
        Table t;
        t.kind = TK_RESOURCES;
        t.rows = (uint32_t)rnames.size();
        col_u32(t, st, "index", ridx);
        col_str(t, st, "key", rnames);
        tables.push_back(std::move(t));
    }
    std::vector<TechRow> techs = read_techs(base);
    {
        Table t;
        t.kind = TK_TECHNOLOGIES;
        t.rows = (uint32_t)techs.size();
        std::vector<std::string> keys;
        std::vector<uint32_t> tiers;
        std::vector<uint64_t> costs;
        for (const auto& r : techs) {
            keys.push_back(r.key);
            tiers.push_back(r.tier);
            costs.push_back(r.cost);
        }
        col_str(t, st, "key", keys);
        col_u32(t, st, "tier", tiers);
        col_u64(t, st, "cost", costs);
        tables.push_back(std::move(t));
    }
    const uint64_t static_version = 1;
    put_u32(payload, SCHEMA_VERSION);
    put_u64(payload, static_version);
    serialize_tables(payload, st, tables);
    return payload;
}

std::vector<uint8_t> make_hello_payload(uintptr_t base) {
    std::vector<uint8_t> payload;
    MetaState m = read_meta(base);
    put_u32(payload, API_VERSION);
    put_u32(payload, PROTO_VERSION);
    put_u32(payload, SCHEMA_VERSION);
    put_u64(payload, 1);
    uint32_t caps = 1 | 2 | 4;  // snapshot | catalog | action_results
    put_u32(payload, caps);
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
    put_str(payload, "engine-api-v2");
    return payload;
}

}  // namespace le
