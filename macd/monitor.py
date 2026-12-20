"""MACD 零轴金叉/死叉定时监控，发现信号推送到 Telegram。

调度：每根K线收盘后 delay_seconds（默认60秒）检测一次，
      例如 1h 周期在每个整点 01 分检测，15m 周期在 00/15/30/45 分后的 01 分检测。

用法：
  python monitor.py                 # 常驻运行
  python monitor.py --once          # 立即检测一次后退出
  python monitor.py --test-telegram # 发送测试消息验证 Telegram 配置

Telegram 配置：config.json 的 telegram.bot_token / telegram.chat_id，
或环境变量 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID（优先）。
"""
import argparse
import logging
import sys
import time
from typing import Optional, Set, Tuple

import pandas as pd
import requests

from config import AppConfig, load_config
from data_loader import fetch_klines
from detector import SIDE_SHORT, CrossEvent, ZeroAxisCrossDetector

log = logging.getLogger("macd.monitor")

_UNIT_SECONDS = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
# Binance 周线从周一 00:00 UTC 开始；1970-01-01 是周四，需偏移 4 天
_WEEK_OFFSET = 4 * 86400


def interval_seconds(interval: str) -> int:
    unit = interval[-1]
    if unit not in _UNIT_SECONDS or not interval[:-1].isdigit():
        raise ValueError(f"不支持的周期: {interval}（支持 m/h/d/w，如 15m、1h、4h、1d）")
    return int(interval[:-1]) * _UNIT_SECONDS[unit]


def next_run_ts(interval: str, delay: int, now: Optional[float] = None) -> float:
    """下一个 K线收盘 + delay 的时间戳（秒，UTC 对齐，与 Binance K线边界一致）。"""
    now = time.time() if now is None else now
    step = interval_seconds(interval)
    offset = _WEEK_OFFSET if interval.endswith("w") else 0
    boundary = ((now - offset) // step + 1) * step + offset
    run = boundary + delay
    if run - step > now:  # 上一个边界+delay 还没到（处于收盘后 delay 秒内）
        run -= step
    return run


# ---------------------------------------------------------------------- #
def send_telegram(bot_token: str, chat_id: str, msg: str) -> bool:
    if not bot_token or not chat_id:
        log.warning("Telegram 未配置，仅打印消息:\n%s", msg)
        return False
    dd = {"chat_id": chat_id, "text": msg}
    pp = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for attempt in range(3):
        try:
            resp = requests.post(pp, data=dd, timeout=10)
            if resp.ok:
                return True
            log.error("Telegram 发送失败 %s: %s", resp.status_code, resp.text[:200])
        except requests.RequestException as e:
            log.error("Telegram 发送异常(第%d次): %s", attempt + 1, e)
        time.sleep(2)
    return False


def fmt_time(ts) -> str:
    return pd.Timestamp(ts).tz_convert("Asia/Shanghai").strftime("%m-%d %H:%M")


def format_message(symbol: str, interval: str, ev: CrossEvent) -> str:
    if ev.side == SIDE_SHORT:
        head, cross, pb, wrong = "🔴 MACD零轴死叉", "死叉K线", "反抽高点/band", "DIF>0根数"
    else:
        head, cross, pb, wrong = "🟢 MACD零轴金叉", "金叉K线", "回调低点/band", "DIF<0根数"
    return (
        f"{head} {symbol} {interval}\n"
        f"{cross}: {fmt_time(ev.cross_time)}\n"
        f"信号K线: {fmt_time(ev.signal_time)} 收盘 {ev.signal_close:g}\n"
        f"DIF={ev.dif:.4f} DEA={ev.dea:.4f}\n"
        f"{pb}={ev.pullback_ratio:.2f} {wrong}={ev.dif_wrong_side_count}"
    )


# ---------------------------------------------------------------------- #
class Monitor:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.det = ZeroAxisCrossDetector(cfg.macd, cfg.detector)
        self.sent: Set[Tuple[str, str, pd.Timestamp]] = set()
        self.step = interval_seconds(cfg.interval)

    def _fetch_closed(self, symbol: str) -> pd.DataFrame:
        """拉取K线，确保最后一根是刚收盘的那根；交易所延迟时重试。"""
        expected_open = (time.time() // self.step) * self.step - self.step
        if self.cfg.interval.endswith("w"):
            expected_open = ((time.time() - _WEEK_OFFSET) // self.step - 1) * self.step + _WEEK_OFFSET
        df = pd.DataFrame()
        for _ in range(3):
            df = fetch_klines(symbol, self.cfg.interval, self.cfg.limit)
            if not df.empty and df.index[-1].timestamp() >= expected_open:
                return df
            time.sleep(5)
        log.warning("[%s] 最新收盘K线未更新，使用现有数据", symbol)
        return df

    def check_once(self) -> int:
        found = 0
        for sym in self.cfg.symbols:
            try:
                df = self._fetch_closed(sym)
                if df.empty:
                    log.warning("[%s] 无数据", sym)
                    continue
                evs = self.det.latest_signals(df)
            except Exception as e:  # noqa: BLE001
                log.exception("[%s] 检测失败: %s", sym, e)
                continue

            if not evs:
                log.info("[%s] 无信号 (最新收盘K %s)", sym, fmt_time(df.index[-1]))
                continue
            for ev in evs:
                key = (sym, ev.side, ev.signal_time)
                if key in self.sent:
                    continue
                msg = format_message(sym, self.cfg.interval, ev)
                log.info("[%s] 发现信号\n%s", sym, msg)
                send_telegram(self.cfg.telegram_bot_token, self.cfg.telegram_chat_id, msg)
                self.sent.add(key)
                found += 1
        return found

    def run_forever(self):
        delay = self.cfg.monitor_delay_seconds
        log.info("监控启动 周期=%s 交易对=%s 收盘后延迟=%ss",
                 self.cfg.interval, ",".join(self.cfg.symbols), delay)
        while True:
            run_at = next_run_ts(self.cfg.interval, delay)
            log.info("下次检测: %s", fmt_time(pd.Timestamp(run_at, unit="s", tz="UTC")))
            while (wait := run_at - time.time()) > 0:
                time.sleep(min(wait, 30))
            self.check_once()


def main() -> int:
    ap = argparse.ArgumentParser(description="MACD 零轴交叉 Telegram 监控")
    ap.add_argument("--config", help="配置文件路径，默认 macd/config.json")
    ap.add_argument("--once", action="store_true", help="立即检测一次后退出")
    ap.add_argument("--test-telegram", action="store_true", help="发送测试消息")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(args.config)

    if args.test_telegram:
        ok = send_telegram(cfg.telegram_bot_token, cfg.telegram_chat_id,
                           f"MACD零轴交叉监控测试消息 周期={cfg.interval} 方向={','.join(cfg.detector.sides)}")
        return 0 if ok else 1

    mon = Monitor(cfg)
    if args.once:
        mon.check_once()
        return 0
    try:
        mon.run_forever()
    except KeyboardInterrupt:
        log.info("监控已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
