# Engine API 接口一览

传输和全部操作码（`OP_*`，1–25）见 [`README.md`](README.md)。
动作请求格式为 `{"action":"<name>","params":{...}}` 或 `{"action_id":N,"params":[...]}`，
Controller 侧动作使用同一格式。

## 同步动作（97 个）

参数类型：`u32`、`i64`、`str`、`u32[]`、`str[]`。
默认状态：`QUEUED` 表示提交到引擎队列异步执行，`APPLIED` 表示命令调用后立即视为应用。

| ID | Action | Params | Default status | Description |
|---|---|---|---|---|
| 1 | `select_research` | country_id:u32, area:u32, tech_key:str | QUEUED | Select a research technology for an empire research area |
| 2 | `cancel_research` | country_id:u32, area:u32 | QUEUED | Cancel active research in an area |
| 3 | `toggle_edict` | country_id:u32, edict_key:str, enabled:u32 | APPLIED | Enable or disable an edict |
| 4 | `set_council_agenda` | country_id:u32, agenda_key:str | QUEUED | Set the active council agenda |
| 5 | `activate_relic` | country_id:u32, relic_key:str | APPLIED | Activate a relic |
| 6 | `hire_leader` | country_id:u32, candidate_id:u32 | APPLIED | Hire leader |
| 7 | `dismiss_leader` | country_id:u32, leader_id:u32 | APPLIED | Dismiss leader |
| 8 | `assign_leader` | country_id:u32, leader_id:u32, assignment_type:u32, target_id:u32 | APPLIED | Assign leader |
| 9 | `select_leader_trait` | country_id:u32, leader_id:u32, trait_key:str | APPLIED | Select leader trait |
| 10 | `set_situation_approach` | country_id:u32, situation_id:u32, approach_key:str | APPLIED | Set situation approach |
| 11 | `start_terraforming` | country_id:u32, planet_id:u32, target_class:str, link_index:i64 | QUEUED | Start terraforming |
| 12 | `cancel_terraforming` | country_id:u32, planet_id:u32 | QUEUED | Cancel terraforming |
| 13 | `ascend_colony` | country_id:u32, planet_id:u32 | APPLIED | Raise ascension tier |
| 14 | `research_anomalies` | country_id:u32, fleet_id:u32, system_id:u32, queue:u32 | QUEUED | Order anomaly research |
| 15 | `colonize` | country_id:u32, fleet_id:u32, planet_id:u32, queue:u32 | QUEUED | Order colonization |
| 16 | `land_armies` | country_id:u32, fleet_id:u32, planet_id:u32, queue:u32 | QUEUED | Order army landing |
| 17 | `claim_system` | country_id:u32, system_id:u32, remove:u32, count:i64 | APPLIED | Add/remove system claim |
| 18 | `delete_ship_design` | country_id:u32, design_id:u32 | APPLIED | Delete ship design |
| 19 | `set_job_priority` | country_id:u32, planet_id:u32, job_key:str | APPLIED | Prioritize job |
| 20 | `set_job_workforce_limit` | country_id:u32, planet_id:u32, job_key:str, limit:i64 | APPLIED | Set job workforce limit |
| 21 | `move_fleet` | country_id:u32, fleet_id:u32, system_id:u32, queue:u32 | QUEUED | Move fleet to system |
| 22 | `orbit_planet` | country_id:u32, fleet_id:u32, planet_id:u32, queue:u32 | QUEUED | Orbit fleet around planet |
| 23 | `follow_fleet` | country_id:u32, fleet_id:u32, target_fleet_id:u32, attack:u32, queue:u32 | QUEUED | Follow fleet |
| 24 | `survey` | country_id:u32, fleet_id:u32, system_id:i64, planet_id:i64, queue:u32 | QUEUED | Survey system/planet |
| 25 | `set_fleet_stance` | country_id:u32, fleet_id:u32, stance:str | APPLIED | Set fleet stance |
| 26 | `build_outpost` | country_id:u32, fleet_id:u32, system_id:u32, queue:u32 | QUEUED | Build outpost |
| 27 | `build_district` | country_id:u32, planet_id:u32, district_key:str | QUEUED | Queue district |
| 28 | `build_building` | country_id:u32, planet_id:u32, building_key:str, zone_id:i64 | QUEUED | Queue building |
| 29 | `clear_blocker` | country_id:u32, planet_id:u32, deposit_id:i64, deposit_key:str | QUEUED | Clear planet blocker |
| 30 | `recruit_planet_army` | country_id:u32, planet_id:u32, army_key:str, species_id:i64 | QUEUED | Recruit planet army |
| 31 | `demolish_district` | country_id:u32, planet_id:u32, district_key:str | QUEUED | Demolish district |
| 32 | `set_district_zone` | country_id:u32, planet_id:u32, district_id:u32, slot:i64, zone_key:str | APPLIED | Set district zone slot |
| 33 | `launch_council_agenda` | country_id:u32 | APPLIED | Launch ready council agenda |
| 34 | `market_trade` | country_id:u32, resource:str, action:str, units:i64 | APPLIED | Buy/sell resource |
| 35 | `upgrade_building` | country_id:u32, planet_id:u32, building_id:u32, upgrade_to_key:str | QUEUED | Queue building upgrade |
| 36 | `adopt_tradition` | country_id:u32, tradition_key:str | APPLIED | Adopt tradition |
| 37 | `fleet_mia` | country_id:u32, fleet_ids:u32[], type:str | QUEUED | Send fleets MIA |
| 38 | `cancel_fleet_orders` | country_id:u32, fleet_ids:u32[] | QUEUED | Cancel fleet orders |
| 39 | `upgrade_fleet` | country_id:u32, fleet_id:u32, starbase_id:i64 | QUEUED | Upgrade fleet |
| 40 | `reinforce_fleet` | country_id:u32, fleet_id:u32 | QUEUED | Reinforce fleet |
| 41 | `disband_planet_army` | country_id:u32, planet_id:u32, army_id:u32 | APPLIED | Disband planet army |
| 42 | `embark_all_armies` | country_id:u32, planet_id:u32 | QUEUED | Embark all assault armies |
| 43 | `change_civics` | country_id:u32, add:str, remove:str | APPLIED | Change government civics |
| 44 | `set_species_rights` | country_id:u32, species_id:u32, category:str, right_value:str | APPLIED | Change species rights |
| 45 | `create_species_template` | country_id:u32, base_species_id:u32, name:str, traits:str | APPLIED | Create species template |
| 46 | `modify_species_template` | country_id:u32, template_species_id:u32, name:str, traits:str | APPLIED | Modify species template |
| 47 | `delete_species_template` | country_id:u32, species_id:u32 | APPLIED | Delete species template |
| 48 | `apply_species_template` | country_id:u32, template_species_id:u32, colony_ids:str | APPLIED | Apply species template to colonies |
| 49 | `set_monthly_trade` | country_id:u32, resource:str, action:str, amount:i64, price_limit:i64, cancel:u32, order_id:i64 | QUEUED | Create/remove monthly trade order |
| 50 | `enact_planetary_decision` | country_id:u32, planet_id:u32, decision_key:str | APPLIED | Enact planetary decision |
| 51 | `set_planet_army_settings` | country_id:u32, planet_id:u32, deploy_in_orbit:i64, include_in_builder:i64 | APPLIED | Toggle planet army settings |
| 52 | `cancel_construction` | country_id:u32, item_id:u32 | QUEUED | Cancel construction queue item |
| 53 | `collect_data` | country_id:u32, fleet_id:u32, project_id:i64, system_id:i64, queue:u32 | QUEUED | Order special project research |
| 54 | `excavate_site` | country_id:u32, fleet_id:u32, site_id:u32, queue:u32 | QUEUED | Order archaeological excavation |
| 55 | `explore_bypass` | country_id:u32, fleet_id:u32, bypass_id:u32, queue:u32 | QUEUED | Explore bypass |
| 56 | `use_bypass` | country_id:u32, fleet_id:u32, bypass_id:u32, to_system_id:u32, queue:u32 | QUEUED | Use bypass to system |
| 57 | `upgrade_megastructure` | country_id:u32, megastructure_id:u32, type_key:str | QUEUED | Upgrade megastructure |
| 58 | `build_megastructure` | country_id:u32, fleet_id:u32, type_key:str, planet_id:i64, system_id:i64, toward_system_id:i64, queue:u32 | QUEUED | Build megastructure |
| 59 | `build_ship` | country_id:u32, design_id:u32, starbase_id:i64, system_id:i64, count:u32, species_id:i64 | QUEUED | Queue ship construction |
| 60 | `create_ship_design` | country_id:u32, ship_size:str, name:str, slots:str, cores:str | APPLIED | Create ship design |
| 61 | `update_ship_design` | country_id:u32, design_id:u32, name:str, slots:str, cores:str | APPLIED | Update ship design |
| 62 | `set_fleet_template_quota` | country_id:u32, fleet_id:u32, design_id:u32, target_quota:u32 | APPLIED | Set fleet template quota |
| 63 | `resolve_event` | window_id:u32, option_index:u32 | APPLIED | Resolve active event window |
| 64 | `open_notification` | index:u32 | APPLIED | Click notification by queue index |
| 65 | `open_alert` | alert_id:u32 | APPLIED | Click alert banner by id |
| 66 | `set_colony_designation` | country_id:u32, planet_id:u32, designation_key:str | APPLIED | Set colony designation |
| 67 | `set_policy` | country_id:u32, policy_key:str, option_key:str | APPLIED | Set empire policy |
| 68 | `resettle_population` | country_id:u32, pop_id:u32, target_planet_id:u32 | APPLIED | Resettle pop group to another colony |
| 69 | `research_anomaly` | country_id:u32, fleet_id:u32, planet_id:u32, queue:u32 | QUEUED | Order anomaly research at a planet |
| 70 | `research_special_project` | country_id:u32, project_id:i64 | QUEUED | Research a country special project |
| 71 | `fly_fleet_to_coordinates` | country_id:u32, fleet_id:u32, system_id:u32, x:i64, y:i64, queue:u32, queue_to_front:u32 | QUEUED | Move fleet to system coordinates |
| 72 | `merge_fleets` | country_id:u32, fleet_ids:u32[], mia_reinforce:u32, cancel_orders:u32 | QUEUED | Merge fleets into one |
| 73 | `set_fleet_ground_support_stance` | country_id:u32, fleet_id:u32, stance_key:str | APPLIED | Set fleet ground support (bombardment) stance |
| 74 | `hire_and_assign_leader` | country_id:u32, leader_id:u32, assignment_type:u32, target_id:u32, reset_cooldown:u32 | APPLIED | Hire and assign a leader |
| 75 | `activate_ascension_perk` | country_id:u32, perk_key:str | APPLIED | Activate an ascension perk |
| 76 | `return_fleet` | country_id:u32, fleet_ids:u32[], queue:u32 | QUEUED | Order fleets to return to a friendly base |
| 77 | `downgrade_building` | country_id:u32, planet_id:u32, building_id:u32 | APPLIED | Downgrade colony building |
| 78 | `destroy_building` | country_id:u32, planet_id:u32, building_id:u32 | APPLIED | Destroy colony building |
| 79 | `toggle_building_enabled` | country_id:u32, planet_id:u32, building_id:u32 | APPLIED | Toggle colony building enabled state |
| 80 | `set_job_automated_workforce_limit` | country_id:u32, planet_id:u32, job_key:str, limit:i64 | APPLIED | Set job automated workforce limit |
| 81 | `set_job_favorite` | country_id:u32, planet_id:u32, job_key:str, enabled:u32 | APPLIED | Explicitly prioritize or clear a colony job |
| 82 | `assign_governor` | country_id:u32, planet_id:u32, leader_id:u32 | APPLIED | Assign a governor to a colony |
| 83 | `create_fleet` | country_id:u32, ship_id:u32 | APPLIED | Create a new fleet from one ship (`CCreateFleetCommand`) |
| 84 | `move_ships_to_fleet` | country_id:u32, fleet_id:u32, ship_ids:u32[], name:str | APPLIED | Move ships into an existing fleet (`CMoveShipsToFleetCommand`) |
| 85 | `split_fleet` | country_id:u32, fleet_id:u32, ship_ids:u32[], name:str | APPLIED | Split ships off into a new fleet (create + move) |
| 86 | `fleet_jump_drive` | country_id:u32, fleet_id:u32, system_id:u32, queue:u32 | QUEUED | Jump a fleet to a system (`CJumpDriveFleetOrder`; engine checks drive, cooldown, range) |
| 87 | `fleet_emergency_ftl` | country_id:u32, fleet_id:u32 | APPLIED | Force a fighting fleet out with emergency FTL (`CFleetCombatEmergencyFTLCommand`) |
| 88 | `fleet_set_cloaking` | country_id:u32, fleet_id:u32, enabled:u32 | APPLIED | Toggle fleet cloaking (`CActivateFleetCloakingCommand` / `CDeactivateFleetCloakingCommand`) |
| 89 | `build_mining_station` | country_id:u32, fleet_id:u32, planet_id:u32, queue:u32 | QUEUED | Build a mining station on a planet deposit (`CFleetBuildOrbitalStationCommand`, class 5) |
| 90 | `build_research_station` | country_id:u32, fleet_id:u32, planet_id:u32, queue:u32 | QUEUED | Build a research station on a planet deposit (`CFleetBuildOrbitalStationCommand`, class 6) |
| 91 | `leave_archaeological_site` | country_id:u32, site_id:u32 | APPLIED | Clear the excavator from an archaeological site (`CLeaveArchaeologicalSiteCommand`) |
| 92 | `explore_astral_rift` | country_id:u32, fleet_id:u32, rift_id:u32, queue:u32 | QUEUED | Explore an astral rift (`CExploreAstralRiftFleetOrderCommand`) |
| 93 | `cancel_research_special_project` | country_id:u32, project_id:i64 | APPLIED | Cancel research on a country special project (`CCancelResearchSpecialProjectCommand`) |
| 94 | `dismantle_megastructure` | country_id:u32, megastructure_id:u32 | QUEUED | Start dismantling a megastructure (`CDismantleMegastructureCommand`) |
| 95 | `abort_dismantle_megastructure` | country_id:u32, megastructure_id:u32 | QUEUED | Abort dismantling a megastructure (`CAbortDismantleMegastructureCommand`) |
| 96 | `overclock_megastructure` | country_id:u32, megastructure_id:u32, overclock_key:str | APPLIED | Switch a megastructure to an overclock type (`CCountryOverclockMegaStructureCommand`) |
| 97 | `megastructure_scripted_action` | country_id:u32, megastructure_id:u32, action_key:str, target_type:u32, target_id:u32 | APPLIED | Launch a megastructure scripted action (`CLaunchMegastructureScriptedActionCommand`) |

## 内部 C ABI

`include/le_bridge_api.h`：

- `le_bridge_install_hook`、`le_bridge_mem_read`、`le_bridge_mem_write`
- `le_bridge_base`、`le_bridge_idler`、`le_bridge_player_country`
- `le_bridge_invoke`
- `le_bridge_cmd_new`、`le_bridge_cmd_set`、`le_bridge_cmd_setstr`、`le_bridge_cmd_valid`、`le_bridge_cmd_post`、`le_bridge_cmd_free`、`le_bridge_cmd_ptr`
- `le_bridge_alloc`
- `le_bridge_blockexts_clear`
- `le_bridge_frame_counter_init`、`le_bridge_frame_available`、`le_bridge_frame_tick`、`le_bridge_wait_frames`

## 类型与客户端

- 线协议与操作码常量：`include/engine/protocol.hpp`
- 动作与结果类型：`include/engine/actions.hpp`
- Controller/Observation/轨迹 JSON：`include/engine/controller.hpp`
- Python 客户端：`../rl/engine_client.py`
