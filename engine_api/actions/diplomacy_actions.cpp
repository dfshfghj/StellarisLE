// Diplomatic, espionage, federation and galactic-community actions (4.5.2).
#include "actions/domain_helpers.hpp"

namespace le {

namespace {

// ---------------------------------------------------------------------------
// Diplomatic action proposal helper (4.5.2: one command + CDiplomaticAction*)

enum DiploPatchKind {
    DP_NONE = 0,
    DP_DECLARE_WAR = 1,
    DP_OFFER_PEACE = 2,
};

ActionResult diplo_propose(uintptr_t base, const std::vector<Param>& ps, const std::string& type_key,
                           uint32_t target_id, const char* okmsg, DiploPatchKind patch,
                           uint32_t patch_a = 0, uint32_t patch_b = 0) {
    uintptr_t cp = 0, tcp = 0;
    uint32_t raw = 0, traw = 0;
    // resolve actor from param 0
    uint32_t actor_id = 0;
    if (ps.empty() || !param_u32(ps, 0, actor_id)) return err_res(1, "missing country_id");
    if (!find_country_raw(base, actor_id, &cp, &raw) || !cp)
        return err_res(2, "country not found");
    if (!target_id || !find_country_raw(base, target_id, &tcp, &traw) || !tcp)
        return err_res(2, "target country not found");
    uintptr_t type = db_by_key(base, DB_DIPLO_ACTION_TYPE, type_key);
    if (!type) return err_res(2, "unknown diplomatic action type '" + type_key + "'");
    uintptr_t action_ptr = 0;
    if (!eng_invoke(RVA_CREATE_DIPLOMATIC_ACTION, type, cp, tcp, 0, &action_ptr) ||
        !valid_ptr(action_ptr))
        return err_res(5, "could not create diplomatic action for '" + type_key + "'");
    if (patch == DP_DECLARE_WAR) {
        // caller passes the already resolved war-goal type pointer in patch_b
        uintptr_t wg_type = (uintptr_t)patch_b;
        if (wg_type && valid_ptr(wg_type)) {
            uint64_t p = (uint64_t)wg_type;
            le_bridge_mem_write(action_ptr + 88, &p, 8);
        }
        uint32_t a = raw & 0xFFFFFFU, t = traw & 0xFFFFFFU;
        le_bridge_mem_write(action_ptr + 100, &a, 4);
        le_bridge_mem_write(action_ptr + 104, &t, 4);
    } else if (patch == DP_OFFER_PEACE) {
        uint32_t war_ref = patch_a;
        uint32_t opt = patch_b;
        le_bridge_mem_write(action_ptr + 96, &war_ref, 4);
        le_bridge_mem_write(action_ptr + 100, &opt, 4);
    }
    Cmd cmd("diplo_action_propose_command");
    if (!cmd.ok()) return err_res(5, "diplo_action_propose_command unavailable");
    uint64_t ap = (uint64_t)action_ptr;
    if (!cmd.raw_write(0x20, &ap, 8))
        return err_res(5, "could not attach diplomatic action");
    std::string r;
    if (!cmd.valid(r) || !cmd.post())
        return err_res(3, r.empty() ? "The game refused the diplomatic action" : r);
    g_state_rev.fetch_add(1);
    uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
    uint32_t ctr = (gs && valid_ptr(gs)) ? u32(gs + 0x168) : 0;
    uint64_t aid = ((uint64_t)ctr << 32) | (uint64_t)(raw & 0xFFFFFFFFU);
    char buf[96];
    snprintf(buf, sizeof(buf), "%s (action id %llu)", okmsg, (unsigned long long)aid);
    return ok_res(buf);
}

std::string diplo_arg_str(const std::vector<Param>& ps, size_t i) {
    std::string s;
    if (i < ps.size()) param_str(ps, i, s);
    return s;
}

uint32_t diplo_arg_u32(const std::vector<Param>& ps, size_t i) {
    uint32_t v = 0;
    if (i < ps.size()) param_u32(ps, i, v);
    return v;
}

// Generic diplo-action wrapper: parameter 1 is target_country_id, optional parameter 2 operation.
ActionResult action_diplo_mapped(uintptr_t base, const std::vector<Param>& ps, const char* okmsg) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t target = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, target))
        return err_res(1, "expected (country_id, target_country_id)");
    std::string op = diplo_arg_str(ps, 2);
    std::string type_key;
    if (strcmp(okmsg, "change_subject_relationship") == 0) {
        if (op == "ask_to_be_released_subject") type_key = "action_ask_to_be_released_subject";
        else type_key = "action_release_subject";
    } else if (strcmp(okmsg, "change_federation_association") == 0) {
        if (op == "offer_association" || op == "offer") type_key = "action_offer_federation_association_status";
        else if (op == "revoke_association" || op == "revoke") type_key = "action_revoke_federation_association_status";
        else if (op == "end_association" || op == "end") type_key = "action_end_federation_association_status";
        else type_key = "action_ask_for_federation_association_status";
    } else if (strcmp(okmsg, "change_waystation_pact") == 0) {
        if (op == "break_waystation_pact" || op == "break") type_key = "action_break_waystation_pact";
        else type_key = "action_form_waystation_pact";
    } else if (strcmp(okmsg, "change_imperial_council") == 0) {
        if (op == "remove_imperial_council_member" || op == "remove") type_key = "action_remove_imperial_council_member";
        else type_key = "action_add_imperial_council_member";
    } else if (strcmp(okmsg, "change_pre_ftl_trade") == 0) {
        if (op == "stop_pre_ftl_trade" || op == "stop") type_key = "action_stop_pre_ftl_trade";
        else type_key = "action_pre_ftl_trade";
    } else if (strcmp(okmsg, "change_pre_ftl_enlightenment") == 0) {
        if (op == "stop_societal_enlightenment" || op == "stop_societal") type_key = "action_stop_societal_enlightenment";
        else if (op == "open_technological_enlightenment" || op == "open_technological") type_key = "action_open_technological_enlightenment";
        else if (op == "stop_open_technological_enlightenment" || op == "stop_open_technological") type_key = "action_stop_open_technological_enlightenment";
        else type_key = "action_societal_enlightenment";
    } else if (strcmp(okmsg, "change_secret_fealty") == 0) {
        if (op == "break" || op == "break_secret_fealty") type_key = "action_break_secret_fealty";
        else if (op == "propose_to_break" || op == "propose_to_break_secret_fealty") type_key = "action_propose_to_break_secret_fealty";
        else if (op == "propose" || op == "propose_secret_fealty") type_key = "action_propose_secret_fealty";
        else type_key = "action_pledge_secret_fealty";
    } else if (strcmp(okmsg, "change_subject_integration") == 0) {
        if (op == "cancel" || op == "cancel_subject_integration") type_key = "action_cancel_subject_integration";
        else type_key = "action_integrate_subject";
    } else if (strcmp(okmsg, "support_subject_independence") == 0) {
        if (op == "break" || op == "break_support") type_key = "action_break_support";
        else type_key = "action_support_independence";
    } else if (strcmp(okmsg, "change_diplomatic_relationship") == 0) {
        if (op == "declare_rivalry" || op == "make_rival") type_key = "action_make_rival";
        else if (op == "end_rivalry" || op == "stop_rivalry") type_key = "action_end_rivalry";
        else type_key = "action_insult";
    } else if (strcmp(okmsg, "end_diplomatic_agreement") == 0) {
        if (op == "research_agreement") type_key = "action_break_research_agreement";
        else if (op == "commercial_pact") type_key = "action_break_commercial_pact";
        else if (op == "migration_treaty") type_key = "action_break_migration_pact";
        else if (op == "non_aggression_pact") type_key = "action_break_non_aggression_pact";
        else if (op == "defensive_pact") type_key = "action_break_defensive_pact";
        else if (op == "guarantee_independence") type_key = "action_break_guarantee";
        else if (op == "embassy") type_key = "action_recall_embassy";
        else type_key = "action_break_research_agreement";
    } else if (strcmp(okmsg, "propose_subject_agreement") == 0) {
        if (op == "ask_to_become_subjugated" || op == "ask") type_key = "action_ask_to_become_subjugated";
        else type_key = "action_demand_subjugation";
    } else if (strcmp(okmsg, "negotiate_subject_agreement") == 0) {
        type_key = "action_negotiate_existing_agreement";
    } else if (strcmp(okmsg, "propose_federation_law") == 0) {
        type_key = "action_vote_for_federation_law";
    } else if (strcmp(okmsg, "create_federation") == 0 || strcmp(okmsg, "invite_to_federation") == 0) {
        type_key = "action_invite_to_federation";
    } else if (strcmp(okmsg, "join_federation") == 0) {
        type_key = "action_ask_to_join_federation";
    } else if (strcmp(okmsg, "leave_federation") == 0) {
        type_key = "action_leave_federation";
    } else if (strcmp(okmsg, "kick_from_federation") == 0) {
        type_key = "action_kick_from_federation";
    } else if (strcmp(okmsg, "ask_to_leave_federation") == 0) {
        type_key = "action_ask_to_leave_federation";
    } else if (strcmp(okmsg, "request_imperium_membership") == 0) {
        type_key = "action_ask_to_join_galactic_empire";
    } else if (strcmp(okmsg, "reveal_presence") == 0) {
        type_key = "action_reveal_presence";
    } else if (strcmp(okmsg, "offer_trade_deal") == 0) {
        type_key = "action_offer_trade_deal";
    } else if (strcmp(okmsg, "cancel_trade_deal") == 0) {
        type_key = "action_cancel_trade_deal";
    } else {
        return err_res(2, "unsupported diplomatic operation");
    }
    return diplo_propose(base, ps, type_key, target, okmsg, DP_NONE);
}

