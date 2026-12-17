"""Small shared helpers for the extended Linux actions (engine calls on the main thread)."""
from __future__ import annotations

from ..game_link import ObsError
from ..localise import Localiser

FN_STR_DEALLOC = 0x423F3B0
FN_CSTRING_CTOR = 0x424E020
FN_CSTRING_ASSIGN = 0x1992770
FN_PERSISTENT_BUILD = 0x1E41FE0
GS_GLOB = 0x5733568
COUNTRY_DB = 0x5732588
PLANET_DB = 0x5733A08
COLONY_DB = 0x5732590
FLEET_DB = 0x572D078
SYSTEM_DB = 0x572C2A0
SPECIES_DB = 0x5732598
BYPASS_DB = 0x5733AE8
SITE_DB = 0x5733910
SHIPDESIGN_DB = 0x5733AD0
STARBASE_DB = 0x5733A18
FLEET_TEMPLATE_DB = 0x5733A58
MEGA_DB = 0x5733AE0
REF_ID = {"country": 0x20, "planet": 0x18, "colony": 0x10, "fleet": 0x30,
          "leader": 0x20, "system": 0x08, "species": 0x10, "army": 0x10,
          "bypass": 0x08, "site": 0x08, "shipdesign": 0x10, "starbase": 0x08,
          "fleet_template": 0x08, "megastructure": 0x08}
REF_RVA = {"country": COUNTRY_DB, "planet": PLANET_DB, "colony": COLONY_DB,
           "fleet": FLEET_DB, "leader": 0x5732978, "system": SYSTEM_DB,
           "species": SPECIES_DB, "army": 0x5733A68, "bypass": BYPASS_DB,
           "site": SITE_DB, "shipdesign": SHIPDESIGN_DB, "starbase": STARBASE_DB,
           "fleet_template": FLEET_TEMPLATE_DB, "megastructure": MEGA_DB}

_LOC = None


def loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=(
            "main_1_l_english.yml", "main_2_l_english.yml", "main_3_l_english.yml",
            "concepts_l_english.yml", "technology_l_english.yml",
            "megacorp_l_english.yml", "federations_l_english.yml",
            "situations_l_english.yml", "name_lists/initializers_names_l_english.yml",
            "name_lists/common_names_l_english.yml"))
    return _LOC


def u8(link, a):
    b = link.read_bytes(a, 1)
    return b[0] if b else 0


def u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def i32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little", signed=True)


def u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def write_mem(link, addr, data):
    """Bridge `write` accepts at most 64 bytes per command; split larger writes."""
    if isinstance(data, int):
        data = bytes([data])
    mv = memoryview(data)
    for i in range(0, len(mv), 64):
        link._write(addr + i, bytes(mv[i:i + 64]))


def base_addr(link):
    return int(link.status()["base"], 16)


def country_ptr(link):
    c = link.country().get("country")
    if not c:
        raise ObsError("no player country (front end?)")
    return int(c, 16)


def country_id(link):
    return u32(link, country_ptr(link) + 0x20) & 0xFFFFFF


def gs_hours(link):
    base = base_addr(link)
    gs = u64(link, base + GS_GLOB)
    if gs < 0x10000:
        return 0
    return u32(link, gs + 0xC0)


def ref_lookup(link, kind, obj_id):
    """(object ptr, raw id) for a TPdxRef entity; accepts a low 24-bit id or the raw value."""
    base = base_addr(link)
    rva = REF_RVA[kind]
    id_off = REF_ID[kind]
    obj_id = int(obj_id)
    idx = obj_id & 0xFFFFFF
    db = u64(link, base + rva)
    if db < 0x10000:
        return 0, idx
    arr = u64(link, db + 0x18)
    cap = u32(link, db + 0x20)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < cap <= 65536:
        return 0, idx
    if idx < cap:
        p = u64(link, arr + idx * 16 + 8)
        if p > 0x10000:
            raw = u32(link, p + id_off)
            if (raw & 0xFFFFFF) == idx:
                return p, raw
    for i in range(min(cap, 4096)):
        p = u64(link, arr + i * 16 + 8)
        if p < 0x10000:
            continue
        raw = u32(link, p + id_off)
        if (raw & 0xFFFFFF) == idx:
            return p, raw
    return 0, idx


