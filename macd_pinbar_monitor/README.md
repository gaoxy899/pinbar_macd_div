# MACD 背离与 Pin Bar 自动监控

常驻服务会在配置的每个币种、周期收线并等待设定延迟后，获取一次 Binance USD-M K 线，并同时运行 MACD 背离与 Pin Bar 检测。

## 告警模式

在 [`.env`](.env) 用 `ALERT_MODE` 选择：

- `separate`（默认）：MACD 背离、Pin Bar 任一单独出现即分别通知。
- `combined`：仅当 MACD 背离与同方向 Pin Bar 在确认窗口内匹配时通知。
- `both`：发送独立 MACD、独立 Pin Bar，以及组合确认三类通知。

`PINBAR_MAX_BARS_AFTER_DIVERGENCE` 仅适用于 `combined`/`both`：Pin Bar 可出现在背离确认的同一根，或之后最多 N 根已收线 K 线内。

## 配置与运行

编辑 [`.env`](.env)：

```dotenv
SYMBOLS=BTCUSDT,SOLUSDT,ETHUSDT
INTERVALS=15m,1h,4h
CLOSE_DELAY_MINUTES=2
KLINE_LIMIT=1000
CHECK_ON_START=false
ALERT_MODE=separate
PINBAR_MAX_BARS_AFTER_DIVERGENCE=2
API_RETRY_COUNT=3
API_RETRY_DELAY_SECONDS=2

TELEGRAM_ENABLED=true
TELEGRAM_BOT_TOKEN=你的_BotFather_Token
TELEGRAM_CHAT_ID=-1001500906279
TELEGRAM_MENTION=@apm
```

每个周期按 UTC 对齐。延迟 `2` 分钟时，`15m` 在每小时的 `02、17、32、47` 分检查，`1h` 在每小时的 `02` 分检查，`4h` 在 `00:02、04:02、08:02` 等时点检查。`DISPLAY_TIMEZONE` 控制日志和通知的显示时区。Binance 请求失败时按 `API_RETRY_COUNT` 重试，其余市场继续运行。同一个 `STATE_FILE` 保存已发送告警及组合信号的等待状态。

```bash
cd /opt/pinbar_macd_div/macd_pinbar_monitor
python3 -m venv .venv
cp -n .env.example .env
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -u macd_pinbar_monitor.py
```

部署时保留整个 `pinbar_macd_div` 目录。监控入口会直接导入旁边的 `macd_divergence_detector/` 和 `pinbar_detector/`。示例使用 `/opt/pinbar_macd_div` 和系统用户 `trade`，按 VPS 实际路径和账户替换。运行账户需要读取 `.env`，并能写入状态文件、锁文件和日志所在目录。

没有其他实例占用状态文件时，可以立即检查一次最新已收线 K 线：

```bash
.venv/bin/python macd_pinbar_monitor.py --once
```

## VPS 运行方式

同一套监测选择一种运行方式，并沿用原有 `STATE_FILE`。切换前先停掉原实例。部署新版前启动的旧进程尚未持有新版锁，需要先核对并停止旧启动项。Bot Token 保留在 `.env`。

### 推荐使用 systemd 管理常驻进程

将以下内容保存为 `/etc/systemd/system/macd-pinbar-monitor.service`。服务开机运行，进程退出后 10 秒重启，日志可通过 `journalctl` 查看。

```ini
[Unit]
Description=MACD divergence and Pin Bar monitor
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=trade
WorkingDirectory=/opt/pinbar_macd_div/macd_pinbar_monitor
ExecStart=/opt/pinbar_macd_div/macd_pinbar_monitor/.venv/bin/python -u macd_pinbar_monitor.py
Restart=always
RestartSec=10s

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now macd-pinbar-monitor.service
sudo journalctl -u macd-pinbar-monitor.service -n 50
```

### 方案一：cron 检查并重启常驻进程

适合以 cron 管理进程的 VPS。在 `/etc/crontab` 加入下面一行。若使用 `trade` 用户自己的 `crontab -e`，去掉时间字段后的 `trade`。

```cron
*/5 * * * * trade cd /opt/pinbar_macd_div/macd_pinbar_monitor && .venv/bin/python watchdog.py >> watchdog.log 2>&1
```

`watchdog.py` 每次检查状态锁，空闲时启动常驻监控，监控日志写入 `monitor.log`。巡检能发现进程退出。若进程仍持有锁但行情请求持续失败，需看监控日志。计划停机前先停用这条 cron，避免它在下次检查时重新拉起。

### 方案二：cron 每五分钟执行一次到期扫描

```cron
*/5 * * * * trade cd /opt/pinbar_macd_div/macd_pinbar_monitor && .venv/bin/python -u run.py >> cron.log 2>&1
```

`run.py` 按 `.env` 的 `INTERVALS` 和 `CLOSE_DELAY_MINUTES` 计算各周期最新到期的已收线 K 线。成功后按币种、周期记录进度，后续 cron 跳过已完成的 K 线。失败时本次退出码为 `1`，下次 cron 会重试仍属于最新到期的一根。停机恢复后只处理各周期最新到期的一根。

标准 `*/5` 加延迟 `2` 分钟时，15m 扫描实际在 `:05、:20、:35、:50` 开始。若延迟固定为 `2` 分钟，可用 `2-59/5` 把 cron 移到 `:02、:07、:12` 等时点。若经常调整延迟，可改用 `* * * * *`，由 `run.py` 按配置判断到期。手动 `--once` 会扫描所有配置周期最新已收线的一根，适合现场核对。长时间停机漏过的历史 K 线需要另行回放。
