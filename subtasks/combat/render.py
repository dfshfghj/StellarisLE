from __future__ import annotations

import argparse
import json
import math
import traceback
from pathlib import Path

from subtasks.common.video import encode_video, ffmpeg_available

WIDTH, HEIGHT, DPI = 1280, 720, 100

BG = "#0c1018"
PANEL = "#131a26"
PANEL_BORDER = "#253247"
TEXT = "#e6ebf5"
MUTED = "#8a97ad"
ATK = "#55aaff"
DEF = "#ff7a66"
GREEN = "#6ee7a8"
YELLOW = "#ffd166"
RED = "#ff5c5c"
BAR_BG = "#1d2838"

ATK_PALETTE = ["#55aaff", "#7fd0ff", "#3d8ee0", "#9fe0ff", "#4fb8e8", "#6ad1c8", "#8fb7ff"]
DEF_PALETTE = ["#ff7a66", "#ffa07a", "#e05a6a", "#ffc06a", "#ff8fb0", "#e58c5a", "#ff9a9a"]

OUTCOME_LABEL = {
    "attacker_win": "ATTACKER WIN",
    "defender_win": "DEFENDER WIN",
    "both_left": "BOTH LEFT",
    "stalemate": "STALEMATE",
    "timeout": "TIMEOUT",
}

SHIP_SIZE_PX = {
    "corvette": 5.0,
    "frigate": 6.0,
    "destroyer": 7.5,
    "cruiser": 10.5,
    "battleship": 15.0,
}


def _read_jsonl(path: Path) -> list[dict]:
    """Read a dataset file: prefers the columnar `.leb` sibling, else the JSONL."""
    leb = path.with_suffix(".leb")
    if leb.exists():
        from subtasks.common.leb import iter_records
        return list(iter_records(leb))
    out = []
    if not path.exists():
        return out
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _load_run(run_dir: Path):
    run_meta = {}
    rp = run_dir / "run.json"
    if rp.exists():
        run_meta = json.loads(rp.read_text(encoding="utf-8"))
    samples = _read_jsonl(run_dir / "samples.jsonl")
    battles = _read_jsonl(run_dir / "battles.jsonl")
    battle_by_arena = {b.get("arena"): b for b in battles}
    arenas = []
    for s in samples:
        for e in s.get("engagements") or []:
            aid = e.get("arena")
            if aid not in [a["arena"] for a in arenas]:
                arenas.append({"arena": aid, "system_id": e.get("system_id"),
                               "country_id": e.get("defender_country_id")})
    arenas.sort(key=lambda a: a["arena"])
    for a in arenas:
        b = battle_by_arena.get(a["arena"]) or {}
        a["owner_id"] = b.get("system_owner_id")
    return run_meta, samples, battles, battle_by_arena, arenas


def _totals(side: dict) -> dict | None:
    has = False
    dmg_out = dmg_in = 0.0
    hits = misses = evades = lost = 0
    for f in side.get("fleets") or []:
        c = f.get("combat")
        if not c:
            continue
        has = True
        dmg_out += float(c.get("damage_out_total") or 0.0)
        dmg_in += float(c.get("damage_in_total") or 0.0)
        ho = c.get("hits_out") or {}
        hi = c.get("hits_in") or {}
        hits += int(ho.get("hits") or 0) + int(hi.get("hits") or 0)
        misses += int(ho.get("misses") or 0) + int(hi.get("misses") or 0)
        evades += int(ho.get("evades") or 0) + int(hi.get("evades") or 0)
        lost += int(c.get("lost_total") or 0)
    if not has:
        return None
    return {"dmg_out": dmg_out, "dmg_in": dmg_in, "hits": hits, "misses": misses,
            "evades": evades, "lost": lost}


def _side_totals(side: dict, battle: dict | None, side_k: str) -> dict | None:
    tot = _totals(side)
    if tot:
        return tot
    if battle:
        las = battle.get("last_active_sample") or {}
        return _totals(las.get(side_k) or {})
    return None


def _format_power(v: float) -> str:
    if v >= 10000:
        return f"{v / 1000:.1f}K"
    return f"{v:.0f}"


