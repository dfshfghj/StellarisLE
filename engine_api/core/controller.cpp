#include "engine/controller.hpp"

#include "engine/actions.hpp"
#include "engine/execution.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <unordered_map>
#include <utility>
#include <vector>

#include "engine/memory.hpp"
#include "actions/action_util.hpp"
#include "engine/protocol.hpp"
#include "engine/state.hpp"
#include "le_bridge_api.h"
#include "engine_cmds_gen.hpp"

namespace le {
namespace {

// ---- engine RVAs (4.5.2 Linux) ---------------------------------------------
constexpr uint32_t RVA_PROCESS_AI = 0x1b17060;
constexpr uint32_t RVA_UPDATE_AI_PARALLEL = 0x28086c0;
constexpr uint32_t RVA_CCAI_UPDATE = 0x26ebcb0;
constexpr uint32_t RVA_CORE_DAILY = 0x41d33e0;
constexpr uint32_t RVA_CORE_WEEKLY = 0x41d3630;
constexpr uint32_t RVA_CORE_MONTHLY = 0x41d3890;
constexpr uint32_t RVA_CORE_YEARLY = 0x41d3af0;
constexpr uint32_t RVA_ADD_AI_CMD = 0x26ec380;
constexpr uint32_t RVA_POST_AI_CMDS = 0x26fdd90;
constexpr uint32_t RVA_POST_CMD_SESSION = 0x1b02540;
constexpr uint32_t RVA_AFTER_CMD_EXEC = 0x1b0fb10;
constexpr uint32_t RVA_UNLOCK_TECH = 0x2751f30;
constexpr uint32_t RVA_RESEARCH_FACTORY = 0x22bcbe0;
constexpr uint32_t RVA_RESEARCH_ISVALID = 0x22a42a0;
constexpr uint32_t RVA_CANCEL_FACTORY = 0x22bcc30;
constexpr uint32_t RVA_CANCEL_ISVALID = 0x22a4450;
constexpr uint32_t RVA_CHEAT = 0x572b8c0;
constexpr uint32_t RVA_FLAG_ALLOW_POST = 0x5448611;
constexpr uint32_t RVA_FLAG_ALLOW_PLAYER = 0x5448618;
constexpr uint32_t RVA_FLAG_ALLOW_GLOBAL = 0x5733570;
constexpr uint32_t FN_CSTRING_CTOR_CHAR = 0x424e020;

constexpr uint32_t DOMAIN_RESEARCH = 1u;
constexpr uint32_t DOMAIN_ALL = 2u;
// hybrid "fleet": suppress the native AI's operational fleet orders (move /
// survey / outpost / station / merge / ...) while leaving its economy, ship
// construction, leader hiring/assignment and research decisions untouched.
// Colonisation and army landing orders stay native.
constexpr uint32_t DOMAIN_FLEET = 4u;

// ---- minimal JSON ----------------------------------------------------------
struct J {
    enum Type { NUL, BOOL, NUM, STR, ARR, OBJ } t = NUL;
    bool b = false;
    double num = 0.0;
    int64_t iv = 0;
    bool is_int = false;
    std::string s;
    std::vector<J> arr;
    std::map<std::string, J> obj;
    const J* get(const char* k) const {
        if (t != OBJ) return nullptr;
        auto it = obj.find(k);
        return it == obj.end() ? nullptr : &it->second;
    }
};

struct JParser {
    const std::string& s;
    size_t p = 0;
    explicit JParser(const std::string& in) : s(in) {}
    void ws() {
        while (p < s.size() && (s[p] == ' ' || s[p] == '\n' || s[p] == '\r' || s[p] == '\t')) p++;
    }
    bool parse(J& out, std::string& err) {
        ws();
        if (p >= s.size()) { err = "empty"; return false; }
        char c = s[p];
        if (c == '{') return parse_obj(out, err);
        if (c == '[') return parse_arr(out, err);
        if (c == '"') { out.t = J::STR; return parse_str(out.s, err); }
        if (c == 't' && s.compare(p, 4, "true") == 0) { p += 4; out.t = J::BOOL; out.b = true; return true; }
        if (c == 'f' && s.compare(p, 5, "false") == 0) { p += 5; out.t = J::BOOL; out.b = false; return true; }
        if (c == 'n' && s.compare(p, 4, "null") == 0) { p += 4; out.t = J::NUL; return true; }
        return parse_num(out, err);
    }
    bool parse_str(std::string& out, std::string& err) {
        if (p >= s.size() || s[p] != '"') { err = "string"; return false; }
        p++;
        out.clear();
        while (p < s.size()) {
            char c = s[p++];
            if (c == '"') return true;
            if (c == '\\') {
                if (p >= s.size()) { err = "escape"; return false; }
                char e = s[p++];
                switch (e) {
                    case '"': out += '"'; break;
                    case '\\': out += '\\'; break;
                    case '/': out += '/'; break;
                    case 'n': out += '\n'; break;
                    case 'r': out += '\r'; break;
                    case 't': out += '\t'; break;
                    default: out += e; break;
                }
            } else {
                out += c;
            }
        }
        err = "unterminated string";
        return false;
    }
    bool parse_num(J& out, std::string& err) {
        size_t st = p;
        if (p < s.size() && (s[p] == '-' || s[p] == '+')) p++;
        while (p < s.size() && ((s[p] >= '0' && s[p] <= '9') || s[p] == '.' ||
                                s[p] == 'e' || s[p] == 'E' || s[p] == '-' || s[p] == '+')) {
            p++;
        }
        if (p == st) { err = "value"; return false; }
        std::string tok = s.substr(st, p - st);
        out.t = J::NUM;
        out.num = strtod(tok.c_str(), nullptr);
        out.is_int = tok.find_first_of(".eE") == std::string::npos;
        out.iv = strtoll(tok.c_str(), nullptr, 10);
        return true;
    }
    bool parse_arr(J& out, std::string& err) {
        p++;
        out.t = J::ARR;
        ws();
        if (p < s.size() && s[p] == ']') { p++; return true; }
        for (;;) {
            J v;
            if (!parse(v, err)) return false;
            out.arr.push_back(std::move(v));
            ws();
            if (p >= s.size()) { err = "array"; return false; }
            if (s[p] == ',') { p++; continue; }
            if (s[p] == ']') { p++; return true; }
            err = "array sep";
            return false;
        }
    }
    bool parse_obj(J& out, std::string& err) {
        p++;
        out.t = J::OBJ;
        ws();
        if (p < s.size() && s[p] == '}') { p++; return true; }
        for (;;) {
            ws();
            std::string key;
            if (!parse_str(key, err)) return false;
            ws();
            if (p >= s.size() || s[p] != ':') { err = "obj colon"; return false; }
            p++;
            J v;
            if (!parse(v, err)) return false;
            out.obj[key] = std::move(v);
            ws();
            if (p >= s.size()) { err = "obj"; return false; }
            if (s[p] == ',') { p++; continue; }
            if (s[p] == '}') { p++; return true; }
            err = "obj sep";
            return false;
        }
    }
};

bool parse_json(const std::string& text, J& out, std::string& err) {
    JParser ps(text);
    if (!ps.parse(out, err)) return false;
    ps.ws();
    if (ps.p != text.size()) { err = "trailing data"; return false; }
    return true;
}

std::string jesc(const std::string& s) {
    std::string o = "\"";
    for (char c : s) {
        switch (c) {
            case '"': o += "\\\""; break;
            case '\\': o += "\\\\"; break;
            case '\n': o += "\\n"; break;
            case '\r': o += "\\r"; break;
            case '\t': o += "\\t"; break;
            default:
                if ((unsigned char)c < 0x20) {
                    char buf[8];
                    snprintf(buf, sizeof buf, "\\u%04x", (unsigned char)c);
                    o += buf;
                } else {
                    o += c;
                }
        }
    }
    o += '"';
    return o;
}
std::string jptr(uintptr_t p) {
    char buf[32];
    snprintf(buf, sizeof buf, "0x%lx", (unsigned long)p);
    return std::string("\"") + buf + "\"";
}
std::string jnum(int64_t v) { return std::to_string(v); }
std::string jdouble(double v) {
    char b[48];
    snprintf(b, sizeof b, "%.3f", v);
    return std::string(b);
}
std::string jbool(bool v) { return v ? "true" : "false"; }

std::string j_str(const J* o, const char* k, const std::string& def = "") {
    if (!o) return def;
    const J* v = o->get(k);
    return v && v->t == J::STR ? v->s : def;
}
int64_t j_int(const J* o, const char* k, int64_t def = 0) {
    if (!o) return def;
    const J* v = o->get(k);
    if (!v) return def;
    if (v->t == J::NUM) return v->is_int ? v->iv : (int64_t)v->num;
    return def;
}
bool j_bool(const J* o, const char* k, bool def = false) {
    if (!o) return def;
    const J* v = o->get(k);
    return v && v->t == J::BOOL ? v->b : def;
}

std::string err_json(const std::string& msg) {
    return std::string("{\"ok\":false,\"error\":") + jesc(msg) + "}";
}

// ---- game meta / object helpers --------------------------------------------
struct GameMeta {
    bool in_game = false;
    uint64_t base = 0;
    uintptr_t gs = 0;
    uint16_t year = 0;
    uint8_t month = 0, dom = 0, paused = 1, popup = 0;
    uint32_t raw_date = 0, day = 0, speed = 0, tick = 0;
    uintptr_t player = 0;
    uint32_t player_id = INVALID_ID;
};

GameMeta read_gmeta() {
    GameMeta m;
    m.base = (uint64_t)le_bridge_base();
    if (!m.base) return m;
    uintptr_t idler = le_bridge_idler();
    m.gs = (uintptr_t)u64(m.base + RVA_GS);
    if (!valid_ptr(m.gs) || !valid_ptr(idler)) return m;
    m.raw_date = u32(m.gs + 0xC0);
    if (!m.raw_date) return m;
    m.in_game = true;
    const uint32_t epoch = 43800000U;
    if (m.raw_date >= epoch) {
        uint32_t days = (m.raw_date - epoch) / 24U;
        uint32_t rem = days % 360U;
        m.day = days;
        m.year = (uint16_t)(days / 360U);
        m.month = (uint8_t)(rem / 30U + 1U);
        m.dom = (uint8_t)(rem % 30U + 1U);
    }
    m.speed = u32(idler + 0x590);
    m.paused = u8(idler + 0x594);
    m.popup = u8(idler + 0x5C8);
    m.tick = u32(m.gs + 0x08);
    m.player = le_bridge_player_country();
    if (valid_ptr(m.player)) m.player_id = u32(m.player + 0x20) & 0xFFFFFFU;
    return m;
}

uint32_t ai_country_id(uintptr_t ai) {
    if (!valid_ptr(ai)) return INVALID_ID;
    return u32(ai + 0x3A0) & 0xFFFFFFU;
}

struct AiState {
    uintptr_t ai = 0;
    uintptr_t cptr = 0;
    uint32_t cid = INVALID_ID;
    bool is_player = false;
    bool human_flag = false;
    uint8_t started = 0, strat = 0, flags = 0;
    uint32_t weekly = 0, monthly = 0, yearly = 0, qcount = 0;
    uint32_t raw_ref = INVALID_ID;
    std::string gate;
};

AiState read_ai_state(uint64_t base, uint32_t cid) {
    AiState s;
    s.cid = cid;
    uint32_t raw = 0;
    s.cptr = find_country((uintptr_t)base, cid, &raw);
    if (!s.cptr) {
        s.gate = "country_not_found";
        return s;
    }
    s.raw_ref = raw;
    s.is_player = s.cptr == (uintptr_t)le_bridge_player_country();
    s.human_flag = u32(s.cptr + 0x311C) != 0;
    s.ai = (uintptr_t)u64(s.cptr + 0x1AD8);
    if (!valid_ptr(s.ai)) {
        s.gate = "no_ai_object";
        return s;
    }
    s.started = u8(s.ai + 0x378);
    s.strat = u8(s.ai + 0x379);
    s.flags = u8(s.ai + 0x549);
    s.weekly = u32(s.ai + 0x334);
    s.monthly = u32(s.ai + 0x338);
    s.yearly = u32(s.ai + 0x33C);
    s.qcount = u32(s.ai + 0x52C);
    uintptr_t cheat = (uintptr_t)base + RVA_CHEAT;
    uint8_t c72 = u8(cheat + 0x72);
    uint8_t c73 = u8(cheat + 0x73);
    if (s.started != 1) s.gate = "not_started";
    else {
        uintptr_t ct = (uintptr_t)u64(s.cptr + 0x2A38);
        uint8_t aiflag = valid_ptr(ct) ? u8(ct + 0x68 + 0x24) : 0;
        if ((aiflag & 1) == 0) s.gate = "ai_settings_disabled";
        else if (s.strat != 1) s.gate = "strategic_data_not_created";
        else if (s.cptr == (uintptr_t)le_bridge_player_country() && false) s.gate = "dead";
        else if (s.human_flag && !c73) s.gate = "human_flag_cheat73_off";
        else if (!c72) s.gate = "global_ai_off_not_selected";
        else s.gate = "passed_to_caicore";
    }
    return s;
}

// ---- controller state ------------------------------------------------------
struct Cfg {
    std::string mode;  // human/native/external/hybrid
    uint32_t domains = 0;
};

struct ReceiptCmd {
    std::string name;
    uint64_t orig_ptr = 0;
    uint32_t vtable_rva = 0;
    bool validated = false;
    bool validate_ok = false;
    std::string validate_reason;
    bool posted = false;
    bool session_posted = false;
    bool executed = false;
    bool session_rejected = false;
    bool post_failed = false;
    uint32_t token = 0;
    uint32_t post_day = 0, post_tick = 0, exec_day = 0, exec_tick = 0;
    std::string reason;
};

struct Receipt {
    uint64_t id = 0;
    uint64_t request_id = 0;
    uint32_t country_id = INVALID_ID;
    uint32_t action_id = 0;
    std::string action;
    std::string params_json = "{}";
    bool handler_ok = false;
    int error_code = 0;
    std::string result_status = "REJECTED";
    std::string message;
    std::string tasks_json = "[]";
    std::string dirty_json = "[]";
    std::string reason;
    uint32_t day = 0, tick = 0;
    std::vector<ReceiptCmd> commands;
};

struct CmdRef {
    uint64_t receipt_id = 0;
    uint32_t idx = 0;
};

using OrigProcessAI = void (*)(void*);
using OrigParallel = void (*)(void**, int);
using OrigUnary = uint64_t (*)(void*);
using OrigBinary = uint64_t (*)(void*, void*);
using OrigPost = uint64_t (*)(void*, int);

std::mutex g_mu;                    // configs / receipts / counters
std::mutex g_policy_mu;
std::condition_variable g_poll_cv;
std::condition_variable g_resp_cv;
std::map<uint32_t, Cfg> g_cfg;
std::map<uint64_t, Receipt> g_receipts;
std::unordered_map<void*, CmdRef> g_orig_cmd_ref;
std::unordered_map<uint32_t, CmdRef> g_token_ref;
uint64_t g_req_seq = 0;
uint64_t g_receipt_seq = 0;
uint64_t g_pending_id = 0;
std::string g_pending_request;
bool g_pending_active = false;
bool g_response_ready = false;
std::string g_response_json;
int64_t g_timeout_ms = 250;
uint64_t g_count_requests = 0, g_count_responses = 0, g_count_timeouts = 0;

// Gate, planning, trajectory and environment state.
struct GateCfg {
    std::string mode = "daily";   // daily | interval | event | daily_event
    uint32_t interval_days = 1;
    uint32_t fallback_days = 7;
};
struct GateSignalState {
    bool initialized = false;
    bool research_active[3] = {false, false, false};
    std::string research_keys[3];
    std::string queue_signature;
    std::map<std::string, double> stocks;
    bool popup = false;
    int open_events = 0;
    int fleet_count = 0;
    int planet_count = 0;
};
GateCfg g_gate_cfg;
std::map<uint32_t, GateSignalState> g_gate_state;
uint64_t g_gate_opportunities = 0;
uint64_t g_gate_opens = 0;
uint64_t g_gate_skips = 0;
uint64_t g_last_gate_open_day = 0;
bool g_gate_has_opened = false;
std::string g_last_gate_events = "[]";
std::string g_last_gate_json = "{}";
uint64_t g_last_opportunity_id = 0;
std::string g_episode_id = "0";

// Native AI trajectory & command coverage recorder.
bool g_traj_enabled = false;
std::string g_traj_file;
std::deque<std::string> g_traj_events;
uint64_t g_traj_seq = 0;
std::mutex g_traj_mu;
std::map<std::string, uint64_t> g_native_cmd_counts;
std::map<std::string, uint64_t> g_action_cmd_map;
uint64_t g_native_cmd_total = 0;
uint64_t g_native_cmd_suppressed = 0;
std::string g_capture_obs_json;
bool g_native_background = false;
std::mutex g_native_ctx_mu;
std::map<uint32_t, uint64_t> g_native_ctx_seen;

// Command vtable -> spec name cache (built lazily on the main thread).
bool g_vt_map_ready = false;
std::unordered_map<uint32_t, std::string> g_vt_name;
std::unordered_map<uint32_t, std::string> g_vt_class;

struct EnvCheckpoint {
    std::string episode_id;
    std::map<uint32_t, Cfg> cfg;
    GateCfg gate;
};
std::map<std::string, EnvCheckpoint> g_checkpoints;

std::mutex g_trace_mu;
std::deque<std::string> g_trace_events;
uint64_t g_trace_seq = 0;
std::atomic<bool> g_trace_on{false};
constexpr size_t TRACE_CAP = 65536;

std::atomic<int> g_hooks_ok{0};
std::atomic<bool> g_booted{false};

OrigProcessAI g_orig_process_ai = nullptr;
OrigParallel g_orig_update_parallel = nullptr;
OrigUnary g_orig_ccai_update = nullptr;
OrigUnary g_orig_daily = nullptr;
OrigUnary g_orig_weekly = nullptr;
OrigUnary g_orig_monthly = nullptr;
OrigUnary g_orig_yearly = nullptr;
OrigBinary g_orig_add_ai_cmd = nullptr;
OrigUnary g_orig_post_ai_cmds = nullptr;
OrigPost g_orig_post_cmd = nullptr;
OrigBinary g_orig_after_cmd = nullptr;
OrigUnary g_orig_unlock_tech = nullptr;
using OrigWarOnEnd = void (*)(void*, int);
OrigWarOnEnd g_orig_war_on_end = nullptr;
constexpr uintptr_t RVA_WAR_ON_END = 0x2141660UL;

void trace_event(const char* type, const std::string& fields) {
    if (!g_trace_on.load()) return;
    GameMeta m = read_gmeta();
    std::string ev = "{\"seq\":";
    {
        std::lock_guard<std::mutex> lk(g_trace_mu);
        uint64_t seq = ++g_trace_seq;
        ev += jnum((int64_t)seq);
        ev += ",\"type\":" + jesc(type);
        ev += ",\"day\":" + jnum(m.day);
        ev += ",\"tick_counter\":" + jnum(m.tick);
        ev += ",\"raw_date\":" + jnum(m.raw_date);
        if (!fields.empty()) ev += "," + fields;
        ev += "}";
        if (g_trace_events.size() >= TRACE_CAP) g_trace_events.pop_front();
        g_trace_events.push_back(std::move(ev));
    }
}

bool config_external_research(uint32_t cid) {
    std::lock_guard<std::mutex> lk(g_mu);
    auto it = g_cfg.find(cid);
    if (it == g_cfg.end()) return false;
    const Cfg& c = it->second;
    if (c.mode == "external") return true;
    if (c.mode != "hybrid") return false;
    return (c.domains & (DOMAIN_RESEARCH | DOMAIN_ALL)) != 0;
}

std::string mode_for_country(uint32_t cid, bool human_default) {
    std::lock_guard<std::mutex> lk(g_mu);
    auto it = g_cfg.find(cid);
    if (it != g_cfg.end()) return it->second.mode;
    return human_default ? "human" : "native";
}
uint32_t domains_for_country(uint32_t cid) {
    std::lock_guard<std::mutex> lk(g_mu);
    auto it = g_cfg.find(cid);
    return it == g_cfg.end() ? 0 : it->second.domains;
}

bool config_full_external(uint32_t cid) {
    std::lock_guard<std::mutex> lk(g_mu);
    auto it = g_cfg.find(cid);
    if (it == g_cfg.end()) return false;
    return it->second.mode == "external";
}
bool config_hybrid_research(uint32_t cid) {
    std::lock_guard<std::mutex> lk(g_mu);
    auto it = g_cfg.find(cid);
    if (it == g_cfg.end()) return false;
    const Cfg& c = it->second;
    if (c.mode != "hybrid") return false;
    return (c.domains & (DOMAIN_RESEARCH | DOMAIN_ALL)) != 0;
}

bool config_hybrid_fleet(uint32_t cid) {
    std::lock_guard<std::mutex> lk(g_mu);
    auto it = g_cfg.find(cid);
    if (it == g_cfg.end()) return false;
    const Cfg& c = it->second;
    if (c.mode != "hybrid") return false;
    return (c.domains & (DOMAIN_FLEET | DOMAIN_ALL)) != 0;
}
bool is_internal_ai_cmd_name(const std::string& n) {
    if (n.empty()) return true;  // unknown internal maintenance command: keep unless we can prove strategic
    if (n == "ai_add_strategy_command" || n == "ai_remove_diplo_action_command" ||
        n == "ai_set_nemesis_command" || n == "prepare_war_command" ||
        n == "set_stale_war_command" || n == "set_ai_robot_settings_command") return true;
    if (n.rfind("ai_", 0) == 0) return true;
    if (n.find("strategic") != std::string::npos) return true;
    return false;
}

std::string map_command_to_action(const std::string& n) {
    static const std::map<std::string, std::string> mp = {
        {"research_technology_command", "select_research"},
        {"cancel_research_technology_command", "cancel_research"},
        {"add_edict_command", "toggle_edict"},
        {"remove_edict_command", "toggle_edict"},
        {"set_council_agenda_command", "set_council_agenda"},
        {"activate_relic_command", "activate_relic"},
        {"activate_tradition_command", "adopt_tradition"},
        {"set_situation_approach_command", "set_situation_approach"},
        {"assign_leader_command", "assign_leader"},
        {"fleet_send_to_location", "move_fleet"},
        {"fleet_orbit_planet", "orbit_planet"},
        {"follow_command", "follow_fleet"},
        {"fleet_cancel_orders", "cancel_fleet_orders"},
        {"switch_fleet_stance_command", "set_fleet_stance"},
        {"build_orbital_station_order", "build_outpost"},
        {"market_buy_resource_command", "market_trade"},
        {"market_sell_resource_command", "market_trade"},
        {"add_monthly_trade_command", "set_monthly_trade"},
        {"remove_monthly_trade_command", "set_monthly_trade"},
        {"set_species_right_command", "set_species_rights"},
        {"create_species_mod_template_command", "create_species_template"},
        {"update_species_mod_template_command", "modify_species_template"},
        {"delete_species_mod_template_command", "delete_species_template"},
        {"enact_decision_planet_command", "enact_planetary_decision"},
        {"add_buildable_to_queue_command", "build_district/build_building"},
        {"remove_buildable_from_queue_command", "cancel_construction"},
        {"set_favorite_job_command", "set_job_priority"},
        {"change_job_priority_command", "set_job_workforce_limit"},
        {"increase_planetary_ascension_tier", "ascend_colony"},
        {"start_terraformation", "start_terraforming"},
        {"cancel_terraformation", "cancel_terraforming"},
        {"destroy_district_command", "demolish_district"},
        {"change_government", "change_civics"},
        {"survey_planet_order", "survey"},
        {"create_or_update_ship_design", "create_ship_design/update_ship_design"},
        {"remove_ship_design", "delete_ship_design"},
        {"start_species_mod_special_project", "apply_species_template"},
        {"set_colony_type_command", "set_colony_designation"},
        {"add_policy_command", "set_policy"},
        {"resettle_pop_command", "resettle_population"},
        {"research_anomaly_command", "research_anomaly"},
        {"research_special_project_command", "research_special_project"},
        {"fleet_fly_to_coordinates", "fly_fleet_to_coordinates"},
        {"merge_fleets_command", "merge_fleets"},
        {"set_fleet_ground_support_stance_command", "set_fleet_ground_support_stance"},
        {"hire_and_assign_leader", "hire_and_assign_leader"},
        {"colonize_planet_order", "colonize"},
        {"activate_ascension_perk_command", "activate_ascension_perk"},
        {"mia_command", "fleet_mia"},
    };
    auto it = mp.find(n);
    return it == mp.end() ? "" : it->second;
}

void ensure_vtable_map(uintptr_t base) {
    if (g_vt_map_ready) return;
    if (!valid_ptr(base)) return;
    g_vt_map_ready = true;
    for (uint32_t i = 0; i < lecmd::NSPECS; i++) {
        const lecmd::Spec& sp = lecmd::SPECS[i];
        if (!sp.factory) continue;
        uintptr_t ret = 0;
        if (le_bridge_invoke((uintptr_t)sp.factory, 0, 0, 0, 0, &ret) != 1) continue;
        if (!valid_ptr(ret)) continue;
        uint64_t vt = u64(ret);
        if (vt <= base) continue;
        uint32_t rva = (uint32_t)(vt - base);
        if (rva && g_vt_name.find(rva) == g_vt_name.end()) {
            g_vt_name[rva] = sp.name;
        }
    }
}

std::string cmd_name_for_vtable(uint32_t vt_rva) {
    if (vt_rva == 0x5223258u) return "ai_update_species_rights_command";
    if (vt_rva == 0x5229788u) return "overwrite_fleet_template_design_command";
    if (vt_rva == 0x5227F28u) return "research_anomaly_command";
    if (vt_rva == 0x52209B8u) return "research_special_project_command";
    auto it = g_vt_name.find(vt_rva);
    return it == g_vt_name.end() ? "" : it->second;
}

void traj_record(const char* type, const std::string& fields) {
    if (!g_traj_enabled) return;
    GameMeta m = read_gmeta();
    std::lock_guard<std::mutex> lk(g_traj_mu);
    uint64_t seq = ++g_traj_seq;
    std::string ev = "{\"seq\":" + jnum((int64_t)seq) + ",\"type\":" + jesc(type);
    ev += ",\"episode_id\":" + jesc(g_episode_id);
    ev += ",\"day\":" + jnum(m.day) + ",\"tick_counter\":" + jnum(m.tick);
    ev += ",\"raw_date\":" + jnum(m.raw_date);
    if (!fields.empty()) ev += "," + fields;
    ev += "}";
    if (g_traj_events.size() >= 65536) g_traj_events.pop_front();
    g_traj_events.push_back(ev);
    if (!g_traj_file.empty()) {
        FILE* fp = fopen(g_traj_file.c_str(), "a");
        if (fp) {
            fwrite(ev.data(), 1, ev.size(), fp);
            fputc('\n', fp);
            fclose(fp);
        }
    }
}


std::string build_observation_object(uint64_t base, uint32_t cid, const AiState& st, bool in_list);

std::string read_cmd_field_json(uintptr_t cmdp, const lecmd::Field& f) {
    if (f.is_str || f.size == 0) {
        std::string v = read_cstring_obj(cmdp + f.off);
        if (v.empty()) v = sstr(cmdp + f.off);
        return jesc(v);
    }
    uint8_t buf[8] = {0};
    uint32_t n = std::min<uint32_t>(f.size, 8);
    if (!rd(cmdp + f.off, buf, n)) return "0";
    uint64_t v = 0;
    memcpy(&v, buf, n);
    return jnum((int64_t)v);
}

std::string command_fields_json(uintptr_t cmdp, const std::string& cname) {
    if (!valid_ptr(cmdp) || cname.empty()) return "{}";
    const lecmd::Spec* sp = lecmd::find(cname.c_str());
    if (!sp || !sp->fields || sp->nfields == 0) return "{}";
    std::string o = "{";
    for (uint32_t i = 0; i < sp->nfields; i++) {
        if (i) o += ",";
        o += jesc(sp->fields[i].name) + ":" + read_cmd_field_json(cmdp, sp->fields[i]);
    }
    o += "}";
    return o;
}


const char* buildable_action_for_vtable(uintptr_t base, uintptr_t bp) {
    if (!valid_ptr(bp)) return "";
    uintptr_t vt = (uintptr_t)u64(bp);
    if (vt == base + 0x5216F40UL) return "build_district";
    if (vt == base + 0x5216908UL) return "build_building";
    if (vt == base + 0x5216D80UL) return "upgrade_building";
    if (vt == base + 0x5217100UL) return "set_district_zone";
    if (vt == base + 0x5261D98UL) return "recruit_planet_army";
    // Native buildable objects can use engine-specific subclasses; fall back to the
    // serialized buildable type key and the bid field (0xFFFFFFFF for new builds).
    uintptr_t typ = (uintptr_t)u64(bp + 8);
    if (!valid_ptr(typ)) return "";
    std::string key = sstr(typ + 0x20);
    uint32_t bid = u32(bp + 24);
    if (key.rfind("district_", 0) == 0) return "build_district";
    if (key.rfind("zone_", 0) == 0) return "set_district_zone";
    if (key.rfind("building_", 0) == 0)
        return bid == 0xFFFFFFFFU ? "build_building" : "upgrade_building";
    return "";
}

uint32_t planet_id_for_colony(uintptr_t base, uint32_t colony) {
    if (colony == 0xFFFFFFU) return INVALID_ID;
    auto pslots = scan_db(base, RVA_PLANET_DB, 131072);
    for (const auto& sl : pslots) {
        uintptr_t pl = sl.ptr;
        if ((u32(pl + 0xE0) & 0xFFFFFFU) == colony)
            return u32(pl + 0x18) & 0xFFFFFFU;
    }
    return INVALID_ID;
}

std::string buildable_params_json(uintptr_t base, uintptr_t bp) {
    if (!valid_ptr(bp)) return "{}";
    std::string act = buildable_action_for_vtable(base, bp);
    uintptr_t typ = (uintptr_t)u64(bp + 8);
    uint32_t colony = u32(bp + 16);
    uint32_t zone = u32(bp + 20);
    uint32_t bid = u32(bp + 24);
    std::string key = valid_ptr(typ) ? sstr(typ + 0x20) : "";
    uint32_t pid = planet_id_for_colony(base, colony);
    std::string o = "{";
    auto add_s = [&](const char* k, const std::string& v) {
        if (v.empty()) return;
        if (o.size() > 1) o += ",";
        o += std::string("\"") + k + "\":" + jesc(v);
    };
    auto add_n = [&](const char* k, int64_t v) {
        if (o.size() > 1) o += ",";
        o += std::string("\"") + k + "\":" + jnum(v);
    };
    if (act == "build_district") {
        add_n("planet_id", (int64_t)pid);
        add_s("district_key", key);
    } else if (act == "build_building") {
        add_n("planet_id", (int64_t)pid);
        add_s("building_key", key);
        add_n("zone_id", zone == 0xFFFFFFFFU ? -1 : (int64_t)zone);
    } else if (act == "upgrade_building") {
        add_n("planet_id", (int64_t)pid);
        add_n("building_id", (int64_t)bid);
        add_s("upgrade_to_key", key);
    } else if (act == "set_district_zone") {
        add_n("planet_id", (int64_t)pid);
        add_n("district_id", (int64_t)zone);
        add_n("slot", (int64_t)i32(bp + 24));
        add_s("zone_key", key);
    } else if (act == "recruit_planet_army") {
        uint32_t col = u32(bp + 24);
        uint32_t ppid = planet_id_for_colony(base, col);
        uint32_t sp = u32(bp + 16);
        add_n("planet_id", (int64_t)ppid);
        add_s("army_key", key);
        if (sp != 0xFFFFFFFFU) add_n("species_id", (int64_t)(sp & 0xFFFFFFU));
    } else {
        return "{}";
    }
    o += "}";
    return o;
}

int research_area_for_tech_key(uintptr_t base, uint32_t cid, const std::string& key,
                               bool active_only);

std::vector<uint32_t> read_cmd_ref_array(uintptr_t cmdp, uint32_t data_off, uint32_t count_off,
                                         uint32_t max_n = 256) {
    std::vector<uint32_t> out;
    uintptr_t data = (uintptr_t)u64(cmdp + data_off);
    uint32_t n = u32(cmdp + count_off);
    if (!valid_ptr(data) || n == 0 || n > max_n) return out;
    std::vector<uint8_t> raw((size_t)n * 4);
    if (!rd(data, raw.data(), raw.size())) return out;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t v = 0;
        memcpy(&v, raw.data() + (size_t)i * 4, 4);
        v &= 0xFFFFFFU;
        if (v != 0xFFFFFFU) out.push_back(v);
    }
    return out;
}

// Decode a CQueueFleetOrderCommand / CQueueFleetsOrderCommand into the semantic
// Action + params of the embedded CFleetOrder subclass.
bool decode_fleet_order_cmd(uintptr_t base, uintptr_t cmdp, const std::string& cname,
                            std::string& out_action, std::string& out_params,
                            uint32_t* out_order_vt = nullptr) {
    uintptr_t op = 0;
    std::vector<uint32_t> fleets;
    uint32_t queue_mode = 0;
    if (cname == "queue_fleet_order_command") {
        uint32_t fid = u32(cmdp + 36) & 0xFFFFFFU;
        if (fid != 0xFFFFFFU) fleets.push_back(fid);
        op = (uintptr_t)u64(cmdp + 40);
        queue_mode = u32(cmdp + 28);
    } else if (cname == "queue_fleets_order_command") {
        fleets = read_cmd_ref_array(cmdp, 40, 52);
        op = (uintptr_t)u64(cmdp + 64);
        queue_mode = u8(cmdp + 28);
    } else {
        return false;
    }
    if (!valid_ptr(op) || fleets.empty()) return false;
    uint32_t vt = (uint32_t)((uint64_t)u64(op) - (uint64_t)base);
    if (out_order_vt) *out_order_vt = vt;
    // EQueueMode 2 replaces existing orders (queue=0); 0/1 append.
    uint32_t qbool = (queue_mode == 2) ? 0 : 1;
    std::string kv;
    auto put_str = [&](const char* k, const std::string& v) {
        if (!kv.empty()) kv += ",";
        kv += std::string("\"") + k + "\":" + jesc(v);
    };
    auto put_num = [&](const char* k, int64_t v) {
        if (!kv.empty()) kv += ",";
        kv += std::string("\"") + k + "\":" + jnum(v);
    };
    auto add = [&](const char* k, const std::string& v) {
        if (!kv.empty()) kv += ",";
        kv += std::string("\"") + k + "\":" + v;
    };
    auto fleet_one = [&]() -> int64_t {
        return (int64_t)fleets[0];
    };
    std::string act;
    switch (vt) {
        case 0x5267F00u: {  // CReturnFleetOrder
            act = "return_fleet";
            std::string arr = "[";
            for (size_t i = 0; i < fleets.size(); i++) {
                if (i) arr += ",";
                arr += jnum((int64_t)fleets[i]);
            }
            arr += "]";
            add("fleet_ids", arr);
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526EA60u: {  // CMoveToSystemPointFleetOrder
            // coordinate at order+0x28: x +0x30, y +0x38, origin +0x48
            int64_t x = i64(op + 48), y = i64(op + 56);
            uint32_t sid = u32(op + 72) & 0xFFFFFFU;
            if (sid == 0xFFFFFFU) return false;
            act = "fly_fleet_to_coordinates";
            put_num("fleet_id", fleet_one());
            put_num("system_id", (int64_t)sid);
            put_num("x", x);
            put_num("y", y);
            put_num("queue", (int64_t)qbool);
            put_num("queue_to_front", 0);
            break;
        }
        case 0x526EBD0u: {  // COrbitPlanetFleetOrder
            uint32_t id = u32(op + 40) & 0xFFFFFFU;
            uint8_t type = u8(op + 44);
            if (type != 1 || id == 0xFFFFFFU) return false;
            act = "orbit_planet";
            put_num("fleet_id", fleet_one());
            put_num("planet_id", (int64_t)id);
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526F020u: {  // CColonizePlanetFleetOrder
            uint32_t pid = u32(op + 36) & 0xFFFFFFU;
            if (pid == 0xFFFFFFU) return false;
            act = "colonize";
            put_num("fleet_id", fleet_one());
            put_num("planet_id", (int64_t)pid);
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526F300u: {  // CResearchAnomalyFleetOrder
            uint32_t pid = u32(op + 36) & 0xFFFFFFU;
            if (pid == 0xFFFFFFU) return false;
            act = "research_anomaly";
            put_num("fleet_id", fleet_one());
            put_num("planet_id", (int64_t)pid);
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526F190u: {  // CSurveyDepositHolderFleetOrder
            uint32_t type = u32(op + 48);
            uint32_t id = u32(op + 52) & 0xFFFFFFU;
            if (id == 0xFFFFFFU) return false;
            act = "survey";
            put_num("fleet_id", fleet_one());
            if (type == 3) {
                put_num("system_id", (int64_t)id);
                put_num("planet_id", -1);
            } else {
                put_num("system_id", -1);
                put_num("planet_id", (int64_t)id);
            }
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526F470u: {  // CCollectDataFleetOrder
            int32_t project = i32(op + 36);
            if (project < 0) return false;
            act = "collect_data";
            put_num("fleet_id", fleet_one());
            put_num("project_id", (int64_t)project);
            put_num("system_id", -1);
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526FA30u: {  // CFollowFleetOrder
            uint32_t tf = u32(op + 36) & 0xFFFFFFU;
            if (tf == 0xFFFFFFU) return false;
            act = "follow_fleet";
            put_num("fleet_id", fleet_one());
            put_num("target_fleet_id", (int64_t)tf);
            put_num("attack", (int64_t)(u8(op + 80) ? 1 : 0));
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526FBA0u: {  // CLandArmiesFleetOrder
            uint32_t col = u32(op + 36) & 0xFFFFFFU;
            uint32_t pid = planet_id_for_colony(base, col);
            if (pid == INVALID_ID) return false;
            act = "land_armies";
            put_num("fleet_id", fleet_one());
            put_num("planet_id", (int64_t)pid);
            put_num("queue", (int64_t)qbool);
            break;
        }
        case 0x526FD10u: {  // CMergeFleetOrder
            uint32_t target = u32(op + 36) & 0xFFFFFFU;
            if (target == 0xFFFFFFU) return false;
            std::vector<uint32_t> ids;
            ids.push_back(target);
            for (uint32_t f : fleets)
                if (f != target) ids.push_back(f);
            act = "merge_fleets";
            std::string arr = "[";
            for (size_t i = 0; i < ids.size(); i++) {
                if (i) arr += ",";
                arr += jnum((int64_t)ids[i]);
            }
            arr += "]";
            add("fleet_ids", arr);
            put_num("mia_reinforce", 0);
            put_num("cancel_orders", 0);
            break;
        }
        default:
            return false;
    }
    out_action = act;
    out_params = kv.empty() ? "{}" : "{" + kv + "}";
    return true;
}

std::string command_params_json(uintptr_t base, uintptr_t cmdp, const std::string& cname) {
    if (!valid_ptr(cmdp)) return "{}";
    auto ref_low = [&](uint32_t off) -> uint32_t {
        uint32_t v = u32(cmdp + off);
        return v & 0xFFFFFFU;
    };
    auto key_from_ptr = [&](uintptr_t ptr, uint32_t off) -> std::string {
        return valid_ptr(ptr) ? sstr(ptr + off) : "";
    };
    std::string kv = "";
    auto put_str = [&](const char* k, const std::string& v) {
        if (!kv.empty()) kv += ",";
        kv += std::string("\"") + k + "\":" + jesc(v);
    };
    auto put_num = [&](const char* k, int64_t v) {
        if (!kv.empty()) kv += ",";
        kv += std::string("\"") + k + "\":" + jnum(v);
    };
    if (cname == "add_edict_command" || cname == "remove_edict_command") {
        put_str("edict_key", read_cstring_obj(cmdp + 32));
        put_num("enabled", cname == "add_edict_command" ? 1 : 0);
    } else if (cname == "set_council_agenda_command") {
        put_str("agenda_key", read_cstring_obj(cmdp + 32));
    } else if (cname == "activate_relic_command") {
        put_str("relic_key", read_cstring_obj(cmdp + 32));
    } else if (cname == "research_technology_command" ||
               cname == "cancel_research_technology_command") {
        uintptr_t tp = (uintptr_t)u64(cmdp + 32);
        std::string tk = key_from_ptr(tp, 0x20);
        if (!tk.empty()) put_str("tech_key", tk);
        uint32_t cid = u32(cmdp + 28) & 0xFFFFFFU;
        int area = research_area_for_tech_key(base, cid, tk,
                                              cname == "cancel_research_technology_command");
        if (area < 0) area = research_area_for_tech_key(base, cid, tk, false);
        if (area >= 0) put_num("area", (int64_t)area);
    } else if (cname == "market_buy_resource_command" ||
               cname == "market_sell_resource_command") {
        uintptr_t rp = (uintptr_t)u64(cmdp + 40);
        std::string rk = key_from_ptr(rp, 0x30);
        if (!rk.empty()) put_str("resource", rk);
        put_str("action", cname == "market_buy_resource_command" ? "buy" : "sell");
        int32_t mult = i32(cmdp + 56);
        if (mult < 1) mult = 1;
        put_num("units", (int64_t)mult * 100);
    } else if (cname == "change_job_priority_command") {
        uint64_t amount = u64(cmdp + 40);
        put_num("limit", (int64_t)(amount / 100000ULL));
        uint32_t jh = u32(cmdp + 32) & 0xFFFFFFU;
        put_num("job_handle", (int64_t)jh);
        uintptr_t pj = slot_obj(base, 0x5733A80, jh);
        if (valid_ptr(pj)) {
            uintptr_t tp = (uintptr_t)u64(pj + 0x18);
            std::string jk = valid_ptr(tp) ? sstr(tp + 0x20) : "";
            if (!jk.empty()) put_str("job_key", jk);
            uint32_t cid = u32(cmdp + 28) & 0xFFFFFFU;
            auto pslots = scan_db(base, RVA_PLANET_DB, 131072);
            bool found_planet = false;
            for (const auto& sl : pslots) {
                uintptr_t pl = sl.ptr;
                if ((u32(pl + 0xD0) & 0xFFFFFFU) != cid) continue;
                uint32_t colony = u32(pl + 0xE0) & 0xFFFFFFU;
                if (colony == 0xFFFFFFU) continue;
                uintptr_t cobj = colony_obj(base, colony);
                if (!valid_ptr(cobj)) continue;
                uintptr_t jdata = (uintptr_t)u64(cobj + 0x38);
                uint32_t jn = u32(cobj + 0x44);
                if (!valid_ptr(jdata) || jn == 0 || jn >= 256) continue;
                std::vector<uint8_t> rb((size_t)jn * 4);
                if (!rd(jdata, rb.data(), rb.size())) continue;
                for (uint32_t i = 0; i < jn; i++) {
                    uint32_t hh = 0;
                    memcpy(&hh, rb.data() + (size_t)i * 4, 4);
                    if ((hh & 0xFFFFFFU) == jh) {
                        put_num("planet_id", (int64_t)(u32(pl + 0x18) & 0xFFFFFFU));
                        found_planet = true;
                        break;
                    }
                }
                if (found_planet) break;
            }
        }
    } else if (cname == "assign_leader_command") {
        put_num("leader_id", (int64_t)ref_low(28));
        put_num("assignment_type", (int64_t)u8(cmdp + 32));
        put_num("target_id", (int64_t)u32(cmdp + 40));
    } else if (cname == "fleet_send_to_location") {
        put_num("fleet_id", (int64_t)ref_low(28));
        put_num("system_id", (int64_t)(u32(cmdp + 32 + 0x20) & 0xFFFFFFU));
        put_num("queue", (int64_t)u8(cmdp + 72));
    } else if (cname == "fleet_orbit_planet") {
        put_num("fleet_id", (int64_t)ref_low(28));
        put_num("planet_id", (int64_t)(u32(cmdp + 32) & 0xFFFFFFU));
        put_num("queue", (int64_t)u8(cmdp + 56));
    } else if (cname == "follow_command") {
        put_num("fleet_id", (int64_t)ref_low(28));
        put_num("target_fleet_id", (int64_t)ref_low(32));
        put_num("attack", (int64_t)(u8(cmdp + 36) ? 1 : 0));
        put_num("queue", (int64_t)(u8(cmdp + 38) ? 1 : 0));
    } else if (cname == "switch_fleet_stance_command") {
        put_num("fleet_id", (int64_t)ref_low(28));
        static const char* stances[] = {"passive", "aggressive", "evasive"};
        uint8_t idx = u8(cmdp + 32);
        put_str("stance", idx < 3 ? stances[idx] : "passive");
    } else if (cname == "survey_planet_order") {
        put_num("fleet_id", (int64_t)ref_low(28));
        uint32_t htype = u32(cmdp + 40);
        uint32_t hid = u32(cmdp + 44) & 0xFFFFFFU;
        uint32_t galobj = ref_low(48);
        if (galobj != 0xFFFFFFU) {
            put_num("system_id", (int64_t)galobj);
            put_num("planet_id", -1);
        } else if (htype != 3 && hid != 0xFFFFFFU) {
            put_num("planet_id", (int64_t)hid);
            put_num("system_id", -1);
        } else {
            put_num("system_id", -1);
            put_num("planet_id", -1);
        }
        put_num("queue", (int64_t)u8(cmdp + 52));
    } else if (cname == "cancel_terraformation") {
        put_num("planet_id", (int64_t)ref_low(28));
    } else if (cname == "start_terraformation") {
        put_num("planet_id", (int64_t)ref_low(28));
        put_num("link_index", (int64_t)i32(cmdp + 32));
    } else if (cname == "increase_planetary_ascension_tier") {
        put_num("colony_id", (int64_t)ref_low(28));
    } else if (cname == "remove_buildable_from_queue_command") {
        put_num("item_id", (int64_t)ref_low(32));
    } else if (cname == "add_buildable_to_queue_command") {
        uintptr_t bp = (uintptr_t)u64(cmdp + 32);
        std::string extra = buildable_params_json(base, bp);
        if (extra.size() > 2) {
            if (!kv.empty()) kv += ",";
            kv += extra.substr(1, extra.size() - 2);
        }
    } else if (cname == "set_colony_type_command") {
        uint32_t col = ref_low(28);
        put_num("colony_id", (int64_t)col);
        uintptr_t dp = (uintptr_t)u64(cmdp + 40);
        std::string dk = key_from_ptr(dp, 0x20);
        if (!dk.empty()) put_str("designation_key", dk);
        auto pslots = scan_db(base, RVA_PLANET_DB, 131072);
        for (const auto& sl : pslots) {
            uintptr_t pl = sl.ptr;
            if ((u32(pl + 0xE0) & 0xFFFFFFU) != col) continue;
            put_num("planet_id", (int64_t)(u32(pl + 0x18) & 0xFFFFFFU));
            break;
        }
    } else if (cname == "resettle_pop_command") {
        put_num("pop_id", (int64_t)ref_low(28));
        uint32_t colony = ref_low(32);
        uint32_t pid = planet_id_for_colony(base, colony);
        if (pid != INVALID_ID) put_num("target_planet_id", (int64_t)pid);
    } else if (cname == "research_anomaly_command") {
        put_num("fleet_id", (int64_t)ref_low(28));
        put_num("planet_id", (int64_t)ref_low(32));
        put_num("queue", (int64_t)(u32(cmdp + 36) == 2 ? 0 : 1));
    } else if (cname == "research_special_project_command") {
        put_num("project_id", (int64_t)u32(cmdp + 32));
    } else if (cname == "fleet_fly_to_coordinates") {
        put_num("fleet_id", (int64_t)ref_low(28));
        put_num("system_id", (int64_t)(u32(cmdp + 64) & 0xFFFFFFU));
        put_num("x", i64(cmdp + 40));
        put_num("y", i64(cmdp + 48));
        put_num("queue", (int64_t)u8(cmdp + 72));
        put_num("queue_to_front", (int64_t)u8(cmdp + 73));
    } else if (cname == "merge_fleets_command") {
        auto ids = read_cmd_ref_array(cmdp, 40, 52);
        std::string arr = "[";
        for (size_t i = 0; i < ids.size(); i++) {
            if (i) arr += ",";
            arr += jnum((int64_t)ids[i]);
        }
        arr += "]";
        if (!kv.empty()) kv += ",";
        kv += "\"fleet_ids\":" + arr;
        put_num("mia_reinforce", (int64_t)u8(cmdp + 56));
        put_num("cancel_orders", (int64_t)u8(cmdp + 57));
    } else if (cname == "set_fleet_ground_support_stance_command") {
        put_num("fleet_id", (int64_t)ref_low(28));
        std::string sk = key_from_ptr((uintptr_t)u64(cmdp + 32), 0x20);
        if (!sk.empty()) put_str("stance_key", sk);
    } else if (cname == "hire_and_assign_leader") {
        put_num("leader_id", (int64_t)ref_low(32));
        put_num("assignment_type", (int64_t)u8(cmdp + 36));
        put_num("target_id", (int64_t)(u32(cmdp + 44) & 0xFFFFFFU));
        put_num("reset_cooldown", (int64_t)(u8(cmdp + 52) ? 1 : 0));
    } else if (cname == "colonize_planet_order") {
        put_num("fleet_id", (int64_t)ref_low(28));
        put_num("planet_id", (int64_t)ref_low(32));
        put_num("queue", (int64_t)u8(cmdp + 36));
    } else if (cname == "activate_ascension_perk_command") {
        std::string pk = key_from_ptr((uintptr_t)u64(cmdp + 32), 0x20);
        if (!pk.empty()) put_str("perk_key", pk);
    } else if (cname == "mia_command") {
        auto ids = read_cmd_ref_array(cmdp, 40, 52);
        std::string arr = "[";
        for (size_t i = 0; i < ids.size(); i++) {
            if (i) arr += ",";
            arr += jnum((int64_t)ids[i]);
        }
        arr += "]";
        if (!kv.empty()) kv += ",";
        kv += "\"fleet_ids\":" + arr;
        uint32_t mt = u32(cmdp + 56);
        put_str("type", mt == 0 ? "emergency_ftl" : (mt == 1 ? "return_home" : "return_home"));
    } else if (cname == "build_orbital_station_order") {
        put_num("fleet_id", (int64_t)ref_low(28));
        uint32_t galobj = ref_low(48);
        uint32_t sid = 0xFFFFFFU;
        if (galobj != 0xFFFFFFU) {
            sid = galobj;
        } else {
            uint32_t htype = u32(cmdp + 40);
            uint32_t hid = u32(cmdp + 44) & 0xFFFFFFU;
            if (htype == 3) sid = hid;
            else if (hid != 0xFFFFFFU) {
                uintptr_t pp = planet_ptr(base, hid);
                if (valid_ptr(pp)) sid = u32(pp + 0x50) & 0xFFFFFFU;
            }
        }
        if (sid != 0xFFFFFFU) put_num("system_id", (int64_t)sid);
        put_num("queue", (int64_t)u8(cmdp + 53));
    } else if (cname == "activate_tradition_command") {
        std::string tk = key_from_ptr((uintptr_t)u64(cmdp + 32), 0x20);
        if (!tk.empty()) put_str("tradition_key", tk);
    } else if (cname == "enact_decision_planet_command") {
        std::string dk = key_from_ptr((uintptr_t)u64(cmdp + 32), 0x20);
        if (!dk.empty()) put_str("decision_key", dk);
        put_num("planet_id", (int64_t)(u32(cmdp + 40) & 0xFFFFFFU));
    } else if (cname == "add_policy_command") {
        uintptr_t gp = (uintptr_t)u64(cmdp + 32);
        uintptr_t op = (uintptr_t)u64(cmdp + 40);
        std::string pk = key_from_ptr(gp, 0x20);
        std::string ok = key_from_ptr(op, 0x20);
        if (!pk.empty()) put_str("policy_key", pk);
        if (!ok.empty()) put_str("option_key", ok);
    }
    if (kv.empty()) return "{}";
    return "{" + kv + "}";
}

void native_context_mark(uint32_t cid) {
    if (!g_native_background || !g_traj_enabled) return;
    std::lock_guard<std::mutex> lk(g_native_ctx_mu);
    g_native_ctx_seen[cid]++;
}

void record_native_background_contexts() {
    if (!g_native_background || !g_traj_enabled) return;
    std::map<uint32_t, uint64_t> marked;
    {
        std::lock_guard<std::mutex> lk(g_native_ctx_mu);
        marked.swap(g_native_ctx_seen);
    }
    if (marked.empty()) return;
    GameMeta m = read_gmeta();
    if (!m.in_game) return;
    for (const auto& kv : marked) {
        uint32_t cid = kv.first;
        uint32_t raw = 0;
        uintptr_t cptr = find_country((uintptr_t)m.base, cid, &raw);
        if (!valid_ptr(cptr)) continue;
        AiState st = read_ai_state(m.base, cid);
        std::string obs = build_observation_object(m.base, cid, st, false);
        std::string fields = "\"country_id\":" + jnum(cid) +
            ",\"command_count\":" + jnum((int64_t)kv.second) +
            ",\"context_kind\":\"native_update\",\"observation\":" + obs;
        traj_record("native_context", fields);
    }
}

// ---- research observation / mask ------------------------------------------
struct Candidate {
    std::string key;
    uint32_t tier = 0;
    uint64_t cost = 0;
    uintptr_t ptr = 0;
};
struct AreaObs {
    int area = 0;
    std::string name;
    bool active = false;
    std::string current_key;
    uint32_t cur_tier = 0;
    uint64_t cur_cost = 0;
    uintptr_t current_ptr = 0;
    std::vector<Candidate> candidates;
};

std::vector<AreaObs> read_research_obs(uintptr_t cptr) {
    static const char* area_names[3] = {"physics", "society", "engineering"};
    std::vector<AreaObs> out;
    if (!valid_ptr(cptr)) return out;
    uintptr_t tb = cptr + 0x15E0;
    for (int a = 0; a < 3; a++) {
        AreaObs o;
        o.area = a;
        o.name = area_names[a];
        uintptr_t q = (uintptr_t)u64(tb + 0x50 + (uintptr_t)a * 0x18);
        uint32_t qc = u32(tb + 0x5C + (uintptr_t)a * 0x18);
        if (valid_ptr(q) && qc > 0 && qc < 64) {
            uintptr_t t = (uintptr_t)u64(q + 0x18);
            if (valid_ptr(t)) {
                std::string k = sstr(t + 0x20);
                if (k.rfind("tech_", 0) == 0) {
                    o.active = true;
                    o.current_key = k;
                    o.current_ptr = t;
                    o.cur_tier = u32(t + 0x60);
                    o.cur_cost = u64(t + 0x68) / 50000ULL;
                }
            }
        }
        uintptr_t caddr = tb + 0x108 + (uintptr_t)a * 0x18;
        uintptr_t cd = (uintptr_t)u64(caddr + 0x08);
        uint32_t cc = u32(caddr + 0x14);
        if (valid_ptr(cd) && cc > 0 && cc < 64) {
            for (uint32_t i = 0; i < cc; i++) {
                uintptr_t t = (uintptr_t)u64(cd + (uintptr_t)i * 8);
                if (!valid_ptr(t)) continue;
                std::string k = sstr(t + 0x20);
                if (k.rfind("tech_", 0) != 0) continue;
                Candidate c;
                c.key = k;
                c.tier = u32(t + 0x60);
                c.cost = u64(t + 0x68) / 50000ULL;
                c.ptr = t;
                o.candidates.push_back(std::move(c));
            }
        }
        out.push_back(std::move(o));
    }
    return out;
}

int research_area_for_tech_key(uintptr_t base, uint32_t cid, const std::string& key,
                               bool active_only) {
    if (key.empty()) return -1;
    uint32_t raw = 0;
    uintptr_t cptr = find_country(base, cid, &raw);
    if (!valid_ptr(cptr)) return -1;
    auto areas = read_research_obs(cptr);
    for (const auto& a : areas) {
        if (a.active && a.current_key == key) return a.area;
        if (!active_only) {
            for (const auto& c : a.candidates)
                if (c.key == key) return a.area;
        }
    }
    return -1;
}

std::string resource_json(uintptr_t cptr) {
    static const char* want[] = {"energy", "minerals", "food", "consumer_goods", "alloys",
                                 "influence", "unity", "physics_research",
                                 "society_research", "engineering_research"};
    std::vector<double> stocks;
    if (!read_country_stocks(cptr, stocks)) return "{}";
    uintptr_t base = le_bridge_base();
    std::vector<std::string> names = resource_names((uintptr_t)base);
    std::unordered_map<std::string, std::pair<int, double>> picked;
    for (const char* wn : want) picked[wn] = {-1, 0.0};
    for (size_t i = 0; i < names.size() && i < stocks.size(); i++) {
        auto it = picked.find(names[i]);
        if (it != picked.end()) it->second = {(int)i, stocks[i]};
    }
    std::string o = "{";
    bool first = true;
    for (const char* wn : want) {
        auto& pv = picked[wn];
        if (pv.first < 0) continue;
        if (!first) o += ",";
        first = false;
        char buf[64];
        snprintf(buf, sizeof buf, "%.2f", pv.second);
        o += jesc(wn) + ":" + buf;
    }
    o += "}";
    return o;
}

std::string mask_json(const std::vector<AreaObs>& areas) {
    std::string m = "{\"domain\":\"research\",\"areas\":[";
    for (size_t i = 0; i < areas.size(); i++) {
        const AreaObs& a = areas[i];
        if (i) m += ",";
        m += "{\"area\":" + jnum(a.area) + ",\"area_name\":" + jesc(a.name);
        m += ",\"active\":" + jbool(a.active);
        m += ",\"current_tech_key\":" + jesc(a.current_key);
        m += ",\"can_select\":" + jbool(!a.active && !a.candidates.empty());
        m += ",\"can_cancel\":" + jbool(a.active);
        m += ",\"candidates\":[";
        for (size_t k = 0; k < a.candidates.size(); k++) {
            if (k) m += ",";
            m += jesc(a.candidates[k].key);
        }
        m += "]}";
    }
    m += "],\"legal_actions\":[";
    bool first = true;
    for (const AreaObs& a : areas) {
        if (a.active) {
            if (!first) m += ",";
            first = false;
            m += "{\"action\":\"cancel_research\",\"area\":" + jnum(a.area) +
                 ",\"legal\":true}";
        } else {
            for (const Candidate& c : a.candidates) {
                if (!first) m += ",";
                first = false;
                m += "{\"action\":\"select_research\",\"area\":" + jnum(a.area) +
                     ",\"tech_key\":" + jesc(c.key) + ",\"legal\":true}";
            }
        }
    }
    m += "]}";
    return m;
}

std::string research_json(const std::vector<AreaObs>& areas) {
    std::string o = "{";
    for (size_t i = 0; i < areas.size(); i++) {
        const AreaObs& a = areas[i];
        if (i) o += ",";
        o += jesc(a.name) + ":{\"area\":" + jnum(a.area);
        o += ",\"current\":{\"is_researching\":" + jbool(a.active) +
             ",\"key\":" + jesc(a.current_key) +
             ",\"tier\":" + jnum(a.cur_tier) +
             ",\"cost\":" + jnum((int64_t)a.cur_cost) + "}";
        o += ",\"candidates\":[";
        for (size_t k = 0; k < a.candidates.size(); k++) {
            if (k) o += ",";
            const Candidate& c = a.candidates[k];
            o += "{\"key\":" + jesc(c.key) + ",\"tier\":" + jnum(c.tier) +
                 ",\"cost\":" + jnum((int64_t)c.cost) + "}";
        }
        o += "]}";
    }
    o += "}";
    return o;
}

std::string gate_fields_inner(const AiState& s, bool in_list) {
    std::string o = "\"country_id\":" + jnum(s.cid);
    o += ",\"is_player\":" + jbool(s.is_player);
    o += ",\"human_flag\":" + jbool(s.human_flag);
    o += ",\"ai_ptr\":" + jptr(s.ai);
    o += ",\"in_update_list\":" + jbool(in_list);
    o += ",\"started\":" + jnum(s.started);
    o += ",\"strategic_data\":" + jnum(s.strat);
    o += ",\"flags\":" + jnum(s.flags);
    o += ",\"weekly_counter\":" + jnum(s.weekly);
    o += ",\"monthly_counter\":" + jnum(s.monthly);
    o += ",\"yearly_counter\":" + jnum(s.yearly);
    o += ",\"queued_commands\":" + jnum(s.qcount);
    o += ",\"gate_probe\":" + jesc(s.gate);
    return o;
}
std::string gate_fields(const AiState& s, bool in_list) {
    return "{" + gate_fields_inner(s, in_list) + "}";
}

bool parse_id_list(const char* key, const J* j, std::vector<uint32_t>& out) {
    const J* arr = j ? j->get(key) : nullptr;
    if (!arr || arr->t != J::ARR) return false;
    for (const J& v : arr->arr) {
        if (v.t == J::NUM && v.iv >= 0 && v.iv < 0x1000000) out.push_back((uint32_t)v.iv);
    }
    return true;
}

bool parse_country_list(const J* j, std::vector<uint32_t>& out) {
    return parse_id_list("country_ids", j, out);
}


// ---- native-AI-aligned empire observation provider ------------
// Separate from MCP player-facing reads and from OP_SNAPSHOT (full debug world).
struct ObsQueueItem {
    uint32_t item_id = 0;
    std::string key, type;
    int64_t progress = 0, total = 0;
    uint32_t remaining_days = 0;
};
struct ObsJob {
    std::string key;
    int64_t workforce = 0, max_workforce = 0, limit = 0;
    bool favorite = false;
    int64_t automated_workforce_limit = 0, max_automated_workforce_limit = 0;
};
struct ObsBuilding {
    uint32_t building_id = 0, slot = 0;
    std::string key;
    int32_t level = 1;
    bool ruined = false, disabled = false, pending_destroy = false;
};
struct ObsPopGroup {
    uint32_t pop_group_id = 0, species_id = INVALID_ID;
    std::string species_key, category_key, main_ethic;
    int32_t stratum_rank = 0;
    double count = 0;
    uint32_t flags = 0;
    bool enslaved = false;
};
struct ObsZone {
    uint32_t zone_id = 0;
    std::string key;
    std::vector<std::string> buildings;
    std::vector<uint32_t> building_ids;
    std::vector<ObsBuilding> building_details;
};
struct ObsPlanet {
    uint32_t planet_id = 0, colony_id = INVALID_ID, system_id = INVALID_ID;
    std::string name_key, class_key;
    int32_t size = 0;
    double pops = 0, stability = 0, crime = 0, free_housing = 0, free_amenities = 0,
           employable = 0, unemployed = 0, civilian = 0;
    uint32_t districts = 0, governor_id = INVALID_ID;
    std::vector<ObsJob> jobs;
    std::vector<ObsPopGroup> pop_groups;
    std::vector<ObsZone> zones;
    std::vector<std::string> district_keys;
    std::vector<int64_t> district_levels;
    std::vector<uint32_t> district_ids;
    std::string designation_key;
    std::vector<ObsQueueItem> queue;
};
struct ObsWorldPlanet {
    uint32_t planet_id = 0, system_id = INVALID_ID, owner_id = INVALID_ID,
             colony_id = INVALID_ID;
    std::string name_key, class_key, anomaly_key;
    int32_t size = 0;
};
struct ObsCombatShipCount {
    std::string ship_class;
    int32_t count = 0;
};
struct ObsCombatFleetStat {
    int32_t fleet_id = -1;
    uint32_t class_id = 0;
    uint32_t owner_id = INVALID_ID;
    std::string owner_name, fleet_name;
    std::vector<ObsCombatShipCount> lost, roster;
};
struct ObsCombatDamageRow {
    int32_t fleet_index = -1;
    double v[6] = {0, 0, 0, 0, 0, 0};
};
struct ObsCombatHitRow {
    int32_t fleet_index = -1;
    int32_t hits = 0, misses = 0, evades = 0;
};
struct ObsCombatTargetRow {
    int32_t fleet_index = -1;
    int32_t a = 0, b = 0;
};
struct ObsCombatStats {
    bool present = false;
    int32_t date = 0;
    uint32_t end_reason = 5;
    bool has_own = false;
    ObsCombatFleetStat own;
    std::vector<ObsCombatFleetStat> fleets;
    std::vector<ObsCombatDamageRow> dmg_out, dmg_in;
    std::vector<ObsCombatHitRow> hits_out, hits_in;
    std::vector<ObsCombatTargetRow> tgt_out, tgt_in;
};
struct ObsShip {
    uint32_t ship_id = 0;
    uint32_t design_id = INVALID_ID;
};
struct ObsOrderInfo {
    std::string type;
    uint32_t vtable_rva = 0, type_id = 0;
    int64_t ref_id = -1, aux = -1;
    bool executing = false;
};
struct ObsFleet {
    uint32_t fleet_id = 0, ship_count = 0, template_id = INVALID_ID;
    uint32_t owner_id = INVALID_ID, system_id = INVALID_ID;
    uint8_t class_id = 0;
    std::string class_key, name_key;
    double military_power = 0;
    int stance = -1;
    bool is_own = true;
    bool hostile = false, at_war = false, has_communications = false;
    bool in_combat = false;
    // In-system kinematics and P1 fleet flags.  The coordinate block is the same
    // CCelestialCoordinate layout the per-ship reader uses (x@+8, y@+0x10, z@+0x18,
    // origin ref@+0x20, fixed point 1/100000); fleet+0x580 holds it directly.
    bool has_coord = false;
    double x = 0, y = 0, z = 0;
    uint32_t coord_origin = INVALID_ID;
    bool in_ftl = false;
    bool cloaked = false;
    bool has_jump_drive = false;
    double jump_range = 0;
    bool jump_ready_known = false, jump_ready = false;
    bool can_cancel_known = false, can_cancel_orders = false;
    bool order_fields_known = false;
    uint32_t order_count = 0;
    std::vector<ObsOrderInfo> orders;
    // Ship-level roster, own fleets only.  Foreign fleets stay aggregate so the
    // observation cannot leak more than the native AI's fleet intel does.
    std::vector<ObsShip> ships;
    ObsCombatStats combat;
};

std::string pdx_cstr(uintptr_t addr) {
    uintptr_t data = (uintptr_t)u64(addr + 0x10);
    uint64_t n = u64(addr + 0x18);
    if (!valid_ptr(data) || n == 0 || n > 256) return "";
    std::string s((size_t)n, '\0');
    if (!rd(data, &s[0], (size_t)n)) return "";
    while (!s.empty() && s.back() == '\0') s.pop_back();
    return s;
}

bool fleet_in_combat(uintptr_t fp) {
    if (!valid_ptr(fp)) return false;
    uintptr_t mgr = fp + 0x790;
    if (!u32(mgr + 0x1c)) return false;
    uintptr_t other = (uintptr_t)u64(mgr + 0x78);
    if (!valid_ptr(other)) return false;
    return u32(other + 0x32c) != 0;
}

ObsCombatFleetStat read_combat_fleet_stat(uintptr_t e) {
    ObsCombatFleetStat r;
    r.fleet_id = i32(e + 0x8);
    r.class_id = u8(e + 0xc);
    r.owner_id = (uint32_t)i32(e + 0x10) & 0xFFFFFFU;
    r.owner_name = pdx_cstr(e + 0x270);
    r.fleet_name = pdx_cstr(e + 0x2a0);
    auto read_pair = [&](uint32_t nbase, uint32_t cbase,
                         std::vector<ObsCombatShipCount>& out) {
        uintptr_t nd = (uintptr_t)u64(e + nbase + 8);
        uint32_t nc = u32(e + nbase + 0x14);
        uintptr_t cd = (uintptr_t)u64(e + cbase + 8);
        uint32_t cc = u32(e + cbase + 0x14);
        if (!valid_ptr(nd) || nc == 0 || nc > 64) return;
        for (uint32_t i = 0; i < nc; i++) {
            ObsCombatShipCount sc;
            sc.ship_class = pdx_cstr(nd + (uintptr_t)i * 0x30);
            sc.count = (valid_ptr(cd) && i < cc) ? i32(cd + (uintptr_t)i * 4) : 0;
            if (sc.ship_class.empty() && sc.count == 0) continue;
            out.push_back(std::move(sc));
        }
    };
    read_pair(0x5d0, 0x618, r.lost);
    read_pair(0x5e8, 0x600, r.roster);
    return r;
}

ObsCombatStats collect_combat_stats(uintptr_t fp) {
    ObsCombatStats cs;
    if (!valid_ptr(fp)) return cs;
    uintptr_t S = fp + 0x988;
    int32_t own_fid = i32(S + 0xb8 + 8);
    uintptr_t fd = (uintptr_t)u64(S + 0x18);
    uint32_t fc = u32(S + 0x24);
    bool any_fleets = valid_ptr(fd) && fc > 0 && fc <= 32;
    if (own_fid == -1 && !any_fleets) return cs;
    cs.date = i32(S + 8);
    cs.end_reason = u32(S + 0xc);
    if (own_fid != -1) {
        cs.has_own = true;
        cs.own = read_combat_fleet_stat(S + 0xb8);
    }
    if (any_fleets) {
        for (uint32_t i = 0; i < fc; i++)
            cs.fleets.push_back(read_combat_fleet_stat(fd + (uintptr_t)i * 1584));
    }
    auto read_dmg = [&](uint32_t base, std::vector<ObsCombatDamageRow>& out) {
        uintptr_t d = (uintptr_t)u64(S + base + 8);
        uint32_t n = u32(S + base + 0x14);
        if (!valid_ptr(d) || n == 0 || n > 128) return;
        for (uint32_t i = 0; i < n; i++) {
            uintptr_t e = d + (uintptr_t)i * 72;
            ObsCombatDamageRow r;
            r.fleet_index = i32(e + 16);
            for (int k = 0; k < 6; k++) {
                double v = (double)i64(e + 24 + k * 8) / 100000.0;
                if (v > 1e15 || v < -1e15) v = 0.0;
                r.v[k] = v;
            }
            out.push_back(r);
        }
    };
    auto read_hits = [&](uint32_t base, std::vector<ObsCombatHitRow>& out) {
        uintptr_t d = (uintptr_t)u64(S + base + 8);
        uint32_t n = u32(S + base + 0x14);
        if (!valid_ptr(d) || n == 0 || n > 128) return;
        for (uint32_t i = 0; i < n; i++) {
            uintptr_t e = d + (uintptr_t)i * 40;
            ObsCombatHitRow r;
            r.fleet_index = i32(e + 0x18);
            r.hits = i32(e + 0x1c);
            r.misses = i32(e + 0x20);
            r.evades = i32(e + 0x24);
            out.push_back(r);
        }
    };
    auto read_targets = [&](uint32_t base, std::vector<ObsCombatTargetRow>& out) {
        uintptr_t d = (uintptr_t)u64(S + base + 8);
        uint32_t n = u32(S + base + 0x14);
        if (!valid_ptr(d) || n == 0 || n > 128) return;
        for (uint32_t i = 0; i < n; i++) {
            uintptr_t e = d + (uintptr_t)i * 24;
            ObsCombatTargetRow r;
            r.fleet_index = i32(e + 0x8);
            r.a = i32(e + 0xc);
            r.b = i32(e + 0x10);
            out.push_back(r);
        }
    };
    read_dmg(0x28, cs.dmg_out);
    read_dmg(0x40, cs.dmg_in);
    read_hits(0x58, cs.hits_out);
    read_hits(0x70, cs.hits_in);
    read_targets(0x88, cs.tgt_out);
    read_targets(0xa0, cs.tgt_in);
    cs.present = cs.has_own || !cs.fleets.empty() || !cs.dmg_out.empty() ||
                 !cs.dmg_in.empty() || !cs.hits_out.empty() || !cs.hits_in.empty() ||
                 !cs.tgt_out.empty() || !cs.tgt_in.empty();
    return cs;
}
struct ObsSystem {
    uint32_t id = 0, owner_id = INVALID_ID;
    std::string name_key, star_class;
    bool is_own = false, is_adjacent = false;
    uint8_t intel_level = 0;
    std::vector<uint32_t> lanes;
    uintptr_t ptr = 0;
};
struct ObsMarketRes {
    std::string key;
    double batch_size = 0, unit_price = 0, buy_price = 0, sell_price = 0, stockpile = 0;
};
struct ObsMonthlyTrade {
    int32_t order_id = -1;
    std::string resource, action;
    int32_t amount = 0, price = 0;
};
struct ObsRelation {
    uint32_t country_id = INVALID_ID;
    bool communications = false, contact = false, at_war = false, hostile = false;
    uint32_t pacts = 0;
};
struct ObsEventOption {
    uint32_t index = 0;
    bool potential = false, allowed = false;
};
struct ObsEventWindow {
    uint32_t window_id = 0;
    std::string event_key;
    uint32_t option_count = 0;
    std::vector<ObsEventOption> options;
};
struct ObsBundle {
    std::vector<std::string> resource_order;
    std::map<std::string, double> stocks;
    std::vector<ObsPlanet> planets;
    std::vector<ObsWorldPlanet> world_planets;
    std::vector<uint32_t> anomaly_planets;
    std::vector<ObsFleet> fleets;
    std::vector<ObsFleet> foreign_fleets;
    std::vector<ObsSystem> systems;        // known subset used by candidates
    std::vector<ObsSystem> all_systems;    // global galaxy objects (AI-aligned)
    std::vector<uint32_t> own_system_ids;
    std::vector<ObsMarketRes> market;
    bool market_enabled = false;
    std::vector<ObsMonthlyTrade> monthly_trades;
    std::vector<ObsRelation> relations;
    std::vector<ObsEventWindow> events;
    bool popup = false;
    int system_intel_counts[5] = {0, 0, 0, 0, 0};
};

// Native engine visibility/intel helpers. They are called through le_bridge_invoke so
// they are fault-guarded and safe on the main thread or bridge task queue.
bool native_call(uintptr_t rva, uintptr_t a, uintptr_t b = 0, uintptr_t c = 0,
                 uintptr_t d = 0, uintptr_t* out = nullptr) {
    if (!rva) return false;
    uintptr_t ret = 0;
    if (le_bridge_invoke(rva, a, b, c, d, &ret) != 1) return false;
    if (out) *out = ret;
    return true;
}

// Fleet kinematics + P1 flags.  Kept beside the observation helpers rather than at the
// action layer: the same numbers feed the fleet row JSON and the jump-drive policy.
static const uintptr_t RVA_FLEET_IS_IN_FTL = 0x291E220UL;
static const uintptr_t RVA_FLEET_HAS_JUMP_DRIVE = 0x29202E0UL;
static const uintptr_t RVA_FLEET_JUMP_RANGE = 0x292FAC0UL;
static const uintptr_t RVA_FLEET_CAN_PLAYER_CANCEL = 0x29307C0UL;

void fill_fleet_position(uintptr_t fp, ObsFleet& of) {
    if (!valid_ptr(fp)) return;
    // CCelestialCoordinate at fleet+0x580: three CFixedPoint values then the origin ref.
    int64_t cx = 0, cy = 0, cz = 0;
    if (rd(fp + 0x580 + 0x08, &cx, 8) && rd(fp + 0x580 + 0x10, &cy, 8) &&
        rd(fp + 0x580 + 0x18, &cz, 8)) {
        of.has_coord = true;
        of.x = (double)cx / 100000.0;
        of.y = (double)cy / 100000.0;
        of.z = (double)cz / 100000.0;
        of.coord_origin = u32(fp + 0x580 + 0x20) & 0xFFFFFFU;
    }
}

void fill_fleet_kinematics(uintptr_t fp, ObsFleet& of) {
    if (!valid_ptr(fp)) return;
    fill_fleet_position(fp, of);
    uintptr_t in_ftl = 0;
    if (native_call(RVA_FLEET_IS_IN_FTL, fp, 0, 0, 0, &in_ftl)) {
        of.in_ftl = (in_ftl & 0xFFU) != 0;
    }
    // NAIUtil::GetCurrentCloakingStrength only reports a strength while this bit is set.
    of.cloaked = (u8(fp + 0x1261) & 0x20U) != 0;
    uintptr_t has_jump = 0;
    if (native_call(RVA_FLEET_HAS_JUMP_DRIVE, fp, 0, 0, 0, &has_jump)) {
        of.has_jump_drive = (has_jump & 0xFFU) != 0;
        if (of.has_jump_drive) {
            uintptr_t range = 0;
            if (native_call(RVA_FLEET_JUMP_RANGE, fp, 0, 0, 0, &range)) {
                of.jump_range = (double)(int64_t)range / 100000.0;
            }
        }
    }
}

bool read_order_info(uintptr_t base, uintptr_t op, bool executing, ObsOrderInfo& oi) {
    if (!valid_ptr(op)) return false;
    uintptr_t vt = (uintptr_t)u64(op);
    if (vt < base || vt - base > 0x10000000ULL) return false;
    oi.vtable_rva = (uint32_t)(vt - base);
    oi.type_id = u32(op + 0x18);
    oi.executing = executing;
    switch (oi.vtable_rva) {
        case 0x5267F00u: oi.type = "return_fleet"; break;
        case 0x526EA60u: {
            // Same CMoveToSystemPointFleetOrder layout as decode_fleet_order_cmd:
            // coordinate x@+0x30, y@+0x38, origin ref@+0x48.
            oi.type = "move_fleet";
            oi.ref_id = (int64_t)(u32(op + 72) & 0xFFFFFFU);
            oi.aux = ((int64_t)u64(op + 48) != 0 || (int64_t)u64(op + 56) != 0) ? 1 : 0;
            break;
        }
        case 0x526EBD0u: oi.type = "orbit_planet"; oi.ref_id = u32(op + 40) & 0xFFFFFFU; break;
        case 0x526F020u: oi.type = "colonize"; oi.ref_id = u32(op + 36) & 0xFFFFFFU; break;
        case 0x526F300u: oi.type = "research_anomaly"; oi.ref_id = u32(op + 36) & 0xFFFFFFU; break;
        case 0x526F190u: {
            uint32_t ty = u32(op + 48), id = u32(op + 52) & 0xFFFFFFU;
            oi.type = "survey"; oi.ref_id = (int64_t)id; oi.aux = (int64_t)ty;
            break;
        }
        case 0x526F470u: oi.type = "collect_data"; oi.ref_id = (int64_t)(int32_t)u32(op + 36); break;
        case 0x526FA30u: {
            oi.type = "follow_fleet"; oi.ref_id = u32(op + 36) & 0xFFFFFFU;
            oi.aux = u8(op + 80) ? 1 : 0;
            break;
        }
        case 0x526FBA0u: oi.type = "land_armies"; oi.ref_id = u32(op + 36) & 0xFFFFFFU; break;
        case 0x526FD10u: oi.type = "merge_fleets"; oi.ref_id = u32(op + 36) & 0xFFFFFFU; break;
        default:
            if (oi.type_id == 15342) oi.type = "jump_drive";
            else {
                char b[32];
                snprintf(b, sizeof b, "order_%x", (unsigned)oi.vtable_rva);
                oi.type = b;
            }
            break;
    }
    return true;
}

void fill_fleet_orders(uintptr_t base, uintptr_t fp, uintptr_t cptr, ObsFleet& of) {
    if (!valid_ptr(fp)) return;
    of.order_fields_known = true;
    of.orders.clear();
    uintptr_t cur = (uintptr_t)u64(fp + 0x2C8);
    std::vector<uintptr_t> seen;
    for (int depth = 0; depth < 16 && valid_ptr(cur); depth++) {
        bool dup = false;
        for (uintptr_t p : seen) if (p == cur) dup = true;
        if (dup) break;
        seen.push_back(cur);
        ObsOrderInfo oi;
        if (!read_order_info(base, cur, true, oi)) break;
        of.orders.push_back(oi);
        uintptr_t nxt = (uintptr_t)u64(cur + 8);
        if (!valid_ptr(nxt) || nxt == cur) break;
        cur = nxt;
    }
    uint32_t qn = u32(fp + 0x2E4);
    uintptr_t qdata = (uintptr_t)u64(fp + 0x2D8);
    if (qn > 256) qn = 256;
    if (valid_ptr(qdata) && qn > 0) {
        for (uint32_t i = 0; i < qn; i++) {
            uintptr_t op = (uintptr_t)u64(qdata + (uintptr_t)i * 8);
            ObsOrderInfo oi;
            if (!read_order_info(base, op, false, oi)) continue;
            oi.aux = oi.aux == -1 ? (int64_t)i : oi.aux;
            of.orders.push_back(oi);
        }
    }
    of.order_count = (uint32_t)of.orders.size();
    // Jump cooldown bit documented by report-51: fleet+0x1260 & 0x20.
    of.jump_ready_known = true;
    of.jump_ready = (u8(fp + 0x1260) & 0x20U) == 0;
    if (valid_ptr(cptr)) {
        uintptr_t cc = 0;
        if (native_call(RVA_FLEET_CAN_PLAYER_CANCEL, fp, cptr, 0, 0, &cc)) {
            of.can_cancel_known = true;
            of.can_cancel_orders = (cc & 0xFFU) != 0;
        }
    }
}

int native_intel_level(uintptr_t base, uintptr_t cptr, uintptr_t sys_obj) {
    if (!valid_ptr(cptr) || !valid_ptr(sys_obj)) return 0;
    uintptr_t typep = (uintptr_t)u64(cptr + 0x2A38);
    if (valid_ptr(typep)) {
        uint8_t flags = u8(typep + 0x4A);
        if (flags & 0x40) return 4;
        uintptr_t data = (uintptr_t)u64(cptr + 0x60);
        uint32_t n = u32(cptr + 0x6C);
        uint32_t sid = u32(sys_obj + 0x08) & 0xFFFFFFU;
        if (valid_ptr(data) && sid < n && n < 1000000U) {
            uint8_t lv = u8(data + sid);
            if (lv > 4) lv = 4;
            if (!(flags & 0x20) && lv < 2) lv = 2;
            return (int)lv;
        }
    }
    uintptr_t ret = 0;
    if (native_call(0x2376570UL, cptr, sys_obj, 0, 0, &ret)) return (int)(ret & 0xFF);
    return 0;
}

int native_cloaking_detection(uintptr_t cptr, uint32_t sys_raw_id) {
    uintptr_t ret = 0;
    if (native_call(0x234C6E0UL, cptr, sys_raw_id, 0, 0, &ret)) return (int)(int64_t)ret;
    return 0;
}

bool native_fleet_hidden(uintptr_t fleet_obj, uintptr_t cptr, int detection) {
    uintptr_t ret = 0;
    if (!native_call(0x2916570UL, fleet_obj, cptr, (uintptr_t)detection, 0, &ret)) return true;
    return (ret & 0xFF) != 0;
}

// Fast memory reads for the common visibility paths (avoids per-fleet engine calls).
bool fleet_hidden_fast(uintptr_t fp) {
    // CFleet::CalcIsHiddenFrom returns false immediately unless fleet+0x1261 has 0x20.
    // Stealth-capable fleets are conservatively treated as hidden here; the native
    // engine call is available through native_fleet_hidden for main-thread consumers.
    return (u8(fp + 0x1261) & 0x20) != 0;
}

bool country_relation_flags_fast(uintptr_t cptr, uint32_t other_id,
                                 bool* out_comm, bool* out_war) {
    uintptr_t arr = (uintptr_t)u64(cptr + 0x27b0);
    uint32_t n = u32(cptr + 0x27bc);
    if (!valid_ptr(arr) || other_id >= n || n > 65536) {
        if (out_comm) *out_comm = false;
        if (out_war) *out_war = false;
        return false;
    }
    uintptr_t e = arr + (uintptr_t)other_id * 4;
    uint8_t b0 = u8(e), b2 = u8(e + 2);
    if (out_comm) *out_comm = (b0 & 0x08) != 0;
    if (out_war) *out_war = (b2 & 0x02) != 0;
    return true;
}

bool native_country_bool(uintptr_t rva, uintptr_t cptr, uintptr_t other) {
    if (!valid_ptr(cptr) || !valid_ptr(other)) return false;
    uintptr_t ret = 0;
    if (!native_call(rva, cptr, other, 0, 0, &ret)) return false;
    return (ret & 0xFF) != 0;
}

std::set<std::string> researched_tech_keys(uintptr_t cptr) {
    std::set<std::string> out;
    uintptr_t ts = cptr + 0x15E0;
    uintptr_t data = (uintptr_t)u64(ts + 0x20);
    uint32_t cnt = u32(ts + 0x2C);
    if (!valid_ptr(data) || cnt == 0 || cnt > 20000) return out;
    for (uint32_t i = 0; i < cnt; i++) {
        uintptr_t e = data + (uintptr_t)i * 0x28;
        uintptr_t tp = (uintptr_t)u64(e + 0x10);
        if (!valid_ptr(tp)) continue;
        std::string k = sstr(tp + 0x20);
        if (!k.empty()) out.insert(std::move(k));
    }
    return out;
}

uintptr_t favorite_job_for_category(uintptr_t cp, uintptr_t category) {
    if (!valid_ptr(cp) || !valid_ptr(category)) return 0;
    uintptr_t table = (uintptr_t)u64(cp + 0xEE0);
    uint32_t mask = u32(cp + 0xEEC);
    if (!valid_ptr(table) || mask == 0 || mask > 65536) return 0;
    uint32_t h = 2166136261u;
    uint64_t v = (uint64_t)category;
    for (int i = 0; i < 8; i++) {
        h ^= (uint8_t)(v >> (i * 8));
        h *= 16777619u;
    }
    uint32_t idx = h & mask;
    for (uint32_t probe = 0; probe <= mask; probe++) {
        uintptr_t e = table + (uintptr_t)idx * 24;
        if (u8(e + 4) == 0) return 0;
        if ((uintptr_t)u64(e + 8) == category) return (uintptr_t)u64(e + 0x10);
        idx = (idx + 1) & mask;
    }
    return 0;
}

std::vector<uint32_t> country_hired_leader_raw(uintptr_t cptr);

std::vector<ObsPopGroup> read_colony_pop_groups(uintptr_t base, uint32_t colony_id) {
    std::vector<ObsPopGroup> out;
    auto slots = scan_db(base, 0x5733A78, 4096);
    for (const auto& sl : slots) {
        uintptr_t p = sl.ptr;
        uint32_t id = u32(p + 0x10) & 0xFFFFFFU;
        if (id != (uint32_t)sl.index) continue;
        if ((u32(p + 0x1A8) & 0xFFFFFFU) != colony_id) continue;
        ObsPopGroup pg;
        pg.pop_group_id = id;
        pg.flags = u16(p + 0x188);
        pg.enslaved = (pg.flags & 4U) != 0;
        pg.count = (double)i32(p + 0x340) / 100.0;
        uint32_t sp_raw = u32(p + 0x198);
        if (sp_raw != INVALID_ID) {
            pg.species_id = sp_raw & 0xFFFFFFU;
            uintptr_t sp = slot_obj(base, RVA_SPECIES_DB, pg.species_id);
            if (valid_ptr(sp)) pg.species_key = pcstr(sp + 0x180);
        }
        uintptr_t cat = (uintptr_t)u64(p + 0x1A0);
        if (valid_ptr(cat)) {
            pg.category_key = pcstr(cat + 0x10);
            pg.stratum_rank = i32(cat + 0x9B8);
        }
        uintptr_t ethics = (uintptr_t)u64(p + 0x1C0);
        if (valid_ptr(ethics)) {
            uintptr_t eth = (uintptr_t)u64(ethics);
            if (valid_ptr(eth)) pg.main_ethic = sstr(eth + 0x20);
        }
        out.push_back(std::move(pg));
        if (out.size() >= 512) break;
    }
    return out;
}

uint32_t governor_of_colony(uintptr_t base, uintptr_t cptr, uint32_t colony_id) {
    uint32_t ruler_raw = u32(cptr + 0x1AE0) & 0xFFFFFFU;
    for (uint32_t raw : country_hired_leader_raw(cptr)) {
        uintptr_t l = slot_obj(base, RVA_LEADER_DB, raw & 0xFFFFFFU);
        if (!valid_ptr(l)) continue;
        if ((raw & 0xFFFFFFU) == ruler_raw) continue;
        if (u8(l + 0x110) == 1 && (u32(l + 0x118) & 0xFFFFFFU) == colony_id)
            return raw & 0xFFFFFFU;
    }
    return INVALID_ID;
}

std::vector<ObsJob> read_colony_jobs_detail(uintptr_t base, uintptr_t cp) {
    std::vector<ObsJob> out;
    uintptr_t data = (uintptr_t)u64(cp + 0x38);
    uint32_t n = u32(cp + 0x44);
    if (!valid_ptr(data) || n == 0 || n >= 256) return out;
    std::vector<uint8_t> raw((size_t)n * 4);
    if (!rd(data, raw.data(), raw.size())) return out;
    uintptr_t jdb = (uintptr_t)u64(base + 0x5733A80);
    uintptr_t arr = valid_ptr(jdb) ? (uintptr_t)u64(jdb + 0x18) : 0;
    uint32_t cap = valid_ptr(jdb) ? u32(jdb + 0x20) : 0;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t h = 0;
        memcpy(&h, raw.data() + i * 4, 4);
        uint32_t slot = h & 0xFFFFFFU;
        if (!valid_ptr(arr) || slot >= cap) continue;
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)slot * 16 + 8);
        if (!valid_ptr(p)) continue;
        uintptr_t tp = (uintptr_t)u64(p + 0x18);
        std::string key = valid_ptr(tp) ? sstr(tp + 0x20) : "";
        if (key.empty()) continue;
        int64_t wf_raw = i64(p + 0x90);
        int64_t max_raw = i64(p + 0x98);
        int64_t lim_raw = i64(p + 0xA8);
        int64_t auto_raw = i64(p + 0xB0);
        int64_t max_auto_raw = i64(p + 0xB8);
        if (wf_raw <= 0 && max_raw <= 0) continue;
        ObsJob j;
        j.key = std::move(key);
        j.workforce = wf_raw / 100000;
        j.max_workforce = (max_raw > 0 && max_raw < 100000000000000LL)
                              ? max_raw / 100000 : j.workforce;
        j.limit = (lim_raw > 0 && lim_raw < 100000000000000LL)
                      ? lim_raw / 100000 : j.max_workforce;
        j.automated_workforce_limit = (auto_raw > 0 && auto_raw < 100000000000000LL)
                                          ? auto_raw / 100000 : 0;
        j.max_automated_workforce_limit =
            (max_auto_raw > 0 && max_auto_raw < 100000000000000LL)
                ? max_auto_raw / 100000 : 0;
        uintptr_t cat = valid_ptr(tp) ? (uintptr_t)u64(tp + 0xA90) : 0;
        j.favorite = valid_ptr(tp) && favorite_job_for_category(cp, cat) == tp;
        out.push_back(std::move(j));
    }
    return out;
}

void read_colony_districts(uintptr_t base, uintptr_t cp, ObsPlanet& op) {
    uintptr_t data = (uintptr_t)u64(cp + 0x88);
    uint32_t n = u32(cp + 0x94);
    if (!valid_ptr(data) || n == 0 || n >= 256) return;
    std::vector<uint8_t> raw((size_t)n * 4);
    if (!rd(data, raw.data(), raw.size())) return;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t h = 0;
        memcpy(&h, raw.data() + i * 4, 4);
        uintptr_t d = slot_obj(base, 0x5733B10, h & 0xFFFFFFU);
        if (!d) continue;
        uintptr_t tp = (uintptr_t)u64(d + 0x20);
        std::string key = valid_ptr(tp) ? sstr(tp + 0x20) : "";
        if (key.empty()) continue;
        op.district_keys.push_back(std::move(key));
        op.district_levels.push_back((int64_t)u32(d + 0x1B0));
        op.district_ids.push_back(h & 0xFFFFFFU);
    }
}

std::string obs_queue_item_key(uintptr_t base, uintptr_t act, std::string& type) {
    if (!valid_ptr(act)) return "";
    uintptr_t vptr = (uintptr_t)u64(act);
    constexpr uint32_t VT_SHIP1 = 0x5218A98, VT_SHIP2 = 0x5218908;
    constexpr uint32_t VT_CLEAR_BLOCKER = 0x52171E8;
    if (vptr == base + VT_SHIP1 || vptr == base + VT_SHIP2) {
        type = (vptr == base + VT_SHIP2) ? "colony_ship" : "ship";
        uint32_t did = u32(act + 8 + 0x530) & 0xFFFFFFU;
        return std::to_string(did);
    }
    if (vptr == base + VT_CLEAR_BLOCKER) {
        type = "clear_blocker";
        uint32_t dep_id = u32(act + 8) & 0xFFFFFFU;
        uintptr_t dep = slot_obj(base, 0x5733A70, dep_id);
        if (!dep) return "";
        uintptr_t tp = (uintptr_t)u64(dep + 0x18);
        return valid_ptr(tp) ? sstr(tp + 0x20) : "";
    }
    uintptr_t def = (uintptr_t)u64(act + 8);
    std::string key = valid_ptr(def) ? sstr(def + 0x20) : "";
    if (key.rfind("district_", 0) == 0) type = "district";
    else if (key.rfind("building_", 0) == 0) type = "building";
    else if (key.rfind("zone_", 0) == 0) type = "zone_specialization";
    else type = "construction";
    return key;
}

void read_planet_queue(uintptr_t base, uintptr_t p, std::vector<ObsQueueItem>& out) {
    uint32_t q = 0;
    if (!le::planet_queue(p, &q)) return;
    uintptr_t qobj = slot_obj(base, 0x57339E0, q & 0xFFFFFFU);
    if (!qobj) return;
    uintptr_t data = (uintptr_t)u64(qobj + 0x20);
    uint32_t cnt = u32(qobj + 0x2C);
    if (!valid_ptr(data) || cnt == 0 || cnt > 200) return;
    for (uint32_t i = 0; i < cnt; i++) {
        uint32_t iid = u32(data + i * 4);
        uintptr_t item = slot_obj(base, 0x57339E8, iid & 0xFFFFFFU);
        if (!item) continue;
        ObsQueueItem qi;
        qi.item_id = iid;
        uintptr_t act = (uintptr_t)u64(item + 0x18);
        qi.key = obs_queue_item_key(base, act, qi.type);
        uint64_t prog = u64(item + 0x28), tot = u64(item + 0x30);
        if (prog > 1000000000000000ULL || tot > 1000000000000000ULL) {
            prog = u32(item + 0x28);
            tot = u32(item + 0x30);
        }
        qi.progress = (int64_t)prog;
        qi.total = (int64_t)tot;
        uint64_t rem = tot > prog ? tot - prog : 0;
        if (tot >= 100000ULL) qi.remaining_days = (uint32_t)((rem + 99999ULL) / 100000ULL);
        else qi.remaining_days = (uint32_t)rem;
        out.push_back(std::move(qi));
    }
}

std::vector<std::string> list_db_keys(uintptr_t base, uint32_t rva, const char* prefix,
                                      size_t cap) {
    std::vector<std::string> out;
    uintptr_t db = (uintptr_t)u64(base + rva);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = (uintptr_t)u64(db + 0x50);
    uint32_t n = u32(db + 0x5C);
    if (!valid_ptr(arr) || n == 0 || n > 20000) return out;
    for (uint32_t i = 0; i < n && out.size() < cap; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        std::string k = sstr(p + 0x20);
        if (k.empty()) continue;
        if (prefix && *prefix && k.rfind(prefix, 0) != 0) continue;
        out.push_back(std::move(k));
    }
    return out;
}


std::string key_string(uintptr_t ptr, uint32_t off) {
    return valid_ptr(ptr) ? sstr(ptr + off) : "";
}

std::vector<uint32_t> read_u32_ref_array(uintptr_t data, uint32_t count,
                                         uint32_t max_n = 256) {
    std::vector<uint32_t> out;
    if (!valid_ptr(data) || count == 0 || count > max_n) return out;
    std::vector<uint8_t> raw((size_t)count * 4);
    if (!rd(data, raw.data(), raw.size())) return out;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t v = 0;
        memcpy(&v, raw.data() + (size_t)i * 4, 4);
        if (v != 0 && v != INVALID_ID && (v & 0xFFFFFFU) != 0xFFFFFFU) out.push_back(v);
    }
    return out;
}

std::vector<uint32_t> country_hired_leader_raw(uintptr_t cptr) {
    return read_u32_ref_array((uintptr_t)u64(cptr + 0x2660), u32(cptr + 0x266C));
}

std::vector<uint32_t> country_leader_pool_raw(uintptr_t cptr) {
    uintptr_t mgr = (uintptr_t)u64(cptr + 0x2A58);
    if (!valid_ptr(mgr)) return {};
    return read_u32_ref_array((uintptr_t)u64(mgr + 0x28), u32(mgr + 0x34), 64);
}

std::vector<std::string> read_trait_keys(uintptr_t l, uint32_t data_off,
                                         uint32_t count_off) {
    std::vector<std::string> out;
    uintptr_t data = (uintptr_t)u64(l + data_off);
    uint32_t n = u32(l + count_off);
    if (!valid_ptr(data) || n == 0 || n > 32) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t tp = (uintptr_t)u64(data + (uintptr_t)i * 8);
        if (!valid_ptr(tp)) continue;
        std::string k = sstr(tp + 0x148);
        if (!k.empty()) out.push_back(std::move(k));
    }
    return out;
}

std::vector<std::string> all_trait_keys(uintptr_t base) {
    std::vector<std::string> out;
    uintptr_t db = (uintptr_t)u64(base + 0x5759110);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = (uintptr_t)u64(db + 0x10);
    uint32_t n = u32(db + 0x1C);
    if (!valid_ptr(arr) || n == 0 || n > 4000) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t tp = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(tp)) continue;
        std::string k = sstr(tp + 0x148);
        if (!k.empty()) out.push_back(std::move(k));
    }
    return out;
}


std::vector<std::string> db_object_keys(uintptr_t base, uint32_t rva, uint32_t key_off,
                                        size_t cap = 512) {
    std::vector<std::string> out;
    uintptr_t db = (uintptr_t)u64(base + rva);
    if (!valid_ptr(db)) return out;
    uintptr_t arr = (uintptr_t)u64(db + 0x50);
    uint32_t n = u32(db + 0x5C);
    if (!valid_ptr(arr) || n == 0 || n > 20000) return out;
    for (uint32_t i = 0; i < n && out.size() < cap; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        std::string k = sstr(p + key_off);
        if (!k.empty()) out.push_back(std::move(k));
    }
    return out;
}

std::vector<std::string> policy_option_keys(uintptr_t group) {
    std::vector<std::string> out;
    if (!valid_ptr(group)) return out;
    uintptr_t arr = (uintptr_t)u64(group + 0x2C0);
    uint32_t n = u32(group + 0x2CC);
    if (!valid_ptr(arr) || n == 0 || n > 256) return out;
    for (uint32_t i = 0; i < n; i++) {
        uintptr_t p = (uintptr_t)u64(arr + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        std::string k = sstr(p + 0x20);
        if (!k.empty()) out.push_back(std::move(k));
    }
    return out;
}

std::string empire_config_json(uintptr_t base, uintptr_t cptr) {
    std::string origin = "", authority = "", gov = "";
    std::vector<std::string> civics, ethics, traits;
    uintptr_t council = (uintptr_t)u64(cptr + 0x18F0);
    if (valid_ptr(council)) {
        gov = key_string((uintptr_t)u64(council + 0x10), 0x20);
        authority = key_string((uintptr_t)u64(council + 0x18), 0x20);
        origin = key_string((uintptr_t)u64(council + 0x50), 0x20);
        uintptr_t cdata = (uintptr_t)u64(council + 0x28);
        uint32_t cn = u32(council + 0x34);
        if (!valid_ptr(cdata)) { cdata = (uintptr_t)u64(council + 0x28); cn = u32(council + 0x30); }
        if (valid_ptr(cdata) && cn > 0 && cn < 64) {
            for (uint32_t i = 0; i < cn; i++) {
                uintptr_t p = (uintptr_t)u64(cdata + (uintptr_t)i * 8);
                std::string k = key_string(p, 0x20);
                if (!k.empty()) civics.push_back(std::move(k));
            }
        }
    }
    uintptr_t edata = (uintptr_t)u64(cptr + 0x1570);
    uint32_t ecn = u32(cptr + 0x1578);
    if (valid_ptr(edata) && ecn > 0 && ecn < 32) {
        for (uint32_t i = 0; i < ecn; i++) {
            uintptr_t p = (uintptr_t)u64(edata + (uintptr_t)i * 8);
            std::string k = key_string(p, 0x20);
            if (!k.empty()) ethics.push_back(std::move(k));
        }
    }
    uint32_t founder = u32(cptr + 0x153C);
    if (founder != INVALID_ID) {
        uintptr_t sp = slot_obj(base, RVA_SPECIES_DB, founder & 0xFFFFFFU);
        if (valid_ptr(sp)) traits = read_trait_keys(sp, 0x1B0 + 0x10, 0x1B0 + 0x1C);
    }
    auto arr = [](const std::vector<std::string>& v) {
        std::string o = "[";
        for (size_t i = 0; i < v.size(); i++) {
            if (i) o += ",";
            o += jesc(v[i]);
        }
        return o + "]";
    };
    return "{\"origin\":" + jesc(origin) + ",\"authority\":" + jesc(authority) +
           ",\"government_type\":" + jesc(gov) + ",\"civics\":" + arr(civics) +
           ",\"ethics\":" + arr(ethics) + ",\"species_traits\":" + arr(traits) + "}";
}

std::string leaders_json(uintptr_t base, uintptr_t cptr) {
    std::string o = "[";
    bool first = true;
    uint32_t ruler_raw = u32(cptr + 0x1AE0);
    for (uint32_t raw : country_hired_leader_raw(cptr)) {
        uintptr_t l = slot_obj(base, RVA_LEADER_DB, raw & 0xFFFFFFU);
        if (!valid_ptr(l)) continue;
        if (!first) o += ",";
        first = false;
        std::string cls = key_string((uintptr_t)u64(l + 0xE0), 0x20);
        auto traits = read_trait_keys(l, 0x9A8, 0x9B4);
        o += "{\"leader_id\":" + jnum(raw & 0xFFFFFFU) + ",\"class_key\":" + jesc(cls) +
             ",\"level\":" + jnum((int64_t)i32(l + 0x9D0)) +
             ",\"assignment_type\":" + jnum((int64_t)u8(l + 0x110)) +
             ",\"assignment_kind\":" + jnum((int64_t)u32(l + 0x114)) +
             ",\"target_id\":" + jnum((int64_t)u32(l + 0x118)) +
             ",\"is_ruler\":" + jbool((raw & 0xFFFFFFU) == (ruler_raw & 0xFFFFFFU)) +
             ",\"traits\":[";
        for (size_t i = 0; i < traits.size(); i++) {
            if (i) o += ",";
            o += jesc(traits[i]);
        }
        o += "]}";
    }
    o += "]";
    return o;
}

bool is_habitable_planet_class(const std::string& k) {
    static const char* prefixes[] = {
        "pc_continental", "pc_ocean", "pc_tropical", "pc_arid", "pc_desert",
        "pc_savannah", "pc_alpine", "pc_arctic", "pc_tundra", "pc_gaia",
        "pc_machine", "pc_hive", "pc_ringworld", "pc_ecumenopolis",
        "pc_relic", "pc_precursor"};
    for (const char* pfx : prefixes) {
        if (k.rfind(pfx, 0) == 0) return true;
    }
    return false;
}

std::string leader_traits_map_json(uintptr_t base, uintptr_t cptr) {
    std::string o = "{";
    bool first = true;
    for (uint32_t raw : country_hired_leader_raw(cptr)) {
        uintptr_t l = slot_obj(base, RVA_LEADER_DB, raw & 0xFFFFFFU);
        if (!valid_ptr(l)) continue;
        std::vector<std::string> keys;
        auto add = [&](std::vector<std::string> v) {
            for (auto& k : v)
                if (std::find(keys.begin(), keys.end(), k) == keys.end()) keys.push_back(k);
        };
        add(read_trait_keys(l, 0x748, 0x754));
        add(read_trait_keys(l, 0x760, 0x76C));
        if (!first) o += ",";
        first = false;
        o += "\"" + std::to_string(raw & 0xFFFFFFU) + "\":[";
        for (size_t i = 0; i < keys.size(); i++) {
            if (i) o += ",";
            o += jesc(keys[i]);
        }
        o += "]";
    }
    o += "}";
    return o;
}

std::string leader_assign_targets_json(const ObsBundle& ob, uintptr_t base, uintptr_t cptr) {
    auto int_list = [](const std::vector<int64_t>& v) {
        std::string o = "[";
        for (size_t i = 0; i < v.size(); i++) {
            if (i) o += ",";
            o += jnum(v[i]);
        }
        return o + "]";
    };
    std::vector<int64_t> colonies, ships, armies, countries;
    for (const auto& p : ob.planets)
        if (p.colony_id != INVALID_ID) colonies.push_back(p.colony_id);
    for (const auto& f : ob.fleets) {
        uintptr_t fp = slot_obj(base, RVA_FLEET_DB, f.fleet_id);
        if (!valid_ptr(fp)) continue;
        for (uint32_t sid : read_ref_array(fp + 0x320)) {
            if (std::find(ships.begin(), ships.end(), (int64_t)sid) == ships.end())
                ships.push_back((int64_t)sid);
        }
    }
    uint32_t cid = u32(cptr + 0x20) & 0xFFFFFFU;
    {
        auto slots = scan_db(base, RVA_ARMY_DB, 16384);
        for (const auto& sl : slots) {
            uintptr_t a = sl.ptr;
            if ((u32(a + 0x16C) & 0xFFFFFFU) != cid) continue;
            if (!u8(a + 0x2B9)) continue;
            uint32_t aid = u32(a + 0x10) & 0xFFFFFFU;
            if (aid != 0xFFFFFFU) armies.push_back((int64_t)aid);
        }
    }
    for (const auto& r : ob.relations) countries.push_back(r.country_id);
    return "{\"1\":" + int_list(colonies) + ",\"2\":" + int_list(ships) +
           ",\"3\":" + int_list(armies) + ",\"6\":[],\"8\":" + int_list(countries) + "}";
}

std::string leader_pool_json(uintptr_t cptr) {
    std::vector<int64_t> ids;
    for (uint32_t raw : country_leader_pool_raw(cptr)) ids.push_back(raw & 0xFFFFFFU);
    std::string o = "[";
    for (size_t i = 0; i < ids.size(); i++) {
        if (i) o += ",";
        o += jnum(ids[i]);
    }
    return o + "]";
}

std::string hired_leaders_json(uintptr_t cptr) {
    std::vector<int64_t> ids;
    for (uint32_t raw : country_hired_leader_raw(cptr)) ids.push_back(raw & 0xFFFFFFU);
    std::string o = "[";
    for (size_t i = 0; i < ids.size(); i++) {
        if (i) o += ",";
        o += jnum(ids[i]);
    }
    return o + "]";
}

std::string clearable_blockers_map_json(uintptr_t base, const ObsBundle& ob) {
    std::string o = "{";
    bool pf = true;
    for (const auto& p : ob.planets) {
        uintptr_t pobj = planet_ptr(base, p.planet_id);
        if (!valid_ptr(pobj)) continue;
        uintptr_t data = (uintptr_t)u64(pobj + 0x60);
        uint32_t n = u32(pobj + 0x6C);
        if (!valid_ptr(data) || n == 0 || n >= 256) continue;
        std::string rows = "[";
        bool rf = true;
        for (uint32_t i = 0; i < n; i++) {
            uint32_t did = u32(data + (uintptr_t)i * 4) & 0xFFFFFFU;
            if (did == 0xFFFFFFU) continue;
            uintptr_t dep = slot_obj(base, 0x5733A70, did);
            if (!valid_ptr(dep)) continue;
            uintptr_t tp = (uintptr_t)u64(dep + 0x18);
            if (!valid_ptr(tp)) continue;
            uintptr_t cp = (uintptr_t)u64(tp + 0x80);
            std::string cat = valid_ptr(cp) ? sstr(cp + 0x20) : "";
            if (cat.find("blocker") == std::string::npos) continue;
            std::string key = sstr(tp + 0x20);
            if (key.empty()) continue;
            if (!rf) rows += ",";
            rf = false;
            rows += "{\"id\":" + jnum(did) + ",\"key\":" + jesc(key) + "}";
        }
        rows += "]";
        if (rf) continue;
        if (!pf) o += ",";
        pf = false;
        o += "\"" + std::to_string(p.planet_id) + "\":" + rows;
    }
    o += "}";
    return o;
}

std::string terraform_options_map_json(uintptr_t base, const ObsBundle& ob) {
    uintptr_t db = (uintptr_t)u64(base + 0x5757218);
    std::string o = "{";
    if (!valid_ptr(db)) return o + "}";
    uintptr_t arr = (uintptr_t)u64(db + 0x10);
    uint32_t ln = u32(db + 0x1C);
    if (!valid_ptr(arr) || ln == 0 || ln > 2000) return o + "}";
    bool pf = true;
    for (const auto& p : ob.planets) {
        uintptr_t pobj = planet_ptr(base, p.planet_id);
        if (!valid_ptr(pobj)) continue;
        uintptr_t cls = (uintptr_t)u64(pobj + 0x148);
        if (!valid_ptr(cls)) continue;
        std::string rows = "[";
        bool rf = true;
        for (uint32_t i = 0; i < ln; i++) {
            uintptr_t link = (uintptr_t)u64(arr + (uintptr_t)i * 8);
            if (!valid_ptr(link)) continue;
            if ((uintptr_t)u64(link + 0x248) != cls) continue;
            uintptr_t to = (uintptr_t)u64(link + 0x250);
            if (!valid_ptr(to)) continue;
            std::string tkey = sstr(to + 0x28);
            if (tkey.empty()) continue;
            int64_t idx = (int64_t)u32(link + 0x3B8);
            if (!rf) rows += ",";
            rf = false;
            rows += "{\"id\":" + jnum(idx) + ",\"key\":" + jesc(tkey) + "}";
        }
        rows += "]";
        if (rf) continue;
        if (!pf) o += ",";
        pf = false;
        o += "\"" + std::to_string(p.planet_id) + "\":" + rows;
    }
    o += "}";
    return o;
}

std::string owned_starbases_json(const ObsBundle& ob) {
    std::vector<int64_t> ids;
    for (const auto& s : ob.systems) {
        if (!s.is_own || !valid_ptr(s.ptr)) continue;
        for (uint32_t sb : read_ref_array(s.ptr + 0x570)) {
            if (std::find(ids.begin(), ids.end(), (int64_t)sb) == ids.end())
                ids.push_back(sb);
        }
    }
    std::string o = "[";
    for (size_t i = 0; i < ids.size(); i++) {
        if (i) o += ",";
        o += jnum(ids[i]);
    }
    return o + "]";
}

std::string owned_districts_map_json(const ObsBundle& ob) {
    std::string o = "{";
    bool pf = true;
    for (const auto& p : ob.planets) {
        if (p.district_ids.empty()) continue;
        if (!pf) o += ",";
        pf = false;
        o += "\"" + std::to_string(p.planet_id) + "\":[";
        for (size_t i = 0; i < p.district_ids.size(); i++) {
            if (i) o += ",";
            o += jnum(p.district_ids[i]);
        }
        o += "]";
    }
    return o + "}";
}

std::string owned_buildings_map_json(const ObsBundle& ob) {
    std::string o = "{";
    bool pf = true;
    for (const auto& p : ob.planets) {
        std::vector<uint32_t> ids;
        for (const auto& z : p.zones)
            for (uint32_t b : z.building_ids) ids.push_back(b);
        if (ids.empty()) continue;
        if (!pf) o += ",";
        pf = false;
        o += "\"" + std::to_string(p.planet_id) + "\":[";
        for (size_t i = 0; i < ids.size(); i++) {
            if (i) o += ",";
            o += jnum(ids[i]);
        }
        o += "]";
    }
    return o + "}";
}

std::string owned_megastructures_json(uintptr_t base, uint32_t cid) {
    std::vector<int64_t> ids;
    auto slots = scan_db(base, 0x5733AE0, 8192);
    for (const auto& sl : slots) {
        uintptr_t p = sl.ptr;
        uint32_t owner = u32(p + 0x1B8) & 0xFFFFFFU;
        if (owner != cid) continue;
        uint32_t mid = u32(p + 0x08) & 0xFFFFFFU;
        if (mid != 0xFFFFFFU) ids.push_back(mid);
    }
    std::string o = "[";
    for (size_t i = 0; i < ids.size(); i++) {
        if (i) o += ",";
        o += jnum(ids[i]);
    }
    return o + "]";
}

std::string planet_armies_map_json(uintptr_t base, uint32_t cid, const ObsBundle& ob) {
    std::map<uint32_t, uint32_t> colony_to_planet;
    for (const auto& p : ob.planets)
        if (p.colony_id != INVALID_ID) colony_to_planet[p.colony_id] = p.planet_id;
    std::map<uint32_t, std::vector<uint32_t>> by_planet;
    auto slots = scan_db(base, RVA_ARMY_DB, 16384);
    for (const auto& sl : slots) {
        uintptr_t a = sl.ptr;
        if ((u32(a + 0x16C) & 0xFFFFFFU) != cid) continue;
        if (!u8(a + 0x2B9)) continue;
        uint32_t col = u32(a + 0x170) & 0xFFFFFFU;
        auto it = colony_to_planet.find(col);
        if (it == colony_to_planet.end()) continue;
        uint32_t aid = u32(a + 0x10) & 0xFFFFFFU;
        if (aid != 0xFFFFFFU) by_planet[it->second].push_back(aid);
    }
    std::string o = "{";
    bool pf = true;
    for (const auto& kv : by_planet) {
        if (!pf) o += ",";
        pf = false;
        o += "\"" + std::to_string(kv.first) + "\":[";
        for (size_t i = 0; i < kv.second.size(); i++) {
            if (i) o += ",";
            o += jnum(kv.second[i]);
        }
        o += "]";
    }
    return o + "}";
}

std::string situations_json(uintptr_t base, uint32_t cid, std::string* approaches_map) {
    std::string ids = "[";
    std::string amap = "{";
    bool f = true, af = true;
    auto slots = scan_db(base, 0x5733A10, 8192);
    for (const auto& sl : slots) {
        uintptr_t p = sl.ptr;
        if ((u32(p + 0x204) & 0xFFFFFFU) != cid) continue;
        uint32_t sid = u32(p + 0x08);
        if (!f) ids += ",";
        f = false;
        ids += jnum(sid);
        uintptr_t aptr = (uintptr_t)u64(p + 0x210);
        std::string akey = valid_ptr(aptr) ? sstr(aptr + 0x18) : "";
        if (!af) amap += ",";
        af = false;
        amap += "\"" + std::to_string(sid) + "\":[";
        if (!akey.empty()) amap += jesc(akey);
        amap += "]";
    }
    ids += "]";
    amap += "}";
    if (approaches_map) *approaches_map = amap;
    return ids;
}


std::vector<std::pair<uint32_t, std::string>> owned_designs(uintptr_t base, uintptr_t cptr) {
    std::vector<std::pair<uint32_t, std::string>> out;
    uintptr_t data = (uintptr_t)u64(cptr + 0x19C0 + 0x10);
    uint32_t count = u32(cptr + 0x19C0 + 0x1C);
    if (!valid_ptr(data) || count == 0 || count > 4096) return out;
    std::vector<uint8_t> raw((size_t)count * 4);
    if (!rd(data, raw.data(), raw.size())) return out;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t did = 0;
        memcpy(&did, raw.data() + i * 4, 4);
        did &= 0xFFFFFFU;
        uintptr_t d = slot_obj(base, 0x5733AD0, did);
        if (!d) continue;
        std::string name = sstr(d + 0x50);
        out.emplace_back(did, name);
    }
    return out;
}

ObsBundle collect_obs_bundle(uintptr_t base, uint32_t cid, uintptr_t cptr) {
    ObsBundle ob;
    GameMeta gm = read_gmeta();
    ob.popup = gm.popup != 0;
    // resources
    std::vector<double> vals;
    ob.resource_order = resource_names(base);
    if (read_country_stocks(cptr, vals)) {
        for (size_t i = 0; i < ob.resource_order.size() && i < vals.size(); i++) {
            if (!ob.resource_order[i].empty()) ob.stocks[ob.resource_order[i]] = vals[i];
        }
    }
    // planets: detailed own colonies + compact world planet index (filtered after systems)
    std::vector<ObsWorldPlanet> all_world_planets;
    std::vector<Slot> pslots = scan_db(base, RVA_PLANET_DB, 131072);
    for (const Slot& sl : pslots) {
        uintptr_t p = sl.ptr;
        uint32_t pid = u32(p + 0x18) & 0xFFFFFFU;
        if (pid == 0xFFFFFFU) continue;
        uint32_t owner_raw = u32(p + 0xD0) & 0xFFFFFFU;
        uint32_t owner = owner_raw == 0xFFFFFFU ? INVALID_ID : owner_raw;
        uint32_t sid = u32(p + 0x50) & 0xFFFFFFU;
        uint32_t col_raw = u32(p + 0xE0) & 0xFFFFFFU;
        std::string pname = sstr(p + 0xF0 + 0x18);
        uintptr_t clsp = (uintptr_t)u64(p + 0x148);
        std::string pclass = valid_ptr(clsp) ? sstr(clsp + 0x28) : "";
        int32_t psize = i32(p + 0x150);
        ObsWorldPlanet wp;
        wp.planet_id = pid;
        wp.system_id = sid == 0xFFFFFFU ? INVALID_ID : sid;
        wp.owner_id = owner;
        wp.colony_id = col_raw == 0xFFFFFFU ? INVALID_ID : col_raw;
        wp.name_key = pname;
        wp.class_key = pclass;
        wp.size = psize;
        {
            uintptr_t anom = (uintptr_t)u64(p + 0x4D8);
            if (valid_ptr(anom)) {
                wp.anomaly_key = sstr(anom + 0x20);
                if (!wp.anomaly_key.empty() &&
                    std::find(ob.anomaly_planets.begin(), ob.anomaly_planets.end(), pid) ==
                        ob.anomaly_planets.end()) {
                    ob.anomaly_planets.push_back(pid);
                }
            }
        }
        all_world_planets.push_back(std::move(wp));
        if (owner != cid) continue;
        ObsPlanet op;
        op.planet_id = pid;
        op.system_id = sid == 0xFFFFFFU ? INVALID_ID : sid;
        uintptr_t cp = (col_raw != 0xFFFFFFU) ? colony_obj(base, col_raw) : 0;
        if (valid_ptr(cp)) {
            uint32_t col = u32(cp + 0x10) & 0xFFFFFFU;
            op.colony_id = col == 0xFFFFFFU ? INVALID_ID : col;
            op.free_housing = fixed_i64(cp + 0xF90);
            op.free_amenities = fixed_i64(cp + 0xF98);
            op.stability = fixed_i64(cp + 0xFB0);
            op.crime = fixed_i64(cp + 0xFB8);
            uint32_t sp = u32(cp + 0xFC0), ep = u32(cp + 0xFC4),
                     up = u32(cp + 0xFC8), cv = u32(cp + 0xFCC);
            if (sp < 10000000U) op.pops = sp / 100.0;
            if (ep < 10000000U) op.employable = ep / 100.0;
            if (up < 10000000U) op.unemployed = up / 100.0;
            if (cv < 10000000U) op.civilian = cv / 100.0;
            op.districts = u32(cp + 0x94);
            for (uint32_t doff : {0x100u, 0x108u}) {
                uintptr_t dp = (uintptr_t)u64(cp + doff);
                if (valid_ptr(dp)) {
                    std::string dk = sstr(dp + 0x20);
                    if (!dk.empty()) { op.designation_key = std::move(dk); break; }
                }
            }
            op.jobs = read_colony_jobs_detail(base, cp);
            if (op.colony_id != INVALID_ID) {
                op.governor_id = governor_of_colony(base, cptr, op.colony_id);
                op.pop_groups = read_colony_pop_groups(base, op.colony_id);
            }
            auto zones = colony_zones(base, cp);
            for (auto& z : zones) {
                ObsZone oz;
                oz.zone_id = z.zone_id;
                uintptr_t zt = (uintptr_t)u64(z.zobj + 0x20);
                oz.key = valid_ptr(zt) ? sstr(zt + 0x20) : "";
                uintptr_t bdata = (uintptr_t)u64(z.zobj + 0x1A8);
                uint32_t bn = u32(z.zobj + 0x1B4);
                if (valid_ptr(bdata) && bn > 0 && bn < 64) {
                    for (uint32_t j = 0; j < bn; j++) {
                        uint32_t bh = u32(bdata + (uintptr_t)j * 4);
                        if (bh == INVALID_ID) continue;
                        uintptr_t bobj = slot_obj(base, 0x5733B08, bh & 0xFFFFFFU);
                        if (!bobj) continue;
                        uintptr_t bt = (uintptr_t)u64(bobj + 0x20);
                        std::string bk = valid_ptr(bt) ? sstr(bt + 0x20) : "";
                        if (!bk.empty()) {
                            oz.buildings.push_back(bk);
                            oz.building_ids.push_back(bh & 0xFFFFFFU);
                            ObsBuilding obld;
                            obld.building_id = bh & 0xFFFFFFU;
                            obld.slot = j;
                            obld.key = std::move(bk);
                            uint32_t bf = u32(bobj + 0x1A8);
                            obld.ruined = (bf & 1U) != 0;
                            obld.disabled = (bf & 2U) != 0;
                            obld.pending_destroy = (bf & 0x80000000U) != 0;
                            uintptr_t root_t = (uintptr_t)u64(bobj + 0x28);
                            uintptr_t t = bt;
                            int32_t depth = 0;
                            while (valid_ptr(t) && t != root_t && depth < 20) {
                                if (u32(t + 0x4BC) == 0) break;
                                uintptr_t nxtp = (uintptr_t)u64(t + 0x4B0);
                                if (!valid_ptr(nxtp)) break;
                                uintptr_t nxt = (uintptr_t)u64(nxtp);
                                if (!valid_ptr(nxt) || nxt == t) break;
                                depth++;
                                t = nxt;
                            }
                            obld.level = 1 + depth;
                            oz.building_details.push_back(std::move(obld));
                        }
                    }
                }
                op.zones.push_back(std::move(oz));
            }
            read_colony_districts(base, cp, op);
        }
        op.name_key = std::move(pname);
        op.class_key = std::move(pclass);
        op.size = psize;
        read_planet_queue(base, p, op.queue);
        ob.planets.push_back(std::move(op));
    }
    // fleet ownership map for systems (all countries -> fleet owner)
    std::map<uint32_t, uint32_t> fleet_owner;
    std::vector<Slot> cslots = scan_db(base, RVA_COUNTRY_DB, 2048);
    for (const Slot& cs : cslots) {
        uintptr_t cp2 = cs.ptr;
        uint32_t craw = u32(cp2 + 0x20);
        if (craw == INVALID_ID) continue;
        uint32_t c2 = craw & 0xFFFFFFU;
        if (c2 == 0xFFFFFFU) continue;
        uintptr_t fdata = (uintptr_t)u64(cp2 + 0x2C80);
        uint32_t fn = u32(cp2 + 0x2C8C);
        if (!valid_ptr(fdata) || fn == 0 || fn >= 20000) continue;
        std::vector<uint8_t> raw((size_t)fn * 0x20);
        if (!rd(fdata, raw.data(), raw.size())) continue;
        for (uint32_t j = 0; j < fn; j++) {
            uint32_t fid = 0;
            memcpy(&fid, raw.data() + j * 0x20 + 8, 4);
            fid &= 0xFFFFFFU;
            if (fid != 0xFFFFFFU) fleet_owner.emplace(fid, c2);
        }
    }
    // owned fleets (from own country fleet manager)
    {
        uintptr_t fdata = (uintptr_t)u64(cptr + 0x2C80);
        uint32_t fn = u32(cptr + 0x2C8C);
        if (valid_ptr(fdata) && fn > 0 && fn < 20000) {
            std::vector<uint8_t> raw((size_t)fn * 0x20);
            if (rd(fdata, raw.data(), raw.size())) {
                for (uint32_t j = 0; j < fn && j < 20000; j++) {
                    uint32_t fid = 0;
                    memcpy(&fid, raw.data() + j * 0x20 + 8, 4);
                    fid &= 0xFFFFFFU;
                    if (fid == 0xFFFFFFU) continue;
                    uintptr_t fp = slot_obj(base, RVA_FLEET_DB, fid);
                    if (!fp) continue;
                    ObsFleet of;
                    of.fleet_id = fid;
                    of.owner_id = cid;
                    of.is_own = true;
                    of.class_id = u8(fp + 0x1278);
                    of.class_key = ship_class_key(of.class_id);
                    of.military_power = (double)i64(fp + 0x308) / 100000.0;
                    uint32_t sc = u32(fp + 0x32C);
                    of.ship_count = sc < 100000 ? sc : 0;
                    of.template_id = u32(fp + 0x3D0) & 0xFFFFFFU;
                    of.name_key = sstr(fp + 0x408);
                    uint32_t st = u32(fp + 0x460);
                    of.stance = st < 3 ? (int)st : -1;
                    of.in_combat = fleet_in_combat(fp);
                    of.combat = collect_combat_stats(fp);
                    {
                        auto ship_ids = read_ref_array(fp + 0x320);
                        if (ship_ids.size() > 512) ship_ids.resize(512);
                        for (uint32_t ship_id : ship_ids) {
                            uintptr_t sp = slot_obj(base, RVA_SHIP_DB, ship_id & 0xFFFFFFU);
                            ObsShip os;
                            os.ship_id = ship_id & 0xFFFFFFU;
                            if (sp) {
                                uint32_t dref = u32(sp + 0x9B0);
                                if (dref != 0xFFFFFFFFU) os.design_id = dref & 0xFFFFFFU;
                            }
                            of.ships.push_back(os);
                        }
                    }
                    fill_fleet_kinematics(fp, of);
                    fill_fleet_orders(base, fp, cptr, of);
                    ob.fleets.push_back(std::move(of));
                }
            }
        }
    }
    // systems: global list with native intel levels + known subset for candidates
    struct SysRaw {
        uint32_t id = 0;
        std::string name_key, star;
        uint32_t owner = INVALID_ID;
        std::vector<uint32_t> lanes;
        uintptr_t ptr = 0;
        uint8_t intel = 0;
    };
    std::vector<SysRaw> sraw;
    std::map<uint32_t, size_t> sys_index;
    std::vector<Slot> sslots = scan_db(base, RVA_SYSTEM_DB, 131072);
    for (const Slot& sl : sslots) {
        uintptr_t p = sl.ptr;
        uint32_t id = u32(p + 0x08) & 0xFFFFFFU;
        if (id == 0xFFFFFFU) continue;
        SysRaw sr;
        sr.id = id;
        sr.ptr = p;
        sr.name_key = sstr(p + 0x438 + 0x18);
        uintptr_t sp = (uintptr_t)u64(p + 0x430);
        sr.star = valid_ptr(sp) ? sstr(sp + 0x20) : "";
        for (uint32_t sbid : read_ref_array(p + 0x570)) {
            uintptr_t sb = slot_obj(base, RVA_STARBASE_DB, sbid);
            if (!sb) continue;
            uint32_t station = u32(sb + 0x98) & 0xFFFFFFU;
            uintptr_t ship = slot_obj(base, RVA_SHIP_DB, station);
            if (!ship) continue;
            uint32_t fleet = u32(ship + 0x9C0) & 0xFFFFFFU;
            auto it = fleet_owner.find(fleet);
            if (it != fleet_owner.end()) { sr.owner = it->second; break; }
        }
        uintptr_t ldata = (uintptr_t)u64(p + 0x590);
        uint32_t ln = u32(p + 0x59C);
        if (valid_ptr(ldata) && ln > 0 && ln < 64) {
            std::vector<uint8_t> raw((size_t)ln * 0x20);
            if (rd(ldata, raw.data(), raw.size())) {
                for (uint32_t i = 0; i < ln; i++) {
                    uint32_t to = 0;
                    memcpy(&to, raw.data() + i * 0x20 + 0x08, 4);
                    to &= 0xFFFFFFU;
                    if (to != 0xFFFFFFU && to != id) sr.lanes.push_back(to);
                }
            }
        }
        int lv = native_intel_level(base, cptr, p);
        sr.intel = (uint8_t)(lv < 0 ? 0 : lv > 4 ? 4 : lv);
        ob.system_intel_counts[sr.intel]++;
        sys_index[id] = sraw.size();
        sraw.push_back(std::move(sr));
    }
    std::set<uint32_t> known;
    for (auto& sr : sraw) {
        if (sr.owner == cid) {
            known.insert(sr.id);
            ob.own_system_ids.push_back(sr.id);
        }
    }
    std::set<uint32_t> adjacent;
    for (const SysRaw& sr : sraw) {
        if (sr.owner == cid) {
            for (uint32_t to : sr.lanes) {
                if (sys_index.count(to)) { adjacent.insert(to); known.insert(to); }
            }
        }
    }
    for (const SysRaw& sr : sraw) {
        ObsSystem os;
        os.id = sr.id;
        os.name_key = sr.name_key;
        os.star_class = sr.star;
        os.owner_id = sr.owner;
        os.is_own = (sr.owner == cid);
        os.is_adjacent = adjacent.count(sr.id) != 0;
        os.intel_level = sr.intel;
        os.lanes = sr.lanes;
        os.ptr = sr.ptr;
        ob.all_systems.push_back(os);
        if (known.count(sr.id)) ob.systems.push_back(std::move(os));
    }
    {
        std::map<uint32_t, uint8_t> sys_intel;
        for (const auto& os : ob.all_systems) sys_intel[os.id] = os.intel_level;
        for (auto& wp : all_world_planets) {
            bool vis = wp.owner_id != INVALID_ID || wp.colony_id != INVALID_ID ||
                       known.count(wp.system_id) != 0;
            if (!vis) {
                auto it = sys_intel.find(wp.system_id);
                if (it != sys_intel.end() && it->second >= 2) vis = true;
            }
            if (vis) ob.world_planets.push_back(std::move(wp));
        }
    }
    // fleet location map + visible foreign fleets (native CalcIsHiddenFrom/cloak check)
    {
        std::map<uint32_t, uint32_t> fleet_system;
        for (const SysRaw& sr : sraw) {
            auto fids = read_ref_array(sr.ptr + 0x1038);
            if (fids.empty()) continue;
            uint32_t sys_raw = u32(sr.ptr + 0x08);
            int detection = 0;
            bool detection_ready = false;
            for (uint32_t fid : fids) {
                fleet_system.emplace(fid, sr.id);
                auto oit = fleet_owner.find(fid);
                if (oit == fleet_owner.end() || oit->second == cid) continue;
                if (sr.intel == 0) continue;
                uint32_t owner = oit->second;
                uintptr_t fp = slot_obj(base, RVA_FLEET_DB, fid);
                if (!fp) continue;
                (void)sys_raw; (void)detection; (void)detection_ready;
                if (fleet_hidden_fast(fp)) continue;
                ObsFleet of;
                of.fleet_id = fid;
                of.owner_id = owner;
                of.system_id = sr.id;
                of.is_own = false;
                of.class_id = u8(fp + 0x1278);
                of.class_key = ship_class_key(of.class_id);
                of.military_power = (double)i64(fp + 0x308) / 100000.0;
                uint32_t sc = u32(fp + 0x32C);
                of.ship_count = sc < 100000 ? sc : 0;
                of.template_id = u32(fp + 0x3D0) & 0xFFFFFFU;
                of.name_key = sstr(fp + 0x408);
                country_relation_flags_fast(cptr, owner, &of.has_communications, &of.at_war);
                of.hostile = of.at_war;
                of.in_combat = fleet_in_combat(fp);
                of.combat = collect_combat_stats(fp);
                // Only expose local motion of already visible contacts, never orders or drive stats.
                fill_fleet_position(fp, of);
                if (of.coord_origin != of.system_id) of.has_coord = false;
                ob.foreign_fleets.push_back(std::move(of));
            }
        }
        for (auto& of : ob.fleets) {
            auto it = fleet_system.find(of.fleet_id);
            if (it != fleet_system.end()) of.system_id = it->second;
        }
    }
    // market (core commodities; stockpile from our stocks)
    uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
    uintptr_t market = valid_ptr(gs) ? (uintptr_t)u64(gs + 0xAD8) : 0;
    if (valid_ptr(market)) {
        ob.market_enabled = u8(market + 0x128) != 0;
        uintptr_t rdb = (uintptr_t)u64(base + RVA_RES_DB);
        uintptr_t arr = valid_ptr(rdb) ? (uintptr_t)u64(rdb + 0x08) : 0;
        uint32_t n = valid_ptr(rdb) ? u32(rdb + 0x14) : 0;
        static const char* core[] = {"energy", "minerals", "food", "consumer_goods", "alloys"};
        static const char* strat_res[] = {"volatile_motes", "exotic_gases", "rare_crystals",
                                          "sr_living_metal", "sr_zro", "sr_dark_matter",
                                          "living_metal", "zro", "dark_matter"};
        static const char* strat_tech[] = {"volatile_motes", "exotic_gases", "rare_crystals",
                                           "living_metal", "zro", "dark_matter",
                                           "living_metal", "zro", "dark_matter"};
        std::set<std::string> tech_keys = researched_tech_keys(cptr);
        bool filter_ok = !tech_keys.empty();
        if (valid_ptr(arr) && n > 0 && n <= 256) {
            for (uint32_t i = 0; i < n; i++) {
                uintptr_t res = (uintptr_t)u64(arr + (uintptr_t)i * 8);
                if (!valid_ptr(res)) continue;
                std::string key = sstr(res + 0x30);
                bool allowed = false;
                for (const char* ck : core) if (key == ck) { allowed = true; break; }
                if (!allowed && filter_ok) {
                    for (size_t k = 0; k < sizeof(strat_res) / sizeof(strat_res[0]); k++) {
                        if (key == strat_res[k] && tech_keys.count(strat_tech[k])) {
                            allowed = true;
                            break;
                        }
                    }
                } else if (!allowed && !filter_ok) {
                    for (const char* sk : strat_res) if (key == sk) { allowed = true; break; }
                }
                if (!allowed) continue;
                int64_t amt = i64(res + 0x158);
                int64_t price = i64(res + 0x160);
                if (amt <= 0 || price <= 0) continue;
                ObsMarketRes mr;
                mr.key = key;
                mr.batch_size = (double)amt / 100000.0;
                double unit = (mr.batch_size > 0) ? ((double)price / 100000.0) / mr.batch_size : 1.0;
                mr.unit_price = unit;
                mr.buy_price = unit * 1.3;
                mr.sell_price = unit * 0.7;
                auto sit = ob.stocks.find(key);
                mr.stockpile = sit == ob.stocks.end() ? 0.0 : sit->second;
                ob.market.push_back(std::move(mr));
            }
        }
        uintptr_t mdata = (uintptr_t)u64(market + 0x50);
        uint32_t mcnt = u32(market + 0x5C);
        uint32_t raw_id = u32(cptr + 0x20);
        uint32_t cid_lo = raw_id & 0xFFFFFFU;
        if (valid_ptr(mdata) && mcnt > 0 && mcnt <= 4096) {
            for (uint32_t i = 0; i < mcnt; i++) {
                uintptr_t item = mdata + (uintptr_t)i * 0x30;
                uintptr_t trade = item + 0x08;
                uint32_t tc = u32(trade + 0x14);
                if ((tc & 0xFFFFFFU) != cid_lo && tc != raw_id) continue;
                ObsMonthlyTrade ot;
                ot.order_id = i32(item + 0x28);
                uintptr_t res = (uintptr_t)u64(trade + 0x08);
                ot.resource = valid_ptr(res) ? sstr(res + 0x30) : "";
                uint32_t tt = u32(trade + 0x10);
                ot.action = tt == 0 ? "buy" : tt == 1 ? "sell" : "unknown";
                ot.amount = i32(item + 0x20);
                ot.price = i32(item + 0x24);
                ob.monthly_trades.push_back(std::move(ot));
            }
        }
    }
    // relations visible to observing country
    {
        uintptr_t rel_base = cptr + (0x2C08 - 0xC0);
        uintptr_t rdata = (uintptr_t)u64(rel_base + 0x18);
        uint32_t rcnt = u32(rel_base + 0x20);
        uint32_t raw_id = u32(cptr + 0x20);
        if (valid_ptr(rdata) && rcnt > 0 && rcnt < 1000) {
            for (uint32_t i = 0; i < rcnt; i++) {
                uintptr_t rel = (uintptr_t)u64(rdata + (uintptr_t)i * 8);
                if (!valid_ptr(rel)) continue;
                if (u32(rel + 0x08) != raw_id) continue;
                uint32_t other_ref = u32(rel + 0x0C);
                uint32_t other = other_ref & 0xFFFFFFU;
                if (other == 0xFFFFFFU || other == (raw_id & 0xFFFFFFU)) continue;
                uint8_t b0 = u8(rel + 0x120), b1 = u8(rel + 0x121), b2 = u8(rel + 0x122);
                ObsRelation orr;
                orr.country_id = other;
                orr.communications = (b0 & 0x08) != 0;
                orr.contact = (b2 & 0x01) != 0;
                orr.pacts = (uint32_t)((b1 & 0x08 ? 1 : 0) | (b1 & 0x10 ? 2 : 0) |
                                       (b1 & 0x20 ? 4 : 0));
                bool comm_fast = false, war_fast = false;
                country_relation_flags_fast(cptr, other, &comm_fast, &war_fast);
                if (comm_fast) orr.communications = true;
                orr.at_war = war_fast;
                orr.hostile = war_fast;
                ob.relations.push_back(std::move(orr));
            }
        }
    }
    // open event windows for this country (filtered by OPE country)
    if (valid_ptr(gs)) {
        uintptr_t edata = (uintptr_t)u64(gs + 0x180);
        int32_t ecnt = i32(gs + 0x18C);
        if (valid_ptr(edata) && ecnt > 0 && ecnt <= 512) {
            for (int32_t i = 0; i < ecnt; i++) {
                uintptr_t ope = (uintptr_t)u64(edata + (uintptr_t)i * 8);
                if (!valid_ptr(ope)) continue;
                uint32_t ope_country = u32(ope + 0x184) & 0xFFFFFFU;
                if (ope_country != 0xFFFFFFU && ope_country != cid) continue;
                ObsEventWindow ew;
                ew.window_id = u32(ope + 0x180);
                uintptr_t handle = (uintptr_t)u64(ope + 0x08);
                uintptr_t ev = valid_ptr(handle) ? (uintptr_t)u64(handle) : 0;
                if (valid_ptr(ev)) {
                    ew.event_key = sstr(ev + 0x20);
                    ew.option_count = u32(ev + 0x5F4);
                    uintptr_t odata = (uintptr_t)u64(ev + 0x5E8);
                    uint32_t ocount = ew.option_count;
                    if (valid_ptr(odata) && ocount > 0 && ocount < 64) {
                        uintptr_t scope = ope + 0x10;
                        for (uint32_t oi = 0; oi < ocount; oi++) {
                            uintptr_t opt = (uintptr_t)u64(odata + (uintptr_t)oi * 0x10);
                            ObsEventOption eo;
                            eo.index = oi;
                            if (valid_ptr(opt)) {
                                uintptr_t pot = 0;
                                if (native_call(0x25675F0UL, opt, scope, 1, 1, &pot))
                                    eo.potential = (pot & 0xFF) != 0;
                                uintptr_t al = 0;
                                if (native_call(0x2568110UL, opt, scope, 0, 0, &al))
                                    eo.allowed = (al & 0xFF) != 0;
                            }
                            ew.options.push_back(eo);
                        }
                    }
                }
                ob.events.push_back(std::move(ew));
            }
        }
    }
    return ob;
}

std::string obs_planets_json(const ObsBundle& ob) {
    std::string o = "[";
    for (size_t i = 0; i < ob.planets.size(); i++) {
        const ObsPlanet& p = ob.planets[i];
        if (i) o += ",";
        o += "{\"planet_id\":" + jnum(p.planet_id) +
             ",\"colony_id\":" + jnum(p.colony_id) +
             ",\"name_key\":" + jesc(p.name_key) +
             ",\"class_key\":" + jesc(p.class_key) +
             ",\"system_id\":" + jnum(p.system_id) +
             ",\"size\":" + jnum((int64_t)p.size) +
             ",\"stability\":" + jnum((int64_t)p.stability) +
             ",\"crime\":" + jnum((int64_t)p.crime) +
             ",\"free_housing\":" + jnum((int64_t)p.free_housing) +
             ",\"free_amenities\":" + jnum((int64_t)p.free_amenities) +
             ",\"pops\":" + jnum((int64_t)p.pops) +
             ",\"districts\":" + jnum(p.districts) +
             ",\"designation_key\":" + jesc(p.designation_key) +
             ",\"governor_id\":" + jnum(p.governor_id) +
             ",\"districts_detail\":[";
        for (size_t k = 0; k < p.district_keys.size(); k++) {
            if (k) o += ",";
            o += "{\"district_id\":" +
                 jnum(k < p.district_ids.size() ? p.district_ids[k] : 0) +
                 ",\"key\":" + jesc(p.district_keys[k]) + ",\"level\":" +
                 jnum(k < p.district_levels.size() ? p.district_levels[k] : 0) + "}";
        }
        o += "],\"jobs\":[";
        for (size_t k = 0; k < p.jobs.size(); k++) {
            if (k) o += ",";
            const ObsJob& j = p.jobs[k];
            o += "{\"key\":" + jesc(j.key) + ",\"workforce\":" + jnum(j.workforce) +
                 ",\"max_workforce\":" + jnum(j.max_workforce) +
                 ",\"limit\":" + jnum(j.limit) +
                 ",\"favorite\":" + jbool(j.favorite) +
                 ",\"automated_workforce_limit\":" + jnum(j.automated_workforce_limit) +
                 ",\"max_automated_workforce_limit\":" + jnum(j.max_automated_workforce_limit) + "}";
        }
        o += "],\"pop_groups\":[";
        for (size_t k = 0; k < p.pop_groups.size(); k++) {
            if (k) o += ",";
            const ObsPopGroup& pg = p.pop_groups[k];
            o += "{\"pop_group_id\":" + jnum(pg.pop_group_id) +
                 ",\"species_id\":" + jnum(pg.species_id) +
                 ",\"species_key\":" + jesc(pg.species_key) +
                 ",\"category_key\":" + jesc(pg.category_key) +
                 ",\"stratum_rank\":" + jnum((int64_t)pg.stratum_rank) +
                 ",\"count\":" + jdouble(pg.count) +
                 ",\"flags\":" + jnum(pg.flags) +
                 ",\"enslaved\":" + jbool(pg.enslaved) +
                 ",\"main_ethic\":" + jesc(pg.main_ethic) + "}";
        }
        o += "],\"zones\":[";
        for (size_t k = 0; k < p.zones.size(); k++) {
            if (k) o += ",";
            const ObsZone& z = p.zones[k];
            o += "{\"zone_id\":" + jnum(z.zone_id) + ",\"key\":" + jesc(z.key) +
                 ",\"buildings\":[";
            for (size_t b = 0; b < z.buildings.size(); b++) {
                if (b) o += ",";
                o += jesc(z.buildings[b]);
            }
            o += "],\"building_ids\":[";
            for (size_t b = 0; b < z.building_ids.size(); b++) {
                if (b) o += ",";
                o += jnum(z.building_ids[b]);
            }
            o += "],\"building_details\":[";
            for (size_t b = 0; b < z.building_details.size(); b++) {
                if (b) o += ",";
                const ObsBuilding& bd = z.building_details[b];
                o += "{\"building_id\":" + jnum(bd.building_id) +
                     ",\"slot\":" + jnum(bd.slot) + ",\"key\":" + jesc(bd.key) +
                     ",\"level\":" + jnum(bd.level) + ",\"ruined\":" + jbool(bd.ruined) +
                     ",\"disabled\":" + jbool(bd.disabled) +
                     ",\"pending_destroy\":" + jbool(bd.pending_destroy) + "}";
            }
            o += "]}";
        }
        o += "],\"construction_queue\":[";
        for (size_t k = 0; k < p.queue.size(); k++) {
            const ObsQueueItem& q = p.queue[k];
            if (k) o += ",";
            o += "{\"item_id\":" + jnum(q.item_id) + ",\"key\":" + jesc(q.key) +
                 ",\"type\":" + jesc(q.type) + ",\"progress\":" + jnum(q.progress) +
                 ",\"total\":" + jnum(q.total) +
                 ",\"remaining_days\":" + jnum(q.remaining_days) + "}";
        }
        o += "]}";
    }
    o += "]";
    return o;
}

std::string obs_world_planets_json(const ObsBundle& ob) {
    std::string o = "[";
    for (size_t i = 0; i < ob.world_planets.size(); i++) {
        const ObsWorldPlanet& p = ob.world_planets[i];
        if (i) o += ",";
        o += "{\"planet_id\":" + jnum(p.planet_id) + ",\"system_id\":" + jnum(p.system_id) +
             ",\"owner_id\":" + jnum(p.owner_id) + ",\"colony_id\":" + jnum(p.colony_id) +
             ",\"name_key\":" + jesc(p.name_key) + ",\"class_key\":" + jesc(p.class_key) +
             ",\"size\":" + jnum((int64_t)p.size) +
             ",\"has_anomaly\":" + jbool(!p.anomaly_key.empty()) +
             ",\"anomaly_key\":" + jesc(p.anomaly_key) + "}";
    }
    o += "]";
    return o;
}

std::string obs_combat_fleet_json(const ObsCombatFleetStat& s) {
    auto pairs = [](const std::vector<ObsCombatShipCount>& v) {
        std::string o = "[";
        for (size_t i = 0; i < v.size(); i++) {
            if (i) o += ",";
            o += "{\"ship_class\":" + jesc(v[i].ship_class) +
                 ",\"count\":" + jnum(v[i].count) + "}";
        }
        o += "]";
        return o;
    };
    return "{\"fleet_id\":" + jnum(s.fleet_id) +
           ",\"owner_id\":" + jnum(s.owner_id) +
           ",\"class_id\":" + jnum(s.class_id) +
           ",\"class_key\":" + jesc(ship_class_key(s.class_id)) +
           ",\"owner_name\":" + jesc(s.owner_name) +
           ",\"fleet_name\":" + jesc(s.fleet_name) +
           ",\"lost\":" + pairs(s.lost) +
           ",\"roster\":" + pairs(s.roster) + "}";
}

std::string obs_combat_stats_json(const ObsCombatStats& c) {
    std::string o = "{\"date\":" + jnum(c.date) +
                    ",\"end_reason\":" + jnum(c.end_reason) +
                    ",\"own\":" + (c.has_own ? obs_combat_fleet_json(c.own) : "null");
    auto fleets = [&]() {
        std::string s = "[";
        for (size_t i = 0; i < c.fleets.size(); i++) {
            if (i) s += ",";
            s += obs_combat_fleet_json(c.fleets[i]);
        }
        return s + "]";
    };
    auto dmg = [&](const std::vector<ObsCombatDamageRow>& v) {
        std::string s = "[";
        for (size_t i = 0; i < v.size(); i++) {
            if (i) s += ",";
            char buf[256];
            snprintf(buf, sizeof buf,
                     "{\"fleet_index\":%d,\"v\":[%.4f,%.4f,%.4f,%.4f,%.4f,%.4f]}",
                     v[i].fleet_index, v[i].v[0], v[i].v[1], v[i].v[2], v[i].v[3],
                     v[i].v[4], v[i].v[5]);
            s += buf;
        }
        return s + "]";
    };
    auto hits = [&](const std::vector<ObsCombatHitRow>& v) {
        std::string s = "[";
        for (size_t i = 0; i < v.size(); i++) {
            if (i) s += ",";
            s += "{\"fleet_index\":" + jnum(v[i].fleet_index) +
                 ",\"hits\":" + jnum(v[i].hits) +
                 ",\"misses\":" + jnum(v[i].misses) +
                 ",\"evades\":" + jnum(v[i].evades) + "}";
        }
        return s + "]";
    };
    auto tgt = [&](const std::vector<ObsCombatTargetRow>& v) {
        std::string s = "[";
        for (size_t i = 0; i < v.size(); i++) {
            if (i) s += ",";
            s += "{\"fleet_index\":" + jnum(v[i].fleet_index) +
                 ",\"a\":" + jnum(v[i].a) + ",\"b\":" + jnum(v[i].b) + "}";
        }
        return s + "]";
    };
    o += ",\"fleets\":" + fleets();
    o += ",\"damage_out\":" + dmg(c.dmg_out);
    o += ",\"damage_in\":" + dmg(c.dmg_in);
    o += ",\"hits_out\":" + hits(c.hits_out);
    o += ",\"hits_in\":" + hits(c.hits_in);
    o += ",\"targets_out\":" + tgt(c.tgt_out);
    o += ",\"targets_in\":" + tgt(c.tgt_in);
    o += "}";
    return o;
}

std::string obs_fleet_row_json(const ObsFleet& f) {
    char pb[32];
    snprintf(pb, sizeof pb, "%.2f", f.military_power);
    std::string o = "{\"fleet_id\":" + jnum(f.fleet_id) + ",\"name_key\":" + jesc(f.name_key) +
                    ",\"owner_id\":" + jnum(f.owner_id) +
                    ",\"system_id\":" + jnum(f.system_id) +
                    ",\"is_own\":" + jbool(f.is_own) +
                    ",\"ship_class\":" + jesc(f.class_key) +
                    ",\"ship_class_id\":" + jnum(f.class_id) +
                    ",\"military_power\":" + pb +
                    ",\"ship_count\":" + jnum(f.ship_count) +
                    ",\"template_id\":" + jnum(f.template_id) +
                    ",\"in_combat\":" + jbool(f.in_combat);
    if (f.stance >= 0) o += ",\"stance\":" + jnum(f.stance);
    if (!f.is_own) {
        o += ",\"at_war\":" + jbool(f.at_war) +
             ",\"communications\":" + jbool(f.has_communications);
    }
    if (!f.ships.empty()) {
        o += ",\"ships\":[";
        for (size_t i = 0; i < f.ships.size(); i++) {
            if (i) o += ",";
            o += "{\"ship_id\":" + jnum(f.ships[i].ship_id) +
                 ",\"design_id\":" + jnum(f.ships[i].design_id) + "}";
        }
        o += "]";
    }
    if (f.has_coord) {
        char xb[64];
        snprintf(xb, sizeof xb, "{\"x\":%.1f,\"y\":%.1f,\"z\":%.1f,\"origin\":%u}", f.x, f.y,
                 f.z, (unsigned)f.coord_origin);
        o += ",\"pos\":";
        o += xb;
    }
    o += ",\"in_ftl\":" + jbool(f.in_ftl) + ",\"cloaked\":" + jbool(f.cloaked) +
         ",\"has_jump_drive\":" + jbool(f.has_jump_drive);
    if (f.has_jump_drive) {
        char jb[32];
        snprintf(jb, sizeof jb, "%.1f", f.jump_range);
        o += ",\"jump_range\":";
        o += jb;
    }
    if (f.is_own && f.order_fields_known) {
        o += ",\"orders\":[";
        for (size_t i = 0; i < f.orders.size(); i++) {
            const ObsOrderInfo& oi = f.orders[i];
            if (i) o += ",";
            o += "{\"type\":" + jesc(oi.type) +
                 ",\"vtable_rva\":" + jnum(oi.vtable_rva) +
                 ",\"type_id\":" + jnum(oi.type_id) +
                 ",\"ref_id\":" + jnum((int)oi.ref_id) +
                 ",\"aux\":" + jnum((int)oi.aux) +
                 ",\"executing\":" + jbool(oi.executing) + "}";
        }
        o += "],\"order_count\":" + jnum(f.order_count) +
             ",\"jump_ready\":" + jbool(f.jump_ready);
        if (f.can_cancel_known)
            o += ",\"can_cancel_orders\":" + jbool(f.can_cancel_orders);
    }
    if (f.combat.present) o += ",\"combat_stats\":" + obs_combat_stats_json(f.combat);
    o += "}";
    return o;
}

std::string obs_fleets_json(const ObsBundle& ob) {
    std::string o = "[";
    for (size_t i = 0; i < ob.fleets.size(); i++) {
        if (i) o += ",";
        o += obs_fleet_row_json(ob.fleets[i]);
    }
    o += "]";
    return o;
}

std::string obs_foreign_fleets_json(const ObsBundle& ob) {
    std::string o = "[";
    for (size_t i = 0; i < ob.foreign_fleets.size(); i++) {
        if (i) o += ",";
        o += obs_fleet_row_json(ob.foreign_fleets[i]);
    }
    o += "]";
    return o;
}

// ---- war status -----------------------------------------------------------
// War objects are reached through the country's own relations instead of a war
// database RVA: CRelation::GetWar() is a native call, and exhaustion/side come
// from CWar member functions rather than guessed field offsets.
static const uintptr_t RVA_RELATION_GET_WAR = 0x1EEFC70UL;
static const uintptr_t RVA_WAR_CALC_EXHAUSTION = 0x213A9D0UL;
static const uintptr_t RVA_WAR_IS_ATTACKER = 0x213A6A0UL;
// TPdxRef<CWar>::_pDatabase — lets a war be resolved by id after it dropped out of
// every relation ({qword,ptr} 16B slots at db+24, count at db+32, id at obj+8).
static const uintptr_t RVA_WAR_DB = 0x5733A88UL;
// CWar field map, from CWar::ReadMember / CWar::WriteMembers / CWar::OnEnd:
//   +0x88/+0x94 attacker array/data count, +0xA0/+0xAC defender array/data count
//   (24B SWarParticipant entries, country ref at +8)
//   +0xC8 start year, +0xD0/+0xF0 the two CWarGoal objects
//   +0x136 defender_victory, +0x137 attacker_victory, +0x138 war_ended
// CPeaceOffer::AcceptOffer writes +0x136/+0x137 from its IsAttacker flag and then
// calls CWar::OnEnd, which sets +0x138 — so the pair survives as the war's result.
struct WarRec {
    uint32_t id = 0xFFFFFFFFU;
    bool ended = false;
    bool attacker_won = false;
    bool defender_won = false;
    uint32_t start_year = 0;
    std::vector<uint32_t> attackers;
    std::vector<uint32_t> defenders;
    std::string attacker_goal, defender_goal;
    bool attacker_goal_accomplished = false, attacker_goal_abandoned = false;
    bool defender_goal_accomplished = false, defender_goal_abandoned = false;
};

// One scan of the CWar database turned into raw id -> object. Observations run on every RL
// step and the war list is small, so scan once per observation instead of once per war.
static std::map<uint32_t, uintptr_t> war_index(uintptr_t base) {
    std::map<uint32_t, uintptr_t> by_id;
    for (const Slot& s : scan_db(base, RVA_WAR_DB, 65536)) {
        uint32_t id = u32(s.ptr + 0x20);
        by_id[id] = s.ptr;
        by_id[id & 0xFFFFFFU] = s.ptr;
    }
    return by_id;
}

static void war_read_participants(uintptr_t w, uint32_t off_data, uint32_t off_count,
                                  std::vector<uint32_t>& out) {
    uintptr_t data = (uintptr_t)u64(w + off_data);
    uint32_t n = u32(w + off_count);
    if (!valid_ptr(data) || n == 0 || n > 64) return;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t raw = u32(data + (uintptr_t)i * 24 + 8);
        if (raw == 0xFFFFFFFFU) continue;
        out.push_back(raw & 0xFFFFFFU);
    }
}

static void war_read_goal(uintptr_t goal, std::string& key, bool& accomplished, bool& abandoned) {
    if (!valid_ptr(goal)) return;
    uintptr_t tp = (uintptr_t)u64(goal + 8);
    if (valid_ptr(tp)) {
        uintptr_t data = (uintptr_t)u64(tp + 0x20);
        uint64_t n = u64(tp + 0x28);
        if (valid_ptr(data) && n > 0 && n < 256) {
            key.assign((size_t)n, '\0');
            if (!rd(data, &key[0], (size_t)n)) key.clear();
            while (!key.empty() && key.back() == '\0') key.pop_back();
        }
    }
    accomplished = u8(goal + 0x1D) != 0;
    abandoned = u8(goal + 0x1C) != 0;
}

static bool war_read(uintptr_t w, WarRec& r) {
    if (!valid_ptr(w)) return false;
    r.id = u32(w + 0x20);
    r.ended = u8(w + 0x138) != 0;
    r.attacker_won = u8(w + 0x137) != 0;
    r.defender_won = u8(w + 0x136) != 0;
    r.start_year = u32(w + 0xC8);
    war_read_participants(w, 0x88, 0x94, r.attackers);
    war_read_participants(w, 0xA0, 0xAC, r.defenders);
    war_read_goal(w + 0xD0, r.attacker_goal, r.attacker_goal_accomplished,
                  r.attacker_goal_abandoned);
    war_read_goal(w + 0xF0, r.defender_goal, r.defender_goal_accomplished,
                  r.defender_goal_abandoned);
    return true;
}

// ---- war terminal cache ----------------------------------------------------
// CWar objects are reaped soon after CWar::OnEnd, so a war that ends between two
// observations would otherwise drop out without leaving a verdict.  The OnEnd detour
// snapshots the record (participants, goals, date, end reason) before the engine
// clears it; every observed ended war is also cached as a fallback.
std::mutex g_war_term_mu;
std::map<uint32_t, std::string> g_war_term;

std::string war_goal_fields_json(const WarRec& rec) {
    std::string o = ",\"attacker_goal\":" + jesc(rec.attacker_goal) +
                    ",\"defender_goal\":" + jesc(rec.defender_goal) +
                    ",\"attacker_goal_accomplished\":" + jbool(rec.attacker_goal_accomplished) +
                    ",\"attacker_goal_abandoned\":" + jbool(rec.attacker_goal_abandoned) +
                    ",\"defender_goal_accomplished\":" + jbool(rec.defender_goal_accomplished) +
                    ",\"defender_goal_abandoned\":" + jbool(rec.defender_goal_abandoned);
    return o;
}

std::string war_participants_json(const WarRec& rec) {
    std::string o = ",\"attackers\":[";
    for (size_t i = 0; i < rec.attackers.size(); i++) {
        if (i) o += ",";
        o += jnum((int64_t)rec.attackers[i]);
    }
    o += "],\"defenders\":[";
    for (size_t i = 0; i < rec.defenders.size(); i++) {
        if (i) o += ",";
        o += jnum((int64_t)rec.defenders[i]);
    }
    o += "]";
    return o;
}

bool war_terminal_cached(uint32_t id) {
    std::lock_guard<std::mutex> lk(g_war_term_mu);
    return g_war_term.find(id) != g_war_term.end();
}

void cache_war_terminal(uintptr_t w, int status) {
    WarRec rec;
    if (!war_read(w, rec)) return;
    if (rec.id == 0xFFFFFFFFU) return;
    if (war_terminal_cached(rec.id)) return;
    GameMeta m = read_gmeta();
    rec.ended = true;
    std::string o = "{\"war_id\":" + jnum((int64_t)rec.id) +
                    ",\"attacker_won\":" + jbool(rec.attacker_won) +
                    ",\"defender_won\":" + jbool(rec.defender_won) +
                    ",\"started_year\":" + jnum((int64_t)rec.start_year) +
                    ",\"raw_date\":" + jnum((int64_t)m.raw_date) +
                    ",\"day\":" + jnum((int64_t)m.day) +
                    ",\"year\":" + jnum((int64_t)m.year) +
                    ",\"month\":" + jnum((int64_t)m.month) +
                    ",\"day_of_month\":" + jnum((int64_t)m.dom) +
                    ",\"status\":" + jnum((int64_t)status) +
                    war_participants_json(rec) + war_goal_fields_json(rec) + "}";
    std::lock_guard<std::mutex> lk(g_war_term_mu);
    g_war_term.emplace(rec.id, std::move(o));
}

std::string war_cached_json(uint32_t id) {
    std::lock_guard<std::mutex> lk(g_war_term_mu);
    auto it = g_war_term.find(id);
    return it == g_war_term.end() ? "null" : it->second;
}

std::string obs_war_terminals_json() {
    std::string o = "[";
    std::lock_guard<std::mutex> lk(g_war_term_mu);
    bool first = true;
    for (const auto& kv : g_war_term) {
        if (!first) o += ",";
        first = false;
        o += kv.second;
    }
    o += "]";
    return o;
}

// A loaded save can reuse the same CWar ids (e.g. war_id 0) as a previous
// episode in this process; stale terminal cache entries would otherwise make
// the new episode look already ended on its first observe.
void clear_war_terminal_cache() {
    std::lock_guard<std::mutex> lk(g_war_term_mu);
    g_war_term.clear();
}

static bool war_has_country(const WarRec& r, uint32_t raw) {
    uint32_t want = raw & 0xFFFFFFU;
    for (uint32_t a : r.attackers) {
        if (a == raw || (a & 0xFFFFFFU) == want) return true;
    }
    for (uint32_t d : r.defenders) {
        if (d == raw || (d & 0xFFFFFFU) == want) return true;
    }
    return false;
}

std::string obs_war_json(uintptr_t base, uintptr_t cptr) {
    std::string empty = "{\"at_war\":false,\"count\":0,\"wars\":[]}";
    if (!valid_ptr(cptr)) return empty;
    uint32_t raw_full = u32(cptr + 0x20);
    uint32_t raw_id = raw_full & 0xFFFFFFU;
    uintptr_t rel_base = cptr + (0x2C08 - 0xC0);
    uintptr_t rdata = (uintptr_t)u64(rel_base + 0x18);
    uint32_t rcnt = u32(rel_base + 0x20);
    if (!valid_ptr(rdata) || rcnt == 0 || rcnt >= 1000) return empty;
    // CRelation keeps a CPdxArray<TPdxRef<CWar>> at +0xE0: data at +0xE8, count at +0xF4.
    // Reading ids directly avoids CRelation::GetWar and survives wars whose participant
    // arrays were already emptied by CWar::RemoveAllParticipants.  A pair owns two
    // CRelation rows (one per direction) and the engine attaches the war to only one of
    // them, so accept either direction and dedupe by war pointer + opponent.
    struct Hit {
        uintptr_t war;
        uint32_t opponent;
    };
    std::vector<Hit> hits;
    std::map<uint32_t, uintptr_t> wdb = war_index(base);
    for (uint32_t i = 0; i < rcnt; i++) {
        uintptr_t rel = (uintptr_t)u64(rdata + (uintptr_t)i * 8);
        if (!valid_ptr(rel)) continue;
        uint32_t a = u32(rel + 0x08), b = u32(rel + 0x0C);
        bool fwd = a == raw_full || (a & 0xFFFFFFU) == raw_id;
        bool rev = b == raw_full || (b & 0xFFFFFFU) == raw_id;
        if (!fwd && !rev) continue;
        uint32_t other_raw = fwd ? b : a;
        uint32_t other = other_raw & 0xFFFFFFU;
        if (other == 0xFFFFFFU || other == raw_id) continue;
        uintptr_t ids = (uintptr_t)u64(rel + 0xE8);
        uint32_t nids = u32(rel + 0xF4);
        if (!valid_ptr(ids) || nids == 0 || nids > 32) continue;
        for (uint32_t k = 0; k < nids; k++) {
            uint32_t wid = u32(ids + (uintptr_t)k * 4);
            auto it = wdb.find(wid);
            if (it == wdb.end()) {
                it = wdb.find(wid & 0xFFFFFFU);
                if (it == wdb.end()) continue;
            }
            WarRec rec;
            if (!war_read(it->second, rec) || !war_has_country(rec, raw_full)) continue;
            bool dup = false;
            for (const Hit& h : hits) {
                if (h.war == it->second && h.opponent == other) {
                    dup = true;
                    break;
                }
            }
            if (!dup) hits.push_back({it->second, other});
        }
    }
    if (hits.empty()) return empty;
    std::vector<uintptr_t> order;
    std::map<uintptr_t, std::vector<uint32_t>> grouped;
    for (const Hit& h : hits) {
        if (grouped.find(h.war) == grouped.end()) order.push_back(h.war);
        grouped[h.war].push_back(h.opponent);
    }
    size_t live = 0;
    std::string o = "{\"at_war\":";
    std::string body;
    for (size_t wi = 0; wi < order.size(); wi++) {
        uintptr_t w = order[wi];
        WarRec rec;
        if (!war_read(w, rec)) continue;
        if (rec.ended) cache_war_terminal(w, -1);
        bool ours = war_has_country(rec, raw_id);
        if (ours && !rec.ended) live++;
        const char* outcome = "null";
        if (rec.ended) {
            if (rec.attacker_won) outcome = "\"attacker_win\"";
            else if (rec.defender_won) outcome = "\"defender_win\"";
            else outcome = "\"status_quo\"";
        }
        uintptr_t is_att = 0, ex_own = 0;
        bool side_ok = native_call(RVA_WAR_IS_ATTACKER, w, (uintptr_t)&raw_id, 0, 0, &is_att);
        bool own_ok = native_call(RVA_WAR_CALC_EXHAUSTION, w, cptr, 0, 0, &ex_own);
        char eb[32];
        if (own_ok) {
            snprintf(eb, sizeof eb, "%.2f",
                     (double)(int64_t)(int32_t)(uint32_t)ex_own / 100000.0);
        }
        if (!body.empty()) body += ",";
        body += "{\"war\":" + jptr(w);
        body += ",\"war_id\":" + jnum((int64_t)rec.id);
        body += ",\"started_year\":" + jnum((int64_t)rec.start_year);
        body += ",\"ended\":" + jbool(rec.ended);
        body += ",\"outcome\":";
        body += outcome;
        body += ",\"side\":";
        if (ours && side_ok) {
            body += jesc((is_att & 0xFFU) ? "attacker" : "defender");
        } else {
            body += "\"unknown\"";
        }
        if (rec.ended && ours) {
            bool we_won = (is_att & 0xFFU) ? rec.attacker_won : rec.defender_won;
            bool we_lost = (is_att & 0xFFU) ? rec.defender_won : rec.attacker_won;
            body += ",\"outcome_for_us\":";
            body += !side_ok ? "\"unknown\"" : (we_won ? "\"win\"" : (we_lost ? "\"loss\"" : "\"draw\""));
        } else {
            body += ",\"outcome_for_us\":null";
        }
        body += ",\"our_exhaustion\":";
        body += own_ok ? std::string(eb) : std::string("null");
        body += war_participants_json(rec);
        body += war_goal_fields_json(rec);
        body += ",\"opponents\":[";
        for (size_t k = 0; k < grouped[w].size(); k++) {
            uint32_t oc = grouped[w][k];
            if (k) body += ",";
            uint32_t oraw = 0;
            uintptr_t ocp = find_country(base, oc, &oraw);
            uintptr_t ex_o = 0;
            bool ok = valid_ptr(ocp) &&
                      native_call(RVA_WAR_CALC_EXHAUSTION, w, ocp, 0, 0, &ex_o);
            char ob[32];
            if (ok) {
                snprintf(ob, sizeof ob, "%.2f",
                         (double)(int64_t)(int32_t)(uint32_t)ex_o / 100000.0);
            }
            body += "{\"country_id\":" + jnum(oc) + ",\"exhaustion\":";
            body += ok ? std::string(ob) : std::string("null");
            body += "}";
        }
        body += "]}";
    }
    if (body.empty()) return empty;
    o += jbool(live > 0);
    o += ",\"count\":" + jnum((int64_t)order.size()) + ",\"wars\":[" + body;
    o += "],\"exhaustion_scale\":100000}";
    return o;
}

// Wars are reaped soon after CWar::OnEnd (+0x138) flips, so an ended war can be gone
// from every relation before the next observation.  Callers therefore replay the ids
// they saw while it was live and read the same result fields straight from the CWar
// database.  One entry is emitted per requested id, `present` telling whether the
// object still exists.
std::string obs_tracked_wars_json(uintptr_t base, const std::vector<uint32_t>& ids) {
    std::string o = "[";
    if (ids.empty()) return "[]";
    // One database scan for the whole batch: a per-id resolve would rescan every time.
    std::map<uint32_t, uintptr_t> by_id = war_index(base);
    for (size_t i = 0; i < ids.size(); i++) {
        if (i) o += ",";
        auto it = by_id.find(ids[i]);
        uintptr_t w = it == by_id.end() ? 0 : it->second;
        WarRec rec;
        bool ok = war_read(w, rec);
        if (ok && rec.id == ids[i] && rec.ended) cache_war_terminal(w, -1);
        o += "{\"war_id\":" + jnum((int64_t)ids[i]) +
             ",\"present\":" + jbool(ok && rec.id == ids[i]);
        if (ok && rec.id == ids[i]) {
            o += ",\"ended\":" + jbool(rec.ended);
            o += ",\"attacker_won\":" + jbool(rec.attacker_won);
            o += ",\"defender_won\":" + jbool(rec.defender_won);
            o += ",\"started_year\":" + jnum((int64_t)rec.start_year);
            o += war_participants_json(rec);
            o += war_goal_fields_json(rec);
        } else {
            o += ",\"ended\":null,\"attacker_won\":null,\"defender_won\":null";
        }
        o += ",\"terminal\":" + war_cached_json(ids[i]);
        o += "}";
    }
    o += "]";
    return o;
}

std::string obs_galaxy_json(const ObsBundle& ob) {
    auto sys_row = [](const ObsSystem& s) {
        std::string o = "{\"system_id\":" + jnum(s.id) + ",\"name_key\":" +
                        jesc(s.name_key) + ",\"star_class\":" + jesc(s.star_class) +
                        ",\"owner_id\":" + jnum(s.owner_id) +
                        ",\"intel_level\":" + jnum(s.intel_level) +
                        ",\"is_own\":" + jbool(s.is_own) +
                        ",\"is_adjacent\":" + jbool(s.is_adjacent) + ",\"lanes\":[";
        for (size_t k = 0; k < s.lanes.size(); k++) {
            if (k) o += ",";
            o += jnum(s.lanes[k]);
        }
        o += "]}";
        return o;
    };
    std::string o = "{\"known_systems\":[";
    for (size_t i = 0; i < ob.systems.size(); i++) {
        if (i) o += ",";
        o += sys_row(ob.systems[i]);
    }
    o += "],\"systems\":[";
    for (size_t i = 0; i < ob.all_systems.size(); i++) {
        if (i) o += ",";
        o += sys_row(ob.all_systems[i]);
    }
    o += "],\"own_systems\":[";
    for (size_t i = 0; i < ob.own_system_ids.size(); i++) {
        if (i) o += ",";
        o += jnum(ob.own_system_ids[i]);
    }
    o += "],\"visibility_filter\":\"own_entities_full; systems include native GetIntelLevel and global galaxy objects (native AI-aligned); foreign fleets filtered by native CalcIsHiddenFrom/cloaking detection; foreign planets compact world list\"}";
    return o;
}

std::string obs_market_json(const ObsBundle& ob) {
    std::string o = "{\"is_galactic_market\":" + jbool(ob.market_enabled) + ",\"resources\":[";
    for (size_t i = 0; i < ob.market.size(); i++) {
        const ObsMarketRes& r = ob.market[i];
        if (i) o += ",";
        char b1[32], b2[32], b3[32], b4[32];
        snprintf(b1, sizeof b1, "%.4f", r.batch_size);
        snprintf(b2, sizeof b2, "%.4f", r.buy_price);
        snprintf(b3, sizeof b3, "%.4f", r.sell_price);
        snprintf(b4, sizeof b4, "%.1f", r.stockpile);
        o += "{\"key\":" + jesc(r.key) + ",\"batch_size\":" + b1 +
             ",\"buy_price\":" + b2 + ",\"sell_price\":" + b3 +
             ",\"stockpile\":" + b4 + "}";
    }
    o += "],\"monthly_trades\":[";
    for (size_t i = 0; i < ob.monthly_trades.size(); i++) {
        const ObsMonthlyTrade& t = ob.monthly_trades[i];
        if (i) o += ",";
        o += "{\"order_id\":" + jnum(t.order_id) + ",\"resource\":" + jesc(t.resource) +
             ",\"action\":" + jesc(t.action) + ",\"amount\":" + jnum(t.amount) +
             ",\"price_limit\":" + jnum(t.price) + "}";
    }
    o += "],\"active_monthly_trades_count\":" + jnum((int64_t)ob.monthly_trades.size()) + "}";
    return o;
}

std::string obs_diplomacy_json(const ObsBundle& ob) {
    std::string o = "{\"known_countries\":[";
    for (size_t i = 0; i < ob.relations.size(); i++) {
        const ObsRelation& r = ob.relations[i];
        if (i) o += ",";
        o += "{\"country_id\":" + jnum(r.country_id) +
             ",\"communications\":" + jbool(r.communications) +
             ",\"contact\":" + jbool(r.contact) +
             ",\"at_war\":" + jbool(r.at_war) +
             ",\"pacts\":" + jnum(r.pacts) + "}";
    }
    o += "]}";
    return o;
}

std::string obs_events_json(const ObsBundle& ob) {
    std::string o = "{\"popup\":" + jbool(ob.popup) + ",\"open_windows\":[";
    for (size_t i = 0; i < ob.events.size(); i++) {
        const ObsEventWindow& e = ob.events[i];
        if (i) o += ",";
        o += "{\"window_id\":" + jnum(e.window_id) + ",\"event_key\":" +
             jesc(e.event_key) + ",\"option_count\":" + jnum(e.option_count) +
             ",\"options\":[";
        for (size_t k = 0; k < e.options.size(); k++) {
            if (k) o += ",";
            o += "{\"index\":" + jnum(e.options[k].index) +
                 ",\"potential\":" + jbool(e.options[k].potential) +
                 ",\"allowed\":" + jbool(e.options[k].allowed) + "}";
        }
        o += "]}";
    }
    o += "],\"open_count\":" + jnum((int64_t)ob.events.size()) + "}";
    return o;
}

std::string obs_candidates_json(uintptr_t base, uint32_t cid, uintptr_t cptr,
                                const ObsBundle& ob, const std::vector<AreaObs>& areas) {
    std::string o = "{";
    auto str_arr = [&](const char* key, const std::vector<std::string>& vals, bool& first) {
        if (!first) o += ",";
        first = false;
        o += jesc(key) + ":[";
        for (size_t i = 0; i < vals.size(); i++) {
            if (i) o += ",";
            o += jesc(vals[i]);
        }
        o += "]";
    };
    auto int_arr = [&](const char* key, const std::vector<int64_t>& vals, bool& first) {
        if (!first) o += ",";
        first = false;
        o += jesc(key) + ":[";
        for (size_t i = 0; i < vals.size(); i++) {
            if (i) o += ",";
            o += jnum(vals[i]);
        }
        o += "]";
    };
    bool first = true;
    // planets / colonies
    if (!first) o += ",";
    first = false;
    o += "\"owned_planets\":[";
    for (size_t i = 0; i < ob.planets.size(); i++) {
        const ObsPlanet& p = ob.planets[i];
        if (i) o += ",";
        o += "{\"id\":" + jnum(p.planet_id) + ",\"colony_id\":" + jnum(p.colony_id) +
             ",\"name_key\":" + jesc(p.name_key) + ",\"system_id\":" + jnum(p.system_id) +
             ",\"class_key\":" + jesc(p.class_key) + ",\"size\":" + jnum((int64_t)p.size) +
             ",\"pops\":" + jnum((int64_t)p.pops) + ",\"free_housing\":" +
             jnum((int64_t)p.free_housing) + ",\"stability\":" + jnum((int64_t)p.stability) + "}";
    }
    o += "]";
    std::vector<int64_t> colonies, planets, zone_ids;
    for (const auto& p : ob.planets) {
        planets.push_back(p.planet_id);
        if (p.colony_id != INVALID_ID) colonies.push_back(p.colony_id);
    }
    int_arr("owned_colonies", colonies, first);
    int_arr("resettle_targets", colonies, first);
    std::vector<int64_t> gov_cands;
    {
        uint32_t ruler_raw = u32(cptr + 0x1AE0) & 0xFFFFFFU;
        for (uint32_t raw : country_hired_leader_raw(cptr)) {
            uintptr_t l = slot_obj(base, RVA_LEADER_DB, raw & 0xFFFFFFU);
            if (!valid_ptr(l)) continue;
            if ((raw & 0xFFFFFFU) == ruler_raw) continue;
            if (key_string((uintptr_t)u64(l + 0xE0), 0x20) != "official") continue;
            uint8_t at = u8(l + 0x110);
            if (at == 0 || at == 1) gov_cands.push_back((int64_t)(raw & 0xFFFFFFU));
        }
    }
    int_arr("governor_candidates", gov_cands, first);
    std::vector<int64_t> colonizable;
    for (const auto& wp : ob.world_planets) {
        if (wp.owner_id != INVALID_ID || wp.colony_id != INVALID_ID) continue;
        if (!is_habitable_planet_class(wp.class_key)) continue;
        colonizable.push_back(wp.planet_id);
        if (colonizable.size() >= 128) break;
    }
    int_arr("colonizable_planets", colonizable, first);
    // fleets
    std::vector<int64_t> fleet_ids, mil, sci, ctor, colo;
    if (!first) o += ",";
    first = false;
    o += "\"owned_fleets\":[";
    for (size_t i = 0; i < ob.fleets.size(); i++) {
        const ObsFleet& f = ob.fleets[i];
        if (i) o += ",";
        char pb[32]; snprintf(pb, sizeof pb, "%.2f", f.military_power);
        o += "{\"id\":" + jnum(f.fleet_id) + ",\"ship_class\":" + jesc(f.class_key) +
             ",\"ship_class_id\":" + jnum(f.class_id) + ",\"military_power\":" + pb +
             ",\"ship_count\":" + jnum(f.ship_count) + "}";
        fleet_ids.push_back(f.fleet_id);
        switch (f.class_id) {
            case 0: case 7: case 11: case 12: case 13: mil.push_back(f.fleet_id); break;
            case 1: ctor.push_back(f.fleet_id); break;
            case 2: colo.push_back(f.fleet_id); break;
            case 3: sci.push_back(f.fleet_id); break;
            default: break;
        }
    }
    o += "]";
    int_arr("owned_fleets_ids", fleet_ids, first);
    int_arr("owned_military_fleets", mil, first);
    int_arr("owned_science_fleets", sci, first);
    int_arr("owned_construction_fleets", ctor, first);
    int_arr("owned_colony_fleets", colo, first);
    {
        std::vector<int64_t> own_ships;
        for (const auto& f : ob.fleets) {
            for (const auto& s : f.ships) own_ships.push_back((int64_t)s.ship_id);
        }
        int_arr("owned_ships", own_ships, first);
    }
    int_arr("visible_fleets", fleet_ids, first);
    std::vector<int64_t> foreign_fleet_ids;
    for (const auto& f : ob.foreign_fleets) foreign_fleet_ids.push_back(f.fleet_id);
    int_arr("foreign_fleets", foreign_fleet_ids, first);
    if (!first) o += ",";
    first = false;
    o += "\"visible_foreign_fleets\":[";
    for (size_t i = 0; i < ob.foreign_fleets.size(); i++) {
        const ObsFleet& f = ob.foreign_fleets[i];
        if (i) o += ",";
        char pb[32]; snprintf(pb, sizeof pb, "%.2f", f.military_power);
        o += "{\"id\":" + jnum(f.fleet_id) + ",\"owner_id\":" + jnum(f.owner_id) +
             ",\"system_id\":" + jnum(f.system_id) +
             ",\"ship_class\":" + jesc(f.class_key) +
             ",\"military_power\":" + pb +
             ",\"at_war\":" + jbool(f.at_war) + "}";
    }
    o += "]";
    // systems
    std::vector<int64_t> known_sys, unowned_sys;
    for (const auto& s : ob.systems) {
        known_sys.push_back(s.id);
        if (!s.is_own) unowned_sys.push_back(s.id);
    }
    int_arr("known_systems", known_sys, first);
    int_arr("visible_systems", known_sys, first);
    int_arr("visible_unowned_systems", unowned_sys, first);
    {
        std::vector<int64_t> all_sys;
        for (const auto& sr : ob.all_systems) all_sys.push_back(sr.id);
        int_arr("surveyable_systems", all_sys, first);
        std::vector<int64_t> survey_planets;
        for (const auto& wp : ob.world_planets) survey_planets.push_back(wp.planet_id);
        if (survey_planets.empty()) {
            for (const auto& p : ob.planets) survey_planets.push_back(p.planet_id);
        }
        int_arr("surveyable_planets", survey_planets, first);
        std::vector<int64_t> anomaly_ids;
        for (uint32_t pid : ob.anomaly_planets) anomaly_ids.push_back((int64_t)pid);
        int_arr("researchable_anomalies", anomaly_ids, first);
    }
    {
        std::map<uint32_t, uint32_t> col2planet;
        for (const auto& p : ob.planets)
            if (p.colony_id != INVALID_ID) col2planet[p.colony_id] = p.planet_id;
        std::vector<int64_t> pop_ids;
        auto slots = scan_db(base, 0x5733A78, 4096);
        for (const auto& sl : slots) {
            uintptr_t p = sl.ptr;
            uint32_t id = u32(p + 0x10) & 0xFFFFFFU;
            if (id != (uint32_t)sl.index) continue;
            uint32_t col = u32(p + 0x1A8) & 0xFFFFFFU;
            if (col2planet.find(col) == col2planet.end()) continue;
            pop_ids.push_back((int64_t)id);
            if (pop_ids.size() >= 4096) break;
        }
        int_arr("resettle_pops", pop_ids, first);
    }
    // research
    if (!first) o += ",";
    first = false;
    o += "\"available_technologies\":{";
    for (size_t i = 0; i < areas.size(); i++) {
        if (i) o += ",";
        o += jesc(areas[i].name) + ":[";
        bool f2 = true;
        for (const auto& cnd : areas[i].candidates) {
            if (!f2) o += ",";
            f2 = false;
            o += jesc(cnd.key);
        }
        o += "]";
    }
    o += "}";
    str_arr("research_areas", {"physics", "society", "engineering"}, first);
    // static catalogs
    auto curated = [&](std::vector<std::string> firsts, const std::vector<std::string>& rest) {
        std::vector<std::string> out;
        std::set<std::string> seen;
        for (auto& k : firsts) if (seen.insert(k).second) out.push_back(k);
        for (auto& k : rest) if (seen.insert(k).second) out.push_back(k);
        return out;
    };
    str_arr("available_edicts", curated(
        {"map_the_stars", "subsidize_farming", "subsidize_mining", "subsidize_energy",
         "subsidize_research", "extended_shifts", "peace_festivals", "information_quarantine",
         "fortify_the_border", "diplomatic_grants", "tracking_implants", "land_appropriation",
         "enhanced_surveillance", "evacuation_protocols"},
        db_object_keys(base, 0x572EFA8, 0x20, 160)), first);
    str_arr("available_agendas", curated(
        {"agenda_we_come_in_peace", "agenda_display_of_power", "agenda_open_arms",
         "agenda_progressive_growth", "agenda_conquer_nature", "agenda_inner_stability",
         "agenda_find_the_voice", "agenda_open_markets", "agenda_favor_the_core",
         "agenda_unlock_slot", "agenda_reorganize_council", "agenda_infinite_opportunities"},
        list_db_keys(base, 0x572EFB0, "", 160)), first);
    str_arr("held_relics", {"r_the_modularium"}, first);
    str_arr("available_traditions", list_db_keys(base, 0x572EFE0, "tr_", 160), first);
    str_arr("available_districts", curated(
        {"district_generator", "district_mining", "district_farming", "district_city"},
        list_db_keys(base, 0x572EDF0, "", 80)), first);
    str_arr("available_buildings", curated(
        {"building_research_lab_1", "building_foundry_1", "building_factory_1",
         "building_commercial_zone", "building_holo_theatres", "building_generator_1",
         "building_mining_1", "building_farming_1"},
        list_db_keys(base, 0x572EDD8, "", 160)), first);
    str_arr("available_zone_types", list_db_keys(base, 0x572EDE0, "", 80), first);
    str_arr("building_upgrades", curated(
        {"building_research_lab_2", "building_research_lab_3"},
        list_db_keys(base, 0x572EDD8, "", 160)), first);
    str_arr("available_army_types", curated(
        {"assault_army", "defense_army"},
        list_db_keys(base, 0x572ED48, "", 40)), first);
    str_arr("planetary_decisions", list_db_keys(base, 0x572EFB8, "", 180), first);
    str_arr("megastructure_upgrades", list_db_keys(base, 0x572F108, "", 80), first);
    str_arr("buildable_megastructures", list_db_keys(base, 0x572F108, "", 80), first);
    str_arr("available_civics", list_db_keys(base, 0x572F130, "", 120), first);
    std::vector<std::string> adopted_civics;
    {
        uintptr_t council = (uintptr_t)u64(cptr + 0x18F0);
        if (valid_ptr(council)) {
            uintptr_t cdata = (uintptr_t)u64(council + 0x28);
            uint32_t cn = u32(council + 0x34);
            if (valid_ptr(cdata) && cn > 0 && cn < 64) {
                for (uint32_t i = 0; i < cn; i++) {
                    uintptr_t p = (uintptr_t)u64(cdata + (uintptr_t)i * 8);
                    if (valid_ptr(p)) adopted_civics.push_back(sstr(p + 0x20));
                }
            }
        }
    }
    str_arr("adopted_civics", adopted_civics, first);
    str_arr("ship_hull_sizes", {"corvette", "frigate", "destroyer", "cruiser", "battleship",
                                "titan", "colossus", "juggernaut", "constructor", "colonizer",
                                "science"}, first);
    std::vector<int64_t> design_ids;
    for (auto& d : owned_designs(base, cptr)) design_ids.push_back((int64_t)d.first);
    int_arr("owned_ship_designs", design_ids, first);
    int_arr("buildable_ship_designs", design_ids, first);
    std::vector<int64_t> species;
    {
        uint32_t raw_sp = u32(cptr + 0x153C);
        if (raw_sp != INVALID_ID) species.push_back(raw_sp & 0xFFFFFFU);
    }
    int_arr("owned_species", species, first);
    // zone ids per planet map (flat list of zone ids)
    for (const auto& p : ob.planets) for (auto& z : p.zones) zone_ids.push_back(z.zone_id);
    int_arr("available_zones", zone_ids, first);
    if (!first) o += ",";
    first = false;
    o += "\"planet_jobs\":{";
    bool pf = true;
    for (const auto& p : ob.planets) {
        if (!pf) o += ",";
        pf = false;
        o += "\"" + std::to_string(p.planet_id) + "\":[";
        for (size_t k = 0; k < p.jobs.size(); k++) {
            if (k) o += ",";
            o += jesc(p.jobs[k].key);
        }
        o += "]";
    }
    o += "}";
    if (!first) o += ",";
    first = false;
    o += "\"planet_governors\":{";
    {
        bool gf = true;
        for (const auto& p : ob.planets) {
            if (!gf) o += ",";
            gf = false;
            o += "\"" + std::to_string(p.planet_id) + "\":" + jnum(p.governor_id);
        }
    }
    o += "}";
    if (!first) o += ",";
    first = false;
    o += "\"planet_pop_groups\":{";
    {
        bool pf2 = true;
        for (const auto& p : ob.planets) {
            if (!pf2) o += ",";
            pf2 = false;
            o += "\"" + std::to_string(p.planet_id) + "\":[";
            for (size_t k = 0; k < p.pop_groups.size(); k++) {
                if (k) o += ",";
                o += jnum(p.pop_groups[k].pop_group_id);
            }
            o += "]";
        }
    }
    o += "}";
    std::vector<int64_t> queue_ids;
    if (!first) o += ",";
    first = false;
    o += "\"construction_queue\":[";
    bool qf = true;
    for (const auto& p : ob.planets) {
        for (const auto& q : p.queue) {
            if (!qf) o += ",";
            qf = false;
            o += "{\"item_id\":" + jnum(q.item_id) + ",\"key\":" + jesc(q.key) +
                 ",\"type\":" + jesc(q.type) + ",\"planet_id\":" + jnum(p.planet_id) + "}";
            queue_ids.push_back(q.item_id);
        }
    }
    o += "]";
    int_arr("construction_queue_ids", queue_ids, first);
    std::vector<std::string> mres_keys;
    std::vector<int64_t> order_ids;
    if (!first) o += ",";
    first = false;
    o += "\"tradable_resources\":[";
    for (size_t i = 0; i < ob.market.size(); i++) {
        if (i) o += ",";
        o += jesc(ob.market[i].key);
        mres_keys.push_back(ob.market[i].key);
    }
    o += "]";
    if (!first) o += ",";
    first = false;
    o += "\"monthly_trades\":[";
    for (size_t i = 0; i < ob.monthly_trades.size(); i++) {
        if (i) o += ",";
        o += jnum(ob.monthly_trades[i].order_id);
        order_ids.push_back(ob.monthly_trades[i].order_id);
    }
    o += "]";
    int_arr("monthly_trades_ids", order_ids, first);
    // species rights values / categories
    str_arr("species_rights_categories", {"citizenship", "living_standards", "military_service",
        "slavery_type", "purge_type", "population_controls", "colonization_controls",
        "migration_controls", "subspecies_integration"}, first);
    static const char* right_db[] = {
        "0x572EDF8", "0x572EE08", "0x572EE18", "0x572EE30", "0x572EE28",
        "0x572EE20", "0x572EE00", "0x572EE10", "0x572EE38"};
    static const uint32_t right_rvas[] = {
        0x572EDF8, 0x572EE08, 0x572EE18, 0x572EE30, 0x572EE28,
        0x572EE20, 0x572EE00, 0x572EE10, 0x572EE38};
    (void)right_db;
    static const char* right_cats[] = {
        "citizenship", "living_standards", "military_service", "slavery_type", "purge_type",
        "population_controls", "colonization_controls", "migration_controls",
        "subspecies_integration"};
    if (!first) o += ",";
    first = false;
    o += "\"species_right_values\":{";
    for (int k = 0; k < 9; k++) {
        if (k) o += ",";
        o += jesc(right_cats[k]) + ":[";
        auto vals2 = list_db_keys(base, right_rvas[k], "", 80);
        for (size_t i = 0; i < vals2.size(); i++) {
            if (i) o += ",";
            o += jesc(vals2[i]);
        }
        o += "]";
    }
    o += "}";
    // events / alerts / notifications / leader placeholders
    if (!first) o += ",";
    first = false;
    o += "\"active_event_windows\":[";
    for (size_t i = 0; i < ob.events.size(); i++) {
        if (i) o += ",";
        o += jnum(ob.events[i].window_id);
    }
    o += "]";
    o += ",\"event_window_options\":{";
    for (size_t i = 0; i < ob.events.size(); i++) {
        if (i) o += ",";
        o += "\"" + std::to_string(ob.events[i].window_id) + "\":[";
        uint32_t n = ob.events[i].option_count;
        if (n == 0) n = 1;
        if (n > 16) n = 16;
        for (uint32_t k = 0; k < n; k++) {
            if (k) o += ",";
            o += jnum(k);
        }
        o += "]";
    }
    o += "}";
    int_arr("alerts", {}, first);
    int_arr("notifications", {}, first);
    if (!first) o += ",";
    first = false;
    o += "\"leader_pool\":" + leader_pool_json(cptr);
    if (!first) o += ",";
    o += "\"hired_leaders\":" + hired_leaders_json(cptr);
    if (!first) o += ",";
    o += "\"leader_assign_targets\":" + leader_assign_targets_json(ob, base, cptr);
    if (!first) o += ",";
    o += "\"leader_traits\":" + leader_traits_map_json(base, cptr);
    str_arr("leader_assignments", {"governor", "scientist", "admiral", "general",
                                   "official", "spy"}, first);
    str_arr("fleet_stances", {"passive", "aggressive", "evasive"}, first);
    str_arr("market_actions", {"buy", "sell"}, first);
    str_arr("fleet_mia_types", {"emergency_ftl", "return_home"}, first);
    str_arr("boolean", {"0", "1"}, first);
    str_arr("toggle_optional", {"-1", "0", "1"}, first);
    str_arr("generated_name", {"GeneratedTemplate"}, first);
    str_arr("available_designations", db_object_keys(base, 0x572EDA0, 0x20, 256), first);
    str_arr("available_policy_groups", db_object_keys(base, 0x572F030, 0x20, 256), first);
    {
        if (!first) o += ",";
        first = false;
        uintptr_t db = (uintptr_t)u64(base + 0x572F030);
        uintptr_t arr = valid_ptr(db) ? (uintptr_t)u64(db + 0x50) : 0;
        uint32_t n = valid_ptr(db) ? u32(db + 0x5C) : 0;
        o += "\"available_policy_options\":{";
        bool pf = true;
        if (valid_ptr(arr) && n > 0 && n <= 20000) {
            for (uint32_t i = 0; i < n && i < 256; i++) {
                uintptr_t g = (uintptr_t)u64(arr + (uintptr_t)i * 8);
                if (!valid_ptr(g)) continue;
                std::string gk = sstr(g + 0x20);
                if (gk.empty()) continue;
                auto opts = policy_option_keys(g);
                if (opts.empty()) continue;
                if (!pf) o += ",";
                pf = false;
                o += jesc(gk) + ":[";
                for (size_t k = 0; k < opts.size(); k++) {
                    if (k) o += ",";
                    o += jesc(opts[k]);
                }
                o += "]";
            }
        }
        o += "}";
    }
    str_arr("species_traits", all_trait_keys(base), first);
    {
        std::string amap;
        std::string sids = situations_json(base, cid, &amap);
        if (!first) o += ",";
        first = false;
        o += "\"active_situations\":" + sids;
        if (!first) o += ",";
        o += "\"situation_approaches\":" + amap;
    }
    if (!first) o += ",";
    first = false;
    o += "\"terraform_options\":" + terraform_options_map_json(base, ob);
    str_arr("design_slots", {}, first);
    str_arr("design_cores", {}, first);
    {
        std::vector<int64_t> sp_ids;
        uintptr_t pdata = (uintptr_t)u64(cptr + 0x24A8);
        uint32_t pcount = u32(cptr + 0x24B4);
        if (valid_ptr(pdata) && pcount > 0 && pcount < 2048) {
            for (uint32_t i = 0; i < pcount; i++) {
                uintptr_t pr = (uintptr_t)u64(pdata + (uintptr_t)i * 8);
                if (!valid_ptr(pr)) continue;
                uint32_t pid = u32(pr + 0x18);
                if (pid != 0xFFFFFFFFU) sp_ids.push_back((int64_t)pid);
            }
        }
        int_arr("available_special_projects", sp_ids, first);
    }
    str_arr("available_ascension_perks", db_object_keys(base, 0x572F110, 0x20, 256), first);
    str_arr("ground_support_stances", db_object_keys(base, 0x572EDA8, 0x20, 64), first);
    str_arr("excavatable_sites", {}, first);
    str_arr("known_bypasses", {}, first);
    if (!first) o += ",";
    first = false;
    o += "\"clearable_blockers\":" + clearable_blockers_map_json(base, ob);
    if (!first) o += ",";
    first = false;
    o += "\"owned_starbases\":" + owned_starbases_json(ob);
    if (!first) o += ",";
    first = false;
    o += "\"owned_districts\":" + owned_districts_map_json(ob);
    if (!first) o += ",";
    first = false;
    o += "\"owned_buildings\":" + owned_buildings_map_json(ob);
    if (!first) o += ",";
    first = false;
    o += "\"owned_megastructures\":" + owned_megastructures_json(base, cid);
    if (!first) o += ",";
    first = false;
    o += "\"planet_armies\":" + planet_armies_map_json(base, cid, ob);
    str_arr("available_action_types", {}, first);
    o += "}";
    return o;
}

std::string planning_json(const std::vector<AreaObs>& areas, const ObsBundle& ob) {
    std::string o = "{\"resources\":{";
    static const char* core[] = {"energy", "minerals", "food", "consumer_goods", "alloys",
                                 "influence", "unity"};
    bool rf = true;
    for (const char* k : core) {
        auto it = ob.stocks.find(k);
        if (it == ob.stocks.end()) continue;
        if (!rf) o += ",";
        rf = false;
        char b[48];
        snprintf(b, sizeof b, "%.2f", it->second);
        o += jesc(k) + ":" + b;
    }
    o += "},\"selected_research\":{";
    for (size_t i = 0; i < areas.size(); i++) {
        if (i) o += ",";
        o += jesc(areas[i].name) + ":" +
             (areas[i].active ? jesc(areas[i].current_key) : "null");
    }
    o += "},\"construction_targets\":[";
    for (size_t i = 0; i < ob.planets.size(); i++) {
        const ObsPlanet& p = ob.planets[i];
        if (i) o += ",";
        o += "{\"planet_id\":" + jnum(p.planet_id) + ",\"queue_count\":" +
             jnum((int64_t)p.queue.size()) + ",\"items\":[";
        for (size_t k = 0; k < p.queue.size(); k++) {
            if (k) o += ",";
            o += jesc(p.queue[k].key);
        }
        o += "]}";
    }
    o += "],\"fleet_ids\":[";
    for (size_t i = 0; i < ob.fleets.size(); i++) {
        if (i) o += ",";
        o += jnum(ob.fleets[i].fleet_id);
    }
    o += "],\"queue_items_total\":";
    int total_q = 0;
    for (const auto& p : ob.planets) total_q += (int)p.queue.size();
    o += jnum(total_q);
    o += ",\"notes\":\"lightweight auxiliary planning state; policy-side accounting reduces obvious conflicts\"}";
    return o;
}

// ---- Update Gate: lightweight signal scan & event detection -----
struct GateSignals {
    bool research_active[3] = {false, false, false};
    std::string research_keys[3];
    std::string queue_signature;
    std::map<std::string, double> stocks;
    bool popup = false;
    int open_events = 0;
    int fleet_count = 0;
    int planet_count = 0;
};

GateSignals scan_gate_signals(uintptr_t base, uint32_t cid, uintptr_t cptr, const GameMeta& gm) {
    GateSignals gs;
    std::vector<AreaObs> areas = read_research_obs(cptr);
    for (size_t i = 0; i < areas.size() && i < 3; i++) {
        gs.research_active[i] = areas[i].active;
        gs.research_keys[i] = areas[i].current_key;
    }
    std::vector<double> vals;
    if (read_country_stocks(cptr, vals)) {
        std::vector<std::string> names = resource_names(base);
        static const char* pick[] = {"energy", "minerals", "food", "consumer_goods",
                                     "alloys", "influence", "unity", "trade"};
        for (const char* k : pick) {
            for (size_t i = 0; i < names.size() && i < vals.size(); i++) {
                if (names[i] == k) { gs.stocks[k] = vals[i]; break; }
            }
        }
    }
    std::vector<Slot> pslots = scan_db(base, RVA_PLANET_DB, 131072);
    for (const Slot& sl : pslots) {
        uintptr_t p = sl.ptr;
        uint32_t pid = u32(p + 0x18) & 0xFFFFFFU;
        if (pid == 0xFFFFFFU) continue;
        uint32_t owner = u32(p + 0xD0) & 0xFFFFFFU;
        if (owner != cid) continue;
        gs.planet_count++;
        std::vector<ObsQueueItem> q;
        read_planet_queue(base, p, q);
        if (!gs.queue_signature.empty()) gs.queue_signature += ";";
        gs.queue_signature += std::to_string(pid) + ":" + std::to_string(q.size());
        for (const auto& qi : q) {
            gs.queue_signature += ":" + std::to_string(qi.item_id) + ":" + qi.key;
        }
    }
    gs.fleet_count = (int)u32(cptr + 0x2C8C);
    gs.popup = gm.popup != 0;
    uintptr_t gs_ptr = (uintptr_t)u64(base + RVA_GS);
    if (valid_ptr(gs_ptr)) {
        uintptr_t edata = (uintptr_t)u64(gs_ptr + 0x180);
        int32_t ecnt = i32(gs_ptr + 0x18C);
        if (valid_ptr(edata) && ecnt > 0 && ecnt <= 512) {
            for (int32_t i = 0; i < ecnt; i++) {
                uintptr_t ope = (uintptr_t)u64(edata + (uintptr_t)i * 8);
                if (!valid_ptr(ope)) continue;
                uint32_t oc = u32(ope + 0x184) & 0xFFFFFFU;
                if (oc == 0xFFFFFFU || oc == cid) gs.open_events++;
            }
        }
    }
    return gs;
}

void detect_gate_events(uintptr_t base, uint32_t cid, uintptr_t cptr, const GameMeta& gm,
                        std::vector<std::pair<uint32_t, std::string>>& events) {
    GateSignals cur = scan_gate_signals(base, cid, cptr, gm);
    auto it = g_gate_state.find(cid);
    if (it == g_gate_state.end() || !it->second.initialized) {
        GateSignalState st;
        for (int a = 0; a < 3; a++) {
            st.research_active[a] = cur.research_active[a];
            st.research_keys[a] = cur.research_keys[a];
        }
        st.queue_signature = cur.queue_signature;
        st.stocks = cur.stocks;
        st.popup = cur.popup;
        st.open_events = cur.open_events;
        st.fleet_count = cur.fleet_count;
        st.planet_count = cur.planet_count;
        st.initialized = true;
        g_gate_state[cid] = st;
        events.emplace_back(cid, "initial");
        return;
    }
    GateSignalState& prev = it->second;
    static const char* area_names[3] = {"physics", "society", "engineering"};
    for (int a = 0; a < 3; a++) {
        if (prev.research_active[a] && cur.research_keys[a] != prev.research_keys[a])
            events.emplace_back(cid, std::string("research_complete:") + area_names[a]);
        if (prev.research_active[a] && !cur.research_active[a]) {
            events.emplace_back(cid, std::string("research_complete:") + area_names[a]);
            events.emplace_back(cid, std::string("research_idle:") + area_names[a]);
        }
        if (!prev.research_active[a] && cur.research_active[a])
            events.emplace_back(cid, std::string("research_started:") + area_names[a]);
    }
    if (cur.queue_signature != prev.queue_signature)
        events.emplace_back(cid, "construction_queue_changed");
    for (const auto& kv : cur.stocks) {
        auto pit = prev.stocks.find(kv.first);
        double oldv = pit == prev.stocks.end() ? 0.0 : pit->second;
        double d = kv.second - oldv;
        if (std::abs(d) >= 50.0 || (oldv <= 0.0 && kv.second > 0.0) ||
            (oldv > 0.0 && kv.second <= 0.0)) {
            events.emplace_back(cid, "resource_change:" + kv.first);
        }
    }
    if ((cur.popup || cur.open_events > 0) && (!prev.popup && prev.open_events == 0))
        events.emplace_back(cid, "open_event");
    if (cur.planet_count != prev.planet_count)
        events.emplace_back(cid, "planet_count_changed");
    if (cur.fleet_count != prev.fleet_count)
        events.emplace_back(cid, "fleet_count_changed");
    for (int a = 0; a < 3; a++) {
        prev.research_active[a] = cur.research_active[a];
        prev.research_keys[a] = cur.research_keys[a];
    }
    prev.queue_signature = cur.queue_signature;
    prev.stocks = cur.stocks;
    prev.popup = cur.popup;
    prev.open_events = cur.open_events;
    prev.fleet_count = cur.fleet_count;
    prev.planet_count = cur.planet_count;
}

std::string gate_events_json(const std::vector<std::pair<uint32_t, std::string>>& events) {
    std::string o = "[";
    for (size_t i = 0; i < events.size(); i++) {
        if (i) o += ",";
        o += "{\"country_id\":" + jnum(events[i].first) + ",\"type\":" +
             jesc(events[i].second) + "}";
    }
    o += "]";
    return o;
}

std::string build_observation_object(uint64_t base, uint32_t cid, const AiState& st,
                                     bool in_list) {
    std::string o = "{\"country_id\":" + jnum(cid);
    o += ",\"observation_kind\":\"ai_empire_policy\"";
    o += ",\"observation_version\":3";
    o += ",\"visibility_model\":\"native_ai_aligned\"";
    o += ",\"is_player\":" + jbool(st.is_player);
    o += ",\"human_flag\":" + jbool(st.human_flag);
    o += ",\"controller_mode\":" + jesc(mode_for_country(cid, st.human_flag));
    uint32_t doms = domains_for_country(cid);
    o += ",\"external_domains\":[";
    bool dfirst = true;
    if (doms & DOMAIN_RESEARCH) { o += "\"research\""; dfirst = false; }
    if (doms & DOMAIN_FLEET) { if (!dfirst) o += ","; o += "\"fleet\""; dfirst = false; }
    if (doms & DOMAIN_ALL) { if (!dfirst) o += ","; o += "\"all\""; }
    o += "]";
    o += ",\"ai\":" + gate_fields(st, in_list);
    if (valid_ptr(st.cptr)) {
        o += ",\"resources\":" + resource_json(st.cptr);
        std::vector<AreaObs> areas = read_research_obs(st.cptr);
        o += ",\"research\":" + research_json(areas);
        o += ",\"mask\":" + mask_json(areas);
        ObsBundle ob = collect_obs_bundle((uintptr_t)base, cid, st.cptr);
        o += ",\"empire\":{\"country_id\":" + jnum(cid) +
             ",\"is_player\":" + jbool(st.is_player) +
             ",\"colonies\":" + jnum((int64_t)ob.planets.size()) +
             ",\"fleets\":" + jnum((int64_t)ob.fleets.size()) +
             ",\"owned_systems\":" + jnum((int64_t)ob.own_system_ids.size()) +
             ",\"resources\":" + resource_json(st.cptr) + "}";
        o += ",\"planets\":" + obs_planets_json(ob);
        o += ",\"world_planets\":" + obs_world_planets_json(ob);
        o += ",\"fleets\":" + obs_fleets_json(ob);
        o += ",\"foreign_fleets\":" + obs_foreign_fleets_json(ob);
        o += ",\"galaxy\":" + obs_galaxy_json(ob);
        o += ",\"market\":" + obs_market_json(ob);
        o += ",\"diplomacy\":" + obs_diplomacy_json(ob);
        o += ",\"war\":" + obs_war_json((uintptr_t)base, st.cptr);
        o += ",\"events\":" + obs_events_json(ob);
        o += ",\"empire_config\":" + empire_config_json((uintptr_t)base, st.cptr);
        o += ",\"leaders\":" + leaders_json((uintptr_t)base, st.cptr);
        o += ",\"intel\":{\"filtered_for_country\":" + jnum(cid) +
             ",\"model\":\"native_ai_aligned\"" +
             ",\"system_intel_counts\":[" +
             jnum(ob.system_intel_counts[0]) + "," + jnum(ob.system_intel_counts[1]) + "," +
             jnum(ob.system_intel_counts[2]) + "," + jnum(ob.system_intel_counts[3]) + "," +
             jnum(ob.system_intel_counts[4]) + "]" +
             ",\"policy\":\"own empire full; global galaxy/planet index like native AI ministers; system intel via GetIntelLevel; foreign fleet visibility via GetCloakingDetection+CalcIsHiddenFrom; relation/diplomacy via own relations manager; own open events only; player MCP tools are a separate interface\"}";
        o += ",\"candidates\":" + obs_candidates_json((uintptr_t)base, cid, st.cptr, ob, areas);
        o += ",\"planning\":" + planning_json(areas, ob);
    } else {
        o += ",\"resources\":{},\"research\":{},\"mask\":{},\"planets\":[],\"world_planets\":[],\"fleets\":[],\"foreign_fleets\":[],\"galaxy\":{\"known_systems\":[],\"systems\":[]},\"market\":{\"resources\":[],\"monthly_trades\":[]},\"diplomacy\":{\"known_countries\":[]},\"war\":{\"at_war\":false,\"count\":0,\"wars\":[]},\"events\":{\"popup\":false,\"open_windows\":[]},\"intel\":{},\"candidates\":{}";
    }
    o += "}";
    return o;
}

// ---- tech lookup -----------------------------------------------------------
std::mutex g_tech_mu;
uintptr_t g_tech_db_key = 0;
std::unordered_map<std::string, uintptr_t> g_tech_map;
// ---- command helpers -------------------------------------------------------
// Unposted engine commands are intentionally leaked (same policy as le_obs T_FREE):
// deleting a command whose payload we wrote can corrupt the engine heap / crash.

std::string read_scratch_reason(uintptr_t scratch) {
    if (!scratch) return "";
    uint64_t data = u64(scratch + 0x10);
    uint64_t len = u64(scratch + 0x18);
    if (len == 0 || len > 240) return "";
    uintptr_t src = (data == scratch + 0x20) ? scratch + 0x20 : (uintptr_t)data;
    if (!valid_ptr(src)) return "";
    std::vector<char> buf((size_t)len);
    if (!rd(src, buf.data(), (size_t)len)) return "";
    for (char& c : buf) if (c == '\n' || c == '\r') c = ' ';
    return std::string(buf.data(), (size_t)len);
}

bool validate_engine_command(uint64_t base, void* cmd, uint32_t isvalid_rva,
                             std::string& reason) {
    if (!valid_ptr((uintptr_t)cmd)) {
        reason = "command factory returned null";
        return false;
    }
    using IsValidFn = uint8_t (*)(void*, void*);
    IsValidFn iv = reinterpret_cast<IsValidFn>((uintptr_t)base + isvalid_rva);
    if (iv(cmd, nullptr)) return true;
    uintptr_t scratch = le_bridge_alloc(0x80);
    if (!scratch) {
        reason = "engine IsValid rejected";
        return false;
    }
    using CtorFn = void (*)(void*, const char*);
    CtorFn ctor = reinterpret_cast<CtorFn>((uintptr_t)base + FN_CSTRING_CTOR_CHAR);
    ctor((void*)scratch, "");
    uint8_t ok = iv(cmd, (void*)scratch);
    if (!ok) {
        reason = read_scratch_reason(scratch);
        if (reason.empty()) reason = "engine IsValid rejected";
    }
    // Scratch is intentionally leaked (same policy as le_obs T_VALIDR) because the
    // engine CString allocator owns any heap payload inside it.
    return ok != 0;
}

// ---- generic action / command execution ------------------------------------
constexpr uint32_t RVA_ACCESS_SESSION = 0x1b02630;
constexpr uint32_t RVA_CPDX_MUTEX_LOCK = 0x4294420;
constexpr uint32_t RVA_CPDX_MUTEX_UNLOCK = 0x4294450;
constexpr uint32_t RVA_INS_AI_CMD = 0x2707f60;
constexpr uint32_t RVA_CSTRING_ASSIGN = 0x1992770;
constexpr uint32_t VT_DUMMY_SERVER = 0x540da30 + 0x10;
constexpr uint32_t VT_NETWORK_SERVER = 0x540d7f0 + 0x10;
constexpr uint32_t VT_PROXY_SERVER = 0x540d910 + 0x10;

uintptr_t current_session_weak(uint64_t base) {
    using Fn = uintptr_t (*)(void);
    Fn fn = (Fn)((uintptr_t)base + RVA_ACCESS_SESSION);
    return fn();
}

uintptr_t server_token_slot(uint64_t base, uintptr_t server) {
    if (!valid_ptr(server)) return 0;
    uint64_t vt = u64(server);
    if (vt < base) return 0;
    uint32_t vr = (uint32_t)(vt - base);
    if (vr == VT_DUMMY_SERVER) return server + 0x168;
    if (vr == VT_NETWORK_SERVER) return server + 0x170;
    if (vr == VT_PROXY_SERVER) return server + 0x290;
    return 0;
}

void append_ai_command(uint64_t base, uintptr_t ai, void* cmd) {
    uint8_t one = 1;
    le_bridge_mem_write((uintptr_t)cmd + 0x16, &one, 1);
    using LockFn = void (*)(void*);
    using InsertFn = uintptr_t* (*)(void*, int, void**);
    LockFn lock = (LockFn)((uintptr_t)base + RVA_CPDX_MUTEX_LOCK);
    LockFn unlock = (LockFn)((uintptr_t)base + RVA_CPDX_MUTEX_UNLOCK);
    InsertFn insert = (InsertFn)((uintptr_t)base + RVA_INS_AI_CMD);
    void* mutex = (void*)(ai + 0x5B0);
    lock(mutex);
    uint32_t idx = u32(ai + 0x52C);
    uintptr_t cmdv = (uintptr_t)cmd;
    insert((void*)(ai + 0x518), (int)idx, (void**)&cmdv);
    unlock(mutex);
}

class AiActionContext : public ActionExecutionContext {
public:
    AiActionContext(uint64_t base, uint32_t cid, uintptr_t ai, bool trace)
        : base_(base), cid_(cid), ai_(ai), trace_(trace) {}

    bool is_ai_queue() const override { return true; }

    bool materialize(const CommandDraft& draft, uintptr_t* token,
                     std::string& err) override {
        if (!draft.spec || !draft.spec->factory) {
            err = "unknown command";
            return false;
        }
        using FactoryFn = void* (*)();
        FactoryFn fn = (FactoryFn)((uintptr_t)base_ + draft.spec->factory);
        void* cmd = fn();
        if (!valid_ptr((uintptr_t)cmd)) {
            err = "command factory returned null";
            return false;
        }
        for (const auto& w : draft.writes) {
            if (!w.bytes.empty() &&
                le_bridge_mem_write((uintptr_t)cmd + w.off, w.bytes.data(),
                                    (uint32_t)w.bytes.size()) != 1) {
                err = "failed to write command fields";
                return false;
            }
        }
        using AssignFn = void (*)(void*, const char*);
        AssignFn assign = (AssignFn)((uintptr_t)base_ + RVA_CSTRING_ASSIGN);
        for (const auto& sw : draft.str_writes) {
            assign((void*)((uintptr_t)cmd + sw.off), sw.value.c_str());
        }
        ReceiptCmd rec;
        rec.name = draft.name;
        rec.orig_ptr = (uint64_t)(uintptr_t)cmd;
        uint64_t vt = u64((uintptr_t)cmd);
        rec.vtable_rva = (vt > base_) ? (uint32_t)(vt - base_) : 0;
        pending_[(uintptr_t)cmd] = rec;
        *token = (uintptr_t)cmd;
        return true;
    }

    bool validate(uintptr_t token, uint32_t isvalid_rva, std::string& reason) override {
        auto it = pending_.find(token);
        if (it == pending_.end()) {
            reason = "command not materialized";
            return false;
        }
        bool ok = validate_engine_command(base_, (void*)token, isvalid_rva, reason);
        it->second.validated = true;
        it->second.validate_ok = ok;
        it->second.validate_reason = ok ? "" : reason;
        return ok;
    }

    bool post(uintptr_t token, const CommandDraft&, std::string& err) override {
        auto it = pending_.find(token);
        if (it == pending_.end()) {
            err = "command not materialized";
            return false;
        }
        ReceiptCmd rec = it->second;
        pending_.erase(it);
        uint32_t q_before = valid_ptr(ai_) ? u32(ai_ + 0x52C) : 0;
        append_ai_command(base_, ai_, (void*)token);
        uint32_t q_after = valid_ptr(ai_) ? u32(ai_ + 0x52C) : 0;
        if (!valid_ptr(ai_) || q_after <= q_before) {
            err = "AI queue append failed";
            return false;
        }
        rec.posted = true;
        posted_.push_back(rec);
        if (trace_) {
            std::string f = "\"country_id\":" + jnum(cid_) +
                            ",\"cmd_ptr\":" + jptr(token) +
                            ",\"vtable_rva\":" + jptr((uintptr_t)rec.vtable_rva) +
                            ",\"token\":0,\"flag16_before\":0,\"flag16_after\":1" +
                            ",\"queue_before\":" + jnum(q_before) +
                            ",\"queue_after\":" + jnum(q_after) +
                            ",\"accepted\":true,\"source\":\"controller_action\"";
            trace_event("cmd_enqueue", f);
        }
        return true;
    }

    void discard(uintptr_t token, const CommandDraft&) override {
        auto it = pending_.find(token);
        if (it != pending_.end()) pending_.erase(it);
    }

    uintptr_t raw_ptr(uintptr_t token) override { return token; }

    std::vector<ReceiptCmd> posted_;
    std::map<uintptr_t, ReceiptCmd> pending_;
private:
    uint64_t base_;
    uint32_t cid_;
    uintptr_t ai_;
    bool trace_;
};

std::string action_status_str(ActionStatus s) {
    switch (s) {
        case STATUS_APPLIED: return "APPLIED";
        case STATUS_QUEUED: return "QUEUED";
        case STATUS_PENDING: return "PENDING";
        default: return "REJECTED";
    }
}

std::string j_param_value(const ParamSpec& spec, const Param& p) {
    if (spec.type == 0 && p.data.size() == 4) {
        uint32_t v = 0;
        memcpy(&v, p.data.data(), 4);
        return jnum(v);
    }
    if (spec.type == 1 && p.data.size() == 8) {
        int64_t v = 0;
        memcpy(&v, p.data.data(), 8);
        return jnum(v);
    }
    if (spec.type == 2) {
        return jesc(std::string((const char*)p.data.data(), p.data.size()));
    }
    if (spec.type == 3 || spec.type == 4) {
        std::string o = "[";
        if (spec.type == 3) {
            for (size_t k = 0; k + 4 <= p.data.size(); k += 4) {
                uint32_t v = 0;
                memcpy(&v, p.data.data() + k, 4);
                if (k) o += ",";
                o += jnum(v);
            }
        } else if (p.data.size() >= 4) {
            uint32_t n = 0;
            memcpy(&n, p.data.data(), 4);
            size_t pos = 4;
            for (uint32_t k = 0; k < n && pos + 4 <= p.data.size(); k++) {
                uint32_t len = 0;
                memcpy(&len, p.data.data() + pos, 4);
                pos += 4;
                if (pos + len > p.data.size()) break;
                if (k) o += ",";
                o += jesc(std::string((const char*)p.data.data() + pos, len));
                pos += len;
            }
        }
        o += "]";
        return o;
    }
    return "null";
}

std::string params_to_json(const ActionDef* def, const std::vector<Param>& ps) {
    std::string o = "{";
    for (size_t i = 0; i < def->params.size() && i < ps.size(); i++) {
        if (i) o += ",";
        o += jesc(def->params[i].name) + ":" + j_param_value(def->params[i], ps[i]);
    }
    o += "}";
    return o;
}

bool json_to_param(const ParamSpec& spec, const J* v, Param& out, std::string& err) {
    if (!v) {
        err = std::string("missing param ") + spec.name;
        return false;
    }
    auto num_i64 = [&](int64_t& val) -> bool {
        if (v->t != J::NUM) return false;
        val = v->is_int ? v->iv : (int64_t)v->num;
        return true;
    };
    if (spec.type == 0) {
        int64_t x = 0;
        if (!num_i64(x) || x < 0 || x > 0xFFFFFFFFLL) {
            err = std::string("param ") + spec.name + " must be u32";
            return false;
        }
        uint32_t u = (uint32_t)x;
        out.type = 0;
        out.data.assign((const uint8_t*)&u, (const uint8_t*)&u + 4);
        return true;
    }
    if (spec.type == 1) {
        int64_t x = 0;
        if (!num_i64(x)) {
            err = std::string("param ") + spec.name + " must be i64";
            return false;
        }
        out.type = 1;
        out.data.assign((const uint8_t*)&x, (const uint8_t*)&x + 8);
        return true;
    }
    if (spec.type == 2) {
        if (v->t != J::STR) {
            err = std::string("param ") + spec.name + " must be str";
            return false;
        }
        out.type = 2;
        out.data.assign(v->s.begin(), v->s.end());
        return true;
    }
    if (spec.type == 3) {
        if (v->t != J::ARR) {
            err = std::string("param ") + spec.name + " must be u32[]";
            return false;
        }
        out.type = 3;
        out.data.clear();
        for (const J& e : v->arr) {
            if (e.t != J::NUM || (e.is_int ? e.iv : (int64_t)e.num) < 0 ||
                (e.is_int ? e.iv : (int64_t)e.num) > 0xFFFFFFFFLL) {
                err = std::string("param ") + spec.name + " must be u32[]";
                return false;
            }
            uint32_t u = (uint32_t)(e.is_int ? e.iv : (int64_t)e.num);
            out.data.insert(out.data.end(), (const uint8_t*)&u, (const uint8_t*)&u + 4);
        }
        return true;
    }
    if (spec.type == 4) {
        if (v->t != J::ARR) {
            err = std::string("param ") + spec.name + " must be str[]";
            return false;
        }
        out.type = 4;
        out.data.clear();
        uint32_t n = (uint32_t)v->arr.size();
        out.data.insert(out.data.end(), (const uint8_t*)&n, (const uint8_t*)&n + 4);
        for (const J& e : v->arr) {
            if (e.t != J::STR) {
                err = std::string("param ") + spec.name + " must be str[]";
                return false;
            }
            uint32_t len = (uint32_t)e.s.size();
            out.data.insert(out.data.end(), (const uint8_t*)&len, (const uint8_t*)&len + 4);
            out.data.insert(out.data.end(), e.s.begin(), e.s.end());
        }
        return true;
    }
    err = std::string("unsupported param type for ") + spec.name;
    return false;
}

const char* action_type_name(uint8_t t) {
    switch (t) {
        case 0: return "u32";
        case 1: return "i64";
        case 2: return "str";
        case 3: return "u32[]";
        case 4: return "str[]";
        default: return "?";
    }
}

std::string csv_json_array(const char* csv) {
    std::string o = "[";
    if (csv && *csv) {
        bool first = true;
        std::string cur;
        for (const char* p = csv;; p++) {
            if (*p == ',' || *p == 0) {
                if (!cur.empty()) {
                    if (!first) o += ",";
                    first = false;
                    o += jesc(cur);
                    cur.clear();
                }
                if (!*p) break;
            } else if (*p != ' ' && *p != '	') {
                cur += *p;
            }
        }
    }
    o += "]";
    return o;
}

std::string action_catalog_json() {
    static std::string cached;
    static std::mutex mu;
    std::lock_guard<std::mutex> lk(mu);
    if (!cached.empty()) return cached;
    std::string o = "[";
    bool first = true;
    for (const ActionDef& d : registry().list()) {
        if (!first) o += ",";
        first = false;
        o += "{\"id\":" + jnum(d.id) + ",\"name\":" + jesc(d.name);
        o += ",\"country_param\":" + jnum((int64_t)d.country_param);
        o += ",\"ai_queue_compatible\":" + jbool(d.ai_queue_compatible);
        o += ",\"ai_incompatible_reason\":" +
             jesc(d.ai_incompatible_reason ? d.ai_incompatible_reason : "");
        o += ",\"maturity\":" + jnum((int64_t)d.maturity);
        o += ",\"maturity_label\":" +
             jesc(d.maturity == 3 ? "L3_Optimized" :
                  d.maturity == 2 ? "L2_Learnable" : "L1_Executable");
        o += ",\"maturity_notes\":" + jesc(d.maturity_notes);
        o += ",\"params\":[";
        for (size_t i = 0; i < d.params.size(); i++) {
            const ParamSpec& sp = d.params[i];
            if (i) o += ",";
            o += "{\"name\":" + jesc(sp.name) +
                 ",\"type\":" + jesc(action_type_name(sp.type));
            o += ",\"semantic\":" + jesc(sp.semantic ? sp.semantic : "value");
            o += ",\"provider\":" + jesc(sp.provider ? sp.provider : "");
            o += ",\"entity\":" + jesc(sp.entity ? sp.entity : "");
            o += ",\"depends_on\":" + csv_json_array(sp.depends_on);
            o += ",\"choices\":" + csv_json_array(sp.choices);
            o += ",\"default\":" + jesc(sp.default_hint ? sp.default_hint : "");
            o += ",\"optional\":" + jbool(sp.optional);
            o += ",\"auto\":" + jbool(sp.auto_generated);
            if (sp.has_range)
                o += ",\"range\":[" + jnum(sp.min_value) + "," + jnum(sp.max_value) + "]";
            o += "}";
        }
        o += "]}";
    }
    o += "]";
    cached = o;
    return cached;
}

std::string task_refs_json(const ActionResult& res) {
    std::string o = "[";
    for (size_t i = 0; i < res.task_refs.size(); i++) {
        const TaskRef& t = res.task_refs[i];
        if (i) o += ",";
        char pbuf[48];
        snprintf(pbuf, sizeof pbuf, "%.4f", t.progress);
        o += "{\"kind\":" + jnum(t.kind) + ",\"owner_id\":" + jnum(t.owner_id) +
             ",\"target_id\":" + jnum(t.target_id) + ",\"slot\":" + jnum(t.slot) +
             ",\"progress\":" + pbuf + ",\"remaining_days\":" + jnum(t.remaining_days) +
             ",\"key\":" + jesc(t.key) + "}";
    }
    o += "]";
    return o;
}

std::string dirty_json(const ActionResult& res) {
    std::string o = "[";
    for (size_t i = 0; i < res.dirty.size(); i++) {
        if (i) o += ",";
        o += "{\"scope\":" + jnum(res.dirty[i].scope) +
             ",\"id\":" + jnum(res.dirty[i].id) + "}";
    }
    o += "]";
    return o;
}

bool config_external_country(uint32_t cid) {
    std::lock_guard<std::mutex> lk(g_mu);
    auto it = g_cfg.find(cid);
    if (it == g_cfg.end()) return false;
    const Cfg& c = it->second;
    return c.mode == "external" || c.mode == "hybrid";
}

std::string receipt_stage(const Receipt& r) {
    if (!r.handler_ok) return "rejected";
    if (r.commands.empty()) return "no_command";
    bool all_exec = true, any_exec = false, all_posted = true, all_session_posted = true;
    bool any_srej = false, any_fail = false, all_val_rej = true;
    for (const ReceiptCmd& c : r.commands) {
        if (c.executed) any_exec = true;
        else all_exec = false;
        if (!c.posted) all_posted = false;
        if (!c.session_posted) all_session_posted = false;
        if (c.session_rejected) any_srej = true;
        if (c.post_failed) any_fail = true;
        if (!(c.validated && !c.validate_ok)) all_val_rej = false;
    }
    if (all_exec) return "executed";
    if (any_exec) return "partial";
    if (any_srej) return "session_rejected";
    if (all_session_posted) return "posted_session";
    if (any_fail) return "post_failed";
    if (all_posted) return "queued_ai";
    if (all_val_rej) return "validated_rejected";
    return "rejected";
}

std::string receipt_reason(const Receipt& r) {
    if (!r.handler_ok) return r.reason.empty() ? r.message : r.reason;
    for (const ReceiptCmd& c : r.commands) {
        if (!c.reason.empty()) return c.reason;
    }
    return r.reason;
}

std::string receipt_to_json(const Receipt& r) {
    std::string stage = receipt_stage(r);
    std::string reason = receipt_reason(r);
    bool all_posted = !r.commands.empty();
    bool all_session_posted = !r.commands.empty();
    bool all_executed = !r.commands.empty();
    for (const auto& c : r.commands) {
        if (!c.posted) all_posted = false;
        if (!c.session_posted) all_session_posted = false;
        if (!c.executed) all_executed = false;
    }
    const ReceiptCmd* c0 = r.commands.empty() ? nullptr : &r.commands[0];
    std::string o = "{\"id\":" + jnum((int64_t)r.id) +
                    ",\"request_id\":" + jnum((int64_t)r.request_id) +
                    ",\"country_id\":" + jnum(r.country_id) +
                    ",\"action_id\":" + jnum(r.action_id) +
                    ",\"action\":" + jesc(r.action) +
                    ",\"params\":" + r.params_json +
                    ",\"stage\":" + jesc(stage) +
                    ",\"reason\":" + jesc(reason) +
                    ",\"handler_ok\":" + jbool(r.handler_ok) +
                    ",\"error_code\":" + jnum(r.error_code) +
                    ",\"result_status\":" + jesc(r.result_status) +
                    ",\"message\":" + jesc(r.message) +
                    ",\"tasks\":" + r.tasks_json +
                    ",\"dirty\":" + r.dirty_json +
                    ",\"enqueue_ok\":" + jbool(all_posted) +
                    ",\"session_posted\":" + jbool(all_session_posted) +
                    ",\"executed\":" + jbool(all_executed) +
                    ",\"cmd_ptr\":" + jptr(c0 ? (uintptr_t)c0->orig_ptr : 0) +
                    ",\"cmd_token\":" + jnum(c0 ? c0->token : 0) +
                    ",\"cmd_flag16\":" + jnum(c0 && (c0->session_posted || c0->posted) ? 1 : 0) +
                    ",\"day\":" + jnum(r.day) + ",\"tick\":" + jnum(r.tick) +
                    ",\"post_day\":" + jnum(c0 ? c0->post_day : 0) +
                    ",\"post_tick\":" + jnum(c0 ? c0->post_tick : 0) +
                    ",\"exec_day\":" + jnum(c0 ? c0->exec_day : 0) +
                    ",\"exec_tick\":" + jnum(c0 ? c0->exec_tick : 0) +
                    ",\"commands\":[";
    for (size_t i = 0; i < r.commands.size(); i++) {
        const ReceiptCmd& c = r.commands[i];
        if (i) o += ",";
        o += "{\"index\":" + jnum((int64_t)i) +
             ",\"name\":" + jesc(c.name) +
             ",\"cmd_ptr\":" + jptr((uintptr_t)c.orig_ptr) +
             ",\"vtable_rva\":" + jptr((uintptr_t)c.vtable_rva) +
             ",\"validated\":" + jbool(c.validated) +
             ",\"validate_ok\":" + jbool(c.validate_ok) +
             ",\"validate_reason\":" + jesc(c.validate_reason) +
             ",\"posted\":" + jbool(c.posted) +
             ",\"session_posted\":" + jbool(c.session_posted) +
             ",\"executed\":" + jbool(c.executed) +
             ",\"session_rejected\":" + jbool(c.session_rejected) +
             ",\"post_failed\":" + jbool(c.post_failed) +
             ",\"token\":" + jnum(c.token) +
             ",\"post_day\":" + jnum(c.post_day) +
             ",\"post_tick\":" + jnum(c.post_tick) +
             ",\"exec_day\":" + jnum(c.exec_day) +
             ",\"exec_tick\":" + jnum(c.exec_tick) +
             ",\"reason\":" + jesc(c.reason) + "}";
    }
    o += "]}";
    return o;
}

void execute_controller_action(uint64_t base, uint64_t req_id, uint32_t lone_cid,
                               const J& act, const GameMeta& m, Receipt& out) {
    uint32_t cid = INVALID_ID;
    if (act.get("country_id") && act.get("country_id")->t == J::NUM)
        cid = (uint32_t)j_int(&act, "country_id", INVALID_ID);
    else if (act.get("params") && act.get("params")->t == J::OBJ &&
             act.get("params")->get("country_id") &&
             act.get("params")->get("country_id")->t == J::NUM)
        cid = (uint32_t)j_int(act.get("params"), "country_id", INVALID_ID);
    else if (lone_cid != INVALID_ID)
        cid = lone_cid;

    uint32_t action_id = 0;
    std::string action_name;
    if (act.get("action_id") && act.get("action_id")->t == J::NUM) {
        action_id = (uint32_t)j_int(&act, "action_id", 0);
    } else {
        action_name = j_str(&act, "action", "");
    }
    const ActionDef* def = action_id ? registry().find_id(action_id)
                                     : registry().find_name(action_name);
    out.request_id = req_id;
    out.country_id = cid;
    out.action_id = def ? def->id : action_id;
    out.action = def ? def->name : action_name;
    out.day = m.day;
    out.tick = m.tick;
    out.params_json = "{}";
    auto fail = [&](const std::string& why, int code) {
        out.handler_ok = false;
        out.reason = why;
        out.message = why;
        out.error_code = code;
        out.result_status = "REJECTED";
    };
    if (!def) {
        fail("unknown_action", ERR_UNKNOWN_ACTION);
        return;
    }
    if (cid == INVALID_ID) {
        fail("missing_country_id", ERR_INVALID_PARAM);
        return;
    }
    if (!config_external_country(cid)) {
        fail("country_not_controlled", ERR_INVALID_PARAM);
        return;
    }
    if (!def->ai_queue_compatible) {
        fail(def->ai_incompatible_reason && *def->ai_incompatible_reason
                 ? def->ai_incompatible_reason
                 : "action is not compatible with AI command queue",
             ERR_NOT_IMPLEMENTED);
        return;
    }
    if (def->country_param == 0xFF) {
        fail("action is not empire-scoped", ERR_INVALID_PARAM);
        return;
    }
    AiState st = read_ai_state(base, cid);
    if (!valid_ptr(st.cptr)) {
        fail("country_not_found", ERR_NOT_FOUND);
        return;
    }
    if (!valid_ptr(st.ai)) {
        fail("no_ai_object", ERR_NOT_FOUND);
        return;
    }

    const J* params_obj = act.get("params");
    std::vector<Param> params;
    params.reserve(def->params.size());
    for (size_t i = 0; i < def->params.size(); i++) {
        const ParamSpec& spec = def->params[i];
        const J* val = nullptr;
        if (params_obj && params_obj->t == J::OBJ) {
            val = params_obj->get(spec.name);
        } else if (params_obj && params_obj->t == J::ARR) {
            if (i < params_obj->arr.size()) val = &params_obj->arr[i];
        } else if (!params_obj) {
            val = act.get(spec.name);
        }
        if ((int)i == (int)def->country_param) {
            if (val && val->t == J::NUM) {
                int64_t given = val->is_int ? val->iv : (int64_t)val->num;
                if (given >= 0 && (uint32_t)given != cid) {
                    fail("country_id_mismatch", ERR_INVALID_PARAM);
                    return;
                }
            }
            Param p;
            p.type = 0;
            uint32_t u = cid;
            p.data.assign((const uint8_t*)&u, (const uint8_t*)&u + 4);
            params.push_back(std::move(p));
            continue;
        }
        Param p;
        std::string perr;
        if (!json_to_param(spec, val, p, perr)) {
            fail(perr, ERR_INVALID_PARAM);
            return;
        }
        params.push_back(std::move(p));
    }
    out.params_json = params_to_json(def, params);

    ExecEnv env;
    env.base = (uintptr_t)base;
    env.request_id = (uint32_t)req_id;
    env.confirm_frames = 0;
    env.confirm_timeout_ms = 0;
    env.frame_clock = false;
    uint64_t basep = base;
    uint8_t old_global = u8((uintptr_t)basep + RVA_FLAG_ALLOW_GLOBAL);
    uint8_t old_player = u8((uintptr_t)basep + RVA_FLAG_ALLOW_PLAYER);
    uint8_t one = 1;
    le_bridge_mem_write((uintptr_t)basep + RVA_FLAG_ALLOW_GLOBAL, &one, 1);
    le_bridge_mem_write((uintptr_t)basep + RVA_FLAG_ALLOW_PLAYER, &one, 1);
    AiActionContext ctx(base, cid, st.ai, g_trace_on.load());
    ActionResult res;
    try {
        res = registry().execute_in_context(env, def, params, &ctx, false, false);
    } catch (...) {
        res.set_legacy(ERR_INTERNAL, "action handler threw");
    }
    le_bridge_mem_write((uintptr_t)basep + RVA_FLAG_ALLOW_GLOBAL, &old_global, 1);
    le_bridge_mem_write((uintptr_t)basep + RVA_FLAG_ALLOW_PLAYER, &old_player, 1);
    out.handler_ok = res.error == ERR_OK && res.status != STATUS_REJECTED;
    out.error_code = res.error;
    out.result_status = action_status_str(res.status);
    out.message = res.message;
    out.tasks_json = task_refs_json(res);
    out.dirty_json = dirty_json(res);
    out.reason = out.handler_ok ? "" : res.message;
    out.commands = ctx.posted_;
}

// ---- hook wrappers ---------------------------------------------------------
void hook_process_ai(void* gs_this) {
    bool tr = g_trace_on.load();
    GameMeta m = read_gmeta();
    bool need_vt = g_traj_enabled;
    if (!need_vt) {
        std::lock_guard<std::mutex> lk(g_mu);
        for (const auto& kv : g_cfg) {
            if (kv.second.mode == "external" || kv.second.mode == "hybrid") {
                need_vt = true;
                break;
            }
        }
    }
    if (need_vt && m.in_game) ensure_vtable_map((uintptr_t)m.base);
    if (tr) {
        std::string f = "\"sb_enable_ai\":" +
                        jnum((int64_t)u8((uintptr_t)m.base + 0x5448690)) +
                        ",\"paused\":" + jnum(m.paused) +
                        ",\"speed\":" + jnum(m.speed);
        trace_event("process_ai_enter", f);
    }
    if (g_orig_process_ai) g_orig_process_ai(gs_this);
    if (tr) trace_event("process_ai_exit", "");
}

std::vector<void*> g_last_parallel_list;
void run_controller_after_parallel(void** list, int count);

void hook_update_ai_parallel(void** list, int count) {
    bool tr = g_trace_on.load();
    if (tr) {
        GameMeta m = read_gmeta();
        std::string ids = "[";
        for (int i = 0; i < count; i++) {
            if (i) ids += ",";
            uint32_t cid = ai_country_id((uintptr_t)(list ? list[i] : nullptr));
            ids += jnum(cid);
        }
        ids += "]";
        uintptr_t cheat = (uintptr_t)m.base + RVA_CHEAT;
        std::string f = "\"count\":" + jnum(count) +
                        ",\"country_ids\":" + ids +
                        ",\"player_id\":" + jnum((int64_t)m.player_id) +
                        ",\"cheat_ai\":" + jnum((int64_t)u8(cheat + 0x72)) +
                        ",\"cheat_human_ai\":" + jnum((int64_t)u8(cheat + 0x73));
        trace_event("ai_round_begin", f);
    }
    if (g_native_background && g_traj_enabled) {
        std::lock_guard<std::mutex> lk(g_native_ctx_mu);
        g_native_ctx_seen.clear();
    }
    if (g_orig_update_parallel) g_orig_update_parallel(list, count);
    if (tr) trace_event("ai_round_end", "");
    record_native_background_contexts();
    run_controller_after_parallel(list, count);
}

uint64_t hook_ccai_update(void* ai) {
    if (!g_orig_ccai_update) return 0;
    if (!g_trace_on.load()) return g_orig_ccai_update(ai);
    GameMeta m = read_gmeta();
    uint32_t cid = ai_country_id((uintptr_t)ai);
    AiState before = read_ai_state(m.base, cid);
    uint64_t ret = g_orig_ccai_update(ai);
    AiState after = read_ai_state(m.base, cid);
    std::string f = gate_fields_inner(before, true);
    f += ",\"weekly_counter_before\":" + jnum(before.weekly) +
         ",\"monthly_counter_before\":" + jnum(before.monthly) +
         ",\"yearly_counter_before\":" + jnum(before.yearly);
    f += ",\"weekly_counter_after\":" + jnum(after.weekly) +
         ",\"monthly_counter_after\":" + jnum(after.monthly) +
         ",\"yearly_counter_after\":" + jnum(after.yearly);
    f += ",\"queue_before\":" + jnum(before.qcount) +
         ",\"queue_after\":" + jnum(after.qcount);
    f += ",\"return\":" + jnum((int64_t)ret);
    // deltas reflect whether CAICore::Update actually ran (gates passed)
    f += ",\"counters_changed\":" +
         jbool(before.weekly != after.weekly || before.monthly != after.monthly ||
               before.yearly != after.yearly);
    trace_event("ai_update", f);
    return ret;
}

uint64_t hook_cadence(const char* type, OrigUnary orig, void* core, bool trace) {
    if (!orig) return 0;
    if (trace) {
        uint32_t cid = ai_country_id((uintptr_t)core);
        trace_event(type, "\"country_id\":" + jnum(cid));
    }
    return orig(core);
}
void hook_war_on_end(void* w, int status) {
    // Snapshot before the original runs: it clears participants and flips the war
    // record, while the object pointer is still valid here.
    cache_war_terminal((uintptr_t)w, status);
    if (g_orig_war_on_end) g_orig_war_on_end(w, status);
}

uint64_t hook_daily(void* core) {
    return hook_cadence("cadence_daily", g_orig_daily, core, g_trace_on.load());
}
uint64_t hook_weekly(void* core) {
    return hook_cadence("cadence_weekly", g_orig_weekly, core, g_trace_on.load());
}
uint64_t hook_monthly(void* core) {
    return hook_cadence("cadence_monthly", g_orig_monthly, core, g_trace_on.load());
}
uint64_t hook_yearly(void* core) {
    return hook_cadence("cadence_yearly", g_orig_yearly, core, g_trace_on.load());
}

uint64_t hook_add_ai_cmd(void* ai, void* cmd) {
    if (!g_orig_add_ai_cmd) return 0;
    bool tr = g_trace_on.load();
    uintptr_t aip = (uintptr_t)ai;
    uintptr_t cmdp = (uintptr_t)cmd;
    uint32_t cid = ai_country_id(aip);
    uint32_t q_before = valid_ptr(aip) ? u32(aip + 0x52C) : 0;
    uint32_t tok = valid_ptr(cmdp) ? u32(cmdp + 0x18) : 0;
    uint8_t flag_pre = valid_ptr(cmdp) ? u8(cmdp + 0x16) : 0;
    uint64_t vt_rva64 = valid_ptr(cmdp) ? ((uint64_t)u64(cmdp) - (uint64_t)le_bridge_base()) : 0;
    uint32_t vt_rva = (uint32_t)vt_rva64;
    std::string cname = cmd_name_for_vtable(vt_rva);
    std::string mapped = map_command_to_action(cname);
    if (cname == "add_buildable_to_queue_command") {
        uintptr_t bp = valid_ptr(cmdp) ? (uintptr_t)u64(cmdp + 32) : 0;
        const char* ba = buildable_action_for_vtable((uintptr_t)le_bridge_base(), bp);
        if (ba && *ba) mapped = ba;
    }
    uint32_t order_vt = 0;
    auto build_params = [&]() -> std::string {
        uintptr_t b = (uintptr_t)le_bridge_base();
        if (cname == "queue_fleet_order_command" || cname == "queue_fleets_order_command") {
            std::string act, params;
            if (decode_fleet_order_cmd(b, cmdp, cname, act, params, &order_vt)) mapped = act;
            else mapped.clear();
            return params.empty() ? std::string("{}") : params;
        }
        return command_params_json(b, cmdp, cname);
    };
    bool internal = is_internal_ai_cmd_name(cname);
    bool full = config_full_external(cid);
    bool hybrid_research = config_hybrid_research(cid);
    bool research_cmd = (vt_rva == 0x5220748u || vt_rva == 0x5220818u ||
                         cname == "research_technology_command" ||
                         cname == "cancel_research_technology_command");
    bool suppress = (full && !internal) || (hybrid_research && research_cmd);
    if (!suppress && config_hybrid_fleet(cid) && !internal) {
        // hybrid "fleet": take over ONLY the operational fleet orders of the
        // science / construction / military fleets (move, survey, outpost,
        // orbit, merge, cancel, follow, return).  EVERYTHING ELSE stays with
        // the native AI -- in particular the dedicated science commands it
        // decides itself: research_anomaly_command, research_special_project_command,
        // collect_data_fleet_order_command (special projects at debris etc.),
        // excavate_archaeological_site_fleet_order_command, explore_astral_rift_fleet_order_command,
        // explore_bypass_command, research_anomalies, colonize_planet_order,
        // fleet_land_armies_command, switch_fleet_stance_command, scripted
        // orders, ...  Unknown / not-yet-decoded order holders also FAIL OPEN
        // (left to the native AI) so uncovered actions keep working normally.
        // Empirically (720 d native trace): the only queue_fleet*_order_command
        // the AI issues are return_fleet; survey goes through survey_planet_order;
        // outposts through build_orbital_station_order; anomalies/research through
        // research_anomaly_command -- all classified explicitly below.
        bool fleet_cmd = false;
        if (cname == "queue_fleet_order_command" || cname == "queue_fleets_order_command") {
            std::string fact, fprm;
            uint32_t fvt = 0;
            if (decode_fleet_order_cmd((uintptr_t)le_bridge_base(), cmdp, cname,
                                       fact, fprm, &fvt)) {
                // decoded embedded CFleetOrder: ours = movement/merge/survey;
                // AI keeps colonize, land_armies, research_anomaly, collect_data
                fleet_cmd = (fact == "return_fleet" || fact == "fly_fleet_to_coordinates" ||
                             fact == "orbit_planet" || fact == "survey" ||
                             fact == "follow_fleet" || fact == "merge_fleets");
            } else {
                fleet_cmd = false;  // uncovered order type: let the native AI decide
            }
        } else {
            std::string ma = mapped.empty() ? map_command_to_action(cname) : mapped;
            fleet_cmd = (ma == "move_fleet" || ma == "orbit_planet" ||
                         ma == "cancel_fleet_orders" || ma == "follow_fleet" ||
                         ma == "merge_fleets" || ma == "fly_fleet_to_coordinates" ||
                         ma == "survey" || ma == "build_outpost" ||
                         cname == "fleet_send_to_location" ||
                         cname == "survey_planet_order" ||
                         cname == "build_orbital_station_order" ||
                         cname == "fleet_orbit_planet" ||
                         cname == "fleet_cancel_orders" ||
                         cname == "fleet_cancel_order" ||
                         cname == "merge_fleets_command" ||
                         cname == "fleet_fly_to_coordinates" ||
                         cname == "follow_command");
        }
        if (fleet_cmd) suppress = true;
    }
    if (suppress) {
        {
            std::lock_guard<std::mutex> lk(g_mu);
            g_native_cmd_suppressed++;
            std::string key = cname.empty() ? ("vtable_" + std::to_string(vt_rva)) : cname;
            g_native_cmd_counts[key + "|suppressed"]++;
        }
        std::string cfields = command_fields_json(cmdp, cname);
        std::string cparams = build_params();
        std::string otf = order_vt ? (",\"order_vtable_rva\":" + jptr((uintptr_t)order_vt)) : "";
        std::string tf = "\"country_id\":" + jnum(cid) +
                         ",\"vtable_rva\":" + jptr((uintptr_t)vt_rva) +
                         ",\"command\":" + jesc(cname) +
                         ",\"mapped_action\":" + jesc(mapped) +
                         ",\"role\":\"strategic\",\"suppressed\":true" +
                         otf +
                         ",\"fields\":" + cfields + ",\"params\":" + cparams;
        native_context_mark(cid);
        traj_record("native_command", tf);
        if (tr) trace_event("native_cmd_suppressed", tf);
        return 0;
    }
    uint64_t ret = g_orig_add_ai_cmd(ai, cmd);
    uint32_t q_after = valid_ptr(aip) ? u32(aip + 0x52C) : 0;
    bool accepted = q_after > q_before;
    if (accepted) {
        {
            std::lock_guard<std::mutex> lk(g_mu);
            g_native_cmd_total++;
            std::string key = cname.empty() ? ("vtable_" + std::to_string(vt_rva)) : cname;
            g_native_cmd_counts[key]++;
            if (!mapped.empty()) g_action_cmd_map[mapped]++;
        }
        std::string cfields = command_fields_json(cmdp, cname);
        std::string cparams = build_params();
        std::string otf = order_vt ? (",\"order_vtable_rva\":" + jptr((uintptr_t)order_vt)) : "";
        std::string tf = "\"country_id\":" + jnum(cid) +
                         ",\"vtable_rva\":" + jptr((uintptr_t)vt_rva) +
                         ",\"command\":" + jesc(cname) +
                         ",\"mapped_action\":" + jesc(mapped) +
                         ",\"role\":" + jesc(internal ? "internal_maintenance" : "strategic") +
                         ",\"suppressed\":false" +
                         otf +
                         ",\"fields\":" + cfields + ",\"params\":" + cparams;
        native_context_mark(cid);
        traj_record("native_command", tf);
    }
    if (tr) {
        std::string f = "\"country_id\":" + jnum(cid) +
                        ",\"cmd_ptr\":" + jptr(cmdp) +
                        ",\"vtable_rva\":" + jptr((uintptr_t)vt_rva) +
                        ",\"token\":" + jnum(tok) +
                        ",\"flag16_before\":" + jnum(flag_pre) +
                        ",\"queue_before\":" + jnum(q_before) +
                        ",\"queue_after\":" + jnum(q_after) +
                        ",\"command\":" + jesc(cname) +
                        ",\"accepted\":" + jbool(accepted);
        trace_event("cmd_enqueue", f);
    }
    return ret;
}

uint64_t hook_post_ai_cmds(void* ai) {
    if (!g_orig_post_ai_cmds) return 0;
    bool tr = g_trace_on.load();
    uint32_t cid = ai_country_id((uintptr_t)ai);
    uint32_t n = valid_ptr((uintptr_t)ai) ? u32((uintptr_t)ai + 0x52C) : 0;
    if (tr && n > 0) {
        trace_event("cmd_flush", "\"country_id\":" + jnum(cid) + ",\"count\":" + jnum(n));
    }
    return g_orig_post_ai_cmds(ai);
}

uint64_t hook_post_cmd(void* cmd, int is_ai) {
    if (!g_orig_post_cmd) return 0;
    bool tr = g_trace_on.load();
    uintptr_t cp = (uintptr_t)cmd;
    uint32_t tok = valid_ptr(cp) ? u32(cp + 0x18) : 0;
    uint8_t flag = valid_ptr(cp) ? u8(cp + 0x16) : 0;
    uint8_t flag14 = valid_ptr(cp) ? u8(cp + 0x14) : 0;
    uint64_t vt_rva = valid_ptr(cp) ? ((uint64_t)u64(cp) - (uint64_t)le_bridge_base()) : 0;
    bool have_ref = false;
    CmdRef ref;
    uintptr_t token_slot = 0;
    uint32_t predicted_token = 0;
    if (valid_ptr(cp)) {
        std::lock_guard<std::mutex> lk(g_mu);
        auto it = g_orig_cmd_ref.find(cmd);
        if (it != g_orig_cmd_ref.end()) {
            have_ref = true;
            ref = it->second;
            g_orig_cmd_ref.erase(it);
        }
    }
    if (have_ref && flag14 == 0) {
        uintptr_t session = current_session_weak(le_bridge_base());
        uintptr_t server = valid_ptr(session) ? (uintptr_t)u64(session + 0x60) : 0;
        token_slot = server_token_slot(le_bridge_base(), server);
        if (token_slot) predicted_token = u32(token_slot);
    } else if (have_ref) {
        predicted_token = tok;
    }
    uint64_t rc = g_orig_post_cmd(cmd, is_ai);
    if (have_ref) {
        uint32_t token = 0;
        bool got_token = false;
        if (flag14 == 0) {
            if (token_slot) {
                uint32_t after = u32(token_slot);
                if (after > predicted_token) {
                    token = predicted_token;
                    got_token = true;
                }
            }
        } else {
            token = predicted_token;
            got_token = true;
        }
        GameMeta m = read_gmeta();
        std::lock_guard<std::mutex> lk(g_mu);
        auto rit = g_receipts.find(ref.receipt_id);
        if (rit != g_receipts.end() && ref.idx < rit->second.commands.size()) {
            ReceiptCmd& c = rit->second.commands[ref.idx];
            if (got_token) {
                c.session_posted = true;
                c.token = token;
                c.post_day = m.day;
                c.post_tick = m.tick;
                g_token_ref[token] = ref;
            } else {
                c.post_failed = true;
                c.reason = "PostCommandToSession did not enqueue command";
            }
        }
    }
    if (tr) {
        std::string f = "\"cmd_ptr\":" + jptr(cp) +
                        ",\"is_ai\":" + jbool(is_ai != 0) +
                        ",\"flag16\":" + jnum(flag) +
                        ",\"token\":" + jnum(tok) +
                        ",\"vtable_rva\":" + jptr((uintptr_t)vt_rva) +
                        ",\"rc\":" + jnum((int64_t)(rc & 0xFF));
        trace_event("cmd_post", f);
    }
    return rc;
}

uint64_t hook_after_cmd(void* cmd, void* gs) {
    if (!g_orig_after_cmd) return 0;
    bool tr = g_trace_on.load();
    uintptr_t cp = (uintptr_t)cmd;
    uint32_t tok = valid_ptr(cp) ? u32(cp + 0x18) : 0;
    uint8_t flag = valid_ptr(cp) ? u8(cp + 0x16) : 0;
    uint64_t vt_rva = valid_ptr(cp) ? ((uint64_t)u64(cp) - (uint64_t)le_bridge_base()) : 0;
    if (valid_ptr(cp) && tok != 0) {
        GameMeta m = read_gmeta();
        std::lock_guard<std::mutex> lk(g_mu);
        auto it = g_token_ref.find(tok);
        if (it != g_token_ref.end()) {
            CmdRef ref = it->second;
            g_token_ref.erase(it);
            auto rit = g_receipts.find(ref.receipt_id);
            if (rit != g_receipts.end() && ref.idx < rit->second.commands.size()) {
                ReceiptCmd& c = rit->second.commands[ref.idx];
                c.executed = true;
                c.exec_day = m.day;
                c.exec_tick = m.tick;
            }
        }
    }
    if (tr) {
        std::string f = "\"cmd_ptr\":" + jptr(cp) +
                        ",\"flag16\":" + jnum(flag) +
                        ",\"token\":" + jnum(tok) +
                        ",\"vtable_rva\":" + jptr((uintptr_t)vt_rva);
        trace_event("cmd_exec", f);
    }
    return g_orig_after_cmd(cmd, gs);
}

uint64_t hook_unlock_tech(void* module) {
    if (!g_orig_unlock_tech) return 0;
    uintptr_t modp = (uintptr_t)module;
    uintptr_t ai = valid_ptr(modp) ? (uintptr_t)u64(modp + 0x08) : 0;
    uint32_t cid = ai_country_id(ai);
    if (config_external_research(cid)) {
        if (g_trace_on.load()) trace_event("unlock_suppressed", "\"country_id\":" + jnum(cid));
        return 0;
    }
    if (g_trace_on.load()) trace_event("unlock_native", "\"country_id\":" + jnum(cid));
    return g_orig_unlock_tech(module);
}

// ---- controller dispatch (main thread, after UpdateAIParallel) -------------
std::string build_request_json(const GameMeta& m, uint64_t req_id,
                               const std::vector<uint32_t>& cids,
                               const std::vector<void*>& list_ai_ptrs,
                               std::set<uintptr_t>& out_list_set) {
    out_list_set.clear();
    for (void* p : list_ai_ptrs) out_list_set.insert((uintptr_t)p);
    std::string req = "{\"request_id\":" + jnum((int64_t)req_id);
    req += ",\"day\":" + jnum(m.day) + ",\"tick_counter\":" + jnum(m.tick);
    req += ",\"raw_date\":" + jnum(m.raw_date);
    req += ",\"year\":" + jnum(m.year) + ",\"month\":" + jnum(m.month) +
           ",\"day_of_month\":" + jnum(m.dom);
    req += ",\"episode_id\":" + jesc(g_episode_id);
    req += ",\"gate\":" + (g_last_gate_json.empty() ? "{}" : g_last_gate_json);
    req += ",\"action_catalog\":" + action_catalog_json();
    req += ",\"countries\":[";
    bool first = true;
    if (g_traj_enabled) g_capture_obs_json.clear();
    for (uint32_t cid : cids) {
        AiState st = read_ai_state(m.base, cid);
        bool in_list = valid_ptr(st.ai) && out_list_set.count(st.ai) != 0;
        if (!first) req += ",";
        first = false;
        std::string obs = build_observation_object(m.base, cid, st, in_list);
        if (g_traj_enabled) {
            if (!g_capture_obs_json.empty()) g_capture_obs_json += ",";
            g_capture_obs_json += obs;
        }
        req += obs;
    }
    req += "]}";
    return req;
}

std::string gate_fields_for_traj() {
    return "\"gate\":" + (g_last_gate_json.empty() ? "{}" : g_last_gate_json);
}

void controller_dispatch(uint64_t base, const std::vector<uint32_t>& cids) {
    GameMeta m = read_gmeta();
    if (!m.in_game) return;
    if (cids.empty()) return;
    // Expire previously posted receipt commands that were never executed in Session.
    {
        std::lock_guard<std::mutex> lk(g_mu);
        for (auto& kv : g_receipts) {
            Receipt& r = kv.second;
            for (size_t i = 0; i < r.commands.size(); i++) {
                ReceiptCmd& c = r.commands[i];
                if (c.session_posted && !c.executed && c.post_day < m.day) {
                    c.session_rejected = true;
                    c.reason = "not executed before next ProcessAI round (session IsValid failed or dropped)";
                    if (c.token) {
                        auto tit = g_token_ref.find(c.token);
                        if (tit != g_token_ref.end() && tit->second.receipt_id == r.id &&
                            tit->second.idx == (uint32_t)i) {
                            g_token_ref.erase(tit);
                        }
                    }
                }
            }
        }
    }
    uint64_t req_id;
    int64_t timeout_ms;
    {
        std::lock_guard<std::mutex> lk(g_mu);
        req_id = ++g_req_seq;
        timeout_ms = g_timeout_ms;
        g_count_requests++;
    }
    std::vector<uint32_t> sorted = cids;
    std::sort(sorted.begin(), sorted.end());
    sorted.erase(std::unique(sorted.begin(), sorted.end()), sorted.end());
    std::set<uintptr_t> list_set;
    std::string req = build_request_json(m, req_id, sorted, g_last_parallel_list, list_set);
    if (g_traj_enabled) {
        traj_record("opportunity",
                    "\"request_id\":" + jnum((int64_t)req_id) + ",\"open\":true," +
                        gate_fields_for_traj() + ",\"observation\":[" + g_capture_obs_json + "]");
    }
    if (g_trace_on.load()) {
        std::string ids = "[";
        for (size_t i = 0; i < sorted.size(); i++) {
            if (i) ids += ",";
            ids += jnum(sorted[i]);
        }
        ids += "]";
        uintptr_t basep = (uintptr_t)base;
        std::string f = "\"request_id\":" + jnum((int64_t)req_id) +
                        ",\"countries\":" + ids +
                        ",\"allow_post\":" + jnum((int64_t)u8(basep + RVA_FLAG_ALLOW_POST)) +
                        ",\"allow_player\":" + jnum((int64_t)u8(basep + RVA_FLAG_ALLOW_PLAYER)) +
                        ",\"allow_global\":" + jnum((int64_t)u8(basep + RVA_FLAG_ALLOW_GLOBAL));
        trace_event("controller_request", f);
    }
    std::string resp_json;
    bool got = false;
    {
        std::unique_lock<std::mutex> lk(g_policy_mu);
        g_pending_id = req_id;
        g_pending_request = req;
        g_pending_active = true;
        g_response_ready = false;
        g_response_json.clear();
        g_poll_cv.notify_all();
        auto deadline = std::chrono::steady_clock::now() +
                        std::chrono::milliseconds(timeout_ms > 0 ? timeout_ms : 0);
        if (timeout_ms > 0) {
            g_resp_cv.wait_until(lk, deadline, [] { return g_response_ready; });
        }
        if (g_response_ready) {
            resp_json = g_response_json;
            got = true;
        }
        g_pending_active = false;
        g_pending_id = 0;
        g_pending_request.clear();
        g_response_ready = false;
        g_response_json.clear();
    }
    if (!got) {
        {
            std::lock_guard<std::mutex> lk(g_mu);
            g_count_timeouts++;
        }
        if (g_trace_on.load()) {
            trace_event("controller_timeout", "\"request_id\":" + jnum((int64_t)req_id));
        }
        traj_record("policy_response",
                    "\"request_id\":" + jnum((int64_t)req_id) +
                        ",\"status\":\"timeout\",\"actions\":0");
        return;
    }
    if (g_trace_on.load()) {
        trace_event("controller_response", "\"request_id\":" + jnum((int64_t)req_id) +
                                               ",\"bytes\":" + jnum((int64_t)resp_json.size()));
    }
    J rj;
    std::string perr;
    if (!parse_json(resp_json, rj, perr)) {
        if (g_trace_on.load()) trace_event("controller_error", "\"error\":" + jesc(perr));
        return;
    }
    if (rj.t != J::OBJ) return;
    int64_t rid = j_int(&rj, "request_id", -1);
    if (rid != (int64_t)req_id) {
        if (g_trace_on.load())
            trace_event("controller_error", "\"error\":\"request_id_mismatch\"");
        return;
    }
    const J* actions = rj.get("actions");
    if (!actions || actions->t != J::ARR) actions = nullptr;
    uint32_t lone_cid = sorted.size() == 1 ? sorted[0] : INVALID_ID;
    std::vector<uint32_t> flush_ids;
    if (actions) {
        for (const J& act : actions->arr) {
            if (act.t != J::OBJ) continue;
            Receipt r;
            {
                std::lock_guard<std::mutex> lk(g_mu);
                r.id = ++g_receipt_seq;
            }
            execute_controller_action(base, req_id, lone_cid, act, m, r);
            bool has_cmd = !r.commands.empty();
            if (has_cmd) {
                if (r.country_id != INVALID_ID &&
                    std::find(flush_ids.begin(), flush_ids.end(), r.country_id) == flush_ids.end())
                    flush_ids.push_back(r.country_id);
            }
            {
                std::lock_guard<std::mutex> lk(g_mu);
                g_receipts[r.id] = r;
                for (size_t i = 0; i < g_receipts[r.id].commands.size(); i++) {
                    ReceiptCmd& c = g_receipts[r.id].commands[i];
                    if (c.posted && c.orig_ptr) {
                        g_orig_cmd_ref[(void*)(uintptr_t)c.orig_ptr] = CmdRef{r.id, (uint32_t)i};
                    }
                }
            }
            if (g_trace_on.load()) {
                Receipt stored;
                {
                    std::lock_guard<std::mutex> lk(g_mu);
                    stored = g_receipts[r.id];
                }
                std::string stage = receipt_stage(stored);
                std::string reason = receipt_reason(stored);
                trace_event("controller_action",
                            "\"receipt_id\":" + jnum((int64_t)stored.id) +
                                ",\"country_id\":" + jnum(stored.country_id) +
                                ",\"action\":" + jesc(stored.action) +
                                ",\"stage\":" + jesc(stage) +
                                ",\"reason\":" + jesc(reason) +
                                ",\"commands\":" + jnum((int64_t)stored.commands.size()));
            }
            {
                Receipt stored;
                {
                    std::lock_guard<std::mutex> lk(g_mu);
                    stored = g_receipts[r.id];
                }
                std::string stage = receipt_stage(stored);
                std::string reason = receipt_reason(stored);
                traj_record("controller_action",
                            "\"request_id\":" + jnum((int64_t)req_id) +
                                ",\"receipt_id\":" + jnum((int64_t)stored.id) +
                                ",\"country_id\":" + jnum(stored.country_id) +
                                ",\"action\":" + jesc(stored.action) +
                                ",\"params\":" + stored.params_json +
                                ",\"stage\":" + jesc(stage) +
                                ",\"reason\":" + jesc(reason) +
                                ",\"result_status\":" + jesc(stored.result_status) +
                                ",\"tasks\":" + stored.tasks_json +
                                ",\"commands\":" + jnum((int64_t)stored.commands.size()));
            }
        }
    }
    traj_record("policy_response",
                "\"request_id\":" + jnum((int64_t)req_id) +
                    ",\"status\":\"ok\",\"actions\":" +
                    jnum((int64_t)(actions ? actions->arr.size() : 0)));
    std::sort(flush_ids.begin(), flush_ids.end());
    for (uint32_t cid : flush_ids) {
        uint32_t raw = 0;
        uintptr_t cptr = find_country(base, cid, &raw);
        uintptr_t ai = valid_ptr(cptr) ? (uintptr_t)u64(cptr + 0x1AD8) : 0;
        if (valid_ptr(ai) && g_orig_post_ai_cmds) hook_post_ai_cmds((void*)ai);
    }
    {
        std::lock_guard<std::mutex> lk(g_mu);
        g_count_responses++;
    }
    if (g_trace_on.load()) {
        trace_event("controller_phase_end",
                    "\"request_id\":" + jnum((int64_t)req_id) +
                        ",\"flush_countries\":" + jnum((int64_t)flush_ids.size()));
    }
}

// called from hook_update_ai_parallel after original completes
void run_controller_after_parallel(void** list, int count) {
    GameMeta m = read_gmeta();
    if (!m.in_game) return;
    std::vector<uint32_t> cids;
    {
        std::lock_guard<std::mutex> lk(g_mu);
        for (const auto& kv : g_cfg) {
            const Cfg& c = kv.second;
            bool active = (c.mode == "external") ||
                          (c.mode == "hybrid" && (c.domains & (DOMAIN_RESEARCH | DOMAIN_ALL)) != 0);
            if (active) cids.push_back(kv.first);
        }
    }
    if (cids.empty()) return;
    std::sort(cids.begin(), cids.end());
    // Lightweight update gate: scan signals/events before building full observations.
    std::vector<std::pair<uint32_t, std::string>> events;
    std::string signal_summary = "\"signals\":{";
    for (size_t i = 0; i < cids.size(); i++) {
        uint32_t raw = 0;
        uintptr_t cptr = find_country((uintptr_t)m.base, cids[i], &raw);
        if (!valid_ptr(cptr)) continue;
        detect_gate_events((uintptr_t)m.base, cids[i], cptr, m, events);
        GateSignals gs = scan_gate_signals((uintptr_t)m.base, cids[i], cptr, m);
        if (i) signal_summary += ",";
        signal_summary += "\"" + std::to_string(cids[i]) + "\":{\"research_active\":[" +
                          (gs.research_active[0] ? "true" : "false") + "," +
                          (gs.research_active[1] ? "true" : "false") + "," +
                          (gs.research_active[2] ? "true" : "false") + "],\"queue_sig\":" +
                          jesc(gs.queue_signature) + ",\"planets\":" + jnum(gs.planet_count) +
                          ",\"fleets\":" + jnum(gs.fleet_count) + ",\"open_events\":" +
                          jnum(gs.open_events) + "}";
    }
    signal_summary += "}";
    GateCfg gcfg;
    {
        std::lock_guard<std::mutex> lk(g_mu);
        gcfg = g_gate_cfg;
    }
    uint64_t opp_id = ++g_gate_opportunities;
    g_last_opportunity_id = opp_id;
    bool open = false;
    std::string trigger, skip_reason;
    if (gcfg.mode == "daily" || gcfg.mode == "daily_event") {
        open = true;
        trigger = "daily";
    } else if (gcfg.mode == "interval") {
        uint32_t iv = gcfg.interval_days ? gcfg.interval_days : 1;
        if (!g_gate_has_opened || m.day - g_last_gate_open_day >= iv) {
            open = true;
            trigger = "interval";
        } else {
            skip_reason = "interval_not_due";
        }
    } else if (gcfg.mode == "event") {
        if (!events.empty()) {
            open = true;
            trigger = "event";
        } else {
            uint32_t fb = gcfg.fallback_days;
            if (fb > 0 && (!g_gate_has_opened || m.day - g_last_gate_open_day >= fb)) {
                open = true;
                trigger = "heartbeat";
            } else {
                skip_reason = "no_gate_event";
            }
        }
    } else {
        open = true;
        trigger = gcfg.mode;
    }
    std::string events_json = gate_events_json(events);
    g_last_gate_events = events_json;
    std::string gate_json = "{\"opportunity_id\":" + jnum((int64_t)opp_id) +
                            ",\"mode\":" + jesc(gcfg.mode) +
                            ",\"day\":" + jnum(m.day) +
                            ",\"open\":" + jbool(open) +
                            ",\"trigger\":" + jesc(trigger) +
                            ",\"skip_reason\":" + jesc(skip_reason) +
                            ",\"events\":" + events_json + "," + signal_summary + "}";
    g_last_gate_json = gate_json;
    std::string gate_fields = "\"opportunity_id\":" + jnum((int64_t)opp_id) +
                              ",\"mode\":" + jesc(gcfg.mode) +
                              ",\"open\":" + jbool(open) +
                              ",\"trigger\":" + jesc(trigger) +
                              ",\"skip_reason\":" + jesc(skip_reason) +
                              ",\"events\":" + events_json;
    if (!open) {
        g_gate_skips++;
        if (g_trace_on.load()) trace_event("update_gate_skip", gate_fields);
        traj_record("opportunity", gate_fields);
        return;
    }
    g_gate_opens++;
    g_gate_has_opened = true;
    g_last_gate_open_day = m.day;
    if (g_trace_on.load()) trace_event("update_gate_open", gate_fields);
    g_last_parallel_list.clear();
    for (int i = 0; i < count; i++) g_last_parallel_list.push_back(list ? list[i] : nullptr);
    controller_dispatch(m.base, cids);
    g_last_parallel_list.clear();
}

// ---- config parsing --------------------------------------------------------
std::string domains_json(uint32_t mask) {
    std::string o = "[";
    bool f = true;
    if (mask & DOMAIN_RESEARCH) { o += "\"research\""; f = false; }
    if (mask & DOMAIN_FLEET) { if (!f) o += ","; o += "\"fleet\""; f = false; }
    if (mask & DOMAIN_ALL) { if (!f) o += ","; o += "\"all\""; }
    o += "]";
    return o;
}
std::string gate_cfg_json() {
    GateCfg g = g_gate_cfg;
    return "{\"mode\":" + jesc(g.mode) +
           ",\"interval_days\":" + jnum(g.interval_days) +
           ",\"fallback_days\":" + jnum(g.fallback_days) + "}";
}

std::string handle_config_internal(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    if (!j || j->t != J::OBJ) return err_json("expected object");

    if (j->get("trace") || j->get("enable_trace")) {
        const J* tv = j->get("trace") ? j->get("trace") : j->get("enable_trace");
        if (tv && tv->t == J::BOOL) g_trace_on.store(tv->b);
    }
    if (j_bool(j, "clear_trace")) {
        std::lock_guard<std::mutex> lk(g_trace_mu);
        g_trace_events.clear();
        g_trace_seq = 0;
    }
    if (j->get("timeout_ms") && j->get("timeout_ms")->t == J::NUM) {
        int64_t t = j_int(j, "timeout_ms", 250);
        if (t < 0) t = 0;
        if (t > 60000) t = 60000;
        std::lock_guard<std::mutex> lk(g_mu);
        g_timeout_ms = t;
    }
    // Environment, gate and trajectory configuration.
    if (j->get("gate") && j->get("gate")->t == J::OBJ) {
        const J* g = j->get("gate");
        std::lock_guard<std::mutex> lk(g_mu);
        if (g->get("mode") && g->get("mode")->t == J::STR) g_gate_cfg.mode = g->get("mode")->s;
        if (g->get("interval_days") && g->get("interval_days")->t == J::NUM)
            g_gate_cfg.interval_days = (uint32_t)std::max<int64_t>(1, j_int(g, "interval_days", 1));
        if (g->get("fallback_days") && g->get("fallback_days")->t == J::NUM)
            g_gate_cfg.fallback_days = (uint32_t)std::max<int64_t>(0, j_int(g, "fallback_days", 7));
    }
    if (j->get("gate_mode") && j->get("gate_mode")->t == J::STR) {
        std::lock_guard<std::mutex> lk(g_mu);
        g_gate_cfg.mode = j->get("gate_mode")->s;
    }
    if (j->get("episode_id")) {
        const J* ev = j->get("episode_id");
        if (ev->t == J::STR) g_episode_id = ev->s;
        else if (ev->t == J::NUM) g_episode_id = std::to_string(ev->iv);
    }
    if (j_bool(j, "reset_episode")) {
        static uint64_t ep_ctr = 0;
        char b[64];
        snprintf(b, sizeof b, "ep-%llu", (unsigned long long)++ep_ctr);
        g_episode_id = b;
        std::lock_guard<std::mutex> lk(g_mu);
        g_receipts.clear();
        g_orig_cmd_ref.clear();
        g_token_ref.clear();
        g_gate_state.clear();
        g_last_gate_json = "{}";
        g_last_gate_events = "[]";
    }
    if (j->get("trajectory") && j->get("trajectory")->t == J::BOOL)
        g_traj_enabled = j->get("trajectory")->b;
    if (j->get("trajectory_file") && j->get("trajectory_file")->t == J::STR)
        g_traj_file = j->get("trajectory_file")->s;
    if (j->get("native_background") && j->get("native_background")->t == J::BOOL) {
        g_native_background = j->get("native_background")->b;
    }
    if (j->get("record_native_background") && j->get("record_native_background")->t == J::BOOL) {
        g_native_background = j->get("record_native_background")->b;
    }
    if (j_bool(j, "trajectory_clear")) {
        std::lock_guard<std::mutex> lk(g_traj_mu);
        g_traj_events.clear();
        g_traj_seq = 0;
        g_native_cmd_counts.clear();
        g_action_cmd_map.clear();
        g_native_cmd_total = 0;
        g_native_cmd_suppressed = 0;
    }

    std::string action = j_str(j, "action", "");
    if (!j->get("country_id") && (action.empty() || action == "list")) {
        std::lock_guard<std::mutex> lk(g_mu);
        std::string o = "{\"ok\":true,\"timeout_ms\":" + jnum(g_timeout_ms) +
                        ",\"trace\":" + jbool(g_trace_on.load()) +
                        ",\"episode_id\":" + jesc(g_episode_id) +
                        ",\"gate\":" + gate_cfg_json() +
                        ",\"trajectory\":" + jbool(g_traj_enabled) +
                        ",\"native_background\":" + jbool(g_native_background) +
                        ",\"controllers\":[";
        bool first = true;
        for (const auto& kv : g_cfg) {
            if (!first) o += ",";
            first = false;
            o += "{\"country_id\":" + jnum(kv.first) +
                 ",\"mode\":" + jesc(kv.second.mode) +
                 ",\"domains\":" + domains_json(kv.second.domains) + "}";
        }
        o += "]}";
        return o;
    }
    int64_t cid = j_int(j, "country_id", -1);
    if (cid < 0 || cid > 0xFFFFFF) return err_json("bad_country_id");
    std::string mode = j_str(j, "mode", "auto");
    if (action == "remove") mode = "auto";
    if (mode != "auto" && mode != "human" && mode != "native" &&
        mode != "external" && mode != "hybrid") {
        return err_json("bad_mode");
    }
    uint32_t mask = 0;
    const J* doms = j->get("domains");
    if (doms && doms->t == J::ARR) {
        for (const J& dv : doms->arr) {
            if (dv.t == J::STR && dv.s == "research") mask |= DOMAIN_RESEARCH;
            else if (dv.t == J::STR && dv.s == "fleet") mask |= DOMAIN_FLEET;
            else if (dv.t == J::STR && (dv.s == "all" || dv.s == "full")) mask |= DOMAIN_ALL;
        }
    }
    if ((mode == "external" || mode == "hybrid") && (!doms || doms->t != J::ARR || doms->arr.empty())) {
        mask = mode == "external" ? (DOMAIN_RESEARCH | DOMAIN_ALL) : DOMAIN_RESEARCH;
    }
    {
        std::lock_guard<std::mutex> lk(g_mu);
        if (mode == "auto") {
            g_cfg.erase((uint32_t)cid);
        } else {
            g_cfg[(uint32_t)cid] = Cfg{mode, mask};
        }
    }
    std::string o = "{\"ok\":true,\"country_id\":" + jnum(cid) +
                    ",\"mode\":" + jesc(mode) +
                    ",\"domains\":" + domains_json(mask) +
                    ",\"timeout_ms\":" + jnum(g_timeout_ms) +
                    ",\"episode_id\":" + jesc(g_episode_id) +
                    ",\"gate\":" + gate_cfg_json() +
                    ",\"trajectory\":" + jbool(g_traj_enabled) +
                    ",\"native_background\":" + jbool(g_native_background) +
                    ",\"trace\":" + jbool(g_trace_on.load()) + "}";
    return o;
}

// ---- incoming-fire event recorder ---------------------------------------
// Hooks the combat hit chain without altering it:
//   CWeaponComponent::Shoot @0x2303D50
//   CMissile::MicroUpdateSerial @0x1D7ACE0
//   NCombatRules::DoHitChanceRoll @0x22A34D0
// Shoot/Missile wrappers install a thread-local attacker/target/weapon
// context; DoHitChanceRoll logs the roll, inputs and result when that
// context is active. Output is JSONL to LE_FIRE_EVENTS_FILE.
struct FireTLS {
    bool active = false;
    int kind = 0;  // 0 = direct, 1 = missile
    uint32_t atk = 0;
    uint32_t tgt = 0;
    uint64_t wpn = 0;
    uint64_t missile = 0;
    char wkey[64] = {0};
};
thread_local FireTLS g_fire_tls;
FILE* g_fire_fp = nullptr;
std::mutex g_fire_mu;
uint64_t g_fire_count = 0;

using ShootHookFn = char (*)(void*, const void*, void*);
using MissileUpdateHookFn = void (*)(void*, const void*);
using HitRollHookFn = int (*)(int, const int64_t*, const int64_t*, const int64_t*);
ShootHookFn g_orig_shoot = nullptr;
MissileUpdateHookFn g_orig_missile_update = nullptr;
HitRollHookFn g_orig_hit_roll = nullptr;

uint32_t fire_ship_id_primary(uintptr_t p) {
    if (!valid_ptr(p)) return 0;
    uint32_t raw = u32(p + 0x18) & 0xFFFFFFU;
    return (raw == 0 || raw == 0xFFFFFFU) ? 0 : raw;
}

uint32_t fire_target_ship_id(uintptr_t target) {
    if (!valid_ptr(target)) return 0;
    // Shoot/CTargetable receives the CShip secondary subobject at CShip+32.
    uintptr_t base = target - 32;
    if (!valid_ptr(base)) return 0;
    uint32_t raw = u32(base + 0x18) & 0xFFFFFFU;
    return (raw == 0 || raw == 0xFFFFFFU) ? 0 : raw;
}

char hook_shoot(void* self, const void* data, void* target) {
    if (!g_orig_shoot) return 0;
    if (!g_fire_fp) return g_orig_shoot(self, data, target);
    FireTLS prev = g_fire_tls;
    FireTLS cur;
    cur.active = true;
    cur.kind = 0;
    cur.wpn = self ? (uint64_t)u64((uintptr_t)self + 0x50) : 0;
    if (valid_ptr(cur.wpn)) {
        std::string wk = sstr((uintptr_t)cur.wpn + 0x1B0);
        if (!wk.empty()) snprintf(cur.wkey, sizeof cur.wkey, "%s", wk.c_str());
    }
    if (valid_ptr((uintptr_t)data)) {
        uintptr_t atk_ptr = (uintptr_t)u64((uintptr_t)data);
        cur.atk = fire_ship_id_primary(atk_ptr);
    }
    cur.tgt = fire_target_ship_id((uintptr_t)target);
    g_fire_tls = cur;
    char r = g_orig_shoot(self, data, target);
    g_fire_tls = prev;
    return r;
}

FILE* g_missile_trace_fp = nullptr;
bool g_missile_trace_init = false;
std::mutex g_missile_trace_mu;

void missile_trace_write(const char* phase, uintptr_t mp, void* self, const void* participants) {
    if (!g_missile_trace_init) {
        g_missile_trace_init = true;
        const char* path = getenv("LE_MISSILE_TRACE_FILE");
        if (path && *path) g_missile_trace_fp = fopen(path, "a");
    }
    if (!g_missile_trace_fp || !valid_ptr(mp)) return;
    GameMeta gm = read_gmeta();
    int64_t cx = 0, cy = 0, dx = 0, dy = 0, sp = 0;
    rd(mp + 0x28 + 0x08, &cx, 8);
    rd(mp + 0x28 + 0x10, &cy, 8);
    rd(mp + 0x60, &dx, 8);
    rd(mp + 0x68, &dy, 8);
    rd(mp + 0x70, &sp, 8);
    char line[512];
    int n = snprintf(line, sizeof line,
        "{\"phase\":\"%s\",\"day\":%u,\"tick\":%u,\"missile\":%llu,"
        "\"atk\":%u,\"tgt\":%u,\"x\":%.5f,\"y\":%.5f,"
        "\"dx\":%lld,\"dy\":%lld,\"sp\":%lld}\n",
        phase, gm.day, gm.tick, (unsigned long long)mp,
        u32(mp + 0x98) & 0xFFFFFFU, u32(mp + 0x9C) & 0xFFFFFFU,
        (double)cx / 100000.0, (double)cy / 100000.0,
        (long long)dx, (long long)dy, (long long)sp);
    if (n > 0) {
        std::lock_guard<std::mutex> lk(g_missile_trace_mu);
        if (g_missile_trace_fp) {
            fwrite(line, 1, (size_t)n, g_missile_trace_fp);
            fflush(g_missile_trace_fp);
        }
    }
}

void hook_missile_update(void* self, const void* participants) {
    if (!g_orig_missile_update) return;
    uintptr_t mp = (uintptr_t)self;
    const char* trace_env = getenv("LE_MISSILE_TRACE_FILE");
    if (trace_env && *trace_env) missile_trace_write("pre", mp, self, participants);
    if (!g_fire_fp) {
        g_orig_missile_update(self, participants);
        if (trace_env && *trace_env) missile_trace_write("post", mp, self, participants);
        return;
    }
    FireTLS prev = g_fire_tls;
    FireTLS cur;
    if (valid_ptr(mp)) {
        cur.active = true;
        cur.kind = 1;
        cur.atk = u32(mp + 0x98) & 0xFFFFFFU;
        cur.tgt = u32(mp + 0x9C) & 0xFFFFFFU;
        cur.wpn = u64(mp + 0xA8);
        if (valid_ptr((uintptr_t)cur.wpn)) {
            std::string wk = sstr((uintptr_t)cur.wpn + 0x1B0);
            if (!wk.empty()) snprintf(cur.wkey, sizeof cur.wkey, "%s", wk.c_str());
        }
        cur.missile = (uint64_t)mp;
    }
    g_fire_tls = cur;
    g_orig_missile_update(self, participants);
    g_fire_tls = prev;
    if (trace_env && *trace_env) missile_trace_write("post", mp, self, participants);
}

int hook_hit_roll(int roll, const int64_t* acc, const int64_t* trk,
                  const int64_t* ev) {
    if (!g_orig_hit_roll) return 0;
    int res = g_orig_hit_roll(roll, acc, trk, ev);
    if (g_fire_fp && g_fire_tls.active) {
        GameMeta gm = read_gmeta();
        int64_t av = acc ? *acc : 0;
        int64_t tv = trk ? *trk : 0;
        int64_t evv = ev ? *ev : 0;
        char line[512];
        int n = snprintf(line, sizeof line,
            "{\"kind\":\"%s\",\"day\":%u,\"tick\":%u,\"atk\":%u,\"tgt\":%u,"
            "\"wpn\":%llu,\"wkey\":\"%s\",\"missile\":%llu,\"acc\":%lld,\"trk\":%lld,"
            "\"ev\":%lld,\"roll\":%d,\"res\":%d}\n",
            g_fire_tls.kind == 1 ? "missile" : "direct", gm.day, gm.tick,
            g_fire_tls.atk, g_fire_tls.tgt,
            (unsigned long long)g_fire_tls.wpn,
            g_fire_tls.wkey,
            (unsigned long long)g_fire_tls.missile,
            (long long)av, (long long)tv, (long long)evv, roll, res);
        if (n > 0) {
            std::lock_guard<std::mutex> lk(g_fire_mu);
            if (g_fire_fp) {
                fwrite(line, 1, (size_t)n, g_fire_fp);
                if ((++g_fire_count & 31U) == 0) fflush(g_fire_fp);
            }
        }
    }
    return res;
}


// ---- target-selection event recorder ------------------------------------
// Hooks the two UpdateTarget result points:
//   CShipTargeting::UpdateTarget @0x2088690
//   CWeaponComponentTargeting::UpdateTarget @0x208A7D0
// Logs the target ref (this+16: low32 type, high32 id) after each update,
// including the previous ref and whether it changed. Output JSONL to
// LE_TARGET_EVENTS_FILE.
struct TargetState {
    uint32_t old_type = 3, old_id = 0xFFFFFFFFU;
    uint32_t new_type = 3, new_id = 0xFFFFFFFFU;
};
FILE* g_target_fp = nullptr;
std::mutex g_target_mu;
uint64_t g_target_count = 0;

using ShipTargetUpdateFn = uint64_t (*)(void*, const void*, const void*);
using WeaponTargetUpdateFn = uint64_t (*)(void*, const void*, const void*, const void*);
ShipTargetUpdateFn g_orig_ship_target_update = nullptr;
WeaponTargetUpdateFn g_orig_weapon_target_update = nullptr;

static TargetState target_ref_read(void* self) {
    TargetState t;
    uintptr_t sp = (uintptr_t)self;
    if (valid_ptr(sp)) {
        uint64_t r = u64(sp + 16);
        t.new_type = (uint32_t)(r & 0xFFFFFFFFULL);
        t.new_id = (uint32_t)(r >> 32);
    }
    return t;
}

static void target_log_event(const char* kind, uint32_t ship, uint64_t wpn,
                             const char* wkey, uint64_t obj, const TargetState& ts) {
    if (!g_target_fp) return;
    GameMeta gm = read_gmeta();
    char line[640];
    int n = snprintf(line, sizeof line,
        "{\"kind\":\"%s\",\"day\":%u,\"tick\":%u,\"ship\":%u,"
        "\"wpn\":%llu,\"wkey\":\"%s\",\"obj\":%llu,\"old_type\":%u,\"old_id\":%u,"
        "\"new_type\":%u,\"new_id\":%u,\"changed\":%s}\n",
        kind, gm.day, gm.tick, ship,
        (unsigned long long)wpn, wkey ? wkey : "", (unsigned long long)obj,
        ts.old_type, ts.old_id, ts.new_type, ts.new_id,
        (ts.old_type != ts.new_type || ts.old_id != ts.new_id) ? "true" : "false");
    if (n > 0) {
        std::lock_guard<std::mutex> lk(g_target_mu);
        if (g_target_fp) {
            fwrite(line, 1, (size_t)n, g_target_fp);
            if ((++g_target_count & 31U) == 0) fflush(g_target_fp);
        }
    }
}

uint64_t hook_ship_target_update(void* self, const void* ship, const void* participants) {
    if (!g_orig_ship_target_update) return 0;
    if (!g_target_fp) return g_orig_ship_target_update(self, ship, participants);
    TargetState ts = target_ref_read(self);
    ts.old_type = ts.new_type;
    ts.old_id = ts.new_id;
    uint64_t r = g_orig_ship_target_update(self, ship, participants);
    TargetState after = target_ref_read(self);
    ts.new_type = after.new_type;
    ts.new_id = after.new_id;
    uint32_t sid = 0;
    uintptr_t sp = (uintptr_t)ship;
    if (valid_ptr(sp)) sid = u32(sp + 0x18) & 0xFFFFFFU;
    target_log_event("ship_target", sid, 0, "", (uint64_t)(uintptr_t)self, ts);
    return r;
}

uint64_t hook_weapon_target_update(void* self, const void* weapon,
                                   const void* data, const void* participants) {
    if (!g_orig_weapon_target_update) return 0;
    if (!g_target_fp) return g_orig_weapon_target_update(self, weapon, data, participants);
    TargetState ts = target_ref_read(self);
    ts.old_type = ts.new_type;
    ts.old_id = ts.new_id;
    uint64_t r = g_orig_weapon_target_update(self, weapon, data, participants);
    TargetState after = target_ref_read(self);
    ts.new_type = after.new_type;
    ts.new_id = after.new_id;
    uint32_t sid = 0;
    uint64_t wpn = 0;
    // SShipComponentMicroUpdateConstData+104 is the owning CShip*;
    // CWeaponComponent+0x50 is the weapon template pointer (same as Shoot).
    uintptr_t dp = (uintptr_t)data;
    if (valid_ptr(dp)) {
        uintptr_t sp = (uintptr_t)u64(dp + 104);
        if (valid_ptr(sp)) sid = u32(sp + 0x18) & 0xFFFFFFU;
    }
    uintptr_t wp = (uintptr_t)weapon;
    std::string wkey;
    if (valid_ptr(wp)) {
        wpn = u64(wp + 0x50);
        if (valid_ptr((uintptr_t)wpn)) wkey = sstr((uintptr_t)wpn + 0x1B0);
    }
    target_log_event("weapon_target", sid, wpn, wkey.c_str(),
                     (uint64_t)(uintptr_t)self, ts);
    return r;
}


FILE* g_target_score_fp = nullptr;
bool g_target_score_init = false;
std::mutex g_target_score_mu;
using compute_target_score_fn = bool (*)(void*, const void*, const void*, int64_t*, char);
compute_target_score_fn g_orig_compute_target_score = nullptr;

bool hook_compute_target_score(void* self, const void* cand, const void* selfdata,
                               int64_t* out_score, char a5) {
    bool r = g_orig_compute_target_score(self, cand, selfdata, out_score, a5);
    if (!g_target_score_init) {
        g_target_score_init = true;
        const char* path = getenv("LE_TARGET_SCORE_FILE");
        if (path && *path) g_target_score_fp = fopen(path, "a");
    }
    if (g_target_score_fp && valid_ptr((uintptr_t)self) && valid_ptr((uintptr_t)cand)) {
        uintptr_t sp = (uintptr_t)self;
        uintptr_t cd = (uintptr_t)cand;
        uintptr_t sd = (uintptr_t)selfdata;
        uint32_t sid = u32(sp + 0x18) & 0xFFFFFFU;
        uint32_t tid = u32(cd + 56) & 0xFFFFFFU;
        int64_t score = out_score ? *out_score : 0;
        int64_t dist = valid_ptr(sd) ? *(int64_t*)(sd + 48) : 0;
        int64_t tw = *(int64_t*)(cd + 48);
        GameMeta gm = read_gmeta();
        char line[512];
        int n = snprintf(line, sizeof line,
            "{\"day\":%u,\"tick\":%u,\"self\":%u,\"tgt\":%u,\"ok\":%d,"
            "\"score\":%lld,\"dist\":%lld,\"tw\":%lld}\n",
            gm.day, gm.tick, sid, tid, (int)r, (long long)score,
            (long long)dist, (long long)tw);
        if (n > 0) {
            std::lock_guard<std::mutex> lk(g_target_score_mu);
            if (g_target_score_fp) {
                fwrite(line, 1, (size_t)n, g_target_score_fp);
                fflush(g_target_score_fp);
            }
        }
    }
    return r;
}

// ---- hook installation -----------------------------------------------------
bool install_hook(uint32_t rva, const std::vector<uint8_t>& expect, void* detour,
                  void** tramp, const char* name) {
    uintptr_t site = (uintptr_t)le_bridge_base() + rva;
    if (!valid_ptr(site)) return false;
    uint8_t cur[16] = {0};
    if (!rd(site, cur, expect.size())) return false;
    if (memcmp(cur, expect.data(), expect.size()) != 0) {
        eng_log("[le_controller] %s: site bytes differ (rva=0x%x)\n", name, rva);
        return false;
    }
    int ok = le_bridge_install_hook(rva, expect.data(), expect.size(), detour, tramp, name);
    if (!ok) eng_log("[le_controller] %s: install failed rva=0x%x\n", name, rva);
    return ok != 0;
}

}  // namespace

void controller_boot() {
    if (g_booted.exchange(true)) return;
    const char* ev = getenv("LE_CONTROLLER_TIMEOUT_MS");
    if (ev && *ev) {
        long v = strtol(ev, nullptr, 0);
        if (v >= 0) {
            std::lock_guard<std::mutex> lk(g_mu);
            g_timeout_ms = v > 60000 ? 60000 : v;
        }
    }
    const char* tr = getenv("LE_CONTROLLER_TRACE");
    if (tr && *tr && *tr != '0') g_trace_on.store(true);
    const char* tj = getenv("LE_TRAJECTORY");
    if (tj && *tj && *tj != '0') g_traj_enabled = true;
    const char* tjf = getenv("LE_TRAJECTORY_FILE");
    if (tjf && *tjf) { g_traj_file = tjf; g_traj_enabled = true; }
    const char* fef = getenv("LE_FIRE_EVENTS_FILE");
    if (fef && *fef) {
        g_fire_fp = fopen(fef, "a");
        if (g_fire_fp) {
            setvbuf(g_fire_fp, nullptr, _IOFBF, 1 << 20);
            eng_log("[le_controller] fire events -> %s\n", fef);
        } else {
            eng_log("[le_controller] fire events open failed: %s\n", fef);
        }
    }
    const char* tef = getenv("LE_TARGET_EVENTS_FILE");
    if (tef && *tef) {
        g_target_fp = fopen(tef, "a");
        if (g_target_fp) {
            setvbuf(g_target_fp, nullptr, _IOFBF, 1 << 20);
            eng_log("[le_controller] target events -> %s\n", tef);
        } else {
            eng_log("[le_controller] target events open failed: %s\n", tef);
        }
    }
    const char* ep = getenv("LE_EPISODE_ID");
    if (ep && *ep) g_episode_id = ep;
    int ok = 0, total = 0;
    auto add = [&](bool r) { total++; if (r) ok++; };
    add(install_hook(RVA_PROCESS_AI, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_process_ai,
                     (void**)&g_orig_process_ai, "process_ai"));
    add(install_hook(RVA_UPDATE_AI_PARALLEL, {0x55,0x41,0x57,0x41,0x56},
                     (void*)&hook_update_ai_parallel, (void**)&g_orig_update_parallel,
                     "update_ai_parallel"));
    add(install_hook(RVA_CCAI_UPDATE, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_ccai_update,
                     (void**)&g_orig_ccai_update, "ccountryai_update"));
    add(install_hook(RVA_CORE_DAILY, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_daily,
                     (void**)&g_orig_daily, "core_daily"));
    add(install_hook(RVA_CORE_WEEKLY, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_weekly,
                     (void**)&g_orig_weekly, "core_weekly"));
    add(install_hook(RVA_CORE_MONTHLY, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_monthly,
                     (void**)&g_orig_monthly, "core_monthly"));
    add(install_hook(RVA_CORE_YEARLY, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_yearly,
                     (void**)&g_orig_yearly, "core_yearly"));
    add(install_hook(RVA_ADD_AI_CMD, {0x41,0x57,0x41,0x56,0x53}, (void*)&hook_add_ai_cmd,
                     (void**)&g_orig_add_ai_cmd, "add_ai_command"));
    add(install_hook(RVA_POST_AI_CMDS, {0x41,0x57,0x41,0x56,0x53}, (void*)&hook_post_ai_cmds,
                     (void**)&g_orig_post_ai_cmds, "post_ai_commands"));
    add(install_hook(RVA_POST_CMD_SESSION, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_post_cmd,
                     (void**)&g_orig_post_cmd, "post_command_to_session"));
    add(install_hook(RVA_UNLOCK_TECH, {0x55,0x41,0x57,0x41,0x56}, (void*)&hook_unlock_tech,
                     (void**)&g_orig_unlock_tech, "unlock_technologies"));
    add(install_hook(RVA_AFTER_CMD_EXEC, {0x55,0x53,0x50,0x80,0x7f,0x16,0x00},
                     (void*)&hook_after_cmd, (void**)&g_orig_after_cmd, "after_command_exec"));
    add(install_hook(RVA_WAR_ON_END, {0x55,0x41,0x57,0x41,0x56},
                     (void*)&hook_war_on_end, (void**)&g_orig_war_on_end,
                     "war_on_end"));
    add(install_hook(0x2303D50U, {0x55,0x41,0x57,0x41,0x56},
                     (void*)&hook_shoot, (void**)&g_orig_shoot,
                     "combat_shoot"));
    add(install_hook(0x1D7ACE0U, {0x55,0x41,0x57,0x41,0x56},
                     (void*)&hook_missile_update,
                     (void**)&g_orig_missile_update,
                     "missile_micro_update"));
    add(install_hook(0x22A34D0U, {0x49,0x89,0xD0,0x48,0x63,0xC7},
                     (void*)&hook_hit_roll, (void**)&g_orig_hit_roll,
                     "do_hit_chance_roll"));
    add(install_hook(0x2088690U, {0x55,0x41,0x57,0x41,0x56},
                     (void*)&hook_ship_target_update,
                     (void**)&g_orig_ship_target_update,
                     "ship_target_update"));
    add(install_hook(0x208A7D0U, {0x55,0x41,0x57,0x41,0x56},
                     (void*)&hook_weapon_target_update,
                     (void**)&g_orig_weapon_target_update,
                     "weapon_target_update"));
    add(install_hook(0x2088D60U, {0x55,0x41,0x57,0x41,0x56},
                     (void*)&hook_compute_target_score,
                     (void**)&g_orig_compute_target_score,
                     "compute_target_score"));
    g_hooks_ok.store(ok);
    eng_log("[le_controller] booted hooks=%d/%d trace=%d timeout_ms=%ld\n", ok, total,
            (int)g_trace_on.load(), (long)([&] {
                std::lock_guard<std::mutex> lk(g_mu);
                return g_timeout_ms;
            })());
}

std::string controller_handle_config(const std::string& req_json) {
    return handle_config_internal(req_json);
}

std::string controller_handle_status(const std::string&) {
    GameMeta m = read_gmeta();
    std::lock_guard<std::mutex> lk(g_mu);
    std::string o = "{\"ok\":true,\"in_game\":" + jbool(m.in_game);
    o += ",\"hooks_ok\":" + jnum(g_hooks_ok.load()) + ",\"hooks_total\":18";
    o += ",\"day\":" + jnum(m.day) + ",\"tick_counter\":" + jnum(m.tick) +
         ",\"raw_date\":" + jnum(m.raw_date);
    o += ",\"speed\":" + jnum(m.speed) + ",\"paused\":" + jbool(m.paused != 0) +
         ",\"popup\":" + jnum(m.popup) + ",\"player_id\":" + jnum((int64_t)m.player_id);
    o += ",\"frame_tick\":" + jnum((int64_t)le_bridge_frame_tick());
    o += ",\"trace_enabled\":" + jbool(g_trace_on.load());
    {
        std::lock_guard<std::mutex> tl(g_trace_mu);
        o += ",\"trace_count\":" + jnum((int64_t)g_trace_events.size());
    }
    o += ",\"requests_total\":" + jnum((int64_t)g_count_requests) +
         ",\"responses_total\":" + jnum((int64_t)g_count_responses) +
         ",\"timeouts_total\":" + jnum((int64_t)g_count_timeouts);
    {
        std::lock_guard<std::mutex> pl(g_policy_mu);
        o += ",\"pending_request_id\":" + jnum((int64_t)g_pending_id) +
             ",\"pending_request\":" + jbool(g_pending_active);
    }
    o += ",\"timeout_ms\":" + jnum(g_timeout_ms);
    o += ",\"episode_id\":" + jesc(g_episode_id);
    o += ",\"gate\":" + gate_cfg_json();
    o += ",\"gate_opportunities\":" + jnum((int64_t)g_gate_opportunities) +
         ",\"gate_opens\":" + jnum((int64_t)g_gate_opens) +
         ",\"gate_skips\":" + jnum((int64_t)g_gate_skips) +
         ",\"last_opportunity_id\":" + jnum((int64_t)g_last_opportunity_id);
    o += ",\"last_gate_events\":" + (g_last_gate_events.empty() ? "[]" : g_last_gate_events);
    {
        std::lock_guard<std::mutex> tl(g_traj_mu);
        o += ",\"trajectory_enabled\":" + jbool(g_traj_enabled) +
             ",\"trajectory_count\":" + jnum((int64_t)g_traj_events.size());
    }
    o += ",\"native_cmd_total\":" + jnum((int64_t)g_native_cmd_total) +
         ",\"native_cmd_suppressed\":" + jnum((int64_t)g_native_cmd_suppressed);
    o += ",\"native_cmd_counts\":{";
    {
        std::lock_guard<std::mutex> tl(g_traj_mu);
        bool f2 = true;
        for (const auto& kv : g_native_cmd_counts) {
            if (!f2) o += ",";
            f2 = false;
            o += jesc(kv.first) + ":" + jnum((int64_t)kv.second);
        }
    }
    o += "},\"action_coverage\":{";
    {
        std::lock_guard<std::mutex> tl(g_traj_mu);
        bool f2 = true;
        for (const auto& kv : g_action_cmd_map) {
            if (!f2) o += ",";
            f2 = false;
            o += jesc(kv.first) + ":" + jnum((int64_t)kv.second);
        }
    }
    o += "},\"checkpoints\":[";
    {
        bool f2 = true;
        for (const auto& kv : g_checkpoints) {
            if (!f2) o += ",";
            f2 = false;
            o += jesc(kv.first);
        }
    }
    o += "],\"controllers\":[";
    bool first = true;
    for (const auto& kv : g_cfg) {
        if (!first) o += ",";
        first = false;
        o += "{\"country_id\":" + jnum(kv.first) + ",\"mode\":" + jesc(kv.second.mode) +
             ",\"domains\":" + domains_json(kv.second.domains) + "}";
    }
    o += "],\"receipt_counts\":{";
    int n_exec = 0, n_rej = 0, n_q = 0, n_post = 0, n_srej = 0, n_part = 0, n_nocmd = 0;
    for (const auto& kv : g_receipts) {
        std::string st = receipt_stage(kv.second);
        if (st == "executed") n_exec++;
        else if (st == "queued_ai") n_q++;
        else if (st == "posted_session") n_post++;
        else if (st == "session_rejected") n_srej++;
        else if (st == "partial") n_part++;
        else if (st == "no_command") n_nocmd++;
        else n_rej++;
    }
    o += "\"executed\":" + jnum(n_exec) + ",\"queued_ai\":" + jnum(n_q) +
         ",\"posted_session\":" + jnum(n_post) + ",\"session_rejected\":" + jnum(n_srej) +
         ",\"partial\":" + jnum(n_part) + ",\"no_command\":" + jnum(n_nocmd) +
         ",\"rejected\":" + jnum(n_rej) + "}}";
    return o;
}

std::string controller_handle_poll(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    int64_t wait_ms = 500;
    if (j && j->t == J::OBJ && j->get("timeout_ms")) wait_ms = j_int(j, "timeout_ms", 500);
    if (wait_ms < 0) wait_ms = 0;
    if (wait_ms > 10000) wait_ms = 10000;
    std::unique_lock<std::mutex> lk(g_policy_mu);
    if (!g_pending_active) {
        g_poll_cv.wait_for(lk, std::chrono::milliseconds(wait_ms),
                           [] { return g_pending_active; });
    }
    if (!g_pending_active) return "{\"pending\":false}";
    return "{\"pending\":true,\"request\":" + g_pending_request + "}";
}

std::string controller_handle_submit(const std::string& req_json) {
    J root;
    std::string perr;
    if (!parse_json(req_json, root, perr) || root.t != J::OBJ)
        return "{\"accepted\":false,\"error\":\"bad_json\"}";
    int64_t rid = j_int(&root, "request_id", -1);
    {
        std::lock_guard<std::mutex> lk(g_policy_mu);
        if (!g_pending_active || rid != (int64_t)g_pending_id)
            return "{\"accepted\":false,\"error\":\"no_matching_pending_request\"}";
        g_response_json = req_json;
        g_response_ready = true;
        g_resp_cv.notify_all();
    }
    return "{\"accepted\":true,\"request_id\":" + jnum(rid) + "}";
}

std::string controller_handle_receipts(const std::string& req_json) {
    J root;
    std::string perr;
    const J* j = nullptr;
    if (!req_json.empty()) {
        if (!parse_json(req_json, root, perr)) return err_json("bad_json");
        j = &root;
    }
    int64_t want_req = (j && j->t == J::OBJ && j->get("request_id")) ? j_int(j, "request_id", -1) : -1;
    std::lock_guard<std::mutex> lk(g_mu);
    std::string o = "{\"ok\":true,\"receipts\":[";
    bool first = true;
    for (const auto& kv : g_receipts) {
        const Receipt& r = kv.second;
        if (want_req >= 0 && r.request_id != (uint64_t)want_req) continue;
        if (!first) o += ",";
        first = false;
        o += receipt_to_json(r);
    }
    o += "]}";
    return o;
}

std::string controller_handle_trace(const std::string& req_json) {
    J root;
    std::string perr;
    const J* j = nullptr;
    if (!req_json.empty()) {
        if (!parse_json(req_json, root, perr)) return err_json("bad_json");
        j = &root;
    }
    if (j && j->t == J::OBJ && j->get("enable")) {
        const J* ev = j->get("enable");
        if (ev->t == J::BOOL) g_trace_on.store(ev->b);
    }
    bool clear = j_bool(j, "clear", false);
    std::string filter = j_str(j, "type", "");
    int64_t limit = (j && j->get("limit")) ? j_int(j, "limit", 0) : 0;
    std::vector<std::string> out;
    {
        std::lock_guard<std::mutex> lk(g_trace_mu);
        for (const std::string& ev : g_trace_events) {
            if (!filter.empty() && ev.find("\"type\":\"" + filter + "\"") == std::string::npos)
                continue;
            out.push_back(ev);
        }
        if (clear) {
            g_trace_events.clear();
            g_trace_seq = 0;
        }
    }
    size_t start = 0;
    if (limit > 0 && (size_t)limit < out.size()) start = out.size() - (size_t)limit;
    std::string o = "{\"ok\":true,\"enabled\":" + jbool(g_trace_on.load()) + ",\"events\":[";
    for (size_t i = start; i < out.size(); i++) {
        if (i > start) o += ",";
        o += out[i];
    }
    o += "]}";
    return o;
}

std::string controller_handle_observe(const std::string& req_json) {
    J root;
    std::string perr;
    const J* j = nullptr;
    if (!req_json.empty()) {
        if (!parse_json(req_json, root, perr)) return err_json("bad_json");
        j = &root;
    }
    GameMeta m = read_gmeta();
    if (!m.in_game) return err_json("not_in_game");
    std::vector<uint32_t> cids;
    if (!parse_country_list(j, cids)) {
        std::lock_guard<std::mutex> lk(g_mu);
        for (const auto& kv : g_cfg) cids.push_back(kv.first);
    }
    std::sort(cids.begin(), cids.end());
    std::string o = "{\"ok\":true,\"day\":" + jnum(m.day) +
                    ",\"tick_counter\":" + jnum(m.tick) +
                    ",\"raw_date\":" + jnum(m.raw_date) +
                    ",\"year\":" + jnum(m.year) + ",\"month\":" + jnum(m.month) +
                    ",\"day_of_month\":" + jnum(m.dom) +
                    ",\"speed\":" + jnum(m.speed) + ",\"paused\":" + jbool(m.paused != 0) +
                    ",\"country_ids\":[";
    for (size_t i = 0; i < cids.size(); i++) {
        if (i) o += ",";
        o += jnum(cids[i]);
    }
    o += "],\"countries\":[";
    for (size_t i = 0; i < cids.size(); i++) {
        if (i) o += ",";
        AiState st = read_ai_state(m.base, cids[i]);
        o += build_observation_object(m.base, cids[i], st, false);
    }
    o += "],\"tracked_wars\":";
    std::vector<uint32_t> war_ids;
    parse_id_list("war_ids", j, war_ids);
    o += obs_tracked_wars_json(m.base, war_ids);
    o += ",\"war_terminals\":" + obs_war_terminals_json();
    o += "}";
    return o;
}

// Lightweight fleet-only observation for per-day combat sampling.  Skips the
// planets/world_planets/candidates/planning/intel/diplomacy payloads built by
// OP_OBSERVE, which are irrelevant to combat tracking and dominate tick time.
std::string controller_handle_observe_fleets(const std::string& req_json) {
    J root;
    std::string perr;
    const J* j = nullptr;
    if (!req_json.empty()) {
        if (!parse_json(req_json, root, perr)) return err_json("bad_json");
        j = &root;
    }
    GameMeta m = read_gmeta();
    if (!m.in_game) return err_json("not_in_game");
    std::vector<uint32_t> cids;
    if (!parse_country_list(j, cids)) {
        std::lock_guard<std::mutex> lk(g_mu);
        for (const auto& kv : g_cfg) cids.push_back(kv.first);
    }
    std::sort(cids.begin(), cids.end());
    uintptr_t base = (uintptr_t)m.base;
    std::map<uint32_t, uint32_t> fleet_system;
    {
        std::vector<Slot> sslots = scan_db(base, RVA_SYSTEM_DB, 131072);
        for (const Slot& sl : sslots) {
            uintptr_t p = sl.ptr;
            uint32_t sid = u32(p + 0x08) & 0xFFFFFFU;
            if (sid == 0xFFFFFFU) continue;
            auto fids = read_ref_array(p + 0x1038);
            for (uint32_t fid : fids) fleet_system.emplace(fid, sid);
        }
    }
    std::string o = "{\"ok\":true,\"day\":" + jnum(m.day) + ",\"countries\":[";
    for (size_t ci = 0; ci < cids.size(); ci++) {
        if (ci) o += ",";
        uint32_t cid = cids[ci];
        ObsBundle ob;
        uint32_t raw = 0;
        uintptr_t cptr = find_country(base, cid, &raw);
        if (valid_ptr(cptr)) {
            uintptr_t fdata = (uintptr_t)u64(cptr + 0x2C80);
            uint32_t fn = u32(cptr + 0x2C8C);
            if (valid_ptr(fdata) && fn > 0 && fn < 20000) {
                std::vector<uint8_t> fraw((size_t)fn * 0x20);
                if (rd(fdata, fraw.data(), fraw.size())) {
                    for (uint32_t k = 0; k < fn; k++) {
                        uint32_t fid = 0;
                        memcpy(&fid, fraw.data() + k * 0x20 + 8, 4);
                        fid &= 0xFFFFFFU;
                        if (fid == 0xFFFFFFU) continue;
                        uintptr_t fp = slot_obj(base, RVA_FLEET_DB, fid);
                        if (!fp) continue;
                        ObsFleet of;
                        of.fleet_id = fid;
                        of.owner_id = cid;
                        of.is_own = true;
                        of.class_id = u8(fp + 0x1278);
                        of.class_key = ship_class_key(of.class_id);
                        of.military_power = (double)i64(fp + 0x308) / 100000.0;
                        uint32_t sc = u32(fp + 0x32C);
                        of.ship_count = sc < 100000 ? sc : 0;
                        of.template_id = u32(fp + 0x3D0) & 0xFFFFFFU;
                        of.name_key = sstr(fp + 0x408);
                        uint32_t st = u32(fp + 0x460);
                        of.stance = st < 3 ? (int)st : -1;
                        of.in_combat = fleet_in_combat(fp);
                        of.combat = collect_combat_stats(fp);
                        {
                            auto ship_ids = read_ref_array(fp + 0x320);
                            if (ship_ids.size() > 512) ship_ids.resize(512);
                            for (uint32_t ship_id : ship_ids) {
                                uintptr_t sp = slot_obj(base, RVA_SHIP_DB, ship_id & 0xFFFFFFU);
                                ObsShip os;
                                os.ship_id = ship_id & 0xFFFFFFU;
                                if (sp) {
                                    uint32_t dref = u32(sp + 0x9B0);
                                    if (dref != 0xFFFFFFFFU) os.design_id = dref & 0xFFFFFFU;
                                }
                                of.ships.push_back(os);
                            }
                        }
                        auto it = fleet_system.find(fid);
                        if (it != fleet_system.end()) of.system_id = it->second;
                        fill_fleet_kinematics(fp, of);
                        fill_fleet_orders(base, fp, cptr, of);
                        ob.fleets.push_back(std::move(of));
                    }
                }
            }
        }
        o += "{\"country_id\":" + jnum(cid) + ",\"fleets\":" + obs_fleets_json(ob) + "}";
    }
    o += "],\"tracked_wars\":";
    std::vector<uint32_t> war_ids;
    parse_id_list("war_ids", j, war_ids);
    o += obs_tracked_wars_json(base, war_ids);
    o += ",\"war_terminals\":" + obs_war_terminals_json();
    o += "}";
    return o;
}

// ---- batch per-ship post-modifier attributes --------------------------------
// Evaluates CShip::CalcEvasion / BuildDefenseInfo / CWeaponComponent::CalcAttackRange /
// CWeaponComponentTemplate::CalcAccuracy/CalcTracking / CShipSize::GetModifierValue /
// CComponentTemplate::GetTagValueFromModifier etc. on the game main thread in one task.
// Only the attacker-side combination formulas (identical to the decompiled Shoot path)
// are assembled here; all modifier lookups and per-stat getters are engine-native.
struct ShipAttrWeaponOut {
    uint32_t section = 0, slot = 0, index = 0;
    std::string component_key;
    double range = 0, min_range = 0, firing_arc_deg = 0;
    double mount_rotation_deg = 0;
    double min_damage = 0, max_damage = 0, cooldown = 0, min_windup = 0, max_windup = 0;
    double rate_calc = 0, cd_raw = 0;
    double rate_base_calc = 0, damage_penalty_calc = 0;
    double min_windup_raw = 0, delta_windup_raw = 0;
    std::string rate_diag;
    double accuracy = 0, tracking = 0;
    double base_accuracy = 0, base_tracking = 0;
    double hull_damage_mult = 0, armor_damage_mult = 0, shield_damage_mult = 0;
    double armor_penetration = 0, shield_penetration = 0;
    double size_damage_factor = 0, aoe_damage = 0, aoe_range = 0;
    double missile_speed_raw = 0, missile_evasion_raw = 0, missile_health_raw = 0, missile_armor_raw = 0, missile_shield_raw = 0, missile_retarget_range_raw = 0;
    double spawn_offset_x = 0, spawn_offset_y = 0;
    uint32_t template_flags = 0;
    uint32_t weapon_type = 0;
    uint32_t spread_fire = 0;
    int32_t apply_mod_target_id = -1;
    double apply_mod_min_damage = 0, apply_mod_max_damage = 0;
    double apply_mod_hull_mult = 0, apply_mod_armor_mult = 0, apply_mod_shield_mult = 0;
    double apply_mod_armor_pen = 0, apply_mod_shield_pen = 0, apply_mod_size_factor = 0;
    int64_t base_min_raw = 0, base_delta_raw = 0, dmg_mult_fix = 0, tag0_mod_fix = 0;
    double tgt_info[4] = {0, 0, 0, 0};
    int32_t target_type = -1;
    int32_t target_ship_id = -1;
    double cooldown_remaining = 0, windup_remaining = 0;
    uint32_t arc_limited = 1;
    int32_t target2_type = -1, target2_ship_id = -1;
    // CWeaponTemplate+0x910 additive target weight entries (stride 64):
    // +48 CShipSize*, +56 additive score (fixed point, added after x weight).
    int32_t tw_add_count = 0;
    uint64_t tw_add_ptr[8] = {0};
    double tw_add_val[8] = {0.0};
    int32_t can_target_size_count = 0;
};

struct ShipAttrShipOut {
    uint32_t ship_id = 0, design_id = 0;
    uint32_t main_target_type = 3, main_target_id = 0xFFFFFFFFU;
    uint32_t behavior_stance = 0;  // CShipBehavior::stance read by CalcBestTarget (cadence 10/50)
    int32_t target_focus = 0;      // CShip+2344: CWeaponComponentTargeting::GetTargetFocus (1=spread fire)
    std::string ship_size;
    std::string behavior_name;
    double evasion = 0, shield_hardening = 0, armor_hardening = 0;
    double base_evasion_pct = 0, class_evasion_add_pct = 0;
    int32_t controller_alignment = 2;
    std::string size_mod_remap;
    double target_weight_additive = 0.0;
    double ship_size_target_weight_modifier = 0.0;
    double ship_size_damage_scaling = 1.0;
    double collision_radius_sq = 1.0;
    double acceleration = 0.0, rotation_speed = 0.0, turn_rate_limit = 0.0;
    uint32_t combat_action = 0;
    double force_disparity_size = 0.0;
    uint64_t ship_size_ptr = 0;
    uint8_t ship_size_class = 0;
    uint64_t ship_size_flags = 0;
    std::string ship_mod_diag;
    std::string fleet_diag;
    uint8_t target_fleet_station_bit = 0;
    double ctrl_info[4] = {0, 0, 0, 0};
    int64_t mod417 = 0, mod418 = 0, mod521 = 0, mod561 = 0;
    double ship_size_range_mod_value = 1.0;
    double ship_size_range_multiplier = 1.0;
    bool found = false;
    std::vector<ShipAttrWeaponOut> weapons;
};

struct ShipAttrBatchCtx {
    uintptr_t base = 0;
    const std::vector<uint32_t>* ids = nullptr;
    std::vector<ShipAttrShipOut>* out = nullptr;
    std::vector<uint32_t>* missing = nullptr;
};

constexpr uintptr_t RVA_FN_SHIP_GET_MODIFIER_VALUE = 0x2B252E0UL;
constexpr uintptr_t RVA_FN_WEAPON_GET_TAG_VALUE = 0x22FAC20UL;
constexpr uintptr_t RVA_FN_WEAPON_CALC_ACCURACY = 0x22FC790UL;
constexpr uintptr_t RVA_FN_WEAPON_CALC_TRACKING = 0x22FC150UL;
constexpr uintptr_t RVA_FN_WEAPON_CALC_ATTACK_RANGE = 0x23037A0UL;
constexpr uintptr_t RVA_FN_SHIP_CALC_EVASION = 0x2ACBC30UL;
constexpr uintptr_t RVA_FN_SHIP_BUILD_DEFENSE_INFO = 0x2AB4410UL;
constexpr uintptr_t RVA_FN_FLEET_ALIGN = 0x292CC50UL;
constexpr uintptr_t RVA_FN_FLEET_PSIONIC_AURA = 0x292CD50UL;
constexpr uintptr_t RVA_FN_DAMAGED_SPEED_PENALTY = 0x22A35A0UL;
constexpr uintptr_t RVA_FN_MODIFIER_APPLY_MULT = 0x1D9D700UL;
constexpr uintptr_t RVA_FN_SHIP_APPLY_ATTACK_MODIFIER = 0x2AB47C0UL;
constexpr uintptr_t RVA_FN_TARGETABLE_SHIP_INFO_CREATE = 0x22A1E30UL;
constexpr uintptr_t RVA_FN_TARGETABLE_CTRL_INFO_CREATE = 0x22A1F80UL;
constexpr uintptr_t RVA_SHIP_CLASS_MODIFIERS = 0x573DD70UL;

template <typename T>
T attr_fn(uintptr_t base, uintptr_t rva) {
    return reinterpret_cast<T>(base + rva);
}

int64_t attr_fixed_mul(int64_t a, int64_t b) {
    __int128 p = (__int128)a * (__int128)b;
    if (p >= 0) return (int64_t)(p / 100000);
    return (int64_t)(-((-p) / 100000));
}

int ship_attr_callback(void* arg) {
    ShipAttrBatchCtx* ctx = (ShipAttrBatchCtx*)arg;
    if (!ctx || !ctx->ids || !ctx->out) return 0;
    const uintptr_t base = ctx->base;
    auto get_mod = attr_fn<int64_t (*)(uintptr_t, uintptr_t, int)>(
        base, RVA_FN_SHIP_GET_MODIFIER_VALUE);
    auto get_tag = attr_fn<int64_t (*)(uintptr_t, uintptr_t, int, void*, void*)>(
        base, RVA_FN_WEAPON_GET_TAG_VALUE);
    auto calc_acc = attr_fn<int64_t (*)(uintptr_t, uintptr_t, int, uintptr_t)>(
        base, RVA_FN_WEAPON_CALC_ACCURACY);
    auto calc_trk = attr_fn<int64_t (*)(uintptr_t, uintptr_t, int, uintptr_t)>(
        base, RVA_FN_WEAPON_CALC_TRACKING);
    auto calc_range = attr_fn<uintptr_t (*)(uintptr_t, uintptr_t, int64_t*, int64_t*)>(
        base, RVA_FN_WEAPON_CALC_ATTACK_RANGE);
    auto calc_evasion = attr_fn<int64_t (*)(uintptr_t, uintptr_t)>(
        base, RVA_FN_SHIP_CALC_EVASION);
    auto build_defense = attr_fn<void* (*)(void*, uintptr_t)>(
        base, RVA_FN_SHIP_BUILD_DEFENSE_INFO);
    auto fleet_align = attr_fn<int (*)(uintptr_t)>(base, RVA_FN_FLEET_ALIGN);
    auto fleet_psionic = attr_fn<int (*)(uintptr_t)>(base, RVA_FN_FLEET_PSIONIC_AURA);
    auto damage_penalty = attr_fn<int64_t (*)(uintptr_t, int)>(
        base, RVA_FN_DAMAGED_SPEED_PENALTY);
    auto apply_mult = attr_fn<void (*)(int64_t*, uintptr_t, int, int)>(
        base, RVA_FN_MODIFIER_APPLY_MULT);
    auto apply_attack_mod = attr_fn<uint64_t (*)(uintptr_t, void*, uintptr_t, uintptr_t)>(
        base, RVA_FN_SHIP_APPLY_ATTACK_MODIFIER);
    auto targetable_ship_info_create = attr_fn<void* (*)(void*, uint32_t, uintptr_t, uintptr_t)>(
        base, RVA_FN_TARGETABLE_SHIP_INFO_CREATE);
    auto targetable_ctrl_info_create = attr_fn<void* (*)(void*, uint32_t, uintptr_t)>(
        base, RVA_FN_TARGETABLE_CTRL_INFO_CREATE);

    constexpr double kPi = 3.14159265358979323846;
    for (size_t idx = 0; idx < ctx->ids->size(); idx++) {
        uint32_t sid = (*ctx->ids)[idx];
        ShipAttrShipOut& so = (*ctx->out)[idx];
        so.ship_id = sid;
        so.found = false;
        so.weapons.clear();
        uintptr_t sp = slot_obj(base, RVA_SHIP_DB, sid);
        if (!valid_ptr(sp) || (u32(sp + 0x18) & 0xFFFFFFU) != (sid & 0xFFFFFFU)) {
            if (ctx->missing) ctx->missing->push_back(sid);
            continue;
        }
        uint32_t dref = u32(sp + 0x9B0);
        uintptr_t dp = (dref != 0xFFFFFFFFU) ? slot_obj(base, RVA_SHIPDESIGN_DB, dref) : 0;
        if (!valid_ptr(dp) || (u32(dp + 0x10) & 0xFFFFFFU) != (dref & 0xFFFFFFU)) {
            if (ctx->missing) ctx->missing->push_back(sid);
            continue;
        }
        so.design_id = u32(dp + 0x10) & 0xFFFFFFU;
        uint32_t gi = u32(sp + 0x9AC);
        uint32_t gc = u32(dp + 0x2C);
        if (gi >= gc) gi = 0;
        uintptr_t stage_base = (uintptr_t)u64(dp + 0x20);
        uintptr_t size_ptr = valid_ptr(stage_base)
            ? (uintptr_t)u64(stage_base + (uintptr_t)gi * 264 + 8) : 0;
        if (!valid_ptr(size_ptr)) {
            if (ctx->missing) ctx->missing->push_back(sid);
            continue;
        }
        so.ship_size = sstr(size_ptr + 0x20);
        so.found = true;
        // CShip::GetMainTarget @0x2AAAB20: ((uint32_t*)this)[922] = type, [923] = id.
        so.main_target_type = u32(sp + 0xE68);
        so.main_target_id = u32(sp + 0xE6C);
        // CalcBestTarget @0x2088910: v38 = subobject at CShip+0x480
        // vfunc[3]() -> ptr; *(ptr+0x128) is the stance used for the 10/50
        // tick cadence and current-target multiplier.
        {
            uintptr_t sub = sp + 0x480;
            uintptr_t vt = valid_ptr(sub) ? (uintptr_t)u64(sub) : 0;
            uintptr_t p = 0;
            if (valid_ptr(vt)) {
                using GetPtrFn = uintptr_t (*)(uintptr_t);
                GetPtrFn get = *(GetPtrFn*)(vt + 24);
                if (valid_ptr((uintptr_t)get)) p = get(sub);
            }
            if (valid_ptr(p)) {
                so.behavior_stance = u32(p + 0x128);
            }
        }
        // CShip+2344: read by CWeaponComponentTargeting::GetTargetFocus @0x208AB60
        // and UpdateTarget @0x208A7D0; 1 enables spread-fire history/penalty.
        so.target_focus = (int32_t)u32(sp + 2344);
        // CShip+0x990 (qword 306) is CShipBehavior*; +8 is its behavior name.
        {
            uintptr_t bp = (uintptr_t)u64(sp + 0x990);
            if (valid_ptr(bp)) {
                so.behavior_name = pcstr(bp + 8);
            }
        }
        so.acceleration = (double)i64(sp + 0x818) / 100000.0;
        so.rotation_speed = (double)i64(sp + 0x820) / 100000.0;
        so.turn_rate_limit = (double)i64(sp + 0x570) / 100000.0;
        so.combat_action = u32(sp + 0xA58);
        uintptr_t mod = sp + 0xAD0;
        // GetTargetWeightFactor / BuildDefenseInfo obtain the CModifier via
        // (*(CShip vtable + 208))(this), not a fixed offset.
        {
            uintptr_t vt = (uintptr_t)u64(sp);
            if (valid_ptr(vt)) {
                using GetModObjFn = uintptr_t (*)(uintptr_t);
                GetModObjFn get_obj = *(GetModObjFn*)(vt + 208);
                if (valid_ptr((uintptr_t)get_obj)) {
                    uintptr_t r = get_obj(sp);
                    if (valid_ptr(r)) mod = r;
                }
            }
        }
        uintptr_t fp = 0;
        {
            int mc = (int)u32(mod + 28);
            uintptr_t mids = (uintptr_t)u64(mod + 16);
            uintptr_t mvals = (uintptr_t)u64(mod + 56);
            if (mc > 0 && mc < 400 && valid_ptr(mids) && valid_ptr(mvals)) {
                for (int mi = 0; mi < mc; ++mi) {
                    int id = (int)u32(mids + (uintptr_t)mi * 4);
                    int64_t v = i64(mvals + (uintptr_t)mi * 16);
                    if (mi) so.ship_mod_diag += ",";
                    so.ship_mod_diag += std::to_string(id) + ":" + std::to_string(v);
                }
            }
        }
        {
            uint32_t fraw = u32(sp + 0x9C0);
            if (fraw != 0xFFFFFFFFU && (fraw & 0xFFFFFFU) != 0xFFFFFFU) {
                uintptr_t cand = slot_obj(base, RVA_FLEET_DB, fraw);
                if (valid_ptr(cand) && (u32(cand + 0x30) & 0xFFFFFFU) == (fraw & 0xFFFFFFU))
                    fp = cand;
            }
        }
        int align = 2;
        if (fp) {
            int a = fleet_align(fp);
            if (a >= 0 && a <= 3) align = a;
        }
        // Evasion (native) plus its raw formula inputs for the simulator:
        // CShip+0x590 base evasion (percent points), class evasion modifier
        // lookup (CLASS_MOD_TABLE_RVA + 0x204 + 4*ship_class), and the
        // CShipSize modifier-type remap table at CShipSize+0x898.
        so.base_evasion_pct = (double)i64(sp + 0x590) / 100000.0;
        {
            uint8_t cls = u8(size_ptr + 0x7F0);
            int ev_mod_type = (int)u32(base + 0x573DD70UL + 0x204UL
                                       + (uintptr_t)cls * 4);
            int64_t class_raw = 0;
            if (ev_mod_type > 0) {
                int mc = (int)u32(mod + 28);
                uintptr_t mids = (uintptr_t)u64(mod + 16);
                uintptr_t mvals = (uintptr_t)u64(mod + 56);
                if (mc > 0 && mc < 400 && valid_ptr(mids) && valid_ptr(mvals)) {
                    for (int mi = 0; mi < mc; ++mi) {
                        if ((int)u32(mids + (uintptr_t)mi * 4) == ev_mod_type) {
                            class_raw = i64(mvals + (uintptr_t)mi * 16);
                            break;
                        }
                    }
                }
            }
            so.class_evasion_add_pct = (double)class_raw / 100000.0;
        }
        so.controller_alignment = align;
        {
            std::string rm;
            uintptr_t arr = (uintptr_t)u64(size_ptr + 0x898);
            uint32_t mask = u32(size_ptr + 0x898 + 0x0C);
            uint8_t b8 = u8(size_ptr + 0x898 + 0x10);
            if (valid_ptr(arr) && mask > 0 && mask < 65536 && b8 < 64) {
                uint32_t n = mask + 1 + b8 + 2;
                for (uint32_t i = 0; i < n; ++i) {
                    uintptr_t e = arr + (uintptr_t)i * 12;
                    uint32_t a = u32(e), b = u32(e + 4), c = u32(e + 8);
                    if ((a & 0xFFU) != 0 && b != 0) {
                        if (!rm.empty()) rm += ",";
                        rm += std::to_string(b) + ":" + std::to_string(c);
                    }
                }
            }
            so.size_mod_remap = rm;
        }
        so.evasion = (double)calc_evasion(sp, 0) / 100000.0;
        // CShip::GetTargetWeightFactor @0x2AC8B00: *(this+465*8) + 1 +
        // CShipSize::GetModifierValue(size, modifiers, 110).
        so.target_weight_additive = (double)i64(sp + 465 * 8) / 100000.0;
        so.ship_size_target_weight_modifier =
            (double)get_mod(size_ptr, mod, 110) / 100000.0;
        // CShip::BuildDefenseInfo @0x2AB4410 writes defense[2] from
        // *(ship_size + 1584) (CShipSize field 0x630).
        so.ship_size_damage_scaling = (double)i64(size_ptr + 1584) / 100000.0;
        so.collision_radius_sq = (double)i64(size_ptr + 0x648) / 100000.0;
        {
            int64_t fds = i64(size_ptr + 0x650);
            if (fds < 0) fds = i64(size_ptr + 0x630);
            so.force_disparity_size = (double)fds / 100000.0;
        }
        so.ship_size_ptr = (uint64_t)size_ptr;
        so.ship_size_class = u8(size_ptr + 0x7F0);
        so.ship_size_flags = u64(size_ptr + 0xC8);
        so.target_fleet_station_bit = (fp && (u8(fp + 0x1270) & 0xC0)) ? 1 : 0;
        if (fp) {
            so.fleet_diag = "f1288=" + std::to_string(i64(fp + 0x1288))
                + ";f1260=" + std::to_string(u32(fp + 0x1260))
                + ";f1230=" + std::to_string(i64(fp + 0x1230));
        }
        {
            int64_t ci[4] = {0, 0, 0, 0};
            targetable_ctrl_info_create(ci, 0xFF, mod);
            for (int k = 0; k < 4; ++k) so.ctrl_info[k] = (double)ci[k] / 100000.0;
            so.mod417 = get_mod(size_ptr, mod, 417);
            so.mod418 = get_mod(size_ptr, mod, 418);
            so.mod521 = get_mod(size_ptr, mod, 521);
            so.mod561 = get_mod(size_ptr, mod, 561);
        }
        so.ship_size_range_mod_value = (double)(100000 + get_mod(size_ptr, mod, 59)) / 100000.0;
        { int64_t rm = 100000; apply_mult(&rm, mod, 59, 0); so.ship_size_range_multiplier = (double)rm / 100000.0; }
        // Shield / armor hardening (native BuildDefenseInfo).
        {
            unsigned char defout[64];
            memset(defout, 0, sizeof defout);
            build_defense(defout, sp);
            int64_t sh = 0, ah = 0;
            memcpy(&sh, defout + 0x18, 8);
            memcpy(&ah, defout + 0x20, 8);
            so.shield_hardening = (double)sh / 100000.0;
            so.armor_hardening = (double)ah / 100000.0;
        }
        uint8_t size_cls = u8(size_ptr + 0x7F0);
        uint64_t size_flags = u64(size_ptr + 0xC8);
        bool fleet_friendly = false, fleet_aura = false;
        if (fp) {
            fleet_friendly = align < 2;
            fleet_aura = fleet_psionic(fp) != 0;
        }
        // Sections -> weapons.
        uintptr_t sec_arr = (uintptr_t)u64(sp + 0x9D8);
        uint32_t sec_cnt = u32(sp + 0x9E4);
        if (sec_cnt > 64) sec_cnt = 64;
        for (uint32_t si = 0; si < sec_cnt && valid_ptr(sec_arr); si++) {
            uintptr_t sec = (uintptr_t)u64(sec_arr + (uintptr_t)si * 8);
            if (!valid_ptr(sec)) continue;
            uintptr_t wp_arr = (uintptr_t)u64(sec + 0x58);
            uint32_t wcnt = u32(sec + 0x64);
            if (!valid_ptr(wp_arr) || wcnt == 0 || wcnt > 64) continue;
            for (uint32_t wj = 0; wj < wcnt; wj++) {
                uintptr_t w = (uintptr_t)u64(wp_arr + (uintptr_t)wj * 8);
                if (!valid_ptr(w)) continue;
                uintptr_t tpl = (uintptr_t)u64(w + 0x50);
                if (!valid_ptr(tpl)) continue;
                ShipAttrWeaponOut wo;
                wo.section = si;
                wo.slot = wj;
                wo.index = u32(w + 0x48);
                wo.component_key = sstr(tpl + 0x1B0);
                // CalcBestTarget @0x208AA50: template+0x10 bit 2 gates
                // GetShipMainTargetIfValid; CalcBestWeaponComponentTarget
                // @0x208AC90 reads spread_fire from template+2344.
                wo.template_flags = u32(tpl + 0x10);
                // CComponentTemplate+4832: 1 => guided missile (Shoot calls
                // CMissileManager::AddMissile), 2 => strike craft.
                wo.weapon_type = u8(tpl + 4832);
                wo.spread_fire = so.target_focus ? 1U : 0U;
                // Current weapon target: STargetableRef at weapon+24 (type), +28 (id).
                // CalcBestTarget compares against this and Shoot fires at it.
                wo.target_type = (int32_t)u32(w + 24);
                wo.target_ship_id = (int32_t)u32(w + 28);
                // CWeaponComponent::MicroUpdateTargetingParallel timers:
                // windup at weapon+0x98, cooldown at weapon+0xA0 (fixed point).
                wo.cooldown_remaining = (double)i64(w + 0xA0) / 100000.0;
                wo.windup_remaining = (double)i64(w + 0x98) / 100000.0;
                // IsWithinFiringArc @0x2303950 early-outs when weapon+0xC0 == 0.
                wo.arc_limited = u8(w + 0xC0) ? 1U : 0U;
                wo.target2_type = (int32_t)u32(w + 0x78);
                wo.target2_ship_id = (int32_t)u32(w + 0x7C);
                // Template additive target-weight entries (tpl+0x910 array,
                // tpl+0x91C count; stride 64; +48 size ptr, +56 additive).
                {
                    int32_t cnt = (int32_t)u32(tpl + 0x91C);
                    uintptr_t arr = (uintptr_t)u64(tpl + 0x910);
                    if (cnt < 0) cnt = 0;
                    wo.tw_add_count = cnt;
                    if (valid_ptr(arr)) {
                        int n = cnt < 8 ? cnt : 8;
                        for (int k = 0; k < n; ++k) {
                            uintptr_t e = arr + (uintptr_t)k * 64;
                            wo.tw_add_ptr[k] = u64(e + 48);
                            wo.tw_add_val[k] = (double)i64(e + 56) / 100000.0;
                        }
                    }
                    wo.can_target_size_count = (int32_t)u32(tpl + 4860);
                }
                // IsWithinFiringArc @0x2303950: *(w+0x58)+0x78 is the section
                // mount rotation (fixed radians) added to ship rotation.
                // CWeaponComponent+0x58 is CComponentSlot* (not CSection*):
                // +0x78 mount rotation, +0x80/+0x88 spawn offset vector.
                {
                    uintptr_t slot = (uintptr_t)u64(w + 0x58);
                    if (valid_ptr(slot)) {
                        wo.mount_rotation_deg = (double)i64(slot + 0x78) / 100000.0 * 180.0 / kPi;
                        wo.spawn_offset_x = (double)i64(slot + 0x80) / 100000.0;
                        wo.spawn_offset_y = (double)i64(slot + 0x88) / 100000.0;
                    }
                }
                wo.missile_speed_raw = (double)i64(tpl + 0x1298) / 100000.0;
                wo.missile_evasion_raw = (double)i64(tpl + 0x12A0) / 100000.0;
                wo.missile_health_raw = (double)i64(tpl + 0x12A8) / 100000.0;
                wo.missile_armor_raw = (double)i64(tpl + 0x12B0) / 100000.0;
                wo.missile_shield_raw = (double)i64(tpl + 0x12B8) / 100000.0;
                wo.missile_retarget_range_raw = (double)i64(tpl + 0x12C0) / 100000.0;
                // Attack range (native: min range, max range).
                int64_t mn = 0, mx = 0;
                calc_range(w, sp, &mn, &mx);
                wo.min_range = (double)mn / 100000.0;
                wo.range = (double)mx / 100000.0;
                int64_t arc_fix = i64(tpl + 0x11C0);
                wo.firing_arc_deg = arc_fix <= 0 ? 360.0
                    : (double)arc_fix / 100000.0 * 180.0 / kPi;
                // Accuracy / tracking (native, with fleet alignment).
                wo.accuracy = (double)calc_acc(tpl, mod, align, sp) / 100000.0;
                wo.tracking = (double)calc_trk(tpl, mod, align, sp) / 100000.0;
                // Raw template accuracy/tracking used by target scoring.
                wo.base_accuracy = (double)i64(tpl + 0x11A8) / 100000.0;
                wo.base_tracking = (double)i64(tpl + 0x11B0) / 100000.0;
                // Base template stats.
                int64_t base_min = i64(tpl + 0x11C8);
                int64_t base_delta = i64(tpl + 0x11D0);
                int64_t base_hull = i64(tpl + 0x11D8);
                int64_t base_armor = i64(tpl + 0x11E0);
                int64_t base_shield = i64(tpl + 0x11E8);
                int64_t base_armor_pen = i64(tpl + 0x11F0);
                int64_t base_shield_pen = i64(tpl + 0x11F8);
                int64_t base_size_factor = i64(tpl + 0x1200);
                int64_t cd_fix = i64(tpl + 0x1190);
                int64_t min_windup_fix = i64(tpl + 0x1180);
                int64_t delta_windup_fix = i64(tpl + 0x1188);
                // Damage multiplier (attacker info Create + ApplyModifier tag sum).
                int64_t dmg_mult = 100000 + get_mod(size_ptr, mod, 58);
                uint32_t cls_type = u32(base + RVA_SHIP_CLASS_MODIFIERS + 0x1CC + 4 * size_cls);
                if (cls_type) dmg_mult += get_mod(size_ptr, mod, (int)cls_type);
                if (size_flags & 0x4000) dmg_mult += get_mod(size_ptr, mod, 518);
                if (size_flags & 0x10000) dmg_mult += get_mod(size_ptr, mod, 522);
                dmg_mult += get_tag(tpl, mod, 0, nullptr, nullptr);
                if (dmg_mult < 0) dmg_mult = 0;
                wo.min_damage = (double)attr_fixed_mul(base_min, dmg_mult) / 100000.0;
                wo.max_damage = (double)attr_fixed_mul(base_min + base_delta, dmg_mult) / 100000.0;
                wo.hull_damage_mult = (double)attr_fixed_mul(
                    base_hull, 100000 + get_mod(size_ptr, mod, 35)) / 100000.0;
                wo.armor_damage_mult = (double)attr_fixed_mul(
                    base_armor, 100000 + get_mod(size_ptr, mod, 42)) / 100000.0;
                wo.shield_damage_mult = (double)attr_fixed_mul(
                    base_shield, 100000 + get_mod(size_ptr, mod, 52)) / 100000.0;
                wo.armor_penetration = (double)attr_fixed_mul(
                    base_armor_pen + get_mod(size_ptr, mod, 44),
                    100000 + get_mod(size_ptr, mod, 43)) / 100000.0;
                wo.shield_penetration = (double)attr_fixed_mul(
                    base_shield_pen + get_mod(size_ptr, mod, 54),
                    100000 + get_mod(size_ptr, mod, 53)) / 100000.0;
                wo.size_damage_factor = (double)(base_size_factor
                    + get_mod(size_ptr, mod, 563)) / 100000.0;
                wo.base_min_raw = base_min;
                wo.base_delta_raw = base_delta;
                wo.dmg_mult_fix = dmg_mult;
                wo.tag0_mod_fix = get_tag(tpl, mod, 0, nullptr, nullptr);
                wo.aoe_damage = (double)i64(tpl + 0x1218) / 100000.0;
                wo.aoe_range = (double)i64(tpl + 0x1228) / 100000.0;
                // Diagnostic: invoke native CShip::ApplyModifier(SAttackInfo&,
                // CTargetable const*, CComponentTemplate const*) @0x2AB47C0 on
                // a copy of the template SAttackInfo (tpl+0x11C8, 136 bytes)
                // to capture all attacker/target-settings attack modifiers.
                {
                    int32_t atid = -1;
                    if (wo.target_type == 0 && wo.target_ship_id >= 0 &&
                        (uint32_t)wo.target_ship_id != 0xFFFFFFFFU) {
                        atid = wo.target_ship_id;
                    } else if (so.main_target_type == 0 && so.main_target_id >= 0 &&
                               (uint32_t)so.main_target_id != 0xFFFFFFFFU) {
                        atid = (int32_t)so.main_target_id;
                    }
                    wo.apply_mod_target_id = atid;
                    if (atid >= 0) {
                        uintptr_t tsp = slot_obj(base, RVA_SHIP_DB, (uint32_t)atid & 0xFFFFFFU);
                        if (valid_ptr(tsp) &&
                            (u32(tsp + 0x18) & 0xFFFFFFU) == ((uint32_t)atid & 0xFFFFFFU)) {
                            alignas(8) unsigned char atk[144];
                            memset(atk, 0, sizeof atk);
                            memcpy(atk, (const void*)(tpl + 0x11C8), 136);
                            apply_attack_mod(sp, atk, tsp + 0x20, tpl);
                            wo.apply_mod_min_damage = (double)i64((uintptr_t)atk + 0) / 100000.0;
                            wo.apply_mod_max_damage = (double)i64((uintptr_t)atk + 8) / 100000.0;
                            wo.apply_mod_hull_mult = (double)i64((uintptr_t)atk + 0x10) / 100000.0;
                            wo.apply_mod_armor_mult = (double)i64((uintptr_t)atk + 0x18) / 100000.0;
                            wo.apply_mod_shield_mult = (double)i64((uintptr_t)atk + 0x20) / 100000.0;
                            wo.apply_mod_armor_pen = (double)i64((uintptr_t)atk + 0x28) / 100000.0;
                            wo.apply_mod_shield_pen = (double)i64((uintptr_t)atk + 0x30) / 100000.0;
                            wo.apply_mod_size_factor = (double)i64((uintptr_t)atk + 0x38) / 100000.0;
                            // Native targetable ship info for the attacker mod
                            // evaluated against this target's CShipSize.
                            uint32_t tdref = u32(tsp + 0x9B0);
                            uintptr_t tdp = (tdref != 0xFFFFFFFFU)
                                ? slot_obj(base, RVA_SHIPDESIGN_DB, tdref) : 0;
                            uintptr_t tsize = 0;
                            if (valid_ptr(tdp)) {
                                uint32_t tgi = u32(tsp + 0x9AC);
                                uint32_t tgc = u32(tdp + 0x2C);
                                if (tgi >= tgc) tgi = 0;
                                uintptr_t tsb = (uintptr_t)u64(tdp + 0x20);
                                if (valid_ptr(tsb)) tsize = (uintptr_t)u64(tsb + (uintptr_t)tgi * 264 + 8);
                            }
                            if (valid_ptr(tsize)) {
                                int64_t ti[4] = {0, 0, 0, 0};
                                targetable_ship_info_create(ti, 0x78, tsize, mod);
                                for (int k = 0; k < 4; ++k) wo.tgt_info[k] = (double)ti[k] / 100000.0;
                            }
                        }
                    }
                }
                // Fire-rate multiplier (MicroUpdateTargetingParallel path).
                // NOTE: tag1 is NOT added here; the engine adds the weapon
                // template's modifier-entry list (tpl+2160, stride 72, id at
                // +60) instead.  In the current arena both are +25000 for
                // most weapons, which had masked the mismatch.
                int64_t rate = 100000 + get_mod(size_ptr, mod, 64)
                    + get_mod(size_ptr, mod, 106);
                {
                    int tpl_n_rate = (int)u32(tpl + 2172);
                    uintptr_t tpl_arr_rate = (uintptr_t)u64(tpl + 2160);
                    if (tpl_n_rate > 0 && tpl_n_rate < 64 && valid_ptr(tpl_arr_rate)) {
                        for (int ti = 0; ti < tpl_n_rate; ++ti) {
                            int tid = (int)u32(tpl_arr_rate + (uintptr_t)ti * 72 + 60);
                            int64_t tv = get_mod(size_ptr, mod, tid);
                            if (tv != 0) rate += tv;
                        }
                    }
                }
                if (size_flags & 0x4000) rate += get_mod(size_ptr, mod, 517);
                if (size_flags & 0x10000) rate += get_mod(size_ptr, mod, 523);
                if (fleet_friendly) {
                    rate += get_mod(size_ptr, mod, 65);
                    rate += get_mod(size_ptr, mod, 466);
                } else {
                    rate += get_mod(size_ptr, mod, 467);
                }
                if (fleet_aura) rate += get_mod(size_ptr, mod, 560);
                int64_t rate_base = rate;
                int64_t pen = damage_penalty(sp, 64);
                rate = attr_fixed_mul(100000 + pen, rate);
                apply_mult(&rate, mod, 28, 0);
                if (rate <= 0) rate = 1;
                wo.cooldown = (double)((__int128)100000 * cd_fix / rate) / 100000.0;
                wo.min_windup = (double)((__int128)100000 * min_windup_fix / rate) / 100000.0;
                int64_t max_w = min_windup_fix + delta_windup_fix;
                wo.max_windup = (double)((__int128)100000 * max_w / rate) / 100000.0;
                wo.rate_calc = (double)rate / 100000.0;
                wo.rate_base_calc = (double)rate_base / 100000.0;
                wo.damage_penalty_calc = (double)pen / 100000.0;
                wo.cd_raw = (double)cd_fix / 100000.0;
                wo.min_windup_raw = (double)min_windup_fix / 100000.0;
                wo.delta_windup_raw = (double)delta_windup_fix / 100000.0;
                {
                    int64_t m64 = get_mod(size_ptr, mod, 64);
                    int64_t m106 = get_mod(size_ptr, mod, 106);
                    int64_t tag1 = get_tag(tpl, mod, 1, nullptr, nullptr);
                    int64_t m65 = get_mod(size_ptr, mod, 65);
                    int64_t m360 = get_mod(size_ptr, mod, 360);
                    int64_t m526 = get_mod(size_ptr, mod, 526);
                    int64_t m517 = get_mod(size_ptr, mod, 517);
                    int64_t m523 = get_mod(size_ptr, mod, 523);
                    int64_t m466 = get_mod(size_ptr, mod, 466);
                    int64_t m467 = get_mod(size_ptr, mod, 467);
                    int64_t m560 = get_mod(size_ptr, mod, 560);
                    int tpl_n = (int)u32(tpl + 2172);
                    uintptr_t tpl_arr = (uintptr_t)u64(tpl + 2160);
                    int64_t tpl_sum = 0;
                    std::string tpl_ids;
                    if (tpl_n > 0 && tpl_n < 64 && valid_ptr(tpl_arr)) {
                        for (int ti = 0; ti < tpl_n && ti < 12; ++ti) {
                            int id = (int)u32(tpl_arr + (uintptr_t)ti * 72 + 60);
                            int64_t v = get_mod(size_ptr, mod, id);
                            if (v > 0) tpl_sum += v;
                            if (ti) tpl_ids += ",";
                            tpl_ids += std::to_string(id) + ":" + std::to_string(v);
                        }
                    }
                    wo.rate_diag = "m64=" + std::to_string(m64)
                        + ";m106=" + std::to_string(m106)
                        + ";tag1=" + std::to_string(tag1)
                        + ";m65=" + std::to_string(m65)
                        + ";m360=" + std::to_string(m360)
                        + ";m526=" + std::to_string(m526)
                        + ";m517=" + std::to_string(m517)
                        + ";m523=" + std::to_string(m523)
                        + ";m466=" + std::to_string(m466)
                        + ";m467=" + std::to_string(m467)
                        + ";m560=" + std::to_string(m560)
                        + ";pen64=" + std::to_string(pen)
                        + ";tpln=" + std::to_string(tpl_n)
                        + ";tplsum=" + std::to_string(tpl_sum)
                        + ";tpl=" + tpl_ids;
                }
                so.weapons.push_back(std::move(wo));
            }
        }
    }
    return 1;
}

void append_attr_num(std::string& o, double v, int prec) {
    if (!std::isfinite(v)) v = 0.0;
    char b[64];
    snprintf(b, sizeof b, "%.*f", prec, v);
    o += b;
}

std::string controller_handle_ship_attributes(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    std::vector<uint32_t> ids;
    const J* arr = j ? j->get("ship_ids") : nullptr;
    if (arr && arr->t == J::ARR) {
        if (arr->arr.size() > 20000) return err_json("too_many_ship_ids");
        for (const J& v : arr->arr) {
            if (v.t != J::NUM) continue;
            ids.push_back((uint32_t)v.iv & 0xFFFFFFU);
        }
    }
    GameMeta m = read_gmeta();
    if (!m.in_game) return err_json("not_in_game");
    std::vector<ShipAttrShipOut> out(ids.size());
    std::vector<uint32_t> missing;
    ShipAttrBatchCtx ctx;
    ctx.base = (uintptr_t)m.base;
    ctx.ids = &ids;
    ctx.out = &out;
    ctx.missing = &missing;
    int rc = le_bridge_run_on_main(ship_attr_callback, &ctx);
    if (rc != 1) return err_json(rc < 0 ? "timeout" : "callback_failed");
    std::string o = "{\"ok\":true,\"day\":" + jnum(m.day) + ",\"ships\":[";
    bool first = true;
    for (const ShipAttrShipOut& s : out) {
        if (!s.found) continue;
        if (!first) o += ",";
        first = false;
        o += "{\"ship_id\":" + jnum(s.ship_id) +
             ",\"design_id\":" + jnum(s.design_id) +
             ",\"main_target_type\":" + jnum(s.main_target_type) +
             ",\"main_target_id\":" + jnum(s.main_target_id) +
             ",\"behavior_stance\":" + jnum(s.behavior_stance) +
             ",\"target_focus\":" + jnum(s.target_focus) +
             ",\"behavior_name\":" + jesc(s.behavior_name) +
             ",\"acceleration_raw\":"; append_attr_num(o, s.acceleration, 5);
        o += ",\"rotation_raw\":"; append_attr_num(o, s.rotation_speed, 5);
        o += ",\"raw570\":"; append_attr_num(o, s.turn_rate_limit, 5);
        o += ",\"combat_action\":" + jnum(s.combat_action) +
             ",\"ship_size\":" + jesc(s.ship_size) +
             ",\"evasion\":"; append_attr_num(o, s.evasion, 5);
        o += ",\"base_evasion_pct\":"; append_attr_num(o, s.base_evasion_pct, 5);
        o += ",\"class_evasion_add_pct\":"; append_attr_num(o, s.class_evasion_add_pct, 5);
        o += ",\"controller_alignment\":" + jnum(s.controller_alignment);
        o += ",\"size_mod_remap\":" + jesc(s.size_mod_remap);
        o += ",\"shield_hardening\":"; append_attr_num(o, s.shield_hardening, 5);
        o += ",\"armor_hardening\":"; append_attr_num(o, s.armor_hardening, 5);
        o += ",\"target_weight_additive\":"; append_attr_num(o, s.target_weight_additive, 5);
        o += ",\"ship_size_target_weight_modifier\":"; append_attr_num(o, s.ship_size_target_weight_modifier, 5);
        o += ",\"ship_size_damage_scaling\":"; append_attr_num(o, s.ship_size_damage_scaling, 5);
        o += ",\"collision_radius_sq\":"; append_attr_num(o, s.collision_radius_sq, 5);
        o += ",\"force_disparity_size\":"; append_attr_num(o, s.force_disparity_size, 5);
        o += ",\"ship_size_ptr\":" + std::to_string(s.ship_size_ptr);
        o += ",\"ship_size_class\":" + jnum(s.ship_size_class);
        o += ",\"ship_size_flags\":" + std::to_string(s.ship_size_flags);
            o += ",\"ship_mod_diag\":\"" + s.ship_mod_diag + "\"";
            o += ",\"fleet_diag\":\"" + s.fleet_diag + "\"";
        o += ",\"target_fleet_station_bit\":" + jnum(s.target_fleet_station_bit);
        for (int k = 0; k < 4; ++k) {
            o += ",\"ctrl_info" + std::to_string(k) + "\":"; append_attr_num(o, s.ctrl_info[k], 5);
        }
        o += ",\"mod417\":"; append_attr_num(o, (double)s.mod417 / 100000.0, 5);
        o += ",\"mod418\":"; append_attr_num(o, (double)s.mod418 / 100000.0, 5);
        o += ",\"mod521\":"; append_attr_num(o, (double)s.mod521 / 100000.0, 5);
        o += ",\"mod561\":"; append_attr_num(o, (double)s.mod561 / 100000.0, 5);
        o += ",\"ship_size_range_mod_value\":"; append_attr_num(o, s.ship_size_range_mod_value, 5);
        o += ",\"ship_size_range_multiplier\":"; append_attr_num(o, s.ship_size_range_multiplier, 5);
        o += ",\"weapons\":[";
        bool wf = true;
        for (const ShipAttrWeaponOut& w : s.weapons) {
            if (!wf) o += ",";
            wf = false;
            o += "{\"section\":" + jnum(w.section) + ",\"slot\":" + jnum(w.slot) +
                 ",\"index\":" + jnum(w.index) +
                 ",\"component_key\":" + jesc(w.component_key) +
                 ",\"template_flags\":" + jnum(w.template_flags) +
                 ",\"weapon_type\":" + jnum(w.weapon_type) +
                 ",\"apply_mod_target_id\":" + jnum(w.apply_mod_target_id);
            o += ",\"apply_mod_min_damage\":"; append_attr_num(o, w.apply_mod_min_damage, 3);
            o += ",\"apply_mod_max_damage\":"; append_attr_num(o, w.apply_mod_max_damage, 3);
            o += ",\"apply_mod_hull_mult\":"; append_attr_num(o, w.apply_mod_hull_mult, 5);
            o += ",\"apply_mod_armor_mult\":"; append_attr_num(o, w.apply_mod_armor_mult, 5);
            o += ",\"apply_mod_shield_mult\":"; append_attr_num(o, w.apply_mod_shield_mult, 5);
            o += ",\"apply_mod_armor_pen\":"; append_attr_num(o, w.apply_mod_armor_pen, 5);
            o += ",\"apply_mod_shield_pen\":"; append_attr_num(o, w.apply_mod_shield_pen, 5);
            o += ",\"apply_mod_size_factor\":"; append_attr_num(o, w.apply_mod_size_factor, 5);
            o += ",\"base_min_raw\":" + std::to_string(w.base_min_raw) +
                 ",\"base_delta_raw\":" + std::to_string(w.base_delta_raw) +
                 ",\"dmg_mult_fix\":" + std::to_string(w.dmg_mult_fix) +
                 ",\"tag0_mod_fix\":" + std::to_string(w.tag0_mod_fix);
            for (int k = 0; k < 4; ++k) {
                o += ",\"tgt_info" + std::to_string(k) + "\":"; append_attr_num(o, w.tgt_info[k], 5);
            }
            o += ",\"spread_fire\":" + jnum(w.spread_fire) +
                 ",\"target_type\":" + jnum(w.target_type) +
                 ",\"target_ship_id\":" + jnum(w.target_ship_id) +
                 ",\"cooldown_remaining\":"; append_attr_num(o, w.cooldown_remaining, 3);
            o += ",\"windup_remaining\":"; append_attr_num(o, w.windup_remaining, 3);
            o += ",\"arc_limited\":" + jnum(w.arc_limited);
            o += ",\"tw_add_count\":" + jnum(w.tw_add_count);
            for (int k = 0; k < 8; ++k) {
                o += ",\"tw_add_ptr" + std::to_string(k) + "\":" + std::to_string(w.tw_add_ptr[k]);
                o += ",\"tw_add_val" + std::to_string(k) + "\":"; append_attr_num(o, w.tw_add_val[k], 5);
            }
            o += ",\"can_target_size_count\":" + jnum(w.can_target_size_count);
            o += ",\"target2_type\":" + jnum(w.target2_type) +
                 ",\"target2_ship_id\":" + jnum(w.target2_ship_id) +
                 ",\"range\":"; append_attr_num(o, w.range, 3);
            o += ",\"min_range\":"; append_attr_num(o, w.min_range, 3);
            o += ",\"firing_arc_deg\":"; append_attr_num(o, w.firing_arc_deg, 3);
            o += ",\"mount_rotation_deg\":"; append_attr_num(o, w.mount_rotation_deg, 3);
            o += ",\"min_damage\":"; append_attr_num(o, w.min_damage, 3);
            o += ",\"max_damage\":"; append_attr_num(o, w.max_damage, 3);
            o += ",\"cooldown\":"; append_attr_num(o, w.cooldown, 3);
            o += ",\"rate_calc\":"; append_attr_num(o, w.rate_calc, 5);
            o += ",\"rate_base_calc\":"; append_attr_num(o, w.rate_base_calc, 5);
            o += ",\"missile_speed_raw\":"; append_attr_num(o, w.missile_speed_raw, 5);
            o += ",\"missile_evasion_raw\":"; append_attr_num(o, w.missile_evasion_raw, 5);
            o += ",\"missile_health_raw\":"; append_attr_num(o, w.missile_health_raw, 5);
            o += ",\"missile_armor_raw\":"; append_attr_num(o, w.missile_armor_raw, 5);
            o += ",\"missile_shield_raw\":"; append_attr_num(o, w.missile_shield_raw, 5);
            o += ",\"missile_retarget_range_raw\":"; append_attr_num(o, w.missile_retarget_range_raw, 5);
            o += ",\"spawn_offset_x\":"; append_attr_num(o, w.spawn_offset_x, 5);
            o += ",\"spawn_offset_y\":"; append_attr_num(o, w.spawn_offset_y, 5);
            o += ",\"damage_penalty_calc\":"; append_attr_num(o, w.damage_penalty_calc, 5);
            o += ",\"min_windup_raw\":"; append_attr_num(o, w.min_windup_raw, 5);
            o += ",\"delta_windup_raw\":"; append_attr_num(o, w.delta_windup_raw, 5);
            o += ",\"cd_raw\":"; append_attr_num(o, w.cd_raw, 5);
            o += ",\"rate_diag\":\"" + w.rate_diag + "\"";
            o += ",\"min_windup\":"; append_attr_num(o, w.min_windup, 3);
            o += ",\"max_windup\":"; append_attr_num(o, w.max_windup, 3);
            o += ",\"accuracy\":"; append_attr_num(o, w.accuracy, 5);
            o += ",\"tracking\":"; append_attr_num(o, w.tracking, 5);
            o += ",\"base_accuracy\":"; append_attr_num(o, w.base_accuracy, 5);
            o += ",\"base_tracking\":"; append_attr_num(o, w.base_tracking, 5);
            o += ",\"hull_damage_mult\":"; append_attr_num(o, w.hull_damage_mult, 4);
            o += ",\"armor_damage_mult\":"; append_attr_num(o, w.armor_damage_mult, 4);
            o += ",\"shield_damage_mult\":"; append_attr_num(o, w.shield_damage_mult, 4);
            o += ",\"armor_penetration\":"; append_attr_num(o, w.armor_penetration, 4);
            o += ",\"shield_penetration\":"; append_attr_num(o, w.shield_penetration, 4);
            o += ",\"size_damage_factor\":"; append_attr_num(o, w.size_damage_factor, 4);
            o += ",\"aoe_damage\":"; append_attr_num(o, w.aoe_damage, 3);
            o += ",\"aoe_range\":"; append_attr_num(o, w.aoe_range, 3);
            o += "}";
        }
        o += "]}";
    }
    o += "],\"missing\":[";
    for (size_t i = 0; i < missing.size(); i++) {
        if (i) o += ",";
        o += jnum(missing[i]);
    }
    o += "]}";
    return o;
}

std::string controller_handle_mask(const std::string& req_json) {
    J root;
    std::string perr;
    if (!parse_json(req_json, root, perr) || root.t != J::OBJ) return err_json("bad_json");
    const J* j = &root;
    GameMeta m = read_gmeta();
    if (!m.in_game) return err_json("not_in_game");
    int64_t cid = j_int(j, "country_id", -1);
    if (cid < 0 || cid > 0xFFFFFF) return err_json("bad_country_id");
    uint32_t raw = 0;
    uintptr_t cptr = find_country((uintptr_t)m.base, (uint32_t)cid, &raw);
    if (!valid_ptr(cptr)) return err_json("country_not_found");
    std::vector<AreaObs> areas = read_research_obs(cptr);
    AiState st = read_ai_state(m.base, (uint32_t)cid);
    return "{\"ok\":true,\"country_id\":" + jnum(cid) +
           ",\"day\":" + jnum(m.day) + ",\"tick_counter\":" + jnum(m.tick) +
           ",\"domain\":\"research\",\"controller_mode\":" +
           jesc(mode_for_country((uint32_t)cid, st.human_flag)) +
           ",\"mask\":" + mask_json(areas) + "}";
}


std::string controller_handle_action_catalog(const std::string&) {
    return "{\"ok\":true,\"schema_version\":1,\"actions\":" + action_catalog_json() + "}";
}

std::string controller_handle_candidates(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    GameMeta m = read_gmeta();
    if (!m.in_game) return err_json("not_in_game");
    int64_t cid = j && j->get("country_id") ? j_int(j, "country_id", -1) : -1;
    if (cid < 0 || cid > 0xFFFFFF) return err_json("bad_country_id");
    uint32_t raw = 0;
    uintptr_t cptr = find_country((uintptr_t)m.base, (uint32_t)cid, &raw);
    if (!valid_ptr(cptr)) return err_json("country_not_found");
    std::vector<AreaObs> areas = read_research_obs(cptr);
    ObsBundle ob = collect_obs_bundle((uintptr_t)m.base, (uint32_t)cid, cptr);
    std::string o = "{\"ok\":true,\"country_id\":" + jnum(cid) +
                    ",\"day\":" + jnum(m.day) +
                    ",\"candidates\":" + obs_candidates_json((uintptr_t)m.base, (uint32_t)cid,
                                                             cptr, ob, areas) + "}";
    return o;
}

std::string controller_handle_trajectory(const std::string& req_json) {
    J root;
    std::string perr;
    const J* j = nullptr;
    if (!req_json.empty()) {
        if (!parse_json(req_json, root, perr)) return err_json("bad_json");
        j = &root;
    }
    if (j && j->get("enable")) {
        const J* ev = j->get("enable");
        if (ev->t == J::BOOL) g_traj_enabled = ev->b;
    }
    if (j && j->get("file") && j->get("file")->t == J::STR) g_traj_file = j->get("file")->s;
    bool clear = j_bool(j, "clear", false);
    std::string filter = j_str(j, "type", "");
    int64_t limit = j && j->get("limit") ? j_int(j, "limit", 0) : 0;
    std::vector<std::string> out;
    std::string counts, cov;
    uint64_t total = 0, suppressed = 0;
    {
        std::lock_guard<std::mutex> lk(g_traj_mu);
        for (const std::string& ev : g_traj_events) {
            if (!filter.empty() &&
                ev.find("\"type\":\"" + filter + "\"") == std::string::npos) continue;
            out.push_back(ev);
        }
        total = g_native_cmd_total;
        suppressed = g_native_cmd_suppressed;
        counts = "{";
        bool f = true;
        for (const auto& kv : g_native_cmd_counts) {
            if (!f) counts += ",";
            f = false;
            counts += jesc(kv.first) + ":" + jnum((int64_t)kv.second);
        }
        counts += "}";
        cov = "{";
        f = true;
        for (const auto& kv : g_action_cmd_map) {
            if (!f) cov += ",";
            f = false;
            cov += jesc(kv.first) + ":" + jnum((int64_t)kv.second);
        }
        cov += "}";
        if (clear) {
            g_traj_events.clear();
            g_traj_seq = 0;
            g_native_cmd_counts.clear();
            g_action_cmd_map.clear();
            g_native_cmd_total = 0;
            g_native_cmd_suppressed = 0;
        }
    }
    size_t start = 0;
    if (limit > 0 && (size_t)limit < out.size()) start = out.size() - (size_t)limit;
    std::string o = "{\"ok\":true,\"episode_id\":" + jesc(g_episode_id) +
                    ",\"enabled\":" + jbool(g_traj_enabled) +
                    ",\"events\":[";
    for (size_t i = start; i < out.size(); i++) {
        if (i > start) o += ",";
        o += out[i];
    }
    o += "],\"native_cmd_total\":" + jnum((int64_t)total) +
         ",\"native_cmd_suppressed\":" + jnum((int64_t)suppressed) +
         ",\"native_cmd_counts\":" + counts +
         ",\"action_coverage\":" + cov + "}";
    return o;
}

std::string controller_handle_env_reset(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    bool clear_controllers = j_bool(j, "clear_controllers", false);
    bool clear_trace = j_bool(j, "clear_trace", true);
    bool clear_trajectory = j_bool(j, "clear_trajectory", true);
    clear_war_terminal_cache();
    if (j && j->get("episode_id")) {
        const J* ev = j->get("episode_id");
        if (ev->t == J::STR) g_episode_id = ev->s;
        else if (ev->t == J::NUM) g_episode_id = std::to_string(ev->iv);
    } else {
        static uint64_t ep_rec = 0;
        char b[64];
        snprintf(b, sizeof b, "ep-%llu", (unsigned long long)++ep_rec);
        g_episode_id = b;
    }
    {
        std::unique_lock<std::mutex> pl(g_policy_mu);
        g_pending_active = false;
        g_pending_id = 0;
        g_pending_request.clear();
        g_response_ready = false;
        g_response_json.clear();
    }
    {
        std::lock_guard<std::mutex> lk(g_mu);
        g_receipts.clear();
        g_orig_cmd_ref.clear();
        g_token_ref.clear();
        g_gate_state.clear();
        g_last_gate_json = "{}";
        g_last_gate_events = "[]";
        if (clear_controllers) g_cfg.clear();
        g_gate_has_opened = false;
        g_last_gate_open_day = 0;
        g_gate_opportunities = 0;
        g_gate_opens = 0;
        g_gate_skips = 0;
        g_last_opportunity_id = 0;
        g_count_requests = g_count_responses = g_count_timeouts = 0;
    }
    if (clear_trace) {
        std::lock_guard<std::mutex> tl(g_trace_mu);
        g_trace_events.clear();
        g_trace_seq = 0;
    }
    if (clear_trajectory) {
        std::lock_guard<std::mutex> tl(g_traj_mu);
        g_traj_events.clear();
        g_traj_seq = 0;
        g_native_cmd_counts.clear();
        g_action_cmd_map.clear();
        g_native_cmd_total = 0;
        g_native_cmd_suppressed = 0;
    }
    GameMeta m = read_gmeta();
    return "{\"ok\":true,\"episode_id\":" + jesc(g_episode_id) +
           ",\"day\":" + jnum(m.day) + ",\"in_game\":" + jbool(m.in_game) +
           ",\"cleared_controllers\":" + jbool(clear_controllers) + "}";
}

std::string controller_handle_advance(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    GameMeta m = read_gmeta();
    if (!m.in_game) return err_json("not_in_game");
    int64_t days = j_int(j, "days", 0);
    int64_t until_day = j_int(j, "until_day", -1);
    int64_t timeout_ms = j_int(j, "timeout_ms", 15000);
    uint32_t speed = (uint32_t)std::max<int64_t>(1, std::min<int64_t>(5, j_int(j, "speed", 5)));
    bool stop_on_popup = j_bool(j, "stop_on_popup", true);
    bool pause_after = j_bool(j, "pause_after", true);
    if (until_day <= 0) until_day = (int64_t)m.day + std::max<int64_t>(1, days);
    uintptr_t idler = le_bridge_idler();
    if (!valid_ptr(idler)) return err_json("no_idler");
    uint8_t zero = 0;
    uint32_t sp = speed;
    le_bridge_mem_write(idler + 0x590, &sp, 4);
    le_bridge_mem_write(idler + 0x594, &zero, 1);
    auto t0 = std::chrono::steady_clock::now();
    auto deadline = t0 + std::chrono::milliseconds(std::max<int64_t>(0, timeout_ms));
    int start_day = (int)m.day;
    bool timed_out = false, auto_paused = false, popup = false, terminated = false,
         in_game = true;
    for (;;) {
        m = read_gmeta();
        if (!m.in_game) { terminated = true; in_game = false; break; }
        if ((int64_t)m.day >= until_day) break;
        if (m.paused) {
            if (stop_on_popup) {
                auto_paused = true;
                popup = m.popup != 0;
                break;
            }
            le_bridge_mem_write(idler + 0x594, &zero, 1);
        }
        if (std::chrono::steady_clock::now() >= deadline) { timed_out = true; break; }
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    int64_t settle_ms = 0;
    uint32_t settled_rng = 0;
    if (pause_after) {
        uint8_t one = 1;
        le_bridge_mem_write(idler + 0x594, &one, 1);
        // The pause flag is consumed by the game main loop, and the tick/frame already in
        // flight still finishes afterwards (it draws RNG and mutates gameplay state).  Return
        // only after raw_date and CSystem::_nRandomCount have been stable for 4 polls (80 ms),
        // otherwise repeated load+advance runs observe different mid-tick states/hashes.
        if (in_game) {
            const uint64_t sbase = (uint64_t)le_bridge_base();
            auto settle_begin = std::chrono::steady_clock::now();
            auto sample = [&]() {
                GameMeta gm = read_gmeta();
                uint32_t rng = sbase ? u32((uintptr_t)sbase + 0x5923F94) : 0;
                return std::make_pair(gm.raw_date, rng);
            };
            auto last = sample();
            int stable = 0;
            while (std::chrono::duration_cast<std::chrono::milliseconds>(
                       std::chrono::steady_clock::now() - settle_begin).count() < 2000) {
                std::this_thread::sleep_for(std::chrono::milliseconds(20));
                auto cur = sample();
                if (cur.first == last.first && cur.second == last.second) {
                    if (++stable >= 4) break;
                } else {
                    stable = 0;
                }
                last = cur;
            }
            settle_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::steady_clock::now() - settle_begin).count();
            settled_rng = last.second;
            m = read_gmeta();
        }
    }
    uint32_t one_speed = speed;
    le_bridge_mem_write(idler + 0x590, &one_speed, 4);
    auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - t0).count();
    return "{\"ok\":true,\"in_game\":" + jbool(in_game) +
           ",\"start_day\":" + jnum(start_day) +
           ",\"day\":" + jnum(m.day) +
           ",\"target_day\":" + jnum(until_day) +
           ",\"days_advanced\":" + jnum((int64_t)m.day - start_day) +
           ",\"timed_out\":" + jbool(timed_out) +
           ",\"auto_paused\":" + jbool(auto_paused) +
           ",\"popup\":" + jbool(popup || m.popup != 0) +
           ",\"terminated\":" + jbool(terminated) +
           ",\"paused\":" + jbool(pause_after) +
           ",\"settled_ms\":" + jnum(settle_ms) +
           ",\"rng_count\":" + jnum(settled_rng) +
           ",\"speed\":" + jnum(speed) +
           ",\"elapsed_ms\":" + jnum((int64_t)elapsed) + "}";
}

std::string controller_handle_checkpoint(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    std::string id = j_str(j, "id", "");
    if (id.empty()) {
        char b[64];
        snprintf(b, sizeof b, "cp-%llu", (unsigned long long)(g_checkpoints.size() + 1));
        id = b;
    }
    EnvCheckpoint cp;
    {
        std::lock_guard<std::mutex> lk(g_mu);
        cp.episode_id = g_episode_id;
        cp.cfg = g_cfg;
        cp.gate = g_gate_cfg;
        g_checkpoints[id] = cp;
    }
    GameMeta m = read_gmeta();
    std::string cfg = "[";
    bool f = true;
    for (const auto& kv : cp.cfg) {
        if (!f) cfg += ",";
        f = false;
        cfg += "{\"country_id\":" + jnum(kv.first) + ",\"mode\":" + jesc(kv.second.mode) +
               ",\"domains\":" + domains_json(kv.second.domains) + "}";
    }
    cfg += "]";
    return "{\"ok\":true,\"id\":" + jesc(id) + ",\"day\":" + jnum(m.day) +
           ",\"episode_id\":" + jesc(cp.episode_id) +
           ",\"controllers\":" + cfg +
           ",\"gate_conf\":" + gate_cfg_json() +
           ",\"game_world_snapshot\":false}";
}

std::string controller_handle_restore(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    std::string id = j_str(j, "id", "");
    auto it = g_checkpoints.find(id);
    if (it == g_checkpoints.end()) return err_json("checkpoint_not_found");
    EnvCheckpoint cp = it->second;
    {
        std::unique_lock<std::mutex> pl(g_policy_mu);
        g_pending_active = false;
        g_pending_id = 0;
        g_pending_request.clear();
        g_response_ready = false;
        g_response_json.clear();
    }
    {
        std::lock_guard<std::mutex> lk(g_mu);
        g_episode_id = cp.episode_id;
        g_cfg = cp.cfg;
        g_gate_cfg = cp.gate;
        g_receipts.clear();
        g_orig_cmd_ref.clear();
        g_token_ref.clear();
        g_gate_state.clear();
        g_last_gate_json = "{}";
        g_last_gate_events = "[]";
        g_gate_has_opened = false;
        g_last_gate_open_day = 0;
    }
    GameMeta m = read_gmeta();
    return "{\"ok\":true,\"id\":" + jesc(id) + ",\"day\":" + jnum(m.day) +
           ",\"episode_id\":" + jesc(cp.episode_id) +
           ",\"controllers_restored\":" + jnum((int64_t)cp.cfg.size()) +
           ",\"game_world_restored\":false}";
}

std::string controller_handle_poll_events(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    GameMeta m = read_gmeta();
    if (!m.in_game) return err_json("not_in_game");
    std::vector<uint32_t> cids;
    if (!parse_country_list(j, cids)) {
        std::lock_guard<std::mutex> lk(g_mu);
        for (const auto& kv : g_cfg) cids.push_back(kv.first);
    }
    std::sort(cids.begin(), cids.end());
    std::string o = "{\"ok\":true,\"day\":" + jnum(m.day) +
                    ",\"episode_id\":" + jesc(g_episode_id) +
                    ",\"popup\":" + jbool(m.popup != 0) +
                    ",\"gate\":" + (g_last_gate_json.empty() ? "{}" : g_last_gate_json) +
                    ",\"countries\":[";
    bool f = true;
    for (uint32_t cid : cids) {
        uint32_t raw = 0;
        uintptr_t cptr = find_country((uintptr_t)m.base, cid, &raw);
        if (!valid_ptr(cptr)) continue;
        GateSignals gs = scan_gate_signals((uintptr_t)m.base, cid, cptr, m);
        if (!f) o += ",";
        f = false;
        o += "{\"country_id\":" + jnum(cid) +
             ",\"popup\":" + jbool(gs.popup) +
             ",\"open_events\":" + jnum(gs.open_events) +
             ",\"research_active\":[" +
             (gs.research_active[0] ? "true" : "false") + "," +
             (gs.research_active[1] ? "true" : "false") + "," +
             (gs.research_active[2] ? "true" : "false") + "]," +
             "\"queue_signature\":" + jesc(gs.queue_signature) +
             ",\"planets\":" + jnum(gs.planet_count) +
             ",\"fleets\":" + jnum(gs.fleet_count) + "}";
    }
    o += "]}";
    return o;
}

// ---- in-process save / load ------------------------------------------------
// The engine exposes both operations to its own UI as plain member functions of the in-game
// idler; calling them on the main thread is enough to save or load without restarting:
//   CInGameIdler::SaveGame(CString const& name, bool cloud_save, bool)   @ 0x1c9a230
//       -> forwards to CSaveGameTaskManager::Start (asynchronous write of
//          "save games/<empire folder>/<name>.sav").
//   CInGameIdler::LoadSaveWhenPossible(SLoadSaveData const&)             @ 0x1c8bc80
//       -> stores the request in the idler (SLoadSaveData = engine CString path + bool at
//          +0x30); CInGameIdler::UpdateInternal() consumes it and performs the load.
//          The path is game-relative, e.g. "save games/<folder>/<name>.sav".
// Both functions are synchronous only in the sense that they start the work; the actual
// save/load runs through the engine's task scheduler afterwards.
constexpr uint32_t RVA_SAVE_GAME = 0x1c9a230;
constexpr uint32_t RVA_LOAD_SAVE_WHEN_POSSIBLE = 0x1c8bc80;

// Builds an engine CString at `dst` (an already allocated, zeroed buffer) holding `text`.
bool engine_make_cstring(uintptr_t dst, const std::string& text) {
    size_t n = text.size() + 1;
    uintptr_t buf = le_bridge_alloc(n);
    if (!buf) return false;
    if (!le_bridge_mem_write(buf, text.c_str(), n)) return false;
    uintptr_t r = 0;
    if (le_bridge_invoke(FN_CSTRING_CTOR_CHAR, dst, buf, 0, 0, &r) != 1) return false;
    return true;
}

std::string controller_handle_savegame(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    std::string name = j_str(j, "name", "");
    if (name.empty()) return err_json("name_required");
    uintptr_t idler = le_bridge_idler();
    if (!valid_ptr(idler)) return err_json("no_idler");
    uintptr_t data = le_bridge_alloc(0x40);
    if (!data) return err_json("alloc_failed");
    uint8_t zero[0x40];
    memset(zero, 0, sizeof zero);
    le_bridge_mem_write(data, zero, sizeof zero);
    if (!engine_make_cstring(data, name)) return err_json("cstring_failed");
    uintptr_t ret = 0;
    // (cloud_save=0, second flag=0): same as a plain manual save from the save-game view
    // with cloud saving off.
    if (le_bridge_invoke(RVA_SAVE_GAME, idler, data, 0, 0, &ret) != 1)
        return err_json("invoke_failed");
    return "{\"ok\":true,\"name\":" + jesc(name) + ",\"started\":true}";
}

std::string controller_handle_loadsave(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    std::string path = j_str(j, "path", "");
    if (path.empty()) return err_json("path_required");
    int64_t wait_ms = j_int(j, "wait_ms", 0);
    uintptr_t idler = le_bridge_idler();
    if (!valid_ptr(idler)) return err_json("no_idler");
    GameMeta before = read_gmeta();
    clear_war_terminal_cache();
    uintptr_t data = le_bridge_alloc(0x40);
    if (!data) return err_json("alloc_failed");
    uint8_t zero[0x40];
    memset(zero, 0, sizeof zero);
    le_bridge_mem_write(data, zero, sizeof zero);
    if (!engine_make_cstring(data, path)) return err_json("cstring_failed");
    // SLoadSaveData's trailing bool (multiplayer/session flag): 0 for a single-player load.
    le_bridge_mem_write(data + 0x30, zero, 1);
    // The load draws the loading screen; a blocked .dds there gives the engine a NULL file and
    // VFSGetFileSize(NULL) crashes.  The list stays cleared (the caller may re-apply it after
    // the load with the bridge's "blockexts " command).
    le_bridge_blockexts_clear();
    idler = le_bridge_idler();   // re-read: a previous load may have replaced the idler
    if (!valid_ptr(idler)) return err_json("no_idler");
    uintptr_t ret = 0;
    if (le_bridge_invoke(RVA_LOAD_SAVE_WHEN_POSSIBLE, idler, data, 0, 0, &ret) != 1)
        return err_json("invoke_failed");
    bool loaded = false;
    int64_t day = before.day;
    if (wait_ms > 0) {
        // Real completion signal: g_pLoadScreenProgressContext (0x573adf8).  It is NULL at rest;
        // the loader pushes states onto it ("Loading Save Game" / "Loading Map Graphics" /
        // starting the game) and drops it back to NULL when every stage is done.  The pending
        // path string (idler+0xeb0) is cleared earlier -- when CInGameIdler::LoadSave returns,
        // ~0.5 s before the progress context goes away -- and a load request sent in that gap
        // aborts the engine, so the NULL context is the one to wait for.
        auto t0 = std::chrono::steady_clock::now();
        bool saw_loading = false;
        while (true) {
            uintptr_t pctx = (uintptr_t)u64(le_bridge_base() + 0x573adf8UL);
            if (pctx) saw_loading = true;
            if (saw_loading && !pctx) {
                loaded = true;
                GameMeta m = read_gmeta();
                day = m.day;
                break;
            }
            if (std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::steady_clock::now() - t0).count() >= wait_ms)
                break;
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
    }
    return "{\"ok\":true,\"path\":" + jesc(path) + ",\"started\":true,\"loaded\":" +
           jbool(loaded) + ",\"day\":" + jnum(day) + "}";
}

// ---- interactive launcher controls -----------------------------------------
// Addresses used by the REPL-facing operations (all verified against Linux 4.5.2):
//   CConsole::_pInstance         @ base+0x6177EE0
//   CConsole::RunCommandNow      @ rva 0x41F3780
//   front-end idler pointer      @ base+0x5732DD8
//   g_QuickStart                 @ base+0x546B84D
//   g_QuickStartSave (CString)   @ base+0x546B868
constexpr uint32_t RVA_CONSOLE_INSTANCE = 0x6177ee0;
constexpr uint32_t RVA_CONSOLE_RUN_COMMAND = 0x41f3780;
constexpr uint32_t RVA_FRONTEND_IDLER = 0x5732dd8;
constexpr uint32_t RVA_REPL_CSTRING_ASSIGN = 0x1992770;
constexpr uint32_t RVA_QUICKSTART = 0x546b84d;
constexpr uint32_t RVA_QUICKSTART_SAVE = 0x546b868;

bool engine_assign_cstring(uintptr_t dst, const std::string& text) {
    size_t n = text.size() + 1;
    uintptr_t buf = le_bridge_alloc(n);
    if (!buf) return false;
    if (!le_bridge_mem_write(buf, text.c_str(), n)) return false;
    uintptr_t r = 0;
    return le_bridge_invoke(RVA_REPL_CSTRING_ASSIGN, dst, buf, 0, 0, &r) == 1;
}

bool engine_at_frontend(uintptr_t base) {
    uintptr_t fe = (uintptr_t)u64(base + RVA_FRONTEND_IDLER);
    return valid_ptr(fe) && !valid_ptr(le_bridge_idler());
}

std::string controller_handle_console(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    std::string line = j_str(j, "line", "");
    if (line.empty()) return err_json("line_required");
    uintptr_t base = le_bridge_base();
    uintptr_t console = (uintptr_t)u64(base + RVA_CONSOLE_INSTANCE);
    if (!valid_ptr(console)) return err_json("no_console");
    uintptr_t scratch = le_bridge_alloc(0x40);
    if (!scratch) return err_json("alloc_failed");
    uint8_t zero[0x40];
    memset(zero, 0, sizeof zero);
    le_bridge_mem_write(scratch, zero, sizeof zero);
    if (!engine_make_cstring(scratch, line)) return err_json("cstring_failed");
    uintptr_t ret = 0;
    if (le_bridge_invoke(RVA_CONSOLE_RUN_COMMAND, console, scratch, 0, 0, &ret) != 1)
        return err_json("invoke_failed");
    return "{\"ok\":true,\"line\":" + jesc(line) + "}";
}

std::string controller_handle_set_paused(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    const J* pv = j ? j->get("paused") : nullptr;
    const J* sv = j ? j->get("speed") : nullptr;
    bool have_paused = pv && (pv->t == J::BOOL || pv->t == J::NUM);
    bool have_speed = sv && (sv->t == J::NUM || sv->t == J::BOOL);
    if (!have_paused && !have_speed) return err_json("paused_or_speed_required");
    uintptr_t idler = le_bridge_idler();
    if (!valid_ptr(idler)) return err_json("not_in_game");
    if (have_speed) {
        int64_t want = sv->t == J::NUM ? (sv->is_int ? sv->iv : (int64_t)sv->num) : 0;
        if (want < 1 || want > 5) return err_json("speed_range_1_5");
        uint32_t sp = (uint32_t)want;
        if (!le_bridge_mem_write(idler + 0x590, &sp, 4)) return err_json("write_failed");
    }
    if (have_paused) {
        bool paused = pv->t == J::BOOL ? pv->b : (pv->iv != 0 || pv->num != 0.0);
        uint8_t b = paused ? 1 : 0;
        if (!le_bridge_mem_write(idler + 0x594, &b, 1)) return err_json("write_failed");
    }
    GameMeta m = read_gmeta();
    return "{\"ok\":true,\"paused\":" + jbool(u8(idler + 0x594) != 0) +
           ",\"speed\":" + jnum(u32(idler + 0x590)) + ",\"day\":" + jnum(m.day) + "}";
}

std::string controller_handle_main_menu(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    int64_t wait_ms = j_int(j, "wait_ms", 120000);
    uintptr_t base = le_bridge_base();
    if (!valid_ptr(base)) return err_json("no_base");
    if (engine_at_frontend(base))
        return "{\"ok\":true,\"already\":true,\"screen\":\"frontend\"}";
    uintptr_t idler = le_bridge_idler();
    if (!valid_ptr(idler)) return err_json("not_in_game");
    uint8_t one = 1;
    if (!le_bridge_mem_write(idler + 0xA61, &one, 1)) return err_json("write_failed");
    auto t0 = std::chrono::steady_clock::now();
    bool reached = false;
    for (;;) {
        if (engine_at_frontend(base)) { reached = true; break; }
        int64_t elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                              std::chrono::steady_clock::now() - t0).count();
        if (elapsed >= wait_ms) break;
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    int64_t waited = std::chrono::duration_cast<std::chrono::milliseconds>(
                         std::chrono::steady_clock::now() - t0).count();
    return "{\"ok\":true,\"reached\":" + jbool(reached) + ",\"screen\":" +
           jesc(reached ? "frontend" : "leaving") + ",\"waited_ms\":" + jnum(waited) + "}";
}

std::string controller_handle_new_game(const std::string& req_json) {
    J root;
    std::string perr;
    if (!req_json.empty() && !parse_json(req_json, root, perr)) return err_json("bad_json");
    const J* j = req_json.empty() ? nullptr : &root;
    int64_t wait_ms = j_int(j, "wait_ms", 180000);
    uintptr_t base = le_bridge_base();
    if (!valid_ptr(base)) return err_json("no_base");
    if (!engine_at_frontend(base)) return err_json("not_at_frontend");
    uintptr_t design = 0;
    const J* dj = j ? j->get("design") : nullptr;
    if (dj && dj->t == J::NUM) design = (uintptr_t)dj->iv;
    else if (dj && dj->t == J::STR)
        design = (uintptr_t)strtoull(dj->s.c_str(), nullptr, 0);
    le_bridge_set_pending_design(design);
    if (!engine_assign_cstring(base + RVA_QUICKSTART_SAVE, ""))
        return err_json("cstring_failed");
    uint8_t one = 1;
    if (!le_bridge_mem_write(base + RVA_QUICKSTART, &one, 1))
        return err_json("write_failed");
    auto t0 = std::chrono::steady_clock::now();
    bool entered = false;
    uint32_t day = 0;
    for (;;) {
        if (valid_ptr(le_bridge_idler())) {
            GameMeta m = read_gmeta();
            if (m.in_game) { entered = true; day = m.day; break; }
        }
        int64_t elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                              std::chrono::steady_clock::now() - t0).count();
        if (elapsed >= wait_ms) break;
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    int64_t waited = std::chrono::duration_cast<std::chrono::milliseconds>(
                         std::chrono::steady_clock::now() - t0).count();
    return "{\"ok\":true,\"started\":true,\"entered\":" + jbool(entered) +
           ",\"screen\":" + jesc(entered ? "ingame" : "starting") +
           ",\"design\":" + jptr(design) + ",\"day\":" + jnum(day) +
           ",\"waited_ms\":" + jnum(waited) + "}";
}

std::string controller_handle_quit(const std::string& req_json) {
    (void)req_json;
    uintptr_t base = le_bridge_base();
    if (!valid_ptr(base)) return err_json("no_base");
    uintptr_t idler = le_bridge_idler();
    if (!valid_ptr(idler)) idler = (uintptr_t)u64(base + RVA_FRONTEND_IDLER);
    if (!valid_ptr(idler)) return err_json("not_ingame_or_frontend");
    uintptr_t app = (uintptr_t)u64(idler + 0x140);
    if (!valid_ptr(app)) return err_json("no_app");
    uint8_t one = 1;
    if (!le_bridge_mem_write(app + 0xC3, &one, 1)) return err_json("write_failed");
    return "{\"ok\":true,\"quitting\":true}";
}

}  // namespace le
