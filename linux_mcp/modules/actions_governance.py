"""Council, election and faction action schemas (4.5.2).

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
    ('launch_council_agenda_early', 'Launch the current council agenda early.',
     [], []),
    ('unlock_council_position', 'Unlock a council position type by key.',
     [('council_position_type', _S)], ['council_position_type']),
    ('add_council_position', 'Add a leader to a council position.',
     [('council_position_id', _U), ('leader_id', _U)], ['council_position_id', 'leader_id']),
    ('emergency_election', 'Call an emergency election.',
     [], []),
    ('elect_ruler', 'Select the election winner leader.',
     [('leader_id', _U)], ['leader_id']),
    ('support_election_candidate', 'Support an election candidate leader.',
     [('leader_id', _U)], ['leader_id']),
    ('faction_action', 'Execute a faction action by action index.',
     [('faction_id', _U), ('action_index', _U)], ['faction_id', 'action_index']),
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
