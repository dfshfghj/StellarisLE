// Command construction/submission boundary shared by sync Engine API and Controller AI executors.
#ifndef LE_ENGINE_EXECUTION_HPP
#define LE_ENGINE_EXECUTION_HPP

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace lecmd {
struct Spec;
}

namespace le {

struct DraftWrite {
    uint32_t off = 0;
    std::vector<uint8_t> bytes;
};

struct DraftStringWrite {
    uint32_t off = 0;
    std::string value;
};

// Backend-independent command representation produced by action handlers.
struct CommandDraft {
    std::string name;
    const lecmd::Spec* spec = nullptr;
    std::vector<DraftWrite> writes;
    std::vector<DraftStringWrite> str_writes;
    uint32_t factory_rva() const;
    uint32_t isvalid_rva() const;
};

// Submission backend: SyncActionContext posts via the bridge task queue, while the
// Controller AI context materializes/enqueues commands on the game main thread.
class ActionExecutionContext {
public:
    virtual ~ActionExecutionContext() = default;
    virtual bool is_ai_queue() const = 0;
    virtual bool materialize(const CommandDraft& draft, uintptr_t* token,
                             std::string& err) = 0;
    virtual bool validate(uintptr_t token, uint32_t isvalid_rva,
                          std::string& reason) = 0;
    virtual bool post(uintptr_t token, const CommandDraft& draft, std::string& err) = 0;
    virtual void discard(uintptr_t token, const CommandDraft& draft) = 0;
    virtual uintptr_t raw_ptr(uintptr_t token) = 0;
};

ActionExecutionContext* current_action_context();
class ScopedActionContext {
public:
    explicit ScopedActionContext(ActionExecutionContext* ctx);
    ~ScopedActionContext();
    ScopedActionContext(const ScopedActionContext&) = delete;
    ScopedActionContext& operator=(const ScopedActionContext&) = delete;
private:
    ActionExecutionContext* prev_;
};

std::unique_ptr<ActionExecutionContext> make_sync_action_context();

}  // namespace le

#endif
