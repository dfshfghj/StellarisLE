"""Tool registry for the Linux MCP server.

Implemented now (observation only, over the lible_obs abstract socket):
    stellaris_get_status        partial status (screen/date/pause/speed/country)
    stellaris_obs_*             the bridge's own commands (screen, gstate, idler,
                                country, db, read, rva, regions, status)

Everything else in ref/mcp-452's surface is registered as a stub from ref_tools.json:
the name and description match the ref server, the call answers with what is missing
(field offsets, main-thread command dispatch, or a new bridge command).  Set
LE_MCP_STUBS=0 to hide the stubs from tools/list.
"""
from __future__ import annotations

import json
import os

from .game_link import DBS, GameLink, ObsError
from .jsonrpc import ToolError
from .sdk import Sdk

HERE = os.path.dirname(os.path.abspath(__file__))

OBS_SCHEMA_EMPTY = {"type": "object", "additionalProperties": False}

MISSING = []

ID_OFFSETS = {"country": 0x20, "colony": 0x10, "fleet": 0x30, "species": 0x10,
              "galobj": 0x08, "planet": 0x18, "leader": 0x20}


def _live_count(link, name):
    """Entries whose id is not 0xFFFFFFFF (the registries have dead slots)."""
    db = link.db(name)
    if not db.get("ok"):
        return None
    off = ID_OFFSETS[name]
    n = 0
    for e in db["entries"]:
        if int.from_bytes(link.read_bytes(int(e["ptr"], 16) + off, 4), "little") != 0xFFFFFFFF:
            n += 1
    return n


def _ids(link):
    def handler(args):
        name = args.get("name")
        off = ID_OFFSETS.get(name)
        if off is None:
            raise ToolError(f"unknown database '{name}'")
        db = link.db(name)
        if not db.get("ok"):
            return db
        items = []
        for e in db["entries"]:
            buf = link.read_bytes(int(e["ptr"], 16) + off, 4)
            idv = int.from_bytes(buf[:4], "little")
            items.append({"slot": e["index"], "ptr": e["ptr"], "id": idv,
                          "id_hex": hex(idv), "valid": idv != 0xFFFFFFFF})
        return {"ok": True, "db": name, "id_offset": hex(off), "entries": items,
                "note": "slot is the registry position; sparse registries (planet, leader) "
                        "do not index by id, so slot need not equal id"}
    return handler


FIXED_SCALE = 100000.0
GS_RVA = 0x5733568
RES_DB_RVA = 0x57542A0
CC_OWNED_PLANETS = 0x2690          # CPdxArray data@0, count@+0xC
CC_EMP_SIZE = 0x2F48               # u32 (header 0x3008 - 0xC0)
CC_USED_NAVAL = 0x2F30             # i64 fixed point (header 0x2FF0 - 0xC0)
FN_CALC_STARBASE_USED = 0x2351E00  # CCountry::CalcStarbaseCapacityUsed() const -> CFixedPoint
FN_CALC_STARBASE_CAP = 0x2352020   # CCountry::CalcStarbaseCapacity(CString*) const -> CFixedPoint
CC_RULER = 0x1AE0                  # TPdxRef<CLeader> (header 0x1BA0 - 0xC0)
CC_COUNCIL = 0x18F0                # CCountryCouncil*
COUNCIL_AGENDA = 0x60
FN_CALC_NAVAL_CAP = 0x23A4090      # CCountry::CalcNavalCapacity(bool,bool,CString*)
FN_CALC_ALL_POPS = 0x23A2BF0       # CCountry::CalcAllPops()
FN_OVERALL_LEADER_CAP = 0x23A3930  # CCountry::CalcOverallLeaderCap()
FN_AGENDA_COST = 0x2323C30         # CCouncilAgenda::GetCost(CCountry const*,CString*)
FN_RESOURCE_MAX = 0x2072E80        # CStrategicResource::GetMaximumForCountry(CCountry const&)
RES_NAME = 0x30
RES_BASE_MAX = 0x110


def _rd_u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _rd_u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _rd_i64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little", signed=True)


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _owned_colonies(link, country):
    if not country:
        return None
    data = _rd_u64(link, country + CC_OWNED_PLANETS)
    n = _rd_u32(link, country + CC_OWNED_PLANETS + 0xC)
    if 0x10000 < data < 0x7FFFFFFFFFFF and 0 <= n < 4096:
        return n
    return None


