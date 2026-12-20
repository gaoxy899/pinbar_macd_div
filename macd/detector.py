"""MACD 零轴交叉检测：零上回踩零轴金叉（long）/ 零下反抽零轴死叉（short）。

long 规则（交叉K线记为 t）：
  1. 金叉：DIF[t-1] <= DEA[t-1] 且 DIF[t] > DEA[t]
  2. 金叉时两条线都 > 0
  3. 回看 lookback 根（t-lookback+1 .. t）：DEA 全部 > 0；DIF < 0 的K线数 <= max_dif_below_zero
  4. 零轴范围（方案A）：band[t] = band_ratio * max(|DIF|, 最近 band_window 根)
     回调段（金叉前连续 DIF<=DEA 的K线）内 DIF 最低值 <= band（回踩到零轴附近），
     且 DEA[t] <= band。不直接限制 DIF[t]，避免强势突破K线把 DIF 一次拉出 band 而漏判
  5. 确认：t+1 .. t+confirm_bars 每根收盘都满足 DIF > DEA（无死叉），
     且 MACD 柱逐根递增 HIST[t] < HIST[t+1] < ... < HIST[t+confirm_bars]，
     在 t+confirm_bars 收盘时发出信号

short 规则为 long 的完全镜像（DIF/DEA/HIST 取反）：
  1. 死叉：DIF[t-1] >= DEA[t-1] 且 DIF[t] < DEA[t]
  2. 死叉时两条线都 < 0
  3. 回看窗口 DEA 全部 < 0；DIF > 0 的K线数 <= max_dif_below_zero
  4. 反抽段（死叉前连续 DIF>=DEA）DIF 最高值 >= -band，且 DEA[t] >= -band
  5. 确认期每根 DIF < DEA 且 MACD 柱逐根递减（绿柱→红柱越来越长）
"""
from dataclasses import asdict, dataclass
from typing import Iterable, List, Optional

import numpy as np
import pandas as pd

from config import DetectorParams, MacdParams
from indicators import macd

SIDE_LONG = "long"    # 零轴金叉
SIDE_SHORT = "short"  # 零轴死叉

STATUS_CONFIRMED = "confirmed"  # 已过确认期，发出信号
STATUS_PENDING = "pending"      # 交叉成立，确认期尚未走完
STATUS_FAILED = "failed"        # 确认期内反向交叉或柱子未放大，信号作废


@dataclass
class CrossEvent:
    side: str                  # long / short
    cross_time: pd.Timestamp
    signal_time: pd.Timestamp  # pending/failed 时为 NaT
    status: str
    cross_close: float
    signal_close: float        # pending/failed 时为 NaN
    dif: float
    dea: float
    band: float
    dif_band_ratio: float      # DIF / band
    dea_band_ratio: float
    pullback_dif_extreme: float  # 回调段 DIF 极值（long 为最低，short 为最高）
    pullback_ratio: float        # 上述极值 / band，绝对值越小越贴近零轴
    dif_wrong_side_count: int    # 回看窗口内 DIF 在零轴另一侧的K线数
    dea_extreme_lookback: float  # 回看窗口内 DEA 最靠近零轴的值
    bars_confirmed: int          # 已确认的K线数

    def to_dict(self) -> dict:
        return asdict(self)


