"""Simple rule-based external policy for the controller decision loop.

The engine publishes a decision request (observation + dynamic action mask) at the
ProcessAI boundary and blocks briefly on the policy response. Policy decisions use only
data in the request (no Engine API calls), avoiding engine-thread/task-queue cycles.
"""
from __future__ import annotations

import threading

from rl.engine_client import EngineClient


class RuleResearchPolicy:
    """Pick a research card in every idle research area; optionally cancel one to act
    when all three areas are already busy."""

    def __init__(self, clear_one_if_full=False, inject_error_once=False):
        self.clear_one_if_full = clear_one_if_full
        self.inject_error_once = inject_error_once
        self._freed = set()
        self._injected = False

    def decide(self, request):
        actions = []
        if self.inject_error_once and not self._injected:
            cids = [int(c['country_id']) for c in request.get('countries', [])
                    if c.get('controller_mode') in ('external', 'hybrid')]
            if cids:
                actions.append({'country_id': cids[0], 'action': 'select_research',
                                'params': {'area': 99, 'tech_key': 'bogus'}})
                self._injected = True
        for c in request.get('countries', []):
            if c.get('controller_mode') not in ('external', 'hybrid'):
                continue
            if 'research' not in (c.get('external_domains') or []):
                continue
            cid = int(c['country_id'])
            research = c.get('research') or {}
            did = False
            for area_name in ('physics', 'society', 'engineering'):
                ao = research.get(area_name)
                if not ao:
                    continue
                cur = ao.get('current') or {}
                cands = ao.get('candidates') or []
                if not cur.get('is_researching') and cands:
                    best = sorted(cands, key=lambda x: (
                        -int(x.get('tier', 0)), str(x.get('key', ''))))[0]
                    actions.append({
                        'country_id': cid,
                        'action': 'select_research',
                        'params': {'area': int(ao['area']),
                                   'tech_key': str(best['key'])},
                    })
                    did = True
            if not did and self.clear_one_if_full and cid not in self._freed:
                active = []
                for area_name in ('physics', 'society', 'engineering'):
                    ao = research.get(area_name)
                    if not ao:
                        continue
                    cur = ao.get('current') or {}
                    if cur.get('is_researching'):
                        active.append((int(cur.get('tier', 0)), int(ao['area'])))
                if active:
                    active.sort()
                    actions.append({'country_id': cid, 'action': 'cancel_research',
                                    'params': {'area': active[0][1]}})
                    self._freed.add(cid)
        return actions


def run_policy_loop(client, stop_event, policy=None, poll_ms=200, on_request=None,
                    max_requests=None):
    """Block on OP_CONTROLLER_POLL and answer pending decision requests until stopped."""
    policy = policy or RuleResearchPolicy()
    stats = {'requests': 0, 'submits': 0, 'actions': 0, 'errors': []}
    while not stop_event.is_set():
        try:
            res = client.controller_poll(poll_ms)
        except Exception as exc:  # connection closed / engine shutting down
            if not stop_event.is_set():
                stats['errors'].append('poll: %s' % exc)
            break
        if not res.get('pending'):
            continue
        req = res['request']
        actions = policy.decide(req)
        sub = client.controller_submit(int(req['request_id']), actions)
        stats['requests'] += 1
        stats['actions'] += len(actions)
        if sub.get('accepted'):
            stats['submits'] += 1
        else:
            stats['errors'].append({'submit': sub, 'request_id': req.get('request_id')})
        if on_request:
            try:
                on_request(req, actions, sub, stats)
            except Exception as exc:
                stats['errors'].append('callback: %s' % exc)
        if max_requests and stats['requests'] >= max_requests:
            break
    return stats


def start_policy_thread(stop_event, policy=None, poll_ms=200, on_request=None,
                        name='controller-policy', sock_name=None):
    client = EngineClient(name=sock_name)
    box = {}

    def target():
        try:
            box['stats'] = run_policy_loop(client, stop_event, policy=policy,
                                           poll_ms=poll_ms, on_request=on_request)
        except Exception as exc:
            box['error'] = '%s: %s' % (type(exc).__name__, exc)
        finally:
            client.close()

    th = threading.Thread(target=target, name=name, daemon=True)
    th.start()
    return th, box


