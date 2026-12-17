#!/usr/bin/env python3
"""Live verification for additional actions with console prerequisites."""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, 'tests')):
    if p not in sys.path:
        sys.path.insert(0, p)

from rl.engine_client import EngineClient  # noqa: E402
from e2e_test import MCPClient  # noqa: E402


class MCP:
    def __init__(self):
        self.mc = MCPClient(timeout=60.0)

    def call(self, name, args=None):
        resp = self.mc.call(name, args or {})
        if resp.is_error:
            raise RuntimeError('%s failed: %s' % (name, resp.text[:300]))
        return resp.body

    def console(self, cmd):
        return self.call('run_console', {'command': cmd})

    def dismiss(self):
        for _ in range(60):
            try:
                ev = self.call('get_active_events')
            except Exception:
                break
            if not ev:
                break
            w = ev[0]
            wid = w.get('window_id')
            oi = 0
            for o in w.get('options') or []:
                if o.get('is_valid'):
                    oi = int(o.get('index', 0))
                    break
            r = self.mc.call('resolve_event', {'window_id': wid, 'option_index': oi})
            if r.is_error:
                break

    def close(self):
        self.mc.close()


def main():
    c = EngineClient(timeout=60.0)
    mcp = MCP()
    out = {}
    if not c.hello().get('in_game'):
        raise SystemExit('not in game')
    for cmd in ('research_all_technologies 0 0', 'max_resources', 'free_policies',
                'unlock_edicts', 'unlock_council_agendas', 'free_government',
                'communications', 'survey'):
        try:
            mcp.console(cmd)
        except Exception as exc:
            print('console warn', cmd, exc, flush=True)
    mcp.dismiss()
    link = None
    try:
        from linux_mcp.game_link import GameLink
        link = GameLink()
        link.set_paused(True)
    except Exception:
        pass

    obs = c.observe([0])['countries'][0]
    cand = obs.get('candidates') or {}
    fleets = [int(f.get('fleet_id', f) if isinstance(f, dict) else f)
              for f in (obs.get('fleets') or [])]
    mil = [int(f.get('fleet_id', f)) for f in (obs.get('fleets') or [])
           if isinstance(f, dict) and 'military' in str(f.get('ship_class') or '')]
    sci = [int(f.get('fleet_id', f)) for f in (obs.get('fleets') or [])
           if isinstance(f, dict) and 'science' in str(f.get('ship_class') or '')]
    out['fleet_basics'] = {'fleets': fleets[:8], 'military': mil, 'science': sci}

    # 76 return_fleet
    fid = (mil or sci or fleets or [3])[0]
    out['return_fleet'] = c.execute_by_name('return_fleet', [(0, 0), (3, [fid]), (0, 0)])
    # 73 ground support stance
    out['ground_stance'] = c.execute_by_name(
        'set_fleet_ground_support_stance', [(0, 0), (0, fid), (2, 'selective')])
    # 75 ascension perk
    perks = cand.get('available_ascension_perks') or []
    if perks:
        out['ascension_perk'] = c.execute_by_name(
            'activate_ascension_perk', [(0, 0), (2, str(perks[0]))])
    # 74 hire + assign (governor on colony 0)
    pool = cand.get('leader_pool') or []
    targets = (cand.get('leader_assign_targets') or {}).get('1') or []
    if pool and targets:
        lid = int(pool[0]['id'] if isinstance(pool[0], dict) else pool[0])
        tid = int(targets[0]['id'] if isinstance(targets[0], dict) else targets[0])
        out['hire_and_assign_leader'] = c.execute_by_name(
            'hire_and_assign_leader', [(0, 0), (0, lid), (0, 1), (0, tid), (0, 1)])
    # 71 fly_fleet_to_coordinates
    sid = (cand.get('known_systems') or [0])[0]
    if fleets:
        out['fly_to_coordinates'] = c.execute_by_name(
            'fly_fleet_to_coordinates',
            [(0, 0), (0, fid), (0, int(sid)), (1, 0), (1, 0), (0, 0), (0, 0)])
    # 70 special project: create one via console effect then research it
    try:
        mcp.console('effect enable_special_project = { name = ENIGMATIC_UPLIFTING '
                    'owner = root location = capital_scope }')
    except Exception as exc:
        print('special project console warn', exc, flush=True)
    mcp.dismiss()
    obs2 = c.observe([0])['countries'][0]
    sp = (obs2.get('candidates') or {}).get('available_special_projects') or []
    out['special_projects_after_console'] = sp
    if sp:
        out['research_special_project'] = c.execute_by_name(
            'research_special_project', [(0, 0), (1, int(sp[0]))])
    # 69 research_anomaly
    anomalies = (obs2.get('candidates') or {}).get('researchable_anomalies') or []
    sf = sci or fleets
    if anomalies and sf:
        out['research_anomaly'] = c.execute_by_name(
            'research_anomaly',
            [(0, 0), (0, int(sf[0])), (0, int(anomalies[0])), (0, 0)])
    # 68 resettle_population: allow resettlement policy, create a second colony via console
    out['set_resettlement_policy'] = c.execute_by_name(
        'set_policy', [(0, 0), (2, 'resettlement'), (2, 'resettlement_allowed')])
    colonizable = (obs2.get('candidates') or {}).get('colonizable_planets') or []
    if colonizable:
        cp = colonizable[0]
        cp_id = int(cp['id'] if isinstance(cp, dict) else cp)
        try:
            out['own_planet_console'] = mcp.console('own %d' % cp_id)
        except Exception as exc:
            out['own_planet_console'] = {'error': str(exc)}
        mcp.dismiss()
        obs3 = c.observe([0])['countries'][0]
        planets3 = (obs3.get('candidates') or {}).get('owned_planets') or []
        pops3 = (obs3.get('candidates') or {}).get('resettle_pops') or []
        out['owned_planets_after_own'] = len(planets3)
        if len(planets3) >= 2 and pops3:
            resettle_tries = []
            for tgt in planets3:
                tid = int(tgt['id'] if isinstance(tgt, dict) else tgt)
                r = c.execute_by_name(
                    'resettle_population', [(0, 0), (0, int(pops3[0])), (0, tid)])
                resettle_tries.append({'target_planet_id': tid,
                                       'status': r.get('status'),
                                       'message': str(r.get('message', ''))[:120]})
                if r.get('status') == 'APPLIED':
                    out['resettle_population'] = r
                    break
            out['resettle_tries'] = resettle_tries
    if 'resettle_population' not in out:
        obs3 = c.observe([0])['countries'][0]
        pops3 = (obs3.get('candidates') or {}).get('resettle_pops') or []
        planets3 = (obs3.get('candidates') or {}).get('owned_planets') or []
        if pops3 and planets3:
            pid = int(planets3[0]['id'] if isinstance(planets3[0], dict) else planets3[0])
            out['resettle_population'] = c.execute_by_name(
                'resettle_population', [(0, 0), (0, int(pops3[0])), (0, pid)])
    # 72 merge_fleets (two valid military fleets if available)
    if len(mil) >= 2:
        out['merge_fleets'] = c.execute_by_name(
            'merge_fleets', [(0, 0), (3, mil[:2]), (0, 0), (0, 0)])
    # 24 survey planet branch (existing action, fixed meta-ref layout)
    planets_survey = (obs2.get('candidates') or {}).get('surveyable_planets') or []
    if sf and planets_survey:
        out['survey_planet'] = c.execute_by_name(
            'survey', [(0, 0), (0, int(sf[0])), (1, -1), (1, int(planets_survey[0])), (0, 0)])
    if mcp:
        mcp.close()
    report_path = os.path.join(ROOT, 'out', 'extra_actions_test.json')
    try:
        os.makedirs(os.path.dirname(report_path), exist_ok=True)
        with open(report_path, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
