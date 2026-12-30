/* C ABI exported from le_obs.c for the C++ Engine API server. */
#ifndef LE_BRIDGE_API_H
#define LE_BRIDGE_API_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Install a 5..16 byte complete-instruction entry detour in the game image.
 * Returns 1 on success; *trampoline receives the replay-and-continue thunk. */
int le_bridge_install_hook(uintptr_t site_rva, const void* expect, size_t len, void* detour,
                           void** trampoline, const char* name);

int le_bridge_mem_read(void* dst, uintptr_t src, size_t n);
int le_bridge_mem_write(uintptr_t dst, const void* src, size_t n);
uintptr_t le_bridge_base(void);
uintptr_t le_bridge_idler(void);
uintptr_t le_bridge_player_country(void);

/* Main-thread tasks. Return 1 ok, 0 faulted/rejected, -1 timeout. */
int le_bridge_invoke(uintptr_t rva, uintptr_t a, uintptr_t b, uintptr_t c, uintptr_t d,
                     uintptr_t* out);
/* Run a C callback once on the game main thread (fault-guarded by the task queue).
 * Returns 1 ok, 0 faulted/rejected, -1 timeout. The callback should return 1 on success. */
int le_bridge_run_on_main(int (*fn)(void*), void* arg);
int le_bridge_cmd_new(uintptr_t factory_rva, uintptr_t* out_handle);
int le_bridge_cmd_set(uintptr_t handle, uint32_t off, const void* data, uint32_t len);
int le_bridge_cmd_setstr(uintptr_t handle, uint32_t off, const char* text);
int le_bridge_cmd_valid(uintptr_t handle, uintptr_t isvalid_rva, int* out_ok,
                        char* reason, size_t reason_sz);
int le_bridge_cmd_post(uintptr_t handle);
int le_bridge_cmd_free(uintptr_t handle);
uintptr_t le_bridge_cmd_ptr(uintptr_t handle);
uintptr_t le_bridge_alloc(size_t n);

/* Clears the blocked-extension list (LE_BLOCK_EXTS).  Must be called before an in-place
 * save load: the engine's loading-screen loader dereferences a NULL file for a blocked .dds. */
void le_bridge_blockexts_clear(void);

/* Queue an empire-design handoff for the next front-end quick-start (0 = random). */
void le_bridge_set_pending_design(uintptr_t design);

/* Frame clock used to confirm posted commands without advancing time on purpose.
 * le_bridge_frame_counter_init() installs the per-loop-iteration counter and returns 1
 * when available. le_bridge_wait_frames() blocks until the engine loop has completed at
 * least abs_tick iterations, or returns 0 on timeout/unavailable. */
int le_bridge_frame_counter_init(void);
int le_bridge_frame_available(void);
uint64_t le_bridge_frame_tick(void);
int le_bridge_wait_frames(uint64_t target_tick, int timeout_ms);


/* Implemented in core/server.cpp; called from le_obs.c boot() at the end. */
void le_engine_boot(void);

#ifdef __cplusplus
}
#endif

#endif
