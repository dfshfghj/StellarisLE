"""New-game setup: empire designs, galaxy settings, starting a game, and saving.

Linux 4.5.2 layouts verified against the running game on 2026-12-17:

    CEmpireDesignDatabase._pInstance (base+0x5782DD0) -> object
      prescripted CPdxArray at +0xC78 (data +8, count +0x14)
      user       CPdxArray at +0xC90 (data +8, count +0x14)
    CEmpireDesign key std::string +0x18, name persistent +0x3D8
      authority ptr +0x488, ethics array +0x490, civics array +0x4A8,
      government ptr +0x4C0, origin ptr +0x530, species CSpeciesDesign +0x40
    CSpeciesDesign class ptr +0x08, portrait std::string +0x20,
      species_name persistent +0x40, name_list std::string +0x188,
      traits array +0x1B0 (element is CSpeciesTrait*, key std::string +0x148)
    CSettings._pInstance (base+0x546BD78) + 0xA40 = SGalaxyConfigSettingsSP
      (template CString header +0x08, shape CString header +0x38; see FIELD_SPECS)

The main menu starts a new game when g_bQuickStart (base+0x546B84D) is set to 1
and g_QuickStartSave (base+0x546B868) is empty.  The front end creates a random
CHuman and design, sets CFrontEndIdler+0x218, and starts the game on its next
update.  For a chosen preset, le_obs.c's main-thread heartbeat catches that flag
and calls CGameState::AccessLocalHuman + CHuman::SetDesign, mirroring the Windows
reference MenuManager::OnFrame.
"""
from __future__ import annotations

import glob
import os
import re
import time

from ..game_link import ObsError
from ..jsonrpc import ToolError
from ..localise import Localiser
from . import util

# Engine globals/functions (Linux 4.5.2)
DESIGN_DB_GLOB = 0x5782DD0
PRESCRIPTED_ARR = 0xC78
USER_ARR = 0xC90
CSETTINGS_GLOB = 0x546BD78
SP_OFF = 0xA40
CC_DB_GLOB = 0x5732588
NULL_CC_GLOB = 0x572D218
G_QUICKSTART = 0x546B84D
G_QUICKSTART_SAVE = 0x546B868

FN_IS_PLAYABLE = 0x25068E0
FN_IS_VALID = 0x2505BE0
FN_FAKE_CTOR = 0x2690AB0
FN_FAKE_SET = 0x2690CF0
FN_FAKE_DTOR = 0x2691AA0
FN_SAVE_GAME = 0x1C9A230

# CEmpireDesign / CSpeciesDesign field offsets
ED_KEY = 0x18
ED_NAME = 0x3D8
ED_SPECIES = 0x40
ED_AUTHORITY = 0x488
ED_ETHICS = 0x490
ED_CIVICS = 0x4A8
ED_GOVERNMENT = 0x4C0
ED_ORIGIN = 0x530
SD_CLASS = 0x08
SD_PORTRAIT = 0x20
SD_NAME = 0x40
SD_NAME_LIST = 0x188
SD_TRAITS = 0x1B0
TRAIT_KEY = 0x148
TYPE_KEY = 0x20

# SGalaxyConfigSettingsSP fields (offset, kind)
FIXED_UNSET = -100000
FIXED_SCALE = 100000

