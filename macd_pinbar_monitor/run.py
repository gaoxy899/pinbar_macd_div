#!/usr/bin/env python3
"""Run the latest due MACD/Pin Bar scan for each configured market."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from macd_pinbar_monitor import (
    MonitorConfig,
    check_one,
    interval_to_seconds,
    load_config,
    load_state,
    monitor_lock,
    next_check_time,
    save_state,
    state_key,
)


def scan_due(config: MonitorConfig, now: datetime) -> int:
    with monitor_lock(config.state_file) as acquired:
        if not acquired:
            print(f"Scan skipped: state file in use: {config.state_file}", flush=True)
            return 0

        state = load_state(config.state_file)
        result = 0
        for interval in config.intervals:
            period = timedelta(seconds=interval_to_seconds(interval))
            next_due = next_check_time(interval, config.close_delay_minutes, now)
            last_close = next_due - period - timedelta(minutes=config.close_delay_minutes)
            target_open = last_close - period
            target_epoch = int(target_open.timestamp())
            for symbol in config.symbols:
                key = state_key(symbol, interval)
                if state.checked.get(key, -1) >= target_epoch:
                    continue
                if check_one(symbol, interval, config, state, target_open=target_open):
                    state.checked[key] = target_epoch
                else:
                    result = 1
                save_state(config.state_file, state)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=".env", help="Path to monitor settings (default: .env)")
    args = parser.parse_args()
    return scan_due(load_config(args.env), datetime.now(timezone.utc))


if __name__ == "__main__":
    raise SystemExit(main())
