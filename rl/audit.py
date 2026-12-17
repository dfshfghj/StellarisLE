"""Training-data audit for controller/native AI trajectories.

Validates temporal alignment, episode/control boundaries, action outcomes, native command
mapping coverage, candidate coverage and domain/stage distributions. Works without
PyTorch and without a running game.
"""
from __future__ import annotations

import collections
import json
from collections import defaultdict

from rl.config import ModelConfig
from rl.catalog import StaticCatalog, load_catalog
from rl.features import ActionSchema, FeatureProcessor, ParamResolver, param_candidate_coverage

STAGE_SUCCESS = {'executed', 'queued_ai', 'posted_session', 'partial'}
STAGE_REJECT = {'rejected', 'session_rejected', 'validated_rejected'}

DOMAIN_PREFIX = [
    ('research', ('select_research', 'cancel_research')),
    ('events', ('resolve_event', 'open_notification', 'open_alert')),
    ('economy', ('build_district', 'build_building', 'build_ship', 'clear_blocker',
                 'demolish_district', 'set_district_zone', 'upgrade_building',
                 'set_job_priority', 'set_job_workforce_limit', 'set_monthly_trade',
                 'market_trade', 'enact_planetary_decision', 'cancel_construction',
                 'build_megastructure', 'upgrade_megastructure', 'build_outpost')),
    ('military', ('move_fleet', 'orbit_planet', 'follow_fleet', 'set_fleet_stance',
                  'fleet_mia', 'cancel_fleet_orders', 'upgrade_fleet', 'reinforce_fleet',
                  'disband_planet_army', 'embark_all_armies', 'land_armies',
                  'recruit_planet_army', 'set_fleet_template_quota', 'claim_system',
                  'create_ship_design', 'update_ship_design', 'delete_ship_design')),
    ('galaxy', ('survey', 'colonize', 'start_terraforming', 'cancel_terraforming',
                'collect_data', 'excavate_site', 'use_bypass', 'explore_bypass',
                'research_anomalies')),
    ('government', ('toggle_edict', 'set_council_agenda', 'launch_council_agenda',
                    'adopt_tradition', 'change_civics', 'activate_relic',
                    'set_planet_army_settings')),
    ('people', ('hire_leader', 'dismiss_leader', 'assign_leader', 'select_leader_trait',
                'set_species_rights', 'create_species_template',
                'modify_species_template', 'delete_species_template',
                'apply_species_template', 'ascend_colony',
                'set_situation_approach')),
]


def action_domain(name):
    for dom, names in DOMAIN_PREFIX:
        if name in names:
            return dom
    return 'other'


def load_events(path):
    if isinstance(path, list):
        return path
    if str(path).endswith('.json'):
        data = json.load(open(path, 'r', encoding='utf-8'))
        if isinstance(data, dict):
            data = data.get('events', [])
        return list(data)
    out = []
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                # a live collector may be appending the final line right now
                continue
    return out


def index_opportunities(events):
    opps = {}
    for e in events:
        if e.get('type') == 'opportunity':
            opps[e.get('request_id')] = e
    return opps


def _load_action_catalog(action_catalog):
    if isinstance(action_catalog, str):
        data = json.load(open(action_catalog, 'r', encoding='utf-8'))
        return data.get('actions', data) if isinstance(data, dict) else data
    if isinstance(action_catalog, dict):
        return action_catalog.get('actions', action_catalog)
    return list(action_catalog or [])


def _obs_countries_for_request(opp):
    obs = (opp or {}).get('observation') or []
    if isinstance(obs, dict):
        return obs.get('countries') or []
    return obs


