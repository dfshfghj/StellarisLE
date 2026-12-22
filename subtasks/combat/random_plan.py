"""Random blank-template ship designs + power-balanced per-arena loadouts for the combat dataset."""
from __future__ import annotations

import math
import time
import random

from linux_mcp.game_link import ObsError
from linux_mcp.modules import actions_ship, util, shipdesigns

# Naval capacity per hull, from common/scripted_variables/03_scripted_variables_ships.txt
# (@corvette_size_multiplier = 5 ... @titan_size_multiplier = 80) and the juggernaut
# ship_size block (size_multiplier = 100).  Fauna / bio hulls use their own
# size_multiplier from common/ship_sizes.
SHIP_CAPACITY = {
    "corvette": 5,
    "frigate": 8,
    "destroyer": 10,
    "cruiser": 20,
    "battleship": 40,
    "titan": 80,
    "juggernaut": 100,
    # space fauna / bio hulls (designable; sections have mid + mutations slots)
    "space_amoeba": 5,
    "space_amoeba_mother": 20,
    "voidworms_small": 5,
    "voidworms_medium": 10,
    "voidworms_large": 40,
    "voidworms_titan": 80,
    "nanite_swarmer": 1,
    "nanite_interdictor": 15,
    "bio_titan": 80,
}


def collect_materials(link, base, hulls):
    opts = {}
    for hull in hulls:
        opts[hull] = actions_ship.get_ship_section_options(link, hull)
    pools = {}
    comp_power = {}
    for key, cp in actions_ship._component_index(link, base).items():
        if not key:
            continue
        sk = util.u8(link, cp + actions_ship.COMP_SIZE_KIND)
        tk = util.u8(link, cp + actions_ship.COMP_TYPE_KIND)
        pools.setdefault((sk, tk), []).append(key)
        try:
            comp_power[key] = util.i64(link, cp + shipdesigns.COMP_POWER)
        except Exception:
            comp_power[key] = 0
    for k in list(pools):
        pools[k] = sorted(set(pools[k]))
    cores = {}
    core_ptrs = {}
    core_power = {}
    for hull in hulls:
        keys, pw, ptrs = _find_core_keys(link, base, hull)
        cores[hull] = keys
        core_ptrs[hull] = ptrs
        core_power[hull] = pw
    return {"opts": opts, "pools": pools, "cores": cores, "core_ptrs": core_ptrs,
            "comp_power": comp_power, "core_power": core_power}


def _find_core_keys(link, base, hull):
    """Pick the highest-power core component set among existing designs of this hull."""
    db = util.u64(link, base + util.SHIPDESIGN_DB)
    if db < 0x10000:
        return [], 0, []
    arr = util.u64(link, db + 0x18)
    cap = util.u32(link, db + 0x20)
    if not (0x10000 < arr < 0x7FFFFFFFFFFF and 0 < cap <= 65536):
        return [], 0, []
    best_keys = []
    best_ptrs = []
    best_power = None
    for i in range(min(cap, 4096)):
        d = util.u64(link, arr + i * 16 + 8)
        if d < 0x10000 or (util.u32(link, d + 0x10) & 0xFFFFFF) != i:
            continue
        stage = actions_ship._stage0(link, d)
        sz = actions_ship._size_of(link, stage)
        if not sz or link._string(sz + 0x20) != hull:
            continue
        try:
            _data, cores = actions_ship._cores(link, stage)
        except Exception:
            continue
        keys = []
        ptrs = []
        power = 0
        for cp in cores:
            if cp > 0x10000:
                k = link._string(cp + actions_ship.COMP_KEY)
                if k:
                    keys.append(k)
                    ptrs.append(int(cp))
                    try:
                        power += util.i64(link, cp + shipdesigns.COMP_POWER)
                    except Exception:
                        pass
        if keys and (best_power is None or power > best_power):
            best_keys = keys
            best_ptrs = ptrs
            best_power = power
    return best_keys, (best_power or 0), best_ptrs


def _slot_candidates(pools, slot):
    sk = int(slot.get("size_kind", 0))
    tk = int(slot.get("type_kind", 0))
    out = []
    any_size = actions_ship.ANY_SIZE
    any_type = actions_ship.ANY_TYPE
    for (cs, ct), keys in pools.items():
        if (sk == cs or sk == any_size or cs == any_size) and \
                (tk == ct or tk == any_type or ct == any_type):
            out.extend(keys)
    return sorted(set(out))


