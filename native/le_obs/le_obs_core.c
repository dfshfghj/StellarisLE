/* le_obs_core.c -- logging, fault recovery, safe memory, patching, pacing and main-thread task queue. */
#include "le_obs_internal.h"

uintptr_t g_base;
int g_fd = -1;
char g_sock[108];
volatile int g_stop;

static pthread_mutex_t g_task_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_task_cv = PTHREAD_COND_INITIALIZER;
pthread_mutex_t g_frame_mu = PTHREAD_MUTEX_INITIALIZER;
pthread_cond_t g_frame_cv = PTHREAD_COND_INITIALIZER;
volatile uint64_t g_frame_tick_val;
volatile uint64_t g_frame_tick_seen;
static Task* g_q_head;
static Task* g_q_tail;
volatile int g_q_count;
volatile unsigned long g_drained;
volatile unsigned long g_heartbeats;
volatile unsigned long g_hb_clk, g_hb_poll, g_hb_xqp;
volatile unsigned long g_poll_zero, g_poll_pos, g_poll_neg;
volatile int g_log_polls;
volatile long g_throttle_ns;   /* headless frame pacing: min ns between loop iterations */
volatile unsigned long g_paced;
volatile int g_hook_seen;
volatile uintptr_t g_pending_design;
pthread_t g_main_tid;
volatile int g_main_tid_set;
static __thread int t_in_hook;
static void* g_cmds[MAX_CMDS];
static pthread_mutex_t g_cmd_mu = PTHREAD_MUTEX_INITIALIZER;
sigjmp_buf g_call_jmp;
volatile sig_atomic_t g_in_call;
struct sigaction g_fault_sa;

/* SA_SIGINFO form: when the fault is not inside a bridge call we cannot recover, so log the
 * faulting address/registers and a few stack words before dying.  The engine's own crash
 * handler overwrites ours during startup and its minidump carries the handler's context (not
 * the fault's), so this log is the only place the original SIGSEGV location survives. */
void fault_handler(int sig, siginfo_t* si, void* uctx) {
    if (g_in_call) {
        g_in_call = 0;
        siglongjmp(g_call_jmp, sig);
    }
    lg("[le_obs] FAULT sig=%d addr=%p\n", sig, si ? si->si_addr : (void*)0);
    if (uctx) {
        ucontext_t* uc = (ucontext_t*)uctx;
        unsigned long rip = (unsigned long)uc->uc_mcontext.gregs[REG_RIP];
        unsigned long rsp = (unsigned long)uc->uc_mcontext.gregs[REG_RSP];
        lg("[le_obs] FAULT rip=0x%lx rva=0x%lx rsp=0x%lx rbp=0x%lx\n", rip,
           rip - (unsigned long)g_base, rsp,
           (unsigned long)uc->uc_mcontext.gregs[REG_RBP]);
        const unsigned long* sp = (const unsigned long*)rsp;
        for (int i = 0; i < 16; i++) {
            unsigned long v = sp[i];
            lg("[le_obs] FAULT stack[%d]=0x%lx%s\n", i, v,
               (v >= (unsigned long)g_base && v < (unsigned long)g_base + 0x626e598)
                   ? "  <-game" : "");
        }
    }
    _exit(128 + sig);
}

/* The engine installs its own crash handlers once during startup; keep ours in place so a
 * bad engine call becomes a task error instead of taking the process down. */
void install_fault_handlers(void) {
    sigaction(SIGSEGV, &g_fault_sa, NULL);
    sigaction(SIGBUS, &g_fault_sa, NULL);
    sigaction(SIGILL, &g_fault_sa, NULL);
}

/* CPdxCrashReporter::InstallProcessAndThreadHandlers (0x44325B0) is the single call that
 * overwrites our SIGSEGV/SIGBUS/SIGILL handlers at startup. Hook it and re-arm right after
 * it returns, rather than calling sigaction from the hot heartbeat path every 64 ticks. */
#define CRASH_INSTALL_HANDLERS_RVA 0x44325B0UL
typedef void (*engine_install_crash_handlers_fn)(void*);
static engine_install_crash_handlers_fn g_engine_install_crash_handlers;

