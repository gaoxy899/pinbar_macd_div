"""One-shot Cloud Run Job entry point for technical-analysis alerts."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

import requests

from detectors.macd import (
    DetectorConfig,
    add_indicators,
    fetch_futures_klines,
    format_signal,
    signal_on_latest_closed_candle,
)
from detectors.pinbar import PinBarConfig, detect_latest_ifvg_fvg, detect_latest_pinbar


LOG = logging.getLogger(__name__)


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name, str(default)).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


def _csv(name: str) -> tuple[str, ...]:
    raw_value = os.getenv(name, "")
    if not raw_value.strip():
        raise ValueError(
            f"Missing required Cloud Run environment variable: {name}. "
            f"Set it with --set-env-vars; the local .env file is not loaded in Cloud Run."
        )
    values = tuple(item.strip() for item in raw_value.split(",") if item.strip())
    if not values:
        raise ValueError(f"{name} must contain at least one value")
    return values


@dataclass(frozen=True)
class JobConfig:
    symbols: tuple[str, ...]
    intervals: tuple[str, ...]
    kline_limit: int
    display_timezone: str
    telegram_enabled: bool
    telegram_bot_token: str | None
    telegram_chat_id: str | None
    telegram_mention: str
    detect_ifvg_fvg: bool

    @classmethod
    def from_environment(cls) -> "JobConfig":
        limit = int(os.getenv("KLINE_LIMIT", "1000"))
        if not 50 <= limit <= 1500:
            raise ValueError("KLINE_LIMIT must be between 50 and 1500")
        enabled = _bool("TELEGRAM_ENABLED")
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip() or None
        if enabled and (not token or not chat_id):
            raise ValueError("Telegram requires TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
        return cls(
            symbols=tuple(value.upper() for value in _csv("SYMBOLS")),
            intervals=tuple(value.lower() for value in _csv("INTERVALS")),
            kline_limit=limit,
            display_timezone=os.getenv("DISPLAY_TIMEZONE", "Asia/Taipei"),
            telegram_enabled=enabled,
            telegram_bot_token=token,
            telegram_chat_id=chat_id,
            telegram_mention=os.getenv("TELEGRAM_MENTION", "").strip(),
            detect_ifvg_fvg=_bool("DETECT_IFVG_FVG"),
        )


def _pinbar_event(signal: Any) -> dict[str, Any]:
    return {
        "kind": signal.kind,
        "candle_open_time": signal.open_time.isoformat(),
        "text": (
            f"{signal.kind} | O={signal.open:.6g} H={signal.high:.6g} "
            f"L={signal.low:.6g} C={signal.close:.6g} | range={signal.range_pct:.2%}"
        ),
        "details": asdict(signal),
    }


def _macd_event(signal: Any, display_timezone: str) -> dict[str, Any]:
    return {
        "kind": f"{signal.kind}_macd_divergence",
        "candle_open_time": signal.confirmation_time.isoformat(),
        "text": format_signal(signal, display_timezone),
        "details": asdict(signal),
    }


def _ifvg_event(signal: Any) -> dict[str, Any]:
    return {
        "kind": signal.kind,
        "candle_open_time": signal.fvg.right_time.isoformat(),
        "text": (
            f"{signal.kind} | IFVG={signal.ifvg.lower:.6g}-{signal.ifvg.upper:.6g} | "
            f"FVG={signal.fvg.lower:.6g}-{signal.fvg.upper:.6g}"
        ),
        "details": asdict(signal),
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _send_telegram(text: str, config: JobConfig) -> None:
    if not config.telegram_enabled:
        return
    assert config.telegram_bot_token and config.telegram_chat_id
    response = requests.post(
        f"https://api.telegram.org/bot{config.telegram_bot_token}/sendMessage",
        json={"chat_id": config.telegram_chat_id, "text": f"{text} {config.telegram_mention}".rstrip()},
        timeout=15,
    )
    response.raise_for_status()


def _report_event(symbol: str, interval: str, event: dict[str, Any], config: JobConfig) -> bool:
    log_payload = {"symbol": symbol, "interval": interval, **event}
    LOG.info("signal_detected %s", json.dumps(_json_safe(log_payload), separators=(",", ":")))
    if not config.telegram_enabled:
        return False
    _send_telegram(f"{symbol} {interval}\n{event['text']}", config)
    LOG.info("telegram_delivered symbol=%s interval=%s kind=%s", symbol, interval, event["kind"])
    return True


def run(config: JobConfig) -> dict[str, int]:
    detector_config = DetectorConfig()
    pinbar_config = PinBarConfig()
    result = {"markets_checked": 0, "signals_found": 0, "notifications_sent": 0, "failures": 0}
    for symbol in config.symbols:
        for interval in config.intervals:
            result["markets_checked"] += 1
            try:
                candles = fetch_futures_klines(symbol, interval, config.kline_limit)
                if candles.empty:
                    raise RuntimeError("Binance returned no completed candles")
                events: list[dict[str, Any]] = []
                divergence = signal_on_latest_closed_candle(add_indicators(candles, detector_config), detector_config)
                if divergence:
                    events.append(_macd_event(divergence, config.display_timezone))
                pinbar = detect_latest_pinbar(candles, pinbar_config)
                if pinbar:
                    events.append(_pinbar_event(pinbar))
                if config.detect_ifvg_fvg:
                    ifvg = detect_latest_ifvg_fvg(candles, pinbar_config)
                    if ifvg:
                        events.append(_ifvg_event(ifvg))
                for event in events:
                    result["signals_found"] += 1
                    result["notifications_sent"] += _report_event(symbol, interval, event, config)
                LOG.info("market_checked symbol=%s interval=%s candle=%s signals=%d", symbol, interval, candles.iloc[-1]["open_time"].isoformat(), len(events))
            except Exception:
                result["failures"] += 1
                LOG.exception("market_check_failed symbol=%s interval=%s", symbol, interval)
    LOG.info("job_completed %s", json.dumps(result, separators=(",", ":")))
    if result["failures"]:
        raise RuntimeError(f"{result['failures']} market checks failed")
    return result


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    config = JobConfig.from_environment()
    LOG.info("job_started at=%s symbols=%s intervals=%s", datetime.now(timezone.utc).isoformat(), config.symbols, config.intervals)
    run(config)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        LOG.exception("job_failed")
        sys.exit(1)