_STR_FIELDS = {"template": 0x08, "shape": 0x38}
_INT_FIELDS = {
    "num_empires": 0x68,
    "num_advanced_empires": 0x6C,
    "num_fallen_empires": 0x70,
    "num_marauder_empires": 0x74,
    "num_nomad_empires": 0x78,
    "mid_game_start": 0xF8,
    "end_game_start": 0xFC,
    "victory_year": 0x100,
    "num_guaranteed_colonies": 0x104,
    "aggressiveness": 0x108,
    "difficulty": 0x10C,
    "crisis_type": 0x110,
    "scaling": 0x115,
    "technology_difficulty_scale": 0x119,
    "cosmic_storm_early_game_spawn_max_cap": 0x140,
    "cosmic_storm_mid_game_spawn_max_cap": 0x144,
    "cosmic_storm_late_game_spawn_max_cap": 0x148,
}
_FIXED_FIELDS = {
    "num_wormhole_pairs": 0x88,
    "num_gateways": 0x80,
    "num_hyperlanes": 0x90,
    "colonizable_planet_odds": 0x98,
    "resource_abundance": 0xA0,
    "primitive_odds": 0xA8,
    "crises": 0xB0,
    "technology": 0xB8,
    "traditions": 0xC0,
    "naval_capacity_mult": 0xC8,
    "command_limit_galaxy_mult": 0xD0,
    "logistic_ceiling_v2": 0xD8,
    "growth_scale": 0xE0,
    "logistics_fleet_upkeep_costs": 0xE8,
    "logistics_planet_deficit_costs": 0xF0,
    "cosmic_storm_early_game_spawn_chance_scale": 0x128,
    "cosmic_storm_mid_game_spawn_chance_scale": 0x130,
    "cosmic_storm_late_game_spawn_chance_scale": 0x138,
    "cosmic_storm_spawn_cooldown_scale": 0x150,
    "cosmic_storm_devastation": 0x158,
    "voidworms_scaling": 0x160,
    "cutholoids_scaling": 0x168,
    "fallen_empire_strength_scale": 0x170,
}
_BOOL_FIELDS = {
    "advanced_starts_near_player": 0x114,
    "random_empires": 0x11D,
    "random_advanced_empires": 0x11E,
    "random_fallen_empires": 0x11F,
    "random_marauder_empires": 0x120,
    "random_nomad_empires": 0x121,
    "caravaneers_enabled": 0x122,
    "lgate_enabled": 0x123,
    "difficulty_adjusted_ai_modifiers": 0x124,
    "clustered": 0x190,
    "ironman": 0x191,
}
_ENUM_FIELDS = {
    "difficulty": ("difficulty", 2),
    "aggressiveness": ("aggressiveness", 0),
    "crisis_type": ("crisis_type", 0),
    "scaling": ("scaling", 0),
    "technology_difficulty_scale": ("technology_difficulty_scale", 2),
}
_ENUMS = {
    "difficulty": (
        ["civilian", "cadet", "ensign", "captain", "commodore", "admiral", "grand_admiral"],
        ["DIFFICULTY_CIVILIAN", "DIFFICULTY_CADET", "DIFFICULTY_ENSIGN", "DIFFICULTY_CAPTAIN",
         "DIFFICULTY_COMMODORE", "DIFFICULTY_ADMIRAL", "DIFFICULTY_GRAND_ADMIRAL"],
    ),
    "aggressiveness": (
        ["normal", "high", "low"],
        ["AGGRESSIVENESS_NORMAL", "AGGRESSIVENESS_HIGH", "AGGRESSIVENESS_LOW"],
    ),
    "crisis_type": (
        ["any", "prethoryn", "unbidden", "contingency", "synth_queen", "all"],
        ["CRISIS_TYPE_ANY", "CRISIS_TYPE_PRETHORYN", "CRISIS_TYPE_UNBIDDEN",
         "CRISIS_TYPE_CONTINGENCY", "CRISIS_TYPE_SYNTH_QUEEN", "CRISIS_TYPE_ALL"],
    ),
    "scaling": (
        ["off", "mid", "late"],
        ["scaling_off", "scaling_mid", "scaling_late"],
    ),
    "technology_difficulty_scale": (
        ["off", "low", "normal", "high", "extreme"],
        ["DIFF_TECH_SCALING_OFF", "DIFF_TECH_SCALING_LOW", "DIFF_TECH_SCALING_NORMAL",
         "DIFF_TECH_SCALING_HIGH", "DIFF_TECH_SCALING_EXTREME"],
    ),
}

_LOC = None


def _loc():
    global _LOC
    if _LOC is None:
        _LOC = Localiser(files=("main_1_l_english.yml", "main_2_l_english.yml",
                                "main_3_l_english.yml"))
    return _LOC


def _base(link):
    return int(link.status()["base"], 16)


def _array(link, addr):
    """Pointers in a CPdxArray (data @ +8, count @ +0x14)."""
    data = util.u64(link, addr + 8)
    count = util.u32(link, addr + 0x14)
    if data < 0x10000 or data > 0x7FFFFFFFFFFF or count <= 0 or count > 4096:
        return []
    out = []
    for i in range(count):
        try:
            p = util.u64(link, data + i * 8)
        except ObsError:
            break
        if p > 0x10000:
            out.append(p)
    return out


def _key_of_ptr(link, p):
    return link._string(p + TYPE_KEY) if p and p > 0x10000 else ""


def _type_keys(link, arr_addr):
    out = []
    for p in _array(link, arr_addr):
        try:
            k = _key_of_ptr(link, p)
        except ObsError:
            k = ""
        if k:
            out.append(k)
    return out


