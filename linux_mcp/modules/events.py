"""Active events / notifications / alerts (port of ref mcp-452 event_manager,
notification_manager, alert_manager to the Linux 4.5.2 build).

Standard events are read from CGameState's COpenPlayerEvent array and resolved through the
engine's own COpenPlayerEvent::PostEventOptionSelection (same command the window's option
button posts), so no GUI click or window object is needed.

Extended UI windows (ref EventManager::GetActiveEvents) are also exposed here with the
same pseudo window_ids:
    0xFFFF0001 start screen   (CInGameIdler+0xBE8, CStartScreenWindow vtable 0x52FF8C8)
    0xFFFF0002 anomaly window (CInGameIdler+0xB08, CAnomalyWindow vtable 0x527ACC8)
    0xFFFF0003 first contact  (CInGameIdler+0xC90, CFirstContactView vtable 0x5299F48)
For these the Linux view object layout was verified from the decompile: ui window at
view+0x78, shown flag at ui_window+0x41, vptr = module base + vtable symbol + 0x10.
Control lookup/text goes through the engine's own read-only CContainerWindow accessors
(GetInstantTextBoxRecursiveNonAssertive 0x4360550, GetButtonRecursiveNonAssertive 0x4360540,
GetContainerWindowRecursiveNonAssertive 0x43605F0, CInstantTextBox::GetString 0x43ADD00,
CButtonStandard::GetText 0x434F200) instead of the Windows GUI member offsets, because
GCC's CContainerWindow layout differs from MSVC's.  Dynamic first-contact option lists
have no memory-readable container offset in the Linux SDK, so they are best-effort by
control name and fall back to the ref's default "close" option.

Notification param is the CMessage::localization CString (Linux CMessage+0x20; the ref
reads the equivalent Windows notif+0x30).  can_click invokes vtable[7] of the CMessage
through the main-thread bridge (ref SafeCanClick), falling back to a non-null pointer check.
"""
from __future__ import annotations

from ..game_link import ObsError
from ..jsonrpc import ToolError
from . import util


def _clean_alert(text):
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\x11":
            i += 2
            continue
        if ch == "\x13":
            j = text.find("\x13", i + 1)
            if j >= 0:
                i = j + 1
                continue
            i += 1
            continue
        if text[i:i + 2] == "\u00a7" and i + 1 < n:
            i += 2
            continue
        out.append(" " if ch == "\xa0" else ch)
        i += 1
    return "".join(out).strip(" \t\r\n")