def _badges(side_k: str, side: dict, eng: dict, result: dict | None) -> list[tuple[str, str]]:
    badges = []
    if side.get("in_combat"):
        badges.append(("IN COMBAT", RED))
    elif not side.get("fleets"):
        states = set((eng.get(f"{side_k}_tracked") or {}).values())
        if "mia" in states:
            badges.append(("MIA", YELLOW))
        elif "gone" in states:
            badges.append(("DESTROYED", YELLOW))
        elif any(str(v).startswith("elsewhere") for v in states):
            badges.append(("LEFT ARENA", YELLOW))
        else:
            badges.append(("ABSENT", MUTED))
    if result and not side.get("in_combat"):
        out = result.get("outcome")
        cid = eng.get("defender_country_id")
        if out == "attacker_win":
            badges.append(("WIN", GREEN) if side_k == "attacker" else ("LOSS", RED))
        elif out == "defender_win":
            badges.append(("WIN", GREEN) if side_k == "defender" else ("LOSS", RED))
        elif out == "both_left":
            badges.append(("DRAW", YELLOW))
        elif out in ("stalemate", "timeout"):
            badges.append(("DRAW" if out == "stalemate" else "TIMEOUT", YELLOW))
    return badges


def _draw_side_block(ax, Rectangle, x0, y0, panel_w, side_k, label, col, side, eng,
                     result, battle, max_power, max_ships):
    ax.text(x0 + 12, y0 + 10, label, color=col, fontsize=11, fontweight="bold", va="center")
    bx, bw, bh = x0 + 52, panel_w - 52 - 148, 14
    ax.add_patch(Rectangle((bx, y0 + 3), bw, bh, facecolor=BAR_BG, edgecolor="none"))
    pw = float(side.get("power") or 0.0)
    if pw > 0:
        ax.add_patch(Rectangle((bx, y0 + 3), max(2.0, bw * min(1.0, pw / max(1.0, max_power))), bh,
                               facecolor=col, edgecolor="none"))
    ax.text(x0 + panel_w - 12, y0 + 10,
            f"PWR {_format_power(pw)}  S {side.get('ships', 0)}",
            color=TEXT, fontsize=9, ha="right", va="center")
    sy2 = y0 + 21
    ax.add_patch(Rectangle((bx, sy2), bw, 5, facecolor=BAR_BG, edgecolor="none"))
    sn = int(side.get("ships") or 0)
    if sn > 0:
        ax.add_patch(Rectangle((bx, sy2), max(2.0, bw * min(1.0, sn / max(1, max_ships))), 5,
                               facecolor=col, edgecolor="none", alpha=0.7))
    bx_badge = bx
    for txt, bcol in _badges(side_k, side, eng, result):
        wdt = 6 * len(txt) + 8
        ax.add_patch(Rectangle((bx_badge, sy2 + 9), wdt, 12, facecolor=bcol,
                               edgecolor="none", alpha=0.18))
        ax.text(bx_badge + 4, sy2 + 15, txt, color=bcol, fontsize=7.5,
                fontweight="bold", va="center")
        bx_badge += wdt + 5
    tot = _side_totals(side, battle, side_k)
    if tot:
        txt = (f"DMG {tot['dmg_out']:.0f}/{tot['dmg_in']:.0f}  HIT {tot['hits']} "
               f"MISS {tot['misses']} EVA {tot['evades']}  LOST {tot['lost']}")
    else:
        txt = "NO COMBAT STATS"
    ax.text(x0 + 12, y0 + 48, txt, color=MUTED, fontsize=7.5, va="center")
    live = 0
    for f in side.get("fleets") or []:
        live += len(f.get("ships") or [])
    ax.text(x0 + 12, y0 + 62, f"SHIP POSITIONS IN FRAME: {live}", color=MUTED,
            fontsize=7.5, va="center")


