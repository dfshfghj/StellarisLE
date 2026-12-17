#!/usr/bin/env python3
"""Single-launch end-to-end test for the Stellaris Linux MCP + Engine API stack.

What it does (in one game launch against a running game):
  1. Loads the fixture save through the headless loader (or reuses an in-game session).
  2. Disables the paused fps throttle for test speed.
  3. Runs every read/query/debug/control MCP tool, checking values against console
     commands, Engine snapshots or cross-tool invariants.
  4. Uses console commands to make resources / techs / prerequisites available, then
     runs every normal-game action with both a failure case (bad argument) and a
     success case (verified against read tools / snapshots).
  5. Quits the game when --launch is used and writes a JSON report.

Usage:
    python3 tests/e2e_test.py --launch
    python3 tests/e2e_test.py            # reuse a running loaded game
Options:
    --report PATH          JSON report path (default out/e2e_report.json)
    --timeout SEC          per MCP tool call timeout (default 45)
    --only-read / --only-action
    --filter SUBSTR        run only tests whose name contains SUBSTR
    --keep-open            do not quit the game after --launch
"""
from __future__ import annotations

import argparse
import json
import os
import re
import select
import subprocess
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from linux_mcp.game_link import GameLink, ObsError  # noqa: E402

GAMEDIR = os.environ.get('LE_GAMEDIR', '')
LOADER = os.environ.get('LE_E2E_LOADER', '')
PLANET_EARTH = 3
SYSTEM_SOL = 0
SPECIES_HUMAN = 1
SPECIES_HUMAN_RAW = 1476395009       # 0x58000001 (console wants the raw TPdxRef id)
LEADER_SAMPLE_RAW = 150994950        # 0x09000006 (commander "Hana Abdel Nour")
LEADER_HANA = 6
LEADER_AHMED = 7
LEADER_RULER = 12


class ToolCall:
    def __init__(self, name, args, is_error, body, text, elapsed_ms, transport_error=False):
        self.name = name
        self.args = args
        self.is_error = is_error
        self.body = body
        self.text = text
        self.elapsed_ms = elapsed_ms
        self.transport_error = transport_error


class MCPClient:
    def __init__(self, timeout=45.0):
        self.timeout = timeout
        self.p = None
        self.seq = 0

    def _start(self):
        env = dict(os.environ)
        if GAMEDIR:
            env.setdefault('LE_GAMEDIR', GAMEDIR)
        self.p = subprocess.Popen(
            [sys.executable, '-m', 'linux_mcp.server'], cwd=ROOT, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1)
        self.seq = 0
        self._rpc('initialize', {'protocolVersion': '2024-11-05'})
        self.p.stdin.write(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}) + '\n')
        self.p.stdin.flush()

    def _restart(self):
        self.close()
        self._start()

    def close(self):
        if self.p is not None:
            try:
                self.p.kill()
                self.p.wait(timeout=3)
            except Exception:
                pass
            self.p = None

    def _rpc_raw(self, method, params=None):
        if self.p is None or self.p.poll() is not None:
            self._restart()
        self.seq += 1
        req = {'jsonrpc': '2.0', 'id': self.seq, 'method': method, 'params': params or {}}
        self.p.stdin.write(json.dumps(req) + '\n')
        self.p.stdin.flush()
        ready, _, _ = select.select([self.p.stdout], [], [], self.timeout)
        if not ready:
            raise TimeoutError('MCP tool call timed out after %.1fs' % self.timeout)
        line = self.p.stdout.readline()
        if not line:
            raise EOFError('MCP server closed connection')
        return json.loads(line)

    def _rpc(self, method, params=None):
        if self.p is None or self.p.poll() is not None:
            self._start()
        self.seq += 1
        req = {'jsonrpc': '2.0', 'id': self.seq, 'method': method, 'params': params or {}}
        self.p.stdin.write(json.dumps(req) + '\n')
        self.p.stdin.flush()
        ready, _, _ = select.select([self.p.stdout], [], [], self.timeout)
        if not ready:
            raise TimeoutError('MCP %s timed out after %.1fs' % (method, self.timeout))
        line = self.p.stdout.readline()
        if not line:
            raise EOFError('MCP server closed connection')
        return json.loads(line)

    def call(self, name, args=None):
        args = args or {}
        t0 = time.time()
        try:
            r = self._rpc('tools/call', {'name': 'stellaris_' + name, 'arguments': args})
            elapsed = (time.time() - t0) * 1000.0
            if 'error' in r:
                err = r['error']
                return ToolCall(name, args, True, None,
                                'MCP error %s: %s' % (err.get('code'), err.get('message')),
                                elapsed)
            res = r.get('result') or {}
            txt = (res.get('content') or [{}])[0].get('text', '')
            is_err = bool(res.get('isError', False))
            try:
                body = json.loads(txt)
            except Exception:
                body = txt
            return ToolCall(name, args, is_err, body, txt, elapsed)
        except (TimeoutError, EOFError, BrokenPipeError, OSError) as e:
            elapsed = (time.time() - t0) * 1000.0
            try:
                self._restart()
            except Exception:
                pass
            return ToolCall(name, args, True, None, 'transport error: %s' % e, elapsed,
                            transport_error=True)


class Harness:
    def __init__(self, mc, report_path):
        self.mc = mc
        self.report_path = report_path
        self.results = []
        self.state = {}
        self.failed = 0
        self.passed = 0
        self.skipped = 0
        self.pre_only = None
        self.alive_fn = None
        self.dead = False
        self.dead_at = None
        self.skip = []

    def record(self, kind, name, status, detail='', elapsed_ms=0.0, args=None):
        row = {
            'kind': kind,
            'name': name,
            'status': status,
            'detail': detail,
            'elapsed_ms': round(elapsed_ms, 2),
            'args': args,
        }
        self.results.append(row)
        if status == 'PASS':
            self.passed += 1
        elif status == 'FAIL':
            self.failed += 1
        elif status == 'SKIP':
            self.skipped += 1
        line = '[%s %s] %s %s' % (time.strftime('%H:%M:%S'), status, kind, name)
        if detail:
            line += ' - ' + detail
        print(line, flush=True)

    def test(self, kind, name, fn):
        if self.pre_only and kind != self.pre_only:
            return
        if self.filter and self.filter not in name:
            return
        if self.dead:
            self.record(kind, name, 'SKIP', 'aborted: game crashed after %s' % self.dead_at)
            return
        if self.skip and any(tok in name for tok in self.skip):
            self.record(kind, name, 'SKIP', 'skipped by --skip')
            return
        t0 = time.time()
        try:
            detail = fn()
            self.record(kind, name, 'PASS', detail or '', (time.time() - t0) * 1000.0)
        except SkipTest as e:
            self.record(kind, name, 'SKIP', str(e), (time.time() - t0) * 1000.0)
        except AssertionError as e:
            self.record(kind, name, 'FAIL', str(e), (time.time() - t0) * 1000.0)
        except Exception as e:
            self.record(kind, name, 'FAIL', '%s: %s | %s' % (
                type(e).__name__, e, traceback.format_exc(limit=2).replace('\n', ' / ')),
                (time.time() - t0) * 1000.0)
        if self.alive_fn is not None:
            try:
                alive = self.alive_fn()
            except Exception:
                alive = False
            if not alive:
                self.dead = True
                self.dead_at = name
                self.record('harness', 'game_alive', 'FAIL',
                            'game process/bridge died during or right after: %s' % name)

    filter = None

    def save(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.report_path)), exist_ok=True)
        summary = {
            'passed': self.passed,
            'failed': self.failed,
            'skipped': self.skipped,
            'total': len(self.results),
            'finished_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'gamedir': GAMEDIR,
        }
        with open(self.report_path, 'w', encoding='utf-8') as f:
            json.dump({'summary': summary, 'results': self.results}, f, ensure_ascii=False, indent=2)
        print('report: %s  passed=%d failed=%d skipped=%d total=%d' % (
            self.report_path, self.passed, self.failed, self.skipped, len(self.results)),
            flush=True)


class SkipTest(Exception):
    pass


def must(cond, msg):
    if not cond:
        raise AssertionError(msg)


def ok_body(h, tool, args=None):
    c = h.mc.call(tool, args or {})
    must(not c.is_error, '%s failed: %s' % (tool, c.text[:300]))
    return c.body, c


def console(h, cmd):
    c = h.mc.call('run_console', {'command': cmd})
    must(not c.is_error, 'console command %r failed: %s' % (cmd, c.text[:200]))
    return c


def set_paused(h, paused):
    c = h.mc.call('set_paused', {'paused': bool(paused)})
    must(not c.is_error, 'set_paused failed: %s' % c.text[:200])
    return c.body


def action_result(h, action, args):
    return h.mc.call(action, args)


def action_ok(h, action, args, statuses=('APPLIED', 'QUEUED'), check=None):
    c = action_result(h, action, args)
    must(not c.is_error, '%s(%s) expected success, got: %s' % (
        action, json.dumps(args, ensure_ascii=False), c.text[:300]))
    b = c.body
    must(isinstance(b, dict) and b.get('success') is True, '%s bad result: %r' % (action, b))
    must(b.get('status') in statuses, '%s status=%s not in %s (%s)' % (
        action, b.get('status'), statuses, b.get('message')))
    must(b.get('error_code') == 0, '%s error_code=%s' % (action, b.get('error_code')))
    for k in ('action_id', 'task_refs', 'instant_changes', 'dirty', 'state_version'):
        must(k in b, '%s result missing %s' % (action, k))
    if check:
        check(b)
    return b


def action_err(h, action, args, codes=None):
    c = action_result(h, action, args)
    must(c.is_error, '%s(%s) expected rejection, got: %s' % (
        action, json.dumps(args, ensure_ascii=False), c.text[:250]))
    m = re.search(r'\(([A-Z_]+)\)\s*$', c.text.strip())
    code = m.group(1) if m else None
    if codes is not None:
        must(code in codes, '%s error code %r not in %s: %s' % (
            action, code, codes, c.text[:250]))
    return c.text


def action_ok_any(h, action, candidates, statuses=('APPLIED', 'QUEUED'), check=None):
    errors = []
    for args in candidates:
        c = action_result(h, action, args)
        if not c.is_error and isinstance(c.body, dict) and c.body.get('success'):
            if c.body.get('status') in statuses and c.body.get('error_code') == 0:
                if check is None or check(c.body):
                    return c.body, args
                errors.append((args, 'check failed: %s' % c.body))
            else:
                errors.append((args, 'status=%s msg=%s' % (
                    c.body.get('status'), c.body.get('message'))))
        else:
            errors.append((args, c.text[:160]))
    raise AssertionError('%s: no candidate succeeded: %s' % (action, json.dumps(errors,
                                                                               ensure_ascii=False)[:900]))


# ---------------------------------------------------------------------------
# game lifecycle
# ---------------------------------------------------------------------------

def wait_in_game(timeout=90):
    link = GameLink(timeout=5)
    end = time.time() + timeout
    last = ''
    while time.time() < end:
        try:
            s = link.screen()
            g = link.gstate()
            last = 'screen=%s gstate=%s' % (s.get('screen'), g.get('date'))
            if s.get('screen') == 'ingame' and g.get('date') and not g.get('date').startswith('0000'):
                return link
        except ObsError as e:
            last = str(e)
        time.sleep(1)
    raise RuntimeError('game did not reach in-game state: ' + last)


def launch_game(report_path):
    if not LOADER:
        raise RuntimeError('LE_E2E_LOADER is required for --launch')
    print('[e2e] launching game via %s' % LOADER, flush=True)
    log_path = os.path.join(os.path.dirname(os.path.abspath(report_path)), 'loader.log')
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, 'w', encoding='utf-8') as lf:
        try:
            rc = subprocess.call(['bash', LOADER], stdout=lf, stderr=subprocess.STDOUT,
                                 timeout=240)
        except subprocess.TimeoutExpired:
            raise RuntimeError('loader timeout; see %s' % log_path)
    must(rc == 0, 'loader failed rc=%d; see %s' % (rc, log_path))
    link = wait_in_game(90)
    # wait for headless trims/pace setup to finish (loader exits after applying them)
    try:
        print('[e2e] loader finished: %s' % open(log_path, encoding='utf-8', errors='replace')
              .read().strip().splitlines()[-1], flush=True)
    except Exception:
        pass
    return link


def prepare_session(h, link):
    # Disable the paused-state 100ms frame pacing so bridge invokes are fast.
    try:
        print('[e2e] throttle 0 ->', link.raw('throttle 0').strip(), flush=True)
    except Exception as e:
        print('[e2e] WARN throttle 0 failed: %s' % e, flush=True)
    set_paused(h, True)
    c = h.mc.call('set_speed', {'speed': 1})
    must(not c.is_error, 'set_speed failed: %s' % c.text[:200])