class ZeroAxisCrossDetector:
    def __init__(self, macd_params: MacdParams = None, params: DetectorParams = None):
        self.mp = macd_params or MacdParams()
        self.p = params or DetectorParams()

    # ------------------------------------------------------------------ #
    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        """在K线 DataFrame 上附加 dif/dea/hist/band 列。"""
        out = df.copy()
        m = macd(out["close"], self.mp.fast, self.mp.slow, self.mp.signal)
        out[["dif", "dea", "hist"]] = m
        out["band"] = self.p.band_ratio * (
            out["dif"].abs().rolling(self.p.band_window, min_periods=self.p.band_window).max()
        )
        return out

    def _warmup(self) -> int:
        # EMA 预热（约 3 倍慢线周期）+ 回看窗口 + band 窗口
        ema_warm = 3 * (self.mp.slow + self.mp.signal)
        return max(ema_warm, self.p.lookback, self.p.band_window)

    # ------------------------------------------------------------------ #
    def detect(self, df: pd.DataFrame, include_failed: bool = False,
               include_pending: bool = True,
               sides: Optional[Iterable[str]] = None) -> List[CrossEvent]:
        data = self.compute(df)
        sides = list(sides) if sides is not None else list(self.p.sides)
        events: List[CrossEvent] = []
        for side in sides:
            events.extend(self._detect_side(data, side, include_failed, include_pending))
        events.sort(key=lambda e: e.cross_time)
        return events

    def _detect_side(self, data: pd.DataFrame, side: str,
                     include_failed: bool, include_pending: bool) -> List[CrossEvent]:
        if side not in (SIDE_LONG, SIDE_SHORT):
            raise ValueError(f"未知方向: {side}")
        sign = 1.0 if side == SIDE_LONG else -1.0

        idx = data.index
        close = data["close"].to_numpy(dtype=float)
        raw_dif = data["dif"].to_numpy(dtype=float)
        raw_dea = data["dea"].to_numpy(dtype=float)
        # short 方向取反后与 long 使用同一套判定
        dif = sign * raw_dif
        dea = sign * raw_dea
        hist = dif - dea
        band = data["band"].to_numpy(dtype=float)
        n = len(data)
        p = self.p

        events: List[CrossEvent] = []
        for t in range(max(self._warmup(), 1), n):
            # 1. 交叉
            if not (dif[t - 1] <= dea[t - 1] and dif[t] > dea[t]):
                continue
            # 2. 两线都在零轴同侧
            if not (dif[t] > 0 and dea[t] > 0):
                continue
            # 3. 回看窗口
            w0 = t - p.lookback + 1
            dea_win = dea[w0:t + 1]
            dif_win = dif[w0:t + 1]
            if not np.all(dea_win > 0):
                continue
            wrong_cnt = int(np.sum(dif_win < 0))
            if wrong_cnt > p.max_dif_below_zero:
                continue
            # 4. 零轴范围
            b = band[t]
            if not np.isfinite(b) or b <= 0:
                continue
            if dea[t] > b:
                continue
            s0 = t - 1
            while s0 - 1 >= 0 and dif[s0 - 1] <= dea[s0 - 1]:
                s0 -= 1
            pb_ext = float(dif[s0:t + 1].min())
            if pb_ext > b:
                continue
            # 5. 确认期
            confirmed = 0
            status = STATUS_CONFIRMED
            for k in range(1, p.confirm_bars + 1):
                j = t + k
                if j >= n:
                    status = STATUS_PENDING
                    break
                if dif[j] > dea[j] and hist[j] > hist[j - 1]:
                    confirmed += 1
                else:
                    status = STATUS_FAILED
                    break

            if status == STATUS_FAILED and not include_failed:
                continue
            if status == STATUS_PENDING and not include_pending:
                continue

            s = t + p.confirm_bars
            is_conf = status == STATUS_CONFIRMED
            events.append(CrossEvent(
                side=side,
                cross_time=idx[t],
                signal_time=idx[s] if is_conf else pd.NaT,
                status=status,
                cross_close=close[t],
                signal_close=close[s] if is_conf else float("nan"),
                dif=raw_dif[t],
                dea=raw_dea[t],
                band=b,
                dif_band_ratio=raw_dif[t] / b,
                dea_band_ratio=raw_dea[t] / b,
                pullback_dif_extreme=sign * pb_ext,
                pullback_ratio=sign * pb_ext / b,
                dif_wrong_side_count=wrong_cnt,
                dea_extreme_lookback=sign * float(dea_win.min()),
                bars_confirmed=confirmed,
            ))
        return events

    def latest_signals(self, df: pd.DataFrame) -> List[CrossEvent]:
        """返回在最后一根已收盘K线上发出的信号（用于实时监控）。"""
        if df.empty:
            return []
        last = df.index[-1]
        return [ev for ev in self.detect(df, include_pending=False) if ev.signal_time == last]

    def latest_signal(self, df: pd.DataFrame) -> Optional[CrossEvent]:
        evs = self.latest_signals(df)
        return evs[-1] if evs else None


# 兼容旧名称
ZeroAxisGoldenCrossDetector = ZeroAxisCrossDetector
