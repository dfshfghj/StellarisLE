/* le_obs_internal.h -- shared declarations for the split le_obs bridge modules.
 *
 * Module layout:
 *   le_obs.c            constructor, game-process detection, socket setup, env boot
 *   le_obs_core.c       logging/faults, safe memory, patching, pacing, main-thread task queue
 *   le_obs_headless.c   GL/X11/SDL stubs, GLEW hooks, asset blocking (headless)
 *   le_obs_perf.c       startup stat cache and engine lookup/script perf hooks
 *   le_obs_server.c     text socket protocol commands, game state helpers, profiler
 *   le_obs_api.c        C ABI wrappers used by the C++ Engine API
 */
#ifndef LE_OBS_INTERNAL_H
#define LE_OBS_INTERNAL_H

#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <link.h>
#include <pthread.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <sys/un.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <poll.h>
#include <signal.h>
#include <setjmp.h>
#include <ucontext.h>
#include <unistd.h>

#include "le_bridge_api.h"

#define LE_OBS_INTERNAL __attribute__((visibility("hidden")))

/* Fixed engine RVAs for Stellaris 4.5.2 (Linux symbolized build). */
#define IDLER_RVA       0x5732DD0UL
#define FRONTEND_RVA    0x5732DD8UL
#define INGAME_RVA      0x5732DE0UL
#define COMBAT_RVA      0x5732DE8UL
#define GS_RVA          0x5733568UL
#define FN_GETPLAYER    0x3005FC0UL
#define FN_POSTCOMMAND  0x1B02540UL

#define DB_COUNTRY      0x5732588UL
#define DB_PLANET       0x5733A08UL
#define DB_COLONY       0x5732590UL
#define DB_FLEET        0x572D078UL
#define DB_SPECIES      0x5732598UL
#define DB_LEADER       0x5732978UL
#define DB_GALOBJ       0x572C2A0UL

/* New-game design handoff (CFrontEndIdler launch flag + local human design setter). */
#define FRONTEND_LAUNCH_OFF 0x218U
#define FN_ACCESS_LOCAL_HUMAN 0x1B10110UL
#define FN_HUMAN_SET_DESIGN   0x1C7D100UL

#define DB_ARR_OFF      0x08U
#define DB_CAP_OFF      0x20U
#define DATE_OFFSET     0xC0U
#define DATE_EPOCH      43800000U

/* Per-iteration pacing trampoline (CPdxCursor::SetCursor call site). */
#define PACE_SITE_RVA 0x3C56DA0UL
#define PACE_DELAY_SITE_RVA 0x3C565A1UL

/* Main-thread engine task queue. */
enum { T_INVOKE = 1, T_NEW, T_SET, T_SETSTR, T_VALID, T_VALIDR, T_POST, T_FREE, T_CALLBACK };
#define MAX_CMDS 64
#define FN_CSTRING_ASSIGN 0x1992770UL  /* CString::operator=(char const*) */
#define FN_CSTRING_CTOR_CHAR 0x424E020UL  /* CString::CString(char const*) */

typedef struct Task {
    int type;
    uintptr_t a, b, c, d, e;
    unsigned off, len;
    unsigned char data[64];
    char text[256];
    int done, ok;
    uintptr_t ret;
    struct Task* next;
} Task;

/* ---- core (le_obs_core.c) ---- */
LE_OBS_INTERNAL extern uintptr_t g_base;
LE_OBS_INTERNAL extern int g_fd;
LE_OBS_INTERNAL extern char g_sock[108];
LE_OBS_INTERNAL extern volatile int g_stop;

LE_OBS_INTERNAL extern pthread_mutex_t g_frame_mu;
LE_OBS_INTERNAL extern pthread_cond_t g_frame_cv;
LE_OBS_INTERNAL extern volatile uint64_t g_frame_tick_val;
LE_OBS_INTERNAL extern volatile uint64_t g_frame_tick_seen;
LE_OBS_INTERNAL extern volatile int g_q_count;
LE_OBS_INTERNAL extern volatile unsigned long g_drained;
LE_OBS_INTERNAL extern volatile unsigned long g_heartbeats;
LE_OBS_INTERNAL extern volatile unsigned long g_hb_clk, g_hb_poll, g_hb_xqp;
LE_OBS_INTERNAL extern volatile unsigned long g_poll_zero, g_poll_pos, g_poll_neg;
LE_OBS_INTERNAL extern volatile int g_log_polls;
LE_OBS_INTERNAL extern volatile long g_throttle_ns;
LE_OBS_INTERNAL extern volatile unsigned long g_paced;
LE_OBS_INTERNAL extern volatile int g_hook_seen;
LE_OBS_INTERNAL extern volatile uintptr_t g_pending_design;
LE_OBS_INTERNAL extern pthread_t g_main_tid;
LE_OBS_INTERNAL extern volatile int g_main_tid_set;
LE_OBS_INTERNAL extern sigjmp_buf g_call_jmp;
LE_OBS_INTERNAL extern volatile sig_atomic_t g_in_call;
LE_OBS_INTERNAL extern struct sigaction g_fault_sa;
LE_OBS_INTERNAL extern unsigned char* g_pace_stub;
LE_OBS_INTERNAL extern volatile int g_pace_stub_on;
LE_OBS_INTERNAL extern volatile int g_pace_auto;

