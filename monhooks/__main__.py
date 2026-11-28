"""Command-line entry point."""

import argparse
import json
import os
import signal
import sys

from .engine import Engine, status
from .ledger import check
from .modules import discover
from .settings import load_settings
from .storage import Busy


def _parser():
    parser = argparse.ArgumentParser(prog="monhooks", description="Run and reconcile local automation.")
    parser.add_argument("--root", default=".", help="workspace directory")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run-once", help="run one cycle")
    commands.add_parser("daemon", help="repeat cycles")
    commands.add_parser("status", help="show the latest heartbeat and module records")
    modules = commands.add_parser("modules").add_subparsers(dest="action", required=True)
    modules.add_parser("list", help="list discovered modules")
    ledger = commands.add_parser("ledger").add_subparsers(dest="action", required=True)
    ledger.add_parser("check", help="compare the ledger with live inventory and evidence")
    return parser


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        settings = load_settings(args.root)
        if args.command == "daemon":
            previous = signal.signal(signal.SIGTERM, _interrupt) if os.name != "nt" else None
            try:
                Engine(settings).serve(repeat=True)
            finally:
                if previous is not None:
                    signal.signal(signal.SIGTERM, previous)
            return 0
        if args.command == "run-once":
            result = Engine(settings).serve()
            bad = (result["discovery_errors"] or result["notification_errors"] or
                   any(row["kind"] in ("failure", "timeout", "stale", "unknown")
                       for row in result["runs"]))
        elif args.command == "status":
            result = status(settings)
            bad = False
        elif args.command == "modules":
            modules, problems = discover(settings.modules)
            result = {"modules": [
                {"name": m.name, "folder": m.folder.name, "enabled": m.enabled, "cadence": m.cadence,
                 "execution": m.mode, "priority": m.priority, "health_max_age": m.health_max_age}
                for m in modules
            ], "discovery_errors": problems}
            bad = problems
        else:
            result = check(settings)
            bad = result["inventory_errors"] or any(
                row["status"] not in ("healthy", "disabled", "pending", "excluded")
                for row in result["routines"]
            )
        print(json.dumps(result, indent=2, ensure_ascii=True))
        return int(bool(bad))
    except KeyboardInterrupt:
        return 130
    except (Busy, OSError, ValueError, KeyError) as exc:
        if sys.stderr is not None:
            print(f"monhooks: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
