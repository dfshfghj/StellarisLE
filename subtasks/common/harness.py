from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT, REPO_ROOT / "scripts", REPO_ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from e2e_test import MCPClient  # noqa: E402
from rl.engine_client import EngineClient  # noqa: E402


class GameSession:
    def __init__(self, timeout: float = 120.0, engine_timeout: float = 90.0,
                 speed: int = 5, echo_console: bool = True):
        self.mcp = MCPClient(timeout=timeout)
        self.ec = EngineClient(timeout=engine_timeout)
        self.speed = int(speed)
        self.echo_console = echo_console
        self.cur_day = int(self.ec.hello().get("game_day", 0))
        # Wars replayed through ``observe(war_ids=...)``; refilled by every observe().
        self.last_tracked_wars: list[dict] = []
        self.last_war_terminals: list[dict] = []

    def log(self, *args: Any) -> None:
        print(*args, flush=True)

    def call(self, name: str, args: dict | None = None) -> Any:
        r = self.mcp.call(name, args or {})
        if r.is_error:
            raise RuntimeError(f"MCP {name} failed: {r.text[:500]}")
        return r.body

    def hello(self) -> dict:
        return self.ec.hello()

    def console(self, command: str) -> Any:
        r = self.call("run_console", {"command": command})
        if self.echo_console:
            self.log(f"CON> {command[:180]}")
        return r

    def dismiss_events(self) -> int:
        r = self.call("get_active_events")
        if isinstance(r, list):
            evs = r
        elif isinstance(r, dict):
            evs = r.get("events") or r.get("windows") or r.get("active_events") or []
        else:
            evs = []
        n = 0
        for e in evs or []:
            if not isinstance(e, dict) or "window_id" not in e:
                continue
            idxs = []
            for o in e.get("options") or []:
                if isinstance(o, dict):
                    if o.get("is_valid", True) or o.get("index") is not None:
                        idxs.append(int(o.get("index", 0)))
                elif isinstance(o, int):
                    idxs.append(o)
            if 0 not in idxs:
                idxs = [0] + idxs
            if not idxs:
                idxs = [0, 1, 2, 3]
            for oi in idxs:
                rr = self.mcp.call("resolve_event", {"window_id": e.get("window_id"),
                                                    "option_index": int(oi)})
                if not rr.is_error:
                    n += 1
                    break
        return n

    def advance(self, days: int = 1, speed: int | None = None,
                timeout_ms: int = 90000) -> int:
        target = self.cur_day + int(days)
        speed = self.speed if speed is None else int(speed)
        for attempt in range(12):
            res = self.ec.advance(days=target - self.cur_day, timeout_ms=timeout_ms, speed=speed)
            nd = int(res.get("day", self.cur_day))
            popup = res.get("popup")
            if popup and nd <= self.cur_day:
                self.dismiss_events()
                continue
            self.cur_day = nd
            if self.cur_day >= target:
                break
            if popup:
                self.dismiss_events()
                continue
            if attempt > 2:
                break
        return self.cur_day

    def observe(self, country_ids: Iterable[int], war_ids=None) -> dict[int, dict]:
        ids = list(country_ids)
        res = self.ec.observe(ids, war_ids=war_ids)
        self.last_tracked_wars = res.get("tracked_wars") or []
        self.last_war_terminals = res.get("war_terminals") or []
        cs = res.get("countries") or []
        out = {int(o.get("country_id")): o for o in cs if o.get("country_id") is not None}
        for cid in ids:
            if cid not in out:
                try:
                    rr = self.ec.observe([cid], war_ids=war_ids) or {}
                    rows = rr.get("countries") or []
                    if rows:
                        out[cid] = rows[0]
                    if rr.get("tracked_wars") is not None:
                        self.last_tracked_wars = rr.get("tracked_wars") or []
                    if rr.get("war_terminals") is not None:
                        self.last_war_terminals = rr.get("war_terminals") or []
                except Exception:
                    pass
        return out

    def observe_fleets(self, country_ids: Iterable[int], war_ids=None) -> dict[int, dict]:
        ids = list(country_ids)
        res = self.ec.observe_fleets(ids, war_ids=war_ids)
        if res.get("tracked_wars") is not None:
            self.last_tracked_wars = res.get("tracked_wars") or []
        if res.get("war_terminals") is not None:
            self.last_war_terminals = res.get("war_terminals") or []
        cs = res.get("countries") or []
        out = {int(o.get("country_id")): o for o in cs if o.get("country_id") is not None}
        for cid in ids:
            if cid not in out:
                try:
                    rr = self.ec.observe_fleets([cid]).get("countries") or []
                    if rr:
                        out[cid] = rr[0]
                except Exception:
                    pass
        return out

    def get_fleets(self) -> list[dict]:
        r = self.call("get_fleets")
        return (r.get("fleets") or []) if isinstance(r, dict) else []

    def get_ship_designs(self) -> Any:
        return self.call("get_ship_designs")

    def get_system(self, system_id: int) -> Any:
        return self.call("get_system", {"system_id": int(system_id)})

    def save_game(self, name: str) -> dict:
        return self.ec.savegame(name) or {}

    def load_save(self, path: str, wait_ms: int = 30000) -> dict:
        res = self.ec.loadsave(path, wait_ms=int(wait_ms)) or {}
        if res.get("loaded"):
            day = res.get("day")
            if day is None:
                day = int(self.ec.hello().get("game_day", self.cur_day))
            self.cur_day = int(day)
        return res

    def close(self) -> None:
        try:
            self.mcp.close()
        except Exception:
            pass


def military_fleet_rows(country_obs: dict) -> list[dict]:
    out = []
    for x in country_obs.get("fleets") or []:
        cls = str(x.get("ship_class") or "")
        if cls.startswith("shipclass_military") or cls == "shipclass_starbase":
            if (x.get("ship_count") or 0) > 0 or cls == "shipclass_starbase":
                out.append(x)
    return out


def write_jsonl_line(fh, obj: Any) -> None:
    fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    fh.flush()


def run_loader(script: str, log_path: Path, timeout: int = 180) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as lf:
        p = subprocess.run(["bash", script], stdout=lf, stderr=subprocess.STDOUT, timeout=timeout)
    return p.returncode
