/* le_obs_server.c -- @le_obs text protocol commands, game-state helpers, sampling profiler and server thread. */
#include "le_obs_internal.h"

/* ---- game state --------------------------------------------------------- */
uintptr_t game_state(void) {
    if (!g_base) return 0;
    uintptr_t p = (uintptr_t)rd64(g_base + GS_RVA);
    return p > 0x10000 ? p : 0;
}
uintptr_t idler_ptr(uintptr_t rva) {
    if (!g_base) return 0;
    uintptr_t p = (uintptr_t)rd64(g_base + rva);
    return p > 0x10000 ? p : 0;
}
uintptr_t database(uintptr_t db_rva) {
    if (!g_base) return 0;
    uintptr_t db = (uintptr_t)rd64(g_base + db_rva);
    return (db > 0x10000 && rd64(db + DB_ARR_OFF)) ? db : 0;
}
uintptr_t player_country(void) {
    if (!g_base) return 0;
    uintptr_t fn = g_base + FN_GETPLAYER;
    uintptr_t c = ((uintptr_t (*)(void))fn)();
    return c > 0x10000 ? c : 0;
}

/* ---- replies ------------------------------------------------------------ */
static void reply(int fd, const char* s) {
    size_t n = strlen(s), off = 0;
    while (off < n) {
        ssize_t w = send(fd, s + off, n - off, MSG_NOSIGNAL);
        if (w <= 0) break;
        off += (size_t)w;
    }
}

static void cmd_status(int fd) {
    char out[256];
    snprintf(out, sizeof out, "base=0x%lx gamestate=%d idler=%d pid=%d",
             (unsigned long)g_base, game_state() ? 1 : 0,
             idler_ptr(INGAME_RVA) ? 1 : 0, (int)getpid());
    reply(fd, out);
}

static void cmd_screen(int fd) {
    uintptr_t cur = idler_ptr(IDLER_RVA);
    uintptr_t fe = idler_ptr(FRONTEND_RVA);
    uintptr_t ig = idler_ptr(INGAME_RVA);
    uintptr_t cb = idler_ptr(COMBAT_RVA);
    const char* s = ig ? "ingame" : fe ? "frontend" : "none";
    char out[256];
    snprintf(out, sizeof out, "screen=%s cur=0x%lx frontend=0x%lx ingame=0x%lx combat=0x%lx",
             s, (unsigned long)cur, (unsigned long)fe, (unsigned long)ig, (unsigned long)cb);
    reply(fd, out);
}

static void cmd_gstate(int fd) {
    uintptr_t gs = game_state();
    if (!gs || !rd32(gs + DATE_OFFSET)) { reply(fd, "state=none"); return; }
    unsigned raw = rd32(gs + DATE_OFFSET);
    char out[256];
    int k = snprintf(out, sizeof out, "gamestate=0x%lx raw=%u", (unsigned long)gs, raw);
    if (raw >= DATE_EPOCH) {
        unsigned days = (raw - DATE_EPOCH) / 24u, rem = days % 360u;
        k += snprintf(out + k, sizeof out - k, " date=%04u.%02u.%02u days=%u",
                      days / 360u, rem / 30u + 1u, rem % 30u + 1u, days);
    } else {
        k += snprintf(out + k, sizeof out - k, " date=none");
    }
    reply(fd, out);
}

static void cmd_idler(int fd) {
    uintptr_t id = idler_ptr(INGAME_RVA);
    if (!id) { reply(fd, "idler=none"); return; }
    char out[192];
    snprintf(out, sizeof out, "idler=0x%lx speed=%u paused=%u popup=%u",
             (unsigned long)id, rd32(id + 0x590), (unsigned)rd8(id + 0x594),
             (unsigned)rd8(id + 0x5C8));
    reply(fd, out);
}

static void cmd_quitgame(int fd) {
    /* UpdateInternal runs CGameIdler::DoQuit (normal quit path) when this byte is set;
     * lets the launcher stop the game without SIGKILLing it inside a GPU wait. */
    uintptr_t id = idler_ptr(INGAME_RVA);
    if (!id) { reply(fd, "err not ingame"); return; }
    unsigned char one = 1;
    reply(fd, mem_write(id + 0xA62, &one, 1) ? "ok quitting" : "err write");
}

