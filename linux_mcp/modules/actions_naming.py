"""Persistent rename action schemas (4.5.2).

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
    ('rename_fleet', 'Rename a fleet.',
     [('fleet_id', _U), ('new_name', _S)], ['fleet_id', 'new_name']),
    ('rename_ship', 'Rename a ship.',
     [('ship_id', _U), ('new_name', _S)], ['ship_id', 'new_name']),
    ('rename_planet', 'Rename a planet.',
     [('planet_id', _U), ('new_name', _S)], ['planet_id', 'new_name']),
    ('rename_system', 'Rename a star system.',
     [('system_id', _U), ('new_name', _S)], ['system_id', 'new_name']),
    ('rename_leader', 'Rename a leader.',
     [('leader_id', _U), ('new_name', _S)], ['leader_id', 'new_name']),
    ('rename_country', 'Rename the actor country.',
     [('new_name', _S)], ['new_name']),
    ('rename_species', 'Rename a species (name, plural, adjective).',
     [('species_id', _U), ('new_name', _S), ('new_plural', _S), ('new_adjective', _S)], ['species_id', 'new_name']),
    ('rename_army', 'Rename an army.',
     [('army_id', _U), ('new_name', _S)], ['army_id', 'new_name']),
    ('rename_sector', 'Rename a sector.',
     [('sector_id', _U), ('new_name', _S)], ['sector_id', 'new_name']),
    ('rename_faction', 'Rename a faction.',
     [('faction_id', _U), ('new_name', _S)], ['faction_id', 'new_name']),
    ('rename_ruler_titles', 'Rename ruler titles and optionally toggle heir title.',
     [('male_title', _S), ('female_title', _S), ('heir', _B)], ['male_title', 'female_title']),
    ('rename_council_titles', 'Rename council position titles.',
     [('council_position_id', _U), ('male_title', _S), ('female_title', _S)], ['council_position_id', 'male_title', 'female_title']),
    ('rename_waystation_network', 'Rename a waystation network.',
     [('waystation_network_id', _U), ('new_name', _S)], ['waystation_network_id', 'new_name']),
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
