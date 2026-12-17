"""Batch collation for dynamic FeatureProcessor samples (PyTorch runtime layer)."""
from __future__ import annotations


def _torch():
    try:
        import torch
        return torch
    except Exception as exc:  # pragma: no cover
        raise RuntimeError('PyTorch is required for batch collation/model runtime: %s' % exc)


def _pad2(rows, dim, torch, dtype=None):
    B = len(rows)
    maxn = max([len(r) for r in rows] + [0])
    out = torch.zeros((B, maxn, dim), dtype=dtype or torch.float32)
    mask = torch.zeros((B, maxn), dtype=torch.bool)
    for i, r in enumerate(rows):
        if r:
            t = torch.tensor(r, dtype=dtype or torch.float32)
            if t.dim() == 1:
                t = t.unsqueeze(0)
            out[i, :t.shape[0], :t.shape[1]] = t[:, :dim]
            mask[i, :t.shape[0]] = True
    return out, mask


def _pad_int(rows, torch, pad=-1):
    B = len(rows)
    maxn = max([len(r) for r in rows] + [0])
    out = torch.full((B, maxn), pad, dtype=torch.long)
    mask = torch.zeros((B, maxn), dtype=torch.bool)
    for i, r in enumerate(rows):
        if r:
            out[i, :len(r)] = torch.tensor(r, dtype=torch.long)
            mask[i, :len(r)] = True
    return out, mask