def quit_game():
    print('[e2e] quitting game', flush=True)
    try:
        link = GameLink(timeout=5)
        st = link.status()
        pid = int(st.get('pid') or 0)
        try:
            link.raw('quitapp')
        except ObsError:
            pass
        end = time.time() + 20
        while time.time() < end and pid > 0:
            alive = subprocess.call(['kill', '-0', str(pid)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
            if not alive:
                break
            time.sleep(1)
        print('[e2e] game stopped' if pid <= 0 or not alive else '[e2e] WARN game still running',
              flush=True)
    except Exception as e:
        print('[e2e] WARN quit failed: %s' % e, flush=True)


# ---------------------------------------------------------------------------
# read / query / debug / control tests
# ---------------------------------------------------------------------------

def register_read_tests(h):
    S = h.state

    def t(name):
        def deco(fn):
            h.test('read', name, fn)
            return fn
        return deco

    # ---- control + low level bridge tools ---------------------------------
    @t('set_paused/set_speed/obs_idler')
    def _():
        set_paused(h, True)
        b = ok_body(h, 'set_speed', {'speed': 1})[0]
        must(b.get('speed') == 1, b)
        idle, _ = ok_body(h, 'obs_idler')
        must(idle.get('speed') == 1 and idle.get('paused') is True, idle)
        b = ok_body(h, 'set_speed', {'speed': 2})[0]
        must(b.get('speed') == 2, b)
        idle, _ = ok_body(h, 'obs_idler')
        must(idle.get('speed') == 2 and idle.get('paused') is True, idle)
        ok_body(h, 'set_speed', {'speed': 1})
        return 'speed 1<->2 and paused flag verified through obs_idler'

    @t('obs_bridge/obs_screen/obs_gstate/obs_country')
    def _():
        br, _ = ok_body(h, 'obs_bridge')
        must(br.get('base', '').startswith('0x'), br)
        must(int(br.get('pid', 0)) > 0, br)
        must(br.get('gamestate') and br.get('idler'), br)
        sc, _ = ok_body(h, 'obs_screen')
        must(sc.get('screen') == 'ingame', sc)
        gs, _ = ok_body(h, 'obs_gstate')
        must(gs.get('state') == 'ok', gs)
        date = str(gs.get('date', ''))
        must(re.fullmatch(r'\d{4}\.\d{2}\.\d{2}', date) is not None, gs)
        must(int(gs.get('days', 0)) > 0, gs)
        S['baseline_date'] = date
        co, _ = ok_body(h, 'obs_country')
        co2, _ = ok_body(h, 'get_status')
        must(co.get('country') == co2.get('country', {}).get('country'), (co, co2.get('country')))
        return 'base=%s date=%s country=%s' % (br['base'], gs['date'], co['country'])

    @t('obs_db/obs_ids/obs_read/obs_rva/obs_regions')
    def _():
        db, _ = ok_body(h, 'obs_db', {'name': 'country'})
        must(db.get('ok') and int(db.get('cap', 0)) > 0 and db.get('entries'), db)
        ids, _ = ok_body(h, 'obs_ids', {'name': 'country'})
        must(ids.get('ok') and ids.get('id_offset') == '0x20', ids)
        must(any(e.get('slot') == 0 and e.get('valid') and e.get('id') == 0
                 for e in ids.get('entries', [])), ids.get('entries', [])[:3])
        br, _ = ok_body(h, 'obs_bridge')
        rd, _ = ok_body(h, 'obs_read', {'addr': br['base']})
        must(rd.get('ok') or rd.get('rows'), rd)
        rv, _ = ok_body(h, 'obs_rva', {'rva': '0x5733568'})
        must(rv.get('ok') or rv.get('rows'), rv)
        rg, _ = ok_body(h, 'obs_regions')
        must(int(rg.get('count', 0)) > 10 and len(rg.get('ranges', [])) > 10, rg.get('count'))
        return 'country db cap=%s live=%s; regions=%s' % (db.get('cap'), db.get('live'),
                                                           rg.get('count'))

    @t('sdk_info/sdk_fields/sdk_symbols/entity_list/entity')
    def _():
        info, _ = ok_body(h, 'sdk_info')
        must(info.get('ok') and info.get('count', 0) > 400, info)
        must(info.get('counts', {}).get('db') == 53, info.get('counts'))
        fld, _ = ok_body(h, 'sdk_fields', {'class': 'CCountry'})
        must(fld.get('ok') and fld.get('count', 0) > 0, fld)
        sym, _ = ok_body(h, 'sdk_symbols', {'section': 'db', 'pattern': 'country'})
        names = [x['name'] for x in sym.get('symbols', [])]
        must(sym.get('ok') and 'CCountry' in names, names)
        must(any(x['rva'] == '0x5732588' for x in sym.get('symbols', []) if x['name'] == 'CCountry'),
             sym)
        el, _ = ok_body(h, 'entity_list', {'db': 'country', 'limit': 2})
        must(el.get('ok') and el.get('entries') and el.get('capacity', 0) > 0, el)
        en, _ = ok_body(h, 'entity', {'db': 'country', 'slot': 0, 'pattern': 'id'})
        must(en.get('ok') and en.get('fields', {}).get('id', {}).get('u32') == 0, en)
        return 'sdk classes=%d, CCountry fields=%d, db symbol verified' % (
            info.get('count'), fld.get('count'))

    @t('run_console')
    def _():
        c = console(h, 'help')
        must(not c.is_error and c.body.get('ok') is True, c.body)
        return 'console command executed through MCP'

    # ---- baseline game state reads ----------------------------------------
    @t('get_status')
    def _():
        st, _ = ok_body(h, 'get_status')
        S['baseline_status'] = st
        must(st.get('ok') and st.get('in_game') and st.get('is_paused'), st)
        must(st.get('game', {}).get('date') == S.get('baseline_date'), st.get('game'))
        must(st.get('idler', {}).get('speed') == 1, st.get('idler'))
        must(st.get('screen', {}).get('screen') == 'ingame', st.get('screen'))
        must(st.get('research', {}).get('physics') == 'tech_administrative_ai', st.get('research'))
        must(st.get('research', {}).get('society') == 'tech_planetary_unification', st.get('research'))
        must(st.get('research', {}).get('engineering') == 'tech_mass_drivers_2', st.get('research'))
        must(st.get('empire', {}).get('colonies', 0) >= 1 and
             st.get('empire', {}).get('systems_total', 0) > 0, st.get('empire'))
        return 'date=%s paused speed=1 colonies=%s systems=%s' % (
            st.get('game', {}).get('date'), st.get('empire', {}).get('colonies'),
            st.get('empire', {}).get('systems_total'))

    @t('get_resources (baseline)')
    def _():
        b, _ = ok_body(h, 'get_resources')
        res = b.get('resources', {})
        must(b.get('ok') and b.get('count') == 26 and len(res) == 26, b.get('count'))
        expect = {'energy': 200.0, 'minerals': 200.0, 'food': 200.0, 'consumer_goods': 100.0,
                  'alloys': 200.0, 'influence': 100.0, 'unity': 50.0, 'trade': 200.0,
                  'physics_research': 0.0, 'society_research': 0.0, 'engineering_research': 0.0}
        for k, v in expect.items():
            must(abs(res[k]['stockpile'] - v) < 1e-3, '%s=%s expected %s' % (
                k, res[k]['stockpile'], v))
            for fld in ('income', 'expense', 'net'):
                must(fld in res[k], '%s missing %s' % (k, fld))
        S['res_base'] = {k: v['stockpile'] for k, v in res.items()}
        return '26 resources; baseline stocks match fixture save'

    @t('get_research_state (baseline)')
    def _():
        b, _ = ok_body(h, 'get_research_state')
        for area, key in ((0, 'tech_administrative_ai'), (1, 'tech_planetary_unification'),
                          (2, 'tech_mass_drivers_2')):
            name = ('physics', 'society', 'engineering')[area]
            must(b[name]['current']['is_researching'] is True, b[name]['current'])
            must(b[name]['current']['key'] == key, b[name]['current'])
            must(len(b[name]['candidates']) == 3, b[name]['candidates'])
        st, _ = ok_body(h, 'get_status')
        must(st['research']['physics'] == b['physics']['current']['key'], st['research'])
        must(st['research']['engineering'] == b['engineering']['current']['key'], st['research'])
        return 'three departments current tech and candidates verified'

    @t('get_fleets/get_military_fleets/get_civilian_fleets (baseline)')
    def _():
        fl, _ = ok_body(h, 'get_fleets')
        S['fleet_base'] = fl
        must(fl.get('count') == 9 and len(fl.get('fleets', [])) == 9, fl.get('count'))
        byid = {f['fleet_id']: f for f in fl['fleets']}
        must(byid[1]['ship_class'] == 'shipclass_science_ship' and byid[1]['total_ships'] == 1, byid[1])
        must(byid[2]['ship_class'] == 'shipclass_constructor' and byid[2]['total_ships'] == 1, byid[2])
        must(byid[3]['ship_class'] == 'shipclass_military' and byid[3]['total_ships'] == 3, byid[3])
        must(any(d['design_id'] == 980 and d['actual_count'] == 3
                 for d in byid[3].get('designs', [])), byid[3].get('designs'))
        must('Surveying' in byid[1].get('orders', ''), byid[1].get('orders'))
        mil, _ = ok_body(h, 'get_military_fleets')
        civ, _ = ok_body(h, 'get_civilian_fleets')
        must(mil.get('count') == 2 and civ.get('count') == 7, (mil.get('count'), civ.get('count')))
        mids = {f['fleet_id'] for f in mil['fleets']}
        cids = {f['fleet_id'] for f in civ['fleets']}
        must(mids == {0, 3} and mids.isdisjoint(cids) and mids | cids == set(byid), (mids, cids))
        return '9 fleets: military=2 (starbase+1st Fleet design 980 x3), civilian=7'

    @t('get_ship_designs (baseline)')
    def _():
        b, _ = ok_body(h, 'get_ship_designs')
        must(b.get('count') == 2, b.get('count'))
        byid = {d['design_id']: d for d in b['designs']}
        must(byid[980]['name'] == 'Vulture' and byid[980]['ship_size'] == 'corvette', byid[980])
        must(byid[985]['name'] == 'Byng' and
             byid[985]['ship_size'] == 'military_station_small', byid[985])
        return 'designs 980 Vulture(corvette), 985 Byng(platform)'

    @t('get_component_details / get_ship_design_catalog (baseline)')
    def _():
        cd, _ = ok_body(h, 'get_component_details', {'key': 'SMALL_PLASMA_3'})
        variants = {v['component_key']: v for v in cd.get('variants', [])}
        must(cd.get('set_key') == 'PLASMA_3' and 'SMALL_PLASMA_3' in variants, cd.get('set_key'))
        must(variants['SMALL_PLASMA_3'].get('is_unlocked') is False,
             variants['SMALL_PLASMA_3'].get('is_unlocked'))
        S['plasma_locked'] = True
        cat, _ = ok_body(h, 'get_ship_design_catalog',
                         {'category': 'weapon', 'unlocked_only': False})
        sets = {c['set_key']: c for c in cat.get('components', [])}
        must('PLASMA_3' in sets, 'PLASMA_3 missing from weapon catalog')
        keys = [v['component_key'] for v in sets['PLASMA_3']['variants']]
        must('SMALL_PLASMA_3' in keys, keys)
        must(cat.get('count') == len(cat.get('components', [])) and cat.get('count') > 100,
             cat.get('count'))
        return 'SMALL_PLASMA_3 initially locked; weapon catalog sets=%d' % cat.get('count')

    @t('get_leaders (baseline)')
    def _():
        b, _ = ok_body(h, 'get_leaders')
        S['leaders_base'] = b
        must(b.get('summary', {}).get('total_hired') == 7, b.get('summary'))
        must(b.get('summary', {}).get('leader_capacity') == 9, b.get('summary'))
        hired = {x['id']: x for x in b.get('hired_leaders', [])}
        must(set(hired) == {6, 7, 8, 9, 10, 12, 64}, sorted(hired))
        must(hired[12]['assignment_type'] == 'ruler' and hired[12]['is_councilor'], hired[12])
        must(hired[7]['class'] == 'scientist' and hired[7]['assignment_type'] == 'fleet', hired[7])
        must(any(t['key'] == 'leader_trait_butcher' for t in hired[6]['traits']), hired[6]['traits'])
        must(isinstance(b.get('pool_candidates'), list), b.keys())
        return '7 hired leaders (ruler 12, scientist 7, commander 6), pool=%d' % len(
            b.get('pool_candidates') or [])

    @t('get_species / get_species_modification_info (baseline)')
    def _():
        b, _ = ok_body(h, 'get_species')
        must(b.get('founder_species_id') == 1 and b['species'][0]['name'] == 'Human', b.get('founder_species_id'))
        sp = b['species'][0]
        traits = [t['key'] for t in sp['traits']]
        must(set(traits) == {'trait_organic', 'trait_adaptive', 'trait_nomadic',
                             'trait_wasteful', 'trait_pc_continental_preference'}, traits)
        S['human_traits'] = traits
        must('living_standards' in b.get('available_rights_catalog', {}), 'rights catalog missing')
        mod, _ = ok_body(h, 'get_species_modification_info', {'species_id': 1})
        cur = [t['key'] for t in mod.get('current_traits', [])]
        must(cur == traits, (cur, traits))
        must(mod.get('points_total') == 2 and mod.get('points_used') == 2,
             (mod.get('points_total'), mod.get('points_used')))
        must(mod.get('available_traits_catalog_count', 0) > 300, mod.get('available_traits_catalog_count'))
        return 'Human traits=%s; modification points 2/2' % ','.join(traits)

    @t('get_government / get_civics / get_edicts (baseline)')
    def _():
        gov, _ = ok_body(h, 'get_government')
        S['gov_base'] = gov
        must(gov['government_type']['key'] == 'gov_representative_democracy', gov['government_type'])
        must(gov['authority']['key'] == 'auth_democratic', gov['authority'])
        must(gov['origin']['key'] == 'origin_default', gov['origin'])
        must([c['key'] for c in gov['civics']] == ['civic_beacon_of_liberty',
                                                   'civic_idealistic_foundation'], gov['civics'])
        must(gov['summary']['ruler_name'] == 'Dolores Muwanga', gov['summary'])
        must(gov['summary']['active_agenda'] == 'agenda_infinite_opportunities', gov['summary'])
        civ, _ = ok_body(h, 'get_civics')
        must([c['key'] for c in civ['civics']] == [c['key'] for c in gov['civics']], civ['civics'])
        must(civ['civic_points'] == {'total': 2, 'used': 2, 'free': 0}, civ['civic_points'])
        must(civ['reform'].get('can_reform') is False, civ['reform'])
        ed, _ = ok_body(h, 'get_edicts')
        must(ed['summary']['active_edicts_count'] == 0 and ed['active_edicts'] == [], ed['summary'])
        avail = {e['key'] for e in ed['available_edicts']}
        must('map_the_stars' in avail, 'map_the_stars missing from available edicts')
        return 'gov_type=%s civics=2 edicts available=%d' % (
            gov['government_type']['key'], len(avail))

    @t('get_traditions / get_market (baseline)')
    def _():
        tr, _ = ok_body(h, 'get_traditions')
        must(tr['summary']['adopted_trees_count'] == 0 and tr['summary']['unlocked_traditions_count'] == 0,
             tr['summary'])
        must(tr['summary']['max_trees_count'] == 7 and tr['summary']['next_tradition_cost'] == 300.0,
             tr['summary'])
        must(tr['summary']['can_unlock_tradition'] is False, tr['summary'])
        trees = [t['key'] for t in tr['available_trees']]
        must('tradition_adaptability' in trees and 'tradition_discovery' in trees, trees)
        S['adopt_key'] = next(t['adopt_tradition_key'] for t in tr['available_trees']
                              if t['key'] == 'tradition_adaptability')
        mk, _ = ok_body(h, 'get_market')
        must(mk.get('is_galactic_market') is False and mk.get('market_fee_percent') == 30.0, mk)
        must(mk.get('tradable_resources_count') == 5, mk.get('tradable_resources_count'))
        keys = [r['key'] for r in mk['resources']]
        must(keys == ['energy', 'minerals', 'food', 'consumer_goods', 'alloys'], keys)
        for r in mk['resources']:
            must(abs(r['buy_price_per_unit'] - round(r['unit_base_price'] * 1.3, 6)) < 1e-6, r)
            must(abs(r['sell_price_per_unit'] - round(r['unit_base_price'] * 0.7, 6)) < 1e-6, r)
        must(mk.get('active_monthly_trades_count') == 0 and mk.get('monthly_trades') == [], mk)
        return 'traditions empty (cost 300, 7 trees); market 5 commodities fee 30%'

    @t('get_discoveries / get_contacts / get_notifications / get_alerts / get_active_events')
    def _():
        dis, _ = ok_body(h, 'get_discoveries')
        must(dis['relics']['held_count'] == 0 and dis['relics']['held_relics'] == [], dis['relics'])
        con, _ = ok_body(h, 'get_contacts')
        must(con['total_known_empires'] == 1 and con['empires'][0]['country_id'] == 16, con)
        must(con['pending_first_contacts_count'] == 0, con.get('pending_first_contacts_count'))
        no, _ = ok_body(h, 'get_notifications')
        must(isinstance(no, list) and no and no[0]['index'] == 0 and no[0]['can_click'] is True, no)
        al, _ = ok_body(h, 'get_alerts')
        must(isinstance(al, list), al)
        ev, _ = ok_body(h, 'get_active_events')
        must(isinstance(ev, list), ev)
        return 'relics=0 contacts=1(Privateers) notifications=%d alerts=%d events=%d' % (
            len(no), len(al), len(ev))

    @t('get_armies / get_planet_armies (baseline)')
    def _():
        ar, _ = ok_body(h, 'get_armies')
        must(ar.get('count') == 6 and len(ar.get('armies', [])) == 6, ar.get('count'))
        must(all(a['type_key'] == 'defense_army' and a['colony_id'] == 0 for a in ar['armies']),
             ar['armies'][:2])
        pa, _ = ok_body(h, 'get_planet_armies', {'planet_id': PLANET_EARTH})
        must(pa.get('count') == 6 and len(pa.get('armies', [])) == 6, pa.get('count'))
        must([a['army_id'] for a in pa['armies']] == [a['army_id'] for a in ar['armies']],
             (pa['armies'], ar['armies']))
        return '6 defense armies on Earth (armies == planet_armies)'

    @t('get_galaxy_overview / get_galaxy_map / get_system (baseline)')
    def _():
        ov, _ = ok_body(h, 'get_galaxy_overview')
        S['overview_base'] = ov
        must(ov['systems_total'] == 197 and ov['hyperlanes_total'] == 278, ov)
        must(ov['player']['capital_system_id'] == 0 and ov['player']['owned_systems'] == 1, ov['player'])
        must(ov['surveyed_systems'] == 1 and ov['unsurveyed_systems'] == 196, ov)
        mp, _ = ok_body(h, 'get_galaxy_map', {'center_system_id': 0, 'jumps': 1})
        must(mp.get('count') == 5 and len(mp.get('rows', [])) == 5, mp.get('count'))
        rows = {r[0]: r for r in mp['rows']}
        must(rows[0][1] == 'Sol' and rows[0][4] == 0 and 'S' in rows[0][7], rows[0])
        must({rows[i][1] for i in (19, 86, 113, 191)} ==
             {"Barnard's Star", 'Alpha Centauri', 'Julau', 'Algorab'}, rows.keys())
        lanes = {tuple(sorted((l[0], l[1]))) for l in mp['hyperlanes']}
        for sid in (19, 86, 113, 191):
            must(tuple(sorted((0, sid))) in lanes, lanes)
        sys0, _ = ok_body(h, 'get_system', {'system_id': 0})
        must(sys0['id'] == 0 and sys0['name'] == 'Sol' and sys0['owner_id'] == 0, sys0)
        must(sys0['starbase']['id'] == 0 and sys0['starbase']['owner_id'] == 0, sys0['starbase'])
        must({l['to'] for l in sys0['hyperlanes']} == {19, 86, 113, 191}, sys0['hyperlanes'])
        must(sys0['megastructure_ids'] == [], sys0['megastructure_ids'])
        earth = next(p for p in sys0['planets'] if p['planet_id'] == PLANET_EARTH)
        must(earth['class'] == 'pc_continental' and earth['size'] == 18, earth)
        S['sys0_base'] = sys0
        return '197 systems / 278 lanes; Sol has 4 lanes and Earth(3)'

    @t('get_planet_details / get_planet_jobs / get_sectors / get_outliner (baseline)')
    def _():
        pd, _ = ok_body(h, 'get_planet_details', {'planet_id': PLANET_EARTH})
        S['planet_base'] = pd
        must(pd['name'] == 'Earth' and pd['class_key'] == 'pc_continental' and pd['size'] == 18,
             pd.get('name'))
        must(pd['owner_id'] == 0 and pd['colony_id'] == 0 and pd['system_id'] == 0, pd)
        must(pd['is_capital'] is True and pd['designation_key'] == 'col_capital', pd)
        must(pd['overview']['habitability_percent'] == 100.0, pd['overview'])
        must(len(pd.get('districts', [])) == 4 and len(pd.get('buildings', [])) >= 4,
             len(pd.get('districts', [])))
        must(pd.get('construction_queue') == [], pd.get('construction_queue'))
        pj, _ = ok_body(h, 'get_planet_jobs', {'planet_id': PLANET_EARTH})
        must(pj.get('success') and pj.get('active_jobs_count') == len(pj.get('jobs', [])),
             pj.get('active_jobs_count'))
        jobs = {j['job_key']: j for j in pj['jobs']}
        must(jobs['physicist']['can_prioritize'] is True and jobs['physicist']['is_prioritized'] is False,
             jobs['physicist'])
        sec, _ = ok_body(h, 'get_sectors')
        must(sec['total_sectors'] == 1 and sec['total_colonies'] == 1, sec)
        must(sec['sectors'][0]['capital_planet_id'] == PLANET_EARTH, sec['sectors'][0])
        out, _ = ok_body(h, 'get_outliner')
        must(out['sectors_summary']['total_colonies'] == 1, out['sectors_summary'])
        must(out['sectors_summary']['capital_colony_id'] == 0, out['sectors_summary'])
        return 'Earth size 18, 4 districts, %d jobs; 1 sector/colony' % len(pj['jobs'])

    @t('get_planetary_features / get_clearable_blockers / get_terraforming_options (baseline)')
    def _():
        pf, _ = ok_body(h, 'get_planetary_features', {'planet_id': PLANET_EARTH})
        must(pf['summary']['total_features'] == 10 and len(pf['features']) == 10, pf['summary'])
        must(pf['summary']['blockers_count'] == 3, pf['summary'])
        cb, _ = ok_body(h, 'get_clearable_blockers', {'planet_id': PLANET_EARTH})
        must(cb['summary']['blockers_count'] == 3 and cb['summary']['clearable_blockers_count'] == 0,
             cb['summary'])
        keys = {b['key'] for b in cb['blockers']}
        must(keys == {'d_great_pacific_garbage_patch', 'd_failing_infrastructure_earth',
                      'd_decrepit_dwellings'}, keys)
        must(all(b['can_clear'] is False for b in cb['blockers']), 'blockers should be locked')
        to, _ = ok_body(h, 'get_terraforming_options', {'planet_id': PLANET_EARTH})
        must(to['terraformable'] is True and to['current_planet_class'] == 'pc_continental', to)
        must(to['available_options_count'] == 16 and len(to['options']) == 16,
             to['available_options_count'])
        must(all(o['can_terraform'] is False for o in to['options']), 'terraform should be locked')
        return '10 features / 3 blockers / 16 terraform links (all initially unavailable)'

    @t('get_buildable_districts / get_buildable_buildings / get_available_district_zones (baseline)')
    def _():
        bd, _ = ok_body(h, 'get_buildable_districts', {'planet_id': PLANET_EARTH})
        must(len(bd['districts']) > 0 and all(d['can_build'] is False for d in bd['districts']),
             bd['districts'][:2])
        bb, _ = ok_body(h, 'get_buildable_buildings', {'planet_id': PLANET_EARTH})
        must(all(z['buildable'] == [] for z in bb['zones']), bb['zones'][:1])
        az, _ = ok_body(h, 'get_available_district_zones', {'planet_id': PLANET_EARTH})
        must(len(az['districts']) == 4 and az['districts'][0]['district_type'] == 'district_city', az)
        for d in az['districts']:
            must(len(d['slots']) == (3 if d['district_type'] == 'district_city' else 1), d)
            must(all(s['buildable_zones'] == [] for s in d['slots']), d)
        return 'districts/buildings/zones locked as expected with starting resources'

    @t('get_planetary_decisions (baseline)')
    def _():
        b, _ = ok_body(h, 'get_planetary_decisions', {'planet_id': PLANET_EARTH})
        must(b['decisions_count'] == 112 and len(b['decisions']) == 112, b['decisions_count'])
        keys = [d['key'] for d in b['decisions']]
        must('decision_planet_food_boost' in keys and 'decision_planet_luxuries_boost' in keys, keys[:5])
        must(all(d['can_enact'] is False for d in b['decisions']), 'decisions initially locked')
        return '112 planetary decisions, all initially can_enact=false'

    @t('find_path / find_systems (baseline)')
    def _():
        fp, _ = ok_body(h, 'find_path', {'fleet_id': 3, 'to_system_id': 86})
        must(fp.get('reachable') is True and fp.get('from_system_id') == 0, fp)
        sys_rows = fp.get('systems') or []
        must(sys_rows and sys_rows[-1]['id'] == 86, sys_rows)
        must(sys_rows[-1].get('arrival_days', 0) > 0, sys_rows[-1])
        uns, _ = ok_body(h, 'find_systems', {'purpose': 'unsurveyed', 'limit': 5})
        must(uns['purpose'] == 'unsurveyed' and len(uns['systems']) == 5, uns)
        ids = {s['id'] for s in uns['systems']}
        must(ids & {19, 86, 113, 191}, ids)
        must(uns.get('checked_with_fleet_id') == 1, uns.get('checked_with_fleet_id'))
        dep, _ = ok_body(h, 'find_systems', {'purpose': 'deposit', 'limit': 2})
        sol = dep['systems'][0]
        must(sol['id'] == 0 and any(d['key'] == 'd_energy_5' and d['planet_id'] == 0
                                    for d in sol['deposits']), sol.get('deposits', [])[:3])
        must(any(d['key'] == 'd_great_pacific_garbage_patch' and d['planet_id'] == 3
                 for d in sol['deposits']), sol.get('deposits'))
        out, _ = ok_body(h, 'find_systems', {'purpose': 'outpost', 'limit': 2})
        must(all(s['can_build'] is False and 'not fully surveyed' in (s.get('reason') or '')
                 for s in out['systems']), out['systems'])
        col, _ = ok_body(h, 'find_systems', {'purpose': 'colonizable'})
        must(col['purpose'] == 'colonizable' and col['planets'] == [], col)
        return 'path 3->86 reachable; unsurveyed/deposit/outpost/colonizable shapes verified'

    # ---- console truth mutations (small) ----------------------------------
    @t('console resources vs get_resources')
    def _():
        cmds = [('cash 1000', 'energy', 1000), ('minerals 500', 'minerals', 500),
                ('alloys 250', 'alloys', 250), ('resource unity 1000', 'unity', 1000),
                ('resource influence 500', 'influence', 500),
                ('resource consumer_goods 400', 'consumer_goods', 400)]
        before = S['res_base']
        for cmd, key, delta in cmds:
            console(h, cmd)
            b, _ = ok_body(h, 'get_resources')
            got = b['resources'][key]['stockpile']
            must(abs(got - (before[key] + delta)) < 1e-3,
                 '%s: %s=%s expected %s' % (cmd, key, got, before[key] + delta))
        return 'console cash/minerals/alloys/resource deltas matched get_resources exactly'

    @t('console species trait vs get_species / get_species_modification_info')
    def _():
        console(h, 'add_trait_species %d trait_intelligent' % SPECIES_HUMAN_RAW)
        b, _ = ok_body(h, 'get_species')
        traits = [t['key'] for t in b['species'][0]['traits']]
        must('trait_intelligent' in traits, traits)
        mod, _ = ok_body(h, 'get_species_modification_info', {'species_id': 1})
        mt = [t['key'] for t in mod['current_traits']]
        must('trait_intelligent' in mt, mt)
        must(mod['points_used'] > 2, mod['points_used'])
        console(h, 'remove_trait_species %d trait_intelligent' % SPECIES_HUMAN_RAW)
        b2, _ = ok_body(h, 'get_species')
        traits2 = [t['key'] for t in b2['species'][0]['traits']]
        must('trait_intelligent' not in traits2, traits2)
        return 'add/remove_trait_species reflected in species reads (then restored)'

    @t('console leader trait vs get_leaders')
    def _():
        console(h, 'add_trait_leader %d leader_trait_gale_speed' % LEADER_SAMPLE_RAW)
        b, _ = ok_body(h, 'get_leaders')
        leader = next(x for x in b['hired_leaders'] if x['id'] == LEADER_HANA)
        keys = [t['key'] for t in leader['traits']]
        must('leader_trait_gale_speed' in keys, keys)
        return 'leader 6 gained leader_trait_gale_speed shown by get_leaders'

    @t('console research_technology vs component catalog')
    def _():
        console(h, 'research_technology tech_plasma_3')
        cd, _ = ok_body(h, 'get_component_details', {'key': 'SMALL_PLASMA_3'})
        v = next(x for x in cd['variants'] if x['component_key'] == 'SMALL_PLASMA_3')
        must(v['is_unlocked'] is True, v)
        cat, _ = ok_body(h, 'get_ship_design_catalog', {'category': 'weapon'})
        sets = {c['set_key']: c for c in cat['components']}
        must('PLASMA_3' in sets, 'PLASMA_3 missing after research_technology')
        vk = [x['component_key'] for x in sets['PLASMA_3']['variants']
              if x['component_key'] == 'SMALL_PLASMA_3' and x['is_unlocked'] is True]
        must(vk, sets['PLASMA_3']['variants'])
        return 'research_technology tech_plasma_3 unlocked SMALL_PLASMA_3 in details+catalog'

    @t('console add_relic vs get_discoveries')
    def _():
        console(h, 'add_relic r_the_modularium')
        b, _ = ok_body(h, 'get_discoveries')
        must(b['relics']['held_count'] == 1, b['relics'])
        must(b['relics']['held_relics'][0]['key'] == 'r_the_modularium', b['relics'])
        return 'held relic r_the_modularium visible in discoveries'

    @t('get_megastructure (negative path, baseline)')
    def _():
        bad = h.mc.call('get_megastructure', {'megastructure_id': 2})
        must(bad.is_error, 'megastructure 2 should not exist before creation')
        sys0, _ = ok_body(h, 'get_system', {'system_id': 0})
        must(sys0.get('megastructure_ids') == [], sys0.get('megastructure_ids'))
        return 'no megastructures initially; get_megastructure reports missing id'

    # ---- console setup for prerequisites ----------------------------------
    console_cmds = [
        'research_all_technologies 0 0', 'max_resources', 'free_government',
        'free_policies', 'unlock_edicts', 'unlock_council_agendas', 'communications',
        'update_leader_pool', 'skills 1',
        'activate_ascension_perk ap_technological_ascendancy',
        'activate_ascension_perk ap_one_vision',
        'activate_ascension_perk ap_imperial_prerogative',
        'activate_ascension_perk ap_mastery_of_nature',
        'activate_ascension_perk ap_interstellar_dominion',
    ]

    @t('console prerequisite setup')
    def _():
        for cmd in console_cmds:
            console(h, cmd)
        return 'ran %d setup commands' % len(console_cmds)

    @t('get_resources / get_market after max_resources + research_all_technologies')
    def _():
        r, _ = ok_body(h, 'get_resources')
        must(r['resources']['energy']['stockpile'] >= 20000, r['resources']['energy'])
        must(r['resources']['influence']['stockpile'] >= 1000, r['resources']['influence'])
        must(r['resources']['unity']['stockpile'] >= 2000, r['resources']['unity'])
        mk, _ = ok_body(h, 'get_market')
        must(mk['tradable_resources_count'] == 11, mk['tradable_resources_count'])
        keys = [x['key'] for x in mk['resources']]
        must({'volatile_motes', 'exotic_gases', 'rare_crystals'} <= set(keys), keys)
        S['market_after_setup'] = mk
        return 'all resources capped; market tradable 5 -> 11'

    @t('get_civics / get_edicts / get_traditions after console setup')
    def _():
        civ, _ = ok_body(h, 'get_civics')
        must(civ['reform'].get('can_reform') is True, civ['reform'])
        ed, _ = ok_body(h, 'get_edicts')
        must(ed['summary']['active_edicts_count'] == 0, ed['summary'])
        tr, _ = ok_body(h, 'get_traditions')
        must(tr['summary']['can_unlock_tradition'] is True, tr['summary'])
        return 'reform allowed, edicts unlocked, tradition unlock affordable'

    @t('get_contacts after console communications')
    def _():
        con, _ = ok_body(h, 'get_contacts')
        must(con['total_known_empires'] >= 5, con['total_known_empires'])
        must(all(e.get('has_communications') for e in con['empires']), con['empires'][:2])
        S['contacts_after_setup'] = con
        return 'known empires %d (all with communications)' % con['total_known_empires']

    @t('get_clearable_blockers / get_terraforming_options after setup')
    def _():
        cb, _ = ok_body(h, 'get_clearable_blockers', {'planet_id': PLANET_EARTH})
        must(cb['summary']['clearable_blockers_count'] == 3, cb['summary'])
        must(all(x['can_clear'] for x in cb['blockers']), cb['blockers'][:1])
        to, _ = ok_body(h, 'get_terraforming_options', {'planet_id': PLANET_EARTH})
        can = [o for o in to['options'] if o['can_terraform']]
        must(can, 'no terraforming option became available')
        S['terraform_opt'] = can[0]
        return 'blockers clearable=3; terraform options can_terraform=%d (first %s)' % (
            len(can), can[0]['target_planet_class'])

    @t('get_buildable_districts / buildings / zones after setup')
    def _():
        bd, _ = ok_body(h, 'get_buildable_districts', {'planet_id': PLANET_EARTH})
        can = [d for d in bd['districts'] if d['can_build']]
        must(can, 'no buildable districts after setup')
        S['district_key'] = can[0]['key']
        bb, _ = ok_body(h, 'get_buildable_buildings', {'planet_id': PLANET_EARTH})
        bcan = []
        for z in bb['zones']:
            for x in z['buildable']:
                if x['can_build']:
                    bcan.append((z['zone_id'], x['key']))
        must(bcan, 'no buildable buildings after setup')
        S['building'] = bcan[0]
        az, _ = ok_body(h, 'get_available_district_zones', {'planet_id': PLANET_EARTH})
        slots = [s for d in az['districts'] for s in d['slots'] if s['buildable_zones']]
        must(slots, 'no zone buildable options after setup')
        return 'districts=%d buildings=%d zones slots=%d' % (len(can), len(bcan), len(slots))

    @t('get_planetary_decisions after setup')
    def _():
        b, _ = ok_body(h, 'get_planetary_decisions', {'planet_id': PLANET_EARTH})
        can = [d for d in b['decisions'] if d['can_enact']]
        must(can, 'no planetary decision became enactable')
        S['decision_key'] = can[0]['key']
        return 'decisions_count=%d can_enact=%d first=%s' % (
            b['decisions_count'], len(can), can[0]['key'])

    @t('get_buildable_ships / get_ship_designs after research_all_technologies')
    def _():
        bs, _ = ok_body(h, 'get_buildable_ships', {'system_id': 0})
        must(bs.get('starbase_id') == 0, bs.get('starbase_id'))
        build = bs.get('buildable', [])
        must(build, 'no buildable ships')
        S['ships_buildable'] = build
        ds, _ = ok_body(h, 'get_ship_designs')
        S['designs_after'] = ds
        must(ds.get('count', 0) >= 2, ds.get('count'))
        names = [d['name'] for d in ds['designs']]
        must(any(d.get('ship_size') == 'corvette' for d in ds['designs']), names)
        return 'starbase 0 buildable=%d (%s) total designs=%d' % (
            len(build), ','.join('%s/%s' % (x.get('name'), x.get('ship_size')) for x in build),
            ds['count'])

    @t('get_buildable_megastructures after setup')
    def _():
        mg, _ = ok_body(h, 'get_buildable_megastructures', {'fleet_id': 2, 'system_id': 0})
        rows = mg.get('megastructures', [])
        must(rows, 'no buildable megastructures listed')
        spy = next((x for x in rows if x['type'] == 'spy_orb_0'), None)
        must(spy is not None and spy.get('sites'), rows[:3])
        must(any(s.get('planet_id') == 1 for s in spy['sites']), spy['sites'])
        S['mega_build'] = spy
        sys0, _ = ok_body(h, 'get_system', {'system_id': 0})
        must(sys0.get('megastructure_ids') == [], sys0.get('megastructure_ids'))
        return 'spy_orb_0 buildable on %d sites in Sol; no megastructure yet' % len(spy['sites'])

    @t('get_galaxy_map / get_system / get_galaxy_overview after setup reads')
    def _():
        mp, _ = ok_body(h, 'get_galaxy_map', {'center_system_id': 0, 'jumps': 1})
        row0 = next(r for r in mp['rows'] if r[0] == 0)
        must('M' not in row0[7] and 'G' not in row0[7], row0)
        ov, _ = ok_body(h, 'get_galaxy_overview')
        must(ov['surveyed_systems'] == 1, ov['surveyed_systems'])
        return 'no megastructure flags yet; systems still unsurveyed pre-survey actions'


def dismiss_all_events(h, limit=60):
    """Resolve active event windows (tutorial/first-contact etc.) through resolve_event."""
    resolved = []
    for _ in range(limit):
        ev, _ = ok_body(h, 'get_active_events')
        if not ev:
            break
        w = ev[0]
        wid = w.get('window_id')
        oi = 0
        for o in w.get('options') or []:
            if o.get('is_valid'):
                oi = o.get('index', 0)
                break
        c = h.mc.call('resolve_event', {'window_id': wid, 'option_index': oi})
        if c.is_error:
            break
        resolved.append(wid)
    try:
        h.mc.call('set_paused', {'paused': True})
    except Exception:
        pass
    return resolved


# ---------------------------------------------------------------------------
# action tests
# ---------------------------------------------------------------------------

def register_action_tests(h):
    S = h.state

    def t(name):
        def deco(fn):
            h.test('action', name, fn)
            return fn
        return deco

    # ---- research / empire ------------------------------------------------
    @t('select_research')
    def _():
        st, _ = ok_body(h, 'get_research_state')
        target = next(c['key'] for c in st['physics']['candidates']
                      if c['key'] != st['physics']['current']['key'])
        b = action_ok(h, 'select_research', {'area': 'physics', 'tech_key': target},
                      check=lambda r: must(
                          any(t['kind_name'] == 'RESEARCH' and t['key'] == target and t['slot'] == 0
                              for t in r['task_refs']), r['task_refs']))
        S['research_target'] = target
        action_err(h, 'select_research', {'area': 'physics', 'tech_key': 'tech_does_not_exist_xyz'},
                   codes=('NOT_FOUND',))
        return 'switched physics -> %s (QUEUED, task_ref); bad key rejected' % target

    @t('cancel_research')
    def _():
        action_ok(h, 'cancel_research', {'area': 'physics'})
        action_err(h, 'cancel_research', {'area': 9}, codes=('INVALID_PARAM',))
        return 'cancelled physics research; area=9 rejected'

    @t('toggle_edict')
    def _():
        action_ok(h, 'toggle_edict', {'edict_key': 'map_the_stars', 'enabled': True})
        ed, _ = ok_body(h, 'get_edicts')
        must(any(e['key'] == 'map_the_stars' for e in ed['active_edicts']), ed['active_edicts'])
        action_ok(h, 'toggle_edict', {'edict_key': 'map_the_stars', 'enabled': False})
        ed2, _ = ok_body(h, 'get_edicts')
        must(ed2['summary']['active_edicts_count'] == 0, ed2['summary'])
        action_err(h, 'toggle_edict', {'edict_key': 'not_a_real_edict', 'enabled': True},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'enabled/disabled map_the_stars; verified via get_edicts; bad key rejected'

    @t('set_council_agenda')
    def _():
        candidates = [{'agenda_key': k} for k in (
            'agenda_we_come_in_peace', 'agenda_display_of_power', 'agenda_open_arms',
            'agenda_a_higher_purpose', 'agenda_progressive_growth', 'agenda_conquer_nature',
            'agenda_inner_stability', 'agenda_find_the_voice' if False else 'agenda_open_markets',
            'agenda_favor_the_core', 'agenda_unlock_slot', 'agenda_reorganize_council')]
        b, used = action_ok_any(h, 'set_council_agenda', candidates)
        action_err(h, 'set_council_agenda', {'agenda_key': 'not_a_real_agenda'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'agenda %s accepted (APPLIED); bad key rejected' % used['agenda_key']

    @t('activate_relic')
    def _():
        action_ok(h, 'activate_relic', {'relic_key': 'r_the_modularium'})
        action_err(h, 'activate_relic', {'relic_key': 'r_no_such_relic_xyz'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'activated r_the_modularium; bad relic rejected'

    @t('launch_council_agenda')
    def _():
        console(h, 'advance_council_agenda')
        action_ok(h, 'launch_council_agenda', {})
        return 'launched ready council agenda (APPLIED)'

    @t('adopt_tradition')
    def _():
        key = S.get('adopt_key', 'tr_adaptability_adopt')
        action_ok(h, 'adopt_tradition', {'tradition_key': key})
        tr, _ = ok_body(h, 'get_traditions')
        must(tr['summary']['adopted_trees_count'] >= 1 or
             tr['summary']['unlocked_traditions_count'] >= 1, tr['summary'])
        action_err(h, 'adopt_tradition', {'tradition_key': 'tr_not_real_xyz'},
                   codes=('NOT_FOUND',))
        return 'adopted %s; get_traditions updated; bad key rejected' % key

    @t('change_civics')
    def _():
        civ, _ = ok_body(h, 'get_civics')
        cur = [c['key'] for c in civ['civics']]
        remove = 'civic_idealistic_foundation'
        add = 'civic_meritocracy'
        if remove not in cur or add in cur:
            remove, add = cur[-1], next(x['key'] for x in civ['available_civics']
                                        if x['key'] not in cur and x.get('is_possible'))
        action_ok(h, 'change_civics', {'add': [add], 'remove': [remove]})
        civ2, _ = ok_body(h, 'get_civics')
        keys = [c['key'] for c in civ2['civics']]
        must(add in keys and remove not in keys, keys)
        action_err(h, 'change_civics', {'add': ['civic_not_real_xyz'], 'remove': ''},
                   codes=('NOT_FOUND',))
        return 'civics %s -> %s verified via get_civics; bad civic rejected' % (remove, add)

    # ---- leaders ----------------------------------------------------------
    @t('hire_leader')
    def _():
        ld, _ = ok_body(h, 'get_leaders')
        pool = ld.get('pool_candidates') or []
        candidates = [{'candidate_id': x['id']} for x in pool]
        must(candidates, 'leader pool is empty')
        S['hired_leader'] = None
        last = None
        for args in candidates:
            c = action_result(h, 'hire_leader', args)
            if not c.is_error and isinstance(c.body, dict) and c.body.get('status') in ('APPLIED', 'QUEUED'):
                S['hired_leader'] = args['candidate_id']
                break
            last = c.text
        must(S['hired_leader'] is not None, 'no pool candidate could be hired: %s' % last)
        ld2, _ = ok_body(h, 'get_leaders')
        must(any(x['id'] == S['hired_leader'] for x in ld2['hired_leaders']),
             'hired leader %s not in get_leaders' % S['hired_leader'])
        action_err(h, 'hire_leader', {'candidate_id': 999999},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'hired pool candidate %d; get_leaders shows it; bad id rejected' % S['hired_leader']

    @t('dismiss_leader')
    def _():
        lid = S.get('hired_leader')
        must(lid is not None, 'no hired leader from previous test')
        action_ok(h, 'dismiss_leader', {'leader_id': lid})
        ld, _ = ok_body(h, 'get_leaders')
        must(all(x['id'] != lid for x in ld['hired_leaders']), 'leader still hired')
        action_err(h, 'dismiss_leader', {'leader_id': 999999},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'dismissed leader %d; get_leaders updated; bad id rejected' % lid

    @t('assign_leader')
    def _():
        # try a few legal leader/target combinations; first accepted is recorded
        candidates = [
            {'leader_id': LEADER_HANA, 'assignment_type': 2, 'target_id': 3},
            {'leader_id': LEADER_AHMED, 'assignment_type': 2, 'target_id': 3},
            {'leader_id': LEADER_RULER, 'assignment_type': 1, 'target_id': 0},
            {'leader_id': 8, 'assignment_type': 8, 'target_id': 1},
            {'leader_id': LEADER_HANA, 'assignment_type': 3, 'target_id': 3},
        ]
        b, used = action_ok_any(h, 'assign_leader', candidates)
        action_err(h, 'assign_leader',
                   {'leader_id': LEADER_HANA, 'assignment_type': 99, 'target_id': 3},
                   codes=('INVALID_PARAM',))
        return 'assigned leader with %s; bad assignment_type rejected' % used

    @t('select_leader_trait')
    def _():
        candidates = [
            {'leader_id': LEADER_AHMED, 'trait_key': 'leader_trait_meticulous'},
            {'leader_id': LEADER_HANA, 'trait_key': 'leader_trait_scout'},
            {'leader_id': LEADER_AHMED, 'trait_key': 'leader_trait_roamer'},
        ]
        b, used = action_ok_any(h, 'select_leader_trait', candidates)
        ld, _ = ok_body(h, 'get_leaders')
        leader = next(x for x in ld['hired_leaders'] if x['id'] == used['leader_id'])
        must(any(t['key'] == used['trait_key'] for t in leader['traits']),
             'trait not visible on leader after action: %s' % leader['traits'])
        action_err(h, 'select_leader_trait',
                   {'leader_id': LEADER_AHMED, 'trait_key': 'leader_trait_not_real_xyz'},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'selected %s on leader %d; visible in get_leaders; bad trait rejected' % (
            used['trait_key'], used['leader_id'])

    @t('set_situation_approach')
    def _():
        sl, _ = ok_body(h, 'get_situation_log')
        sit = sl.get('situations') or []
        if not sit:
            console(h, 'effect start_situation = { type = situation_voidworm_plague }')
            sl, _ = ok_body(h, 'get_situation_log')
            sit = sl.get('situations') or []
        must(sit, 'no active situation after console effect start_situation')
        sid = sit[0].get('situation_id', sit[0].get('id'))
        approaches = sit[0].get('approaches') or []
        key = approaches[0].get('key') if approaches else sit[0].get('current_approach')
        must(key, 'no approach available on situation: %s' % sit[0])
        action_ok(h, 'set_situation_approach', {'situation_id': sid, 'approach_key': key})
        action_err(h, 'set_situation_approach', {'situation_id': 999999, 'approach_key': 'not_real'})
        return 'situation %s approach %s' % (sid, key)

    # ---- planets / construction ------------------------------------------
    @t('start_terraforming')
    def _():
        opt = S.get('terraform_opt') or {'target_planet_class': 'pc_tropical', 'link_index': 0}
        action_ok(h, 'start_terraforming', {
            'planet_id': PLANET_EARTH, 'target_class': opt['target_planet_class'],
            'link_index': opt['link_index']})
        action_err(h, 'start_terraforming',
                   {'planet_id': 999999, 'target_class': 'pc_tropical', 'link_index': 0},
                   codes=('NOT_FOUND',))
        return 'started terraform -> %s; unknown planet rejected' % opt['target_planet_class']

    @t('cancel_terraforming')
    def _():
        action_ok(h, 'cancel_terraforming', {'planet_id': PLANET_EARTH})
        action_err(h, 'cancel_terraforming', {'planet_id': 1},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'cancelled terraforming on Earth; planet 1 rejected'

    @t('set_job_priority')
    def _():
        action_ok(h, 'set_job_priority', {'planet_id': PLANET_EARTH, 'job_key': 'physicist'})
        action_err(h, 'set_job_priority',
                   {'planet_id': PLANET_EARTH, 'job_key': 'not_a_real_job'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'prioritized physicist; bad job rejected'

    @t('set_job_workforce_limit')
    def _():
        action_ok(h, 'set_job_workforce_limit',
                  {'planet_id': PLANET_EARTH, 'job_key': 'physicist', 'limit': 30})
        action_err(h, 'set_job_workforce_limit',
                   {'planet_id': PLANET_EARTH, 'job_key': 'not_a_real_job', 'limit': 30},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'set physicist workforce limit 30; bad job rejected'

    @t('build_district')
    def _():
        key = S.get('district_key', 'district_generator')
        action_ok(h, 'build_district', {'planet_id': PLANET_EARTH, 'district_key': key},
                  check=lambda r: must(any(t['kind_name'] == 'DISTRICT' for t in r['task_refs']),
                                       r['task_refs']))
        action_err(h, 'build_district',
                   {'planet_id': PLANET_EARTH, 'district_key': 'district_not_real_xyz'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'queued %s; bad district rejected' % key

    @t('build_building')
    def _():
        zone_id, bkey = S.get('building', (1, 'building_research_lab_1'))
        action_ok(h, 'build_building',
                  {'planet_id': PLANET_EARTH, 'building_key': bkey, 'zone_id': zone_id})
        action_err(h, 'build_building',
                   {'planet_id': PLANET_EARTH, 'building_key': 'building_not_real_xyz',
                    'zone_id': -1},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'queued %s in zone %d; bad building rejected' % (bkey, zone_id)

    @t('clear_blocker')
    def _():
        cb, _ = ok_body(h, 'get_clearable_blockers', {'planet_id': PLANET_EARTH})
        blocker = next((x for x in cb['blockers'] if x.get('can_clear')), cb['blockers'][0])
        action_ok(h, 'clear_blocker',
                  {'planet_id': PLANET_EARTH, 'deposit_id': blocker['deposit_id'],
                   'deposit_key': blocker['key']})
        action_err(h, 'clear_blocker',
                   {'planet_id': PLANET_EARTH, 'deposit_id': 999999, 'deposit_key': 'd_nope'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'queued blocker %s; bad deposit rejected' % blocker['key']

    @t('recruit_planet_army')
    def _():
        action_ok(h, 'recruit_planet_army',
                  {'planet_id': PLANET_EARTH, 'army_key': 'assault_army', 'species_id': -1})
        action_err(h, 'recruit_planet_army',
                   {'planet_id': PLANET_EARTH, 'army_key': 'not_real_army', 'species_id': -1},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'queued assault_army; bad army key rejected'

    @t('set_district_zone')
    def _():
        az, _ = ok_body(h, 'get_available_district_zones', {'planet_id': PLANET_EARTH})
        target = None
        for d in az['districts']:
            for s in d['slots']:
                if s.get('buildable_zones'):
                    z = s['buildable_zones'][0]['zone']
                    target = {'planet_id': PLANET_EARTH, 'district_id': d['district_id'],
                              'slot': s['slot'], 'zone_key': z}
                    break
            if target:
                break
        if target is None:
            target = {'planet_id': PLANET_EARTH, 'district_id': 0, 'slot': 1,
                      'zone_key': 'zone_research'}
        action_ok(h, 'set_district_zone', target)
        action_err(h, 'set_district_zone',
                   {'planet_id': PLANET_EARTH, 'district_id': 0, 'slot': 1,
                    'zone_key': 'zone_not_real_xyz'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'queued zone %s district %s slot %s; bad zone rejected' % (
            target['zone_key'], target['district_id'], target['slot'])

    @t('upgrade_building')
    def _():
        pd, _ = ok_body(h, 'get_planet_details', {'planet_id': PLANET_EARTH})
        buildings = []
        for d in pd.get('districts', []):
            for z in d.get('zones', []):
                for b in z.get('buildings', []):
                    buildings.append(b)
        # building_factory_1 (id 1) upgrades to building_factory_2
        target = next((b for b in buildings if b.get('key') == 'building_factory_1'), None)
        must(target is not None, 'building_factory_1 not found on Earth')
        bid = target.get('building_id', target.get('id'))
        action_ok(h, 'upgrade_building',
                  {'planet_id': PLANET_EARTH, 'building_id': bid,
                   'upgrade_to_key': 'building_factory_2'})
        action_err(h, 'upgrade_building',
                   {'planet_id': PLANET_EARTH, 'building_id': 999999,
                    'upgrade_to_key': 'building_factory_2'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'queued building_factory_1(%s) -> building_factory_2; bad building rejected' % bid

    @t('demolish_district')
    def _():
        action_ok(h, 'demolish_district',
                  {'planet_id': PLANET_EARTH, 'district_key': 'district_mining'})
        action_err(h, 'demolish_district',
                   {'planet_id': PLANET_EARTH, 'district_key': 'district_not_real_xyz'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'demolished district_mining; bad district rejected'

    @t('set_planet_army_settings')
    def _():
        action_ok(h, 'set_planet_army_settings',
                  {'planet_id': PLANET_EARTH, 'deploy_in_orbit': True,
                   'include_in_builder': True})
        # restore defaults so later recruited assault armies are stationed on the planet
        action_ok(h, 'set_planet_army_settings',
                  {'planet_id': PLANET_EARTH, 'deploy_in_orbit': False,
                   'include_in_builder': False})
        action_err(h, 'set_planet_army_settings', {'planet_id': 999999},
                   codes=('NOT_FOUND',))
        return 'toggled deploy_in_orbit/include_in_builder on then off; bad planet rejected'

    @t('cancel_construction')
    def _():
        pd, _ = ok_body(h, 'get_planet_details', {'planet_id': PLANET_EARTH})
        q = pd.get('construction_queue') or []
        must(q, 'construction queue is empty')
        item = q[-1]
        action_ok(h, 'cancel_construction', {'item_id': item['item_id']})
        action_err(h, 'cancel_construction', {'item_id': 999999},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'cancelled queued item %s (%s); bad item rejected' % (
            item['item_id'], item.get('key'))

    # ---- fleets / systems -------------------------------------------------
    @t('survey')
    def _():
        action_ok(h, 'survey', {'fleet_id': 1, 'system_id': 86, 'planet_id': -1, 'queue': False})
        action_err(h, 'survey', {'fleet_id': 1, 'system_id': 999999, 'planet_id': -1,
                                 'queue': False},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'ordered science ship 1 to survey Alpha Centauri(86); bad system rejected'

    @t('cancel_fleet_orders')
    def _():
        action_ok(h, 'cancel_fleet_orders', {'fleet_ids': [1]})
        action_err(h, 'cancel_fleet_orders', {'fleet_ids': [999999]},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'cancelled fleet 1 orders; unknown fleet rejected'

    # Now all systems are marked surveyed via console; remaining fleet/planet
    # actions rely on this prerequisite.
    @t('console survey prerequisite')
    def _():
        console(h, 'survey')
        ov, _ = ok_body(h, 'get_galaxy_overview')
        must(ov['surveyed_systems'] == 197 and ov['unsurveyed_systems'] == 0, ov['surveyed_systems'])
        return 'console survey marked 197/197 systems surveyed'

    @t('move_fleet')
    def _():
        fl, _ = ok_body(h, 'get_fleets')
        mil = [f for f in fl['fleets'] if f['ship_class'] == 'shipclass_military']
        must(mil, 'no military fleet found')
        with_ships = [f['fleet_id'] for f in mil if f['total_ships'] > 0]
        S['mil_fleet'] = (with_ships or [f['fleet_id'] for f in mil])[-1]
        fid = S['mil_fleet']
        action_ok(h, 'move_fleet', {'fleet_id': fid, 'system_id': 86, 'queue': False})
        action_err(h, 'move_fleet', {'fleet_id': 999999, 'system_id': 86, 'queue': False},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'fleet %d move ordered to system 86; bad fleet rejected' % fid

    @t('orbit_planet')
    def _():
        fid = S.get('mil_fleet', 3)
        action_ok(h, 'orbit_planet', {'fleet_id': fid, 'planet_id': PLANET_EARTH, 'queue': False})
        action_err(h, 'orbit_planet', {'fleet_id': fid, 'planet_id': 999999, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'fleet %d orbit Earth ordered; bad planet rejected' % fid

    @t('follow_fleet')
    def _():
        fid = S.get('mil_fleet', 3)
        # failure first (unknown target) then success candidates
        action_err(h, 'follow_fleet',
                   {'fleet_id': fid, 'target_fleet_id': 999999, 'attack': False, 'queue': False},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        # try own fleets with attack true/false and a foreign fleet if discoverable via snapshot
        candidates = [
            {'fleet_id': fid, 'target_fleet_id': 1, 'attack': True, 'queue': False},
            {'fleet_id': fid, 'target_fleet_id': 1, 'attack': False, 'queue': False},
        ]
        try:
            from rl.engine_client import EngineClient
            ec = EngineClient(timeout=10)
            snap = ec.snapshot()
            ec.close()
            f = snap.table('fleets')
            owners = list(f.get('owner', []))
            ids = list(f.get('fleet_id', []))
            foreign = [int(ids[i]) for i in range(len(ids))
                       if int(owners[i]) == 16]
            for f2 in foreign[:5]:
                candidates.append({'fleet_id': fid, 'target_fleet_id': f2,
                                   'attack': True, 'queue': False})
        except Exception:
            pass
        b, used = action_ok_any(h, 'follow_fleet', candidates)
        return 'follow_fleet accepted %s; bad target rejected' % used

    @t('set_fleet_stance')
    def _():
        fid = S.get('mil_fleet', 3)
        action_ok(h, 'set_fleet_stance', {'fleet_id': fid, 'stance': 'aggressive'})
        action_err(h, 'set_fleet_stance', {'fleet_id': fid, 'stance': 'not_a_stance'},
                   codes=('INVALID_PARAM',))
        return 'stance aggressive set; invalid stance rejected'

    @t('fleet_mia')
    def _():
        action_ok(h, 'fleet_mia', {'fleet_ids': [1], 'type': 'return_home'})
        action_err(h, 'fleet_mia', {'fleet_ids': [1], 'type': 'not_a_type'},
                   codes=('INVALID_PARAM',))
        return 'fleet 1 MIA return_home ordered; invalid type rejected'

    @t('upgrade_fleet')
    def _():
        fid = S.get('mil_fleet', 3)
        action_ok(h, 'upgrade_fleet', {'fleet_id': fid, 'starbase_id': -1})
        action_err(h, 'upgrade_fleet', {'fleet_id': 999999, 'starbase_id': -1},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'upgrade ordered for fleet %s; bad fleet rejected' % fid

    @t('set_fleet_template_quota')
    def _():
        fl, _ = ok_body(h, 'get_fleets')
        mil = next(f for f in fl['fleets'] if f['fleet_id'] == S.get('mil_fleet', 3))
        designs = mil.get('designs') or []
        if designs:
            did = designs[0]['design_id']
        else:
            ds, _ = ok_body(h, 'get_ship_designs')
            did = next(d['design_id'] for d in ds['designs'] if d['ship_size'] == 'corvette')
        fid = mil['fleet_id']
        action_ok(h, 'set_fleet_template_quota',
                  {'fleet_id': fid, 'design_id': did, 'target_quota': 5})
        action_err(h, 'set_fleet_template_quota',
                   {'fleet_id': 999999, 'design_id': did, 'target_quota': 5},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'fleet %d design %d quota -> 5; bad fleet rejected' % (fid, did)

    @t('reinforce_fleet')
    def _():
        # after raising the template quota the fleet has a deficit and can reinforce
        fl, _ = ok_body(h, 'get_fleets')
        fid = S.get('mil_fleet', 3)
        action_ok(h, 'reinforce_fleet', {'fleet_id': fid})
        action_err(h, 'reinforce_fleet', {'fleet_id': 999999},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'reinforced fleet %d after quota increase; bad fleet rejected' % fid

    @t('claim_system')
    def _():
        candidates = []
        try:
            from rl.engine_client import EngineClient
            ec = EngineClient(timeout=10)
            snap = ec.snapshot()
            ec.close()
            s = snap.table('systems')
            owners = list(s.get('owner', []))
            ids = list(s.get('id', []))
            for i in range(len(ids)):
                o = int(owners[i])
                if o != 0xFFFFFFFF and o != 0:
                    candidates.append({'system_id': int(ids[i]), 'remove': False, 'count': 1})
        except Exception:
            pass
        # console-visible fallback known system ids
        for sid in (19, 86, 1, 2, 3):
            candidates.append({'system_id': sid, 'remove': False, 'count': 1})
        must(candidates, 'no candidate system for claim')
        b, used = action_ok_any(h, 'claim_system', candidates)
        action_err(h, 'claim_system', {'system_id': 999999, 'remove': False, 'count': 1},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'claim succeeded on %s; bad system rejected' % used['system_id']

    # ---- ship designs / construction -------------------------------------
    @t('build_ship')
    def _():
        build = S.get('ships_buildable') or []
        must(build, 'get_buildable_ships returned nothing earlier')
        col = next((x for x in build if x.get('colony_ship')), None)
        if col is None:
            col = next((x for x in build if x.get('ship_size') == 'colonizer'), None)
        vult = next((x for x in build if x.get('ship_size') == 'corvette'), build[0])
        target = vult
        S['ship_design_id'] = target['design_id']
        action_ok(h, 'build_ship',
                  {'design_id': target['design_id'], 'starbase_id': -1, 'system_id': 0,
                   'count': 1, 'species_id': -1})
        action_err(h, 'build_ship',
                   {'design_id': 999999, 'starbase_id': -1, 'system_id': 0,
                    'count': 1, 'species_id': -1},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        if col:
            S['colony_design_id'] = col['design_id']
        else:
            S['colony_design_id'] = None
        ctor = next((x for x in build if x.get('ship_size') == 'constructor'), None)
        S['constructor_design_id'] = ctor['design_id'] if ctor else None
        return 'queued 1x %s (design %d, size %s); colony_design=%s; bad design rejected' % (
            target.get('name'), target['design_id'], target.get('ship_size'),
            S.get('colony_design_id'))

    @t('create_ship_design')
    def _():
        ds, _ = ok_body(h, 'get_ship_designs')
        corv = next((d for d in ds['designs'] if d.get('ship_size') == 'corvette'),
                    ds['designs'][0])
        name = 'E2E Corvette'
        if any(d['name'] == name for d in ds['designs']):
            old = next(d for d in ds['designs'] if d['name'] == name)
            action_ok(h, 'delete_ship_design', {'design_id': old['design_id']})
        cat, _ = ok_body(h, 'get_ship_design_catalog', {'unlocked_only': True})
        alt_components = []
        for cset in cat.get('components') or []:
            for v in cset.get('variants') or []:
                if v.get('is_unlocked') and v.get('component_key'):
                    alt_components.append(v)
        slot_edit = None
        core_edit = None
        for si, sec in enumerate(corv.get('sections') or []):
            for sl in sec.get('slots') or []:
                ck = sl.get('component_key') or ''
                if not ck:
                    continue
                det, _ = ok_body(h, 'get_component_details', {'key': ck})
                cur = None
                for v in det.get('variants') or []:
                    if v.get('component_key') == ck:
                        cur = v
                        break
                want_size = sl.get('size') or (cur or {}).get('size')
                want_tk = sl.get('type_kind')
                if want_tk is None and cur is not None:
                    want_tk = cur.get('type_kind')
                for v in alt_components:
                    vk = v.get('component_key')
                    if not vk or vk == ck:
                        continue
                    if want_size and v.get('size') and want_size != v.get('size'):
                        continue
                    if want_tk is not None and v.get('type_kind') is not None and \
                            want_tk != v.get('type_kind'):
                        continue
                    slot_edit = {
                        'component_key': vk,
                        'section_index': si,
                        'section_name': sec.get('name', ''),
                        'slot_index': sl.get('slot_index'),
                        'slot_name': sl.get('slot_name', ''),
                    }
                    break
                if slot_edit:
                    break
            if slot_edit:
                break
        cores = []
        if not slot_edit:
            for c in corv.get('core_components') or []:
                ck = c.get('component_key') or ''
                if not ck:
                    continue
                det, _ = ok_body(h, 'get_component_details', {'key': ck})
                cur_set = det.get('set_key')
                for v in alt_components:
                    vk = v.get('component_key')
                    vset = v.get('set_key')
                    if not vk or vk == ck or not v.get('is_unlocked'):
                        continue
                    if cur_set and vset and vset != cur_set:
                        continue
                    core_edit = vk
                    break
                if core_edit:
                    cores = [core_edit]
                    break
        must(slot_edit or core_edit, 'found no alternative unlocked component for design edit')
        action_ok(h, 'create_ship_design',
                  {'ship_size': corv['ship_size'], 'name': name,
                   'slots': [slot_edit] if slot_edit else [], 'core_components': cores})
        ds2, _ = ok_body(h, 'get_ship_designs')
        created = next((d for d in ds2['designs'] if d['name'] == name), None)
        must(created is not None, 'new design not listed by get_ship_designs')
        S['new_design_id'] = created['design_id']
        S['created_slot_edit'] = slot_edit
        S['created_cores'] = cores
        action_err(h, 'create_ship_design',
                   {'ship_size': 'not_a_hull', 'name': 'Bad Hull', 'slots': [], 'cores': []},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'created design %s (id %s) with %s; bad hull rejected' % (
            name, created['design_id'],
            ('slot ' + slot_edit['component_key']) if slot_edit else ('core ' + core_edit))

    @t('update_ship_design')
    def _():
        did = S.get('new_design_id')
        must(did is not None, 'no created design from previous test')
        c = action_result(h, 'update_ship_design',
                          {'design_id': did, 'name': 'E2E Corvette', 'slots': [], 'cores': []})
        if c.is_error:
            # empty edit may be refused; change another component instead
            ds, _ = ok_body(h, 'get_ship_designs')
            cur = next(d for d in ds['designs'] if d['design_id'] == did)
            cat, _ = ok_body(h, 'get_ship_design_catalog', {'unlocked_only': True})
            alt = None
            for si, sec in enumerate(cur.get('sections') or []):
                for sl in sec.get('slots') or []:
                    ck = sl.get('component_key') or ''
                    if not ck:
                        continue
                    for cset in cat.get('components') or []:
                        for v in cset.get('variants') or []:
                            vk = v.get('component_key')
                            if not vk or vk == ck or not v.get('is_unlocked'):
                                continue
                            if sl.get('size') and v.get('size') and sl['size'] != v['size']:
                                continue
                            if sl.get('type_kind') is not None and v.get('type_kind') is not None \
                                    and sl['type_kind'] != v['type_kind']:
                                continue
                            alt = {'component_key': vk, 'section_index': si,
                                   'section_name': sec.get('name', ''),
                                   'slot_index': sl.get('slot_index'),
                                   'slot_name': sl.get('slot_name', '')}
                            break
                        if alt:
                            break
                    if alt:
                        break
                if alt:
                    break
            must(alt, 'update_ship_design empty edit failed and no alternate component found: %s' % c.text[:200])
            action_ok(h, 'update_ship_design',
                      {'design_id': did, 'name': 'E2E Corvette', 'slots': [alt], 'cores': []})
        action_err(h, 'update_ship_design',
                   {'design_id': did, 'name': 'Renamed Not Supported', 'slots': [], 'cores': []},
                   codes=('INVALID_PARAM', 'NOT_FOUND', 'ENGINE_REJECTED'))
        return 'updated design %s; bad rename rejected' % did

    @t('delete_ship_design')
    def _():
        did = S.get('new_design_id')
        must(did is not None, 'no created design from previous test')
        action_ok(h, 'delete_ship_design', {'design_id': did})
        ds, _ = ok_body(h, 'get_ship_designs')
        must(all(d['design_id'] != did for d in ds['designs']), 'design still listed')
        action_err(h, 'delete_ship_design', {'design_id': 999999},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'deleted design %s; bad design rejected' % did

    # ---- colonies / armies / trade / species / galaxy --------------------
    @t('build_outpost')
    def _():
        fs, _ = ok_body(h, 'find_systems', {'purpose': 'outpost', 'limit': 10})
        rows = [s for s in fs.get('systems', []) if s.get('can_build')]
        must(rows, 'no outpost-buildable system after survey: %s' % fs.get('systems', [])[:2])
        col, _ = ok_body(h, 'find_systems', {'purpose': 'colonizable', 'limit': 10})
        col_systems = {p.get('system_id') for p in (col.get('planets') or [])
                       if p.get('system_id') is not None}
        pick = next((r for r in rows if r['id'] in col_systems), rows[0])
        S['outpost_system'] = pick['id']
        action_ok(h, 'build_outpost',
                  {'fleet_id': 2, 'system_id': pick['id'], 'queue': False})
        action_err(h, 'build_outpost', {'fleet_id': 2, 'system_id': 999999, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'outpost ordered at surveyed system %s (colonizable planets: %s); bad system rejected' % (
            pick['id'], sorted(col_systems))

    @t('set_monthly_trade')
    def _():
        order_args = {'resource': 'minerals', 'action': 'buy', 'amount': 100,
                      'price_limit': 3, 'cancel': False, 'order_id': -1}
        action_ok(h, 'set_monthly_trade', order_args,
                  check=lambda r: must(any(t['kind_name'] == 'MONTHLY_TRADE' for t in r['task_refs']),
                                       r['task_refs']))
        mk, _ = ok_body(h, 'get_market')
        orders = mk.get('monthly_trades') or []
        must(orders, 'monthly trade order not visible in get_market')
        oid = orders[0].get('order_id', orders[0].get('id'))
        action_ok(h, 'set_monthly_trade',
                  {'resource': 'minerals', 'action': 'buy', 'amount': 100,
                   'price_limit': 3, 'cancel': True, 'order_id': oid})
        mk2, _ = ok_body(h, 'get_market')
        must(mk2.get('active_monthly_trades_count') == 0, mk2.get('active_monthly_trades_count'))
        action_err(h, 'set_monthly_trade',
                   {'resource': 'not_a_resource', 'action': 'buy', 'amount': 100,
                    'price_limit': 3, 'cancel': False, 'order_id': -1},
                   codes=('NOT_FOUND',))
        return 'created order %s (visible in get_market) then cancelled; bad resource rejected' % oid

    @t('market_trade')
    def _():
        res0, _ = ok_body(h, 'get_resources')
        r0 = {k: v['stockpile'] for k, v in res0['resources'].items()}
        b = action_ok(h, 'market_trade', {'resource': 'minerals', 'action': 'buy', 'units': 100})
        deltas = [x['stock_delta'] for x in b['instant_changes']['resources']]
        must(any(abs(x - 100.0) < 1e-6 for x in deltas) and any(x < 0 for x in deltas),
             b['instant_changes'])
        res1, _ = ok_body(h, 'get_resources')
        r1 = {k: v['stockpile'] for k, v in res1['resources'].items()}
        must(abs(r1['minerals'] - (r0['minerals'] + 100.0)) < 1e-3,
             (r0['minerals'], r1['minerals']))
        paid = [k for k in r0 if k != 'minerals' and r1[k] < r0[k] - 1.0]
        must(paid, 'no settlement resource decreased: %s' % {
            k: (r0[k], r1[k]) for k in r0 if abs(r0[k] - r1[k]) > 1e-6})
        action_err(h, 'market_trade', {'resource': 'not_a_resource', 'action': 'buy', 'units': 1},
                   codes=('NOT_FOUND',))
        return 'bought 100 minerals (paid %s); instant_changes match get_resources; bad resource rejected' % (
            ','.join(paid))

    @t('enact_planetary_decision')
    def _():
        key = S.get('decision_key', 'decision_planet_luxuries_boost')
        action_ok(h, 'enact_planetary_decision',
                  {'planet_id': PLANET_EARTH, 'decision_key': key})
        action_err(h, 'enact_planetary_decision',
                   {'planet_id': PLANET_EARTH, 'decision_key': 'decision_not_real_xyz'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'enacted %s; bad decision rejected' % key

    @t('create_species_template')
    def _():
        traits = ','.join(S.get('human_traits', [
            'trait_organic', 'trait_adaptive', 'trait_nomadic', 'trait_wasteful',
            'trait_pc_continental_preference']))
        g0, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
        before_ids = {x['species_id'] for x in g0.get('species', [])}
        action_ok(h, 'create_species_template',
                  {'base_species_id': 1, 'name': 'E2E Template', 'traits': traits})
        g1, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
        new = [x for x in g1.get('species', []) if x['species_id'] not in before_ids]
        must(new, 'new species template not found in galaxy species list')
        tid = new[-1]['species_id']
        S['template_id'] = tid
        action_err(h, 'create_species_template',
                   {'base_species_id': 999999, 'name': 'Bad', 'traits': traits},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'created template species %s; bad base species rejected' % tid

    @t('modify_species_template')
    def _():
        tid = S.get('template_id')
        must(tid is not None, 'no template from create_species_template')
        traits = ','.join(S.get('human_traits', ['trait_organic', 'trait_adaptive',
                                                 'trait_nomadic', 'trait_wasteful',
                                                 'trait_pc_continental_preference']))
        g0, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
        before = {x['species_id'] for x in g0.get('species', [])}
        action_ok(h, 'modify_species_template',
                  {'template_species_id': tid, 'name': 'E2E Template', 'traits': traits})
        g1, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
        new_ids = [x['species_id'] for x in g1.get('species', [])
                   if x.get('name') == 'E2E Template' and x['species_id'] not in before]
        if new_ids:
            S['template_id'] = max(new_ids)
        action_err(h, 'modify_species_template',
                   {'template_species_id': 999999, 'name': 'Bad', 'traits': traits},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'modified template %s -> active template id %s; bad species id rejected' % (
            tid, S.get('template_id'))

    @t('apply_species_template')
    def _():
        tid = S.get('template_id')
        must(tid is not None, 'no template from create_species_template')
        c = action_result(h, 'apply_species_template',
                          {'template_species_id': tid, 'colony_ids': '0'})
        used = tid
        if c.is_error:
            # Debug info: list galaxy templates then retry with a freshly created template
            g, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
            tmpls = [(x['species_id'], x.get('name'), x.get('base_species_id'), x.get('is_template'))
                     for x in g.get('species', []) if x.get('is_template')]
            traits = ','.join(S.get('human_traits', [
                'trait_organic', 'trait_adaptive', 'trait_nomadic', 'trait_wasteful',
                'trait_pc_continental_preference']))
            before = {x['species_id'] for x in g.get('species', [])}
            action_ok(h, 'create_species_template',
                      {'base_species_id': 1, 'name': 'E2E Apply Template', 'traits': traits})
            g2, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
            newer = [x['species_id'] for x in g2.get('species', [])
                     if x['species_id'] not in before]
            must(newer, 'fresh apply template not created (templates=%s; first_error=%s)' % (
                tmpls, c.text[:160]))
            used = max(newer)
            c = action_result(h, 'apply_species_template',
                              {'template_species_id': used, 'colony_ids': '0'})
            must(not c.is_error and c.body.get('status') in ('APPLIED', 'QUEUED'),
                 'apply failed for %s (%s) and fresh template %s (%s) (templates=%s)' % (
                     tid, 'ERR', used, c.text[:160], tmpls))
        else:
            must(c.body.get('status') in ('APPLIED', 'QUEUED'),
                 'apply status unexpected: %s' % c.text[:200])
        action_err(h, 'apply_species_template',
                   {'template_species_id': 999999, 'colony_ids': '0'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'applied template %s to colony 0; bad template rejected' % used

    @t('delete_species_template')
    def _():
        traits = ','.join(S.get('human_traits', [
            'trait_organic', 'trait_adaptive', 'trait_nomadic', 'trait_wasteful',
            'trait_pc_continental_preference']))
        g0, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
        before = {x['species_id'] for x in g0.get('species', [])}
        action_ok(h, 'create_species_template',
                  {'base_species_id': 1, 'name': 'E2E Delete Me', 'traits': traits})
        g1, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
        new = [x for x in g1.get('species', []) if x['species_id'] not in before]
        must(new, 'delete-test template was not created')
        tid = new[-1]['species_id']
        action_ok(h, 'delete_species_template', {'species_id': tid})
        gone = False
        for _ in range(10):
            g2, _ = ok_body(h, 'get_species', {'mode': 'galaxy'})
            emp, _ = ok_body(h, 'get_species')
            in_galaxy = any(x['species_id'] == tid for x in g2.get('species', []))
            in_emp = any(x['species_id'] == tid for x in emp.get('species', []))
            if not in_galaxy:
                gone = True
                break
            if not in_emp:
                # no longer an owned template (tombstone may remain in galaxy DB for a tick)
                gone = True
                break
            time.sleep(0.2)
        must(gone, 'deleted template still owned/listed in species reads')
        action_err(h, 'delete_species_template', {'species_id': 999999},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'created and deleted throwaway template %s; bad species rejected' % tid

    @t('ascend_colony')
    def _():
        b = action_result(h, 'ascend_colony', {'planet_id': PLANET_EARTH})
        if b.is_error:
            # tier 1 needs 3 ascension perks; finishing tradition trees opens perk slots
            console(h, 'activate_all_traditions')
            for perk in ('ap_technological_ascendancy', 'ap_one_vision',
                         'ap_imperial_prerogative', 'ap_mastery_of_nature',
                         'ap_interstellar_dominion', 'ap_world_shaper',
                         'ap_galactic_force_projection'):
                console(h, 'activate_ascension_perk ' + perk)
            b = action_result(h, 'ascend_colony', {'planet_id': PLANET_EARTH})
        must(not b.is_error and b.body.get('status') in ('APPLIED', 'QUEUED'),
             'ascend_colony failed: %s' % b.text[:300])
        action_err(h, 'ascend_colony', {'planet_id': 1}, codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'ascended Earth colony; planet without colony rejected'

    @t('resolve_event')
    def _():
        action_err(h, 'resolve_event', {'window_id': 999999, 'option_index': 0},
                   codes=('NOT_FOUND',))
        ev, _ = ok_body(h, 'get_active_events')
        must(ev, 'expected tutorial/first-contact event windows after setup commands')
        resolved = dismiss_all_events(h)
        must(resolved, 'no active event window could be resolved')
        ev2, _ = ok_body(h, 'get_active_events')
        if ev2:
            resolved += dismiss_all_events(h)
            ev2, _ = ok_body(h, 'get_active_events')
        must(len(ev2) < len(ev), 'active events did not decrease: %d -> %d' % (len(ev), len(ev2)))
        return 'resolved %d event window(s) via resolve_event; remaining=%d' % (
            len(resolved), len(ev2))

    @t('open_notification')
    def _():
        no, _ = ok_body(h, 'get_notifications')
        idx = no[0]['index']
        action_ok(h, 'open_notification', {'index': idx})
        action_err(h, 'open_notification', {'index': 999999},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'opened notification %d; bad index rejected' % idx

    @t('open_alert')
    def _():
        action_err(h, 'open_alert', {'alert_id': 999999},
                   codes=('INVALID_PARAM', 'NOT_FOUND', 'ENGINE_REJECTED'))
        al, _ = ok_body(h, 'get_alerts')
        if not al:
            console(h, 'tweakergui alerts.showall')
            al, _ = ok_body(h, 'get_alerts')
        if not al:
            raise SkipTest('failure path verified; no visible alert banners in headless state')
        aid = al[0].get('alert_id', al[0].get('id'))
        action_ok(h, 'open_alert', {'alert_id': aid})
        return 'opened alert %s; bad alert rejected' % aid

    # ---- remaining fleet/army actions that need instant completion -------
    @t('armies completion via instant_build + unpause')
    def _():
        # clear any tutorial/first-contact popups so unpaused simulation can progress
        dismiss_all_events(h)
        # queue a second assault army (the first was queued by recruit_planet_army),
        # a colony ship and a second construction ship; enable instant_build and let the
        # outpost order at system 86 complete so the colony ship has a valid target border.
        action_ok(h, 'recruit_planet_army',
                  {'planet_id': PLANET_EARTH, 'army_key': 'assault_army', 'species_id': -1})
        if S.get('colony_design_id'):
            action_ok(h, 'build_ship',
                      {'design_id': S['colony_design_id'], 'starbase_id': -1, 'system_id': 0,
                       'count': 1, 'species_id': -1})
        if S.get('constructor_design_id'):
            action_ok(h, 'build_ship',
                      {'design_id': S['constructor_design_id'], 'starbase_id': -1,
                       'system_id': 0, 'count': 1, 'species_id': -1})
        console(h, 'instant_build')
        set_paused(h, False)
        h.mc.call('set_speed', {'speed': 4})
        found_army = 0
        found_colony = False
        owned = 1
        end = time.time() + 32
        while time.time() < end:
            ar, _ = ok_body(h, 'get_planet_armies', {'planet_id': PLANET_EARTH})
            found_army = sum(1 for a in ar.get('armies', [])
                             if a['type_key'] == 'assault_army')
            fl, _ = ok_body(h, 'get_fleets')
            if S.get('colony_design_id'):
                if any(f['ship_class'] == 'shipclass_colonizer' for f in fl.get('fleets', [])):
                    found_colony = True
            ov, _ = ok_body(h, 'get_galaxy_overview')
            owned = ov.get('player', {}).get('owned_systems', 1)
            builders = [f['fleet_id'] for f in fl.get('fleets', [])
                        if f['ship_class'] == 'shipclass_constructor' and f['fleet_id'] != 2]
            if (found_army >= 2 and (found_colony or not S.get('colony_design_id'))
                    and owned >= 2 and (builders or not S.get('constructor_design_id'))):
                break
            idl, _ = ok_body(h, 'obs_idler')
            if idl.get('popup'):
                dismiss_all_events(h)
                set_paused(h, False)
            time.sleep(0.15)
        set_paused(h, True)
        h.mc.call('set_speed', {'speed': 1})
        console(h, 'instant_build')
        fl, _ = ok_body(h, 'get_fleets')
        builders = [f['fleet_id'] for f in fl.get('fleets', [])
                    if f['ship_class'] == 'shipclass_constructor' and f['fleet_id'] != 2]
        S['builder_fleet'] = builders[-1] if builders else 2
        S['assault_army_ready'] = found_army
        S['colony_ready'] = found_colony
        if found_army < 2:
            all_arm, _ = ok_body(h, 'get_armies')
            extra = [(a.get('army_id'), a.get('type_key'), a.get('colony_id'), a.get('embarked'))
                     for a in all_arm.get('armies', []) if a.get('type_key') != 'defense_army']
            must(False, 'assault armies did not complete on planet under instant_build '
                        '(planet_count=%d, all_non_defense=%s)' % (found_army, extra))
        ov, _ = ok_body(h, 'get_galaxy_overview')
        sys0, _ = ok_body(h, 'get_system', {'system_id': 0})
        fleet2 = next((f for f in fl.get('fleets', []) if f['fleet_id'] == 2), {})
        return 'instant_build: assault=%d colony=%s owned_systems=%s megastructures=%s builder_fleet=%s fleet2_orders=%s' % (
            found_army, found_colony, ov.get('player', {}).get('owned_systems'),
            sys0.get('megastructure_ids'), S.get('builder_fleet'), fleet2.get('orders'))

    @t('set_species_rights')
    def _():
        sp, _ = ok_body(h, 'get_species')
        sid = sp.get('founder_species_id', 1)
        rights = sp.get('available_rights_catalog') or {}
        vals = [x['key'] for x in rights.get('living_standards', [])
                if x['key'] != 'living_standard_normal']
        target = 'living_standard_good' if 'living_standard_good' in vals else vals[0]
        action_ok(h, 'set_species_rights',
                  {'species_id': sid, 'category': 'living_standards', 'right_value': target})
        action_err(h, 'set_species_rights',
                   {'species_id': sid, 'category': 'not_a_category', 'right_value': target},
                   codes=('INVALID_PARAM', 'NOT_FOUND'))
        return 'set species %s living_standards -> %s; bad category rejected' % (sid, target)

    @t('build_megastructure')
    def _():
        spy = S.get('mega_build')
        must(spy is not None, 'no buildable megastructure data')
        sites = spy.get('sites') or []
        site = next((x for x in sites if x.get('planet_id') == 1), sites[0] if sites else {})
        fid = S.get('builder_fleet', 2)
        b = action_ok(h, 'build_megastructure',
                      {'fleet_id': fid, 'type': spy['type'], 'planet_id': site.get('planet_id', 1),
                       'system_id': -1, 'toward_system_id': -1, 'queue': False},
                      check=lambda r: must(
                          any(t['kind_name'] == 'MEGASTRUCTURE' for t in r['task_refs']),
                          r['task_refs']))
        action_err(h, 'build_megastructure',
                   {'fleet_id': fid, 'type': 'not_a_real_megastructure', 'planet_id': 1,
                    'system_id': -1, 'toward_system_id': -1, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'ordered %s at planet %s (QUEUED, task_ref MEGASTRUCTURE); bad type rejected' % (
            spy['type'], site.get('planet_id', 1))

    @t('upgrade_megastructure')
    def _():
        # The megastructure build order from build_megastructure should be visible after the
        # unpause/instant_build phase; if not, advance briefly and then fall back to a
        # console-created mega_shipyard_0 (valid while Sol has no non-gate megastructure yet).
        def find_upgrade_arg():
            sys0, _ = ok_body(h, 'get_system', {'system_id': 0})
            mids = sys0.get('megastructure_ids') or []
            for mid in reversed(mids):
                try:
                    mg, _ = ok_body(h, 'get_megastructure', {'megastructure_id': mid})
                except AssertionError:
                    continue
                ups = mg.get('upgrades') or []
                if ups:
                    u0 = ups[0]
                    tkey = u0 if isinstance(u0, str) else (u0.get('type') or u0.get('key'))
                    return {'megastructure_id': mid, 'type_key': tkey}, mg
            return None, None

        arg, mg = find_upgrade_arg()
        if arg is None:
            dismiss_all_events(h)
            console(h, 'instant_build')
            set_paused(h, False)
            h.mc.call('set_speed', {'speed': 4})
            end = time.time() + 18
            while time.time() < end:
                arg, mg = find_upgrade_arg()
                if arg is not None:
                    break
                time.sleep(0.2)
            set_paused(h, True)
            h.mc.call('set_speed', {'speed': 1})
            console(h, 'instant_build')
        if arg is None:
            console(h, 'create_megastructure mega_shipyard_0')
            arg, mg = find_upgrade_arg()
        must(arg is not None, 'no upgradable megastructure found '
                              '(built order not ready and console mega_shipyard_0 unavailable)')
        console(h, 'alloys 10000')
        console(h, 'resource unity 10000')
        action_ok(h, 'upgrade_megastructure', arg)
        action_err(h, 'upgrade_megastructure',
                   {'megastructure_id': arg['megastructure_id'], 'type_key': 'not_a_type'},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'upgrade ordered on megastructure %s (%s) -> %s; bad type rejected' % (
            arg['megastructure_id'], (mg or {}).get('type'), arg['type_key'])

    @t('disband_planet_army')
    def _():
        ar, _ = ok_body(h, 'get_planet_armies', {'planet_id': PLANET_EARTH})
        assault = next((a for a in ar['armies'] if a['type_key'] == 'assault_army'), None)
        if assault is None:
            raise SkipTest('no assault army available on Earth')
        aid = assault['army_id']
        action_ok(h, 'disband_planet_army', {'planet_id': PLANET_EARTH, 'army_id': aid})
        # SetToBeKilled armies disappear on the next daily update; advance briefly so the
        # remaining assault army is clean for embark_all_armies.
        set_paused(h, False)
        h.mc.call('set_speed', {'speed': 4})
        end = time.time() + 5
        gone = False
        while time.time() < end:
            ar2, _ = ok_body(h, 'get_planet_armies', {'planet_id': PLANET_EARTH})
            if all(a['army_id'] != aid for a in ar2.get('armies', [])):
                gone = True
                break
            idl, _ = ok_body(h, 'obs_idler')
            if idl.get('popup'):
                dismiss_all_events(h)
                set_paused(h, False)
            time.sleep(0.1)
        set_paused(h, True)
        h.mc.call('set_speed', {'speed': 1})
        must(gone, 'disbanded army %s did not disappear after a daily tick' % aid)
        action_err(h, 'disband_planet_army',
                   {'planet_id': PLANET_EARTH, 'army_id': 999999},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        return 'disbanded assault army %s and removed after daily tick; bad army id rejected' % aid

    @t('embark_all_armies')
    def _():
        # ensure an assault army exists (recruit again if previous was disbanded)
        ar, _ = ok_body(h, 'get_planet_armies', {'planet_id': PLANET_EARTH})
        if not any(a['type_key'] == 'assault_army' for a in ar['armies']):
            if not S.get('assault_army_ready'):
                raise SkipTest('no assault army on planet')
            raise SkipTest('assault army unavailable after disband')
        action_ok(h, 'embark_all_armies', {'planet_id': PLANET_EARTH})
        action_err(h, 'embark_all_armies', {'planet_id': 999999}, codes=('NOT_FOUND',))
        return 'embarked all assault armies on Earth; bad planet rejected'

    @t('land_armies')
    def _():
        # try to land the embarked army fleet on the home colony; engine may reject
        # friendly landings, in which case the failure path is still validated.
        action_err(h, 'land_armies', {'fleet_id': S.get('mil_fleet', 3), 'planet_id': 999999,
                                      'queue': False}, codes=('NOT_FOUND',))
        fl, _ = ok_body(h, 'get_fleets')
        transport = next((f for f in fl['fleets']
                          if f['ship_class'] in ('shipclass_transport',)), None)
        if transport is None:
            raise SkipTest('no embarked transport fleet after embark (engine restricts '
                           'friendly landings; failure path verified)')
        action_ok(h, 'land_armies', {'fleet_id': transport['fleet_id'],
                                     'planet_id': PLANET_EARTH, 'queue': False})
        return 'landing ordered with transport fleet %s' % transport['fleet_id']

    @t('colonize')
    def _():
        action_err(h, 'colonize',
                   {'fleet_id': 2, 'planet_id': 999999, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        fs, _ = ok_body(h, 'find_systems', {'purpose': 'colonizable', 'limit': 10})
        planets = fs.get('planets') or []
        must(planets, 'find_systems colonizable returned no planets after survey: %s' % fs)
        fl, _ = ok_body(h, 'get_fleets')
        colony_fleets = [f for f in fl['fleets'] if f['ship_class'] == 'shipclass_colonizer']
        if not colony_fleets:
            raise SkipTest('colonizable planets found but no colony ship completed')
        cf = colony_fleets[0]['fleet_id']
        cand = next((p for p in planets if p.get('can_colonize')), None)
        must(cand is not None, 'no colonizable candidate inside borders: %s' % planets[:2])
        # move the colony ship to the target system and let it arrive
        action_ok(h, 'move_fleet',
                  {'fleet_id': cf, 'system_id': cand['system_id'], 'queue': False})
        dismiss_all_events(h)
        set_paused(h, False)
        h.mc.call('set_speed', {'speed': 4})
        seen_move = False
        arrived = False
        end = time.time() + 25
        while time.time() < end:
            fl, _ = ok_body(h, 'get_fleets')
            f = next((x for x in fl['fleets'] if x['fleet_id'] == cf), None)
            orders = (f or {}).get('orders', '')
            if orders and orders != 'No orders':
                seen_move = True
            elif seen_move or not orders:
                arrived = True
                break
            idl, _ = ok_body(h, 'obs_idler')
            if idl.get('popup'):
                dismiss_all_events(h)
                set_paused(h, False)
            time.sleep(0.1)
        set_paused(h, True)
        h.mc.call('set_speed', {'speed': 1})
        must(arrived, 'colony ship %s did not reach system %s' % (cf, cand['system_id']))
        c = action_result(h, 'colonize',
                          {'fleet_id': cf, 'planet_id': cand['planet_id'], 'queue': False})
        must(not c.is_error and c.body.get('status') in ('APPLIED', 'QUEUED'),
             'colonize rejected: %s' % c.text[:250])
        action_err(h, 'colonize', {'fleet_id': cf, 'planet_id': 999999, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        return 'colonize ordered with fleet %s -> planet %s (%s); bad planet rejected' % (
            cf, cand['planet_id'], cand.get('planet'))

    @t('collect_data')
    def _():
        action_err(h, 'collect_data',
                   {'fleet_id': 1, 'project_id': -1, 'system_id': -1, 'queue': False},
                   codes=('INVALID_PARAM',))
        sl, _ = ok_body(h, 'get_situation_log')
        projs = sl.get('special_projects') or []
        p = next((x for x in projs if x.get('key') == 'ENIGMATIC_UPLIFTING'), None)
        if p is None:
            console(h, 'effect enable_special_project = { name = ENIGMATIC_UPLIFTING '
                       'owner = root location = capital_scope }')
            sl, _ = ok_body(h, 'get_situation_log')
            projs = sl.get('special_projects') or []
            p = next((x for x in projs if x.get('key') == 'ENIGMATIC_UPLIFTING'), None)
        must(p is not None,
             'console effect did not create ENIGMATIC_UPLIFTING project: %s' % projs)
        pid = p.get('project_id', p.get('id', p.get('special_project_id')))
        must(pid is not None, 'special project has no id: %s' % p)
        action_ok(h, 'collect_data',
                  {'fleet_id': 1, 'project_id': pid, 'system_id': -1, 'queue': False})
        return 'ordered special project %s (%s) via fleet 1' % (pid, p.get('key'))

    @t('excavate_site')
    def _():
        action_err(h, 'excavate_site',
                   {'fleet_id': 1, 'site_id': 999999, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        sys0, _ = ok_body(h, 'get_system', {'system_id': SYSTEM_SOL})
        sites = sys0.get('archaeological_sites') or []
        if not sites:
            console(h, 'effect capital_scope = { create_archaeological_site = '
                       'site_ruins_of_shallash }')
            sys0, _ = ok_body(h, 'get_system', {'system_id': SYSTEM_SOL})
            sites = sys0.get('archaeological_sites') or []
        must(sites, 'no archaeological site in Sol after console effect')
        site_id = sites[0].get('id')
        action_ok(h, 'excavate_site',
                  {'fleet_id': 1, 'site_id': site_id, 'queue': False})
        return 'ordered excavation of site %s (%s)' % (site_id, sites[0].get('type'))

    @t('explore_bypass')
    def _():
        action_err(h, 'explore_bypass',
                   {'fleet_id': 1, 'bypass_id': 999999, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        raise SkipTest('failure path verified; no explorable bypass at a fleet location')

    @t('use_bypass')
    def _():
        action_err(h, 'use_bypass',
                   {'fleet_id': 1, 'bypass_id': 999999, 'to_system_id': 86, 'queue': False},
                   codes=('NOT_FOUND', 'ENGINE_REJECTED'))
        raise SkipTest('failure path verified; no usable bypass pair in clean save')

    @t('research_anomalies')
    def _():
        action_err(h, 'research_anomalies',
                   {'fleet_id': 1, 'system_id': 999999, 'queue': False},
                   codes=('ENGINE_REJECTED', 'NOT_FOUND'))
        sl, _ = ok_body(h, 'get_situation_log')
        anomalies = sl.get('anomalies') or []
        if not anomalies:
            raise SkipTest('failure path verified; no unresearched anomaly in clean save')
        a = anomalies[0]
        sid = a.get('system_id', 86)
        action_ok(h, 'research_anomalies', {'fleet_id': 1, 'system_id': sid, 'queue': False})
        return 'ordered anomaly research in system %s' % sid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--launch', action='store_true')
    ap.add_argument('--keep-open', action='store_true')
    ap.add_argument('--report', default=os.path.join(ROOT, 'out', 'e2e_report.json'))
    ap.add_argument('--timeout', type=float, default=45.0)
    ap.add_argument('--only-read', action='store_true')
    ap.add_argument('--only-action', action='store_true')
    ap.add_argument('--filter', default=None)
    ap.add_argument('--skip', default='', help='comma-separated test-name substrings to skip')
    args = ap.parse_args()

    mc = MCPClient(timeout=args.timeout)
    h = Harness(mc, args.report)
    h.filter = args.filter
    h.skip = [x for x in args.skip.split(',') if x]
    if args.only_read:
        h.pre_only = 'read'
    elif args.only_action:
        h.pre_only = 'action'

    launched = False
    try:
        link = None
        if args.launch:
            link = launch_game(args.report)
            launched = True
        else:
            link = wait_in_game(10)
        prepare_session(h, link)

        def _alive_check():
            try:
                return link.raw('ping').strip() == 'pong'
            except Exception:
                return False

        h.alive_fn = _alive_check
        register_read_tests(h)
        register_action_tests(h)
        if not (args.only_action):
            pass
        print('[e2e] done: passed=%d failed=%d skipped=%d' % (h.passed, h.failed, h.skipped),
              flush=True)
    except Exception as e:
        print('[e2e] FATAL: %s\n%s' % (e, traceback.format_exc()), flush=True)
        h.record('harness', 'fatal', 'FAIL', str(e))
    finally:
        try:
            mc.close()
        except Exception:
            pass
        h.save()
        if (launched and not args.keep_open) or (args.launch and not args.keep_open):
            quit_game()
    return 0 if h.failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
