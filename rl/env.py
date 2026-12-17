"""Repeatable training environment lifecycle wrapper.

Supports Reset, Advance, logical Checkpoint/Restore, Episode IDs, termination/truncation,
automatic pause/event handling, policy timeout/loss accounting, process recovery and
rollout data collection. Engine-side world time control is implemented by OP_ADVANCE;
OP_CHECKPOINT/OP_RESTORE snapshot controller/gate/episode configuration and clear stale
requests/receipts (game-world save/restore is intentionally left to the process loader).
"""
from __future__ import annotations

import os
import subprocess
import threading
import time

from rl.engine_client import EngineClient, EngineError
from rl.rule_policy import start_policy_thread


class EmptyPolicy:
    def decide(self, request):
        return []


class TrainingEnv:
    def __init__(self, client=None, loader_script=None, loader_log=None, max_days=None,
                 max_steps=None, timeouts_ok=True):
        self.client = client or EngineClient(timeout=30.0)
        self.loader_script = loader_script
        self.loader_log = loader_log or os.environ.get('LE_ENV_LOADER_LOG',
                                                       os.path.join('out', 'env_loader.log'))
        self.max_days = max_days
        self.max_steps = max_steps
        self.timeouts_ok = timeouts_ok
        self.episode_id = None
        self.episode_start_day = None
        self.step = 0
        self.rollout = []
        self.recovery_count = 0
        self.events_resolved = 0
        self.checkpoints = {}
        self._closed = False

    def close(self):
        if not self._closed:
            try:
                self.client.close()
            except Exception:
                pass
            self._closed = True

    def status(self):
        return self.client.controller_status()

    def list_episodes(self):
        return [self.episode_id] if self.episode_id is not None else []

    def _reconnect(self):
        try:
            self.client.close()
        except Exception:
            pass
        self.client.connect()

    def _restart_process(self):
        if not self.loader_script:
            raise EngineError('loader_script is not configured for process recovery/reset')
        os.makedirs(os.path.dirname(os.path.abspath(self.loader_log)), exist_ok=True)
        with open(self.loader_log, 'w', encoding='utf-8') as lf:
            rc = subprocess.call(['bash', self.loader_script], stdout=lf,
                                 stderr=subprocess.STDOUT, timeout=300)
        if rc != 0:
            raise EngineError('loader failed rc=%d (see %s)' % (rc, self.loader_log))
        deadline = time.monotonic() + 60.0
        ev = threading.Event()
        last = ''
        while time.monotonic() < deadline:
            try:
                self._reconnect()
                h = self.client.hello()
                if h.get('in_game'):
                    return True
                last = 'not_in_game'
            except Exception as exc:
                last = str(exc)
            ev.wait(0.5)
        raise EngineError('game did not return after restart: %s' % last)

    def reset(self, episode_id=None, restart_process=False, clear_controllers=False,
              clear_trajectory=True):
        if restart_process:
            self._restart_process()
        try:
            res = self.client.env_reset(episode_id=episode_id,
                                        clear_controllers=clear_controllers,
                                        clear_trace=True,
                                        clear_trajectory=clear_trajectory)
        except (EngineError, OSError):
            if not self.loader_script:
                raise
            self._restart_process()
            res = self.client.env_reset(episode_id=episode_id,
                                        clear_controllers=clear_controllers,
                                        clear_trace=True,
                                        clear_trajectory=clear_trajectory)
        self.episode_id = res.get('episode_id')
        self.episode_start_day = res.get('day')
        self.step = 0
        self.rollout = []
        self.events_resolved = 0
        return res

    def _dismiss_open_events(self, country_ids):
        resolved = 0
        try:
            obs = self.client.observe(country_ids)
        except Exception:
            return 0
        seen = set()
        for co in obs.get('countries', []):
            ev = co.get('events') or {}
            for w in ev.get('open_windows') or []:
                wid = int(w.get('window_id', 0))
                if wid in seen:
                    continue
                seen.add(wid)
                opts = int(w.get('option_count', 1) or 1)
                n_try = max(1, min(opts + 1, 16))
                picked = False
                for oi in range(n_try):
                    try:
                        res = self.client.execute(63, [(0, wid), (0, oi)])
                        if res.get('ok'):
                            resolved += 1
                            picked = True
                            break
                    except Exception:
                        break
                if not picked:
                    pass
        self.events_resolved += resolved
        return resolved

    def advance(self, days=1, policy=None, country_ids=None, timeout_ms=15000, speed=5,
                auto_resolve_events=True, pause_after=True):
        if self.episode_id is None:
            raise RuntimeError('call reset() before advance()')
        try:
            st0 = self.client.controller_status()
        except (EngineError, OSError):
            if not self.loader_script:
                raise
            self.recovery_count += 1
            self._restart_process()
            st0 = self.client.controller_status()
        if self.step == 0 and self.episode_start_day is None:
            self.episode_start_day = st0.get('day')
        start_day = st0.get('day', 0)
        target_days = max(1, int(days))
        if self.max_days is not None and self.episode_start_day is not None:
            remaining = int(self.max_days) - (start_day - self.episode_start_day)
            if remaining <= 0:
                return {'ok': True, 'truncated': True, 'terminated': False,
                        'day': start_day, 'days_advanced': 0, 'events_resolved': 0}
            target_days = min(target_days, max(1, remaining))
        stop = threading.Event()
        pol = policy if policy is not None else EmptyPolicy()
        req_rows = []

        def on_req(req, actions, sub, stats):
            req_rows.append({'request_id': req.get('request_id'), 'day': req.get('day'),
                             'countries': [c.get('country_id')
                                           for c in req.get('countries', [])],
                             'gate': req.get('gate'),
                             'actions': len(actions)})

        th = None
        box = {}
        if self.client.controller_status().get('controllers'):
            th, box = start_policy_thread(stop, policy=pol, poll_ms=100,
                                          on_request=on_req)
        resolved_total = 0
        retries = 0
        last_res = {}
        days_left = target_days
        truncated = False
        terminated = False
        auto_paused = False
        try:
            while days_left > 0:
                if self.max_days is not None and self.episode_start_day is not None:
                    cur = self.client.controller_status().get('day', 0)
                    if self.max_days - (cur - self.episode_start_day) <= 0:
                        truncated = True
                        break
                    days_left = min(days_left, self.max_days - (cur - self.episode_start_day))
                try:
                    res = self.client.advance(days=days_left, timeout_ms=timeout_ms,
                                              speed=speed, stop_on_popup=True,
                                              pause_after=pause_after)
                except (EngineError, OSError):
                    if retries >= 1 or not self.loader_script:
                        raise
                    retries += 1
                    self.recovery_count += 1
                    self._restart_process()
                    continue
                auto_paused = auto_paused or bool(res.get('auto_paused'))
                if res.get('terminated') or not res.get('in_game'):
                    terminated = True
                    last_res = res
                    break
                last_res = res
                cur = self.client.controller_status().get('day', 0)
                resolved_now = 0
                if auto_resolve_events:
                    cids = country_ids or [0]
                    resolved_now = self._dismiss_open_events(cids)
                    resolved_total += resolved_now
                if res.get('timed_out'):
                    break
                if res.get('popup') and not auto_resolve_events:
                    break
                if res.get('auto_paused') and resolved_now == 0:
                    break
                days_left = max(0, target_days - (cur - start_day))
        finally:
            stop.set()
            if th is not None:
                th.join(5.0)
        policy_stats = box.get('stats', {})
        policy_lost = bool(th is not None and (box.get('error') or not box.get('stats')))
        if box.get('error'):
            policy_stats = dict(policy_stats)
            policy_stats['error'] = box.get('error')
        st = self.client.controller_status()
        end_day = st.get('day', start_day)
        self.step += 1
        if self.max_steps is not None and self.step >= int(self.max_steps):
            truncated = True
        if self.max_days is not None and self.episode_start_day is not None and \
                end_day - self.episode_start_day >= int(self.max_days):
            truncated = True
        rec = {
            'step': self.step,
            'episode_id': self.episode_id,
            'start_day': start_day,
            'end_day': end_day,
            'days_advanced': end_day - start_day,
            'auto_paused': auto_paused,
            'popup': bool((last_res or {}).get('popup')),
            'events_resolved': resolved_total,
            'terminated': terminated,
            'truncated': truncated,
            'policy_stats': policy_stats,
            'policy_lost': policy_lost,
            'timeouts_total': st.get('timeouts_total', 0),
            'requests': req_rows,
            'recovery_count': self.recovery_count,
        }
        self.rollout.append(rec)
        return {
            'ok': True,
            'episode_id': self.episode_id,
            'step': self.step,
            'start_day': start_day,
            'day': end_day,
            'days_advanced': end_day - start_day,
            'auto_paused': auto_paused,
            'events_resolved': resolved_total,
            'terminated': terminated,
            'truncated': truncated,
            'policy_lost': policy_lost,
            'policy_stats': policy_stats,
            'timeouts_total': st.get('timeouts_total', 0),
            'recovery_count': self.recovery_count,
        }

    def checkpoint(self, checkpoint_id=None):
        if self.episode_id is None:
            raise RuntimeError('call reset() before checkpoint()')
        if checkpoint_id is None:
            checkpoint_id = 'cp-%s-%d' % (self.episode_id, self.step)
        res = self.client.checkpoint(checkpoint_id)
        self.checkpoints[checkpoint_id] = {
            'episode_id': self.episode_id,
            'episode_start_day': self.episode_start_day,
            'step': self.step,
            'rollout_len': len(self.rollout),
        }
        res['local'] = self.checkpoints[checkpoint_id]
        return res

    def restore(self, checkpoint_id):
        if checkpoint_id not in self.checkpoints:
            raise KeyError('unknown local checkpoint %r' % checkpoint_id)
        res = self.client.restore(checkpoint_id)
        local = self.checkpoints[checkpoint_id]
        self.episode_id = local['episode_id']
        self.episode_start_day = local['episode_start_day']
        self.step = local['step']
        self.rollout = self.rollout[:local['rollout_len']]
        res['local'] = local
        res['game_world_restored'] = False
        return res

    def query_events(self, country_ids=None):
        return self.client.poll_events(country_ids)

    def rollout_data(self):
        return list(self.rollout)
