"""Battlefield modifier extraction (R06).

Never substitutes ``star_class`` for real system effects.  The observation/API
must supply an explicit environment block; if it is absent every combat modifier
is marked unknown (None) rather than guessed.  Known fields are applied only as
documented multipliers/additions for shields, sublight speed, weapon range,
platform/station power, repair rate and jump penalty.
"""
from __future__ import annotations

MODIFIER_KEYS = (
    "shield_mult", "shield_add", "sublight_speed_mult", "weapon_range_mult",
    "platform_power_mult", "station_power_mult", "repair_per_day",
    "jump_penalty_days", "ftl_suppression",
)


def extract_environment(system: dict | None) -> dict:
    system = system or {}
    env = system.get("environment") or system.get("battlefield") or {}
    if not isinstance(env, dict):
        env = {}
    out = {"known": bool(env), "source": "explicit_environment" if env else "missing"}
    for k in MODIFIER_KEYS:
        v = env.get(k)
        out[k] = v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    out["star_class"] = system.get("star_class")
    out["star_class_used_for_modifiers"] = False
    return out


def effective_fleet_combat(fleet: dict, env: dict) -> dict:
    """Apply only known modifiers; preserve raw values and mark unknown ones."""
    raw = float(fleet.get("military_power") or 0.0)
    cls = str(fleet.get("ship_class") or "")
    mult = 1.0
    applied = []
    if env.get("weapon_range_mult") is not None:
        # range advantage does not directly scale power; keep separate, conservative
        pass
    if "station" in cls and env.get("station_power_mult") is not None:
        mult *= float(env["station_power_mult"])
        applied.append("station_power_mult")
    if "platform" in cls and env.get("platform_power_mult") is not None:
        mult *= float(env["platform_power_mult"])
        applied.append("platform_power_mult")
    shield_mult = env.get("shield_mult")
    return {
        "raw_power": round(raw, 2),
        "effective_power": round(raw * mult, 2) if applied else None,
        "power_multiplier": mult if applied else None,
        "unknown_modifiers": [k for k in MODIFIER_KEYS if env.get(k) is None],
        "applied": applied,
        "speed_mult": env.get("sublight_speed_mult"),
        "range_mult": env.get("weapon_range_mult"),
        "repair_per_day": env.get("repair_per_day"),
        "jump_penalty_days": env.get("jump_penalty_days"),
        "shield_effect": None if shield_mult is None else shield_mult,
    }


def compare_pair(obs_a: dict, obs_b: dict, system_id: int) -> dict:
    def find(obs):
        for s in ((obs.get("galaxy") or {}).get("systems") or []):
            if int(s.get("system_id", s.get("id", -1))) == int(system_id):
                return s
        return {}
    sa, sb = find(obs_a), find(obs_b)
    ea, eb = extract_environment(sa), extract_environment(sb)
    diff = {k: (ea.get(k), eb.get(k)) for k in MODIFIER_KEYS if ea.get(k) != eb.get(k)}
    return {"system_id": int(system_id), "a": ea, "b": eb,
            "same_star_class": sa.get("star_class") == sb.get("star_class"),
            "modifier_diff": diff}