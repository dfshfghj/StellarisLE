/* le_obs_perf.c -- stat cache and engine lookup/script hash hooks (LE_LOOKUP_HASH / LE_STATCACHE). */
#include "le_obs_internal.h"

/* ---- startup stat cache (perf startup_file_cache analogue) -------------
 * The engine's VFS asks "does this file exist" for thousands of script paths by walking each
 * path component with stat/lstat. Cache answers for files under the game directory (the game
 * dir is read-only while the engine runs). Disable with LE_STATCACHE=0 or `statcache 0`. */
#define STATC_BUCKETS 131072
typedef struct StatEntry {
    struct StatEntry* next;
    uint64_t hash;
    int ret;
    int err;
    int kind; /* 0 = stat, 1 = lstat */
    struct stat64 st;
    char path[];
} StatEntry;

static StatEntry** g_statc;
static pthread_mutex_t g_statc_mu = PTHREAD_MUTEX_INITIALIZER;
volatile int g_statc_on;
volatile unsigned long g_statc_hits, g_statc_miss, g_statc_store;
static char g_cwd[512];
typedef int (*stat64_fn_t)(const char*, struct stat64*);
static stat64_fn_t g_real_stat, g_real_stat64, g_real_lstat;

static int statc_eligible(const char* p) {
    if (!p || !*p) return 0;
    if (p[0] == '/') {
        size_t n = strlen(g_cwd);
        if (!n || strncmp(p, g_cwd, n) != 0 || p[n] != '/') return 0;
    } else if (p[0] == '.' && p[1] == '.') {
        return 0;
    }
    if (strstr(p, "/../")) return 0;
    return 1;
}

static uint64_t statc_hash(const char* p, int kind) {
    uint64_t h = 1469598103934665603ULL ^ (uint64_t)kind;
    for (; *p; p++) { h ^= (unsigned char)*p; h *= 1099511628211ULL; }
    return h;
}

static int statc_get(const char* path, int kind, void* out, size_t out_sz) {
    if (!g_statc_on || !statc_eligible(path)) return -2;
    uint64_t h = statc_hash(path, kind);
    int res = -2;
    pthread_mutex_lock(&g_statc_mu);
    if (g_statc) {
        for (StatEntry* e = g_statc[h & (STATC_BUCKETS - 1)]; e; e = e->next) {
            if (e->hash == h && e->kind == kind && strcmp(e->path, path) == 0) {
                res = e->ret;
                if (res == 0 && out) memcpy(out, &e->st, out_sz < sizeof(e->st) ? out_sz : sizeof(e->st));
                if (res != 0) errno = e->err;
                break;
            }
        }
    }
    pthread_mutex_unlock(&g_statc_mu);
    if (res != -2) g_statc_hits++; else g_statc_miss++;
    return res;
}

static void statc_put(const char* path, int kind, int ret, int err, const void* stp, size_t st_sz) {
    if (!g_statc_on || !statc_eligible(path)) return;
    uint64_t h = statc_hash(path, kind);
    size_t plen = strlen(path) + 1;
    StatEntry* e = (StatEntry*)malloc(sizeof(StatEntry) + plen);
    if (!e) return;
    memset(e, 0, sizeof *e);
    e->hash = h; e->ret = ret; e->err = err; e->kind = kind;
    if (ret == 0 && stp) memcpy(&e->st, stp, st_sz < sizeof(e->st) ? st_sz : sizeof(e->st));
    memcpy(e->path, path, plen);
    pthread_mutex_lock(&g_statc_mu);
    if (!g_statc) g_statc = (StatEntry**)calloc(STATC_BUCKETS, sizeof(StatEntry*));
    if (g_statc) {
        unsigned b = (unsigned)(h & (STATC_BUCKETS - 1));
        e->next = g_statc[b];
        g_statc[b] = e;
        e = NULL;
        g_statc_store++;
    }
    pthread_mutex_unlock(&g_statc_mu);
    free(e);
}

__attribute__((visibility("default")))
int stat(const char* path, struct stat* st) {
    if (g_statc_on) { int r = statc_get(path, 0, st, sizeof *st); if (r != -2) return r; }
    int r = g_real_stat ? g_real_stat(path, (struct stat64*)st)
                        : (int)syscall(SYS_newfstatat, AT_FDCWD, path, st, 0);
    int e = errno;
    if (g_statc_on) statc_put(path, 0, r, r ? e : 0, st, sizeof *st);
    if (r) errno = e;
    return r;
}

__attribute__((visibility("default")))
int stat64(const char* path, struct stat64* st) {
    if (g_statc_on) { int r = statc_get(path, 0, st, sizeof *st); if (r != -2) return r; }
    int r = g_real_stat64 ? g_real_stat64(path, st)
                          : (int)syscall(SYS_newfstatat, AT_FDCWD, path, st, 0);
    int e = errno;
    if (g_statc_on) statc_put(path, 0, r, r ? e : 0, st, sizeof *st);
    if (r) errno = e;
    return r;
}

__attribute__((visibility("default")))
int lstat(const char* path, struct stat* st) {
    if (g_statc_on) { int r = statc_get(path, 1, st, sizeof *st); if (r != -2) return r; }
    int r = g_real_lstat ? g_real_lstat(path, (struct stat64*)st)
                         : (int)syscall(SYS_newfstatat, AT_FDCWD, path, st, AT_SYMLINK_NOFOLLOW);
    int e = errno;
    if (g_statc_on) statc_put(path, 1, r, r ? e : 0, st, sizeof *st);
    if (r) errno = e;
    return r;
}

/* ---- perf "lookup_hash" port: CModifier::TryAddDynamicModifier scan ----
 * The engine linearly scans CPdxModifier's _Definitions array (token at +0x90, stride 0xB0)
 * for every generated modifier (ship sizes, jobs, buildings...). Replace with a hash index
 * over the same append-only array, answering the same first index._ */
#define DEF_DATA_RVA   0x5448538UL
#define DEF_COUNT_RVA  0x5448544UL
#define TRYADD_SITE_RVA 0x1D9DC23UL
#define TRYADD_FOUND_RVA 0x1D9DC8CUL
#define TRYADD_NONE_RVA 0x1D9DD36UL
#define DEF_STRIDE 0xB0
#define DEF_TOKEN_OFF 0x90

typedef struct ModEnt { int32_t token; int32_t idx; } ModEnt;
static ModEnt* g_modmap;
static size_t g_modmap_cap;
static const unsigned char* g_modmap_data;
static int g_modmap_n;
static pthread_mutex_t g_mod_mu = PTHREAD_MUTEX_INITIALIZER;
static volatile int g_modhash_on;
volatile unsigned long g_modhash_hits, g_modhash_miss, g_modhash_rebuild;
static volatile int32_t g_modhook_res;
int g_modhash_installed;

static uint32_t mod_tok_hash(int32_t t) {
    uint32_t x = (uint32_t)t;
    x ^= x >> 16; x *= 0x7feb352du; x ^= x >> 15; x *= 0x846ca68bu; x ^= x >> 16;
    return x;
}

static void modmap_put(ModEnt* map, size_t cap, int32_t tok, int32_t idx) {
    size_t mask = cap - 1, p = mod_tok_hash(tok) & mask;
    while (map[p].idx >= 0) {
        if (map[p].token == tok) return;
        p = (p + 1) & mask;
    }
    map[p].token = tok;
    map[p].idx = idx;
}

static int modhash_scan(const unsigned char* data, int count, int32_t token) {
    for (int i = 0; i < count; i++)
        if (*(const int32_t*)(data + (size_t)i * DEF_STRIDE + DEF_TOKEN_OFF) == token) return i;
    return -1;
}

