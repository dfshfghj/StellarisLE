// Generated from linux_mcp/engine_cmds.json by tools/gen_engine_cmds_hpp.py
#pragma once
#include <stdint.h>
#include <string.h>
namespace lecmd {
struct Field { const char* name; uint32_t off; uint8_t size; uint8_t is_str; };
struct Spec { const char* name; uint32_t factory; uint32_t isvalid; const Field* fields; uint8_t nfields; };
static const Field F_abort_dismantle_megastructure_command[] = {
  {"actor", 32u, 4u, 0u},
  {"megastructure", 28u, 4u, 0u},
};
static const Field F_activate_accord_command[] = {
  {"active_accord", 32u, 4u, 0u},
  {"relation", 28u, 4u, 0u},
};
static const Field F_activate_ascension_perk_command[] = {
  {"country", 28u, 4u, 0u},
  {"object", 32u, 8u, 0u},
};
static const Field F_activate_astral_action_command[] = {
  {"astral_action", 32u, 8u, 0u},
  {"country", 40u, 4u, 0u},
};
static const Field F_activate_cosmic_storm_command[] = {
  {"cosmic_storm", 28u, 4u, 0u},
};
static const Field F_activate_fleet_cloaking_command[] = {
  {"fleet", 28u, 4u, 0u},
};
static const Field F_activate_relic_command[] = {
  {"country", 80u, 4u, 0u},
  {"human", 84u, 4u, 0u},
  {"relic", 32u, 0u, 1u},
};
static const Field F_activate_tradition_command[] = {
  {"country", 28u, 4u, 0u},
  {"object", 32u, 8u, 0u},
};
static const Field F_active_reconnaissance_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"planet", 32u, 4u, 0u},
  {"queue_mode", 36u, 1u, 0u},
};
static const Field F_add_buildable_to_queue_command[] = {
  {"country", 40u, 4u, 0u},
  {"queue", 44u, 4u, 0u},
};
static const Field F_add_country_controller[] = {
  {"country", 28u, 4u, 0u},
  {"machineid", 32u, 4u, 0u},
};
static const Field F_add_design_to_fleet_template_command[] = {
  {"country", 1368u, 4u, 0u},
  {"fleet_template", 28u, 4u, 0u},
  {"is_human_request", 1372u, 1u, 0u},
  {"ship_design", 32u, 4u, 0u},
};
static const Field F_add_edict_command[] = {
  {"country", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
};
static const Field F_add_experience_command[] = {
  {"leader", 28u, 4u, 0u},
  {"level", 32u, 8u, 0u},
};
static const Field F_add_fleet_to_armada_command[] = {
  {"armada_flag_fleet", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
};
static const Field F_add_monthly_trade_command[] = {
  {"monthly_trade_data", 32u, 4u, 0u},
};
static const Field F_add_policy_command[] = {
  {"country", 48u, 4u, 0u},
  {"option", 40u, 8u, 0u},
  {"policy", 32u, 8u, 0u},
};
static const Field F_add_ship_to_coordinates[] = {
  {"coordinate", 40u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"design", 32u, 4u, 0u},
};
static const Field F_add_system_claim_command[] = {
  {"claims", 36u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"date", 40u, 4u, 0u},
  {"system", 32u, 4u, 0u},
};
static const Field F_add_to_council_command[] = {
  {"council_position", 28u, 4u, 0u},
  {"leader", 32u, 4u, 0u},
};
static const Field F_add_to_sector_command[] = {
  {"country", 32u, 4u, 0u},
  {"sector", 28u, 4u, 0u},
  {"system", 36u, 4u, 0u},
};
static const Field F_add_trait_from_pool_command[] = {
  {"country", 32u, 4u, 0u},
  {"leader", 28u, 4u, 0u},
  {"trait", 40u, 0u, 1u},
};
static const Field F_ai_add_strategy_command[] = {
  {"country", 44u, 4u, 0u},
  {"id", 32u, 4u, 0u},
  {"target", 36u, 4u, 0u},
  {"type", 28u, 4u, 0u},
  {"value", 40u, 4u, 0u},
};
static const Field F_ai_remove_diplo_action_command[] = {
  {"country", 28u, 4u, 0u},
  {"target", 32u, 4u, 0u},
};
static const Field F_ai_set_nemesis_command[] = {
  {"country", 28u, 4u, 0u},
  {"nemesis", 32u, 4u, 0u},
};
static const Field F_artifact_action_command[] = {
  {"artifact_action", 32u, 8u, 0u},
  {"country", 40u, 4u, 0u},
};
static const Field F_assign_leader_command[] = {
  {"leader", 28u, 4u, 0u},
  {"location", 32u, 4u, 0u},
  {"reset_cooldown", 48u, 1u, 0u},
};
static const Field F_assign_leader_in_view_command[] = {
  {"leader", 28u, 4u, 0u},
  {"view_to_assign_to", 32u, 1u, 0u},
};
static const Field F_assist_detection_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
  {"target_fleet", 32u, 4u, 0u},
};
static const Field F_auto_research_technology_command[] = {
  {"country", 28u, 4u, 0u},
  {"set_enabled", 33u, 1u, 0u},
  {"tech_area", 32u, 1u, 0u},
};
static const Field F_auto_ship_design_command[] = {
  {"setting", 32u, 1u, 0u},
  {"ship_owner_type", 36u, 1u, 0u},
};
static const Field F_begin_uplifting_command[] = {
  {"country", 28u, 4u, 0u},
  {"species", 32u, 4u, 0u},
};
static const Field F_borrow_diplo_weight_for_resolution_command[] = {
  {"country", 56u, 4u, 0u},
  {"resolution", 28u, 4u, 0u},
};
static const Field F_build_megastructure_command[] = {
  {"coordinate", 48u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"planet", 40u, 4u, 0u},
  {"queue", 44u, 4u, 0u},
  {"type", 32u, 8u, 0u},
};
static const Field F_build_orbital_station_order[] = {
  {"class_", 52u, 1u, 0u},
  {"deposit_holder", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"galactic_object", 48u, 4u, 0u},
  {"queue", 53u, 1u, 0u},
  {"queue_to_front", 54u, 1u, 0u},
};
static const Field F_buy_slave_from_market_command[] = {
  {"country", 36u, 4u, 0u},
  {"destination", 32u, 4u, 0u},
  {"pop", 28u, 4u, 0u},
};
static const Field F_cancel_contract_command[] = {
  {"contract", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"refund", 36u, 1u, 0u},
  {"show_message", 37u, 1u, 0u},
};
static const Field F_cancel_expansion_command[] = {
  {"country", 28u, 4u, 0u},
  {"target_planet", 32u, 4u, 0u},
};
static const Field F_cancel_fleets_contract_command[] = {
  {"country", 56u, 4u, 0u},
  {"fleet", 40u, 4u, 0u},
};
static const Field F_cancel_research_special_project_command[] = {
  {"country", 28u, 4u, 0u},
  {"project", 32u, 4u, 0u},
};
static const Field F_cancel_research_technology_command[] = {
  {"country", 28u, 4u, 0u},
  {"technology", 32u, 8u, 0u},
};
static const Field F_cancel_terraformation[] = {
  {"planet", 28u, 4u, 0u},
  {"who", 32u, 4u, 0u},
};
static const Field F_capture_space_critter_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"galactic_object", 36u, 4u, 0u},
  {"sender", 32u, 4u, 0u},
  {"target_fleet", 40u, 4u, 0u},
};
static const Field F_cast_vote_command[] = {
  {"country", 32u, 4u, 0u},
  {"force_valid_vote_command", 40u, 1u, 0u},
  {"resolution", 28u, 4u, 0u},
  {"vote", 36u, 4u, 0u},
};
static const Field F_change_army_name_command[] = {
  {"army", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"name", 40u, 4u, 0u},
};
static const Field F_change_council_position_titles_command[] = {
  {"council_position", 28u, 4u, 0u},
  {"female", 80u, 0u, 1u},
  {"male", 32u, 0u, 1u},
};
static const Field F_change_faction_name_command[] = {
  {"faction", 28u, 4u, 0u},
  {"name", 32u, 4u, 0u},
};
static const Field F_change_fleet_name_command[] = {
  {"country", 28u, 4u, 0u},
  {"fleet", 32u, 4u, 0u},
  {"name", 40u, 4u, 0u},
};
static const Field F_change_government[] = {
  {"country", 28u, 4u, 0u},
  {"government", 32u, 8u, 0u},
};
static const Field F_change_job_automated_workforce_limit_command[] = {
  {"amount", 40u, 8u, 0u},
  {"country", 28u, 4u, 0u},
  {"job", 32u, 4u, 0u},
};
static const Field F_change_job_priority_command[] = {
  {"amount", 40u, 8u, 0u},
  {"country", 28u, 4u, 0u},
  {"job", 32u, 4u, 0u},
};
static const Field F_change_leader_assignment_command[] = {
  {"leader", 28u, 4u, 0u},
  {"occupation", 32u, 1u, 0u},
};
static const Field F_change_leader_name_command[] = {
  {"country", 28u, 4u, 0u},
  {"leader", 32u, 4u, 0u},
  {"name", 40u, 4u, 0u},
};
static const Field F_change_planet_name_command[] = {
  {"country", 28u, 4u, 0u},
  {"name", 40u, 4u, 0u},
  {"planet", 32u, 8u, 0u},
};
static const Field F_change_ruler_titles_command[] = {
  {"country", 28u, 4u, 0u},
  {"female", 120u, 4u, 0u},
  {"heir", 208u, 1u, 0u},
  {"male", 32u, 4u, 0u},
};
static const Field F_change_ship_name_command[] = {
  {"country", 28u, 4u, 0u},
  {"name", 40u, 4u, 0u},
  {"ship", 32u, 4u, 0u},
};
static const Field F_chat_message[] = {
  {"channel", 84u, 4u, 0u},
  {"color", 88u, 4u, 0u},
  {"datetime", 96u, 1u, 0u},
  {"receiver", 92u, 4u, 0u},
  {"user", 80u, 4u, 0u},
};
static const Field F_chat_new_channel[] = {
  {"name", 32u, 0u, 1u},
  {"userslist", 88u, 4u, 0u},
};
static const Field F_chat_sync[] = {
  {"channel", 40u, 4u, 0u},
  {"id", 128u, 4u, 0u},
  {"userslist", 88u, 4u, 0u},
};
static const Field F_chat_user_joined[] = {
  {"id", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
};
static const Field F_chat_user_joined_channel[] = {
  {"channel", 32u, 4u, 0u},
  {"id", 28u, 4u, 0u},
};
static const Field F_chat_user_left[] = {
  {"id", 28u, 4u, 0u},
};
static const Field F_chat_user_left_channel[] = {
  {"banuser", 36u, 4u, 0u},
  {"channel", 32u, 4u, 0u},
  {"id", 28u, 4u, 0u},
};
static const Field F_chatmessage[] = {
  {"chatbuffer", 28u, 4u, 0u},
};
static const Field F_check_sync_command[] = {
  {"human", 40u, 4u, 0u},
};
static const Field F_check_sync_response_command[] = {
  {"machineid", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
  {"success", 84u, 1u, 0u},
};
static const Field F_chunkreceived[] = {
  {"announcedone", 48u, 1u, 0u},
  {"id", 28u, 4u, 0u},
  {"up", 40u, 8u, 0u},
  {"user", 32u, 4u, 0u},
};
static const Field F_clear_fleet_flag_command[] = {
  {"flag", 32u, 0u, 1u},
  {"fleet", 28u, 4u, 0u},
};
static const Field F_client_oos_detected[] = {
  {"client", 28u, 4u, 0u},
  {"hash", 80u, 0u, 1u},
  {"values", 40u, 4u, 0u},
};
static const Field F_client_ping[] = {
  {"machineid", 32u, 4u, 0u},
  {"turn", 28u, 4u, 0u},
};
static const Field F_close_branch_office_command[] = {
  {"colony", 28u, 4u, 0u},
  {"country", 32u, 4u, 0u},
};
static const Field F_collect_data_fleet_order_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"galactic_object", 32u, 4u, 0u},
  {"id", 36u, 4u, 0u},
  {"queue", 40u, 1u, 0u},
};
static const Field F_colonize_planet_order[] = {
  {"fleet", 28u, 4u, 0u},
  {"name", 40u, 4u, 0u},
  {"planet", 32u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
  {"queue_to_front", 37u, 1u, 0u},
};
static const Field F_confirm_calling_completion_command[] = {
  {"relation", 28u, 4u, 0u},
};
static const Field F_copy_fleet_template_command[] = {
  {"country", 28u, 4u, 0u},
  {"template_", 32u, 4u, 0u},
};
static const Field F_create_espionage_operation_command[] = {
  {"auto_accept", 116u, 1u, 0u},
  {"country", 64u, 4u, 0u},
  {"espionage_assets", 48u, 4u, 0u},
  {"espionage_operation", 32u, 8u, 0u},
  {"spy_network", 68u, 4u, 0u},
  {"target", 72u, 4u, 0u},
};
static const Field F_create_fleet_command[] = {
  {"ship", 28u, 4u, 0u},
};
static const Field F_create_lobby_coop_group_command[] = {
  {"group_owner_id", 32u, 4u, 0u},
};
static const Field F_create_new_fleet_template_command[] = {
  {"country", 28u, 4u, 0u},
  {"is_human_request", 32u, 1u, 0u},
};
static const Field F_create_or_update_ship_design[] = {
  {"alliance", 556u, 4u, 0u},
  {"design", 32u, 4u, 0u},
  {"ignore_auto_gen", 564u, 1u, 0u},
  {"ship_owner_type", 560u, 4u, 0u},
  {"update_upgrade_for_all_variants", 565u, 1u, 0u},
};
static const Field F_create_sector_command[] = {
  {"capital", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_create_species_mod_and_start_special_project[] = {
  {"country", 28u, 4u, 0u},
  {"species", 1376u, 4u, 0u},
  {"template_", 32u, 4u, 0u},
};
static const Field F_create_species_mod_special_project[] = {
  {"country", 28u, 4u, 0u},
  {"species", 48u, 4u, 0u},
  {"template_", 32u, 4u, 0u},
};
static const Field F_create_species_mod_template_command[] = {
  {"apply_template", 1376u, 1u, 0u},
  {"country", 28u, 4u, 0u},
  {"species", 32u, 4u, 0u},
  {"template_", 40u, 4u, 0u},
};
static const Field F_create_vassal_command[] = {
  {"country", 28u, 4u, 0u},
  {"name", 40u, 0u, 1u},
  {"random", 88u, 1u, 0u},
  {"sector", 32u, 4u, 0u},
  {"species", 36u, 4u, 0u},
};
static const Field F_cull_vivarium_critter[] = {
  {"country", 28u, 4u, 0u},
  {"vivarium_critter", 32u, 4u, 0u},
};
static const Field F_deactivate_cloaking[] = {
  {"fleet", 28u, 4u, 0u},
  {"forced", 36u, 4u, 0u},
};
static const Field F_defensive_platforms_upgrade_design[] = {
  {"country", 28u, 4u, 0u},
  {"starbase", 32u, 4u, 0u},
};
static const Field F_delete_sector_command[] = {
  {"country", 32u, 4u, 0u},
  {"sector", 28u, 4u, 0u},
};
static const Field F_delete_species_mod_template_command[] = {
  {"country", 28u, 4u, 0u},
  {"species", 32u, 4u, 0u},
};
static const Field F_destroy_building_command[] = {
  {"building", 32u, 4u, 0u},
  {"building_owner", 36u, 4u, 0u},
  {"colony", 28u, 4u, 0u},
};
static const Field F_destroy_cosmic_storm_command[] = {
  {"cosmic_storm", 28u, 4u, 0u},
};
static const Field F_destroy_district_command[] = {
  {"colony", 28u, 4u, 0u},
  {"district", 32u, 8u, 0u},
};
static const Field F_destroy_espionage_operation_command[] = {
  {"country", 28u, 4u, 0u},
  {"espionage_operation", 36u, 4u, 0u},
  {"spy_network", 32u, 4u, 0u},
};
static const Field F_destroy_fleet_template_command[] = {
  {"country", 32u, 4u, 0u},
  {"template_", 28u, 4u, 0u},
};
static const Field F_diplo_action_respond_command[] = {
  {"accept", 40u, 1u, 0u},
  {"id", 32u, 8u, 0u},
};
static const Field F_diplo_action_set_defender_war_goal_command[] = {
  {"country", 28u, 4u, 0u},
  {"defender_war_goal", 40u, 4u, 0u},
  {"war", 32u, 4u, 0u},
};
static const Field F_diplo_action_start_proxy_war_command[] = {
  {"attackers", 48u, 4u, 0u},
  {"instigator", 28u, 4u, 0u},
  {"target", 32u, 4u, 0u},
};
static const Field F_diplo_action_vote_command[] = {
  {"id", 32u, 8u, 0u},
  {"vote", 44u, 1u, 0u},
  {"voter", 40u, 4u, 0u},
};
static const Field F_disable_autogen_and_save[] = {
  {"designs", 48u, 4u, 0u},
  {"owner_type", 32u, 1u, 0u},
};
static const Field F_disband_fleets_command[] = {
  {"country", 56u, 4u, 0u},
  {"fleet", 40u, 4u, 0u},
};
static const Field F_disband_lobby_coop_group_command[] = {
  {"group_owner_id", 28u, 4u, 0u},
};
static const Field F_disband_ships_command[] = {
  {"country", 56u, 4u, 0u},
  {"ships", 40u, 4u, 0u},
};
static const Field F_dismantle_megastructure_command[] = {
  {"actor", 32u, 4u, 0u},
  {"megastructure", 28u, 4u, 0u},
};
static const Field F_dismantle_starbase_command[] = {
  {"actor", 32u, 4u, 0u},
  {"starbase", 28u, 4u, 0u},
};
static const Field F_dismantle_starbase_component_command[] = {
  {"slot", 36u, 4u, 0u},
  {"starbase", 28u, 4u, 0u},
  {"type", 32u, 4u, 0u},
};
static const Field F_downgrade_building_command[] = {
  {"building", 32u, 4u, 0u},
  {"building_owner", 36u, 4u, 0u},
  {"colony", 28u, 4u, 0u},
};
static const Field F_downgrade_designable_starbase_command[] = {
  {"actor", 32u, 4u, 0u},
  {"design", 48u, 4u, 0u},
  {"level", 40u, 8u, 0u},
  {"starbase", 28u, 4u, 0u},
};
static const Field F_downgrade_starbase_command[] = {
  {"actor", 32u, 4u, 0u},
  {"starbase", 28u, 4u, 0u},
};
static const Field F_early_finish_agenda_command[] = {
  {"country", 28u, 4u, 0u},
};
static const Field F_emergency_election_command[] = {
  {"country", 28u, 4u, 0u},
};
static const Field F_enable_coop_for_country[] = {
  {"country", 28u, 4u, 0u},
};
static const Field F_enact_decision_planet_command[] = {
  {"carrier", 40u, 8u, 0u},
  {"country", 48u, 4u, 0u},
  {"decision", 32u, 8u, 0u},
};
static const Field F_end_senate_session_command[] = {
  {"country", 32u, 4u, 0u},
  {"resolution", 28u, 4u, 0u},
};
static const Field F_establish_branch_office_command[] = {
  {"colony", 28u, 4u, 0u},
  {"country", 32u, 4u, 0u},
};
static const Field F_excavate_archaeological_site_fleet_order_command[] = {
  {"archaeological_site", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
};
static const Field F_execute_button_effect[] = {
  {"effect", 400u, 8u, 0u},
  {"scope", 32u, 4u, 0u},
};
static const Field F_execute_event_after_command[] = {
  {"event", 28u, 4u, 0u},
  {"human", 36u, 4u, 0u},
  {"id", 32u, 4u, 0u},
  {"scope", 40u, 4u, 0u},
};
static const Field F_execute_faction_action_command[] = {
  {"action", 32u, 4u, 0u},
  {"faction", 28u, 4u, 0u},
};
static const Field F_execute_storm_area_placer_callback_command[] = {
  {"callback_type", 32u, 4u, 0u},
  {"id", 28u, 4u, 0u},
};
static const Field F_expansion_command[] = {
  {"country", 28u, 4u, 0u},
  {"expansion_entry", 32u, 4u, 0u},
};
static const Field F_explore_astral_rift_fleet_order_command[] = {
  {"astral_rift", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
};
static const Field F_explore_bypass_command[] = {
  {"bypass", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
};
static const Field F_fail_resolution_command[] = {
  {"resolution", 28u, 4u, 0u},
};
static const Field F_file_transfer_started[] = {
  {"target", 28u, 4u, 0u},
};
static const Field F_finish_agenda_command[] = {
  {"country", 28u, 4u, 0u},
};
static const Field F_fire_leader_command[] = {
  {"country", 28u, 4u, 0u},
  {"leader", 32u, 4u, 0u},
};
static const Field F_fleet_cancel_order[] = {
  {"country", 28u, 4u, 0u},
  {"fleet", 32u, 4u, 0u},
  {"order", 36u, 4u, 0u},
};
static const Field F_fleet_cancel_orders[] = {
  {"country", 28u, 4u, 0u},
  {"fleets", 40u, 4u, 0u},
};
static const Field F_fleet_combat_emergency_ftl_command[] = {
  {"fleet", 28u, 4u, 0u},
};
static const Field F_fleet_fly_to_coordinates[] = {
  {"fleet", 28u, 4u, 0u},
  {"queue", 72u, 1u, 0u},
  {"queue_to_front", 73u, 1u, 0u},
  {"target", 32u, 4u, 0u},
};
static const Field F_fleet_land_armies_command[] = {
  {"colony", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
  {"queue_to_front", 37u, 1u, 0u},
};
static const Field F_fleet_orbit_planet[] = {
  {"fleet", 28u, 4u, 0u},
  {"orbitable", 32u, 4u, 0u},
  {"queue", 56u, 1u, 0u},
  {"queue_to_front", 57u, 1u, 0u},
};
static const Field F_fleet_send_to_location[] = {
  {"coordinate", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 72u, 1u, 0u},
  {"queue_to_front", 73u, 1u, 0u},
};
static const Field F_fleet_upgrade_design_command[] = {
  {"construction_queue", 36u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"fleet", 32u, 4u, 0u},
  {"queue", 40u, 1u, 0u},
  {"queue_to_front", 41u, 1u, 0u},
};
static const Field F_follow_command[] = {
  {"attack", 36u, 1u, 0u},
  {"cancelled", 37u, 1u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 38u, 1u, 0u},
  {"queue_to_front", 39u, 1u, 0u},
  {"target_fleet", 32u, 4u, 0u},
};
static const Field F_galaxy_configuration_command[] = {
  {"galaxy", 32u, 4u, 0u},
};
static const Field F_hire_and_assign_leader[] = {
  {"country", 28u, 4u, 0u},
  {"leader", 32u, 4u, 0u},
  {"location", 36u, 4u, 0u},
  {"reset_cooldown", 52u, 1u, 0u},
};
static const Field F_hire_leader[] = {
  {"country", 28u, 4u, 0u},
  {"leader", 32u, 4u, 0u},
};
static const Field F_increase_planetary_ascension_tier[] = {
  {"colony", 28u, 4u, 0u},
};
static const Field F_initiate_cosmic_storm_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"planet", 32u, 4u, 0u},
  {"queue_mode", 36u, 1u, 0u},
};
static const Field F_issue_contract_command[] = {
  {"contract", 40u, 8u, 0u},
  {"country", 28u, 4u, 0u},
  {"system", 32u, 4u, 0u},
};
static const Field F_join_community_command[] = {
  {"country", 28u, 4u, 0u},
  {"has_galactic_emperor", 32u, 1u, 0u},
};
static const Field F_join_lobby_coop_group_command[] = {
  {"group_owner_id", 28u, 4u, 0u},
  {"joining_human_id", 32u, 4u, 0u},
};
static const Field F_leave_archaeological_site_command[] = {
  {"archaeological_site", 28u, 4u, 0u},
};
static const Field F_leave_community_command[] = {
  {"country", 28u, 4u, 0u},
};
static const Field F_leave_lobby_coop_group_command[] = {
  {"leaving_human_id", 28u, 4u, 0u},
};
static const Field F_lock_bypass_command[] = {
  {"bypass", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
};
static const Field F_lock_country_command[] = {
  {"country", 28u, 4u, 0u},
  {"date", 32u, 4u, 0u},
};
static const Field F_market_buy_resource_command[] = {
  {"multiplier", 56u, 4u, 0u},
  {"trade_data", 32u, 4u, 0u},
};
static const Field F_market_sell_resource_command[] = {
  {"multiplier", 56u, 4u, 0u},
  {"trade_data", 32u, 4u, 0u},
};
static const Field F_megastructure_scripted_action[] = {
  {"actor", 28u, 4u, 0u},
  {"megastructure", 32u, 4u, 0u},
  {"scripted_action", 48u, 8u, 0u},
  {"target", 36u, 4u, 0u},
};
static const Field F_merge_fleets_command[] = {
  {"cancel_orders", 57u, 1u, 0u},
  {"country", 28u, 4u, 0u},
  {"fleets", 40u, 4u, 0u},
  {"mia_reinforce", 56u, 1u, 0u},
};
static const Field F_mia_command[] = {
  {"fleets", 40u, 4u, 0u},
};
static const Field F_move_army_to_orbit_command[] = {
  {"army", 40u, 4u, 0u},
  {"retreat", 56u, 1u, 0u},
};
static const Field F_move_capital_command[] = {
  {"colony", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_move_sector_capital_command[] = {
  {"capital", 36u, 4u, 0u},
  {"country", 32u, 4u, 0u},
  {"sector", 28u, 4u, 0u},
};
static const Field F_move_ships_to_fleet_command[] = {
  {"country", 28u, 4u, 0u},
  {"fleet", 56u, 4u, 0u},
  {"name", 64u, 0u, 1u},
  {"select", 60u, 4u, 0u},
  {"ships", 40u, 4u, 0u},
};
static const Field F_move_specimen_from_storage[] = {
  {"country", 28u, 4u, 0u},
  {"exhibit", 32u, 4u, 0u},
};
static const Field F_move_specimen_to_storage[] = {
  {"country", 28u, 4u, 0u},
  {"exhibit", 32u, 4u, 0u},
};
static const Field F_on_action_command[] = {
  {"action", 32u, 0u, 1u},
  {"execution_mode", 448u, 1u, 0u},
  {"scope", 80u, 4u, 0u},
};
static const Field F_oppose_proposed_resolution_command[] = {
  {"country", 32u, 4u, 0u},
  {"force_valid_vote_command", 36u, 1u, 0u},
  {"resolution", 28u, 4u, 0u},
};
static const Field F_overclock_megastructure_command[] = {
  {"country", 28u, 4u, 0u},
  {"megastructure", 32u, 4u, 0u},
  {"overclock", 40u, 8u, 0u},
};
static const Field F_pass_resolution_command[] = {
  {"resolution", 28u, 4u, 0u},
};
static const Field F_pass_resolution_type_command[] = {
  {"country", 28u, 4u, 0u},
  {"type", 32u, 8u, 0u},
};
static const Field F_pausegame[] = {
  {"name", 32u, 0u, 1u},
  {"pauselocked", 81u, 1u, 0u},
  {"value", 80u, 1u, 0u},
};
static const Field F_pickup_contract_command[] = {
  {"contract", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_pin_mission_command[] = {
  {"country", 28u, 4u, 0u},
  {"id", 32u, 4u, 0u},
  {"pinned", 36u, 1u, 0u},
};
static const Field F_ping_map_command[] = {
  {"country", 28u, 4u, 0u},
  {"human", 32u, 4u, 0u},
  {"ping", 40u, 4u, 0u},
};
static const Field F_playerconnected[] = {
  {"machineid", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
  {"player", 88u, 4u, 0u},
  {"value", 84u, 4u, 0u},
};
static const Field F_post_load_sync_country_humans_command[] = {
  {"country", 28u, 4u, 0u},
  {"human_ids", 40u, 4u, 0u},
};
static const Field F_prepare_war_command[] = {
  {"country", 28u, 4u, 0u},
  {"extra_attacker", 60u, 4u, 0u},
  {"prepare_war", 64u, 1u, 0u},
  {"target", 32u, 4u, 0u},
};
static const Field F_propose_emergency_measure_command[] = {
  {"country", 32u, 4u, 0u},
  {"resolution", 28u, 4u, 0u},
};
static const Field F_propose_resolution_command[] = {
  {"country", 40u, 4u, 0u},
  {"target", 44u, 4u, 0u},
  {"type", 32u, 8u, 0u},
};
static const Field F_put_slave_on_market_command[] = {
  {"amount", 28u, 4u, 0u},
  {"country", 36u, 4u, 0u},
  {"pop", 32u, 4u, 0u},
};
static const Field F_queue_fleet_order_command[] = {
  {"country", 32u, 4u, 0u},
  {"fleet", 36u, 4u, 0u},
  {"queue", 28u, 4u, 0u},
};
static const Field F_queue_fleets_order_command[] = {
  {"country", 56u, 4u, 0u},
  {"fleets", 40u, 4u, 0u},
  {"queue", 28u, 1u, 0u},
};
static const Field F_queue_scripted_orders_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"galactic_object", 32u, 4u, 0u},
  {"queue", 48u, 1u, 0u},
  {"queue_to_front", 49u, 1u, 0u},
  {"scripted_action", 40u, 8u, 0u},
};
static const Field F_rally_troops_command[] = {
  {"fleet", 28u, 4u, 0u},
};
static const Field F_read_tutorial_command[] = {
  {"country", 28u, 4u, 0u},
  {"tutorial", 32u, 0u, 1u},
};
static const Field F_ready_after_hotjoin[] = {
  {"machineid", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
};
static const Field F_ready_status[] = {
  {"machineid", 28u, 4u, 0u},
  {"value", 32u, 1u, 0u},
};
static const Field F_reinforce_fleet_command[] = {
  {"country", 28u, 4u, 0u},
  {"fleet_template", 32u, 4u, 0u},
};
static const Field F_reject_calling[] = {
  {"patron_relation", 28u, 4u, 0u},
};
static const Field F_remove_buildable_from_queue_command[] = {
  {"country", 28u, 4u, 0u},
  {"item", 32u, 4u, 0u},
};
static const Field F_remove_control_group_command[] = {
  {"control_group", 28u, 4u, 0u},
  {"country", 32u, 4u, 0u},
};
static const Field F_remove_design_from_fleet_template_command[] = {
  {"fleet_template", 28u, 4u, 0u},
  {"is_human_request", 1368u, 1u, 0u},
  {"ship_design", 32u, 4u, 0u},
};
static const Field F_remove_edict_command[] = {
  {"country", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
};
static const Field F_remove_fleet_from_armada_command[] = {
  {"armada_flag_fleet", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
};
static const Field F_remove_fleet_variable_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"variable", 32u, 0u, 1u},
};
static const Field F_remove_from_sector_command[] = {
  {"country", 32u, 4u, 0u},
  {"sector", 28u, 4u, 0u},
  {"system", 36u, 4u, 0u},
};
static const Field F_remove_monthly_trade_command[] = {
  {"monthly_trade_data", 32u, 4u, 0u},
};
static const Field F_remove_new_ruler_message_command[] = {
  {"country", 28u, 4u, 0u},
};
static const Field F_remove_player_command[] = {
  {"date", 32u, 4u, 0u},
  {"machineid", 28u, 4u, 0u},
};
static const Field F_remove_ship_design[] = {
  {"country", 28u, 4u, 0u},
  {"design", 32u, 4u, 0u},
};
static const Field F_remove_system_claim_command[] = {
  {"claims", 36u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"system", 32u, 4u, 0u},
};
static const Field F_rename_alliance_command[] = {
  {"alliance", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"name", 40u, 4u, 0u},
};
static const Field F_rename_country_command[] = {
  {"country", 28u, 4u, 0u},
  {"name", 32u, 4u, 0u},
};
static const Field F_rename_species_command[] = {
  {"adjective", 208u, 4u, 0u},
  {"name", 32u, 4u, 0u},
  {"plural", 120u, 4u, 0u},
  {"species", 296u, 4u, 0u},
};
static const Field F_rename_system_command[] = {
  {"country", 28u, 4u, 0u},
  {"name", 40u, 4u, 0u},
  {"system", 32u, 4u, 0u},
};
static const Field F_request_camera_coord[] = {
  {"human", 28u, 4u, 0u},
};
static const Field F_request_from_host_coop_member_camera_coord[] = {
  {"actor", 32u, 4u, 0u},
  {"human", 28u, 4u, 0u},
};
static const Field F_request_to_initialize_hotjoin_gui_presence_command[] = {
  {"id", 28u, 4u, 0u},
};
static const Field F_request_to_update_gui_presence_command[] = {
  {"gui", 40u, 4u, 0u},
  {"id", 28u, 4u, 0u},
};
static const Field F_research_anomalies[] = {
  {"fleet", 28u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
  {"system", 32u, 4u, 0u},
};
static const Field F_research_anomaly_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"planet", 32u, 4u, 0u},
  {"queue", 36u, 4u, 0u},
};
static const Field F_research_special_project_command[] = {
  {"country", 28u, 4u, 0u},
  {"project", 32u, 4u, 0u},
};
static const Field F_research_technology_command[] = {
  {"country", 28u, 4u, 0u},
  {"technology", 32u, 8u, 0u},
};
static const Field F_resettle_pop_command[] = {
  {"country", 36u, 4u, 0u},
  {"pop", 28u, 4u, 0u},
  {"target", 32u, 4u, 0u},
};
static const Field F_response_camera_coord[] = {
  {"camera", 32u, 4u, 0u},
  {"human", 28u, 4u, 0u},
};
static const Field F_response_from_host_coop_member_camera_coord[] = {
  {"camera", 32u, 4u, 0u},
};
static const Field F_resume_countdown[] = {
  {"value", 28u, 4u, 0u},
};
static const Field F_retract_slave_from_market_command[] = {
  {"country", 32u, 4u, 0u},
  {"pop", 28u, 4u, 0u},
};
static const Field F_retrofit_design_from_fleet_template[] = {
  {"fleet_template", 28u, 4u, 0u},
  {"from_design", 32u, 4u, 0u},
  {"is_human_request", 2704u, 1u, 0u},
  {"to_design", 1368u, 4u, 0u},
};
static const Field F_return_control_of_starbase_command[] = {
  {"actor", 32u, 4u, 0u},
  {"starbase", 28u, 4u, 0u},
};
static const Field F_savegamecommand[] = {
  {"count", 36u, 4u, 0u},
  {"seed", 32u, 4u, 0u},
  {"speed", 28u, 4u, 0u},
};
static const Field F_select_election_winner_command[] = {
  {"chosen", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_select_event_option[] = {
  {"event", 28u, 4u, 0u},
  {"human", 40u, 4u, 0u},
  {"id", 36u, 4u, 0u},
  {"option", 32u, 4u, 0u},
  {"scope", 48u, 4u, 0u},
};
static const Field F_sell_specimen[] = {
  {"country", 28u, 4u, 0u},
  {"exhibit", 32u, 4u, 0u},
};
static const Field F_send_gravity_snare_command[] = {
  {"design", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"galactic_object", 36u, 4u, 0u},
  {"queue", 44u, 1u, 0u},
  {"target_fleet", 40u, 4u, 0u},
};
static const Field F_send_site_discovery_notification_command[] = {
  {"archaeological_site", 128u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"desc", 80u, 0u, 1u},
  {"type", 32u, 0u, 1u},
};
static const Field F_sendchunk[] = {
  {"data", 40u, 1u, 0u},
  {"handler", 60u, 4u, 0u},
  {"id", 56u, 4u, 0u},
};
static const Field F_set_advisor_voice_type_command[] = {
  {"country", 28u, 4u, 0u},
  {"key", 32u, 0u, 1u},
};
static const Field F_set_ai_robot_settings_command[] = {
  {"can_build_robots", 32u, 8u, 0u},
  {"country", 28u, 4u, 0u},
  {"robot_colonies", 40u, 8u, 0u},
  {"robot_colonies_with_free_buildings", 48u, 8u, 0u},
};
static const Field F_set_astral_rift_event_effects_command[] = {
  {"astral_rift", 28u, 4u, 0u},
  {"event", 32u, 4u, 0u},
};
static const Field F_set_automated_development_command[] = {
  {"automated_development", 40u, 1u, 0u},
  {"colony", 28u, 4u, 0u},
  {"country", 32u, 4u, 0u},
  {"range", 36u, 4u, 0u},
};
static const Field F_set_automated_development_settings_command[] = {
  {"colony", 28u, 4u, 0u},
  {"country", 32u, 4u, 0u},
  {"set_country_default", 49u, 1u, 0u},
  {"set_on_all_planets", 50u, 1u, 0u},
  {"setting", 40u, 8u, 0u},
  {"toggle", 48u, 1u, 0u},
};
static const Field F_set_colony_type_command[] = {
  {"colony", 28u, 4u, 0u},
  {"country", 32u, 4u, 0u},
  {"designation", 40u, 8u, 0u},
};
static const Field F_set_control_group_command[] = {
  {"country", 28u, 4u, 0u},
  {"group", 32u, 4u, 0u},
  {"units", 48u, 4u, 0u},
};
static const Field F_set_council_agenda_command[] = {
  {"country", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
};
static const Field F_set_country_flag_command[] = {
  {"country", 28u, 4u, 0u},
  {"date", 80u, 4u, 0u},
  {"days", 84u, 4u, 0u},
  {"flag", 32u, 0u, 1u},
};
static const Field F_set_current_focus_priority[] = {
  {"category", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_set_default_species_command[] = {
  {"country", 28u, 4u, 0u},
  {"species", 32u, 4u, 0u},
};
static const Field F_set_default_species_right_command[] = {
  {"country", 28u, 4u, 0u},
  {"species_rights", 32u, 4u, 0u},
};
static const Field F_set_dlcs[] = {
  {"flags", 32u, 4u, 0u},
};
static const Field F_set_espionage_operation_auto_accept_event_command[] = {
  {"auto_accept", 36u, 1u, 0u},
  {"country", 28u, 4u, 0u},
  {"espionage_operation", 32u, 4u, 0u},
};
static const Field F_set_favorite_job_command[] = {
  {"colony", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
  {"job", 40u, 8u, 0u},
};
static const Field F_set_first_contact_event_expired_command[] = {
  {"event", 32u, 8u, 0u},
  {"event_effects", 40u, 0u, 1u},
  {"first_contact", 28u, 4u, 0u},
};
static const Field F_set_fleet_automation_default_command[] = {
  {"country", 28u, 4u, 0u},
  {"fleet_automation_group", 56u, 4u, 0u},
};
static const Field F_set_fleet_ground_support_stance_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"ground_support_stance", 32u, 8u, 0u},
};
static const Field F_set_force_evasive_pathfinding_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"value", 32u, 1u, 0u},
};
static const Field F_set_home_base_command[] = {
  {"is_human_request", 64u, 1u, 0u},
  {"orbitable", 40u, 4u, 0u},
  {"owner", 28u, 4u, 0u},
  {"template_", 32u, 4u, 0u},
};
static const Field F_set_host_language[] = {
  {"language", 32u, 0u, 1u},
};
static const Field F_set_leader_to_be_killed[] = {
  {"leader", 28u, 4u, 0u},
  {"notification", 32u, 1u, 0u},
};
static const Field F_set_observed_country[] = {
  {"country", 32u, 4u, 0u},
  {"machineid", 28u, 4u, 0u},
};
static const Field F_set_operation_event_expired_command[] = {
  {"country", 88u, 4u, 0u},
  {"espionage_operation", 92u, 4u, 0u},
  {"event", 32u, 8u, 0u},
  {"event_effects", 40u, 0u, 1u},
};
static const Field F_set_password_lobby_coop_group_command[] = {
  {"group_owner_id", 28u, 4u, 0u},
};
static const Field F_set_pending_colony_designation_command[] = {
  {"automation", 40u, 1u, 0u},
  {"designation", 32u, 8u, 0u},
  {"ship", 28u, 4u, 0u},
};
static const Field F_set_planets_display_order_command[] = {
  {"country", 28u, 4u, 0u},
  {"planets_display_order", 40u, 4u, 0u},
};
static const Field F_set_sector_name_command[] = {
  {"country", 32u, 4u, 0u},
  {"name", 40u, 4u, 0u},
  {"sector", 28u, 4u, 0u},
};
static const Field F_set_ship_design_command[] = {
  {"design", 56u, 4u, 0u},
  {"ships", 40u, 4u, 0u},
};
static const Field F_set_ship_design_upgrade_command[] = {
  {"design", 56u, 4u, 0u},
  {"ships", 40u, 4u, 0u},
};
static const Field F_set_site_event_expired_command[] = {
  {"archaeological_site", 28u, 4u, 0u},
  {"event", 32u, 8u, 0u},
  {"event_effects", 40u, 0u, 1u},
};
static const Field F_set_situation_approach_command[] = {
  {"key", 32u, 0u, 1u},
  {"situation", 28u, 4u, 0u},
};
static const Field F_set_species_right_command[] = {
  {"country", 28u, 4u, 0u},
  {"species", 32u, 4u, 0u},
  {"species_rights", 40u, 4u, 0u},
  {"update_date", 240u, 1u, 0u},
};
static const Field F_set_stale_war_command[] = {
  {"country", 28u, 4u, 0u},
  {"is_in_stale_war", 32u, 1u, 0u},
};
static const Field F_set_startup_design_for_human[] = {
  {"machineid", 28u, 4u, 0u},
  {"observer", 91u, 1u, 0u},
};
static const Field F_set_waystation_network_name_command[] = {
  {"country", 32u, 4u, 0u},
  {"name", 40u, 4u, 0u},
  {"waystation_network", 28u, 4u, 0u},
};
static const Field F_setrandom[] = {
  {"count", 32u, 4u, 0u},
  {"seed", 28u, 4u, 0u},
};
static const Field F_shroud_delve[] = {
  {"country", 28u, 4u, 0u},
};
static const Field F_spawn_cosmic_storm_command[] = {
  {"immediate", 100u, 1u, 0u},
  {"path", 32u, 4u, 0u},
  {"type", 88u, 8u, 0u},
};
static const Field F_split_fleet_template_command[] = {
  {"country", 28u, 4u, 0u},
  {"fleet_template", 32u, 4u, 0u},
};
static const Field F_start_terraformation[] = {
  {"planet", 28u, 4u, 0u},
  {"terraform_link", 32u, 4u, 0u},
  {"who", 36u, 4u, 0u},
};
static const Field F_start_terraformation_2[] = {
  {"planet", 28u, 4u, 0u},
  {"terraform_link", 32u, 4u, 0u},
  {"who", 36u, 4u, 0u},
};
static const Field F_starttransfer[] = {
  {"data", 96u, 4u, 0u},
  {"handler", 80u, 4u, 0u},
  {"name", 32u, 0u, 1u},
  {"size", 88u, 4u, 0u},
  {"target", 92u, 4u, 0u},
};
static const Field F_station_upgrade_design_command[] = {
  {"fleet", 28u, 4u, 0u},
};
static const Field F_support_election_candidate_command[] = {
  {"country", 28u, 4u, 0u},
  {"leader", 32u, 4u, 0u},
};
static const Field F_support_proposed_resolution_command[] = {
  {"country", 32u, 4u, 0u},
  {"force_valid_vote_command", 36u, 1u, 0u},
  {"resolution", 28u, 4u, 0u},
};
static const Field F_survey_planet_order[] = {
  {"deposit_holder", 32u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"galactic_object", 48u, 4u, 0u},
  {"queue", 52u, 1u, 0u},
  {"queue_to_front", 53u, 1u, 0u},
};
static const Field F_sustain_cosmic_storm_command[] = {
  {"cosmic_storm", 36u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"planet", 32u, 4u, 0u},
  {"queue_mode", 40u, 1u, 0u},
};
static const Field F_switch_fleet_stance_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"stance", 32u, 1u, 0u},
};
static const Field F_switch_mission_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"mission", 32u, 0u, 1u},
};
static const Field F_switch_space_fauna_growth_stance_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"stance", 32u, 1u, 0u},
};
static const Field F_sync_lobby_coop_groups_command[] = {
  {"coop_lobby_groups_manager", 32u, 4u, 0u},
};
static const Field F_terraform_fleet_command[] = {
  {"fleet", 28u, 4u, 0u},
  {"planet", 32u, 4u, 0u},
  {"queue", 36u, 1u, 0u},
};
static const Field F_tick[] = {
  {"player_ticks", 64u, 4u, 0u},
  {"value", 40u, 4u, 0u},
};
static const Field F_toggle_auto_expand_sector_command[] = {
  {"country", 32u, 4u, 0u},
  {"sector", 28u, 4u, 0u},
};
static const Field F_toggle_building_enabled_command[] = {
  {"building", 36u, 4u, 0u},
  {"colony", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_toggle_deploy_in_orbit_command[] = {
  {"country", 28u, 4u, 0u},
  {"planet", 32u, 4u, 0u},
};
static const Field F_toggle_include_in_army_builder_command[] = {
  {"colony", 32u, 4u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_toggle_restricted_system_command[] = {
  {"country", 28u, 4u, 0u},
  {"setting", 36u, 1u, 0u},
  {"system", 32u, 4u, 0u},
};
static const Field F_track_all_situations_command[] = {
  {"country", 28u, 4u, 0u},
  {"track", 32u, 1u, 0u},
};
static const Field F_track_mission_command[] = {
  {"country", 28u, 4u, 0u},
  {"id", 32u, 4u, 0u},
  {"track", 36u, 1u, 0u},
};
static const Field F_unlock_council_position_command[] = {
  {"council_position", 32u, 8u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_unlock_exhibit[] = {
  {"country", 28u, 4u, 0u},
  {"exhibit_index", 36u, 4u, 0u},
  {"exhibition_index", 32u, 4u, 0u},
};
static const Field F_update_auto_buy_settings[] = {
  {"country", 28u, 4u, 0u},
  {"enabled", 32u, 1u, 0u},
};
static const Field F_update_auto_culling_settings[] = {
  {"country", 28u, 4u, 0u},
  {"enabled", 40u, 1u, 0u},
  {"ship_category", 32u, 8u, 0u},
};
static const Field F_update_gui_presence_command[] = {
  {"gui", 40u, 4u, 0u},
  {"id", 28u, 4u, 0u},
};
static const Field F_update_monthly_trade_command[] = {
  {"monthly_trade_data", 32u, 4u, 0u},
};
static const Field F_update_species_mod_template_command[] = {
  {"country", 28u, 4u, 0u},
  {"species", 32u, 4u, 0u},
  {"template_", 40u, 4u, 0u},
};
static const Field F_update_tutorial_level_command[] = {
  {"level", 32u, 4u, 0u},
  {"machineid", 28u, 4u, 0u},
};
static const Field F_upgrade_megastructure_command[] = {
  {"object", 32u, 4u, 0u},
  {"paying_country", 28u, 4u, 0u},
  {"type", 40u, 8u, 0u},
};
static const Field F_use_bypass_command[] = {
  {"bypass", 32u, 4u, 0u},
  {"destination", 36u, 4u, 0u},
  {"fleet", 28u, 4u, 0u},
  {"queue", 40u, 1u, 0u},
};
static const Field F_validate_government[] = {
  {"ai_reform", 32u, 1u, 0u},
  {"country", 28u, 4u, 0u},
};
static const Field F_veto_resolution_command[] = {
  {"country", 32u, 4u, 0u},
  {"resolution", 28u, 4u, 0u},
};
static const Field F_victory_condition_fulfilled[] = {
  {"winner", 28u, 4u, 0u},
};
static const Field F_withdraw_proposed_resolution_command[] = {
  {"country", 32u, 4u, 0u},
  {"resolution", 28u, 4u, 0u},
};
static const Field F_writetochatbuffer[] = {
  {"chatbuffer", 28u, 4u, 0u},
  {"chattext", 40u, 0u, 1u},
  {"user", 88u, 0u, 1u},
};
static const Spec SPECS[] = {
  {"abort_dismantle_megastructure_command", 0x43313d0u, 0x4330c10u, F_abort_dismantle_megastructure_command, 2u},
  {"activate_accord_command", 0x432ed10u, 0x432e4b0u, F_activate_accord_command, 2u},
  {"activate_ascension_perk_command", 0x1ab85f0u, 0x22afa50u, F_activate_ascension_perk_command, 2u},
  {"activate_astral_action_command", 0x22c7a40u, 0x22b4c10u, F_activate_astral_action_command, 2u},
  {"activate_cosmic_storm_command", 0x431d630u, 0x431d160u, F_activate_cosmic_storm_command, 1u},
  {"activate_fleet_cloaking_command", 0x22f1f50u, 0x22e7520u, F_activate_fleet_cloaking_command, 1u},
  {"activate_relic_command", 0x22c2b40u, 0x22b1a10u, F_activate_relic_command, 3u},
  {"activate_tradition_command", 0x1ab85a0u, 0x22af820u, F_activate_tradition_command, 2u},
  {"active_reconnaissance_command", 0x22f21d0u, 0x22e8530u, F_active_reconnaissance_command, 3u},
  {"add_buildable_to_queue_command", 0x26d43c0u, 0x26d1430u, F_add_buildable_to_queue_command, 2u},
  {"add_country_controller", 0x2698270u, 0x26950d0u, F_add_country_controller, 2u},
  {"add_design_to_fleet_template_command", 0x43257c0u, 0x43245e0u, F_add_design_to_fleet_template_command, 4u},
  {"add_edict_command", 0x22bda10u, 0x22a9410u, F_add_edict_command, 2u},
  {"add_experience_command", 0x278bdb0u, 0x4325d50u, F_add_experience_command, 2u},
  {"add_fleet_to_armada_command", 0x22f2410u, 0x22ea080u, F_add_fleet_to_armada_command, 2u},
  {"add_monthly_trade_command", 0x432c0d0u, 0x43287f0u, F_add_monthly_trade_command, 1u},
  {"add_player_command", 0x2698070u, 0x2693a00u, nullptr, 0u},
  {"add_policy_command", 0x22bdb80u, 0x22aa160u, F_add_policy_command, 3u},
  {"add_ship_to_coordinates", 0x22f1ed0u, 0x22e7180u, F_add_ship_to_coordinates, 3u},
  {"add_system_claim_command", 0x22c2a90u, 0x22b0c50u, F_add_system_claim_command, 4u},
  {"add_to_council_command", 0x22bd4d0u, 0x22a76c0u, F_add_to_council_command, 2u},
  {"add_to_sector_command", 0x26e3560u, 0x26e1d40u, F_add_to_sector_command, 3u},
  {"add_trait_from_pool_command", 0x278bf80u, 0x4327100u, F_add_trait_from_pool_command, 3u},
  {"ai_add_strategy_command", 0x22c0970u, 0x22acef0u, F_ai_add_strategy_command, 5u},
  {"ai_remove_diplo_action_command", 0x22c5880u, 0x22b3b20u, F_ai_remove_diplo_action_command, 2u},
  {"ai_set_nemesis_command", 0x22c09c0u, 0x22ad0e0u, F_ai_set_nemesis_command, 2u},
  {"artifact_action_command", 0x22c2ce0u, 0x22b2730u, F_artifact_action_command, 2u},
  {"assign_leader_command", 0x278bd50u, 0x4325b10u, F_assign_leader_command, 3u},
  {"assign_leader_in_view_command", 0x4327f00u, 0x4327460u, F_assign_leader_in_view_command, 2u},
  {"assist_detection_command", 0x22f1a70u, 0x22e2a90u, F_assist_detection_command, 3u},
  {"auto_research_technology_command", 0x22bcc80u, 0x22a45f0u, F_auto_research_technology_command, 3u},
  {"auto_ship_design_command", 0x4321d10u, 0x4320bc0u, F_auto_ship_design_command, 2u},
  {"begin_uplifting_command", 0x22bdbe0u, 0x22aa660u, F_begin_uplifting_command, 2u},
  {"borrow_diplo_weight_for_resolution_command", 0x22c2dc0u, 0x22b3310u, F_borrow_diplo_weight_for_resolution_command, 2u},
  {"build_megastructure_command", 0x22f1b30u, 0x22e42d0u, F_build_megastructure_command, 5u},
  {"build_orbital_station_order", 0x22ef500u, 0x22d73a0u, F_build_orbital_station_order, 6u},
  {"buy_slave_from_market_command", 0x432c670u, 0x432a000u, F_buy_slave_from_market_command, 3u},
  {"cancel_contract_command", 0x431ca40u, 0x431c070u, F_cancel_contract_command, 4u},
  {"cancel_expansion_command", 0x1ab84b0u, 0x22aeff0u, F_cancel_expansion_command, 2u},
  {"cancel_fleets_contract_command", 0x1cad580u, 0x22dad20u, F_cancel_fleets_contract_command, 2u},
  {"cancel_research_special_project_command", 0x22bcd20u, 0x22a49c0u, F_cancel_research_special_project_command, 2u},
  {"cancel_research_technology_command", 0x22bcc30u, 0x22a4450u, F_cancel_research_technology_command, 2u},
  {"cancel_terraformation", 0x1ab8780u, 0x22cfda0u, F_cancel_terraformation, 2u},
  {"capture_space_critter_command", 0x22f2330u, 0x22e98b0u, F_capture_space_critter_command, 4u},
  {"cast_vote_command", 0x26dda20u, 0x26d88b0u, F_cast_vote_command, 4u},
  {"change_army_name_command", 0x4319ff0u, 0x4319700u, F_change_army_name_command, 3u},
  {"change_council_position_titles_command", 0x278bf00u, 0x4326940u, F_change_council_position_titles_command, 3u},
  {"change_faction_name_command", 0x1ab8140u, 0x22ad440u, F_change_faction_name_command, 2u},
  {"change_fleet_name_command", 0x1cad6b0u, 0x22e33a0u, F_change_fleet_name_command, 3u},
  {"change_government", 0x22bcdc0u, 0x22a4f40u, F_change_government, 2u},
  {"change_job_automated_workforce_limit_command", 0x22d5160u, 0x22d1610u, F_change_job_automated_workforce_limit_command, 3u},
  {"change_job_priority_command", 0x22d5110u, 0x22d1320u, F_change_job_priority_command, 3u},
  {"change_leader_assignment_command", 0x4327f50u, 0x43275a0u, F_change_leader_assignment_command, 2u},
  {"change_leader_name_command", 0x278be00u, 0x4326380u, F_change_leader_name_command, 3u},
  {"change_planet_name_command", 0x1ab8700u, 0x22ccb10u, F_change_planet_name_command, 3u},
  {"change_ruler_titles_command", 0x278be70u, 0x43265c0u, F_change_ruler_titles_command, 4u},
  {"change_ship_name_command", 0x1cad720u, 0x22e3690u, F_change_ship_name_command, 3u},
  {"chat_message", 0x3c7bc20u, 0x3c76630u, F_chat_message, 5u},
  {"chat_new_channel", 0x1cad2b0u, 0x3c76540u, F_chat_new_channel, 2u},
  {"chat_request_sync", 0x2f08e50u, 0x3c76d40u, nullptr, 0u},
  {"chat_sync", 0x3c7be30u, 0x3c76c50u, F_chat_sync, 3u},
  {"chat_user_joined", 0x3c7bc90u, 0x3c74080u, F_chat_user_joined, 2u},
  {"chat_user_joined_channel", 0x3c7bdb0u, 0x3c76960u, F_chat_user_joined_channel, 2u},
  {"chat_user_left", 0x3c7bd70u, 0x3c742f0u, F_chat_user_left, 1u},
  {"chat_user_left_channel", 0x3c7bdf0u, 0x3c76a10u, F_chat_user_left_channel, 3u},
  {"chatmessage", 0x3c805b0u, 0x3c7f200u, F_chatmessage, 1u},
  {"check_sync_command", 0x1ab9710u, 0x1ddf030u, F_check_sync_command, 1u},
  {"check_sync_response_command", 0x1de4f40u, 0x1ddf290u, F_check_sync_response_command, 3u},
  {"chunkreceived", 0x3c9c790u, 0x3c9abd0u, F_chunkreceived, 4u},
  {"clear_fleet_flag_command", 0x22f1d00u, 0x22e62e0u, F_clear_fleet_flag_command, 2u},
  {"client_oos_detected", 0x1de4fc0u, 0x1ddfca0u, F_client_oos_detected, 3u},
  {"client_ping", 0x20ca6c0u, 0x20c8fe0u, F_client_ping, 2u},
  {"close_branch_office_command", 0x22d4df0u, 0x22ce7f0u, F_close_branch_office_command, 2u},
  {"collect_data_fleet_order_command", 0x22f15e0u, 0x22df170u, F_collect_data_fleet_order_command, 4u},
  {"colonize_planet_order", 0x22ef570u, 0x22d8390u, F_colonize_planet_order, 5u},
  {"confirm_calling_completion_command", 0x432ed50u, 0x432e8e0u, F_confirm_calling_completion_command, 1u},
  {"copy_fleet_template_command", 0x4325740u, 0x4324190u, F_copy_fleet_template_command, 2u},
  {"create_espionage_operation_command", 0x4323ce0u, 0x4322520u, F_create_espionage_operation_command, 6u},
  {"create_fleet_command", 0x1cad4d0u, 0x22d9ff0u, F_create_fleet_command, 1u},
  {"create_lobby_coop_group_command", 0x26e14a0u, 0x26e0130u, F_create_lobby_coop_group_command, 1u},
  {"create_new_fleet_template_command", 0x43256f0u, 0x4323f50u, F_create_new_fleet_template_command, 2u},
  {"create_or_update_ship_design", 0x31afe10u, 0x431fcd0u, F_create_or_update_ship_design, 5u},
  {"create_sector_command", 0x26e3660u, 0x26e2910u, F_create_sector_command, 2u},
  {"create_species_mod_and_start_special_project", 0x431f7d0u, 0x431f220u, F_create_species_mod_and_start_special_project, 3u},
  {"create_species_mod_special_project", 0x431f770u, 0x431ed40u, F_create_species_mod_special_project, 3u},
  {"create_species_mod_template_command", 0x278bc10u, 0x431e3a0u, F_create_species_mod_template_command, 4u},
  {"create_vassal_command", 0x22be530u, 0x22aaef0u, F_create_vassal_command, 5u},
  {"cull_vivarium_critter", 0x22cc2b0u, 0x22cb650u, F_cull_vivarium_critter, 2u},
  {"deactivate_cloaking", 0x22f1f90u, 0x22e7890u, F_deactivate_cloaking, 2u},
  {"decrease_game_speed", 0x1cae620u, 0x20c8ec0u, nullptr, 0u},
  {"decrease_max_buildable_priority_command", 0x26d4550u, 0x26d2bb0u, nullptr, 0u},
  {"decrease_max_buildable_priority_command_2", 0x26d4550u, 0x26d2bb0u, nullptr, 0u},
  {"decrease_once_buildable_priority_command", 0x26d4500u, 0x26d2660u, nullptr, 0u},
  {"decrease_once_buildable_priority_command_2", 0x26d4500u, 0x26d2660u, nullptr, 0u},
  {"defensive_platforms_upgrade_design", 0x4331350u, 0x43300b0u, F_defensive_platforms_upgrade_design, 2u},
  {"delete_sector_command", 0x26e36a0u, 0x26e2d40u, F_delete_sector_command, 2u},
  {"delete_species_mod_template_command", 0x278bc90u, 0x431e6b0u, F_delete_species_mod_template_command, 2u},
  {"destroy_building_command", 0x22d5010u, 0x22d0bb0u, F_destroy_building_command, 3u},
  {"destroy_cosmic_storm_command", 0x431d5f0u, 0x431d060u, F_destroy_cosmic_storm_command, 1u},
  {"destroy_district_command", 0x22d5050u, 0x22d0dc0u, F_destroy_district_command, 2u},
  {"destroy_espionage_operation_command", 0x4323dc0u, 0x43231e0u, F_destroy_espionage_operation_command, 3u},
  {"destroy_fleet_template_command", 0x4325780u, 0x4324370u, F_destroy_fleet_template_command, 2u},
  {"diplo_action_propose_command", 0x22c9e10u, 0x22c80a0u, nullptr, 0u},
  {"diplo_action_respond_command", 0x22c9e50u, 0x22c8230u, F_diplo_action_respond_command, 2u},
  {"diplo_action_set_defender_war_goal_command", 0x22c9ef0u, 0x22c8580u, F_diplo_action_set_defender_war_goal_command, 3u},
  {"diplo_action_start_proxy_war_command", 0x22c9f60u, 0x22c9320u, F_diplo_action_start_proxy_war_command, 3u},
  {"diplo_action_vote_command", 0x22c9ea0u, 0x22c83f0u, F_diplo_action_vote_command, 3u},
  {"disable_autogen_and_save", 0x4321d60u, 0x4321260u, F_disable_autogen_and_save, 2u},
  {"disband_army_command", 0x4319cf0u, 0x4318a00u, nullptr, 0u},
  {"disband_fleets_command", 0x1cad520u, 0x22da850u, F_disband_fleets_command, 2u},
  {"disband_lobby_coop_group_command", 0x26e1530u, 0x26e0250u, F_disband_lobby_coop_group_command, 1u},
  {"disband_ships_command", 0x22ef8f0u, 0x22db640u, F_disband_ships_command, 2u},
  {"dismantle_megastructure_command", 0x4331390u, 0x4330a40u, F_dismantle_megastructure_command, 2u},
  {"dismantle_starbase_command", 0x43312d0u, 0x432f920u, F_dismantle_starbase_command, 2u},
  {"dismantle_starbase_component_command", 0x4331310u, 0x432fc30u, F_dismantle_starbase_component_command, 3u},
  {"downgrade_building_command", 0x22d4fd0u, 0x22d0950u, F_downgrade_building_command, 3u},
  {"downgrade_designable_starbase_command", 0x4331250u, 0x432f650u, F_downgrade_designable_starbase_command, 4u},
  {"downgrade_starbase_command", 0x4331210u, 0x432f2a0u, F_downgrade_starbase_command, 2u},
  {"early_finish_agenda_command", 0x22bd440u, 0x22a6dc0u, F_early_finish_agenda_command, 1u},
  {"emergency_election_command", 0x1ab81b0u, 0x22adcf0u, F_emergency_election_command, 1u},
  {"enable_coop_for_country", 0x26d6fb0u, 0x26d5e80u, F_enable_coop_for_country, 1u},
  {"enact_decision_planet_command", 0x22d3000u, 0x22cd0d0u, F_enact_decision_planet_command, 3u},
  {"end_senate_session_command", 0x26dfea0u, 0x26dc9a0u, F_end_senate_session_command, 2u},
  {"establish_branch_office_command", 0x22d3060u, 0x22ce520u, F_establish_branch_office_command, 2u},
  {"excavate_archaeological_site_fleet_order_command", 0x22f1630u, 0x22df8d0u, F_excavate_archaeological_site_fleet_order_command, 3u},
  {"execute_button_effect", 0x26984c0u, 0x2696560u, F_execute_button_effect, 2u},
  {"execute_event_after_command", 0x255d1c0u, 0x255ca90u, F_execute_event_after_command, 4u},
  {"execute_faction_action_command", 0x1ab80f0u, 0x22ad2c0u, F_execute_faction_action_command, 2u},
  {"execute_storm_area_placer_callback_command", 0x431d5b0u, 0x431cf30u, F_execute_storm_area_placer_callback_command, 2u},
  {"expansion_command", 0x1ab83a0u, 0x22aed30u, F_expansion_command, 2u},
  {"explore_astral_rift_fleet_order_command", 0x22f2210u, 0x22e89a0u, F_explore_astral_rift_fleet_order_command, 3u},
  {"explore_bypass_command", 0x22f1bc0u, 0x22e4800u, F_explore_bypass_command, 3u},
  {"fail_resolution_command", 0x26dd9e0u, 0x26d8600u, F_fail_resolution_command, 1u},
  {"file_transfer_started", 0x1de5080u, 0x1ddffd0u, F_file_transfer_started, 1u},
  {"finish_agenda_command", 0x22bd400u, 0x22a69c0u, F_finish_agenda_command, 1u},
  {"fire_leader_command", 0x22bd5b0u, 0x22a7f00u, F_fire_leader_command, 2u},
  {"fleet_cancel_order", 0x1cad490u, 0x22d5bf0u, F_fleet_cancel_order, 3u},
  {"fleet_cancel_orders", 0x1cad430u, 0x22d5a80u, F_fleet_cancel_orders, 2u},
  {"fleet_combat_emergency_ftl_command", 0x1cad5e0u, 0x22daf50u, F_fleet_combat_emergency_ftl_command, 1u},
  {"fleet_fly_to_coordinates", 0x22ef2d0u, 0x22d5570u, F_fleet_fly_to_coordinates, 4u},
  {"fleet_land_armies_command", 0x22ef3a0u, 0x22d6410u, F_fleet_land_armies_command, 4u},
  {"fleet_orbit_planet", 0x22ef350u, 0x22d6190u, F_fleet_orbit_planet, 4u},
  {"fleet_send_to_location", 0x22ef480u, 0x22d6e80u, F_fleet_send_to_location, 4u},
  {"fleet_upgrade_design_command", 0x22ef3f0u, 0x22d6710u, F_fleet_upgrade_design_command, 5u},
  {"follow_command", 0x1cad790u, 0x22e3950u, F_follow_command, 6u},
  {"galaxy_configuration_command", 0x26982f0u, 0x26954a0u, F_galaxy_configuration_command, 1u},
  {"hire_and_assign_leader", 0x22bd550u, 0x22a7b40u, F_hire_and_assign_leader, 4u},
  {"hire_leader", 0x22bd510u, 0x22a7870u, F_hire_leader, 2u},
  {"increase_game_speed", 0x1cae5e0u, 0x20c8e90u, nullptr, 0u},
  {"increase_max_buildable_priority_command", 0x26d44b0u, 0x26d2300u, nullptr, 0u},
  {"increase_max_buildable_priority_command_2", 0x26d44b0u, 0x26d2300u, nullptr, 0u},
  {"increase_once_buildable_priority_command", 0x26d4460u, 0x26d1df0u, nullptr, 0u},
  {"increase_once_buildable_priority_command_2", 0x26d4460u, 0x26d1df0u, nullptr, 0u},
  {"increase_planetary_ascension_tier", 0x22d5200u, 0x22d1dc0u, F_increase_planetary_ascension_tier, 1u},
  {"initialize_gui_presence_command", 0x1cc5650u, 0x1cbe680u, nullptr, 0u},
  {"initiate_cosmic_storm_command", 0x22f2250u, 0x22e8ca0u, F_initiate_cosmic_storm_command, 3u},
  {"issue_contract_command", 0x431c9f0u, 0x431ba80u, F_issue_contract_command, 3u},
  {"join_community_command", 0x26ddf60u, 0x26da340u, F_join_community_command, 2u},
  {"join_lobby_coop_group_command", 0x26e1570u, 0x26e0330u, F_join_lobby_coop_group_command, 2u},
  {"jump_to_next_day", 0x1cae660u, 0x20c8ef0u, nullptr, 0u},
  {"leave_archaeological_site_command", 0x22c2ca0u, 0x22b22c0u, F_leave_archaeological_site_command, 1u},
  {"leave_community_command", 0x26ddfb0u, 0x26daae0u, F_leave_community_command, 1u},
  {"leave_lobby_coop_group_command", 0x26e15b0u, 0x26e04b0u, F_leave_lobby_coop_group_command, 1u},
  {"lock_bypass_command", 0x22f1c00u, 0x22e4e50u, F_lock_bypass_command, 3u},
  {"lock_country_command", 0x22be4c0u, 0x22aaba0u, F_lock_country_command, 2u},
  {"market_buy_resource_command", 0x432bff0u, 0x4328210u, F_market_buy_resource_command, 2u},
  {"market_sell_resource_command", 0x432c060u, 0x43284c0u, F_market_sell_resource_command, 2u},
  {"megastructure_scripted_action", 0x22cc900u, 0x22cc460u, F_megastructure_scripted_action, 4u},
  {"merge_fleets_command", 0x22efc10u, 0x22dd4d0u, F_merge_fleets_command, 4u},
  {"mia_command", 0x1cad7d0u, 0x22e3cd0u, F_mia_command, 1u},
  {"move_army_to_orbit_command", 0x4319d40u, 0x43195b0u, F_move_army_to_orbit_command, 2u},
  {"move_capital_command", 0x1ab8350u, 0x22aead0u, F_move_capital_command, 2u},
  {"move_sector_capital_command", 0x26e3620u, 0x26e2500u, F_move_sector_capital_command, 3u},
  {"move_ships_to_fleet_command", 0x1cad630u, 0x22dc220u, F_move_ships_to_fleet_command, 5u},
  {"move_specimen_from_storage", 0x22cc270u, 0x22cb4a0u, F_move_specimen_from_storage, 2u},
  {"move_specimen_to_storage", 0x22cc230u, 0x22cb040u, F_move_specimen_to_storage, 2u},
  {"on_action_command", 0x22beb60u, 0x22ac930u, F_on_action_command, 3u},
  {"oppose_proposed_resolution_command", 0x26ddec0u, 0x26d9690u, F_oppose_proposed_resolution_command, 3u},
  {"overclock_megastructure_command", 0x1ab8550u, 0x22af530u, F_overclock_megastructure_command, 3u},
  {"pass_resolution_command", 0x26dd950u, 0x26d8050u, F_pass_resolution_command, 1u},
  {"pass_resolution_type_command", 0x26dd990u, 0x26d8320u, F_pass_resolution_type_command, 2u},
  {"pausegame", 0x20ca700u, 0x20c9380u, F_pausegame, 3u},
  {"pickup_contract_command", 0x431c880u, 0x431ae60u, F_pickup_contract_command, 2u},
  {"pin_mission_command", 0x3218210u, 0x3216b70u, F_pin_mission_command, 3u},
  {"ping_map_command", 0x22be6b0u, 0x22aba10u, F_ping_map_command, 3u},
  {"playerconnected", 0x1cc18b0u, 0x1cbbf40u, F_playerconnected, 4u},
  {"post_load_sync_country_humans_command", 0x26983a0u, 0x2695d60u, F_post_load_sync_country_humans_command, 2u},
  {"prepare_war_command", 0x22be720u, 0x22abdc0u, F_prepare_war_command, 4u},
  {"propose_emergency_measure_command", 0x26de030u, 0x26dbaf0u, F_propose_emergency_measure_command, 2u},
  {"propose_resolution_command", 0x26dd6a0u, 0x26d7460u, F_propose_resolution_command, 3u},
  {"put_slave_on_market_command", 0x432c630u, 0x43295d0u, F_put_slave_on_market_command, 3u},
  {"queue_fleet_order_command", 0x22f16f0u, 0x22e0330u, F_queue_fleet_order_command, 3u},
  {"queue_fleets_order_command", 0x22f1740u, 0x22e0cc0u, F_queue_fleets_order_command, 3u},
  {"queue_scripted_orders_command", 0x22f17c0u, 0x22e2330u, F_queue_scripted_orders_command, 5u},
  {"rally_troops_command", 0x22f1af0u, 0x22e3ff0u, F_rally_troops_command, 1u},
  {"read_tutorial_command", 0x22be650u, 0x22ab750u, F_read_tutorial_command, 2u},
  {"ready_after_hotjoin", 0x1cc1a30u, 0x1cbd3e0u, F_ready_after_hotjoin, 2u},
  {"ready_status", 0x26982b0u, 0x26952e0u, F_ready_status, 2u},
  {"reinforce_fleet_command", 0x22f1c40u, 0x22e5020u, F_reinforce_fleet_command, 2u},
  {"reject_calling", 0x432ec90u, 0x432e160u, F_reject_calling, 1u},
  {"remove_buildable_from_queue_command", 0x26d4410u, 0x26d1c30u, F_remove_buildable_from_queue_command, 2u},
  {"remove_buildable_from_queue_command_2", 0x26d4410u, 0x26d1c30u, nullptr, 0u},
  {"remove_control_group_command", 0x22be5c0u, 0x22ab3b0u, F_remove_control_group_command, 2u},
  {"remove_design_from_fleet_template_command", 0x4325850u, 0x4324b00u, F_remove_design_from_fleet_template_command, 3u},
  {"remove_edict_command", 0x22bda90u, 0x22a9960u, F_remove_edict_command, 2u},
  {"remove_fleet_from_armada_command", 0x22f2450u, 0x22ea270u, F_remove_fleet_from_armada_command, 2u},
  {"remove_fleet_variable_command", 0x22f1d60u, 0x22e6510u, F_remove_fleet_variable_command, 2u},
  {"remove_from_sector_command", 0x26e35a0u, 0x26e2040u, F_remove_from_sector_command, 3u},
  {"remove_monthly_trade_command", 0x432c550u, 0x4329230u, F_remove_monthly_trade_command, 1u},
  {"remove_new_ruler_message_command", 0x22be610u, 0x22ab540u, F_remove_new_ruler_message_command, 1u},
  {"remove_player_command", 0x26981c0u, 0x2694970u, F_remove_player_command, 2u},
  {"remove_ship_design", 0x4321cd0u, 0x4320920u, F_remove_ship_design, 2u},
  {"remove_system_claim_command", 0x22c2b00u, 0x22b1200u, F_remove_system_claim_command, 3u},
  {"rename_alliance_command", 0x1ab82e0u, 0x22ae6c0u, F_rename_alliance_command, 3u},
  {"rename_country_command", 0x1ab8270u, 0x22ae8b0u, F_rename_country_command, 2u},
  {"rename_species_command", 0x22c2980u, 0x22b0500u, F_rename_species_command, 4u},
  {"rename_system_command", 0x1ab8200u, 0x22ae490u, F_rename_system_command, 3u},
  {"reopen_lobby", 0x1db2440u, 0x1cbd6f0u, nullptr, 0u},
  {"request_camera_coord", 0x26d7050u, 0x26d6690u, F_request_camera_coord, 1u},
  {"request_from_host_coop_member_camera_coord", 0x26d7010u, 0x26d63a0u, F_request_from_host_coop_member_camera_coord, 2u},
  {"request_to_initialize_hotjoin_gui_presence_command", 0x1cc2180u, 0x1cbe4e0u, F_request_to_initialize_hotjoin_gui_presence_command, 1u},
  {"request_to_update_gui_presence_command", 0x1cc1c70u, 0x1cbe020u, F_request_to_update_gui_presence_command, 2u},
  {"research_anomalies", 0x22f1fe0u, 0x22e7e30u, F_research_anomalies, 3u},
  {"research_anomaly_command", 0x22ef860u, 0x22d9ae0u, F_research_anomaly_command, 3u},
  {"research_special_project_command", 0x22bccd0u, 0x22a4750u, F_research_special_project_command, 2u},
  {"research_technology_command", 0x22bcbe0u, 0x22a42a0u, F_research_technology_command, 2u},
  {"resettle_pop_command", 0x432dfc0u, 0x432d670u, F_resettle_pop_command, 3u},
  {"response_camera_coord", 0x26d7090u, 0x26d6850u, F_response_camera_coord, 2u},
  {"response_from_host_coop_member_camera_coord", 0x26d70f0u, 0x26d6b40u, F_response_from_host_coop_member_camera_coord, 1u},
  {"resume_countdown", 0x1cc1ab0u, 0x1cbd890u, F_resume_countdown, 1u},
  {"retract_slave_from_market_command", 0x432c6b0u, 0x432b560u, F_retract_slave_from_market_command, 2u},
  {"retrofit_design_from_fleet_template", 0x43258d0u, 0x4325070u, F_retrofit_design_from_fleet_template, 4u},
  {"return_control_of_starbase_command", 0x43311d0u, 0x432efa0u, F_return_control_of_starbase_command, 2u},
  {"savegamecommand", 0x1cc19f0u, 0x1cbd1f0u, F_savegamecommand, 3u},
  {"select_election_winner_command", 0x22bd990u, 0x22a88c0u, F_select_election_winner_command, 2u},
  {"select_event_option", 0x255d150u, 0x255c390u, F_select_event_option, 5u},
  {"sell_specimen", 0x22cc1f0u, 0x22cabe0u, F_sell_specimen, 2u},
  {"send_gravity_snare_command", 0x22f22e0u, 0x22e9430u, F_send_gravity_snare_command, 5u},
  {"send_site_discovery_notification_command", 0x22c2d30u, 0x22b2d50u, F_send_site_discovery_notification_command, 4u},
  {"sendchunk", 0x3c9c720u, 0x3c9a5d0u, F_sendchunk, 3u},
  {"set_advisor_voice_type_command", 0x22c2a30u, 0x22b0a40u, F_set_advisor_voice_type_command, 2u},
  {"set_ai_robot_settings_command", 0x22c0a00u, 0x22adad0u, F_set_ai_robot_settings_command, 4u},
  {"set_astral_rift_event_effects_command", 0x431a4d0u, 0x431a280u, F_set_astral_rift_event_effects_command, 2u},
  {"set_automated_development_command", 0x22d4e80u, 0x22cf040u, F_set_automated_development_command, 4u},
  {"set_automated_development_settings_command", 0x22d4ec0u, 0x22cf5e0u, F_set_automated_development_settings_command, 6u},
  {"set_colony_type_command", 0x22d4e30u, 0x22cebf0u, F_set_colony_type_command, 3u},
  {"set_control_group_command", 0x22bd630u, 0x22a8700u, F_set_control_group_command, 3u},
  {"set_council_agenda_command", 0x22bdb10u, 0x22a9e00u, F_set_council_agenda_command, 2u},
  {"set_country_flag_command", 0x22c5db0u, 0x22b3f20u, F_set_country_flag_command, 4u},
  {"set_current_focus_priority", 0x431e160u, 0x431dd10u, F_set_current_focus_priority, 2u},
  {"set_default_species_command", 0x22c7a90u, 0x22b5130u, F_set_default_species_command, 2u},
  {"set_default_species_right_command", 0x1ab8640u, 0x22b01b0u, F_set_default_species_right_command, 2u},
  {"set_dlcs", 0x2698480u, 0x2697cf0u, F_set_dlcs, 1u},
  {"set_espionage_operation_auto_accept_event_command", 0x4323e70u, 0x4323880u, F_set_espionage_operation_auto_accept_event_command, 3u},
  {"set_favorite_job_command", 0x22d51b0u, 0x22d1900u, F_set_favorite_job_command, 3u},
  {"set_first_contact_event_expired_command", 0x22c2c30u, 0x22b20c0u, F_set_first_contact_event_expired_command, 3u},
  {"set_fleet_automation_default_command", 0x22f24d0u, 0x22ea970u, F_set_fleet_automation_default_command, 2u},
  {"set_fleet_ground_support_stance_command", 0x22ef8a0u, 0x22d9d00u, F_set_fleet_ground_support_stance_command, 2u},
  {"set_force_evasive_pathfinding_command", 0x22f2380u, 0x22e9b80u, F_set_force_evasive_pathfinding_command, 2u},
  {"set_home_base_command", 0x22f1e80u, 0x22e6cb0u, F_set_home_base_command, 4u},
  {"set_host_language", 0x1cbaea0u, 0x2696950u, F_set_host_language, 1u},
  {"set_leader_to_be_killed", 0x4327fa0u, 0x4327730u, F_set_leader_to_be_killed, 2u},
  {"set_observed_country", 0x2698540u, 0x2696aa0u, F_set_observed_country, 2u},
  {"set_operation_event_expired_command", 0x4323e00u, 0x4323600u, F_set_operation_event_expired_command, 4u},
  {"set_password_lobby_coop_group_command", 0x26e15f0u, 0x26e0650u, F_set_password_lobby_coop_group_command, 1u},
  {"set_pending_colony_designation_command", 0x22ef5f0u, 0x22d8760u, F_set_pending_colony_designation_command, 3u},
  {"set_planets_display_order_command", 0x22c5a90u, 0x22b3d90u, F_set_planets_display_order_command, 2u},
  {"set_sector_name_command", 0x26e34f0u, 0x26e1700u, F_set_sector_name_command, 3u},
  {"set_ship_design_command", 0x22f1e20u, 0x22e68d0u, F_set_ship_design_command, 2u},
  {"set_ship_design_upgrade_command", 0x22f1dc0u, 0x22e66c0u, F_set_ship_design_upgrade_command, 2u},
  {"set_site_event_expired_command", 0x22c2bc0u, 0x22b1de0u, F_set_site_event_expired_command, 3u},
  {"set_situation_approach_command", 0x22c5e60u, 0x22b4250u, F_set_situation_approach_command, 2u},
  {"set_species_right_command", 0x22c28b0u, 0x22afcf0u, F_set_species_right_command, 4u},
  {"set_stale_war_command", 0x22beb20u, 0x22ac0e0u, F_set_stale_war_command, 2u},
  {"set_startup_design_for_human", 0x2698200u, 0x2694bc0u, F_set_startup_design_for_human, 2u},
  {"set_waystation_network_name_command", 0x4331a60u, 0x43314a0u, F_set_waystation_network_name_command, 3u},
  {"setrandom", 0x2698030u, 0x2692ae0u, F_setrandom, 2u},
  {"shroud_delve", 0x432ecd0u, 0x432e290u, F_shroud_delve, 1u},
  {"spawn_cosmic_storm_command", 0x431d530u, 0x431cb90u, F_spawn_cosmic_storm_command, 3u},
  {"split_fleet_template_command", 0x22f1c80u, 0x22e5b20u, F_split_fleet_template_command, 2u},
  {"start_terraformation", 0x22d4f20u, 0x22cfb20u, F_start_terraformation, 3u},
  {"start_terraformation_2", 0x22d4f20u, 0x22cfb20u, F_start_terraformation_2, 3u},
  {"starttransfer", 0x3c9c6a0u, 0x3c99d90u, F_starttransfer, 5u},
  {"station_upgrade_design_command", 0x22ef440u, 0x22d6ba0u, F_station_upgrade_design_command, 1u},
  {"support_election_candidate_command", 0x22bd9d0u, 0x22a8be0u, F_support_election_candidate_command, 2u},
  {"support_proposed_resolution_command", 0x26dde70u, 0x26d8fd0u, F_support_proposed_resolution_command, 3u},
  {"survey_planet_order", 0x22ef640u, 0x22d9340u, F_survey_planet_order, 5u},
  {"sustain_cosmic_storm_command", 0x22f2290u, 0x22e9060u, F_sustain_cosmic_storm_command, 4u},
  {"switch_fleet_stance_command", 0x22f1670u, 0x22dfb20u, F_switch_fleet_stance_command, 2u},
  {"switch_mission_command", 0x22f1a10u, 0x22e27d0u, F_switch_mission_command, 2u},
  {"switch_space_fauna_growth_stance_command", 0x22f16b0u, 0x22dfcf0u, F_switch_space_fauna_growth_stance_command, 2u},
  {"sync_lobby_coop_groups_command", 0x26e1440u, 0x26e00c0u, F_sync_lobby_coop_groups_command, 1u},
  {"sync_player_respond_command", 0x26980e0u, 0x2694150u, nullptr, 0u},
  {"sync_players_request_command", 0x269ae20u, 0x26942f0u, nullptr, 0u},
  {"terraform_fleet_command", 0x22f23d0u, 0x22e9e60u, F_terraform_fleet_command, 3u},
  {"tick", 0x1caf470u, 0x20c8c90u, F_tick, 2u},
  {"toggle_auto_expand_sector_command", 0x26e35e0u, 0x26e22e0u, F_toggle_auto_expand_sector_command, 2u},
  {"toggle_building_enabled_command", 0x22d4f90u, 0x22d0120u, F_toggle_building_enabled_command, 3u},
  {"toggle_deploy_in_orbit_command", 0x22d5090u, 0x22d0f70u, F_toggle_deploy_in_orbit_command, 2u},
  {"toggle_include_in_army_builder_command", 0x22d50d0u, 0x22d1110u, F_toggle_include_in_army_builder_command, 2u},
  {"toggle_restricted_system_command", 0x1ab8000u, 0x22ad620u, F_toggle_restricted_system_command, 3u},
  {"track_all_situations_command", 0x22bcd70u, 0x22a4bb0u, F_track_all_situations_command, 2u},
  {"track_mission_command", 0x3218260u, 0x32182c0u, F_track_mission_command, 3u},
  {"unlock_council_position_command", 0x22bd480u, 0x22a7190u, F_unlock_council_position_command, 2u},
  {"unlock_exhibit", 0x1c6e7d0u, 0x22ca4b0u, F_unlock_exhibit, 3u},
  {"update_auto_buy_settings", 0x22cc340u, 0x22cba20u, F_update_auto_buy_settings, 2u},
  {"update_auto_culling_settings", 0x22cc2f0u, 0x22cb860u, F_update_auto_culling_settings, 3u},
  {"update_gui_presence_command", 0x1cc2120u, 0x1cbe1a0u, F_update_gui_presence_command, 2u},
  {"update_monthly_trade_command", 0x432c5c0u, 0x4329350u, F_update_monthly_trade_command, 1u},
  {"update_species_mod_template_command", 0x278bce0u, 0x431e8c0u, F_update_species_mod_template_command, 3u},
  {"update_tutorial_level_command", 0x2698400u, 0x2695f70u, F_update_tutorial_level_command, 2u},
  {"upgrade_megastructure_command", 0x1ab8500u, 0x22af230u, F_upgrade_megastructure_command, 3u},
  {"use_bypass_command", 0x1cad830u, 0x22e4a70u, F_use_bypass_command, 4u},
  {"validate_government", 0x22bd3c0u, 0x22a6700u, F_validate_government, 2u},
  {"veto_resolution_command", 0x26ddff0u, 0x26db510u, F_veto_resolution_command, 2u},
  {"victory_condition_fulfilled", 0x2698440u, 0x2696160u, F_victory_condition_fulfilled, 1u},
  {"withdraw_proposed_resolution_command", 0x26de070u, 0x26dc030u, F_withdraw_proposed_resolution_command, 2u},
  {"writetochatbuffer", 0x3c7fc40u, 0x3c7f650u, F_writetochatbuffer, 3u},
};
static const uint32_t NSPECS = 318;

inline const Spec* find(const char* name) {
    for (uint32_t i = 0; i < NSPECS; i++) {
        if (strcmp(SPECS[i].name, name) == 0) return &SPECS[i];
    }
    return nullptr;
}
inline const Field* field(const Spec* s, const char* name) {
    if (!s) return nullptr;
    for (uint8_t i = 0; i < s->nfields; i++) {
        if (strcmp(s->fields[i].name, name) == 0) return &s->fields[i];
    }
    return nullptr;
}
}  // namespace lecmd
