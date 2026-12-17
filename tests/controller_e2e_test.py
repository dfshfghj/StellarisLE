#!/usr/bin/env python3
"""Controller integration/verification test against a running game.

Verifies dynamic scheduling trace, unified control ownership (player + non-player),
external rule policy loop, dynamic observation/mask, native duplicate suppression,
batched command submission + execution receipts, Engine API path differences, pause/speed,
task continuation, restore-to-native and stability/performance. No sleep-based sync.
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

from rl.engine_client import EngineClient, EngineError  # noqa: E402
from rl.rule_policy import RuleResearchPolicy, start_policy_thread  # noqa: E402
from linux_mcp.game_link import GameLink  # noqa: E402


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


class ReqLog:
    def __init__(self):
        self.cv = threading.Condition()
        self.rows = []

    def on_request(self, req, actions, sub, stats):
        row = {
            't': time.perf_counter(),
            'request_id': req.get('request_id'),
            'day': req.get('day'),
            'tick_counter': req.get('tick_counter'),
            'countries': [c.get('country_id') for c in req.get('countries', [])],
            'country_obs': req.get('countries', []),
            'actions': actions,
            'submit': sub,
        }
        with self.cv:
            self.rows.append(row)
            self.cv.notify_all()

    def wait(self, pred, timeout):
        end = time.monotonic() + timeout
        with self.cv:
            while not pred() and time.monotonic() < end:
                self.cv.wait(min(0.25, max(0.01, end - time.monotonic())))
            return pred()


def poll_wait(pred, timeout, interval=0.03):
    end = time.monotonic() + timeout
    ev = threading.Event()
    while time.monotonic() < end:
        if pred():
            return True
        ev.wait(interval)
    return bool(pred())


def read_player_research_progress(link):
    c = link.country().get('country')
    if not c:
        return {}
    tb = int(c, 16) + 0x15E0
    out = {}
    for area in range(3):
        q = int.from_bytes(link.read_bytes(tb + 0x50 + area * 0x18, 8), 'little')
        cnt = int.from_bytes(link.read_bytes(tb + 0x5C + area * 0x18, 4), 'little')
        key, prog = None, 0
        if q > 0x10000 and cnt > 0:
            tech = int.from_bytes(link.read_bytes(q + 0x18, 8), 'little')
            if tech > 0x10000:
                key = link._string(tech + 0x20)
                prog = int.from_bytes(link.read_bytes(q + 0x10, 8), 'little') / 100000.0
        out[area] = {'key': key, 'progress': prog}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=40)
    ap.add_argument('--timeout', type=float, default=240.0)
    ap.add_argument('--report', default=os.path.join(ROOT, 'out', 'controller_report.json'))
    args = ap.parse_args()

    chk = Checks()
    c = EngineClient(timeout=30.0)
    link = GameLink()
    report = {'days_requested': args.days, 'stages': {}}

    st = c.controller_status()
    chk.check('hooks_installed_12', st.get('hooks_ok') == 12,
              'hooks=%s/%s' % (st.get('hooks_ok'), st.get('hooks_total')))
    chk.check('in_game', st.get('in_game') is True, 'day=%s' % st.get('day'))
    start_day = int(st['day'])

    # Clean trace and enable it; configure a generous policy response deadline.
    c.controller_config(trace=True, clear_trace=True, timeout_ms=3000)
    st = c.controller_status()
    chk.check('trace_enabled', st.get('trace_enabled') is True and st.get('trace_count') == 0)

    # ---- paused state: no AI rounds / ProcessAI calls ----
    link.set_paused(True)
    link.set_speed(1)
    ft0 = c.controller_status()['frame_tick']
    chk.check('paused_frame_clock_advances',
              poll_wait(lambda: c.controller_status()['frame_tick'] >= ft0 + 5, 6.0),
              'frame_tick %s -> %s' % (ft0, c.controller_status()['frame_tick']))
    paused_ev = c.trace_query()
    paused_types = [e['type'] for e in paused_ev.get('events', [])]
    chk.check('paused_no_process_ai',
              'process_ai_enter' not in paused_types and 'ai_round_begin' not in paused_types,
              'trace_count=%s' % len(paused_types))
    day_paused = c.controller_status()['day']

    # ---- initial observation + existing research progress ----
    obs0 = c.observe([0, 1, 2])
    chk.check('observe_ok', obs0.get('ok') is True and len(obs0.get('countries', [])) == 3)
    mask0 = c.query_mask(0)
    chk.check('query_mask_ok', mask0.get('ok') is True and
              'legal_actions' in (mask0.get('mask') or {}))
    prog_before = read_player_research_progress(link)

    # ---- start external policy loop, configure player(0)+nonplayer(1) ----
    stop = threading.Event()
    reqlog = ReqLog()
    policy = RuleResearchPolicy(clear_one_if_full=True, inject_error_once=True)
    th, box = start_policy_thread(stop, policy=policy, poll_ms=200,
                                  on_request=reqlog.on_request)
    r0 = c.controller_config(0, 'external', ['research'])
    r1 = c.controller_config(1, 'external', ['research'])
    chk.check('controller_config_player_and_ai',
              r0.get('ok') and r1.get('ok') and r0.get('mode') == 'external',
              'player=%s ai=%s' % (r0.get('mode'), r1.get('mode')))

    # ---- unpause at speed 1, measure intervals ----
    link.set_speed(1)
    link.set_paused(False)
    t1_start = time.perf_counter()
    chk.check('speed1_requests', reqlog.wait(lambda: len(reqlog.rows) >= 3, 30.0),
              'requests=%d' % len(reqlog.rows))
    s1_rows = reqlog.rows[:3]
    s1_avg = (s1_rows[-1]['t'] - s1_rows[1]['t']) / 2.0 if len(s1_rows) >= 3 else 0.0
    speed1_day_advance = s1_rows[-1]['day'] - s1_rows[0]['day'] if s1_rows else 0

    link.set_speed(5)
    chk.check('speed5_requests', reqlog.wait(lambda: len(reqlog.rows) >= 8, 30.0),
              'requests=%d' % len(reqlog.rows))
    s5_rows = reqlog.rows[4:8]
    s5_avg = ((s5_rows[-1]['t'] - s5_rows[0]['t']) / (len(s5_rows) - 1)
              if len(s5_rows) >= 2 else 0.0)

    # ---- existing Engine API synchronous action path (is_ai=false) on country 2 ----
    obs2 = c.observe([2])
    c2 = obs2['countries'][0]
    eng_area = None
    for an in ('physics', 'society', 'engineering'):
        ao = c2['research'].get(an)
        if ao and ao['current'].get('is_researching'):
            eng_area = int(ao['area'])
            break
    eng_act = None
    if eng_area is not None:
        eng_act = c.cancel_research(2, eng_area)
        chk.check('engine_api_cancel_research', eng_act.get('ok') is True,
                  'country=2 area=%s %s' % (eng_area, eng_act.get('message')))
    else:
        chk.check('engine_api_cancel_research', False, 'country 2 has no active research')

    # ---- wait for target number of game days (policy requests fire each AI day) ----
    target_day = start_day + args.days
    t_run_start = time.perf_counter()
    reached = reqlog.wait(lambda: reqlog.rows and reqlog.rows[-1]['day'] >= target_day,
                          args.timeout)
    t_run_end = time.perf_counter()
    chk.check('reached_target_days', reached,
              'day=%s target=%s requests=%d' % (
                  reqlog.rows[-1]['day'] if reqlog.rows else None, target_day, len(reqlog.rows)))
    link.set_paused(True)
    poll_wait(lambda: not c.controller_status().get('pending_request'), 2.0)
    stop.set()
    th.join(5.0)
    stats = box.get('stats', {})
    report['stages']['run'] = {
        'start_day': start_day, 'target_day': target_day,
        'requests': len(reqlog.rows), 'stats': stats,
        'speed1_avg_interval_s': s1_avg, 'speed5_avg_interval_s': s5_avg,
        'speed1_days_advanced': speed1_day_advance,
        'wall_seconds': t_run_end - t_run_start,
    }

    # ---- pause / speed checks ----
    chk.check('speed5_faster_than_speed1',
              s1_avg > 0 and s5_avg > 0 and s5_avg < s1_avg * 0.9,
              'speed1_avg=%.4fs speed5_avg=%.4fs' % (s1_avg, s5_avg))
    st_after = c.controller_status()
    chk.check('ended_paused', st_after.get('paused') is True)
    chk.check('no_policy_timeouts', st_after.get('timeouts_total') == 0,
              'timeouts=%s' % st_after.get('timeouts_total'))

    # ---- receipts / batch execution ----
    rc = c.controller_receipts()
    receipts = rc.get('receipts', [])
    report['receipts'] = receipts
    executed = [r for r in receipts if r.get('stage') == 'executed']
    chk.check('receipts_executed_both_countries',
              any(r['country_id'] == 0 for r in executed) and
              any(r['country_id'] == 1 for r in executed),
              'executed=%d total=%d' % (len(executed), len(receipts)))
    sel_exec = [r for r in executed if r['action'] == 'select_research']
    chk.check('select_research_receipts',
              any(r['country_id'] == 0 for r in sel_exec) and
              any(r['country_id'] == 1 for r in sel_exec),
              'select_executed=%d' % len(sel_exec))
    chk.check('all_receipts_have_enqueue_and_post',
              all(r.get('enqueue_ok') and r.get('session_posted') for r in executed))
    rejected = [r for r in receipts if r.get('stage') == 'rejected']
    chk.check('rejected_action_receipt_has_reason',
              any('area' in (r.get('reason') or '') for r in rejected),
              [(r['id'], r['reason']) for r in rejected[:3]])
    chk.check('execution_receipt_has_day_tick',
              all(r.get('exec_day', 0) >= r.get('post_day', 0) > 0 and
                  r.get('post_tick') == 4 for r in executed),
              [(r['id'], r['post_day'], r['post_tick'], r['exec_day'], r['exec_tick'])
               for r in executed[:4]])

    # Verify research state matches executed select actions
    obs_after = c.observe([0, 1])
    obs_by_cid = {x['country_id']: x for x in obs_after['countries']}
    match_actions = []
    for r in sel_exec:
        co = obs_by_cid.get(r['country_id'], {})
        area = r['params']['area']
        an = ('physics', 'society', 'engineering')[area]
        ao = (co.get('research') or {}).get(an) or {}
        cur = ao.get('current') or {}
        match_actions.append(cur.get('key') == r['params']['tech_key'])
    chk.check('research_state_matches_select_receipts',
              bool(match_actions) and all(match_actions),
              'matched=%s' % match_actions)

    # ---- trace analysis ----
    tr = c.trace_query()
    evs = tr.get('events', [])
    by_type = {}
    for e in evs:
        by_type.setdefault(e['type'], []).append(e)
    report['trace_counts'] = {k: len(v) for k, v in by_type.items()}

    pai = by_type.get('process_ai_enter', [])
    ai_days = [e['day'] for e in pai]
    chk.check('process_ai_once_per_day_at_tick4',
              len(ai_days) >= 1 and all(e['tick_counter'] == 4 for e in pai) and
              all(b - a == 1 for a, b in zip(ai_days, ai_days[1:])),
              'events=%d days=%s..%s' % (len(pai), ai_days[:2], ai_days[-2:]))

    rb = by_type.get('ai_round_begin', [])
    chk.check('update_list_contains_player_and_ai',
              bool(rb) and all(0 in e['country_ids'] and 1 in e['country_ids'] for e in rb) and
              all(e['count'] >= 2 for e in rb),
              'rounds=%d first_count=%s' % (len(rb), rb[0]['count'] if rb else None))

    aiu = by_type.get('ai_update', [])
    p_up = [e for e in aiu if e['country_id'] == 0]
    chk.check('player_in_update_parallel_gated',
              len(p_up) >= 1 and all(e['in_update_list'] and
                                       e['gate_probe'] == 'human_flag_cheat73_off' and
                                       e['counters_changed'] is False for e in p_up),
              'events=%d gate=%s' % (len(p_up), p_up[0]['gate_probe'] if p_up else None))
    chk.check('player_no_caicore_cadence',
              not any(e['country_id'] == 0 for t in (
                  'cadence_daily', 'cadence_weekly', 'cadence_monthly', 'cadence_yearly')
                  for e in by_type.get(t, [])),
              'cadence events for player should be 0')
    ai1 = [e for e in aiu if e['country_id'] == 1]
    chk.check('nonplayer_passes_gate_counters_advance',
              len(ai1) >= 1 and all(e['gate_probe'] == 'passed_to_caicore' and
                                     e['counters_changed'] is True for e in ai1),
              'events=%d gates=%s' % (len(ai1), {e['gate_probe'] for e in ai1}))
    # counters decrement/reset pattern and continuity across days
    ok_counter = True
    detail_counter = ''
    for e in ai1:
        for k, reset in (('weekly', 7), ('monthly', 30), ('yearly', 360)):
            before = e[k + '_counter_before']
            after = e[k + '_counter_after']
            expect = reset if before <= 1 else before - 1
            if before >= 1 and after != expect:
                ok_counter = False
                detail_counter = '%s day %s: %s->%s expect %s' % (
                    k, e['day'], before, after, expect)
                break
        if not ok_counter:
            break
    chk.check('counters_decrement_and_reset', ok_counter, detail_counter)
    ai1_by_day = sorted(ai1, key=lambda e: (e['day'], e['seq']))
    cont = all(ai1_by_day[i]['weekly_counter_after'] ==
               ai1_by_day[i + 1]['weekly_counter_before'] for i in range(len(ai1_by_day) - 1))
    chk.check('counter_continuity_across_days', cont,
              'days=%d' % len(ai1_by_day))

    cw = [e for e in by_type.get('cadence_weekly', []) if e['country_id'] == 1]
    cm = [e for e in by_type.get('cadence_monthly', []) if e['country_id'] == 1]
    cy = [e for e in by_type.get('cadence_yearly', []) if e['country_id'] == 1]
    chk.check('weekly_monthly_yearly_cadence_fired',
              len(cw) >= 1 + max(0, (args.days - 1) // 7) and
              len(cm) >= 1 + max(0, (args.days - 1) // 30) and
              (len(cy) >= 2 if args.days >= 361 else len(cy) >= 1),
              'weekly=%d monthly=%d yearly=%d days=%d' % (
                  len(cw), len(cm), len(cy), args.days))

    # duplicate native research suppression for externally-controlled AI
    us = [e for e in by_type.get('unlock_suppressed', []) if e['country_id'] == 1]
    un1 = [e for e in by_type.get('unlock_native', []) if e['country_id'] == 1]
    un2 = [e for e in by_type.get('unlock_native', []) if e['country_id'] == 2]
    chk.check('native_research_suppressed_for_controlled_ai',
              len(us) >= 1 and len(un1) == 0,
              'suppressed=%d native_for_cid1=%d' % (len(us), len(un1)))
    chk.check('uncontrolled_ai_native_research_still_runs', len(un2) >= 1,
              'native_for_cid2=%d' % len(un2))
    enq_res_cid1 = [e for e in by_type.get('cmd_enqueue', [])
                    if e['country_id'] == 1 and str(e.get('vtable_rva')) == '0x5220748']
    ctrl_sel_cid1 = [r for r in receipts if r['country_id'] == 1 and
                     r['action'] == 'select_research' and r.get('enqueue_ok')]
    chk.check('no_extra_native_research_commands_for_controlled_ai',
              len(enq_res_cid1) == len(ctrl_sel_cid1),
              'enqueue_select_cid1=%d controller_select_receipts=%d' % (
                  len(enq_res_cid1), len(ctrl_sel_cid1)))

    # ordering of one controller decision round
    reqs_ev = by_type.get('controller_request', [])
    chk.check('controller_request_events', len(reqs_ev) == len(reqlog.rows),
              'trace=%d log=%d' % (len(reqs_ev), len(reqlog.rows)))
    rq1 = next((e for e in reqs_ev if e.get('request_id') == 1), None)
    re1 = next((e for e in by_type.get('ai_round_end', [])
                if rq1 and e['day'] == rq1['day']), None)
    enq_ctrl = [e for e in by_type.get('cmd_enqueue', [])
                if rq1 and e['day'] == rq1['day'] and e['country_id'] in (0, 1) and
                str(e.get('vtable_rva')) in ('0x5220818', '0x5220748')]
    fl0 = next((e for e in by_type.get('cmd_flush', [])
                if rq1 and e['day'] == rq1['day'] and e['country_id'] == 0), None)
    post_ai = [e for e in by_type.get('cmd_post', [])
               if rq1 and e['day'] == rq1['day'] and e.get('is_ai') and
               e.get('flag16') == 1 and str(e.get('vtable_rva')) == '0x5220818']
    exec_ai = [e for e in by_type.get('cmd_exec', [])
               if rq1 and e['day'] == rq1['day'] and e.get('flag16') == 1 and
               str(e.get('vtable_rva')) == '0x5220818']
    order_ok = bool(rq1 and re1 and enq_ctrl and fl0 and post_ai and exec_ai)
    if order_ok:
        last_aiu = max((e['seq'] for e in aiu if e['day'] == rq1['day']), default=0)
        order_ok = (last_aiu < re1['seq'] < rq1['seq'] <
                    min(e['seq'] for e in enq_ctrl) < fl0['seq'] <
                    min(e['seq'] for e in post_ai) < min(e['seq'] for e in exec_ai))
    chk.check('round_order_workers_then_controller_then_flush_post_exec',
              order_ok,
              'rq=%s round_end=%s enq=%s flush=%s post=%s exec=%s' % (
                  rq1 and rq1['seq'], re1 and re1['seq'],
                  [e['seq'] for e in enq_ctrl][:2], fl0 and fl0['seq'],
                  [e['seq'] for e in post_ai][:2], [e['seq'] for e in exec_ai][:2]))

    allow_global = all(e.get('allow_global') == 0 for e in reqs_ev)
    allow_post = all(e.get('allow_post') == 0 for e in reqs_ev)
    allow_player_vals = sorted({e.get('allow_player') for e in reqs_ev})
    chk.check('boundary_global_flags_restricted',
              allow_global and allow_post and 0 in allow_player_vals,
              'allow_global0=%s allow_post0=%s allow_player_values=%s' % (
                  allow_global, allow_post, allow_player_vals))

    # existing Engine API path (is_ai=false, flag16=0) observed in trace
    if eng_act and eng_act.get('ok'):
        ep = [e for e in by_type.get('cmd_post', [])
              if not e.get('is_ai') and e.get('flag16') == 0 and
              str(e.get('vtable_rva')) == '0x5220818']
        ee = [e for e in by_type.get('cmd_exec', [])
              if e.get('flag16') == 0 and str(e.get('vtable_rva')) == '0x5220818']
        chk.check('engine_api_command_path_differs',
                  bool(ep) and bool(ee) and min(e['seq'] for e in ep) < max(e['seq'] for e in ee),
                  'posts=%d execs=%d' % (len(ep), len(ee)))
    else:
        chk.check('engine_api_command_path_differs', False, 'engine action not executed')

    # observation & mask consistency in requests
    mask_ok = True
    mask_detail = ''
    for row in reqlog.rows:
        for co in row['country_obs']:
            mask = co.get('mask') or {}
            research = co.get('research') or {}
            legal = mask.get('legal_actions') or []
            for an in ('physics', 'society', 'engineering'):
                ao = research.get(an) or {}
                cur = ao.get('current') or {}
                area = int(ao.get('area', -1))
                if cur.get('is_researching'):
                    if not any(a.get('action') == 'cancel_research' and a.get('area') == area
                               for a in legal):
                        mask_ok = False
                        mask_detail = 'missing cancel legal area %s' % area
                else:
                    if not any(a.get('action') == 'select_research' and a.get('area') == area
                               for a in legal):
                        mask_ok = False
                        mask_detail = 'missing select legal area %s' % area
            if not mask_ok:
                break
        if not mask_ok:
            break
    chk.check('dynamic_action_mask_consistent_with_observation', mask_ok, mask_detail)

    # existing research progress continuation (player, untouched area)
    prog_after = read_player_research_progress(link)
    cont_areas = []
    for area in range(3):
        b = prog_before.get(area, {})
        a = prog_after.get(area, {})
        if b.get('key') and a.get('key') == b.get('key'):
            cont_areas.append((area, b['key'], round(a['progress'] - b['progress'], 4)))
    chk.check('existing_research_tasks_continue',
              any(delta > 0 for _, _, delta in cont_areas),
              'continued=%s' % cont_areas)

    # ---- restore native/human and verify no controller requests + native resumes ----
    last_seq = max((e['seq'] for e in evs), default=0)
    restore_day = c.controller_status()['day']
    req_before_restore = c.controller_status()['requests_total']
    c.controller_config(0, 'auto')
    c.controller_config(1, 'auto')
    st_cfg = c.controller_status()
    chk.check('controller_configs_removed', st_cfg.get('controllers') == [],
              str(st_cfg.get('controllers')))
    link.set_speed(5)
    link.set_paused(False)
    reached2 = poll_wait(lambda: c.controller_status()['day'] >= restore_day + 2, 20.0)
    link.set_paused(True)
    st_rest = c.controller_status()
    chk.check('restore_days_advanced', reached2,
              'day %s -> %s' % (restore_day, st_rest['day']))
    chk.check('restore_stops_controller_requests',
              st_rest.get('requests_total') == req_before_restore,
              'before=%s after=%s' % (req_before_restore, st_rest.get('requests_total')))
    tr2 = c.trace_query()
    new_evs = [e for e in tr2.get('events', []) if e['seq'] > last_seq]
    new_un1 = [e for e in new_evs if e['type'] == 'unlock_native' and e['country_id'] == 1]
    new_ctrl = [e for e in new_evs if e['type'] == 'controller_request']
    chk.check('native_ai_resumes_after_restore',
              len(new_un1) >= 1 and len(new_ctrl) == 0,
              'unlock_native_cid1=%d controller_requests=%d' % (len(new_un1), len(new_ctrl)))
    report['stages']['restore'] = {
        'restore_day': restore_day, 'day_after': st_rest['day'],
        'new_unlock_native_cid1': len(new_un1), 'new_controller_requests': len(new_ctrl),
    }

    # ---- performance summary (controller active) ----
    days_done = (reqlog.rows[-1]['day'] - start_day) if reqlog.rows else 0
    wall = max(1e-6, t_run_end - t_run_start)
    report['stages']['performance'] = {
        'days_done': days_done, 'wall_seconds': round(wall, 3),
        'days_per_second': round(days_done / wall, 2),
        'requests': len(reqlog.rows),
        'actions_submitted': sum(len(r['actions']) for r in reqlog.rows),
        'trace_events': len(evs),
    }
    chk.check('stable_long_run', st_rest.get('ok') is True and st_rest.get('hooks_ok') == 12,
              'days=%d req=%d actions=%d trace=%d' % (
                  days_done, len(reqlog.rows),
                  sum(len(r['actions']) for r in reqlog.rows), len(evs)))
    # logical controller modes are all accepted (human/native/external/hybrid)
    modes_ok = True
    for cid, mode in ((2, 'human'), (2, 'native'), (2, 'hybrid'), (2, 'external')):
        rr = c.controller_config(cid, mode, ['research'])
        modes_ok = modes_ok and rr.get('ok') is True and rr.get('mode') == mode
    c.controller_config(2, 'auto')
    chk.check('controller_modes_supported', modes_ok)

    summary = chk.summary()
    report['checks'] = summary
    report['ok'] = summary['failed'] == 0
    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.report, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print('SUMMARY passed=%d failed=%d report=%s' % (
        summary['passed'], summary['failed'], args.report), flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except EngineError as e:
        print('ENGINE ERROR: %s' % e, flush=True)
        sys.exit(2)
