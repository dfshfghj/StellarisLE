"""Feature pipeline: Observation/Candidates -> structured model inputs.

Torch-free so it can be unit-tested and used by data audit without PyTorch. Dynamic
entity IDs are used only as local pointers within a sample; semantic categorical
inputs (class/job/building/star/event/tech keys) are hashed into small key buckets and
supplemented with catalog attribute vectors.
"""
from __future__ import annotations

import math

from rl.candidates import CandidateIndex
from rl.catalog import (ENTITY_TO_KIND, _norm_kind, catalog_attr_vector)
from rl.config import stable_hash

GLOBAL_DIM = 32
RESOURCE_FEAT_DIM = 4
EMPIRE_FEAT_DIM = 12
PLANET_FEAT_DIM = 16
JOB_FEAT_DIM = 3
ZONE_FEAT_DIM = 2
BUILDING_FEAT_DIM = 1
FLEET_FEAT_DIM = 10
SYSTEM_FEAT_DIM = 10
RELATION_FEAT_DIM = 5
EVENT_FEAT_DIM = 3
EVENT_OPTION_DIM = 2
TECH_DYNAMIC_DIM = 8

SUPPORTED_PARAM_KINDS = ('skip', 'pointer', 'number_bins', 'entity_set')


def _f(x, default=0.0):
    try:
        if x is None or isinstance(x, bool):
            return default if x is None else float(x)
        return float(x)
    except Exception:
        return default


def _log(x, scale=10.0):
    try:
        x = max(0.0, float(x))
    except Exception:
        return 0.0
    return min(1.0, math.log1p(x) / float(scale))


def _clamp01(x):
    return max(0.0, min(1.0, _f(x)))


def _bool(x):
    return 1.0 if x else 0.0


def _pad(vec, dim):
    vec = list(vec)
    if len(vec) < dim:
        vec.extend([0.0] * (dim - len(vec)))
    return vec[:dim]


def _area_name(area):
    if isinstance(area, str):
        return area.lower()
    try:
        return ('physics', 'society', 'engineering')[int(area)]
    except Exception:
        return ''


def _provider_keys(p):
    return p.get('depends_on') or []


def _extract_token(value):
    """Return (key_string, numeric_value_or_None, is_dict)."""
    if isinstance(value, dict):
        key = None
        for k in ('key', 'id', 'planet_id', 'fleet_id', 'system_id', 'design_id',
                  'leader_id', 'species_id', 'order_id', 'item_id', 'window_id',
                  'country_id', 'zone_id', 'district_id', 'building_id',
                  'megastructure_id', 'name', 'name_key'):
            if k in value and not isinstance(value[k], (list, dict)):
                key = value[k]
                if k != 'key' and k != 'name' and k != 'name_key':
                    break
        if key is None and 'key' in value:
            key = value['key']
        num = None
        for nk in ('amount', 'value', 'level', 'progress', 'id'):
            if isinstance(value.get(nk), (int, float)) and not isinstance(value.get(nk), bool):
                num = float(value[nk])
                break
        return str(key if key is not None else value), num, True
    if isinstance(value, bool):
        return ('1' if value else '0'), (1.0 if value else 0.0), False
    if isinstance(value, (int, float)):
        return str(value), float(value), False
    return str(value), None, False