def _render_summary_png(run_dir: Path, run_meta, samples, battle_by_arena, arenas,
                        frozen: dict) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    n = len(arenas)
    max_power = {a["arena"]: 1.0 for a in arenas}
    max_ships = {a["arena"]: 1 for a in arenas}
    for s in samples:
        for e in s.get("engagements") or []:
            aid = e["arena"]
            for side_k in ("attacker", "defender"):
                side = e.get(side_k) or {}
                max_power[aid] = max(max_power[aid], float(side.get("power") or 0.0))
                max_ships[aid] = max(max_ships[aid], int(side.get("ships") or 0))
    last_sample = samples[-1] if samples else {"day": 0, "k": 0, "engagements": []}
    engs = {}
    for e in last_sample.get("engagements") or []:
        aid = e["arena"]
        engs[aid] = frozen.get(aid, e)
    for aid, e in frozen.items():
        engs.setdefault(aid, e)

    if n > 8:
        cols = min(10, max(4, int(math.ceil(math.sqrt(n * 1.8)))))
        rows = int(math.ceil(n / cols))
        cw, ch = 154, 92
        width = cols * cw + 32
        height = rows * ch + 84
        fig = plt.figure(figsize=(width / DPI, height / DPI), dpi=DPI, facecolor=BG)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, width)
        ax.set_ylim(height, 0)
        ax.axis("off")
        ax.text(16, 24, f"STELLARIS FLEET COMBAT SUBTASK - SUMMARY ({n} ARENAS)",
                color=TEXT, fontsize=15, fontweight="bold", va="center")
        ax.text(width - 16, 24, f"DAY {last_sample.get('day', 0)}", color=TEXT,
                fontsize=12, ha="right", va="center")
        ax.add_patch(Rectangle((16, 40), width - 32, 2, facecolor=PANEL_BORDER,
                               edgecolor="none"))
        for idx, a in enumerate(arenas):
            aid = a["arena"]
            r, c = idx // cols, idx % cols
            x0, y0 = 16 + c * cw, 54 + r * ch
            e = engs.get(aid, {})
            phase = e.get("phase", "preparing")
            res = e.get("result") or {}
            out = res.get("outcome") or phase
            if phase == "ended" and res.get("outcome") in ("attacker_win", "defender_win"):
                col = GREEN
            elif phase == "ended":
                col = YELLOW
            elif phase == "fighting":
                col = RED
            else:
                col = MUTED
            ax.add_patch(Rectangle((x0, y0), cw - 6, ch - 6, facecolor=PANEL,
                                   edgecolor=PANEL_BORDER, linewidth=0.8))
            ax.text(x0 + 6, y0 + 13, f"#{aid} S{a['system_id']} C{a['country_id']}",
                    color=TEXT, fontsize=7.5, fontweight="bold", va="center")
            ax.text(x0 + 6, y0 + 28, OUTCOME_LABEL.get(out, str(out).upper()),
                    color=col, fontsize=6.8, fontweight="bold", va="center")
            ap = float((e.get("attacker") or {}).get("power") or 0.0)
            dp = float((e.get("defender") or {}).get("power") or 0.0)
            ax.text(x0 + 6, y0 + 42, f"A {_format_power(ap)} D {_format_power(dp)}",
                    color=MUTED, fontsize=6.3, va="center")
            if res.get("duration_days") is not None:
                ax.text(x0 + 6, y0 + 56, f"{res.get('duration_days')}d {res.get('loser_status') or ''}",
                        color=MUTED, fontsize=6.0, va="center")
            # tiny power bars
            bx, bw = x0 + 6, cw - 18
            mp = max(1.0, ap, dp)
            ax.add_patch(Rectangle((bx, y0 + 64), bw * min(1.0, ap / mp), 4,
                                   facecolor=ATK, edgecolor="none"))
            ax.add_patch(Rectangle((bx, y0 + 70), bw * min(1.0, dp / mp), 4,
                                   facecolor=DEF, edgecolor="none"))
        p = run_dir / "summary.png"
        fig.savefig(p, facecolor=BG, dpi=DPI)
        plt.close(fig)
        return p

    fig = plt.figure(figsize=(WIDTH / DPI, HEIGHT / DPI), dpi=DPI, facecolor=BG)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, WIDTH)
    ax.set_ylim(HEIGHT, 0)
    ax.axis("off")
    margin_x, top, bottom, gap = 18, 68, 34, 12
    ax.text(margin_x, 26, "STELLARIS FLEET COMBAT SUBTASK - SUMMARY", color=TEXT,
            fontsize=17, fontweight="bold", va="center")
    ax.text(WIDTH - margin_x, 26, f"DAY {last_sample.get('day', 0)}   ARENAS {n}",
            color=TEXT, fontsize=13, ha="right", va="center")
    ax.add_patch(Rectangle((margin_x, 46), WIDTH - 2 * margin_x, 2, facecolor=PANEL_BORDER,
                           edgecolor="none"))
    cols = 2 if n > 1 else 1
    rows = int(math.ceil(n / cols))
    panel_w = (WIDTH - 2 * margin_x - (cols - 1) * gap) / cols
    panel_h = (HEIGHT - top - bottom - (rows - 1) * gap) / rows
    for idx, a in enumerate(arenas):
        aid = a["arena"]
        r, c = idx // cols, idx % cols
        x0 = margin_x + c * (panel_w + gap)
        y0 = top + r * (panel_h + gap)
        eng = engs.get(aid, {})
        phase = eng.get("phase", "preparing")
        result = eng.get("result") or {}
        ax.add_patch(Rectangle((x0, y0), panel_w, panel_h, facecolor=PANEL,
                               edgecolor=PANEL_BORDER, linewidth=1.2))
        ax.text(x0 + 12, y0 + 18,
                f"ARENA #{aid}  SYS {a['system_id']} (OWNER C{a.get('owner_id')})  "
                f"VS COUNTRY {a['country_id']}",
                color=TEXT, fontsize=10.5, fontweight="bold", va="center")
        phase_color = RED if phase == "fighting" else (GREEN if phase == "ended" else MUTED)
        ax.text(x0 + panel_w - 12, y0 + 18, phase.upper(), color=phase_color,
                fontsize=10, fontweight="bold", ha="right", va="center")
        _draw_side_block(ax, Rectangle, x0, y0 + 34, panel_w, "attacker", "ATK", ATK,
                         eng.get("attacker") or {}, eng, result, battle_by_arena.get(aid),
                         max_power[aid], max_ships[aid])
        _draw_side_block(ax, Rectangle, x0, y0 + 110, panel_w, "defender", "DEF", DEF,
                         eng.get("defender") or {}, eng, result, battle_by_arena.get(aid),
                         max_power[aid], max_ships[aid])
        hx0, hy0 = x0 + 52, y0 + panel_h - 78
        hw, hh = panel_w - 52 - 12, 40
        ax.add_patch(Rectangle((hx0, hy0), hw, hh, facecolor="#0e141e",
                               edgecolor=PANEL_BORDER, linewidth=0.6))
        ax.text(hx0 + 6, hy0 + 10, "POWER HISTORY", color=MUTED, fontsize=7, va="center")
        mp = max_power[aid] or 1.0
        history = {"attacker": [], "defender": []}
        for s in samples:
            for e in s.get("engagements") or []:
                if e.get("arena") == aid:
                    for sk in history:
                        history[sk].append(float((e.get(sk) or {}).get("power") or 0.0))
        total_n = max(1, len(samples))
        for sk, col in (("attacker", ATK), ("defender", DEF)):
            vals = history[sk]
            if len(vals) >= 2:
                xs = [hx0 + 6 + (hw - 12) * i / max(1, total_n - 1) for i in range(len(vals))]
                ys = [hy0 + hh - 5 - (hh - 18) * min(1.0, v / mp) for v in vals]
                ax.plot(xs, ys, color=col, linewidth=1.6)
        if phase == "ended" and result:
            ol = OUTCOME_LABEL.get(result.get("outcome"), str(result.get("outcome")).upper())
            loser = result.get("loser_status")
            extra = ""
            if result.get("loser_side"):
                extra = f"  ({str(result.get('loser_side')).upper()} {str(loser).upper()})"
            col = GREEN if result.get("outcome") in ("attacker_win", "defender_win") else YELLOW
            ax.text(x0 + panel_w - 12, y0 + panel_h - 18, "RESULT: " + ol + extra,
                    color=col, fontsize=10.5, fontweight="bold", ha="right", va="center")
    p = run_dir / "summary.png"
    fig.savefig(p, facecolor=BG, dpi=DPI)
    plt.close(fig)
    return p


