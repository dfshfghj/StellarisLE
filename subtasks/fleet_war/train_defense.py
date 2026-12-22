"""Train across simultaneous disjoint war graphs and hold out entire enemy countries."""
import argparse
from itertools import zip_longest
import json
from pathlib import Path
import random

import torch

from .curriculum import evaluate, variants
from .learning import episode, train, lines
from .command import mobile


def batch_sequences(sequences):
    """Namespace system IDs. No message edges or GRU state cross episode boundaries."""
    result = []
    for days in zip_longest(*sequences):
        nodes, features, edges, targets, actions = {}, [], [], [], []
        for n, row in enumerate(days):
            if row is None:
                continue
            (index, x, edge), labels, commands = row
            base = len(nodes)
            nodes.update({(n, s): i+base for s, i in index.items()})
            features.append(x)
            edges.append(edge+base)
            targets.append(labels)
            for fleet, options, target in commands:
                actions.append((dict(fleet, system_id=(n, fleet["system_id"])),
                                {(n, s): d for s, d in options.items()}, target))
        result.append(((nodes, torch.cat(features), torch.cat(edges, dim=1)),
                       torch.cat(targets), actions))
    return result


def audit(path):
    spec = json.loads((path/"scenario.json").read_text())
    initial = set(f[0] for f in spec["initial"][1])
    combat, invalid, days, reached = 0, 0, 0, False
    for t in lines(path/"teacher.jsonl"):
        foes = [f for f in t["fleets"] if mobile(f) and f["fleet_id"] in initial]
        days += 1
        combat += int(any(f["in_combat"] for f in foes))
        invalid += int(any(f["system_id"] == 0xffffffff for f in foes))
        reached |= any(f["system_id"] == 0 for f in foes)
    return dict(path=path.name, mode=spec["mode"], enemy=spec["enemy"], tier=spec["tier"],
                days=days, combat_days=combat, unlocated_days=invalid, reached_home=reached)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--initial", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--epochs", type=int, default=10)
    ap.add_argument("--minimum", type=int, default=60)
    ap.add_argument("--holdout", type=int, nargs="+", default=[4])
    args = ap.parse_args()
    paths = sorted(p.parent for p in args.root.glob("def_*/result.json"))
    specs = {p: json.loads((p/"scenario.json").read_text()) for p in paths}
    training = [p for p in paths if specs[p]["enemy"] not in args.holdout]
    test = [p for p in paths if specs[p]["enemy"] in args.holdout]
    if len(paths) < args.minimum or not training or not test:
        raise ValueError("incomplete collection")
    if {specs[p]["enemy"] for p in training} & {specs[p]["enemy"] for p in test}:
        raise ValueError("enemy leakage")
    args.out.parent.mkdir(exist_ok=True, parents=True)
    rng = random.Random(73)
    rng.shuffle(training)
    print("train", len(training), "test", len(test), flush=True)
    augmented = [v for path in training if specs[path]["mode"] != "native_defender"
                 for v in variants(path, 8, rng)]
    seqs = []
    for path in training:
        seq = episode(path)
        # Idle streaks are highly correlated. Retain transitions and one hold per 10 days.
        previous = set()
        for k, (_, _, actions) in enumerate(seq):
            held = {f["fleet_id"] for f, _, t in actions if t == 0}
            actions[:] = [a for a in actions if a[2] or k % 10 == 0 or a[0]["fleet_id"] not in previous]
            previous = held
        seqs.append(seq)
    packed = [batch_sequences(seqs[i:i+9]) for i in range(0, len(seqs), 9)]
    train(packed, args.out, args.epochs, initial=args.initial, augment=augmented)
    results = {}
    for ck in (args.initial, args.out):
        results[ck.name] = evaluate(ck, test, by_mode=True)
        print(ck.name, results[ck.name], flush=True)
    summary = dict(exercises=[audit(path) for path in paths], metrics=results, holdout=args.holdout,
                   train=[p.name for p in training], test=[p.name for p in test])
    args.out.with_suffix(".json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
