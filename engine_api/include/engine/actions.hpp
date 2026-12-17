// Parameterized action framework: typed params, rich ActionResult and the action registry.
#ifndef LE_ENGINE_ACTIONS_HPP
#define LE_ENGINE_ACTIONS_HPP

#include <cstdint>
#include <cstddef>
#include <functional>
#include <map>
#include <string>
#include <vector>

#include "engine/protocol.hpp"
#include "engine/wire.hpp"

namespace le {

class ActionExecutionContext;

// ---- result semantics -------------------------------------------------------
enum ErrorCode : uint16_t {
    ERR_OK = 0,
    ERR_INVALID_PARAM = 1,     // handler-level parameter validation failed
    ERR_NOT_FOUND = 2,         // referenced entity / type / key not found
    ERR_ENGINE_REJECTED = 3,   // engine IsValid or command execution rejected
    ERR_BAD_REQUEST = 4,       // malformed wire request
    ERR_INTERNAL = 5,          // command unavailable / bridge failure
    ERR_UNKNOWN_ACTION = 6,    // unknown action id or name
    ERR_CONFLICT = 7,          // stale version / resource conflict
    ERR_NOT_IMPLEMENTED = 8,   // reserved interface slot
};

enum ActionStatus : uint8_t {
    STATUS_REJECTED = 0,  // validation/engine rejected, no side effect
    STATUS_APPLIED = 1,   // confirmed immediate change, no persistent task
    STATUS_QUEUED = 2,    // accepted and created/modified persistent delayed task(s)
    STATUS_PENDING = 3,   // submitted, confirmation not yet observed
};

enum TaskKind : uint32_t {
    TASK_UNKNOWN = 0,
    TASK_BUILDING = 1,
    TASK_DISTRICT = 2,
    TASK_BUILDING_UPGRADE = 3,
    TASK_CLEAR_BLOCKER = 4,
    TASK_SHIP_BUILD = 5,
    TASK_ARMY_RECRUIT = 6,
    TASK_RESEARCH = 7,
    TASK_FLEET_ORDER = 8,
    TASK_COLONIZATION = 9,
    TASK_TERRAFORMING = 10,
    TASK_MEGASTRUCTURE = 11,
    TASK_ANOMALY_RESEARCH = 12,
    TASK_SPECIAL_PROJECT = 13,
    TASK_EXCAVATION = 14,
    TASK_DECISION = 15,
    TASK_MONTHLY_TRADE = 16,
    TASK_SPECIES_MODIFICATION = 17,
    TASK_EVENT = 18,
    TASK_AGENDA = 19,
    TASK_SITUATION = 20,
};

enum EntityKind : uint32_t {
    ENTITY_COUNTRY = 1,
    ENTITY_PLANET = 2,
    ENTITY_COLONY = 3,
    ENTITY_FLEET = 4,
    ENTITY_SYSTEM = 5,
    ENTITY_SHIP = 6,
    ENTITY_LEADER = 7,
    ENTITY_SPECIES = 8,
    ENTITY_SHIP_DESIGN = 9,
    ENTITY_STARBASE = 10,
    ENTITY_MEGASTRUCTURE = 11,
    ENTITY_ARMY = 12,
    ENTITY_SITE = 13,
    ENTITY_BYPASS = 14,
    ENTITY_FLEET_TEMPLATE = 15,
    ENTITY_SITUATION = 16,
    ENTITY_TASK = 17,
};

enum EntityChangeKind : uint8_t {
    ENTITY_CREATED = 0,
    ENTITY_UPDATED = 1,
    ENTITY_REMOVED = 2,
};

// Cache invalidation scopes; id == INVALID_ID means the whole scope.
enum DirtyScope : uint32_t {
    DIRTY_COUNTRIES = 1,
    DIRTY_SYSTEMS = 2,
    DIRTY_HYPERLANES = 3,
    DIRTY_PLANETS = 4,
    DIRTY_FLEETS = 5,
    DIRTY_RESEARCH = 6,
    DIRTY_TASKS = 7,
    DIRTY_CATALOG = 8,
    DIRTY_DECISIONS = 9,
    DIRTY_DIPLOMACY = 10,
    DIRTY_EVENTS = 11,
    DIRTY_SHIP_DESIGNS = 12,
    DIRTY_SPECIES = 13,
    DIRTY_LEADERS = 14,
    DIRTY_ARMIES = 15,
    DIRTY_MEGASTRUCTURES = 16,
};

struct ResourceChange {
    uint32_t country_id = INVALID_ID;
    uint32_t resource_id = 0;
    double stock_delta = 0.0;
    double income_delta = 0.0;
};

struct EntityChange {
    uint32_t kind = 0;
    uint32_t id = INVALID_ID;
    uint8_t change = ENTITY_UPDATED;
};

struct TaskRef {
    uint32_t kind = TASK_UNKNOWN;
    uint32_t owner_id = INVALID_ID;
    uint32_t target_id = INVALID_ID;
    uint32_t slot = INVALID_ID;
    float progress = -1.0f;
    uint32_t remaining_days = INVALID_ID;
    std::string key;
};

struct DirtyRef {
    uint32_t scope = 0;
    uint32_t id = INVALID_ID;
};

struct ActionResult {
    uint32_t action_id = 0;
    uint32_t request_id = 0;
    uint16_t code = 0;  // legacy numeric mirror of error
    ErrorCode error = ERR_OK;
    ActionStatus status = STATUS_APPLIED;
    bool status_explicit = false;
    uint64_t state_version_before = 0;
    uint64_t state_version_after = 0;
    std::vector<TaskRef> task_refs;
    std::vector<ResourceChange> resource_changes;
    std::vector<EntityChange> entity_changes;
    std::vector<DirtyRef> dirty;
    std::string message;