class ParamResolver:
    """Resolve action parameter candidates from Observation candidates + semantics."""

    def __init__(self, catalog, processor, obs, request=None, action_catalog=None):
        self.catalog = catalog
        self.processor = processor
        self.obs = obs or {}
        self.request = request or {}
        self.candidates = self.obs.get('candidates') or {}
        self.action_catalog = action_catalog or []
        self._idx = CandidateIndex({'action_catalog': self.action_catalog}, self.obs)
        self._attr_cache = {}

    def _provider_values(self, provider, deps):
        vals = self._idx.provider_values(provider, deps)
        if isinstance(vals, list):
            return vals
        return []

    def resolve(self, action_def, param_spec, chosen):
        """Return descriptor dict for a param given previously chosen params."""
        name = param_spec['name']
        if param_spec.get('auto') or param_spec.get('provider') == 'controller_injected':
            return {'name': name, 'kind': 'skip'}
        semantic = param_spec.get('semantic', 'value')
        ptype = param_spec.get('type', 'u32')
        provider = param_spec.get('provider') or ''
        deps = [chosen.get(d) for d in _provider_keys(param_spec)]
        # numeric range without an explicit provider list -> discretized bins
        if semantic == 'number' and provider in ('integer', '') and not self._provider_values(
                provider, deps):
            rng = param_spec.get('range')
            if isinstance(rng, (list, tuple)) and len(rng) == 2:
                lo, hi = int(rng[0]), int(rng[1])
                if hi < lo:
                    hi = lo
                return {'name': name, 'kind': 'number_bins', 'lo': lo, 'hi': hi,
                        'bins': self.processor.model_config.number_bins,
                        'spec': param_spec}
        if semantic == 'entity_set' or ptype in ('u32[]', 'str[]'):
            vals = self._provider_values(provider, deps)
            if not vals and semantic == 'enum' and param_spec.get('choices'):
                vals = list(param_spec['choices'])
            return {'name': name, 'kind': 'entity_set', 'values': vals,
                    'spec': param_spec}
        vals = []
        if provider and provider != 'generated_name':
            vals = self._provider_values(provider, deps)
        if not vals and semantic in ('enum', 'bool') and param_spec.get('choices'):
            vals = list(param_spec['choices'])
        if not vals and semantic == 'bool':
            vals = [0, 1]
        if not vals and param_spec.get('optional') and param_spec.get('default') not in (
                None, ''):
            vals = [param_spec['default']]
        if not vals:
            if semantic in ('structured',) or provider in ('generated_name',):
                return {'name': name, 'kind': 'unsupported', 'reason': 'no_candidates',
                        'spec': param_spec}
            # numeric provider that is not integer but has numeric range
            rng = param_spec.get('range')
            if semantic == 'number' and isinstance(rng, (list, tuple)) and len(rng) == 2:
                lo, hi = int(rng[0]), int(rng[1])
                if hi < lo:
                    hi = lo
                return {'name': name, 'kind': 'number_bins', 'lo': lo, 'hi': hi,
                        'bins': self.processor.model_config.number_bins,
                        'spec': param_spec}
            if param_spec.get('optional'):
                dflt = param_spec.get('default')
                if dflt not in (None, ''):
                    return {'name': name, 'kind': 'pointer', 'values': [dflt],
                            'spec': param_spec, 'sentinel': True}
            return {'name': name, 'kind': 'empty', 'values': [], 'spec': param_spec}
        if semantic in ('structured', 'text'):
            return {'name': name, 'kind': 'unsupported', 'reason': 'structured_text',
                    'values': vals, 'spec': param_spec}
        if param_spec.get('optional'):
            dflt = param_spec.get('default')
            if dflt not in (None, ''):
                dco = self.coerce(dflt, param_spec, name)
                existing = []
                for raw in vals:
                    c = self.coerce(raw, param_spec, name)
                    existing.append(c)
                if dco is not None and dco not in existing:
                    vals = list(vals) + [dflt]
        return {'name': name, 'kind': 'pointer', 'values': vals, 'spec': param_spec}

    def coerce(self, raw, param_spec, name=None):
        name = name or param_spec['name']
        spec = param_spec
        if spec.get('type') in ('u32[]', 'str[]') and not isinstance(raw, (list, tuple)):
            spec = dict(param_spec)
            spec['type'] = 'u32' if param_spec.get('type') == 'u32[]' else 'str'
        v, ok = self._idx._coerce(raw, spec, name)
        return v if ok else None

    def _catalog_kind(self, spec):
        ent = (spec.get('entity') or '').lower()
        if ent in ENTITY_TO_KIND:
            return ENTITY_TO_KIND[ent]
        prov = spec.get('provider') or ''
        table = {
            'available_technologies': 'technology', 'available_districts': 'district',
            'available_buildings': 'building', 'available_zone_types': 'zone',
            'tradable_resources': 'resource', 'ship_hull_sizes': 'ship_hull',
            'planet_jobs': 'job', 'available_traditions': 'tradition',
            'available_edicts': 'edict', 'available_civics': 'civic',
            'adopted_civics': 'civic', 'available_agendas': 'agenda',
            'leader_assignments': 'leader', 'available_army_types': 'army',
            'megastructure_upgrades': 'megastructure',
            'buildable_megastructures': 'megastructure',
            'owned_megastructures': 'megastructure', 'owned_starbases': 'starbase',
            'planet_armies': 'army', 'active_situations': 'situation',
        }
        return table.get(prov, _norm_kind(ent) if ent else 'generic')

    def candidate_tokens(self, descriptor):
        """Build uniform candidate token dicts for pointer/entity_set descriptors."""
        spec = descriptor.get('spec') or {}
        kind = self._catalog_kind(spec)
        dim = self.processor.model_config.candidate_feat_dim
        attr_dim = self.processor.model_config.catalog_attr_dim
        out = []
        for raw in descriptor.get('values') or []:
            key, num, is_dict = _extract_token(raw)
            coerced = self.coerce(raw, spec, descriptor.get('name'))
            ck = (kind, str(key))
            if ck not in self._attr_cache:
                self._attr_cache[ck] = catalog_attr_vector(self.catalog, kind, key,
                                                           dim=attr_dim)
            attrs = self._attr_cache[ck]
            feats = [1.0, 1.0 if num is not None else 0.0,
                     _log(num, 10.0) if num is not None else 0.0,
                     1.0 if isinstance(raw, str) else 0.0,
                     1.0 if is_dict else 0.0] + attrs
            feats = _pad(feats, dim)
            out.append({
                'key': key,
                'raw': raw,
                'value': coerced if coerced is not None else raw,
                'features': feats,
                'bucket': stable_hash(kind + ':' + str(key),
                                      self.processor.model_config.key_buckets),
                'numeric': num,
            })
        return out


