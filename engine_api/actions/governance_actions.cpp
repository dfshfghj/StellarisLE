// Council, election and faction actions (4.5.2).
#include "actions/domain_helpers.hpp"

namespace le {

namespace {

// ---------------------------------------------------------------------------
// Council / elections / factions

ActionResult action_early_finish_agenda(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    if (ps.empty() || !get_country(base, ps, &cp, &raw, &e)) return err_res(1, "expected country_id");
    Cmd cmd("early_finish_agenda_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw);
    return finish_cmd(cmd, setok, "Agenda finished early", "The game refused finishing agenda early");
}

ActionResult action_unlock_council_position(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    std::string key;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_str(ps, 1, key))
        return err_res(1, "expected (country_id, council_position_type)");
    uintptr_t typ = db_by_key(base, DB_COUNCILOR_TYPE, key);
    if (!typ) return err_res(2, "unknown council position type '" + key + "'");
    Cmd cmd("unlock_council_position_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw) && cmd.set_num("council_position", (int64_t)(uint64_t)typ);
    return finish_cmd(cmd, setok, "Council position unlocked", "The game refused unlocking council position");
}

ActionResult action_add_to_council(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t pos_id = 0, leader_id = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, pos_id) || !param_u32(ps, 2, leader_id))
        return err_res(1, "expected (country_id, council_position_id, leader_id)");
    Cmd cmd("add_to_council_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "council_position", base, "council_position", pos_id) &&
                 set_ref_field(cmd, "leader", base, "leader", leader_id);
    return finish_cmd(cmd, setok, "Leader added to council", "The game refused adding to council");
}

ActionResult action_emergency_election(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    if (ps.empty() || !get_country(base, ps, &cp, &raw, &e)) return err_res(1, "expected country_id");
    Cmd cmd("emergency_election_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_country(cmd, raw);
    return finish_cmd(cmd, setok, "Emergency election called", "The game refused emergency election");
}

ActionResult action_election_choice(uintptr_t base, const std::vector<Param>& ps, bool select_winner) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t lid = 0;
    if (ps.size() < 2 || !get_country(base, ps, &cp, &raw, &e) || !param_u32(ps, 1, lid))
        return err_res(1, "expected (country_id, leader_id)");
    Cmd cmd(select_winner ? "select_election_winner_command" : "support_election_candidate_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = select_winner
        ? (set_country(cmd, raw) && set_ref_field(cmd, "chosen", base, "leader", lid))
        : (set_country(cmd, raw) && set_ref_field(cmd, "leader", base, "leader", lid));
    return finish_cmd(cmd, setok, select_winner ? "Election winner selected" : "Election candidate supported",
                      "The game refused election action");
}

ActionResult action_execute_faction_action(uintptr_t base, const std::vector<Param>& ps) {
    uintptr_t cp; uint32_t raw; ActionResult e;
    uint32_t fid = 0;
    int64_t act = 0;
    if (ps.size() < 3 || !get_country(base, ps, &cp, &raw, &e) ||
        !param_u32(ps, 1, fid) || !param_i64(ps, 2, act))
        return err_res(1, "expected (country_id, faction_id, action_index)");
    Cmd cmd("execute_faction_action_command");
    if (!cmd.ok()) return err_res(5, "command unavailable");
    bool setok = set_ref_field(cmd, "faction", base, "faction", fid) && cmd.set_num("action", act);
    return finish_cmd(cmd, setok, "Faction action executed", "The game refused faction action");
}

}  // namespace

void register_governance_actions(ActionRegistry& reg) {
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

    add(208, "launch_council_agenda_early", "Finish the current council agenda early",
        {{"country_id", 0}}, action_early_finish_agenda);
    add(209, "unlock_council_position", "Unlock a council position type",
        {{"country_id", 0}, {"council_position_type", 2}}, action_unlock_council_position);
    add(210, "add_council_position", "Add a leader to a council position",
        {{"country_id", 0}, {"council_position_id", 0}, {"leader_id", 0}}, action_add_to_council);
    add(213, "emergency_election", "Call an emergency election",
        {{"country_id", 0}}, action_emergency_election);
    add(214, "elect_ruler", "Select the election winner",
        {{"country_id", 0}, {"leader_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) { return action_election_choice(base, ps, true); });
    add(215, "support_election_candidate", "Support an election candidate",
        {{"country_id", 0}, {"leader_id", 0}},
        [](uintptr_t base, const std::vector<Param>& ps) { return action_election_choice(base, ps, false); });
    add(216, "faction_action", "Execute a faction action",
        {{"country_id", 0}, {"faction_id", 0}, {"action_index", 1}}, action_execute_faction_action);
}

}  // namespace le
