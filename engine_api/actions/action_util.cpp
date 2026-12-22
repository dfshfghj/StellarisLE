#include "actions/action_util.hpp"

#include <algorithm>
#include <cstring>

#include "engine/state.hpp"
#include "engine/wire.hpp"
#include "engine_cmds_gen.hpp"
#include "le_bridge_api.h"

namespace le {

Cmd::Cmd(const char* name) {
    spec = lecmd::find(name);
    draft.name = name ? name : "";
    draft.spec = spec;
}
Cmd::~Cmd() {
    if (materialized_ && !posted_ && token_ && ctx_) ctx_->discard(token_, draft);
}
bool Cmd::ok() const { return spec != nullptr && spec->factory != 0; }
const lecmd::Field* Cmd::f(const char* name) const { return lecmd::field(spec, name); }
bool Cmd::set_num(const char* name, int64_t val) {
    const lecmd::Field* fld = f(name);
    if (!fld || fld->size == 0) return false;
    uint8_t buf[8] = {0};
    uint64_t u = (uint64_t)val;
    for (int i = 0; i < fld->size && i < 8; i++) buf[i] = (uint8_t)((u >> (8 * i)) & 0xff);
    DraftWrite w;
    w.off = fld->off;
    w.bytes.assign(buf, buf + fld->size);
    apply_live_write(w.off, w.bytes.data(), (uint32_t)w.bytes.size());
    draft.writes.push_back(std::move(w));
    return true;
}
bool Cmd::set_str(const char* name, const std::string& val) {
    const lecmd::Field* fld = f(name);
    if (!fld) return false;
    DraftStringWrite w;
    w.off = fld->off;
    w.value = val;
    apply_live_str(w.off, w.value);
    draft.str_writes.push_back(std::move(w));
    return true;
}
bool Cmd::set_bytes(const char* name, const void* data, uint32_t len) {
    const lecmd::Field* fld = f(name);
    if (!fld) return false;
    if (len && !data) return false;
    DraftWrite w;
    w.off = fld->off;
    if (len) {
        const uint8_t* p = (const uint8_t*)data;
        w.bytes.assign(p, p + len);
    }
    if (materialized_ && token_ && ctx_) {
        uintptr_t p = ctx_->raw_ptr(token_);
        if (!p || (len && le_bridge_mem_write(p + w.off, data, len) != 1)) return false;
    }
    draft.writes.push_back(std::move(w));
    return true;
}
bool Cmd::raw_write(uint32_t off, const void* data, uint32_t len) {
    if (len && !data) return false;
    DraftWrite w;
    w.off = off;
    if (len) {
        const uint8_t* p = (const uint8_t*)data;
        w.bytes.assign(p, p + len);
    }
    if (materialized_ && token_ && ctx_) {
        uintptr_t p = ctx_->raw_ptr(token_);
        if (!p || (len && le_bridge_mem_write(p + w.off, data, len) != 1)) return false;
    }
    draft.writes.push_back(std::move(w));
    return true;
}
void Cmd::apply_live_write(uint32_t off, const void* data, uint32_t len) {
    if (!materialized_ || !token_ || !ctx_ || !len) return;
    uintptr_t p = ctx_->raw_ptr(token_);
    if (p) le_bridge_mem_write(p + off, data, len);
}
void Cmd::apply_live_str(uint32_t off, const std::string& val) {
    if (!materialized_ || !token_ || !ctx_) return;
    uintptr_t p = ctx_->raw_ptr(token_);
    if (p) le_bridge_invoke(0x1992770UL, p + off, (uintptr_t)val.c_str(), 0, 0, nullptr);
}
bool Cmd::ensure_materialized(std::string* err) {
    if (materialized_ && token_) return true;
    ActionExecutionContext* ctx = current_action_context();
    if (!ctx) {
        static thread_local std::unique_ptr<ActionExecutionContext> fallback;
        if (!fallback) fallback = make_sync_action_context();
        ctx = fallback.get();
    }
    ctx_ = ctx;
    uintptr_t tok = 0;
    std::string local_err;
    if (!ctx_->materialize(draft, &tok, local_err) || !tok) {
        last_error_ = local_err.empty() ? "command materialization failed" : local_err;
        if (err) *err = last_error_;
        return false;
    }
    token_ = tok;
    materialized_ = true;
    return true;
}
bool Cmd::valid(std::string& reason) {
    if (!spec || !spec->isvalid) {
        reason = "no IsValid";
        return false;
    }
    if (!ensure_materialized(&reason)) return false;
    if (!ctx_->validate(token_, spec->isvalid, reason)) {
        if (reason.empty()) reason = "engine IsValid rejected";
        return false;
    }
    return true;
}
bool Cmd::post() {
    if (!ok() || posted_) return false;
    std::string err;
    if (!ensure_materialized(&err)) return false;
    if (!ctx_->post(token_, draft, err)) {
        last_error_ = err;
        return false;
    }
    posted_ = true;
    token_ = 0;
    return true;
}
uintptr_t Cmd::raw_ptr() {
    if (!ensure_materialized(&last_error_)) return 0;
    return ctx_->raw_ptr(token_);
}

bool param_u32_array(const std::vector<Param>& ps, size_t i, std::vector<uint32_t>& out) {
    if (i >= ps.size() || ps[i].type != 3) return false;
    out.clear();
    for (size_t k = 0; k + 4 <= ps[i].data.size(); k += 4) {
        uint32_t v = 0;
        memcpy(&v, ps[i].data.data() + k, 4);
        out.push_back(v);
    }
    return true;
}

const RefInfo* ref_info(const char* kind) {
    static const RefInfo refs[] = {
        {"country", 0x5732588, 0x20}, {"planet", 0x5733A08, 0x18},
        {"colony", 0x5732590, 0x10}, {"fleet", 0x572D078, 0x30},
        {"leader", 0x5732978, 0x20}, {"system", 0x572C2A0, 0x08},
        {"species", 0x5732598, 0x10}, {"army", 0x5733A68, 0x10},
        {"shipdesign", 0x5733AD0, 0x10}, {"starbase", 0x5733A18, 0x08},
        {"fleet_template", 0x5733A58, 0x08}, {"megastructure", 0x5733AE0, 0x08},
        {"bypass", 0x5733AE8, 0x08}, {"site", 0x5733910, 0x08},
        {"astral_rift", 0x5733918, 0x08},
        {"ship", 0x5732980, 0x18}, {"popgroup", 0x5733A78, 0x10},
        {"sector", 0x5733AF8, 0x08}, {"spy_network", 0x5733B28, 0x08},
        {"espionage_operation", 0x57339F8, 0x08}, {"resolution", 0x5733B00, 0x08},
        {"exhibit", 0x5733B38, 0x10}, {"council_position", 0x57339D8, 0x08},
        {"war", 0x5733A88, 0x20}, {"patron_relation", 0x5733B50, 0x10},
        {"faction", 0x5733AD8, 0x08}, {"waystation_network", 0x5733B58, 0x08},
    };
    for (const auto& r : refs) {
        if (strcmp(r.kind, kind) == 0) return &r;
    }
    return nullptr;
}

bool ref_lookup(uintptr_t base, const char* kind, uint32_t obj_id, uintptr_t* out_ptr,
                uint32_t* out_raw) {
    const RefInfo* ri = ref_info(kind);
    uint32_t idx = obj_id & 0xFFFFFFU;
    if (!ri) {
        if (out_ptr) *out_ptr = 0;
        if (out_raw) *out_raw = idx;
        return false;
    }
    uintptr_t found = 0;
    uint32_t found_raw = idx;
    auto check = [&](uintptr_t p) -> bool {
        if (!valid_ptr(p)) return false;
        uint32_t raw = u32(p + ri->id_off);
        if ((raw & 0xFFFFFFU) == idx) {
            found = p;
            found_raw = raw;
            return true;
        }
        return false;
    };
    uintptr_t db = u64(base + ri->db_rva);
    if (valid_ptr(db)) {
        uintptr_t arr = u64(db + 0x18);
        uint32_t cap = u32(db + 0x20);
        if (valid_ptr(arr) && cap > 0 && cap <= 65536) {
            if (idx < cap) {
                uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)idx * 16 + 8);
                if (check(p)) {
                    if (out_ptr) *out_ptr = found;
                    if (out_raw) *out_raw = found_raw;
                    return true;
                }
            }
            auto slots = scan_db(base, ri->db_rva, 65536);
            for (const auto& s : slots) {
                if (check(s.ptr)) break;
            }
        }
    }
    if (out_ptr) *out_ptr = found;
    if (out_raw) *out_raw = found_raw;
    return found != 0;
}

