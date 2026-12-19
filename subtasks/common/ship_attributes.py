from __future__ import annotations

import math
import struct

from .ship_kinematics import (
    FP_SCALE,
    SHIP_DB_RVA,
    SHIP_ID_OFF,
    SHIP_DESIGN_DB_RVA,
    DESIGN_ID,
    FLEET_DB_RVA,
    FLEET_ID_OFF,
    ShipKinematicsReader,
)

# ABI / layout facts verified against 4.5.2 Linux memory (see docs/report-53/54).
SHIP_MODIFIER_OFF = 0xAD0          # CShip::ship_modifier (vtable+208 returns &this->ship_modifier)
CMod_KEYS_PTR = 0x10               # u32 ModifierType[] pointer
CMod_COUNT = 0x1C                  # int32 entry count
CMod_VALUES_PTR = 0x38             # i64 CFixedPoint values, stride 16
MOD_STRIDE = 16

SHIP_GROWTH_INDEX = 0x9AC          # current growth-stage index
SHIP_DESIGN_REF = 0x9B0
SHIP_FLEET_REF = 0x9C0
SHIP_SECTION_PTR = 0x9D8
SHIP_SECTION_COUNT = 0x9E4
SHIP_FIELDS_OFF = 0x9AC
SHIP_FIELDS_BLOCK = 0x44

DESIGN_STAGE_PTR = 0x20
DESIGN_STAGE_COUNT = 0x2C
DESIGN_STAGE_STRIDE = 264
DESIGN_STAGE_SIZE = 0x8
SIZE_CLASS_BYTE = 0x7F0
SIZE_FLAGS = 0xC8

SECTION_WEAPON_PTR = 0x58
SECTION_WEAPON_COUNT = 0x64
WEAPON_INDEX = 0x48
WEAPON_TEMPLATE = 0x50

TEMPLATE_KEY = 0x1B0
TEMPLATE_TAGS_PTR = 0x870
TEMPLATE_TAGS_CNT = 0x87C
TEMPLATE_TAG_STRIDE = 72
TAG_DAMAGE_MOD_OFF = 0x38
TAG_FIRE_MOD_OFF = 0x3C

# CWeaponComponentTemplate CFixedPoint fields, relative to TEMPLATE_ATTRS_OFF.
TEMPLATE_ATTRS_OFF = 0x1180
TEMPLATE_ATTRS_BLOCK = 0xB0
W_MIN_WINDUP = 0x00
W_DELTA_WINDUP = 0x08
W_COOLDOWN = 0x10
W_RANGE = 0x18
W_MIN_RANGE = 0x20
W_ACCURACY = 0x28
W_TRACKING = 0x30
W_FIRING_ARC = 0x40
W_MIN_DAMAGE = 0x48
W_DELTA_DAMAGE = 0x50
W_HULL_DAMAGE = 0x58
W_ARMOR_DAMAGE = 0x60
W_SHIELD_DAMAGE = 0x68
W_ARMOR_PEN = 0x70
W_SHIELD_PEN = 0x78
W_SIZE_DAMAGE_FACTOR = 0x80
W_AOE_DAMAGE = 0x98
W_AOE_RANGE = 0xA8

# Native RVAs (4.5.2 Linux).
FN_GET_MODIFIER_VALUE = 0x2B252E0       # CShipSize::GetModifierValue(CShipSize*, CModifier&, ModifierType)
FN_CALC_ACCURACY = 0x22FC790            # CWeaponComponentTemplate::CalcAccuracy(CModifier&, EAlignmentType, CShip&)
FN_CALC_TRACKING = 0x22FC150            # CWeaponComponentTemplate::CalcTracking(CModifier&, EAlignmentType, CShip&)
FN_CALC_EVASION = 0x2ACBC30             # CShip::CalcEvasion(CToolTip*) const
FN_BUILD_DEFENSE_INFO = 0x2AB4410       # CShip::BuildDefenseInfo() const (sret)
FN_FLEET_ALIGN = 0x292CC50              # CFleet::GetControllerAlignmentToSystemOwner() const
FN_FLEET_FRIENDLY = 0x292CD40           # CFleet::IsInFriendlyTerritory() const
FN_FLEET_PSIONIC = 0x292CD50            # CFleet::IsInPsionicAura() const
FN_CLASS_DMG_MOD = 0x1DA6870            # GetShipClassDamageMultModifier(EShipClass)

