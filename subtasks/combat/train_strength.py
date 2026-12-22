"""Joint attack probability and conditional surviving mobile power/count."""
import argparse
import json
from pathlib import Path
import numpy as np
import torch
from torch.nn import functional as F
from sklearn.model_selection import GroupKFold
from subtasks.combat.train_sets import FleetNet, pack, predict_logits
from subtasks.combat.train_states import score

SCALE = [2000., 2000., 20., 20.]
NAMES = ("attacker_power", "defender_power", "attacker_ships", "defender_ships")


def decode(logits):
    p = logits[:, :1].sigmoid()
    conditional = F.softplus(logits[:, 1:])
    return p, conditional, conditional * torch.cat((p, 1-p), 1).repeat(1, 2)


def predict(net, engagement, attrs):
    p, cond, expected = decode(predict_logits(net, engagement, attrs))
    def unpack(t):
        return dict(zip(NAMES, (t[0].cpu().numpy()*SCALE).tolist()))
    return dict(attack_win=p.item(), expected=unpack(expected), if_side_wins=unpack(cond))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--size", type=int, choices=[20, 40, 80], default=80)
    args = parser.parse_args()
    out, size = args.out, args.size
    device = "cuda"
    torch.set_float32_matmul_precision("high")
    g, m, static, lookup, geo = pack(out.parent/"predict_sets_v2/cache", device)
    with np.load(out/"targets.npz") as data:
        np.testing.assert_array_equal(g, data["groups"])
        np.testing.assert_array_equal(m, data["m"])
        end = data["final"]
    with np.load(out.parent/"predict_sets_v2/geo_oof.npz") as ref:
        np.testing.assert_array_equal(m, ref["meta"])
        engaged = ref["engaged"]
    first = m["k"] == 0
    _, key = np.unique(np.stack([g, m["arena"], m["replay"]], 1), axis=0, return_inverse=True)
    key = key.ravel()
    mids = np.bincount(key, weights=~first)[key]
    starts = np.bincount(key, weights=first)[key]
    mid_w = 1 / np.maximum(1, mids)
    weights = np.where(first, 1., mid_w) * np.where((starts > 0) & (mids > 0), .5, 1.)
    weights = torch.tensor(weights/weights.mean(), device=device, dtype=torch.float32)
    y = torch.tensor(m["y"].copy(), device=device, dtype=torch.float32)
    z = torch.tensor(end/SCALE, device=device, dtype=torch.float32)
    preds = np.full((len(m), 9), np.nan)
    splits = list(GroupKFold(5, shuffle=True, random_state=42).split(g, m["y"], g))
    if size == 80:
        splits.append((np.arange(len(m)), None))
    for fold, (train, test) in enumerate(splits):
        torch.manual_seed(100+fold)
        if test is not None:
            subset = np.random.default_rng(42+fold).permutation(np.unique(g[train]))[:size]
            train = train[np.isin(g[train], subset)]
        net = FleetNet(outputs=5).to(device)
        opt = torch.optim.AdamW(net.parameters(), lr=.002, weight_decay=.02)
        schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, 18, eta_min=.0002)
        train = torch.tensor(train, device=device)
        for _ in range(18):
            for idx in train[torch.randperm(len(train), device=device)].split(1024):
                opt.zero_grad(set_to_none=True)
                logits = net(static, lookup[idx], geo[idx])
                _, cond, _ = decode(logits)
                win = torch.stack((y[idx], 1-y[idx]), 1).repeat(1, 2)
                loss = F.binary_cross_entropy_with_logits(logits[:, 0], y[idx], reduction="none")
                loss += ((cond - z[idx]).square()*win).sum(1)
                (loss*weights[idx]).mean().backward()
                torch.nn.utils.clip_grad_norm_(net.parameters(), 2.)
                opt.step()
            schedule.step()
        net.eval()
        print(size, fold, "trained", flush=True)
        if test is None:
            torch.save(net.state_dict(), out/"strength.pt")
            continue
        with torch.no_grad():
            for idx in torch.tensor(test, device=device).split(1024):
                preds[idx.cpu().numpy()] = torch.cat(decode(net(static, lookup[idx], geo[idx])), 1).cpu().numpy()
    preds[:, 1:] *= SCALE*2
    np.savez_compressed(out/f"pred_{size}.npz", preds=preds)
    report = {}
    for name, mask in (("opening", first), ("precombat", first & ~engaged), ("mid", ~first)):
        w = mid_w[mask] if name == "mid" else np.ones(mask.sum())
        res = score(m["y"][mask], preds[mask, 0], w)
        for j, field in enumerate(NAMES):
            diff = abs(end[mask, j]-preds[mask, j+5])
            res[field] = float(np.average(diff, weights=w))
            win = m["y"][mask] == 1-j%2
            res[field+"_win"] = float(np.average(abs(end[mask,j]-preds[mask,j+1])[win], weights=w[win]))
        report[name] = res
        print(name, res, flush=True)
    (out/f"metrics_{size}.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