GS_GLOB = 0x5733568
# Extended UI event windows (pseudo window ids from ref event_manager.hpp)
START_SCREEN_EVENT_ID = 0xFFFF0001
ANOMALY_EVENT_ID = 0xFFFF0002
FIRST_CONTACT_EVENT_ID = 0xFFFF0003
# CInGameIdler view members (sdk_linux_452_rt.hpp)
IDLER_START_SCREEN = 0xBE8
IDLER_ANOMALY = 0xB08
IDLER_FIRST_CONTACT = 0xC90
IDLER_ALERT = 0xBC8
# CGuiView layout (verified in CStartScreenWindow ctor / IsShown and CAnomalyWindow)
VIEW_UI_WINDOW = 0x78
UI_SHOWN = 0x41
VT_START_SCREEN = 0x52FF8C8
VT_ANOMALY = 0x527ACC8
VT_FIRST_CONTACT = 0x5299F48
# Read-only GUI accessors / view actions (Linux RVAs from out/symbols-452-demangled.tsv)
FN_GET_TEXTBOX_REC_NA = 0x4360550
FN_GET_BUTTON_REC_NA = 0x4360540
FN_GET_CONTAINER_REC_NA = 0x43605F0
FN_GET_GUIOBJ_REC_NA = 0x43650D0
FN_TEXTBOX_GET_STRING = 0x43ADD00
FN_BUTTON_GET_TEXT = 0x434F200
FN_GUI_VIEW_HIDE = 0x3D04270
FN_START_SCREEN_CLOSE = 0x32974A0
FN_ANOMALY_ON_LEAVE = 0x2B5C2A0
FN_FIRST_CONTACT_HIDE = 0x2D74D50
CMESSAGE_LOCALIZATION = 0x20  # CMessage CString (Linux sdk_linux_ent_452.hpp)
# CGameState
GS_OPEN_EVENTS = 0x180      # data ptr; count at +0xC (0x18C)
GS_OPEN_EVENT_COUNT = 0x18C
GS_MESSAGES = 0x480         # data ptr of CPdxArray<CMessage*> (object at +0x478); count +0xC
GS_MESSAGE_COUNT = 0x48C
# COpenPlayerEvent
OPE_EVENT = 0x8             # CEventHandle*; CEvent* = *(handle)
OPE_SCOPE = 0x10
OPE_ID = 0x180
OPE_COUNTRY = 0x184
OPE_DATE = 0x188
OPE_PRIMARY = 0x18C
# CEvent
CEVENT_KEY = 0x20           # std::string at CEvent+0x20 (CString at +0x10)
CEVENT_OPTIONS = 0x5E0      # CPdxArray<shared_ptr<CEventOption>> object; data +8, count +0x14
CEVENT_OPTIONS_DATA = 0x5E8
CEVENT_OPTIONS_COUNT = 0x5F4
# CMessageType / CMessage
CMESSAGE_TYPE = 0x18
CMESSAGE_TYPE_NAME = 0xB0   # std::string at CMessageType+0xB0 (CString base +0xA0)
# engine functions (RVA)
FN_CEVENT_GET_TITLE = 0x2543770
FN_GET_EVENT_WINDOW_DESC = 0x2D2D810
FN_FIND_EXCLUSIVE_OPTION = 0x2568530
FN_OPTION_POTENTIAL = 0x25675F0
FN_OPTION_ALLOWED = 0x2568110
FN_OPTION_GET_NAME = 0x2567100
FN_POST_OPTION_SELECTION = 0x2540820
FN_CMESSAGE_LEFT_CLICK = 0x1D5DC50
FN_CMESSAGE_TYPE_GET_NAME = 0x1D5D1A0
FN_STR_DEALLOC = 0x423F3B0
# CAlertManager (CInGameIdler::AccessAlertManager @ 0x1C8BE90 returns [idler+0xBC8])
FN_ACCESS_ALERT_MANAGER = 0x1C8BE90
FN_ALERT_MANAGER_CLICK = 0x1DEE550
CIN_GAME_IDLER_ALERT = 0xBC8

ALERT_NAMES = {
    0: "alert_no_research", 1: "alert_physics_research", 2: "alert_society_research",
    3: "alert_engineering_research", 4: "alert_idle_fleets", 5: "alert_timed_project",
    6: "alert_fleet_combat", 7: "alert_low_stability", 8: "alert_mia",
    9: "alert_spynetwork_lacking_power", 10: "alert_espionage_event",
    11: "alert_can_modify_species", 12: "alert_army_combat", 13: "alert_hostile_in_system",
    14: "alert_capped_resources", 15: "alert_set_war_goal", 16: "alert_resource_shortage",
    17: "alert_unlock_tradition", 18: "alert_unlock_ascension_perk",
    19: "alert_can_upgrade_government", 20: "alert_inactive_civics", 21: "alert_can_enter_shroud",
    22: "alert_hopeless_war", 23: "alert_full_occupation", 24: "alert_high_war_exhaustion",
    25: "alert_cannot_afford_monthly_trade", 26: "alert_activate_relic", 27: "alert_site_event",
    28: "alert_in_breach", 29: "alert_federation_losing_level", 30: "alert_council_election",
    31: "alert_federation_losing_xp", 32: "alert_federation_low_cohesion",
    33: "alert_mia_reinforce", 34: "alert_mia_forced_to_decloak",
    35: "alert_mia_forced_to_decloak_by_us", 36: "alert_forced_to_decloak",
    37: "alert_forced_to_decloak_by_us", 38: "alert_first_contact_stage_done",
    39: "alert_declining_pops", 40: "alert_unspent_leader_trait_points",
    41: "alert_unassigned_leader", 42: "alert_available_council_agenda",
    43: "alert_available_council_position", 44: "alert_council_agenda_ready_for_activation",
    45: "alert_open_council_position", 46: "alert_necrophage_low_pops",
    47: "alert_imminent_situation", 48: "alert_intel_negative",
    49: "alert_mia_phase_out_fleet", 50: "alert_astral_rift_event",
    51: "alert_formless_reward_available", 52: "alert_astral_action_available",
    53: "alert_mia_fleet_eaten", 54: "alert_situation_blocked",
    55: "alert_space_fauna_bombardment", 56: "alert_mia_ship_stolen", 57: "alert_election",
    58: "alert_cycle_of_fortune", 59: "alert_cycle_of_omens", 60: "alert_cycle_of_growth",
    61: "alert_cycle_of_prosperity", 62: "alert_cycle_of_conflict", 63: "alert_cycle_of_harmony",
    64: "alert_cycle_of_knowledge", 65: "alert_can_delve_shroud",
}