def random_design_for_hull(link, cid, hull, name, materials, rng, max_attempts=120):
    """Create one random blank-template design; retry on engine validation failures."""
    opts = materials["opts"].get(hull)
    if not opts:
        raise RuntimeError(f"no section options for hull {hull}")
    pools = materials["pools"]
    comp_power = materials.get("comp_power") or {}
    core_power = int((materials.get("core_power") or {}).get(hull, 0))
    cores = materials["cores"].get(hull) or []
    last_err = None
    for _attempt in range(max_attempts):
        chosen = []
        all_slots = []
        for slopt in opts["section_slots"]:
            tpls = [t for t in slopt["templates"] if t.get("available") is not False]
            if not tpls:
                tpls = slopt["templates"]
            if not tpls:
                raise RuntimeError(f"hull {hull} slot {slopt.get('slot_name')} has no templates")
            tpl = rng.choice(tpls)
            chosen.append({"slot_name": slopt["slot_name"], "template_key": tpl["template_key"]})
            for sl in tpl.get("slots") or []:
                all_slots.append((slopt["slot_index"], sl))
        slots_spec = []
        slot_power = 0
        for sec_i, sl in all_slots:
            cands = _slot_candidates(pools, sl)
            if core_power <= 0:
                # fauna / bio hulls have no reactor (required_component_set has no
                # power_core; bio utilities report power = 0).  Only components that do
                # not drain power can be fitted.
                cands = [c for c in cands if int(comp_power.get(c, 0)) >= 0]
            if not cands:
                continue
            pick = rng.choice(cands)
            slot_power += int(comp_power.get(pick, 0))
            slots_spec.append({
                "section_index": sec_i,
                "slot_index": sl["slot_index"],
                "slot_name": sl["slot_name"],
                "component_key": pick,
            })
        if cores and core_power > 0 and core_power + slot_power < 0:
            # avoid known engine power-balance failure without paying a full validation RPC
            last_err = "projected power deficit"
            continue
        try:
            res = actions_ship.create_ship_design(
                link, hull, name, slots=slots_spec,
                core_components=cores or None, sections=chosen, country_id=cid,
                core_ptrs=(materials.get("core_ptrs") or {}).get(hull) or None)
            return {
                "name": name,
                "ship_size": hull,
                "sections": chosen,
                "slots": slots_spec,
                "core_components": cores,
                "result": res,
            }
        except Exception as exc:
            last_err = exc
            # a hard "cannot build" rejection will not change with another random roll
            if "cannot build" in str(exc):
                raise
            continue
    raise RuntimeError(f"random design {name} ({hull}) failed after {max_attempts} attempts: "
                       f"{last_err!r}")


def random_designs_for_country(link, cid, hulls, seed, name_tag, materials, variants=1):
    """Create `variants` random blank-template designs per hull for one country.

    Variant 0 keeps the plain name ``{name_tag}_{cid}_{hull}``; extra variants get a
    ``_v{k}`` suffix.  More than one variant gives the per-arena loadout planner a real
    design choice instead of one fixed design per hull per country.
    """
    rng = random.Random(int(seed) * 1000003 + int(cid) * 7919 + 13)
    created = []
    replace_sizes = set()
    custom_names = set()
    nvar = max(1, int(variants))
    for hull in hulls:
        if hull not in SHIP_CAPACITY:
            continue
        for v in range(nvar):
            name = f"{name_tag}_{cid}_{hull}" + (f"_v{v}" if v else "")
            _t0 = time.perf_counter()
            try:
                spec = random_design_for_hull(link, cid, hull, name, materials, rng)
            except Exception as exc:
                # some hulls (fauna mutations, special sections) may be rejected for a
                # given country; skip that hull instead of aborting the whole round
                print(f"[combat] warning: random design for hull {hull} "
                      f"(variant {v}) failed, skipped: {exc!r}", flush=True)
                break
            print(f"[timing] design cid={cid} {hull} v{v}: {time.perf_counter() - _t0:.2f}s",
                  flush=True)
            created.append(spec)
            replace_sizes.add(hull)
            custom_names.add(name)
    return created, replace_sizes, custom_names


