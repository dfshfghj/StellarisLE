"""Generic Candidate Provider / action parameter decoder helpers.

Consumes the observation `candidates` + `action_catalog` published in Controller requests.
Providers are grouped by quality: exact (engine/observed entities/options), approximate
(static catalogs), or base (loose fallbacks). Native AI preferences are never treated as
hard constraints; final legality is still decided by the Action handler / engine IsValid.
"""
from __future__ import annotations

import random

EXACT_PROVIDERS = {
    'owned_planets', 'owned_colonies', 'owned_fleets', 'owned_fleets_ids',
    'owned_military_fleets', 'owned_science_fleets', 'owned_construction_fleets',
    'owned_colony_fleets', 'visible_fleets', 'known_systems', 'visible_systems',
    'visible_unowned_systems', 'available_technologies', 'tradable_resources',
    'monthly_trades', 'monthly_trades_ids', 'construction_queue', 'construction_queue_ids',
    'owned_species', 'planet_jobs', 'available_zones', 'active_event_windows',
    'event_window_options', 'owned_ship_designs', 'buildable_ship_designs',
    'research_areas', 'boolean', 'toggle_optional', 'controller_injected',
    'resettle_pops', 'researchable_anomalies', 'surveyable_systems', 'surveyable_planets',
    'available_special_projects',
}
APPROX_PROVIDERS = {
    'available_edicts', 'available_agendas', 'held_relics', 'available_traditions',
    'available_districts', 'available_buildings', 'available_zone_types', 'building_upgrades',
    'available_army_types', 'planetary_decisions', 'megastructure_upgrades',
    'buildable_megastructures', 'available_civics', 'adopted_civics', 'ship_hull_sizes',
    'species_rights_categories', 'species_right_values', 'fleet_stances', 'market_actions',
    'fleet_mia_types', 'leader_assignments', 'generated_name', 'integer', 'species_traits',
    'available_ascension_perks', 'ground_support_stances',
}


def provider_quality(provider: str) -> str:
    if provider in EXACT_PROVIDERS:
        return 'exact'
    if provider in APPROX_PROVIDERS:
        return 'approximate'
    return 'base'


