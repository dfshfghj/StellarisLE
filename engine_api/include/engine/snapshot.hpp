// State snapshot, static catalog and handshake payload builders.
#ifndef LE_ENGINE_SNAPSHOT_HPP
#define LE_ENGINE_SNAPSHOT_HPP

#include <cstdint>
#include <vector>

namespace le {

std::vector<uint8_t> make_snapshot_payload(uintptr_t base, uint64_t static_version);
std::vector<uint8_t> make_catalog_payload(uintptr_t base);
std::vector<uint8_t> make_hello_payload(uintptr_t base);

}  // namespace le

#endif
