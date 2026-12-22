"""MCP adapter that routes migrated action tools through the binary Engine API.

All normal-game action tools now execute via @le_engine ActionRegistry; this module only
translates MCP arguments into typed action parameters and turns structured results/errors
into MCP ToolResult/ToolError. Query/read tools remain in their read modules.
"""
from __future__ import annotations

import os
import sys

from .jsonrpc import ToolError

try:
    from rl.engine_client import EngineClient, EngineError
except Exception:  # ensure repo root is importable in unusual cwd
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from rl.engine_client import EngineClient, EngineError

# Action tools migrated into C++ ActionRegistry (all write actions).
ENGINE_ACTION_NAMES = set("""
select_research cancel_research hire_leader dismiss_leader assign_leader select_leader_trait
set_situation_approach toggle_edict start_terraforming cancel_terraforming ascend_colony
activate_relic set_council_agenda research_anomalies colonize land_armies claim_system
delete_ship_design set_job_priority set_job_workforce_limit move_fleet orbit_planet
follow_fleet survey set_fleet_stance build_outpost build_district build_building
clear_blocker recruit_planet_army demolish_district set_district_zone launch_council_agenda
market_trade upgrade_building adopt_tradition fleet_mia cancel_fleet_orders upgrade_fleet
reinforce_fleet disband_planet_army embark_all_armies change_civics set_species_rights
create_species_template modify_species_template delete_species_template
apply_species_template set_monthly_trade enact_planetary_decision set_planet_army_settings
cancel_construction collect_data excavate_site use_bypass explore_bypass
upgrade_megastructure build_megastructure build_ship create_ship_design update_ship_design
set_fleet_template_quota resolve_event open_notification open_alert
set_colony_designation set_policy resettle_population research_anomaly
research_special_project fly_fleet_to_coordinates merge_fleets
set_fleet_ground_support_stance hire_and_assign_leader activate_ascension_perk
return_fleet create_fleet move_ships_to_fleet split_fleet
fleet_jump_drive fleet_emergency_ftl fleet_set_cloaking
build_mining_station build_research_station cancel_research_special_project
leave_archaeological_site explore_astral_rift
dismantle_megastructure abort_dismantle_megastructure
overclock_megastructure megastructure_scripted_action
""".split())
from .modules import (actions_colony, actions_diplomacy, actions_fleet_extra,
                      actions_governance, actions_naming, actions_sector,
                      actions_species_collection, actions_starbase)
for _mod in (actions_diplomacy, actions_governance, actions_fleet_extra, actions_starbase,
             actions_sector, actions_naming, actions_species_collection, actions_colony):
    ENGINE_ACTION_NAMES.update(a for a, _d, _p, _r in _mod.SPECS)

_CLIENT = None
_ACTION_SPECS = None


def _client():
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = EngineClient(timeout=60.0)
    return _CLIENT


def _specs(client):
    global _ACTION_SPECS
    if _ACTION_SPECS is None:
        data = client.list_actions()
        _ACTION_SPECS = {}
        for a in data['actions']:
            params = []
            for p in a['params']:
                if ':' in p:
                    pname, ptype = p.split(':', 1)
                    params.append((pname, ptype))
            _ACTION_SPECS[a['name']] = params
    return _ACTION_SPECS


