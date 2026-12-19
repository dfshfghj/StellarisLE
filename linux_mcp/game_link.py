"""Client for the lible_obs abstract Unix socket (Stellaris 4.5.2 observation bridge).

The bridge speaks one text command per connection and answers, then closes:

    screen    screen=ingame cur=0x... frontend=0x0 ingame=0x... combat=0x0
    gstate    gamestate=0x... raw=0 date=YYYY.MM.DD days=0
    idler     idler=0x... speed=2 paused=1 popup=0
    country   country=0x...
    db <n>    db=country ptr=... arr=... cap=...
                [0] 0x...
                live=...
    read <a>  <addr>: xx xx ... (16 rows of 16 bytes)
    rva <a>   same, address = base + rva
    regions   one "lo-hi" per line
    status    base=0x... gamestate=1 idler=1 pid=...
"""
from __future__ import annotations

import os
import re
import socket

DBS = ("country", "planet", "colony", "fleet", "species", "leader", "galobj")

# Linux 4.5.2 offsets, verified against the running game (2026-12-14):
RES_DB_RVA = 0x57542A0          # CStrategicResourceDatabase::_pInstance
COUNTRY_RES_INDEX = 0x18        # CStrategicResource: u32 index used by the tables
COUNTRY_ECONOMY = 0x2A50        # CCountry -> CEconomyCountryModule*
ECONOMY_STOCKPILE = 0x28        # module -> NResourceTable wrapper
COUNTRY_INCOME = 0x2280         # wrapper {data@0, size@0xC} of int64 fixed point
COUNTRY_EXPENSE = 0x22A0
COUNTRY_NET = 0x22C0
FIXED_POINT = 100000.0


class ObsError(RuntimeError):
    """The bridge is missing (game down / library not preloaded) or answered with an error."""


def _hex(v):
    if v in (None, "", "0", "0x0"):
        return None
    return v


def _pairs(text):
    return {k: v for k, v in (tok.split("=", 1) for tok in text.split() if "=" in tok)}


def _addr(a):
    if isinstance(a, int):
        return str(a)
    return str(a).strip()