def _extend_resource_stats(link, country, res):
    if not isinstance(res, dict) or not country:
        return res
    try:
        base = int(link.status()["base"], 16)
        db = _rd_u64(link, base + RES_DB_RVA)
        if db < 0x10000:
            return res
        arr = _rd_u64(link, db + 0x08)
        count = _rd_u32(link, db + 0x14)
        if not 0x10000 < arr < 0x7FFFFFFFFFFF or not 0 < count <= 256:
            return res
        for i in range(count):
            rp = _rd_u64(link, arr + i * 8)
            if rp < 0x10000:
                continue
            key = link._string(rp + RES_NAME)
            if not key or key not in res or not isinstance(res[key], dict):
                continue
            base_max = _rd_i64(link, rp + RES_BASE_MAX)
            if base_max < 0:
                continue  # uncapped resource (ref default -100000)
            try:
                raw = int(link.invoke(FN_RESOURCE_MAX, rp, country))
            except ObsError:
                continue
            if raw < 0:
                continue
            maxv = round(raw / FIXED_SCALE, 2)
            res[key]["max"] = maxv
            res[key]["capped"] = res[key].get("stockpile", 0.0) >= maxv
    except ObsError:
        pass
    return res


def _status(link):
    def handler(_args):
        try:
            # keep the bridge error (contains "observation bridge") propagating intact
            link.status()
            screen = link.screen()
            gstate = link.gstate()
            try:
                idler_info = link.idler()
            except ObsError:
                idler_info = {"idler": None}
            country_info = link.country()
            try:
                res = link.resources()
            except ObsError:
                res = None

            idle_hex = idler_info.get("idler") if isinstance(idler_info, dict) else None
            in_game = bool(idle_hex)
            speed = int(idler_info.get("speed", 0) or 0) if in_game else 0
            is_paused = bool(idler_info.get("paused", False)) if in_game else False
            country = 0
            if isinstance(country_info, dict) and country_info.get("country"):
                try:
                    country = int(country_info["country"], 16)
                except (TypeError, ValueError):
                    country = 0

            date = None
            if in_game and isinstance(gstate, dict) and gstate.get("state") == "ok":
                raw = int(gstate.get("raw") or 0)
                if raw >= 0x29C55C0:
                    total_days = (raw - 0x29C55C0) // 24
                    year = total_days // 360
                    month = (total_days % 360) // 30 + 1
                    day = (total_days % 360) % 30 + 1
                    date = {"year": year, "month": month, "day": day,
                            "formatted": f"{year:04d}.{month:02d}.{day:02d}"}
                elif gstate.get("date"):
                    parts = str(gstate["date"]).split(".")
                    if len(parts) == 3 and all(p.isdigit() for p in parts):
                        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
                        date = {"year": y, "month": m, "day": d,
                                "formatted": f"{y:04d}.{m:02d}.{d:02d}"}

            from .modules import (contacts as contacts_mod, discoveries as discoveries_mod,
                                  events as events_mod, fleets as fleets_mod,
                                  galaxy as galaxy_mod, government as gov_mod,
                                  leaders as leaders_mod, market as market_mod,
                                  outliner as outliner_mod, situation as sit_mod,
                                  society as soc_mod, species as species_mod,
                                  tech as tech_mod)

            colonies = _safe(lambda: _owned_colonies(link, country)) if country else None
            if colonies is None:
                colonies = _safe(lambda: _live_count(link, "colony"))

            fl = _safe(lambda: fleets_mod.read_fleet_summary(link)) if in_game else None
            empire = {"colonies": colonies}
            if isinstance(fl, dict):
                empire["fleet_count"] = fl.get("fleet_count", 0)
                empire["total_military_power"] = fl.get("all_military_power", 0.0)
            try:
                ov = galaxy_mod.read_topology_summary(link)
                empire["systems_total"] = ov["systems_total"]
                empire["owned_systems"] = ov["player"]["owned_systems"]
            except (ObsError, KeyError, TypeError):
                pass

            research = None
            try:
                st = tech_mod.read_state(link)
                research = {k: (v["current"] or {}).get("key") for k, v in st.items()}
            except (ObsError, KeyError, TypeError):
                pass

            res_table = res.get("resources") if isinstance(res, dict) else None
            if res_table and country:
                _safe(lambda: _extend_resource_stats(link, country, res_table))

            stats = None
            situation_log = None
            council = None
            society = None
            leaders_s = None
            species_s = None
            fleets_s = None
            market_s = None
            discoveries_s = None
            contacts_s = None
            outliner_s = None

            if in_game:
                alerts = _safe(lambda: events_mod.get_alerts(link), []) or []
                alert_ids = {a.get("alert_id") for a in alerts if isinstance(a, dict)}
                alert_types = {a.get("type") for a in alerts if isinstance(a, dict)}

                empire_size = _safe(lambda: _rd_u32(link, country + CC_EMP_SIZE), 0) if country else 0
                sb_used_raw = _safe(
                    lambda: int(link.invoke(FN_CALC_STARBASE_USED, country)), 0) if country else 0
                sb_cap_raw = _safe(
                    lambda: int(link.invoke(FN_CALC_STARBASE_CAP, country, 0)), 0) if country else 0
                nav_used_raw = _safe(lambda: _rd_i64(link, country + CC_USED_NAVAL), 0) if country else 0
                nav_cap_raw = _safe(
                    lambda: int(link.invoke(FN_CALC_NAVAL_CAP, country, 0, 0, 0)), 0) if country else 0
                stats = {
                    "empire_size": int(empire_size or 0),
                    "colonies": int(colonies or 0),
                    "starbases": {
                        "used": max(0, int(round(sb_used_raw / FIXED_SCALE))),
                        "capacity": max(0, int(round(sb_cap_raw / FIXED_SCALE))),
                    },
                    "naval_capacity": {
                        "used": max(0, int(round(nav_used_raw / FIXED_SCALE))),
                        "capacity": max(0, int(round(nav_cap_raw / FIXED_SCALE))),
                    },
                }

                sit = _safe(lambda: sit_mod.read_situation_log(link))
                if isinstance(sit, dict) and isinstance(sit.get("summary"), dict):
                    s = sit["summary"]
                    situation_log = {
                        "situations_count": s.get("situations_count", 0),
                        "special_projects_count": s.get("special_projects_count", 0),
                        "anomalies_count": s.get("anomalies_count", 0),
                    }

                summ = _safe(lambda: leaders_mod.read_leaders_summary(link))
                if isinstance(summ, dict):
                    leaders_s = {
                        "total_hired": summ.get("total_hired", 0),
                        "leader_capacity": summ.get("leader_capacity"),
                        "pool_count": summ.get("pool_count"),
                        "has_unspent_trait_points": bool(summ.get("has_unspent_trait_points"))
                        or (40 in alert_ids)
                        or ("alert_unspent_leader_trait_points" in alert_types),
                    }
                else:
                    leaders_s = {
                        "total_hired": 0, "leader_capacity": None, "pool_count": None,
                        "has_unspent_trait_points": (40 in alert_ids)
                        or ("alert_unspent_leader_trait_points" in alert_types),
                    }

                gov_sum = _safe(lambda: gov_mod.read_government_summary(link))
                if isinstance(gov_sum, dict):
                    council = {
                        "ruler_name": gov_sum.get("ruler_name") or "",
                        "active_agenda": gov_sum.get("active_agenda") or "",
                        "active_agenda_name": gov_sum.get("active_agenda_name") or "",
                        "agenda_progress": gov_sum.get("agenda_progress") or 0.0,
                        "agenda_cost": gov_sum.get("agenda_cost"),
                        "agenda_ready": bool(gov_sum.get("agenda_ready")),
                        "councilor_count": int(gov_sum.get("councilor_count") or 0),
                    }

                ed = _safe(lambda: soc_mod.read_edicts(link))
                tr = _safe(lambda: soc_mod.read_traditions(link))
                if isinstance(ed, dict) or isinstance(tr, dict):
                    ad_sum = (tr or {}).get("summary") or {}
                    adopted = int(ad_sum.get("adopted_trees_count") or 0)
                    unlocked = int(ad_sum.get("unlocked_traditions_count") or 0)
                    active_ed = int(((ed or {}).get("summary") or {}).get("active_edicts_count") or 0)
                    next_cost = ad_sum.get("next_tradition_cost")
                    if next_cost is None:
                        next_cost = 300.0 if unlocked == 0 else \
                            round((300.0 + ((unlocked * 8.0) ** 1.8)) * 100.0) / 100.0
                    can_unlock = (17 in alert_ids) or ("alert_unlock_tradition" in alert_types)
                    society = {
                        "can_unlock_tradition": can_unlock,
                        "next_tradition_cost": next_cost,
                        "adopted_trees_count": adopted,
                        "unlocked_traditions_count": unlocked,
                        "active_edicts_count": active_ed,
                        "edict_fund": 0.0,
                    }

                sp = _safe(lambda: species_mod.read_species(link))
                if isinstance(sp, dict):
                    pops = sp.get("total_empire_pops")
                    if pops is None and country:
                        pops = _safe(lambda: int(link.invoke(FN_CALC_ALL_POPS, country)), None)
                    species_s = {
                        "founder_species_id": sp.get("founder_species_id"),
                        "founder_species_name": sp.get("founder_species_name") or "",
                        "total_species_in_galaxy": sp.get(
                            "total_species_in_galaxy", sp.get("count", 0)),
                        "empire_colonies_count": sp.get("empire_colonies_count",
                                                        colonies or 0),
                        "total_empire_pops": pops,
                    }

                if isinstance(fl, dict):
                    fleets_s = {
                        "military_fleets_count": fl.get("military_fleets_count", 0),
                        "civilian_fleets_count": fl.get("civilian_fleets_count", 0),
                        "total_military_power": fl.get("total_military_power", 0.0),
                        "total_reinforceable_fleets": fl.get("total_reinforceable_fleets"),
                    }

                market_s = _safe(lambda: market_mod.get_summary(link))

                disc = _safe(lambda: discoveries_mod.read_discoveries(link, "relics"))
                if isinstance(disc, dict) and isinstance(disc.get("relics"), dict):
                    held = disc["relics"].get("held_count")
                    if held is not None:
                        discoveries_s = {"held_relics_count": held,
                                         "can_activate_relic": held > 0}

                ct = _safe(lambda: contacts_mod.read_contacts(link, "none"))
                if isinstance(ct, dict):
                    contacts_s = {
                        "known_empires_count": ct.get("total_known_empires", 0),
                        "pending_first_contacts_count": ct.get("pending_first_contacts_count", 0),
                    }

                ol = _safe(lambda: outliner_mod.read_outliner(link, include_alerts=False, light=True))
                if isinstance(ol, dict):
                    outliner_s = {k: ol.get(k) for k in (
                        "sectors_summary", "military_fleets_summary",
                        "civilian_fleets_summary", "armies_summary") if k in ol}

            out = {
                "ok": True,
                "bridge": f"linux-obs@{link.name}",
                "partial": False,
                "screen": screen,
                "game": gstate,
                "idler": idler_info,
                "country": country_info,
                "in_game": in_game,
                "is_paused": is_paused,
                "speed": speed,
                "empire": empire,
                "research": research,
                "resources": res_table,
                "missing": [],
                "note": "ref GetStatusJson fields; summaries and max/capped are best-effort "
                        "for the current in-game session",
            }
            if in_game:
                if date:
                    out["date"] = date
                out["stats"] = stats
                out["situation_log"] = situation_log
                out["council"] = council
                out["society"] = society
                out["leaders"] = leaders_s
                out["species"] = species_s
                out["fleets"] = fleets_s
                out["market"] = market_s
                out["discoveries"] = discoveries_s
                out["contacts"] = contacts_s
                out["outliner"] = outliner_s
            return out
        except ObsError as e:
            raise ToolError(str(e))
        except Exception as e:
            msg = str(e)
            if "observation bridge" not in msg:
                msg = f"observation bridge error: {msg}"
            raise ToolError(msg)
    return handler


