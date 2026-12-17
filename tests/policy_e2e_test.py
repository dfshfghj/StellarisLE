#!/usr/bin/env python3
"""Policy, observation, candidate and environment lifecycle test against a running game.

Covers: parameter semantics/maturity, generic Observation & Candidate Provider, Planning
State, Random/RuleBroad policies, Update Gate (event/interval), Full External vs Hybrid
command suppression, native AI trajectory recording/coverage, environment lifecycle
(reset/advance/checkpoint/restore/truncation/policy timeout/process recovery/auto events),
and performance metrics. No arbitrary sleeps; uses condition waits/event polling.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, 'tests')):
    if p not in sys.path:
        sys.path.insert(0, p)

from rl.engine_client import EngineClient, EngineError  # noqa: E402
from rl.env import TrainingEnv, EmptyPolicy  # noqa: E402
from rl.rule_policy import RandomPolicy, RuleBroadPolicy  # noqa: E402
from rl.planning import PlanningState  # noqa: E402
from rl.candidates import CandidateIndex, provider_quality  # noqa: E402
from linux_mcp.game_link import GameLink  # noqa: E402
from e2e_test import MCPClient  # noqa: E402

GAMEDIR = os.environ.get('LE_GAMEDIR', '')
LOADER = os.environ.get('LE_E2E_LOADER', '')
TRAJ_FILE_ARG = 'traj.jsonl'
TRAJ_FILE = os.environ.get('LE_E2E_TRAJ_FILE', os.path.join(GAMEDIR, TRAJ_FILE_ARG) if GAMEDIR else os.path.join(ROOT, 'out', TRAJ_FILE_ARG))


class Checks:
    def __init__(self):
        self.rows = []

    def check(self, name, cond, detail=''):
        self.rows.append({'name': name, 'ok': bool(cond), 'detail': str(detail)})
        print('%s %s%s' % ('PASS' if cond else 'FAIL', name,
                           (' — ' + str(detail)) if detail else ''), flush=True)
        return bool(cond)

    def summary(self):
        passed = sum(1 for r in self.rows if r['ok'])
        return {'passed': passed, 'failed': len(self.rows) - passed, 'rows': self.rows}


def wait_until(pred, timeout, interval=0.05):
    end = time.monotonic() + timeout
    ev = threading.Event()
    while time.monotonic() < end:
        if pred():
            return True
        ev.wait(interval)
    return bool(pred())


class MCP:
    def __init__(self):
        self.mc = MCPClient(timeout=60.0)

    def call(self, name, args=None):
        c = self.mc.call(name, args or {})
        if c.is_error:
            raise RuntimeError('%s failed: %s' % (name, c.text[:300]))
        return c.body

    def console(self, cmd):
        return self.call('run_console', {'command': cmd})

    def dismiss_events(self, link, limit=80):
        resolved = []
        for _ in range(limit):
            ev = self.call('get_active_events')
            if not ev:
                break
            w = ev[0]
            wid = w.get('window_id')
            oi = 0
            for o in w.get('options') or []:
                if o.get('is_valid'):
                    oi = o.get('index', 0)
                    break
            c = self.mc.call('resolve_event', {'window_id': wid, 'option_index': oi})
            if c.is_error:
                break
            resolved.append(wid)
        link.set_paused(True)
        return resolved

    def close(self):
        self.mc.close()


class RecordingPolicy:
    def __init__(self, inner, records):
        self.inner = inner
        self.records = records

    def decide(self, request):
        actions = self.inner.decide(request)
        self.records.append({'request': request, 'actions': actions})
        return actions


class BrokenPolicy:
    def decide(self, request):
        raise RuntimeError('intentional policy failure')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--report', default=os.path.join(ROOT, 'out', 'policy_report.json'))
    ap.add_argument('--quit', action='store_true')
    args = ap.parse_args()
    chk = Checks()
    report = {'stages': {}, 'metrics': {}}
    c = EngineClient(timeout=30.0)
    link = GameLink(timeout=5.0)
    mcp = MCP()
    env = TrainingEnv(client=c, loader_script=LOADER)
    try:
        link.raw('throttle 0')
        link.set_paused(True)
        link.set_speed(1)
        st = c.controller_status()
        chk.check('hooks_and_game', st.get('hooks_ok') == 12 and st.get('in_game') is True,
                  'hooks=%s day=%s' % (st.get('hooks_ok'), st.get('day')))
        for cid in (0, 1, 2, 3, 4):
            c.controller_config(cid, 'auto')
        c.controller_config(trace=False, trajectory=False, timeout_ms=2000,
                            gate={'mode': 'daily', 'interval_days': 1, 'fallback_days': 7})

        # ---- 1. event auto-pause + env auto resolve (before console setup) ----
        env.reset(episode_id='policy-events', clear_controllers=True,
                  clear_trajectory=True)
        # reset also clears trace; re-enable trace config after reset
        c.controller_config(gate={'mode': 'daily', 'interval_days': 1, 'fallback_days': 7},
                            timeout_ms=2000)
        mcp.console('event tutorial.73')
        mcp.console('event story.7')
        evt0 = env.query_events([0])
        obs_event_pre = c.observe([0])['countries'][0]['events']
        evt_opts = [o for w in (obs_event_pre.get('open_windows') or [])
                    for o in (w.get('options') or [])]
        res_evt = env.advance(days=1, timeout_ms=15000, auto_resolve_events=True)
        obs_evt = c.observe([0])['countries'][0]
        evt0_open = ((evt0.get('countries') or [{}])[0]).get('open_events', 0)
        chk.check('env_auto_resolves_event_popup',
                  evt0_open >= 1 and res_evt.get('events_resolved', 0) >= 1 and
                  res_evt.get('days_advanced', 0) >= 1 and
                  (obs_evt.get('events') or {}).get('open_count', 0) == 0,
                  'initial_open=%s events_resolved=%s auto_paused=%s day=%s open=%s' % (
                      evt0_open, res_evt.get('events_resolved'),
                      res_evt.get('auto_paused'), res_evt.get('day'),
                      (obs_evt.get('events') or {}).get('open_count')))
        chk.check('observation_event_options_exposed',
                  bool(evt_opts) and all('index' in o and 'potential' in o and 'allowed' in o
                                         for o in evt_opts),
                  'options=%s' % evt_opts[:3])

        # ---- 2. console prerequisites & dismiss setup tutorial windows ----
        for cmd in ('research_all_technologies 0 0', 'max_resources', 'unlock_edicts',
                    'unlock_council_agendas', 'free_government', 'free_policies',
                    'add_relic r_the_modularium', 'survey'):
            mcp.console(cmd)
        dismissed = mcp.dismiss_events(link)
        chk.check('console_prereqs_dismissed', True, 'dismissed=%d' % len(dismissed))

        # ---- 3. action catalog semantics & maturity ----
        cat_resp = c.action_catalog()
        cat = cat_resp.get('actions', [])
        by_name = {a['name']: a for a in cat}
        mat_counts = {}
        for a in cat:
            mat_counts[a.get('maturity_label')] = mat_counts.get(a.get('maturity_label'), 0) + 1
        chk.check('action_catalog_semantics_and_maturity',
                  len(cat) == 82 and mat_counts.get('L1_Executable') == 4 and
                  mat_counts.get('L3_Optimized') == 2 and
                  mat_counts.get('L2_Learnable') == 76 and
                  by_name['select_research']['maturity'] == 3 and
                  by_name['resolve_event']['maturity'] == 1 and
                  by_name['set_fleet_template_quota']['maturity'] == 1,
                  'counts=%s' % mat_counts)
        br = by_name['build_district']
        p_planet = next(p for p in br['params'] if p['name'] == 'planet_id')
        p_dist = next(p for p in br['params'] if p['name'] == 'district_key')
        chk.check('param_semantic_metadata',
                  p_planet['semantic'] == 'entity_ref' and
                  p_planet['provider'] == 'owned_planets' and p_planet['entity'] == 'planet' and
                  p_dist['provider'] == 'available_districts' and
                  p_dist['depends_on'] == ['planet_id'] and
                  by_name['select_research']['params'][2]['depends_on'] == ['area'] and
                  by_name['select_research']['params'][0]['auto'] is True and
                  by_name['market_trade']['params'][2]['choices'] == ['buy', 'sell'] and
                  by_name['build_ship']['params'][4]['range'] == [0, 100000],
                  'planet=%s district=%s' % (
                      (p_planet['provider'], p_planet['entity']), p_dist['provider']))
        chk.check('candidate_provider_quality',
                  provider_quality('owned_planets') == 'exact' and
                  provider_quality('available_edicts') == 'approximate' and
                  provider_quality('controller_injected') == 'exact',
                  'exact/approximate/base classification available')

        # ---- 4. observation & candidate provider ----
        t0 = time.perf_counter()
        obs = c.observe([0, 1])
        obs_ms = (time.perf_counter() - t0) * 1000.0
        co0 = obs['countries'][0]
        co1 = obs['countries'][1]
        pl0 = co0.get('planets') or []
        cand0 = co0.get('candidates') or {}
        sys0 = (co0.get('galaxy') or {}).get('known_systems') or []
        chk.check('observation_all_domain_fields',
                  all(k in co0 for k in ('empire', 'planets', 'fleets', 'galaxy', 'market',
                                         'diplomacy', 'events', 'intel', 'candidates',
                                         'planning')) and
                  any(p['planet_id'] == 3 and p['pops'] > 0 and p['jobs']
                      for p in pl0) and
                  len(co0.get('fleets') or []) >= 4 and
                  (co0.get('planning') or {}).get('selected_research') and
                  (co0.get('planning') or {}).get('construction_targets'),
                  'planets=%d fleets=%d jobs=%s' % (
                      len(pl0), len(co0.get('fleets') or []),
                      next((p['jobs'][:3] for p in pl0 if p['planet_id'] == 3), [])))
        all_sys = (co0.get('galaxy') or {}).get('systems') or []
        intel_counts = (co0.get('intel') or {}).get('system_intel_counts') or []
        foreign_fleets = co0.get('foreign_fleets') or []
        sys_intel = {s['system_id']: s.get('intel_level', 0) for s in all_sys}
        chk.check('observation_native_ai_aligned_interface',
                  co0.get('observation_kind') == 'ai_empire_policy' and
                  co0.get('visibility_model') == 'native_ai_aligned' and
                  len(all_sys) == 197 and sum(intel_counts) == 197 and
                  intel_counts[4] >= 1 and
                  any(p['planet_id'] == 3 and p.get('jobs') and
                      isinstance(p['jobs'][0], dict) and 'workforce' in p['jobs'][0] and
                      any(z.get('buildings') for z in p.get('zones', [])) and
                      p.get('districts_detail')
                      for p in co0.get('planets', [])) and
                  len(co0.get('world_planets') or []) > 0 and
                  all(sys_intel.get(f.get('system_id'), 0) >= 1 for f in foreign_fleets),
                  'systems=%d intel=%s foreign_fleets=%d world_planets=%d' % (
                      len(all_sys), intel_counts, len(foreign_fleets),
                      len(co0.get('world_planets') or [])))
        chk.check('observation_intel_filtered',
                  {s['system_id'] for s in sys0} == {0, 19, 86, 113, 191} and
                  sum(1 for s in sys0 if s.get('is_own')) == 1 and
                  co0['intel']['filtered_for_country'] == 0 and
                  {'energy', 'minerals', 'food', 'consumer_goods', 'alloys'} <=
                  {r['key'] for r in co0['market']['resources']} and
                  bool(co0['diplomacy']['known_countries']) and
                  all(r.get('country_id') not in (0, 4294967295) and
                      'at_war' in r for r in co0['diplomacy']['known_countries']),
                  'systems=%d market=%d relations=%s' % (
                      len(sys0), len(co0['market']['resources']),
                      [r.get('country_id') for r in co0['diplomacy']['known_countries']]))
        chk.check('candidate_providers_populated',
                  len(cand0.get('owned_planets') or []) >= 1 and
                  len(cand0.get('owned_fleets') or []) >= 4 and
                  len(cand0.get('known_systems') or []) == 5 and
                  len(cand0.get('available_technologies') or {}) == 3 and
                  len(cand0.get('available_districts') or []) >= 4 and
                  len(cand0.get('tradable_resources') or []) >= 5 and
                  len(cand0.get('available_zones') or []) >= 1 and
                  len(cand0.get('owned_species') or []) >= 1 and
                  len(cand0.get('owned_ship_designs') or []) >= 1,
                  'planets=%d fleets=%d systems=%d districts=%d zones=%d' % (
                      len(cand0.get('owned_planets') or []),
                      len(cand0.get('owned_fleets') or []),
                      len(cand0.get('known_systems') or []),
                      len(cand0.get('available_districts') or []),
                      len(cand0.get('available_zones') or [])))
        cand_resp = c.candidates(0)
        chk.check('candidates_op_matches_observation',
                  cand_resp.get('ok') and
                  cand_resp['candidates'].get('owned_planets') == cand0.get('owned_planets'),
                  'ok=%s' % cand_resp.get('ok'))
        chk.check('observation_latency_ok', obs_ms < 500.0, '%.2f ms for 2 countries' % obs_ms)
        report['metrics'].update({'observe_2countries_ms': round(obs_ms, 2),
                                  'observation_bytes_country0': len(json.dumps(co0))})
        report['stages']['observation'] = {
            'planet_count': len(pl0), 'fleet_count': len(co0.get('fleets') or []),
            'known_systems': [s['system_id'] for s in sys0],
            'candidate_count': len(cand0),
            'observation_ms_2_countries': round(obs_ms, 2),
        }

        # ---- 5. Planning State unit checks ----
        synth_co = {
            'country_id': 0,
            'planning': {
                'resources': {'energy': 50.0, 'minerals': 150.0},
                'selected_research': {'0': 'tech_a'},
                'construction_targets': [{'planet_id': 3, 'queue_count': 4, 'items': []}],
            },
        }
        ps = PlanningState(synth_co, queue_limit=4)
        chk.check('planning_duplicate_exclusive_research_resources',
                  ps.can_apply('select_research', {'area': 0, 'tech_key': 'tech_a'}) is False and
                  ps.can_apply('build_district', {'planet_id': 3,
                                                  'district_key': 'district_generator'}) is False and
                  ps.can_apply('set_fleet_stance', {'fleet_id': 3,
                                                    'stance': 'passive'}) is True and
                  ps.can_apply('build_district', {'planet_id': 4,
                                                  'district_key': 'district_generator'}) is True,
                  'notes=%s' % ps.notes[:3])
        ps.apply('set_fleet_stance', {'fleet_id': 3, 'stance': 'passive'})
        chk.check('planning_mutex_and_filter',
                  ps.can_apply('set_fleet_stance', {'fleet_id': 3, 'stance': 'aggressive'}) is False
                  and ps.can_apply('select_research', {'area': 1,
                                                       'tech_key': 'tech_b'}) is True)
        ps2 = PlanningState({'planning': {'resources': {'minerals': 100.0},
                                          'selected_research': {},
                                          'construction_targets': []}})
        filtered = ps2.filter_actions([
            {'action': 'build_district', 'params': {'planet_id': 3,
                                                    'district_key': 'district_generator'}},
            {'action': 'build_district', 'params': {'planet_id': 3,
                                                    'district_key': 'district_generator'}},
        ])
        chk.check('planning_resource_and_duplicate_filter',
                  len(filtered) == 1 and ps2.resources['minerals'] == 0.0,
                  'kept=%d minerals=%s notes=%s' % (
                      len(filtered), ps2.resources, ps2.notes[:2]))

        # ---- 6. integrated RandomPolicy + Full External/Hybrid + Gate daily + Traj ----
        try:
            os.remove(TRAJ_FILE)
        except OSError:
            pass
        env.reset(episode_id='policy-main', clear_controllers=True, clear_trajectory=True)
        c.controller_config(trace=True, clear_trace=True, timeout_ms=2500,
                            gate={'mode': 'daily', 'interval_days': 1, 'fallback_days': 7},
                            trajectory=True, trajectory_file=TRAJ_FILE_ARG,
                            trajectory_clear=True)
        for cid, mode, doms in ((0, 'external', ['all']), (2, 'external', ['all']),
                                (3, 'external', ['all']), (1, 'hybrid', ['research'])):
            c.controller_config(cid, mode, doms)
        records = []
        rec_policy = RecordingPolicy(RandomPolicy(seed=17, max_actions=2), records)
        t0 = time.perf_counter()
        res_main = env.advance(days=3, policy=rec_policy, timeout_ms=15000, speed=5)
        wall_main = time.perf_counter() - t0
        chk.check('env_random_policy_advance',
                  res_main.get('days_advanced') == 3 and
                  res_main.get('policy_lost') is False and
                  res_main.get('policy_stats', {}).get('requests', 0) >= 3 and
                  res_main.get('policy_stats', {}).get('actions', 0) >= 4 and
                  not res_main.get('policy_stats', {}).get('errors'),
                  'days=%s stats=%s wall=%.2fs' % (
                      res_main.get('days_advanced'), res_main.get('policy_stats'),
                      wall_main))
        chk.check('gate_daily_opens_every_opportunity',
                  len(records) == 3 and
                  all(r['request'].get('gate', {}).get('trigger') == 'daily' and
                      r['request'].get('gate', {}).get('open') is True for r in records),
                  'requests=%d triggers=%s' % (
                      len(records),
                      [r['request'].get('gate', {}).get('trigger') for r in records]))
        req0 = records[0]['request'] if records else {}
        req_bytes = len(json.dumps(req0))
        countries = req0.get('countries', [])
        chk.check('request_contains_observation_catalog_planning_gate',
                  req0.get('episode_id') == env.episode_id and
                  len(req0.get('action_catalog') or []) == 82 and
                  len(countries) == 4 and
                  {co['country_id'] for co in countries} == {0, 1, 2, 3} and
                  all((co.get('planets') is not None and co.get('candidates') and
                       co.get('planning') and co.get('events') is not None)
                      for co in countries) and
                  req_bytes < 2_000_000,
                  'episode=%s countries=%d req_bytes=%d' % (
                      req0.get('episode_id'), len(countries), req_bytes))
        policy_actions = sum(len(r['actions']) for r in records)
        recs = c.controller_receipts().get('receipts', [])
        stages = {}
        for rr in recs:
            stages[rr.get('stage')] = stages.get(rr.get('stage'), 0) + 1
        rejected = [rr for rr in recs if rr.get('stage') == 'rejected']
        executed = [rr for rr in recs if rr.get('stage') == 'executed']
        chk.check('generic_receipts_lifecycle_and_feedback',
                  len(recs) == policy_actions and len(executed) >= 1 and
                  all(rr.get('reason') and rr.get('error_code') is not None for rr in rejected) and
                  all(all(cmd.get('posted') and cmd.get('session_posted') and
                          cmd.get('executed') for cmd in rr.get('commands', []))
                      for rr in executed if rr.get('commands')),
                  'actions=%d receipts=%d stages=%s rejected=%d executed=%d' % (
                      policy_actions, len(recs), stages, len(rejected), len(executed)))
        report['metrics'].update({
            'policy_actions': policy_actions, 'receipt_stages': stages,
            'action_rejection_rate': round(len(rejected) / max(1, len(recs)), 3),
            'request_bytes_country4': req_bytes,
            'main_advance_wall_s': round(wall_main, 3),
        })
        # Full external vs hybrid suppression + trajectory
        traj = c.trajectory_query(limit=0)
        tevs = traj.get('events', [])
        native = [e for e in tevs if e.get('type') == 'native_command']
        suppressed = [e for e in native if e.get('suppressed') is True]
        full_cids = {0, 2, 3}
        full_allowed = [e for e in native if not e.get('suppressed') and
                        e.get('country_id') in full_cids and e.get('role') == 'strategic']
        c1_bad = [e for e in native if e.get('country_id') == 1 and not e.get('suppressed') and
                  e.get('command') in ('research_technology_command',
                                       'cancel_research_technology_command')]
        chk.check('full_external_suppresses_native_strategic_commands',
                  len(suppressed) >= 1 and len(full_allowed) == 0 and
                  any(e.get('country_id') in full_cids for e in suppressed),
                  'suppressed=%d full_allowed=%d country_ids=%s' % (
                      len(suppressed), len(full_allowed),
                      sorted({e.get('country_id') for e in suppressed})[:8]))
        chk.check('hybrid_research_suppression_scope',
                  len(c1_bad) == 0,
                  'c1 research native executed=%d' % len(c1_bad))
        opp = [e for e in tevs if e.get('type') == 'opportunity' and e.get('open') is True]
        c_actions = [e for e in tevs if e.get('type') == 'controller_action']
        pol_resp = [e for e in tevs if e.get('type') == 'policy_response']
        chk.check('trajectory_records_opportunity_observation_actions',
                  len(opp) >= 3 and
                  all(len(e.get('observation') or []) == 4 for e in opp) and
                  len(c_actions) >= policy_actions and
                  all(all(k in e for k in ('action', 'params', 'stage', 'tasks', 'commands'))
                      for e in c_actions[:5]) and
                  len(pol_resp) >= 3,
                  'opportunities=%d controller_actions=%d policy_responses=%d' % (
                      len(opp), len(c_actions), len(pol_resp)))
        chk.check('trajectory_native_command_mapping_and_coverage',
                  len(native) >= 1 and
                  any(e.get('command') for e in native) and
                  bool(traj.get('native_cmd_counts')) and
                  traj.get('native_cmd_suppressed', 0) >= 1 and
                  traj.get('native_cmd_total', 0) + traj.get('native_cmd_suppressed', 0) >=
                  len(native) and
                  isinstance(traj.get('action_coverage'), dict),
                  'native=%d total=%d suppressed=%d names=%s' % (
                      len(native), traj.get('native_cmd_total', 0), len(suppressed),
                      list(traj.get('native_cmd_counts', {}).keys())[:5]))
        file_ok = False
        file_lines = 0
        if os.path.exists(TRAJ_FILE):
            with open(TRAJ_FILE, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    json.loads(line)
                    file_lines += 1
            file_ok = file_lines > 0
        filt = c.trajectory_query(type='opportunity', limit=5)
        chk.check('trajectory_file_and_filter',
                  file_ok and file_lines >= 1 and
                  all(e.get('type') == 'opportunity' for e in filt.get('events', [])),
                  'file_lines=%d filtered=%d' % (
                      file_lines, len(filt.get('events', []))))
        report['stages']['main_policy_run'] = {
            'episode_id': env.episode_id, 'requests': len(records),
            'policy_stats': res_main.get('policy_stats'), 'stages': stages,
            'suppressed_native': len(suppressed), 'native_total': len(native),
            'trajectory_events': len(tevs), 'trajectory_file_lines': file_lines,
            'request_bytes': req_bytes,
        }
        # restore native for c2/c3 and verify native commands resume (no controllers)
        for cid in (0, 1, 2, 3):
            c.controller_config(cid, 'auto')
        c.controller_config(trajectory=True, trajectory_clear=True)
        env.reset(episode_id='native-resume', clear_controllers=True, clear_trajectory=False)
        c.controller_config(trajectory=True)
        res_native = env.advance(days=3, timeout_ms=15000)
        tr_nat = c.trajectory_query(limit=0)
        resumed = [e for e in tr_nat.get('events', []) if e.get('type') == 'native_command'
                   and not e.get('suppressed') and e.get('country_id') not in (0, None)]
        st_nat = c.controller_status()
        chk.check('native_ai_commands_resume_after_external_restore',
                  res_native.get('days_advanced') == 3 and len(resumed) >= 1 and
                  st_nat.get('controllers') == [],
                  'native resumed=%d total=%s suppressed=%s' % (
                      len(resumed), st_nat.get('native_cmd_total'),
                      st_nat.get('native_cmd_suppressed')))
        c.controller_config(trajectory=False)

        # ---- 7. Update Gate event/interval modes ----
        c.controller_config(gate={'mode': 'event', 'interval_days': 1, 'fallback_days': 0},
                            timeout_ms=1500)
        env.reset(episode_id='gate-event', clear_controllers=True, clear_trajectory=True)
        c.controller_config(country_id=0, mode='external', domains=['all'])
        grec = []
        r_ge1 = env.advance(days=1, policy=RecordingPolicy(EmptyPolicy(), grec), timeout_ms=8000)
        st_ge1 = c.controller_status()
        chk.check('gate_event_initial_opens',
                  st_ge1.get('gate_opens') == 1 and st_ge1.get('gate_skips') == 0 and
                  st_ge1.get('requests_total') == 1 and len(grec) == 1 and
                  any(ev.get('type') == 'initial' for ev in
                      (grec[0]['request'].get('gate') or {}).get('events', [])),
                  'opens=%s skips=%s req=%s events=%s' % (
                      st_ge1.get('gate_opens'), st_ge1.get('gate_skips'),
                      st_ge1.get('requests_total'),
                      (grec[0]['request'].get('gate') or {}).get('events')
                      if grec else None))
        r_ge2 = env.advance(days=1, policy=RecordingPolicy(EmptyPolicy(), grec), timeout_ms=8000)
        st_ge2 = c.controller_status()
        chk.check('gate_event_skips_without_changes',
                  st_ge2.get('gate_skips') >= 1 and st_ge2.get('requests_total') == 1 and
                  len(grec) == 1 and st_ge2.get('gate_opportunities') == 2,
                  'skips=%s req=%s opportunities=%s last_events=%s' % (
                      st_ge2.get('gate_skips'), st_ge2.get('requests_total'),
                      st_ge2.get('gate_opportunities'), st_ge2.get('last_gate_events')))
        mcp.console('cash 100')
        grec3 = []
        r_ge3 = env.advance(days=1, policy=RecordingPolicy(EmptyPolicy(), grec3), timeout_ms=8000)
        st_ge3 = c.controller_status()
        ev3 = (grec3[0]['request'].get('gate') or {}).get('events', []) if grec3 else []
        chk.check('gate_event_resource_change_triggers',
                  st_ge3.get('gate_opens') == 2 and st_ge3.get('requests_total') == 2 and
                  len(grec3) == 1 and
                  any('resource_change:energy' in ev.get('type', '') for ev in ev3),
                  'opens=%s req=%s events=%s' % (
                      st_ge3.get('gate_opens'), st_ge3.get('requests_total'), ev3[:4]))
        # interval gate
        c.controller_config(country_id=0, mode='auto')
        c.controller_config(gate={'mode': 'interval', 'interval_days': 3, 'fallback_days': 0},
                            timeout_ms=1500)
        env.reset(episode_id='gate-interval', clear_controllers=True, clear_trajectory=True)
        c.controller_config(country_id=0, mode='external', domains=['all'])
        irec = []
        r_gi = env.advance(days=4, policy=RecordingPolicy(EmptyPolicy(), irec), timeout_ms=10000)
        st_gi = c.controller_status()
        chk.check('gate_interval_opens_on_schedule',
                  st_gi.get('gate_opens') == 2 and st_gi.get('gate_skips') == 2 and
                  st_gi.get('requests_total') == 2 and len(irec) == 2 and
                  all(r['request']['gate']['trigger'] == 'interval' for r in irec),
                  'opens=%s skips=%s req=%s trig=%s' % (
                      st_gi.get('gate_opens'), st_gi.get('gate_skips'),
                      st_gi.get('requests_total'),
                      [r['request']['gate'].get('trigger') for r in irec]))
        c.controller_config(gate={'mode': 'daily', 'interval_days': 1, 'fallback_days': 7})
        c.controller_config(country_id=0, mode='auto')

        # ---- 8. Env lifecycle: checkpoint/restore, truncation, policy timeout/lost ----
        c.controller_config(gate={'mode': 'daily', 'interval_days': 1, 'fallback_days': 7},
                            timeout_ms=1500)
        env.reset(episode_id='lifecycle', clear_controllers=True, clear_trajectory=True)
        c.controller_config(country_id=0, mode='external', domains=['all'])
        cp = env.checkpoint('cp1')
        st_cp = c.controller_status()
        chk.check('env_checkpoint_records_state',
                  cp.get('ok') is True and cp.get('id') == 'cp1' and
                  len(cp.get('controllers') or []) == 1 and
                  cp.get('game_world_snapshot') is False,
                  'id=%s day=%s ctrls=%s' % (
                      cp.get('id'), cp.get('day'), len(cp.get('controllers') or [])))
        c.controller_config(country_id=0, mode='auto')
        c.controller_config(episode_id='changed', gate_mode='interval')
        c.controller_config(episode_id='changed')
        rs = env.restore('cp1')
        st_rs = c.controller_status()
        chk.check('env_restore_clears_and_restores_controller_state',
                  rs.get('ok') is True and rs.get('game_world_restored') is False and
                  env.episode_id == 'lifecycle' and st_rs.get('episode_id') == 'lifecycle' and
                  len(st_rs.get('controllers') or []) == 1 and
                  st_rs['controllers'][0]['mode'] == 'external' and
                  (st_rs.get('gate') or {}).get('mode') == 'daily' and
                  not (st_rs.get('receipt_counts') or {}).get('executed', 0) and
                  st_rs.get('pending_request') is False,
                  'episode=%s controllers=%s gate=%s' % (
                      st_rs.get('episode_id'), st_rs.get('controllers'), st_rs.get('gate')))
        c.controller_config(country_id=0, mode='auto')
        env.max_days = 2
        env.reset(episode_id='trunc-ep', clear_controllers=True, clear_trajectory=True)
        start_t = c.controller_status().get('day')
        rt = env.advance(days=5, timeout_ms=10000)
        chk.check('env_truncation_max_days',
                  rt.get('truncated') is True and rt.get('days_advanced') == 2 and
                  rt.get('day') == start_t + 2,
                  'start=%s day=%s days=%s truncated=%s' % (
                      start_t, rt.get('day'), rt.get('days_advanced'), rt.get('truncated')))
        env.max_days = None
        c.controller_config(timeout_ms=200)
        env.reset(episode_id='timeout-ep', clear_controllers=True, clear_trajectory=True)
        c.controller_config(country_id=0, mode='external', domains=['all'])
        r_to = env.advance(days=1, policy=BrokenPolicy(), timeout_ms=4000)
        st_to = c.controller_status()
        chk.check('env_policy_lost_and_timeout_feedback',
                  r_to.get('policy_lost') is True and
                  r_to.get('timeouts_total', 0) >= 1 and
                  r_to.get('days_advanced', 0) >= 1 and
                  bool(r_to.get('policy_stats', {}).get('error')),
                  'policy_lost=%s timeouts=%s days=%s err=%s' % (
                      r_to.get('policy_lost'), r_to.get('timeouts_total'),
                      r_to.get('days_advanced'),
                      r_to.get('policy_stats', {}).get('error')))
        c.controller_config(country_id=0, mode='auto')
        c.controller_config(timeout_ms=2500)
        rollout = env.rollout_data()
        chk.check('env_rollout_data_collected',
                  len(rollout) >= 1 and
                  all(k in rollout[-1] for k in ('step', 'episode_id', 'start_day',
                                                 'end_day', 'days_advanced', 'policy_stats',
                                                 'terminated', 'truncated')),
                  'records=%d' % len(rollout))

        # ---- 9. Process reset / recovery via loader ----
        env.loader_script = LOADER
        rr = env.reset(episode_id='restart-ep', restart_process=True,
                       clear_controllers=True, clear_trajectory=True)
        st_rr = c.controller_status()
        chk.check('env_process_reset_reloads_fixture',
                  rr.get('ok') is True and rr.get('episode_id') == 'restart-ep' and
                  st_rr.get('hooks_ok') == 12 and st_rr.get('in_game') is True and
                  st_rr.get('day') == 792010,
                  'episode=%s day=%s hooks=%s' % (
                      rr.get('episode_id'), st_rr.get('day'), st_rr.get('hooks_ok')))
        # process recovery: stop game via quitapp, then env.advance should restart it
        pid = 0
        try:
            pid = int(link.status().get('pid') or 0)
        except Exception:
            pass
        try:
            link.raw('quitapp')
        except Exception:
            pass
        if pid:
            wait_until(lambda: _pid_dead(pid), 20.0, 0.1)
        rec_before = env.recovery_count
        r_rec = env.advance(days=1, timeout_ms=20000)
        chk.check('env_process_recovery_after_crash',
                  env.recovery_count == rec_before + 1 and
                  r_rec.get('days_advanced', 0) >= 1 and
                  c.controller_status().get('hooks_ok') == 12,
                  'recovery_count=%s days=%s day=%s' % (
                      env.recovery_count, r_rec.get('days_advanced'), r_rec.get('day')))
        report['stages']['env'] = {
            'checkpoint': cp.get('id'), 'truncated': rt.get('truncated'),
            'policy_lost': r_to.get('policy_lost'), 'timeouts': r_to.get('timeouts_total'),
            'restart_day': st_rr.get('day'), 'recovery_count': env.recovery_count,
        }

        # restore defaults
        for cid in (0, 1, 2, 3):
            c.controller_config(cid, 'auto')
        c.controller_config(trajectory=False, gate={'mode': 'daily', 'interval_days': 1,
                                                    'fallback_days': 7})
        summary = chk.summary()
        report['checks'] = summary
        report['ok'] = summary['failed'] == 0
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        print('SUMMARY passed=%d failed=%d report=%s' % (
            summary['passed'], summary['failed'], args.report), flush=True)
        return 0 if report['ok'] else 1
    finally:
        try:
            mcp.close()
        except Exception:
            pass
        if args.quit:
            try:
                link.raw('quitapp')
            except Exception:
                pass


def _pid_dead(pid):
    try:
        os.kill(pid, 0)
        return False
    except OSError:
        return True


if __name__ == '__main__':
    try:
        sys.exit(main())
    except EngineError as e:
        print('ENGINE ERROR: %s' % e, flush=True)
        sys.exit(2)
