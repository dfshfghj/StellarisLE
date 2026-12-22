"""Colony building/job action schemas already present in Engine API (4.5.2).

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
    ('destroy_building', 'Destroy a colony building.',
     [('planet_id', _U), ('building_id', _U)], ['planet_id', 'building_id']),
    ('downgrade_building', 'Downgrade a colony building.',
     [('planet_id', _U), ('building_id', _U)], ['planet_id', 'building_id']),
    ('toggle_building_enabled', 'Toggle a colony building enabled state.',
     [('planet_id', _U), ('building_id', _U)], ['planet_id', 'building_id']),
    ('set_job_automated_workforce_limit', 'Set automated workforce limit for a job.',
     [('planet_id', _U), ('job_key', _S), ('limit', _U)], ['planet_id', 'job_key', 'limit']),
    ('set_job_favorite', 'Prioritize or clear a colony job.',
     [('planet_id', _U), ('job_key', _S), ('enabled', _B)], ['planet_id', 'job_key', 'enabled']),
    ('assign_governor', 'Assign a governor leader to a colony.',
     [('planet_id', _U), ('leader_id', _U)], ['planet_id', 'leader_id']),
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
