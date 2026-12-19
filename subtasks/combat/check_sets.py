"""Check cached and live predictions against one another on raw LEB samples."""
from pathlib import Path
import sys

import numpy as np
import torch

from subtasks.combat.train_sets import FleetNet, pack, predict
from subtasks.common.leb import iter_records


def check(root, out):
    groups, m, static, lookup, geo = pack(out/"cache", "cpu")
    models = {}
    for name in ("geo", "no_geo"):
        net = FleetNet(name == "geo").eval()
        net.load_state_dict(torch.load(out/(name+".pt"), map_location="cpu", weights_only=True))
        models[name] = net
    for number, replay in ((1, 0), (63, 1), (100, 2)):
        path = root / f"round_{number:03d}"
        seed = int(np.load(path/"states.npz")["seed"])
        if replay:
            path /= f"replay_{replay}"
        attrs = list(iter_records(path/"ship_attributes.leb"))
        for frame in iter_records(path/"samples.leb"):
            k = frame["k"]
            if k > 20:
                break
            if k not in (0, 20):
                continue
            known = {s["ship_id"]: s for s in attrs if s["k"] <= k}
            idx = np.flatnonzero((groups == seed) & (m["k"] == k) & (m["replay"] == replay))
            eng = {e["arena"]: e for e in frame["engagements"]}
            for name, net in models.items():
                with torch.no_grad():
                    batch = net(static, lookup[idx], geo[idx]).sigmoid().numpy()
                live = [predict(net, eng[m[i]["arena"]], known) for i in idx]
                np.testing.assert_allclose(batch, live, atol=1e-5)
                print(name, number, replay, k, len(idx), np.max(np.abs(batch-live)), flush=True)


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]))
