<!-- title: Webhook 接入 | section: webhook | summary: Orbit Webhook 接入说明：配置方式、请求约定、接收端示例、幂等与重试、排错与状态接口 -->
# Webhook 接入

Webhook 采用最简单的 HTTP 回调：Orbit 主动向你配置的 URL 发送 JSON。适合接入飞书/钉钉机器人中转、企业微信应用、工单系统或自建告警平台。

## 1. 启用方式

在 Orbit 服务进程的环境变量中设置以下变量，然后重启服务：

- **ORBIT_NOTIFY_WEBHOOK_URL**（必填）：接收端完整 URL，例如 `https://hooks.example.com/orbit`。未设置时 Webhook 关闭。
- **ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY**（可选，默认 `critical`）：最小外发级别：`info` / `warning` / `critical`，默认 `critical`。

修改环境变量必须重启服务才会生效；重启后可在上方状态卡片确认「已启用」、目标 host 与最小级别。

## 2. 请求约定

- **方法**：`POST`
- **Content-Type**：`application/json`
- **超时**：5 秒；超时按失败处理
- **投递语义**：至少一次（at-least-once），服务重启或重试可能重复投递
- **成功判定**：接收端返回 `2xx`；非 `2xx` 或网络错误视为失败
- **鉴权**：当前版本不发送签名头。建议把随机 token 放进 URL（路径或查询串），接收端校验后再处理；不要把 Webhook URL 提交到公开仓库。

## 3. 请求体

一次请求携带一条通知，字段完整示例：

```json
{
  "id": 123,
  "kind": "train_failed",
  "severity": "critical",
  "title": "实验 #12 训练失败",
  "body": "退出码 1，日志末尾：CUDA out of memory",
  "link_path": "/goals/4",
  "created_at": "2026-12-25 10:05:00",
  "user_id": 7
}
```

## 4. 事件类型

下表是默认分级，便于选择阈值；实际是否外发以服务端配置的阈值为准。同一个 kind 可能因结果不同落在不同级别（例如 breeding_failed 的 failed / cancelled 与 partial、goal_state 的异常与恢复）。

### 严重 (critical)
- `train_failed`
- `contract_blocked`
- `agent_unconfigured`
- `reply_save_failed`
- `env_unreachable`
- `scheduler_stalled`
- `breeding_failed（failed / cancelled）`
- `breeding_failed（partial）`

### 警告 (warning)
- `dispatch_failed`
- `goal_state（异常）`
- `strategy_failed`
- `brief_failed`
- `dialog_truncated / context_limit / tool_rounds`
- `disk_low`
- `stagnant`
- `queued_expired`
- `restart_summary`
- `breeding_failed（partial）`
- `breeding_register_failed`

### 信息 (info)
- `experiment_done`
- `experiment_best`
- `breeding_registered`
- `daily_digest`
- `env_recovered`
- `scheduler_recovered`
- `goal_state（恢复）`

## 5. 接收端示例

以下示例都可直接运行。把 `ORBIT_NOTIFY_WEBHOOK_URL` 指向对应地址即可；URL 中的 `<随机串>` 建议替换为足够长的随机 token。

### FastAPI（Python）

```python
# receiver.py
# pip install fastapi uvicorn

import os
from fastapi import FastAPI, HTTPException, Request

TOKEN = os.environ.get("ORBIT_HOOK_TOKEN", "")
app = FastAPI()


@app.post("/orbit/webhook/{token}")
async def orbit_webhook(token: str, request: Request):
    if TOKEN and token != TOKEN:
        raise HTTPException(status_code=403, detail="invalid token")
    payload = await request.json()
    # 用 id 做幂等去重；重复投递直接返回 200
    print("收到通知", payload["id"], payload["severity"], payload["title"])
    return {"ok": True}

# 启动：uvicorn receiver:app --host 0.0.0.0 --port 9000
# 配置：ORBIT_NOTIFY_WEBHOOK_URL=http://<orbit-host>:9000/orbit/webhook/<随机串>
```

### Node / Express

```javascript
// receiver.js
// npm init -y && npm i express

const express = require("express");
const app = express();

app.use(express.json());

app.post("/orbit/webhook", (req, res) => {
  const { id, kind, severity, title } = req.body;
  console.log("收到通知", id, kind, severity, title);
  res.json({ ok: true }); // 尽快返回 2xx
});

app.listen(9000, () => console.log("webhook listening on :9000"));
# 配置：ORBIT_NOTIFY_WEBHOOK_URL=http://<orbit-host>:9000/orbit/webhook
```

### Shell（netcat + while read）

```bash
#!/usr/bin/env bash
# hook-handler.sh：配合 nc -e 逐行读取请求头，按 Content-Length 读取 JSON 并回显
len=0
while IFS= read -r line; do
  line=\${line%$'\\r'}  # 去除回车符
  [ -z "$line" ] && break
  case "$line" in
    Content-Length:*) len=\${line#*: }; len=\${len// /} ;;  # 解析 Content-Length
  esac
done
body=$(head -c "$len")
printf '%s\\n' "$body" | tee -a /tmp/orbit-webhook.log

printf 'HTTP/1.1 200 OK\\r\\nContent-Type: application/json\\r\\nConnection: close\\r\\n\\r\\n{"ok":true}\\n'

# 启动（需要支持 -e 的传统 netcat，如 netcat-traditional）：
# while true; do nc -l -p 9000 -e ./hook-handler.sh; done

# 本机自测：
# curl -sS -X POST http://127.0.0.1:9000/orbit/webhook \\
#   -H 'Content-Type: application/json' \\
#   -d '{"id":1,"kind":"test","severity":"info","title":"本地测试"}'
```

## 6. 幂等与重试建议

- **按 id 去重**：把已处理的 id 写入 Redis Set、数据库唯一键或本地持久化集合；重复请求直接返回 200。
- **快速返回**：接收端只做校验和入队，耗时处理放到后台，避免 5 秒超时。
- **失败要明确**：返回非 2xx 会被视为失败并触发重试；不要用 200 擅自掩盖处理失败。
- **允许重复**：投递语义是至少一次，重启、超时重试都可能产生重复，业务侧必须幂等。
- **保留原始请求**：排错时记录请求头、body 与响应码，至少保留最近若干条。