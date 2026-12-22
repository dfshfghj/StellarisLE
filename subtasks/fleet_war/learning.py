"""Visible graph + recurrent fleet command imitation and future occupancy/strength."""
import argparse
import json
import math
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from .command import choices, mobile

HORIZONS = (10, 30, 60)
WIDTH = 48


def graph(snap, cid, enemy):
    systems = snap["systems"]
    index = {s["system_id"]: i for i, s in enumerate(systems)}
    rows, edges = [], []
    for i, s in enumerate(systems):
        rows.append([float(s["owner"] == cid), float(s["owner"] == enemy),
                     s["intel"]/4, len(s["lanes"])/8, 0., 0., 0., 0., 0., 0.])
        edges.extend((i, index[v]) for v in s["lanes"] if v in index)
    for offset, fleets in ((4, snap["fleets"]), (7, snap["visible_enemies"])):
        for f in fleets:
            if not mobile(f) or (offset == 7 and f["owner_id"] != enemy):
                continue
            i = index.get(f["system_id"])
            if i is not None:
                rows[i][offset] += f["power"]
                rows[i][offset+1] += f["ships"]
                rows[i][offset+2] += int(f["in_combat"])
    x = torch.tensor(rows, dtype=torch.float32).reshape(-1, 10)
    x[:, 4:] = x[:, 4:].clamp_min(0).log1p()/5
    return index, x, torch.tensor(edges, dtype=torch.long).reshape(-1, 2).T


class WarNet(nn.Module):
    def __init__(self, tactical=False):
        super().__init__()
        self.encode = nn.Linear(10, WIDTH)
        self.layers = nn.ModuleList(nn.Linear(2*WIDTH, WIDTH) for _ in range(2))
        self.memory = nn.GRUCell(WIDTH, WIDTH)
        self.future = nn.Linear(WIDTH, 2*len(HORIZONS))
        self.rank = nn.Sequential(nn.Linear(WIDTH*2 + len(HORIZONS) + 4, WIDTH),
                                  nn.SiLU(), nn.Linear(WIDTH, 1))
        self.local = (nn.Sequential(nn.Linear(6, 32), nn.SiLU(), nn.Linear(32, 1))
                      if tactical else None)

    def step(self, frame, previous):
        index, x, (dst, src) = frame
        h = F.silu(self.encode(x))
        degree = torch.bincount(dst, minlength=len(index)).clamp_min(1)[:, None]
        for layer in self.layers:
            mean = torch.zeros_like(h).index_add_(0, dst, h[src])/degree
            h = h + F.silu(layer(torch.cat((h, mean), 1)))
        old = None
        if previous is not None:
            prev_index, prev_h = previous
            take = torch.tensor([prev_index.get(s, len(prev_h)) for s in index], dtype=torch.long)
            old = F.pad(prev_h, (0, 0, 0, 1))[take]
        h = self.memory(h, old)
        return index, h, self.future(h).chunk(2, dim=1), x

    def scores(self, state, fleet, options):
        index, h, (occ, _), x = state
        start = fleet["system_id"]
        targets = [start] + sorted(options)
        ix = [index[s] for s in targets]
        aux = h.new_tensor([[float(i == 0), options.get(s, 0)/10,
                             math.log1p(max(0, fleet["power"]))/8, fleet["ships"]/50]
                            for i, s in enumerate(targets)])
        scores = self.rank(torch.cat([h[index[start]].expand(len(ix), -1),
                                      h[ix], occ[ix].sigmoid(), aux], 1)).flatten()
        if self.local is not None:
            # Compare co-located fleet power to visible target power on a log scale.
            threat = x[ix, 7]
            ratio = 5 * (x[index[start], 4] - threat)
            local = torch.stack([aux[:, 0], aux[:, 1], x[ix, 0], x[ix, 1],
                                 threat, torch.tanh(3*ratio)*(threat > 0)], 1)
            scores = scores + self.local(local).flatten()
        return scores


class Predictor:
    def __init__(self, checkpoint, cid, enemy):
        if not checkpoint:
            raise ValueError("--policy learned requires --checkpoint")
        self.cid, self.enemy = cid, enemy
        weights = torch.load(checkpoint, map_location="cpu", weights_only=True)
        self.model = WarNet(tactical="local.0.weight" in weights)
        self.model.load_state_dict(weights)
        self.model.eval()
        self.previous = None

    @torch.no_grad()
    def observe(self, snapshot):
        self.state = self.model.step(graph(snapshot, self.cid, self.enemy), self.previous)
        self.previous = self.state[:2]

    @torch.no_grad()
    def choose(self, fleet, options):
        logits = self.model.scores(self.state, fleet, options)
        return ([None] + sorted(options))[int(logits.argmax())]

    @torch.no_grad()
    def forecasts(self):
        index, _, (occ, power), _ = self.state
        nodes = list(index)
        result = {}
        for j, days in enumerate(HORIZONS):
            top = occ[:, j].topk(min(5, len(nodes))).indices.tolist()
            result[str(days)] = [
                dict(system_id=nodes[i], score=occ[i, j].sigmoid().item(),
                     power_if_present=(power[i, j]*5).clamp(0, 20).expm1().item())
                for i in top]
        return result


def lines(path):
    with path.open(encoding="utf8") as src:
        for line in src:
            yield json.loads(line)