class CandidateIndex:
    def __init__(self, request, country_obs=None):
        self.request = request
        self.country_id = None
        self.obs = country_obs
        if country_obs is None:
            countries = request.get('countries') or []
            if countries:
                country_obs = countries[0]
                self.obs = country_obs
        if country_obs is not None:
            self.country_id = int(country_obs.get('country_id', 0))
        self.candidates = (country_obs or {}).get('candidates') or {}
        self.catalog = request.get('action_catalog') or []
        self.by_name = {a['name']: a for a in self.catalog}
        self.by_id = {int(a['id']): a for a in self.catalog}

    def action_def(self, action_id=None, action_name=None):
        if action_name:
            return self.by_name.get(action_name)
        if action_id is not None:
            return self.by_id.get(int(action_id))
        return None

    def provider_values(self, provider, deps=None):
        if not provider:
            return []
        val = self.candidates.get(provider)
        if val is None:
            return []
        if isinstance(val, dict):
            deps = deps or []
            for k in reversed(list(deps)):
                if k is None:
                    continue
                if str(k) in val:
                    v = val[str(k)]
                    return v if isinstance(v, list) else [v]
                if provider == 'available_technologies' and isinstance(k, int) and 0 <= k <= 2:
                    an = ('physics', 'society', 'engineering')[k]
                    if an in val:
                        v = val[an]
                        return v if isinstance(v, list) else [v]
            # Some providers are maps keyed by category/planet; if exactly one key maybe use it.
            if len(val) == 1:
                v = next(iter(val.values()))
                return v if isinstance(v, list) else [v]
            return []
        return val if isinstance(val, list) else [val]

    def provider_info(self, provider):
        return {'name': provider, 'quality': provider_quality(provider),
                'count': len(self.provider_values(provider))}

    @staticmethod
    def _extract(value, ptype, semantic):
        if isinstance(value, dict):
            if ptype in ('u32', 'i64'):
                for k in ('id', 'planet_id', 'fleet_id', 'system_id', 'design_id', 'leader_id',
                          'species_id', 'order_id', 'item_id', 'window_id', 'country_id',
                          'zone_id', 'district_id', 'building_id', 'megastructure_id'):
                    if k in value and isinstance(value[k], (int, float)):
                        return int(value[k])
                if 'key' in value:
                    value = value['key']
                else:
                    return None
            elif ptype == 'str':
                for k in ('key', 'name', 'id'):
                    if k in value:
                        return str(value[k])
                return None
        return value

    def _coerce(self, value, spec, name):
        ptype = spec.get('type', 'u32')
        semantic = spec.get('semantic', 'value')
        value = self._extract(value, ptype, semantic)
        if value is None:
            return None, False
        if ptype == 'u32':
            if name in ('area',) and isinstance(value, str):
                m = {'physics': 0, 'society': 1, 'engineering': 2}
                if value in m:
                    return m[value], True
            if name == 'assignment_type' and isinstance(value, str):
                m = {'governor': 1, 'scientist': 2, 'admiral': 2, 'general': 3,
                     'official': 6, 'spy': 8, 'envoy': 8}
                if value.lower() in m:
                    return m[value.lower()], True
            try:
                iv = int(value)
            except Exception:
                return None, False
            if iv < 0:
                return None, False
            rng = spec.get('range')
            if rng and not (int(rng[0]) <= iv <= int(rng[1])):
                return None, False
            return iv, True
        if ptype == 'i64':
            try:
                iv = int(value)
            except Exception:
                return None, False
            rng = spec.get('range')
            if rng and not (int(rng[0]) <= iv <= int(rng[1])):
                return None, False
            return iv, True
        if ptype == 'str':
            return str(value), True
        if ptype == 'u32[]':
            if isinstance(value, (list, tuple)):
                try:
                    return [int(v['id'] if isinstance(v, dict) else v) for v in value], True
                except Exception:
                    return None, False
            return None, False
        if ptype == 'str[]':
            if isinstance(value, (list, tuple)):
                return [str(v['key'] if isinstance(v, dict) and 'key' in v else v)
                        for v in value], True
            return None, False
        return None, False

    def sample_action(self, defn, rng, force_params=None, allow_partial=False):
        """Sample one parameterization from action definition semantics; None if not sampleable."""
        if not defn or not defn.get('ai_queue_compatible', True):
            return None
        params_specs = defn.get('params') or []
        ordered = sorted(params_specs, key=lambda p: len(p.get('depends_on') or []))
        out = {}
        deps_values = {}
        for p in ordered:
            name = p['name']
            if force_params and name in force_params:
                v, ok = self._coerce(force_params[name], p, name)
                if not ok:
                    return None
                out[name] = v
                deps_values[name] = v
                continue
            if p.get('auto'):
                if name == 'country_id':
                    out[name] = int(self.country_id if self.country_id is not None else 0)
                elif p.get('provider') == 'generated_name':
                    out[name] = 'Auto_%d_%d' % (self.country_id or 0, rng.randint(1, 999999))
                deps_values[name] = out.get(name)
                continue
            provider = p.get('provider') or ''
            semantic = p.get('semantic', 'value')
            ptype = p.get('type', 'u32')
            if provider == 'controller_injected':
                continue
            rng_spec = p.get('range') if isinstance(p.get('range'), list) else None
            choices = p.get('choices') or []
            if semantic in ('number',) and provider == 'integer' and rng_spec:
                lo, hi = int(rng_spec[0]), int(rng_spec[1])
                lo = max(lo, 0 if ptype in ('u32', 'i64') else lo)
                if hi < lo:
                    hi = lo
                val = rng.randint(lo, min(hi, lo + 50))
                out[name] = int(val)
                deps_values[name] = out[name]
                continue
            deps = []
            for dep in p.get('depends_on') or []:
                deps.append(deps_values.get(dep))
            vals = self.provider_values(provider, deps)
            if not vals and semantic == 'enum' and choices:
                vals = list(choices)
            if not vals and semantic == 'bool' and choices:
                vals = list(choices)
            if not vals and p.get('optional') and p.get('default'):
                vals = [p['default']]
            if not vals:
                if semantic == 'structured':
                    if name == 'colony_ids':
                        cols = self.provider_values('owned_colonies')
                        if cols:
                            vals = [','.join(str(int(c)) for c in cols)]
                    elif name == 'traits':
                        vals = ['']
                if not vals:
                    return None
            choice = rng.choice(vals)
            value, ok = self._coerce(choice, p, name)
            if not ok:
                # try other candidates once if coerce failed
                if len(vals) > 1:
                    for c in rng.sample(vals, min(len(vals), 5)):
                        value, ok = self._coerce(c, p, name)
                        if ok:
                            break
                if not ok:
                    return None
            out[name] = value
            deps_values[name] = value
        return out

    def iter_sampleable_actions(self, rng, max_actions=5, include_names=None,
                                exclude_names=None, attempts_per_action=4,
                                planning=None):
        import inspect
        actions = []
        pool = [a for a in self.catalog if a.get('ai_queue_compatible') and
                int(a.get('maturity', 1)) >= 2]
        if include_names:
            inc = set(include_names)
            pool = [a for a in pool if a['name'] in inc]
        if exclude_names:
            exc = set(exclude_names)
            pool = [a for a in pool if a['name'] not in exc]
        rng.shuffle(pool)
        for defn in pool:
            if len(actions) >= max_actions:
                break
            for _ in range(attempts_per_action):
                params = self.sample_action(defn, rng)
                if params is None:
                    break
                if planning is not None and not planning.can_apply(defn['name'], params):
                    continue
                actions.append({'country_id': self.country_id, 'action': defn['name'],
                                'params': params})
                if planning is not None:
                    planning.apply(defn['name'], params)
                break
        return actions


def resolve_candidates(request, country_obs=None):
    idx = CandidateIndex(request, country_obs)
    return {k: {'quality': provider_quality(k),
                'count': len(idx.provider_values(k)),
                'values': idx.provider_values(k)} for k in idx.candidates}