// ---------------------------------------------------------------------------
// Diplomatic actions

ActionResult action_propose_diplomatic_action(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t target = 0;
    std::string proposal, native_key;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, proposal) || !param_u32(ps, 2, target) ||
        !param_str(ps, 3, native_key))
        return err_res(1, "expected (country_id, proposal, target_country_id, action_type)");
    std::string key = lower_ascii(proposal);
    std::string type_key;
    if (key == "research_agreement") type_key = "action_form_research_agreement";
    else if (key == "commercial_pact") type_key = "action_form_commercial_pact";
    else if (key == "migration_treaty") type_key = "action_form_migration_pact";
    else if (key == "non_aggression_pact") type_key = "action_form_non_aggression_pact";
    else if (key == "defensive_pact") type_key = "action_form_defensive_pact";
    else if (key == "guarantee_independence") type_key = "action_guarantee_independence";
    else if (key == "close_borders") type_key = "action_close_borders";
    else if (key == "open_borders") type_key = "action_open_borders";
    else if (key == "embassy") type_key = "action_embassy";
    else if (key.rfind("action_", 0) == 0) type_key = key;
    else if (!native_key.empty()) type_key = native_key;
    if (type_key.empty()) return err_res(2, "unknown proposal '" + proposal + "'");
    DiploPatchKind patch = DP_NONE;
    uint32_t pa = 0, pb = 0;
    if (type_key == "action_declare_war") {
        uintptr_t wg = db_by_key(base, DB_WAR_GOAL_TYPE, "wg_conquest");
        if (!wg) wg = db_by_key(base, DB_WAR_GOAL_TYPE, "wg_humiliation");
        if (!wg) {
            // fall back to first entry in war goal DB
            uintptr_t db = u64(base + DB_WAR_GOAL_TYPE);
            if (valid_ptr(db)) {
                uintptr_t arr = u64(db + 0x50);
                uint32_t n = u32(db + 0x5C);
                if (valid_ptr(arr) && n > 0 && n <= 1000) wg = (uintptr_t)u64(arr);
            }
        }
        if (!wg) return err_res(2, "no war goal type available; use declare_war with war_goal_type_key");
        patch = DP_DECLARE_WAR;
        pb = (uint32_t)(uint64_t)wg;
    }
    return diplo_propose(base, ps, type_key, target, "Diplomatic action proposed", patch, pa, pb);
}

