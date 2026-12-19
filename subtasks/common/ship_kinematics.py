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
SHIP_DESIGN_DB_RVA = 0x5733AD0
FLEET_ID_OFF = 0x30
SHIP_ID_OFF = 0x18
FLEET_SHIPS = 0x320
FLEET_SHIP_COUNT = 0x32C
SHIP_DESIGN_REF = 0x9B0
DESIGN_ID = 0x10
DESIGN_STAGE = 0x20
STAGE_SHIP_SIZE = 0x8
SHIP_SIZE_KEY = 0x20
SHIP_COORD_OFF = 0xA10
# Coord block now also covers current hull/shield/armor at +0xa68/+0xa70/+0xa78.
SHIP_COORD_BLOCK = 0x70
# Post-modifier cached attributes refreshed by CShip::RecalcAllCachedValues:
#   +0xf20 max hull, +0xf28 max shield, +0xf30 max armor (CFixedPoint /100000)
#   +0xf78 max speed, +0xf80 military power, +0xf90/+0xf98/+0xfa0 regen
#   +0xfb0 sensor range (int32, same value as CShip::CalcSensorRange)
SHIP_STAT_OFF = 0xF20
SHIP_STAT_BLOCK = 0x98
FLEET_NAME_OFF = 0x3F0
FLEET_NAME_KEY_OFF = 0x408
FP_SCALE = 100000.0