class RandomPolicy:
    """Generic random policy sampling actions from Candidate Provider + catalog."""

    def __init__(self, seed=0, max_actions=3, include_actions=None, exclude_actions=None,
                 use_planning=True):
        import random
        self.rng = random.Random(seed)
        self.max_actions = max_actions
        self.include_actions = include_actions
        self.exclude_actions = exclude_actions
        self.use_planning = use_planning

    def decide(self, request):
        from rl.candidates import CandidateIndex
        from rl.planning import PlanningState
        actions = []
        for co in request.get('countries', []):
            if co.get('controller_mode') not in ('external', 'hybrid'):
                continue
            cid = int(co.get('country_id', 0))
            idx = CandidateIndex(request, co)
            planning = PlanningState(co) if self.use_planning else None
            picked = idx.iter_sampleable_actions(
                self.rng, max_actions=self.max_actions,
                include_names=self.include_actions, exclude_names=self.exclude_actions,
                planning=planning)
            actions.extend(picked)
        return actions


class RuleBroadPolicy:
    """Deterministic broad rule policy using observation/candidates (research/build/stance)."""

    def __init__(self, enable_research=True, enable_build=True, enable_empire=True):
        self.enable_research = enable_research
        self.enable_build = enable_build
        self.enable_empire = enable_empire

    def decide(self, request):
        from rl.candidates import CandidateIndex
        from rl.planning import PlanningState
        actions = []
        catalog = {a['name']: a for a in request.get('action_catalog', [])}
        for co in request.get('countries', []):
            if co.get('controller_mode') not in ('external', 'hybrid'):
                continue
            cid = int(co.get('country_id', 0))
            idx = CandidateIndex(request, co)
            planning = PlanningState(co)
            research = co.get('research') or {}
            if self.enable_research:
                for an in ('physics', 'society', 'engineering'):
                    ao = research.get(an) or {}
                    cur = ao.get('current') or {}
                    if not cur.get('is_researching'):
                        cands = ao.get('candidates') or []
                        if cands:
                            best = sorted(cands, key=lambda x: (
                                -int(x.get('tier', 0)), int(x.get('cost', 0)),
                                str(x.get('key', ''))))[0]
                            act = {'country_id': cid, 'action': 'select_research',
                                   'params': {'area': int(ao.get('area', 0)),
                                              'tech_key': str(best['key'])}}
                            if planning.can_apply('select_research', act['params']):
                                planning.apply('select_research', act['params'])
                                actions.append(act)
            if self.enable_build:
                planets = co.get('planets') or []
                dists = co.get('candidates', {}).get('available_districts') or []
                blds = co.get('candidates', {}).get('available_buildings') or []
                preferred_dist = next((k for k in dists if 'generator' in k),
                                      next((k for k in dists if 'mining' in k),
                                           dists[0] if dists else None))
                preferred_bld = next((k for k in blds if 'research_lab_1' in k),
                                     blds[0] if blds else None)
                for pl in planets[:2]:
                    pid = int(pl.get('planet_id', pl.get('id', 0)))
                    if preferred_dist and planning.can_apply(
                            'build_district', {'planet_id': pid,
                                               'district_key': preferred_dist}):
                        p = {'planet_id': pid, 'district_key': preferred_dist}
                        planning.apply('build_district', p)
                        actions.append({'country_id': cid, 'action': 'build_district',
                                        'params': p})
                    if preferred_bld and planning.can_apply(
                            'build_building', {'planet_id': pid, 'zone_id': -1,
                                               'building_key': preferred_bld}):
                        p = {'planet_id': pid, 'building_key': preferred_bld, 'zone_id': -1}
                        planning.apply('build_building', p)
                        actions.append({'country_id': cid, 'action': 'build_building',
                                        'params': p})
            if self.enable_empire:
                # pick a stance for the first military fleet if any
                mil = (co.get('candidates') or {}).get('owned_military_fleets') or []
                if mil:
                    fid = int(mil[0]) if not isinstance(mil[0], dict) else int(mil[0]['id'])
                    p = {'fleet_id': fid, 'stance': 'aggressive'}
                    if planning.can_apply('set_fleet_stance', p):
                        planning.apply('set_fleet_stance', p)
                        actions.append({'country_id': cid, 'action': 'set_fleet_stance',
                                        'params': p})
        return actions