static void engine_install_crash_handlers_hook(void* self) {
    if (g_engine_install_crash_handlers) g_engine_install_crash_handlers(self);
    install_fault_handlers();
    lg("[le_obs] fault handlers re-armed after engine crash reporter\n");
}

void le_fault_boot(void) {
    /* push rbx; mov rdi,rbx; mov rdi,[rdi+0x448] (11 bytes, ends on an instruction boundary) */
    static const unsigned char expect[11] = {
        0x53, 0x48, 0x89, 0xFB, 0x48, 0x8B, 0xBF, 0x48, 0x04, 0x00, 0x00
    };
    if (!install_entry_hook(g_base + CRASH_INSTALL_HANDLERS_RVA, expect, sizeof expect,
                            (void*)&engine_install_crash_handlers_hook,
                            (void**)&g_engine_install_crash_handlers,
                            "fault handler re-arm")) {
        lg("[le_obs] fault handler re-arm hook install failed\n");
    }
}

void lg(const char* fmt, ...) {
    const char* p = getenv("LE_OBS_LOG");
    if (!p) return;
    int fd = open(p, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd < 0) return;
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    if (n > 0) { ssize_t w = write(fd, buf, (size_t)n); (void)w; }
    close(fd);
}

/* ---- safe memory access ------------------------------------------------- */
int mem_read(void* dst, uintptr_t src, size_t n) {
    struct iovec local = { dst, n }, remote = { (void*)src, n };
    ssize_t r = process_vm_readv(getpid(), &local, 1, &remote, 1, 0);
    return r == (ssize_t)n ? 1 : 0;
}

int mem_write(uintptr_t dst, const void* src, size_t n) {
    struct iovec local = { (void*)src, n }, remote = { (void*)dst, n };
    ssize_t r = process_vm_writev(getpid(), &local, 1, &remote, 1, 0);
    return r == (ssize_t)n ? 1 : 0;
}

/* True when the mapping containing addr is executable (code) rather than data (.bss/.data). */
static int map_is_exec(uintptr_t addr) {
    FILE* f = fopen("/proc/self/maps", "r");
    if (!f) return 1;
    char line[512];
    int exec = 1;
    while (fgets(line, sizeof line, f)) {
        unsigned long lo = 0, hi = 0;
        char perms[8] = { 0 };
        if (sscanf(line, "%lx-%lx %7s", &lo, &hi, perms) == 3 && addr >= lo && addr < hi) {
            exec = perms[2] == 'x';
            break;
        }
    }
    fclose(f);
    return exec;
}

/* Patch code/data bytes in place (mprotect + memcpy + icache flush).  The page is restored
 * to its original nature: text goes back to R-X, .bss/.data back to RW -- forcing R-X on a
 * data page makes the engine segfault on its next write to that page. */
int patch_mem(uintptr_t addr, const unsigned char* data, size_t n) {
    long page = sysconf(_SC_PAGESIZE);
    if (page <= 0) page = 4096;
    uintptr_t start = addr & ~(uintptr_t)(page - 1);
    uintptr_t end = (addr + n + (uintptr_t)page - 1) & ~(uintptr_t)(page - 1);
    int exec = map_is_exec(addr);
    if (mprotect((void*)start, end - start, PROT_READ | PROT_WRITE | PROT_EXEC) != 0) return 0;
    memcpy((void*)addr, data, n);
    __builtin___clear_cache((char*)addr, (char*)addr + n);
    mprotect((void*)start, end - start, PROT_READ | (exec ? PROT_EXEC : PROT_WRITE));
    return 1;
}

/* ---- per-iteration pacing trampoline ------------------------------------
 * CApplication::Run calls CPdxCursor::SetCursor exactly once per loop iteration
 * (call at RVA 0x3C56DA0). Redirecting that call to a stub in a page mapped within
 * +-2GB lets us sleep once per iteration. That caps the loop precisely even with
 * PresentScene skipped (no GPU back-pressure), which the clock/poll hook cannot do
 * (one sleep per interval does not limit the iterations inside the interval). */
