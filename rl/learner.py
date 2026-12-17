"""Behavior-cloning learner and checkpoint runtime (PyTorch)."""
from __future__ import annotations

import os
import random

from rl.batching import collate_samples
from rl.catalog import StaticCatalog
from rl.config import TrainingConfig
from rl.features import ActionSchema, FeatureProcessor, ParamResolver, make_resolve_fn
from rl.model import build_model


def _torch():
    try:
        import torch
        return torch
    except Exception as exc:  # pragma: no cover
        raise RuntimeError('PyTorch required for learner: %s' % exc)


class BCLearner:
    def __init__(self, model, config, catalog, processor, action_catalog, device='cpu'):
        torch = _torch()
        self.model = model
        self.config = config
        self.catalog = catalog
        self.processor = processor
        self.action_catalog = action_catalog
        self.schema = ActionSchema(action_catalog)
        self.device = torch.device(device)
        self.model.to(self.device)
        tcfg = config.train if hasattr(config, 'train') else config
        self.optimizer = torch.optim.AdamW(
            self.model.parameters(), lr=float(tcfg.lr),
            weight_decay=float(tcfg.weight_decay))

    def _decode_sample(self, core_i, action_mask_i, sample):
        torch = _torch()
        co = sample.get('observation') or {}
        req = sample.get('request') or {'action_catalog': self.action_catalog}
        resolver = ParamResolver(self.catalog, self.processor, co, req,
                                 self.action_catalog)
        resolve_fn = make_resolve_fn(resolver)
        actions = sample.get('actions') or []
        res = self.model.decoder.decode_sequence(
            core_i, action_mask_i, resolve_fn, max_steps=len(actions) + 1,
            sample=False, forced_actions=actions)
        type_lps = res.get('type_logps') or []
        param_lps = res.get('param_logps') or []
        lp_sum = sum(type_lps) + sum(param_lps) if (type_lps or param_lps) else \
            torch.zeros((), device=core_i.device)
        n_steps = max(1, len(type_lps))
        nll = -lp_sum / float(n_steps)
        type_loss = -(sum(type_lps) / max(1, len(type_lps))) if type_lps else \
            torch.zeros((), device=core_i.device)
        param_loss = -(sum(param_lps) / max(1, len(param_lps))) if param_lps else \
            torch.zeros((), device=core_i.device)
        type_correct = sum(1 for a, b in zip(res.get('type_targets', []),
                                             res.get('type_preds', [])) if a == b)
        type_total = len(res.get('type_targets', []))
        param_correct = sum(1 for a, b in zip(res.get('param_targets', []),
                                              res.get('param_preds', [])) if a == b)
        param_total = len(res.get('param_targets', []))
        return {
            'loss': nll, 'type_loss': type_loss, 'param_loss': param_loss,
            'type_correct': type_correct, 'type_total': type_total,
            'param_correct': param_correct, 'param_total': param_total,
            'logprob': float(lp_sum.detach().item()),
            'actions': len(actions),
        }

    def _run_batch(self, samples, train=True):
        torch = _torch()
        feats = [s['features'] for s in samples]
        batch = collate_samples(feats, device=self.device)
        action_mask = self.model.action_mask_tensor(
            batch, device=self.device).to(self.device)
        if train:
            self.model.train()
            self.optimizer.zero_grad(set_to_none=True)
        else:
            self.model.eval()
        ctx = torch.enable_grad() if train else torch.no_grad()
        with ctx:
            out = self.model.encode(batch)
            core = out['core']
            losses = []
            agg = {'loss': 0.0, 'type_loss': 0.0, 'param_loss': 0.0,
                   'type_correct': 0, 'type_total': 0,
                   'param_correct': 0, 'param_total': 0,
                   'logprob': 0.0, 'actions': 0, 'samples': len(samples)}
            for i, sample in enumerate(samples):
                m = self._decode_sample(core[i:i + 1], action_mask[i:i + 1], sample)
                losses.append(m['loss'])
                for k in ('type_loss', 'param_loss', 'logprob'):
                    v = m[k]
                    agg[k] += float(v.detach().item()) if hasattr(v, 'detach') else v
                for k in ('type_correct', 'type_total', 'param_correct', 'param_total',
                          'actions'):
                    agg[k] += m[k]
            loss = torch.stack(losses).mean()
        if train:
            loss.backward()
            tcfg = self.config.train if hasattr(self.config, 'train') else self.config
            torch.nn.utils.clip_grad_norm_(self.model.parameters(),
                                           float(tcfg.grad_clip))
            self.optimizer.step()
        agg['loss'] = float(loss.detach().item())
        agg['type_loss'] = agg['type_loss'] / max(1, len(samples))
        agg['param_loss'] = agg['param_loss'] / max(1, len(samples))
        agg['type_accuracy'] = (agg['type_correct'] / agg['type_total']
                                if agg['type_total'] else 0.0)
        agg['param_accuracy'] = (agg['param_correct'] / agg['param_total']
                                 if agg['param_total'] else 0.0)
        return agg

    def evaluate(self, samples, batch_size=None):
        tcfg = self.config.train if hasattr(self.config, 'train') else self.config
        bs = max(1, int(batch_size or tcfg.batch_size or 1))
        totals = {'loss': 0.0, 'type_loss': 0.0, 'param_loss': 0.0,
                  'type_correct': 0, 'type_total': 0, 'param_correct': 0,
                  'param_total': 0, 'actions': 0, 'samples': 0, 'batches': 0}
        for i in range(0, len(samples), bs):
            m = self._run_batch(samples[i:i + bs], train=False)
            for k in ('loss', 'type_loss', 'param_loss'):
                totals[k] += m[k] * m['samples']
            for k in ('type_correct', 'type_total', 'param_correct', 'param_total',
                      'actions', 'samples'):
                totals[k] += m[k]
            totals['batches'] += 1
        if totals['samples']:
            for k in ('loss', 'type_loss', 'param_loss'):
                totals[k] /= totals['samples']
        totals['type_accuracy'] = (totals['type_correct'] / totals['type_total']
                                   if totals['type_total'] else 0.0)
        totals['param_accuracy'] = (totals['param_correct'] / totals['param_total']
                                    if totals['param_total'] else 0.0)
        return totals

    def fit(self, train_samples, val_samples=None, rng=None, experiment=None,
            max_steps=0):
        rng = rng or random.Random(int(self.config.train.seed))
        tcfg = self.config.train if hasattr(self.config, 'train') else self.config
        history = []
        step = 0
        for epoch in range(int(tcfg.epochs)):
            order = list(train_samples)
            rng.shuffle(order)
            bs = max(1, int(tcfg.batch_size))
            for i in range(0, len(order), bs):
                if max_steps and step >= max_steps:
                    break
                m = self._run_batch(order[i:i + bs], train=True)
                step += 1
                m['epoch'] = epoch
                m['step'] = step
                history.append(m)
                if experiment is not None:
                    experiment.log_metrics({'kind': 'train', **m})
                if max_steps and step >= max_steps:
                    break
            if val_samples:
                vm = self.evaluate(val_samples)
                vm['epoch'] = epoch
                vm['step'] = step
                history.append({'kind': 'val', **vm})
                if experiment is not None:
                    experiment.log_metrics({'kind': 'val', **vm})
            if max_steps and step >= max_steps:
                break
        return history

    def save_checkpoint(self, path, extra=None):
        torch = _torch()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        payload = {
            'schema_version': 1,
            'config': self.config.to_dict(),
            'dims': self.processor.dims,
            'action_catalog': self.action_catalog,
            'catalog_metadata': getattr(self.catalog, 'metadata', {}),
            'state_dict': self.model.state_dict(),
            'extra': extra or {},
        }
        torch.save(payload, path)
        return path


def load_checkpoint(path, catalog=None, action_catalog=None, device='cpu',
                    train_overrides=None):
    torch = _torch()
    payload = torch.load(path, map_location=torch.device(device), weights_only=True)
    cfg = TrainingConfig.from_dict(payload.get('config') or {})
    if train_overrides:
        for k, v in train_overrides.items():
            if hasattr(cfg.train, k):
                setattr(cfg.train, k, v)
    if action_catalog is None:
        action_catalog = payload.get('action_catalog') or []
    if catalog is None:
        catalog = StaticCatalog()
    processor = FeatureProcessor(catalog, cfg.model)
    schema = ActionSchema(action_catalog)
    model = build_model(cfg.model, processor.dims, schema)
    model.load_state_dict(payload['state_dict'])
    learner = BCLearner(model, cfg, catalog, processor, action_catalog, device=device)
    return learner, payload