class ActionSchema:
    """Action catalog vocabulary and parameter specs for decoder/pointer indices."""

    def __init__(self, action_catalog):
        actions = sorted(action_catalog or [], key=lambda a: (int(a.get('id', 0)),
                                                              str(a.get('name', ''))))
        self.actions = actions
        self.name_to_index = {}
        for i, a in enumerate(actions):
            self.name_to_index[str(a.get('name'))] = i
        self.end_index = len(actions)
        self.action_by_name = {str(a.get('name')): a for a in actions}
        self.action_by_id = {int(a.get('id', -1)): a for a in actions}

    def mask(self, include_maturity_min=1):
        return [bool(a.get('ai_queue_compatible', True)) and
                int(a.get('maturity', 1)) >= include_maturity_min for a in self.actions]

    def to_dict(self):
        return {'actions': self.actions, 'end_index': self.end_index}


class FeatureProcessor:
    def __init__(self, catalog, model_config):
        self.catalog = catalog
        self.model_config = model_config
        self.key_buckets = model_config.key_buckets
        self.attr_dim = model_config.catalog_attr_dim
        self._attr_cache = {}
        self._tech_graph = catalog.tech_graph() if catalog is not None else None
        self.dims = {
            'global': GLOBAL_DIM,
            'resource': RESOURCE_FEAT_DIM,
            'empire': EMPIRE_FEAT_DIM,
            'planet': PLANET_FEAT_DIM,
            'job': JOB_FEAT_DIM,
            'zone': ZONE_FEAT_DIM,
            'building': BUILDING_FEAT_DIM,
            'fleet': FLEET_FEAT_DIM,
            'system': SYSTEM_FEAT_DIM,
            'relation': RELATION_FEAT_DIM,
            'event': EVENT_FEAT_DIM,
            'event_option': EVENT_OPTION_DIM,
            'tech': self.attr_dim + TECH_DYNAMIC_DIM,
            'candidate': model_config.candidate_feat_dim,
            'key_bucket_count': self.key_buckets,
            'key_embed_dim': model_config.key_embed_dim,
            'number_bins': model_config.number_bins,
        }

    def bucket(self, prefix, key):
        return stable_hash(prefix + ':' + str(key), self.key_buckets)

    def _attr(self, kind, key):
        ck = (_norm_kind(kind), str(key))
        if ck not in self._attr_cache:
            self._attr_cache[ck] = catalog_attr_vector(
                self.catalog, kind, key, dim=self.attr_dim)
        return self._attr_cache[ck]

    def encode_request(self, request, country_id):
        countries = request.get('countries') if isinstance(request, dict) else None
        if not countries and isinstance(request, dict) and 'country_id' in request:
            countries = [request]
        obs = None
        for c in countries or []:
            if int(c.get('country_id', -1)) == int(country_id):
                obs = c
                break
        if obs is None and countries:
            obs = countries[0]
        if obs is None:
            obs = {}
        return self.encode_observation(obs, request if isinstance(request, dict) else {})

    def encode_observation(self, obs, request=None):
        request = request or {}
        cid = int(obs.get('country_id', 0) or 0)
        day = int(request.get('day', 0) or 0)
        out = {
            'country_id': cid,
            'request_id': request.get('request_id'),
            'day': day,
            'tick_counter': request.get('tick_counter', 0),
            'episode_id': request.get('episode_id', ''),
            'observation_kind': obs.get('observation_kind', 'legacy'),
            'observation_version': obs.get('observation_version', 1),
            'visibility_model': obs.get('visibility_model', 'legacy'),
        }
        # ---- resources as attribute tokens ----
        res = obs.get('resources') or (obs.get('empire') or {}).get('resources') or {}
        r_features, r_buckets, r_keys = [], [], []
        if isinstance(res, dict):
            for key in sorted(res.keys()):
                try:
                    val = float(res[key])
                except Exception:
                    continue
                r_keys.append(key)
                r_features.append([_log(val, 12.0), 1.0, 1.0 if abs(val) < 1e-9 else 0.0,
                                   1.0 if val < 0 else 0.0])
                r_buckets.append(self.bucket('resource', key))
        out['resource_features'] = r_features
        out['resource_buckets'] = r_buckets
        out['resource_keys'] = r_keys

        # ---- empire configuration / mechanics ----
        cfg = obs.get('empire_config') or obs.get('configuration') or {}
        def _get_list(*names):
            for n in names:
                if n in obs and isinstance(obs[n], (list, tuple)):
                    return list(obs[n])
                if n in cfg and isinstance(cfg[n], (list, tuple)):
                    return list(cfg[n])
            return []
        ethics = _get_list('ethics')
        civics = _get_list('civics', 'adopted_civics')
        traits = _get_list('species_traits', 'traits')
        mechanics = _get_list('mechanics', 'enabled_mechanics')
        origin = obs.get('origin') or cfg.get('origin')
        authority = obs.get('authority') or cfg.get('authority')
        identity = []
        if origin:
            identity.append('origin:' + str(origin))
        if authority:
            identity.append('authority:' + str(authority))
        identity.extend('ethic:' + str(x) for x in ethics)
        identity.extend('civic:' + str(x) for x in civics)
        identity.extend('trait:' + str(x) for x in traits)
        identity.extend('mechanic:' + str(x) for x in mechanics)
        mode = str(obs.get('controller_mode') or '')
        doms = set(obs.get('external_domains') or [])
        empire_features = [
            _bool(obs.get('is_player')), _bool(obs.get('human_flag')),
            _bool(mode == 'external'), _bool(mode == 'hybrid'),
            _bool('research' in doms), _bool('all' in doms or 'full' in doms),
            _bool(origin is not None), min(1.0, len(ethics) / 8.0),
            min(1.0, len(civics) / 6.0), _bool(authority is not None),
            min(1.0, len(traits) / 12.0), min(1.0, len(mechanics) / 12.0),
        ]
        out['empire_features'] = _pad(empire_features, EMPIRE_FEAT_DIM)
        out['empire_buckets'] = [self.bucket('empire_identity', x) for x in identity]

        # ---- own planets with hierarchical jobs/zones/buildings ----
        planets = obs.get('planets') or []
        p_feats, p_buckets = [], []
        j_feats, j_buckets, j_pidx = [], [], []
        z_feats, z_buckets, z_pidx = [], [], []
        b_feats, b_buckets, b_pidx = [], [], []
        planet_ids = []
        for pi, p in enumerate(planets):
            planet_ids.append(p.get('planet_id'))
            jobs = p.get('jobs') or []
            zones = p.get('zones') or []
            districts = p.get('districts_detail') or []
            queue = p.get('construction_queue') or []
            total_w = total_u = 0.0
            for j in jobs:
                if isinstance(j, dict):
                    w = _f(j.get('workforce'))
                    mw = _f(j.get('max_workforce'))
                    lim = _f(j.get('limit'))
                    total_w += w
                    if j.get('key'):
                        j_feats.append([min(1.0, w / 500.0), min(1.0, mw / 500.0),
                                        min(1.0, lim / 500.0)])
                        j_buckets.append(self.bucket('job', j.get('key')))
                        j_pidx.append(pi)
                elif isinstance(j, str):
                    j_feats.append([0.0, 0.0, 0.0])
                    j_buckets.append(self.bucket('job', j))
                    j_pidx.append(pi)
            n_buildings = 0
            for z in zones:
                if not isinstance(z, dict):
                    continue
                bs = z.get('buildings') or []
                n_buildings += len(bs)
                z_feats.append([min(1.0, len(bs) / 5.0), 1.0 if bs else 0.0])
                z_buckets.append(self.bucket('zone', z.get('key')))
                z_pidx.append(pi)
                for b in bs:
                    b_feats.append([1.0])
                    b_buckets.append(self.bucket('building', b))
                    b_pidx.append(pi)
            lv_sum = sum(_f(d.get('level')) for d in districts if isinstance(d, dict))
            p_feats.append([
                _clamp01(_f(p.get('size')) / 30.0), _clamp01(_f(p.get('pops')) / 100.0),
                _clamp01(_f(p.get('stability')) / 100.0),
                _clamp01(_f(p.get('crime')) / 100.0),
                _log(p.get('free_housing'), 8.0), _log(p.get('free_amenities'), 8.0),
                min(1.0, _f(p.get('districts')) / 20.0),
                min(1.0, len(jobs) / 20.0), min(1.0, len(zones) / 10.0),
                min(1.0, total_w / 500.0),
                min(1.0, _f(p.get('unemployed')) / 100.0),
                min(1.0, len(queue) / 5.0),
                min(1.0, len(districts) / 20.0),
                min(1.0, lv_sum / 100.0),
                _clamp01(_f(p.get('free_housing')) > 0),
                _bool(p.get('colony_id') is not None and
                      int(p.get('colony_id', -1)) != 0xFFFFFFFF),
            ])
            p_buckets.append(self.bucket('planet_class', p.get('class_key')))
        out.update({
            'planet_features': p_feats, 'planet_buckets': p_buckets,
            'planet_ids': planet_ids,
            'job_features': j_feats, 'job_buckets': j_buckets,
            'job_planet_index': j_pidx,
            'zone_features': z_feats, 'zone_buckets': z_buckets,
            'zone_planet_index': z_pidx,
            'building_features': b_feats, 'building_buckets': b_buckets,
            'building_planet_index': b_pidx,
        })

        # ---- systems / galaxy graph ----
        galaxy = obs.get('galaxy') or {}
        systems = galaxy.get('systems') or []
        known_systems = galaxy.get('known_systems') or []
        used_known_only = False
        if not systems:
            systems = known_systems
            used_known_only = True
        sys_ids, sys_feats, sys_buckets, sys_map = [], [], [], {}
        for si, s in enumerate(systems):
            sid = int(s.get('system_id', s.get('id', si)) or 0)
            sys_ids.append(sid)
            sys_map[sid] = si
        # fleet counts/post sections need fleet list; compute system aggregates first from obs
        all_fleets = list(obs.get('fleets') or []) + list(obs.get('foreign_fleets') or [])
        fleet_by_sys = {}
        for f in all_fleets:
            sid = f.get('system_id')
            if sid is None or int(sid) in (-1, 0xFFFFFFFF):
                continue
            fleet_by_sys.setdefault(int(sid), 0)
            fleet_by_sys[int(sid)] += 1
        wp_counts, wp_colony = {}, {}
        for wp in obs.get('world_planets') or []:
            sid = wp.get('system_id')
            if sid is None:
                continue
            sid = int(sid)
            wp_counts[sid] = wp_counts.get(sid, 0) + 1
            if wp.get('colony_id') not in (None, 0xFFFFFFFF) or \
                    wp.get('owner_id') not in (None, 0xFFFFFFFF):
                wp_colony[sid] = wp_colony.get(sid, 0) + 1
        own_planet_by_sys = {}
        for p in planets:
            sid = p.get('system_id')
            if sid is not None:
                own_planet_by_sys[int(sid)] = own_planet_by_sys.get(int(sid), 0) + 1
        sys_edges = []
        for si, s in enumerate(systems):
            sid = sys_ids[si]
            lanes = s.get('lanes') or []
            for to in lanes:
                try:
                    tj = sys_map.get(int(to))
                except Exception:
                    tj = None
                if tj is not None and tj != si:
                    sys_edges.append([si, tj])
            intel = _f(s.get('intel_level'))
            if used_known_only and not intel:
                intel = 1.0
            owner = s.get('owner_id')
            owner_known = owner is not None and int(owner) != 0xFFFFFFFF
            sys_feats.append([
                _bool(owner_known), _bool(s.get('is_own')),
                _bool(s.get('is_adjacent')),
                _clamp01(intel / 4.0), min(1.0, len(lanes) / 6.0),
                _log(fleet_by_sys.get(sid, 0), 5.0),
                _log(own_planet_by_sys.get(sid, 0), 5.0),
                _log(wp_counts.get(sid, 0), 5.0),
                _log(wp_colony.get(sid, 0), 5.0),
                1.0 if used_known_only else 0.0,
            ])
            sys_buckets.append(self.bucket('star_class', s.get('star_class')))
        out.update({
            'system_features': sys_feats, 'system_buckets': sys_buckets,
            'system_edges': sys_edges, 'system_ids': sys_ids,
            'system_known_only': used_known_only,
        })

        # ---- fleets (own + visible foreign) ----
        fl_feats, fl_buckets, fl_sysref = [], [], []
        for f in all_fleets:
            is_own = f.get('is_own')
            if is_own is None:
                is_own = True
            stance = f.get('stance')
            sid = f.get('system_id')
            try:
                sref = sys_map.get(int(sid), -1) if sid is not None else -1
            except Exception:
                sref = -1
            fl_feats.append([
                _log(f.get('military_power'), 12.0),
                _log(f.get('ship_count'), 6.0),
                _clamp01(_f(f.get('ship_class_id')) / 20.0),
                _bool(is_own), _bool(f.get('at_war')),
                _bool(f.get('communications')),
                1.0 if stance is not None else 0.0,
                _clamp01(_f(stance, 0.0) / 3.0),
                1.0 if sref >= 0 else 0.0,
                _bool(f.get('template_id') not in (None, 0xFFFFFFFF)),
            ])
            fl_buckets.append(self.bucket('ship_class', f.get('ship_class', '')))
            fl_sysref.append(sref)
        out.update({
            'fleet_features': fl_feats, 'fleet_buckets': fl_buckets,
            'fleet_system_index': fl_sysref,
            'fleet_ids': [f.get('fleet_id') for f in all_fleets],
        })

        # ---- diplomacy ----
        rel_feats = []
        for r in (obs.get('diplomacy') or {}).get('known_countries') or []:
            pacts = int(r.get('pacts') or 0)
            rel_feats.append([
                _bool(r.get('communications')), _bool(r.get('contact')),
                _bool(r.get('at_war')), float(pacts & 1), float((pacts >> 1) & 3) / 3.0,
            ])
        out['relation_features'] = rel_feats

        # ---- events ----
        ev_feats, ev_buckets, ev_opts, ev_opt_valid = [], [], [], []
        events = obs.get('events') or {}
        for w in events.get('open_windows') or []:
            opts = w.get('options') or []
            ev_feats.append([min(1.0, _f(w.get('option_count')) / 10.0),
                             min(1.0, len(opts) / 10.0), 1.0])
            ev_buckets.append(self.bucket('event', w.get('event_key', '')))
            row, valid_row = [], []
            for o in opts[:16]:
                row.append([_bool(o.get('potential')), _bool(o.get('allowed'))])
                valid_row.append(True)
            ev_opts.append(row)
            ev_opt_valid.append(valid_row)
        out.update({
            'event_features': ev_feats, 'event_buckets': ev_buckets,
            'event_option_features': ev_opts, 'event_option_valid': ev_opt_valid,
            'event_popup': bool(events.get('popup')),
        })

        # ---- technology graph + dynamic research state ----
        research = obs.get('research') or {}
        area_current, area_candidates = {}, {}
        current_keys, candidate_keys = set(), set()
        for an in ('physics', 'society', 'engineering'):
            ao = research.get(an) or {}
            if not ao:
                continue
            cur = ao.get('current') or {}
            if cur.get('key'):
                area_current[an] = str(cur['key'])
                current_keys.add(str(cur['key']))
            ckeys = []
            for c in ao.get('candidates') or []:
                if isinstance(c, dict) and c.get('key'):
                    ckeys.append(str(c['key']))
                    candidate_keys.add(str(c['key']))
            area_candidates[an] = ckeys
        avail = (obs.get('candidates') or {}).get('available_technologies') or {}
        if isinstance(avail, dict):
            for an, keys in avail.items():
                for k in keys or []:
                    candidate_keys.add(str(k))
                    area_candidates.setdefault(an, [])
                    if str(k) not in area_candidates[an]:
                        area_candidates[an].append(str(k))
        base_techs = self.catalog.keys('technology') if self.catalog is not None else []
        tech_keys = list(base_techs)
        seen = set(tech_keys)
        for k in sorted(current_keys | candidate_keys):
            if k not in seen:
                tech_keys.append(k)
                seen.add(k)
        tech_index = {k: i for i, k in enumerate(tech_keys)}
        tech_features, tech_buckets = [], []
        for k in tech_keys:
            attrs = self._attr('technology', k)
            area = ''
            for an in ('physics', 'society', 'engineering'):
                if k in area_current.get(an, '') or k in area_candidates.get(an, []):
                    area = an
                    break
            dyn = [
                1.0 if k in current_keys else 0.0,
                1.0 if k in candidate_keys else 0.0,
                0.0, 0.0,  # tier/cost slots filled below from catalog attrs
                1.0 if area == 'physics' else 0.0,
                1.0 if area == 'society' else 0.0,
                1.0 if area == 'engineering' else 0.0,
                1.0,  # present
            ]
            tech_features.append(_pad(list(attrs) + dyn,
                                      self.attr_dim + TECH_DYNAMIC_DIM))
            tech_buckets.append(self.bucket('technology', k))
        tech_edges = []
        if self._tech_graph is not None:
            for a, b in self._tech_graph.edges:
                ka = self._tech_graph.nodes[a]
                kb = self._tech_graph.nodes[b]
                if ka in tech_index and kb in tech_index:
                    tech_edges.append([tech_index[ka], tech_index[kb]])
        out.update({
            'tech_features': tech_features, 'tech_buckets': tech_buckets,
            'tech_edges': tech_edges, 'tech_keys': tech_keys,
            'tech_index': tech_index,
            'tech_current_mask': [1.0 if k in current_keys else 0.0 for k in tech_keys],
            'tech_candidate_mask': [1.0 if k in candidate_keys else 0.0 for k in tech_keys],
            'research_current': area_current,
            'research_candidates': area_candidates,
        })

        # ---- global numeric features ----
        year = day / 360.0
        doy = (day % 360) / 360.0
        total_pops = sum(_f(p.get('pops')) for p in planets)
        total_districts = sum(_f(p.get('districts')) for p in planets)
        total_jobs = len(j_feats)
        total_zones = len(z_feats)
        total_b = len(b_feats)
        active = [0.0, 0.0, 0.0]
        tiers = [0.0, 0.0, 0.0]
        costs = [0.0, 0.0, 0.0]
        for ai, an in enumerate(('physics', 'society', 'engineering')):
            ao = research.get(an) or {}
            cur = ao.get('current') or {}
            active[ai] = _bool(cur.get('is_researching'))
            tiers[ai] = _clamp01(_f(cur.get('tier')) / 10.0)
            costs[ai] = _log(cur.get('cost'), 12.0)
        n_opts = sum(len(x) for x in ev_opts)
        n_rc = sum(len(v) for v in area_candidates.values())
        global_features = [
            _clamp01(year / 100.0), math.sin(2 * math.pi * doy),
            math.cos(2 * math.pi * doy),
            _log(len(planets), 6.0), _log(len(obs.get('fleets') or []), 6.0),
            _log(len(obs.get('foreign_fleets') or []), 6.0),
            _log(len(systems), 8.0), _log(len(known_systems), 6.0),
            _log(len(obs.get('world_planets') or []), 8.0),
            _log(len(rel_feats), 5.0), _log(len(ev_feats), 4.0),
            _log(len(r_features), 5.0),
            _log(total_pops, 6.0), _log(total_districts, 5.0),
            _log(total_jobs, 5.0), _log(total_zones, 5.0), _log(total_b, 6.0),
            active[0], active[1], active[2],
            tiers[0], tiers[1], tiers[2],
            costs[0], costs[1], costs[2],
            _bool((obs.get('market') or {}).get('is_galactic_market')),
            _log(len((galaxy.get('own_systems') or [])), 5.0),
            _log(n_opts, 5.0), _bool(events.get('popup')),
            _log(n_rc, 5.0), _log(len(obs.get('leaders') or []), 4.0),
        ]
        out['global_features'] = _pad(global_features, GLOBAL_DIM)
        return out