def _design_fields(link, ptr):
    key = link._string(ptr + ED_KEY)
    try:
        name = util.persistent_name(link, ptr + ED_NAME)
    except Exception:
        name = ""
    if not name:
        name = key
    species = ptr + ED_SPECIES
    try:
        species_name = util.persistent_name(link, species + SD_NAME)
    except Exception:
        species_name = ""
    class_key = ""
    portrait = ""
    name_list = ""
    try:
        class_key = _key_of_ptr(link, util.u64(link, species + SD_CLASS))
    except Exception:
        pass
    try:
        portrait = link._string(species + SD_PORTRAIT)
    except Exception:
        pass
    try:
        name_list = link._string(species + SD_NAME_LIST)
    except Exception:
        pass
    traits = []
    for p in _array(link, species + SD_TRAITS):
        try:
            k = link._string(p + TRAIT_KEY)
            if k:
                traits.append(k)
        except Exception:
            pass
    return {
        "key": key,
        "name": name,
        "species_name": species_name,
        "species_class": class_key,
        "portrait": portrait,
        "name_list": name_list,
        "traits": traits,
        "ethics": _type_keys(link, ptr + ED_ETHICS),
        "civics": _type_keys(link, ptr + ED_CIVICS),
        "authority": _key_of_ptr(link, util.u64(link, ptr + ED_AUTHORITY)),
        "government": _key_of_ptr(link, util.u64(link, ptr + ED_GOVERNMENT)),
        "origin": _key_of_ptr(link, util.u64(link, ptr + ED_ORIGIN)),
    }


def _design_entries(link):
    base = _base(link)
    db = util.u64(link, base + DESIGN_DB_GLOB)
    entries = []
    if db > 0x10000:
        for src, off in (("prescripted", PRESCRIPTED_ARR), ("user", USER_ARR)):
            for p in _array(link, db + off):
                try:
                    key = link._string(p + ED_KEY)
                except ObsError:
                    key = ""
                entries.append((p, src, key))
    return entries


class _Validator:
    """SScopedFakeCountry wrapper for IsPlayable / IsEmpireDesignValid (reason 3)."""
    def __init__(self, link):
        self.link = link
        self.base = _base(link)
        self.fake = 0
        self.cc_arr = 0
        self.cc_cap = 0
        self.null_cc = 0

    def __enter__(self):
        link = self.link
        self.fake = link.alloc(0x400)
        link._write(self.fake, b"\0" * 0x400)
        link.invoke(FN_FAKE_CTOR, self.fake)
        cdb = util.u64(link, self.base + CC_DB_GLOB)
        self.cc_arr = util.u64(link, cdb + 0x18) if cdb > 0x10000 else 0
        self.cc_cap = util.u32(link, cdb + 0x20) if cdb > 0x10000 else 0
        self.null_cc = util.u64(link, self.base + NULL_CC_GLOB)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.fake:
                self.link.invoke(FN_FAKE_DTOR, self.fake)
        except Exception:
            pass
        return False

    def check(self, ptr):
        link = self.link
        playable = bool(link.invoke(FN_IS_PLAYABLE, ptr) & 0xFF)
        link.invoke(FN_FAKE_SET, self.fake, ptr, 1)
        cid = util.u32(link, self.fake)
        country = 0
        if self.cc_arr > 0x10000 and (cid & 0xFFFFFF) < self.cc_cap:
            try:
                country = util.u64(link, self.cc_arr + (cid & 0xFFFFFF) * 16 + 8)
            except Exception:
                country = 0
        if not country:
            country = self.null_cc
        # fresh reason CString per design: verified in-game (reusing one after a failed
        # validation double-freed inside the engine)
        reason = util.make_cstring(link)
        ok = bool(link.invoke(FN_IS_VALID, 3, ptr, country, reason) & 0xFF)
        reason_text = ""
        if not ok:
            try:
                reason_text = util.render_markup(util.read_cstring(link, reason))
            except Exception:
                reason_text = ""
        return playable, ok, reason_text


def list_designs(link, playable_only=False):
    entries = _design_entries(link)
    out = []
    if entries:
        with _Validator(link) as v:
            for ptr, src, _key in entries:
                info = _design_fields(link, ptr)
                playable, valid, reason = v.check(ptr)
                if playable_only and not playable:
                    continue
                info.update({
                    "source": src,
                    "playable": playable,
                    "valid": valid,
                })
                if not valid:
                    info["invalid_reason"] = reason or "validation failed"
                out.append(info)
    pres = sum(1 for d in out if d["source"] == "prescripted")
    return {
        "count": len(out),
        "prescripted_count": pres,
        "user_count": len(out) - pres,
        "designs": out,
    }


def get_design(link, key):
    for ptr, src, k in _design_entries(link):
        if k == key:
            info = _design_fields(link, ptr)
            with _Validator(link) as v:
                playable, valid, reason = v.check(ptr)
            info.update({"source": src, "playable": playable, "valid": valid})
            if not valid:
                info["invalid_reason"] = reason or "validation failed"
            return info
    raise ToolError(f"No empire design with key {key} (stellaris_list_empire_designs)")


# ---------------------------------------------------------------- galaxy setup

_PDX_TOKEN = re.compile(r'#.*$|"((?:[^"\\]|\\.)*)"|([={}])|([^\s={}]+)', re.M)


