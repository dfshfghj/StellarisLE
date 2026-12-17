"""Preliminary offline behavior-cloning + reward-weighted RL smoke.

Reads structured trajectory JSONL (OP_TRAJECTORY_QUERY events / trajectory file), builds
(context -> action) samples from controller actions + mapped native AI commands, fits a
lightweight tabular/linear softmax policy with BC and a few reward-weighted policy-gradient
steps, and reports metrics. Pure Python (no torch/numpy required).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
from collections import defaultdict


def load_events(path):
    events = []
    if path.endswith('.json'):
        data = json.load(open(path, 'r', encoding='utf-8'))
        if isinstance(data, dict):
            data = data.get('events', [])
        events = data
    else:
        for line in open(path, 'r', encoding='utf-8'):
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events


def context_key(obs, country_id):
    if not obs:
        return 'empty'
    co = next((c for c in obs if int(c.get('country_id', -1)) == int(country_id)), None)
    if not co:
        return 'no_country'
    res = co.get('research') or {}
    active = tuple(1 if ((res.get(a) or {}).get('current') or {}).get('is_researching') else 0
                   for a in ('physics', 'society', 'engineering'))
    planets = len(co.get('planets') or [])
    fleets = len(co.get('fleets') or [])
    return '%s|p%d|f%d|%s' % (country_id, min(planets, 5), min(fleets, 12), ''.join(map(str, active)))


def build_samples(events):
    opportunities = {}
    for e in events:
        if e.get('type') == 'opportunity':
            opportunities[e.get('request_id')] = e.get('observation')
    samples = []
    for e in events:
        if e.get('type') == 'controller_action':
            action = e.get('action')
            if not action:
                continue
            stage = e.get('stage')
            reward = 1.0 if stage == 'executed' else (-0.5 if stage in
                                                        ('rejected', 'validated_rejected')
                                                        else 0.1)
            cid = e.get('country_id', 0)
            ctx = context_key(opportunities.get(e.get('request_id')), cid)
            samples.append({'ctx': ctx, 'action': action, 'reward': reward,
                            'source': 'controller', 'params': e.get('params')})
        elif e.get('type') == 'native_command' and not e.get('suppressed'):
            mapped = e.get('mapped_action') or e.get('command')
            if not mapped:
                continue
            cid = e.get('country_id', 0)
            samples.append({'ctx': 'native|%s' % cid, 'action': 'native:' + mapped,
                            'reward': 0.8, 'source': 'native', 'params': None})
    return samples


class SoftmaxPolicy:
    def __init__(self):
        self.logits = defaultdict(lambda: defaultdict(float))  # ctx -> action -> logit

    def probs(self, ctx, actions=None):
        row = self.logits.get(ctx)
        if not row:
            # fallback to global context
            row = self.logits.get('__global__', {})
        if not row:
            return {}
        acts = actions if actions is not None else list(row.keys())
        vals = [row.get(a, -20.0) for a in acts]
        m = max(vals) if vals else 0.0
        exps = [math.exp(max(-50.0, v - m)) for v in vals]
        s = sum(exps) or 1.0
        return {a: e / s for a, e in zip(acts, exps)}

    def train_bc(self, samples):
        counts = defaultdict(lambda: defaultdict(float))
        for sm in samples:
            counts[sm['ctx']][sm['action']] += 1.0
            counts['__global__'][sm['action']] += 1.0
        for ctx, row in counts.items():
            total = sum(row.values()) or 1.0
            for act, n in row.items():
                self.logits[ctx][act] = math.log(max(1e-6, n / total))
        self.actions = sorted({sm['action'] for sm in samples})
        return self

    def policy_gradient(self, samples, lr=0.2, steps=5, rng=None):
        rng = rng or random.Random(0)
        for _ in range(steps):
            rng.shuffle(samples)
            for sm in samples:
                ctx = sm['ctx']
                row = self.logits[ctx]
                if not row:
                    row = self.logits['__global__']
                acts = list(row.keys())
                if not acts:
                    continue
                pr = self.probs(ctx, acts)
                baseline = sum(x['reward'] for x in samples) / max(1, len(samples))
                adv = sm['reward'] - baseline
                for a in acts:
                    grad = (1.0 if a == sm['action'] else 0.0) - pr.get(a, 0.0)
                    row[a] = row.get(a, 0.0) + lr * adv * grad
        return self


def evaluate(policy, samples):
    ok1 = ok3 = 0
    reward = 0.0
    for sm in samples:
        pr = policy.probs(sm['ctx'], policy.actions)
        ranked = sorted(pr.items(), key=lambda kv: -kv[1])
        top = [a for a, _ in ranked[:3]]
        if top[:1] == [sm['action']]:
            ok1 += 1
        if sm['action'] in top:
            ok3 += 1
        reward += sm['reward']
    n = max(1, len(samples))
    return {'samples': len(samples), 'top1_accuracy': ok1 / n, 'top3_accuracy': ok3 / n,
            'average_reward': reward / n}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--trajectory', required=True)
    ap.add_argument('--out', default=None)
    ap.add_argument('--train-fraction', type=float, default=0.7)
    ap.add_argument('--seed', type=int, default=0)
    args = ap.parse_args()
    events = load_events(args.trajectory)
    samples = build_samples(events)
    if not samples:
        raise SystemExit('no actionable samples in trajectory')
    rng = random.Random(args.seed)
    rng.shuffle(samples)
    n_train = max(1, int(len(samples) * args.train_fraction))
    train, test = samples[:n_train], samples[n_train:] or samples[:]
    policy = SoftmaxPolicy().train_bc(train)
    bc_metrics = evaluate(policy, test)
    policy.policy_gradient(train, rng=random.Random(args.seed + 1))
    rl_metrics = evaluate(policy, test)
    out = {
        'events': len(events),
        'samples': len(samples),
        'train_samples': len(train),
        'test_samples': len(test),
        'distinct_actions': len(policy.actions),
        'action_distribution': {a: sum(1 for s in samples if s['action'] == a)
                                for a in policy.actions},
        'bc_metrics': bc_metrics,
        'rl_metrics': rl_metrics,
        'contexts': len([c for c in policy.logits if c != '__global__']),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