def collate_samples(samples, device='cpu'):
    torch = _torch()
    if not samples:
        raise ValueError('empty sample batch')
    first = samples[0]
    B = len(samples)

    def tensor(x, dtype=torch.float32):
        return torch.tensor(x, dtype=dtype, device=device)

    # globals / empire
    g = tensor([s.get('global_features') or [] for s in samples])
    e = tensor([s.get('empire_features') or [] for s in samples])
    eb, eb_mask = _pad_int([s.get('empire_buckets') or [] for s in samples], torch)

    # token groups: (key, feat_key, bucket_key, extra_index_keys)
    groups = {}
    for name, fk, bk in (
            ('resource', 'resource_features', 'resource_buckets'),
            ('planet', 'planet_features', 'planet_buckets'),
            ('job', 'job_features', 'job_buckets'),
            ('zone', 'zone_features', 'zone_buckets'),
            ('building', 'building_features', 'building_buckets'),
            ('fleet', 'fleet_features', 'fleet_buckets'),
            ('system', 'system_features', 'system_buckets'),
            ('relation', 'relation_features', None),
            ('event', 'event_features', 'event_buckets')):
        feats = [s.get(fk) or [] for s in samples]
        dim = 0
        for r in feats:
            if r:
                dim = len(r[0])
                break
        x, mask = _pad2(feats, dim, torch)
        buckets = None
        if bk:
            buckets, _ = _pad_int([s.get(bk) or [] for s in samples], torch, pad=0)
        groups[name] = (x.to(device), mask.to(device), buckets.to(device)
                        if buckets is not None else None)

    # parent/planet indices
    j_pi, j_mask_i = _pad_int([s.get('job_planet_index') or [] for s in samples], torch)
    z_pi, _ = _pad_int([s.get('zone_planet_index') or [] for s in samples], torch)
    b_pi, _ = _pad_int([s.get('building_planet_index') or [] for s in samples], torch)
    fl_si, _ = _pad_int([s.get('fleet_system_index') or [] for s in samples], torch)

    # system dense adjacency
    S = groups['system'][0].shape[1]
    sys_adj = torch.zeros((B, S, S), dtype=torch.float32)
    for i, s in enumerate(samples):
        for a, b in s.get('system_edges') or []:
            if 0 <= a < S and 0 <= b < S:
                sys_adj[i, a, b] = 1.0
                sys_adj[i, b, a] = 1.0
    sys_adj = sys_adj.to(device)

    # event options
    ev_rows = []
    ev_dims = len(first.get('event_option_features')[0][0]) \
        if first.get('event_option_features') and first.get('event_option_features')[0] else 0
    Ev = groups['event'][0].shape[1]
    if ev_dims:
        ev_opts = torch.zeros((B, Ev, 16, ev_dims), dtype=torch.float32)
        ev_opt_mask = torch.zeros((B, Ev, 16), dtype=torch.bool)
        for i, s in enumerate(samples):
            rows = s.get('event_option_features') or []
            valid = s.get('event_option_valid') or []
            for wi in range(min(Ev, len(rows))):
                opts = rows[wi][:16]
                if opts:
                    t = torch.tensor(opts, dtype=torch.float32, device=device)
                    ev_opts[i, wi, :t.shape[0], :t.shape[1]] = t[:, :ev_dims]
                v = valid[wi][:16] if wi < len(valid) else [True] * len(opts)
                for oi in range(min(16, len(v))):
                    ev_opt_mask[i, wi, oi] = bool(v[oi])
    else:
        ev_opts = torch.zeros((B, Ev, 16, 1), dtype=torch.float32)
        ev_opt_mask = torch.zeros((B, Ev, 16), dtype=torch.bool)
    ev_opts = ev_opts.to(device)
    ev_opt_mask = ev_opt_mask.to(device)

    # tech dense adjacency + masks
    tech_feats = [s.get('tech_features') or [] for s in samples]
    tech_dim = 0
    for r in tech_feats:
        if r:
            tech_dim = len(r[0])
            break
    tx, tmask = _pad2(tech_feats, tech_dim, torch)
    tb, _ = _pad_int([s.get('tech_buckets') or [] for s in samples], torch, pad=0)
    T = tx.shape[1]
    tech_adj = torch.zeros((B, T, T), dtype=torch.float32)
    for i, s in enumerate(samples):
        for a, b in s.get('tech_edges') or []:
            if 0 <= a < T and 0 <= b < T:
                tech_adj[i, a, b] = 1.0
    tech_cur = torch.zeros((B, T), dtype=torch.float32)
    tech_cand = torch.zeros((B, T), dtype=torch.float32)
    for i, s in enumerate(samples):
        cur = s.get('tech_current_mask') or []
        cand = s.get('tech_candidate_mask') or []
        if cur:
            tech_cur[i, :min(T, len(cur))] = torch.tensor(cur[:T], dtype=torch.float32)
        if cand:
            tech_cand[i, :min(T, len(cand))] = torch.tensor(cand[:T], dtype=torch.float32)

    batch = {
        'global_features': g.to(device),
        'empire_features': e.to(device),
        'empire_buckets': eb.to(device),
        'empire_bucket_mask': eb_mask.to(device),
        'resource_features': groups['resource'][0],
        'resource_buckets': groups['resource'][2],
        'resource_mask': groups['resource'][1],
        'planet_features': groups['planet'][0],
        'planet_buckets': groups['planet'][2],
        'planet_mask': groups['planet'][1],
        'job_features': groups['job'][0],
        'job_buckets': groups['job'][2],
        'job_mask': groups['job'][1],
        'job_planet_index': j_pi.to(device),
        'zone_features': groups['zone'][0],
        'zone_buckets': groups['zone'][2],
        'zone_mask': groups['zone'][1],
        'zone_planet_index': z_pi.to(device),
        'building_features': groups['building'][0],
        'building_buckets': groups['building'][2],
        'building_mask': groups['building'][1],
        'building_planet_index': b_pi.to(device),
        'fleet_features': groups['fleet'][0],
        'fleet_buckets': groups['fleet'][2],
        'fleet_mask': groups['fleet'][1],
        'fleet_system_index': fl_si.to(device),
        'system_features': groups['system'][0],
        'system_buckets': groups['system'][2],
        'system_mask': groups['system'][1],
        'system_adjacency': sys_adj,
        'relation_features': groups['relation'][0],
        'relation_mask': groups['relation'][1],
        'event_features': groups['event'][0],
        'event_buckets': groups['event'][2],
        'event_mask': groups['event'][1],
        'event_option_features': ev_opts,
        'event_option_mask': ev_opt_mask,
        'tech_features': tx.to(device),
        'tech_buckets': tb.to(device),
        'tech_mask': tmask.to(device),
        'tech_adjacency': tech_adj.to(device),
        'tech_current_mask': tech_cur.to(device),
        'tech_candidate_mask': tech_cand.to(device),
        'meta': [{
            'country_id': s.get('country_id'), 'request_id': s.get('request_id'),
            'day': s.get('day'), 'episode_id': s.get('episode_id'),
            'observation_version': s.get('observation_version'),
            'visibility_model': s.get('visibility_model'),
        } for s in samples],
    }
    return batch
