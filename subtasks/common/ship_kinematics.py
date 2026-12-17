from __future__ import annotations

import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from linux_mcp.game_link import GameLink  # noqa: E402
from linux_mcp.modules import util as fut  # noqa: E402

FLEET_DB_RVA = 0x572D078
SHIP_DB_RVA = 0x5732980
FLEET_ID_OFF = 0x30
SHIP_ID_OFF = 0x18
FLEET_SHIPS = 0x320
FLEET_SHIP_COUNT = 0x32C
SHIP_COORD_OFF = 0xA10
SHIP_COORD_BLOCK = 0x50
FP_SCALE = 100000.0


class ShipKinematicsReader:
    def __init__(self):
        self.link = GameLink()
        self._base = None
        self._db_cache: dict[int, tuple[int, int]] = {}
        self._fleet_ptrs: dict[int, int] = {}
        self._ship_ptrs: dict[int, int] = {}

    def _base_addr(self) -> int:
        if self._base is None:
            self._base = fut.base_addr(self.link)
        return self._base

    def _db_slots(self, db_rva: int) -> tuple[int, int]:
        if db_rva in self._db_cache:
            return self._db_cache[db_rva]
        base = self._base_addr()
        db = int.from_bytes(self.link.read_bytes(base + db_rva, 8), "little")
        res = (0, 0)
        if 0x10000 < db < 0x7FFFFFFFFFFF:
            arr = int.from_bytes(self.link.read_bytes(db + 0x18, 8), "little")
            cap = int.from_bytes(self.link.read_bytes(db + 0x20, 4), "little")
            if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cap < 1_000_000:
                res = (arr, cap)
        self._db_cache[db_rva] = res
        return res

    def _resolve(self, db_rva: int, raw: int, id_off: int) -> int:
        idx = raw & 0xFFFFFF
        arr, cap = self._db_slots(db_rva)
        if not arr or idx >= cap:
            return 0
        p = int.from_bytes(self.link.read_bytes(arr + idx * 16 + 8, 8), "little")
        if not (0x10000 < p < 0x7FFFFFFFFFFF):
            return 0
        idv = int.from_bytes(self.link.read_bytes(p + id_off, 4), "little") & 0xFFFFFF
        return p if idv == idx else 0

    def _fleet_ptr(self, fid: int) -> int:
        p = self._fleet_ptrs.get(fid)
        if p:
            return p
        p = self._resolve(FLEET_DB_RVA, fid, FLEET_ID_OFF)
        if p:
            self._fleet_ptrs[fid] = p
        return p

    def _ship_ptr(self, raw: int) -> int:
        p = self._ship_ptrs.get(raw)
        if p:
            return p
        p = self._resolve(SHIP_DB_RVA, raw, SHIP_ID_OFF)
        if p:
            self._ship_ptrs[raw] = p
        return p

    def read_fleet_ships(self, fleet_id: int) -> list[dict]:
        try:
            link = self.link
            fp = self._fleet_ptr(int(fleet_id))
            if not fp:
                return []
            head = link.read_bytes(fp + FLEET_SHIPS, 16)
            data = int.from_bytes(head[0:8], "little")
            n = int.from_bytes(head[12:16], "little", signed=True)
            if not (0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 256):
                return []
            raw_bytes = link.read_bytes(data, n * 4)
            out = []
            for i in range(n):
                raw = int.from_bytes(raw_bytes[i * 4:i * 4 + 4], "little") & 0xFFFFFF
                if raw == 0xFFFFFF:
                    continue
                sp = self._ship_ptr(raw)
                if not sp:
                    continue
                try:
                    blk = link.read_bytes(sp + SHIP_COORD_OFF, SHIP_COORD_BLOCK)
                except Exception:
                    self._ship_ptrs.pop(raw, None)
                    continue
                if len(blk) < 0x48:
                    continue
                x_raw = int.from_bytes(blk[0x08:0x10], "little", signed=True)
                y_raw = int.from_bytes(blk[0x10:0x18], "little", signed=True)
                z_raw = int.from_bytes(blk[0x18:0x20], "little", signed=True)
                origin = int.from_bytes(blk[0x20:0x24], "little", signed=False)
                speed_raw = int.from_bytes(blk[0x28:0x30], "little", signed=True)
                fx_raw = int.from_bytes(blk[0x30:0x38], "little", signed=True)
                fy_raw = int.from_bytes(blk[0x38:0x40], "little", signed=True)
                rot_raw = int.from_bytes(blk[0x40:0x48], "little", signed=True)
                x = x_raw / FP_SCALE
                y = y_raw / FP_SCALE
                z = z_raw / FP_SCALE
                speed = speed_raw / FP_SCALE
                fx = fx_raw / FP_SCALE
                fy = fy_raw / FP_SCALE
                fn = math.hypot(fx, fy)
                if fn > 1e-6:
                    fx /= fn
                    fy /= fn
                else:
                    fx, fy = 1.0, 0.0
                out.append({
                    "ship_id": int(raw),
                    "x": round(x, 3),
                    "y": round(y, 3),
                    "z": round(z, 3),
                    "origin": int(origin),
                    "speed": round(speed, 3),
                    "vx": round(fx * speed, 3),
                    "vy": round(fy * speed, 3),
                    "vz": 0.0,
                    "forward_x": round(fx, 4),
                    "forward_y": round(fy, 4),
                    "forward_z": 0.0,
                    "rotation": round(rot_raw / FP_SCALE, 4),
                    "heading_deg": round(math.degrees(math.atan2(fy, fx)), 2),
                })
            return out
        except Exception:
            return []
