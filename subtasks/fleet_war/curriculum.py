"""Warm-start a defensive commander and score held-out engine demonstrations."""
import argparse
import copy
import json
from pathlib import Path
import random

import torch
from .command import choices, defend, mobile
from .learning import graph, lines, episode, train, Predictor, HORIZONS


def variants(path, n, rng):
    run = json.loads((path/"run.json").read_text())
    cid, enemy = run["player_country"], run["enemy_country"]
    base = next(lines(path/"daily_observations.jsonl"))["snapshot"]
    home = next(s for s in base["systems"] if s["owner"] == cid)
    for _ in range(n):
        snap = copy.deepcopy(base)
        sid = rng.choice(home["lanes"])
        ready = [f for f in snap["fleets"] if mobile(f)]
        for f in ready:
            f["ships"] = rng.randint(1, 8)
            f["power"] = f["ships"]*rng.uniform(14, 24)
        snap["visible_enemies"] = [f for f in snap["visible_enemies"] if f["owner_id"] != enemy]
        if rng.random() > .12:
            strength = sum(f["power"] for f in ready)*rng.uniform(.35, 1.75)
            snap["visible_enemies"].append(dict(owner_id=enemy, system_id=sid,
                ship_class="shipclass_military", power=strength, ships=max(1, round(strength/19)),
                in_combat=False))
        labels = []
        for f in ready:
            options = choices(snap, f)
            if options:
                dest = defend(snap, cid, enemy, f, options)
                labels.append((f, options, 0 if dest is None else 1+sorted(options).index(dest)))
        if labels:
            yield graph(snap, cid, enemy), labels


@torch.no_grad()
def evaluate(checkpoint, paths, *, by_mode=False):
    net = Predictor(checkpoint, 0, 1).model
    count = torch.zeros(len(HORIZONS), 3)
    decision = {"move": [0, 0], "hold": [0, 0]}
    groups = {}
    for path in paths:
        if by_mode:
            mode = json.loads((path/"scenario.json").read_text())["mode"]
            before = count.clone()
            prior = copy.deepcopy(decision)
        prev = None
        for frame, labels, commands in episode(path):
            state = net.step(frame, prev)
            prev = state[:2]
            # Evaluate the local front separately from the stationary enemy capital.
            front = frame[1][:, 1] == 0
            for j in range(len(HORIZONS)):
                # Never narrow the candidate set using future missing locations.
                if (labels[front, j] < 0).any():
                    continue
                positive = (labels[:, j] > 0) & front
                if positive.any():
                    score = state[2][0][:, j].masked_fill(~front, -torch.inf)
                    count[j, 0] += positive[score.argmax()]
                    count[j, 1] += 1
                    current = frame[1][:, 7].masked_fill(~front, -torch.inf)
                    if current.max() > 0:
                        count[j, 2] += positive[current.argmax()]
            for f, opts, t in commands:
                bucket = decision["move" if t else "hold"]
                bucket[0] += int(net.scores(state, f, opts).argmax() == t)
                bucket[1] += 1
        if by_mode:
            group = groups.setdefault(mode, dict(episodes=0, commands={"move": [0, 0], "hold": [0, 0]},
                                                  front_top1_hits_total_persistence=torch.zeros_like(count)))
            group["episodes"] += 1
            group["front_top1_hits_total_persistence"] += count - before
            for kind, pair in decision.items():
                for i, value in enumerate(pair):
                    group["commands"][kind][i] += value - prior[kind][i]
    result = dict(commands=decision, front_top1_hits_total_persistence=count.int().tolist())
    if by_mode:
        for group in groups.values():
            key = "front_top1_hits_total_persistence"
            group[key] = group[key].int().tolist()
        result["by_mode"] = groups
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--initial", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--train", nargs="+", type=Path, required=True)
    ap.add_argument("--test", nargs="+", type=Path, required=True)
    args = ap.parse_args()
    if set(p.resolve() for p in args.test) & set(p.resolve() for p in args.train):
        ap.error("training and evaluation runs must be disjoint")
    rng = random.Random(42)
    augmented = [v for path in args.train for v in variants(path, 72, rng)]
    args.out.parent.mkdir(exist_ok=True, parents=True)
    train([episode(p) for p in args.train], args.out, args.epochs,
          initial=args.initial, augment=augmented)
    results = {p.name: evaluate(p, args.test) for p in (args.initial, args.out)}
    print(json.dumps(results), flush=True)
    args.out.with_suffix(".json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
