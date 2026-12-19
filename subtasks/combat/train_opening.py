"""Grouped cross-validation on historical rounds and evaluation on new batches."""
import argparse
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
from sklearn.model_selection import GroupKFold, cross_val_predict
from sklearn.pipeline import make_pipeline


def metrics(name, y, prob):
    scores = dict(n=len(y), wins=int(y.sum()), log_loss=log_loss(y, prob, labels=[0, 1]),
                  brier=brier_score_loss(y, prob),
                  auc=roc_auc_score(y, prob) if len(set(y)) > 1 else None)
    print(name, json.dumps(scores), flush=True)
    return scores


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("rows", type=Path)
    parser.add_argument("--train-batch", default="dataset")
    args = parser.parse_args()
    with args.rows.open() as src:
        rows = [r for r in map(json.loads, src) if "x" in r]
    batch = np.array([r["batch"] for r in rows])
    seeds = np.array([r["seed"] for r in rows])
    y = np.array([r["y"] for r in rows])
    train = batch == args.train_batch
    if set(seeds[train]) & set(seeds[~train]):
        raise ValueError("seed shared between training and evaluation")
    models = {
        "prior": DummyClassifier(strategy="prior"),
        "power": LogisticRegression(C=10),
        "trees": HistGradientBoostingClassifier(max_leaf_nodes=9, min_samples_leaf=25,
                    max_iter=120, learning_rate=.05, l2_regularization=2,
                    early_stopping=False, random_state=42),
    }
    report = {}
    for name, estimator in models.items():
        model = make_pipeline(DictVectorizer(sparse=False), estimator)
        x = np.array([r["x"] if name == "trees" else {"power_ratio": r["x"]["power_ratio"]}
                      for r in rows], dtype=object)
        prob = cross_val_predict(model, x[train], y[train], groups=seeds[train],
                                 cv=GroupKFold(5), method="predict_proba")[:, 1]
        report[name] = {"cv": metrics(name + "/cv", y[train], prob)}
        model.fit(x[train], y[train])
        joblib.dump(model, args.rows.parent / (name + ".joblib"))
        for key in sorted(set(batch[~train])):
            mask = batch == key
            prob = model.predict_proba(x[mask])[:, 1]
            report[name][key] = metrics(name + "/" + key, y[mask], prob)
    (args.rows.parent / "metrics.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