def _u8(link, a):
    return int.from_bytes(link.read_bytes(a, 1), "little")


def _u32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little")


def _i32(link, a):
    return int.from_bytes(link.read_bytes(a, 4), "little", signed=True)


def _u64(link, a):
    return int.from_bytes(link.read_bytes(a, 8), "little")


def _gs(link):
    st = link.gstate()
    if not st.get("gamestate") or st.get("state") != "ok":
        raise ObsError("no game state (front end?)")
    return int(st["gamestate"], 16)


def _read_std_string(link, addr):
    """A libstdc++ std::string at addr (data ptr @0, size @8, inline @0x10)."""
    try:
        head = link.read_bytes(addr, 32)
        if len(head) < 32:
            return ""
        data = int.from_bytes(head[0:8], "little")
        size = int.from_bytes(head[8:16], "little")
        if not 0 < size < 8192:
            return ""
        if data == addr + 0x10:
            raw = head[16:16 + size]
        else:
            if data < 0x10000:
                return ""
            raw = link.read_bytes(data, size)
        return raw[:size].decode("utf-8", errors="replace")
    except ObsError:
        return ""


def _base(link):
    return int(link.status()["base"], 16)


def _read_cstring_obj(link, addr):
    """Linux CString at addr: data pointer @+0x10, size @+0x18, inline/cap @+0x20."""
    try:
        data = _u64(link, addr + 0x10)
        size = _u64(link, addr + 0x18)
        if data < 0x10000 or not 0 < size < 8192:
            return ""
        raw = link.read_bytes(data, size)
        return raw[:size].decode("utf-8", errors="replace") if len(raw) >= size else \
            raw.decode("utf-8", errors="replace")
    except ObsError:
        return ""


def _read_cstring_result(link, ptr):
    """Read a CString referenced by an engine getter (returns &CString)."""
    if ptr < 0x10000:
        return ""
    txt = _read_cstring_obj(link, ptr)
    if txt:
        return txt
    # Fallback: some getters may hand back a bare char* buffer
    try:
        raw = link.read_bytes(ptr, 256)
        cand = raw.split(b"\0", 1)[0]
        if not cand:
            return ""
        txt = cand.decode("utf-8", errors="replace")
        if txt and all(32 <= ord(ch) < 127 or ch in "\n\t" for ch in txt[:64]):
            return txt
    except ObsError:
        pass
    return ""


def _ui_lookup(link, fn, container, name, cs):
    if container < 0x10000 or cs < 0x10000:
        return 0
    try:
        util.assign_cstring(link, cs, name)
        return int(link.invoke(fn, container, cs))
    except ObsError:
        return 0


def _textbox_text(link, window, name, cs):
    ctrl = _ui_lookup(link, FN_GET_TEXTBOX_REC_NA, window, name, cs)
    if ctrl < 0x10000:
        return ""
    try:
        return _read_cstring_result(link, int(link.invoke(FN_TEXTBOX_GET_STRING, ctrl)))
    except ObsError:
        return ""


