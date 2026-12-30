/* le_obs.c -- observation/action bridge for Stellaris 4.5.2 (Linux symbolized build).
 *
 * Observation plus an engine-interaction layer: engine calls/commands run on the game's main
 * thread, queued from the socket thread and drained from a frame heartbeat (an interposed
 * clock_gettime/poll/XQueryPointer that only acts on the thread which loaded the library).
 * No game code is patched.
 *
 * 2026-12-14 rewrite: every memory read goes through process_vm_readv(self), which returns
 * EFAULT for unmapped pages instead of SIGSEGV.  The previous build dereferenced after a
 * /proc/self/maps check; with the game mutating under us that raced and killed the process
 * twice during offset probing.  There is no `verify` command any more: its id == slot
 * assumption is wrong for sparse registries (see HANDOFF 3.7).
 *
 * Addresses are from the build's .symtab / generated headers:
 *   g_CurrentIdler            0x5732DD0
 *   g_CurrentFrontEndIdler    0x5732DD8
 *   g_CurrentInGameIdler      0x5732DE0
 *   g_CurrentCombatDebugIdler 0x5732DE8
 *   g_CurrentGameState        0x5733568
 *   GetPlayerCountry()        0x3005FC0
 *   PostCommandToSession()    0x1B02540  void(CCommand*, bool)
 *   TPdxRef<X>::_pDatabase    country 0x5732588, planet 0x5733A08, colony 0x5732590,
 *                             fleet 0x572D078, species 0x5732598, leader 0x5732978,
 *                             galobj 0x572C2A0
 *
 * TPdxRefDatabase layout: +0x08 u64** arr (8-byte slots), +0x20 u32 capacity.
 * Date: CGameState+0xC0 u32 hours, epoch 43800000, 360-day years, 30-day months.
 * Idler: +0x590 u32 speed, +0x594 u8 paused, +0x5C8 u8 popup.
 *
 * Commands (one per connection, newline terminated):
 *   ping status screen gstate idler country db <name> read <addr> rva <rva> regions
 *   write <addr> <hexbytes> engine
 *   invoke <fn_rva> [a b c d]                (u64 args, hex or dec; replies "ok <ret>")
 *   cmd_new <factory_rva>                    -> "ok <handle>"
 *   cmd_set <handle> <off> <size> <hexbytes> -> "ok"
 *   cmd_valid <handle> <isvalid_rva>         -> "ok 1|0"
 *   cmd_post <handle>                        -> "ok posted"
 *   cmd_ptr <handle>                         -> "ok 0x..."
 *   cmd_free <handle>                        -> "ok"
 */
#include "le_obs_internal.h"

static int find_base(struct dl_phdr_info* info, size_t size, void* data) {
    (void)size; (void)data;
    if (info->dlpi_name && info->dlpi_name[0] == 0) {
        g_base = (uintptr_t)info->dlpi_addr;
        return 1;
    }
    return 0;
}

/* Only the game itself owns the bridge: LD_PRELOAD is inherited by every child the launch
 * script or the engine spawns (python3, sleep, ...), and each would otherwise bind the same
 * abstract name and steal the clients' connections. */
static int is_game_process(void) {
    char exe[256];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n <= 0) return 0;
    exe[n] = 0;
    return strstr(exe, "stellaris") != NULL;
}

/* Abstract namespace: sun_path[0] must stay 0; the name starts at sun_path + 1.
 * Writing the name at sun_path[0] (plain strcpy/snprintf) makes a pathname socket, which
 * still shows as LISTEN in ss but never accepts the abstract-name clients -- the pitfall in
 * HANDOFF 6. */
static socklen_t fill_addr(struct sockaddr_un* a, const char* name) {
    memset(a, 0, sizeof *a);
    a->sun_family = AF_UNIX;
    size_t n = strlen(name);
    if (n > sizeof a->sun_path - 1) n = sizeof a->sun_path - 1;
    memcpy(a->sun_path + 1, name, n);
    return (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + n);
}