ActionResult action_declare_war(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t target = 0;
    std::string wg_key;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, target) || !param_str(ps, 2, wg_key))
        return err_res(1, "expected (country_id, target_country_id, war_goal_type_key)");
    uintptr_t wg = db_by_key(base, DB_WAR_GOAL_TYPE, wg_key);
    if (!wg) return err_res(2, "unknown war goal type '" + wg_key + "'");
    return diplo_propose(base, ps, "action_declare_war", target, "War declared", DP_DECLARE_WAR,
                         0, (uint32_t)(uint64_t)wg);
}

ActionResult action_offer_peace(uintptr_t base, const std::vector<Param>& ps, const char* okmsg,
                               uint32_t option_code) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t target = 0, war_id = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, target) || !param_u32(ps, 2, war_id))
        return err_res(1, "expected (country_id, target_country_id, war_id)");
    uint32_t war_ref = ref_value(base, "war", war_id);
    if (war_ref == 0xFFFFFFU) return err_res(2, "war not found");
    return diplo_propose(base, ps, "action_offer_peace", target, okmsg, DP_OFFER_PEACE, war_ref, option_code);
}

ActionResult action_offer_status_quo_peace(uintptr_t base, const std::vector<Param>& ps) {
    return action_offer_peace(base, ps, "Status quo peace offered", 0);
}
ActionResult action_offer_surrender(uintptr_t base, const std::vector<Param>& ps) {
    return action_offer_peace(base, ps, "Surrender offered", 2);
}
ActionResult action_offer_force_demands(uintptr_t base, const std::vector<Param>& ps) {
    return action_offer_peace(base, ps, "Demand surrender offered", 1);
}

