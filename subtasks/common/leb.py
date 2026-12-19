"""LEB -- a compact columnar binary format for the JSONL datasets.

Why
---
The combat dataset is JSONL.  Measured on `samples.jsonl`: of 425,876 bytes per record
(one day of 20 arenas), **245,481 bytes (57.6%) are key names** and only 106,535 are
values.  Repeating `"hull_max"`, `"forward_x"`, `"ship_class"` for every one of ~760
ships per record is pure waste.

Layout
------
A `.leb` file is a sequence of *blocks* of records, each block columnar and zstd
compressed:

    magic  "LEB1"  4 bytes
    u8     version  (1)
    u8     flags    (bit0: blocks are zstd-compressed)
    u16    reserved
    u32    schema_len
    bytes  schema   (UTF-8 JSON, see below)
    u32    block_size (records per block, informational)
    u64    record_count
    u32    block_count
    u64    index_offset
    ... blocks ...
    index: block_count x (u64 offset, u32 nrec, u32 comp_len)

A block is:

    u32 nrec
    u32 ncol
    u32 raw_len                 (column blob size before zstd)
    bytes columns               (zstd of the `raw_len` column blob)

The column blob is `ncol` columns, each `u32 len` + `bytes data`, in schema DFS order.

Schema (JSON)
-------------
    node := {"k":"obj","f":[{"n":name,"o":optional,"v":node}, ...]}
          | {"k":"arr","e":node}
          | {"k":"leaf","t":"i"|"f"|"s"|"b"}

Columns, in DFS order:
  * every leaf       -> one value column
  * every array      -> one count column (number of elements per occurrence)
  * every optional object field -> one presence column (1 bit per occurrence)

So key names are stored **once per file**, not once per value.

Value encodings (first byte of a column selects the variant):

    i: 0 zigzag varint | 1 delta+zigzag varint
    f: 0 raw f64 | 1 dict f64 | 2 raw f32 (only if lossless) | 3 dict f32
    s: 0 dict | 1 raw
    b: 0 bitmap
    counts/presence: varint / bitmap

Python API
----------
    from subtasks.common.leb import LebWriter, iter_records, read_all, convert_jsonl

    with LebWriter("x.leb", schema=None) as w:   # schema inferred from first records
        for rec in records: w.write(rec)

    for rec in iter_records("x.leb"): ...

    convert_jsonl("samples.jsonl")               # -> samples.leb, JSONL kept

CLI
---
    python -m subtasks.common.leb convert DIR [DIR ...]   # all *.jsonl -> *.leb
    python -m subtasks.common.leb info FILE.leb
    python -m subtasks.common.leb dump FILE.leb [--limit N]
"""

from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

MAGIC = b"LEB1"
VERSION = 1
FLAG_ZSTD = 1

try:  # zstd is optional: falls back to zlib (still correct, a bit larger)
    import zstandard as _zstd
except Exception:  # pragma: no cover
    _zstd = None


# --------------------------------------------------------------------------- codecs
def _compress(data: bytes, level: int = 3) -> bytes:
    if _zstd is None:
        return zlib.compress(data, 6)
    return _zstd.ZstdCompressor(level=level).compress(data)


def _decompress(data: bytes) -> bytes:
    if _zstd is None:
        return zlib.decompress(data)
    return _zstd.ZstdDecompressor().decompress(data)


def _varint(n: int, out: bytearray) -> None:
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return


def _zigzag(n: int) -> int:
    return (n << 1) if n >= 0 else ((-n << 1) - 1)


def _unzigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


class _Reader:
    __slots__ = ("b", "i")

    def __init__(self, b: bytes):
        self.b = b
        self.i = 0

    def uvarint(self) -> int:
        b = self.b
        i = self.i
        shift = 0
        n = 0
        while True:
            c = b[i]
            i += 1
            n |= (c & 0x7F) << shift
            if not (c & 0x80):
                break
            shift += 7
        self.i = i
        return n

    def take(self, n: int) -> bytes:
        out = self.b[self.i:self.i + n]
        self.i += n
        return out


