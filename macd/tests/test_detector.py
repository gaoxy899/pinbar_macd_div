"""检测器单元测试：直接注入 DIF/DEA 序列，验证各判定条件。

运行：cd macd && python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DetectorParams, MacdParams  # noqa: E402
from detector import (STATUS_CONFIRMED, STATUS_FAILED, STATUS_PENDING,  # noqa: E402
                      ZeroAxisGoldenCrossDetector)

CROSS = 171


class InjectedDetector(ZeroAxisGoldenCrossDetector):
    """跳过 MACD 计算，直接使用 df 中的 dif/dea。"""

    def compute(self, df):
        out = df.copy()
        out["hist"] = out["dif"] - out["dea"]
        out["band"] = self.p.band_ratio * out["dif"].abs().rolling(
            self.p.band_window, min_periods=self.p.band_window).max()
        return out


def build(n=200, after=None):
    """构造：上涨 → 回调死叉 → 第171根零轴上方金叉 → 继续上行。max|DIF|=10，band=2。"""
    dif = np.empty(n)
    dea = np.empty(n)
    dif[:150], dea[:150] = 10.0, 9.0
    dif[150:170] = np.linspace(10, 0.5, 20)
    dea[150:170] = np.linspace(9, 1.5, 20)
    dif[170], dea[170] = 0.5, 1.2
    dif[171], dea[171] = 1.3, 1.1
    k = np.arange(1, n - 171)
    dif[172:] = 1.3 + 0.5 * k
    dea[172:] = 1.1 + 0.3 * k
    if after:
        after(dif, dea)
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame({"close": 100 + dif, "dif": dif, "dea": dea}, index=idx)


class TestZeroAxisGoldenCross(unittest.TestCase):
    def setUp(self):
        self.det = InjectedDetector(MacdParams(), DetectorParams())

    def test_confirmed_signal(self):
        df = build()
        evs = self.det.detect(df)
        self.assertEqual(len(evs), 1)
        ev = evs[0]
        self.assertEqual(ev.status, STATUS_CONFIRMED)
        self.assertEqual(ev.cross_time, df.index[CROSS])
        self.assertEqual(ev.signal_time, df.index[CROSS + 2])
        self.assertAlmostEqual(ev.band, 2.0)

    def test_latest_signal_only_on_signal_bar(self):
        df = build()
        self.assertIsNotNone(self.det.latest_signal(df.iloc[:CROSS + 3]))
        self.assertIsNone(self.det.latest_signal(df.iloc[:CROSS + 2]))
        self.assertIsNone(self.det.latest_signal(df.iloc[:CROSS + 4]))

    def test_pending_when_not_enough_bars(self):
        evs = self.det.detect(build().iloc[:CROSS + 2])
        self.assertEqual(evs[0].status, STATUS_PENDING)
        self.assertEqual(evs[0].bars_confirmed, 1)

    def test_dead_cross_in_confirm_window(self):
        def f(dif, dea):
            dif[CROSS + 1], dea[CROSS + 1] = 1.0, 1.2
        df = build(after=f)
        at_cross = [e for e in self.det.detect(df) if e.cross_time == df.index[CROSS]]
        self.assertEqual(at_cross, [])
        evs = self.det.detect(df, include_failed=True)
        self.assertEqual(evs[0].status, STATUS_FAILED)

    def test_dea_below_zero_in_lookback(self):
        def f(dif, dea):
            dea[160] = -0.1
        self.assertEqual(self.det.detect(build(after=f)), [])

    def test_dif_below_zero_limit(self):
        def three(dif, dea):
            dif[165:168] = -0.2
        def four(dif, dea):
            dif[165:169] = -0.2
        self.assertEqual(len(self.det.detect(build(after=three))), 1)
        self.assertEqual(self.det.detect(build(after=four)), [])

    def test_cross_must_be_above_zero(self):
        def f(dif, dea):
            dif[170], dea[170] = -0.5, -0.1
            dif[171], dea[171] = 0.2, -0.05
        self.assertEqual(self.det.detect(build(after=f)), [])

    def test_cross_outside_band(self):
        def f(dif, dea):
            dif[170], dea[170] = 2.0, 2.4
            dif[171], dea[171] = 2.6, 2.5  # > band=2
        self.assertEqual(self.det.detect(build(after=f)), [])

    def test_hist_must_increase_after_cross(self):
        """ETH 12-14 \u7c7b\u578b\uff1a\u91d1\u53c9\u540e\u67f1\u5b50\u5148\u53d8\u5927\u518d\u7f29\u77ed -> \u4e0d\u53d1\u4fe1\u53f7\u3002"""
        def f(dif, dea):
            dif[CROSS + 2], dea[CROSS + 2] = 1.75, 1.65  # hist 0.1 < \u524d\u4e00\u6839 0.4
        df = build(after=f)
        self.assertEqual(self.det.detect(df), [])
        self.assertEqual(self.det.detect(df, include_failed=True)[0].bars_confirmed, 1)

    def test_breakout_cross_dif_above_band(self):
        """ETH 12-18 \u7c7b\u578b\uff1a\u56de\u8c03 DIF \u8e29\u5230\u96f6\u8f74\uff0c\u5927\u9633\u7ebf\u91d1\u53c9\u65f6 DIF \u5df2\u8d85\u51fa band -> \u4ecd\u53d1\u4fe1\u53f7\u3002"""
        def f(dif, dea):
            dif[170], dea[170] = 0.05, 1.5
            dif[171], dea[171] = 3.2, 1.9  # DIF > band=2\uff0cDEA < band
            k = np.arange(1, len(dif) - 171)
            dif[172:] = 3.2 + 1.0 * k
            dea[172:] = 1.9 + 0.5 * k
        evs = self.det.detect(build(after=f))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].status, STATUS_CONFIRMED)
        self.assertAlmostEqual(evs[0].pullback_dif_extreme, 0.05)

    def test_pullback_low_must_reach_band(self):
        def f(dif, dea):
            dif[150:170] = np.linspace(10, 2.1, 20)
            dea[150:170] = np.linspace(9, 2.3, 20)
            dif[170], dea[170] = 2.1, 2.3
            dif[171], dea[171] = 2.5, 1.95  # DEA < band\uff0c\u4f46\u56de\u8c03\u4f4e\u70b9 2.1 > band
        self.assertEqual(self.det.detect(build(after=f)), [])


if __name__ == "__main__":
    unittest.main()
