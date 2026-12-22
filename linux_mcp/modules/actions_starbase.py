"""Starbase and construction-queue action schemas (4.5.2).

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
    ('set_starbase_module', 'Install a starbase module at a slot (starbase_id, component_id, slot_index).',
     [('starbase_id', _U), ('component_id', _S), ('slot_index', _U)], ['starbase_id', 'component_id', 'slot_index']),
    ('set_starbase_building', 'Install a starbase building at a slot (starbase_id, component_id, slot_index).',
     [('starbase_id', _U), ('component_id', _S), ('slot_index', _U)], ['starbase_id', 'component_id', 'slot_index']),
    ('repair_fleet', 'Queue a repair fleet order for a fleet.',
     [('fleet_id', _U), ('queue', _U)], ['fleet_id']),
    ('upgrade_starbase', 'Queue a starbase upgrade to target_level (starbase level key).',
     [('starbase_id', _U), ('target_level', _S)], ['starbase_id', 'target_level']),
    ('build_colony_ship', 'Queue a colony ship at a shipyard starbase.',
     [('shipyard_starbase_id', _U), ('design_id', _U), ('species_id', _U), ('queue', _U)], ['shipyard_starbase_id', 'design_id']),
    ('cancel_army_recruitment', 'Cancel a queued army recruitment item from a colony queue.',
     [('source_colony_id', _U), ('item_id', _U), ('army_type', _S), ('species_id', _U)], ['source_colony_id', 'item_id', 'army_type']),
    ('upgrade_defense_platforms', 'Upgrade defense platform design at a starbase.',
     [('starbase_id', _U)], ['starbase_id']),
    ('reorder_construction', 'Reorder a construction queue item; priority raise_once/raise_max/lower_once/lower_max.',
     [('queue_item_id', _U), ('priority', _S)], ['queue_item_id', 'priority']),
    ('dismantle_starbase', 'Dismantle a starbase.',
     [('starbase_id', _U)], ['starbase_id']),
    ('downgrade_starbase', 'Downgrade a starbase.',
     [('starbase_id', _U)], ['starbase_id']),
    ('dismantle_starbase_component', 'Dismantle a starbase component; type 0=module/1=building, slot index.',
     [('starbase_id', _U), ('type', _U), ('slot', _U)], ['starbase_id', 'type', 'slot']),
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