def _button_text(link, window, name, cs):
    ctrl = _ui_lookup(link, FN_GET_BUTTON_REC_NA, window, name, cs)
    if ctrl < 0x10000:
        return ""
    try:
        return _read_cstring_result(link, int(link.invoke(FN_BUTTON_GET_TEXT, ctrl)))
    except ObsError:
        return ""


def _any_control_text(link, window, name, cs):
    txt = _textbox_text(link, window, name, cs)
    if txt:
        return txt
    return _button_text(link, window, name, cs)


def _container_lookup(link, window, name, cs):
    return _ui_lookup(link, FN_GET_CONTAINER_REC_NA, window, name, cs)


def _shown_view(link, idler, member, vt_rva):
    """A CInGameIdler view (start screen / anomaly / first contact) when shown."""
    if not idler:
        return 0
    try:
        base = _base(link)
        view = _u64(link, idler + member)
        if view < 0x10000:
            return 0
        if _u64(link, view) != base + vt_rva + 0x10:  # Itanium vptr = vtable + 0x10
            return 0
        ui = _u64(link, view + VIEW_UI_WINDOW)
        if ui < 0x10000 or not _u8(link, ui + UI_SHOWN):
            return 0
        return view
    except ObsError:
        return 0


def _make_cs(link):
    try:
        return util.make_cstring(link)
    except ObsError:
        return 0


def _start_screen_event(link, idler):
    view = _shown_view(link, idler, IDLER_START_SCREEN, VT_START_SCREEN)
    if not view:
        return None
    cs = _make_cs(link)
    ui = _u64(link, view + VIEW_UI_WINDOW)
    emp = _textbox_text(link, ui, "empire_name", cs)
    orig = _textbox_text(link, ui, "origin_name", cs)
    if emp and orig:
        title = emp + " - " + orig
    elif emp:
        title = emp
    else:
        title = "开局帝国背景"
    desc = _textbox_text(link, ui, "starting_description", cs)
    btn = _button_text(link, ui, "close", cs)
    if not btn:
        btn = "我们的征途是星辰大海！"
    return {
        "window_id": START_SCREEN_EVENT_ID,
        "window_type": "start_screen",
        "title": util.render_markup(title),
        "description": util.render_markup(desc),
        "options": [{"index": 0, "text": util.render_markup(btn), "is_valid": True}],
    }


def _anomaly_event(link, idler):
    view = _shown_view(link, idler, IDLER_ANOMALY, VT_ANOMALY)
    if not view:
        return None
    cs = _make_cs(link)
    ui = _u64(link, view + VIEW_UI_WINDOW)
    title = _textbox_text(link, ui, "title", cs)
    if not title:
        title = "异常现象"
    desc = ""
    sub = _container_lookup(link, ui, "anomaly_window", cs)
    if sub > 0x10000:
        desc = _textbox_text(link, sub, "desc", cs)
    if not desc:
        desc = _textbox_text(link, ui, "desc", cs)
    ok_text = _button_text(link, ui, "ok", cs) or _textbox_text(link, ui, "ok", cs) or "暂时离开"
    res_text = _button_text(link, ui, "research", cs) or \
        _textbox_text(link, ui, "research", cs) or "调查"
    return {
        "window_id": ANOMALY_EVENT_ID,
        "window_type": "anomaly",
        "title": util.render_markup(title),
        "description": util.render_markup(desc),
        "options": [
            {"index": 0, "text": util.render_markup(ok_text), "is_valid": True},
            {"index": 1, "text": util.render_markup(res_text), "is_valid": True},
        ],
    }