def _resources(link):
    def handler(_args):
        try:
            return link.resources()
        except ObsError as e:
            raise ToolError(str(e))
    return handler


def _set_paused(link):
    def handler(args):
        paused = args.get("paused")
        if not isinstance(paused, bool):
            raise ToolError("paused must be a boolean")
        try:
            return {"ok": True, **link.set_paused(paused)}
        except ObsError as e:
            raise ToolError(str(e))
    return handler


def _set_speed(link):
    def handler(args):
        speed = args.get("speed")
        if isinstance(speed, bool) or not isinstance(speed, int) or not 0 <= speed <= 4:
            raise ToolError("speed must be an integer 0..4")
        try:
            return {"ok": True, **link.set_speed(speed)}
        except ObsError as e:
            raise ToolError(str(e))
    return handler


def _run_console(link):
    def handler(args):
        line = args.get("command")
        if not isinstance(line, str) or not line.strip():
            raise ToolError("command must be a non-empty string")
        if len(line) >= 4096:
            raise ToolError("command line must be 1..4095 characters")
        try:
            from .modules import util
            base = int(link.status()["base"], 16)
            console = int.from_bytes(link.read_bytes(base + 0x6177EE0, 8), "little")
            if console < 0x10000:
                raise ToolError("CConsole::_pInstance is null (console not created yet)")
            scratch = link.alloc(0x40)
            link._write(scratch, b"\0" * 0x40)
            util.assign_cstring(link, scratch, line)
            # a long `effect ...` (e.g. 800 create_ship iterations) can take well over the
            # bridge's default 3 s read timeout; without a longer timeout the reply is lost
            # and invoke() used to fail with IndexError
            old_timeout = link.timeout
            link.timeout = max(old_timeout, 180.0)
            try:
                link.invoke(0x41F3780, console, scratch)
            finally:
                link.timeout = old_timeout
            return {"ok": True, "command": line}
        except ObsError as e:
            raise ToolError(str(e))
    return handler


