// Aggregates all action modules and attaches per-action policy metadata
// (default status, dirty scopes, delayed-task references, entity changes).
#include "engine/actions.hpp"

#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace le {

void register_research_actions(ActionRegistry& reg);
void register_leader_actions(ActionRegistry& reg);
void register_planet_actions(ActionRegistry& reg);
void register_fleet_actions(ActionRegistry& reg);
void register_ship_actions(ActionRegistry& reg);
void register_galaxy_actions(ActionRegistry& reg);
void register_event_actions(ActionRegistry& reg);
void register_colony_policy_actions(ActionRegistry& reg);
void register_colony_actions(ActionRegistry& reg);
void register_extra_actions(ActionRegistry& reg);
void register_diplomacy_actions(ActionRegistry& reg);
void register_governance_actions(ActionRegistry& reg);
void register_fleet_extra_actions(ActionRegistry& reg);
void register_starbase_actions(ActionRegistry& reg);
void register_sector_actions(ActionRegistry& reg);
void register_naming_actions(ActionRegistry& reg);
void register_species_collection_actions(ActionRegistry& reg);

namespace {

uint32_t U(const std::vector<Param>& ps, size_t i) {
    uint32_t v = 0;
    if (!param_u32(ps, i, v)) return INVALID_ID;
    return v;
}
int64_t I(const std::vector<Param>& ps, size_t i) {
    int64_t v = -1;
    param_i64(ps, i, v);
    return v;
}
std::string S(const std::vector<Param>& ps, size_t i) {
    std::string s;
    param_str(ps, i, s);
    return s;
}
uint32_t IdI64(int64_t v) {
    return (v < 0 || v >= 0xFFFFFF) ? INVALID_ID : (uint32_t)v;
}

void Task(ActionResult& r, TaskKind kind, uint32_t owner, uint32_t target = INVALID_ID,
          uint32_t slot = INVALID_ID, const std::string& key = std::string()) {
    TaskRef t;
    t.kind = kind;
    t.owner_id = owner;
    t.target_id = target;
    t.slot = slot;
    t.key = key;
    r.add_task(t);
}

void Dirty(ActionResult& r, uint32_t scope, uint32_t id = INVALID_ID) { r.add_dirty(scope, id); }

void install_policies(ActionRegistry& reg) {
    // Event/notification/alert actions are not country-scoped.
    for (uint32_t id = 63; id <= 65; id++) {
        if (ActionDef* d = reg.find_mut(id)) {
            d->country_param = 0xFF;
            d->ai_queue_compatible = false;
            d->ai_incompatible_reason =
                "player UI/event window interaction; requires local UI context (sync/MCP only)";
        }
    }
    if (ActionDef* d = reg.find_mut(62)) {
        d->ai_queue_compatible = false;
        d->ai_incompatible_reason =
            "direct fleet-template memory mutation without an engine command/queue validation";
    }

    auto set = [&](uint32_t id, ActionStatus st, std::vector<DirtyRef> dirty,
                   TaskDescriber desc) {
        ActionDef* d = reg.find_mut(id);
        if (!d) return;
        d->default_status = st;
        d->dirty_defaults = std::move(dirty);
        d->describe = std::move(desc);
    };

    // ---- research / empire --------------------------------------------------
    set(1, STATUS_QUEUED, {{DIRTY_RESEARCH, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), area = U(ps, 1);
            Dirty(r, DIRTY_RESEARCH, cid);
            Dirty(r, DIRTY_TASKS, cid);
            Task(r, TASK_RESEARCH, cid, INVALID_ID, area, S(ps, 2));
        });
    set(2, STATUS_QUEUED, {{DIRTY_RESEARCH, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_RESEARCH, cid);
            Dirty(r, DIRTY_TASKS, cid);
            Task(r, TASK_RESEARCH, cid, INVALID_ID, U(ps, 1));
        });
    set(3, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}}, nullptr);
    set(4, STATUS_QUEUED, {{DIRTY_COUNTRIES, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_COUNTRIES, cid);
            Dirty(r, DIRTY_TASKS, cid);
            Task(r, TASK_AGENDA, cid, INVALID_ID, INVALID_ID, S(ps, 1));
        });
    set(5, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}}, nullptr);
    set(6, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}, {DIRTY_LEADERS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            Dirty(r, DIRTY_COUNTRIES, U(ps, 0));
        });
    set(7, STATUS_APPLIED, {{DIRTY_LEADERS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t lid = U(ps, 1);
            Dirty(r, DIRTY_LEADERS, lid);
            r.add_entity(ENTITY_LEADER, lid, ENTITY_REMOVED);
        });
    set(8, STATUS_APPLIED, {{DIRTY_LEADERS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t lid = U(ps, 1);
            Dirty(r, DIRTY_LEADERS, lid);
            r.add_entity(ENTITY_LEADER, lid, ENTITY_UPDATED);
        });
    set(9, STATUS_APPLIED, {{DIRTY_LEADERS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t lid = U(ps, 1);
            Dirty(r, DIRTY_LEADERS, lid);
            r.add_entity(ENTITY_LEADER, lid, ENTITY_UPDATED);
        });
    set(10, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            r.add_entity(ENTITY_SITUATION, U(ps, 1), ENTITY_UPDATED);
        });
    set(33, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_COUNTRIES, cid);
            Dirty(r, DIRTY_TASKS, cid);
        });
    set(34, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_COUNTRIES, cid);
            Dirty(r, DIRTY_DIPLOMACY, INVALID_ID);
        });
    set(36, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}}, nullptr);
    set(43, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_COUNTRIES, cid);
            Dirty(r, DIRTY_LEADERS, INVALID_ID);
        });
    set(44, STATUS_APPLIED, {{DIRTY_SPECIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t sid = U(ps, 1);
            Dirty(r, DIRTY_SPECIES, sid);
            r.add_entity(ENTITY_SPECIES, sid, ENTITY_UPDATED);
        });
    set(45, STATUS_APPLIED, {{DIRTY_SPECIES, INVALID_ID}}, nullptr);
    set(46, STATUS_APPLIED, {{DIRTY_SPECIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t sid = U(ps, 1);
            Dirty(r, DIRTY_SPECIES, sid);
            r.add_entity(ENTITY_SPECIES, sid, ENTITY_UPDATED);
        });
    set(47, STATUS_APPLIED, {{DIRTY_SPECIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t sid = U(ps, 1);
            Dirty(r, DIRTY_SPECIES, sid);
            r.add_entity(ENTITY_SPECIES, sid, ENTITY_REMOVED);
        });
    set(48, STATUS_APPLIED, {{DIRTY_SPECIES, INVALID_ID}, {DIRTY_PLANETS, INVALID_ID}},
        nullptr);
    set(49, STATUS_QUEUED, {{DIRTY_TASKS, INVALID_ID}, {DIRTY_DIPLOMACY, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_TASKS, cid);
            Dirty(r, DIRTY_COUNTRIES, cid);
            Task(r, TASK_MONTHLY_TRADE, cid, INVALID_ID, INVALID_ID, S(ps, 1));
        });
    set(50, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_DECISIONS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Task(r, TASK_DECISION, U(ps, 0), pid, INVALID_ID, S(ps, 2));
        });

    // ---- planets / construction --------------------------------------------
    set(11, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_TERRAFORMING, cid, pid, INVALID_ID, S(ps, 2));
        });
    set(12, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_TERRAFORMING, cid, pid);
        });
    set(13, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            r.add_entity(ENTITY_PLANET, pid, ENTITY_UPDATED);
        });
    set(19, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            Dirty(r, DIRTY_PLANETS, U(ps, 1));
        });
    set(20, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            Dirty(r, DIRTY_PLANETS, U(ps, 1));
        });
    set(27, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_DISTRICT, U(ps, 0), pid, INVALID_ID, S(ps, 2));
        });
    set(28, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_BUILDING, U(ps, 0), pid, INVALID_ID, S(ps, 2));
        });
    set(29, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_CLEAR_BLOCKER, U(ps, 0), pid, INVALID_ID, S(ps, 3));
        });
    set(30, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_ARMIES, INVALID_ID},
                            {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_ARMY_RECRUIT, pid, pid, INVALID_ID, S(ps, 2));
        });
    set(31, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_DISTRICT, U(ps, 0), pid, INVALID_ID, S(ps, 2));
        });
    set(32, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
        });
    set(35, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_BUILDING_UPGRADE, U(ps, 0), pid, INVALID_ID, S(ps, 3));
        });
    set(41, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_ARMIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1), aid = U(ps, 2);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_ARMIES, aid);
            r.add_entity(ENTITY_ARMY, aid, ENTITY_REMOVED);
        });
    set(42, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_ARMIES, INVALID_ID},
                            {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, pid);
            Task(r, TASK_FLEET_ORDER, INVALID_ID, pid, INVALID_ID, "embark");
        });
    set(51, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            Dirty(r, DIRTY_PLANETS, U(ps, 1));
        });
    set(52, STATUS_QUEUED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t item = U(ps, 1);
            Task(r, TASK_BUILDING, INVALID_ID, item);
        });

    // ---- fleets / systems ---------------------------------------------------
    set(14, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), sid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Dirty(r, DIRTY_SYSTEMS, sid);
            Task(r, TASK_ANOMALY_RESEARCH, fid, sid, U(ps, 3));
        });
    set(15, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_PLANETS, INVALID_ID},
                            {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), pid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_COLONIZATION, fid, pid, U(ps, 3));
        });
    set(16, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_PLANETS, INVALID_ID},
                            {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), pid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, pid, U(ps, 3), "land_armies");
        });
    set(17, STATUS_APPLIED, {{DIRTY_SYSTEMS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t sid = U(ps, 1);
            Dirty(r, DIRTY_SYSTEMS, sid);
            r.add_entity(ENTITY_SYSTEM, sid, ENTITY_UPDATED);
        });
    set(21, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), sid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, sid, U(ps, 3), "move");
        });
    set(22, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), pid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, pid, U(ps, 3), "orbit");
        });
    set(23, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), tfid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, tfid, U(ps, 4), "follow");
        });
    set(24, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            uint32_t target = IdI64(I(ps, 2));
            if (target == INVALID_ID) target = IdI64(I(ps, 3));
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, target, U(ps, 4), "survey");
        });
    set(25, STATUS_APPLIED, {{DIRTY_FLEETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            r.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
        });
    set(26, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_SYSTEMS, INVALID_ID},
                            {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), sid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_SYSTEMS, sid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, sid, U(ps, 3), "build_outpost");
        });
    set(37, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            std::vector<std::string> none;
            (void)none;
            uint32_t fid0 = INVALID_ID;
            if (ps.size() > 1 && ps[1].type == 3) {
                for (size_t k = 0; k + 4 <= ps[1].data.size(); k += 4) {
                    uint32_t v = 0;
                    memcpy(&v, ps[1].data.data() + k, 4);
                    if (k == 0) fid0 = v;
                    Task(r, TASK_FLEET_ORDER, v, INVALID_ID, INVALID_ID, S(ps, 2));
                }
            }
            if (fid0 != INVALID_ID) Dirty(r, DIRTY_FLEETS, fid0);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
        });
    set(38, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            if (ps.size() > 1 && ps[1].type == 3) {
                for (size_t k = 0; k + 4 <= ps[1].data.size(); k += 4) {
                    uint32_t v = 0;
                    memcpy(&v, ps[1].data.data() + k, 4);
                    Task(r, TASK_FLEET_ORDER, v, INVALID_ID, INVALID_ID, "cancel");
                }
            }
            Dirty(r, DIRTY_TASKS, INVALID_ID);
        });
    set(39, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, INVALID_ID, INVALID_ID, "upgrade");
        });
    set(40, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, INVALID_ID, INVALID_ID, "reinforce");
        });
    set(53, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_SPECIAL_PROJECT, fid, IdI64(I(ps, 2)), U(ps, 4), "collect_data");
        });
    set(54, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), site = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_EXCAVATION, fid, site, U(ps, 3));
        });
    set(55, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), bpid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, bpid, U(ps, 3), "explore_bypass");
        });
    set(56, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), sid = U(ps, 3);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, fid, sid, U(ps, 4), "use_bypass");
        });

    // ---- galaxy / megastructures -------------------------------------------
    set(57, STATUS_QUEUED, {{DIRTY_MEGASTRUCTURES, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t mid = U(ps, 1);
            Dirty(r, DIRTY_MEGASTRUCTURES, mid);
            Dirty(r, DIRTY_TASKS, mid);
            Task(r, TASK_MEGASTRUCTURE, U(ps, 0), mid, INVALID_ID, S(ps, 2));
            r.add_entity(ENTITY_MEGASTRUCTURE, mid, ENTITY_UPDATED);
        });
    set(58, STATUS_QUEUED, {{DIRTY_MEGASTRUCTURES, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            uint32_t target = IdI64(I(ps, 3));
            if (target == INVALID_ID) target = IdI64(I(ps, 4));
            if (target == INVALID_ID) target = IdI64(I(ps, 5));
            Dirty(r, DIRTY_MEGASTRUCTURES, INVALID_ID);
            Dirty(r, DIRTY_TASKS, cid);
            Task(r, TASK_MEGASTRUCTURE, cid, target, U(ps, 6), S(ps, 2));
        });

    // ---- ships / designs ----------------------------------------------------
    set(18, STATUS_APPLIED, {{DIRTY_SHIP_DESIGNS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t did = U(ps, 1);
            Dirty(r, DIRTY_SHIP_DESIGNS, did);
            r.add_entity(ENTITY_SHIP_DESIGN, did, ENTITY_REMOVED);
        });
    set(59, STATUS_QUEUED, {{DIRTY_TASKS, INVALID_ID}, {DIRTY_FLEETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), did = U(ps, 1);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            Dirty(r, DIRTY_FLEETS, INVALID_ID);
            Task(r, TASK_SHIP_BUILD, cid, did, INVALID_ID, std::to_string(did));
        });
    set(60, STATUS_APPLIED, {{DIRTY_SHIP_DESIGNS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_SHIP_DESIGNS, cid);
            Dirty(r, DIRTY_COUNTRIES, cid);
        });
    set(61, STATUS_APPLIED, {{DIRTY_SHIP_DESIGNS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), did = U(ps, 1);
            Dirty(r, DIRTY_SHIP_DESIGNS, did);
            r.add_entity(ENTITY_SHIP_DESIGN, did, ENTITY_UPDATED);
            (void)cid;
        });
    set(62, STATUS_APPLIED, {{DIRTY_FLEETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            r.add_entity(ENTITY_FLEET_TEMPLATE, fid, ENTITY_UPDATED);
        });

    // ---- events -------------------------------------------------------------
    set(63, STATUS_APPLIED, {{DIRTY_EVENTS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            Dirty(r, DIRTY_EVENTS, U(ps, 0));
            Task(r, TASK_EVENT, INVALID_ID, U(ps, 0), U(ps, 1));
        });
    set(64, STATUS_APPLIED, {{DIRTY_EVENTS, INVALID_ID}}, nullptr);
    set(65, STATUS_APPLIED, {{DIRTY_EVENTS, INVALID_ID}}, nullptr);
    set(66, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1);
            Dirty(r, DIRTY_PLANETS, pid);
            r.add_entity(ENTITY_PLANET, pid, ENTITY_UPDATED);
        });
    set(67, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            Dirty(r, DIRTY_COUNTRIES, U(ps, 0));
        });
    set(68, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_COUNTRIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 2);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_COUNTRIES, U(ps, 0));
            r.add_entity(ENTITY_PLANET, pid, ENTITY_UPDATED);
        });
    set(69, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), fid = U(ps, 1), pid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_ANOMALY_RESEARCH, cid, pid, fid);
        });
    set(70, STATUS_QUEUED, {{DIRTY_RESEARCH, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            uint32_t project = IdI64(I(ps, 1));
            Dirty(r, DIRTY_RESEARCH, cid);
            Dirty(r, DIRTY_TASKS, cid);
            Task(r, TASK_SPECIAL_PROJECT, cid, project);
        });
    set(71, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), fid = U(ps, 1), sid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, cid, sid, fid, "fly_to_coordinates");
        });
    set(72, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_FLEETS, INVALID_ID);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            Task(r, TASK_FLEET_ORDER, cid, INVALID_ID, INVALID_ID, "merge_fleets");
        });
    set(73, STATUS_APPLIED, {{DIRTY_FLEETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            r.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
        });
    set(74, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}, {DIRTY_LEADERS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0), lid = U(ps, 1);
            Dirty(r, DIRTY_COUNTRIES, cid);
            Dirty(r, DIRTY_LEADERS, lid);
            r.add_entity(ENTITY_LEADER, lid, ENTITY_UPDATED);
        });
    set(75, STATUS_APPLIED, {{DIRTY_COUNTRIES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            Dirty(r, DIRTY_COUNTRIES, U(ps, 0));
        });
    set(76, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_FLEETS, INVALID_ID);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            Task(r, TASK_FLEET_ORDER, cid, INVALID_ID, INVALID_ID, "return_fleet");
        });
    set(83, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_FLEETS, INVALID_ID);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            r.add_entity(ENTITY_COUNTRY, cid, ENTITY_UPDATED);
        });
    set(84, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            r.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
        });
    set(85, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            r.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
        });
    set(86, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            Task(r, TASK_FLEET_ORDER, U(ps, 0), fid, INVALID_ID, "fleet_jump_drive");
            r.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
        });
    set(87, STATUS_APPLIED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, INVALID_ID);
            Task(r, TASK_FLEET_ORDER, U(ps, 0), fid, INVALID_ID, "fleet_emergency_ftl");
            r.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
        });
    set(88, STATUS_APPLIED, {{DIRTY_FLEETS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1);
            Dirty(r, DIRTY_FLEETS, fid);
            r.add_entity(ENTITY_FLEET, fid, ENTITY_UPDATED);
        });
    for (uint32_t id = 89; id <= 90; id++) {
        set(id, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
            [id](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
                uint32_t fid = U(ps, 1), pid = U(ps, 2);
                Dirty(r, DIRTY_FLEETS, fid);
                Dirty(r, DIRTY_TASKS, fid);
                Dirty(r, DIRTY_PLANETS, pid);
                Task(r, TASK_FLEET_ORDER, U(ps, 0), pid, U(ps, 3),
                     id == 89 ? "build_mining_station" : "build_research_station");
            });
    }
    set(91, STATUS_APPLIED, {{DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>&, ActionResult& r) {
            Dirty(r, DIRTY_TASKS, INVALID_ID);
        });
    set(92, STATUS_QUEUED, {{DIRTY_FLEETS, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t fid = U(ps, 1), rid = U(ps, 2);
            Dirty(r, DIRTY_FLEETS, fid);
            Dirty(r, DIRTY_TASKS, fid);
            Task(r, TASK_FLEET_ORDER, U(ps, 0), rid, U(ps, 3), "explore_astral_rift");
        });
    set(93, STATUS_APPLIED, {{DIRTY_RESEARCH, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t cid = U(ps, 0);
            Dirty(r, DIRTY_RESEARCH, cid);
            Dirty(r, DIRTY_TASKS, cid);
        });
    for (uint32_t id = 94; id <= 95; id++) {
        set(id, STATUS_QUEUED, {{DIRTY_MEGASTRUCTURES, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
            [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
                uint32_t mid = U(ps, 1);
                Dirty(r, DIRTY_MEGASTRUCTURES, mid);
                Dirty(r, DIRTY_TASKS, mid);
                Task(r, TASK_MEGASTRUCTURE, U(ps, 0), mid);
                r.add_entity(ENTITY_MEGASTRUCTURE, mid, ENTITY_UPDATED);
            });
    }
    set(96, STATUS_APPLIED, {{DIRTY_MEGASTRUCTURES, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t mid = U(ps, 1);
            Dirty(r, DIRTY_MEGASTRUCTURES, mid);
            r.add_entity(ENTITY_MEGASTRUCTURE, mid, ENTITY_UPDATED);
        });
    set(97, STATUS_APPLIED, {{DIRTY_MEGASTRUCTURES, INVALID_ID}, {DIRTY_TASKS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t mid = U(ps, 1);
            Dirty(r, DIRTY_MEGASTRUCTURES, mid);
            Dirty(r, DIRTY_TASKS, mid);
            Task(r, TASK_MEGASTRUCTURE, U(ps, 0), mid);
            r.add_entity(ENTITY_MEGASTRUCTURE, mid, ENTITY_UPDATED);
        });

    // ---- colony operations --------------------------------------------------
    set(77, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}}, nullptr);
    set(78, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}}, nullptr);
    set(79, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}}, nullptr);
    set(80, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}}, nullptr);
    set(81, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}}, nullptr);
    set(82, STATUS_APPLIED, {{DIRTY_PLANETS, INVALID_ID}, {DIRTY_LEADERS, INVALID_ID}},
        [](uintptr_t, const std::vector<Param>& ps, ActionResult& r) {
            uint32_t pid = U(ps, 1), lid = U(ps, 2);
            Dirty(r, DIRTY_PLANETS, pid);
            Dirty(r, DIRTY_LEADERS, lid);
            r.add_entity(ENTITY_LEADER, lid, ENTITY_UPDATED);
        });
}