ActionResult action_respond_diplo(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    int64_t action_id = 0;
    uint32_t accept = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_i64(ps, 1, action_id) || !param_u32(ps, 2, accept))
        return err_res(1, "expected (country_id, action_id, accept)");
    Cmd cmd("diplo_action_respond_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("id", action_id) && cmd.set_num("accept", accept ? 1 : 0);
    return finish_cmd(cmd, setok, "Diplomatic action responded", "The game refused the response");
}

ActionResult action_vote_diplo(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    int64_t action_id = 0;
    uint32_t support = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_i64(ps, 1, action_id) || !param_u32(ps, 2, support))
        return err_res(1, "expected (country_id, action_id, support)");
    Cmd cmd("diplo_action_vote_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("id", action_id) &&
                 cmd.set_num("voter", (int64_t)(raw & 0xFFFFFFU)) &&
                 cmd.set_num("vote", support ? 1 : 0);
    return finish_cmd(cmd, setok, "Vote cast on diplomatic action", "The game refused the vote");
}

ActionResult action_noop_version_gap(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    if (ps.empty() || !get_country(base, ps, &cp, &raw, &e))
        return err_res(1, "country_id required");
    return err_res(8, "Not available in Stellaris 4.5.2: this 4.6 ideology diplomacy action has no 4.5.2 action type/command object");
}

// ---------------------------------------------------------------------------
// Council / resolutions / community

ActionResult action_propose_resolution(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string key;
    uint32_t target = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_str(ps, 1, key) || !param_u32(ps, 2, target))
        return err_res(1, "expected (country_id, definition_key, target_country_id)");
    uintptr_t type = db_by_key(base, DB_RESOLUTION_TYPE, key);
    if (!type) return err_res(2, "unknown resolution type '" + key + "'");
    Cmd cmd("propose_resolution_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("type", (int64_t)(uint64_t)type) && set_country(cmd, raw);
    if (target) {
        uint32_t tgt = ref_value(base, "country", target);
        setok = setok && cmd.set_num("target", (int64_t)tgt);
    }
    return finish_cmd(cmd, setok, "Resolution proposed", "The game refused the resolution");
}