def _make_roster(rng, target_cap, hulls, cap_map):
    """Random mixed roster near target capacity (weighted towards exact-ish hull counts)."""
    if not hulls:
        raise ValueError("no hulls available for roster")
    for _ in range(80):
        style = rng.choice(["single", "single", "pair", "pair", "mixed", "mixed", "mixed"])
        if style == "single" or len(hulls) == 1:
            h = rng.choice(hulls)
            n = max(1, int(round(target_cap / cap_map[h] * rng.uniform(0.94, 1.06))))
            comp = {h: n}
        elif style == "pair":
            hs = rng.sample(hulls, 2)
            n1 = rng.randint(1, max(1, int(round(target_cap * 0.65 / cap_map[hs[0]]))))
            rem = target_cap - n1 * cap_map[hs[0]]
            n2 = max(1, int(round(rem / cap_map[hs[1]] * rng.uniform(0.85, 1.15))))
            comp = {hs[0]: n1, hs[1]: n2}
            if rng.random() < 0.5:
                comp = {hs[1]: n2, hs[0]: n1}
        else:
            hs = rng.sample(hulls, rng.randint(2, len(hulls)))
            weights = {h: rng.expovariate(1.0) for h in hs}
            tot = sum(weights.values()) or 1.0
            comp = {}
            for h in hs:
                n = int(round(target_cap * weights[h] / tot / cap_map[h]))
                if n > 0:
                    comp[h] = n
            if not comp:
                continue
        cap = sum(comp[h] * cap_map[h] for h in comp)
        if 0.82 * target_cap <= cap <= 1.18 * target_cap:
            return comp, cap
    h = rng.choice(hulls)
    n = max(1, int(round(target_cap / cap_map[h])))
    return {h: n}, n * cap_map[h]


def _roster_power(comp, powers_side):
    return sum(int(n) * float(powers_side[h]["power"]) for h, n in comp.items())


def _make_capacity(comp, cap_map):
    return sum(int(n) * int(cap_map[h]) for h, n in comp.items())