def ref_value(link, kind, obj_id):
    return ref_lookup(link, kind, obj_id)[1]


def species_raw(link, species_id):
    sp, raw = ref_lookup(link, "species", species_id)
    if not sp:
        raise ObsError(f"species {species_id} not found")
    return sp, raw


_PNAME_CACHE = {}


def _pname_key_sane(link, pname_ptr):
    try:
        head = link.read_bytes(pname_ptr + 0x18, 16)
    except ObsError:
        return False
    if len(head) < 16:
        return False
    data = int.from_bytes(head[0:8], "little")
    size = int.from_bytes(head[8:16], "little")
    return data >= 0x10000 and size < 4096


def persistent_name(link, pname_ptr):
    if not pname_ptr:
        return ""
    ck = (getattr(link, "name", ""), pname_ptr)
    hit = _PNAME_CACHE.get(ck)
    if hit is not None:
        return hit
    if not _pname_key_sane(link, pname_ptr):
        return ""
    try:
        text = _call_string(link, FN_PERSISTENT_BUILD, pname_ptr)
    except ObsError:
        return ""
    if len(_PNAME_CACHE) >= 8192:
        _PNAME_CACHE.clear()
    _PNAME_CACHE[ck] = text
    return text


def _call_string(link, rva, *args):
    scratch = link.alloc(0x40)
    link._write(scratch, b"\0" * 0x40)
    link.invoke(rva, scratch, *args)
    return read_cstring(link, scratch)


def read_cstring(link, scratch):
    try:
        data = u64(link, scratch + 0x10)
        size = u64(link, scratch + 0x18)
        cap = u64(link, scratch + 0x20)
        if data < 0x10000 or size == 0 or size > 32768:
            text = ""
        elif data == scratch + 0x20:
            raw = link.read_bytes(data, size)
            text = raw[:size].decode("utf-8", errors="replace")
        else:
            raw = link.read_bytes(data, size)
            text = raw[:size].decode("utf-8", errors="replace") if len(raw) >= size else ""
        if data >= 0x10000 and data != scratch + 0x20:
            try:
                link.invoke(FN_STR_DEALLOC, scratch, data, cap + 1)
            except ObsError:
                pass
        return text
    except ObsError:
        return ""


def make_cstring(link):
    scratch = link.alloc(0x40)
    link._write(scratch, b"\0" * 0x40)
    empty = link.alloc(1)
    link._write(empty, b"\0")
    link.invoke(FN_CSTRING_CTOR, scratch, empty)
    return scratch


def assign_cstring(link, cstring_obj, text):
    data = text.encode("utf-8") + b"\0"
    addr = link.alloc(len(data))
    write_mem(link, addr, data)
    link.invoke(FN_CSTRING_ASSIGN, cstring_obj, addr)


def set_persistent_name(link, pname, text, literal=None):
    assign_cstring(link, pname + 0x8, text)
    if literal is None:
        literal = True
    link._write(pname + 0x38, b"\x01" if literal else b"\x00")