def _first_contact_event(link, idler):
    view = _shown_view(link, idler, IDLER_FIRST_CONTACT, VT_FIRST_CONTACT)
    if not view:
        return None
    cs = _make_cs(link)
    ui = _u64(link, view + VIEW_UI_WINDOW)
    site = _textbox_text(link, ui, "site_name", cs)
    subtitle = _textbox_text(link, ui, "chapter_subtitle", cs)
    stage = _textbox_text(link, ui, "title_text", cs)
    if site and subtitle:
        title = site + " - " + subtitle
    elif site:
        title = site
    else:
        title = "第一次接触事件"
    if stage:
        title += " (" + stage + ")"
    desc = _textbox_text(link, ui, "description", cs)
    if not desc:
        desc = _textbox_text(link, ui, "text", cs)
    if not desc:
        desc = _textbox_text(link, ui, "no_report_text", cs)

    options = []
    # The Linux CFirstContactView option container has no memory-readable offset in the
    # SDK; probe common control names, else fall back to the ref's default close option.
    for j in range(8):
        txt = ""
        for pat in ("option_{}", "option_button_{}", "option_text_{}"):
            txt = _any_control_text(link, ui, pat.format(j), cs)
            if txt:
                break
        if txt:
            options.append({"index": j, "text": util.render_markup(txt), "is_valid": True})
    if not options:
        options = [{"index": 0, "text": "关闭", "is_valid": True}]
    return {
        "window_id": FIRST_CONTACT_EVENT_ID,
        "window_type": "first_contact",
        "title": util.render_markup(title),
        "description": util.render_markup(desc),
        "options": options,
    }


def _extended_events(link):
    st = link.idler()
    p = st.get("idler")
    if not p:
        return []
    try:
        idler = int(p, 16)
    except (TypeError, ValueError):
        return []
    out = []
    for builder in (_start_screen_event, _anomaly_event, _first_contact_event):
        try:
            ev = builder(link, idler)
        except ObsError:
            ev = None
        if ev:
            out.append(ev)
    return out


def _call_string(link, rva, *args):
    """Call a C++ function returning CString by sret; returns its text."""
    scratch = link.alloc(0x30)
    link.invoke(rva, scratch, *args)
    try:
        data = _u64(link, scratch + 0x10)
        size = _u64(link, scratch + 0x18)
        cap = _u64(link, scratch + 0x20)
        if data < 0x10000 or size == 0 or size > 16384:
            text = ""
        else:
            raw = link.read_bytes(data, size)
            text = raw[:size].decode("utf-8", errors="replace") if len(raw) >= size else ""
        if data >= 0x10000 and data != scratch + 0x20:
            try:
                link.invoke(FN_STR_DEALLOC, scratch, data, cap + 1)
            except ObsError:
                pass
        return text
    except ObsError:
        return ""