ActionResult action_cast_vote(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t rid = 0, force = 0;
    std::string stance;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, rid) || !param_str(ps, 2, stance))
        return err_res(1, "expected (country_id, resolution_id, stance)");
    if (ps.size() > 3) param_u32(ps, 3, force);
    std::string s = lower_ascii(stance);
    int vote = 1;
    if (s == "support" || s == "yes" || s == "for") vote = 1;
    else if (s == "oppose" || s == "no" || s == "against") vote = 2;
    else if (s == "abstain" || s == "none") vote = 0;
    else if (!parse_int_or(s, 1, &vote)) return err_res(1, "stance must be support/oppose/abstain or 0..2");
    Cmd cmd("cast_vote_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "resolution", base, "resolution", rid) &&
                 set_country(cmd, raw) && cmd.set_num("vote", vote) &&
                 cmd.set_num("force_valid_vote_command", force ? 1 : 0);
    return finish_cmd(cmd, setok, "Galactic vote cast", "The game refused the vote");
}

ActionResult action_proposal_simple(uintptr_t base, const std::vector<Param>& ps,
                                    const char* cmd_name, const char* okmsg) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t rid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, rid))
        return err_res(1, "expected (country_id, resolution_id)");
    Cmd cmd(cmd_name);
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "resolution", base, "resolution", rid) && set_country(cmd, raw);
    return finish_cmd(cmd, setok, okmsg, "The game refused the resolution action");
}

ActionResult action_end_senate_session(uintptr_t base, const std::vector<Param>& ps) {
    return action_proposal_simple(base, ps, "end_senate_session_command", "Senate session ended");
}
ActionResult action_borrow_diplo_weight(uintptr_t base, const std::vector<Param>& ps) {
    return action_proposal_simple(base, ps, "borrow_diplo_weight_for_resolution_command", "Diplomatic weight borrowed");
}
ActionResult action_veto_resolution(uintptr_t base, const std::vector<Param>& ps) {
    return action_proposal_simple(base, ps, "veto_resolution_command", "Resolution vetoed");
}
ActionResult action_withdraw_resolution(uintptr_t base, const std::vector<Param>& ps) {
    return action_proposal_simple(base, ps, "withdraw_proposed_resolution_command", "Resolution withdrawn");
}

ActionResult action_proposal_stance(uintptr_t base, const std::vector<Param>& ps, bool support) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t rid = 0, force = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, rid))
        return err_res(1, "expected (country_id, resolution_id)");
    if (ps.size() > 2) param_u32(ps, 2, force);
    Cmd cmd(support ? "support_proposed_resolution_command" : "oppose_proposed_resolution_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "resolution", base, "resolution", rid) && set_country(cmd, raw) &&
                 cmd.set_num("force_valid_vote_command", force ? 1 : 0);
    return finish_cmd(cmd, setok, support ? "Resolution supported" : "Resolution opposed",
                      "The game refused the stance");
}

ActionResult action_set_proposal_stance(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t rid = 0;
    std::string stance;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, rid) || !param_str(ps, 2, stance))
        return err_res(1, "expected (country_id, resolution_id, stance)");
    std::string s = lower_ascii(stance);
    if (s == "support" || s == "yes" || s == "for")
        return action_proposal_stance(base, ps, true);
    if (s == "oppose" || s == "no" || s == "against")
        return action_proposal_stance(base, ps, false);
    return err_res(8, "4.5.2 supports only support/oppose proposal stances (no un-support/abstain command)");
}

ActionResult action_join_community(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t flag = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e)) return err_res(1, "expected country_id");
    param_u32_opt(ps, 1, 0, flag);
    Cmd cmd("join_community_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("has_galactic_emperor", flag ? 1 : 0);
    return finish_cmd(cmd, setok, "Joined galactic community", "The game refused joining");
}

ActionResult action_leave_community(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    if (ps.empty() || !get_country(base, ps, &cp, &raw, &e)) return err_res(1, "expected country_id");
    Cmd cmd("leave_community_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw);
    return finish_cmd(cmd, setok, "Left galactic community", "The game refused leaving");
}

// ---------------------------------------------------------------------------
// Espionage

ActionResult action_establish_spy_network(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t leader_id = 0, net_id = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, leader_id) || !param_u32(ps, 2, net_id))
        return err_res(1, "expected (country_id, leader_id, spy_network_id)");
    uint32_t net_raw = ref_value(base, "spy_network", net_id);
    if (net_raw == 0xFFFFFFU) return err_res(2, "spy network not found");
    Cmd cmd("assign_leader_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    uint8_t loc[16];
    memset(loc, 0, sizeof(loc));
    loc[0] = 8;  // spy_network leader location type
    uint32_t kind = 4;
    memcpy(loc + 4, &kind, 4);
    memcpy(loc + 8, &net_raw, 4);
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "leader", base, "leader", leader_id) &&
                 cmd.raw_write(32, loc, sizeof(loc));
    return finish_cmd(cmd, setok, "Leader assigned to spy network", "The game refused spy network assignment");
}