static int modhash_find(int32_t token) {
    const unsigned char* data = *(const unsigned char* const*)(g_base + DEF_DATA_RVA);
    int count = *(const int32_t*)(g_base + DEF_COUNT_RVA);
    if (count <= 0 || !data) return -1;
    for (int round = 0; round < 3; round++) {
        pthread_mutex_lock(&g_mod_mu);
        if (g_modhash_on) {
            if (g_modmap_data != data || g_modmap_n > count) {
                free(g_modmap);
                g_modmap = NULL;
                g_modmap_cap = 0;
                g_modmap_data = data;
                g_modmap_n = 0;
                g_modhash_rebuild++;
            }
            if ((size_t)count * 2 > g_modmap_cap) {
                size_t cap = g_modmap_cap ? g_modmap_cap : 1024;
                while (cap < (size_t)count * 2) cap <<= 1;
                ModEnt* nm = (ModEnt*)malloc(cap * sizeof(ModEnt));
                if (nm) {
                    for (size_t i = 0; i < cap; i++) nm[i].idx = -1;
                    for (size_t i = 0; i < g_modmap_cap; i++)
                        if (g_modmap[i].idx >= 0) modmap_put(nm, cap, g_modmap[i].token, g_modmap[i].idx);
                    free(g_modmap);
                    g_modmap = nm;
                    g_modmap_cap = cap;
                    g_modmap_data = data;
                }
            }
            if (g_modmap && g_modmap_cap) {
                int from = g_modmap_n;
                for (int i = from; i < count; i++)
                    modmap_put(g_modmap, g_modmap_cap,
                               *(const int32_t*)(data + (size_t)i * DEF_STRIDE + DEF_TOKEN_OFF), i);
                g_modmap_n = count;
                size_t mask = g_modmap_cap - 1, p = mod_tok_hash(token) & mask;
                int res = -1, stale = 0;
                while (g_modmap[p].idx >= 0) {
                    if (g_modmap[p].token == token) {
                        int idx = g_modmap[p].idx;
                        if (idx < count &&
                            *(const int32_t*)(data + (size_t)idx * DEF_STRIDE + DEF_TOKEN_OFF) == token)
                            res = idx;
                        else
                            stale = 1;
                        break;
                    }
                    p = (p + 1) & mask;
                }
                if (stale) {
                    /* element changed under the index: rebuild from scratch and retry */
                    g_modmap_data = NULL;
                    pthread_mutex_unlock(&g_mod_mu);
                    continue;
                }
                if (res >= 0) g_modhash_hits++; else g_modhash_miss++;
                pthread_mutex_unlock(&g_mod_mu);
                return res;
            }
        }
        pthread_mutex_unlock(&g_mod_mu);
        break;
    }
    return modhash_scan(data, count, token);
}

static int32_t modhook_helper(int32_t token) { return modhash_find(token); }

static int install_modhash_hook(void) {
    const uintptr_t site = g_base + TRYADD_SITE_RVA;
    const unsigned char expect[5] = { 0x44, 0x8b, 0x35, 0x1a, 0xa9 };
    if (memcmp((void*)site, expect, 5) != 0) {
        lg("[le_obs] modhash: site bytes differ\n");
        return 0;
    }
    long page = sysconf(_SC_PAGESIZE);
    uintptr_t cands[6] = { g_base + 0x20000000UL, g_base + 0x10000000UL, g_base + 0x8000000UL,
                           g_base + 0x4000000UL, g_base > 0x4000000UL ? g_base - 0x4000000UL : 0,
                           g_base > 0x8000000UL ? g_base - 0x8000000UL : 0 };
    void* pg = MAP_FAILED;
    for (int i = 0; i < 6 && cands[i]; i++) {
        pg = mmap((void*)cands[i], (size_t)page, PROT_READ | PROT_WRITE | PROT_EXEC,
                  MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
        if (pg != MAP_FAILED) break;
    }
    if (pg == MAP_FAILED) return 0;
    unsigned char* s = (unsigned char*)pg;
    size_t n = 0;
#define EMIT(...) do { static const unsigned char _b[] = { __VA_ARGS__ }; memcpy(s + n, _b, sizeof _b); n += sizeof _b; } while (0)
#define EMIT_IMM64(v) do { uint64_t _v = (uint64_t)(v); memcpy(s + n, &_v, 8); n += 8; } while (0)
    /* push rax,rcx,rdx,rsi,rdi,r8,r9,r10,r11 */
    EMIT(0x50);
    EMIT(0x51);
    EMIT(0x52);
    EMIT(0x56);
    EMIT(0x57);
    EMIT(0x41, 0x50);
    EMIT(0x41, 0x51);
    EMIT(0x41, 0x52);
    EMIT(0x41, 0x53);
    EMIT(0x48, 0x83, 0xEC, 0x08);            /* sub rsp,8 (keep 16B alignment) */
    EMIT(0x44, 0x89, 0xE7);                  /* mov edi, r12d */
    EMIT(0x48, 0xB8); EMIT_IMM64(&modhook_helper);
    EMIT(0xFF, 0xD0);                        /* call rax */
    EMIT(0x49, 0xBB); EMIT_IMM64(&g_modhook_res);
    EMIT(0x41, 0x89, 0x03);                  /* mov [r11], eax */
    EMIT(0x48, 0x83, 0xC4, 0x08);
    EMIT(0x41, 0x5B);
    EMIT(0x41, 0x5A);
    EMIT(0x41, 0x59);
    EMIT(0x41, 0x58);
    EMIT(0x5F);
    EMIT(0x5E);
    EMIT(0x5A);
    EMIT(0x59);
    EMIT(0x58);
    EMIT(0x49, 0xBB); EMIT_IMM64(&g_modhook_res);
    EMIT(0x41, 0x8B, 0x03);                  /* mov eax, [r11] */
    EMIT(0x85, 0xC0);                        /* test eax,eax */
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + DEF_COUNT_RVA);
    EMIT(0x45, 0x8B, 0x33);                  /* mov r14d, [r11]  (replaces skipped prologue load) */
    size_t js_at = n;
    EMIT(0x78, 0x00);                        /* js none (patched below) */
    /* found: ecx = eax+1; rax = definitions data; jmp found */
    EMIT(0x89, 0xC1);
    EMIT(0x83, 0xC1, 0x01);
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + DEF_DATA_RVA);
    EMIT(0x49, 0x8B, 0x03);                  /* mov rax, [r11] */
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + TRYADD_FOUND_RVA);
    EMIT(0x41, 0xFF, 0xE3);                  /* jmp r11 */
    size_t none_at = n;
    /* none: rcx = count, flags ZF=1 (cmp equal); jmp none */
    EMIT(0x44, 0x89, 0xF1);                  /* mov ecx, r14d */
    EMIT(0x48, 0x39, 0xC9);                  /* cmp rcx, rcx */
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + TRYADD_NONE_RVA);
    EMIT(0x41, 0xFF, 0xE3);
#undef EMIT
#undef EMIT_IMM64
    s[js_at + 1] = (unsigned char)((long)(none_at - (js_at + 2)));
    /* patch site: jmp rel32 to stub */
    int64_t rel = (int64_t)((uintptr_t)s - (site + 5));
    if (rel < INT32_MIN || rel > INT32_MAX) { munmap(pg, (size_t)page); return 0; }
    unsigned char jmp[5] = { 0xE9, (unsigned char)rel, (unsigned char)(rel >> 8),
                             (unsigned char)(rel >> 16), (unsigned char)(rel >> 24) };
    if (!patch_mem(site, jmp, 5)) { munmap(pg, (size_t)page); return 0; }
    lg("[le_obs] modhash hook installed stub=%p\n", (void*)s);
    g_modhash_installed = 1;
    return 1;
}

