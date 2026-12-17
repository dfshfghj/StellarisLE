#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "engine/actions.hpp"
#include "engine/protocol.hpp"
#include "engine/wire.hpp"

using namespace le;

int main() {
    // primitives
    {
        std::vector<uint8_t> b;
        put_u8(b, 0xAB);
        put_u16(b, 0x1234);
        put_u32(b, 0xDEADBEEF);
        put_u64(b, 0x0123456789ABCDEFULL);
        put_f32(b, 1.5f);
        put_f64(b, -3.25);
        put_str(b, "hello");
        BinReader r(b.data(), b.size());
        uint8_t v8 = 0;
        uint16_t v16 = 0;
        uint32_t v32 = 0;
        uint64_t v64 = 0;
        float f32 = 0;
        double f64 = 0;
        std::string s;
        assert(r.read_u8(v8) && v8 == 0xAB);
        assert(r.read_u16(v16) && v16 == 0x1234);
        assert(r.read_u32(v32) && v32 == 0xDEADBEEF);
        assert(r.read_u64(v64) && v64 == 0x0123456789ABCDEFULL);
        assert(r.read_f32(f32) && f32 == 1.5f);
        assert(r.read_f64(f64) && f64 == -3.25);
        assert(r.read_str(s) && s == "hello");
        assert(!r.read_u8(v8));
    }

    // tables
    {
        StrTable st;
        Table t;
        t.kind = TK_COUNTRIES;
        t.rows = 2;
        col_u32(t, st, "id", {7u, 9u});
        col_str(t, st, "name_key", {"a", "bb"});
        std::vector<Table> tables;
        tables.push_back(std::move(t));
        std::vector<uint8_t> out;
        serialize_tables(out, st, tables);
        BinReader r(out.data(), out.size());
        uint32_t nstr = 0, ntables = 0;
        assert(r.read_u32(nstr) && nstr == 4);
        std::vector<std::string> strs;
        for (uint32_t i = 0; i < nstr; i++) {
            std::string s;
            assert(r.read_str(s));
            strs.push_back(s);
        }
        assert(r.read_u32(ntables) && ntables == 1);
        uint32_t kind = 0, rows = 0, ncols = 0;
        assert(r.read_u32(kind) && kind == TK_COUNTRIES);
        assert(r.read_u32(rows) && rows == 2);
        assert(r.read_u32(ncols) && ncols == 2);
        for (uint32_t c = 0; c < ncols; c++) {
            uint32_t name_id = 0, elem = 0, blen = 0;
            uint8_t type = 0, p1 = 0;
            uint16_t p2 = 0;
            assert(r.read_u32(name_id) && r.read_u8(type) && r.read_u8(p1) &&
                   r.read_u16(p2) && r.read_u32(elem) && r.read_u32(blen));
            assert(r.pos + blen <= r.n);
            r.pos += blen;
        }
        assert(r.pos == r.n);
    }

    // rich ActionResult roundtrip
    {
        ActionResult a;
        a.action_id = 27;
        a.request_id = 42;
        a.code = 0;
        a.error = ERR_OK;
        a.status = STATUS_QUEUED;
        a.status_explicit = true;
        a.state_version_before = ((uint64_t)9000 << 32) | 1;
        a.state_version_after = ((uint64_t)9000 << 32) | 2;
        a.message = "district queued";
        TaskRef tr;
        tr.kind = TASK_DISTRICT;
        tr.owner_id = 12;
        tr.target_id = 34;
        tr.slot = 2;
        tr.progress = 0.25f;
        tr.remaining_days = 90;
        tr.key = "district_generator";
        a.task_refs.push_back(tr);
        a.resource_changes.push_back({5, 1, -100.0, 0.0});
        a.entity_changes.push_back({ENTITY_PLANET, 34, ENTITY_UPDATED});
        a.dirty.push_back({DIRTY_PLANETS, 34});
        a.dirty.push_back({DIRTY_TASKS, 12});

        std::vector<uint8_t> out = encode_action_result(a);
        BinReader r(out.data(), out.size());
        ActionResult b;
        assert(decode_action_result(r, b));
        assert(r.pos == r.n);
        assert(b.action_id == 27 && b.request_id == 42);
        assert(b.error == ERR_OK && b.status == STATUS_QUEUED);
        assert(b.state_version_before == a.state_version_before);
        assert(b.state_version_after == a.state_version_after);
        assert(b.message == "district queued");
        assert(b.task_refs.size() == 1);
        assert(b.task_refs[0].kind == TASK_DISTRICT);
        assert(b.task_refs[0].owner_id == 12);
        assert(b.task_refs[0].target_id == 34);
        assert(b.task_refs[0].slot == 2);
        assert(b.task_refs[0].progress == 0.25f);
        assert(b.task_refs[0].remaining_days == 90);
        assert(b.task_refs[0].key == "district_generator");
        assert(b.resource_changes.size() == 1);
        assert(b.resource_changes[0].resource_id == 1);
        assert(std::fabs(b.resource_changes[0].stock_delta + 100.0) < 1e-9);
        assert(b.entity_changes.size() == 1);
        assert(b.entity_changes[0].kind == ENTITY_PLANET);
        assert(b.entity_changes[0].change == ENTITY_UPDATED);
        assert(b.dirty.size() == 2);
        assert(b.dirty[0].scope == DIRTY_PLANETS && b.dirty[0].id == 34);
    }

    // legacy constructor mapping
    {
        ActionResult ok(0, "ok");
        assert(ok.ok() && ok.status == STATUS_APPLIED && !ok.status_explicit);
        ActionResult bad(3, "rejected");
        assert(!bad.ok() && bad.status == STATUS_REJECTED && bad.error == ERR_ENGINE_REJECTED);
        assert(std::string(action_status_name(STATUS_QUEUED)) == "QUEUED");
        assert(std::string(error_code_name(ERR_ENGINE_REJECTED)) == "ENGINE_REJECTED");
    }

    printf("test_result_wire: all checks passed\n");
    return 0;
}
