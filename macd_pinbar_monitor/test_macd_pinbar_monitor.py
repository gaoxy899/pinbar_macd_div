from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import macd_pinbar_monitor as monitor
from macd_pinbar_monitor import MonitorState, PendingDivergence, compatible, load_state, open_time_after_bars, save_state, state_key
import run as cron_runner
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pinbar_detector"))
from pinbar_detector import PinBarSignal


def _pinbar(kind: str) -> PinBarSignal:
    return PinBarSignal(kind, pd.Timestamp("2026-08-13", tz="UTC"), 1, 2, 0, 1, 1, 1, 1, 1)  # type: ignore[arg-type]


def test_requires_matching_direction() -> None:
    assert compatible("bullish", _pinbar("bullish_pinbar"))
    assert compatible("bearish", _pinbar("bearish_pinbar"))
    assert not compatible("bullish", _pinbar("bearish_pinbar"))
    assert not compatible("bearish", None)


def test_pending_state_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    state = MonitorState(
        {state_key("solusdt", "1h"): PendingDivergence("bullish", "2026-08-13T00:00:00+00:00", "2026-08-13T02:00:00+00:00", "signal")},
        {"SOLUSDT:1h:bullish_pinbar:2026-08-13T02:00:00+00:00"},
    )
    save_state(path, state)
    assert load_state(path) == state


def test_confirmation_window_uses_interval_bars() -> None:
    assert open_time_after_bars("2026-08-13T00:00:00+00:00", "1h", 2) == "2026-08-13T02:00:00+00:00"
    assert open_time_after_bars("2026-08-13T00:00:00+00:00", "4h", 2) == "2026-08-13T08:00:00+00:00"


def _config(tmp_path):
    config = monitor.load_config(Path(__file__).with_name(".env.example"))
    return replace(
        config,
        symbols=("SOLUSDT",),
        intervals=("15m", "1h", "4h"),
        close_delay_minutes=2,
        state_file=tmp_path / "state.json",
    )


def test_cron_checks_only_newly_due_candles_and_retries_failures(tmp_path, monkeypatch) -> None:
    config = _config(tmp_path)
    calls = []

    def check(symbol, interval, config, state, *, target_open):
        call = (interval, target_open.strftime("%H:%M"))
        first_attempt = call not in calls
        calls.append(call)
        return not (first_attempt and call == ("1h", "03:00"))

    monkeypatch.setattr(cron_runner, "check_one", check)
    assert cron_runner.scan_due(config, datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)) == 0
    assert calls == [("15m", "03:30"), ("1h", "02:00"), ("4h", "20:00")]
    calls.clear()

    assert cron_runner.scan_due(config, datetime(2026, 12, 3, 4, 5, tzinfo=timezone.utc)) == 1
    assert calls == [("15m", "03:45"), ("1h", "03:00"), ("4h", "00:00")]
    assert cron_runner.scan_due(config, datetime(2026, 12, 3, 4, 10, tzinfo=timezone.utc)) == 0
    assert calls[-1:] == [("1h", "03:00")]
    assert len(calls) == 4
    calls.clear()

    assert cron_runner.scan_due(config, datetime(2026, 12, 3, 4, 17, tzinfo=timezone.utc)) == 0
    assert calls == [("15m", "04:00")]


def test_cron_skips_while_resident_monitor_holds_lock(tmp_path, monkeypatch) -> None:
    config = _config(tmp_path)

    def unexpected_check(*args, **kwargs):
        raise AssertionError("Another invocation owns the state file")

    monkeypatch.setattr(cron_runner, "check_one", unexpected_check)
    with monitor.monitor_lock(config.state_file) as acquired:
        assert acquired
        assert cron_runner.scan_due(config, datetime(2026, 12, 3, 4, 5, tzinfo=timezone.utc)) == 0
    assert not config.state_file.exists()


def test_check_one_passes_only_data_through_target_candle(tmp_path, monkeypatch) -> None:
    config = _config(tmp_path)
    data = pd.DataFrame({"open_time": pd.date_range("2026-12-03", periods=21, freq="15min", tz="UTC")})
    monkeypatch.setattr(monitor, "fetch_with_retry", lambda *args: data)
    ends = []

    def process(symbol, interval, data, config, state):
        ends.append(data.iloc[-1]["open_time"])
        return []

    monkeypatch.setattr(monitor, "process_latest_bar", process)
    state = MonitorState({}, set())
    target = data.iloc[-2]["open_time"]
    assert monitor.check_one("SOLUSDT", "15m", config, state, target_open=target)
    assert not monitor.check_one("SOLUSDT", "15m", config, state, target_open=target + pd.Timedelta(hours=1))
    assert ends == [target]


def test_notification_failure_preserves_pending_combo_to_retry(tmp_path, monkeypatch) -> None:
    config = _config(tmp_path)
    key = state_key("SOLUSDT", "15m")
    pending = PendingDivergence("bullish", "2026-12-03T00:00:00+00:00", "2026-12-03T00:30:00+00:00", "signal")
    state = MonitorState({key: pending}, set())
    monkeypatch.setattr(monitor, "fetch_with_retry", lambda *args: [None] * 20)

    def process(symbol, interval, data, config, state):
        state.pending.pop(key)
        return [("pinbar", "pinbar"), ("combo", "combo")]

    def fail_combo(message, config):
        if message == "combo":
            raise RuntimeError("Telegram unavailable")

    monkeypatch.setattr(monitor, "process_latest_bar", process)
    monkeypatch.setattr(monitor, "send_telegram", fail_combo)
    assert not monitor.check_one("SOLUSDT", "15m", config, state)
    assert state.pending == {key: pending}
    assert state.sent == {"pinbar"}