#define PACE_SITE_RVA 0x3C56DA0UL
#define PACE_DELAY_SITE_RVA 0x3C565A1UL  /* call SDL_Delay(100) in UpdateOneFrame */
unsigned char* g_pace_stub;
volatile int g_pace_stub_on;
volatile int g_pace_auto;
static unsigned char g_delay_orig[5];
static volatile int g_delay_nop;

int install_pace_stub(void) {
    if (g_pace_stub || !g_base) return g_pace_stub != NULL;
    long page = sysconf(_SC_PAGESIZE);
    uintptr_t cands[4] = { g_base + 0x10000000UL, g_base + 0x8000000UL,
                           g_base + 0x4000000UL,
                           g_base > 0x4000000UL ? g_base - 0x4000000UL : 0 };
    void* p = MAP_FAILED;
    for (int i = 0; i < 4 && cands[i]; i++) {
        p = mmap((void*)cands[i], (size_t)page, PROT_READ | PROT_WRITE | PROT_EXEC,
                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
        if (p != MAP_FAILED) break;
    }
    if (p == MAP_FAILED) { lg("[le_obs] pace stub map failed errno=%d\n", errno); return 0; }
    unsigned char* s = (unsigned char*)p;
    /* flag u32 @0x40; timespec {sec,nsec} @0x48; iteration counter u64 @0x58. */
    static const unsigned char code[] = {
        0x48, 0xff, 0x05, 0x51, 0x00, 0x00, 0x00,   /* inc qword [rip+0x51]  -> 0x58 */
        0x83, 0x3d, 0x32, 0x00, 0x00, 0x00, 0x00,   /* cmp dword [rip+0x32], 0 -> 0x40 */
        0x74, 0x10,                                 /* je ret */
        0xb8, 0x23, 0x00, 0x00, 0x00,               /* mov eax, SYS_nanosleep */
        0x48, 0x8d, 0x3d, 0x2c, 0x00, 0x00, 0x00,   /* lea rdi, [rip+0x2c] -> 0x48 */
        0x31, 0xf6,                                 /* xor esi, esi */
        0x0f, 0x05,                                 /* syscall */
        0xc3                                        /* ret */
    };
    memcpy(s, code, sizeof code);
    uintptr_t site = g_base + PACE_SITE_RVA;
    int64_t rel = (int64_t)((uintptr_t)s - (site + 5));
    if (rel < INT32_MIN || rel > INT32_MAX) {
        munmap(s, (size_t)page);
        lg("[le_obs] pace stub out of range rel=%ld\n", (long)rel);
        return 0;
    }
    unsigned char patch[5] = { 0xE8, (unsigned char)rel, (unsigned char)(rel >> 8),
                               (unsigned char)(rel >> 16), (unsigned char)(rel >> 24) };
    if (!patch_mem(site, patch, sizeof patch)) {
        munmap(s, (size_t)page);
        lg("[le_obs] pace stub patch failed\n");
        return 0;
    }
    g_pace_stub = s;
    lg("[le_obs] pace stub %p site=%p rel=%ld\n", s, (void*)site, (long)rel);
    return 1;
}

void arm_pace_stub(long ms) {
    if (!install_pace_stub()) return;
    uint32_t flag = ms > 0 ? 1u : 0u;
    uint64_t ns = (uint64_t)(ms > 0 ? ms : 0) * 1000000ULL;
    uint64_t sec = ns / 1000000000ULL, nsec = ns % 1000000000ULL;
    memcpy(g_pace_stub + 0x40, &flag, 4);
    memcpy(g_pace_stub + 0x48, &sec, 8);
    memcpy(g_pace_stub + 0x50, &nsec, 8);
    unsigned long long zero = 0;
    memcpy(g_pace_stub + 0x58, &zero, sizeof zero);
    g_pace_stub_on = (int)flag;
    lg("[le_obs] pace stub armed ms=%ld\n", ms);
}

/* The engine's own 100ms per-frame delay is pointless when the stub paces the loop, and
 * it caps simulation throughput (the sim advances with in-frame time). NOP it while the
 * stub is installed; restore on paceoff. */
void set_frame_delay_patch(int disable) {
    if (!g_base) return;
    uintptr_t site = g_base + PACE_DELAY_SITE_RVA;
    if (disable && !g_delay_nop) {
        memcpy(g_delay_orig, (void*)site, 5);
        if (patch_mem(site, (const unsigned char*)"\x90\x90\x90\x90\x90", 5)) {
            g_delay_nop = 1;
            lg("[le_obs] SDL_Delay call NOPed\n");
        }
    } else if (!disable && g_delay_nop) {
        if (patch_mem(site, g_delay_orig, 5)) {
            g_delay_nop = 0;
            lg("[le_obs] SDL_Delay call restored\n");
        }
    }
}

size_t parse_hex(const char* hex, unsigned char* out, size_t max) {
    size_t n = 0;
    while (hex[0] && hex[0] != '\n' && n < max) {
        while (hex[0] == ' ') hex++;
        if (!hex[0] || !hex[1]) break;
        char tmp[3] = { hex[0], hex[1], 0 };
        out[n++] = (unsigned char)strtoul(tmp, NULL, 16);
        hex += 2;
    }
    return n;
}

uint64_t rd64(uintptr_t a) {
    uint64_t v = 0;
    return mem_read(&v, a, 8) ? v : 0;
}
uint32_t rd32(uintptr_t a) {
    uint32_t v = 0;
    return mem_read(&v, a, 4) ? v : 0;
}
uint8_t rd8(uintptr_t a) {
    uint8_t v = 0;
    return mem_read(&v, a, 1) ? v : 0;
}

/* ---- task execution (runs on the main thread) --------------------------- */
void* get_cmd(uintptr_t h) {
    if (h < 1 || h > MAX_CMDS) return NULL;
    pthread_mutex_lock(&g_cmd_mu);
    void* p = g_cmds[h - 1];
    pthread_mutex_unlock(&g_cmd_mu);
    return p;
}

static void exec_task(Task* t) {
    t->ok = 0;
    switch (t->type) {
    case T_INVOKE: {
        uintptr_t (*fn)(uintptr_t, uintptr_t, uintptr_t, uintptr_t) =
            (uintptr_t (*)(uintptr_t, uintptr_t, uintptr_t, uintptr_t))(g_base + t->a);
        t->ret = fn(t->b, t->c, t->d, t->e);
        t->ok = 1;
        break;
    }
    case T_NEW: {
        void* (*fn)(void) = (void* (*)(void))(g_base + t->a);
        void* cmd = fn();
        int slot = -1;
        if (cmd) {
            pthread_mutex_lock(&g_cmd_mu);
            for (int i = 0; i < MAX_CMDS; i++)
                if (!g_cmds[i]) { g_cmds[i] = cmd; slot = i; break; }
            pthread_mutex_unlock(&g_cmd_mu);
        }
        t->ret = slot >= 0 ? (uintptr_t)(slot + 1) : 0;
        t->ok = slot >= 0;
        break;
    }
    case T_SET: {
        void* cmd = get_cmd(t->a);
        t->ok = cmd && mem_write((uintptr_t)cmd + t->off, t->data, t->len);
        break;
    }
    case T_SETSTR: {
        void* cmd = get_cmd(t->a);
        if (cmd) {
            void* (*assign)(void*, const char*) =
                (void* (*)(void*, const char*))(g_base + FN_CSTRING_ASSIGN);
            assign((void*)((uintptr_t)cmd + t->off), t->text);
            t->ok = 1;
        }
        break;
    }
    case T_VALID: {
        void* cmd = get_cmd(t->a);
        if (cmd && t->b) {
            unsigned char (*fn)(void*, void*) =
                (unsigned char (*)(void*, void*))(g_base + t->b);
            t->ret = (uintptr_t)(fn(cmd, NULL) ? 1 : 0);
            t->ok = 1;
        }
        break;
    }
    case T_VALIDR: {
        void* cmd = get_cmd(t->a);
        if (cmd && t->b) {
            void* scratch = malloc(0x80);
            if (scratch) {
                memset(scratch, 0, 0x80);
                void (*ctor)(void*, const char*) =
                    (void (*)(void*, const char*))(g_base + FN_CSTRING_CTOR_CHAR);
                ctor(scratch, "");
                unsigned char (*fn)(void*, void*) =
                    (unsigned char (*)(void*, void*))(g_base + t->b);
                t->ret = (uintptr_t)(fn(cmd, scratch) ? 1 : 0);
                /* libstdc++ std::string at scratch+0x10: data, size, SSO buffer */
                uint64_t data = rd64((uintptr_t)scratch + 0x10);
                uint64_t len = rd64((uintptr_t)scratch + 0x18);
                uintptr_t src = (data == (uintptr_t)scratch + 0x20) ? (uintptr_t)scratch + 0x20 : data;
                size_t n = (len > 0 && len < 220) ? (size_t)len : 0;
                if (n && src > 0x10000 && mem_read(t->text, src, n)) {
                    t->text[n] = 0;
                    for (size_t i = 0; i < n; i++)
                        if (t->text[i] == '\n' || t->text[i] == '\r') t->text[i] = ' ';
                } else {
                    t->text[0] = 0;
                }
                t->ok = 1;
            }
        }
        break;
    }
    case T_POST: {
        void* cmd = get_cmd(t->a);
        if (cmd) {
            void (*fn)(void*, int) = (void (*)(void*, int))(g_base + FN_POSTCOMMAND);
            fn(cmd, 0);  /* the engine owns the command from here */
            pthread_mutex_lock(&g_cmd_mu);
            g_cmds[t->a - 1] = NULL;
            pthread_mutex_unlock(&g_cmd_mu);
            t->ok = 1;
        }
        break;
    }
    case T_FREE: {
        void* cmd = get_cmd(t->a);
        if (cmd) {
            const char* freeit = getenv("LE_FREE_CMDS");
            if (freeit && freeit[0] == '1') {
                void** vt = *(void***)cmd;
                /* Itanium ABI: vtable[0] complete dtor, [1] deleting dtor */
                void (*del)(void*) = (void (*)(void*))vt[1];
                del(cmd);
            }  /* default: leak the unposted command; a destructor on a payload we touched is
                the one way a validation probe can corrupt the engine heap */
            pthread_mutex_lock(&g_cmd_mu);
            g_cmds[t->a - 1] = NULL;
            pthread_mutex_unlock(&g_cmd_mu);
            t->ok = 1;
        }
        break;
    }
    case T_CALLBACK: {
        int (*fn)(void*) = (int (*)(void*))t->a;
        void* arg = (void*)t->b;
        t->ret = (uintptr_t)(fn ? fn(arg) : 0);
        t->ok = 1;
        break;
    }
    }
}

static void drain_tasks(void) {
    Task* list;
    pthread_mutex_lock(&g_task_mu);
    list = g_q_head;
    g_q_head = g_q_tail = NULL;
    g_q_count = 0;
    pthread_mutex_unlock(&g_task_mu);
    while (list) {
        Task* nxt = list->next;
        g_in_call = 1;
        int j = sigsetjmp(g_call_jmp, 1);
        if (j == 0) exec_task(list);
        else list->ok = 0;
        g_in_call = 0;
        pthread_mutex_lock(&g_task_mu);
        list->done = 1;
        pthread_cond_broadcast(&g_task_cv);
        pthread_mutex_unlock(&g_task_mu);
        g_drained++;
        list = nxt;
    }
}

/* Runs queued engine work when the main thread passes a heartbeat. */
int on_main_thread(void) {
    return g_main_tid_set && pthread_equal(pthread_self(), g_main_tid);
}

/* Hands a pending new-game empire design to the local human once the front end has
 * set its launch flag (CFrontEndIdler+0x218). Runs on the main thread in heartbeat. */
static void poll_pending_design(void) {
    uintptr_t d = g_pending_design;
    if (!d || g_in_call || g_base == 0) return;
    uintptr_t fe = 0, gs = 0;
    if (!mem_read(&fe, g_base + FRONTEND_RVA, sizeof fe) || fe < 0x10000) return;
    unsigned char launch = 0;
    if (!mem_read(&launch, fe + FRONTEND_LAUNCH_OFF, 1) || !launch) return;
    if (!mem_read(&gs, g_base + GS_RVA, sizeof gs) || gs < 0x10000) return;
    g_pending_design = 0;
    g_in_call = 1;
    int j = sigsetjmp(g_call_jmp, 1);
    if (j == 0) {
        uintptr_t (*access_local_human)(uintptr_t) = (void*)(g_base + FN_ACCESS_LOCAL_HUMAN);
        void (*set_design)(uintptr_t, uintptr_t) = (void*)(g_base + FN_HUMAN_SET_DESIGN);
        uintptr_t human = access_local_human(gs);
        if (human) set_design(human, d);
        lg("[le_obs] newgame design 0x%lx -> human 0x%lx\n",
           (unsigned long)d, (unsigned long)human);
    } else {
        lg("[le_obs] newgame design handoff faulted (design 0x%lx)\n", (unsigned long)d);
    }
    g_in_call = 0;
}

static void heartbeat(void) {
    if (!on_main_thread()) return;
    g_heartbeats++;
    /* Publish engine loop iterations for the Engine API confirmation barrier. */
    if (g_pace_stub) {
        uint64_t cur = *(volatile uint64_t*)(g_pace_stub + 0x58);
        if (cur != g_frame_tick_seen) {
            g_frame_tick_seen = cur;
            pthread_mutex_lock(&g_frame_mu);
            g_frame_tick_val = cur;
            pthread_cond_broadcast(&g_frame_cv);
            pthread_mutex_unlock(&g_frame_mu);
        }
    }
    if (g_pace_auto && g_pace_stub) {
        /* Adaptive pacing: sleep only while paused. Unpaused simulation advances with
         * in-frame time, so pacing would directly cut training throughput.
         * While the stub is actually sleeping, update every heartbeat so unpausing clears
         * the sleep within one frame (checking every 64 heartbeats stalled ~6s at 10fps);
         * while running unpaused, 64-heartbeat checks are enough to notice a pause. */
        uint32_t sleeping = 0;
        memcpy(&sleeping, g_pace_stub + 0x40, 4);
        if (sleeping || (g_heartbeats & 63u) == 0) {
            uintptr_t id = 0;
            int paused = 1;
            if (mem_read(&id, g_base + INGAME_RVA, sizeof id) && id > 0x10000) {
                unsigned char b = 1;
                if (mem_read(&b, id + 0x594, 1)) paused = b;
            }
            uint32_t flag = paused ? 1u : 0u;
            memcpy(g_pace_stub + 0x40, &flag, 4);
        }
    }
    if (!g_q_count && !g_pending_design) return;
    if (t_in_hook) return;
    t_in_hook = 1;
    if (g_pending_design) poll_pending_design();
    drain_tasks();
    t_in_hook = 0;
    g_hook_seen = 1;
}

/* CApplication::Run is a bare `SetCursor -> UpdateOneFrame -> repeat` loop with no sleep;
 * normally the GPU present paces it. When the render path is trimmed for headless, the loop
 * free-runs and burns a core. XQueryPointer is not called on this platform (WSL/d3d12), so
 * pacing hangs off clock_gettime() and poll() on the main thread, with hysteresis so several
 * calls in one loop iteration cause at most one sleep. */
static long long g_last_paced_ns;

static void pace_frame(void) {
    long ns = g_throttle_ns;
    if (ns <= 0) return;
    if (g_pace_stub_on) return;  /* per-iteration stub is doing the pacing */
    struct timespec now;
    syscall(SYS_clock_gettime, CLOCK_MONOTONIC, &now);
    long long now_ns = (long long)now.tv_sec * 1000000000LL + now.tv_nsec;
    if (now_ns - g_last_paced_ns < ns) return;
    struct timespec req = { (time_t)(ns / 1000000000L), (long)(ns % 1000000000L) };
    syscall(SYS_nanosleep, &req, NULL);
    g_last_paced_ns = now_ns + ns;
    g_paced++;
}

/* Frame heartbeats: the engine calls these on the main thread every frame. */
typedef int (*clock_gettime_fn)(clockid_t, struct timespec*);
typedef int (*poll_fn)(struct pollfd*, nfds_t, int);
typedef int (*xqp_fn)(void*, unsigned long, unsigned long*, unsigned long*, int*, int*,
                      int*, int*, unsigned*);

__attribute__((visibility("default")))
int clock_gettime(clockid_t id, struct timespec* ts) {
    static clock_gettime_fn real;
    if (!real) real = (clock_gettime_fn)dlsym(RTLD_NEXT, "clock_gettime");
    if (on_main_thread()) {
        g_hb_clk++;
        pace_frame();
    }
    heartbeat();
    if (!real) return (int)syscall(SYS_clock_gettime, id, ts);
    return real(id, ts);
}

__attribute__((visibility("default")))
int poll(struct pollfd* fds, nfds_t n, int timeout) {
    static poll_fn real;
    if (!real) real = (poll_fn)dlsym(RTLD_NEXT, "poll");
    if (on_main_thread()) {
        g_hb_poll++;
        if (timeout == 0) g_poll_zero++;
        else if (timeout > 0) g_poll_pos++;
        else g_poll_neg++;
        if (g_log_polls > 0) {
            g_log_polls--;
            lg("[le_obs] poll t=%d ra=%p\n", timeout, __builtin_return_address(0));
        }
        pace_frame();
    }
    heartbeat();
    if (!real) return (int)syscall(SYS_poll, fds, n, timeout);
    return real(fds, n, timeout);
}

int submit_task(Task* t, int timeout_ms) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += timeout_ms / 1000;
    ts.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) { ts.tv_sec++; ts.tv_nsec -= 1000000000L; }

    pthread_mutex_lock(&g_task_mu);
    t->done = 0;
    t->next = NULL;
    if (g_q_tail) g_q_tail->next = t; else g_q_head = t;
    g_q_tail = t;
    g_q_count++;
    while (!t->done) {
        if (pthread_cond_timedwait(&g_task_cv, &g_task_mu, &ts) == ETIMEDOUT) break;
    }
    int done = t->done;
    if (!done) {
        Task** pp = &g_q_head;
        Task* prev = NULL;
        while (*pp && *pp != t) { prev = *pp; pp = &(*pp)->next; }
        if (*pp == t) {
            *pp = t->next;
            if (!*pp) g_q_tail = prev;
            g_q_count--;
        }
    }
    pthread_mutex_unlock(&g_task_mu);
    return done ? 0 : -1;
}

