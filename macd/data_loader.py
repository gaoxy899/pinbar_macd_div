"""Binance USDT-M 合约 K 线数据获取（公开接口，无需 API Key）。"""
import time
from typing import Optional

import pandas as pd
import requests

FAPI_KLINES_URL = "https://fapi.binance.com/fapi/v1/klines"
MAX_LIMIT_PER_REQUEST = 1500

_COLUMNS = [
    "open_time", "open", "high", "low", "close", "volume",
    "close_time", "quote_volume", "trades",
    "taker_buy_base", "taker_buy_quote", "ignore",
]


def fetch_klines(
    symbol: str,
    interval: str = "1h",
    limit: int = 1000,
    end_time_ms: Optional[int] = None,
    only_closed: bool = True,
    timeout: float = 10.0,
) -> pd.DataFrame:
    """拉取最近 limit 根K线；超过单次上限时自动向前分页。

    only_closed=True 时丢弃尚未收盘的最后一根K线，避免信号重绘。
    """
    frames = []
    remaining = limit
    end = end_time_ms

    while remaining > 0:
        params = {
            "symbol": symbol.upper(),
            "interval": interval,
            "limit": min(remaining, MAX_LIMIT_PER_REQUEST),
        }
        if end is not None:
            params["endTime"] = end
        resp = requests.get(FAPI_KLINES_URL, params=params, timeout=timeout)
        resp.raise_for_status()
        rows = resp.json()
        if not rows:
            break
        frames.append(pd.DataFrame(rows, columns=_COLUMNS))
        remaining -= len(rows)
        end = int(rows[0][0]) - 1  # 下一页取更早的数据
        if len(rows) < params["limit"]:
            break

    if not frames:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "close_time"])

    df = pd.concat(frames[::-1], ignore_index=True)
    df = df.drop_duplicates(subset="open_time").sort_values("open_time")

    for col in ("open", "high", "low", "close", "volume", "quote_volume"):
        df[col] = df[col].astype(float)
    df["open_time"] = pd.to_datetime(df["open_time"].astype("int64"), unit="ms", utc=True)
    df["close_time"] = pd.to_datetime(df["close_time"].astype("int64"), unit="ms", utc=True)

    if only_closed:
        now = pd.Timestamp(time.time(), unit="s", tz="UTC")
        df = df[df["close_time"] <= now]

    df = df.set_index("open_time")
    return df[["open", "high", "low", "close", "volume", "close_time"]]