def render_markup(text):
    """Engine rich-text markup -> plain text (subset of ref RenderPdxMarkup)."""
    if not text or not any(ord(ch) < 0x20 and ch not in "\n\t" for ch in text):
        return text
    icon_map = {"trigger_yes": "✓", "trigger_no": "✗",
                "energy": "Energy", "minerals": "Minerals", "food": "Food",
                "influence": "Influence", "unity": "Unity", "alloys": "Alloys",
                "consumer_goods": "Consumer Goods", "physics": "Physics",
                "society": "Society", "engineering": "Engineering"}
    out = []
    i, n = 0, len(text)
    in_icon = False
    icon_frame = False
    icon = []

    def end_icon(space_after):
        nonlocal in_icon
        in_icon = False
        name = "".join(icon)
        if name in icon_map:
            txt = icon_map[name]
        else:
            txt = name
        out.append(txt)
        if txt and space_after:
            out.append(" ")

    while i < n:
        c = text[i]
        oc = ord(c)
        if in_icon:
            if c == "\x13" or c == " " or oc < 0x20:
                if c == "\x13":
                    nxt = text[i + 1] if i + 1 < n else " "
                    end_icon(nxt not in (" ", "\n"))
                    i += 1
                    continue
                end_icon(False)
            else:
                if c == "|":
                    icon_frame = True
                elif not icon_frame:
                    icon.append(c)
                i += 1
                continue
        if c == "[" and i + 1 < n and text[i + 1] == "'":
            close = text.find("]", i + 2)
            if close >= 0:
                inner = text[i + 2:close]
                sep = inner.find("', ")
                out.append(inner[sep + 3:] if sep >= 0 else inner.split("'", 1)[0])
                i = close + 1
                continue
        if c == "\x13":
            in_icon = True
            icon_frame = False
            icon = []
        elif oc >= 0x20 or c == "\n":
            out.append(c)
        elif i + 1 < n and (text[i + 1] in ("!",) or text[i + 1].isalpha()):
            i += 1
        i += 1
    if in_icon:
        end_icon(False)
    tidy = []
    line_start = True
    for ch in out:
        if ch == " " and not line_start and tidy and tidy[-1] == " ":
            continue
        if ch == "\n":
            line_start = True
        elif ch != " ":
            line_start = False
        tidy.append(ch)
    return "".join(tidy)


def resource_names(link):
    base = base_addr(link)
    db = u64(link, base + 0x57542A0)
    if db < 0x10000:
        return []
    arr = u64(link, db + 0x08)
    n = u32(link, db + 0x14)
    if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < n < 256:
        return []
    out = []
    for i in range(n):
        p = u64(link, arr + i * 8)
        out.append(link._string(p + 0x30) if p > 0x10000 else "")
    return out


def make_cost_table(link):
    n = len(resource_names(link))
    tbl = link.alloc(0x840)
    link._write(tbl, (tbl + 8).to_bytes(8, "little"))
    link._write(tbl + 8, (tbl + 0x20).to_bytes(8, "little"))
    link._write(tbl + 0x10, n.to_bytes(4, "little") + n.to_bytes(4, "little"))
    link._write(tbl + 0x18, (0).to_bytes(8, "little"))
    write_mem(link, tbl + 0x20, b"\0" * 0x820)
    return tbl


def read_cost_table(link, tbl):
    names = resource_names(link)
    size = u32(link, tbl + 0x14)
    data = u64(link, tbl + 8)
    out = {}
    for i in range(min(size, len(names))):
        raw = i64(link, data + i * 8)
        if raw > 0 and names[i]:
            out[names[i]] = round(raw / 100000.0, 2)
    return out


def mega_cost(link, type_ptr, country, scope_ptr):
    """Engine cost table for a megastructure type scoped to a country or a megastructure."""
    tbl = make_cost_table(link)
    unit = link.alloc(0x20)
    cid = u32(link, country + 0x20)
    link._write(unit, cid.to_bytes(4, "little") + (0xFFFFFFFF).to_bytes(4, "little")
                + int(scope_ptr).to_bytes(8, "little") + int(type_ptr).to_bytes(8, "little"))
    link.invoke(0x22C0D30, unit, tbl, 100000, 0)
    return read_cost_table(link, tbl)


def mega_cost_for_build(link, type_ptr, country):
    tbl = make_cost_table(link)
    link.invoke(0x2A51CD0, type_ptr, tbl, country, 0)
    return read_cost_table(link, tbl)