def _obs(link, fn):
    def handler(args):
        try:
            return fn(link, args)
        except (ObsError, ValueError) as e:
            raise ToolError(str(e))
    return handler


def _sdk_info(sdk):
    def handler(args):
        pat = (args.get("pattern") or "").lower()
        rows = [{"class": c, "ent": len(sdk.ent.get(c, {})), "rt": len(sdk.rt.get(c, {}))}
                for c in sdk.classes() if not pat or pat in c.lower()]
        return {"ok": True, "count": len(rows), "counts": sdk.counts(), "classes": rows[:200]}
    return handler


def _sdk_fields(sdk):
    def handler(args):
        cls = args.get("class")
        if not cls:
            raise ToolError("class is required")
        fields = sdk.fields(cls)
        if not fields:
            raise ToolError(f"unknown class {cls}")
        pat = (args.get("pattern") or "").lower()
        rows = [{"field": k, "offset": hex(v[0]), "source": v[1]}
                for k, v in sorted(fields.items(), key=lambda kv: kv[1][0])
                if not pat or pat in k.lower()]
        return {"ok": True, "class": cls, "count": len(rows), "fields": rows}
    return handler


def _sdk_symbols(sdk):
    def handler(args):
        section = args.get("section", "glob")
        table = {"glob": sdk.glob, "db": sdk.db, "fn": sdk.fn,
                 "vt": sdk.vt, "cmd": sdk.cmd}.get(section)
        if table is None:
            raise ToolError("section must be glob, db, fn, vt or cmd")
        pat = (args.get("pattern") or "").lower()
        rows = [{"name": k, "rva": hex(v)} for k, v in sorted(table.items())
                if not pat or pat in k.lower()]
        return {"ok": True, "section": section, "count": len(rows), "symbols": rows[:500]}
    return handler