static void cmd_quitapp(int fd) {
    /* CApplication::Run loops until app->0xC3 (or app->0x3F8) is non-zero, then runs its own
     * shutdown path. This is the cleanest stop: no SIGKILL inside a GPU wait. */
    uintptr_t id = idler_ptr(INGAME_RVA);
    if (!id) id = idler_ptr(FRONTEND_RVA);
    if (!id) { reply(fd, "err not ingame"); return; }
    uintptr_t app = rd64(id + 0x140);  /* CGameIdler::Idle uses *((CGameApplication**)this+40) */
    if (app < 0x10000) { reply(fd, "err no app"); return; }
    unsigned char one = 1;
    reply(fd, mem_write(app + 0xC3, &one, 1) ? "ok app quit" : "err write");
}

static void cmd_pendingdesign(int fd, const char* arg) {
    uintptr_t p = (uintptr_t)strtoull(arg, NULL, 0);
    g_pending_design = p;
    char out[64];
    snprintf(out, sizeof out, "pendingdesign=0x%lx", (unsigned long)p);
    reply(fd, out);
}

static void cmd_country(int fd) {
    /* GetPlayerCountry() dereferences the session; before the in-game idler exists the
     * session is not there yet and the call segfaults (seen during start-up). */
    if (!idler_ptr(INGAME_RVA)) { reply(fd, "country=none"); return; }
    uintptr_t c = player_country();
    char out[64];
    if (!c) { reply(fd, "country=none"); return; }
    snprintf(out, sizeof out, "country=0x%lx", (unsigned long)c);
    reply(fd, out);
}

static void cmd_db(int fd, const char* name) {
    static const struct { const char* n; uintptr_t rva; } tbl[] = {
        {"country", DB_COUNTRY}, {"planet", DB_PLANET}, {"colony", DB_COLONY},
        {"fleet", DB_FLEET}, {"species", DB_SPECIES}, {"leader", DB_LEADER},
        {"galobj", DB_GALOBJ}, {NULL, 0}
    };
    uintptr_t rva = 0;
    for (int i = 0; tbl[i].n; i++)
        if (!strcmp(tbl[i].n, name)) { rva = tbl[i].rva; break; }
    if (!rva) { reply(fd, "unknown db"); return; }
    uintptr_t db = database(rva);
    if (!db) { reply(fd, "db=none"); return; }
    uintptr_t arr = (uintptr_t)rd64(db + DB_ARR_OFF);
    unsigned cap = rd32(db + DB_CAP_OFF);
    if (cap > 4096) cap = 4096;

    char out[2048];
    int k = snprintf(out, sizeof out, "db=%s ptr=0x%lx arr=0x%lx cap=%u",
                     name, (unsigned long)db, (unsigned long)arr, cap);
    unsigned live = 0, shown = 0;
    for (unsigned i = 0; i < cap && arr; i++) {
        uintptr_t o = (uintptr_t)rd64(arr + i * 8);
        if (o < 0x10000) continue;
        live++;
        if (shown < 4 && k < (int)sizeof out - 48) {
            k += snprintf(out + k, sizeof out - k, "\n  [%u] 0x%lx", i, (unsigned long)o);
            shown++;
        }
    }
    if (k < (int)sizeof out - 32)
        k += snprintf(out + k, sizeof out - k, "\n  live=%u", live);
    reply(fd, out);
}

static void cmd_read(int fd, uintptr_t addr) {
    char out[8192];
    int k = 0;
    for (int row = 0; row < 16; row++) {
        uintptr_t a = addr + (uintptr_t)row * 16;
        unsigned char buf[16];
        if (!mem_read(buf, a, 16)) break;
        if (k > (int)sizeof out - 80) break;
        k += snprintf(out + k, sizeof out - k, "%016lx:", (unsigned long)a);
        for (int i = 0; i < 16; i++)
            k += snprintf(out + k, sizeof out - k, " %02x", buf[i]);
        k += snprintf(out + k, sizeof out - k, "\n");
    }
    if (!k) { reply(fd, "err unreadable"); return; }
    reply(fd, out);
}

