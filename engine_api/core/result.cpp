#include "engine/actions.hpp"

#include "engine/protocol.hpp"
#include "engine/wire.hpp"

namespace le {

void ActionResult::add_dirty(uint32_t scope, uint32_t id) {
    for (const auto& d : dirty) {
        if (d.scope == scope && d.id == id) return;
    }
    dirty.push_back({scope, id});
}
void ActionResult::add_task(const TaskRef& t) {
    task_refs.push_back(t);
}
void ActionResult::add_entity(uint32_t kind, uint32_t id, uint8_t change) {
    for (auto& e : entity_changes) {
        if (e.kind == kind && e.id == id) {
            e.change = change;
            return;
        }
    }
    entity_changes.push_back({kind, id, change});
}
void ActionResult::add_resource(uint32_t country_id, uint32_t resource_id, double stock_delta) {
    for (auto& rc : resource_changes) {
        if (rc.country_id == country_id && rc.resource_id == resource_id) {
            rc.stock_delta += stock_delta;
            return;
        }
    }
    resource_changes.push_back({country_id, resource_id, stock_delta, 0.0});
}

const char* action_status_name(ActionStatus s) {
    switch (s) {
        case STATUS_REJECTED: return "REJECTED";
        case STATUS_APPLIED: return "APPLIED";
        case STATUS_QUEUED: return "QUEUED";
        case STATUS_PENDING: return "PENDING";
        default: return "UNKNOWN";
    }
}

const char* error_code_name(ErrorCode e) {
    switch (e) {
        case ERR_OK: return "OK";
        case ERR_INVALID_PARAM: return "INVALID_PARAM";
        case ERR_NOT_FOUND: return "NOT_FOUND";
        case ERR_ENGINE_REJECTED: return "ENGINE_REJECTED";
        case ERR_BAD_REQUEST: return "BAD_REQUEST";
        case ERR_INTERNAL: return "INTERNAL";
        case ERR_UNKNOWN_ACTION: return "UNKNOWN_ACTION";
        case ERR_CONFLICT: return "CONFLICT";
        case ERR_NOT_IMPLEMENTED: return "NOT_IMPLEMENTED";
        default: return "UNKNOWN";
    }
}

std::vector<uint8_t> encode_action_result(const ActionResult& r) {
    std::vector<uint8_t> out;
    put_u32(out, r.action_id);
    put_u32(out, r.request_id);
    put_u16(out, ACTION_RESULT_VERSION);
    put_u8(out, (uint8_t)r.status);
    put_u8(out, 0);
    put_u16(out, (uint16_t)r.error);
    put_u16(out, 0);
    put_u64(out, r.state_version_before);
    put_u64(out, r.state_version_after);
    put_str(out, r.message);
    put_u32(out, (uint32_t)r.task_refs.size());
    for (const auto& t : r.task_refs) {
        put_u32(out, t.kind);
        put_u32(out, t.owner_id);
        put_u32(out, t.target_id);
        put_u32(out, t.slot);
        put_f32(out, t.progress);
        put_u32(out, t.remaining_days);
        put_str(out, t.key);
    }
    put_u32(out, (uint32_t)r.resource_changes.size());
    for (const auto& rc : r.resource_changes) {
        put_u32(out, rc.country_id);
        put_u32(out, rc.resource_id);
        put_f64(out, rc.stock_delta);
        put_f64(out, rc.income_delta);
    }
    put_u32(out, (uint32_t)r.entity_changes.size());
    for (const auto& ec : r.entity_changes) {
        put_u32(out, ec.kind);
        put_u32(out, ec.id);
        put_u8(out, ec.change);
        put_u8(out, 0);
        put_u16(out, 0);
    }
    put_u32(out, (uint32_t)r.dirty.size());
    for (const auto& d : r.dirty) {
        put_u32(out, d.scope);
        put_u32(out, d.id);
    }
    return out;
}

bool decode_action_result(BinReader& r, ActionResult& out) {
    uint16_t result_ver = 0, err = 0, pad16 = 0;
    uint8_t status = 0, pad8 = 0;
    if (!r.read_u32(out.action_id) || !r.read_u32(out.request_id) ||
        !r.read_u16(result_ver) || !r.read_u8(status) || !r.read_u8(pad8) ||
        !r.read_u16(err) || !r.read_u16(pad16) ||
        !r.read_u64(out.state_version_before) || !r.read_u64(out.state_version_after) ||
        !r.read_str(out.message)) {
        return false;
    }
    if (result_ver != ACTION_RESULT_VERSION) return false;
    out.status = (ActionStatus)status;
    out.error = (ErrorCode)err;
    out.code = err;
    uint32_t n = 0;
    if (!r.read_u32(n) || n > 4096) return false;
    out.task_refs.clear();
    for (uint32_t i = 0; i < n; i++) {
        TaskRef t;
        if (!r.read_u32(t.kind) || !r.read_u32(t.owner_id) || !r.read_u32(t.target_id) ||
            !r.read_u32(t.slot) || !r.read_f32(t.progress) ||
            !r.read_u32(t.remaining_days) || !r.read_str(t.key))
            return false;
        out.task_refs.push_back(std::move(t));
    }
    if (!r.read_u32(n) || n > 4096) return false;
    out.resource_changes.clear();
    for (uint32_t i = 0; i < n; i++) {
        ResourceChange rc;
        if (!r.read_u32(rc.country_id) || !r.read_u32(rc.resource_id) ||
            !r.read_f64(rc.stock_delta) || !r.read_f64(rc.income_delta))
            return false;
        out.resource_changes.push_back(rc);
    }
    if (!r.read_u32(n) || n > 4096) return false;
    out.entity_changes.clear();
    for (uint32_t i = 0; i < n; i++) {
        EntityChange ec;
        uint8_t p1 = 0;
        uint16_t p2 = 0;
        if (!r.read_u32(ec.kind) || !r.read_u32(ec.id) || !r.read_u8(ec.change) ||
            !r.read_u8(p1) || !r.read_u16(p2))
            return false;
        out.entity_changes.push_back(ec);
    }
    if (!r.read_u32(n) || n > 4096) return false;
    out.dirty.clear();
    for (uint32_t i = 0; i < n; i++) {
        DirtyRef d;
        if (!r.read_u32(d.scope) || !r.read_u32(d.id)) return false;
        out.dirty.push_back(d);
    }
    return true;
}

}  // namespace le