# --------------------------------------------------------------------------- schema
def _merge(node, value):
    """Merge `value` into schema `node` (returns the possibly-new node)."""
    if isinstance(value, dict):
        if node is None or node.get("k") != "obj":
            node = {"k": "obj", "f": [], "occ": 0, "nul": (node or {}).get("nul", 0)}
        node["occ"] = node.get("occ", 0) + 1
        fields = {f["n"]: f for f in node["f"]}
        for k, v in value.items():
            f = fields.get(k)
            if f is None:
                f = {"n": k, "o": False, "c": 0, "v": None}
                node["f"].append(f)
                fields[k] = f
            f["c"] += 1
            f["v"] = _merge(f["v"], v)
        return node
    if isinstance(value, list):
        if node is None or node.get("k") != "arr":
            node = {"k": "arr", "e": None, "occ": 0, "nul": (node or {}).get("nul", 0)}
        node["occ"] = node.get("occ", 0) + 1
        for e in value:
            node["e"] = _merge(node["e"], e)
        if node["e"] is None:
            node["e"] = {"k": "leaf", "t": "s", "occ": 0}
        return node
    if value is None:
        if node is None:
            node = {"k": "leaf", "t": None, "occ": 0, "nul": 0}
        node["occ"] = node.get("occ", 0) + 1
        node["nul"] = node.get("nul", 0) + 1
        return node
    if isinstance(value, bool):
        t = "b"
    elif isinstance(value, int):
        t = "i"
    elif isinstance(value, float):
        t = "f"
    else:
        t = "s"
    if node is None or node.get("k") != "leaf":
        node = {"k": "leaf", "t": t, "occ": 0, "nul": (node or {}).get("nul", 0)}
    node["occ"] = node.get("occ", 0) + 1
    if node["t"] is None:
        node["t"] = t
    elif node["t"] != t:
        if {node["t"], t} == {"i", "f"}:
            node["t"] = "f"
            node["mixed"] = True
        else:
            node["t"] = "s"
    return node


def infer_schema(records) -> dict:
    """Build a schema from an iterable of records (all records are scanned)."""
    root = None
    for r in records:
        root = _merge(root, r)
    if root is None:
        root = {"k": "obj", "f": [], "occ": 0}
    _finalize(root)
    return root


def _finalize(node) -> None:
    k = node.get("k")
    if node.get("nul"):
        node["nullable"] = True
    node.pop("nul", None)
    if k == "obj":
        occ = node.get("occ", 0)
        node.pop("occ", None)
        for f in node["f"]:
            f["o"] = bool(f.get("c", occ) < occ)
            f.pop("c", None)
            if f["v"] is None:
                f["v"] = {"k": "leaf", "t": "s"}
            _finalize(f["v"])
    elif k == "arr":
        node.pop("occ", None)
        _finalize(node["e"])
    else:
        node.pop("occ", None)
        if node.get("t") is None:
            node["t"] = "s"


def _annotate(node, path: str) -> None:
    node["path"] = path
    if node["k"] == "obj":
        for f in node["f"]:
            _annotate(f["v"], path + "." + f["n"])
    elif node["k"] == "arr":
        _annotate(node["e"], path + "[]")


def _strip_paths(node) -> None:
    node.pop("path", None)
    if node["k"] == "obj":
        for f in node["f"]:
            _strip_paths(f["v"])
    elif node["k"] == "arr":
        _strip_paths(node["e"])


def _columns(node, out: list) -> None:
    """DFS: append (kind, type) for every column."""
    if node.get("nullable"):
        out.append(("nul", "b"))
    k = node["k"]
    if k == "leaf":
        if node.get("mixed"):
            out.append(("intbit", "b"))
        out.append(("val", node["t"]))
    elif k == "arr":
        out.append(("cnt", "i"))
        _columns(node["e"], out)
    else:
        for f in node["f"]:
            if f["o"]:
                out.append(("pres", "b"))
            _columns(f["v"], out)


def _number(node) -> int:
    """Annotate every node with its column count (`_n`) and return the total."""
    k = node["k"]
    if k == "leaf":
        inner = 2 if node.get("mixed") else 1
    elif k == "arr":
        inner = 1 + _number(node["e"])
    else:
        inner = 0
        for f in node["f"]:
            inner += (1 if f["o"] else 0) + _number(f["v"])
    node["_n"] = (1 if node.get("nullable") else 0) + inner
    return node["_n"]


def _count_cols(node) -> int:
    n = node.get("_n")
    if n is None:
        n = _number(node)
    return n


def _inner_cols(node) -> int:
    return _count_cols(node) - (1 if node.get("nullable") else 0)