def param_candidate_coverage(obs, request, action_catalog, catalog, processor,
                             action_name, params, resolver=None):
    """Return per-param candidate coverage for an action/params pair."""
    schema = ActionSchema(action_catalog)
    adef = schema.action_by_name.get(action_name)
    if not adef:
        return {'action_found': False, 'params': [], 'covered': False}
    resolver = resolver or ParamResolver(catalog, processor, obs, request, action_catalog)
    chosen = {}
    rows = []
    all_ok = True
    for spec in adef.get('params') or []:
        name = spec['name']
        desc = resolver.resolve(adef, spec, chosen)
        kind = desc['kind']
        target = (params or {}).get(name)
        if target is None and spec.get('optional'):
            dflt = spec.get('default')
            if dflt not in (None, ''):
                target = dflt
        ok = False
        detail = {}
        if kind == 'skip':
            ok = True
            if name == 'country_id':
                chosen[name] = obs.get('country_id')
            continue
        if kind == 'pointer':
            tokens = resolver.candidate_tokens(desc)
            coerced_t = resolver.coerce(target, spec, name) if target is not None else None
            vals = [t['value'] for t in tokens]
            ok = target is not None and coerced_t in vals
            detail = {'candidates': len(tokens), 'target': target}
            if ok:
                chosen[name] = coerced_t
        elif kind == 'number_bins':
            try:
                iv = int(target)
            except Exception:
                iv = None
            ok = iv is not None and desc['lo'] <= iv <= desc['hi']
            detail = {'range': [desc['lo'], desc['hi']], 'target': target}
            if ok:
                chosen[name] = iv
        elif kind == 'entity_set':
            vals = desc.get('values') or []
            targets = target if isinstance(target, list) else \
                ([x for x in str(target or '').split(',') if x] if isinstance(target, str) and target else [])
            # provider values can be ids or key strings; compare string forms
            vset = {str(resolver.coerce(v, spec, name)) for v in vals}
            ok = all(str(x) in vset for x in targets)
            detail = {'candidates': len(vals), 'targets': len(targets)}
            if ok:
                chosen[name] = target
        else:
            ok = False
            detail = {'reason': desc.get('reason', kind)}
            if target is not None and kind != 'empty':
                chosen[name] = target
        rows.append({'param': name, 'kind': kind, 'ok': bool(ok), **detail})
        if not ok:
            all_ok = False
    return {'action_found': True, 'params': rows, 'covered': all_ok}


def make_resolve_fn(resolver):
    """Adapter for model.ParamDecoder: resolves candidates + token features on demand."""
    def resolve_fn(action_def, spec, chosen):
        desc = resolver.resolve(action_def, spec, chosen)
        kind = desc.get('kind')
        tokens = resolver.candidate_tokens(desc) if kind in ('pointer', 'entity_set') else None
        return desc, tokens
    return resolve_fn
