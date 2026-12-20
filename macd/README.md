# MACD 零轴金叉检测

独立策略模块，与 OI/CVD、CCI 无关。数据来源：Binance USDT-M 合约公开 K 线接口。

## 判定规则（金叉 K 线记为 t）

1. 金叉：`DIF[t-1] <= DEA[t-1]` 且 `DIF[t] > DEA[t]`
2. 金叉时 DIF、DEA 都 > 0
3. 回看 `lookback`(24) 根（含 t）：DEA 全部 > 0；DIF < 0 的根数 ≤ `max_dif_below_zero`(3)
4. 零轴范围（方案A）：`band = band_ratio × max(|DIF|, 最近 band_window 根)`；
   回调段（金叉前连续 DIF≤DEA 的 K 线）DIF 最低值 ≤ band，且金叉时 DEA ≤ band（不限制金叉时的 DIF，兼容大阳线突破金叉）
5. 金叉后再收盘 `confirm_bars`(2) 根，每根都满足 DIF > DEA 且 MACD 柱逐根递增（HIST[t] < HIST[t+1] < HIST[t+2]），在第 t+2 根收盘时发出信号

## 使用

```bash
cd macd
python main.py                          # 扫描历史信号（config.json）
python main.py --mode latest            # 仅检查最新收盘K线是否发出信号（适合定时任务）
python main.py --interval 15m --symbols BTCUSDT HYPEUSDT --show-failed --csv
python -m unittest discover -s tests -v
```

## Telegram 监控

```bash
export TELEGRAM_BOT_TOKEN=xxx TELEGRAM_CHAT_ID=xxx   # 或填写 config.json 的 telegram 段
python monitor.py --test-telegram   # 验证推送
python monitor.py --once            # 立即检测一次
nohup python monitor.py > monitor.log 2>&1 &   # 常驻：K线收盘后 delay_seconds(60s) 检测
```

时间均按 K 线开盘时间标注（与 Binance/TradingView 一致）。

## 文件

- `config.json` / `config.py`：周期、交易对、MACD 与检测参数
- `data_loader.py`：拉取合约 K 线（自动分页，丢弃未收盘K线）
- `indicators.py`：MACD（EMA adjust=False）
- `detector.py`：`ZeroAxisGoldenCrossDetector`
- `main.py`：命令行入口