def _entity_list(link, sdk):
    def handler(args):
        db = args.get("db")
        cls = sdk.class_for_db(db)
        if not cls:
            raise ToolError(f"unknown db/class {db}")
        info = link.db(db)
        if not info.get("ok"):
            return info
        arr = int(info["arr"], 16)
        cap = int(info["cap"])
        fields = sdk.fields(cls)
        id_off, _ = sdk.field(cls, "id")
        wanted = args.get("fields") or []
        picked = {}
        for name in wanted:
            if name in fields:
                picked[name] = fields[name][0]
        limit = int(args.get("limit") or 20)
        rows = []
        for slot in range(cap):
            if len(rows) >= limit:
                break
            raw = link.read_bytes(arr + slot * 8, 8)
            ptr = int.from_bytes(raw, "little") if len(raw) == 8 else 0
            if ptr < 0x10000:
                continue
            e = {"slot": slot, "ptr": hex(ptr)}
            if id_off is not None:
                v = int.from_bytes(link.read_bytes(ptr + id_off, 4), "little")
                e.update({"id": v, "id_hex": hex(v), "valid": v != 0xFFFFFFFF})
            if picked:
                max_off = max(picked.values())
                buf = link.read_bytes(ptr, max_off + 8)
                e["fields"] = {k: _decode(buf, off) for k, off in picked.items()}
            rows.append(e)
        return {"ok": True, "db": db, "class": cls, "capacity": cap,
                "field_offsets": {k: hex(v) for k, v in picked.items()}, "entries": rows}
    return handler


