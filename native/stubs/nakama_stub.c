/* Stub for libnakama-sdk.so (38 MB).
 *
 * The engine imports exactly ONE symbol from it:
 *   Nakama::createDefaultClient(Nakama::NClientParameters const&)
 * which returns a std::shared_ptr (two pointers, RAX:RDX on SysV).  Nakama is the networked
 * multiplayer transport; returning an empty shared_ptr makes the engine treat multiplayer as
 * unavailable, exactly as it does when the network is down.
 */
struct SharedPtr { void* ptr; void* control_block; };

struct SharedPtr _ZN6Nakama19createDefaultClientERKNS_17NClientParametersE(const void* params) {
    (void)params;
    struct SharedPtr r = { 0, 0 };
    return r;
}
