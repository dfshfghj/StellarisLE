#!/usr/bin/env python3
"""Live check for colony designation and policy actions and their candidate providers."""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rl.engine_client import EngineClient


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--country', type=int, default=0)
    ap.add_argument('--out', default=os.path.join(ROOT, 'out', 'colony_policy_test.json'))
    args = ap.parse_args()
    c = EngineClient(timeout=60.0)
    st = c.hello()
    if not st.get('in_game'):
        raise SystemExit('not in game')
    obs = c.observe([args.country])
    co = obs['countries'][0]
    cand = co.get('candidates') or {}
    planets = co.get('planets') or []
    if not planets:
        raise SystemExit('no owned planet')
    planet = planets[0]
    pid = int(planet['planet_id'])
    current = planet.get('designation_key', '')
    designations = list(cand.get('available_designations') or [])
    target = next((k for k in designations if k != current), None)
    des_res = None
    des_after = None
    if target:
        des_res = c.execute(66, [(0, args.country), (0, pid), (2, target)])
        obs2 = c.observe([args.country])
        for p in obs2['countries'][0].get('planets') or []:
            if int(p.get('planet_id', -1)) == pid:
                des_after = p.get('designation_key')
                break
    groups = list(cand.get('available_policy_groups') or [])
    options_map = cand.get('available_policy_options') or {}
    pol_res = None
    pol_pair = None
    pol_errors = []
    tried = 0
    for g in groups:
        opts = options_map.get(g) or []
        if not opts:
            continue
        for o in opts[:4]:
            tried += 1
            r = c.execute(67, [(0, args.country), (2, g), (2, o)])
            stt = str(r.get('status') or '')
            if stt in ('APPLIED', 'QUEUED', 'PENDING'):
                pol_res = r
                pol_pair = [g, o]
                break
            pol_errors.append({'policy': g, 'option': o, 'status': stt,
                               'error': r.get('error_name') or r.get('message')})
        if pol_res:
            break
        if tried >= 24:
            break
    out = {
        'country': args.country,
        'planet_id': pid,
        'current_designation': current,
        'designation_candidates': len(designations),
        'designation_target': target,
        'designation_result': des_res,
        'designation_after': des_after,
        'designation_ok': bool(des_res and des_res.get('status') == 'APPLIED' and
                               des_after == target),
        'policy_group_candidates': len(groups),
        'policy_option_groups': len(options_map),
        'policy_pair': pol_pair,
        'policy_tried': tried,
        'policy_result': pol_res,
        'policy_errors': pol_errors[:8],
        'policy_ok': bool(pol_res),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    return 0 if out['designation_ok'] and out['policy_ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