LE_OBS_INTERNAL void lg(const char* fmt, ...);
LE_OBS_INTERNAL void fault_handler(int sig, siginfo_t* si, void* uctx);
LE_OBS_INTERNAL void install_fault_handlers(void);
LE_OBS_INTERNAL void le_fault_boot(void);
LE_OBS_INTERNAL int mem_read(void* dst, uintptr_t src, size_t n);
LE_OBS_INTERNAL int mem_write(uintptr_t dst, const void* src, size_t n);
LE_OBS_INTERNAL int patch_mem(uintptr_t addr, const unsigned char* data, size_t n);
LE_OBS_INTERNAL size_t parse_hex(const char* hex, unsigned char* out, size_t max);
LE_OBS_INTERNAL uint64_t rd64(uintptr_t a);
LE_OBS_INTERNAL uint32_t rd32(uintptr_t a);
LE_OBS_INTERNAL uint8_t rd8(uintptr_t a);
LE_OBS_INTERNAL void* get_cmd(uintptr_t h);
LE_OBS_INTERNAL int submit_task(Task* t, int timeout_ms);
LE_OBS_INTERNAL int on_main_thread(void);
LE_OBS_INTERNAL int install_pace_stub(void);
LE_OBS_INTERNAL void arm_pace_stub(long ms);
LE_OBS_INTERNAL void set_frame_delay_patch(int disable);

/* ---- headless (le_obs_headless.c) ---- */
LE_OBS_INTERNAL extern volatile int g_no_gl;
LE_OBS_INTERNAL extern volatile int g_no_tex;
LE_OBS_INTERNAL extern unsigned long g_tex_skipped;
LE_OBS_INTERNAL extern volatile unsigned long g_blocked;
LE_OBS_INTERNAL extern char g_block[12][16];
LE_OBS_INTERNAL extern int g_block_n;
LE_OBS_INTERNAL extern char g_bdirs[8][64];
LE_OBS_INTERNAL extern int g_bdir_n;

LE_OBS_INTERNAL void le_headless_boot(void);
LE_OBS_INTERNAL int install_glew_hook(void);
LE_OBS_INTERNAL int install_sdl_hooks(void);

/* ---- perf hooks (le_obs_perf.c) ---- */
LE_OBS_INTERNAL extern volatile int g_statc_on;
LE_OBS_INTERNAL extern volatile unsigned long g_statc_hits, g_statc_miss, g_statc_store;
LE_OBS_INTERNAL extern volatile unsigned long g_modhash_hits, g_modhash_miss, g_modhash_rebuild;
LE_OBS_INTERNAL extern int g_modhash_installed;
LE_OBS_INTERNAL extern volatile unsigned long g_trait_hits, g_trait_miss, g_trait_rebuild, g_trait_engine;
LE_OBS_INTERNAL extern volatile int g_trait_installed;
LE_OBS_INTERNAL extern volatile unsigned long g_sm_hits, g_sm_miss, g_sm_rebuild, g_sm_engine;
LE_OBS_INTERNAL extern volatile int g_sm_installed;
LE_OBS_INTERNAL extern volatile unsigned long g_args_calls, g_args_places, g_args_bytes, g_args_engine;
LE_OBS_INTERNAL extern volatile int g_args_installed;
LE_OBS_INTERNAL extern volatile unsigned long g_rep_calls, g_rep_places, g_rep_engine;
LE_OBS_INTERNAL extern volatile int g_rep_installed;
LE_OBS_INTERNAL extern volatile unsigned long g_lex_added, g_lex_tokens, g_lex_full;
LE_OBS_INTERNAL extern volatile int g_lex_installed;
LE_OBS_INTERNAL extern volatile unsigned long g_def_reg_calls, g_def_reg_kept, g_def_unreg_calls,
    g_def_unreg_walked, g_def_unreg_skipped, g_def_unreg_idle;
LE_OBS_INTERNAL extern volatile int g_def_installed;
LE_OBS_INTERNAL extern volatile unsigned long g_script_mismatch;

LE_OBS_INTERNAL void le_perf_boot(void);
LE_OBS_INTERNAL void* near_alloc(size_t sz);
LE_OBS_INTERNAL void emit_tail_stub(unsigned char* p, void* target);
LE_OBS_INTERNAL int install_entry_hook(uintptr_t site, const unsigned char* expect, size_t len, void* detour,
                       void** trampoline, const char* name);

/* ---- server/protocol (le_obs_server.c) ---- */
LE_OBS_INTERNAL uintptr_t game_state(void);
LE_OBS_INTERNAL uintptr_t idler_ptr(uintptr_t rva);
LE_OBS_INTERNAL uintptr_t database(uintptr_t db_rva);
LE_OBS_INTERNAL uintptr_t player_country(void);
LE_OBS_INTERNAL void apply_env_patches(void);
LE_OBS_INTERNAL void* server(void* arg);
LE_OBS_INTERNAL void le_prof_boot(void);

#endif /* LE_OBS_INTERNAL_H */