uint32_t ref_value(uintptr_t base, const char* kind, uint32_t obj_id) {
    uint32_t raw = obj_id & 0xFFFFFFU;
    ref_lookup(base, kind, obj_id, nullptr, &raw);
    return raw;
}

uintptr_t planet_ptr(uintptr_t base, uint32_t planet_id) {
    return slot_obj(base, RVA_PLANET_DB, planet_id);
}

uintptr_t colony_obj(uintptr_t base, uint32_t colony_id) {
    if ((colony_id & 0xFFFFFFU) == 0xFFFFFFU) return 0;
    return slot_obj(base, 0x5732590, colony_id);
}

bool planet_queue(uintptr_t p, uint32_t* out_q) {
    uint32_t q = u32(p + 0xE4);
    if (q == 0xFFFFFFFFU) return false;
    if (out_q) *out_q = q;
    return true;
}

uintptr_t db_by_key(uintptr_t base, uint32_t db_rva, const std::string& key) {
    uintptr_t db = u64(base + db_rva);
    if (!valid_ptr(db)) return 0;
    uintptr_t arr = u64(db + 0x50);
    uint32_t n = u32(db + 0x5C);
    if (!valid_ptr(arr) || n == 0 || n > 20000) return 0;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (valid_ptr(p) && sstr(p + 0x20) == key) return p;
    }
    return 0;
}

