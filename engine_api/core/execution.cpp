#include "engine/execution.hpp"

#include <cstring>
#include <string>

#include "engine_cmds_gen.hpp"
#include "le_bridge_api.h"

namespace le {
namespace {

thread_local ActionExecutionContext* tl_context = nullptr;

class SyncActionContext : public ActionExecutionContext {
public:
    bool is_ai_queue() const override { return false; }

    bool materialize(const CommandDraft& draft, uintptr_t* token,
                     std::string& err) override {
        if (!draft.spec || !draft.spec->factory) {
            err = "unknown command";
            return false;
        }
        uintptr_t h = 0;
        if (le_bridge_cmd_new(draft.spec->factory, &h) != 1 || !h) {
            err = "cmd_new failed";
            return false;
        }
        for (const auto& w : draft.writes) {
            if (w.bytes.empty()) continue;
            bool ok = false;
            if (w.bytes.size() <= 64) {
                ok = le_bridge_cmd_set(h, w.off, w.bytes.data(),
                                       (uint32_t)w.bytes.size()) == 1;
            } else {
                uintptr_t p = le_bridge_cmd_ptr(h);
                ok = p && le_bridge_mem_write(p + w.off, w.bytes.data(),
                                              (uint32_t)w.bytes.size()) == 1;
            }
            if (!ok) {
                le_bridge_cmd_free(h);
                err = "failed to set command fields";
                return false;
            }
        }
        for (const auto& s : draft.str_writes) {
            if (le_bridge_cmd_setstr(h, s.off, s.value.c_str()) != 1) {
                le_bridge_cmd_free(h);
                err = "failed to set command string";
                return false;
            }
        }
        *token = h;
        return true;
    }

    bool validate(uintptr_t token, uint32_t isvalid_rva, std::string& reason) override {
        if (!token || !isvalid_rva) {
            reason = "IsValid unavailable";
            return false;
        }
        int ok = 0;
        char buf[256] = {0};
        if (le_bridge_cmd_valid(token, isvalid_rva, &ok, buf, sizeof buf) != 1) {
            reason = "IsValid call failed";
            return false;
        }
        reason = buf;
        return ok != 0;
    }

    bool post(uintptr_t token, const CommandDraft&, std::string& err) override {
        if (!token) {
            err = "cmd_post failed";
            return false;
        }
        if (le_bridge_cmd_post(token) != 1) {
            err = "cmd_post failed";
            return false;
        }
        return true;
    }

    void discard(uintptr_t token, const CommandDraft&) override {
        if (token) le_bridge_cmd_free(token);
    }

    uintptr_t raw_ptr(uintptr_t token) override {
        return token ? le_bridge_cmd_ptr(token) : 0;
    }
};

}  // namespace

uint32_t CommandDraft::factory_rva() const { return spec ? spec->factory : 0; }
uint32_t CommandDraft::isvalid_rva() const { return spec ? spec->isvalid : 0; }

ActionExecutionContext* current_action_context() { return tl_context; }

ScopedActionContext::ScopedActionContext(ActionExecutionContext* ctx) : prev_(tl_context) {
    tl_context = ctx;
}
ScopedActionContext::~ScopedActionContext() { tl_context = prev_; }

std::unique_ptr<ActionExecutionContext> make_sync_action_context() {
    return std::unique_ptr<ActionExecutionContext>(new SyncActionContext());
}

}  // namespace le