class ShipKinematicsReader:
    def __init__(self):
        self.link = GameLink()
        self._base = None
        self._db_cache: dict[int, tuple[int, int]] = {}
        self._fleet_ptrs: dict[int, int] = {}
        self._ship_ptrs: dict[int, int] = {}
        self._design_ptrs: dict[int, int] = {}
        self._design_info: dict[int, tuple[int, str]] = {}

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

    def _resolve_many(self, cache: dict[int, int], db_rva: int,
                      raw_ids: list[int], id_off: int) -> None:
        missing = sorted({int(r) for r in raw_ids if int(r) not in cache})
        if not missing:
            return
        arr, cap = self._db_slots(db_rva)
        link = self.link
        valid = []
        specs = []
        for raw in missing:
            idx = raw & 0xFFFFFF
            if arr and idx < cap:
                specs.append((arr + idx * 16 + 8, 8))
                valid.append((raw, idx))
            else:
                cache[raw] = 0
        ptrs = link.read_many(specs) if specs else []
        checks = []
        check_specs = []
        for (raw, idx), b in zip(valid, ptrs):
            p = int.from_bytes(b, "little") if b and len(b) >= 8 else 0
            if 0x10000 < p < 0x7FFFFFFFFFFF:
                check_specs.append((p + id_off, 4))
                checks.append((raw, idx, p))
            else:
                cache[raw] = 0
        ids = link.read_many(check_specs) if check_specs else []
        for (raw, idx, p), b in zip(checks, ids):
            idv = int.from_bytes(b, "little") & 0xFFFFFF if b and len(b) >= 4 else -1
            cache[raw] = p if idv == idx else 0

    def _design_info_from_ref(self, dref: int) -> tuple[int, str]:
        """Resolve a CShipDesign ref to (design_id, ship_size key), cached."""
        dref = int(dref) & 0xFFFFFFFF
        if dref in self._design_info:
            return self._design_info[dref]
        did, size = 0, ""
        try:
            dp = self._design_ptrs.get(dref, 0)
            if not dp:
                dp = self._resolve(SHIP_DESIGN_DB_RVA, dref, DESIGN_ID)
                self._design_ptrs[dref] = dp
            if dp:
                link = self.link
                did = int.from_bytes(link.read_bytes(dp + DESIGN_ID, 4), "little") & 0xFFFFFF
                stage = int.from_bytes(link.read_bytes(dp + DESIGN_STAGE, 8), "little")
                if 0x10000 < stage < 0x7FFFFFFFFFFF:
                    sz = int.from_bytes(link.read_bytes(stage + STAGE_SHIP_SIZE, 8), "little")
                    if 0x10000 < sz < 0x7FFFFFFFFFFF:
                        size = link._string(sz + SHIP_SIZE_KEY)
        except Exception:
            pass
        self._design_info[dref] = (did, size)
        return did, size

    @staticmethod
    def _ship_from_blocks(raw: int, blk: bytes, stat_blk: bytes | None = None) -> dict | None:
        if not blk or len(blk) < 0x48:
            return None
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
        rec = {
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
        }
        if len(blk) >= 0x70:
            rec["hull"] = round(ShipKinematicsReader._i64(blk, 0x58) / FP_SCALE, 2)
            rec["shield"] = round(ShipKinematicsReader._i64(blk, 0x60) / FP_SCALE, 2)
            rec["armor"] = round(ShipKinematicsReader._i64(blk, 0x68) / FP_SCALE, 2)
        if stat_blk and len(stat_blk) >= 0x98:
            rec.update({
                "hull_max": round(ShipKinematicsReader._i64(stat_blk, 0x00) / FP_SCALE, 2),
                "shield_max": round(ShipKinematicsReader._i64(stat_blk, 0x08) / FP_SCALE, 2),
                "armor_max": round(ShipKinematicsReader._i64(stat_blk, 0x10) / FP_SCALE, 2),
                "max_speed": round(ShipKinematicsReader._i64(stat_blk, 0x58) / FP_SCALE, 3),
                "military_power": round(ShipKinematicsReader._i64(stat_blk, 0x60) / FP_SCALE, 2),
                "hull_regen": round(ShipKinematicsReader._i64(stat_blk, 0x70) / FP_SCALE, 3),
                "armor_regen": round(ShipKinematicsReader._i64(stat_blk, 0x78) / FP_SCALE, 3),
                "shield_regen": round(ShipKinematicsReader._i64(stat_blk, 0x80) / FP_SCALE, 3),
                "sensor_range": ShipKinematicsReader._i32(stat_blk, 0x90),
            })
        return rec

    @staticmethod
    def _i64(blk: bytes, off: int) -> int:
        return int.from_bytes(blk[off:off + 8], "little", signed=True)

    @staticmethod
    def _i32(blk: bytes, off: int) -> int:
        return int.from_bytes(blk[off:off + 4], "little", signed=True)

    @staticmethod
    def _design_from_ref(link, dp: int) -> tuple[int, str]:
        did, size = 0, ""
        try:
            did = int.from_bytes(link.read_bytes(dp + DESIGN_ID, 4), "little") & 0xFFFFFF
            stage = int.from_bytes(link.read_bytes(dp + DESIGN_STAGE, 8), "little")
            if 0x10000 < stage < 0x7FFFFFFFFFFF:
                sz = int.from_bytes(link.read_bytes(stage + STAGE_SHIP_SIZE, 8), "little")
                if 0x10000 < sz < 0x7FFFFFFFFFFF:
                    size = link._string(sz + SHIP_SIZE_KEY)
        except Exception:
            pass
        return did, size

    def read_fleet_names(self, fleet_ids: list[int]) -> dict[int, str]:
        """Resolve rendered fleet names (custom names survive create_fleet name=...)."""
        fids = sorted({int(f) for f in fleet_ids})
        if not fids:
            return {}
        self._resolve_many(self._fleet_ptrs, FLEET_DB_RVA, fids, FLEET_ID_OFF)
        out = {}
        for fid in fids:
            fp = self._fleet_ptrs.get(fid, 0)
            if not fp:
                continue
            key = ""
            try:
                key = self.link._string(fp + FLEET_NAME_KEY_OFF)
            except Exception:
                key = ""
            name = key
            if not (key.startswith("ATK_") or key.startswith("DEF_") or key.startswith("R")):
                try:
                    name = util.persistent_name(self.link, fp + FLEET_NAME_OFF) or key
                except Exception:
                    name = key
            out[fid] = name
        return out

    def read_many_fleets(self, fleet_ids: list[int]) -> dict[int, list[dict]]:
        """Batch-read kinematics for many fleets with a handful of bridge round-trips.

        Each day needs 1 readmany for fleet heads, 1 for ship-id arrays, 1 for
        coordinate blocks (plus a one-off resolution pass for new fleets/ships).
        """
        try:
            link = self.link
            fids = sorted({int(f) for f in fleet_ids})
            if not fids:
                return {}
            self._resolve_many(self._fleet_ptrs, FLEET_DB_RVA, fids, FLEET_ID_OFF)
            fp_specs = []
            fp_keys = []
            for fid in fids:
                fp = self._fleet_ptrs.get(fid, 0)
                if fp:
                    fp_specs.append((fp + FLEET_SHIPS, 16))
                    fp_keys.append(fid)
            heads = link.read_many(fp_specs) if fp_specs else []
            arr_specs = []
            arr_keys = []
            for fid, head in zip(fp_keys, heads):
                if not head or len(head) < 16:
                    continue
                data = int.from_bytes(head[0:8], "little")
                n = int.from_bytes(head[12:16], "little", signed=True)
                if 0x10000 < data < 0x7FFFFFFFFFFF and 0 < n < 256:
                    arr_specs.append((data, n * 4))
                    arr_keys.append((fid, n))
            arrays = link.read_many(arr_specs) if arr_specs else []
            fleet_raws: dict[int, list[int]] = {}
            all_raws = []
            for (fid, n), raw_bytes in zip(arr_keys, arrays):
                if not raw_bytes or len(raw_bytes) < n * 4:
                    continue
                raws = []
                for i in range(n):
                    raw = int.from_bytes(raw_bytes[i * 4:i * 4 + 4], "little") & 0xFFFFFF
                    if raw != 0xFFFFFF:
                        raws.append(raw)
                if raws:
                    fleet_raws[fid] = raws
                    all_raws.extend(raws)
            self._resolve_many(self._ship_ptrs, SHIP_DB_RVA, all_raws, SHIP_ID_OFF)
            coord_specs = []
            stat_specs = []
            dref_specs = []
            coord_keys = []
            for fid, raws in fleet_raws.items():
                for raw in raws:
                    sp = self._ship_ptrs.get(raw, 0)
                    if sp:
                        coord_specs.append((sp + SHIP_COORD_OFF, SHIP_COORD_BLOCK))
                        stat_specs.append((sp + SHIP_STAT_OFF, SHIP_STAT_BLOCK))
                        dref_specs.append((sp + SHIP_DESIGN_REF, 4))
                        coord_keys.append((fid, raw))
            blocks = link.read_many(coord_specs) if coord_specs else []
            stats = link.read_many(stat_specs) if stat_specs else []
            drefs = link.read_many(dref_specs) if dref_specs else []
            out: dict[int, list[dict]] = {fid: [] for fid in fids}
            for (fid, raw), blk, stblk, dref_b in zip(coord_keys, blocks, stats, drefs):
                ship = self._ship_from_blocks(raw, blk, stblk)
                if not ship:
                    continue
                dref = int.from_bytes(dref_b, "little") if dref_b and len(dref_b) >= 4 else 0xFFFFFFFF
                if dref != 0xFFFFFFFF:
                    did, size = self._design_info_from_ref(dref)
                    ship["design_id"] = did
                    ship["ship_size"] = size
                out.setdefault(fid, []).append(ship)
            return out
        except Exception:
            out: dict[int, list[dict]] = {}
            for fid in fleet_ids:
                try:
                    out[int(fid)] = self.read_fleet_ships(int(fid))
                except Exception:
                    out[int(fid)] = []
            return out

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
                    stblk = link.read_bytes(sp + SHIP_STAT_OFF, SHIP_STAT_BLOCK)
                except Exception:
                    self._ship_ptrs.pop(raw, None)
                    continue
                rec = self._ship_from_blocks(raw, blk, stblk)
                if not rec:
                    continue
                try:
                    dref = int.from_bytes(link.read_bytes(sp + SHIP_DESIGN_REF, 4), "little")
                    if dref != 0xFFFFFFFF:
                        did, size = self._design_info_from_ref(dref)
                        rec["design_id"] = did
                        rec["ship_size"] = size
                except Exception:
                    pass
                out.append(rec)
            return out
        except Exception:
            return []
