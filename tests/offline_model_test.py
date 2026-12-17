#!/usr/bin/env python3
"""Offline model and training pipeline verification (PyTorch required; no game process/RPC).

Checks catalog/TechGraph, feature pipeline, dynamic batching, model forward/backward,
action mask/sampling/log-prob, recurrent memory, checkpoint roundtrip, batch/single
consistency and NeuralPolicy offline decoding.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rl.batching import collate_samples
from rl.catalog import StaticCatalog, TechGraph, load_catalog
from rl.config import ModelConfig, TrainConfig, TrainingConfig, set_global_seed
from rl.features import (ActionSchema, FeatureProcessor, ParamResolver,
                         make_resolve_fn, param_candidate_coverage)
from rl.learner import BCLearner, load_checkpoint
from rl.model import build_model
from rl.policy import NeuralPolicy


class Checks:
    def __init__(self):
        self.rows = []

    def check(self, name, cond, detail=''):
        self.rows.append({'name': name, 'ok': bool(cond), 'detail': str(detail)})
        print('%s %s%s' % ('PASS' if cond else 'FAIL', name,
                           (' — ' + str(detail)) if detail else ''), flush=True)
        return bool(cond)

    def summary(self):
        passed = sum(1 for r in self.rows if r['ok'])
        return {'passed': passed, 'failed': len(self.rows) - passed,
                'rows': self.rows}


def load_action_catalog(path):
    data = json.load(open(path, 'r', encoding='utf-8'))
    return data.get('actions', data) if isinstance(data, dict) else data


def synthetic_catalog():
    c = StaticCatalog(metadata={'source': 'offline_test'})
    c.add_object('technology', 'tech_root', {'tier': 1, 'cost': 100, 'area': 'physics',
                                              'prerequisites': []})
    c.add_object('technology', 'tech_child', {'tier': 2, 'cost': 200, 'area': 'physics',
                                               'prerequisites': ['tech_root']})
    c.add_object('technology', 'tech_grand', {'tier': 3, 'cost': 400, 'area': 'society',
                                               'prerequisites': ['tech_child']})
    c.add_object('technology', 'tech_cycle_a', {'tier': 2, 'cost': 50,
                                                 'prerequisites': ['tech_cycle_b']})
    c.add_object('technology', 'tech_cycle_b', {'tier': 2, 'cost': 50,
                                                 'prerequisites': ['tech_cycle_a']})
    c.add_object('technology', 'tech_complex', {'tier': 2, 'cost': 80,
                                                 'prerequisites': [{'OR': [
                                                     'tech_root', 'tech_child']}]})
    c.add_object('district', 'district_city', {'cost': 100, 'jobs': 2})
    c.add_object('district', 'district_mining', {'cost': 100})
    c.add_object('building', 'building_capital', {'cost': 400})
    c.add_object('resource', 'energy', {'type': 'stockpile'})
    c.add_object('job', 'physicist', {})
    return c


def synthetic_observation():
    return {
        'country_id': 0, 'observation_kind': 'ai_empire_policy',
        'observation_version': 2, 'visibility_model': 'native_ai_aligned',
        'is_player': True, 'human_flag': True, 'controller_mode': 'external',
        'external_domains': ['all'], 'origin': 'origin_default',
        'authority': 'auth_democratic', 'ethics': ['ethic_egalitarian'],
        'civics': ['civic_beacon_of_liberty', 'civic_idealistic_foundation'],
        'species_traits': ['trait_organic', 'trait_adaptive'],
        'resources': {'energy': 1000.0, 'minerals': 500.0, 'food': 300.0,
                      'consumer_goods': 100.0, 'alloys': 150.0, 'unity': 200.0},
        'research': {
            'physics': {'area': 0, 'current': {'is_researching': True,
                                               'key': 'tech_root', 'tier': 1,
                                               'cost': 100},
                        'candidates': [{'key': 'tech_child', 'tier': 2, 'cost': 200}]},
            'society': {'area': 1, 'current': {'is_researching': False, 'key': '',
                                               'tier': 1, 'cost': 0},
                        'candidates': [{'key': 'tech_grand', 'tier': 3, 'cost': 400}]},
            'engineering': {'area': 2, 'current': {'is_researching': True,
                                                   'key': 'tech_root', 'tier': 1,
                                                   'cost': 100},
                            'candidates': []}},
        'empire': {'country_id': 0, 'colonies': 1, 'fleets': 2},
        'planets': [{
            'planet_id': 3, 'colony_id': 0, 'system_id': 0, 'name_key': 'NAME_Earth',
            'class_key': 'pc_continental', 'size': 18, 'stability': 80, 'crime': 0,
            'free_housing': 12, 'free_amenities': 30, 'pops': 40, 'districts': 4,
            'unemployed': 1,
            'jobs': [{'key': 'physicist', 'workforce': 20, 'max_workforce': 25,
                      'limit': 25}, {'key': 'politician', 'workforce': 4,
                                     'max_workforce': 4, 'limit': 4}],
            'zones': [{'zone_id': 0, 'key': 'zone_default',
                       'buildings': ['building_capital']},
                      {'zone_id': 1, 'key': 'zone_urban', 'buildings': []}],
            'districts_detail': [{'key': 'district_city', 'level': 2},
                                 {'key': 'district_mining', 'level': 1}],
            'construction_queue': [{'item_id': 11, 'key': 'district_mining',
                                    'type': 'district', 'remaining_days': 30}],
        }],
        'fleets': [{'fleet_id': 1, 'name_key': '1st Fleet', 'owner_id': 0,
                    'system_id': 0, 'is_own': True, 'ship_class': 'corvette',
                    'ship_class_id': 0, 'military_power': 120.5, 'ship_count': 3,
                    'template_id': 7, 'stance': 1}],
        'foreign_fleets': [{'fleet_id': 99, 'name_key': 'alien', 'owner_id': 1,
                            'system_id': 1, 'is_own': False, 'ship_class': 'corvette',
                            'ship_class_id': 0, 'military_power': 80.0,
                            'ship_count': 2, 'template_id': 8, 'at_war': False,
                            'communications': True}],
        'galaxy': {
            'systems': [
                {'system_id': 0, 'name_key': 'NAME_Sol', 'star_class': 'sc_g',
                 'owner_id': 0, 'intel_level': 4, 'is_own': True,
                 'is_adjacent': False, 'lanes': [1]},
                {'system_id': 1, 'name_key': 'NAME_Alpha', 'star_class': 'sc_k',
                 'owner_id': 1, 'intel_level': 2, 'is_own': False,
                 'is_adjacent': True, 'lanes': [0, 2]},
                {'system_id': 2, 'name_key': 'NAME_Beta', 'star_class': 'sc_m',
                 'owner_id': 4294967295, 'intel_level': 1, 'is_own': False,
                 'is_adjacent': False, 'lanes': [1]},
            ],
            'known_systems': [
                {'system_id': 0, 'name_key': 'NAME_Sol', 'star_class': 'sc_g',
                 'owner_id': 0, 'intel_level': 4, 'is_own': True,
                 'is_adjacent': False, 'lanes': [1]},
                {'system_id': 1, 'name_key': 'NAME_Alpha', 'star_class': 'sc_k',
                 'owner_id': 1, 'intel_level': 2, 'is_own': False,
                 'is_adjacent': True, 'lanes': [0, 2]},
            ],
            'own_systems': [0], 'visibility_filter': 'test',
        },
        'world_planets': [
            {'planet_id': 3, 'system_id': 0, 'owner_id': 0, 'colony_id': 0,
             'name_key': 'NAME_Earth', 'class_key': 'pc_continental', 'size': 18},
            {'planet_id': 10, 'system_id': 1, 'owner_id': 1, 'colony_id': 5,
             'name_key': 'NAME_Alpha_II', 'class_key': 'pc_desert', 'size': 15},
        ],
        'market': {'is_galactic_market': True, 'resources': [
            {'key': 'energy', 'batch_size': 100, 'buy_price': 1.3, 'sell_price': 0.7,
             'stockpile': 1000}], 'monthly_trades': []},
        'diplomacy': {'known_countries': [
            {'country_id': 1, 'communications': True, 'contact': True,
             'at_war': False, 'pacts': 1}]},
        'events': {'popup': False, 'open_windows': [
            {'window_id': 7, 'event_key': 'evt_test', 'option_count': 2,
             'options': [{'index': 0, 'potential': True, 'allowed': True},
                         {'index': 1, 'potential': False, 'allowed': True}]}]},
        'candidates': {
            'research_areas': ['physics', 'society', 'engineering'],
            'available_technologies': {
                'physics': ['tech_child', 'tech_grand'],
                'society': ['tech_grand'], 'engineering': ['tech_root']},
            'owned_planets': [{'id': 3, 'colony_id': 0, 'name_key': 'NAME_Earth',
                               'system_id': 0, 'class_key': 'pc_continental'}],
            'owned_colonies': [0],
            'owned_fleets': [{'id': 1, 'ship_class': 'corvette'}],
            'owned_fleets_ids': [1],
            'owned_military_fleets': [1],
            'owned_fleets_all': [1],
            'known_systems': [0, 1], 'visible_systems': [0, 1],
            'available_districts': ['district_city', 'district_mining'],
            'tradable_resources': ['energy', 'minerals', 'food',
                                   'consumer_goods', 'alloys'],
            'market_actions': ['buy', 'sell'],
            'boolean': ['0', '1'],
            'active_event_windows': [7],
            'event_window_options': {'7': [0, 1]},
            'planet_jobs': {'3': ['physicist', 'politician']},
            'fleet_stances': ['passive', 'aggressive', 'evasive'],
            'fleet_mia_types': ['emergency_ftl', 'return_home'],
            'monthly_trades': [], 'monthly_trades_ids': [],
            'owned_species': [1], 'leader_pool': [], 'hired_leaders': [],
            'available_edicts': ['edict_test'], 'adopted_civics': [],
            'available_agendas': [], 'available_traditions': [],
            'available_buildings': ['building_capital'],
            'available_zone_types': ['zone_default', 'zone_urban'],
            'species_traits': [], 'species_rights_categories': ['living_standards'],
            'species_right_values': {'living_standards': ['living_standard_normal']},
            'available_civics': ['civic_beacon_of_liberty'],
            'available_army_types': ['defense_army'],
            'held_relics': [], 'hired_leaders_ids': [],
            'owned_ship_designs': [7], 'buildable_ship_designs': [7],
            'ship_hull_sizes': ['corvette'], 'generated_name': ['Generated'],
            'planetary_decisions': [], 'clearable_blockers': [],
            'megastructure_upgrades': [], 'buildable_megastructures': [],
            'terraforming_options': [], 'colonizable_planets': [],
            'construction_queue': [], 'construction_queue_ids': [],
            'available_zones': [0, 1], 'available_action_types': [],
            'design_slots': [], 'design_cores': [], 'planet_jobs': {
                '3': ['physicist', 'politician']},
            'available_special_projects': [], 'leader_assignments': ['ruler'],
            'leader_assign_targets': [], 'leader_traits': [],
            'excavatable_sites': [], 'known_bypasses': [],
            'situation_approaches': [], 'available_situations': [],
            'visible_fleets': [1, 99], 'visible_unowned_systems': [1, 2],
            'toggle_optional': ['-1', '0', '1'],
        },
    }


def make_request(obs_list, rid=1, day=792011, episode='ep-test'):
    return {'request_id': rid, 'day': day, 'tick_counter': 4,
            'raw_date': day * 360, 'episode_id': episode,
            'gate': {'opportunity_id': rid, 'open': True, 'trigger': 'test'},
            'countries': obs_list}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--action-catalog', default=os.path.join(ROOT, 'configs',
                                                             'action_catalog.json'))
    ap.add_argument('--catalog', default=os.path.join(ROOT, 'configs',
                                                      'static_catalog.json'))
    ap.add_argument('--device', default='cpu')
    ap.add_argument('--out', default=None)
    args = ap.parse_args()

    import torch
    chk = Checks()
    set_global_seed(0)
    device = torch.device(args.device if args.device != 'auto' or
                          not torch.cuda.is_available() else 'cuda')
    action_catalog = load_action_catalog(args.action_catalog)
    schema = ActionSchema(action_catalog)
    real_catalog = load_catalog(args.catalog)
    syn_catalog = synthetic_catalog()

    # 1. catalog + tech graph
    tg = syn_catalog.tech_graph()
    chk.check('tech_graph_nodes_edges',
              len(tg.nodes) == 6 and len(tg.edges) == 4 and
              'tech_cycle_a' in tg.cycle_nodes and
              'tech_complex' in tg.metadata.get('complex_prereq_keys', []) and
              tg.depth[tg.index['tech_grand']] >= 2,
              'nodes=%d edges=%d cycles=%s depth_grand=%s' % (
                  len(tg.nodes), len(tg.edges), tg.cycle_nodes,
                  tg.depth[tg.index['tech_grand']]))
    feats = [tg.node_features(k) for k in tg.nodes]
    chk.check('tech_graph_features', all(len(f) == 16 for f in feats) and
              all(all(isinstance(x, float) and x == x for x in f) for f in feats),
              'dim=%d' % len(feats[0]))

    # 2. feature pipeline (v2 synthetic + legacy trajectory observation)
    mcfg = ModelConfig(hidden_dim=64, entity_dim=32, empire_dim=64, core_dim=96,
                       gnn_layers=2, tech_gnn_layers=2, core_attention_heads=4,
                       memory_dim=64, key_buckets=1024, key_embed_dim=8,
                       catalog_attr_dim=16, candidate_feat_dim=24, number_bins=8,
                       dropout=0.0)
    proc = FeatureProcessor(syn_catalog, mcfg)
    obs = synthetic_observation()
    req = make_request([obs])
    f0 = proc.encode_request(req, 0)
    chk.check('feature_pipeline_v2',
              len(f0['global_features']) == proc.dims['global'] and
              len(f0['planet_features']) == 1 and len(f0['job_features']) == 2 and
              len(f0['building_features']) == 1 and len(f0['system_edges']) == 4 and
              len(f0['relation_features']) == 1 and len(f0['event_features']) == 1 and
              len(f0['event_option_features'][0]) == 2 and
              f0['observation_version'] == 2 and
              f0['visibility_model'] == 'native_ai_aligned',
              'planets=%d jobs=%d systems=%d techs=%d' % (
                  len(f0['planet_features']), len(f0['job_features']),
                  len(f0['system_features']), len(f0['tech_features'])))
    empty_obs = {'country_id': 9}
    f_empty = proc.encode_observation(empty_obs, {})
    chk.check('feature_pipeline_empty_observation',
              len(f_empty['global_features']) == proc.dims['global'] and
              f_empty['resource_features'] == [] and f_empty['fleet_features'] == [],
              'empty handled')

    # 3. candidate resolver (depends_on / pointer / bins / entity_set)
    resolver = ParamResolver(syn_catalog, proc, obs, req, action_catalog)
    rn = make_resolve_fn(resolver)
    adefs = {a['name']: a for a in schema.actions}
    chosen = {}
    d_area, t_area = rn(adefs['select_research'], next(
        p for p in adefs['select_research']['params'] if p['name'] == 'area'), chosen)
    chosen['area'] = 0
    d_tech, t_tech = rn(adefs['select_research'], next(
        p for p in adefs['select_research']['params'] if p['name'] == 'tech_key'),
        chosen)
    d_units, _ = rn(adefs['market_trade'], next(
        p for p in adefs['market_trade']['params'] if p['name'] == 'units'), chosen)
    d_opt, t_opt = rn(adefs['resolve_event'], next(
        p for p in adefs['resolve_event']['params'] if p['name'] == 'option_index'),
        {'window_id': 7})
    d_dist, t_dist = rn(adefs['build_district'], next(
        p for p in adefs['build_district']['params'] if p['name'] == 'district_key'),
        {'planet_id': 3})
    chk.check('param_resolver_depends_and_kinds',
              len(t_area) == 3 and d_tech['kind'] == 'pointer' and
              [t['value'] for t in t_tech] == ['tech_child', 'tech_grand'] and
              d_units['kind'] == 'number_bins' and
              d_opt['kind'] == 'pointer' and [t['value'] for t in t_opt] == [0, 1] and
              [t['value'] for t in t_dist] == ['district_city', 'district_mining'],
              'tech=%s units=%s opt=%s' % (
                  [t['key'] for t in t_tech], d_units['kind'],
                  [t['value'] for t in t_opt]))
    d_set, t_set = rn(adefs['fleet_mia'], next(
        p for p in adefs['fleet_mia']['params'] if p['name'] == 'fleet_ids'),
        {})
    chk.check('param_resolver_entity_set',
              d_set['kind'] == 'entity_set' and [t['value'] for t in t_set] == [1],
              'tokens=%s' % [t['value'] for t in t_set])
    cov = param_candidate_coverage(
        obs, req, action_catalog, syn_catalog, proc, 'select_research',
        {'area': 0, 'tech_key': 'tech_child'}, resolver=resolver)
    cov_bad = param_candidate_coverage(
        obs, req, action_catalog, syn_catalog, proc, 'select_research',
        {'area': 0, 'tech_key': 'tech_not_available'}, resolver=resolver)
    chk.check('param_candidate_coverage',
              cov['covered'] and not cov_bad['covered'],
              'covered=%s bad=%s' % (cov['covered'], cov_bad['covered']))

    # 4. batching with different dynamic entity counts
    obs2 = copy.deepcopy(obs)
    obs2['country_id'] = 1
    obs2['planets'].append({
        'planet_id': 4, 'colony_id': 1, 'system_id': 1, 'class_key': 'pc_desert',
        'size': 12, 'stability': 60, 'crime': 2, 'free_housing': 3,
        'free_amenities': 5, 'pops': 12, 'districts': 2, 'unemployed': 0,
        'jobs': [{'key': 'physicist', 'workforce': 3, 'max_workforce': 5,
                  'limit': 5}],
        'zones': [], 'districts_detail': [], 'construction_queue': []})
    obs2['fleets'] = []
    obs2['foreign_fleets'] = []
    obs2['events'] = {'popup': False, 'open_windows': []}
    f1 = proc.encode_request(make_request([obs2], rid=2), 1)
    batch = collate_samples([f0, f1], device=device)
    chk.check('dynamic_batch_collation',
              batch['planet_features'].shape[0] == 2 and
              batch['planet_mask'][0].sum().item() == 1 and
              batch['planet_mask'][1].sum().item() == 2 and
              batch['fleet_mask'][1].sum().item() == 0 and
              batch['system_adjacency'].shape == (2, 3, 3),
              'planet mask=%s system shape=%s' % (
                  batch['planet_mask'].sum(dim=1).tolist(),
                  tuple(batch['system_adjacency'].shape)))

    # 5. model build/forward/backward/recurrent
    model = build_model(mcfg, proc.dims, schema).to(device)
    n_params = sum(p.numel() for p in model.parameters())
    out = model.encode(batch)
    chk.check('model_forward',
              out['core'].shape == (2, mcfg.core_dim) and
              out['memory'].shape == (2, mcfg.memory_dim) and
              out['value'].shape == (2,) and torch.isfinite(out['core']).all(),
              'params=%d core=%s' % (n_params, tuple(out['core'].shape)))
    loss = out['value'].sum() + out['core'].pow(2).mean()
    loss.backward()
    grads = [p.grad for p in model.parameters() if p.grad is not None]
    chk.check('model_backward', len(grads) > 0 and all(torch.isfinite(g).all()
                                                       for g in grads),
              'grad_tensors=%d' % len(grads))

    model.eval()
    with torch.no_grad():
        b_single = collate_samples([f0], device=device)
        o_single = model.encode(b_single)
        chk.check('batch_single_consistency',
                  torch.allclose(o_single['core'][0], out['core'][0], atol=1e-5) and
                  torch.allclose(o_single['value'][0], out['value'][0], atol=1e-5),
                  'max_diff=%.2e' % (o_single['core'][0] - out['core'][0]).abs().max().item())
        mem = torch.randn(1, mcfg.memory_dim, device=device)
        o_mem = model.encode(b_single, memory=mem)
        o_mem2 = model.encode(b_single, memory=o_mem['memory'])
        chk.check('recurrent_memory_effect',
                  not torch.allclose(o_mem['core'], o_single['core']) and
                  not torch.allclose(o_mem2['memory'], o_mem['memory']) and
                  o_mem['memory'].shape == (1, mcfg.memory_dim),
                  'memory shape=%s' % (tuple(o_mem['memory'].shape),))

    # 6. action mask / sampling / END / teacher forcing / logprob
    mask = model.action_mask_tensor(b_single, device=device)[0]
    decode_resolver = make_resolve_fn(ParamResolver(syn_catalog, proc, obs, req,
                                                    action_catalog))
    with torch.no_grad():
        res_sample = model.decoder.decode_sequence(
            out['core'][0:1], mask, decode_resolver, max_steps=3, sample=True,
            temperature=1.0)
        finite_lp = torch.isfinite(torch.as_tensor(res_sample['logprob']).float()).item()
        any_action = len([a for a in res_sample['actions'] if a['action'] != '__END__'])
        # mask everything -> only END allowed
        empty_mask = torch.zeros_like(mask)
        res_end = model.decoder.decode_sequence(
            out['core'][0:1], empty_mask, decode_resolver, max_steps=2, sample=True)
        chk.check('action_mask_sampling_logprob',
                  finite_lp and
                  res_end['actions'] and res_end['actions'][0]['action'] == '__END__' and
                  res_end['actions'][0]['action_index'] == schema.end_index,
                  'sampled=%d end_only=%s' % (any_action, res_end['actions']))
    # forced teacher step (kept outside no_grad to verify differentiable logprob)
    forced = [{'action': 'select_research',
               'params': {'area': 0, 'tech_key': 'tech_child'}},
              {'action': 'build_district',
               'params': {'planet_id': 3, 'district_key': 'district_city'}}]
    with torch.enable_grad():
        res_forced = model.decoder.decode_sequence(
            out['core'][0:1], mask, decode_resolver, max_steps=3,
            forced_actions=forced)
        lp = res_forced['logprob']
        chk.check('teacher_forcing_logprob',
                  torch.isfinite(lp) and len(res_forced['type_targets']) == 3 and
                  len(res_forced['param_targets']) >= 4 and
                  res_forced['type_targets'][-1] == schema.end_index and
                  lp.requires_grad,
                  'steps=%d params=%d lpl=%.3f' % (
                      len(res_forced['type_targets']),
                      len(res_forced['param_targets']), float(lp.detach())))
    # empty candidates -> no illegal action generated
    obs_empty = copy.deepcopy(obs)
    obs_empty['candidates'] = {}
    req_empty = make_request([obs_empty], rid=3)
    f_e = proc.encode_request(req_empty, 0)
    b_e = collate_samples([f_e], device=device)
    with torch.no_grad():
        o_e = model.encode(b_e)
    res_e = model.decoder.decode_sequence(
        o_e['core'], mask, make_resolve_fn(ParamResolver(
            syn_catalog, proc, obs_empty, req_empty, action_catalog)),
        max_steps=2, sample=False)
    chk.check('empty_candidate_graceful',
              all(a['action'] == '__END__' for a in res_e['actions']),
              'actions=%s' % [a['action'] for a in res_e['actions']])

    # 7. BC learner forward/backward/checkpoint roundtrip/NeuralPolicy
    tcfg = TrainingConfig(model=mcfg,
                          train=TrainConfig(seed=0, batch_size=2, epochs=1, lr=1e-3))
    sample = {
        'key': 'synthetic:1:0', 'episode_id': 'ep-test', 'request_id': 1,
        'country_id': 0, 'day': 792011, 'features': f0, 'observation': obs,
        'request': req, 'actions': forced, 'reward': 2.0,
    }
    learner = BCLearner(model, tcfg, syn_catalog, proc, action_catalog,
                        device=str(device))
    hist = learner.fit([sample], [sample], max_steps=1)
    tr = [h for h in hist if h.get('kind') != 'val'][0]
    vm_before = learner.evaluate([sample])
    ckpt_path = os.path.join(ROOT, 'out', 'offline_model_test_ckpt.pt')
    learner.save_checkpoint(ckpt_path, extra={'test': True})
    learner2, payload = load_checkpoint(ckpt_path, catalog=syn_catalog,
                                        action_catalog=action_catalog,
                                        device=str(device))
    vm_after = learner2.evaluate([sample])
    chk.check('bc_learner_and_checkpoint',
              all(k in tr for k in ('loss', 'type_loss', 'param_loss',
                                    'type_accuracy', 'param_accuracy')) and
              abs(vm_before['loss'] - vm_after['loss']) < 1e-5 and
              torch.allclose(learner.model.decoder.bin_head.weight,
                             learner2.model.decoder.bin_head.weight) and
              payload.get('schema_version') == 1,
              'loss=%.3f/%.3f type_acc=%.2f' % (
                  vm_before['loss'], vm_after['loss'], tr['type_accuracy']))
    policy = NeuralPolicy(learner2, action_catalog, syn_catalog, proc,
                          device=str(device), sample=False, max_actions=2)
    acts = policy.decide(req)
    chk.check('neural_policy_offline_decide',
              isinstance(acts, list) and
              all(isinstance(a, dict) and 'action' in a and 'country_id' in a and
                  isinstance(a.get('params'), dict) for a in acts) and
              len(policy.memory) == 1,
              'actions=%s memory=%d' % ([a['action'] for a in acts],
                                        len(policy.memory)))
    policy.reset()
    chk.check('neural_policy_reset_memory', len(policy.memory) == 0)

    summary = chk.summary()
    out_data = {
        'summary': summary,
        'metrics': {'params': int(n_params), 'device': str(device)},
        'schema_actions': len(schema.actions),
    }
    print('SUMMARY passed=%d failed=%d' % (summary['passed'], summary['failed']),
          flush=True)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(out_data, f, ensure_ascii=False, indent=2)
    return 0 if summary['failed'] == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