# ModifierType ids from CPdxModifier definitions table.
MOD_HULL_DAMAGE_MULT = 35
MOD_ARMOR_DAMAGE_MULT = 42
MOD_ARMOR_PEN_ADD = 44
MOD_ARMOR_PEN_MULT = 43
MOD_SHIELD_DAMAGE_MULT = 52
MOD_SHIELD_PEN_ADD = 54
MOD_SHIELD_PEN_MULT = 53
MOD_WEAPON_DAMAGE = 58
MOD_WEAPON_RANGE_MULT = 59
MOD_FIRE_RATE_MULT = 64
MOD_HOME_TERRITORY_FIRE_RATE = 65
MOD_SHOT_FIRE_RATE = 106                 # MOD_OWNED_SHIP_FIRE_RATE_MULT (raw key lookup)
MOD_SPACE_FAUNA_FIRE_RATE = 517
MOD_REANIMATED_FIRE_RATE = 523
MOD_PSIONIC_AURA_FIRE_RATE = 560
MOD_SIZE_DAMAGE_FACTOR = 563
MOD_EVASION_ADD = 73
MOD_EVASION_MULT = 74
MOD_ACCURACY_ADD = 75
MOD_ACCURACY_MULT = 76
MOD_TRACKING_ADD = 77
MOD_TRACKING_MULT = 78
MOD_OWNED_EVASION_MULT = 105
MOD_OWNED_ACCURACY_MULT = 107
MOD_FRIENDLY_EVASION_ADD = 460
MOD_FRIENDLY_EVASION_MULT = 461
MOD_FRIENDLY_ACCURACY_ADD = 462
MOD_FRIENDLY_ACCURACY_MULT = 463
MOD_FRIENDLY_TRACKING_ADD = 464
MOD_FRIENDLY_TRACKING_MULT = 465
MODIFIER_DEFS_RVA = 0x5448538
DEFINITION_STRIDE = 0xB0
EVASION_CAP_RVA = 0x577D4B0
SHIP_BASE_EVASION_OFF = 0x590       # CBaseDesignImplementation(+0x110) base evasion, percent points
SHIP_CLASS_BYTE = 0x8E8
CLASS_MOD_TABLE_RVA = 0x573DD70
CLASS_MOD_OFF = {
    "damage": 0x1CC,
    "evasion_add": 0x204,
    "armor_hardening": 0x274,
    "shield_hardening": 0x2AC,
}
VZERO_FIX = 0
VONE_FIX = 100000

TAG_DAMAGE_SLOT = 0
TAG_FIRE_RATE_SLOT = 1


def _u32(b: bytes, off: int) -> int:
    return struct.unpack_from("<I", b, off)[0]


def _i32(b: bytes, off: int) -> int:
    return struct.unpack_from("<i", b, off)[0]


def _u64(b: bytes, off: int) -> int:
    return struct.unpack_from("<Q", b, off)[0]


def _i64(b: bytes, off: int) -> int:
    return struct.unpack_from("<q", b, off)[0]


def _ptr_ok(p: int) -> bool:
    return 0x10000 < p < 0x7FFFFFFFFFFF