static void cmd_readmany(int fd, char* args) {
    /* Batch read: "readmany <addr_hex>:<size> <addr_hex>:<size> ..." (up to 512 specs).
     * One reply line per spec: "<addr_hex> <hexbytes>\n", or "!\n" if unreadable. */
    enum { READMANY_MAX = 512 };
    uintptr_t addrs[READMANY_MAX];
    unsigned sizes[READMANY_MAX];
    int count = 0;
    char* save = NULL;
    char* tok = strtok_r(args, " \t\r\n", &save);
    while (tok && count < READMANY_MAX) {
        char* sep = strpbrk(tok, ":/");
        if (sep) {
            *sep = 0;
            unsigned long a = strtoul(tok, NULL, 16);
            unsigned long sz = strtoul(sep + 1, NULL, 10);
            if (sz == 0) sz = 1;
            if (sz > 256) sz = 256;
            addrs[count] = (uintptr_t)a;
            sizes[count] = (unsigned)sz;
            count++;
        }
        tok = strtok_r(NULL, " \t\r\n", &save);
    }
    if (!count) { reply(fd, "err usage: readmany <addr>:<size> ..."); return; }
    size_t cap = 64;
    for (int i = 0; i < count; i++) cap += 16 + (size_t)sizes[i] * 2 + 2;
    char* out = (char*)malloc(cap);
    if (!out) { reply(fd, "err alloc"); return; }
    size_t k = 0;
    for (int i = 0; i < count; i++) {
        unsigned char buf[256];
        if (!mem_read(buf, addrs[i], sizes[i])) {
            out[k++] = '!';
            out[k++] = '\n';
            continue;
        }
        int w = snprintf(out + k, cap - k, "%lx ", (unsigned long)addrs[i]);
        if (w < 0) break;
        k += (size_t)w;
        for (unsigned j = 0; j < sizes[i] && k + 3 < cap; j++) {
            static const char hx[] = "0123456789abcdef";
            out[k++] = hx[(buf[j] >> 4) & 15];
            out[k++] = hx[buf[j] & 15];
        }
        out[k++] = '\n';
    }
    out[k] = 0;
    reply(fd, out);
    free(out);
}

static void cmd_write(int fd, uintptr_t addr, const char* hex) {
    unsigned char buf[64];
    size_t n = 0;
    while (hex[0] && hex[0] != '\n' && n < sizeof buf) {
        while (hex[0] == ' ') hex++;
        if (!hex[0] || !hex[1]) break;
        char tmp[3] = { hex[0], hex[1], 0 };
        buf[n++] = (unsigned char)strtoul(tmp, NULL, 16);
        hex += 2;
    }
    if (!n) { reply(fd, "err no bytes"); return; }
    reply(fd, mem_write(addr, buf, n) ? "ok" : "err write");
}

static void cmd_alloc(int fd, char* args) {
    size_t n = (size_t)strtoull(args, NULL, 0);
    if (!n || n > 65536) { reply(fd, "err usage: alloc <bytes>"); return; }
    void* p = malloc(n);
    char out[64];
    if (!p) { reply(fd, "err alloc"); return; }
    memset(p, 0, n);
    snprintf(out, sizeof out, "ok 0x%lx", (unsigned long)(uintptr_t)p);
    reply(fd, out);
}

static void cmd_patch(int fd, char* args) {
    char* sp = strchr(args, ' ');
    if (!sp) { reply(fd, "err usage: patch <rva> <hex>"); return; }
    *sp = 0;
    uintptr_t rva = (uintptr_t)strtoull(args, NULL, 0);
    unsigned char buf[32];
    size_t n = parse_hex(sp + 1, buf, sizeof buf);
    if (!rva || !n) { reply(fd, "err usage: patch <rva> <hex>"); return; }
    reply(fd, patch_mem(g_base + rva, buf, n) ? "ok" : "err patch");
}