def _decode(buf, off, size=8):
    b = buf[off:off + size]
    if not b:
        return {}
    out = {"raw": b.hex(" ")}
    if len(b) >= 4:
        v = int.from_bytes(b[:4], "little")
        out["u32"], out["u32_hex"] = v, hex(v)
    if len(b) >= 8:
        v = int.from_bytes(b[:8], "little")
        out["u64"] = hex(v)
        if 0x10000 < v < 0x7FFFFFFFFFFF:
            out["ptr"] = hex(v)
    txt = bytearray()
    for x in b:
        if 32 <= x < 127:
            txt.append(x)
        else:
            break
    if len(txt) >= 4:
        out["ascii"] = txt.decode()
    return out


def _entity(link, sdk):
    def handler(args):
        db = args.get("db")
        cls = sdk.class_for_db(db)
        if not cls:
            raise ToolError(f"unknown db/class {db}")
        fields = sdk.fields(cls)
        if not fields:
            raise ToolError(f"no offsets for {cls}")
        pat = (args.get("pattern") or "").lower()
        sel = {k: v for k, v in fields.items() if not pat or pat in k.lower()}
        if not sel:
            raise ToolError("no field matches the pattern")
        max_off = max(v[0] for v in sel.values())
        ptr = link.object_ptr(db, int(args.get("slot", 0)))
        buf = link.read_bytes(ptr, max_off + 8)
        out = {}
        for k, (off, src) in sorted(sel.items(), key=lambda kv: kv[1][0]):
            out[k] = {"offset": hex(off), "source": src, **_decode(buf, off)}
        return {"ok": True, "db": db, "class": cls, "slot": int(args.get("slot", 0)),
                "ptr": hex(ptr), "fields": out}
    return handler


def _stub(tool):
    def handler(_args):
        raise ToolError(json.dumps({
            "ok": False,
            "status": "not_implemented_on_linux",
            "tool": tool["name"],
            "ref_method": tool["method"],
            "kind": tool["kind"],
            "missing": ("field offsets / database walk" if tool["kind"] == "read"
                        else "main-thread command dispatch (write path)"),
            "available_now": "stellaris_get_status, stellaris_get_resources, stellaris_set_paused/speed, stellaris_sdk_*, stellaris_entity*",
        }, ensure_ascii=False, indent=2))
    return handler


def _ref_tools():
    with open(os.path.join(HERE, "ref_tools.json"), encoding="utf-8") as f:
        return json.load(f)