def audit_trajectory(events, action_catalog, catalog=None, model_config=None,
                     max_candidate_samples=50):
    action_catalog = _load_action_catalog(action_catalog)
    schema = ActionSchema(action_catalog)
    catalog = catalog or StaticCatalog()
    mcfg = model_config or ModelConfig()
    processor = FeatureProcessor(catalog, mcfg)
    opps = index_opportunities(events)
    actions_by_req = defaultdict(list)
    policy_responses = defaultdict(list)
    native = []
    for e in events:
        t = e.get('type')
        if t == 'controller_action':
            actions_by_req[e.get('request_id')].append(e)
        elif t == 'policy_response':
            policy_responses[e.get('request_id')].append(e)
        elif t == 'native_command':
            native.append(e)

    # ---- actions / stages / reasons / domains ----
    act_attempts = collections.Counter()
    act_stages = defaultdict(collections.Counter)
    reason_counts = collections.Counter()
    domain_attempts = collections.Counter()
    domain_success = collections.Counter()
    stage_counts = collections.Counter()
    country_actions = collections.Counter()
    country_success = collections.Counter()
    param_cov = defaultdict(lambda: {'total': 0, 'covered': 0, 'params': defaultdict(
        lambda: {'total': 0, 'covered': 0, 'kinds': collections.Counter()})})
    action_field_counts = collections.Counter()
    covered_actions = 0
    total_actions = 0
    action_records = []

    # ---- temporal/alignment checks ----
    missing_opp = 0
    day_mismatch = 0
    tick_mismatch = 0
    action_seq_by_country_req = defaultdict(list)
    country_obs_by_req = {}
    obs_versions = collections.Counter()
    visibility_models = collections.Counter()
    country_mode_counts = collections.Counter()
    external_countries_by_req = {}
    external_by_daytick = {}
    for rid, opp in opps.items():
        for co in _obs_countries_for_request(opp):
            cid = int(co.get('country_id', -1))
            country_obs_by_req[(rid, cid)] = co
            obs_versions[str(co.get('observation_version', 1))] += 1
            visibility_models[str(co.get('visibility_model', 'legacy'))] += 1
            mode = str(co.get('controller_mode') or '')
            country_mode_counts[mode] += 1
            if mode == 'external' or (mode == 'hybrid' and
                                      'all' in (co.get('external_domains') or [])):
                external_countries_by_req.setdefault(rid, set()).add(cid)
                external_by_daytick.setdefault(
                    (int(opp.get('day', 0)), int(opp.get('tick_counter', 0))),
                    set()).add(cid)

    for e in events:
        if e.get('type') != 'controller_action':
            continue
        rid = e.get('request_id')
        op = opps.get(rid)
        if op is None:
            missing_opp += 1
        else:
            if 'day' in e and 'day' in op and int(e['day']) != int(op['day']):
                day_mismatch += 1
            if 'tick_counter' in e and 'tick_counter' in op and \
                    int(e['tick_counter']) != int(op['tick_counter']):
                tick_mismatch += 1
        name = str(e.get('action') or '')
        cid = int(e.get('country_id', -1))
        stage = str(e.get('stage') or '')
        success = stage in STAGE_SUCCESS
        total_actions += 1
        act_attempts[name] += 1
        act_stages[name][stage] += 1
        stage_counts[stage] += 1
        country_actions[cid] += 1
        if success:
            country_success[cid] += 1
        dom = action_domain(name)
        domain_attempts[dom] += 1
        if success:
            domain_success[dom] += 1
        if e.get('reason'):
            reason_counts[str(e.get('reason'))] += 1
        params = e.get('params') or {}
        action_field_counts['params_present'] += 1 if isinstance(params, dict) and params else 0
        action_field_counts['result_status_present'] += 1 if e.get('result_status') else 0
        action_field_counts['receipt_id_present'] += 1 if e.get('receipt_id') is not None else 0
        action_seq_by_country_req[(rid, cid)].append(e)
        action_records.append(e)

        # candidate coverage from the request observation
        co = country_obs_by_req.get((rid, cid))
        if co is not None and rid is not None:
            req = {'request_id': rid, 'day': (op or {}).get('day'),
                   'action_catalog': action_catalog}
            cov = param_candidate_coverage(co, req, action_catalog, catalog, processor,
                                           name, params)
            action_field_counts['action_in_catalog'] += 1 if cov.get('action_found') else 0
            entry = param_cov[name]
            entry['total'] += 1
            if cov.get('covered'):
                entry['covered'] += 1
                covered_actions += 1
            for prow in cov.get('params') or []:
                pr = entry['params'][prow['param']]
                pr['total'] += 1
                pr['kinds'][prow['kind']] += 1
                if prow.get('ok'):
                    pr['covered'] += 1
        else:
            action_field_counts['missing_observation_for_candidate_coverage'] += 1

    # ---- native command mapping coverage / residual strategic commands ----
    native_total = len(native)
    native_role = collections.Counter()
    native_cmd = collections.Counter()
    native_mapped = collections.Counter()
    native_unmapped = collections.Counter()
    native_suppressed = 0
    native_no_args = 0
    native_mapped_commands = 0
    native_under_external = collections.Counter()
    native_with_params = 0
    native_with_fields = 0
    native_with_context = 0
    native_ctx_countries = collections.Counter()
    native_cov_by_action = defaultdict(lambda: {'total': 0, 'covered': 0,
                                                  'params': defaultdict(lambda: {'total': 0,
                                                                               'covered': 0})})
    native_cov_skips = collections.Counter()
    contexts = {}
    for e in events:
        if e.get('type') == 'native_context':
            key = (e.get('episode_id'), e.get('day'), e.get('tick_counter'),
                   int(e.get('country_id', -1)))
            contexts[key] = e.get('observation')
            native_ctx_countries[int(e.get('country_id', -1))] += 1
    for e in native:
        role = str(e.get('role') or 'unknown')
        native_role[role] += 1
        cmd = str(e.get('command') or ('vtable_' + str(e.get('vtable_rva')) if e.get('vtable_rva') else '<empty>'))
        native_cmd[cmd] += 1
        mapped = str(e.get('mapped_action') or '')
        if mapped:
            native_mapped_commands += 1
            for part in mapped.split('/'):
                native_mapped[part] += 1
        else:
            native_unmapped[cmd] += 1
        if e.get('suppressed'):
            native_suppressed += 1
        params = e.get('params')
        if isinstance(params, dict) and params:
            native_with_params += 1
        fields = e.get('fields')
        if isinstance(fields, dict) and fields:
            native_with_fields += 1
        if 'params' not in e:
            native_no_args += 1
        cid = int(e.get('country_id', -1))
        ctx_key = (e.get('episode_id'), e.get('day'), e.get('tick_counter'), cid)
        co = contexts.get(ctx_key)
        if co is not None:
            native_with_context += 1
            if mapped:
                aname = mapped if mapped in schema.name_to_index else None
                if aname is None:
                    native_cov_skips['ambiguous_or_unmapped_action:' + mapped] += 1
                elif not params:
                    native_cov_skips['no_params:' + aname] += 1
                else:
                    request = {'request_id': e.get('request_id'), 'day': e.get('day'),
                               'tick_counter': e.get('tick_counter'),
                               'episode_id': e.get('episode_id'),
                               'action_catalog': action_catalog}
                    cov = param_candidate_coverage(co, request, action_catalog, catalog,
                                                   processor, aname, params)
                    row = native_cov_by_action[aname]
                    row['total'] += 1
                    if cov.get('covered'):
                        row['covered'] += 1
                    for prow in cov.get('params') or []:
                        pr = row['params'][prow['param']]
                        pr['total'] += 1
                        if prow.get('ok'):
                            pr['covered'] += 1
        else:
            if params:
                native_cov_skips['params_without_context'] += 1
        rid_ex = external_countries_by_req.get(e.get('request_id'))
        cid = int(e.get('country_id', -1))
        # native commands are stamped with day/tick; external status is matched by nearest
        # opportunity request if request_id is present (current format) else day lookup.
        if e.get('request_id') is not None:
            ext_cids = rid_ex or set()
        else:
            ext_cids = external_by_daytick.get(
                (int(e.get('day', 0) or 0), int(e.get('tick_counter', 0) or 0)), set())
        if cid in ext_cids and not e.get('suppressed'):
            native_under_external[cmd] += 1
            native_under_external['role/' + role] += 1
    native_mapping_coverage = (native_mapped_commands / native_total) if native_total else 0.0
    unmapped_native_total = sum(native_unmapped.values())

    # ---- per-episode / temporal boundaries ----
    episodes = collections.OrderedDict()
    for e in events:
        ep = str(e.get('episode_id') or '')
        row = episodes.setdefault(ep, {
            'events': 0, 'opportunities': 0, 'controller_actions': 0,
            'native_commands': 0, 'min_day': None, 'max_day': None,
            'countries': set(), 'request_ids': set(),
        })
        row['events'] += 1
        if e.get('type') == 'opportunity':
            row['opportunities'] += 1
            row['request_ids'].add(e.get('request_id'))
        elif e.get('type') == 'controller_action':
            row['controller_actions'] += 1
            row['countries'].add(e.get('country_id'))
        elif e.get('type') == 'native_command':
            row['native_commands'] += 1
        day = e.get('day')
        if day is not None:
            day = int(day)
            row['min_day'] = day if row['min_day'] is None else min(row['min_day'], day)
            row['max_day'] = day if row['max_day'] is None else max(row['max_day'], day)
    episodes_out = []
    for ep, row in episodes.items():
        episodes_out.append({
            'episode_id': ep,
            'events': row['events'], 'opportunities': row['opportunities'],
            'controller_actions': row['controller_actions'],
            'native_commands': row['native_commands'],
            'days': [row['min_day'], row['max_day']],
            'countries': sorted(c for c in row['countries'] if c is not None),
            'request_ids': sorted(r for r in row['request_ids'] if r is not None),
        })

    # ---- stage/time buckets and country distributions ----
    day_buckets = collections.defaultdict(lambda: collections.Counter())
    for e in action_records:
        day = int(e.get('day') or 0)
        bucket = 'day_%d' % ((day // 30) * 30)
        day_buckets[bucket][str(e.get('stage') or '')] += 1
    def _ratio(a, b):
        return round(a / b, 6) if b else 0.0
    action_rows = {}
    for name, n in act_attempts.most_common():
        st = act_stages[name]
        succ = sum(v for k, v in st.items() if k in STAGE_SUCCESS)
        rej = sum(v for k, v in st.items() if k in STAGE_REJECT)
        pentry = param_cov.get(name, {'total': 0, 'covered': 0, 'params': {}})
        action_rows[name] = {
            'attempts': n, 'success': succ, 'rejected': rej,
            'rejection_rate': round(rej / n, 6) if n else 0.0,
            'stages': dict(st),
            'domain': action_domain(name),
            'candidate_covered': pentry['covered'],
            'candidate_coverage_rate': _ratio(pentry['covered'], pentry['total']),
            'param_coverage': {
                pname: {
                    'total': pv['total'], 'covered': pv['covered'],
                    'coverage_rate': _ratio(pv['covered'], pv['total']),
                    'kinds': dict(pv['kinds']),
                } for pname, pv in pentry['params'].items()},
        }
    return {
        'schema_version': 1,
        'summary': {
            'events': len(events),
            'opportunities': len(opps),
            'controller_actions': total_actions,
            'policy_responses': sum(len(v) for v in policy_responses.values()),
            'native_commands': native_total,
            'episodes': len(episodes_out),
            'actions_covered': covered_actions,
            'action_candidate_coverage_rate': _ratio(covered_actions, total_actions),
            'native_mapping_coverage_rate': round(native_mapping_coverage, 6),
            'native_unmapped_commands': unmapped_native_total,
            'native_suppressed': native_suppressed,
            'native_contexts': len(contexts),
            'native_context_countries': dict(native_ctx_countries),
            'native_commands_with_context': native_with_context,
            'native_context_coverage_rate': _ratio(native_with_context, native_total),
            'native_commands_with_params': native_with_params,
            'native_commands_with_fields': native_with_fields,
            'native_parameter_observations': native_with_params,
            'native_parameter_coverage_rate': _ratio(native_with_params, native_total),
            'native_commands_without_params': max(0, native_total - native_with_params),
        },
        'timing_integrity': {
            'actions_without_opportunity': missing_opp,
            'day_mismatch': day_mismatch,
            'tick_mismatch': tick_mismatch,
            'action_field_counts': dict(action_field_counts),
        },
        'observation_versions': dict(obs_versions),
        'visibility_models': dict(visibility_models),
        'controller_modes': dict(country_mode_counts),
        'stages': dict(stage_counts),
        'success_rate': _ratio(sum(v for k, v in stage_counts.items() if k in STAGE_SUCCESS),
                               total_actions),
        'rejection_reasons': dict(reason_counts.most_common()),
        'domains': {
            dom: {'attempts': domain_attempts[dom], 'success': domain_success[dom],
                  'success_rate': _ratio(domain_success[dom], domain_attempts[dom])}
            for dom in sorted(domain_attempts)},
        'actions': action_rows,
        'countries': {
            str(cid): {'attempts': country_actions[cid], 'success': country_success[cid],
                       'success_rate': _ratio(country_success[cid], country_actions[cid])}
            for cid in sorted(country_actions)},
        'day_buckets': {k: dict(v) for k, v in sorted(day_buckets.items())},
        'episodes': episodes_out,
        'native': {
            'roles': dict(native_role), 'commands': dict(native_cmd.most_common()),
            'mapped_actions': dict(native_mapped.most_common()),
            'unmapped_commands': dict(native_unmapped.most_common()),
            'residual_under_full_external': dict(native_under_external.most_common()),
            'context_countries': dict(native_ctx_countries),
            'action_candidate_coverage': {
                a: {'total': r['total'], 'covered': r['covered'],
                    'coverage_rate': _ratio(r['covered'], r['total']),
                    'params': {k: {'total': v['total'], 'covered': v['covered'],
                                   'coverage_rate': _ratio(v['covered'], v['total'])}
                               for k, v in r['params'].items()}}
                for a, r in native_cov_by_action.items()},
            'coverage_skips': dict(native_cov_skips.most_common()),
        },
        'batching_notes': {
            'action_catalog_actions': len(action_catalog),
            'action_catalog_compatible': sum(schema.mask()),
            'candidate_coverage_requires_observation': True,
        },
    }