/* LE_PATCHES="rva:hex;rva:hex" -- applied in the constructor, before the engine runs. */
void apply_env_patches(void) {
    const char* s = getenv("LE_PATCHES");
    if (!s || !*s) return;
    char buf[1024];
    snprintf(buf, sizeof buf, "%s", s);
    char* save = NULL;
    for (char* tok = strtok_r(buf, ";,", &save); tok; tok = strtok_r(NULL, ";,", &save)) {
        char* colon = strchr(tok, ':');
        if (!colon) continue;
        *colon = 0;
        /* RVAs in LE_PATCHES are hexadecimal even without the 0x prefix. */
        uintptr_t rva = (uintptr_t)strtoull(tok, NULL, 16);
        unsigned char bytes[32];
        size_t n = parse_hex(colon + 1, bytes, sizeof bytes);
        if (rva && n) {
            int ok = patch_mem(g_base + rva, bytes, n);
            lg("[le_obs] patch rva=0x%lx n=%u ok=%d\n", (unsigned long)rva, (unsigned)n, ok);
        }
    }
}

static void cmd_regions(int fd) {
    int mfd = open("/proc/self/maps", O_RDONLY);
    if (mfd < 0) { reply(fd, "err maps"); return; }
    char chunk[4096], out[8192];
    int k = 0;
    ssize_t n;
    char line[512];
    size_t ll = 0;
    while ((n = read(mfd, chunk, sizeof chunk)) > 0) {
        for (ssize_t i = 0; i < n; i++) {
            char c = chunk[i];
            if (c == '\n') {
                line[ll] = 0;
                if (ll > 0 && k < (int)sizeof out - 96) {
                    char* sp = strchr(line, ' ');
                    if (sp) { *sp = 0; k += snprintf(out + k, sizeof out - k, "%s\n", line); }
                }
                ll = 0;
            } else if (ll < sizeof line - 1) {
                line[ll++] = c;
            }
        }
    }
    close(mfd);
    if (!k) { reply(fd, "err maps"); return; }
    reply(fd, out);
}

static void cmd_engine(int fd) {
    char out[192];
    snprintf(out, sizeof out, "engine hook=%d drained=%lu heartbeats=%lu queued=%d base=0x%lx",
             g_hook_seen ? 1 : 0, g_drained, g_heartbeats, g_q_count,
             (unsigned long)g_base);
    reply(fd, out);
}

static void cmd_hbs(int fd) {
    unsigned long long iters = 0;
    if (g_pace_stub) memcpy(&iters, g_pace_stub + 0x58, sizeof iters);
    char out[1024];
    snprintf(out, sizeof out,
             "hbs clk=%lu poll=%lu xqp=%lu zero=%lu pos=%lu neg=%lu paced=%lu throttle_ns=%ld stub=%d iters=%llu blocked=%lu tex=%lu stathit=%lu statmiss=%lu statstore=%lu staton=%d modhit=%lu modmiss=%lu modrebuild=%lu modon=%d traithit=%lu traitmiss=%lu traitrebuild=%lu traiton=%d smhit=%lu smmiss=%lu smrebuild=%lu smon=%d repcalls=%lu repplaces=%lu repeng=%lu repson=%d argscalls=%lu argsplaces=%lu argsbytes=%lu argseng=%lu argson=%d lexadded=%lu lextokens=%lu lexfull=%lu lexon=%d defreg=%lu defkept=%lu defunreg=%lu defwalked=%lu defskipped=%lu defidle=%lu defon=%d scriptmismatch=%lu",
             g_hb_clk, g_hb_poll, g_hb_xqp, g_poll_zero, g_poll_pos, g_poll_neg, g_paced,
             g_throttle_ns, g_pace_stub_on, iters, g_blocked, g_tex_skipped,
             g_statc_hits, g_statc_miss, g_statc_store, g_statc_on,
             g_modhash_hits, g_modhash_miss, g_modhash_rebuild, g_modhash_installed,
             g_trait_hits, g_trait_miss, g_trait_rebuild, g_trait_installed,
             g_sm_hits, g_sm_miss, g_sm_rebuild, g_sm_installed,
             g_rep_calls, g_rep_places, g_rep_engine, g_rep_installed,
             g_args_calls, g_args_places, g_args_bytes, g_args_engine, g_args_installed,
             g_lex_added, g_lex_tokens, g_lex_full, g_lex_installed,
             g_def_reg_calls, g_def_reg_kept, g_def_unreg_calls, g_def_unreg_walked,
             g_def_unreg_skipped, g_def_unreg_idle, g_def_installed, g_script_mismatch);
    reply(fd, out);
}

