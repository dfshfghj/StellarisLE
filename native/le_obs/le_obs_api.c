/* le_obs_api.c -- C ABI wrappers for the C++ Engine API (le_bridge_*). */
#include "le_obs_internal.h"

/* ---- C ABI wrappers for the C++ Engine API (engine_api.cpp) ---------------- */
int le_bridge_install_hook(uintptr_t site_rva, const void* expect, size_t len, void* detour,
                           void** trampoline, const char* name) {
    if (!g_base || !expect || !detour || !trampoline) return 0;
    return install_entry_hook(g_base + site_rva, (const unsigned char*)expect, len, detour,
                              trampoline, name ? name : "hook");
}

int le_bridge_mem_read(void* dst, uintptr_t src, size_t n) {
    return mem_read(dst, src, n);
}

int le_bridge_mem_write(uintptr_t dst, const void* src, size_t n) {
    return mem_write(dst, src, n);
}

uintptr_t le_bridge_base(void) {
    return g_base;
}

uintptr_t le_bridge_idler(void) {
    return idler_ptr(INGAME_RVA);
}

uintptr_t le_bridge_player_country(void) {
    if (!idler_ptr(INGAME_RVA) || !game_state()) return 0;
    return player_country();
}

int le_bridge_run_on_main(int (*fn)(void*), void* arg) {
    if (!fn || !g_base) return 0;
    if (on_main_thread()) {
        int prev_call = g_in_call;
        g_in_call = 1;
        int j = sigsetjmp(g_call_jmp, 1);
        int ret = 0;
        if (j == 0) ret = fn(arg);
        g_in_call = prev_call;
        return j == 0 ? 1 : 0;
    }
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_CALLBACK;
    t.a = (uintptr_t)fn;
    t.b = (uintptr_t)arg;
    if (submit_task(&t, 60000) < 0) return -1;
    return t.ok ? 1 : 0;
}

int le_bridge_invoke(uintptr_t rva, uintptr_t a, uintptr_t b, uintptr_t c, uintptr_t d,
                     uintptr_t* out) {
    if (!rva || !g_base) return 0;
    if (on_main_thread()) {
        /* Controller dispatch may run action builders on the game main thread; invoke the
         * engine function directly under the same fault guard used by drain_tasks(). */
        uintptr_t (*fn)(uintptr_t, uintptr_t, uintptr_t, uintptr_t) =
            (uintptr_t (*)(uintptr_t, uintptr_t, uintptr_t, uintptr_t))(g_base + rva);
        int prev_call = g_in_call;
        g_in_call = 1;
        int j = sigsetjmp(g_call_jmp, 1);
        uintptr_t ret = 0;
        if (j == 0) {
            ret = fn(a, b, c, d);
        } else {
            g_in_call = prev_call;
            return 0;
        }
        g_in_call = prev_call;
        if (out) *out = ret;
        return 1;
    }
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_INVOKE;
    t.a = rva; t.b = a; t.c = b; t.d = c; t.e = d;
    if (submit_task(&t, 30000) < 0) return -1;
    if (!t.ok) return 0;
    if (out) *out = t.ret;
    return 1;
}

int le_bridge_cmd_new(uintptr_t factory_rva, uintptr_t* out_handle) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_NEW;
    t.a = factory_rva;
    if (!factory_rva) return 0;
    if (submit_task(&t, 30000) < 0) return -1;
    if (!t.ok) return 0;
    if (out_handle) *out_handle = t.ret;
    return 1;
}

int le_bridge_cmd_set(uintptr_t handle, uint32_t off, const void* data, uint32_t len) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_SET;
    t.a = handle;
    t.off = off;
    t.len = len;
    if (!handle || !len || len > sizeof t.data) return 0;
    memcpy(t.data, data, len);
    if (submit_task(&t, 30000) < 0) return -1;
    return t.ok ? 1 : 0;
}

int le_bridge_cmd_setstr(uintptr_t handle, uint32_t off, const char* text) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_SETSTR;
    t.a = handle;
    t.off = off;
    if (!handle || !text) return 0;
    snprintf(t.text, sizeof t.text, "%s", text);
    if (submit_task(&t, 30000) < 0) return -1;
    return t.ok ? 1 : 0;
}

int le_bridge_cmd_valid(uintptr_t handle, uintptr_t isvalid_rva, int* out_ok,
                        char* reason, size_t reason_sz) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_VALIDR;
    t.a = handle;
    t.b = isvalid_rva;
    if (!handle || !isvalid_rva) return 0;
    if (submit_task(&t, 30000) < 0) return -1;
    if (out_ok) *out_ok = t.ok ? (t.ret ? 1 : 0) : 0;
    if (reason && reason_sz) {
        if (t.ok) {
            snprintf(reason, reason_sz, "%s", t.text);
        } else {
            reason[0] = 0;
        }
    }
    return 1;
}

int le_bridge_cmd_post(uintptr_t handle) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_POST;
    t.a = handle;
    if (!handle) return 0;
    if (!idler_ptr(INGAME_RVA) || !game_state()) return 0;
    if (submit_task(&t, 30000) < 0) return -1;
    return t.ok ? 1 : 0;
}

int le_bridge_cmd_free(uintptr_t handle) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_FREE;
    t.a = handle;
    if (!handle) return 0;
    if (submit_task(&t, 30000) < 0) return -1;
    return t.ok ? 1 : 0;
}

uintptr_t le_bridge_cmd_ptr(uintptr_t handle) {
    return (uintptr_t)get_cmd(handle);
}

uintptr_t le_bridge_alloc(size_t n) {
    if (!n || n > 65536) return 0;
    void* p = malloc(n);
    if (!p) return 0;
    memset(p, 0, n);
    return (uintptr_t)p;
}

int le_bridge_frame_counter_init(void) {
    if (!g_base) return 0;
    return install_pace_stub() ? 1 : 0;
}

int le_bridge_frame_available(void) {
    return g_pace_stub != NULL;
}

uint64_t le_bridge_frame_tick(void) {
    if (!g_pace_stub) return 0;
    return *(volatile uint64_t*)(g_pace_stub + 0x58);
}

int le_bridge_wait_frames(uint64_t target_tick, int timeout_ms) {
    if (!g_pace_stub) return 0;
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += timeout_ms / 1000;
    ts.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) {
        ts.tv_sec++;
        ts.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&g_frame_mu);
    int ok = 0;
    for (;;) {
        if (g_frame_tick_val >= target_tick) {
            ok = 1;
            break;
        }
        int rc = pthread_cond_timedwait(&g_frame_cv, &g_frame_mu, &ts);
        if (rc == ETIMEDOUT) {
            ok = g_frame_tick_val >= target_tick;
            break;
        }
    }
    pthread_mutex_unlock(&g_frame_mu);
    return ok;
}

/* Clear the blocked-extension list (LE_BLOCK_EXTS / the "blockexts " command).
 * The Engine API calls this before an in-place save load: CGameGraphics::LoadLoadingScreens()
 * dereferences the SVirtualFile of the loading-screen .dds, which a blocked extension turns
 * into NULL (VFSGetFileSize(NULL) -> SIGSEGV).  The list stays cleared afterwards; re-apply it
 * with the "blockexts .dds,.mesh,..." command once the load is done if the texture loads are
 * not wanted. */
void le_bridge_blockexts_clear(void) {
    g_block_n = 0;
}

void le_bridge_set_pending_design(uintptr_t design) {
    g_pending_design = design;
}