/* ---- X11 frame heartbeat hooks ---- */
volatile int g_no_gl;

__attribute__((visibility("default")))
int XQueryPointer(void* dpy, unsigned long win, unsigned long* root, unsigned long* child,
                  int* rx, int* ry, int* wx, int* wy, unsigned* mask) {
    static xqp_fn real;
    if (!real) real = (xqp_fn)dlsym(RTLD_NEXT, "XQueryPointer");
    if (on_main_thread()) {
        g_hb_xqp++;
        pace_frame();
    }
    heartbeat();
    if (!real) return 0;
    return real(dpy, win, root, child, rx, ry, wx, wy, mask);
}

__attribute__((visibility("default")))
void* XGetImage(void* dpy, unsigned long drawable, int x, int y,
                unsigned int width, unsigned int height,
                unsigned long plane_mask, int format) {
    if (g_no_gl) return NULL;
    typedef void* (*fn_t)(void*, unsigned long, int, int, unsigned int, unsigned int,
                          unsigned long, int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "XGetImage");
    return real ? real(dpy, drawable, x, y, width, height, plane_mask, format) : NULL;
}

__attribute__((visibility("default")))
int XGetWindowAttributes(void* dpy, unsigned long win, void* attrs) {
    if (g_no_gl) return 0;
    typedef int (*fn_t)(void*, unsigned long, void*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "XGetWindowAttributes");
    return real ? real(dpy, win, attrs) : 0;
}

