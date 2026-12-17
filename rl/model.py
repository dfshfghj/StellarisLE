"""PyTorch policy architecture (offline-testable, RPC/game independent).

Contains heterogeneous domain encoders (global/resources, empire configuration, planet
hierarchy, galaxy GNN, directed tech GNN, fleet-system cross attention, diplomacy/events),
a shared Transformer+GRU core with per-empire recurrent memory, a generic action-type
head, an autoregressive candidate-parameter decoder and a critic.
"""
from __future__ import annotations

import math

from rl.config import ModelConfig, stable_hash


def _torch():
    try:
        import torch
        import torch.nn as nn
        import torch.nn.functional as F
        return torch, nn, F
    except Exception as exc:  # pragma: no cover
        raise RuntimeError('PyTorch is required for rl.model: %s' % exc)


class _TokenEncoder:
    """Factory mixin-like helper built inside build_model with nn available."""


def build_model(config: ModelConfig, dims: dict, action_schema):
    torch, nn, F = _torch()

    class KeyAwareEncoder(nn.Module):
        def __init__(self, feat_dim, out_dim, key_embedding, key_proj, dropout):
            super().__init__()
            self.mlp = nn.Sequential(
                nn.Linear(int(feat_dim), out_dim), nn.GELU(),
                nn.Dropout(dropout), nn.Linear(out_dim, out_dim))
            self.norm = nn.LayerNorm(out_dim)
            self.key_embedding = key_embedding
            self.key_proj = key_proj

        def forward(self, x, buckets=None, bucket_mask=None):
            h = self.mlp(x)
            if buckets is not None and buckets.numel() > 0:
                b = buckets.clamp(0, self.key_embedding.num_embeddings - 1)
                e = self.key_proj(self.key_embedding(b))
                if bucket_mask is not None:
                    m = bucket_mask.unsqueeze(-1).to(e.dtype)
                    denom = bucket_mask.sum(dim=1, keepdim=True).clamp(min=1).to(e.dtype)
                    e = (e * m).sum(dim=1) / denom
                    if e.dim() == 2 and h.dim() == 2:
                        h = h + e
                    else:
                        h = h + e.unsqueeze(1)
                else:
                    h = h + e
            return self.norm(h)

    class AttentionPool(nn.Module):
        def __init__(self, in_dim, out_dim=None, dropout=0.0):
            super().__init__()
            self.score = nn.Linear(in_dim, 1)
            self.out = nn.Linear(in_dim, out_dim or in_dim)
            self.norm = nn.LayerNorm(out_dim or in_dim)
            self.drop = nn.Dropout(dropout)

        def forward(self, x, mask):
            B, N, D = x.shape
            if N == 0:
                z = torch.zeros(B, self.out.out_features, device=x.device, dtype=x.dtype)
                return z, torch.zeros(B, 0, device=x.device, dtype=x.dtype)
            scores = self.score(x).squeeze(-1)
            scores = scores.masked_fill(~mask, -1e9)
            attn = torch.softmax(scores, dim=-1)
            attn = attn * mask.to(attn.dtype)
            pooled = (attn.unsqueeze(-1) * x).sum(dim=1)
            return self.norm(self.out(self.drop(pooled))), attn

    def scatter_mean(h, index, mask, num_targets):
        B, N, D = h.shape
        if num_targets <= 0 or N == 0:
            return torch.zeros(B, max(0, num_targets), D, device=h.device, dtype=h.dtype)
        valid = mask & (index >= 0) & (index < num_targets)
        idx = index.clamp(0, max(0, num_targets - 1)).unsqueeze(-1).expand(-1, -1, D)
        weights = valid.to(h.dtype).unsqueeze(-1)
        out = torch.zeros(B, num_targets, D, device=h.device, dtype=h.dtype)
        out.scatter_add_(1, idx, h * weights)
        counts = torch.zeros(B, num_targets, 1, device=h.device, dtype=h.dtype)
        counts.scatter_add_(1, idx[..., :1], weights)
        return out / counts.clamp(min=1.0)

    class GraphLayer(nn.Module):
        def __init__(self, dim, dropout):
            super().__init__()
            self.msg = nn.Linear(dim, dim)
            self.out = nn.Linear(dim, dim)
            self.norm = nn.LayerNorm(dim)
            self.drop = nn.Dropout(dropout)

        def forward(self, h, adjacency, mask):
            # adjacency [B,N,N] directed incoming; row-normalized with self loop omitted
            deg = adjacency.sum(dim=-1, keepdim=True).clamp(min=1.0)
            a = adjacency / deg
            m = torch.bmm(a, self.msg(h))
            out = self.norm(h + self.drop(torch.nn.functional.gelu(self.out(m))))
            return out * mask.unsqueeze(-1).to(out.dtype)

    class DirectedGraphLayer(nn.Module):
        def __init__(self, dim, dropout):
            super().__init__()
            self.msg_f = nn.Linear(dim, dim)
            self.msg_b = nn.Linear(dim, dim)
            self.out = nn.Linear(dim, dim)
            self.norm = nn.LayerNorm(dim)
            self.drop = nn.Dropout(dropout)

        def forward(self, h, adjacency, mask):
            deg_f = adjacency.sum(dim=-1, keepdim=True).clamp(min=1.0)
            a_f = adjacency / deg_f
            a_b = adjacency.transpose(1, 2)
            deg_b = a_b.sum(dim=-1, keepdim=True).clamp(min=1.0)
            a_b = a_b / deg_b
            mf = torch.bmm(a_f, self.msg_f(h))
            mb = torch.bmm(a_b, self.msg_b(h))
            out = self.norm(h + self.drop(torch.nn.functional.gelu(
                self.out(mf + mb))))
            return out * mask.unsqueeze(-1).to(out.dtype)

    class ParamDecoder(nn.Module):
        """Generic autoregressive candidate-parameter decoder shared across actions."""

        def __init__(self, model_ref):
            super().__init__()
            self.model = [model_ref]  # set after construction to avoid cycle
            self.action_embedding = nn.Embedding(
                action_schema.end_index + 1, config.core_dim)
            self.param_slot_embedding = nn.Embedding(512, config.core_dim)
            self.bin_head = nn.Linear(config.core_dim, config.number_bins)
            self.context_proj = nn.Linear(config.core_dim, config.entity_dim)
            self.context_gate = nn.Linear(config.core_dim, config.core_dim)
            self.seq_gru = nn.GRUCell(config.core_dim, config.core_dim)
            self.value_bucket_proj = nn.Linear(config.key_embed_dim, config.core_dim)
            self.value_scalar_proj = nn.Linear(3, config.core_dim)
            self.set_bias = nn.Parameter(torch.zeros(1))
            self_slot = {}
            slot = 1
            for ai, adef in enumerate(action_schema.actions):
                for spec in adef.get('params') or []:
                    if spec.get('auto') or spec.get('provider') == 'controller_injected':
                        continue
                    self_slot[(ai, spec['name'])] = slot
                    slot += 1
            self.slot_map = self_slot

        def _slot(self, action_idx, name):
            return self.slot_map.get((int(action_idx), str(name)), 1)

        def action_type_logits(self, core, seq_state, action_mask=None):
            # action type conditioned on core + previous action/param summary
            h = core + seq_state
            logits = self.model[0].action_head(h) if self.model[0] is not None else None
            return logits, h

        def _slot_context(self, core, seq_state, action_idx, param_name):
            h = core + seq_state
            slot = self._slot(action_idx, param_name)
            s = self.param_slot_embedding(torch.tensor(
                [slot], device=h.device, dtype=torch.long))
            return h + s

        def _cand_hiddens(self, tokens, device):
            if not tokens:
                return None, None
            x = torch.tensor([t['features'] for t in tokens], dtype=torch.float32,
                             device=device)
            b = torch.tensor([int(t.get('bucket', 0)) for t in tokens],
                             dtype=torch.long, device=device)
            h = self.model[0].candidate_encoder(x, b)
            return h, tokens

        def pointer_logits(self, core, seq_state, action_idx, param_name, tokens):
            h = self._slot_context(core, seq_state, action_idx, param_name)
            ch, tokens = self._cand_hiddens(tokens, h.device)
            if ch is None:
                return None, None
            q = self.context_proj(h)
            logits = torch.matmul(ch, q.transpose(0, 1)).transpose(0, 1)
            return logits / math.sqrt(float(config.entity_dim)), tokens

        def set_logits(self, core, seq_state, action_idx, param_name, tokens):
            logits, tokens = self.pointer_logits(core, seq_state, action_idx,
                                                 param_name, tokens)
            if logits is None:
                return None, None
            return logits + self.set_bias, tokens

        def bin_logits(self, core, seq_state, action_idx, param_name, bins):
            h = self._slot_context(core, seq_state, action_idx, param_name)
            logits = self.bin_head(h)[:, :int(bins)]
            return logits

        def value_embedding(self, value, numeric=None):
            dev = self.value_bucket_proj.weight.device
            bucket = stable_hash('value:' + str(value), config.key_buckets)
            b = torch.tensor([bucket], dtype=torch.long, device=dev)
            emb = self.value_bucket_proj(self.model[0].key_embedding(b))
            num = 0.0 if numeric is None else float(numeric)
            feats = torch.tensor([[math.copysign(math.log1p(abs(num)), num) / 10.0,
                                   1.0 if num > 0 else 0.0,
                                   1.0 if numeric is not None else 0.0]],
                                 dtype=torch.float32, device=dev)
            return emb + self.value_scalar_proj(feats)

        def _advance_seq(self, seq_state, action_idx, value_embeddings):
            dev = seq_state.device
            delta = self.action_embedding(torch.tensor(
                [int(action_idx)], dtype=torch.long, device=dev))
            for v in value_embeddings:
                delta = delta + v
            return self.seq_gru(delta, seq_state)

        def _sample_categorical(self, logits, sample, temperature=1.0):
            B, N = logits.shape
            if not sample:
                return int(torch.argmax(logits, dim=-1).item()), torch.log_softmax(
                    logits, dim=-1)[0, int(torch.argmax(logits, dim=-1).item())]
            t = max(1e-4, float(temperature))
            probs = torch.softmax(logits / t, dim=-1)
            dist = torch.distributions.Categorical(probs=probs)
            idx = int(dist.sample().item())
            return idx, torch.log_softmax(logits / t, dim=-1)[0, idx] - math.log(max(1e-8, 1.0)) * 0

        def decode_sequence(self, core, action_mask, resolve_fn, max_steps=None,
                            sample=True, temperature=1.0, forced_actions=None):
            """Generate or teacher-force one action sequence for a single observation core.

            resolve_fn(adef, spec, chosen) -> (descriptor, tokens)
              descriptor: {'kind': skip|pointer|number_bins|entity_set|empty|unsupported, ...}
            Returns dict(actions, logprobs, action_logps, param_logps, type_logps, entropies)
            """
            torch, nn, F = _torch()
            max_steps = int(max_steps or config.max_sequence_steps)
            dev = core.device
            core = core.view(1, -1)
            seq_state = torch.zeros_like(core)
            actions_out = []
            logprobs = []
            action_logps, param_logps, type_logps, entropies = [], [], [], []
            type_targets, type_preds, param_targets, param_preds = [], [], [], []
            if action_mask is not None:
                mask = action_mask.view(1, -1).to(dev)
            else:
                mask = torch.ones((1, action_schema.end_index), dtype=torch.bool,
                                  device=dev)
            # END always allowed
            full_mask = torch.cat([mask, torch.ones((1, 1), dtype=torch.bool, device=dev)],
                                  dim=-1)
            forced = list(forced_actions or [])
            for step in range(max_steps + 1):
                h_type = core + seq_state
                logits = self.model[0].action_head(h_type)
                logits = logits.masked_fill(~full_mask, -1e9)
                forced_end = False
                if forced_actions is not None:
                    if step >= len(forced):
                        target_idx = action_schema.end_index
                        forced_end = True
                    else:
                        ta = forced[step]
                        tname = ta.get('action')
                        target_idx = action_schema.name_to_index.get(tname, -1)
                        if target_idx < 0:
                            break
                    aidx = int(target_idx)
                    lp = torch.log_softmax(logits, dim=-1)[0, aidx]
                    ent = float(-(torch.softmax(logits, dim=-1) *
                                  torch.log_softmax(logits, dim=-1)).sum().item())
                else:
                    aidx, lp = self._sample_categorical(logits, sample, temperature)
                    probs = torch.softmax(logits / max(1e-4, float(temperature)), dim=-1)
                    ent = float(-(probs * torch.log(probs.clamp(min=1e-9))).sum().item())
                type_logps.append(lp)
                entropies.append(ent)
                type_targets.append(int(aidx))
                type_preds.append(int(torch.argmax(logits, dim=-1).item()))
                if aidx == action_schema.end_index:
                    actions_out.append({'action': '__END__', 'action_index': aidx,
                                        'params': {}, 'step': step})
                    break
                adef = action_schema.actions[aidx]
                name = str(adef.get('name'))
                chosen = {}
                value_embs = []
                invalid_action = False
                target_params = (forced[step].get('params') or {}) if (
                    forced_actions is not None and step < len(forced)) else None
                for spec in adef.get('params') or []:
                    pname = spec['name']
                    if spec.get('auto') or spec.get('provider') == 'controller_injected':
                        if pname == 'country_id':
                            chosen[pname] = None
                        continue
                    desc, tokens = resolve_fn(adef, spec, chosen)
                    kind = desc.get('kind')
                    if kind == 'skip':
                        continue
                    if kind == 'empty' or kind == 'unsupported':
                        if forced_actions is not None:
                            # unsupported teacher step: skip param (no supervision)
                            continue
                        invalid_action = True
                        break
                    if kind == 'number_bins':
                        bins = int(desc.get('bins') or config.number_bins)
                        bl = self.bin_logits(core, seq_state, aidx, pname, bins)
                        if forced_actions is not None:
                            tval = target_params.get(pname) if target_params else None
                            if tval is None:
                                continue
                            try:
                                tval = int(tval)
                            except Exception:
                                continue
                            lo, hi = int(desc['lo']), int(desc['hi'])
                            denom = max(1, bins - 1)
                            b = int(round((tval - lo) * denom / max(1, hi - lo)))
                            b = max(0, min(bins - 1, b))
                            lp_p = torch.log_softmax(bl, dim=-1)[0, b]
                            probs_p = torch.softmax(bl, dim=-1)
                            ent_p = float(-(probs_p * torch.log(probs_p.clamp(min=1e-9))).sum())
                        else:
                            b, lp_p = self._sample_categorical(bl, sample, temperature)
                            probs_p = torch.softmax(bl / max(1e-4, float(temperature)), dim=-1)
                            ent_p = float(-(probs_p * torch.log(probs_p.clamp(min=1e-9))).sum())
                        denom = max(1, bins - 1)
                        val = int(round(desc['lo'] + b * (desc['hi'] - desc['lo']) /
                                        float(denom)))
                        chosen[pname] = val
                        param_logps.append(lp_p)
                        entropies.append(ent_p)
                        if forced_actions is not None:
                            param_targets.append(int(b))
                            param_preds.append(int(torch.argmax(bl, dim=-1).item()))
                        value_embs.append(self.value_embedding(val, val))
                    elif kind in ('pointer', 'entity_set'):
                        if not tokens:
                            if forced_actions is not None:
                                continue
                            invalid_action = True
                            break
                        if kind == 'pointer':
                            pl, tokens = self.pointer_logits(core, seq_state, aidx, pname,
                                                             tokens)
                            if forced_actions is not None:
                                tval = target_params.get(pname) if target_params else None
                                target_idx = None
                                for ti, tok in enumerate(tokens):
                                    if self._values_equal(tok.get('value'), tval):
                                        target_idx = ti
                                        break
                                if target_idx is None and tval is not None:
                                    for ti, tok in enumerate(tokens):
                                        if (self._values_equal(tok.get('raw'), tval) or
                                                str(tok.get('key', '')) == str(tval)):
                                            target_idx = ti
                                            break
                                if target_idx is None:
                                    continue
                                lp_p = torch.log_softmax(pl, dim=-1)[0, target_idx]
                                pr = torch.softmax(pl, dim=-1)
                                ent_p = float(-(pr * torch.log(pr.clamp(min=1e-9))).sum())
                                idx = target_idx
                            else:
                                idx, lp_p = self._sample_categorical(pl, sample, temperature)
                                pr = torch.softmax(pl / max(1e-4, float(temperature)), dim=-1)
                                ent_p = float(-(pr * torch.log(pr.clamp(min=1e-9))).sum())
                            tok = tokens[idx]
                            val = tok.get('value')
                            chosen[pname] = val
                            param_logps.append(lp_p)
                            entropies.append(ent_p)
                            if forced_actions is not None:
                                param_targets.append(int(target_idx))
                                param_preds.append(int(torch.argmax(pl, dim=-1).item()))
                            value_embs.append(self.value_embedding(
                                tok.get('key', val), tok.get('numeric')))
                        else:
                            sl, tokens = self.set_logits(core, seq_state, aidx, pname,
                                                         tokens)
                            if forced_actions is not None:
                                tval = target_params.get(pname) if target_params else []
                                if isinstance(tval, str):
                                    tlist = [x for x in tval.split(',') if x]
                                elif isinstance(tval, list):
                                    tlist = tval
                                else:
                                    tlist = []
                                tkeys = [str(tok.get('value')) for tok in tokens]
                                tset = set(str(x) for x in tlist)
                                indicators = torch.tensor(
                                    [[1.0 if str(tok.get('value')) in tset else 0.0
                                      for tok in tokens]], dtype=sl.dtype, device=dev)
                                # match by raw key/id alias if coercion differs
                                if indicators.sum().item() == 0 and tlist:
                                    indicators = torch.tensor(
                                        [[1.0 if any(str(x) == str(tok.get('raw')) for x in tlist)
                                          else 0.0 for tok in tokens]],
                                        dtype=sl.dtype, device=dev)
                                logp = torch.nn.functional.logsigmoid(sl) * indicators + \
                                    torch.nn.functional.logsigmoid(-sl) * (1.0 - indicators)
                                lp_p = logp.sum()
                                pr = torch.sigmoid(sl)
                                ent_p = float(-(pr * torch.log(pr.clamp(min=1e-9)) +
                                                (1 - pr) * torch.log((1 - pr).clamp(min=1e-9))
                                                ).sum())
                                sel = [tok.get('value') for tok, ind in
                                       zip(tokens, indicators[0]) if ind.item() > 0.5]
                            else:
                                probs = torch.sigmoid(sl / max(1e-4, float(temperature)))
                                if sample:
                                    ind = (torch.rand_like(probs) < probs).float()
                                else:
                                    ind = (probs > 0.5).float()
                                logp = torch.nn.functional.logsigmoid(sl) * ind + \
                                    torch.nn.functional.logsigmoid(-sl) * (1.0 - ind)
                                lp_p = logp.sum()
                                pr = probs
                                ent_p = float(-(pr * torch.log(pr.clamp(min=1e-9)) +
                                                (1 - pr) * torch.log((1 - pr).clamp(min=1e-9))
                                                ).sum())
                                sel = [tok.get('value') for tok, ii in
                                       zip(tokens, ind[0]) if ii.item() > 0.5]
                            chosen[pname] = sel
                            param_logps.append(lp_p)
                            entropies.append(ent_p)
                            value_embs.append(self.value_embedding(
                                ','.join(str(x) for x in sel), len(sel)))
                    else:
                        if forced_actions is not None:
                            continue
                        invalid_action = True
                        break
                if invalid_action:
                    # cannot legally parameterize this action: treat as skipped step
                    # (do not advance sequence state/action history); stop generation.
                    break
                actions_out.append({'action': name, 'action_index': aidx,
                                    'params': chosen, 'step': step})
                seq_state = self._advance_seq(seq_state, aidx, value_embs)
                if forced_actions is not None and step >= len(forced) - 1:
                    # next loop emits END target automatically
                    continue
                if forced_actions is None and aidx == action_schema.end_index:
                    break
            return {
                'actions': actions_out,
                'type_logps': type_logps,
                'param_logps': param_logps,
                'logprob': sum(type_logps) + sum(param_logps) if (type_logps or param_logps)
                else torch.zeros((), device=dev),
                'entropies': entropies,
                'type_targets': type_targets, 'type_preds': type_preds,
                'param_targets': param_targets, 'param_preds': param_preds,
            }

        @staticmethod
        def _values_equal(a, b):
            if isinstance(a, bool) or isinstance(b, bool):
                return str(bool(a)) == str(bool(b)) or str(a) == str(b)
            try:
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    return abs(float(a) - float(b)) < 1e-6
            except Exception:
                pass
            return str(a) == str(b)

    class StellarisPolicyModel(nn.Module):
        def __init__(self):
            super().__init__()
            self.config = config
            self.dims = dict(dims)
            self.action_schema = action_schema
            ed = config.entity_dim
            hd = config.hidden_dim
            cd = config.core_dim
            kd = config.key_embed_dim
            self.key_embedding = nn.Embedding(config.key_buckets, kd, padding_idx=0)
            self.key_proj = nn.Linear(kd, ed)
            mk = lambda fdim: KeyAwareEncoder(fdim, ed, self.key_embedding,
                                              self.key_proj, config.dropout)
            self.resource_enc = mk(dims['resource'])
            self.planet_enc = mk(dims['planet'])
            self.job_enc = mk(dims['job'])
            self.zone_enc = mk(dims['zone'])
            self.building_enc = mk(dims['building'])
            self.planet_fuse = nn.Sequential(
                nn.Linear(ed * 4, ed), nn.GELU(), nn.LayerNorm(ed))
            self.fleet_enc = mk(dims['fleet'])
            self.system_enc = mk(dims['system'])
            self.relation_enc = mk(dims['relation'])
            self.event_enc = mk(dims['event'])
            self.event_option_enc = mk(dims['event_option'])
            self.tech_enc = mk(dims['tech'])
            self.candidate_encoder = mk(dims.get('candidate', 24))
            self.galaxy_layers = nn.ModuleList([GraphLayer(ed, config.dropout)
                                                for _ in range(config.gnn_layers)])
            self.tech_layers = nn.ModuleList([DirectedGraphLayer(ed, config.dropout)
                                              for _ in range(config.tech_gnn_layers)])
            self.global_mlp = nn.Sequential(
                nn.Linear(dims['global'], hd), nn.GELU(),
                nn.Dropout(config.dropout), nn.Linear(hd, hd), nn.LayerNorm(hd))
            self.resource_pool = AttentionPool(ed, ed, config.dropout)
            self.resource_proj = nn.Linear(ed, hd)
            self.empire_mlp = nn.Sequential(
                nn.Linear(dims['empire'], hd), nn.GELU(),
                nn.Dropout(config.dropout), nn.Linear(hd, hd), nn.LayerNorm(hd))
            self.empire_id_proj = nn.Linear(ed, hd)
            self.planet_pool = AttentionPool(ed, ed, config.dropout)
            self.planet_summary = nn.Linear(ed, hd)
            self.galaxy_pool = AttentionPool(ed, ed, config.dropout)
            self.galaxy_summary = nn.Linear(ed, hd)
            self.tech_pool = AttentionPool(ed, ed, config.dropout)
            self.tech_summary = nn.Linear(ed, hd)
            self.fleet_pool = AttentionPool(ed, ed, config.dropout)
            self.fleet_cross_q = nn.Linear(ed, ed)
            self.fleet_cross_k = nn.Linear(ed, ed)
            self.fleet_cross_v = nn.Linear(ed, ed)
            self.fleet_sys_proj = nn.Linear(ed, ed)
            self.fleet_summary = nn.Linear(ed, hd)
            self.relation_pool = AttentionPool(ed, ed, config.dropout)
            self.relation_summary = nn.Linear(ed, hd)
            self.event_pool = AttentionPool(ed, ed, config.dropout)
            self.event_opt_proj = nn.Linear(ed, ed)
            self.event_summary = nn.Linear(ed, hd)
            heads = max(1, int(config.core_attention_heads))
            while hd % heads != 0 and heads > 1:
                heads -= 1
            self.core_attn = nn.MultiheadAttention(hd, heads, dropout=config.dropout,
                                                   batch_first=True)
            self.core_norm = nn.LayerNorm(hd)
            self.core_proj = nn.Linear(hd, cd)
            self.memory_gru = nn.GRUCell(cd, config.memory_dim)
            self.core_out = nn.Sequential(
                nn.Linear(cd + config.memory_dim, cd), nn.GELU(),
                nn.LayerNorm(cd))
            self.action_head = nn.Linear(cd, action_schema.end_index + 1)
            self.critic = nn.Sequential(
                nn.Linear(cd, hd), nn.GELU(), nn.Linear(hd, 1))
            self.decoder = ParamDecoder(self)

        def encode(self, batch, memory=None):
            B = batch['global_features'].shape[0]
            dev = batch['global_features'].device
            ed = config.entity_dim
            hd = config.hidden_dim

            def enc_tokens(enc, fk, bk, mk):
                x = batch.get(fk)
                if x is None:
                    return None, None
                b = batch.get(bk) if bk else None
                m = batch.get(mk)
                if x.shape[1] == 0:
                    h = torch.zeros(B, 0, ed, device=dev, dtype=x.dtype)
                else:
                    h = enc(x, b)
                return h, m

            # resources
            res_h, res_m = enc_tokens(self.resource_enc, 'resource_features',
                                      'resource_buckets', 'resource_mask')
            if res_h is not None and res_h.shape[1] > 0:
                res_pool, _ = self.resource_pool(res_h, res_m)
            else:
                res_pool = torch.zeros(B, ed, device=dev)
            global_summary = self.global_mlp(batch['global_features']) + \
                self.resource_proj(res_pool)

            # empire config
            empire_h = self.empire_mlp(batch['empire_features'])
            eb = batch.get('empire_buckets')
            em = batch.get('empire_bucket_mask')
            if eb is not None and eb.numel() > 0:
                b = eb.clamp(0, self.key_embedding.num_embeddings - 1)
                e = self.key_proj(self.key_embedding(b))
                e = (e * em.unsqueeze(-1).to(e.dtype)).sum(dim=1) / \
                    em.sum(dim=1, keepdim=True).clamp(min=1).to(e.dtype)
                empire_h = empire_h + self.empire_id_proj(e)
            empire_summary = empire_h

            # planet hierarchy
            p_h, p_m = enc_tokens(self.planet_enc, 'planet_features',
                                  'planet_buckets', 'planet_mask')
            P = p_h.shape[1] if p_h is not None else 0
            if P == 0:
                planet_summary = torch.zeros(B, hd, device=dev)
            else:
                def child_mean(enc, fk, bk, mk, ik):
                    if batch.get(fk) is None or batch[fk].shape[1] == 0:
                        return torch.zeros(B, P, ed, device=dev)
                    h = enc(batch[fk], batch.get(bk)) if \
                        batch[fk].shape[1] > 0 else torch.zeros(
                            B, 0, ed, device=dev)
                    return scatter_mean(h, batch[ik], batch[mk], P)
                jm = child_mean(self.job_enc, 'job_features', 'job_buckets',
                                'job_mask', 'job_planet_index')
                zm = child_mean(self.zone_enc, 'zone_features', 'zone_buckets',
                                'zone_mask', 'zone_planet_index')
                bm = child_mean(self.building_enc, 'building_features',
                                'building_buckets', 'building_mask',
                                'building_planet_index')
                p_cat = torch.cat([p_h, jm, zm, bm], dim=-1)
                p_fused = self.planet_fuse(p_cat)
                p_pool, _ = self.planet_pool(p_fused, p_m)
                planet_summary = self.planet_summary(p_pool)

            # galaxy GNN
            s_h, s_m = enc_tokens(self.system_enc, 'system_features',
                                  'system_buckets', 'system_mask')
            if s_h is not None and s_h.shape[1] > 0:
                sys_nodes = s_h
                for layer in self.galaxy_layers:
                    sys_nodes = layer(sys_nodes, batch['system_adjacency'], s_m)
                g_pool, _ = self.galaxy_pool(sys_nodes, s_m)
                galaxy_summary = self.galaxy_summary(g_pool)
            else:
                sys_nodes = torch.zeros(B, 0, ed, device=dev)
                galaxy_summary = torch.zeros(B, hd, device=dev)
                s_m = torch.zeros(B, 0, dtype=torch.bool, device=dev)

            # tech graph
            t_h, t_m = enc_tokens(self.tech_enc, 'tech_features', 'tech_buckets',
                                  'tech_mask')
            if t_h is not None and t_h.shape[1] > 0:
                tech_nodes = t_h
                for layer in self.tech_layers:
                    tech_nodes = layer(tech_nodes, batch['tech_adjacency'], t_m)
                t_pool, _ = self.tech_pool(tech_nodes, t_m)
                tech_summary = self.tech_summary(t_pool)
            else:
                tech_summary = torch.zeros(B, hd, device=dev)

            # fleets + fleet-system cross attention
            f_h, f_m = enc_tokens(self.fleet_enc, 'fleet_features',
                                  'fleet_buckets', 'fleet_mask')
            if f_h is not None and f_h.shape[1] > 0:
                fl_sys_idx = batch.get('fleet_system_index')
                S = sys_nodes.shape[1]
                if S > 0 and fl_sys_idx is not None:
                    valid_si = (fl_sys_idx >= 0) & (fl_sys_idx < S)
                    si = fl_sys_idx.clamp(0, S - 1).unsqueeze(-1).expand(-1, -1, ed)
                    gathered = torch.gather(sys_nodes, 1, si)
                    gathered = gathered * valid_si.unsqueeze(-1).to(gathered.dtype)
                    f_h = f_h + self.fleet_sys_proj(gathered)
                    # cross attention q=fleet, k/v=system
                    q = self.fleet_cross_q(f_h)
                    k = self.fleet_cross_k(sys_nodes)
                    v = self.fleet_cross_v(sys_nodes)
                    scores = torch.matmul(q, k.transpose(1, 2)) / math.sqrt(float(ed))
                    scores = scores.masked_fill(~s_m.unsqueeze(1), -1e9)
                    attn = torch.softmax(scores, dim=-1) * s_m.unsqueeze(1).to(scores.dtype)
                    ctx = torch.matmul(attn, v)
                    f_h = f_h + ctx
                f_pool, _ = self.fleet_pool(f_h, f_m)
                fleet_summary = self.fleet_summary(f_pool)
            else:
                fleet_summary = torch.zeros(B, hd, device=dev)

            # relations
            r_h, r_m = enc_tokens(self.relation_enc, 'relation_features', None,
                                  'relation_mask')
            if r_h is not None and r_h.shape[1] > 0:
                r_pool, _ = self.relation_pool(r_h, r_m)
                rel_summary = self.relation_summary(r_pool)
            else:
                rel_summary = torch.zeros(B, hd, device=dev)

            # events + options
            e_h, e_m = enc_tokens(self.event_enc, 'event_features',
                                  'event_buckets', 'event_mask')
            if e_h is not None and e_h.shape[1] > 0:
                Ev = e_h.shape[1]
                eo = batch.get('event_option_features')
                eo_m = batch.get('event_option_mask')
                if eo is not None and eo.shape[2] > 0 and eo.shape[3] > 0:
                    eo_h = self.event_option_enc(eo)  # [B,Ev,Op,ed]
                    eo_valid = eo_m.unsqueeze(-1).to(eo_h.dtype)
                    opt_mean = (eo_h * eo_valid).sum(dim=2) / \
                        eo_m.sum(dim=2, keepdim=True).clamp(min=1).to(eo_h.dtype)
                    e_h = e_h + self.event_opt_proj(opt_mean)
                e_pool, _ = self.event_pool(e_h, e_m)
                event_summary = self.event_summary(e_pool)
            else:
                event_summary = torch.zeros(B, hd, device=dev)

            domains = torch.stack([
                global_summary, empire_summary, planet_summary, galaxy_summary,
                tech_summary, fleet_summary, rel_summary, event_summary], dim=1)
            # shared core: self-attention over domains + projection + GRU memory
            attn_out, _ = self.core_attn(domains, domains, domains)
            fused_tokens = self.core_norm(domains + attn_out)
            fused = fused_tokens.mean(dim=1)
            core_in = self.core_proj(fused)
            if memory is None:
                memory = torch.zeros(B, config.memory_dim, device=dev)
            new_memory = self.memory_gru(core_in, memory)
            core = self.core_out(torch.cat([core_in, new_memory], dim=-1))
            return {
                'core': core,
                'memory': new_memory,
                'domains': domains,
                'value': self.critic(core).squeeze(-1),
            }

        def forward(self, batch, memory=None):
            return self.encode(batch, memory)

        def action_mask_tensor(self, batch=None, device=None, include_maturity_min=1):
            torch, nn, F = _torch()
            m = torch.tensor(action_schema.mask(include_maturity_min),
                             dtype=torch.bool, device=device)
            return m.unsqueeze(0).expand((batch['global_features'].shape[0]
                                          if batch is not None else 1),
                                         -1).contiguous()

    return StellarisPolicyModel()