def _tokenize_pdx(text):
    tokens = []
    for line in text.splitlines():
        line = re.sub(r'#.*$', '', line)
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            if ch.isspace():
                i += 1
            elif ch in "={}":
                tokens.append(ch)
                i += 1
            elif ch == '"':
                j = i + 1
                buf = []
                while j < n and line[j] != '"':
                    if line[j] == '\\' and j + 1 < n:
                        j += 1
                    buf.append(line[j])
                    j += 1
                tokens.append(("str", "".join(buf)))
                i = j + 1
            else:
                j = i
                while j < n and not line[j].isspace() and line[j] not in "={}#\"":
                    j += 1
                tokens.append(line[i:j])
                i = j
        tokens.append("\n")
    return tokens


def _parse_pdx(text):
    """Minimal Pdx script parser: list of (key, value) entries; value is str or list."""
    tokens = [t for t in _tokenize_pdx(text) if t != "\n"]
    pos = 0

    def parse_value():
        nonlocal pos
        if pos >= len(tokens):
            return ""
        t = tokens[pos]
        if t == "{":
            pos += 1
            block = []
            while pos < len(tokens) and tokens[pos] != "}":
                block.append(parse_entry())
            if pos < len(tokens) and tokens[pos] == "}":
                pos += 1
            return block
        if isinstance(t, tuple):
            pos += 1
            return t[1]
        pos += 1
        return t

    def parse_entry():
        nonlocal pos
        if pos >= len(tokens):
            return (None, None)
        t = tokens[pos]
        if isinstance(t, tuple):
            pos += 1
            return (None, t[1])
        key = t
        pos += 1
        if pos < len(tokens) and tokens[pos] == "=":
            pos += 1
            return (key, parse_value())
        return (key, None)

    out = []
    while pos < len(tokens):
        if tokens[pos] == "}":
            pos += 1
            continue
        out.append(parse_entry())
    return out


def _find_key(block, key):
    for k, v in block or []:
        if k == key:
            return v
    return None


def _num(block, key):
    v = _find_key(block, key)
    if v is None or isinstance(v, list):
        return None
    try:
        return int(float(str(v)))
    except (TypeError, ValueError):
        return None


def _game_dir():
    cands = []
    env = os.environ.get("LE_GAMEDIR")
    if env:
        cands.append(env)
    cands.append("/game")
    for c in cands:
        if os.path.isdir(os.path.join(c, "map", "setup_scenarios")):
            return c
    return cands[0]


def _galaxy_files():
    gdir = _game_dir()
    sizes = []
    sdir = os.path.join(gdir, "map", "setup_scenarios")
    try:
        names = sorted(f for f in os.listdir(sdir) if f.endswith(".txt"))
    except OSError:
        names = []
    for fn in names:
        try:
            with open(os.path.join(sdir, fn), encoding="utf-8", errors="replace") as f:
                parsed = _parse_pdx(f.read())
        except OSError:
            continue
        for top_key, block in parsed:
            if top_key != "setup_scenario" or not isinstance(block, list):
                continue
            name = _find_key(block, "name")
            if not isinstance(name, str):
                continue
            emp = _find_key(block, "num_empires")
            emp = emp if isinstance(emp, list) else []
            sizes.append({
                "template": name,
                "stars": _num(block, "num_stars"),
                "empires": {"min": _num(emp, "min"), "max": _num(emp, "max"),
                            "default": _num(block, "num_empire_default")},
                "fallen_empires": {"max": _num(block, "fallen_empire_max"),
                                   "default": _num(block, "fallen_empire_default")},
                "marauder_empires": {"max": _num(block, "marauder_empire_max"),
                                     "default": _num(block, "marauder_empire_default")},
                "nomad_empires": {"max": _num(block, "nomad_empire_max"),
                                  "default": _num(block, "nomad_empire_default")},
                "advanced_empires_default": _num(block, "advanced_empire_default"),
            })
    sizes.sort(key=lambda s: (s.get("stars") or 0, s.get("template") or ""))
    shapes = []
    gxdir = os.path.join(gdir, "map", "galaxy")
    try:
        gnames = sorted(f for f in os.listdir(gxdir) if f.endswith(".txt"))
    except OSError:
        gnames = []
    for fn in gnames:
        try:
            with open(os.path.join(gxdir, fn), encoding="utf-8", errors="replace") as f:
                parsed = _parse_pdx(f.read())
        except OSError:
            continue
        for k, _v in parsed:
            if k and k not in shapes:
                shapes.append(k)
    return {"sizes": sizes, "shapes": shapes}


def _sp(link):
    base = _base(link)
    cs = util.u64(link, base + CSETTINGS_GLOB)
    if cs < 0x10000:
        raise ToolError("The game's settings are not loaded")
    return cs + SP_OFF