namespace {

struct ParamMeta {
    const char* semantic = "value";
    const char* provider = "";
    const char* entity = "";
    const char* depends = "";
    const char* choices = "";
    const char* default_hint = "";
    bool optional = false;
    bool auto_generated = false;
    bool has_range = false;
    int64_t min_value = 0;
    int64_t max_value = 0;
};

ParamMeta meta_for(uint32_t id, const char* n) {
    ParamMeta m;
    auto v = [&](const char* sem, const char* prov, const char* ent = "", const char* dep = "",
                 const char* ch = "", const char* def = "", bool opt = false,
                 bool autogen = false, bool range = false, int64_t mn = 0, int64_t mx = 0) {
        m.semantic = sem; m.provider = prov; m.entity = ent; m.depends = dep;
        m.choices = ch; m.default_hint = def; m.optional = opt; m.auto_generated = autogen;
        m.has_range = range; m.min_value = mn; m.max_value = mx;
        return m;
    };
    if (strcmp(n, "country_id") == 0)
        return v("subject", "controller_injected", "country", "", "", "0", false, true, true, 0, 0xFFFFFF);
    if (strcmp(n, "target_planet_id") == 0)
        return v("entity_ref", "owned_planets", "planet");
    if (strcmp(n, "pop_id") == 0)
        return v("entity_ref", "resettle_pops", "pop_group");
    if (strcmp(n, "planet_id") == 0) {
        const char* prov = (id == 15) ? "colonizable_planets" : "owned_planets";
        if (id == 69) prov = "researchable_anomalies";
        if (id == 24) return v("entity_ref", "surveyable_planets", "planet", "", "", "-1", true, false, true, -1, 0xFFFFFF);
        return v("entity_ref", prov, "planet");
    }
    if (strcmp(n, "colony_ids") == 0) return v("structured", "owned_colonies", "colony", "", "", "", false, false);
    if (strcmp(n, "fleet_id") == 0) {
        const char* prov = "owned_fleets";
        if (id == 14 || id == 24 || id == 69 || id == 92) prov = "owned_science_fleets";
        else if (id == 26 || id == 89 || id == 90) prov = "owned_construction_fleets";
        else if (id == 15) prov = "owned_colony_fleets";
        return v("entity_ref", prov, "fleet");
    }
    if (strcmp(n, "fleet_ids") == 0) return v("entity_set", "owned_fleets", "fleet");
    if (strcmp(n, "ship_ids") == 0) return v("entity_set", "owned_ships", "ship");
    if (strcmp(n, "name") == 0 && (id == 83 || id == 84 || id == 85))
        return v("text", "", "", "", "", "\"\"", true);
    if (strcmp(n, "target_fleet_id") == 0) return v("entity_ref", "visible_fleets", "fleet");
    if (strcmp(n, "system_id") == 0) {
        const char* prov = "known_systems";
        if (id == 17 || id == 26) prov = "visible_systems";
        if (id == 24 || id == 71) prov = "surveyable_systems";
        const bool opt = (id == 24 || id == 53 || id == 58 || id == 59);
        return v("entity_ref", prov, "system", "", "", opt ? "-1" : "", opt, false, true, opt ? -1 : 0, 0xFFFFFF);
    }
    if (strcmp(n, "toward_system_id") == 0)
        return v("entity_ref", "known_systems", "system", "", "", "-1", true, false, true, -1, 0xFFFFFF);
    if (strcmp(n, "to_system_id") == 0)
        return v("entity_ref", "known_systems", "system", "bypass_id");
    if (strcmp(n, "target_id") == 0)
        return v("entity_ref", "leader_assign_targets", "entity", "assignment_type", "", "-1", true);
    if (strcmp(n, "leader_id") == 0)
        return v("entity_ref", id == 74 ? "leader_pool" : "hired_leaders", "leader");
    if (strcmp(n, "candidate_id") == 0) return v("entity_ref", "leader_pool", "leader");
    if (strcmp(n, "species_id") == 0 || strcmp(n, "base_species_id") == 0 ||
        strcmp(n, "template_species_id") == 0) {
        bool opt = (id == 30 || id == 59);
        return v("entity_ref", "owned_species", "species", "", "", opt ? "-1" : "", opt, false, true,
                 opt ? -1 : 0, 0xFFFFFF);
    }
    if (strcmp(n, "design_id") == 0) {
        const char* prov = (id == 59) ? "buildable_ship_designs" : "owned_ship_designs";
        return v("entity_ref", prov, "ship_design");
    }
    if (strcmp(n, "starbase_id") == 0)
        return v("entity_ref", "owned_starbases", "starbase", "", "", "-1", true, false, true, -1, 0xFFFFFF);
    if (strcmp(n, "megastructure_id") == 0) return v("entity_ref", "owned_megastructures", "megastructure");
    if (strcmp(n, "situation_id") == 0) return v("entity_ref", "active_situations", "situation");
    if (strcmp(n, "project_id") == 0) return v("entity_ref", "available_special_projects", "special_project");
    if (strcmp(n, "site_id") == 0) return v("entity_ref", "excavatable_sites", "archaeological_site");
    if (strcmp(n, "bypass_id") == 0) return v("entity_ref", "known_bypasses", "bypass");
    if (strcmp(n, "deposit_id") == 0) return v("entity_ref", "clearable_blockers", "deposit", "planet_id");
    if (strcmp(n, "district_id") == 0) return v("entity_ref", "owned_districts", "district", "planet_id");
    if (strcmp(n, "building_id") == 0) return v("entity_ref", "owned_buildings", "building", "planet_id");
    if (strcmp(n, "army_id") == 0) return v("entity_ref", "planet_armies", "army", "planet_id");
    if (strcmp(n, "item_id") == 0) return v("entity_ref", "construction_queue", "construction_item");
    if (strcmp(n, "order_id") == 0)
        return v("entity_ref", "monthly_trades", "monthly_trade_order", "cancel");
    if (strcmp(n, "window_id") == 0) return v("entity_ref", "active_event_windows", "event_window");
    if (strcmp(n, "alert_id") == 0) return v("entity_ref", "alerts", "alert");
    if (strcmp(n, "index") == 0) return v("entity_ref", "notifications", "notification");
    if (strcmp(n, "tech_key") == 0)
        return v("static_ref", "available_technologies", "technology", "area");
    if (strcmp(n, "edict_key") == 0) return v("static_ref", "available_edicts", "edict");
    if (strcmp(n, "agenda_key") == 0) return v("static_ref", "available_agendas", "council_agenda");
    if (strcmp(n, "relic_key") == 0) return v("static_ref", "held_relics", "relic");
    if (strcmp(n, "tradition_key") == 0) return v("static_ref", "available_traditions", "tradition");
    if (strcmp(n, "trait_key") == 0) return v("static_ref", "leader_traits", "leader_trait", "leader_id");
    if (strcmp(n, "traits") == 0) return v("structured", "species_traits", "species_trait", "", "", "", false, false);
    if (strcmp(n, "approach_key") == 0)
        return v("static_ref", "situation_approaches", "situation_approach", "situation_id");
    if (strcmp(n, "target_class") == 0)
        return v("static_ref", "terraform_options", "planet_class", "planet_id");
    if (strcmp(n, "link_index") == 0)
        return v("number", "terraform_options", "terraform_link", "planet_id", "", "", false, false, true, -1, 4096);
    if (strcmp(n, "district_key") == 0)
        return v("static_ref", "available_districts", "district_type", "planet_id");
    if (strcmp(n, "building_key") == 0)
        return v("static_ref", "available_buildings", "building_type", "planet_id,zone_id");
    if (strcmp(n, "zone_id") == 0)
        return v("entity_ref", "available_zones", "zone", "planet_id", "", "-1", true);
    if (strcmp(n, "zone_key") == 0)
        return v("static_ref", "available_zone_types", "zone_type", "planet_id,district_id");
    if (strcmp(n, "upgrade_to_key") == 0)
        return v("static_ref", "building_upgrades", "building_type", "planet_id,building_id");
    if (strcmp(n, "deposit_key") == 0)
        return v("static_ref", "clearable_blockers", "deposit_type", "planet_id");
    if (strcmp(n, "army_key") == 0) return v("static_ref", "available_army_types", "army_type", "planet_id");
    if (strcmp(n, "job_key") == 0)
        return v("static_ref", "planet_jobs", "job_type", "planet_id");
    if (strcmp(n, "decision_key") == 0)
        return v("static_ref", "planetary_decisions", "planetary_decision", "planet_id");
    if (strcmp(n, "resource") == 0) return v("static_ref", "tradable_resources", "resource");
    if (strcmp(n, "designation_key") == 0)
        return v("static_ref", "available_designations", "colony_type");
    if (strcmp(n, "stance_key") == 0)
        return v("static_ref", "ground_support_stances", "bombardment_stance");
    if (strcmp(n, "perk_key") == 0)
        return v("static_ref", "available_ascension_perks", "ascension_perk");
    if (strcmp(n, "policy_key") == 0)
        return v("static_ref", "available_policy_groups", "policy_group");
    if (strcmp(n, "option_key") == 0)
        return v("static_ref", "available_policy_options", "policy_option", "policy_key");
    if (strcmp(n, "type_key") == 0) {
        const char* prov = (id == 57) ? "megastructure_upgrades" : "buildable_megastructures";
        if (id == 37) prov = "";
        return v("static_ref", prov, "megastructure_type");
    }
    if (strcmp(n, "ship_size") == 0) return v("static_ref", "ship_hull_sizes", "ship_size");
    if (strcmp(n, "slots") == 0)
        return v("structured", "design_slots", "ship_section_slot", "ship_size,design_id", "", "", false, false);
    if (strcmp(n, "cores") == 0)
        return v("structured", "design_cores", "ship_core_component", "ship_size,design_id", "", "", false, false);
    if (strcmp(n, "category") == 0)
        return v("enum", "species_rights_categories", "species_right", "species_id",
                 "citizenship,living_standards,military_service,slavery_type,purge_type,population_controls,colonization_controls,migration_controls,subspecies_integration");
    if (strcmp(n, "right_value") == 0)
        return v("static_ref", "species_right_values", "species_right_value", "species_id,category");
    if (strcmp(n, "add") == 0) return v("static_ref", "available_civics", "civic");
    if (strcmp(n, "remove") == 0 && id == 43)
        return v("static_ref", "adopted_civics", "civic");
    if (strcmp(n, "area") == 0)
        return v("enum", "research_areas", "research_area", "", "physics,society,engineering,0,1,2", "", false, false, true, 0, 2);
    if (strcmp(n, "stance") == 0) return v("enum", "fleet_stances", "stance", "", "passive,aggressive,evasive");
    if (strcmp(n, "action") == 0) return v("enum", "market_actions", "market_side", "", "buy,sell");
    if (strcmp(n, "type") == 0) return v("enum", "fleet_mia_types", "mia_type", "", "emergency_ftl,return_home");
    if (strcmp(n, "assignment_type") == 0)
        return v("enum", "leader_assignments", "assignment_type", "", "ruler,governor,scientist,admiral,general,official,spy,0,1,2,3,4,5,6,7,8");
    if (strcmp(n, "enabled") == 0 || strcmp(n, "queue") == 0 ||
        strcmp(n, "queue_to_front") == 0 || strcmp(n, "mia_reinforce") == 0 ||
        strcmp(n, "cancel_orders") == 0 || strcmp(n, "remove") == 0 ||
        strcmp(n, "attack") == 0 || strcmp(n, "cancel") == 0 ||
        strcmp(n, "reset_cooldown") == 0)
        return v("bool", "boolean", "", "", "0,1", "0", false, false, true, 0, 1);
    if (strcmp(n, "deploy_in_orbit") == 0 || strcmp(n, "include_in_builder") == 0)
        return v("bool", "toggle_optional", "", "", "-1,0,1", "-1", true, false, true, -1, 1);
    if (strcmp(n, "count") == 0)
        return v("number", "integer", "", "", "", "", false, false, true, 0, 100000);
    if (strcmp(n, "units") == 0)
        return v("number", "integer", "", "", "", "", false, false, true, 1, 10000);
    if (strcmp(n, "amount") == 0)
        return v("number", "integer", "", "", "", "", false, false, true, 1, 10000);
    if (strcmp(n, "price_limit") == 0)
        return v("number", "integer", "", "", "", "", false, false, true, 0, 10000);
    if (strcmp(n, "limit") == 0)
        return v("number", "integer", "", "", "", "", false, false, true, -1, 100000);
    if (strcmp(n, "slot") == 0)
        return v("number", "integer", "", "", "", "", false, false, true, 0, 64);
    if (strcmp(n, "x") == 0 || strcmp(n, "y") == 0)
        return v("number", "integer", "", "", "", "", false, false, true,
                 -1000000000000000LL, 1000000000000000LL);
    if (strcmp(n, "option_index") == 0)
        return v("number", "event_window_options", "", "window_id", "", "0", false, false, true, 0, 64);
    if (strcmp(n, "name") == 0)
        return v("text", "generated_name", "", "", "", "", false, true);
    m.semantic = "value";
    return m;
}

void install_semantics(ActionRegistry& reg) {
    for (uint32_t id = 1; id <= 97; id++) {
        ActionDef* d = reg.find_mut(id);
        if (!d) continue;
        for (size_t i = 0; i < d->params.size(); i++) {
            ParamMeta mm = meta_for(id, d->params[i].name);
            ParamSpec& p = d->params[i];
            p.semantic = mm.semantic;
            p.provider = mm.provider;
            p.entity = mm.entity;
            p.depends_on = mm.depends;
            p.choices = mm.choices;
            p.default_hint = mm.default_hint;
            p.optional = mm.optional;
            p.auto_generated = mm.auto_generated;
            p.has_range = mm.has_range;
            p.min_value = mm.min_value;
            p.max_value = mm.max_value;
        }
        if (!d->ai_queue_compatible) {
            d->maturity = 1;
            d->maturity_notes = "L1 Executable only: ";
            d->maturity_notes += d->ai_incompatible_reason;
        } else if (id == 1 || id == 2) {
            d->maturity = 3;
            d->maturity_notes = "L3 Optimized: precise research dynamic mask, exact available_technologies candidates, full research/fleet observation";
        } else {
            d->maturity = 2;
            d->maturity_notes = "L2 Learnable: shared Action Registry AI executor, param semantics, candidate providers, observation and generic receipts";
        }
    }
}

}  // namespace


}  // namespace

const ActionRegistry& registry() {
    static ActionRegistry reg;
    static bool init_done = false;
    if (!init_done) {
        init_done = true;
        register_research_actions(reg);
        register_leader_actions(reg);
        register_planet_actions(reg);
        register_fleet_actions(reg);
        register_ship_actions(reg);
        register_galaxy_actions(reg);
        register_event_actions(reg);
        register_colony_policy_actions(reg);
        register_colony_actions(reg);
        register_extra_actions(reg);
        register_diplomacy_actions(reg);
        register_governance_actions(reg);
        register_fleet_extra_actions(reg);
        register_starbase_actions(reg);
        register_sector_actions(reg);
        register_naming_actions(reg);
        register_species_collection_actions(reg);
        install_policies(reg);
        install_semantics(reg);
    }
    return reg;
}

}  // namespace le
