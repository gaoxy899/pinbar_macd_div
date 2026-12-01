# MACD 背离 + Pin Bar：Cloud Run 部署备忘

此项目使用 Cloud Run 的源码部署：`gcloud run jobs deploy --source .` 会自动交给 Cloud Build 建镜像并部署，因此不需要 Docker、Dockerfile 或手动执行 `gcloud builds submit`。

根目录的 `main.py` 是程序入口，`detectors/` 则保存 MACD 与 Pin Bar 检测模块。根目录的 `Procfile` 明确指定执行 `python main.py`；这是一次性 Job 必需的启动指令，请保留它。

## 使用 `env.cloudrun.yaml` 设置变量

所有非机密运行配置已放在 [env.cloudrun.yaml](env.cloudrun.yaml)。Cloud Run 不会自动读取 `.env`；部署时使用 `--env-vars-file` 才会将变量传进 Job。

Telegram Token、Chat ID 等机密不能写进此文件，仍要使用 Cloud Run Console 的 **Variables & Secrets** 或 Secret Manager。

## 首次部署 / 修正配置

在 Cloud Shell 中进入已上传的项目目录后执行。第一次先只检查一个币种与一个周期，并关闭 Telegram：

```sh
gcloud run jobs deploy macd-pinbar-job \
  --source . \
  --region europe-west2 \
  --tasks 1 \
  --max-retries 1 \
  --task-timeout 5m \
  --env-vars-file env.cloudrun.yaml
```

手动运行并等待完成：

```sh
gcloud run jobs execute macd-pinbar-job \
  --region europe-west2 \
  --wait
```

查看日志：**Cloud Run → Jobs → macd-pinbar-job → Executions → 最新一次执行 → Logs**。

- `market_checked`：检查成功，无论是否有信号都会出现。
- `signal_detected`：最新已收盘 K 线出现信号。
- `job_completed`：整次 Job 成功结束。

## 修改币种、周期或功能

直接编辑 `env.cloudrun.yaml`，例如：

```yaml
SYMBOLS: "BTCUSDT,ETHUSDT,SOLUSDT"
INTERVALS: "15m,1h,4h"
DETECT_IFVG_FVG: "true"
```

然后使用同一份配置更新 Job：

```sh
gcloud run jobs update macd-pinbar-job \
  --region europe-west2 \
  --env-vars-file env.cloudrun.yaml
```

## 启用 Telegram（可选）

1. 编辑 `env.cloudrun.yaml`，把 `TELEGRAM_ENABLED` 改为 `"true"`，并运行一次“修改币种、周期或功能”中的更新命令。
2. 在 **Secret Manager** 建立 `telegram-bot-token` 与 `telegram-chat-id` 两个 Secret。
3. 打开 **Cloud Run → Jobs → macd-pinbar-job → Edit → Variables & Secrets**，将以下环境变量连接到对应 Secret 的 `latest` 版本：
   - `TELEGRAM_BOT_TOKEN` → `telegram-bot-token`
   - `TELEGRAM_CHAT_ID` → `telegram-chat-id`
4. 保存后再手动执行一次 Job。

不要上传或提交 Telegram Token。项目不保存信号状态；若 Job 因网络错误被重试，Telegram 可能重复通知同一根 K 线。

## 定时执行

确认手动运行正常后，在 **Cloud Run → Jobs → macd-pinbar-job → Triggers** 选择 **Add Scheduler Trigger**：

- 15 分钟 K 线：`1,16,31,46 * * * *`
- 1 小时 K 线：`1 * * * *`
- 4 小时 K 线：`1 0,4,8,12,16,20 * * *`
- 时区：`UTC`

## 更新代码

上传修改后的项目文件后，重复“首次部署 / 修正配置”的 `gcloud run jobs deploy --source .` 命令即可。Cloud Run 会重新触发 Cloud Build，并更新现有 Job。