static void cmd_statcache(int fd, char* args) {
    long v = strtol(args, NULL, 0);
    g_statc_on = v ? 1 : 0;
    char out[96];
    snprintf(out, sizeof out, "statcache=%d hits=%lu miss=%lu store=%lu",
             g_statc_on, g_statc_hits, g_statc_miss, g_statc_store);
    reply(fd, out);
}

static void cmd_throttle(int fd, char* args) {
    long ms = strtol(args, NULL, 0);
    if (ms < 0) ms = 0;
    g_throttle_ns = ms * 1000000L;
    g_pace_auto = 0;
    arm_pace_stub(ms);
    if (g_pace_stub) set_frame_delay_patch(1);
    char out[96];
    snprintf(out, sizeof out, "throttle_ms=%ld stub=%d", ms, g_pace_stub_on);
    reply(fd, out);
}

static void cmd_paceauto(int fd, char* args) {
    long ms = strtol(args, NULL, 0);
    if (ms < 0) ms = 0;
    g_throttle_ns = ms * 1000000L;
    arm_pace_stub(ms);
    if (g_pace_stub) {
        g_pace_auto = 1;
        set_frame_delay_patch(1);
    }
    char out[96];
    snprintf(out, sizeof out, "paceauto_ms=%ld auto=%d stub=%d", ms, g_pace_auto, g_pace_stub_on);
    reply(fd, out);
}

static void cmd_polllog(int fd, char* args) {
    long n = strtol(args, NULL, 0);
    if (n < 0) n = 0;
    g_log_polls = (int)n;
    char out[64];
    snprintf(out, sizeof out, "polllog=%ld", n);
    reply(fd, out);
}

static void cmd_blockexts(int fd, char* args) {
    g_block_n = 0;
    char buf[256];
    snprintf(buf, sizeof buf, "%s", args);
    char* save = NULL;
    for (char* tok = strtok_r(buf, ",; ", &save); tok && g_block_n < 12;
         tok = strtok_r(NULL, ",; ", &save)) {
        if (tok[0] != '.') continue;
        snprintf(g_block[g_block_n], sizeof g_block[0], "%s", tok);
        g_block_n++;
    }
    char out[96];
    snprintf(out, sizeof out, "block_exts=%d blocked=%lu", g_block_n, g_blocked);
    reply(fd, out);
}

static void cmd_blockdirs(int fd, char* args) {
    g_bdir_n = 0;
    char buf[512];
    snprintf(buf, sizeof buf, "%s", args);
    char* save = NULL;
    for (char* tok = strtok_r(buf, ";,", &save); tok && g_bdir_n < 8;
         tok = strtok_r(NULL, ";,", &save)) {
        snprintf(g_bdirs[g_bdir_n], sizeof g_bdirs[0], "%s", tok);
        g_bdir_n++;
    }
    char out[96];
    snprintf(out, sizeof out, "block_dirs=%d blocked=%lu", g_bdir_n, g_blocked);
    reply(fd, out);
}

static void cmd_paceoff(int fd) {
    if (!g_pace_stub) { reply(fd, "pace stub not installed"); return; }
    g_pace_auto = 0;
    g_pace_stub_on = 0;
    set_frame_delay_patch(0);
    uint32_t flag = 0;
    memcpy(g_pace_stub + 0x40, &flag, 4);
    uintptr_t site = g_base + PACE_SITE_RVA;
    int64_t rel = (int64_t)((g_base + 0x42D4930UL) - (site + 5));  /* CPdxCursor::SetCursor */
    unsigned char patch[5] = { 0xE8, (unsigned char)rel, (unsigned char)(rel >> 8),
                               (unsigned char)(rel >> 16), (unsigned char)(rel >> 24) };
    patch_mem(site, patch, sizeof patch);
    reply(fd, "paceoff ok");
}

static uintptr_t arg_next(char** p) {
    char* s = *p;
    while (*s == ' ') s++;
    if (!*s) { *p = s; return 0; }
    char* end = NULL;
    uintptr_t v = (uintptr_t)strtoull(s, &end, 0);
    if (end == s) { *p = s; return 0; }
    *p = end;
    return v;
}

