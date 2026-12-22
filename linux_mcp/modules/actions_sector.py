"""Sector, capital and colony-automation action schemas (4.5.2).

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
    ('set_colony_automation', 'Enable/disable colony automation.',
     [('colony_id', _U), ('enabled', _B)], ['colony_id', 'enabled']),
    ('set_pending_colony_designation', 'Set pending colony designation and automation for a colony ship.',
     [('ship_id', _U), ('designation', _S), ('automation', _B)], ['ship_id', 'designation']),
    ('create_sector', 'Create a sector with a capital colony.',
     [('colony_id', _U)], ['colony_id']),
    ('add_planet_to_sector', "Add a colony's star system to a sector.",
     [('colony_id', _U), ('sector_id', _U)], ['colony_id', 'sector_id']),
    ('remove_planet_from_sector', "Remove a colony's star system from a sector.",
     [('colony_id', _U), ('sector_id', _U)], ['colony_id', 'sector_id']),
    ('set_sector_auto_expand', 'Toggle sector auto-expand.',
     [('sector_id', _U), ('enabled', _B)], ['sector_id']),
    ('move_sector_capital', 'Move a sector capital to a colony.',
     [('colony_id', _U), ('sector_id', _U)], ['colony_id', 'sector_id']),
    ('delete_sector', 'Delete a sector.',
     [('sector_id', _U)], ['sector_id']),
    ('move_capital', 'Move the empire capital to a colony.',
     [('colony_id', _U)], ['colony_id']),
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