def _option_list(link, event, scope):
    """Shown options as the event window picks them: exclusive option if one matches,
    otherwise every potential option."""
    data = _u64(link, event + CEVENT_OPTIONS_DATA)
    count = _u32(link, event + CEVENT_OPTIONS_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or not 0 < count < 64:
        return []
    opts = [_u64(link, data + i * 0x10) for i in range(count)]
    try:
        exclusive = link.invoke(FN_FIND_EXCLUSIVE_OPTION, scope, 1, event + CEVENT_OPTIONS)
    except ObsError:
        exclusive = 0xFFFFFFFF
    if exclusive != 0xFFFFFFFF and (exclusive & 0x80000000) == 0 and exclusive < count:
        shown = [exclusive]
    else:
        shown = []
        for i, opt in enumerate(opts):
            if opt < 0x10000:
                continue
            try:
                if link.invoke(FN_OPTION_POTENTIAL, opt, scope, 1, 1) & 0xFF:
                    shown.append(i)
            except ObsError:
                continue
    out = []
    for idx in shown:
        opt = opts[idx]
        if opt < 0x10000:
            continue
        name = util.render_markup(_call_string(link, FN_OPTION_GET_NAME, opt, scope))
        try:
            allowed = bool(link.invoke(FN_OPTION_ALLOWED, opt, scope) & 0xFF)
        except ObsError:
            allowed = False
        out.append({"index": idx, "text": name, "is_valid": allowed})
    return out


def _open_events(link, gs):
    data = _u64(link, gs + GS_OPEN_EVENTS)
    count = _i32(link, gs + GS_OPEN_EVENT_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or count <= 0 or count > 512:
        return []
    out = []
    for i in range(count):
        ope = _u64(link, data + i * 8)
        if ope < 0x10000:
            continue
        oid = _u32(link, ope + OPE_ID)
        handle = _u64(link, ope + OPE_EVENT)
        event = _u64(link, handle) if handle > 0x10000 else 0
        scope = ope + OPE_SCOPE
        key = title = desc = ""
        options = []
        if event > 0x10000:
            key = _read_std_string(link, event + CEVENT_KEY)
            title = _call_string(link, FN_CEVENT_GET_TITLE, event, scope)
            desc = _call_string(link, FN_GET_EVENT_WINDOW_DESC, event, scope)
            options = _option_list(link, event, scope)
        out.append({
            "window_id": oid,
            "window_type": "standard",
            "event_key": key,
            "title": util.render_markup(title),
            "description": util.render_markup(desc),
            "options": options,
            "_ope": ope,
            "_event": event,
            "_scope": scope,
        })
    return out


def get_active_events(link):
    gs = _gs(link)
    out = _extended_events(link)
    events = _open_events(link, gs)
    for e in events:
        e.pop("_ope", None)
        e.pop("_event", None)
        e.pop("_scope", None)
    out.extend(events)
    return out


def resolve_event(link, window_id, option_index):
    if window_id in (START_SCREEN_EVENT_ID, ANOMALY_EVENT_ID, FIRST_CONTACT_EVENT_ID):
        st = link.idler()
        p = st.get("idler")
        if not p:
            raise ObsError("InGameIdler is null")
        idler = int(p, 16)
        if window_id == START_SCREEN_EVENT_ID:
            view = _shown_view(link, idler, IDLER_START_SCREEN, VT_START_SCREEN)
            if not view:
                raise ObsError("Start screen is not shown")
            link.invoke(FN_START_SCREEN_CLOSE, view)
            return {"success": True, "resolved_window_id": window_id,
                    "selected_option": option_index, "message": "Start screen closed"}
        if window_id == ANOMALY_EVENT_ID:
            view = _shown_view(link, idler, IDLER_ANOMALY, VT_ANOMALY)
            if not view:
                raise ObsError("Anomaly window is not shown")
            if option_index == 1:
                raise ObsError("Research the anomaly with stellaris_research_anomalies "
                               "(fleet_id of the science ship)")
            if option_index != 0:
                raise ObsError("Invalid option_index for the anomaly window. "
                               "Legal options: 0 (暂时离开), 1 (调查)")
            link.invoke(FN_ANOMALY_ON_LEAVE, view)
            return {"success": True, "resolved_window_id": window_id,
                    "selected_option": option_index, "message": "Anomaly left be (暂时离开)"}
        view = _shown_view(link, idler, IDLER_FIRST_CONTACT, VT_FIRST_CONTACT)
        if not view:
            raise ObsError("First contact view is not shown")
        link.invoke(FN_FIRST_CONTACT_HIDE, view)
        return {"success": True, "resolved_window_id": window_id,
                "selected_option": option_index, "message": "First contact view closed"}
    gs = _gs(link)
    events = _open_events(link, gs)
    target = next((e for e in events if e["window_id"] == window_id), None)
    if target is None:
        raise ObsError(f"event window_id {window_id} not found among active events")
    shown = {o["index"]: o for o in target["options"]}
    if option_index not in shown:
        avail = ", ".join(str(i) for i in sorted(shown)) or "none"
        raise ObsError(f"option {option_index} is not shown in event window {window_id} (available: {avail})")
    if not shown[option_index]["is_valid"]:
        raise ObsError(f"option {option_index} is disabled in event window {window_id}")
    link.invoke(FN_POST_OPTION_SELECTION, target["_ope"], int(option_index))
    return {"success": True, "resolved_window_id": window_id, "selected_option": option_index,
            "event_key": target["event_key"]}


def _messages(link, gs):
    data = _u64(link, gs + GS_MESSAGES)
    count = _i32(link, gs + GS_MESSAGE_COUNT)
    if not 0x10000 < data < 0x7FFFFFFFFFFF or count <= 0 or count > 512:
        return []
    out = []
    for i in range(count):
        msg = _u64(link, data + i * 8)
        if msg > 0x10000:
            out.append(msg)
    return out


def _can_click(link, msg):
    """Ref SafeCanClick: call the CMessage's vtable[7] bool function on the main thread."""
    try:
        vt = _u64(link, msg)
        if vt < 0x10000:
            return False
        fn = _u64(link, vt + 7 * 8)
        if fn < 0x10000:
            return False
        try:
            base = _base(link)
            rva = fn - base
            if 0 <= rva < 0x8000000:
                return bool(int(link.invoke(rva, msg)) & 0xFF)
        except ObsError:
            pass
        return True  # fallback: same non-null vtable[7] check as before
    except ObsError:
        return False


def get_notifications(link):
    gs = _gs(link)
    items = []
    for i, msg in enumerate(_messages(link, gs)):
        type_ptr = _u64(link, msg + CMESSAGE_TYPE)
        type_name = ""
        title_key = ""
        if type_ptr > 0x10000:
            type_name = util.render_markup(_call_string(link, FN_CMESSAGE_TYPE_GET_NAME, type_ptr))
            title_key = _read_std_string(link, type_ptr + CMESSAGE_TYPE_NAME)
        param = _read_cstring_obj(link, msg + CMESSAGE_LOCALIZATION)
        if not param:
            param = _read_std_string(link, msg + CMESSAGE_LOCALIZATION + 0x10)
        can_click = _can_click(link, msg)
        items.append({"index": i, "type": type_name, "title_key": title_key,
                      "param": param, "can_click": can_click})
    return items


def open_notification(link, index):
    gs = _gs(link)
    msgs = _messages(link, gs)
    if index < 0 or index >= len(msgs):
        raise ObsError(f"notification index out of range (current count: {len(msgs)})")
    msg = msgs[index]
    type_ptr = _u64(link, msg + CMESSAGE_TYPE)
    type_name = _call_string(link, FN_CMESSAGE_TYPE_GET_NAME, type_ptr) if type_ptr > 0x10000 else ""
    link.invoke(FN_CMESSAGE_LEFT_CLICK, msg)
    return {"success": True, "opened_index": index, "type": type_name,
            "message": "Notification opened successfully"}


def _alert_manager(link):
    st = link.idler()
    idler = st.get("idler")
    if not idler:
        return 0
    try:
        return link.invoke(FN_ACCESS_ALERT_MANAGER, int(idler, 16))
    except ObsError:
        return 0


def get_alerts(link):
    mgr = _alert_manager(link)
    if not mgr:
        return []
    out = []
    for aid in range(66):
        rec = mgr + 0x360 + aid * 0x110
        try:
            ui = _u64(link, rec)
            if ui < 0x10000:
                continue
            vis = _u8(link, ui + 0x41)
            if not vis:
                continue
            raw1 = _read_std_string(link, rec + 0x10 + 0x18)
            raw2 = _read_std_string(link, rec + 0x10 + 0x48)
            if "\n" in raw1:
                title, desc = raw1.split("\n", 1)
            else:
                title, desc = raw1, ""
            out.append({"alert_id": aid, "type": ALERT_NAMES.get(aid, f"alert_{aid}"),
                        "title": _clean_alert(title), "description": _clean_alert(desc),
                        "tooltip": _clean_alert(raw2)})
        except ObsError:
            continue
    return out


def open_alert(link, alert_id):
    mgr = _alert_manager(link)
    if not mgr:
        raise ObsError("CAlertManager is not available")
    if not 0 <= alert_id < 66:
        raise ObsError("alert_id out of range (0..65)")
    rec = mgr + 0x360 + alert_id * 0x110
    ui = _u64(link, rec)
    if ui < 0x10000:
        raise ObsError("Alert UI window is null")
    if not _u8(link, ui + 0x41):
        raise ObsError("Alert is not currently active/visible on screen")
    try:
        controls = _u64(link, ui + 0x668)
        banner = _u64(link, controls) if controls > 0x10000 else 0
    except ObsError:
        banner = 0
    if banner < 0x10000:
        raise ObsError("Failed to retrieve alerticon_banner button for alert")
    link.invoke(FN_ALERT_MANAGER_CLICK, mgr, banner)
    return {"success": True, "opened_alert_id": alert_id,
            "type": ALERT_NAMES.get(alert_id, f"alert_{alert_id}"),
            "message": "Alert clicked and opened successfully"}


def register(server, link):
    def active_events(_args):
        try:
            return get_active_events(link)
        except ObsError as e:
            raise ToolError(str(e))

    def resolve(args):
        wid, oi = args.get("window_id"), args.get("option_index")
        if not isinstance(wid, int) or not isinstance(oi, int):
            raise ToolError("window_id and option_index are required")
        try:
            return resolve_event(link, wid, oi)
        except ObsError as e:
            raise ToolError(str(e))

    def notifications(_args):
        try:
            return get_notifications(link)
        except ObsError as e:
            raise ToolError(str(e))

    def open_notif(args):
        idx = args.get("index")
        if not isinstance(idx, int):
            raise ToolError("index is required")
        try:
            return open_notification(link, idx)
        except ObsError as e:
            raise ToolError(str(e))

    def alerts(_args):
        try:
            return get_alerts(link)
        except ObsError as e:
            raise ToolError(str(e))

    def open_alert_handler(args):
        aid = args.get("alert_id")
        if not isinstance(aid, int):
            raise ToolError("alert_id is required")
        try:
            return open_alert(link, aid)
        except ObsError as e:
            raise ToolError(str(e))

    server.add_tool("stellaris_get_active_events",
                    "Retrieves all currently active event windows as an array: standard open "
                    "events from CGameState plus extended UI windows (start_screen "
                    "0xFFFF0001, anomaly 0xFFFF0002, first_contact 0xFFFF0003), each with "
                    "window_id, window_type, event_key (standard only), title, description, "
                    "options (index, text, is_valid).",
                    {"type": "object", "additionalProperties": False}, active_events)
    server.add_tool("stellaris_resolve_event",
                    "Resolves an active event choice natively on the main game thread by window ID "
                    "and option index, applying the decision and closing the event dialog "
                    "(also closes the start screen / anomaly / first-contact views).",
                    {"type": "object",
                     "properties": {"window_id": {"type": "integer"},
                                    "option_index": {"type": "integer"}},
                     "required": ["window_id", "option_index"],
                     "additionalProperties": False}, resolve)
    server.add_tool("stellaris_get_notifications",
                    "Retrieves the active notification queue (top bar message badges), including "
                    "queue index, notification type name, title key, parameter, and whether it can be clicked.",
                    {"type": "object", "additionalProperties": False}, notifications)
    server.add_tool("stellaris_open_notification",
                    "Triggers a left-click on an active top-bar notification by its queue index "
                    "(0-based) on the main game thread.",
                    {"type": "object", "properties": {"index": {"type": "integer", "minimum": 0}},
                     "required": ["index"], "additionalProperties": False}, open_notif)
    server.add_tool("stellaris_get_alerts",
                    "Retrieves all currently active top-bar alerts (CAlertManager banners in the "
                    "center top bar): alert_id, internal type name, title, description and tooltip.",
                    {"type": "object", "additionalProperties": False}, alerts)
    server.add_tool("stellaris_open_alert",
                    "Triggers a native left-click on an active top-bar alert banner by its alert_id "
                    "on the main game thread.",
                    {"type": "object",
                     "properties": {"alert_id": {"type": "integer", "minimum": 0, "maximum": 65}},
                     "required": ["alert_id"], "additionalProperties": False}, open_alert_handler)
