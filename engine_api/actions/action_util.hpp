// Shared helpers for action handler modules (commands, refs, DB lookups, param arrays).
#ifndef LE_ACTIONS_ACTION_UTIL_HPP
#define LE_ACTIONS_ACTION_UTIL_HPP

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "engine/actions.hpp"
#include "engine/execution.hpp"
#include "engine/memory.hpp"

namespace lecmd {
struct Spec;
struct Field;
}

namespace le {

inline std::string lower_ascii(std::string s) {
    for (auto& c : s) {
        if (c >= 'A' && c <= 'Z') c = (char)(c - 'A' + 'a');
    }
    return s;
}

bool param_u32_array(const std::vector<Param>& ps, size_t i, std::vector<uint32_t>& out);
bool param_str_array(const std::vector<Param>& ps, size_t i, std::vector<std::string>& out);
std::vector<std::string> split_csv_keep(const std::string& s, char sep);
std::vector<std::string> split_csv(const std::string& s);
bool parse_i64_csv(const std::string& s, std::vector<int64_t>& out);
uintptr_t make_cstring_obj();
std::string read_cstring_obj(uintptr_t scratch);
void assign_cstring_obj(uintptr_t obj, const std::string& text);
bool eng_invoke(uintptr_t rva, uintptr_t a, uintptr_t b = 0, uintptr_t c = 0,
                uintptr_t d = 0, uintptr_t* out = nullptr);
int64_t floor_div(int64_t a, int64_t b);

struct Cmd {
    const lecmd::Spec* spec = nullptr;
    CommandDraft draft;
    uintptr_t token_ = 0;
    ActionExecutionContext* ctx_ = nullptr;
    bool materialized_ = false;
    bool posted_ = false;
    std::string last_error_;
    explicit Cmd(const char* name);
    ~Cmd();
    Cmd(const Cmd&) = delete;
    Cmd& operator=(const Cmd&) = delete;
    bool ok() const;
    const lecmd::Field* f(const char* name) const;
    bool set_num(const char* name, int64_t val);
    bool set_str(const char* name, const std::string& val);
    bool set_bytes(const char* name, const void* data, uint32_t len);
    bool raw_write(uint32_t off, const void* data, uint32_t len);
    bool valid(std::string& reason);
    bool post();
    uintptr_t raw_ptr();
    const std::string& last_error() const { return last_error_; }
private:
    bool ensure_materialized(std::string* err = nullptr);
    void apply_live_write(uint32_t off, const void* data, uint32_t len);
    void apply_live_str(uint32_t off, const std::string& val);
};

struct RefInfo {
    const char* kind;
    uint32_t db_rva;
    uint32_t id_off;
};
const RefInfo* ref_info(const char* kind);
bool ref_lookup(uintptr_t base, const char* kind, uint32_t obj_id, uintptr_t* out_ptr,
                uint32_t* out_raw);
uint32_t ref_value(uintptr_t base, const char* kind, uint32_t obj_id);

uintptr_t planet_ptr(uintptr_t base, uint32_t planet_id);
uintptr_t colony_obj(uintptr_t base, uint32_t colony_id);
bool planet_queue(uintptr_t p, uint32_t* out_q);
uintptr_t db_by_key(uintptr_t base, uint32_t db_rva, const std::string& key);

struct ZoneRef {
    uint32_t zone_id;
    uintptr_t zobj;
};
std::vector<ZoneRef> colony_zones(uintptr_t base, uintptr_t cobj);
bool queue_buildable(uintptr_t base, uint32_t country_id, uintptr_t buildable, uint32_t queue_id,
                     bool post, std::string& reason);
uintptr_t alloc_buildable(uintptr_t base, const std::vector<uint8_t>& blob);
uintptr_t resource_ptr_by_key(uintptr_t base, const std::string& key);
bool set_ref_array(Cmd& cmd, uint32_t field_off, const std::vector<uint32_t>& ids);

ActionResult ok_res(const std::string& msg = "ok");
ActionResult err_res(uint32_t code, const std::string& msg);
bool get_country(uintptr_t base, const std::vector<Param>& ps, uintptr_t* cptr,
                 uint32_t* raw_out, ActionResult* err);
bool colony_jobs(uintptr_t base, uintptr_t cobj,
                 std::vector<std::pair<uintptr_t, uintptr_t>>& out);
std::vector<uint8_t> blob_q_q_i_i_i(uint64_t vt, uint64_t typ, uint32_t colony,
                                    uint32_t zone_id, uint32_t bid);

constexpr uint32_t VT_BUILDING = 0x52168F8;
constexpr uint32_t VT_UPGRADE = 0x5216D70;
constexpr uint32_t VT_CLEAR_BLOCKER = 0x52171E8;
constexpr uint32_t VT_ZONE = 0x52170F0;
constexpr uint32_t VT_DISTRICT = 0x5216F30;
constexpr uint32_t VT_ARMY = 0x5261D88;
constexpr uint32_t BUILDING_TYPE_DB = 0x572EDD8;
constexpr uint32_t DISTRICT_TYPE_DB = 0x572EDF0;
constexpr uint32_t ZONE_TYPE_DB = 0x572EDE0;
constexpr uint32_t ARMY_TYPE_DB = 0x572ED48;

}  // namespace le

#endif
