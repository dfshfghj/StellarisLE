#include "engine/actions.hpp"

#include <memory>
#include <utility>

#include "engine/memory.hpp"
#include "engine/execution.hpp"
#include "engine/protocol.hpp"
#include "engine/state.hpp"
#include "le_bridge_api.h"

namespace le {

void ActionRegistry::add(ActionDef def) {
    uint32_t id = def.id;
    std::string name = def.name;
    by_name_[name] = id;
    by_id_[id] = std::move(def);
}

ActionDef* ActionRegistry::find_mut(uint32_t id) {
    auto it = by_id_.find(id);
    return it == by_id_.end() ? nullptr : &it->second;
}

const ActionDef* ActionRegistry::find_id(uint32_t id) const {
    auto it = by_id_.find(id);
    return it == by_id_.end() ? nullptr : &it->second;
}

const ActionDef* ActionRegistry::find_name(const std::string& name) const {
    auto it = by_name_.find(name);
    if (it == by_name_.end()) return nullptr;
    return find_id(it->second);
}

std::vector<ActionDef> ActionRegistry::list() const {
    std::vector<ActionDef> out;
    for (const auto& kv : by_id_) out.push_back(kv.second);
    return out;
}

ActionResult ActionRegistry::execute(const ExecEnv& env, uint32_t action_id,
                                     const std::vector<Param>& params) const {
    const ActionDef* def = find_id(action_id);
    if (!def) {
        ActionResult res;
        res.action_id = action_id;
        res.request_id = env.request_id;
        res.state_version_before = current_state_version(env.base);
        res.set_legacy(ERR_UNKNOWN_ACTION, "unknown action id");
        res.state_version_after = res.state_version_before;
        return res;
    }
    return validate_and_execute(env, def, params, nullptr, true, true);
}

ActionResult ActionRegistry::execute_name(const ExecEnv& env, const std::string& name,
                                          const std::vector<Param>& params) const {
    const ActionDef* def = find_name(name);
    if (!def) {
        ActionResult res;
        res.request_id = env.request_id;
        res.state_version_before = current_state_version(env.base);
        res.set_legacy(ERR_UNKNOWN_ACTION, "unknown action '" + name + "'");
        res.state_version_after = res.state_version_before;
        return res;
    }
    return validate_and_execute(env, def, params, nullptr, true, true);
}

ActionResult ActionRegistry::execute_in_context(const ExecEnv& env, const ActionDef* def,
                                                const std::vector<Param>& params,
                                                ActionExecutionContext* ctx, bool sync_confirm,
                                                bool resource_diff) const {
    return validate_and_execute(env, def, params, ctx, sync_confirm, resource_diff);
}

ActionResult ActionRegistry::validate_and_execute(const ExecEnv& env, const ActionDef* def,
                                                  const std::vector<Param>& params,
                                                  ActionExecutionContext* ctx, bool sync_confirm,
                                                  bool resource_diff) const {
    ActionResult res;
    res.action_id = def->id;
    res.request_id = env.request_id;
    res.state_version_before = current_state_version(env.base);

    bool param_ok = params.size() == def->params.size();
    if (!param_ok) {
        res.set_legacy(ERR_INVALID_PARAM, "wrong parameter count");
    } else {
        for (size_t i = 0; i < params.size(); i++) {
            if (params[i].type != def->params[i].type) {
                res.set_legacy(ERR_INVALID_PARAM,
                               std::string("param ") + def->params[i].name + " must be " +
                                   def->params[i].type_name());
                param_ok = false;
                break;
            }
            if (params[i].type == 0 && params[i].data.size() != 4) {
                res.set_legacy(ERR_INVALID_PARAM,
                               std::string("param ") + def->params[i].name + " must be u32");
                param_ok = false;
                break;
            }
            if (params[i].type == 1 && params[i].data.size() != 8) {
                res.set_legacy(ERR_INVALID_PARAM,
                               std::string("param ") + def->params[i].name + " must be i64");
                param_ok = false;
                break;
            }
            if (params[i].type == 3 && (params[i].data.size() % 4) != 0) {
                res.set_legacy(ERR_INVALID_PARAM,
                               std::string("param ") + def->params[i].name + " must be u32[]");
                param_ok = false;
                break;
            }
        }
    }
    if (!param_ok) {
        res.state_version_after = current_state_version(env.base);
        return res;
    }

    uint32_t country_id = 0;
    bool has_country = def->country_param != 0xFF &&
                       param_u32(params, def->country_param, country_id);
    std::vector<ResourceAmount> before_res;
    if (resource_diff && has_country) before_res = read_country_resources(env.base, country_id);
    uint64_t tick0 = (sync_confirm && env.frame_clock) ? le_bridge_frame_tick() : 0;

    std::unique_ptr<ActionExecutionContext> owned_ctx;
    if (!ctx) {
        owned_ctx = make_sync_action_context();
        ctx = owned_ctx.get();
    }
    ActionResult hres;
    try {
        ScopedActionContext scope(ctx);
        hres = def->handler(env.base, params);
    } catch (...) {
        hres.set_legacy(ERR_INTERNAL, "action handler threw");
    }
    res.code = hres.code;
    res.error = hres.error;
    res.status = hres.status;
    res.status_explicit = hres.status_explicit;
    res.message = std::move(hres.message);
    res.task_refs = std::move(hres.task_refs);
    res.resource_changes = std::move(hres.resource_changes);
    res.entity_changes = std::move(hres.entity_changes);
    res.dirty = std::move(hres.dirty);

    if (res.error != ERR_OK || res.status == STATUS_REJECTED) {
        res.status = STATUS_REJECTED;
        res.state_version_after = current_state_version(env.base);
        return res;
    }
    if (!res.status_explicit) res.status = def->default_status;

    // Wait for the main loop to process the posted command(s) so the result reflects the
    // engine's reaction and follow-up state reads see the applied command.
    if (sync_confirm && env.frame_clock && env.confirm_frames > 0) {
        uint64_t target = tick0 + (uint64_t)env.confirm_frames;
        if (!le_bridge_wait_frames(target, env.confirm_timeout_ms)) {
            res.status = STATUS_PENDING;
            if (!res.message.empty()) res.message += "; ";
            res.message += "submitted, confirmation pending";
        }
    }

    if (resource_diff && has_country && res.status != STATUS_PENDING) {
        std::vector<ResourceAmount> after_res = read_country_resources(env.base, country_id);
        size_t n = before_res.size() > after_res.size() ? before_res.size() : after_res.size();
        for (size_t i = 0; i < n; i++) {
            double b = i < before_res.size() ? before_res[i].value : 0.0;
            double a = i < after_res.size() ? after_res[i].value : 0.0;
            uint32_t rid = i < before_res.size() ? before_res[i].index
                            : (i < after_res.size() ? after_res[i].index : (uint32_t)i);
            double d = a - b;
            if (d > 1e-6 || d < -1e-6) res.add_resource(country_id, rid, d);
        }
    }

    if (def->describe) {
        try {
            def->describe(env.base, params, res);
        } catch (...) {
        }
    }
    for (const auto& d : def->dirty_defaults) {
        bool covered = false;
        for (const auto& x : res.dirty) {
            if (x.scope == d.scope && (x.id == d.id || d.id == INVALID_ID)) {
                covered = true;
                break;
            }
        }
        if (!covered) res.add_dirty(d.scope, d.id);
    }
    if (!res.resource_changes.empty() && has_country) res.add_dirty(DIRTY_COUNTRIES, country_id);
    res.state_version_after = current_state_version(env.base);
    return res;
}

bool read_params_from(BinReader& r, uint32_t np, std::vector<Param>& out) {
    if (np > MAX_ACTION_PARAMS) return false;
    for (uint32_t i = 0; i < np; i++) {
        uint8_t type = 0;
        uint32_t sz = 0;
        uint8_t pad[3];
        if (!r.read_u8(type) || !r.read_bytes(pad, 3) || !r.read_u32(sz)) return false;
        if (sz > 4096 || !r.need(sz)) return false;
        Param p;
        p.type = type;
        p.data.resize(sz);
        if (!r.read_bytes(p.data.data(), sz)) return false;
        out.push_back(std::move(p));
    }
    return true;
}

std::vector<uint8_t> handle_execute_payload(const ExecEnv& env, const uint8_t* payload,
                                            size_t len) {
    BinReader r(payload, len);
    uint32_t action_id = 0, np = 0;
    std::vector<Param> params;
    if (!r.read_u32(action_id) || !r.read_u32(np) || !read_params_from(r, np, params)) {
        ActionResult bad;
        bad.action_id = action_id;
        bad.request_id = env.request_id;
        bad.set_legacy(ERR_BAD_REQUEST, "bad request encoding");
        return encode_action_result(bad);
    }
    ActionResult res = registry().execute(env, action_id, params);
    return encode_action_result(res);
}

std::vector<uint8_t> handle_execute_batch_payload(const ExecEnv& env, const uint8_t* payload,
                                                  size_t len, uint32_t* out_count) {
    BinReader r(payload, len);
    uint32_t flags = 0, count = 0;
    if (!r.read_u32(flags) || !r.read_u32(count) || count > MAX_BATCH_ACTIONS) {
        if (out_count) *out_count = 0;
        return {};
    }
    bool stop_on_error = (flags & 1) != 0;
    std::vector<uint8_t> out;
    std::vector<uint8_t> results;
    uint32_t nres = 0;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t action_id = 0, np = 0;
        if (!r.read_u32(action_id) || !r.read_u32(np)) break;
        std::vector<Param> params;
        ActionResult res;
        if (!read_params_from(r, np, params)) {
            res.action_id = action_id;
            res.request_id = env.request_id;
            res.state_version_before = current_state_version(env.base);
            res.set_legacy(ERR_BAD_REQUEST, "bad request encoding");
            res.state_version_after = res.state_version_before;
        } else {
            res = registry().execute(env, action_id, params);
        }
        auto one = encode_action_result(res);
        results.insert(results.end(), one.begin(), one.end());
        nres++;
        if (stop_on_error && res.error != ERR_OK) break;
    }
    put_u32(out, nres);
    out.insert(out.end(), results.begin(), results.end());
    if (out_count) *out_count = nres;
    return out;
}

std::vector<uint8_t> make_actions_payload() {
    std::vector<uint8_t> payload;
    StrTable st;
    std::vector<Table> tables;
    auto defs = registry().list();
    Table t;
    t.kind = TK_ACTIONS;
    t.rows = (uint32_t)defs.size();
    std::vector<uint32_t> ids;
    std::vector<std::string> names, descs, params, statuses;
    for (const auto& d : defs) {
        ids.push_back(d.id);
        names.push_back(d.name);
        descs.push_back(d.description);
        statuses.push_back(action_status_name(d.default_status));
        std::string ps;
        for (size_t i = 0; i < d.params.size(); i++) {
            if (i) ps += ",";
            ps += d.params[i].name;
            ps += ":";
            ps += d.params[i].type_name();
        }
        params.push_back(ps);
    }
    col_u32(t, st, "id", ids);
    col_str(t, st, "name", names);
    col_str(t, st, "params", params);
    col_str(t, st, "description", descs);
    col_str(t, st, "default_status", statuses);
    tables.push_back(std::move(t));
    put_u32(payload, SCHEMA_VERSION);
    serialize_tables(payload, st, tables);
    return payload;
}

}  // namespace le
