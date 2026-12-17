#!/usr/bin/env python3
"""Test the binary Engine API against the running game."""
import os
import sys
import time
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.environ.get('LE_REPO', ROOT)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from rl.engine_client import EngineClient, EngineError
from linux_mcp.game_link import GameLink
from linux_mcp.modules import galaxy, tech


def col(table, name):
    v = table[name]
    return v.tolist() if hasattr(v, 'tolist') else list(v)


def main():
    c = EngineClient()
    hello = c.hello()
    print('HELLO:', json.dumps(hello, ensure_ascii=False))
    assert hello['in_game'], 'not in game'
    assert hello['protocol_version'] == 2 and hello['schema_version'] == 1
    pong, ms = c.ping(b'hello-engine-api')
    assert pong == b'hello-engine-api'
    print('PING roundtrip: %.2f ms' % ms)

    t0 = time.perf_counter()
    cat = c.catalog()
    cat_ms = (time.perf_counter() - t0) * 1000
    res_rows = cat['tables']['resources']
    tech_rows = cat['tables']['technologies']
    print('CATALOG: %.1f ms, resources=%d techs=%d static_version=%d' % (
        cat_ms, len(col(res_rows, 'key')), len(col(tech_rows, 'key')),
        cat['static_version']))
    assert 'energy' in col(res_rows, 'key')

    times = []
    snap = None
    for _ in range(3):
        t0 = time.perf_counter()
        snap = c.snapshot()
        times.append((time.perf_counter() - t0) * 1000)
    print('SNAPSHOT: %r, wire=%d bytes, latency_ms=%s' % (
        snap, snap.meta.get('wire_bytes'), [round(x, 2) for x in times]))
    print('TABLES:', {k: len(next(iter(v.values()), [])) for k, v in snap.tables.items()})

    ctry = snap.table('countries')
    c_ids = set(int(x) for x in col(ctry, 'id'))
    print('countries=%d systems=%d hyperlanes=%d planets=%d fleets=%d research_rows=%d' % (
        len(c_ids), len(col(snap.table('systems'), 'id')),
        len(col(snap.table('hyperlanes'), 'from_system')),
        len(col(snap.table('planets'), 'planet_id')),
        len(col(snap.table('fleets'), 'fleet_id')),
        len(col(snap.table('research'), 'country_id'))))

    # Reference integrity
    bad = 0
    for owner in col(snap.table('systems'), 'owner'):
        o = int(owner)
        if o != 0xFFFFFFFF and o not in c_ids:
            bad += 1
    for owner in col(snap.table('planets'), 'owner'):
        o = int(owner)
        if o != 0xFFFFFFFF and o not in c_ids:
            bad += 1
    for owner in col(snap.table('fleets'), 'owner'):
        o = int(owner)
        if o != 0xFFFFFFFF and o not in c_ids:
            bad += 1
    assert bad == 0, 'dangling owner refs: %d' % bad
    sys_ids = set(int(x) for x in col(snap.table('systems'), 'id'))
    bads = sum(1 for sid in col(snap.table('planets'), 'system_id')
               if int(sid) != 0xFFFFFFFF and int(sid) not in sys_ids)
    assert bads == 0, 'dangling planet system refs: %d' % bads
    print('REFERENCE INTEGRITY: ok (countries=%d systems=%d)' % (len(c_ids), len(sys_ids)))

    # Cross-check against existing MCP Python readers (same running game)
    link = GameLink()
    topo = galaxy.read_topology_summary(link)
    res = link.resources()
    print('MCP topology:', topo, 'engine systems/hyperlanes:', len(sys_ids),
          len(col(snap.table('hyperlanes'), 'from_system')))
    assert len(sys_ids) == topo['systems_total'], 'system count mismatch'
    assert len(col(snap.table('hyperlanes'), 'from_system')) == topo['hyperlanes_total'], \
        'hyperlane count mismatch'
    r_energy = res['resources']['energy']['stockpile']
    une = None
    for i, cid in enumerate(col(ctry, 'id')):
        if int(cid) == hello['player_country_id']:
            une = i
            break
    if une is not None:
        eng_e = col(ctry, 'energy')[une]
        print('player country id=%d energy engine=%.2f mcp=%.2f' % (
            hello['player_country_id'], eng_e, r_energy))
        assert abs(eng_e - r_energy) < 0.05, 'resource mismatch'

    st = tech.read_state(link)
    eng_res = snap.table('research')
    cur = {}
    for i in range(len(col(eng_res, 'country_id'))):
        if int(col(eng_res, 'country_id')[i]) == hello['player_country_id'] \
                and int(col(eng_res, 'active')[i]):
            cur[int(col(eng_res, 'area')[i])] = col(eng_res, 'tech_key')[i]
    print('research engine current:', cur)
    for area, name in enumerate(('physics', 'society', 'engineering')):
        if st[name]['current']['is_researching']:
            assert cur.get(area) == st[name]['current']['key'], \
                'research mismatch area %d' % area
    print('RESEARCH CROSS-CHECK: ok')

    # ActionRegistry metadata
    acts = c.list_actions()
    act_names = [a['name'] for a in acts['actions']]
    print('ACTIONS:', [(a['id'], a['name'], a['params']) for a in acts['actions']])
    assert 'select_research' in act_names and 'toggle_edict' in act_names
    assert 'set_council_agenda' in act_names and 'activate_relic' in act_names

    # Execute path checks (no state change for these)
    cid = hello['player_country_id']
    cur0 = st['physics']['current']['key']
    r = c.select_research(cid, 0, cur0)
    print('EXECUTE already_researching:', r)
    assert r['ok'] and 'already' in r['message']
    assert r['status'] in ('APPLIED', 'QUEUED') and r['error_code'] == 0
    assert 'task_refs' in r and 'instant_changes' in r and 'dirty' in r
    r = c.select_research(cid, 0, 'tech_does_not_exist_xyz')
    print('EXECUTE unknown tech:', r)
    assert r['status'] == 'REJECTED' and r['error_code'] == 2 and not r['ok']
    r = c.select_research(cid, 9, cur0)
    print('EXECUTE bad area:', r)
    assert r['status'] == 'REJECTED' and r['error_code'] == 1
    r = c.execute(999, [])
    print('EXECUTE unknown action:', r)
    assert r['status'] == 'REJECTED' and r['error_code'] == 6
    r = c.execute(1, [(0, cid), (0, 0), (0, 123)])
    print('EXECUTE wrong param type:', r)
    assert r['status'] == 'REJECTED' and r['error_code'] == 1
    r = c.execute_by_name('toggle_edict', [(0, cid), (2, 'not_a_real_edict_xyz'), (0, 1)])
    print('EXECUTE toggle_edict invalid key:', r)
    assert r['status'] == 'REJECTED' and r['error_code'] in (2, 3)

    # Reserved protocol interface slots answer ST_NOT_IMPLEMENTED (status 10).
    from rl.engine_client import ST_NOT_IMPLEMENTED
    for name in ('observe', 'query_mask', 'advance', 'checkpoint', 'restore', 'poll_events'):
        try:
            getattr(c, name)()
            raise AssertionError('%s should be not implemented' % name)
        except EngineError as e:
            assert e.status == ST_NOT_IMPLEMENTED, (name, e.status)
    print('RESERVED OPS: observe/query_mask/advance/checkpoint/restore/poll_events -> ST_NOT_IMPLEMENTED')

    # Batch execution: stop_on_error / continue behavior
    bad = (1, [(0, cid), (0, 0), (2, 'tech_does_not_exist_xyz')])
    same = (1, [(0, cid), (0, 0), (2, cur0)])
    rb = c.execute_batch([bad, same], stop_on_error=True)
    print('BATCH stop_on_error=True:', rb)
    assert len(rb) == 1 and rb[0]['error_code'] == 2 and rb[0]['status'] == 'REJECTED'
    rb = c.execute_batch([bad, same], stop_on_error=False)
    print('BATCH continue:', rb)
    assert len(rb) == 2 and rb[0]['error_code'] == 2 and rb[1]['ok']

    if '--write-test' in sys.argv:
        cands = st['physics']['candidates']
        if cands:
            target = cands[0]['key']
            print('write-test: switch physics %s -> %s' % (cur0, target))
            rb = c.execute_batch(
                [(1, [(0, cid), (0, 0), (2, target)])], stop_on_error=True)
            print('  batch execute:', rb)
            assert len(rb) == 1 and rb[0]['ok'], rb
            assert rb[0]['status'] == 'QUEUED', rb[0]['status']
            tr = rb[0]['task_refs']
            assert any(t['kind_name'] == 'RESEARCH' and t['owner_id'] == cid
                       and t['key'] == target and t['slot'] == 0 for t in tr), tr
            assert any(d['scope_name'] == 'RESEARCH' for d in rb[0]['dirty']), rb[0]['dirty']

            def snapshot_area0():
                er = c.snapshot().table('research')
                for i in range(len(col(er, 'country_id'))):
                    if int(col(er, 'country_id')[i]) == cid and int(col(er, 'area')[i]) == 0                             and int(col(er, 'active')[i]):
                        return col(er, 'tech_key')[i]
                return None

            got = snapshot_area0()
            print('  snapshot immediately after execute:', got)
            assert got == target, 'research switch not confirmed after frame barrier'

            if len(cands) > 1:
                target2 = cands[1]['key']
                rb = c.execute_batch([
                    (1, [(0, cid), (0, 0), (2, target2)]),
                    (1, [(0, cid), (0, 0), (2, target)]),
                ], stop_on_error=False)
                print('  consecutive batch switches:', [(x['status'], x['error_code'], x['message']) for x in rb])
                assert len(rb) == 2 and rb[0]['ok'] and rb[1]['ok'], rb
                got = snapshot_area0()
                print('  snapshot after consecutive switches:', got)
                assert got == target, 'consecutive executes saw stale state'

            rb = c.execute_batch(
                [(1, [(0, cid), (0, 0), (2, cur0)])], stop_on_error=True)
            print('  restore batch:', rb)
            assert len(rb) == 1 and rb[0]['ok']
            got = snapshot_area0()
            print('  restored snapshot:', got)
            assert got == cur0, 'restore failed'
    print('ALL ENGINE API TESTS PASSED')
    c.close()


if __name__ == '__main__':
    main()