class GameLink:
    def __init__(self, name=None, timeout=3.0):
        self.name = name or os.environ.get("LE_OBS_SOCK", "le_obs")
        self.timeout = timeout
        self._names = None  # (array ptr, names) cache for the resource order

    def _u64(self, addr):
        return int.from_bytes(self.read_bytes(addr, 8), "little")

    def _u32(self, addr):
        return int.from_bytes(self.read_bytes(addr, 4), "little")

    def _string(self, addr):
        # libstdc++ std::string: data @0, size @8, inline buffer @0x10 (16 bytes)
        head = self.read_bytes(addr, 32)
        if len(head) < 32:
            return ""
        data = int.from_bytes(head[0:8], "little")
        n = int.from_bytes(head[8:16], "little")
        if not 0 < n < 128:
            return ""
        raw = head[16:16 + n] if data == addr + 0x10 else self.read_bytes(data, n)
        return raw[:n].decode(errors="replace") if len(raw) >= n else ""

    def _table(self, wrapper):
        """NResourceTable wrapper: {data ptr @0, size u32 @0xC}."""
        head = self.read_bytes(wrapper, 16)
        if len(head) < 16:
            return 0, 0
        return int.from_bytes(head[0:8], "little"), int.from_bytes(head[12:16], "little")

    def _table_values(self, table):
        data, size = table
        if not data or not 0 < size <= 256:
            return []
        raw = self.read_bytes(data, size * 8)
        return [int.from_bytes(raw[i * 8:i * 8 + 8], "little", signed=True) / FIXED_POINT
                for i in range(min(size, len(raw) // 8))]

    def resources(self):
        st = self.status()
        base = int(st["base"], 16)
        c = self.country().get("country")
        if not c:
            raise ObsError("no player country (front end?)")
        country = int(c, 16)

        res_db = self._u64(base + RES_DB_RVA)
        if res_db < 0x10000:
            raise ObsError("resource database not initialised")
        arr = self._u64(res_db + 0x08)
        count = self._u32(res_db + 0x14)
        if not 0 < count <= 256:
            raise ObsError(f"bad resource count {count}")
        if not self._names or self._names[0] != arr:
            names = []
            for i in range(count):
                p = self._u64(arr + i * 8)
                names.append(self._string(p + 0x30) if p > 0x10000 else "")
            self._names = (arr, names)
        names = self._names[1]

        module = self._u64(country + COUNTRY_ECONOMY)
        stock = self._table(self._u64(module + ECONOMY_STOCKPILE))
        income = self._table(self._u64(country + COUNTRY_INCOME))
        expense = self._table(self._u64(country + COUNTRY_EXPENSE))
        net = self._table(self._u64(country + COUNTRY_NET))
        sv, iv = self._table_values(stock), self._table_values(income)
        ev, nv = self._table_values(expense), self._table_values(net)

        def at(v, i):
            return round(v[i], 2) if i < len(v) else 0.0

        out = {}
        for i, name in enumerate(names):
            if name:
                out[name] = {"stockpile": at(sv, i), "income": at(iv, i),
                             "expense": at(ev, i), "net": at(nv, i)}
        return {"ok": True, "count": count, "resources": out}

    def _idler_ptr(self):
        text = self.raw("idler")
        if text == "idler=none":
            raise ObsError("not in game (no in-game idler)")
        return int(_pairs(text)["idler"], 16)

    def _write(self, addr, data):
        data = bytes(data)
        for i in range(0, len(data), 64):
            chunk = data[i:i + 64]
            text = self.raw(f"write {addr + i:#x} {chunk.hex()}")
            if text != "ok":
                raise ObsError(f"bridge write failed: {text}")

    def set_paused(self, paused):
        self._write(self._idler_ptr() + 0x594, b"\x01" if paused else b"\x00")
        return self.idler()

    def set_speed(self, speed):
        self._write(self._idler_ptr() + 0x590, int(speed).to_bytes(4, "little"))
        return self.idler()

    def raw(self, command: str) -> str:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(b"\0" + self.name.encode())
            s.sendall((command + "\n").encode())
            chunks = []
            while True:
                try:
                    b = s.recv(8192)
                except socket.timeout:
                    if command.startswith("readmany "):
                        raise ObsError("timeout before end of readmany reply")
                    break
                if not b:
                    break
                chunks.append(b)
                # the bridge serves one command per connection and closes it when the
                # reply is complete: always read to EOF (a short recv can split a reply)
            return b"".join(chunks).decode(errors="replace").strip()
        except OSError as e:
            raise ObsError(
                f"no observation bridge at @{self.name} ({e}); "
                "start Stellaris with LD_PRELOAD=/opt/le452/lible_obs.so"
            ) from e
        finally:
            s.close()

    def status(self):
        kv = _pairs(self.raw("status"))
        return {"base": kv.get("base"), "gamestate": kv.get("gamestate") == "1",
                "idler": kv.get("idler") == "1", "pid": int(kv.get("pid", 0))}

    def screen(self):
        kv = _pairs(self.raw("screen"))
        return {"screen": kv.get("screen"), "cur": _hex(kv.get("cur")),
                "frontend": _hex(kv.get("frontend")), "ingame": _hex(kv.get("ingame")),
                "combat": _hex(kv.get("combat"))}

    def gstate(self):
        text = self.raw("gstate")
        if text == "state=none":
            return {"state": "none"}
        kv = _pairs(text)
        out = {"state": "ok", "gamestate": kv.get("gamestate"), "raw": int(kv.get("raw", 0))}
        if kv.get("date") and kv.get("date") != "none":
            out["date"] = kv["date"]
            out["days"] = int(kv.get("days", 0))
        return out

    def idler(self):
        text = self.raw("idler")
        if text == "idler=none":
            return {"idler": None}
        kv = _pairs(text)
        speed = int(kv.get("speed", 0))
        paused = kv.get("paused") == "1"
        popup = int(kv.get("popup", 0))
        # paused (0x594) and popup (0x5C8) are 1-byte bools; the bridge formats them as u32
        # and picks up padding bytes, so re-read the bytes when the pointer is known.
        try:
            buf = self.read_bytes(int(kv["idler"], 16) + 0x590, 0x39)
            speed = int.from_bytes(buf[0:4], "little")
            paused = buf[4] != 0
            popup = buf[0x38]
        except (KeyError, ValueError, IndexError, ObsError):
            pass
        return {"idler": kv.get("idler"), "speed": speed,
                "paused": paused, "popup": popup}

    def country(self):
        text = self.raw("country")
        if text == "country=none":
            return {"country": None}
        if "=" not in text:
            raise ObsError(f"malformed country reply: {text!r}")
        return {"country": text.split("=", 1)[1].strip()}

    def object_ptr(self, dbname, slot):
        db = self.db(dbname)
        if not db.get("ok"):
            raise ObsError(db.get("error", "database unavailable"))
        arr = int(db["arr"], 16)
        raw = self.read_bytes(arr + int(slot) * 8, 8)
        if len(raw) < 8:
            raise ObsError(f"cannot read slot {slot} of {dbname}")
        ptr = int.from_bytes(raw, "little")
        if ptr < 0x10000:
            raise ObsError(f"slot {slot} of {dbname} is empty")
        return ptr

    def read_bytes(self, addr, size=64):
        """Read up to `size` bytes; the bridge serves 256 bytes (16 rows) per call."""
        out = bytearray()
        while len(out) < size:
            want = min(256, size - len(out))
            try:
                rows = self._dump(f"read {_addr(addr + len(out))}")
            except ObsError:
                break
            if not rows:
                break
            got = bytearray()
            for row in rows:
                got.extend(bytes.fromhex(row["bytes"]))
            if not got:
                break
            out.extend(got[:want])
            if len(got) < want:
                break
        return bytes(out[:size])

    def read_many(self, specs, chunk=128):
        """Batch-read many (addr, size) specs using the bridge's `readmany` command.

        Returns a list of bytes (or None for unreadable entries), in input order.
        """
        specs = [(int(a), int(sz)) for a, sz in specs]
        out = []
        for i in range(0, len(specs), chunk):
            part = specs[i:i + chunk]
            cmd = "readmany " + " ".join(f"{a:x}:{sz}" for a, sz in part)
            text = self.raw(cmd)
            if text.startswith("err"):
                raise ObsError(text)
            lines = text.splitlines()
            if len(lines) != len(part):
                raise ObsError(f"incomplete readmany reply: {len(lines)}/{len(part)} entries")
            for j in range(len(part)):
                if lines[j].startswith("!"):
                    out.append(None)
                    continue
                parts = lines[j].split()
                if len(parts) < 2:
                    out.append(None)
                    continue
                try:
                    data = bytes.fromhex(parts[1])
                    expected = min(256, max(1, part[j][1]))  # cmd_readmany clamps sizes
                    out.append(data if len(data) == expected else None)
                except ValueError:
                    out.append(None)
        return out

    def db(self, name):
        if name not in DBS:
            raise ValueError(f"unknown database '{name}'; choose from {', '.join(DBS)}")
        text = self.raw("db " + name)
        if text == "db=none":
            return {"ok": False, "name": name, "error": "database is not available (front end?)"}
        lines = text.splitlines()
        head = _pairs(lines[0])
        out = {"ok": True, "name": head.get("db", name), "ptr": head.get("ptr"),
               "arr": head.get("arr"), "cap": int(head.get("cap", 0)),
               "entries": [], "live": None}
        for ln in lines[1:]:
            ln = ln.strip()
            if ln.startswith("["):
                i = ln.index("]")
                out["entries"].append({"index": int(ln[1:i]), "ptr": ln[i + 1:].strip()})
            elif ln.startswith("live="):
                out["live"] = int(ln[5:])
        out["shown"] = len(out["entries"])
        return out

    def _dump(self, command):
        text = self.raw(command)
        if text.startswith("err"):
            raise ObsError(text)
        rows = []
        for ln in text.splitlines():
            addr, _, data = ln.partition(":")
            # the bridge prints %016lx without the 0x prefix
            if re.fullmatch(r"[0-9a-fA-F]{8,16}", addr.strip()):
                rows.append({"addr": "0x" + addr.strip().lower(), "bytes": data.strip()})
        return rows

    def read(self, addr):
        return {"ok": True, "addr": _addr(addr), "rows": self._dump(f"read {_addr(addr)}")}

    def rva(self, rva):
        return {"ok": True, "rva": _addr(rva), "rows": self._dump(f"rva {_addr(rva)}")}

    def regions(self):
        lines = [ln for ln in self.raw("regions").splitlines() if "-" in ln]
        return {"count": len(lines), "ranges": lines}

    # ---- engine interaction (main-thread tasks in lible_obs) --------------
    def engine(self):
        kv = _pairs(self.raw("engine"))
        return {"hook": kv.get("hook") == "1",
                "drained": int(kv.get("drained", 0)),
                "heartbeats": int(kv.get("heartbeats", 0)),
                "queued": int(kv.get("queued", 0)),
                "base": kv.get("base")}

    def invoke(self, rva, *args):
        cmd = f"invoke {int(rva):#x}"
        for a in args:
            cmd += f" {int(a):#x}"
        text = self.raw(cmd)
        if not text:
            raise ObsError(f"invoke {int(rva):#x}: no reply (timed out after {self.timeout}s)")
        if text.startswith("err"):
            raise ObsError(text)
        return int(text.split()[1], 16)

    def cmd_new(self, factory_rva):
        text = self.raw(f"cmd_new {int(factory_rva):#x}")
        if text.startswith("err"):
            raise ObsError(text)
        return int(text.split()[1])

    def cmd_set(self, handle, off, data):
        if isinstance(data, int):
            data = int(data).to_bytes(4, "little")
        text = self.raw(f"cmd_set {int(handle)} {int(off)} {len(data)} {data.hex()}")
        if text != "ok":
            raise ObsError(f"cmd_set failed: {text}")

    def cmd_setstr(self, handle, off, value):
        text = self.raw(f"cmd_setstr {int(handle)} {int(off)} {value}")
        if text != "ok":
            raise ObsError(f"cmd_setstr failed: {text}")

    def cmd_valid(self, handle, isvalid_rva):
        text = self.raw(f"cmd_valid {int(handle)} {int(isvalid_rva):#x}")
        if text.startswith("err"):
            raise ObsError(text)
        return text.split()[1] == "1"

    def cmd_valid_reason(self, handle, isvalid_rva):
        text = self.raw(f"cmd_validr {int(handle)} {int(isvalid_rva):#x}")
        if text.startswith("err"):
            raise ObsError(text)
        parts = text.split(" ", 2)
        ok = len(parts) > 1 and parts[1] == "1"
        reason = parts[2] if len(parts) > 2 else ""
        return ok, reason

    def cmd_post(self, handle):
        text = self.raw(f"cmd_post {int(handle)}")
        if text != "ok posted":
            raise ObsError(f"cmd_post failed: {text}")

    def cmd_ptr(self, handle):
        text = self.raw(f"cmd_ptr {int(handle)}")
        if text.startswith("err"):
            raise ObsError(text)
        return int(text.split()[1], 16)

    def cmd_free(self, handle):
        text = self.raw(f"cmd_free {int(handle)}")
        if text != "ok":
            raise ObsError(f"cmd_free failed: {text}")

    def alloc(self, size):
        text = self.raw(f"alloc {int(size)}")
        if text.startswith("err"):
            raise ObsError(text)
        return int(text.split()[1], 16)

    def patch(self, rva, data):
        if isinstance(data, int):
            data = bytes([data])
        text = self.raw(f"patch {int(rva):#x} {data.hex()}")
        if text != "ok":
            raise ObsError(f"patch failed: {text}")
