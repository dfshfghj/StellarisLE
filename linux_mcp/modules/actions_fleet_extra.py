"""Fleet template, order and automation action schemas (4.5.2).

Schemas contain only user-facing parameters; ``country_id`` is injected by
``engine_action_adapter`` as the current player country.  Handlers are replaced
by the engine adapter in ``tools.register``.
"""
from __future__ import annotations

from ..jsonrpc import ToolError

_U = {"type": "integer"}
_I = {"type": "integer"}
_S = {"type": "string"}
_B = {"type": "boolean"}
_UA = {"type": "array", "items": {"type": "integer"}}


def _schema(props, required):
    p = {}
    for name, kind in props:
        p[name] = dict(kind)
    out = {"type": "object", "properties": p, "additionalProperties": False}
    if required:
        out["required"] = list(required)
    return out


SPECS = [
    ('create_fleet_template', 'Create a new fleet template.',
     [], []),
    ('copy_fleet_template', 'Copy an existing fleet template.',
     [('template_id', _U)], ['template_id']),
    ('destroy_fleet_template', 'Destroy a fleet template.',
     [('template_id', _U)], ['template_id']),
    ('split_fleet_template', 'Split a fleet template.',
     [('template_id', _U)], ['template_id']),
    ('configure_auto_ship_design', 'Enable/disable automatic ship design for an owner type.',
     [('enabled', _B), ('ship_owner_type', _U)], ['enabled']),
    ('set_ship_design_upgrade_target', 'Set the target ship design for upgrading ships.',
     [('design_id', _U), ('ship_ids', _UA)], ['design_id', 'ship_ids']),
    ('set_home_base', 'Set a fleet template home base to a starbase.',
     [('template_id', _U), ('starbase_id', _U)], ['template_id', 'starbase_id']),
    ('disband_fleet', 'Disband a fleet.',
     [('fleet_id', _U)], ['fleet_id']),
    ('terraform_fleet', 'Order a terraform fleet to terraform a planet.',
     [('fleet_id', _U), ('planet_id', _U), ('queue', _U)], ['fleet_id', 'planet_id']),
    ('set_space_fauna_growth_stance', 'Set space fauna growth stance (controlled/excessive).',
     [('fleet_id', _U), ('stance', _S)], ['fleet_id', 'stance']),
    ('switch_fleet_mission', 'Switch observation-station fleet mission (4.5.2 switch_mission_command).',
     [('fleet_id', _U), ('mission', _S)], ['fleet_id', 'mission']),
    ('assist_detection', 'Order a fleet to assist detection of another fleet; queue replace/first/last.',
     [('fleet_id', _U), ('target_fleet_id', _U), ('queue', _S)], ['fleet_id', 'target_fleet_id']),
    ('lock_bypass', 'Order a fleet to lock a bypass; queue replace/first/last.',
     [('fleet_id', _U), ('bypass_id', _U), ('queue', _S)], ['fleet_id', 'bypass_id']),
    ('active_reconnaissance', 'Order active reconnaissance of a planet; queue replace/first/last.',
     [('fleet_id', _U), ('planet_id', _U), ('queue', _S)], ['fleet_id', 'planet_id']),
    ('set_fleet_automation', 'Set country fleet automation default for an automation group.',
     [('automation_group', _U)], ['automation_group']),
    ('set_force_evasive_pathfinding', 'Set force evasive pathfinding on a fleet.',
     [('fleet_id', _U), ('enabled', _B)], ['fleet_id', 'enabled']),
    ('toggle_fleet_rally_troops', 'Rally troops to a fleet.',
     [('fleet_id', _U)], ['fleet_id']),
    ('set_system_restriction', 'Toggle restricted system setting for the actor country.',
     [('system_id', _U), ('setting', _B)], ['system_id', 'setting']),
    ('build_observation_station', 'Build an observation station above a primitive planet (queue replace/first/last; system_id accepted as context).',
     [('fleet_id', _U), ('planet_id', _U), ('system_id', _U), ('queue', _S)], ['fleet_id', 'planet_id']),
    ('remove_fleet_template_ship', 'Remove template quota of a ship design/growth stage (fleet_template_id or template_id).',
     [('fleet_template_id', _U), ('template_id', _U), ('design_id', _U), ('count', _U), ('growth_stage', _U)], ['design_id']),
    ('retrofit_template_design', 'Retrofit a fleet template design/growth stage to another design.',
     [('template_id', _U), ('from_design_id', _U), ('to_design_id', _U), ('from_growth_stage', _U), ('to_growth_stage', _U)],
     ['template_id', 'from_design_id', 'to_design_id']),
]


def _unwrapped(name):
    def handler(args):
        raise ToolError("%s is registered but no Engine API action handler wrapped it "
                        "(check lible_obs action registry)" % name)
    return handler


def register(server, link):
    for action, desc, props, required in SPECS:
        tool_name = "stellaris_" + action
        if tool_name in server.tools:
            continue
        server.add_tool(tool_name, desc, _schema(props, required), _unwrapped(action))