static int install_modhash_hook_read(void) {
    const uintptr_t site = g_base + 0x1A3B023UL; /* CPdxModifier::TryReadMember scan */
    const unsigned char expect[5] = { 0x8b, 0x05, 0x1b, 0xd5, 0xa0 };
    if (memcmp((void*)site, expect, 5) != 0) {
        lg("[le_obs] modhash read: site bytes differ\n");
        return 0;
    }
    long page = sysconf(_SC_PAGESIZE);
    uintptr_t cands[6] = { g_base + 0x30000000UL, g_base + 0x28000000UL, g_base + 0x18000000UL,
                           g_base + 0xC000000UL, g_base > 0xC000000UL ? g_base - 0xC000000UL : 0,
                           g_base > 0x18000000UL ? g_base - 0x18000000UL : 0 };
    void* pg = MAP_FAILED;
    for (int i = 0; i < 6 && cands[i]; i++) {
        pg = mmap((void*)cands[i], (size_t)page, PROT_READ | PROT_WRITE | PROT_EXEC,
                  MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
        if (pg != MAP_FAILED) break;
    }
    if (pg == MAP_FAILED) return 0;
    unsigned char* s = (unsigned char*)pg;
    size_t n = 0;
#define EMIT(...) do { static const unsigned char _b[] = { __VA_ARGS__ }; memcpy(s + n, _b, sizeof _b); n += sizeof _b; } while (0)
#define EMIT_IMM64(v) do { uint64_t _v = (uint64_t)(v); memcpy(s + n, &_v, 8); n += 8; } while (0)
    EMIT(0x50);
    EMIT(0x51);
    EMIT(0x52);
    EMIT(0x56);
    EMIT(0x57);
    EMIT(0x41, 0x50);
    EMIT(0x41, 0x51);
    EMIT(0x41, 0x52);
    EMIT(0x41, 0x53);
    EMIT(0x48, 0x83, 0xEC, 0x08);
    EMIT(0x89, 0xD7);                        /* mov edi, edx */
    EMIT(0x48, 0xB8); EMIT_IMM64(&modhook_helper);
    EMIT(0xFF, 0xD0);
    EMIT(0x49, 0xBB); EMIT_IMM64(&g_modhook_res);
    EMIT(0x41, 0x89, 0x03);
    EMIT(0x48, 0x83, 0xC4, 0x08);
    EMIT(0x41, 0x5B);
    EMIT(0x41, 0x5A);
    EMIT(0x41, 0x59);
    EMIT(0x41, 0x58);
    EMIT(0x5F);
    EMIT(0x5E);
    EMIT(0x5A);
    EMIT(0x59);
    EMIT(0x58);
    EMIT(0x49, 0xBB); EMIT_IMM64(&g_modhook_res);
    EMIT(0x41, 0x8B, 0x03);                  /* mov eax, [r11] */
    EMIT(0x85, 0xC0);
    EMIT(0x78, 0x13);                        /* js none (displacement recomputed below) */
    /* found: r13d=1; rbp=idx; jmp 0x1a3b086 */
    EMIT(0x41, 0xBD, 0x01, 0x00, 0x00, 0x00);/* mov r13d,1 */
    EMIT(0x89, 0xC5);                        /* mov ebp,eax */
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + 0x1A3B086UL);
    EMIT(0x41, 0xFF, 0xE3);
    size_t none_at = n;
    /* none: r13d=0; jmp return 0x1a3b181 */
    EMIT(0x45, 0x31, 0xED);                  /* xor r13d,r13d */
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + 0x1A3B181UL);
    EMIT(0x41, 0xFF, 0xE3);
#undef EMIT
#undef EMIT_IMM64
    size_t js_at = 0;
    for (size_t i = 0; i + 2 < n; i++)
        if (s[i] == 0x85 && s[i + 1] == 0xC0 && s[i + 2] == 0x78) { js_at = i + 2; break; }
    if (!js_at) { munmap(pg, (size_t)page); return 0; }
    s[js_at + 1] = (unsigned char)((long)(none_at - (js_at + 2)));
    int64_t rel = (int64_t)((uintptr_t)s - (site + 5));
    if (rel < INT32_MIN || rel > INT32_MAX) { munmap(pg, (size_t)page); return 0; }
    unsigned char jmp[5] = { 0xE9, (unsigned char)rel, (unsigned char)(rel >> 8),
                             (unsigned char)(rel >> 16), (unsigned char)(rel >> 24) };
    if (!patch_mem(site, jmp, 5)) { munmap(pg, (size_t)page); return 0; }
    lg("[le_obs] modhash read hook installed stub=%p\n", (void*)s);
    return 1;
}

/* ---- perf startup_script_reader / lookup_hash: fast script lookups ----
 * Linux 4.5.2 layouts:
 *   CString: data ptr +0x10, size +0x18, capacity/local buffer +0x20 (local buf = this+0x20)
 *   CPdxArray: data +0x8, count +0x14
 *   CPdxArray<pair<CString,CString>> stride 0x60; SArgumentData stride 0x68, start +0x30, end +0x34
 * Every detour keeps the engine path reachable as a fallback (trampoline replaying the
 * overwritten prologue bytes) and LE_SCRIPT_VERIFY=1 runs both and counts differences. */
static volatile int g_script_verify;
volatile unsigned long g_script_mismatch;