def _enum_choices():
    loc = _loc()
    out = {}
    for field, (enum_name, _unset) in _ENUM_FIELDS.items():
        shorts, keys = _ENUMS[enum_name]
        out[field] = [{"value": s, "name": loc.expand(k)} for s, k in zip(shorts, keys)]
    return out


def get_galaxy_settings(link):
    sp = _sp(link)
    values = {}
    for name, off in _STR_FIELDS.items():
        try:
            s = link._string(sp + off + 0x10)
        except ObsError:
            s = ""
        values[name] = s or None
    for name, off in _INT_FIELDS.items():
        v = util.u32(link, sp + off)
        if v == 0xFFFFFFFF:
            values[name] = None
        else:
            values[name] = v
    for name, off in _FIXED_FIELDS.items():
        v = util.u64(link, sp + off)
        if v >= 1 << 63:
            v -= 1 << 64
        values[name] = None if v == FIXED_UNSET else v / FIXED_SCALE
    for name, off in _BOOL_FIELDS.items():
        values[name] = bool(util.u8(link, sp + off))
    choices = _enum_choices()
    for field, (enum_name, _unset) in _ENUM_FIELDS.items():
        shorts, _keys = _ENUMS[enum_name]
        off = _INT_FIELDS[field]
        raw = util.u32(link, sp + off)
        values[field] = shorts[raw] if 0 <= raw < len(shorts) else raw
    return {
        "settings": values,
        "choices": choices,
        "note": "null resets to the galaxy size's own value; multipliers/odds 1.0 = normal",
    }


def _validate_galaxy(settings, current, files):
    known = (set(_STR_FIELDS) | set(_INT_FIELDS) | set(_FIXED_FIELDS)
             | set(_BOOL_FIELDS) | set(_ENUM_FIELDS))
    if not isinstance(settings, dict) or not settings:
        raise ToolError("Pass the settings to change as an object")
    for k in settings:
        if k not in known:
            raise ToolError(f"Unknown galaxy setting {k} (known: {', '.join(sorted(known))})")
    sizes = files.get("sizes", [])
    shapes = files.get("shapes", [])
    if settings.get("template") is not None and not isinstance(settings.get("template"), str):
        raise ToolError("template is a galaxy size name (string) or null")
    if settings.get("template") is not None and not any(s["template"] == settings["template"] for s in sizes):
        raise ToolError("template is one of: " + ", ".join(s["template"] for s in sizes))
    if settings.get("shape") is not None and not isinstance(settings.get("shape"), str):
        raise ToolError("shape is a key (string) or null")
    if settings.get("shape") is not None and settings["shape"] not in shapes:
        raise ToolError("shape is one of: " + ", ".join(shapes))
    template = settings.get("template", current.get("template"))
    size = next((s for s in sizes if s["template"] == template), None)
    if size:
        def within(key, max_v, min_v=0):
            v = settings.get(key)
            if not isinstance(v, int) or isinstance(v, bool):
                return None
            if v < min_v or (max_v is not None and v > max_v):
                return f"{key} for a {size['template']} galaxy is {min_v}..{max_v}"
            return None
        emp = settings.get("num_empires")
        if emp is None:
            emp = current.get("num_empires")
        if emp is None:
            emp = size["empires"].get("default")
        err = (within("num_empires", size["empires"].get("max"), size["empires"].get("min") or 0)
               or within("num_fallen_empires", size["fallen_empires"].get("max"))
               or within("num_marauder_empires", size["marauder_empires"].get("max"))
               or within("num_nomad_empires", size["nomad_empires"].get("max"))
               or (within("num_advanced_empires", emp) if isinstance(emp, int) else None))
        if err:
            raise ToolError(err)
    # type and range checks before any write
    for k, v in settings.items():
        if k in _STR_FIELDS:
            if v is not None and not isinstance(v, str):
                raise ToolError(f"{k} is a key (string) or null")
        elif k in _INT_FIELDS and k not in _ENUM_FIELDS:
            if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
                raise ToolError(f"{k} is a whole number or null")
            if isinstance(v, int) and not (-1 <= v <= 100000):
                raise ToolError(f"{k} is out of range")
        elif k in _ENUM_FIELDS:
            enum_name, unset = _ENUM_FIELDS[k]
            shorts, keys = _ENUMS[enum_name]
            if v is None:
                continue
            if isinstance(v, int) and not isinstance(v, bool):
                if not (0 <= v < len(shorts)):
                    raise ToolError(f"{k} is one of: {', '.join(shorts)}")
            elif isinstance(v, str):
                lv = v.lower()
                if not any(lv == s or lv == key.lower() for s, key in zip(shorts, keys)):
                    raise ToolError(f"{k} is one of: {', '.join(shorts)}")
            else:
                raise ToolError(f"{k} is one of: {', '.join(shorts)}")
        elif k in _FIXED_FIELDS:
            if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool)):
                raise ToolError(f"{k} is a number (1.0 = normal) or null")
            if isinstance(v, (int, float)) and not (0 <= float(v) <= 1000):
                raise ToolError(f"{k} is out of range (0..1000)")
        elif k in _BOOL_FIELDS:
            if v is not None and not isinstance(v, bool):
                raise ToolError(f"{k} is true or false or null")