std::vector<ZoneRef> colony_zones(uintptr_t base, uintptr_t cobj) {
    std::vector<ZoneRef> out;
    auto slots = scan_db(base, 0x5733B18, 65536);
    for (const auto& s : slots) {
        uintptr_t z = s.ptr;
        uintptr_t d = (uintptr_t)u64(z + 0x18);
        if (!valid_ptr(d) || u64(d + 0x18) != (uint64_t)cobj) continue;
        out.push_back({u32(z + 8), z});
    }
    return out;
}

bool queue_buildable(uintptr_t base, uint32_t country_id, uintptr_t buildable, uint32_t queue_id,
                     bool post, std::string& reason) {
    uint32_t raw_id = 0;
    if (!find_country(base, country_id, &raw_id)) {
        reason = "country not found";
        return false;
    }
    Cmd cmd("add_buildable_to_queue_command");
    if (!cmd.ok()) {
        reason = "add_buildable_to_queue_command unavailable";
        return false;
    }
    uint64_t bptr = (uint64_t)buildable;
    bool setok = cmd.set_num("country", (int64_t)(raw_id & 0xFFFFFFU)) &&
                 cmd.set_num("queue", (int64_t)queue_id) &&
                 cmd.raw_write(0x20, &bptr, 8);
    if (!setok) {
        reason = "failed to set buildable command fields";
        return false;
    }
    if (!cmd.valid(reason)) return false;
    if (post) {
        if (!cmd.post()) {
            reason = cmd.last_error().empty() ? "post failed" : cmd.last_error();
            return false;
        }
        g_state_rev.fetch_add(1);
    }
    return true;
}

