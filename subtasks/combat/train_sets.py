"""Hierarchical Deep Sets. Compare identical grouped folds with and without geometry."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch
from sklearn.model_selection import GroupKFold
from torch import nn
from torch.nn import functional as F

from subtasks.combat.train_states import score


def pack(cache, device):
    chunks = []
    offset = 0
    for path in sorted(cache.glob("round_???.npz")):
        with np.load(path) as data:
            m, slots = data["m"], data["slots"]
            slots[:, 0] += offset
            chunks.append((np.full(len(m), int(data["seed"])), m, data["geo"],
                           data["ships"], data["ids"] + offset, data["owners"], slots))
            offset += int(data["designs"])
    if len(chunks) != 100:
        raise ValueError("expected all 100 geometry_v2 shards")
    groups, meta, geo, ships, ids, _, slots = map(np.concatenate, zip(*chunks))
    width = max(np.bincount(c[5]).max() for c in chunks)
    lookup = np.zeros((len(meta)*2, width), dtype=np.int32)
    base = start = 0
    for _, m, _, _, _, owners, _ in chunks:
        order = owners.argsort(kind="stable")
        counts = np.bincount(owners)
        pos = np.arange(len(order)) - np.repeat(counts.cumsum()-counts, counts)
        lookup[base + owners[order], pos] = start + order + 1
        start += len(order)
        base += 2*len(m)
    def tensor(a):
        if not np.isfinite(a).all():
            raise ValueError("nonfinite input")
        return torch.as_tensor(a, device=device)
    s = tensor(np.pad(ships, ((1, 0), (0, 0))))
    s[:, 6:] = s[:, 6:].asinh()
    return groups, meta, (s, tensor(np.r_[0, ids]).long(), tensor(slots[:, 1:]).asinh(),
                          tensor(slots[:, 0]).long(), offset), tensor(lookup.reshape(-1, 2, width)), tensor(geo)


class FleetNet(nn.Module):
    def __init__(self, geometry=True, outputs=1):
        super().__init__()
        self.geometry = geometry
        self.weapon = nn.Sequential(nn.Linear(15, 32), nn.SiLU(), nn.Linear(32, 24), nn.SiLU())
        self.ship = nn.Sequential(nn.Linear(47, 64), nn.SiLU(), nn.Linear(64, 32), nn.SiLU())
        self.fleet = nn.Sequential(nn.Linear(64, 48), nn.SiLU(), nn.Linear(48, 32))
        self.head = nn.Sequential(nn.Linear(32*4+7, 64), nn.SiLU(), nn.Dropout(.15),
                                  nn.Linear(64, 32), nn.SiLU(), nn.Linear(32, outputs))

    def forward(self, static, lookup, geo):
        ships, ids, weapons, owner, n = static
        w = self.weapon(weapons)
        design = w.new_zeros(n, 24).index_add_(0, owner, w).asinh()
        valid = (lookup != 0).unsqueeze(-1)
        idx = lookup.long()
        h = self.ship(torch.cat((ships[idx], design[ids[idx]]), -1))
        total = (h * valid).sum(2)
        mean = total / valid.sum(2).clamp_min(1)
        a, b = self.fleet(torch.cat((total.asinh(), mean), -1)).unbind(1)
        geom = geo if self.geometry else torch.zeros_like(geo)
        return self.head(torch.cat((a, b, a-b, a*b, geom), -1)).squeeze(-1)


@torch.inference_mode()
def predict_logits(net, engagement, attrs):
    """Score one live sample, using attributes observed by this tick."""
    from subtasks.combat.set_data import GEOMETRY, SIDES, ships, weapon, ship
    from subtasks.combat.state_data import snapshot
    x = snapshot(engagement, attrs)
    if x is None:
        raise ValueError("incomplete snapshot")
    device = next(net.parameters()).device
    rows, slots, ids, owner = [[0.] * 23], [], [0], []
    lookup = torch.zeros(1, 2, max(engagement[t]["ships"] for t in SIDES),
                         device=device, dtype=torch.long)
    for side, t in enumerate(SIDES):
        for j, s in enumerate(ships(engagement[t])):
            a = attrs[s["ship_id"]]
            lookup[0, side, j] = len(rows)
            ids.append(len(rows))
            for w in a["weapons"]:
                slots.append(weapon(w))
                owner.append(len(rows))
            rows.append(ship(s, a))
    features = torch.tensor(rows, device=device, dtype=torch.float32)
    features[:, 6:] = features[:, 6:].asinh()
    static = (features, torch.tensor(ids, device=device),
              torch.tensor(slots, dtype=torch.float32, device=device).reshape(-1, 15).asinh(),
              torch.tensor(owner, device=device, dtype=torch.long), len(rows))
    geo = np.float32([[x[k] for k in GEOMETRY]])
    geo /= [150, 150, 50, 50, 200, 1, 10]
    return net.eval()(static, lookup, torch.tensor(geo, device=device))


def predict(net, engagement, attrs):
    return predict_logits(net, engagement, attrs).sigmoid().item()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--no-geometry", action="store_true")
    ap.add_argument("--epochs", type=int, default=18)
    args = ap.parse_args()
    out = args.out
    name = "no_geo" if args.no_geometry else "geo"
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.set_float32_matmul_precision("high")
    groups, m, static, lookup, geo = pack(out/"cache", device)
    with np.load(out.parent/"predict_v2/oof.npz") as ref:
        index = {(int(g), int(t["arena"]), int(t["replay"]), int(t["k"])): i
                 for i, (g, t) in enumerate(zip(ref["seed"], ref["meta"]))}
        order = [index[int(g), int(t["arena"]), int(t["replay"]), int(t["k"])]
                 for g, t in zip(groups, m)]
        np.testing.assert_array_equal(m, ref["meta"][order])
        engaged = ref["engaged_at_start"][order]
    first = m["k"] == 0
    _, key = np.unique(np.stack([groups, m["arena"], m["replay"]], 1), axis=0, return_inverse=True)
    key = key.ravel()
    mids = np.bincount(key, weights=~first)[key]
    starts = np.bincount(key, weights=first)[key]
    mid_w = 1 / np.maximum(1, mids)
    weights = np.where(first, 1., mid_w) * np.where((starts > 0) & (mids > 0), .5, 1.)
    weights = torch.tensor(weights/weights.mean(), device=device, dtype=torch.float32)
    y = torch.tensor(m["y"].copy(), device=device, dtype=torch.float32)
    preds = np.full(len(m), np.nan)
    splits = list(GroupKFold(5, shuffle=True, random_state=42).split(groups, y.cpu(), groups))
    print(name, device, len(m), static[0].shape, flush=True)
    for fold, (train, test) in enumerate(splits + [(np.arange(len(m)), None)]):
        torch.manual_seed(100 + fold)
        net = FleetNet(not args.no_geometry).to(device)
        optimizer = torch.optim.AdamW(net.parameters(), lr=.002, weight_decay=.02)
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, args.epochs, eta_min=.0002)
        train = torch.tensor(train, device=device)
        for epoch in range(args.epochs):
            for idx in train[torch.randperm(len(train), device=device)].split(1024):
                optimizer.zero_grad(set_to_none=True)
                logits = net(static, lookup[idx], geo[idx])
                loss = F.binary_cross_entropy_with_logits(logits, y[idx], weight=weights[idx])
                loss.backward()
                nn.utils.clip_grad_norm_(net.parameters(), 2.)
                optimizer.step()
            scheduler.step()
        net.eval()
        with torch.no_grad():
            if test is None:
                path = out / (name + ".pt")
                torch.save(net.state_dict(), path)
                fresh = FleetNet(not args.no_geometry).to(device).eval()
                fresh.load_state_dict(torch.load(path, map_location=device, weights_only=True))
                check = net(static, lookup[:32], geo[:32])
                torch.testing.assert_close(check, fresh(static, lookup[:32].flip(2), geo[:32]),
                                           atol=1e-4, rtol=1e-4)
                continue
            for idx in torch.tensor(test, device=device).split(1024):
                preds[idx.cpu().numpy()] = net(static, lookup[idx], geo[idx]).sigmoid().cpu().numpy()
            print(name, fold+1, "completed", flush=True)
    report = {}
    for label, mask in (("opening", first), ("precombat", first & ~engaged),
                        ("engaged_opening", first & engaged), ("mid", ~first)):
        w = mid_w[mask] if label == "mid" else np.ones(mask.sum())
        report[label] = score(m["y"][mask], preds[mask], w)
        print(label, report[label], flush=True)
    np.savez_compressed(out/(name + "_oof.npz"), seed=groups, meta=m, p=preds, engaged=engaged)
    (out/(name + ".json")).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