/* A second load of this library in the same process must not bind a second listener. */
static int name_in_use(void) {
    /* Non-blocking connect: against a live listener it returns 0/EINPROGRESS; against a stale
     * listener whose accept backlog is full a blocking connect would hang here, wedging the
     * engine in its constructor (seen after SIGKILLing a game stuck in a GPU wait). */
    int s = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0);
    if (s < 0) return 0;
    struct sockaddr_un a;
    socklen_t alen = fill_addr(&a, g_sock);
    int r = connect(s, (struct sockaddr*)&a, alen);
    int in_use = (r == 0) || (errno == EINPROGRESS) || (errno == EAGAIN);
    close(s);
    return in_use;
}

__attribute__((constructor)) static void boot(void) {
    lg("[le_obs] boot\n");
    if (!is_game_process()) { lg("[le_obs] skip: not the game\n"); return; }
    dl_iterate_phdr(find_base, NULL);
    if (!g_base) { lg("[le_obs] skip: no base\n"); return; }
    g_main_tid = pthread_self();
    g_main_tid_set = 1;
    memset(&g_fault_sa, 0, sizeof g_fault_sa);
    g_fault_sa.sa_sigaction = fault_handler;
    sigemptyset(&g_fault_sa.sa_mask);
    g_fault_sa.sa_flags = SA_RESTART | SA_SIGINFO;
    le_prof_boot();
    install_fault_handlers();
    le_fault_boot();
    apply_env_patches();
    le_perf_boot();
    le_headless_boot();
    /* Optional main-loop pacing (see 3.12); normally enabled post-load via `throttle <ms>`.
     * LE_THROTTLE_MS=33 caps the loop at ~30 fps; 0 disables. */
    const char* tm = getenv("LE_THROTTLE_MS");
    if (tm) g_throttle_ns = strtol(tm, NULL, 0) * 1000000L;
    if (g_throttle_ns > 0) {
        arm_pace_stub(g_throttle_ns / 1000000L);
        if (g_pace_stub) set_frame_delay_patch(1);
    }
    /* Built-in adaptive pacing: sleep only while paused/frontend, uncapped while simulating.
     * Used by the minimal headless launcher; separate from user-facing launch flags. */
    const char* pam = getenv("LE_PACE_AUTO_MS");
    if (pam) {
        long ms = strtol(pam, NULL, 0);
        if (ms > 0) {
            g_throttle_ns = ms * 1000000L;
            arm_pace_stub(ms);
            if (g_pace_stub) {
                g_pace_auto = 1;
                set_frame_delay_patch(1);
            }
        }
    }
    const char* pl = getenv("LE_POLL_LOG");
    if (pl) g_log_polls = atoi(pl);
    const char* sp = getenv("LE_OBS_SOCK");
    if (!sp) sp = "le_obs";
    snprintf(g_sock, sizeof g_sock, "%s", sp);
    if (name_in_use()) {
        /* A previous instance may still be tearing down: retry briefly before giving up. */
        for (int i = 0; i < 40 && name_in_use(); i++) usleep(50000);
    }
    if (name_in_use()) { lg("[le_obs] skip: name in use\n"); return; }
    unlink(g_sock);
    g_fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (g_fd < 0) { lg("[le_obs] socket failed errno=%d\n", errno); return; }
    struct sockaddr_un a;
    socklen_t alen = fill_addr(&a, g_sock);
    if (bind(g_fd, (struct sockaddr*)&a, alen) < 0) {
        lg("[le_obs] bind failed errno=%d\n", errno);
        close(g_fd); g_fd = -1; return;
    }
    if (listen(g_fd, 8) < 0) {
        lg("[le_obs] listen failed errno=%d\n", errno);
        close(g_fd); g_fd = -1; return;
    }
    pthread_t th;
    int rc = pthread_create(&th, NULL, server, NULL);
    if (rc != 0) { lg("[le_obs] pthread_create failed rc=%d\n", rc); close(g_fd); g_fd = -1; return; }
    pthread_detach(th);
    lg("[le_obs] base=0x%lx sock=%s alen=%u\n", (unsigned long)g_base, g_sock, (unsigned)alen);
    le_engine_boot();
}
