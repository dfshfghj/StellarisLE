"""Engine command helper (Linux): create a native command with the engine's own factory,
write payload fields (offsets from engine_cmds.json), IsValid and post it on the main thread.

    Linux offsets come from the engine's WriteCommandMembers (payload starts at +0x1C);
    factory = CCommandHelper<C...Command>::CommandRegistrator::Create(),
    IsValid = C...Command::IsValid(CString*), both looked up by symbol.
"""
from __future__ import annotations

import json
import os

from .game_link import ObsError

HERE = os.path.dirname(os.path.abspath(__file__))
_CMDS = None


def commands():
    global _CMDS
    if _CMDS is None:
        with open(os.path.join(HERE, "engine_cmds.json"), encoding="utf-8") as f:
            _CMDS = json.load(f)
    return _CMDS


def spec(name):
    s = commands().get(name)
    if not s:
        raise ObsError(f"no engine command spec for '{name}'")
    if not s.get("factory_rva"):
        raise ObsError(f"'{name}' has no CommandRegistrator::Create in this build")
    return s


class EngineCommand:
    def __init__(self, link, name):
        self.link = link
        self.name = name
        self.spec = spec(name)
        self.handle = link.cmd_new(self.spec["factory_rva"])
        self.posted = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if not self.posted:
            try:
                self.link.cmd_free(self.handle)
            except ObsError:
                pass
        return False

    def _size_for(self, field, f):
        kind = f.get("kind", "")
        if kind in ("u64", "i64"):
            return 8
        if kind.startswith("ptr"):
            return 8
        if kind in ("u8", "i8", "bool", "bool_cond"):
            return 1
        if kind in ("u16", "i16"):
            return 2
        if kind in ("u32", "i32") or kind.startswith("ref"):
            return 4
        offs = sorted(x["off"] for x in self.spec["fields"].values() if x["off"] > f["off"])
        if offs:
            gap = offs[0] - f["off"]
            if gap in (1, 2, 4, 8):
                return gap
        return 4

    def set(self, field, value):
        f = self.spec["fields"].get(field)
        if not f:
            raise ObsError(f"{self.name}.{field}: no Linux offset mapped")
        kind = f.get("kind", "")
        if kind.startswith("string"):
            return self.set_string(field, value)
        size = self._size_for(field, f)
        data = int(value).to_bytes(size, "little",
                                   signed=kind in ("i8", "i16", "i32", "i64"))
        self.link.cmd_set(self.handle, f["off"], data)
        return self

    def set_bytes(self, field, data):
        f = self.spec["fields"].get(field)
        if not f:
            raise ObsError(f"{self.name}.{field}: no Linux offset mapped")
        self.link.cmd_set(self.handle, f["off"], data)
        return self

    def set_string(self, field, value):
        f = self.spec["fields"].get(field)
        if not f:
            raise ObsError(f"{self.name}.{field}: no Linux offset mapped")
        if not f.get("kind", "").startswith("string"):
            raise ObsError(f"{self.name}.{field}: not a string field ({f.get('kind')})")
        self.link.cmd_setstr(self.handle, f["off"], value)
        return self

    def valid(self):
        rva = self.spec.get("isvalid_rva")
        if not rva:
            raise ObsError(f"{self.name}: no IsValid symbol")
        return self.link.cmd_valid(self.handle, rva)

    def valid_reason(self):
        rva = self.spec.get("isvalid_rva")
        if not rva:
            raise ObsError(f"{self.name}: no IsValid symbol")
        return self.link.cmd_valid_reason(self.handle, rva)

    def post(self):
        self.link.cmd_post(self.handle)
        self.posted = True
        return True
