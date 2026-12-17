"""Lightweight Planning State for multi-action policy responses.

Not a full simulator: tracks resource spend, duplicate targets, mutually exclusive actions,
assigned fleets, selected research and approximate construction queue occupancy so obvious
conflicts are avoided before submission. Final legality remains with the engine.
"""
from __future__ import annotations

SPEND = {
    'build_district': {'minerals': 100.0},
    'build_building': {'minerals': 100.0},
    'build_ship': {'alloys': 50.0},
    'build_outpost': {'alloys': 75.0, 'influence': 50.0},
    'build_megastructure': {'alloys': 500.0, 'influence': 100.0},
    'market_trade': {},
}
MUTEX = {
    'toggle_edict': 'edict_key',
    'set_council_agenda': 'agenda_key',
    'set_fleet_stance': 'fleet_id',
    'orbit_planet': 'fleet_id',
    'move_fleet': 'fleet_id',
    'follow_fleet': 'fleet_id',
    'set_fleet_template_quota': 'fleet_id',
}


class PlanningState:
    def __init__(self, country_obs=None, queue_limit=4):
        self.country_obs = country_obs or {}
        self.queue_limit = queue_limit
        planning = self.country_obs.get('planning') or {}
        resources = planning.get('resources') or self.country_obs.get('resources') or {}
        self.resources = {k: float(v) for k, v in resources.items()
                          if isinstance(v, (int, float))}
        self.selected_research = {str(k): v for k, v in
                                  (planning.get('selected_research') or {}).items()}
        self.queue_used = {}
        for row in planning.get('construction_targets') or []:
            self.queue_used[int(row.get('planet_id', 0))] = int(row.get('queue_count', 0))
        self.fleets_assigned = set()
        self.used_targets = set()
        self.notes = []
        self.applied = []

    def can_apply(self, action, params):
        p = params or {}
        # duplicate target / mutex checks
        key_attr = MUTEX.get(action)
        if key_attr is not None and key_attr in p:
            key = (action, key_attr, p.get(key_attr))
            if key in self.used_targets:
                self.notes.append('skip duplicate/exclusive %s(%s)' % (action, p.get(key_attr)))
                return False
        if action in ('select_research',):
            area = p.get('area')
            cur = self.selected_research.get(str(area))
            if cur is not None and cur == p.get('tech_key'):
                self.notes.append('skip already selected research area %s' % area)
                return False
        if action in ('cancel_research',):
            area = p.get('area')
            if self.selected_research.get(str(area)) is None:
                self.notes.append('skip cancel idle research area %s' % area)
                return False
        if action in ('build_district', 'build_building', 'clear_blocker',
                      'set_district_zone', 'upgrade_building', 'recruit_planet_army'):
            pid = p.get('planet_id')
            if pid is not None:
                used = self.queue_used.get(int(pid), 0)
                if used >= self.queue_limit:
                    self.notes.append('skip planet %s construction queue full' % pid)
                    return False
                if action in ('build_district', 'build_building'):
                    bk = p.get('district_key') or p.get('building_key')
                    if ('build', int(pid), str(bk)) in self.used_targets:
                        self.notes.append('skip duplicate construction target %s' % (bk,))
                        return False
        if action in ('market_trade', 'set_monthly_trade') and p.get('cancel') in (0, None):
            resource = p.get('resource')
            units = int(p.get('units') or p.get('amount') or 0)
            if p.get('action') == 'buy' and resource and units > 0:
                # market trade pays from trade/energy; conservatively require some stock
                if self.resources and all(v <= 0 for v in self.resources.values()):
                    return False
        for res, cost in SPEND.get(action, {}).items():
            if res in self.resources and self.resources[res] < cost:
                self.notes.append('skip %s insufficient %s (%.1f < %.1f)' % (
                    action, res, self.resources[res], cost))
                return False
        return True

    def apply(self, action, params):
        p = params or {}
        key_attr = MUTEX.get(action)
        if key_attr is not None and key_attr in p:
            self.used_targets.add((action, key_attr, p.get(key_attr)))
        if action == 'select_research':
            self.selected_research[str(p.get('area'))] = p.get('tech_key')
        elif action == 'cancel_research':
            self.selected_research[str(p.get('area'))] = None
        elif action in ('build_district', 'build_building', 'clear_blocker',
                        'set_district_zone', 'upgrade_building', 'recruit_planet_army'):
            pid = p.get('planet_id')
            if pid is not None:
                self.queue_used[int(pid)] = self.queue_used.get(int(pid), 0) + 1
                if action in ('build_district', 'build_building'):
                    key = p.get('district_key') or p.get('building_key')
                    self.used_targets.add(('build', int(pid), str(key)))
        elif action in ('move_fleet', 'orbit_planet', 'follow_fleet', 'survey',
                        'build_outpost', 'colonize', 'land_armies'):
            fid = p.get('fleet_id')
            if fid is not None:
                self.fleets_assigned.add(int(fid))
        for res, cost in SPEND.get(action, {}).items():
            if res in self.resources:
                self.resources[res] -= cost
        self.applied.append({'action': action, 'params': p})

    def filter_actions(self, actions):
        kept = []
        for act in actions or []:
            name = act.get('action')
            params = act.get('params') or {}
            if name is None:
                kept.append(act)
                continue
            if self.can_apply(name, params):
                self.apply(name, params)
                kept.append(act)
        return kept


def planning_for_request(request, country_id):
    for co in request.get('countries') or []:
        if int(co.get('country_id', -1)) == int(country_id):
            return PlanningState(co)
    countries = request.get('countries') or []
    return PlanningState(countries[0] if countries else {})