static void cmd_invoke(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_INVOKE;
    char* p = args;
    t.a = arg_next(&p);
    t.b = arg_next(&p);
    t.c = arg_next(&p);
    t.d = arg_next(&p);
    t.e = arg_next(&p);
    if (!t.a) { reply(fd, "err usage: invoke <fn_rva> [a b c d]"); return; }
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout (no main-thread heartbeat)"); return; }
    char out[96];
    if (!t.ok) { reply(fd, "err call faulted"); return; }
    snprintf(out, sizeof out, "ok 0x%lx", (unsigned long)t.ret);
    reply(fd, out);
}

static void cmd_cmd_new(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_NEW;
    t.a = (uintptr_t)strtoull(args, NULL, 0);
    if (!t.a) { reply(fd, "err usage: cmd_new <factory_rva>"); return; }
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout (no main-thread heartbeat)"); return; }
    if (!t.ok) { reply(fd, "err factory returned null / table full"); return; }
    char out[64];
    snprintf(out, sizeof out, "ok %lu", (unsigned long)t.ret);
    reply(fd, out);
}

static void cmd_cmd_set(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_SET;
    char* p = args;
    t.a = arg_next(&p);
    t.off = (unsigned)arg_next(&p);
    t.len = (unsigned)arg_next(&p);
    while (*p == ' ') p++;
    if (!t.a || !t.len || t.len > sizeof t.data) { reply(fd, "err usage: cmd_set <handle> <off> <size> <hex>"); return; }
    for (unsigned i = 0; i < t.len && p[0] && p[1]; i++, p += 2) {
        char tmp[3] = { p[0], p[1], 0 };
        t.data[i] = (unsigned char)strtoul(tmp, NULL, 16);
    }
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout"); return; }
    reply(fd, t.ok ? "ok" : "err write");
}

static void cmd_cmd_setstr(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_SETSTR;
    char* p = args;
    t.a = arg_next(&p);
    t.off = (unsigned)arg_next(&p);
    while (*p == ' ') p++;
    if (!t.a) { reply(fd, "err usage: cmd_setstr <handle> <off> <text>"); return; }
    snprintf(t.text, sizeof t.text, "%s", p);
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout"); return; }
    reply(fd, t.ok ? "ok" : "err string");
}

static void cmd_cmd_valid(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_VALID;
    char* p = args;
    t.a = arg_next(&p);
    t.b = arg_next(&p);
    if (!t.a || !t.b) { reply(fd, "err usage: cmd_valid <handle> <isvalid_rva>"); return; }
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout"); return; }
    char out[64];
    if (!t.ok) { reply(fd, "err call faulted"); return; }
    snprintf(out, sizeof out, "ok %lu", (unsigned long)(t.ret ? 1 : 0));
    reply(fd, out);
}

static void cmd_cmd_validr(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_VALIDR;
    char* p = args;
    t.a = arg_next(&p);
    t.b = arg_next(&p);
    if (!t.a || !t.b) { reply(fd, "err usage: cmd_validr <handle> <isvalid_rva>"); return; }
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout"); return; }
    char out[320];
    if (!t.ok) { reply(fd, "err call faulted"); return; }
    snprintf(out, sizeof out, "ok %lu %s", (unsigned long)(t.ret ? 1 : 0), t.text);
    reply(fd, out);
}

static void cmd_cmd_post(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_POST;
    t.a = (uintptr_t)strtoull(args, NULL, 0);
    if (!t.a) { reply(fd, "err usage: cmd_post <handle>"); return; }
    if (!idler_ptr(INGAME_RVA) || !game_state()) { reply(fd, "err not in game"); return; }
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout"); return; }
    reply(fd, t.ok ? "ok posted" : "err post");
}

static void cmd_cmd_ptr(int fd, char* args) {
    uintptr_t h = (uintptr_t)strtoull(args, NULL, 0);
    void* cmd = get_cmd(h);
    char out[64];
    if (!cmd) { reply(fd, "err no such handle"); return; }
    snprintf(out, sizeof out, "ok 0x%lx", (unsigned long)(uintptr_t)cmd);
    reply(fd, out);
}

static void cmd_cmd_free(int fd, char* args) {
    Task t;
    memset(&t, 0, sizeof t);
    t.type = T_FREE;
    t.a = (uintptr_t)strtoull(args, NULL, 0);
    if (!t.a) { reply(fd, "err usage: cmd_free <handle>"); return; }
    if (submit_task(&t, 5000) < 0) { reply(fd, "err timeout"); return; }
    reply(fd, t.ok ? "ok" : "err free");
}