# --------------------------------------------------------------------------- block encode
def _encode_node(node, value, cols: list, base: int) -> int:
    """Encode `value` into the columns starting at `base` (static column positions)."""
    if node.get("nullable"):
        isnull = value is None
        cols[base].append(1 if isnull else 0)
        base += 1
        if isnull:
            return base + _inner_cols(node)
    k = node["k"]
    if k == "leaf":
        if node.get("mixed"):
            cols[base].append(1 if (isinstance(value, int) and not isinstance(value, bool)) else 0)
            base += 1
            value = float(value)
        cols[base].append(value)
        return base + 1
    if k == "arr":
        cols[base].append(len(value))
        for e in value:
            _encode_node(node["e"], e, cols, base + 1)
        return base + 1 + _count_cols(node["e"])
    idx = base
    for f in node["f"]:
        present = isinstance(value, dict) and f["n"] in value
        if f["o"]:
            cols[idx].append(1 if present else 0)
            idx += 1
        elif not present:
            raise ValueError("record does not match schema: missing %r" % f["n"])
        if present:
            _encode_node(f["v"], value[f["n"]], cols, idx)
        idx += _count_cols(f["v"])
    return idx


# --------------------------------------------------------------------------- block decode
def _decode_node(node, cursors: list, base: int):
    """Decode the columns starting at `base` into a value."""
    if node.get("nullable"):
        if cursors[base].pop():
            return None, base + 1 + _inner_cols(node)
        base += 1
    k = node["k"]
    if k == "leaf":
        wasint = bool(cursors[base].pop()) if node.get("mixed") else False
        if node.get("mixed"):
            base += 1
        v = cursors[base].pop()
        return (int(v) if wasint else v), base + 1
    if k == "arr":
        n = cursors[base].pop()
        arr = []
        for _ in range(n):
            v, _ = _decode_node(node["e"], cursors, base + 1)
            arr.append(v)
        return arr, base + 1 + _count_cols(node["e"])
    out = {}
    idx = base
    for f in node["f"]:
        present = True
        if f["o"]:
            present = bool(cursors[idx].pop())
            idx += 1
        if present:
            v, _ = _decode_node(f["v"], cursors, idx)
            out[f["n"]] = v
        idx += _count_cols(f["v"])
    return out, idx

# --------------------------------------------------------------------------- leaf codecs
def _enc_ints(vals: list) -> bytes:
    raw = bytearray()
    for v in vals:
        _varint(_zigzag(int(v)), raw)
    d = bytearray()
    prev = 0
    for v in vals:
        v = int(v)
        _varint(_zigzag(v - prev), d)
        prev = v
    body, mode = (bytes(d), 1) if len(d) < len(raw) else (bytes(raw), 0)
    return bytes([mode]) + body


def _enc_floats(vals: list) -> bytes:
    import array
    raw64 = array.array("d", vals).tobytes()
    uniq: list = []
    seen: dict = {}
    inds = bytearray()
    for v in vals:
        i = seen.get(v)
        if i is None:
            i = seen[v] = len(uniq)
            uniq.append(v)
        _varint(i, inds)
    inds = bytes(inds)
    dict64 = struct.pack("<I", len(uniq)) + array.array("d", uniq).tobytes() + inds
    f32 = array.array("f", vals)
    lossless = all(float(a) == b for a, b in zip(f32, vals))
    cands = [(0, raw64), (1, dict64)]
    if lossless:
        cands.append((2, f32.tobytes()))
        u32 = array.array("f", uniq)
        if all(float(a) == b for a, b in zip(u32, uniq)):
            cands.append((3, struct.pack("<I", len(uniq)) + u32.tobytes() + inds))
    mode, body = min(cands, key=lambda kv: len(kv[1]))
    return bytes([mode]) + body


def _enc_strs(vals: list) -> bytes:
    uniq: list = []
    seen: dict = {}
    inds = bytearray()
    for v in vals:
        i = seen.get(v)
        if i is None:
            i = seen[v] = len(uniq)
            uniq.append(v)
        _varint(i, inds)
    d = bytearray()
    _varint(len(uniq), d)
    for s in uniq:
        b = str(s).encode("utf-8")
        _varint(len(b), d)
        d += b
    d += inds
    raw = bytearray()
    for s in vals:
        b = str(s).encode("utf-8")
        _varint(len(b), raw)
        raw += b
    body, mode = (bytes(d), 0) if len(d) <= len(raw) else (bytes(raw), 1)
    return bytes([mode]) + body


