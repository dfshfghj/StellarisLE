"""Dataset construction: trajectories -> BC decision samples.

A decision sample is one country's Observation at one Controller opportunity plus the
ordered action sequence submitted for that country in the same request. Only catalogued,
AI-queue-compatible, successfully executed actions whose parameters are fully covered by
Observation candidates become supervised targets; rejected/unmappable/unsupported actions
are counted separately instead of receiving fabricated labels.
"""
from __future__ import annotations

import collections
import json
from collections import defaultdict

from rl.audit import action_domain, load_events, STAGE_SUCCESS
from rl.config import ModelConfig, TrainConfig
from rl.features import (ActionSchema, FeatureProcessor, ParamResolver,
                         param_candidate_coverage)


class TrajectoryBCDataset:
    def __init__(self, events, action_catalog, catalog, processor, train_config=None):
        self.events = list(events)
        self.action_catalog = action_catalog
        self.schema = ActionSchema(action_catalog)
        self.catalog = catalog
        self.processor = processor
        self.train_config = train_config or TrainConfig()
        self.stats = collections.Counter()
        self.action_counts = collections.Counter()
        self.skip_reasons = collections.Counter()
        self.samples = self._build()

    @classmethod
    def from_file(cls, path, action_catalog, catalog, processor, train_config=None):
        return cls(load_events(path), action_catalog, catalog, processor, train_config)

    def _build(self):
        events = self.events
        opps = {}
        for e in events:
            if e.get('type') == 'opportunity':
                opps[e.get('request_id')] = e
        actions_by = defaultdict(list)
        responses_by = defaultdict(list)
        for e in events:
            if e.get('type') == 'controller_action':
                rid = e.get('request_id')
                cid = int(e.get('country_id', -1))
                actions_by[(rid, cid)].append(e)
            elif e.get('type') == 'policy_response':
                responses_by[e.get('request_id')].append(e)
        for key in actions_by:
            actions_by[key].sort(key=lambda x: int(x.get('seq', 0)))

        samples = []
        self.native_skip = collections.Counter()
        self.native_action_counts = collections.Counter()
        for rid, opp in opps.items():
            obs_list = opp.get('observation') or []
            if isinstance(obs_list, dict):
                obs_list = obs_list.get('countries') or []
            for co in obs_list:
                cid = int(co.get('country_id', -1))
                raw_actions = actions_by.get((rid, cid)) or []
                if not raw_actions:
                    continue
                self.stats['opportunity_countries'] += 1
                request = {
                    'request_id': rid,
                    'day': opp.get('day'),
                    'tick_counter': opp.get('tick_counter'),
                    'raw_date': opp.get('raw_date'),
                    'episode_id': opp.get('episode_id'),
                    'gate': opp.get('gate'),
                    'action_catalog': self.action_catalog,
                    'countries': [co],
                }
                supervisor = []
                resolver = ParamResolver(self.catalog, self.processor, co, request,
                                         self.action_catalog)
                for ra in raw_actions:
                    name = str(ra.get('action') or '')
                    stage = str(ra.get('stage') or '')
                    if name not in self.schema.name_to_index:
                        self.skip_reasons['action_not_in_catalog'] += 1
                        continue
                    adef = self.schema.action_by_name[name]
                    if not adef.get('ai_queue_compatible', True):
                        self.skip_reasons['action_ai_incompatible'] += 1
                        continue
                    if stage not in set(self.train_config.supervised_stages):
                        self.skip_reasons['stage_%s' % (stage or 'missing')] += 1
                        continue
                    params = dict(ra.get('params') or {})
                    for spec in adef.get('params') or []:
                        pn = spec['name']
                        if spec.get('optional') and params.get(pn) is None:
                            dflt = spec.get('default')
                            if dflt not in (None, ''):
                                params[pn] = dflt
                    cov = param_candidate_coverage(co, request, self.action_catalog,
                                                   self.catalog, self.processor, name,
                                                   params, resolver=resolver)
                    if not cov.get('covered'):
                        bad = [p['param'] + ':' + p['kind'] for p in cov.get('params', [])
                               if not p.get('ok')]
                        self.skip_reasons['candidate_uncovered:' + name + ':' + ','.join(bad)] += 1
                        continue
                    # normalize/coerce params to canonical values using resolver
                    chosen = {}
                    for spec in adef.get('params') or []:
                        pname = spec['name']
                        if spec.get('auto') or spec.get('provider') == 'controller_injected':
                            chosen[pname] = cid if pname == 'country_id' else params.get(pname)
                            continue
                        val = params.get(pname)
                        coerced = resolver.coerce(val, spec, pname)
                        chosen[pname] = coerced if coerced is not None else val
                    reward = (self.train_config.reward_executed if stage in STAGE_SUCCESS
                              else self.train_config.reward_other)
                    supervisor.append({
                        'action': name, 'action_id': int(adef['id']),
                        'params': chosen, 'raw_params': params, 'stage': stage,
                        'reward': float(reward), 'domain': action_domain(name),
                        'receipt_id': ra.get('receipt_id'),
                    })
                    self.action_counts[name] += 1
                    self.stats['supervised_actions'] += 1
                if not supervisor:
                    self.stats['samples_without_supervised_actions'] += 1
                    continue
                feat = self.processor.encode_request(request, cid)
                samples.append({
                    'key': '%s:%s:%s' % (opp.get('episode_id'), rid, cid),
                    'episode_id': opp.get('episode_id'),
                    'request_id': rid,
                    'country_id': cid,
                    'day': opp.get('day'),
                    'tick_counter': opp.get('tick_counter'),
                    'gate': opp.get('gate'),
                    'features': feat,
                    'observation': co,
                    'request': request,
                    'actions': supervisor,
                    'reward': sum(a['reward'] for a in supervisor),
                })
                self.stats['samples'] += 1
        # ---- native AI contexts: join native_context obs with native_command fields ----
        ctx_events = {}
        for e in events:
            if e.get('type') == 'native_context':
                key = (e.get('episode_id'), e.get('day'), e.get('tick_counter'),
                       int(e.get('country_id', -1)))
                ctx_events[key] = e
        cmds_by_ctx = defaultdict(list)
        for e in events:
            if e.get('type') != 'native_command' or e.get('suppressed'):
                continue
            key = (e.get('episode_id'), e.get('day'), e.get('tick_counter'),
                   int(e.get('country_id', -1)))
            cmds_by_ctx[key].append(e)
        if getattr(self.train_config, 'include_native', True):
            for ci, (key, ce) in enumerate(ctx_events.items()):
                raw_cmds = cmds_by_ctx.get(key) or []
                if not raw_cmds:
                    continue
                co = ce.get('observation')
                if not isinstance(co, dict) or not co:
                    continue
                cid = int(ce.get('country_id', co.get('country_id', -1)))
                req = {
                    'request_id': 900000000 + ci,
                    'day': ce.get('day'), 'tick_counter': ce.get('tick_counter'),
                    'raw_date': ce.get('raw_date'), 'episode_id': ce.get('episode_id'),
                    'gate': {'mode': 'native', 'open': True, 'trigger': 'native_update'},
                    'action_catalog': self.action_catalog,
                    'countries': [co],
                }
                resolver = ParamResolver(self.catalog, self.processor, co, req,
                                         self.action_catalog)
                supervisor = []
                for ra in raw_cmds:
                    self.stats['native_commands'] += 1
                    mapped = str(ra.get('mapped_action') or '')
                    if not mapped:
                        self.native_skip['unmapped_command:' + str(
                            ra.get('command') or ra.get('vtable_rva'))] += 1
                        continue
                    if '/' in mapped:
                        self.native_skip['ambiguous_action:' + mapped] += 1
                        continue
                    name = mapped
                    if name not in self.schema.name_to_index:
                        self.native_skip['action_not_in_catalog:' + name] += 1
                        continue
                    adef = self.schema.action_by_name[name]
                    if not adef.get('ai_queue_compatible', True):
                        self.native_skip['action_ai_incompatible:' + name] += 1
                        continue
                    params = dict(ra.get('params') or {})
                    if not isinstance(params, dict) or not params:
                        self.native_skip['no_params:' + name] += 1
                        continue
                    for spec in adef.get('params') or []:
                        pn = spec['name']
                        if spec.get('auto') or spec.get('provider') == 'controller_injected':
                            continue
                        if spec.get('optional') and params.get(pn) is None:
                            dflt = spec.get('default')
                            if dflt not in (None, ''):
                                params[pn] = dflt
                    cov = param_candidate_coverage(co, req, self.action_catalog,
                                                   self.catalog, self.processor, name,
                                                   params, resolver=resolver)
                    if not cov.get('covered'):
                        bad = [p['param'] + ':' + p['kind'] for p in cov.get('params', [])
                               if not p.get('ok')]
                        self.native_skip['candidate_uncovered:' + name + ':' +
                                         ','.join(bad)] += 1
                        continue
                    chosen = {}
                    for spec in adef.get('params') or []:
                        pname = spec['name']
                        if spec.get('auto') or spec.get('provider') == 'controller_injected':
                            chosen[pname] = cid if pname == 'country_id' else params.get(pname)
                            continue
                        val = params.get(pname)
                        coerced = resolver.coerce(val, spec, pname)
                        chosen[pname] = coerced if coerced is not None else val
                    supervisor.append({
                        'action': name, 'action_id': int(adef['id']),
                        'params': chosen, 'raw_params': params,
                        'stage': 'native_executed', 'reward': 1.8,
                        'domain': action_domain(name), 'command': ra.get('command'),
                    })
                    self.action_counts[name] += 1
                    self.native_action_counts[name] += 1
                    self.stats['supervised_actions'] += 1
                    self.stats['native_supervised_actions'] += 1
                if not supervisor:
                    self.stats['native_contexts_without_supervised_actions'] += 1
                    continue
                feat = self.processor.encode_request(req, cid)
                samples.append({
                    'key': 'native:%s:%s:%s:%s' % (ce.get('episode_id'), ce.get('day'),
                                                   ce.get('tick_counter'), cid),
                    'episode_id': ce.get('episode_id'),
                    'request_id': req['request_id'],
                    'country_id': cid,
                    'day': ce.get('day'),
                    'tick_counter': ce.get('tick_counter'),
                    'gate': req['gate'],
                    'features': feat,
                    'observation': co,
                    'request': req,
                    'actions': supervisor,
                    'reward': sum(a['reward'] for a in supervisor),
                    'source': 'native',
                })
                self.stats['native_samples'] += 1
                self.stats['samples'] += 1
        return samples

    def summary(self):
        return {
            'samples': len(self.samples),
            'native_samples': self.stats.get('native_samples', 0),
            'supervised_actions': self.stats.get('supervised_actions', 0),
            'native_supervised_actions': self.stats.get('native_supervised_actions', 0),
            'action_counts': dict(self.action_counts.most_common()),
            'skip_reasons': dict(self.skip_reasons.most_common()),
            'native_skip_reasons': dict(getattr(self, 'native_skip', {}).most_common()),
            'counts': dict(self.stats),
        }


