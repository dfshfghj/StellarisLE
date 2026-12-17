#include "engine/wire.hpp"

#include <cstring>

namespace le {

void put_u8(std::vector<uint8_t>& o, uint8_t v) { o.push_back(v); }
void put_u16(std::vector<uint8_t>& o, uint16_t v) {
    o.push_back((uint8_t)(v & 0xff));
    o.push_back((uint8_t)((v >> 8) & 0xff));
}
void put_u32(std::vector<uint8_t>& o, uint32_t v) {
    for (int i = 0; i < 4; i++) o.push_back((uint8_t)((v >> (8 * i)) & 0xff));
}
void put_u64(std::vector<uint8_t>& o, uint64_t v) {
    for (int i = 0; i < 8; i++) o.push_back((uint8_t)((v >> (8 * i)) & 0xff));
}
void put_i32(std::vector<uint8_t>& o, int32_t v) { put_u32(o, (uint32_t)v); }
void put_i64(std::vector<uint8_t>& o, int64_t v) { put_u64(o, (uint64_t)v); }
void put_f32(std::vector<uint8_t>& o, float v) {
    uint32_t b = 0;
    memcpy(&b, &v, 4);
    put_u32(o, b);
}
void put_f64(std::vector<uint8_t>& o, double v) {
    uint64_t b = 0;
    memcpy(&b, &v, 8);
    put_u64(o, b);
}
void put_str(std::vector<uint8_t>& o, const std::string& s) {
    put_u32(o, (uint32_t)s.size());
    o.insert(o.end(), s.begin(), s.end());
}

uint16_t get_u16(const uint8_t* p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}
uint32_t get_u32(const uint8_t* p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

bool BinReader::read_u8(uint8_t& v) {
    if (!need(1)) return false;
    v = p[pos++];
    return true;
}
bool BinReader::read_u16(uint16_t& v) {
    if (!need(2)) return false;
    v = get_u16(p + pos);
    pos += 2;
    return true;
}
bool BinReader::read_u32(uint32_t& v) {
    if (!need(4)) return false;
    v = get_u32(p + pos);
    pos += 4;
    return true;
}
bool BinReader::read_u64(uint64_t& v) {
    if (!need(8)) return false;
    v = 0;
    for (int i = 0; i < 8; i++) v |= ((uint64_t)p[pos + i]) << (8 * i);
    pos += 8;
    return true;
}
bool BinReader::read_f32(float& v) {
    uint32_t b = 0;
    if (!read_u32(b)) return false;
    memcpy(&v, &b, 4);
    return true;
}
bool BinReader::read_f64(double& v) {
    uint64_t b = 0;
    if (!read_u64(b)) return false;
    memcpy(&v, &b, 8);
    return true;
}
bool BinReader::read_bytes(uint8_t* dst, size_t k) {
    if (!need(k)) return false;
    if (k) memcpy(dst, p + pos, k);
    pos += k;
    return true;
}
bool BinReader::read_str(std::string& out) {
    uint32_t n = 0;
    if (!read_u32(n)) return false;
    if (!need(n)) return false;
    out.assign((const char*)p + pos, n);
    pos += n;
    return true;
}

uint32_t StrTable::intern(const std::string& s) {
    auto it = m.find(s);
    if (it != m.end()) return it->second;
    uint32_t id = (uint32_t)v.size();
    v.push_back(s);
    m.emplace(s, id);
    return id;
}

void Table::add_col(const std::string& name, StrTable& st, uint8_t type, uint32_t elem,
                    std::vector<uint8_t>&& data) {
    Col c;
    c.name_id = st.intern(name);
    c.type = type;
    c.elem_size = elem;
    c.data = std::move(data);
    cols.push_back(std::move(c));
}

void col_u8(Table& t, StrTable& st, const std::string& n, const std::vector<uint8_t>& v) {
    std::vector<uint8_t> d = v;
    t.add_col(n, st, CT_U8, 1, std::move(d));
}
void col_u16(Table& t, StrTable& st, const std::string& n, const std::vector<uint16_t>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 2);
    for (auto x : v) put_u16(d, x);
    t.add_col(n, st, CT_U16, 2, std::move(d));
}
void col_u32(Table& t, StrTable& st, const std::string& n, const std::vector<uint32_t>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 4);
    for (auto x : v) put_u32(d, x);
    t.add_col(n, st, CT_U32, 4, std::move(d));
}
void col_i32(Table& t, StrTable& st, const std::string& n, const std::vector<int32_t>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 4);
    for (auto x : v) put_i32(d, x);
    t.add_col(n, st, CT_I32, 4, std::move(d));
}
void col_u64(Table& t, StrTable& st, const std::string& n, const std::vector<uint64_t>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 8);
    for (auto x : v) put_u64(d, x);
    t.add_col(n, st, CT_U64, 8, std::move(d));
}
void col_i64(Table& t, StrTable& st, const std::string& n, const std::vector<int64_t>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 8);
    for (auto x : v) put_i64(d, x);
    t.add_col(n, st, CT_I64, 8, std::move(d));
}
void col_f32(Table& t, StrTable& st, const std::string& n, const std::vector<float>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 4);
    for (auto x : v) put_f32(d, x);
    t.add_col(n, st, CT_F32, 4, std::move(d));
}
void col_f64(Table& t, StrTable& st, const std::string& n, const std::vector<double>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 8);
    for (auto x : v) put_f64(d, x);
    t.add_col(n, st, CT_F64, 8, std::move(d));
}
void col_str(Table& t, StrTable& st, const std::string& n,
             const std::vector<std::string>& v) {
    std::vector<uint8_t> d;
    d.reserve(v.size() * 4);
    for (const auto& s : v) put_u32(d, st.intern(s));
    t.add_col(n, st, CT_STR, 4, std::move(d));
}

void serialize_tables(std::vector<uint8_t>& out, const StrTable& st,
                      const std::vector<Table>& tables) {
    put_u32(out, (uint32_t)st.v.size());
    for (const auto& s : st.v) put_str(out, s);
    put_u32(out, (uint32_t)tables.size());
    for (const auto& t : tables) {
        put_u32(out, t.kind);
        put_u32(out, t.rows);
        put_u32(out, (uint32_t)t.cols.size());
        for (const auto& c : t.cols) {
            put_u32(out, c.name_id);
            put_u8(out, c.type);
            put_u8(out, 0);
            put_u16(out, 0);
            put_u32(out, c.elem_size);
            put_u32(out, (uint32_t)c.data.size());
            out.insert(out.end(), c.data.begin(), c.data.end());
        }
    }
}

}  // namespace le
