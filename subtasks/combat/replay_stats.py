"""Compare the same arena across original and unseeded reloads. No independent-trial assumption."""
from pathlib import Path
import sys
import numpy as np

def main(out):
    data = np.load(out/"targets.npz")
    g, m = data["groups"], data["m"]
    ref = np.load(out.parent/"predict_sets_v2/geo_oof.npz")
    engaged = ref["engaged"]
    np.testing.assert_array_equal(ref["meta"], m)
    ids = {}
    for i in np.flatnonzero(m["k"] == 0):
        ids.setdefault((g[i], m["arena"][i]), {})[int(m["replay"][i])] = i
    features = []
    for path in sorted((out.parent/"geometry_v2").glob("round_*/states.npz")):
        with np.load(path) as shard:
            features.extend([dict(zip(shard["columns"], row)) if tick == 0 else None
                             for row, tick in zip(shard["x"], shard["meta"]["k"])])
    triples = np.array([[t[0], t[1], t[2]] for t in ids.values() if len(t)==3])
    y = m["y"][triples]
    print("complete triples, changed, win histogram", len(y), (y.ptp(axis=1)>0).sum() if hasattr(y,"ptp") else np.ptp(y,axis=1).sum(), np.bincount(y.sum(1)))
    print("original vs reload disagreement", (y[:, :1]!=y[:, 1:]).mean())
    pair = np.array([[t[1], t[2]] for t in ids.values() if 1 in t and 2 in t])
    same = np.array([features[a] == features[b] for a,b in pair])
    flip = m["y"][pair[:,0]] != m["y"][pair[:,1]]
    for name, mask in (("all", np.ones(len(pair),bool)), ("same_features", same),
                       ("precombat", ~engaged[pair].any(1)), ("same_winner", ~flip)):
        i = pair[mask]
        cur = data["current"][i]
        end = data["final"][i]
        d = abs(np.diff(end,axis=1)[:,0])
        print(name,len(i), "changed", flip[mask].sum(),flip[mask].mean(),
              "absolute gap", d.mean(0), "gap / initial", (d/cur.mean(1)).mean(0))
    p = ref["p"][pair].mean(1)
    for name, mask in (("close", abs(p-.5)<=.15), ("clear", abs(p-.5)>=.4)):
        print(name, mask.sum(), flip[mask].mean())
    if (out/"pred_80.npz").exists():
        pred = np.load(out/"pred_80.npz")["preds"]
        truth = np.column_stack([m["y"], data["final"]])[pair]
        noise = np.square(truth[:,0]-truth[:,1]).mean(0)/2
        err = np.square(truth-pred[pair][:,:,[0,5,6,7,8]]).mean((0,1))
        print("paired noise estimate vs MSE",noise,err,noise/err)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