def episode(path):
    run = json.loads((path/"run.json").read_text())
    cid, enemy = run["player_country"], run["enemy_country"]
    truth = {}
    for row in lines(path/"teacher.jsonl"):
        power = {}
        for f in row["fleets"]:
            if mobile(f) and 0 <= f["system_id"] < 0xFFFFFFFF:
                sid = f["system_id"]
                power[sid] = power.get(sid, 0) + f["power"]
        # Empty teacher logs can be missing observations. Do not fabricate negatives.
        if power:
            incomplete = any(mobile(f) and not 0 <= f["system_id"] < 0xFFFFFFFF
                             for f in row["fleets"])
            truth[row["day"]] = power, incomplete
    decisions = {r["day"]: r for r in lines(path/"decisions.jsonl")}
    receipts = path/"order_results.jsonl"
    accepted = {(r["decision_id"], r["target_fleet_id"]): r["params"][2]["value"]
                for r in lines(receipts) if r["accepted"] and r["action"] == "move_fleet"} if receipts.exists() else {}
    frames = []
    for row in lines(path/"daily_observations.jsonl"):
        day, snap = row["day"], row["snapshot"]
        frame = graph(snap, cid, enemy)
        if not frame[0]:
            raise ValueError("missing visible graph, recapture with updated tracking.py")
        labels = torch.full((len(frame[0]), len(HORIZONS)), -1.)
        for j, delta in enumerate(HORIZONS):
            if day+delta in truth:
                power, incomplete = truth[day+delta]
                labels[:, j] = torch.tensor([power.get(s, -1. if incomplete else 0.) for s in frame[0]])
        decision = decisions.get(day)
        commands = []
        if decision:
            if decision["state_digest"] != row["state_digest"]:
                raise ValueError(f"state mismatch on {day}")
            holds = {c["fleet_id"] for c in decision["candidates"] if c["candidate"] == "hold"}
            for f in snap["fleets"]:
                if not mobile(f):
                    continue
                options = choices(snap, f)
                fid = f["fleet_id"]
                dest = accepted.get((decision["decision_id"], fid))
                if options and (dest in options or fid in holds):
                    commands.append((f, options, 0 if dest is None else 1+sorted(options).index(dest)))
        frames.append((frame, labels, commands))
    return frames


def train(episodes, out, epochs, window=24, initial=None, augment=()):
    torch.manual_seed(42)
    model = WarNet(tactical=initial is not None)
    if initial is not None:
        saved = torch.load(initial, map_location="cpu", weights_only=True)
        missing, extra = model.load_state_dict(saved, strict=False)
        if extra or any(not k.startswith("local.") for k in missing):
            raise ValueError("incompatible starting weights")
    opt = torch.optim.AdamW(model.parameters(), lr=.003)
    stats = dict(days=sum(map(len, episodes)), moves=0, holds=0, positives=0, valid=0)
    for seq in episodes:
        for _, targets, commands in seq:
            stats["moves"] += sum(t != 0 for _, _, t in commands)
            stats["holds"] += sum(t == 0 for _, _, t in commands)
            stats["positives"] += int((targets > 0).sum())
            stats["valid"] += int((targets >= 0).sum())
    stats["augmented_positions"] = len(augment)
    print(json.dumps(stats), flush=True)
    if not stats["moves"] or not stats["positives"]:
        raise ValueError("need accepted moves and future occupancy positives")
    for epoch in range(epochs):
        total = hits = updates = 0
        for seq in episodes:
            previous = None
            for start in range(0, len(seq), window):
                policy, future = [], []
                for frame, labels, commands in seq[start:start+window]:
                    state = model.step(frame, previous)
                    previous = state[:2]
                    occ, power = state[2]
                    valid, positive = labels >= 0, labels > 0
                    if valid.any():
                        future.append(F.binary_cross_entropy_with_logits(
                            occ[valid], positive[valid].float(), pos_weight=occ.new_tensor(10.)))
                    if positive.any():
                        future.append(F.smooth_l1_loss(power[positive], labels[positive].log1p()/5))
                    for f, opts, t in commands:
                        logits = model.scores(state, f, opts)
                        hits += int(logits.argmax() == t)
                        policy.append(F.cross_entropy(logits[None], torch.tensor([t])))
                previous = previous[0], previous[1].detach()
                if not policy and not future:
                    continue
                loss = sum(torch.stack(tasks).mean() for tasks in (policy, future) if tasks)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
                opt.step()
                total += loss.item()
                updates += 1
        if augment:
            # Alternative snapshots have expert action labels only, never fabricated futures.
            for batch in torch.randperm(len(augment)).split(12):
                losses = []
                for i in batch.tolist():
                    frame, commands = augment[i]
                    state = model.step(frame, None)
                    for fleet, options, target in commands:
                        logits = model.scores(state, fleet, options)
                        losses.append(F.cross_entropy(logits[None], torch.tensor([target])))
                opt.zero_grad(set_to_none=True)
                loss = torch.stack(losses).mean()
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
                opt.step()
                total += loss.item()
                updates += 1
        print(json.dumps(dict(epoch=epoch+1, loss=total/updates, hits=hits, updates=updates)), flush=True)
    torch.save(model.state_dict(), out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=12)
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error("epochs must be positive")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    train([episode(p) for p in args.runs], args.out, args.epochs)