class ShipAttributeReader:
    """Read post-modifier ship attributes once per ship (snapshot, not daily).

    Fields: evasion, shield/armor hardening, per-weapon modified range/arc/
    damage/cooldown/windup/accuracy/tracking/damage multipliers/penetration.
    """

    def __init__(self, kin: ShipKinematicsReader):
        self.kin = kin
        self.link = kin.link
        self._base = kin._base_addr()
        self._design_stage_cache: dict[tuple[int, int], tuple[int, str, int]] = {}
        self._template_cache: dict[int, dict] = {}
        self._fleet_info_cache: dict[int, tuple[int, bool, bool]] = {}
        self._size_info_cache: dict[int, tuple[int, int]] = {}
        self._remap_cache: dict[int, dict[int, int]] = {}
        self._clamp_cache: dict[int, bool] = {}
        self._class_mod_cache: dict[tuple[int, int], int] = {}
        self._evasion_cap = 0.9
        self._defs_ptr = 0
        try:
            self._evasion_cap = _i64(self.link.read_bytes(
                self._base + EVASION_CAP_RVA, 8), 0) / FP_SCALE
            self._defs_ptr = _u64(self.link.read_bytes(
                self._base + MODIFIER_DEFS_RVA, 8), 0)
        except Exception:
            pass

    def _invoke(self, rva: int, *args) -> int:
        return self.link.invoke(rva, *args)

    def _read_many_chunked(self, specs: list[tuple[int, int]]) -> list[bytes | None]:
        """read_many with spans split to the bridge's 256-byte per-spec limit."""
        flat: list[tuple[int, int]] = []
        parts: list[list[int]] = []
        for addr, size in specs:
            idxs = []
            off = 0
            while off < size:
                n = min(256, size - off)
                idxs.append(len(flat))
                flat.append((addr + off, n))
                off += n
            parts.append(idxs)
        blocks = self.link.read_many(flat) if flat else []
        out: list[bytes | None] = []
        for idxs in parts:
            chunks = [blocks[i] for i in idxs]
            if any(c is None for c in chunks):
                out.append(None)
            else:
                out.append(b"".join(chunks))
        return out

    def _design_stage(self, dref: int, gi: int) -> tuple[int, str, int]:
        did, size_key = self.kin._design_info_from_ref(dref)
        key = (int(dref), int(gi))
        if key in self._design_stage_cache:
            return self._design_stage_cache[key]
        size_ptr = 0
        try:
            dp = self.kin._design_ptrs.get(int(dref) & 0xFFFFFFFF, 0)
            if dp:
                gc = _u32(self.link.read_bytes(dp + DESIGN_STAGE_COUNT, 4), 0)
                g = gi if 0 <= gi < gc else 0
                stage_base = _u64(self.link.read_bytes(dp + DESIGN_STAGE_PTR, 8), 0)
                if _ptr_ok(stage_base):
                    size_ptr = _u64(self.link.read_bytes(
                        stage_base + g * DESIGN_STAGE_STRIDE + DESIGN_STAGE_SIZE, 8), 0)
        except Exception:
            size_ptr = 0
        res = (did, size_key, size_ptr)
        self._design_stage_cache[key] = res
        return res

    def _template_info(self, tpl: int) -> dict:
        hit = self._template_cache.get(tpl)
        if hit is not None:
            return hit
        info = {
            "key": "",
            "min_windup": 0.0, "delta_windup": 0.0, "cooldown": 0.0,
            "range": 0.0, "min_range": 0.0, "accuracy": 0.0, "tracking": 0.0,
            "firing_arc": 0.0, "min_damage": 0.0, "delta_damage": 0.0,
            "hull_damage": 0.0, "armor_damage": 0.0, "shield_damage": 0.0,
            "armor_pen": 0.0, "shield_pen": 0.0, "size_damage_factor": 0.0,
            "aoe_damage": 0.0, "aoe_range": 0.0,
            "tag_damage_types": [], "tag_fire_types": [],
        }
        try:
            link = self.link
            info["key"] = link._string(tpl + TEMPLATE_KEY)
            raw = link.read_bytes(tpl + TEMPLATE_ATTRS_OFF, TEMPLATE_ATTRS_BLOCK)
            if raw and len(raw) >= TEMPLATE_ATTRS_BLOCK:
                def f(off):
                    return _i64(raw, off) / FP_SCALE
                info.update({
                    "min_windup": f(W_MIN_WINDUP),
                    "delta_windup": f(W_DELTA_WINDUP),
                    "cooldown": f(W_COOLDOWN),
                    "range": f(W_RANGE),
                    "min_range": f(W_MIN_RANGE),
                    "accuracy": f(W_ACCURACY),
                    "tracking": f(W_TRACKING),
                    "firing_arc": f(W_FIRING_ARC),
                    "min_damage": f(W_MIN_DAMAGE),
                    "delta_damage": f(W_DELTA_DAMAGE),
                    "hull_damage": f(W_HULL_DAMAGE),
                    "armor_damage": f(W_ARMOR_DAMAGE),
                    "shield_damage": f(W_SHIELD_DAMAGE),
                    "armor_pen": f(W_ARMOR_PEN),
                    "shield_pen": f(W_SHIELD_PEN),
                    "size_damage_factor": f(W_SIZE_DAMAGE_FACTOR),
                    "aoe_damage": f(W_AOE_DAMAGE),
                    "aoe_range": f(W_AOE_RANGE),
                })
            tags_head = link.read_bytes(tpl + TEMPLATE_TAGS_PTR, 0x10)
            if tags_head and len(tags_head) >= 0x10:
                tarr = _u64(tags_head, 0)
                tcnt = _u32(tags_head, 0x0C)
                if _ptr_ok(tarr) and 0 < tcnt < 64:
                    tb = link.read_bytes(tarr, tcnt * TEMPLATE_TAG_STRIDE)
                    if tb and len(tb) >= tcnt * TEMPLATE_TAG_STRIDE:
                        dmg_types, fire_types = [], []
                        for ti in range(tcnt):
                            base = ti * TEMPLATE_TAG_STRIDE
                            dt = _i32(tb, base + TAG_DAMAGE_MOD_OFF)
                            ft = _i32(tb, base + TAG_FIRE_MOD_OFF)
                            if dt > 0:
                                dmg_types.append(dt)
                            if ft > 0:
                                fire_types.append(ft)
                        info["tag_damage_types"] = dmg_types
                        info["tag_fire_types"] = fire_types
        except Exception:
            pass
        self._template_cache[tpl] = info
        return info

    def _size_info(self, size_ptr: int) -> tuple[int, int]:
        hit = self._size_info_cache.get(size_ptr)
        if hit is not None:
            return hit
        cls_byte = 0
        flags = 0
        if size_ptr:
            try:
                cls_byte = self.link.read_bytes(size_ptr + SIZE_CLASS_BYTE, 1)[0]
                flags = _u64(self.link.read_bytes(size_ptr + SIZE_FLAGS, 8), 0)
            except Exception:
                pass
        res = (cls_byte, flags)
        self._size_info_cache[size_ptr] = res
        return res

    def _class_mod_type(self, cls_byte: int, kind: str) -> int:
        key = (cls_byte, kind)
        hit = self._class_mod_cache.get(key)
        if hit is not None:
            return hit
        val = 0
        try:
            addr = self._base + CLASS_MOD_TABLE_RVA + CLASS_MOD_OFF[kind] + 4 * cls_byte
            val = _u32(self.link.read_bytes(addr, 4), 0)
        except Exception:
            val = 0
        self._class_mod_cache[key] = val
        return val

    def _remap_map(self, size_ptr: int) -> dict[int, int]:
        hit = self._remap_cache.get(size_ptr)
        if hit is not None:
            return hit
        mp: dict[int, int] = {}
        if size_ptr:
            try:
                head = self.link.read_bytes(size_ptr + 0x898, 0x14)
                if head and len(head) >= 0x14:
                    arr = _u64(head, 0)
                    mask = _u32(head, 0x0C)
                    b8 = head[0x10]
                    if _ptr_ok(arr) and 0 < mask < 65536 and b8 < 64:
                        n = mask + 1 + b8 + 2
                        raw = self.link.read_bytes(arr, 12 * n)
                        if raw and len(raw) >= 12 * n:
                            for i in range(n):
                                a, b, c = struct.unpack_from("<III", raw, 12 * i)
                                if (a & 0xFF) != 0 and b != 0:
                                    mp[b] = c
            except Exception:
                pass
        self._remap_cache[size_ptr] = mp
        return mp

    def _clamp_flag(self, mod_type: int) -> bool:
        hit = self._clamp_cache.get(mod_type)
        if hit is not None:
            return hit
        flag = False
        if self._defs_ptr:
            try:
                b = self.link.read_bytes(
                    self._defs_ptr + mod_type * DEFINITION_STRIDE + 0xA8, 1)
                flag = bool(b and (b[0] & 0x20))
            except Exception:
                flag = False
        self._clamp_cache[mod_type] = flag
        return flag

    def _raw_fix(self, info: dict, mod_type: int) -> int:
        v = info["raw"].get(mod_type, 0)
        if self._clamp_flag(mod_type):
            if v < VZERO_FIX:
                v = VZERO_FIX
            elif v > VONE_FIX:
                v = VONE_FIX
        return v

    def _raw_val(self, info: dict, mod_type: int) -> float:
        return self._raw_fix(info, mod_type) / FP_SCALE

    def _gv(self, info: dict, mod_type: int) -> float:
        """Python mirror of CShipSize::GetModifierValue (raw + ship-size remap)."""
        total = self._raw_fix(info, mod_type)
        size_ptr = info["size_ptr"]
        if size_ptr:
            remapped = self._remap_map(size_ptr).get(mod_type, 571)
            total += self._raw_fix(info, remapped)
        return total / FP_SCALE

    def _accuracy_tracking(self, info: dict, ti: dict) -> tuple[float, float]:
        gv462 = self._gv(info, MOD_FRIENDLY_ACCURACY_ADD)
        gv463 = self._gv(info, MOD_FRIENDLY_ACCURACY_MULT)
        gv464 = self._gv(info, MOD_FRIENDLY_TRACKING_ADD)
        gv465 = self._gv(info, MOD_FRIENDLY_TRACKING_MULT)
        friendly_align = False
        if gv462 or gv463 or gv464 or gv465:
            align, _friendly, _psionic = self._fleet_info(info["fleet_raw"])
            friendly_align = align <= 1
        acc_add = self._gv(info, MOD_ACCURACY_ADD)
        if friendly_align:
            acc_add += gv462
        acc_mult = (1.0 + self._gv(info, MOD_ACCURACY_MULT)
                    + self._raw_val(info, MOD_OWNED_ACCURACY_MULT))
        if friendly_align:
            acc_mult += gv463
        trk_add = self._gv(info, MOD_TRACKING_ADD)
        if friendly_align:
            trk_add += gv464
        trk_mult = 1.0 + self._gv(info, MOD_TRACKING_MULT)
        if friendly_align:
            trk_mult += gv465
        acc = (ti["accuracy"] + acc_add / 100.0) * acc_mult
        trk = (ti["tracking"] + trk_add / 100.0) * trk_mult
        return acc, trk

    def _evasion(self, info: dict, cls_byte: int) -> float:
        try:
            base_pct = _i64(self.link.read_bytes(
                info["sp"] + SHIP_BASE_EVASION_OFF, 8), 0) / FP_SCALE
        except Exception:
            base_pct = 0.0
        ev_type = self._class_mod_type(cls_byte, "evasion_add")
        class_add = self._raw_val(info, ev_type) if ev_type else 0.0
        add = (base_pct + self._gv(info, MOD_EVASION_ADD) + class_add) / 100.0
        mult = (1.0 + self._gv(info, MOD_EVASION_MULT)
                + self._raw_val(info, MOD_OWNED_EVASION_MULT))
        gv460 = self._gv(info, MOD_FRIENDLY_EVASION_ADD)
        gv461 = self._gv(info, MOD_FRIENDLY_EVASION_MULT)
        if gv460 or gv461:
            _align, friendly, _psionic = self._fleet_info(info["fleet_raw"])
            if friendly:
                add += gv460
                mult += gv461
        ev = add * mult
        if ev > self._evasion_cap:
            ev = self._evasion_cap
        return ev

    def _hardening(self, info: dict, cls_byte: int) -> tuple[float, float]:
        armor_type = self._class_mod_type(cls_byte, "armor_hardening")
        shield_type = self._class_mod_type(cls_byte, "shield_hardening")
        armor = self._gv(info, 45) + (self._raw_val(info, armor_type) if armor_type else 0.0)
        shield = self._gv(info, 55) + (self._raw_val(info, shield_type) if shield_type else 0.0)
        return shield, armor

    def _fleet_info(self, fraw: int) -> tuple[int, bool, bool]:
        if not fraw or fraw == 0xFFFFFF or fraw == 0xFFFFFFFF:
            return (2, False, False)
        fp = self.kin._fleet_ptrs.get(fraw, 0)
        if not fp:
            fp = self.kin._resolve(FLEET_DB_RVA, fraw, FLEET_ID_OFF)
            if fp:
                self.kin._fleet_ptrs[fraw] = fp
        if not fp:
            return (2, False, False)
        hit = self._fleet_info_cache.get(fp)
        if hit is not None:
            return hit
        align, friendly, psionic = 2, False, False
        try:
            align = int(self._invoke(FN_FLEET_ALIGN, fp)) & 0xFFFFFFFF
        except Exception:
            align = 2
        try:
            friendly = bool(self._invoke(FN_FLEET_FRIENDLY, fp) & 0xFF)
        except Exception:
            friendly = False
        try:
            psionic = bool(self._invoke(FN_FLEET_PSIONIC, fp) & 0xFF)
        except Exception:
            psionic = False
        res = (align, friendly, psionic)
        self._fleet_info_cache[fp] = res
        return res

    def read_many_ships(self, ship_ids: list[int]) -> dict[int, dict]:
        ids = sorted({int(x) for x in ship_ids})
        if not ids:
            return {}
        kin = self.kin
        link = self.link
        kin._resolve_many(kin._ship_ptrs, SHIP_DB_RVA, ids, SHIP_ID_OFF)
        specs, keys = [], []
        for sid in ids:
            sp = kin._ship_ptrs.get(sid, 0)
            if not sp:
                continue
            specs.append((sp + SHIP_FIELDS_OFF, SHIP_FIELDS_BLOCK))
            keys.append((sid, sp))
        blocks = link.read_many(specs) if specs else []
        mod_specs, mod_keys = [], []
        ships: dict[int, dict] = {}
        for (sid, sp), bb in zip(keys, blocks):
            if not bb or len(bb) < SHIP_FIELDS_BLOCK:
                continue
            info = {
                "sp": sp,
                "dref": _u32(bb, SHIP_DESIGN_REF - SHIP_FIELDS_OFF),
                "fleet_raw": _u32(bb, SHIP_FLEET_REF - SHIP_FIELDS_OFF),
                "sec_ptr": _u64(bb, SHIP_SECTION_PTR - SHIP_FIELDS_OFF),
                "sec_cnt": _u32(bb, SHIP_SECTION_COUNT - SHIP_FIELDS_OFF),
                "gi": _u32(bb, 0),
            }
            ships[sid] = info
            mod_specs.append((sp + SHIP_MODIFIER_OFF, 0x40))
            mod_keys.append(sid)
        mheads = link.read_many(mod_specs) if mod_specs else []
        mod_key_specs, mod_val_specs, mod_arr_keys = [], [], []
        for sid, mh in zip(mod_keys, mheads):
            info = ships[sid]
            cnt = _i32(mh, CMod_COUNT) if mh and len(mh) >= 0x40 else 0
            kp = _u64(mh, CMod_KEYS_PTR) if mh and len(mh) >= 0x40 else 0
            vp = _u64(mh, CMod_VALUES_PTR) if mh and len(mh) >= 0x40 else 0
            info["mcnt"] = cnt if 0 < cnt < 512 else 0
            info["mkp"] = kp
            info["mvp"] = vp
            if info["mcnt"] and _ptr_ok(kp) and _ptr_ok(vp):
                mod_key_specs.append((kp, info["mcnt"] * 4))
                mod_val_specs.append((vp, info["mcnt"] * MOD_STRIDE))
                mod_arr_keys.append(sid)
            else:
                info["mcnt"] = 0
        kblocks = self._read_many_chunked(mod_key_specs) if mod_key_specs else []
        vblocks = self._read_many_chunked(mod_val_specs) if mod_val_specs else []
        for sid, kb, vb in zip(mod_arr_keys, kblocks, vblocks):
            info = ships[sid]
            raw: dict[int, int] = {}
            cnt = info["mcnt"]
            if kb and vb and len(kb) >= cnt * 4 and len(vb) >= cnt * MOD_STRIDE:
                for i in range(cnt):
                    k = _u32(kb, 4 * i)
                    v = _i64(vb, i * MOD_STRIDE)
                    raw[k] = raw.get(k, 0) + v
            info["raw"] = raw
            info["sig"] = tuple(sorted(raw.items()))
        for sid in ships:
            ships[sid].setdefault("raw", {})
            ships[sid].setdefault("sig", ())
        # design / size
        for sid, info in ships.items():
            dref = info["dref"]
            if dref == 0xFFFFFFFF:
                info["did"], info["size_key"], info["size_ptr"] = 0, "", 0
            else:
                did, size_key, size_ptr = self._design_stage(dref, info["gi"])
                info["did"], info["size_key"], info["size_ptr"] = did, size_key, size_ptr
        # batch resolve fleets (ptr resolution only; native fleet context is lazy/rare)
        fraws = sorted({info["fleet_raw"] for info in ships.values()
                        if info["fleet_raw"] and info["fleet_raw"] not in (0xFFFFFF, 0xFFFFFFFF)})
        if fraws:
            kin._resolve_many(kin._fleet_ptrs, FLEET_DB_RVA, fraws, FLEET_ID_OFF)
        # ship class byte at ship+0x8e8 (hardening/evasion class modifier lookups)
        cls_specs = [(info["sp"] + SHIP_CLASS_BYTE, 1) for info in ships.values()]
        cls_blocks = link.read_many(cls_specs) if cls_specs else []
        for info, b in zip(ships.values(), cls_blocks):
            info["ship_class"] = b[0] if b else 0
        # sections -> weapon component pointers
        sec_specs, sec_keys = [], []
        for sid, info in ships.items():
            sa, sc = info["sec_ptr"], info["sec_cnt"]
            if _ptr_ok(sa) and 0 < sc < 64:
                for si in range(sc):
                    sec_specs.append((sa + 8 * si, 8))
                    sec_keys.append((sid, si))
        sec_blocks = link.read_many(sec_specs) if sec_specs else []
        sec_heads_specs, sec_heads_keys = [], []
        for (sid, si), b in zip(sec_keys, sec_blocks):
            p = _u64(b, 0) if b and len(b) >= 8 else 0
            if _ptr_ok(p):
                sec_heads_specs.append((p + SECTION_WEAPON_PTR, 0x10))
                sec_heads_keys.append((sid, si))
        sec_heads = link.read_many(sec_heads_specs) if sec_heads_specs else []
        wptr_specs, wptr_keys = [], []
        for (sid, si), b in zip(sec_heads_keys, sec_heads):
            if not b or len(b) < 0x10:
                continue
            wp = _u64(b, 0)
            wc = _u32(b, SECTION_WEAPON_COUNT - SECTION_WEAPON_PTR)
            if _ptr_ok(wp) and 0 < wc < 64:
                for j in range(wc):
                    wptr_specs.append((wp + 8 * j, 8))
                    wptr_keys.append((sid, si, j))
        wptr_blocks = link.read_many(wptr_specs) if wptr_specs else []
        wcomp_specs, wcomp_keys = [], []
        for key, b in zip(wptr_keys, wptr_blocks):
            p = _u64(b, 0) if b and len(b) >= 8 else 0
            if _ptr_ok(p):
                wcomp_specs.append((p + WEAPON_INDEX, 0x10))
                wcomp_keys.append((*key, p))
        wcomp_blocks = link.read_many(wcomp_specs) if wcomp_specs else []
        for (sid, si, j, wp), b in zip(wcomp_keys, wcomp_blocks):
            if not b or len(b) < 0x10:
                continue
            widx = _u32(b, 0)
            tpl = _u64(b, WEAPON_TEMPLATE - WEAPON_INDEX)
            if _ptr_ok(tpl):
                ships[sid].setdefault("weapon_refs", []).append((si, j, widx, tpl))
        # compute per ship
        out: dict[int, dict] = {}
        for sid, info in ships.items():
            raw = info["raw"]
            size_ptr = info["size_ptr"]
            cls_byte, size_flags = self._size_info(size_ptr)
            ship_cls = info.get("ship_class", cls_byte)
            evasion = self._evasion(info, ship_cls)
            shield_hard, armor_hard = self._hardening(info, ship_cls)
            class_type = (self._class_mod_type(cls_byte, "damage") if size_ptr else 0)
            class_dmg = self._raw_val(info, class_type) if class_type else 0.0
            home_fire = self._gv(info, MOD_HOME_TERRITORY_FIRE_RATE)
            aura_fire = self._gv(info, MOD_PSIONIC_AURA_FIRE_RATE)
            fleet_friendly = False
            fleet_psionic = False
            if home_fire or aura_fire:
                _align, fleet_friendly, fleet_psionic = self._fleet_info(info["fleet_raw"])
            weapons = []
            for (si, j, widx, tpl) in info.get("weapon_refs") or []:
                ti = self._template_info(tpl)
                acc, trk = self._accuracy_tracking(info, ti)
                base_range = ti["range"]
                max_range = base_range * (1.0 + self._gv(info, MOD_WEAPON_RANGE_MULT))
                tag_dmg = sum(self._raw_val(info, t) for t in ti["tag_damage_types"])
                dmg_mult = (1.0 + self._gv(info, MOD_WEAPON_DAMAGE)
                            + class_dmg + tag_dmg)
                min_damage = ti["min_damage"] * dmg_mult
                max_damage = (ti["min_damage"] + ti["delta_damage"]) * dmg_mult
                hull_mult = ti["hull_damage"] * (1.0 + self._gv(info, MOD_HULL_DAMAGE_MULT))
                armor_mult = ti["armor_damage"] * (1.0 + self._gv(info, MOD_ARMOR_DAMAGE_MULT))
                shield_mult = ti["shield_damage"] * (1.0 + self._gv(info, MOD_SHIELD_DAMAGE_MULT))
                armor_pen = (ti["armor_pen"] + self._gv(info, MOD_ARMOR_PEN_ADD)) \
                    * (1.0 + self._gv(info, MOD_ARMOR_PEN_MULT))
                shield_pen = (ti["shield_pen"] + self._gv(info, MOD_SHIELD_PEN_ADD)) \
                    * (1.0 + self._gv(info, MOD_SHIELD_PEN_MULT))
                tag_fire = sum(self._raw_val(info, t) for t in ti["tag_fire_types"])
                fire_rate = 1.0 + self._gv(info, MOD_FIRE_RATE_MULT) \
                    + self._raw_val(info, MOD_SHOT_FIRE_RATE) + tag_fire
                if size_flags & 0x4000:
                    fire_rate += self._raw_val(info, MOD_SPACE_FAUNA_FIRE_RATE)
                if size_flags & 0x10000:
                    fire_rate += self._raw_val(info, MOD_REANIMATED_FIRE_RATE)
                if fleet_friendly:
                    fire_rate += home_fire
                if fleet_psionic:
                    fire_rate += aura_fire
                if fire_rate <= 0:
                    fire_rate = 1.0
                arc = ti["firing_arc"]
                arc_deg = 360.0 if arc <= 0 else arc * 180.0 / math.pi
                weapons.append({
                    "section": si,
                    "slot": j,
                    "index": widx,
                    "component_key": ti["key"],
                    "range": round(max_range, 3),
                    "min_range": round(ti["min_range"], 3),
                    "firing_arc_deg": round(arc_deg, 3),
                    "min_damage": round(min_damage, 3),
                    "max_damage": round(max_damage, 3),
                    "cooldown": round(ti["cooldown"] / fire_rate, 3),
                    "min_windup": round(ti["min_windup"] / fire_rate, 3),
                    "max_windup": round((ti["min_windup"] + ti["delta_windup"]) / fire_rate, 3),
                    "accuracy": round(acc, 5),
                    "tracking": round(trk, 5),
                    "hull_damage_mult": round(hull_mult, 4),
                    "armor_damage_mult": round(armor_mult, 4),
                    "shield_damage_mult": round(shield_mult, 4),
                    "armor_penetration": round(armor_pen, 4),
                    "shield_penetration": round(shield_pen, 4),
                    "size_damage_factor": round(
                        ti["size_damage_factor"] + self._gv(info, MOD_SIZE_DAMAGE_FACTOR), 4),
                    "aoe_damage": round(ti["aoe_damage"], 3),
                    "aoe_range": round(ti["aoe_range"], 3),
                })
            out[sid] = {
                "ship_id": int(sid),
                "design_id": info["did"],
                "ship_size": info["size_key"],
                "evasion": round(evasion, 5),
                "shield_hardening": round(shield_hard, 5),
                "armor_hardening": round(armor_hard, 5),
                "weapons": weapons,
            }
        return out