    ActionResult() = default;
    ActionResult(int c, const std::string& msg) { set_legacy(c, msg); }

    void set_legacy(int c, const std::string& msg) {
        code = (uint16_t)c;
        error = (ErrorCode)c;
        status = c == 0 ? STATUS_APPLIED : STATUS_REJECTED;
        status_explicit = false;
        message = msg;
    }
    bool ok() const { return error == ERR_OK; }
    void add_dirty(uint32_t scope, uint32_t id = INVALID_ID);
    void add_task(const TaskRef& t);
    void add_entity(uint32_t kind, uint32_t id, uint8_t change = ENTITY_UPDATED);
    void add_resource(uint32_t country_id, uint32_t resource_id, double stock_delta);
    void set_status(ActionStatus s) {
        status = s;
        status_explicit = true;
    }
};

// ---- typed parameters -------------------------------------------------------
struct Param {
    uint8_t type = 0;
    std::vector<uint8_t> data;
};

inline bool param_u32(const std::vector<Param>& ps, size_t i, uint32_t& out) {
    if (i >= ps.size() || ps[i].type != 0 || ps[i].data.size() != 4) return false;
    uint32_t v = 0;
    const uint8_t* d = ps[i].data.data();
    v = (uint32_t)d[0] | ((uint32_t)d[1] << 8) | ((uint32_t)d[2] << 16) |
        ((uint32_t)d[3] << 24);
    out = v;
    return true;
}
inline bool param_i64(const std::vector<Param>& ps, size_t i, int64_t& out) {
    if (i >= ps.size() || ps[i].type != 1 || ps[i].data.size() != 8) return false;
    uint64_t v = 0;
    const uint8_t* d = ps[i].data.data();
    for (int k = 0; k < 8; k++) v |= ((uint64_t)d[k]) << (8 * k);
    out = (int64_t)v;
    return true;
}
inline bool param_str(const std::vector<Param>& ps, size_t i, std::string& out) {
    if (i >= ps.size() || ps[i].type != 2) return false;
    out.assign((const char*)ps[i].data.data(), ps[i].data.size());
    return true;
}

struct ParamSpec {
    const char* name;
    uint8_t type;  // 0=u32 1=i64 2=str 3=u32[] 4=str[]
    // Semantic metadata (defaults keep existing {name,type} registrations valid).
    const char* semantic = "value";   // subject|entity_ref|entity_set|static_ref|enum|bool|number|text|structured
    const char* provider = "";        // Candidate Provider source name (empty = none)
    const char* entity = "";          // planet|colony|fleet|system|...
    const char* depends_on = "";      // comma-separated param names
    const char* choices = "";         // comma-separated finite enum values
    const char* default_hint = "";    // default value hint for optional params
    bool optional = false;
    bool auto_generated = false;      // injected/derived by environment, not chosen by policy
    bool has_range = false;
    int64_t min_value = 0;
    int64_t max_value = 0;
    const char* type_name() const {
        switch (type) {
            case 0: return "u32";
            case 1: return "i64";
            case 2: return "str";
            case 3: return "u32[]";
            case 4: return "str[]";
            default: return "?";
        }
    }
};

// ---- registry ---------------------------------------------------------------
struct ExecEnv {
    uintptr_t base = 0;
    uint32_t request_id = 0;
    int confirm_frames = 2;
    int confirm_timeout_ms = 2000;
    bool frame_clock = false;
};

using ActionHandler = std::function<ActionResult(uintptr_t, const std::vector<Param>&)>;
using TaskDescriber = std::function<void(uintptr_t, const std::vector<Param>&, ActionResult&)>;

struct ActionDef {
    uint32_t id = 0;
    std::string name;
    std::string description;
    std::vector<ParamSpec> params;
    ActionHandler handler;
    ActionStatus default_status = STATUS_APPLIED;
    std::vector<DirtyRef> dirty_defaults;
    TaskDescriber describe;
    // Index of the country_id parameter, or 0xFF when the action is not empire-scoped.
    uint8_t country_param = 0;
    // Controller AI-queue execution support. Sync/MCP execution always remains available.
    bool ai_queue_compatible = true;
    const char* ai_incompatible_reason = "";
    // Maturity: 1=Executable, 2=Learnable, 3=Optimized.
    uint8_t maturity = 1;
    std::string maturity_notes;
};

class ActionRegistry {
public:
    void add(ActionDef def);
    ActionDef* find_mut(uint32_t id);
    const ActionDef* find_id(uint32_t id) const;
    const ActionDef* find_name(const std::string& name) const;
    std::vector<ActionDef> list() const;
    ActionResult execute(const ExecEnv& env, uint32_t action_id,
                         const std::vector<Param>& params) const;
    ActionResult execute_name(const ExecEnv& env, const std::string& name,
                              const std::vector<Param>& params) const;
    // Shared execution pipeline with an explicit command builder/submission backend.
    ActionResult execute_in_context(const ExecEnv& env, const ActionDef* def,
                                    const std::vector<Param>& params,
                                    ActionExecutionContext* ctx, bool sync_confirm = true,
                                    bool resource_diff = true) const;

private:
    ActionResult validate_and_execute(const ExecEnv& env, const ActionDef* def,
                                      const std::vector<Param>& params,
                                      ActionExecutionContext* ctx, bool sync_confirm,
                                      bool resource_diff) const;
    std::map<uint32_t, ActionDef> by_id_;
    std::map<std::string, uint32_t> by_name_;
};

// Built once by register_all.cpp (all action modules + policies).
const ActionRegistry& registry();

// ---- wire encoding ----------------------------------------------------------
const char* action_status_name(ActionStatus s);
const char* error_code_name(ErrorCode e);

std::vector<uint8_t> encode_action_result(const ActionResult& r);
bool decode_action_result(BinReader& r, ActionResult& out);
bool read_params_from(BinReader& r, uint32_t np, std::vector<Param>& out);
std::vector<uint8_t> make_actions_payload();

// EXECUTE / EXECUTE_BATCH payload handlers (used by server + unit tests).
std::vector<uint8_t> handle_execute_payload(const ExecEnv& env, const uint8_t* payload,
                                            size_t len);
std::vector<uint8_t> handle_execute_batch_payload(const ExecEnv& env, const uint8_t* payload,
                                                  size_t len, uint32_t* out_count = nullptr);

}  // namespace le

#endif