ActionResult action_gather_spy_info(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t net_id = 0, auto_accept = 0;
    std::string op_key;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, net_id))
        return err_res(1, "expected (country_id, spy_network_id, operation_type_key)");
    param_str_opt(ps, 2, "operation_gather_information", op_key);
    if (op_key.empty()) op_key = "operation_gather_information";
    param_u32_opt(ps, 3, 0, auto_accept);
    uintptr_t typ = db_by_key(base, DB_ESPIONAGE_OPERATION_TYPE, op_key);
    if (!typ) return err_res(2, "unknown espionage operation type '" + op_key + "'");
    Cmd cmd("create_espionage_operation_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = cmd.set_num("espionage_operation", (int64_t)(uint64_t)typ) &&
                 set_country(cmd, raw) &&
                 set_ref_field(cmd, "spy_network", base, "spy_network", net_id) &&
                 cmd.set_num("auto_accept", auto_accept ? 1 : 0);
    return finish_cmd(cmd, setok, "Espionage operation created", "The game refused espionage operation");
}

ActionResult action_destroy_spy_operation(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t net_id = 0, op_id = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, net_id) || !param_u32(ps, 2, op_id))
        return err_res(1, "expected (country_id, spy_network_id, espionage_operation_id)");
    Cmd cmd("destroy_espionage_operation_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) &&
                 set_ref_field(cmd, "spy_network", base, "spy_network", net_id) &&
                 set_ref_field(cmd, "espionage_operation", base, "espionage_operation", op_id);
    return finish_cmd(cmd, setok, "Espionage operation cancelled", "The game refused cancelling operation");
}

ActionResult action_set_spy_auto_accept(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t net_id = 0, op_id = 0, enabled = 0;
    if (ps.size() < 4 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, net_id) || !param_u32(ps, 2, op_id) || !param_u32(ps, 3, enabled))
        return err_res(1, "expected (country_id, spy_network_id, espionage_operation_id, enabled)");
    Cmd cmd("set_espionage_operation_auto_accept_event_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) &&
                 set_ref_field(cmd, "espionage_operation", base, "espionage_operation", op_id) &&
                 cmd.set_num("auto_accept", enabled ? 1 : 0);
    return finish_cmd(cmd, setok, "Espionage auto-accept updated", "The game refused auto-accept setting");
}

ActionResult action_set_defender_war_goal(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t war_id = 0;
    std::string key;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, war_id) || !param_str(ps, 2, key))
        return err_res(1, "expected (country_id, war_id, war_goal_type_key)");
    uintptr_t typ = db_by_key(base, DB_WAR_GOAL_TYPE, key);
    if (!typ) return err_res(2, "unknown war goal type '" + key + "'");
    Cmd cmd("diplo_action_set_defender_war_goal_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && set_ref_field(cmd, "war", base, "war", war_id) &&
                 cmd.set_num("defender_war_goal", (int64_t)(uint64_t)typ);
    return finish_cmd(cmd, setok, "Defender war goal set", "The game refused defender war goal");
}

}  // namespace