def set_galaxy_settings(link, settings):
    sp = _sp(link)
    current = get_galaxy_settings(link)["settings"]
    files = _galaxy_files()
    _validate_galaxy(settings, current, files)
    for k, v in settings.items():
        if k in _STR_FIELDS:
            util.assign_cstring(link, sp + _STR_FIELDS[k], "" if v is None else v)
        elif k in _ENUM_FIELDS:
            enum_name, unset = _ENUM_FIELDS[k]
            shorts, keys = _ENUMS[enum_name]
            if v is None:
                num = unset
            elif isinstance(v, int):
                num = v
            else:
                lv = v.lower()
                num = next(i for i, (s, key) in enumerate(zip(shorts, keys))
                           if lv == s or lv == key.lower())
            link._write(sp + _INT_FIELDS[k], int(num).to_bytes(4, "little", signed=False))
        elif k in _INT_FIELDS:
            num = -1 if v is None else int(v)
            link._write(sp + _INT_FIELDS[k], num.to_bytes(4, "little", signed=False))
        elif k in _FIXED_FIELDS:
            val = FIXED_UNSET if v is None else int(round(float(v) * FIXED_SCALE))
            link._write(sp + _FIXED_FIELDS[k], val.to_bytes(8, "little", signed=True))
        elif k in _BOOL_FIELDS:
            link._write(sp + _BOOL_FIELDS[k], b"\x01" if v else b"\x00")
    out = get_galaxy_settings(link)
    out["changed"] = len(settings)
    return out


# ------------------------------------------------------------ start / save game

_SAFE_NAME = re.compile(r"^[^\\/:*?\"<>|]+$")


def _clean_save_name(name):
    if not isinstance(name, str):
        raise ToolError("name must be a string")
    stem = name[:-4] if len(name) > 4 and name.lower().endswith(".sav") else name
    stem = stem.strip()
    if not stem or len(stem) > 120 or not _SAFE_NAME.match(stem) or stem in (".", ".."):
        raise ToolError("name is a file name without folders")
    return stem


def _save_roots():
    roots = []
    env = os.environ.get("LE_SAVE_ROOT")
    if env:
        roots.append(env)
    roots.append(os.path.expanduser("~/.local/share/Paradox Interactive/Stellaris/save games"))
    return roots


def save_game(link, name, overwrite=False, wait=True):
    scr = link.screen()
    if scr.get("screen") != "ingame":
        raise ToolError(f"Not in a game (screen: {scr.get('screen')})")
    idler = link._idler_ptr()
    if not idler:
        raise ToolError("Not in a game (no in-game idler)")
    stem = _clean_save_name(name)
    scratch = link.alloc(0x40)
    link._write(scratch, b"\0" * 0x40)
    util.assign_cstring(link, scratch, stem)
    status = int(link.invoke(FN_SAVE_GAME, idler, scratch, 0, 1 if overwrite else 0))
    if status == 1:
        raise ToolError(f"A save named {stem} exists; pass overwrite=true to replace it")
    if status == 2:
        raise ToolError("This campaign has as many saves as the game allows; delete some first")
    if status != 0:
        raise ToolError(f"The game refused the save (status {status})")
    result = {"success": True, "name": stem + ".sav",
              "message": "Saving; the file is written over the next frames"}
    if wait:
        deadline = time.time() + 15.0
        found = None
        while time.time() < deadline:
            for root in _save_roots():
                pat = os.path.join(root, "*", stem + ".sav")
                hits = glob.glob(pat)
                if hits:
                    found = hits[0]
                    break
            if found:
                break
            time.sleep(0.2)
        if found:
            result["path"] = found
            result["bytes"] = os.path.getsize(found)
        else:
            result["confirmed"] = False
    return result


def _country_summary(link):
    try:
        info = link.country()
        c = info.get("country")
        if not c:
            return None
        ptr = int(c, 16)
        return {
            "country": c,
            "name": util.persistent_name(link, ptr + 0x1428) or "",
            "name_key": link._string(ptr + 0x1428 + 0x18) or "",
        }
    except Exception:
        return None