def _nice_step(span: float) -> float:
    if span <= 0:
        return 1.0
    raw = span / 6.0
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _ships_in_eng(eng: dict) -> dict[int, dict]:
    out = {}
    for side_k in ("attacker", "defender"):
        for f in (eng.get(side_k) or {}).get("fleets") or []:
            for s in f.get("ships") or []:
                sid = s.get("ship_id")
                if sid is None:
                    continue
                rec = dict(s)
                rec["_side"] = side_k
                out[int(sid)] = rec
    return out


def _render_arena_video(run_dir: Path, arena: dict, samples: list[dict],
                        battle: dict | None, fps: int, video: str, keep_raw: bool,
                        trail_days: int = 10) -> dict:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle, Polygon

    aid = arena["arena"]
    series = []
    end_idx = len(samples) - 1
    for idx, s in enumerate(samples):
        eng = next((e for e in (s.get("engagements") or []) if e.get("arena") == aid), None)
        if not eng:
            continue
        series.append((idx, s, eng))
        if eng.get("phase") == "ended":
            end_idx = idx
            break
    series = [(idx, s, e) for idx, s, e in series if idx <= end_idx]
    if not series:
        return {"arena": aid, "skipped": "no samples"}

    xs, ys = [], []
    has_ships = False
    for _, _, e in series:
        for sid, rec in _ships_in_eng(e).items():
            has_ships = True
            xs.append(float(rec.get("x") or 0.0))
            ys.append(float(rec.get("y") or 0.0))
    if xs:
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        pad_x = max(5.0, (xmax - xmin) * 0.08)
        pad_y = max(5.0, (ymax - ymin) * 0.08)
        xmin -= pad_x; xmax += pad_x; ymin -= pad_y; ymax += pad_y
    else:
        xmin, xmax, ymin, ymax = -60.0, 60.0, 40.0, 140.0

    max_power, max_ships = 1.0, 1
    for _, _, e in series:
        for sk in ("attacker", "defender"):
            side = e.get(sk) or {}
            max_power = max(max_power, float(side.get("power") or 0.0))
            max_ships = max(max_ships, int(side.get("ships") or 0))

    raw_path = run_dir / f"battle_{aid}_frames.rgb"
    fh_raw = open(raw_path, "wb")
    frame_count = 0
    trails: dict[int, list[tuple[float, float]]] = {}
    trail_side: dict[int, str] = {}
    missing: dict[int, tuple[float, float, str]] = {}
    seen: set[int] = set()
    ship_colors: dict[int, str] = {}

    def color_for(side_k: str, sid: int) -> str:
        key = (side_k, sid)
        if key not in ship_colors:
            pal = ATK_PALETTE if side_k == "attacker" else DEF_PALETTE
            ship_colors[key] = pal[len([k for k in ship_colors if k[0] == side_k]) % len(pal)]
        return ship_colors[key]

    def draw_frame(day, k, total_k, eng):
        fs = 1.0
        fig = plt.figure(figsize=(WIDTH / DPI, HEIGHT / DPI), dpi=DPI, facecolor=BG)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, WIDTH)
        ax.set_ylim(HEIGHT, 0)
        ax.axis("off")
        phase = eng.get("phase", "preparing")
        result = eng.get("result") or {}
        cold = RED if phase == "fighting" else (GREEN if phase == "ended" else MUTED)
        ax.text(24, 26, f"ARENA #{aid}  SYS {arena['system_id']} (OWNER C{arena.get('owner_id')})  "
                        f"VS COUNTRY {arena['country_id']}",
                color=TEXT, fontsize=15, fontweight="bold", va="center")
        ax.text(WIDTH - 24, 26, f"DAY {day}  FRAME {k}/{total_k}  {phase.upper()}",
                color=cold, fontsize=12, fontweight="bold", ha="right", va="center")
        ax.add_patch(Rectangle((24, 44), WIDTH - 48, 2, facecolor=PANEL_BORDER, edgecolor="none"))
        # map panel
        mx0, my0, mw, mh = 24, 60, 690, 626
        ax.add_patch(Rectangle((mx0, my0), mw, mh, facecolor="#0e141e",
                               edgecolor=PANEL_BORDER, linewidth=1.2))
        ax.text(mx0 + 12, my0 + 16, "TRAJECTORIES (X/Y)", color=TEXT,
                fontsize=9.5, fontweight="bold", va="center")
        ax.text(mx0 + mw - 12, my0 + 16,
                f"SIZE CORV<FRIG<DEST<CRUIS<BB  LINE=VELOCITY  FADED=TRAIL({int(trail_days)}d)",
                color=MUTED, fontsize=6.8, ha="right", va="center")
        ix0, iy0, iw, ih = mx0 + 16, my0 + 30, mw - 32, mh - 46
        sx_span = max(1e-6, xmax - xmin)
        sy_span = max(1e-6, ymax - ymin)
        scale = min(iw / sx_span, ih / sy_span)
        cx_w = (xmin + xmax) / 2.0
        cy_w = (ymin + ymax) / 2.0
        cx_p = ix0 + iw / 2.0
        cy_p = iy0 + ih / 2.0

        def to_px(wx, wy):
            return (cx_p + (wx - cx_w) * scale, cy_p - (wy - cy_w) * scale)

        step = _nice_step(max(sx_span, sy_span))
        gx = math.ceil(xmin / step) * step
        while gx <= xmax:
            px, _ = to_px(gx, cy_w)
            ax.plot([px, px], [iy0, iy0 + ih], color="#182334", linewidth=0.6, zorder=0)
            ax.text(px, iy0 + ih + 8, f"{gx:.0f}", color=MUTED, fontsize=6.5, ha="center", va="center")
            gx += step
        gy = math.ceil(ymin / step) * step
        while gy <= ymax:
            _, py = to_px(cx_w, gy)
            ax.plot([ix0, ix0 + iw], [py, py], color="#182334", linewidth=0.6, zorder=0)
            ax.text(ix0 - 4, py, f"{gy:.0f}", color=MUTED, fontsize=6.5, ha="right", va="center")
            gy += step
        ax.add_patch(Rectangle((ix0, iy0), iw, ih, facecolor="none",
                               edgecolor=PANEL_BORDER, linewidth=0.8))

        current = _ships_in_eng(eng)
        trail_len = max(2, int(trail_days))
        for sid, rec in current.items():
            side_k = rec["_side"]
            x, y = float(rec.get("x") or 0.0), float(rec.get("y") or 0.0)
            pts = trails.setdefault(sid, [])
            pts.append((x, y))
            if len(pts) > trail_len:
                del pts[:len(pts) - trail_len]
            trail_side[sid] = side_k
            seen.add(sid)
            missing.pop(sid, None)
        for sid in list(seen):
            if sid not in current and sid in trails:
                lx, ly = trails[sid][-1]
                missing[sid] = (lx, ly, trail_side.get(sid, "attacker"))
        # draw trails
        for sid, pts in trails.items():
            if len(pts) >= 2:
                col = color_for(trail_side.get(sid, "attacker"), sid)
                pix = [to_px(x, y) for x, y in pts]
                ax.plot([p[0] for p in pix], [p[1] for p in pix], color=col,
                        linewidth=1.7, alpha=0.55, solid_capstyle="round", zorder=2)
        # draw missing ships
        for sid, (lx, ly, side_k) in missing.items():
            px, py = to_px(lx, ly)
            col = color_for(side_k, sid)
            r = 4
            ax.plot([px - r, px + r], [py - r, py + r], color=col, linewidth=1.5, alpha=0.8, zorder=3)
            ax.plot([px - r, px + r], [py + r, py - r], color=col, linewidth=1.5, alpha=0.8, zorder=3)
            ax.text(px + 5, py - 5, f"X{sid % 1000}", color=col, fontsize=5.8, alpha=0.8, zorder=4)
        # draw current ships
        for sid, rec in current.items():
            side_k = rec["_side"]
            col = color_for(side_k, sid)
            x, y = float(rec.get("x") or 0.0), float(rec.get("y") or 0.0)
            px, py = to_px(x, y)
            fx = float(rec.get("forward_x") or 0.0)
            fy = float(rec.get("forward_y") or 0.0)
            fn = math.hypot(fx, fy)
            if fn < 1e-6:
                ang = float(rec.get("rotation") or 0.0)
                fx, fy = math.cos(ang), math.sin(ang)
                fn = 1.0
            fx /= fn; fy /= fn
            # screen direction: world y up -> pixel y down
            ux, uy = fx, -fy
            nx, ny = -uy, ux
            size = SHIP_SIZE_PX.get(str(rec.get("ship_size") or "").lower(), 8.0)
            tip = (px + ux * size, py + uy * size)
            b1 = (px - ux * size * 0.65 + nx * size * 0.55, py - uy * size * 0.65 + ny * size * 0.55)
            b2 = (px - ux * size * 0.65 - nx * size * 0.55, py - uy * size * 0.65 - ny * size * 0.55)
            ax.add_patch(Polygon([tip, b1, b2], closed=True, facecolor=col,
                                 edgecolor="#ffffff", linewidth=1.0 if size >= 10 else 0.6, zorder=5))
            if size >= 10:
                ax.text(px + 7, py - 7, "BB" if size >= 14 else "CA", color=col,
                        fontsize=6.2, fontweight="bold", zorder=6)
            speed = float(rec.get("speed") or 0.0)
            vlen = 9.0 + min(20.0, speed * 1.1)
            ax.plot([px, px + ux * vlen], [py, py + uy * vlen], color=col,
                    linewidth=1.2, alpha=0.85, zorder=4)
            ax.text(px + ux * 11, py + uy * 11, str(sid % 1000), color=col,
                    fontsize=5.8, alpha=0.9, zorder=6, ha="center", va="center")
        if not has_ships and not current:
            ax.text(ix0 + iw / 2, iy0 + ih / 2, "SHIP KINEMATICS UNAVAILABLE",
                    color=MUTED, fontsize=11, ha="center", va="center")

        # right info panel
        rx0, ry0, rw, rh = 736, 60, 520, 626
        ax.add_patch(Rectangle((rx0, ry0), rw, rh, facecolor=PANEL,
                               edgecolor=PANEL_BORDER, linewidth=1.2))
        ax.text(rx0 + 14, ry0 + 24, f"ARENA #{aid}  SYS {arena['system_id']}",
                color=TEXT, fontsize=13, fontweight="bold", va="center")
        ax.text(rx0 + 14, ry0 + 44, f"VS COUNTRY {arena['country_id']}  |  PHASE {phase.upper()}",
                color=cold, fontsize=9.5, fontweight="bold", va="center")
        ax.add_patch(Rectangle((rx0 + 14, ry0 + 58), rw - 28, 1,
                               facecolor=PANEL_BORDER, edgecolor="none"))
        _draw_side_block(ax, Rectangle, rx0, ry0 + 76, rw, "attacker", "ATK", ATK,
                         eng.get("attacker") or {}, eng, result, battle, max_power, max_ships)
        _draw_side_block(ax, Rectangle, rx0, ry0 + 164, rw, "defender", "DEF", DEF,
                         eng.get("defender") or {}, eng, result, battle, max_power, max_ships)
        # ship position summary
        ax.text(rx0 + 14, ry0 + 262, "SHIP STATE", color=TEXT, fontsize=9.5,
                fontweight="bold", va="center")
        yline = ry0 + 282
        for sk, col in (("attacker", ATK), ("defender", DEF)):
            side = eng.get(sk) or {}
            ships = [s for f in (side.get("fleets") or []) for s in (f.get("ships") or [])]
            if ships:
                sp = [float(s.get("speed") or 0.0) for s in ships]
                heading = [float(s.get("heading_deg") or 0.0) for s in ships]
                txt = (f"{'ATK' if sk == 'attacker' else 'DEF'}: {len(ships)} ships  "
                       f"SPD AVG {sum(sp) / len(sp):.1f} MAX {max(sp):.1f}")
                ax.text(rx0 + 14, yline, txt, color=col, fontsize=8, va="center")
                yline += 16
            else:
                ax.text(rx0 + 14, yline, f"{'ATK' if sk == 'attacker' else 'DEF'}: no ship positions",
                        color=MUTED, fontsize=8, va="center")
                yline += 16
        # result banner
        if phase == "ended" and result:
            ol = OUTCOME_LABEL.get(result.get("outcome"), str(result.get("outcome")).upper())
            col = GREEN if result.get("outcome") in ("attacker_win", "defender_win") else YELLOW
            ex = ""
            if result.get("outcome") == "both_left":
                ex = "  (BOTH MIA / LEFT)"
            elif result.get("loser_side"):
                ex = f"  ({str(result.get('loser_side')).upper()} {str(result.get('loser_status')).upper()})"
            ax.text(rx0 + rw / 2, ry0 + rh - 38, "RESULT: " + ol + ex, color=col,
                    fontsize=13, fontweight="bold", ha="center", va="center")
        elif phase == "fighting":
            ax.text(rx0 + rw / 2, ry0 + rh - 38, "BATTLE IN PROGRESS", color=RED,
                    fontsize=12, fontweight="bold", ha="center", va="center")
        # footer progress
        fx, fy, fw = 24, HEIGHT - 18, WIDTH - 48
        ax.add_patch(Rectangle((fx, fy), fw, 6, facecolor=BAR_BG, edgecolor="none"))
        frac = min(1.0, max(0.0, (k - 1) / max(1, total_k - 1)))
        ax.add_patch(Rectangle((fx, fy), max(2.0, fw * frac), 6, facecolor=ATK, edgecolor="none"))
        ax.text(fx, fy - 6, f"BATTLE TRAJECTORY  DAY {day}  FRAME {k}/{total_k}",
                color=MUTED, fontsize=7.2, va="bottom")
        ax.text(fx + fw, fy - 6, "BLUE=ATTACKER  RED=DEFENDER",
                color=MUTED, fontsize=7.2, ha="right", va="bottom")
        fig.canvas.draw()
        import numpy as np
        arr = np.asarray(fig.canvas.buffer_rgba())
        rgb = arr[:, :, :3].tobytes()
        rgba = arr.copy()
        plt.close(fig)
        return rgb, rgba

    try:
        first_rgb = last_rgb = final_rgba = None
        total_frames = len(series)
        for frame_i, (idx, s, eng) in enumerate(series):
            day = int(s.get("day", 0))
            k = frame_i + 1
            rgb, rgba = draw_frame(day, k, total_frames, eng)
            if first_rgb is None:
                first_rgb = rgb
                for _ in range(2):
                    fh_raw.write(rgb); frame_count += 1
            fh_raw.write(rgb); frame_count += 1
            last_rgb, final_rgba = rgb, rgba
        hold = max(1, int(round(2.0 * max(1, int(fps)))))
        for _ in range(hold):
            fh_raw.write(last_rgb); frame_count += 1
        fh_raw.close()
        try:
            from PIL import Image
            Image.fromarray(final_rgba[:, :, :3]).save(run_dir / f"battle_{aid}_last.png")
        except Exception:
            pass
        want_gif = video in ("both", "gif") and ffmpeg_available()
        want_mp4 = video in ("both", "mp4") and ffmpeg_available()
        res = encode_video(raw_path, WIDTH, HEIGHT, fps,
                           out_gif=(run_dir / f"battle_{aid}.gif") if want_gif else None,
                           out_mp4=(run_dir / f"battle_{aid}.mp4") if want_mp4 else None,
                           gif_width=960)
        out = {"arena": aid, "frames": frame_count, **res}
        if keep_raw:
            out["raw"] = str(raw_path)
        else:
            try:
                raw_path.unlink()
            except Exception:
                pass
        return out
    except Exception:
        try:
            fh_raw.close()
        except Exception:
            pass
        raise


