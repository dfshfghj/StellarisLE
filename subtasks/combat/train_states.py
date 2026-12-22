"""Train attack-win probability models on geometry_v2 shards in pubpy."""
import argparse
from collections import Counter
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss, roc_auc_score, brier_score_loss
from sklearn.model_selection import GroupKFold

from subtasks.common.leb import iter_records


def load_data(root):
    state = json.loads((root / "batch_state.json").read_text())
    if not state.get("finished") or len(state["rounds"]) != state["args"]["total_rounds"]:
        raise ValueError("batch not finished")
    chunks, outcomes, seeds = [], Counter(), set()
    for number, entry in state["rounds"].items():
        path = root / f"round_{int(number):03d}"
        if not entry["ok"]:
            raise ValueError(f"incomplete {path}")
        with np.load(path / "states.npz", allow_pickle=False) as shard:
            seed, cols, x, m = (shard[k] for k in ("seed", "columns", "x", "meta"))
        seed = int(seed)
        if seed != entry["summary"]["seed"] or seed in seeds or not np.isfinite(x).all():
            raise ValueError(f"invalid shard {path}")
        seeds.add(seed)
        engaged = np.zeros(len(x), dtype=bool)
        for r in range(state["args"]["replays"] + 1):
            folder = path if not r else path / f"replay_{r}"
            battles = list(iter_records(folder / "battles.leb"))
            if len(battles) != state["args"]["arenas"]:
                raise ValueError(f"incomplete {folder}")
            for b in battles:
                outcomes[b["outcome"]] += 1
                mask = (m["replay"] == r) & (m["arena"] == b["arena"])
                if not mask.any():
                    continue
                if (not np.isclose(m["weight"][mask].sum(), 1)
                        or len(np.unique(m["y"][mask])) != 1
                        or len(np.unique(m["k"][mask])) != mask.sum()
                        or np.any(m["k"][mask] >= b["end_day"] - b["start_day"])):
                    raise ValueError(f"inconsistent trajectory {folder} {b['arena']}")
                engaged[mask] = b["first_combat_day"] == b["start_day"]
        chunks.append((seed, cols.tolist(), x, m, engaged))
    columns = sorted({c for _, cols, *_ in chunks for c in cols})
    arrays = []
    for seed, cols, x, m, engaged in chunks:
        aligned = np.zeros((len(x), len(columns)), dtype=np.float32)
        aligned[:, [columns.index(c) for c in cols]] = x
        arrays.append((aligned, m, np.full(len(m), seed), engaged))
    return columns, dict(outcomes), *(np.concatenate(items) for items in zip(*arrays))


def transform(x, columns):
    def get(side, key):
        return x[:, columns.index(side + "_" + key)]
    ratios = [np.log1p(get("attacker", key)) - np.log1p(get("defender", key))
              for key in ("power", "count", "dps", "hull", "armor", "shield",
                          "hull_max", "armor_max", "shield_max")]
    extra = []
    for side in ("attacker", "defender"):
        for key in ("hull", "armor", "shield"):
            extra.append(get(side, key) / np.maximum(1, get(side, key + "_max")))
        for key in ("range", "accuracy", "tracking", "armor_penetration",
                    "shield_penetration", "hull_damage_mult", "armor_damage_mult",
                    "shield_damage_mult", "size_damage_factor"):
            extra.append(get(side, key) / np.maximum(.001, get(side, "dps")))
    return np.column_stack([*ratios, *extra, x])


def predict(bundle, snapshots):
    """Return P(attacker wins) for feature dicts from state_data.snapshot."""
    columns = bundle["columns"]
    x = np.asarray([[s.get(c, 0) for c in columns] for s in snapshots], dtype=np.float32)
    return bundle["model"].predict_proba(transform(x, columns))[:, 1]


def score(y, p, w):
    return dict(n=len(y), observed=float(np.average(y, weights=w)),
                predicted=float(np.average(p, weights=w)),
                auc=float(roc_auc_score(y, p, sample_weight=w)),
                log_loss=float(log_loss(y, p, sample_weight=w)),
                brier=float(brier_score_loss(y, p, sample_weight=w)))


def fit(kind, x, y, w):
    if kind == "power":
        model = LogisticRegression(C=10)
    else:
        model = HistGradientBoostingClassifier(max_leaf_nodes=12, max_iter=150,
                    learning_rate=.05, min_samples_leaf=35, l2_regularization=3,
                    early_stopping=False, random_state=42)
    return model.fit(x, y, sample_weight=w)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    columns, outcomes, raw, meta, groups, engaged = load_data(args.root)
    x, y = transform(raw, columns), meta["y"]
    opening = meta["k"] == 0
    # Split each trajectory's mass equally between opening and all subsequent frames.
    keys = list(zip(groups, meta["arena"], meta["replay"]))
    has_open = {key for key, first in zip(keys, opening) if first}
    mid_counts = Counter(key for key, first in zip(keys, opening) if not first)
    mid_w = np.array([1 / max(mid_counts[key], 1) for key in keys])
    weights = np.where(opening, 1., mid_w)
    weights *= np.array([.5 if key in has_open and mid_counts[key] else 1. for key in keys])
    report = dict(raw=outcomes, seeds=len(set(groups)), states=len(y),
                  trajectories=len(set(keys)), openings=int(opening.sum()), mid=int((~opening).sum()))
    print(report, flush=True)
    splits = list(GroupKFold(5, shuffle=True, random_state=42).split(x, y, groups))
    preds = {}
    for kind in ("power", "opening", "joint"):
        features = x[:, :1] if kind == "power" else x
        keep = opening if kind == "opening" else np.ones(len(y), dtype=bool)
        w = np.ones(len(y)) if kind == "opening" else weights
        p = np.full(len(y), np.nan)
        for fold, (train, test) in enumerate(splits):
            train, test = train[keep[train]], test[keep[test]]
            model = fit(kind, features[train], y[train], w[train])
            p[test] = model.predict_proba(features[test])[:, 1]
            print(kind, "fold", fold + 1, flush=True)
        preds[kind] = p
        report[kind] = {}
        for label, mask in (("opening", opening), ("precombat", opening & ~engaged),
                            ("engaged_opening", opening & engaged), ("mid", ~opening)):
            if not (mask & keep).any():
                continue
            metric = score(y[mask], p[mask], (mid_w if label == "mid" else np.ones(len(y)))[mask])
            report[kind][label] = metric
            print(kind, label, metric, flush=True)
        if kind != "power":
            model = fit(kind, features[keep], y[keep], w[keep])
            path = args.out / (kind + ".joblib")
            joblib.dump(dict(model=model, columns=columns), path)
            snapshots = [dict(zip(columns, row)) for row in raw[opening][:20]]
            np.testing.assert_allclose(predict(joblib.load(path), snapshots),
                                       model.predict_proba(x[opening][:20])[:, 1])
    np.savez_compressed(args.out / "oof.npz", meta=meta, seed=groups, engaged_at_start=engaged, **preds)
    (args.out / "metrics.json").write_text(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