void register_diplomacy_actions(ActionRegistry& reg) {
    auto add = [&](uint32_t id, const char* name, const char* desc,
                   std::vector<ParamSpec> params, ActionHandler h) {
        ActionDef d;
        d.id = id;
        d.name = name;
        d.description = desc;
        d.params = std::move(params);
        d.handler = std::move(h);
        d.country_param = 0;
        reg.add(std::move(d));
    };

    add(101, "establish_spy_network", "Assign a leader to establish a spy network",
        {{"country_id", 0}, {"leader_id", 0}, {"spy_network_id", 0}}, action_establish_spy_network);
    add(102, "gather_spy_network_information", "Create an espionage operation on a spy network",
        {{"country_id", 0}, {"spy_network_id", 0}, {"operation_type_key", 2}, {"auto_accept", 0}},
        action_gather_spy_info);
    add(103, "cancel_spy_network_operation", "Cancel an espionage operation",
        {{"country_id", 0}, {"spy_network_id", 0}, {"espionage_operation_id", 0}},
        action_destroy_spy_operation);
    add(104, "set_espionage_operation_auto_accept", "Set espionage auto-accept events",
        {{"country_id", 0}, {"spy_network_id", 0}, {"espionage_operation_id", 0}, {"enabled", 0}},
        action_set_spy_auto_accept);
    add(105, "declare_war", "Propose a declaration of war against a country",
        {{"country_id", 0}, {"target_country_id", 0}, {"war_goal_type_key", 2}}, action_declare_war);
    add(106, "offer_status_quo_peace", "Offer status quo peace in a war",
        {{"country_id", 0}, {"target_country_id", 0}, {"war_id", 0}}, action_offer_status_quo_peace);
    add(107, "offer_surrender", "Offer surrender in a war",
        {{"country_id", 0}, {"target_country_id", 0}, {"war_id", 0}}, action_offer_surrender);
    add(108, "offer_force_demands", "Offer forced demands (demand surrender) in a war",
        {{"country_id", 0}, {"target_country_id", 0}, {"war_id", 0}}, action_offer_force_demands);
    add(113, "create_federation", "Create a federation (4.5.2: invite_to_federation action type)",
        {{"country_id", 0}, {"recipient_country_id", 0}, {"federation_type", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "create_federation");
        });
    add(114, "join_federation", "Ask to join a federation",
        {{"country_id", 0}, {"recipient_country_id", 0}, {"federation_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "join_federation");
        });
    add(115, "propose_galactic_resolution", "Propose a galactic resolution",
        {{"country_id", 0}, {"definition_key", 2}, {"target_country_id", 0}}, action_propose_resolution);
    add(116, "invite_to_federation", "Invite a country to the actor's federation",
        {{"country_id", 0}, {"recipient_country_id", 0}}, [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "invite_to_federation");
        });
    add(117, "leave_federation", "Leave a federation (target_country_id is the federation leader)",
        {{"country_id", 0}, {"target_country_id", 0}, {"federation_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "leave_federation");
        });
    add(118, "kick_from_federation", "Kick a member from the actor's federation",
        {{"country_id", 0}, {"target_country_id", 0}, {"federation_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "kick_from_federation");
        });
    add(119, "propose_federation_law", "Propose a federation law",
        {{"country_id", 0}, {"target_country_id", 0}, {"law", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "propose_federation_law");
        });
    add(128, "respond_to_diplomatic_action", "Accept or reject a pending diplomatic action",
        {{"country_id", 0}, {"action_id", 1}, {"accept", 0}}, action_respond_diplo);
    add(129, "vote_on_diplomatic_action", "Vote on a pending diplomatic action",
        {{"country_id", 0}, {"action_id", 1}, {"support", 0}}, action_vote_diplo);
    add(130, "cast_galactic_vote", "Cast a vote on a resolution",
        {{"country_id", 0}, {"resolution_id", 0}, {"stance", 2}, {"force_valid_vote", 0}}, action_cast_vote);
    add(131, "end_senate_session", "End the senate session",
        {{"country_id", 0}, {"resolution_id", 0}}, action_end_senate_session);
    add(132, "borrow_galactic_diplomatic_weight", "Borrow diplomatic weight for a resolution",
        {{"country_id", 0}, {"resolution_id", 0}}, action_borrow_diplo_weight);
    add(133, "veto_galactic_proposal", "Veto a resolution",
        {{"country_id", 0}, {"resolution_id", 0}}, action_veto_resolution);
    add(134, "set_galactic_proposal_stance", "Support or oppose a proposed resolution",
        {{"country_id", 0}, {"resolution_id", 0}, {"stance", 2}}, action_set_proposal_stance);
    add(135, "withdraw_galactic_proposal", "Withdraw a proposed resolution",
        {{"country_id", 0}, {"resolution_id", 0}}, action_withdraw_resolution);
    add(136, "propose_diplomatic_action", "Propose a diplomatic action by proposal name",
        {{"country_id", 0}, {"proposal", 2}, {"target_country_id", 0}, {"action_type", 2}},
        action_propose_diplomatic_action);
    add(137, "join_galactic_community", "Join the galactic community",
        {{"country_id", 0}, {"has_galactic_emperor", 0}}, action_join_community);
    add(138, "leave_galactic_community", "Leave the galactic community",
        {{"country_id", 0}}, action_leave_community);
    add(139, "negotiate_subject_agreement", "Negotiate an existing subject agreement",
        {{"country_id", 0}, {"target_country_id", 0}, {"subject_diplomacy", 2}, {"agreement_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "negotiate_subject_agreement");
        });
    add(140, "propose_subject_agreement", "Propose a subject agreement",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "propose_subject_agreement");
        });
    add(141, "change_subject_relationship", "Change a subject relationship",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_subject_relationship");
        });
    add(142, "change_federation_association", "Change federation association status",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_federation_association");
        });
    add(143, "ask_to_leave_federation", "Ask to leave a federation",
        {{"country_id", 0}, {"target_country_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "ask_to_leave_federation");
        });
    add(144, "change_waystation_pact", "Form or break a waystation pact",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_waystation_pact");
        });
    add(145, "change_imperial_council", "Add or remove an imperial council member",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_imperial_council");
        });
    add(146, "request_imperium_membership", "Request membership in the galactic imperium",
        {{"country_id", 0}, {"target_country_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "request_imperium_membership");
        });
    add(147, "reveal_presence", "Reveal presence to a target country",
        {{"country_id", 0}, {"target_country_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "reveal_presence");
        });
    add(148, "change_pre_ftl_trade", "Start or stop pre-FTL trade",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_pre_ftl_trade");
        });
    add(149, "change_pre_ftl_enlightenment", "Change pre-FTL enlightenment policy",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_pre_ftl_enlightenment");
        });
    add(150, "change_ideological_rivalry", "Change ideological rivalry (4.6-only feature)",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}}, action_noop_version_gap);
    add(151, "invite_adopt_ideology", "Invite adoption of ideology (4.6-only feature)",
        {{"country_id", 0}, {"target_country_id", 0}, {"ideology_key", 2}}, action_noop_version_gap);
    add(152, "support_subject_independence", "Support or stop supporting subject independence",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "support_subject_independence");
        });
    add(153, "change_secret_fealty", "Pledge, propose or break secret fealty",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_secret_fealty");
        });
    add(154, "change_subject_integration", "Integrate or cancel integration of a subject",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_subject_integration");
        });
    add(155, "offer_trade_deal", "Offer a trade deal",
        {{"country_id", 0}, {"target_country_id", 0}, {"resource", 2}, {"amount", 1}, {"years", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "offer_trade_deal");
        });
    add(156, "cancel_trade_deal", "Cancel a trade deal",
        {{"country_id", 0}, {"target_country_id", 0}, {"deal_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "cancel_trade_deal");
        });
    add(157, "change_diplomatic_relationship", "Insult or declare/end rivalry",
        {{"country_id", 0}, {"target_country_id", 0}, {"operation", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "change_diplomatic_relationship");
        });
    add(158, "end_diplomatic_agreement", "Break or recall a diplomatic agreement",
        {{"country_id", 0}, {"target_country_id", 0}, {"agreement", 2}},
        [](uintptr_t base, const std::vector<Param>& ps) {
            return action_diplo_mapped(base, ps, "end_diplomatic_agreement");
        });
    add(217, "set_defender_war_goal", "Choose the defender war goal in a war",
        {{"country_id", 0}, {"war_id", 0}, {"war_goal_type_key", 2}}, action_set_defender_war_goal);
}

}  // namespace le