uintptr_t alloc_buildable(uintptr_t base, const std::vector<uint8_t>& blob) {
    (void)base;
    if (blob.empty() || blob.size() > 256) return 0;
    uintptr_t addr = le_bridge_alloc(blob.size());
    if (!addr) return 0;
    if (le_bridge_mem_write(addr, blob.data(), blob.size()) != 1) return 0;
    return addr;
}

uintptr_t resource_ptr_by_key(uintptr_t base, const std::string& key) {
    uintptr_t rdb = u64(base + RVA_RES_DB);
    if (!valid_ptr(rdb)) return 0;
    uintptr_t arr = u64(rdb + 0x08);
    uint32_t n = u32(rdb + 0x14);
    if (!valid_ptr(arr) || n == 0 || n > 256) return 0;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (valid_ptr(p) && sstr(p + 0x30) == key) return p;
    }
    return 0;
}

bool set_ref_array(Cmd& cmd, uint32_t field_off, const std::vector<uint32_t>& ids) {
    size_t bytes = std::max<size_t>(4, ids.size() * 4);
    uintptr_t data = le_bridge_alloc(bytes);
    if (!data) return false;
    for (size_t i = 0; i < ids.size(); i++) {
        uint32_t v = ids[i];
        if (le_bridge_mem_write(data + (uintptr_t)i * 4, &v, 4) != 1) return false;
    }
    uint64_t dp = (uint64_t)data;
    uint32_t n = (uint32_t)ids.size();
    if (!cmd.raw_write(field_off, &dp, 8)) return false;
    if (!cmd.raw_write(field_off + 8, &n, 4)) return false;
    if (!cmd.raw_write(field_off + 12, &n, 4)) return false;
    return true;
}

ActionResult ok_res(const std::string& msg) { return {0, msg}; }
ActionResult err_res(uint32_t code, const std::string& msg) { return {(int)code, msg}; }

bool get_country(uintptr_t base, const std::vector<Param>& ps, uintptr_t* cptr, uint32_t* raw_out,
                 ActionResult* err) {
    uint32_t cid = 0;
    if (!param_u32(ps, 0, cid)) {
        *err = err_res(1, "first param country_id:u32 required");
        return false;
    }
    uint32_t raw = 0;
    uintptr_t cp = find_country(base, cid, &raw);
    if (!cp) {
        *err = err_res(2, "country not found");
        return false;
    }
    if (cptr) *cptr = cp;
    if (raw_out) *raw_out = raw;
    return true;
}

bool colony_jobs(uintptr_t base, uintptr_t cobj, std::vector<std::pair<uintptr_t, uintptr_t>>& out) {
    out.clear();
    uintptr_t data = (uintptr_t)u64(cobj + 0x38);
    uint32_t n = u32(cobj + 0x44);
    if (!valid_ptr(data) || n == 0 || n >= 256) return true;
    std::vector<uint8_t> raw((size_t)n * 4);
    if (!rd(data, raw.data(), raw.size())) return true;
    uintptr_t jdb = u64(base + 0x5733A80);
    if (!valid_ptr(jdb)) return true;
    uintptr_t arr = u64(jdb + 0x18);
    uint32_t cap = u32(jdb + 0x20);
    if (!valid_ptr(arr) || cap == 0 || cap > 65536) return true;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t h = 0;
        memcpy(&h, raw.data() + i * 4, 4);
        uint32_t slot = h & 0xFFFFFFU;
        if (slot >= cap) continue;
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)slot * 16 + 8);
        if (!valid_ptr(p)) continue;
        out.push_back({(uintptr_t)h, (uintptr_t)u64(p + 0x18)});
    }
    return true;
}

std::vector<uint8_t> blob_q_q_i_i_i(uint64_t vt, uint64_t typ, uint32_t colony,
                                     uint32_t zone_id, uint32_t bid) {
    std::vector<uint8_t> b;
    put_u64(b, vt);
    put_u64(b, typ);
    put_u32(b, colony);
    put_u32(b, zone_id);
    put_u32(b, bid);
    return b;
}

