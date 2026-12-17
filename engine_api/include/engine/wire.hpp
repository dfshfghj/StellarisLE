// Binary reader/writer helpers and self-describing column tables.
#ifndef LE_ENGINE_WIRE_HPP
#define LE_ENGINE_WIRE_HPP

#include <cstdint>
#include <cstddef>
#include <string>
#include <unordered_map>
#include <vector>

#include "engine/protocol.hpp"

namespace le {

void put_u8(std::vector<uint8_t>& o, uint8_t v);
void put_u16(std::vector<uint8_t>& o, uint16_t v);
void put_u32(std::vector<uint8_t>& o, uint32_t v);
void put_u64(std::vector<uint8_t>& o, uint64_t v);
void put_i32(std::vector<uint8_t>& o, int32_t v);
void put_i64(std::vector<uint8_t>& o, int64_t v);
void put_f32(std::vector<uint8_t>& o, float v);
void put_f64(std::vector<uint8_t>& o, double v);
void put_str(std::vector<uint8_t>& o, const std::string& s);

uint16_t get_u16(const uint8_t* p);
uint32_t get_u32(const uint8_t* p);

struct BinReader {
    const uint8_t* p;
    size_t n, pos;
    BinReader(const uint8_t* d, size_t len) : p(d), n(len), pos(0) {}
    bool need(size_t k) const { return pos + k <= n; }
    bool read_u8(uint8_t& v);
    bool read_u16(uint16_t& v);
    bool read_u32(uint32_t& v);
    bool read_u64(uint64_t& v);
    bool read_f32(float& v);
    bool read_f64(double& v);
    bool read_bytes(uint8_t* dst, size_t k);
    bool read_str(std::string& out);
};

struct StrTable {
    std::vector<std::string> v;
    std::unordered_map<std::string, uint32_t> m;
    uint32_t intern(const std::string& s);
};

struct Table {
    uint32_t kind = 0;
    uint32_t rows = 0;
    struct Col {
        uint32_t name_id = 0;
        uint8_t type = 0;
        uint32_t elem_size = 0;
        std::vector<uint8_t> data;
    };
    std::vector<Col> cols;
    void add_col(const std::string& name, StrTable& st, uint8_t type, uint32_t elem,
                 std::vector<uint8_t>&& data);
};

void col_u8(Table& t, StrTable& st, const std::string& n, const std::vector<uint8_t>& v);
void col_u16(Table& t, StrTable& st, const std::string& n, const std::vector<uint16_t>& v);
void col_u32(Table& t, StrTable& st, const std::string& n, const std::vector<uint32_t>& v);
void col_i32(Table& t, StrTable& st, const std::string& n, const std::vector<int32_t>& v);
void col_u64(Table& t, StrTable& st, const std::string& n, const std::vector<uint64_t>& v);
void col_i64(Table& t, StrTable& st, const std::string& n, const std::vector<int64_t>& v);
void col_f32(Table& t, StrTable& st, const std::string& n, const std::vector<float>& v);
void col_f64(Table& t, StrTable& st, const std::string& n, const std::vector<double>& v);
void col_str(Table& t, StrTable& st, const std::string& n,
             const std::vector<std::string>& v);

void serialize_tables(std::vector<uint8_t>& out, const StrTable& st,
                      const std::vector<Table>& tables);

}  // namespace le

#endif