def start_new_game(link, empire="random", galaxy=None, save_name=None,
                   save_overwrite=False, wait=True, timeout=900.0, poll=0.5):
    scr = link.screen()
    if scr.get("screen") != "frontend":
        raise ToolError(
            f"A new game starts from the main menu (screen: {scr.get('screen')}); "
            "launch the game with LE_START_MENU=1 to reach the main menu")
    base = _base(link)
    design_ptr = 0
    design_key = "random"
    if empire and empire not in ("random", "none"):
        design_key = str(empire)
        found = None
        for ptr, _src, key in _design_entries(link):
            if key == design_key:
                found = ptr
                break
        if not found:
            raise ToolError(f"No empire design with key {design_key} (stellaris_list_empire_designs)")
        with _Validator(link) as v:
            playable, valid, reason = v.check(found)
        if not playable:
            raise ToolError(f'"{design_key}" is not playable (its playable condition)')
        if not valid:
            raise ToolError(f'The game refuses "{design_key}": {reason or "validation failed"}')
        design_ptr = found
    if galaxy:
        set_galaxy_settings(link, galaxy)
    # queue the handoff before flipping the quick-start flag, otherwise the front
    # end can create its random human in the gap
    link.raw(f"pendingdesign 0x{design_ptr:x}" if design_ptr else "pendingdesign 0")
    util.assign_cstring(link, base + G_QUICKSTART_SAVE, "")
    link._write(base + G_QUICKSTART, b"\x01")
    result = {
        "success": True,
        "empire": design_key,
        "handoff": bool(design_ptr),
        "message": "Starting; the main menu launches the game on its next frame",
    }
    if galaxy:
        result["galaxy"] = get_galaxy_settings(link)["settings"]
    if not wait:
        result["waiting"] = False
        return result
    t0 = time.time()
    entered = False
    while time.time() - t0 < timeout:
        time.sleep(poll)
        try:
            s = link.screen()
        except ObsError:
            continue
        if s.get("screen") == "ingame":
            entered = True
            break
    if not entered:
        raise ToolError(f"Timed out waiting for the new game after {int(timeout)}s")
    # The main-menu new-game path relies on the minimal environment's built-in headless patches.
    # Skip the nested per-day GUI frame (CGameState::RenderFrame) as the minimal environment's
    # does after loading a save. Do not block asset extensions here: the new-game
    # transition may still load portraits/textures and blocked files crash VFS.
    # Clear the front-end idle throttle (throttle 100) so the game runs at full speed.
    try:
        link.raw("throttle 0")
    except Exception:
        pass
    try:
        link.patch(0x1B02840, 0xC3)
        result["headless_trims"] = True
    except Exception as exc:
        result["headless_trims"] = f"failed: {exc}"
    result["started"] = True
    result["screen"] = "ingame"
    result["seconds"] = round(time.time() - t0, 1)
    try:
        st = link.gstate()
        result["date"] = st.get("date")
    except Exception:
        pass
    country = _country_summary(link)
    if country:
        result["playing"] = country
    if save_name:
        result["save"] = save_game(link, save_name, overwrite=save_overwrite)
    return result


def exit_to_main_menu(link, wait=True, timeout=120.0, poll=0.5):
    """Ask CInGameIdler::UpdateInternal to run DoResign and return to the front end.

    Verified Linux 4.5.2 layout (source/stellaris_4.5_source.cpp ~line 685915):
      CInGameIdler+0xA60  resigned flag (set by DoResign)
      CInGameIdler+0xA61  resign_pending flag; UpdateInternal calls DoResign(this)
      CInGameIdler+0xA62  quit flag used by cmd_quitgame
    """
    before = link.screen().get("screen")
    if before == "frontend":
        try:
            link.raw("throttle 100")
        except Exception:
            pass
        return {"success": True, "already": True, "screen": "frontend",
                "message": "Already at the main menu"}
    if before != "ingame":
        raise ToolError(f"Not in a game (screen: {before})")
    idler = link._idler_ptr()
    if not idler:
        raise ToolError("Not in a game (no in-game idler)")
    if link.read_bytes(idler + 0xA60, 1)[0]:
        result = {"success": True, "message": "Already leaving for the main menu"}
    else:
        link._write(idler + 0xA61, b"\x01")
        result = {"success": True,
                  "message": "Leaving for the main menu (ironman games are saved first)"}
    if not wait:
        result["waiting"] = False
        return result
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(poll)
        try:
            s = link.screen()
        except ObsError:
            continue
        if s.get("screen") == "frontend":
            try:
                link.raw("throttle 100")
            except Exception:
                pass
            result.update({"screen": "frontend", "seconds": round(time.time() - t0, 1)})
            return result
    raise ToolError(f"Timed out waiting for the main menu after {int(timeout)}s")