def generate_arena_loadouts(arena_cids, powers, hulls, seed, target_capacity=200.0,
                            capacity_tolerance=0.30, power_sigma=0.20,
                            plan_candidates=24, attacker_cids=None,
                            target_capacity_min=0, target_capacity_max=0):
    """Build one attacker/defender roster per arena, balancing total power by capacity.

    powers: {cid: {hull: [{name, design_id, power}, ...]}}
    attacker_cids: optional per-arena attacker country ids (default 0 everywhere).
    Returns (loadouts, meta).
    """
    rng = random.Random(int(seed) * 1000003 + 0x5EED)
    hulls = [h for h in hulls if h in SHIP_CAPACITY]
    cap_map = {h: SHIP_CAPACITY[h] for h in hulls}
    target = float(target_capacity)
    loadouts = []
    for arena_i, cid in enumerate(arena_cids):
        atk_cid = int(attacker_cids[arena_i]) if attacker_cids else 0
        arng = random.Random(int(seed) * 1000003 + arena_i * 104729 + 97)
        if int(target_capacity_max or 0) > int(target_capacity_min or 0):
            target = arng.uniform(float(target_capacity_min or 0), float(target_capacity_max))
        # powers[cid][hull] may be a list of design variants (name/design_id/power);
        # pick one variant per hull per side for this arena.
        def _pick(p):
            out = {}
            for h, v in p.items():
                out[h] = arng.choice(v) if isinstance(v, list) and v else v
            return out
        p_atk = _pick(powers.get(atk_cid) or {})
        p_def = _pick(powers.get(int(cid)) or {})
        common = [h for h in hulls if h in p_atk and h in p_def]
        if not common:
            raise RuntimeError(f"arena {arena_i}: no common hulls with powers for country {cid}")
        candidates = []
        for _k in range(max(4, int(plan_candidates))):
            # attacker roster near target
            atk_target = target * arng.uniform(0.93, 1.07)
            a_comp, a_cap = _make_roster(arng, atk_target, common, cap_map)
            pa = _roster_power(a_comp, p_atk)
            if pa <= 0:
                continue
            # defender: try several shapes, scale capacity to match attacker power
            best_d = None
            for _j in range(10):
                d_probe, d_probe_cap = _make_roster(
                    arng, target * arng.uniform(0.92, 1.08), common, cap_map)
                pb0 = _roster_power(d_probe, p_def)
                if pb0 <= 0 or d_probe_cap <= 0:
                    continue
                ppc = pb0 / d_probe_cap
                desired = pa / ppc
                lo = target * (1.0 - float(capacity_tolerance))
                hi = target * (1.0 + float(capacity_tolerance))
                if desired < lo or desired > hi:
                    continue
                d_comp, d_cap = _make_roster(arng, desired, common, cap_map)
                if d_cap < lo or d_cap > hi:
                    continue
                pb = _roster_power(d_comp, p_def)
                if pb <= 0:
                    continue
                d_power = abs(math.log(pa / pb))
                d_cap_dev = (abs(a_cap - target) + abs(d_cap - target)) / target
                score = d_power + 0.15 * d_cap_dev
                if best_d is None or score < best_d[0]:
                    best_d = (score, d_comp, d_cap, pb, d_power, d_cap_dev)
            if best_d is None:
                continue
            score, d_comp, d_cap, pb, d_power, d_cap_dev = best_d
            candidates.append({
                "a_comp": a_comp, "a_cap": a_cap, "pa": pa,
                "d_comp": d_comp, "d_cap": d_cap, "pb": pb,
                "d_power": d_power, "d_cap_dev": d_cap_dev, "score": score,
            })
        if not candidates:
            # fallback: simple rosters at target and pick closest power
            a_comp, a_cap = _make_roster(arng, target, common, cap_map)
            pa = _roster_power(a_comp, p_atk)
            best = None
            for _j in range(40):
                d_comp, d_cap = _make_roster(arng, target, common, cap_map)
                pb = _roster_power(d_comp, p_def)
                if pb <= 0:
                    continue
                d_power = abs(math.log(pa / pb))
                d_cap_dev = (abs(a_cap - target) + abs(d_cap - target)) / target
                score = d_power + 0.15 * d_cap_dev
                if best is None or score < best[0]:
                    best = (score, d_comp, d_cap, pb, d_power, d_cap_dev)
            if best is None:
                raise RuntimeError(f"arena {arena_i}: could not build defender roster")
            score, d_comp, d_cap, pb, d_power, d_cap_dev = best
            candidates.append({
                "a_comp": a_comp, "a_cap": a_cap, "pa": pa,
                "d_comp": d_comp, "d_cap": d_cap, "pb": pb,
                "d_power": d_power, "d_cap_dev": d_cap_dev, "score": score,
            })
        # softmax preferentially sample power-close plans
        scores = [c["score"] for c in candidates]
        temp = max(1e-3, float(power_sigma))
        weights = [math.exp(-(s / temp) ** 2) for s in scores]
        total_w = sum(weights)
        pick = candidates[0]
        if total_w > 0:
            r = arng.random() * total_w
            acc = 0.0
            for c, w in zip(candidates, weights):
                acc += w
                if r <= acc:
                    pick = c
                    break
        pa, pb = pick["pa"], pick["pb"]
        ratio = pb / pa if pa > 0 else 0.0
        loadouts.append({
            "arena": arena_i,
            "defender_country_id": int(cid),
            "attacker": {
                "country_id": int(atk_cid),
                "composition": pick["a_comp"],
                "capacity": pick["a_cap"],
                "power_est": round(pa, 3),
                "designs": {h: p_atk[h] for h in pick["a_comp"]},
            },
            "defender": {
                "country_id": int(cid),
                "composition": pick["d_comp"],
                "capacity": pick["d_cap"],
                "power_est": round(pb, 3),
                "designs": {h: p_def[h] for h in pick["d_comp"]},
            },
            "power_ratio_def_over_atk": round(ratio, 4),
            "power_diff_log": round(pick["d_power"], 4),
            "capacity_dev": round(pick["d_cap_dev"], 4),
            "plan_candidates": len(candidates),
            "selected_score": round(pick["score"], 4),
        })
    return loadouts


def summarize_loadouts(loadouts):
    ratios = [x.get("power_ratio_def_over_atk") or 0.0 for x in loadouts]
    diffs = [x.get("power_diff_log") or 0.0 for x in loadouts]
    caps_a = [x["attacker"]["capacity"] for x in loadouts]
    caps_d = [x["defender"]["capacity"] for x in loadouts]
    if not loadouts:
        return {}
    return {
        "count": len(loadouts),
        "avg_power_ratio": round(sum(ratios) / len(ratios), 4),
        "avg_power_diff_log": round(sum(diffs) / len(diffs), 4),
        "max_power_diff_log": round(max(diffs), 4),
        "close_within_5pct": sum(1 for d in diffs if d <= 0.05),
        "close_within_10pct": sum(1 for d in diffs if d <= 0.10),
        "avg_attacker_capacity": round(sum(caps_a) / len(caps_a), 1),
        "avg_defender_capacity": round(sum(caps_d) / len(caps_d), 1),
        "min_capacity": min(caps_a + caps_d),
        "max_capacity": max(caps_a + caps_d),
    }
