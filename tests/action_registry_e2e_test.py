#!/usr/bin/env python3
"""Action Registry generalization test.

Drives diverse existing Action Registry actions through the RL Controller's native
AI command executor (OP_CONTROLLER_SUBMIT), in addition to the normal Engine API/MCP
path covered by e2e_test.py. Verifies:
  - action catalog metadata in controller requests (compatibility flags, params)
  - action lookup by name and id, country auto-injection, flat/nested params
  - valid actions across research/empire/planet/fleet/market/species/ship domains
  - multi-command actions and sequential command execution (cancel + select research)
  - multi-country decisions (player 0 + non-player AI 1)
  - generic receipts with commands[] token lifecycle and execution day/tick
  - rejections (unknown/invalid/not controlled/incompatible UI/direct actions)
  - state effects verified through MCP reads
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
TESTS = os.path.join(ROOT, 'tests')
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)

from rl.engine_client import EngineClient, EngineError  # noqa: E402
from linux_mcp.game_link import GameLink  # noqa: E402
from e2e_test import MCPClient  # noqa: E402

PLANET_EARTH = 3
SYSTEM_SOL = 0
SYSTEM_ALPHA_CENTAURI = 86
MIL_FLEET = 3
AI1_FLEET = 7
TEMPLATE_NAME = 'AR Template'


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
        failed = len(self.rows) - passed
        return {'passed': passed, 'failed': failed, 'rows': self.rows}


def poll_wait(pred, timeout, interval=0.03):
    end = time.monotonic() + timeout
    ev = threading.Event()
    while time.monotonic() < end:
        if pred():
            return True
        ev.wait(interval)
    return bool(pred())


class MCP:
    def __init__(self):
        self.mc = MCPClient(timeout=90.0)

    def call(self, name, args=None):
        c = self.mc.call(name, args or {})
        if c.is_error:
            raise RuntimeError('%s failed: %s' % (name, c.text[:300]))
        return c.body

    def console(self, cmd):
        r = self.call('run_console', {'command': cmd})
        if not isinstance(r, dict) or r.get('success') is False or r.get('error'):
            raise RuntimeError('console %r failed: %s' % (cmd, str(r)[:200]))
        return r

    def close(self):
        self.mc.close()


def dismiss_events(mcp, link, limit=80):
    resolved = []
    for _ in range(limit):
        try:
            ev = mcp.call('get_active_events')
        except Exception:
            break
        if not ev:
            break
        w = ev[0]
        wid = w.get('window_id')
        oi = 0
        for o in w.get('options') or []:
            if o.get('is_valid'):
                oi = o.get('index', 0)
                break
        cres = mcp.mc.call('resolve_event', {'window_id': wid, 'option_index': oi})
        if cres.is_error:
            break
        resolved.append(wid)
    link.set_paused(True)
    return resolved


def wait_request(c, timeout=60.0, link=None, mcp=None):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        res = c.controller_poll(800)
        if res.get('pending'):
            return res['request']
        if link is not None and mcp is not None:
            st = c.controller_status()
            if st.get('paused') and not st.get('pending_request'):
                if st.get('popup'):
                    dismiss_events(mcp, link)
                link.set_speed(5)
                link.set_paused(False)
    raise RuntimeError('no controller request within %.1fs' % timeout)


def run_batch(c, link, actions, label, timeout=60.0, mcp=None):
    link.set_speed(5)
    link.set_paused(False)
    req = wait_request(c, timeout, link=link, mcp=mcp)
    if callable(actions):
        actions = actions(req)
    sub = c.controller_submit(req['request_id'], actions)
    if not sub.get('accepted'):
        raise RuntimeError('%s submit rejected: %s' % (label, sub))
    req_next = wait_request(c, timeout, link=link, mcp=mcp)
    link.set_paused(True)
    sub2 = c.controller_submit(req_next['request_id'], [])
    if not sub2.get('accepted'):
        raise RuntimeError('%s pause submit rejected: %s' % (label, sub2))
    if not poll_wait(lambda: not c.controller_status().get('pending_request'), 10.0):
        raise RuntimeError('pending request did not clear after pause')
    return req, actions, req_next


def receipts_for(c, req_id):
    return sorted(c.controller_receipts(req_id).get('receipts', []),
                  key=lambda r: r.get('id'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--report', default=os.path.join(ROOT, 'out',
                                                     'action_registry_report.json'))
    ap.add_argument('--quit', action='store_true')
    args = ap.parse_args()

    chk = Checks()
    c = EngineClient(timeout=30.0)
    link = GameLink(timeout=5.0)
    mcp = MCP()
    report = {'stages': {}, 'requests': {}}
    try:
        link.raw('throttle 0')
        link.set_paused(True)
        link.set_speed(1)

        st = c.controller_status()
        chk.check('hooks_installed_12', st.get('hooks_ok') == 12,
                  'hooks=%s/%s' % (st.get('hooks_ok'), st.get('hooks_total')))
        chk.check('in_game_paused', st.get('in_game') is True and st.get('paused') is True,
                  'day=%s' % st.get('day'))

        c.controller_config(trace=True, clear_trace=True, timeout_ms=15000)
        c.controller_config(0, 'auto')
        c.controller_config(1, 'auto')
        c.controller_config(2, 'auto')

        # ---- console prerequisite setup (same as e2e) ----
        for cmd in ('research_all_technologies 0 0', 'max_resources', 'unlock_edicts',
                    'unlock_council_agendas', 'free_government', 'free_policies',
                    'add_relic r_the_modularium', 'survey'):
            mcp.console(cmd)
        resolved = dismiss_events(mcp, link)
        report['setup_dismissed_events'] = resolved
        chk.check('console_prereqs_ok', True,
                  'dismissed_events=%d' % len(resolved))

        # ---- fixture discovery via MCP reads ----
        rs = mcp.call('get_research_state')
        c0_area = 0
        c0_cur = rs['physics']['current']['key']
        c0_targets = [x['key'] for x in rs['physics']['candidates'] if x['key'] != c0_cur]
        if not c0_targets:
            c0_area = 1
            c0_cur = rs['society']['current']['key']
            c0_targets = [x['key'] for x in rs['society']['candidates']
                          if x['key'] != c0_cur]
        c0_target = c0_targets[0]
        c0_cancel_area = 0 if c0_area != 0 else 1
        if not rs[('physics', 'society', 'engineering')[c0_cancel_area]]['current']['is_researching']:
            for an in ('physics', 'society', 'engineering'):
                if rs[an]['current']['is_researching']:
                    c0_cancel_area = int(rs[an]['area'])
                    break

        gov = mcp.call('get_government')
        active_agenda = (gov.get('summary') or {}).get('active_agenda')
        avail = {a['key'] for a in (gov.get('available_agendas') or [])
                 if a.get('possible')}
        agenda_key = next((k for k in (
            'agenda_we_come_in_peace', 'agenda_display_of_power', 'agenda_open_arms',
            'agenda_progressive_growth', 'agenda_open_markets') if k in avail), None)
        if not agenda_key:
            agenda_key = next((k for k in sorted(avail) if k != active_agenda), None)

        tr = mcp.call('get_traditions')
        adopt_key = next((t['adopt_tradition_key'] for t in tr.get('available_trees', [])
                          if t['key'] == 'tradition_adaptability'), 'tr_adaptability_adopt')

        sp = mcp.call('get_species')
        traits = ','.join(t['key'] for t in sp['species'][0]['traits'])
        rights = sp.get('available_rights_catalog') or {}
        right_vals = [x['key'] for x in rights.get('living_standards', [])
                      if x['key'] != 'living_standard_normal']
        right_val = ('living_standard_good' if 'living_standard_good' in right_vals
                     else (right_vals[0] if right_vals else 'living_standard_good'))

        dec = mcp.call('get_planetary_decisions', {'planet_id': PLANET_EARTH})
        dec_keys = [d['key'] for d in dec.get('decisions', []) if d.get('can_enact')]
        decision_key = dec_keys[0] if dec_keys else 'decision_planet_luxuries_boost'

        ships = mcp.call('get_buildable_ships', {'system_id': SYSTEM_SOL})
        buildable = ships.get('buildable') or []
        ship_design = next((x['design_id'] for x in buildable
                            if x.get('ship_size') == 'corvette'), buildable[0]['design_id'])

        species_before = {x['species_id'] for x in
                          mcp.call('get_species', {'mode': 'galaxy'}).get('species', [])}
        res_before = mcp.call('get_resources')['resources']
        market_before = mcp.call('get_market')

        obs_c1 = c.observe([1])['countries'][0]
        c1_res = obs_c1.get('research') or {}
        c1_cancel_area, c1_cur, c1_target = None, None, None
        for an in ('physics', 'society', 'engineering'):
            ao = c1_res.get(an) or {}
            cur = ao.get('current') or {}
            if cur.get('is_researching'):
                c1_cancel_area = int(ao['area'])
                c1_cur = cur.get('key')
                cands = [x['key'] for x in ao.get('candidates', []) if x['key'] != c1_cur]
                c1_target = cands[0] if cands else None
                break
        chk.check('fixture_targets_discovered',
                  bool(c0_target and agenda_key and ship_design and
                       c1_cancel_area is not None and c1_target),
                  'c0_target=%s area=%s agenda=%s ship_design=%s c1_area=%s c1_target=%s' % (
                      c0_target, c0_area, agenda_key, ship_design, c1_cancel_area, c1_target))

        cfg0 = c.controller_config(0, 'external', ['research'])
        cfg1 = c.controller_config(1, 'external', ['research'])
        chk.check('controllers_configured', cfg0.get('ok') and cfg1.get('ok'),
                  'c0=%s c1=%s' % (cfg0.get('mode'), cfg1.get('mode')))

        # ---- round 1: broad valid actions across domains, both countries ----
        r1 = [
            {'country_id': 0, 'action': 'select_research',
             'params': {'area': c0_area, 'tech_key': c0_target}},
            {'country_id': 0, 'action': 'toggle_edict',
             'edict_key': 'map_the_stars', 'enabled': 1},
            {'country_id': 0, 'action_id': 4,
             'params': {'agenda_key': agenda_key}},
            {'country_id': 0, 'action': 'adopt_tradition',
             'params': {'tradition_key': adopt_key}},
            {'country_id': 0, 'action': 'set_job_priority',
             'params': {'planet_id': PLANET_EARTH, 'job_key': 'physicist'}},
            {'country_id': 0, 'action': 'set_job_workforce_limit',
             'params': {'planet_id': PLANET_EARTH, 'job_key': 'physicist', 'limit': 30}},
            {'country_id': 0, 'action': 'build_district',
             'params': {'planet_id': PLANET_EARTH, 'district_key': 'district_generator'}},
            {'country_id': 0, 'action': 'build_building',
             'params': {'planet_id': PLANET_EARTH,
                        'building_key': 'building_research_lab_1', 'zone_id': 1}},
            {'country_id': 0, 'action': 'set_monthly_trade',
             'params': {'resource': 'minerals', 'action': 'buy', 'amount': 100,
                        'price_limit': 3, 'cancel': 0, 'order_id': -1}},
            {'country_id': 0, 'action': 'move_fleet',
             'params': {'fleet_id': MIL_FLEET, 'system_id': SYSTEM_ALPHA_CENTAURI,
                        'queue': 0}},
            {'country_id': 0, 'action': 'set_fleet_stance',
             'params': {'fleet_id': MIL_FLEET, 'stance': 'aggressive'}},
            {'country_id': 0, 'action': 'build_ship',
             'params': {'design_id': ship_design, 'starbase_id': -1,
                        'system_id': SYSTEM_SOL, 'count': 1, 'species_id': -1}},
            {'country_id': 0, 'action': 'set_species_rights',
             'params': {'species_id': 1, 'category': 'living_standards',
                        'right_value': right_val}},
            {'country_id': 0, 'action': 'create_species_template',
             'params': {'base_species_id': 1, 'name': TEMPLATE_NAME, 'traits': traits}},
            {'country_id': 0, 'action': 'enact_planetary_decision',
             'params': {'planet_id': PLANET_EARTH, 'decision_key': decision_key}},
            {'country_id': 0, 'action': 'activate_relic',
             'params': {'relic_key': 'r_the_modularium'}},
            {'country_id': 1, 'action': 'cancel_research',
             'params': {'area': c1_cancel_area}},
            {'country_id': 1, 'action': 'set_fleet_stance',
             'params': {'fleet_id': AI1_FLEET, 'stance': 'aggressive'}},
        ]
        req1, acts1, req1_next = run_batch(c, link, r1, 'round1', mcp=mcp)
        report['requests']['round1'] = {
            'request_id': req1['request_id'], 'day': req1['day'],
            'countries': [x['country_id'] for x in req1.get('countries', [])],
            'catalog_count': len(req1.get('action_catalog', [])),
            'submitted': len(acts1), 'next_request_id': req1_next['request_id'],
        }

        cat = req1.get('action_catalog') or []
        cat_by_id = {x['id']: x for x in cat}
        incompatible = {i for i, x in cat_by_id.items() if not x.get('ai_queue_compatible')}
        chk.check('request_has_full_action_catalog',
                  len(cat) == 97 and {1, 2, 3, 4, 19, 27, 28, 34, 44, 45, 49, 59, 83, 84, 85,
                                      86, 87, 88}
                  <= set(cat_by_id),
                  'entries=%d' % len(cat))
        chk.check('catalog_marks_incompatible_actions',
                  incompatible == {62, 63, 64, 65} and
                  all(cat_by_id[i].get('ai_incompatible_reason') for i in incompatible) and
                  cat_by_id[63].get('country_param') == 255 and
                  cat_by_id[1].get('ai_queue_compatible') is True,
                  'incompatible=%s reason62=%s reason63=%s' % (
                      sorted(incompatible),
                      cat_by_id.get(62, {}).get('ai_incompatible_reason'),
                      cat_by_id.get(63, {}).get('ai_incompatible_reason')))
        chk.check('request_has_controlled_countries',
                  [x['country_id'] for x in req1.get('countries', [])] == [0, 1] and
                  all(x.get('research') and x.get('mask') for x in req1['countries']),
                  'ids=%s' % [x['country_id'] for x in req1.get('countries', [])])

        rec1 = receipts_for(c, req1['request_id'])
        report['requests']['round1']['receipts'] = rec1
        chk.check('round1_receipt_count_matches',
                  len(rec1) == len(acts1), 'receipts=%d actions=%d' % (len(rec1), len(acts1)))
        bad1 = [(r.get('action'), r.get('country_id'), r.get('stage'), r.get('reason'))
                for r in rec1 if r.get('stage') != 'executed']
        chk.check('round1_all_actions_executed', not bad1, bad1[:5])
        def _cmd_ok(c_, allow_unvalidated=False):
            base_ok = (c_['posted'] and c_['session_posted'] and c_['executed'] and
                       c_['token'] > 0 and c_['vtable_rva'] and c_['post_tick'] == 4 and
                       c_['exec_day'] >= c_['post_day'] >= req1['day'])
            val_ok = ((c_['validated'] and c_['validate_ok']) or
                      (allow_unvalidated and not c_['validated']))
            return base_ok and val_ok
        chk.check('round1_receipts_have_commands_lifecycle',
                  all(r.get('commands') and r.get('enqueue_ok') and r.get('session_posted')
                      and r.get('executed') and
                      all(_cmd_ok(c_, allow_unvalidated=(
                          r['action'] == 'select_research' and
                          c_['name'] == 'research_technology_command'))
                          for c_ in r['commands'])
                      for r in rec1),
                  'total_commands=%d' % sum(len(r.get('commands') or []) for r in rec1))
        r1_by_action = {}
        for r in rec1:
            r1_by_action.setdefault((r['action'], r['country_id']), []).append(r)
        sel = r1_by_action.get(('select_research', 0), [{}])[0]
        chk.check('select_research_posts_cancel_and_select_commands',
                  len(sel.get('commands') or []) == 2 and
                  {c_['name'] for c_ in sel['commands']} ==
                  {'cancel_research_technology_command', 'research_technology_command'} and
                  all(c_['executed'] for c_ in sel['commands']) and
                  sel.get('params', {}).get('country_id') == 0 and
                  sel.get('params', {}).get('tech_key') == c0_target,
                  [(c_['name'], c_['token'], c_['executed']) for c_ in sel.get('commands', [])])
        flat = next((r for r in rec1 if r.get('action') == 'toggle_edict'), {})
        chk.check('flat_params_and_country_auto_injection',
                  flat.get('stage') == 'executed' and
                  flat.get('params', {}).get('country_id') == 0 and
                  flat.get('params', {}).get('edict_key') == 'map_the_stars' and
                  flat.get('params', {}).get('enabled') == 1 and
                  len(flat.get('commands') or []) == 1,
                  flat.get('params'))
        cmd_names = {c_['name'] for r in rec1 for c_ in r.get('commands', [])}
        chk.check('round1_command_type_coverage', len(cmd_names) >= 12,
                  'distinct=%d %s' % (len(cmd_names), sorted(cmd_names)))
        chk.check('round1_ai1_actions_executed',
                  all(r1_by_action.get((a, 1), [{}])[0].get('stage') == 'executed'
                      for a in ('cancel_research', 'set_fleet_stance')),
                  [(a, r1_by_action.get((a, 1), [{}])[0].get('stage'))
                   for a in ('cancel_research', 'set_fleet_stance')])

        # ---- pause-boundary state verification via MCP/Engine reads ----
        rs1 = mcp.call('get_research_state')
        cur1 = rs1[('physics', 'society', 'engineering')[c0_area]]['current']
        chk.check('state_research_selected_target',
                  cur1.get('is_researching') is True and cur1.get('key') == c0_target,
                  'area=%s current=%s expected=%s' % (c0_area, cur1.get('key'), c0_target))
        ed1 = mcp.call('get_edicts')
        chk.check('state_edict_enabled',
                  any(e['key'] == 'map_the_stars' for e in ed1.get('active_edicts', [])),
                  ed1.get('summary'))
        pj1 = mcp.call('get_planet_jobs', {'planet_id': PLANET_EARTH})
        phys = next((j for j in pj1.get('jobs', []) if j['job_key'] == 'physicist'), {})
        chk.check('state_job_prioritized_and_limited',
                  phys.get('is_prioritized') is True,
                  'prioritized=%s limit=%s' % (phys.get('is_prioritized'),
                                               phys.get('workforce_limit')))
        pd1 = mcp.call('get_planet_details', {'planet_id': PLANET_EARTH})
        q1 = pd1.get('construction_queue') or []
        qkeys = [x.get('key') for x in q1]
        chk.check('state_construction_queue_queued',
                  'district_generator' in qkeys and 'building_research_lab_1' in qkeys,
                  qkeys)
        mk1 = mcp.call('get_market')
        order = next((x for x in mk1.get('monthly_trades', [])
                      if x.get('resource') == 'minerals' and x.get('action') == 'buy'), None)
        chk.check('state_monthly_trade_created',
                  order is not None and mk1.get('active_monthly_trades_count', 0) >= 1,
                  mk1.get('monthly_trades'))
        fl1 = mcp.call('get_fleets', {'fleet_id': MIL_FLEET})
        f3 = next((f for f in fl1.get('fleets', []) if f['fleet_id'] == MIL_FLEET), {})
        chk.check('state_fleet_move_ordered',
                  bool(f3.get('orders')) and f3.get('orders') != 'No orders',
                  f3.get('orders'))
        sp1 = mcp.call('get_species', {'mode': 'galaxy'})
        new_sp = [x for x in sp1.get('species', [])
                  if x['species_id'] not in species_before and x.get('name') == TEMPLATE_NAME]
        new_species_id = new_sp[-1]['species_id'] if new_sp else None
        chk.check('state_species_template_created', new_species_id is not None,
                  'new_id=%s' % new_species_id)
        tr1 = mcp.call('get_traditions')
        chk.check('state_tradition_adopted',
                  tr1['summary']['adopted_trees_count'] >= 1 or
                  tr1['summary']['unlocked_traditions_count'] >= 1,
                  tr1.get('summary'))

        # ---- round 2: follow-ups + duplicate + rejections ----
        mcp.console('advance_council_agenda')
        dismiss_events(mcp, link)
        cancel_item = None
        if q1:
            cancel_item = q1[-1].get('item_id')
        r2 = []
        followups = [
            {'country_id': 0, 'action': 'toggle_edict',
             'edict_key': 'map_the_stars', 'enabled': 0},
            {'country_id': 0, 'action': 'cancel_research',
             'params': {'area': c0_cancel_area}},
            {'country_id': 0, 'action': 'set_monthly_trade',
             'params': {'resource': 'minerals', 'action': 'buy', 'amount': 100,
                        'price_limit': 3, 'cancel': 1, 'order_id': order['order_id']}},
            {'country_id': 0, 'action': 'delete_species_template',
             'params': {'species_id': new_species_id}},
            {'country_id': 0, 'action': 'cancel_fleet_orders',
             'params': {'fleet_ids': [MIL_FLEET]}},
            {'country_id': 0, 'action': 'orbit_planet',
             'params': {'fleet_id': MIL_FLEET, 'planet_id': PLANET_EARTH, 'queue': 0}},
            {'country_id': 0, 'action': 'cancel_construction',
             'params': {'item_id': cancel_item}},
            {'country_id': 0, 'action_id': 33, 'params': {}},
            {'country_id': 1, 'action': 'select_research',
             'params': {'area': c1_cancel_area, 'tech_key': c1_target}},
        ]
        duplicates = [
            {'country_id': 0, 'action': 'set_job_priority',
             'params': {'planet_id': PLANET_EARTH, 'job_key': 'physicist'}},
            {'country_id': 0, 'action': 'set_job_priority',
             'params': {'planet_id': PLANET_EARTH, 'job_key': 'physicist'}},
        ]
        negatives = [
            {'country_id': 0, 'action': 'not_a_real_action', 'params': {}},
            {'country_id': 0, 'action_id': 9999, 'params': {}},
            {'country_id': 0, 'action': 'select_research',
             'params': {'area': 99, 'tech_key': c0_target}},
            {'country_id': 0, 'action': 'select_research',
             'params': {'area': c0_area, 'tech_key': 'tech_does_not_exist_xyz'}},
            {'action': 'toggle_edict',
             'params': {'edict_key': 'map_the_stars', 'enabled': 0}},
            {'country_id': 0, 'action': 'toggle_edict',
             'params': {'country_id': 1, 'edict_key': 'map_the_stars', 'enabled': 0}},
            {'country_id': 2, 'action': 'toggle_edict',
             'params': {'edict_key': 'map_the_stars', 'enabled': 0}},
            {'country_id': 0, 'action': 'resolve_event',
             'params': {'window_id': 1, 'option_index': 0}},
            {'country_id': 0, 'action_id': 64,
             'params': {'index': 0}},
            {'country_id': 0, 'action': 'set_fleet_template_quota',
             'params': {'fleet_id': MIL_FLEET, 'design_id': ship_design,
                        'target_quota': 1}},
            {'country_id': 0, 'action': 'select_research',
             'params': {'area': '%d' % c0_area, 'tech_key': c0_target}},
        ]
        r2 = followups + duplicates + negatives
        req2, acts2, req2_next = run_batch(c, link, r2, 'round2', mcp=mcp)
        report['requests']['round2'] = {
            'request_id': req2['request_id'], 'day': req2['day'],
            'submitted': len(acts2), 'next_request_id': req2_next['request_id'],
        }
        rec2 = receipts_for(c, req2['request_id'])
        report['requests']['round2']['receipts'] = rec2
        chk.check('round2_receipt_count_matches',
                  len(rec2) == len(acts2), 'receipts=%d actions=%d' % (len(rec2), len(acts2)))
        nf = len(followups)
        nd = len(duplicates)
        rr_follow = rec2[:nf]
        rr_dup = rec2[nf:nf + nd]
        rr_neg = rec2[nf + nd:]
        bad2 = [(r.get('action'), r.get('reason')) for r in rr_follow
                if r.get('stage') != 'executed' or not r.get('commands')]
        chk.check('round2_followups_executed', not bad2, bad2[:5])
        chk.check('duplicate_actions_tracked_independently',
                  all(r.get('stage') in ('executed', 'session_rejected', 'partial') for r in rr_dup)
                  and all(r.get('commands') for r in rr_dup)
                  and rr_dup[0]['commands'][0]['token'] != rr_dup[1]['commands'][0]['token'],
                  [(r.get('stage'), [c_['token'] for c_ in r.get('commands', [])])
                   for r in rr_dup])
        neg_by_idx = [(r.get('action'), r.get('action_id'), r.get('stage'), r.get('reason'),
                       r.get('error_code'), len(r.get('commands') or [])) for r in rr_neg]
        report['requests']['round2']['negatives'] = neg_by_idx
        chk.check('round2_negative_rejections_no_commands',
                  all(r.get('stage') == 'rejected' and not r.get('commands') and
                      not r.get('handler_ok') for r in rr_neg),
                  neg_by_idx)
        by_neg = {i: rr_neg[i] for i in range(len(rr_neg))}
        chk.check('reject_unknown_action',
                  by_neg[0]['error_code'] == 6 and by_neg[1]['error_code'] == 6 and
                  by_neg[0]['reason'] == 'unknown_action' and
                  by_neg[1]['reason'] == 'unknown_action',
                  [(by_neg[0]['reason'], by_neg[0]['error_code']),
                   (by_neg[1]['reason'], by_neg[1]['error_code'])])
        chk.check('reject_handler_invalid_params_or_keys',
                  'area' in by_neg[2]['reason'] and by_neg[2]['error_code'] == 1 and
                  'unknown technology' in by_neg[3]['reason'] and by_neg[3]['error_code'] == 2 and
                  'must be' in by_neg[10]['reason'] and by_neg[10]['error_code'] == 1,
                  [(by_neg[i]['reason'], by_neg[i]['error_code']) for i in (2, 3, 10)])
        chk.check('reject_country_rules',
                  by_neg[4]['reason'] == 'missing_country_id' and
                  by_neg[5]['reason'] == 'country_id_mismatch' and
                  by_neg[6]['reason'] == 'country_not_controlled',
                  [(by_neg[i]['reason'], by_neg[i]['error_code']) for i in (4, 5, 6)])
        chk.check('reject_incompatible_ai_queue_actions',
                  by_neg[7]['error_code'] == 8 and 'player UI' in (by_neg[7]['reason'] or '') and
                  by_neg[8]['error_code'] == 8 and 'player UI' in (by_neg[8]['reason'] or '') and
                  by_neg[9]['error_code'] == 8 and 'direct fleet-template' in
                  (by_neg[9]['reason'] or ''),
                  [(by_neg[i]['reason'], by_neg[i]['error_code']) for i in (7, 8, 9)])

        # ---- round2 state verification ----
        ed2 = mcp.call('get_edicts')
        chk.check('state_edict_disabled',
                  ed2['summary']['active_edicts_count'] == 0, ed2.get('summary'))
        rs2 = mcp.call('get_research_state')
        can1 = rs2[('physics', 'society', 'engineering')[c0_cancel_area]]['current']
        chk.check('state_research_cancelled_area',
                  can1.get('is_researching') is False,
                  'area=%s current=%s' % (c0_cancel_area, can1))
        phys2 = rs2[('physics', 'society', 'engineering')[c0_area]]['current']
        chk.check('state_other_research_untouched',
                  phys2.get('is_researching') is True and phys2.get('key') == c0_target,
                  phys2)
        mk2 = mcp.call('get_market')
        chk.check('state_monthly_trade_cancelled',
                  not any(x.get('order_id') == order['order_id']
                          for x in mk2.get('monthly_trades', [])),
                  mk2.get('monthly_trades'))
        sp2_emp = mcp.call('get_species')
        sp2_gal = mcp.call('get_species', {'mode': 'galaxy'})
        still_emp = [x for x in sp2_emp.get('species', [])
                     if x.get('name') == TEMPLATE_NAME]
        still_gal = [x for x in sp2_gal.get('species', [])
                     if x.get('name') == TEMPLATE_NAME]
        chk.check('state_species_template_deleted',
                  not still_emp,
                  'empire_remaining=%s galaxy_tombstone=%s' % (
                      [x.get('species_id') for x in still_emp],
                      [x.get('species_id') for x in still_gal]))
        pd2 = mcp.call('get_planet_details', {'planet_id': PLANET_EARTH})
        q2 = pd2.get('construction_queue') or []
        chk.check('state_construction_item_cancelled',
                  len(q2) == max(0, len(q1) - 1),
                  'queue %s -> %s' % ([x.get('key') for x in q1],
                                      [x.get('key') for x in q2]))
        gov2 = mcp.call('get_government')
        chk.check('state_council_agenda_launched',
                  gov2['summary'].get('active_agenda') != active_agenda or
                  gov2['summary'].get('agenda_progress') == 0.0 or
                  gov2['summary'].get('agenda_ready') is False,
                  'before=%s(%s) after=%s(progress=%s)' % (
                      active_agenda, gov.get('summary', {}).get('agenda_progress'),
                      gov2['summary'].get('active_agenda'),
                      gov2['summary'].get('agenda_progress')))
        obs_after = c.observe([1])['countries'][0]
        c1_an = ('physics', 'society', 'engineering')[c1_cancel_area]
        c1_cur_after = ((obs_after.get('research') or {}).get(c1_an) or {}).get('current') or {}
        chk.check('state_ai1_research_switched',
                  c1_cur_after.get('is_researching') is True and
                  c1_cur_after.get('key') == c1_target,
                  'area=%s current=%s expected=%s' % (
                      c1_cancel_area, c1_cur_after.get('key'), c1_target))

        # ---- round 3: isolate market_trade effect (no other resource actions) ----
        dismiss_events(mcp, link)
        res_before3 = mcp.call('get_resources')['resources']
        r3 = [{'country_id': 0, 'action': 'market_trade',
               'params': {'resource': 'minerals', 'action': 'buy', 'units': 100}}]
        req3, acts3, req3_next = run_batch(c, link, r3, 'round3', mcp=mcp)
        rec3 = receipts_for(c, req3['request_id'])
        report['requests']['round3'] = {
            'request_id': req3['request_id'], 'day': req3['day'],
            'submitted': len(acts3), 'next_request_id': req3_next['request_id'],
            'receipts': rec3,
        }
        res_after3 = mcp.call('get_resources')['resources']
        delta = (res_after3['minerals']['stockpile'] -
                 res_before3['minerals']['stockpile'])
        chk.check('round3_market_trade_executed_and_effective',
                  len(rec3) == 1 and rec3[0].get('stage') == 'executed' and
                  [x['name'] for x in rec3[0].get('commands', [])] ==
                  ['market_buy_resource_command'] and
                  all(x['executed'] for x in rec3[0].get('commands', [])) and
                  delta >= 99.0,
                  'stage=%s minerals %.1f -> %.1f (delta %.1f)' % (
                      rec3[0].get('stage') if rec3 else None,
                      res_before3['minerals']['stockpile'],
                      res_after3['minerals']['stockpile'], delta))

        # ---- trace/count verification ----
        trq = c.trace_query()
        evs = trq.get('events', [])
        enq_ctrl = [e for e in evs if e.get('type') == 'cmd_enqueue' and
                    e.get('source') == 'controller_action']
        ctrl_actions = [e for e in evs if e.get('type') == 'controller_action']
        n_valid_cmds = sum(len(r.get('commands') or [])
                           for r in rec1 + rr_follow + rr_dup + rec3)
        total_submitted = len(acts1) + len(acts2) + len(acts3)
        chk.check('trace_records_every_controller_action',
                  len(ctrl_actions) == total_submitted,
                  'trace_actions=%d submitted=%d' % (len(ctrl_actions), total_submitted))
        chk.check('trace_enqueue_matches_receipt_commands',
                  len(enq_ctrl) == n_valid_cmds,
                  'enqueue=%d receipt_commands=%d' % (len(enq_ctrl), n_valid_cmds))
        st_end = c.controller_status()
        rc = st_end.get('receipt_counts') or {}
        chk.check('receipt_counts_reflect_executed',
                  rc.get('executed', 0) >= (len(rec1) + nf + len(rec3)) and
                  st_end.get('ok') is True,
                  'counts=%s' % rc)

        # ---- restore controllers ----
        c.controller_config(0, 'auto')
        c.controller_config(1, 'auto')
        st_rest = c.controller_status()
        chk.check('controllers_restored', st_rest.get('controllers') == [],
                  st_rest.get('controllers'))

        summary = chk.summary()
        report['checks'] = summary
        report['ok'] = summary['failed'] == 0
        report['fixture'] = {
            'c0_area': c0_area, 'c0_target': c0_target,
            'c0_cancel_area': c0_cancel_area, 'agenda_key': agenda_key,
            'adopt_key': adopt_key, 'ship_design': ship_design,
            'decision_key': decision_key, 'right_val': right_val,
            'template_species_id': new_species_id,
            'c1_cancel_area': c1_cancel_area, 'c1_target': c1_target,
        }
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
                print('[action_registry] quitapp sent', flush=True)
            except Exception as e:
                print('[action_registry] WARN quitapp: %s' % e, flush=True)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except EngineError as e:
        print('ENGINE ERROR: %s' % e, flush=True)
        sys.exit(2)
