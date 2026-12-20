"""配置加载：从 JSON 文件读取参数，缺省项使用默认值。"""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


@dataclass
class MacdParams:
    fast: int = 12
    slow: int = 26
    signal: int = 9


@dataclass
class DetectorParams:
    # 回看周期数（含金叉K线）：此窗口内 DEA 必须全部 > 0
    lookback: int = 24
    # 回看窗口内 DIF < 0 的K线数量上限
    max_dif_below_zero: int = 3
    # 方案A：band = band_ratio * rolling_max(|DIF|, band_window)
    band_ratio: float = 0.2
    band_window: int = 120
    # 金叉后需要再收盘的K线数，期间不得出现死叉
    confirm_bars: int = 2
    # 检测方向：long=零上回踩金叉，short=零下反抽死叉
    sides: List[str] = field(default_factory=lambda: ["long", "short"])


@dataclass
class AppConfig:
    symbols: List[str] = field(default_factory=lambda: ["BTCUSDT"])
    interval: str = "1h"
    limit: int = 1000
    macd: MacdParams = field(default_factory=MacdParams)
    detector: DetectorParams = field(default_factory=DetectorParams)
    output_dir: str = "output"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    monitor_delay_seconds: int = 60


def load_config(path: Optional[str] = None) -> AppConfig:
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    raw = {}
    if cfg_path.exists():
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))

    tg = raw.get("telegram", {})
    mon = raw.get("monitor", {})
    return AppConfig(
        symbols=raw.get("symbols", ["BTCUSDT"]),
        interval=raw.get("interval", "1h"),
        limit=int(raw.get("limit", 1000)),
        macd=MacdParams(**raw.get("macd", {})),
        detector=DetectorParams(**raw.get("detector", {})),
        output_dir=raw.get("output_dir", "output"),
        # 环境变量优先，避免把 token 写进配置文件
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN") or str(tg.get("bot_token", "")),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID") or str(tg.get("chat_id", "")),
        monitor_delay_seconds=int(mon.get("delay_seconds", 60)),
    )