def split_samples(samples, val_fraction=0.35):
    """Split by complete episode; fallback to contiguous request blocks for one episode."""
    if not samples:
        return [], [], {'unit': 'none', 'reason': 'no_samples'}
    episodes = sorted({str(s.get('episode_id')) for s in samples})
    if len(episodes) > 1:
        n_val = max(1, int(round(len(episodes) * float(val_fraction))))
        val_eps = set(episodes[-n_val:])
        train = [s for s in samples if str(s.get('episode_id')) not in val_eps]
        val = [s for s in samples if str(s.get('episode_id')) in val_eps]
        return train, val, {'unit': 'episode', 'train_episodes': sorted(
            set(str(s.get('episode_id')) for s in train)),
            'val_episodes': sorted(val_eps)}
    # single episode: split by contiguous request-id blocks (avoid adjacent leakage)
    requests = sorted({int(s.get('request_id') or 0) for s in samples})
    n_val = max(1, int(round(len(requests) * float(val_fraction))))
    if len(requests) <= 1:
        n_val = max(1, int(round(len(samples) * float(val_fraction))))
        train = samples[:-n_val] or samples
        val = samples[-n_val:]
        return train, val, {'unit': 'sample_fallback', 'warning':
                            'single episode & request: fallback sample split'}
    val_reqs = set(requests[-n_val:])
    train = [s for s in samples if int(s.get('request_id') or 0) not in val_reqs]
    val = [s for s in samples if int(s.get('request_id') or 0) in val_reqs]
    if not train:
        train, val = samples[:-1], samples[-1:]
    return train, val, {'unit': 'request_id_blocks',
                        'train_requests': sorted(set(int(s.get('request_id') or 0)
                                                     for s in train)),
                        'val_requests': sorted(val_reqs)}


def load_action_catalog(path):
    data = json.load(open(path, 'r', encoding='utf-8'))
    return data.get('actions', data) if isinstance(data, dict) else data
