#!/usr/bin/env python3
"""Behavior-cloning smoke run on real/recorded trajectory JSONL (PyTorch required)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rl.catalog import load_catalog
from rl.config import ModelConfig, TrainConfig, TrainingConfig, load_config, set_global_seed
from rl.dataset import TrajectoryBCDataset, load_action_catalog, split_samples
from rl.experiment import Experiment
from rl.features import ActionSchema, FeatureProcessor
from rl.learner import BCLearner, load_checkpoint
from rl.model import build_model


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--trajectory', required=True)
    ap.add_argument('--action-catalog', default=os.path.join(ROOT, 'configs',
                                                             'action_catalog.json'))
    ap.add_argument('--catalog', default=os.path.join(ROOT, 'configs',
                                                      'static_catalog.json'))
    ap.add_argument('--config', default=None)
    ap.add_argument('--out', default=None)
    ap.add_argument('--run-dir', default=None)
    ap.add_argument('--checkpoint', default=None)
    ap.add_argument('--device', default='cpu')
    ap.add_argument('--epochs', type=int, default=None)
    ap.add_argument('--max-steps', type=int, default=0)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--val-fraction', type=float, default=None)
    args = ap.parse_args()

    import torch
    t0 = time.perf_counter()
    set_global_seed(args.seed)
    cfg = load_config(args.config) if args.config else TrainingConfig()
    if args.epochs is not None:
        cfg.train.epochs = args.epochs
    if args.val_fraction is not None:
        cfg.train.val_fraction = args.val_fraction
    cfg.train.seed = args.seed
    action_catalog = load_action_catalog(args.action_catalog)
    catalog = load_catalog(args.catalog)
    proc = FeatureProcessor(catalog, cfg.model)
    ds = TrajectoryBCDataset.from_file(args.trajectory, action_catalog, catalog, proc,
                                       cfg.train)
    train, val, split_info = split_samples(ds.samples, cfg.train.val_fraction)
    if not train:
        raise SystemExit('no supervised training samples; check trajectory/stages')
    schema = ActionSchema(action_catalog)
    model = build_model(cfg.model, proc.dims, schema)
    learner = BCLearner(model, cfg, catalog, proc, action_catalog, device=args.device)
    exp = Experiment(args.run_dir, cfg) if args.run_dir else None
    if exp:
        exp.record_dataset({**ds.summary(), 'split': split_info,
                            'train_samples': len(train), 'val_samples': len(val)})
    pre_val = learner.evaluate(val) if val else None
    hist = learner.fit(train, val, rng=__import__('random').Random(args.seed),
                       experiment=exp, max_steps=args.max_steps)
    post_val = learner.evaluate(val) if val else None
    post_train = learner.evaluate(train)
    ckpt_path = args.checkpoint or (os.path.join(args.run_dir, 'model.pt')
                                    if args.run_dir else os.path.join(ROOT, 'out',
                                                                      'bc_smoke.pt'))
    learner.save_checkpoint(ckpt_path, extra={
        'trajectory': os.path.abspath(args.trajectory),
        'dataset': ds.summary(), 'split': split_info,
        'post_val': post_val, 'post_train': post_train})
    if exp:
        exp.record_checkpoint(ckpt_path, {'post_val': post_val,
                                          'post_train': post_train})
    learner2, _ = load_checkpoint(ckpt_path, catalog=catalog,
                                  action_catalog=action_catalog,
                                  device=args.device)
    reload_val = learner2.evaluate(val) if val else None
    out = {
        'ok': True,
        'trajectory': os.path.abspath(args.trajectory),
        'dataset': ds.summary(),
        'split': split_info,
        'train_samples': len(train),
        'val_samples': len(val),
        'params': sum(p.numel() for p in model.parameters()),
        'epochs': int(cfg.train.epochs),
        'steps': len([h for h in hist if h.get('kind') != 'val']),
        'pre_val': pre_val,
        'post_val': post_val,
        'reload_val': reload_val,
        'post_train': post_train,
        'checkpoint': ckpt_path,
        'wall_seconds': round(time.perf_counter() - t0, 3),
        'history_tail': hist[-4:],
    }
    print(json.dumps({k: v for k, v in out.items() if k != 'history_tail'},
                     ensure_ascii=False, indent=2), flush=True)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == '__main__':
    sys.exit(main())
