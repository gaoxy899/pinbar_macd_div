#!/usr/bin/env python3
"""Start the resident MACD/Pin Bar monitor when its state lock is free."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

from macd_pinbar_monitor import load_config, monitor_lock


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=".env", help="Path to monitor settings (default: .env)")
    parser.add_argument("--log", type=Path, default=Path("monitor.log"), help="Resident monitor log (default: monitor.log)")
    args = parser.parse_args()
    config = load_config(args.env)

    with monitor_lock(config.state_file) as available:
        if not available:
            return 0

    script = Path(__file__).resolve().with_name("macd_pinbar_monitor.py")
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-u", str(script), "--env", args.env],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        status = process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        print(f"[{datetime.now(timezone.utc).isoformat()}] Started monitor PID {process.pid}, log: {args.log}", flush=True)
        return 0

    with monitor_lock(config.state_file) as available:
        if not available:
            # Another invocation started a monitor while this process launched.
            return 0
    print(f"Monitor exited during startup (status {status}). See {args.log}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