/* ---- sampling profiler: SIGPROF at N Hz on the main thread ----------------
 * Records the interrupted RIP into a buffer; `profstat` returns a histogram
 * (RVA -> count).  perf is not available in the container (perf_event_paranoid=4),
 * so this is how we attribute main-thread time to functions. */
#define PROF_MAX 262144
static uint64_t g_prof_buf[PROF_MAX];
static volatile unsigned g_prof_n;
static volatile int g_prof_on;
static volatile int g_prof_hz = 200;
static pthread_t g_prof_thr;
static volatile int g_prof_started;

static void prof_handler(int sig, siginfo_t* si, void* uctx) {
    (void)sig; (void)si;
    if (g_prof_n >= PROF_MAX) return;
    ucontext_t* uc = (ucontext_t*)uctx;
    g_prof_buf[g_prof_n++] = (uint64_t)uc->uc_mcontext.gregs[REG_RIP];
}

static void* prof_loop(void* arg) {
    (void)arg;
    for (;;) {
        int hz = g_prof_hz;
        if (hz < 1) hz = 1;
        if (hz > 1000) hz = 1000;
        struct timespec ts = {0, 1000000000L / hz};
        nanosleep(&ts, NULL);
        if (g_prof_on && g_main_tid_set) pthread_kill(g_main_tid, SIGPROF);
    }
    return NULL;
}

static int cmp_u64(const void* a, const void* b) {
    uint64_t x = *(const uint64_t*)a, y = *(const uint64_t*)b;
    return (x > y) - (x < y);
}

static void cmd_prof(int fd, char* args) {
    long hz = strtol(args, NULL, 0);
    if (hz <= 0) {
        g_prof_on = 0;
        char out[128];
        snprintf(out, sizeof out, "prof off n=%u", (unsigned)g_prof_n);
        reply(fd, out);
        return;
    }
    if (hz > 1000) hz = 1000;
    g_prof_hz = (int)hz;
    if (!g_prof_started) {
        if (pthread_create(&g_prof_thr, NULL, prof_loop, NULL) == 0) {
            pthread_detach(g_prof_thr);
            g_prof_started = 1;
        }
    }
    g_prof_n = 0;
    g_prof_on = 1;
    char out[128];
    snprintf(out, sizeof out, "prof on hz=%d", (int)hz);
    reply(fd, out);
}

static void cmd_profstat(int fd) {
    unsigned n = g_prof_n;
    if (n > PROF_MAX) n = PROF_MAX;
    static uint64_t sorted[PROF_MAX];
    memcpy(sorted, g_prof_buf, (size_t)n * 8);
    qsort(sorted, n, 8, cmp_u64);
    /* dump every sample's RVA (one per line) so the host can aggregate by symbol */
    size_t cap = (size_t)n * 12 + 128;
    char* out = (char*)malloc(cap);
    if (!out) { reply(fd, "err alloc"); return; }
    int k = 0;
    k += snprintf(out + k, cap - (size_t)k, "prof n=%u base=0x%lx", n, (unsigned long)g_base);
    for (unsigned i = 0; i < n; i++)
        k += snprintf(out + k, cap - (size_t)k, "\n%llu", (unsigned long long)(sorted[i] - g_base));
    reply(fd, out);
    free(out);
}

