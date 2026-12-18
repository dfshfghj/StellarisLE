from __future__ import annotations

import argparse
import importlib
import sys

REGISTRY = {
    "combat": "subtasks.combat.run",
    "fleet_war": "subtasks.fleet_war.run",
}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="python -m subtasks",
        description="Run a Stellaris training-data subtask. Use '<subtask> --help' for options.")
    parser.add_argument("subtask", nargs="?", choices=sorted(REGISTRY.keys()),
                        help="subtask to run")
    if not argv or argv[0] in ("-h", "--help"):
        parser.print_help()
        return 0
    args = parser.parse_args([argv[0]])
    mod = importlib.import_module(REGISTRY[args.subtask])
    return mod.main(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
