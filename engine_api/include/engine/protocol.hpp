// Wire-level constants for the Engine API binary protocol.
//
// Transport: AF_UNIX abstract socket (default "@le_engine", env LE_ENGINE_SOCK),
// length-framed little-endian messages. The matching decoder lives in rl/engine_client.py.
//   frame header (20 bytes): magic u32=0x5041454c, version u16, op u16, status u16,
//                            flags u16, req_id u32, payload_len u32
#ifndef LE_ENGINE_PROTOCOL_HPP
#define LE_ENGINE_PROTOCOL_HPP

#include <cstdint>
#include <cstddef>

namespace le {

constexpr uint32_t API_VERSION = 2;
constexpr uint16_t PROTO_VERSION = 2;
constexpr uint32_t SCHEMA_VERSION = 1;
constexpr uint32_t ACTION_RESULT_VERSION = 1;
constexpr uint32_t MAGIC = 0x5041454cU;  // "LEAP" little endian
constexpr uint32_t INVALID_ID = 0xFFFFFFFFU;

enum Op : uint16_t {
    OP_PING = 1,
    OP_HELLO = 2,
    OP_CATALOG = 3,
    OP_SNAPSHOT = 4,
    OP_EXECUTE = 5,
    OP_LIST_ACTIONS = 6,
    OP_EXECUTE_BATCH = 7,
    // Reserved interface slots (return ST_NOT_IMPLEMENTED until implemented).
    OP_OBSERVE = 8,
    OP_QUERY_MASK = 9,
    OP_ADVANCE = 10,
    OP_CHECKPOINT = 11,
    OP_RESTORE = 12,
    OP_POLL_EVENTS = 13,
    // Controller interface (JSON payloads).
    OP_CONTROLLER_CONFIG = 14,
    OP_CONTROLLER_STATUS = 15,
    OP_CONTROLLER_POLL = 16,
    OP_CONTROLLER_SUBMIT = 17,
    OP_TRACE_QUERY = 18,
    OP_RECEIPTS_QUERY = 19,
    // Controller, observation and environment JSON ops.
    OP_ACTION_CATALOG = 20,
    OP_TRAJECTORY_QUERY = 21,
    OP_ENV_RESET = 22,
    OP_CANDIDATES = 23,
    // In-process save / load (keep one engine resident and switch states without restarting).
    OP_SAVEGAME = 24,
    OP_LOADSAVE = 25,
    OP_OBSERVE_FLEETS = 26,
    // Batch per-ship post-modifier attributes (evasion/hardening/weapons) evaluated by
    // the game's own native functions on the main thread.
    OP_SHIP_ATTRIBUTES = 27,
    // Interactive menu / session controls.
    OP_CONSOLE = 28,       // JSON {"line":"..."} -> CConsole::RunCommandNow
    OP_SET_PAUSED = 29,    // JSON {"paused":bool,"speed"?:1..5}
    OP_MAIN_MENU = 30,     // JSON {"wait_ms"?} -> resign to front end
    OP_NEW_GAME = 31,      // JSON {"design"?,"wait_ms"?} -> quick-start new game
    OP_QUIT = 32,          // clean CApplication quit
};

enum Status : uint16_t {
    ST_OK = 0,
    ST_BAD_FRAME = 1,
    ST_BAD_VERSION = 2,
    ST_UNKNOWN_OP = 3,
    ST_INTERNAL = 4,
    ST_NOT_IN_GAME = 5,
    ST_NOT_FOUND = 6,
    ST_INVALID = 7,
    ST_ENGINE_REJECT = 8,
    ST_IO = 9,
    ST_NOT_IMPLEMENTED = 10,
};

enum ColType : uint8_t {
    CT_U8 = 0,
    CT_U16 = 1,
    CT_U32 = 2,
    CT_I32 = 3,
    CT_U64 = 4,
    CT_I64 = 5,
    CT_F32 = 6,
    CT_F64 = 7,
    CT_STR = 8,
};

enum TableKind : uint32_t {
    TK_COUNTRIES = 1,
    TK_SYSTEMS = 2,
    TK_HYPERLANES = 3,
    TK_PLANETS = 4,
    TK_FLEETS = 5,
    TK_RESEARCH = 6,
    TK_RESOURCES = 7,
    TK_TECHNOLOGIES = 8,
    TK_ACTIONS = 9,
};

constexpr uint32_t FRAME_HEADER_SIZE = 20;
constexpr uint32_t MAX_FRAME_PAYLOAD = 16 * 1024 * 1024;
constexpr uint32_t MAX_BATCH_ACTIONS = 256;
constexpr uint32_t MAX_ACTION_PARAMS = 32;

}  // namespace le

#endif
