"""CLI entry point for `monmon`."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from . import __version__
from .app import run
from .power import POWERMETRICS, SUDO, can_run_powermetrics


def _prompt_sudo() -> bool:
    """Acquire a cached sudo credential interactively before starting the TUI."""
    print("monmon reads Apple's powermetrics, which requires root.")
    print("Use monmon --no-sudo to monitor without a password.\n")
    try:
        r = subprocess.run([SUDO, "-v"])
    except (KeyboardInterrupt, OSError):
        return False
    return r.returncode == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="monmon",
        description="Apple Silicon monitor — CPU cores, GPU, Neural Engine, memory and processes.",
    )
    parser.add_argument(
        "-i",
        "--interval",
        type=int,
        default=1000,
        help="CPU and power sample interval in ms (default: 1000)",
    )
    parser.add_argument(
        "--no-sudo",
        action="store_true",
        help="show CPU load, memory, processes and available GPU counters without powermetrics",
    )
    parser.add_argument("--version", action="version", version=f"monmon {__version__}")
    args = parser.parse_args(argv)
    if not 1 <= args.interval <= 2_147_483_647:
        parser.error("--interval must be a positive 32-bit integer in milliseconds")

    if sys.platform != "darwin":
        print("monmon only runs on macOS (Apple Silicon recommended).", file=sys.stderr)
        return 2

    if not args.no_sudo:
        if not Path(POWERMETRICS).is_file():
            print("powermetrics unavailable. Try monmon --no-sudo.", file=sys.stderr)
            return 1
        if not can_run_powermetrics() and not _prompt_sudo():
            print("Try sudo -v && monmon, or run monmon --no-sudo.", file=sys.stderr)
            return 1

    try:
        run(interval_ms=args.interval, no_sudo=args.no_sudo)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
