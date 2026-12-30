"""Stellaris MCP server for the Linux (WSL) build.

The observation bridge is an abstract Unix socket inside the game's network namespace,
so this server runs inside WSL and speaks MCP over stdio to the client on the host:

    cd <repo-root>
    python3 -m linux_mcp.server

Example MCP client entry (Windows):

    command = wsl.exe
    args    = ["-d", "Ubuntu", "-u", "root", "-e", "bash", "-lc",
               "cd <repo-root> && exec python3 -m linux_mcp.server"]

Environment:
    LE_OBS_SOCK   bridge socket name   (default: le_obs)
    LE_MCP_STUBS  "0" hides the ref tool stubs from tools/list (default: on)
    LE_MCP_LOG    append the server log to this file instead of stderr

Transport is newline-delimited JSON-RPC on stdin/stdout; logs go to stderr only.
"""
import os
import sys

from .jsonrpc import McpServer
from .tools import register

INSTRUCTIONS = """Stellaris 4.5.2 (native Linux build) control server, stage 1: observation.

Implemented tools read the running game through the lible_obs bridge:
stellaris_get_status (partial), stellaris_get_resources, stellaris_set_paused/set_speed,
stellaris_obs_bridge/screen/gstate/idler/country/db/ids/read/rva/regions, and the generic
batch-table readers stellaris_sdk_info/sdk_fields/sdk_symbols/entity_list/entity
(2,266 offsets over 408 classes + 716 addresses).
All other stellaris_* names from the Windows MCP exist as stubs and answer
not_implemented_on_linux with the ref bridge method they need; they will be filled in as
entity offsets are ported (linux_bridge/sdk_linux_452_*.hpp) and a main-thread action path exists.

The game must be running with the minimal headless environment's lible_obs.so (LD_PRELOAD);
starts it straight into a save (no front-end clicks).
"""


def _logger(path):
    if not path:
        return lambda msg: print(msg, file=sys.stderr, flush=True)

    def log(msg):
        with open(path, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    return log


def main():
    server = McpServer("stellaris-linux-mcp", "0.1.0", INSTRUCTIONS,
                       _logger(os.environ.get("LE_MCP_LOG")))
    implemented, stubs = register(server)
    server.log(f"ready: {implemented} implemented, {stubs} stubs, "
               f"socket @{os.environ.get('LE_OBS_SOCK', 'le_obs')}")
    server.serve()


if __name__ == "__main__":
    main()
