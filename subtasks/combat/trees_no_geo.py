"""Re-run the joint tree model on the exact same folds without geometry."""
import json
from pathlib import Path
import sys
import numpy as np
from sklearn.model_selection import GroupKFold
from subtasks.combat.set_data import GEOMETRY
from subtasks.combat.train_states import load_data, transform, fit, score


def main(out):
    cols, _, raw, m, groups, engaged = load_data(out.parent/"geometry_v2")
    raw[:, [cols.index(k) for k in GEOMETRY]] = 0
    x = transform(raw, cols)
    first = m["k"] == 0
    _, key = np.unique(np.stack([groups, m["arena"], m["replay"]], 1), axis=0, return_inverse=True)
    key = key.ravel()
    mids = np.bincount(key, weights=~first)[key]
    starts = np.bincount(key, weights=first)[key]
    mid_w = 1 / np.maximum(1, mids)
    weights = np.where(first, 1., mid_w) * np.where((starts > 0) & (mids > 0), .5, 1.)
    y = m["y"]
    preds = np.full(len(m), np.nan)
    for train, test in GroupKFold(5, shuffle=True, random_state=42).split(x, y, groups):
        model = fit("joint", x[train], y[train], weights[train])
        preds[test] = model.predict_proba(x[test])[:, 1]
    report = {}
    for label, mask in (("opening", first), ("precombat", first & ~engaged),
                        ("engaged_opening", first & engaged), ("mid", ~first)):
        w = mid_w[mask] if label == "mid" else np.ones(mask.sum())
        report[label] = score(y[mask], preds[mask], w)
        print(label, report[label], flush=True)
    (out/"trees_no_geo.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
