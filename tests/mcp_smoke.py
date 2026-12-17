"""Smoke-test one batch of MCP tools against the running game (inside WSL).

    python3 tests/mcp_smoke.py [tool ...]

Starts `python3 -m linux_mcp.server`, performs initialize, then calls each tool (default:
the migrated module read tools) and prints the JSON answer (truncated).  Exit code 1 if any
call reports isError.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT = [
    ("stellaris_obs_bridge", {}),
    ("stellaris_obs_screen", {}),
    ("stellaris_get_status", {}),
    ("stellaris_get_resources", {}),
    ("stellaris_get_research_state", {}),
    ("stellaris_get_contacts", {}),
    ("stellaris_get_market", {}),
    ("stellaris_get_discoveries", {}),
    ("stellaris_get_government", {}),
    ("stellaris_get_civics", {}),
    ("stellaris_get_edicts", {}),
    ("stellaris_get_traditions", {}),
    ("stellaris_get_species", {}),
    ("stellaris_get_leaders", {}),
    ("stellaris_get_armies", {}),
    ("stellaris_get_fleets", {}),
    ("stellaris_get_military_fleets", {}),
    ("stellaris_get_civilian_fleets", {}),
    ("stellaris_get_galaxy_overview", {}),
    ("stellaris_get_ship_design_catalog", {}),
    ("stellaris_get_ship_designs", {}),
    ("stellaris_get_situation_log", {}),
]

LIMIT = 1600


def main():
    argv = sys.argv[1:]
    brief = "--brief" in argv
    argv = [a for a in argv if a != "--brief"]
    calls = DEFAULT if not argv else [(a, {}) for a in argv]
    limit = 320 if brief else LIMIT
    env = dict(os.environ)
    p = subprocess.Popen([sys.executable, "-m", "linux_mcp.server"], cwd=ROOT,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env)

    def rpc(i, method, params=None):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method,
                                  "params": params or {}}) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())

    rpc(0, "initialize", {"protocolVersion": "2024-11-05"})
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    p.stdin.flush()

    bad = 0
    for i, (name, args) in enumerate(calls, 1):
        r = rpc(i, "tools/call", {"name": name, "arguments": args})
        res = r.get("result") or {}
        text = (res.get("content") or [{}])[0].get("text", "")
        err = res.get("isError", True)
        bad += 1 if err else 0
        print(f"== {name} err={err}")
        print(text[:limit] + (" ..." if len(text) > limit else ""))
    p.stdin.close()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