def render_run(run_dir: Path | str, fps: int = 4, video: str = "both",
               keep_raw: bool = False, max_battles: int = 0,
               trail_days: int = 10) -> dict:
    run_dir = Path(run_dir)
    run_meta, samples, battles, battle_by_arena, arenas = _load_run(run_dir)
    if not samples:
        raise RuntimeError(f"no samples in {run_dir / 'samples.jsonl'}")
    # final frozen states for summary
    frozen = {}
    fixed = set()
    for s in samples:
        for e in s.get("engagements") or []:
            aid = e.get("arena")
            if aid in fixed:
                continue
            frozen[aid] = e
            if e.get("phase") == "ended":
                fixed.add(aid)
    summary_png = _render_summary_png(run_dir, run_meta, samples, battle_by_arena,
                                      arenas, frozen)
    result = {"summary_png": str(summary_png), "battles": []}
    if video != "none":
        to_render = arenas if int(max_battles) == 0 else arenas[:int(max_battles)]
        result["total_arenas"] = len(arenas)
        result["videos_rendered"] = len(to_render)
        for a in to_render:
            aid = a["arena"]
            try:
                info = _render_arena_video(run_dir, a, samples, battle_by_arena.get(aid),
                                           fps=fps, video=video, keep_raw=keep_raw,
                                           trail_days=trail_days)
                result["battles"].append(info)
            except Exception as exc:
                result["battles"].append({"arena": aid, "error": repr(exc)})
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m subtasks.combat.render")
    ap.add_argument("run_dir")
    ap.add_argument("--fps", type=int, default=4)
    ap.add_argument("--video", choices=["both", "gif", "mp4", "none"], default="both")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--trail-days", type=int, default=10,
                    help="how many sampled days of ship trail to keep drawn per frame")
    args = ap.parse_args(argv)
    try:
        out = render_run(args.run_dir, fps=args.fps, video=args.video, keep_raw=args.keep_raw,
                         trail_days=args.trail_days)
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"render failed: {exc!r}")
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
