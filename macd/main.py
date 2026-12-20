"""MACD 零轴交叉检测 CLI（零上回踩金叉 long / 零下反抽死叉 short）。

用法：
  python main.py                       # 按 config.json 扫描历史信号
  python main.py --mode latest         # 仅检查最新收盘K线是否发出信号
  python main.py --symbols BTCUSDT --interval 15m --show-failed
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

from config import load_config
from data_loader import fetch_klines
from detector import STATUS_PENDING, ZeroAxisCrossDetector

SIDE_LABEL = {"long": "零轴金叉", "short": "零轴死叉"}


def parse_args():
    ap = argparse.ArgumentParser(description="MACD 零轴交叉检测（Binance 合约）")
    ap.add_argument("--config", help="配置文件路径，默认 macd/config.json")
    ap.add_argument("--symbols", nargs="+", help="覆盖配置中的交易对")
    ap.add_argument("--interval", help="覆盖配置中的周期，如 1h/15m/4h")
    ap.add_argument("--limit", type=int, help="覆盖拉取的K线数量")
    ap.add_argument("--mode", choices=["scan", "latest"], default="scan")
    ap.add_argument("--show-failed", action="store_true", help="同时显示确认期内失败的交叉")
    ap.add_argument("--sides", nargs="+", choices=["long", "short"], help="覆盖检测方向")
    ap.add_argument("--csv", action="store_true", help="导出扫描结果到 output_dir")
    return ap.parse_args()


def fmt_time(ts) -> str:
    if ts is None or pd.isna(ts):
        return "-"
    return ts.tz_convert("Asia/Shanghai").strftime("%Y-%m-%d %H:%M")


def main() -> int:
    args = parse_args()
    cfg = load_config(args.config)
    symbols = args.symbols or cfg.symbols
    interval = args.interval or cfg.interval
    limit = args.limit or cfg.limit
    if args.sides:
        cfg.detector.sides = args.sides
    det = ZeroAxisCrossDetector(cfg.macd, cfg.detector)

    print(f"周期={interval} K线数={limit} 参数={cfg.detector}")
    all_rows = []
    for sym in symbols:
        try:
            df = fetch_klines(sym, interval, limit)
        except Exception as e:  # noqa: BLE001
            print(f"[{sym}] 获取数据失败: {e}", file=sys.stderr)
            continue
        if df.empty:
            print(f"[{sym}] 无数据")
            continue

        if args.mode == "latest":
            evs = det.latest_signals(df)
            last = fmt_time(df.index[-1])
            for ev in evs:
                print(f"[{sym}] ★ {SIDE_LABEL[ev.side]}  交叉={fmt_time(ev.cross_time)} 信号K={last} "
                      f"close={ev.signal_close:.4f} DIF={ev.dif:.4f} DEA={ev.dea:.4f} "
                      f"回调极值/band={ev.pullback_ratio:.2f}")
            if not evs:
                pend = [e for e in det.detect(df) if e.status == STATUS_PENDING]
                note = (f"（待确认{SIDE_LABEL[pend[-1].side]} {fmt_time(pend[-1].cross_time)}）"
                        if pend else "")
                print(f"[{sym}] 无信号 最新收盘K={last}{note}")
            continue

        events = det.detect(df, include_failed=args.show_failed)
        print(f"\n[{sym}] 共 {len(events)} 个事件")
        for ev in events:
            print(f"  {ev.side:<5} {ev.status:<9} 交叉={fmt_time(ev.cross_time)} 信号={fmt_time(ev.signal_time)} "
                  f"close={ev.cross_close:.4f} DIF={ev.dif:.4f} DEA={ev.dea:.4f} "
                  f"band={ev.band:.4f} 回调极值/band={ev.pullback_ratio:.2f} "
                  f"DIF反侧数={ev.dif_wrong_side_count}")
            row = ev.to_dict()
            row.update(symbol=sym, interval=interval)
            all_rows.append(row)

    if args.csv and all_rows:
        out_dir = Path(__file__).resolve().parent / cfg.output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"zero_axis_cross_{interval}.csv"
        pd.DataFrame(all_rows).to_csv(path, index=False)
        print(f"\n已导出 {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