def _enc_bools(vals: list) -> bytes:
    bits = bytearray((len(vals) + 7) // 8)
    for i, v in enumerate(vals):
        if v:
            bits[i >> 3] |= 1 << (i & 7)
    return bytes([0]) + bytes(bits)


def _enc_col(kind: str, typ: str, vals: list) -> bytes:
    if kind in ("pres", "nul"):
        body = _enc_bools(vals)
    elif kind == "cnt":
        body = _enc_ints(vals)
    elif typ == "i":
        body = _enc_ints(vals)
    elif typ == "f":
        body = _enc_floats(vals)
    elif typ == "b":
        body = _enc_bools(vals)
    else:
        body = _enc_strs(vals)
    return struct.pack("<I", len(vals)) + body


def _dec_col(kind: str, typ: str, data: bytes) -> list:
    """Decode one column; the first u32 is the number of values."""
    (n,) = struct.unpack_from("<I", data, 0)
    body = data[4:]
    mode = body[0]
    if kind in ("pres", "nul", "intbit") or typ == "b":
        return [bool(body[1 + (i >> 3)] >> (i & 7) & 1) for i in range(n)]
    if typ == "f":
        import array
        if mode in (0, 2):
            arr = array.array("d" if mode == 0 else "f")
            arr.frombytes(body[1:])
            return [float(x) for x in arr]
        (nuniq,) = struct.unpack_from("<I", body, 1)
        size = 8 if mode == 1 else 4
        uniq = array.array("d" if mode == 1 else "f")
        uniq.frombytes(body[5:5 + nuniq * size])
        r = _Reader(body[5 + nuniq * size:])
        return [float(uniq[r.uvarint()]) for _ in range(n)]
    r = _Reader(body)
    r.i = 1
    if typ == "i":
        out = []
        if mode == 0:
            for _ in range(n):
                out.append(_unzigzag(r.uvarint()))
        else:
            prev = 0
            for _ in range(n):
                prev += _unzigzag(r.uvarint())
                out.append(prev)
        return out
    if mode == 0:
        nuniq = r.uvarint()
        uniq = []
        for _ in range(nuniq):
            ln = r.uvarint()
            uniq.append(r.take(ln).decode())
        return [uniq[r.uvarint()] for _ in range(n)]
    out = []
    for _ in range(n):
        ln = r.uvarint()
        out.append(r.take(ln).decode())
    return out

# --------------------------------------------------------------------------- file IO
class LebWriter:
    """Streaming writer.  Records are buffered into blocks of `block_size`.

    `schema` may be given (fixed layout) or None, in which case it is inferred from the
    first 64 records -- pass a schema when the stream is long and the first records may
    not exercise every optional field.
    """

    def __init__(self, path, schema: dict | None = None, block_size: int = 64,
                 compression: int = 3):
        self.path = Path(path)
        self.block_size = max(1, int(block_size))
        self.compression = compression
        self.schema = schema
        self._buf: list = []
        self._blocks: list = []
        self._fh = None
        self._count = 0
        self._ready = False
        if schema is not None:
            self._prepare()

    def _prepare(self) -> None:
        if self.schema is None:
            self.schema = infer_schema(self._buf)
        _annotate(self.schema, "")
        _number(self.schema)
        cols: list = []
        _columns(self.schema, cols)
        self._cols = cols
        _strip_paths(self.schema)
        self._ready = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def write(self, rec) -> None:
        if not self._ready:
            self._buf.append(rec)
            if len(self._buf) >= 64:
                self._prepare()
            return
        self._buf.append(rec)
        if len(self._buf) >= self.block_size:
            self._flush()

    def _open(self) -> None:
        self._fh = open(self.path, "wb")
        schema_bytes = json.dumps(self.schema, ensure_ascii=False,
                                  separators=(",", ":")).encode()
        self._fh.write(MAGIC + bytes([VERSION, FLAG_ZSTD, 0, 0]))
        self._fh.write(struct.pack("<I", len(schema_bytes)))
        self._fh.write(schema_bytes)
        self._fh.write(struct.pack("<I", self.block_size))
        self._off_records = self._fh.tell()
        self._fh.write(struct.pack("<Q", 0))
        self._fh.write(struct.pack("<I", 0))
        self._off_index = self._fh.tell()
        self._fh.write(struct.pack("<Q", 0))

    def _flush(self) -> None:
        if not self._buf:
            return
        if self._fh is None:
            self._open()
        cols: list = [[] for _ in self._cols]
        for rec in self._buf:
            _encode_node(self.schema, rec, cols, 0)
        blob = bytearray()
        for i, (kind, typ) in enumerate(self._cols):
            data = _enc_col(kind, typ, cols[i])
            blob += struct.pack("<I", len(data)) + data
        comp = _compress(bytes(blob), self.compression)
        off = self._fh.tell()
        self._fh.write(struct.pack("<III", len(self._buf), len(self._cols), len(blob)))
        self._fh.write(comp)
        self._blocks.append((off, len(self._buf), len(comp)))
        self._count += len(self._buf)
        self._buf = []

    def close(self) -> None:
        if not self._ready:
            self._prepare()
        if self._fh is None:
            self._open()
        if self._buf:
            self._flush()
        index_off = self._fh.tell()
        for off, nrec, clen in self._blocks:
            self._fh.write(struct.pack("<QII", off, nrec, clen))
        self._fh.seek(self._off_records)
        self._fh.write(struct.pack("<Q", self._count))
        self._fh.seek(self._off_index - 4)
        self._fh.write(struct.pack("<I", len(self._blocks)))
        self._fh.seek(self._off_index)
        self._fh.write(struct.pack("<Q", index_off))
        self._fh.close()
        self._fh = None


def _read_header(f) -> dict:
    magic = f.read(4)
    if magic != MAGIC:
        raise ValueError(f"not a LEB file: {magic!r}")
    ver, flags, _r = struct.unpack("<BBH", f.read(4))
    (schema_len,) = struct.unpack("<I", f.read(4))
    schema = json.loads(f.read(schema_len).decode())
    (block_size,) = struct.unpack("<I", f.read(4))
    (nrecords,) = struct.unpack("<Q", f.read(8))
    (nblocks,) = struct.unpack("<I", f.read(4))
    (index_off,) = struct.unpack("<Q", f.read(8))
    return {"version": ver, "flags": flags, "schema": schema, "block_size": block_size,
            "records": nrecords, "blocks": nblocks, "index_offset": index_off}


def iter_records(path):
    """Yield records from a .leb file (block by block)."""
    with open(path, "rb") as f:
        hdr = _read_header(f)
        schema = hdr["schema"]
        _annotate(schema, "")
        _number(schema)
        cols_def: list = []
        _columns(schema, cols_def)
        ncol = len(cols_def)
        f.seek(hdr["index_offset"])
        index = [struct.unpack("<QII", f.read(16)) for _ in range(hdr["blocks"])]
        for off, nrec, clen in index:
            f.seek(off)
            n, nc, _rawlen = struct.unpack("<III", f.read(12))
            blob = _decompress(f.read(clen))
            r = _Reader(blob)
            cols = []
            for _ in range(nc):
                (ln,) = struct.unpack("<I", r.take(4))
                cols.append(r.take(ln))
            cursors = [list(reversed(_dec_col(kind, typ, cols[i]))) for i, (kind, typ) in enumerate(cols_def)]
            for _ in range(n):
                rec, _ = _decode_node(schema, cursors, 0)
                yield rec


def read_all(path) -> list:
    return list(iter_records(path))


def convert_jsonl(src, dst=None, block_size: int = 64) -> dict:
    """Convert one JSONL file to .leb.  The JSONL file is never modified."""
    src = Path(src)
    dst = Path(dst) if dst else src.with_suffix(".leb")
    recs = [json.loads(line) for line in open(src, encoding="utf-8") if line.strip()]
    schema = infer_schema(recs)
    w = LebWriter(dst, schema=schema, block_size=block_size)
    for r in recs:
        w.write(r)
    w.close()
    return {"src": str(src), "dst": str(dst), "records": len(recs),
            "json_bytes": src.stat().st_size, "leb_bytes": dst.stat().st_size}


def convert_tree(root, pattern: str = "*.jsonl", skip_existing: bool = False) -> list:
    """Convert every `*.jsonl` under `root` (recursively) to a sibling `.leb`.

    The JSONL files are kept.  Returns a list of convert_jsonl() result dicts.
    """
    out = []
    for src in sorted(Path(root).rglob(pattern)):
        dst = src.with_suffix(".leb")
        if skip_existing and dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
            continue
        out.append(convert_jsonl(src, dst))
    return out


def _collect_cols(schema: dict) -> list:
    _annotate(schema, "")
    cols: list = []
    _columns(schema, cols)
    _strip_paths(schema)
    return cols


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "convert":
        for d in argv[1:]:
            p = Path(d)
            if p.is_dir():
                res = convert_tree(p)
            else:
                res = [convert_jsonl(p)]
            for r in res:
                print("%-40s %9d -> %8d  (%.1fx)" % (
                    Path(r["dst"]).name, r["json_bytes"], r["leb_bytes"],
                    r["json_bytes"] / max(1, r["leb_bytes"])), flush=True)
    elif cmd == "info":
        for d in argv[1:]:
            with open(d, "rb") as f:
                h = _read_header(f)
            print("%s: %d records, %d blocks, %d columns, block_size=%d" % (
                d, h["records"], h["blocks"], len(_collect_cols(h["schema"])), h["block_size"]))
    elif cmd == "dump":
        lim = 10 ** 9
        if "--limit" in argv:
            lim = int(argv[argv.index("--limit") + 1])
        for i, rec in enumerate(iter_records(argv[1])):
            print(json.dumps(rec, ensure_ascii=False)[:500])
            if i + 1 >= lim:
                break
    else:
        print("unknown command", cmd)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
