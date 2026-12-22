"""Species, artifact, exhibit and automation action schemas (4.5.2).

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
    ('set_default_species', 'Set the country default species.',
     [('species_id', _U)], ['species_id']),
    ('set_ai_robot_settings', 'Set robot building and colony allowance settings.',
     [('can_build_robots', _B), ('robot_colonies', _U), ('robot_colonies_with_free_buildings', _U)], ['can_build_robots', 'robot_colonies', 'robot_colonies_with_free_buildings']),
    ('artifact_action', 'Activate an artifact action by key.',
     [('artifact_action_key', _S)], ['artifact_action_key']),
    ('activate_astral_action', 'Activate an astral action by key.',
     [('astral_action_key', _S)], ['astral_action_key']),
    ('activate_accord', 'Set active accord on a patron relation.',
     [('relation_id', _U), ('active_accord', _U)], ['relation_id', 'active_accord']),
    ('unlock_exhibit', 'Unlock an exhibit by example/exhibit index (4.5.2 command uses indices, not specimen key).',
     [('exhibition_index', _U), ('exhibit_index', _U)], ['exhibition_index', 'exhibit_index']),
    ('sell_specimen', 'Sell a specimen exhibit (expected_specimen_key is accepted for parity and ignored).',
     [('exhibit_id', _U), ('expected_specimen_key', _S)], ['exhibit_id']),
    ('store_specimen', 'Move a specimen exhibit to storage.',
     [('exhibit_id', _U), ('expected_specimen_key', _S)], ['exhibit_id']),
    ('display_specimen', 'Move a specimen exhibit from storage to display.',
     [('exhibit_id', _U), ('expected_specimen_key', _S)], ['exhibit_id']),
    ('auto_research', 'Configure auto research; area physics/society/engineering.',
     [('area', _S), ('enabled', _B)], ['area', 'enabled']),
    ('configure_auto_buy', 'Configure automatic market buying.',
     [('enabled', _B)], ['enabled']),
    ('uplift_species', 'Begin uplifting a species (source_colony_id is accepted for parity and resolved by the engine).',
     [('source_colony_id', _U), ('species_id', _U)], ['species_id']),
    ('configure_auto_culling', 'Configure automatic culling for a ship category.',
     [('enabled', _B), ('ship_category_key', _S)], ['enabled', 'ship_category_key']),
    ('set_default_species_rights', 'Copy an owned species rights configuration to the country default.',
     [('template_species_id', _U)], ['template_species_id']),
    ('reset_species_rights', 'Reset a species rights configuration to the country default.',
     [('species_id', _U)], ['species_id']),
    ('create_and_apply_species_template', 'Copy a source species into a new template and start applying it to a colony species.',
     [('source_colony_id', _U), ('species_id', _U), ('source_species_id', _U)],
     ['source_colony_id', 'species_id', 'source_species_id']),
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
