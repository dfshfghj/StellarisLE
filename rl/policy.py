"""Neural policy adapter for the existing Controller request contract.

Wraps a trained PyTorch model, FeatureProcessor, StaticCatalog and action schema. Keeps
per-empire recurrent memory keyed by (episode_id, country_id) and exposes decide(request)
compatible with rl.rule_policy.run_policy_loop. No RPC/game calls are made while deciding.
"""
from __future__ import annotations

from rl.features import ActionSchema, ParamResolver, make_resolve_fn
from rl.learner import load_checkpoint
from rl.planning import PlanningState


class NeuralPolicy:
    def __init__(self, learner, action_catalog, catalog, processor, device='cpu',
                 sample=True, temperature=1.0, max_actions=4, use_planning=True,
                 research_only_domains=True):
        self.learner = learner
        self.model = learner.model
        self.action_catalog = action_catalog
        self.schema = ActionSchema(action_catalog)
        self.catalog = catalog
        self.processor = processor
        self.device = device
        self.sample = sample
        self.temperature = temperature
        self.max_actions = int(max_actions)
        self.use_planning = use_planning
        self.research_only_domains = research_only_domains
        self.memory = {}
        self.reset_count = 0

    @classmethod
    def from_checkpoint(cls, checkpoint_path, catalog=None, device='cpu',
                        action_catalog=None, **kwargs):
        learner, payload = load_checkpoint(checkpoint_path, catalog=catalog,
                                           action_catalog=action_catalog, device=device)
        catalog = learner.catalog
        processor = learner.processor
        return cls(learner, learner.action_catalog, catalog, processor,
                   device=device, **kwargs)

    def reset(self, episode_id=None):
        if episode_id is None:
            self.memory.clear()
        else:
            for k in list(self.memory.keys()):
                if k[0] == episode_id:
                    self.memory.pop(k, None)
        self.reset_count += 1

    def _action_mask_for(self, obs):
        torch = __import__('torch')
        base = self.schema.mask(include_maturity_min=1)
        if not self.research_only_domains:
            return torch.tensor(base, dtype=torch.bool, device=self.device)
        doms = set(obs.get('external_domains') or [])
        if 'all' in doms or 'full' in doms:
            return torch.tensor(base, dtype=torch.bool, device=self.device)
        if 'research' in doms:
            names = {'select_research', 'cancel_research'}
            return torch.tensor(
                [bool(base[i]) and n in names
                 for i, n in enumerate(self.schema.actions)],
                dtype=torch.bool, device=self.device)
        return torch.tensor([False] * len(base), dtype=torch.bool, device=self.device)

    def decide(self, request):
        torch = __import__('torch')
        actions_out = []
        countries = request.get('countries') or []
        episode_id = str(request.get('episode_id') or '')
        # encode requested countries in one batch (each shares the model, separate memory)
        active = []
        for co in countries:
            mode = co.get('controller_mode')
            if mode not in ('external', 'hybrid'):
                continue
            cid = int(co.get('country_id', 0))
            feat = self.processor.encode_observation(co, request)
            active.append((co, cid, feat))
        if not active:
            return []
        from rl.batching import collate_samples
        batch = collate_samples([f for _, _, f in active], device=self.device)
        self.model.eval()
        with torch.no_grad():
            # process one at a time with per-empire memory so recurrent state stays separate
            for co, cid, feat in active:
                mem_key = (episode_id, cid)
                # encode single-sample batch for this empire
                b1 = collate_samples([feat], device=self.device)
                prev_mem = self.memory.get(mem_key)
                out = self.model.encode(b1, memory=prev_mem)
                new_mem = out['memory'].detach().clone()
                core = out['core']
                self.memory[mem_key] = new_mem
                mask = self._action_mask_for(co)
                if not bool(mask.any().item()):
                    continue
                resolver = ParamResolver(self.catalog, self.processor, co, request,
                                         self.action_catalog)
                resolve_fn = make_resolve_fn(resolver)
                res = self.model.decoder.decode_sequence(
                    core, mask, resolve_fn, max_steps=self.max_actions,
                    sample=self.sample, temperature=self.temperature,
                    forced_actions=None)
                planning = PlanningState(co) if self.use_planning else None
                for act in res.get('actions') or []:
                    name = act.get('action')
                    if name == '__END__' or not name:
                        continue
                    params = dict(act.get('params') or {})
                    params['country_id'] = cid
                    if planning is not None and not planning.can_apply(name, params):
                        continue
                    if planning is not None:
                        planning.apply(name, params)
                    actions_out.append({'country_id': cid, 'action': name,
                                        'params': params})
        return actions_out
