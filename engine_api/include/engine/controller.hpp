// Unified country controller: native scheduler hooks, control ownership,
// observation/action-mask, batched policy decisions, command receipts and trace recorder.
#ifndef LE_ENGINE_CONTROLLER_HPP
#define LE_ENGINE_CONTROLLER_HPP

#include <cstdint>
#include <string>

namespace le {

// Installs game-entry hooks and initializes controller state. Called from le_engine_boot().
void controller_boot();

// JSON-over-payload handlers used by core/server.cpp.
std::string controller_handle_config(const std::string& req_json);
std::string controller_handle_status(const std::string& req_json);
std::string controller_handle_poll(const std::string& req_json);
std::string controller_handle_submit(const std::string& req_json);
std::string controller_handle_receipts(const std::string& req_json);
std::string controller_handle_trace(const std::string& req_json);
std::string controller_handle_observe(const std::string& req_json);
std::string controller_handle_observe_fleets(const std::string& req_json);
std::string controller_handle_ship_attributes(const std::string& req_json);
std::string controller_handle_mask(const std::string& req_json);
std::string controller_handle_action_catalog(const std::string& req_json);
std::string controller_handle_candidates(const std::string& req_json);
std::string controller_handle_trajectory(const std::string& req_json);
std::string controller_handle_env_reset(const std::string& req_json);
std::string controller_handle_advance(const std::string& req_json);
std::string controller_handle_checkpoint(const std::string& req_json);
std::string controller_handle_restore(const std::string& req_json);
std::string controller_handle_poll_events(const std::string& req_json);

// In-process save / load.  JSON {"name": "..."} / {"path": "save games/<folder>/<file>.sav"}.
std::string controller_handle_savegame(const std::string& req_json);
std::string controller_handle_loadsave(const std::string& req_json);

// Interactive session controls exposed for the Linux launcher REPL.
std::string controller_handle_console(const std::string& req_json);
std::string controller_handle_set_paused(const std::string& req_json);
std::string controller_handle_main_menu(const std::string& req_json);
std::string controller_handle_new_game(const std::string& req_json);
std::string controller_handle_quit(const std::string& req_json);

}  // namespace le

#endif
