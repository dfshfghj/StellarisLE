"""Diplomacy, espionage, federation and galactic-community action schemas (4.5.2).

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
    ('establish_spy_network', 'Assign a leader to establish/operate a spy network (4.5.2 assign_leader_command).',
     [('leader_id', _U), ('spy_network_id', _U)], ['leader_id', 'spy_network_id']),
    ('gather_spy_network_information', 'Create an espionage operation on a spy network (default operation_gather_information).',
     [('spy_network_id', _U), ('operation_type_key', _S), ('auto_accept', _U)], ['spy_network_id']),
    ('cancel_spy_network_operation', 'Cancel an espionage operation.',
     [('spy_network_id', _U), ('espionage_operation_id', _U)], ['spy_network_id', 'espionage_operation_id']),
    ('set_espionage_operation_auto_accept', 'Set auto-accept events for an espionage operation.',
     [('spy_network_id', _U), ('espionage_operation_id', _U), ('enabled', _B)], ['spy_network_id', 'espionage_operation_id', 'enabled']),
    ('declare_war', 'Propose declaration of war with a war goal type key.',
     [('target_country_id', _U), ('war_goal_type_key', _S)], ['target_country_id', 'war_goal_type_key']),
    ('offer_status_quo_peace', 'Offer status quo peace in a war.',
     [('target_country_id', _U), ('war_id', _U)], ['target_country_id', 'war_id']),
    ('offer_surrender', 'Offer surrender in a war.',
     [('target_country_id', _U), ('war_id', _U)], ['target_country_id', 'war_id']),
    ('offer_force_demands', 'Offer forced demands (demand surrender) in a war.',
     [('target_country_id', _U), ('war_id', _U)], ['target_country_id', 'war_id']),
    ('create_federation', 'Create a federation (4.5.2: uses action_invite_to_federation type).',
     [('recipient_country_id', _U), ('federation_type', _S)], ['recipient_country_id']),
    ('join_federation', 'Ask a federation leader to join its federation.',
     [('recipient_country_id', _U), ('federation_id', _U)], ['recipient_country_id']),
    ('propose_galactic_resolution', 'Propose a galactic resolution by definition key.',
     [('definition_key', _S), ('target_country_id', _U)], ['definition_key']),
    ('invite_to_federation', "Invite a country to the actor's federation.",
     [('recipient_country_id', _U)], ['recipient_country_id']),
    ('leave_federation', 'Leave a federation; target_country_id must be the federation leader.',
     [('target_country_id', _U), ('federation_id', _U)], ['target_country_id']),
    ('kick_from_federation', "Kick a country from the actor's federation.",
     [('target_country_id', _U), ('federation_id', _U)], ['target_country_id']),
    ('propose_federation_law', 'Propose a federation law (4.5.2 action_vote_for_federation_law; payload limited).',
     [('target_country_id', _U), ('law', _S)], ['target_country_id']),
    ('respond_to_diplomatic_action', 'Accept or reject a pending diplomatic action by action id.',
     [('action_id', _U), ('accept', _B)], ['action_id', 'accept']),
    ('vote_on_diplomatic_action', 'Vote on a pending diplomatic action.',
     [('action_id', _U), ('support', _B)], ['action_id', 'support']),
    ('cast_galactic_vote', 'Cast a galactic vote: stance support/oppose/abstain (or 0..2).',
     [('resolution_id', _U), ('stance', _S), ('force_valid_vote', _B)], ['resolution_id', 'stance']),
    ('end_senate_session', 'End the senate session for a resolution.',
     [('resolution_id', _U)], ['resolution_id']),
    ('borrow_galactic_diplomatic_weight', 'Borrow diplomatic weight for a resolution.',
     [('resolution_id', _U)], ['resolution_id']),
    ('veto_galactic_proposal', 'Veto a galactic resolution.',
     [('resolution_id', _U)], ['resolution_id']),
    ('set_galactic_proposal_stance', 'Set support/oppose stance on a proposed resolution (4.5.2).',
     [('resolution_id', _U), ('stance', _S)], ['resolution_id', 'stance']),
    ('withdraw_galactic_proposal', 'Withdraw a proposed resolution.',
     [('resolution_id', _U)], ['resolution_id']),
    ('propose_diplomatic_action', 'Propose a diplomatic action by name (proposal + target count_id; optional native action_type key).',
     [('proposal', _S), ('target_country_id', _U), ('action_type', _S)], ['proposal', 'target_country_id']),
    ('join_galactic_community', 'Join the galactic community.',
     [('has_galactic_emperor', _B)], []),
    ('leave_galactic_community', 'Leave the galactic community.',
     [], []),
    ('negotiate_subject_agreement', 'Negotiate an existing subject agreement (4.5.2 action_negotiate_existing_agreement).',
     [('target_country_id', _U), ('subject_diplomacy', _S), ('agreement_id', _U)], ['target_country_id']),
    ('propose_subject_agreement', 'Propose a subject agreement; operation demand_subjugation or ask_to_become_subjugated.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('change_subject_relationship', 'Change subject relationship; operation release_subject or ask_to_be_released_subject.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('change_federation_association', 'Change federation association status; operation request/offer/revoke/end_association.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('ask_to_leave_federation', 'Ask a federation leader to leave the federation.',
     [('target_country_id', _U)], ['target_country_id']),
    ('change_waystation_pact', 'Form or break a waystation pact; operation form_waystation_pact/break_waystation_pact.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('change_imperial_council', 'Add/remove imperial council member; operation add/remove.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('request_imperium_membership', 'Ask to join the galactic empire.',
     [('target_country_id', _U)], ['target_country_id']),
    ('reveal_presence', 'Reveal presence to a target country.',
     [('target_country_id', _U)], ['target_country_id']),
    ('change_pre_ftl_trade', 'Start/stop pre-FTL trade; operation pre_ftl_trade/stop_pre_ftl_trade.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('change_pre_ftl_enlightenment', 'Change pre-FTL enlightenment; operation societal/technological/stop_*.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('change_ideological_rivalry', '4.6 ideology action; returns an explicit not-available error on 4.5.2.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('invite_adopt_ideology', '4.6 ideology action; returns an explicit not-available error on 4.5.2.',
     [('target_country_id', _U), ('ideology_key', _S)], ['target_country_id']),
    ('support_subject_independence', "Support/stop supporting a subject's independence.",
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('change_secret_fealty', 'Pledge/propose/break secret fealty; operation pledge/propose/propose_to_break/break.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('change_subject_integration', 'Integrate or cancel subject integration; operation integrate/cancel.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('offer_trade_deal', 'Offer a trade deal (4.5.2 generic diplomatic action; trade payload limited).',
     [('target_country_id', _U), ('resource', _S), ('amount', _U), ('years', _U)], ['target_country_id']),
    ('cancel_trade_deal', 'Cancel a trade deal.',
     [('target_country_id', _U), ('deal_id', _U)], ['target_country_id']),
    ('change_diplomatic_relationship', 'Insult or declare/end rivalry; operation insult/declare_rivalry/end_rivalry.',
     [('target_country_id', _U), ('operation', _S)], ['target_country_id']),
    ('end_diplomatic_agreement', 'Break/recall an agreement; agreement research_agreement/commercial_pact/migration_treaty/non_aggression_pact/defensive_pact/guarantee_independence/embassy.',
     [('target_country_id', _U), ('agreement', _S)], ['target_country_id']),
    ('set_defender_war_goal', 'Choose the defender war goal type in an existing war.',
     [('war_id', _U), ('war_goal_type_key', _S)], ['war_id', 'war_goal_type_key']),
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