def register(server, link):
    def call(fn):
        def handler(args):
            try:
                return fn(args)
            except ToolError:
                raise
            except ObsError as e:
                raise ToolError(str(e))
            except Exception as e:
                raise ToolError(str(e))
        return handler

    server.add_tool(
        "stellaris_list_empire_designs",
        "List the empire designs the main menu offers (prescripted presets and any user "
        "designs): key, localized name, species, class, portrait, traits, ethics, civics, "
        "authority, government, origin, source, playable and engine validation (valid / "
        "invalid_reason). Keys are for stellaris_new_game's empire argument.",
        {"type": "object",
         "properties": {"playable_only": {"type": "boolean",
                                          "description": "Only designs the game lets you start (default false)"}},
         "additionalProperties": False},
        call(lambda a: list_designs(link, bool(a.get("playable_only", False)))))

    server.add_tool(
        "stellaris_get_empire_design",
        "One empire design by key, including its playable / valid flags and full trait, "
        "ethic and civic keys.",
        {"type": "object",
         "properties": {"key": {"type": "string"}},
         "required": ["key"], "additionalProperties": False},
        call(lambda a: get_design(link, str(a.get("key") or ""))))

    server.add_tool(
        "stellaris_get_new_game_options",
        "Everything a new game can be set to: galaxy sizes parsed from the game's "
        "map/setup_scenarios (template, stars, empire count limits/defaults), shapes from "
        "map/galaxy, the current single-player galaxy settings (null = the size's own "
        "value), and the choices for difficulty, aggressiveness, crisis_type, scaling and "
        "technology_difficulty_scale.",
        {"type": "object", "additionalProperties": False},
        call(lambda a: {**_galaxy_files(), **get_galaxy_settings(link)}))

    server.add_tool(
        "stellaris_set_galaxy_settings",
        "Set single-player galaxy settings for the next new game (main menu). Fields use "
        "the game's settings-file names from stellaris_get_new_game_options; null resets a "
        "field to the galaxy size's default. Values are checked against the galaxy size's "
        "limits first; unknown names or out-of-range values write nothing.",
        {"type": "object",
         "properties": {"settings": {"type": "object",
                                     "description": "Galaxy settings by name (e.g. template, shape, num_empires, difficulty, ...)"}},
         "required": ["settings"], "additionalProperties": False},
        call(lambda a: set_galaxy_settings(link, a.get("settings") or {})))

    server.add_tool(
        "stellaris_new_game",
        "Start a new single-player game from the main menu: optionally set galaxy settings, "
        "pick a preset empire by key (or \"random\"), launch through the quick-start handoff, "
        "wait until the in-game screen is up, and optionally save the new campaign.",
        {"type": "object",
         "properties": {
             "empire": {"type": "string",
                        "description": "Preset design key from stellaris_list_empire_designs, or \"random\" (default)"},
             "galaxy": {"type": "object",
                        "description": "Optional galaxy settings to set before launching"},
             "save_name": {"type": "string",
                           "description": "Optional save file name (without .sav) to create once in game"},
             "save_overwrite": {"type": "boolean",
                                "description": "Overwrite an existing save with save_name (default false)"},
             "wait": {"type": "boolean",
                      "description": "Wait until the game is in (default true)"},
             "timeout": {"type": "number",
                         "description": "Seconds to wait for the new game (default 900)"},
         },
         "additionalProperties": False},
        call(lambda a: start_new_game(
            link,
            empire=a.get("empire") or "random",
            galaxy=a.get("galaxy"),
            save_name=a.get("save_name"),
            save_overwrite=bool(a.get("save_overwrite", False)),
            wait=bool(a.get("wait", True)),
            timeout=float(a.get("timeout", 900.0)))))

    server.add_tool(
        "stellaris_exit_to_main_menu",
        "Leave the current game and return to the main menu (in-game). Sets the "
        "CInGameIdler resign flag (+0xA61) so the next update runs DoResign, then waits "
        "for the front end (ironman games are saved first). Does not quit the process.",
        {"type": "object",
         "properties": {
             "wait": {"type": "boolean",
                      "description": "Wait until the main menu is up (default true)"},
             "timeout": {"type": "number",
                         "description": "Seconds to wait for the main menu (default 120)"},
         },
         "additionalProperties": False},
        call(lambda a: exit_to_main_menu(
            link,
            wait=bool(a.get("wait", True)),
            timeout=float(a.get("timeout", 120.0)))))

    server.add_tool(
        "stellaris_save_game",
        "Save the current single-player campaign to a local save file (in-game). Returns "
        "the save path and size once the file appears (or confirmed=false if not yet written).",
        {"type": "object",
         "properties": {
             "name": {"type": "string", "description": "Save file name (a .sav suffix is optional)"},
             "overwrite": {"type": "boolean", "description": "Replace an existing save (default false)"},
             "wait": {"type": "boolean",
                      "description": "Wait up to 15s for the file to appear (default true)"},
         },
         "required": ["name"], "additionalProperties": False},
        call(lambda a: save_game(link, a.get("name") or "", overwrite=bool(a.get("overwrite", False)),
                                 wait=bool(a.get("wait", True)))))