bool param_str_array(const std::vector<Param>& ps, size_t i, std::vector<std::string>& out) {
    out.clear();
    if (i >= ps.size() || ps[i].type != 4) return false;
    const uint8_t* d = ps[i].data.data();
    size_t n = ps[i].data.size();
    if (n < 4) return false;
    uint32_t cnt = 0;
    memcpy(&cnt, d, 4);
    size_t pos = 4;
    if (cnt > 4096) return false;
    for (uint32_t k = 0; k < cnt; k++) {
        if (pos + 4 > n) return false;
        uint32_t len = 0;
        memcpy(&len, d + pos, 4);
        pos += 4;
        if (pos + len > n) return false;
        out.emplace_back((const char*)d + pos, len);
        pos += len;
    }
    return true;
}

std::vector<std::string> split_csv_keep(const std::string& s, char sep) {
    std::vector<std::string> out;
    std::string cur;
    for (char c : s) {
        if (c == sep) {
            if (!cur.empty()) out.push_back(cur);
            cur.clear();
        } else {
            cur.push_back(c);
        }
    }
    if (!cur.empty()) out.push_back(cur);
    return out;
}

std::vector<std::string> split_csv(const std::string& s) {
    std::vector<std::string> out;
    std::string cur;
    for (char c : s) {
        if (c == ',') {
            if (!cur.empty()) out.push_back(cur);
            cur.clear();
        } else if (c != ' ' && c != '\t' && c != '\r' && c != '\n') {
            cur.push_back(c);
        }
    }
    if (!cur.empty()) out.push_back(cur);
    return out;
}

bool parse_i64_csv(const std::string& s, std::vector<int64_t>& out) {
    out.clear();
    for (const auto& tok : split_csv(s)) {
        char* end = nullptr;
        long long v = strtoll(tok.c_str(), &end, 0);
        if (!end || *end) return false;
        out.push_back((int64_t)v);
    }
    return true;
}

uintptr_t make_cstring_obj() {
    uintptr_t scratch = le_bridge_alloc(0x40);
    if (!scratch) return 0;
    uintptr_t empty = le_bridge_alloc(1);
    if (!empty) return 0;
    uint8_t z = 0;
    le_bridge_mem_write(empty, &z, 1);
    le_bridge_invoke(0x424E020UL, scratch, empty, 0, 0, nullptr);
    return scratch;
}

std::string read_cstring_obj(uintptr_t scratch) {
    if (!valid_ptr(scratch)) return "";
    uint64_t data = u64(scratch + 0x10);
    uint64_t size = u64(scratch + 0x18);
    if (data < 0x10000 || size == 0 || size > 32768) return "";
    std::string out;
    out.resize((size_t)size);
    bool ok;
    if (data == scratch + 0x20) {
        ok = rd(scratch + 0x20, &out[0], (size_t)size);
    } else {
        ok = rd((uintptr_t)data, &out[0], (size_t)size);
    }
    if (!ok) return "";
    return out;
}

void assign_cstring_obj(uintptr_t obj, const std::string& text) {
    if (!valid_ptr(obj)) return;
    uintptr_t p = le_bridge_alloc(text.size() + 1);
    if (!p) return;
    le_bridge_mem_write(p, text.c_str(), text.size() + 1);
    le_bridge_invoke(0x1992770UL, obj, p, 0, 0, nullptr);
}

bool eng_invoke(uintptr_t rva, uintptr_t a, uintptr_t b, uintptr_t c,
                uintptr_t d, uintptr_t* out) {
    uintptr_t r = 0;
    if (le_bridge_invoke(rva, a, b, c, d, &r) != 1) return false;
    if (out) *out = r;
    return true;
}

int64_t floor_div(int64_t a, int64_t b) {
    int64_t q = a / b;
    if ((a % b != 0) && ((a < 0) != (b < 0))) q--;
    return q;
}

}  // namespace le