static void serve(int cfd) {
    char line[32768];
    size_t n = 0;
    while (n < sizeof line - 1) {
        ssize_t r = recv(cfd, line + n, sizeof line - 1 - n, 0);
        if (r <= 0) break;
        n += (size_t)r;
        if (memchr(line, '\n', n)) break;
    }
    if (n == 0) return;
    line[n] = 0;
    char* nl = strchr(line, '\n');
    if (nl) *nl = 0;

    if (!strncmp(line, "ping", 4)) reply(cfd, "pong");
    else if (!strncmp(line, "status", 6)) cmd_status(cfd);
    else if (!strncmp(line, "hbs", 3)) cmd_hbs(cfd);
    else if (!strncmp(line, "prof ", 5)) cmd_prof(cfd, line + 5);
    else if (!strncmp(line, "profstat", 8)) cmd_profstat(cfd);
    else if (!strncmp(line, "throttle ", 9)) cmd_throttle(cfd, line + 9);
    else if (!strncmp(line, "paceauto ", 9)) cmd_paceauto(cfd, line + 9);
    else if (!strncmp(line, "blockexts ", 10)) cmd_blockexts(cfd, line + 10);
    else if (!strncmp(line, "blockdirs ", 10)) cmd_blockdirs(cfd, line + 10);
    else if (!strncmp(line, "statcache ", 10)) cmd_statcache(cfd, line + 10);
    else if (!strncmp(line, "polllog ", 8)) cmd_polllog(cfd, line + 8);
    else if (!strncmp(line, "paceoff", 7)) cmd_paceoff(cfd);
    else if (!strncmp(line, "screen", 6)) cmd_screen(cfd);
    else if (!strncmp(line, "gstate", 6)) cmd_gstate(cfd);
    else if (!strncmp(line, "idler", 5)) cmd_idler(cfd);
    else if (!strncmp(line, "pendingdesign ", 14)) cmd_pendingdesign(cfd, line + 14);
    else if (!strncmp(line, "quitgame", 8)) cmd_quitgame(cfd);
    else if (!strncmp(line, "quitapp", 7)) cmd_quitapp(cfd);
    else if (!strncmp(line, "country", 7)) cmd_country(cfd);
    else if (!strncmp(line, "db ", 3)) cmd_db(cfd, line + 3);
    else if (!strncmp(line, "read ", 5)) cmd_read(cfd, (uintptr_t)strtoull(line + 5, NULL, 0));
    else if (!strncmp(line, "rva ", 4)) cmd_read(cfd, g_base + (uintptr_t)strtoull(line + 4, NULL, 0));
    else if (!strncmp(line, "readmany ", 9)) cmd_readmany(cfd, line + 9);
    else if (!strncmp(line, "write ", 6)) {
        char* sp = strchr(line + 6, ' ');
        if (!sp) { reply(cfd, "err usage"); return; }
        *sp = 0;
        cmd_write(cfd, (uintptr_t)strtoull(line + 6, NULL, 0), sp + 1);
    }
    else if (!strncmp(line, "regions", 7)) cmd_regions(cfd);
    else if (!strncmp(line, "patch ", 6)) cmd_patch(cfd, line + 6);
    else if (!strncmp(line, "alloc ", 6)) cmd_alloc(cfd, line + 6);
    else if (!strncmp(line, "engine", 6)) cmd_engine(cfd);
    else if (!strncmp(line, "invoke ", 7)) cmd_invoke(cfd, line + 7);
    else if (!strncmp(line, "cmd_new ", 8)) cmd_cmd_new(cfd, line + 8);
    else if (!strncmp(line, "cmd_set ", 8)) cmd_cmd_set(cfd, line + 8);
    else if (!strncmp(line, "cmd_setstr ", 11)) cmd_cmd_setstr(cfd, line + 11);
    else if (!strncmp(line, "cmd_valid ", 10)) cmd_cmd_valid(cfd, line + 10);
    else if (!strncmp(line, "cmd_validr ", 11)) cmd_cmd_validr(cfd, line + 11);
    else if (!strncmp(line, "cmd_post ", 9)) cmd_cmd_post(cfd, line + 9);
    else if (!strncmp(line, "cmd_ptr ", 8)) cmd_cmd_ptr(cfd, line + 8);
    else if (!strncmp(line, "cmd_free ", 9)) cmd_cmd_free(cfd, line + 9);
    else if (!strncmp(line, "quit", 4)) reply(cfd, "bye");
    else reply(cfd, "err unknown");
}

void* server(void* arg) {
    (void)arg;
    lg("[le_obs] server thread start fd=%d\n", g_fd);
    int logged = 0;
    for (;;) {
        int c = accept(g_fd, NULL, NULL);
        if (c < 0) {
            if (!logged) { lg("[le_obs] accept failed errno=%d\n", errno); logged = 1; }
            if (g_stop) break;
            usleep(20000);
            continue;
        }
        serve(c);
        close(c);
    }
    return NULL;
}

void le_prof_boot(void) {
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_sigaction = prof_handler;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = SA_RESTART | SA_SIGINFO;
    sigaction(SIGPROF, &sa, NULL);
}