void* near_alloc(size_t sz) {
    long page = sysconf(_SC_PAGESIZE);
    if (sz < (size_t)page) sz = (size_t)page;
    uintptr_t offs[] = {
        0x3f000000UL, 0x3e000000UL, 0x3d000000UL, 0x3c000000UL, 0x3b000000UL,
        0x3a000000UL, 0x39000000UL, 0x38000000UL, 0x37000000UL, 0x36000000UL,
        0x35000000UL, 0x34000000UL, 0x33000000UL, 0x32000000UL, 0x31000000UL,
        0x30000000UL, 0x2f000000UL, 0x2e000000UL, 0x2d000000UL, 0x2c000000UL,
        0x2b000000UL, 0x2a000000UL, 0x29000000UL, 0x28000000UL, 0x27000000UL,
        0x26000000UL, 0x25000000UL, 0x24000000UL, 0x23000000UL, 0x22000000UL,
        0x21000000UL, 0x20000000UL, 0x19000000UL, 0x14000000UL, 0x10000000UL,
        0x0c000000UL, 0x08000000UL, 0x04000000UL
    };
    for (size_t i = 0; i < sizeof offs / sizeof offs[0]; i++) {
        uintptr_t a = g_base + offs[i];
        if (a < 0x10000) continue;
        void* p = mmap((void*)a, sz, PROT_READ | PROT_WRITE | PROT_EXEC,
                       MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
        if (p != MAP_FAILED) return p;
    }
    uintptr_t negoffs[] = { 0x4000000UL, 0x8000000UL, 0xc000000UL, 0x10000000UL };
    for (size_t i = 0; i < sizeof negoffs / sizeof negoffs[0]; i++) {
        if (g_base <= negoffs[i] + 0x10000) continue;
        void* p = mmap((void*)(g_base - negoffs[i]), sz, PROT_READ | PROT_WRITE | PROT_EXEC,
                       MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
        if (p != MAP_FAILED) return p;
    }
    return NULL;
}

static int patch_jmp_rel32(uintptr_t site, void* target) {
    int64_t rel = (int64_t)((uintptr_t)target - (site + 5));
    if (rel < INT32_MIN || rel > INT32_MAX) return 0;
    unsigned char jmp[5] = { 0xE9, (unsigned char)rel, (unsigned char)(rel >> 8),
                             (unsigned char)(rel >> 16), (unsigned char)(rel >> 24) };
    return patch_mem(site, jmp, 5);
}

/* Stub in a near page: mov rax, target; jmp rax */
void emit_tail_stub(unsigned char* p, void* target) {
    p[0] = 0x48; p[1] = 0xB8;
    uint64_t t = (uint64_t)(uintptr_t)target;
    memcpy(p + 2, &t, 8);
    p[10] = 0xFF; p[11] = 0xE0;
}

/* Trampoline for a 5-byte prologue detour: replay the saved entry bytes, then jmp to site+5 */
static void* make_entry_tramp(unsigned char* p, uintptr_t site, const unsigned char* orig5) {
    memcpy(p, orig5, 5);
    p[5] = 0x48; p[6] = 0xB8;
    uint64_t t = (uint64_t)(site + 5);
    memcpy(p + 7, &t, 8);
    p[15] = 0xFF; p[16] = 0xE0;
    return p;
}

/* Entry detour for a 5- or 6-byte instruction-aligned prologue (the extra byte is a NOP). */
int install_entry_hook(uintptr_t site, const unsigned char* expect, size_t len, void* detour,
                              void** trampoline, const char* name) {
    if (len < 5 || len > 16) return 0;
    if (memcmp((void*)site, expect, len) != 0) {
        lg("[le_obs] %s: site bytes differ\n", name);
        return 0;
    }
    unsigned char* pg = (unsigned char*)near_alloc(4096);
    if (!pg) return 0;
    emit_tail_stub(pg, detour);
    unsigned char* tp = pg + 32;
    memcpy(tp, expect, len);
    tp[len] = 0x48;
    tp[len + 1] = 0xB8;
    uint64_t t = (uint64_t)(site + len);
    memcpy(tp + len + 2, &t, 8);
    tp[len + 10] = 0xFF;
    tp[len + 11] = 0xE0;
    *trampoline = tp;
    int64_t rel = (int64_t)((uintptr_t)pg - (site + 5));
    if (rel < INT32_MIN || rel > INT32_MAX) return 0;
    unsigned char code[16];
    memset(code, 0x90, sizeof code);
    code[0] = 0xE9;
    code[1] = (unsigned char)rel;
    code[2] = (unsigned char)(rel >> 8);
    code[3] = (unsigned char)(rel >> 16);
    code[4] = (unsigned char)(rel >> 24);
    code[5] = 0x90;
    if (!patch_mem(site, code, len)) return 0;
    lg("[le_obs] %s hook installed tramp=%p\n", name, (void*)tp);
    return 1;
}

static uint64_t mem_hash(const void* p, size_t n) {
    uint64_t h = 1469598103934665603ULL;
    const unsigned char* b = (const unsigned char*)p;
    for (size_t i = 0; i < n; i++) { h ^= b[i]; h *= 1099511628211ULL; }
    h ^= n * 1099511628211ULL;
    return h ? h : 1;
}

typedef struct KeyEnt { uint64_t h; int32_t idx; } KeyEnt;
static void key_put(KeyEnt* map, size_t cap, uint64_t h, int32_t idx) {
    size_t mask = cap - 1, p = (size_t)h & mask;
    while (map[p].idx >= 0) p = (p + 1) & mask;
    map[p].h = h;
    map[p].idx = idx;
}

static inline const char* cs_data(const void* c) { return *(const char* const*)((const char*)c + 0x10); }
static inline size_t cs_size(const void* c) { return *(const size_t*)((const char*)c + 0x18); }

typedef void (*FnStrReplace5)(void* cstr, size_t pos, size_t len, const char* s, size_t n);
static FnStrReplace5 g_cstr_replace;
typedef void (*FnStrDealloc)(void* alloc, char* p, size_t n);
static FnStrDealloc g_cstr_dealloc;
typedef void (*FnCstrCtorC)(void* out, const char* s);
static FnCstrCtorC g_cstr_ctor_c;
typedef void (*FnGetArgValue)(void* out, const void* arguments, const void* places, const void* place);
static FnGetArgValue g_get_arg;
typedef void (*FnLexerSetSize)(void* array, int size);
static FnLexerSetSize g_lex_setsize;
typedef void* (*FnFindCString)(const void*, const void*);

static int ensure_buf(char** p, size_t* cap, size_t need) {
    if (need <= *cap) return 1;
    size_t nc = *cap ? *cap : 1024;
    while (nc < need) {
        if (nc > ((size_t)-1) / 2) return 0;
        nc <<= 1;
    }
    char* q = (char*)realloc(*p, nc);
    if (!q) return 0;
    *p = q;
    *cap = nc;
    return 1;
}

static void cstr_tmp_free(void* c) {
    const char* d = cs_data(c);
    if (d && d != (const char*)c + 0x20 && g_cstr_dealloc) {
        size_t cap = *(const size_t*)((const char*)c + 0x20);
        g_cstr_dealloc(c, (char*)d, cap + 1);
    }
}

static unsigned char* cstr_tmp_new(const char* s) {
    unsigned char* b = (unsigned char*)malloc(0x40);
    if (!b) return NULL;
    memset(b, 0, 0x40);
    g_cstr_ctor_c(b, s);
    return b;
}

/* ---- CTraitDatabase::GetTrait (0x20F7220) hash
 * Linear scan over the trait pointer array (this+0x10, count this+0x1c); key at trait+0x148/+0x150. */
volatile unsigned long g_trait_hits, g_trait_miss, g_trait_rebuild, g_trait_engine;
volatile int g_trait_installed;
static FnFindCString g_trait_orig;
static KeyEnt* g_tmap;
static size_t g_tcap;
static const void* g_tarr;
static int g_tn;
static pthread_mutex_t g_tmu = PTHREAD_MUTEX_INITIALIZER;

static void* mod_get_trait(void* self, void* keyp) {
    const char* thr = (const char*)self;
    void** arr = *(void***)(thr + 0x10);
    int count = *(const int32_t*)(thr + 0x1c);
    void* nulltrait = *(void**)(g_base + 0x572d2d8UL);
    if (count <= 0 || !arr) return nulltrait;
    const char* kdata = cs_data(keyp);
    size_t klen = cs_size(keyp);
    uint64_t h = mem_hash(kdata, klen);
    void* res = NULL;
    int answered = 0;
    pthread_mutex_lock(&g_tmu);
    if (g_tarr != arr || g_tn > count) {
        free(g_tmap);
        g_tmap = NULL;
        g_tcap = 0;
        g_tarr = arr;
        g_tn = 0;
        g_trait_rebuild++;
    }
    if ((size_t)count * 2 > g_tcap) {
        size_t cap = g_tcap ? g_tcap : 1024;
        while (cap < (size_t)count * 2) cap <<= 1;
        KeyEnt* nm = (KeyEnt*)malloc(cap * sizeof(KeyEnt));
        if (nm) {
            for (size_t i = 0; i < cap; i++) nm[i].idx = -1;
            for (size_t i = 0; i < g_tcap; i++)
                if (g_tmap[i].idx >= 0) key_put(nm, cap, g_tmap[i].h, g_tmap[i].idx);
            free(g_tmap);
            g_tmap = nm;
            g_tcap = cap;
            g_tarr = arr;
        } else {
            pthread_mutex_unlock(&g_tmu);
            g_trait_engine++;
            if (g_trait_orig) return g_trait_orig(self, keyp);
            return nulltrait;
        }
    }
    if (g_tmap && g_tcap) {
        for (int i = g_tn; i < count; i++) {
            const char* t = (const char*)arr[i];
            const char* d = t ? *(const char* const*)(t + 0x148) : NULL;
            size_t l = t ? *(const size_t*)(t + 0x150) : 0;
            key_put(g_tmap, g_tcap, mem_hash(d, l), i);
        }
        g_tn = count;
        size_t mask = g_tcap - 1, p = (size_t)h & mask;
        int stale = 0;
        while (g_tmap[p].idx >= 0) {
            if (g_tmap[p].h == h) {
                int idx = g_tmap[p].idx;
                if (idx < count) {
                    const char* t = (const char*)arr[idx];
                    const char* d = t ? *(const char* const*)(t + 0x148) : NULL;
                    size_t l = t ? *(const size_t*)(t + 0x150) : 0;
                    if (l == klen && (klen == 0 || (d && memcmp(d, kdata, klen) == 0))) { res = (void*)t; answered = 1; break; }
                } else { stale = 1; break; }
            }
            p = (p + 1) & mask;
        }
        if (stale) {
            g_tarr = NULL;
            g_trait_rebuild++;
        } else {
            answered = 1;
            if (res) g_trait_hits++; else g_trait_miss++;
        }
    }
    pthread_mutex_unlock(&g_tmu);
    if (!answered) {
        g_trait_engine++;
        if (g_trait_orig) return g_trait_orig(self, keyp);
        return nulltrait;
    }
    void* mine = res ? res : nulltrait;
    if (g_script_verify && g_trait_orig) {
        void* eng = g_trait_orig(self, keyp);
        if (eng != mine) {
            g_script_mismatch++;
            if (g_script_mismatch <= 20)
                lg("[le_obs] trait verify mismatch mine=%p engine=%p\n", mine, eng);
        }
        return eng;
    }
    return mine;
}

static int install_trait_hash_hook(void) {
    uintptr_t site = g_base + 0x20F7220UL;
    static const unsigned char expect[5] = { 0x55, 0x41, 0x57, 0x41, 0x56 };
    if (memcmp((void*)site, expect, 5) != 0) {
        lg("[le_obs] trait hash: site bytes differ\n");
        return 0;
    }
    unsigned char* pg = (unsigned char*)near_alloc(4096);
    if (!pg) return 0;
    emit_tail_stub(pg, (void*)&mod_get_trait);
    g_trait_orig = (FnFindCString)make_entry_tramp(pg + 32, site, expect);
    if (!patch_jmp_rel32(site, pg)) return 0;
    lg("[le_obs] trait hash hook installed tramp=%p\n", (void*)g_trait_orig);
    g_trait_installed = 1;
    return 1;
}

/* ---- CStaticModifierDatabase::GetStaticModifier (0x1D9CDE0) hash
 * Array at this+0x3d0/count this+0x3dc; key at object+0x178/+0x180. */
volatile unsigned long g_sm_hits, g_sm_miss, g_sm_rebuild, g_sm_engine;
volatile int g_sm_installed;
static FnFindCString g_sm_orig;
static KeyEnt* g_smap;
static size_t g_smcap;
static const void* g_smarr;
static int g_smn;
static pthread_mutex_t g_smmu = PTHREAD_MUTEX_INITIALIZER;

static void* mod_get_static_modifier(void* self, void* keyp) {
    const char* db = (const char*)self;
    void** arr = *(void***)(db + 0x3d0);
    int count = *(const int32_t*)(db + 0x3dc);
    void* nullsm = *(void**)(g_base + 0x572cf60UL);
    if (count <= 0 || !arr) return nullsm;
    const char* kdata = cs_data(keyp);
    size_t klen = cs_size(keyp);
    uint64_t h = mem_hash(kdata, klen);
    void* res = NULL;
    int answered = 0;
    pthread_mutex_lock(&g_smmu);
    if (g_smarr != arr || g_smn > count) {
        free(g_smap);
        g_smap = NULL;
        g_smcap = 0;
        g_smarr = arr;
        g_smn = 0;
        g_sm_rebuild++;
    }
    if ((size_t)count * 2 > g_smcap) {
        size_t cap = g_smcap ? g_smcap : 1024;
        while (cap < (size_t)count * 2) cap <<= 1;
        KeyEnt* nm = (KeyEnt*)malloc(cap * sizeof(KeyEnt));
        if (nm) {
            for (size_t i = 0; i < cap; i++) nm[i].idx = -1;
            for (size_t i = 0; i < g_smcap; i++)
                if (g_smap[i].idx >= 0) key_put(nm, cap, g_smap[i].h, g_smap[i].idx);
            free(g_smap);
            g_smap = nm;
            g_smcap = cap;
            g_smarr = arr;
        } else {
            pthread_mutex_unlock(&g_smmu);
            g_sm_engine++;
            if (g_sm_orig) return g_sm_orig(self, keyp);
            return nullsm;
        }
    }
    if (g_smap && g_smcap) {
        for (int i = g_smn; i < count; i++) {
            const char* o = (const char*)arr[i];
            const char* d = o ? *(const char* const*)(o + 0x178) : NULL;
            size_t l = o ? *(const size_t*)(o + 0x180) : 0;
            key_put(g_smap, g_smcap, mem_hash(d, l), i);
        }
        g_smn = count;
        size_t mask = g_smcap - 1, p = (size_t)h & mask;
        int stale = 0;
        while (g_smap[p].idx >= 0) {
            if (g_smap[p].h == h) {
                int idx = g_smap[p].idx;
                if (idx < count) {
                    const char* o = (const char*)arr[idx];
                    const char* d = o ? *(const char* const*)(o + 0x178) : NULL;
                    size_t l = o ? *(const size_t*)(o + 0x180) : 0;
                    if (l == klen && (klen == 0 || (d && memcmp(d, kdata, klen) == 0))) { res = (void*)o; answered = 1; break; }
                } else { stale = 1; break; }
            }
            p = (p + 1) & mask;
        }
        if (stale) {
            g_smarr = NULL;
            g_sm_rebuild++;
        } else {
            answered = 1;
            if (res) g_sm_hits++; else g_sm_miss++;
        }
    }
    pthread_mutex_unlock(&g_smmu);
    if (!answered) {
        g_sm_engine++;
        if (g_sm_orig) return g_sm_orig(self, keyp);
        return nullsm;
    }
    void* mine = res ? res : nullsm;
    if (g_script_verify && g_sm_orig) {
        void* eng = g_sm_orig(self, keyp);
        if (eng != mine) {
            g_script_mismatch++;
            if (g_script_mismatch <= 20)
                lg("[le_obs] static modifier verify mismatch mine=%p engine=%p\n", mine, eng);
        }
        return eng;
    }
    return mine;
}

static int install_static_mod_hash_hook(void) {
    uintptr_t site = g_base + 0x1D9CDE0UL;
    static const unsigned char expect[5] = { 0x55, 0x41, 0x57, 0x41, 0x56 };
    if (memcmp((void*)site, expect, 5) != 0) {
        lg("[le_obs] static modifier hash: site bytes differ\n");
        return 0;
    }
    unsigned char* pg = (unsigned char*)near_alloc(4096);
    if (!pg) return 0;
    emit_tail_stub(pg, (void*)&mod_get_static_modifier);
    g_sm_orig = (FnFindCString)make_entry_tramp(pg + 32, site, expect);
    if (!patch_jmp_rel32(site, pg)) return 0;
    lg("[le_obs] static modifier hash hook installed tramp=%p\n", (void*)g_sm_orig);
    g_sm_installed = 1;
    return 1;
}

/* ---- CMetaScriptTemplate::ProcessSourceForArguments (0x1D791B0) one pass ---- */
volatile unsigned long g_args_calls, g_args_places, g_args_bytes, g_args_engine;
volatile int g_args_installed;
typedef void (*FnProcessArgs)(void*, const void*, const void*);
static FnProcessArgs g_process_orig;
static __thread size_t* g_av_off;
static __thread size_t* g_av_len;
static __thread size_t g_av_ent_cap;
static __thread char* g_av_buf;
static __thread size_t g_av_buf_cap, g_av_used;
static __thread char* g_args_out;
static __thread size_t g_args_out_cap;

static void args_fallback(void* source, const void* arguments, const void* places) {
    g_args_engine++;
    if (g_process_orig) g_process_orig(source, arguments, places);
}

static void mod_process_args(void* source, const void* arguments, const void* places) {
    if (!source || !places) return args_fallback(source, arguments, places);
    int n = *(const int32_t*)((const char*)places + 0x14);
    if (n <= 0) return args_fallback(source, arguments, places);
    const char* sdata = cs_data(source);
    size_t slen = cs_size(source);
    const char* pdata = *(const char* const*)((const char*)places + 0x8);
    int ok = sdata != NULL && pdata != NULL && arguments != NULL && slen <= 0x7fffffffUL &&
             (slen == 0 || memchr(sdata, 0, slen) == NULL);
    size_t reach = 0;
    for (int i = 0; ok && i < n; i++) {
        const char* pl = pdata + (size_t)i * 0x68;
        int32_t st = *(const int32_t*)(pl + 0x30);
        int32_t en = *(const int32_t*)(pl + 0x34);
        if (st < 0 || en < st || (size_t)en > slen || (size_t)st < reach) { ok = 0; break; }
        reach = (size_t)en;
    }
    if (!ok || !g_get_arg || !g_cstr_replace) return args_fallback(source, arguments, places);
    if ((size_t)n > g_av_ent_cap) {
        size_t nc = g_av_ent_cap ? g_av_ent_cap : 64;
        while (nc < (size_t)n) nc <<= 1;
        size_t* no = (size_t*)realloc(g_av_off, nc * sizeof(size_t));
        if (!no) return args_fallback(source, arguments, places);
        g_av_off = no;
        size_t* nl = (size_t*)realloc(g_av_len, nc * sizeof(size_t));
        if (!nl) return args_fallback(source, arguments, places);
        g_av_len = nl;
        g_av_ent_cap = nc;
    }
    g_av_used = 0;
    for (int i = n - 1; i >= 0; i--) {
        unsigned char tmp[0x40] __attribute__((aligned(16)));
        memset(tmp, 0, sizeof tmp);
        const char* pl = pdata + (size_t)i * 0x68;
        g_get_arg(tmp, arguments, places, pl);
        const char* vd = cs_data(tmp);
        size_t vl = cs_size(tmp);
        int vbad = !vd || vl > 0x7fffffffUL || (vl && memchr(vd, 0, vl) != NULL);
        if (!vbad) {
            if (!ensure_buf(&g_av_buf, &g_av_buf_cap, g_av_used + vl + 1)) vbad = 1;
            else {
                memcpy(g_av_buf + g_av_used, vd, vl);
                g_av_off[i] = g_av_used;
                g_av_len[i] = vl;
                g_av_used += vl;
            }
        }
        if (vd && vd != (const char*)tmp + 0x20 && g_cstr_dealloc) {
            size_t cap = *(const size_t*)(tmp + 0x20);
            g_cstr_dealloc(tmp, (char*)vd, cap + 1);
        }
        if (vbad) return args_fallback(source, arguments, places);
    }
    size_t total = slen;
    for (int i = 0; i < n && ok; i++) {
        const char* pl = pdata + (size_t)i * 0x68;
        int32_t st = *(const int32_t*)(pl + 0x30);
        int32_t en = *(const int32_t*)(pl + 0x34);
        size_t gap = (size_t)(en - st);
        if (total < gap) { ok = 0; break; }
        total -= gap;
        if (total > ((size_t)-1) - g_av_len[i]) { ok = 0; break; }
        total += g_av_len[i];
    }
    if (!ok || !ensure_buf(&g_args_out, &g_args_out_cap, total + 1)) return args_fallback(source, arguments, places);
    size_t at = 0, o = 0;
    for (int i = 0; i < n; i++) {
        const char* pl = pdata + (size_t)i * 0x68;
        int32_t st = *(const int32_t*)(pl + 0x30);
        int32_t en = *(const int32_t*)(pl + 0x34);
        size_t seg = (size_t)st - at;
        memcpy(g_args_out + o, sdata + at, seg); o += seg;
        memcpy(g_args_out + o, g_av_buf + g_av_off[i], g_av_len[i]); o += g_av_len[i];
        at = (size_t)en;
    }
    memcpy(g_args_out + o, sdata + at, slen - at); o += slen - at;
    if (g_script_verify && g_process_orig && g_cstr_ctor_c) {
        unsigned char* tmp = cstr_tmp_new(sdata);
        if (tmp) {
            g_process_orig(tmp, arguments, places);
            const char* td = cs_data(tmp);
            size_t tl = cs_size(tmp);
            if (tl != o || memcmp(td, g_args_out, o) != 0) {
                g_script_mismatch++;
                if (g_script_mismatch <= 20)
                    lg("[le_obs] args verify mismatch: n=%d mine=%zu engine=%zu\n", n, o, tl);
            }
            cstr_tmp_free(tmp);
            free(tmp);
            g_process_orig(source, arguments, places);
            g_args_calls++;
            g_args_places += (unsigned long)n;
            g_args_bytes += o;
            return;
        }
    }
    g_cstr_replace(source, 0, slen, g_args_out, o);
    g_args_calls++;
    g_args_places += (unsigned long)n;
    g_args_bytes += o;
}

static int install_meta_args_hook(void) {
    uintptr_t site = g_base + 0x1D791B0UL;
    static const unsigned char expect[5] = { 0x55, 0x41, 0x57, 0x41, 0x56 };
    if (memcmp((void*)site, expect, 5) != 0) {
        lg("[le_obs] meta args: site bytes differ\n");
        return 0;
    }
    unsigned char* pg = (unsigned char*)near_alloc(4096);
    if (!pg) return 0;
    emit_tail_stub(pg, (void*)&mod_process_args);
    g_process_orig = (FnProcessArgs)make_entry_tramp(pg + 32, site, expect);
    if (!patch_jmp_rel32(site, pg)) return 0;
    lg("[le_obs] meta args hook installed tramp=%p\n", (void*)g_process_orig);
    g_args_installed = 1;
    return 1;
}

/* ---- CString::ReplaceAll (0x4251180) one pass ---- */
volatile unsigned long g_rep_calls, g_rep_places, g_rep_engine;
volatile int g_rep_installed;
typedef void (*FnReplaceAll)(void*, const char*, const char*);
static FnReplaceAll g_rep_orig;
static __thread char* g_rep_buf;
static __thread size_t g_rep_buf_cap;

static void replaceall_fallback(void* cstr, const char* from, const char* to) {
    g_rep_engine++;
    if (g_rep_orig) g_rep_orig(cstr, from, to);
}

static void mod_replace_all(void* cstr, const char* from, const char* to) {
    if (!cstr || !from || !to) return replaceall_fallback(cstr, from, to);
    const char* sdata = cs_data(cstr);
    size_t slen = cs_size(cstr);
    size_t flen = strlen(from), tlen = strlen(to);
    uintptr_t lo = (uintptr_t)sdata, hi = (uintptr_t)(sdata + slen);
    uintptr_t fp = (uintptr_t)from, tp = (uintptr_t)to;
    if (!sdata || slen > 0x7fffffffUL || flen == 0 || flen == tlen || flen > 0x7fffffffUL ||
        tlen > 0x7fffffffUL || (fp >= lo && fp <= hi) || (tp >= lo && tp <= hi))
        return replaceall_fallback(cstr, from, to);
    const char* send = sdata + slen;
    size_t at = 0, o = 0;
    uint64_t places = 0;
    for (;;) {
        const char* cur = sdata + at;
        const char* hit = NULL;
        while (cur < send) {
            const char* h = (const char*)memchr(cur, from[0], (size_t)(send - cur));
            if (!h) break;
            size_t rem = (size_t)(send - h);
            if (rem >= flen && memcmp(h, from, flen) == 0) { hit = h; break; }
            cur = h + 1;
        }
        if (!hit) break;
        size_t pos = (size_t)(hit - sdata);
        if (o + (pos - at) + tlen > (size_t)-1 - 16) return replaceall_fallback(cstr, from, to);
        if (!ensure_buf(&g_rep_buf, &g_rep_buf_cap, o + (pos - at) + tlen + 1))
            return replaceall_fallback(cstr, from, to);
        memcpy(g_rep_buf + o, sdata + at, pos - at); o += pos - at;
        memcpy(g_rep_buf + o, to, tlen); o += tlen;
        at = pos + flen;
        places++;
    }
    if (!places) return;
    if (!ensure_buf(&g_rep_buf, &g_rep_buf_cap, o + (slen - at) + 1))
        return replaceall_fallback(cstr, from, to);
    memcpy(g_rep_buf + o, sdata + at, slen - at); o += slen - at;
    if (g_script_verify && g_rep_orig && g_cstr_ctor_c && memchr(sdata, 0, slen) == NULL) {
        unsigned char* tmp = cstr_tmp_new(sdata);
        if (tmp) {
            g_rep_orig(tmp, from, to);
            const char* td = cs_data(tmp);
            size_t tl = cs_size(tmp);
            if (tl != o || memcmp(td, g_rep_buf, o) != 0) {
                g_script_mismatch++;
                if (g_script_mismatch <= 20)
                    lg("[le_obs] ReplaceAll verify mismatch: mine=%zu engine=%zu places=%llu\n",
                       o, tl, (unsigned long long)places);
            }
            cstr_tmp_free(tmp);
            free(tmp);
            g_rep_orig(cstr, from, to);
            g_rep_calls++;
            g_rep_places += places;
            return;
        }
    }
    g_cstr_replace(cstr, 0, slen, g_rep_buf, o);
    g_rep_calls++;
    g_rep_places += places;
}

static int install_replaceall_hook(void) {
    uintptr_t site = g_base + 0x4251180UL;
    static const unsigned char expect[5] = { 0x55, 0x41, 0x57, 0x41, 0x56 };
    if (memcmp((void*)site, expect, 5) != 0) {
        lg("[le_obs] ReplaceAll: site bytes differ\n");
        return 0;
    }
    unsigned char* pg = (unsigned char*)near_alloc(4096);
    if (!pg) return 0;
    emit_tail_stub(pg, (void*)&mod_replace_all);
    g_rep_orig = (FnReplaceAll)make_entry_tramp(pg + 32, site, expect);
    if (!patch_jmp_rel32(site, pg)) return 0;
    lg("[le_obs] ReplaceAll hook installed tramp=%p\n", (void*)g_rep_orig);
    g_rep_installed = 1;
    return 1;
}

/* ---- CStaticLexer::RebuildLookup (0x42DFAC0) incremental extension
 * GetString calls RebuildLookup only from 0x42E0052; the original stays intact for fallback. */
volatile unsigned long g_lex_added, g_lex_tokens, g_lex_full;
volatile int g_lex_installed;
typedef void (*FnLexerRebuild)(void);
static FnLexerRebuild g_lex_orig;

static uint64_t lexer_table_hash(void) {
    const char* inst = (const char*)(g_base + 0x617d6b8UL);
    int count = *(const int32_t*)(inst + 0x7c);
    const char* data = *(const char* const*)(inst + 0x70);
    uint64_t h = 1469598103934665603ULL;
    for (int i = 0; i < count && data; i++) {
        const char* d = *(const char* const*)(data + (size_t)i * 0x30 + 0x10);
        size_t l = *(const size_t*)(data + (size_t)i * 0x30 + 0x18);
        h ^= (uint64_t)l; h *= 1099511628211ULL;
        for (size_t k = 0; k < l; k++) { h ^= (unsigned char)d[k]; h *= 1099511628211ULL; }
    }
    return h;
}

static void mod_lexer_rebuild(void) {
    const char* inst = (const char*)(g_base + 0x617d6b8UL);
    int have = *(const int32_t*)(inst + 0x7c);
    int total = *(const int32_t*)(inst + 0x80);
    const char* dyn = *(const char* const*)(inst + 0x58);
    int dync = *(const int32_t*)(inst + 0x64);
    int missing = total - have;
    int append = g_modhash_on && have > 0 && missing > 0 && missing <= dync && dyn != NULL &&
                 total < 100000000 && g_lex_setsize != NULL && g_cstr_replace != NULL;
    int first = dync - missing;
    for (int k = first; append && k < dync; k++) {
        const char* tok = ((const char* const*)dyn)[k];
        append = tok != NULL && *(const int32_t*)tok == have + (k - first) &&
                 *(const char* const*)(tok + 0x10) != NULL;
    }
    if (append && first > 0) {
        const char* prev = ((const char* const*)dyn)[first - 1];
        append = prev != NULL && *(const int32_t*)prev == have - 1;
    }
    if (!append) {
        g_lex_full++;
        if (g_lex_orig) g_lex_orig();
        return;
    }
    g_lex_setsize((void*)(uintptr_t)(inst + 0x68), total);
    char* ndata = *(char**)(inst + 0x70);
    if (!ndata || *(const int32_t*)(inst + 0x7c) != total) {
        g_lex_full++;
        if (g_lex_orig) g_lex_orig();
        return;
    }
    for (int k = first; k < dync; k++) {
        const char* tok = ((const char* const*)dyn)[k];
        int id = *(const int32_t*)tok;
        const char* text = *(const char* const*)(tok + 0x10);
        char* elem = ndata + (size_t)id * 0x30;
        size_t cur = *(const size_t*)(elem + 0x18);
        g_cstr_replace(elem, 0, cur, text, strlen(text));
    }
    g_lex_added++;
    g_lex_tokens += (unsigned long)missing;
    if (g_script_verify) {
        uint64_t hash_a = lexer_table_hash();
        if (g_lex_orig) g_lex_orig();
        uint64_t hash_b = lexer_table_hash();
        if (hash_a != hash_b) {
            g_script_mismatch++;
            if (g_script_mismatch <= 20)
                lg("[le_obs] lexer verify mismatch: entries=%d added=%d\n", total, missing);
        }
    }
}

static int install_lexer_rebuild_hook(void) {
    uintptr_t site = g_base + 0x42E0052UL;
    static const unsigned char expect[5] = { 0xE8, 0x69, 0xFA, 0xFF, 0xFF };
    if (memcmp((void*)site, expect, 5) != 0) {
        lg("[le_obs] lexer rebuild: call bytes differ\n");
        return 0;
    }
    unsigned char* pg = (unsigned char*)near_alloc(4096);
    if (!pg) return 0;
    emit_tail_stub(pg, (void*)&mod_lexer_rebuild);
    g_lex_orig = (FnLexerRebuild)(g_base + 0x42DFAC0UL);
    int64_t rel = (int64_t)((uintptr_t)pg - (site + 5));
    if (rel < INT32_MIN || rel > INT32_MAX) return 0;
    unsigned char r4[4] = { (unsigned char)rel, (unsigned char)(rel >> 8),
                            (unsigned char)(rel >> 16), (unsigned char)(rel >> 24) };
    if (!patch_mem(site + 1, r4, 4)) return 0;
    lg("[le_obs] lexer rebuild hook installed orig=%p\n", (void*)g_lex_orig);
    g_lex_installed = 1;
    return 1;
}

/* ---- CGlobalDeferredDatabaseObjectResolver owner-set shortcut
 * Pending references live in a CPdxArray<SDatabaseObjectReference> at the resolver's
 * offset 0 (data +8, count +0x14; element stride 0x88; owner at +0x60). The engine's
 * Unregister walks the whole pending list for every destroyed scripted object; remember
 * which owners actually registered a pending reference and let the rest skip the walk. */
volatile unsigned long g_def_reg_calls, g_def_reg_kept, g_def_unreg_calls, g_def_unreg_walked,
    g_def_unreg_skipped, g_def_unreg_idle;
volatile int g_def_installed;
typedef void (*FnRegInternal)(void*, const void*, const void*, const void*, void*);
static FnRegInternal g_reg_orig;
typedef void (*FnUnregister)(void*, const void*);
static FnUnregister g_unreg_orig;
static pthread_mutex_t g_def_mu = PTHREAD_MUTEX_INITIALIZER;
static uintptr_t* g_def_owners;
static size_t g_def_own_cap, g_def_own_n, g_def_own_used;
static int g_def_seeded;

static uint32_t ptr_hash32(uintptr_t x) {
    uint64_t z = (uint64_t)x;
    z ^= z >> 33; z *= 0xff51afd7ed558ccdULL;
    z ^= z >> 33; z *= 0xc4ceb9fe1a85ec53ULL;
    z ^= z >> 33;
    return (uint32_t)z;
}

static void def_set_clear_locked(void) {
    if (g_def_owners && g_def_own_cap) memset(g_def_owners, 0, g_def_own_cap * sizeof(uintptr_t));
    g_def_own_n = 0;
    g_def_own_used = 0;
}

static void def_set_add(uintptr_t v) {
    if (v < 0x10000) return;
    if (!g_def_own_cap || (g_def_own_used + 1) * 4 > g_def_own_cap * 3) {
        size_t nc = g_def_own_cap ? g_def_own_cap * 2 : 64;
        uintptr_t* na = (uintptr_t*)calloc(nc, sizeof(uintptr_t));
        if (!na) return;
        if (g_def_owners) {
            for (size_t i = 0; i < g_def_own_cap; i++) {
                uintptr_t x = g_def_owners[i];
                if (x < 0x10000) continue;
                size_t p = ptr_hash32(x) & (nc - 1);
                while (na[p]) p = (p + 1) & (nc - 1);
                na[p] = x;
            }
        }
        free(g_def_owners);
        g_def_owners = na;
        g_def_own_cap = nc;
        g_def_own_used = g_def_own_n;
    }
    size_t mask = g_def_own_cap - 1, p = ptr_hash32(v) & mask;
    size_t tomb = (size_t)-1;
    while (g_def_owners[p]) {
        if (g_def_owners[p] == v) return;
        if (g_def_owners[p] == 1 && tomb == (size_t)-1) tomb = p;
        p = (p + 1) & mask;
    }
    if (tomb != (size_t)-1) {
        g_def_owners[tomb] = v;
        g_def_own_n++;
    } else {
        g_def_owners[p] = v;
        g_def_own_n++;
        g_def_own_used++;
    }
}

static int def_set_has(uintptr_t v) {
    if (!g_def_own_cap || v < 0x10000) return 0;
    size_t mask = g_def_own_cap - 1, p = ptr_hash32(v) & mask;
    while (g_def_owners[p]) {
        if (g_def_owners[p] == v) return 1;
        p = (p + 1) & mask;
    }
    return 0;
}

static void def_set_del(uintptr_t v) {
    if (!g_def_own_cap || v < 0x10000) return;
    size_t mask = g_def_own_cap - 1, p = ptr_hash32(v) & mask;
    while (g_def_owners[p]) {
        if (g_def_owners[p] == v) {
            g_def_owners[p] = 1;
            g_def_own_n--;
            return;
        }
        p = (p + 1) & mask;
    }
}

static void def_seed_locked(const void* resolver) {
    if (g_def_seeded) return;
    g_def_seeded = 1;
    if (!resolver) return;
    int count = *(const int32_t*)((const char*)resolver + 0x14);
    const char* data = *(const char* const*)((const char*)resolver + 0x8);
    if (!data || count <= 0) return;
    for (int i = 0; i < count; i++)
        def_set_add(*(const uintptr_t*)(data + (size_t)i * 0x88 + 0x60));
}

static void mod_deferred_register(void* resolver, const void* owner, const void* key, const void* db, void* fn) {
    if (!g_reg_orig) return;
    int before = resolver ? *(const int32_t*)((const char*)resolver + 0x14) : 0;
    g_reg_orig(resolver, owner, key, db, fn);
    if (!resolver) return;
    int after = *(const int32_t*)((const char*)resolver + 0x14);
    g_def_reg_calls++;
    if (after > before) {
        pthread_mutex_lock(&g_def_mu);
        def_seed_locked(resolver);
        def_set_add((uintptr_t)owner);
        pthread_mutex_unlock(&g_def_mu);
        g_def_reg_kept++;
    }
}

static void mod_deferred_unregister(void* resolver, const void* owner) {
    if (!g_unreg_orig) return;
    if (!resolver || !g_def_installed) {
        g_unreg_orig(resolver, owner);
        return;
    }
    g_def_unreg_calls++;
    int count = *(const int32_t*)((const char*)resolver + 0x14);
    if (count <= 0) {
        pthread_mutex_lock(&g_def_mu);
        if (g_def_own_n || g_def_own_used) def_set_clear_locked();
        g_def_seeded = 1;
        pthread_mutex_unlock(&g_def_mu);
        g_def_unreg_idle++;
        return;
    }
    int actual = -1;
    pthread_mutex_lock(&g_def_mu);
    def_seed_locked(resolver);
    int has = def_set_has((uintptr_t)owner);
    if (g_script_verify) {
        const char* data = *(const char* const*)((const char*)resolver + 0x8);
        actual = 0;
        if (data) {
            for (int i = 0; i < count; i++)
                if (*(const uintptr_t*)(data + (size_t)i * 0x88 + 0x60) == (uintptr_t)owner) { actual = 1; break; }
        }
    }
    pthread_mutex_unlock(&g_def_mu);
    if (g_script_verify && actual >= 0 && actual != has) {
        g_script_mismatch++;
        if (g_script_mismatch <= 20)
            lg("[le_obs] deferred unregister verify mismatch: owner=%p set=%d actual=%d\n", owner, has, actual);
        has = actual;
    }
    if (!has) {
        g_def_unreg_skipped++;
        return;
    }
    g_def_unreg_walked++;
    g_unreg_orig(resolver, owner);
    pthread_mutex_lock(&g_def_mu);
    def_set_del((uintptr_t)owner);
    if (*(const int32_t*)((const char*)resolver + 0x14) <= 0) {
        if (g_def_own_n || g_def_own_used) def_set_clear_locked();
        g_def_seeded = 1;
    }
    pthread_mutex_unlock(&g_def_mu);
}

static int install_deferred_hooks(void) {
    static const unsigned char e5[5] = { 0x55, 0x41, 0x57, 0x41, 0x56 };
    static const unsigned char e6[6] = { 0x41, 0x57, 0x41, 0x56, 0x41, 0x55 };
    void* tr = NULL;
    int r1 = install_entry_hook(g_base + 0x42E2E70UL, e5, 5, (void*)&mod_deferred_register, &tr, "deferred register");
    if (r1) g_reg_orig = (FnRegInternal)tr;
    tr = NULL;
    int r2 = install_entry_hook(g_base + 0x42E2D20UL, e6, 6, (void*)&mod_deferred_unregister, &tr, "deferred unregister");
    if (r2) g_unreg_orig = (FnUnregister)tr;
    if (r1 && r2) {
        g_def_installed = 1;
        lg("[le_obs] deferred owner-set shortcut active\n");
    }
    return r1 && r2;
}

/* ---- perf lookup_hash: CEffectDatabase::RemoveEffect backward scan ---- */
static int install_effect_backscan_hook(void) {
    uintptr_t site = g_base + 0x24F5E16UL;
    static const unsigned char expect[4] = { 0x49, 0x8b, 0x76, 0x08 };
    if (memcmp((void*)site, expect, 4) != 0) {
        lg("[le_obs] effect backscan: site bytes differ\n");
        return 0;
    }
    long page = sysconf(_SC_PAGESIZE);
    uintptr_t cands[4] = { g_base + 0x38000000UL, g_base + 0x20000000UL, g_base + 0x10000000UL,
                           g_base > 0x10000000UL ? g_base - 0x10000000UL : 0 };
    void* pg = MAP_FAILED;
    for (int i = 0; i < 4 && cands[i]; i++) {
        pg = mmap((void*)cands[i], (size_t)page, PROT_READ | PROT_WRITE | PROT_EXEC,
                  MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
        if (pg != MAP_FAILED) break;
    }
    if (pg == MAP_FAILED) return 0;
    unsigned char* s = (unsigned char*)pg;
    size_t n = 0;
#define EMIT(...) do { static const unsigned char _b[] = { __VA_ARGS__ }; memcpy(s + n, _b, sizeof _b); n += sizeof _b; } while (0)
#define EMIT_IMM64(v) do { uint64_t _v = (uint64_t)(v); memcpy(s + n, &_v, 8); n += 8; } while (0)
    /* rsi = this->data; edi = count-1; rcx = count-1; rdx = rcx*8 */
    EMIT(0x49, 0x8B, 0x76, 0x08);            /* mov rsi, [r14+8] */
    EMIT(0x8D, 0x78, 0xFF);                  /* lea edi, [rax-1] */
    EMIT(0x48, 0x89, 0xF9);                  /* mov rcx, rdi */
    EMIT(0x48, 0x89, 0xCA);                  /* mov rdx, rcx */
    EMIT(0x48, 0xC1, 0xE2, 0x03);            /* shl rdx, 3 */
    size_t loop = n;
    EMIT(0x4C, 0x39, 0x3C, 0xCE);            /* cmp r15, [rsi+rcx*8] */
    EMIT(0x74, 0x0A);                        /* je found (patched) */
    EMIT(0x48, 0x83, 0xEA, 0x08);            /* sub rdx, 8 */
    EMIT(0x48, 0x83, 0xE9, 0x01);            /* sub rcx, 1 */
    EMIT(0x79, 0x00);                        /* jns loop (patched) */
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + 0x24F5F0FUL);
    EMIT(0x41, 0xFF, 0xE3);                  /* jmp none */
    size_t found = n;
    EMIT(0x49, 0xBB); EMIT_IMM64(g_base + 0x24F5E48UL);
    EMIT(0x41, 0xFF, 0xE3);                  /* jmp found */
#undef EMIT
#undef EMIT_IMM64
    /* patch je rel8 at loop+4 -> found */
    s[loop + 5] = (unsigned char)((long)(found - (loop + 6)));
    /* patch jns rel8 at loop+? (last EMIT 2 bytes before none block) */
    size_t jns_at = 0;
    for (size_t i = loop; i + 2 < found; i++)
        if (s[i] == 0x79) { jns_at = i; break; }
    s[jns_at + 1] = (unsigned char)((long)(loop - (jns_at + 2)));
    int64_t rel = (int64_t)((uintptr_t)s - (site + 5));
    if (rel < INT32_MIN || rel > INT32_MAX) { munmap(pg, (size_t)page); return 0; }
    unsigned char jmp[5] = { 0xE9, (unsigned char)rel, (unsigned char)(rel >> 8),
                             (unsigned char)(rel >> 16), (unsigned char)(rel >> 24) };
    if (!patch_mem(site, jmp, 5)) { munmap(pg, (size_t)page); return 0; }
    lg("[le_obs] effect backscan hook installed\n");
    return 1;
}


void le_perf_boot(void) {
    if (!getcwd(g_cwd, sizeof g_cwd)) g_cwd[0] = 0;
    g_real_stat = (stat64_fn_t)dlsym(RTLD_NEXT, "stat");
    g_real_stat64 = (stat64_fn_t)dlsym(RTLD_NEXT, "stat64");
    g_real_lstat = (stat64_fn_t)dlsym(RTLD_NEXT, "lstat");
    {
        const char* sc = getenv("LE_STATCACHE");
        g_statc_on = (!sc || (*sc && *sc != '0')) ? 1 : 0;
    }
    {
        const char* lh = getenv("LE_LOOKUP_HASH");
        g_modhash_on = (!lh || (*lh && *lh != '0')) ? 1 : 0;
        if (g_modhash_on) {
            const char* sv = getenv("LE_SCRIPT_VERIFY");
            g_script_verify = (sv && *sv && *sv != '0') ? 1 : 0;
            g_cstr_replace = (FnStrReplace5)(g_base + 0x198B2F0UL);
            g_cstr_dealloc = (FnStrDealloc)(g_base + 0x423F3B0UL);
            g_cstr_ctor_c = (FnCstrCtorC)(g_base + 0x424E020UL);
            g_get_arg = (FnGetArgValue)(g_base + 0x1D796D0UL);
            g_lex_setsize = (FnLexerSetSize)(g_base + 0x1D32FD0UL);
            install_modhash_hook();
            install_modhash_hook_read();
            install_trait_hash_hook();
            install_effect_backscan_hook();
            install_static_mod_hash_hook();
            install_meta_args_hook();
            install_replaceall_hook();
            install_lexer_rebuild_hook();
            install_deferred_hooks();
        }
    }
}
