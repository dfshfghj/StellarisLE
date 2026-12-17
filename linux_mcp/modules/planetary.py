"""Planetary features, blockers and terraforming (port of ref outliner_manager planetary JSON).

Linux 4.5.2 layouts:
    CPlanet::deposits data +0x60 / count +0x6C; planet_class +0x148 (key +0x28);
        terraform process pointer +0xB98; build queue id +0xE4.
    TPdxRef<CDeposit>::_pDatabase 0x5733A70 (slots +0x18/16B): CDeposit id +0x10,
        type +0x18 (key at type+0x20), swap_type +0x20.
    CDepositType: category ptr +0x80 (key +0x20), clear_time u32 +0xA64,
        clear cost table +0xA8, modifiers arrays +0x858/+0x864 and +0x880/+0x88C.
    CTerraformDatabase 0x5757218 (links data +0x10, count +0x1C): link from +0x248,
        to +0x250, duration +0x240, index +0x3B8.
    CTerraformProcess: progress +0x10, total +0x18 (fixed point /1e5 days),
        target planet class pointer +0x20 (key +0x28).
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import planets, util

PLANET_DB = planets.PLANET_DB
DEPOSIT_DB = planets.DEPOSIT_DB
TERRAFORM_DB = 0x5757218
TL_FROM, TL_TO, TL_DURATION, TL_INDEX = 0x248, 0x250, 0x240, 0x3B8
TF_PROGRESS, TF_TOTAL, TF_CLASS = 0x10, 0x18, 0x20
INVALID = 0xFFFFFFFF


def _loc():
    return util.loc()


def _slot_obj(link, base, rva, obj_id):
    return planets.slot_obj(link, base, rva, obj_id, 0x10)


def _country_id(link):
    c = link.country().get("country")
    if not c:
        raise ObsError("no player country (front end?)")
    return util.u32(link, int(c, 16) + 0x20) & 0xFFFFFF


def _can_clear(link, planet, colony, deposit_id):
    from .. import actions
    q = actions.planet_queue(link, planet)
    if q is None:
        return None
    import struct
    base = util.base_addr(link)
    blob = struct.pack("<Q I I", base + actions.VT_CLEAR_BLOCKER + 0x10,
                       int(deposit_id), colony)
    addr = actions._alloc_buildable(link, blob)
    ok, _reason = actions._queue_buildable(link, addr, q, post=False)
    return bool(ok)


def _features(link, base, planet):
    qid = planets.planet_queue_id(link, planet)
    queued = planets.queued_blocker_deposits(link, base, qid)
    colony = util.u32(link, planet + planets.P_COLONY) & 0xFFFFFF
    feats = planets.read_deposit_features(link, base, planet, _loc())
    clearable = 0
    queued_count = 0
    for f in feats:
        if not f["is_blocker"]:
            f["can_clear"] = False
            f["is_queued"] = False
            f["status_text"] = ""
            continue
        f["is_queued"] = f["deposit_id"] in queued
        if f["is_queued"]:
            queued_count += 1
            f["can_clear"] = False
            f["status_text"] = "Blocker is already being cleared"
        elif colony != 0xFFFFFF and qid is not None:
            try:
                ok = _can_clear(link, planet, colony, f["deposit_id"])
            except ObsError:
                ok = None
            f["can_clear"] = ok
            if ok:
                clearable += 1
                f["status_text"] = "Can clear"
            else:
                f["status_text"] = "Clearing requirements not met"
        else:
            f["can_clear"] = False
            f["status_text"] = "No construction queue"
    summary = {
        "total_features": len(feats),
        "blockers_count": sum(1 for f in feats if f["is_blocker"]),
        "natural_features_count": sum(1 for f in feats if not f["is_blocker"]),
        "clearable_blockers_count": clearable,
        "queued_blockers_count": queued_count,
    }
    return {"planet_id": None, "summary": summary, "features": feats}


def read_features(link, planet_id):
    base, planet = planets.planet_obj(link, planet_id)
    data = _features(link, base, planet)
    data["planet_id"] = planet_id
    colony = util.u32(link, planet + planets.P_COLONY) & 0xFFFFFF
    data["colony_id"] = None if colony == 0xFFFFFF else colony
    data["note"] = "queued and clearable blockers resolved from the construction queue and engine check"
    return data


def read_clearable_blockers(link, planet_id):
    base, planet = planets.planet_obj(link, planet_id)
    cid = util.u32(link, planet + planets.P_COLONY) & 0xFFFFFF
    if cid == 0xFFFFFF:
        raise ObsError(f"planet {planet_id} has no active colony")
    feats = _features(link, base, planet)["features"]
    blockers = [f for f in feats if f["is_blocker"]]
    return {
        "planet_id": planet_id,
        "colony_id": cid,
        "summary": {
            "blockers_count": len(blockers),
            "clearable_blockers_count": sum(1 for f in blockers if f.get("can_clear")),
            "queued_blockers_count": sum(1 for f in blockers if f.get("is_queued")),
        },
        "blockers": blockers,
    }


def _can_terraform(link, planet_id, link_index):
    from .. import actions, engine
    try:
        with engine.EngineCommand(link, "start_terraformation") as cmd:
            cmd.set("planet", actions.ref_value(link, "planet", planet_id))
            cmd.set("terraform_link", int(link_index))
            cmd.set("who", _country_id(link))
            ok, _reason = cmd.valid_reason()
            return bool(ok)
    except ObsError:
        return None


def _terraform_process(link, planet, loc):
    is_terraforming = False
    current = None
    try:
        proc = util.u64(link, planet + 0xB98)
    except ObsError:
        proc = 0
    if proc > 0x10000:
        try:
            raw_prog = util.u64(link, proc + TF_PROGRESS)
            raw_total = util.u64(link, proc + TF_TOTAL)
            if raw_prog > 10 ** 16:
                raw_prog = 10 ** 16
            if raw_total > 10 ** 16:
                raw_total = 10 ** 16
            cls_ptr = util.u64(link, proc + TF_CLASS)
            to_key = "unknown"
            if cls_ptr > 0x10000:
                k = link._string(cls_ptr + 0x28)
                if k:
                    to_key = k
            if to_key == "unknown":
                link_ptr = util.u64(link, proc + 0x68)
                if link_ptr > 0x10000:
                    to_cls = util.u64(link, link_ptr + 0x250)
                    if to_cls > 0x10000:
                        k = link._string(to_cls + 0x28)
                        if k:
                            to_key = k
            if raw_total > 0 or raw_prog > 0:
                is_terraforming = True
                progress_days = raw_prog / 100000.0
                total_days = raw_total / 100000.0
                pct = (progress_days / total_days * 100.0) if total_days > 0 else 0.0
                remaining = int(total_days - progress_days) if total_days > progress_days else 0
                current = {
                    "target_planet_class": to_key,
                    "target_planet_class_name": loc.get(to_key),
                    "progress_days": int(progress_days),
                    "total_days": int(total_days),
                    "remaining_days": remaining,
                    "progress_percent": round(pct * 10.0) / 10.0,
                }
        except ObsError:
            is_terraforming = False
            current = None
    return is_terraforming, current


def _terrain_links(link, planet_id, cls, is_terraforming):
    options = []
    base = util.base_addr(link)
    loc = _loc()
    db = util.u64(link, base + TERRAFORM_DB)
    if db > 0x10000 and cls > 0x10000:
        arr = util.u64(link, db + 0x10)
        n = util.u32(link, db + 0x1C)
        if 0x10000 < arr < 0x7FFFFFFFFFFF and 0 < n < 2000:
            for i in range(n):
                ln = util.u64(link, arr + i * 8)
                if ln < 0x10000:
                    continue
                if util.u64(link, ln + TL_FROM) != cls:
                    continue
                to = util.u64(link, ln + TL_TO)
                if to < 0x10000:
                    continue
                tkey = link._string(to + 0x28)
                if not tkey:
                    continue
                idx = util.u32(link, ln + TL_INDEX)
                can_tf = False if is_terraforming else _can_terraform(link, planet_id, idx)
                options.append({
                    "link_index": idx,
                    "target_planet_class": tkey,
                    "target_planet_class_name": loc.get(tkey),
                    "duration_days": util.u32(link, ln + TL_DURATION),
                    "can_terraform": can_tf,
                })
    return options


def read_terraforming_options(link, planet_id):
    base, planet = planets.planet_obj(link, planet_id)
    loc = _loc()
    pname = planets.planet_name(link, planet)
    cls = util.u64(link, planet + planets.P_CLASS)
    ckey = link._string(cls + 0x28) if cls > 0x10000 else ""
    is_terraforming, current_process = _terraform_process(link, planet, loc)
    options = _terrain_links(link, planet_id, cls, is_terraforming)
    # CPlanet::IsTerraformable is a constant true on 4.5.2; a class must exist.
    terraformable = bool(cls > 0x10000)
    return {
        "planet_id": planet_id,
        "planet_name": pname or None,
        "current_planet_class": ckey,
        "current_planet_class_name": loc.get(ckey) if ckey else None,
        "terraformable": terraformable,
        "is_terraforming": is_terraforming,
        "current_process": current_process,
        "available_options_count": len(options),
        "options": options,
        "note": "active process read from planet+0xB98; can_terraform is engine-validated",
    }


def register(server, link):
    def features(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            data = read_features(link, pid)
            base, planet = planets.planet_obj(link, pid)
            cid = util.u32(link, planet + planets.P_COLONY) & 0xFFFFFF
            cobj = planets.colony_obj(link, cid, base) if cid != 0xFFFFFF else 0
            country = 0
            try:
                c = link.country().get("country")
                country = int(c, 16) if c else 0
            except (ObsError, ValueError):
                country = 0
            if args.get("include_surface"):
                districts = planets.colony_districts(link, base, cobj, country) if cobj else []
                buildings = []
                for d in districts:
                    for z in d.get("zones", []):
                        for b in z.get("buildings", []):
                            row = dict(b)
                            row["district_key"] = d["key"]
                            row["zone_key"] = z["key"]
                            buildings.append(row)
                data["surface"] = {"districts": districts, "buildings": buildings}
            if args.get("include_decisions"):
                from . import actions_empire
                try:
                    data["decisions"] = actions_empire.get_planetary_decisions(link, pid)
                except ObsError:
                    data["decisions"] = None
            return data
        except ObsError as e:
            raise ToolError(str(e))

    def blockers(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return read_clearable_blockers(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    def terraform(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return read_terraforming_options(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_planetary_features",
        "A planet's deposits/features in ref shape: id, key/name, description, category, "
        "blocker flag, is_queued (queue walk), can_clear (engine build-order validation), "
        "clear_time, clear_cost, modifiers, swap_type and status_text, with summary counts. "
        "Optional include_surface adds districts/zones/buildings; include_decisions adds the "
        "planetary decisions.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"},
                        "include_surface": {"type": "boolean"},
                        "include_decisions": {"type": "boolean"}},
         "required": ["planet_id"], "additionalProperties": False}, features)
    server.add_tool(
        "stellaris_get_clearable_blockers",
        "Blockers on a colonised planet must include deposit features whose category contains "
        "'blocker', with is_queued (construction queue walk) and can_clear (engine "
        "CAddBuildableToQueueCommand validation).",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, blockers)
    server.add_tool(
        "stellaris_get_terraforming_options",
        "Terraforming links from the planet's current class: target class, duration, link "
        "index and can_terraform (engine CStartTerraformationCommand validation); also "
        "terraformable, is_terraforming and the active terraform process progress.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, terraform)