def register(server, link: GameLink | None = None):
    link = link or GameLink()
    try:
        sdk = Sdk()
    except OSError as e:
        sdk = None
        server.log(f"offsets_452.json not loaded: {e}")

    if sdk:
        server.add_tool(
            "stellaris_sdk_info",
            "Batch offset table of the 4.5.2 Linux build (generated from the symbolized binary): "
            "408 classes with 2,266 serialized/runtime fields, plus glob/db/fn/vt/cmd addresses. "
            "Filter class names with `pattern`.",
            {"type": "object", "properties": {"pattern": {"type": "string"}},
             "additionalProperties": False},
            _sdk_info(sdk))
        server.add_tool(
            "stellaris_sdk_fields",
            "All known offsets of one class (serialized `ent` and runtime `rt`), sorted by "
            "offset. Filter field names with `pattern`.",
            {"type": "object",
             "properties": {"class": {"type": "string"}, "pattern": {"type": "string"}},
             "required": ["class"], "additionalProperties": False},
            _sdk_fields(sdk))
        server.add_tool(
            "stellaris_sdk_symbols",
            "Generated address table: glob (globals/singletons), db (TPdxRef<X>::_pDatabase), "
            "fn (engine functions), vt (vtables), cmd (command vtables). RVAs, add the module "
            "base from stellaris_obs_bridge.",
            {"type": "object",
             "properties": {"section": {"type": "string",
                                        "enum": ["glob", "db", "fn", "vt", "cmd"]},
                            "pattern": {"type": "string"}},
             "required": ["section"], "additionalProperties": False},
            _sdk_symbols(sdk))
        server.add_tool(
            "stellaris_entity_list",
            "Slots of a database with object pointer and id (verified id offsets; id != "
            "0xFFFFFFFF means live). `fields` decodes the named offsets of every entry in one "
            "pass (e.g. [\"name\",\"owner\"]). Works for the seven bridge databases and any "
            "class in the db table.",
            {"type": "object",
             "properties": {"db": {"type": "string", "enum": list(DBS)},
                            "limit": {"type": "integer", "minimum": 1},
                            "fields": {"type": "array", "items": {"type": "string"}}},
             "required": ["db"], "additionalProperties": False},
            _entity_list(link, sdk))
        server.add_tool(
            "stellaris_entity",
            "Decoded view of one database object using the whole batch offset table: every "
            "ent/rt field as raw bytes + u32/u64/pointer/ascii. `pattern` filters field names "
            "(e.g. 'name', 'owner', 'budget'). This is the generic reader that covers all "
            "2,266 offsets at once.",
            {"type": "object",
             "properties": {"db": {"type": "string", "enum": list(DBS)},
                            "slot": {"type": "integer", "minimum": 0},
                            "pattern": {"type": "string"}},
             "required": ["db"], "additionalProperties": False},
            _entity(link, sdk))

    server.add_tool(
        "stellaris_get_status",
        "Current game status matching ref GetStatusJson: in_game/is_paused/speed, date "
        "{year,month,day,formatted}, stats {empire_size, colonies, starbases {used,capacity}, "
        "naval_capacity {used,capacity}}, situation_log, council, society, leaders, species, "
        "fleets, market, discoveries, contacts and outliner summaries, plus the full resource "
        "table with stockpile/income/expense/net and optional max/capped. Legacy keys (screen, "
        "game, idler, country, empire, research) are preserved.",
        OBS_SCHEMA_EMPTY, _status(link))

    server.add_tool(
        "stellaris_get_resources",
        "Empire resources (26 entries: energy, minerals, food, research, influence, unity, "
        "trade, consumer_goods, alloys, strategic and special resources): stockpile, monthly "
        "income, monthly expense and net, read from the economy module and the country's "
        "last-month tables. Requires an in-game session.",
        OBS_SCHEMA_EMPTY, _resources(link))

    server.add_tool(
        "stellaris_set_paused",
        "Pauses or unpauses the simulation by writing the in-game idler's paused flag "
        "(CInGameIdler+0x594). Returns the new speed/paused/popup state. Minimal action "
        "layer: no main-thread command dispatch.",
        {"type": "object",
         "properties": {"paused": {"type": "boolean"}},
         "required": ["paused"], "additionalProperties": False},
        _set_paused(link))

    server.add_tool(
        "stellaris_set_speed",
        "Sets the simulation speed (0..4) by writing CInGameIdler+0x590. Returns the new "
        "speed/paused/popup state. Minimal action layer: no main-thread command dispatch.",
        {"type": "object",
         "properties": {"speed": {"type": "integer", "minimum": 0, "maximum": 4}},
         "required": ["speed"], "additionalProperties": False},
        _set_speed(link))

    server.add_tool(
        "stellaris_run_console",
        "Debug/test helper: runs one line in the in-game console on the main thread via "
        "CConsole::RunCommandNow (as if typed into the console, e.g. 'effect ...'). Skips normal "
        "engine action validation; returns ok/command.",
        {"type": "object",
         "properties": {"command": {"type": "string"}},
         "required": ["command"], "additionalProperties": False},
        _run_console(link))

    server.add_tool("stellaris_obs_bridge",
                    "Observation bridge health: base address, whether gamestate/idler are "
                    "available, game pid.",
                    OBS_SCHEMA_EMPTY, _obs(link, lambda l, a: l.status()))
    server.add_tool("stellaris_obs_screen",
                    "Which screen the engine is on (frontend/ingame/none) plus the idler "
                    "pointers, read from the engine's own globals.",
                    OBS_SCHEMA_EMPTY, _obs(link, lambda l, a: l.screen()))
    server.add_tool("stellaris_obs_gstate",
                    "Game date and day count from CGameState (date=YYYY.MM.DD, days since "
                    "2200.01.01), or state=none when no game is loaded.",
                    OBS_SCHEMA_EMPTY, _obs(link, lambda l, a: l.gstate()))
    server.add_tool("stellaris_obs_idler",
                    "In-game idler: speed (0-4), paused, and popup count.",
                    OBS_SCHEMA_EMPTY, _obs(link, lambda l, a: l.idler()))
    server.add_tool("stellaris_obs_country",
                    "Player country pointer via GetPlayerCountry().",
                    OBS_SCHEMA_EMPTY, _obs(link, lambda l, a: l.country()))
    server.add_tool(
        "stellaris_obs_db",
        "Walk one TPdxRefDatabase: base pointer, slot array, capacity, the first four live "
        "object pointers and the live count. Databases: " + ", ".join(DBS) + ".",
        {"type": "object",
         "properties": {"name": {"type": "string", "enum": list(DBS)}},
         "required": ["name"], "additionalProperties": False},
        _obs(link, lambda l, a: l.db(a.get("name"))))
    server.add_tool(
        "stellaris_obs_ids",
        "Object id field of every live entry in a database, using the verified id offsets "
        "(country 0x20, colony 0x10, fleet 0x30, species 0x10, galobj 0x08, planet 0x18, "
        "leader 0x20). Valid entries have id != 0xFFFFFFFF. This is the safe replacement for "
        "the bridge's verify command, which assumes id == slot (wrong for sparse registries).",
        {"type": "object",
         "properties": {"name": {"type": "string", "enum": list(DBS)}},
         "required": ["name"], "additionalProperties": False},
        _ids(link))
    server.add_tool(
        "stellaris_obs_read",
        "Raw memory dump through the bridge: 16 rows of 16 bytes from an absolute address "
        "(decimal or 0x...). Unreadable pages are rejected by the bridge.",
        {"type": "object",
         "properties": {"addr": {"type": "string", "description": "absolute address, e.g. 0x55d0..."}},
         "required": ["addr"], "additionalProperties": False},
        _obs(link, lambda l, a: l.read(a.get("addr"))))
    server.add_tool(
        "stellaris_obs_rva",
        "Raw memory dump at executable base + rva (the RVAs in HANDOFF and the sdk headers).",
        {"type": "object",
         "properties": {"rva": {"type": "string", "description": "RVA, e.g. 0x5733568"}},
         "required": ["rva"], "additionalProperties": False},
        _obs(link, lambda l, a: l.rva(a.get("rva"))))
    server.add_tool("stellaris_obs_regions",
                    "Readable memory ranges of the game process (from /proc/self/maps).",
                    OBS_SCHEMA_EMPTY, _obs(link, lambda l, a: l.regions()))

    from .modules import (actions_colony, actions_diplomacy, actions_empire,
                          actions_fleet_extra, actions_galaxy, actions_governance,
                          actions_naming, actions_sector, actions_ship,
                          actions_species_collection, actions_starbase, armies, buildables,
                          contacts, discoveries, events, fleets, galaxy, government, jobs,
                          leaders, market, megastructure, outliner, planetary, planets, read_collections,
    read_construction, read_espionage, read_governance,
                          sectors, setup, shipdesign, shipdesigns, situation, society, species,
                          species_mod, tech, war)
    setup.register(server, link)
    events.register(server, link)
    tech.register(server, link)
    contacts.register(server, link)
    market.register(server, link)
    discoveries.register(server, link)
    government.register(server, link)
    society.register(server, link)
    shipdesign.register(server, link)
    shipdesigns.register(server, link)
    situation.register(server, link)
    armies.register(server, link)
    fleets.register(server, link)
    war.register(server, link)
    leaders.register(server, link)
    species.register(server, link)
    galaxy.register(server, link)
    megastructure.register(server, link)
    planets.register(server, link)
    jobs.register(server, link)
    sectors.register(server, link)
    outliner.register(server, link)
    planetary.register(server, link)
    buildables.register(server, link)
    species_mod.register(server, link)
    read_governance.register(server, link)
    read_construction.register(server, link)
    read_collections.register(server, link)
    read_espionage.register(server, link)
    from . import actions
    actions.register(server, link)
    actions_galaxy.register(server, link)
    actions_ship.register(server, link)
    actions_empire.register(server, link)
    actions_diplomacy.register(server, link)
    actions_governance.register(server, link)
    actions_fleet_extra.register(server, link)
    actions_starbase.register(server, link)
    actions_sector.register(server, link)
    actions_naming.register(server, link)
    actions_species_collection.register(server, link)
    actions_colony.register(server, link)
    from .engine_action_adapter import wrap_engine_actions
    wrapped = wrap_engine_actions(server)
    server.log(f"engine action adapter: {len(wrapped)} tools routed via @le_engine")

    implemented = set(server.tools)
    stubs = 0
    if os.environ.get("LE_MCP_STUBS", "1") != "0":
        for t in _ref_tools():
            if t["name"] in implemented:
                continue
            desc = (f"[Linux stub] {t['description']}\n\n"
                    f"Not available yet: ref bridge method '{t['method']}' "
                    f"({t['kind']}); returns a missing report.")
            server.add_tool(t["name"], desc,
                            {"type": "object", "additionalProperties": True}, _stub(t))
            stubs += 1
    return len(implemented), stubs
