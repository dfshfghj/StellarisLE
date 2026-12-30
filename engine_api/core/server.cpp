#include "engine/server.hpp"

#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#include <cstddef>
#include <vector>

#include "engine/actions.hpp"
#include "engine/controller.hpp"
#include "engine/memory.hpp"
#include "engine/protocol.hpp"
#include "engine/snapshot.hpp"
#include "engine/state.hpp"
#include "engine/wire.hpp"
#include "le_bridge_api.h"

namespace le {
namespace {

int g_fd = -1;

int env_int(const char* name, int def) {
    const char* v = getenv(name);
    if (!v || !*v) return def;
    return atoi(v);
}

bool read_full(int fd, void* buf, size_t n) {
    uint8_t* p = (uint8_t*)buf;
    size_t off = 0;
    while (off < n) {
        ssize_t r = recv(fd, p + off, n - off, 0);
        if (r <= 0) {
            if (r < 0 && errno == EINTR) continue;
            return false;
        }
        off += (size_t)r;
    }
    return true;
}

bool write_full(int fd, const void* buf, size_t n) {
    const uint8_t* p = (const uint8_t*)buf;
    size_t off = 0;
    while (off < n) {
        ssize_t w = send(fd, p + off, n - off, MSG_NOSIGNAL);
        if (w <= 0) {
            if (w < 0 && errno == EINTR) continue;
            return false;
        }
        off += (size_t)w;
    }
    return true;
}

bool send_frame(int fd, uint16_t op, uint16_t status, uint32_t req_id,
                const std::vector<uint8_t>& payload) {
    std::vector<uint8_t> hdr;
    hdr.reserve(FRAME_HEADER_SIZE);
    put_u32(hdr, MAGIC);
    put_u16(hdr, PROTO_VERSION);
    put_u16(hdr, op);
    put_u16(hdr, status);
    put_u16(hdr, 0);
    put_u32(hdr, req_id);
    put_u32(hdr, (uint32_t)payload.size());
    if (!write_full(fd, hdr.data(), hdr.size())) return false;
    if (!payload.empty() && !write_full(fd, payload.data(), payload.size())) return false;
    return true;
}

void handle_conn(int fd) {
    uintptr_t base = le_bridge_base();
    bool frame_clock = le_bridge_frame_available() != 0;
    ExecEnv env;
    env.base = base;
    env.confirm_frames = env_int("LE_ENGINE_CONFIRM_FRAMES", 2);
    env.confirm_timeout_ms = env_int("LE_ENGINE_CONFIRM_TIMEOUT_MS", 2000);
    env.frame_clock = frame_clock;
    for (;;) {
        uint8_t hdr[FRAME_HEADER_SIZE];
        if (!read_full(fd, hdr, sizeof hdr)) break;
        uint32_t magic = get_u32(hdr);
        uint16_t ver = get_u16(hdr + 4);
        uint16_t op = get_u16(hdr + 6);
        uint32_t req_id = get_u32(hdr + 12);
        uint32_t plen = get_u32(hdr + 16);
        if (magic != MAGIC) {
            send_frame(fd, op, ST_BAD_FRAME, req_id, {});
            break;
        }
        if (ver != PROTO_VERSION) {
            send_frame(fd, op, ST_BAD_VERSION, req_id, {});
            continue;
        }
        if (plen > MAX_FRAME_PAYLOAD) {
            send_frame(fd, op, ST_BAD_FRAME, req_id, {});
            break;
        }
        std::vector<uint8_t> req(plen);
        if (plen && !read_full(fd, req.data(), plen)) break;
        env.request_id = req_id;

        std::vector<uint8_t> resp;
        uint16_t st = ST_OK;
        switch (op) {
            case OP_PING:
                resp = req;
                break;
            case OP_HELLO:
                resp = make_hello_payload(base);
                break;
            case OP_CATALOG:
                resp = make_catalog_payload(base);
                break;
            case OP_SNAPSHOT: {
                MetaState m = read_meta(base);
                if (!m.in_game) {
                    st = ST_NOT_IN_GAME;
                } else {
                    resp = make_snapshot_payload(base, 1);
                }
                break;
            }
            case OP_EXECUTE: {
                MetaState m = read_meta(base);
                if (!m.in_game) {
                    st = ST_NOT_IN_GAME;
                } else {
                    resp = handle_execute_payload(env, req.data(), req.size());
                }
                break;
            }
            case OP_LIST_ACTIONS:
                resp = make_actions_payload();
                break;
            case OP_EXECUTE_BATCH: {
                MetaState m = read_meta(base);
                if (!m.in_game) {
                    st = ST_NOT_IN_GAME;
                } else {
                    resp = handle_execute_batch_payload(env, req.data(), req.size());
                }
                break;
            }
            case OP_OBSERVE: {
                MetaState m = read_meta(base);
                if (!m.in_game) {
                    st = ST_NOT_IN_GAME;
                } else {
                    std::string js = controller_handle_observe(
                        std::string((const char*)req.data(), req.size()));
                    resp.assign(js.begin(), js.end());
                }
                break;
            }
            case OP_QUERY_MASK: {
                MetaState m = read_meta(base);
                if (!m.in_game) {
                    st = ST_NOT_IN_GAME;
                } else {
                    std::string js = controller_handle_mask(
                        std::string((const char*)req.data(), req.size()));
                    resp.assign(js.begin(), js.end());
                }
                break;
            }
            case OP_CONTROLLER_CONFIG: {
                std::string js = controller_handle_config(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_CONTROLLER_STATUS: {
                std::string js = controller_handle_status(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_CONTROLLER_POLL: {
                std::string js = controller_handle_poll(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_CONTROLLER_SUBMIT: {
                std::string js = controller_handle_submit(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_TRACE_QUERY: {
                std::string js = controller_handle_trace(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_RECEIPTS_QUERY: {
                std::string js = controller_handle_receipts(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_ADVANCE: {
                std::string js = controller_handle_advance(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_CHECKPOINT: {
                std::string js = controller_handle_checkpoint(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_RESTORE: {
                std::string js = controller_handle_restore(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_POLL_EVENTS: {
                std::string js = controller_handle_poll_events(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_ACTION_CATALOG: {
                std::string js = controller_handle_action_catalog(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_TRAJECTORY_QUERY: {
                std::string js = controller_handle_trajectory(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_ENV_RESET: {
                std::string js = controller_handle_env_reset(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_CANDIDATES: {
                std::string js = controller_handle_candidates(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_SAVEGAME: {
                std::string js = controller_handle_savegame(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_LOADSAVE: {
                std::string js = controller_handle_loadsave(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_OBSERVE_FLEETS: {
                std::string js = controller_handle_observe_fleets(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_SHIP_ATTRIBUTES: {
                MetaState m = read_meta(base);
                if (!m.in_game) {
                    st = ST_NOT_IN_GAME;
                } else {
                    std::string js = controller_handle_ship_attributes(
                        std::string((const char*)req.data(), req.size()));
                    resp.assign(js.begin(), js.end());
                }
                break;
            }
            case OP_CONSOLE: {
                std::string js = controller_handle_console(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_SET_PAUSED: {
                std::string js = controller_handle_set_paused(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_MAIN_MENU: {
                std::string js = controller_handle_main_menu(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_NEW_GAME: {
                std::string js = controller_handle_new_game(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            case OP_QUIT: {
                std::string js = controller_handle_quit(
                    std::string((const char*)req.data(), req.size()));
                resp.assign(js.begin(), js.end());
                break;
            }
            default:
                st = ST_UNKNOWN_OP;
                break;
        }
        if (!send_frame(fd, op, st, req_id, resp)) break;
    }
    close(fd);
}

void* conn_trampoline(void* arg) {
    int fd = (int)(intptr_t)arg;
    handle_conn(fd);
    return NULL;
}

void* accept_loop(void* arg) {
    (void)arg;
    for (;;) {
        int c = accept(g_fd, NULL, NULL);
        if (c < 0) {
            if (errno == EINTR) continue;
            struct timespec ts = {0, 20000000};
            nanosleep(&ts, NULL);
            continue;
        }
        pthread_t th;
        if (pthread_create(&th, NULL, conn_trampoline, (void*)(intptr_t)c) == 0) {
            pthread_detach(th);
        } else {
            close(c);
        }
    }
    return NULL;
}

void fill_addr(struct sockaddr_un* a, const char* name, socklen_t* len) {
    memset(a, 0, sizeof *a);
    a->sun_family = AF_UNIX;
    size_t n = strlen(name);
    if (n > 107) n = 107;
    a->sun_path[0] = 0;
    memcpy(a->sun_path + 1, name, n);
    *len = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + n);
}

}  // namespace

void start_engine_server() {
    uintptr_t base = le_bridge_base();
    if (!valid_ptr(base)) return;
    const char* name = getenv("LE_ENGINE_SOCK");
    if (!name || !*name) name = "le_engine";
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        eng_log("[le_engine] socket failed errno=%d\n", errno);
        return;
    }
    struct sockaddr_un a;
    socklen_t alen = 0;
    fill_addr(&a, name, &alen);
    if (bind(fd, (struct sockaddr*)&a, alen) < 0) {
        eng_log("[le_engine] bind failed name=%s errno=%d\n", name, errno);
        close(fd);
        return;
    }
    if (listen(fd, 16) < 0) {
        eng_log("[le_engine] listen failed errno=%d\n", errno);
        close(fd);
        return;
    }
    g_fd = fd;
    int frame_ok = le_bridge_frame_counter_init();
    pthread_t th;
    if (pthread_create(&th, NULL, accept_loop, NULL) != 0) {
        eng_log("[le_engine] pthread_create failed\n");
        close(fd);
        g_fd = -1;
        return;
    }
    pthread_detach(th);
    eng_log("[le_engine] listening @%s base=0x%lx api=%u proto=%u frame_clock=%d\n", name,
            (unsigned long)base, API_VERSION, PROTO_VERSION, frame_ok);
}

}  // namespace le

extern "C" void le_engine_boot(void) {
    const char* dis = getenv("LE_ENGINE_API");
    if (dis && *dis == '0') return;
    le::controller_boot();
    le::start_engine_server();
}
