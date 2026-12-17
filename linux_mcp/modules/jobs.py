"""Planet workforce/jobs/pop groups (port of ref outliner_manager ExtractWorkforceSummary /
GetPlanetJobsJson / population breakdown).

Linux 4.5.2 layouts (from CColony::WriteMembers/ReadMember and the decompile):
    CColony: pop_groups data +0x20 / count +0x2C; pop_jobs data +0x38 / count +0x44;
        cached num_sapient_pops +0xFC0, employable_pops +0xFC4, unemploy_pop +0xFC8,
        civilian +0xFCC (pop units scaled by 100);
        favourite-job map entries +0xEE0 / mask +0xEEC (entry stride 24: occupied +4,
        category pointer +8, job type pointer +16).
    TPdxRef<CPopJob>::_pDatabase 0x5733A80 (slots +0x18/16B): id +0x10, type +0x18,
        workforce i64 +0x90, max +0x98, bonus +0xA0, limit +0xA8 (fixed point /1e5),
        pop_group ref +0xF0.
    CJobType: key std::string +0x20, flags u32 +0x918 (bit0/bit1 = can be prioritised).
    TPdxRef<CPopGroup>::_pDatabase 0x5733A78: id +0x10, species ref +0x198,
        category pointer +0x1A0, colony ref +0x1A8, size i32 +0x340,
        last_month_growth +0x344, month_start_size +0x348, habitability +0x800.
    Strata fall back to common/pop_jobs/*.txt `category =` when the category key is empty.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import planets, util

COLONY_DB = planets.COLONY_DB
JOB_DB = planets.POP_JOB_DB
POP_GROUP_DB = planets.POP_GROUP_DB
INVALID = 0xFFFFFFFF
UNEMPLOYED_SCALE = 100.0


def _loc():
    return util.loc()


def _strata():
    return planets._job_stratum_map()


def read_planet_jobs(link, planet_id):
    base, planet = planets.planet_obj(link, planet_id)
    cid = util.u32(link, planet + planets.P_COLONY) & 0xFFFFFF
    if cid == 0xFFFFFF:
        return {"planet_id": planet_id, "colony_id": None, "error": "planet has no colony",
                "total_employed_workforce": 0, "total_effective_workforce": 0,
                "unemployed": 0, "active_jobs_count": 0, "jobs": [], "pop_groups": [],
                "strata": [], "prioritized_job": None, "prioritised_job": None}
    cobj = planets.colony_obj(link, cid, base)
    if not cobj:
        raise ObsError(f"colony {cid} not found")

    cached = planets.colony_cached(link, cobj)
    jobs_raw = planets.colony_jobs(link, base, cobj)
    strata_map = _strata()
    fav = planets.favorite_jobs(link, cobj)

    strata_groups = {}
    order = ["ruler", "specialist", "worker", "civilian"]
    loc = _loc()
    for s in order:
        strata_groups[s] = {"stratum_key": s, "stratum_name": loc.get("pop_cat_" + s),
                            "total_workforce": 0, "total_effective_workforce": 0,
                            "jobs": []}
    jobs = []
    total_wf = total_eff = 0
    for j in jobs_raw:
        sk = j["stratum"] or strata_map.get(j["job_key"], "") or "worker"
        j["stratum"] = sk
        job_row = {
            "job_key": j["job_key"],
            "name": j["name"],
            "job_name": j["job_name"],
            "stratum": sk,
            "workforce": j["workforce"],
            "current_workforce": j["current_workforce"],
            "max_workforce": j["max_workforce"],
            "bonus_workforce": j["bonus_workforce"],
            "effective_workforce": j["effective_workforce"],
            "workforce_limit": j["workforce_limit"],
            "is_prioritized": j["is_prioritized"],
            "can_prioritize": j["can_prioritize"],
            "pop_group_id": j["pop_group_id"],
        }
        jobs.append(job_row)
        total_wf += j["workforce"]
        total_eff += j["effective_workforce"]
        ent = strata_groups.get(sk)
        if ent is None:
            ent = {"stratum_key": sk, "stratum_name": loc.get("pop_cat_" + sk),
                   "total_workforce": 0, "total_effective_workforce": 0, "jobs": []}
            strata_groups[sk] = ent
        ent["total_workforce"] += j["workforce"]
        ent["total_effective_workforce"] += j["effective_workforce"]
        ent["jobs"].append({k: job_row[k] for k in (
            "job_key", "job_name", "current_workforce", "max_workforce", "bonus_workforce",
            "effective_workforce", "workforce_limit", "is_prioritized", "can_prioritize")})

    # pop groups with species, size, job and stratum
    pg_rows = planets.pop_groups(link, base, cobj)
    job_by_group = {j["pop_group_id"]: j for j in jobs}
    for pg in pg_rows:
        matched = job_by_group.get(pg["pop_group_id"])
        if matched:
            pg["job_key"] = matched["job_key"]
            pg["job_name"] = matched["job_name"]
            if matched["stratum"]:
                pg["stratum"] = matched["stratum"]
        elif not pg["stratum"]:
            pg["stratum"] = strata_map.get(pg["category_key"], "")
    total_pops = sum(g["size_raw"] for g in pg_rows) if pg_rows else cached["pop_groups"]

    strata_arr = []
    for s in order:
        ent = strata_groups.get(s)
        if ent and ent["jobs"]:
            strata_arr.append(ent)
    for k, ent in strata_groups.items():
        if k not in order and ent["jobs"]:
            strata_arr.append(ent)

    prio = fav.get("key")
    return {
        "success": True,
        "planet_id": planet_id,
        "colony_id": cid,
        # legacy keys
        "total_employed_workforce": total_wf,
        "total_effective_workforce": total_eff,
        "unemployed": round(cached["unemployed_raw"] / UNEMPLOYED_SCALE, 2),
        "active_jobs_count": len(jobs),
        "jobs": jobs,
        # ref GetPlanetJobsJson / ExtractWorkforceSummary fields
        "total_workforce": total_wf,
        "strata": strata_arr,
        "prioritized_job": prio,
        "prioritised_job": prio,
        "workforce_summary": {
            "total_employed_workforce": total_wf,
            "total_effective_workforce": total_eff,
            "unemployed": round(cached["unemployed_raw"] / UNEMPLOYED_SCALE, 2),
            "active_jobs_count": len(jobs),
            "prioritized_job": prio,
            "strata": [
                {"stratum_key": e["stratum_key"], "stratum_name": e["stratum_name"],
                 "workforce": e["total_workforce"],
                 "effective_workforce": e["total_effective_workforce"],
                 "active_jobs_count": len(e["jobs"])}
                for e in strata_arr
            ],
        },
        "pop_groups": pg_rows,
        "pop_groups_count": len(pg_rows),
        "total_pops": round(total_pops / 100.0, 2),
        "total_pops_raw": total_pops,
        "employable_pops": round(cached["pop_capacity"] / 100.0, 2),
        "num_sapient_pops": round(cached["pop_groups"] / 100.0, 2),
        "civilian": round(cached["civilian_raw"] / 100.0, 2),
        "note": "pop group happiness/approval are engine-calculated (not stored in memory) "
                "and are returned as null.",
    }


def register(server, link):
    def handler(args):
        pid = args.get("planet_id")
        if not isinstance(pid, int):
            raise ToolError("planet_id is required")
        try:
            return read_planet_jobs(link, pid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool(
        "stellaris_get_planet_jobs",
        "Workforce of one planet: jobs (key, name, stratum, current/max/bonus/effective "
        "workforce, limit, prioritized/can_prioritize), employed/effective totals, unemployed, "
        "prioritized job, strata summary, and pop groups (species, category/stratum, size, "
        "growth, habitability). Happiness/approval are engine-calculated and null.",
        {"type": "object",
         "properties": {"planet_id": {"type": "integer"}},
         "required": ["planet_id"], "additionalProperties": False}, handler)