def _csv(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    return ','.join(str(x) for x in value)


def _prepare_args(action, args):
    a = dict(args or {})
    if action in ('select_research', 'cancel_research'):
        area = a.get('area')
        if isinstance(area, str):
            if area in ('physics', 'society', 'engineering'):
                a['area'] = ('physics', 'society', 'engineering').index(area)
            else:
                try:
                    a['area'] = int(area)
                except ValueError:
                    pass
    if action in ('change_civics',):
        a['add'] = _csv(a.get('add'))
        a['remove'] = _csv(a.get('remove'))
    elif action in ('create_species_template', 'modify_species_template'):
        a['traits'] = _csv(a.get('traits'))
    elif action == 'apply_species_template':
        a['colony_ids'] = _csv(a.get('colony_ids'))
    elif action in ('create_ship_design', 'update_ship_design'):
        slots = a.get('slots') or []
        lines = []
        for item in slots:
            if not isinstance(item, dict):
                raise ToolError('each slots entry must be an object')
            lines.append('\t'.join([
                str(item.get('component_key') or ''),
                str(item.get('section_index', -1) if item.get('section_index') is not None else -1),
                str(item.get('section_name') or ''),
                str(item.get('slot_index', -1) if item.get('slot_index') is not None else -1),
                str(item.get('slot_name') or ''),
            ]))
        a['slots'] = ';'.join(lines)
        cores = a.get('core_components') or []
        a['cores'] = _csv(cores)
    elif action == 'set_monthly_trade':
        a['resource'] = a.get('resource') or ''
        a['action'] = a.get('action') or 'buy'
        a['amount'] = int(a.get('amount') or 0)
        a['price_limit'] = int(round(float(a.get('price_limit') or 0)))
        a['cancel'] = 1 if a.get('cancel') else 0
        oid = a.get('order_id')
        a['order_id'] = -1 if oid is None else int(oid)
    elif action == 'set_planet_army_settings':
        for k in ('deploy_in_orbit', 'include_in_builder'):
            v = a.get(k)
            a[k] = -1 if v is None else (1 if v else 0)
    return a


def make_engine_action_handler(tool_name, action_name, schema):
    required = set((schema or {}).get('required') or [])

    def handler(args):
        try:
            client = _client()
            specs = _specs(client)
            if action_name not in specs:
                raise ToolError('action %r is not registered in Engine API' % action_name)
            hello = client.hello()
            country_id = hello.get('player_country_id')
            if country_id in (None, 0xFFFFFFFF):
                raise ToolError('no player country (front end?)')
            a = _prepare_args(action_name, args)
            aliases = {}
            if action_name in ('build_megastructure', 'upgrade_megastructure'):
                aliases['type_key'] = 'type'
            params = []
            for pname, ptype in specs[action_name]:
                if pname == 'country_id':
                    params.append((0, int(country_id) & 0xFFFFFFFF))
                    continue
                argname = aliases.get(pname, pname)
                if argname not in a or a[argname] is None:
                    if pname in required or argname in required:
                        raise ToolError('%s is required' % argname)
                    if ptype == 'u32':
                        val = 0
                    elif ptype == 'i64':
                        val = -1
                    elif ptype == 'str':
                        val = ''
                    elif ptype in ('u32[]', 'str[]'):
                        val = []
                    else:
                        val = 0
                else:
                    val = a[argname]
                if ptype == 'u32':
                    params.append((0, int(val) & 0xFFFFFFFF))
                elif ptype == 'i64':
                    params.append((1, int(round(val)) if isinstance(val, float) else int(val)))
                elif ptype == 'str':
                    params.append((2, val if isinstance(val, str) else str(val)))
                elif ptype == 'u32[]':
                    params.append((3, [int(x) & 0xFFFFFFFF for x in (val or [])]))
                elif ptype == 'str[]':
                    params.append((4, [str(x) for x in (val or [])]))
                else:
                    raise ToolError('unsupported param type %r' % ptype)
            res = client.execute_by_name(action_name, params)
            if res.get('status') == 'REJECTED' or not res.get('ok'):
                msg = res.get('message') or 'action rejected'
                err = res.get('error_name') or res.get('error_code')
                raise ToolError('%s (%s)' % (msg, err) if err else msg)
            return {
                'success': True,
                'action': action_name,
                'action_id': res.get('action_id'),
                'status': res.get('status'),
                'error_code': res.get('error_code'),
                'error_name': res.get('error_name'),
                'message': res.get('message', 'ok'),
                'state_version': res.get('state_version_after'),
                'task_refs': res.get('task_refs', []),
                'instant_changes': res.get('instant_changes', {'resources': [], 'entities': []}),
                'dirty': res.get('dirty', []),
            }
        except ToolError:
            raise
        except EngineError as e:
            raise ToolError(str(e))
        except Exception as e:
            raise ToolError(str(e))

    return handler


def wrap_engine_actions(server):
    """Replace migrated MCP action tool handlers with Engine API adapters."""
    wrapped = []
    for name, tool in list(server.tools.items()):
        if not name.startswith('stellaris_'):
            continue
        action_name = name[len('stellaris_'):]
        if action_name not in ENGINE_ACTION_NAMES:
            continue
        tool.handler = make_engine_action_handler(name, action_name, tool.input_schema)
        wrapped.append(name)
    return wrapped
