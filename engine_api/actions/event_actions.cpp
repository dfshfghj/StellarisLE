#include "engine/actions.hpp"

#include <stdint.h>
#include <pthread.h>

#include <algorithm>
#include <cstring>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "actions/action_util.hpp"
#include "engine/memory.hpp"
#include "engine/protocol.hpp"
#include "engine/state.hpp"
#include "engine/wire.hpp"
#include "le_bridge_api.h"

namespace le {
namespace {

uintptr_t shown_view(uintptr_t base, uintptr_t idler, uint32_t member, uint32_t vt_rva) {
    if (!valid_ptr(idler)) return 0;
    uintptr_t view = (uintptr_t)u64(idler + member);
    if (!valid_ptr(view)) return 0;
    if (u64(view) != (uint64_t)(base + vt_rva + 0x10)) return 0;
    uintptr_t ui = (uintptr_t)u64(view + 0x78);
    if (!valid_ptr(ui) || !u8(ui + 0x41)) return 0;
    return view;
}

ActionResult action_resolve_event(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t wid = 0, oi = 0;
    if (ps.size() != 2 || !param_u32(ps, 0, wid) || !param_u32(ps, 1, oi))
        return err_res(1, "expected (window_id u32, option_index u32)");
    if (wid == 0xFFFF0001U || wid == 0xFFFF0002U || wid == 0xFFFF0003U) {
        uintptr_t idler = le_bridge_idler();
        if (!valid_ptr(idler)) return err_res(2, "InGameIdler is null");
        if (wid == 0xFFFF0001U) {
            uintptr_t view = shown_view(base, idler, 0xBE8, 0x52FF8C8);
            if (!view) return err_res(2, "Start screen is not shown");
            if (!eng_invoke(0x32974A0UL, view, 0, 0, 0)) return err_res(5, "close failed");
            g_state_rev.fetch_add(1);
            return ok_res("Start screen closed");
        }
        if (wid == 0xFFFF0002U) {
            uintptr_t view = shown_view(base, idler, 0xB08, 0x527ACC8);
            if (!view) return err_res(2, "Anomaly window is not shown");
            if (oi == 1) return err_res(1, "Research the anomaly with research_anomalies action");
            if (oi != 0) return err_res(1, "Invalid option_index for anomaly window");
            if (!eng_invoke(0x2B5C2A0UL, view, 0, 0, 0)) return err_res(5, "leave failed");
            g_state_rev.fetch_add(1);
            return ok_res("Anomaly left");
        }
        uintptr_t view = shown_view(base, idler, 0xC90, 0x5299F48);
        if (!view) return err_res(2, "First contact view is not shown");
        if (!eng_invoke(0x2D74D50UL, view, 0, 0, 0)) return err_res(5, "hide failed");
        g_state_rev.fetch_add(1);
        return ok_res("First contact view closed");
    }
    uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
    if (!valid_ptr(gs)) return err_res(5, "no game state");
    uintptr_t data = (uintptr_t)u64(gs + 0x180);
    int32_t count = i32(gs + 0x18C);
    if (!valid_ptr(data) || count <= 0 || count > 512)
        return err_res(2, "event window_id not found among active events");
    uintptr_t ope = 0;
    for (int32_t i = 0; i < count; i++) {
        uintptr_t p = (uintptr_t)u64(data + (uintptr_t)i * 8);
        if (!valid_ptr(p)) continue;
        if (u32(p + 0x180) == wid) {
            ope = p;
            break;
        }
    }
    if (!ope) return err_res(2, "event window_id " + std::to_string(wid) + " not found");
    uintptr_t handle = (uintptr_t)u64(ope + 0x8);
    uintptr_t event = valid_ptr(handle) ? (uintptr_t)u64(handle) : 0;
    uintptr_t scope = ope + 0x10;
    if (!valid_ptr(event)) return err_res(2, "event object is null");
    uintptr_t odata = (uintptr_t)u64(event + 0x5E8);
    uint32_t ocount = u32(event + 0x5F4);
    if (!valid_ptr(odata) || ocount == 0 || ocount >= 64)
        return err_res(2, "event has no options");
    std::vector<uintptr_t> opts;
    for (uint32_t i = 0; i < ocount; i++) {
        opts.push_back((uintptr_t)u64(odata + (uintptr_t)i * 0x10));
    }
    std::vector<uint32_t> shown;
    uintptr_t ex = 0xFFFFFFFFULL;
    if (eng_invoke(0x2568530UL, scope, 1, event + 0x5E0, 0, &ex) &&
        ex != 0xFFFFFFFFU && (ex & 0x80000000ULL) == 0 && ex < ocount) {
        shown.push_back((uint32_t)ex);
    } else {
        for (uint32_t i = 0; i < ocount; i++) {
            if (!valid_ptr(opts[i])) continue;
            uintptr_t pot = 0;
            if (eng_invoke(0x25675F0UL, opts[i], scope, 1, 1, &pot) && (pot & 0xFF))
                shown.push_back(i);
        }
    }
    bool found = false;
    for (uint32_t idx : shown) if (idx == oi) found = true;
    if (!found) return err_res(2, "option is not shown in event window");
    uintptr_t opt = opts[oi];
    uintptr_t allowed = 0;
    if (!eng_invoke(0x2568110UL, opt, scope, 0, 0, &allowed) || !(allowed & 0xFF))
        return err_res(3, "option is disabled in event window");
    if (!eng_invoke(0x2540820UL, ope, oi, 0, 0))
        return err_res(5, "PostEventOptionSelection faulted");
    g_state_rev.fetch_add(1);
    return ok_res("event resolved");
}

ActionResult action_open_notification(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t index = 0;
    if (ps.size() != 1 || !param_u32(ps, 0, index))
        return err_res(1, "expected (index u32)");
    uintptr_t gs = (uintptr_t)u64(base + RVA_GS);
    if (!valid_ptr(gs)) return err_res(5, "no game state");
    uintptr_t data = (uintptr_t)u64(gs + 0x480);
    int32_t count = i32(gs + 0x48C);
    if (!valid_ptr(data) || count <= 0 || count > 512)
        return err_res(2, "notification queue is empty");
    std::vector<uintptr_t> msgs;
    for (int32_t i = 0; i < count; i++) {
        uintptr_t msg = (uintptr_t)u64(data + (uintptr_t)i * 8);
        if (valid_ptr(msg)) msgs.push_back(msg);
    }
    if (index >= msgs.size()) return err_res(2, "notification index out of range");
    uintptr_t msg = msgs[index];
    if (!eng_invoke(0x1D5DC50UL, msg, 0, 0, 0))
        return err_res(5, "open notification faulted");
    g_state_rev.fetch_add(1);
    return ok_res("notification opened");
}

ActionResult action_open_alert(uintptr_t base, const std::vector<Param>& ps) {
    uint32_t aid = 0;
    if (ps.size() != 1 || !param_u32(ps, 0, aid))
        return err_res(1, "expected (alert_id u32)");
    uintptr_t idler = le_bridge_idler();
    if (!valid_ptr(idler)) return err_res(2, "InGameIdler is null");
    uintptr_t mgr = 0;
    if (!eng_invoke(0x1C8BE90UL, idler, 0, 0, 0, &mgr) || !valid_ptr(mgr))
        return err_res(2, "CAlertManager is not available");
    if (aid >= 66) return err_res(1, "alert_id out of range (0..65)");
    uintptr_t rec = mgr + 0x360 + (uintptr_t)aid * 0x110;
    uintptr_t ui = (uintptr_t)u64(rec);
    if (!valid_ptr(ui)) return err_res(2, "Alert UI window is null");
    if (!u8(ui + 0x41)) return err_res(2, "Alert is not currently active/visible");
    uintptr_t controls = (uintptr_t)u64(ui + 0x668);
    uintptr_t banner = valid_ptr(controls) ? (uintptr_t)u64(controls) : 0;
    if (!valid_ptr(banner)) return err_res(2, "Failed to retrieve alerticon_banner");
    if (!eng_invoke(0x1DEE550UL, mgr, banner, 0, 0))
        return err_res(5, "alert click faulted");
    g_state_rev.fetch_add(1);
    return ok_res("alert clicked");
}

}  // namespace

void register_event_actions(ActionRegistry& reg) {
    reg.add({63, "resolve_event", "Resolve active event window",
             {{"window_id", 0}, {"option_index", 0}}, action_resolve_event});
    reg.add({64, "open_notification", "Click notification by queue index",
             {{"index", 0}}, action_open_notification});
    reg.add({65, "open_alert", "Click alert banner by id",
             {{"alert_id", 0}}, action_open_alert});
}

}  // namespace le
