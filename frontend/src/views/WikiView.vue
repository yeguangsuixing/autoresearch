<template>
  <div class="wiki-page">
    <div class="wiki-head">
      <div class="wiki-head-text">
        <h1>接入文档</h1>
        <p class="muted">
          把 Orbit 的通知接到你的 IM、工单系统或自动化平台。站内铃铛始终可用，Webhook 是可选的外发通道。
        </p>
      </div>
      <nav class="wiki-toc" aria-label="本页目录">
        <a href="#overview">概览</a>
        <a href="#webhook">Webhook 接入</a>
        <a href="#status">状态与测试</a>
        <a href="#troubleshooting">排错</a>
        <a href="#notifications-api">站内通知 API</a>
      </nav>
    </div>

    <section id="overview" class="panel">
      <h2>概览</h2>
      <p>
        <b>通知中心</b>统一承接实验失败、目标状态变化、调度异常、环境不可达等系统事件，并按严重度
        <code>info</code> / <code>warning</code> / <code>critical</code> 分级。
      </p>
      <div class="wiki-cols">
        <div>
          <h4>站内通知（始终可用）</h4>
          <p>顶栏铃铛、未读徽标与通知面板由后端 <code>GET /notifications</code> 提供，无需任何额外配置，登录即可使用。</p>
        </div>
        <div>
          <h4>Webhook（可选外发）</h4>
          <p>
            配置 <code>ORBIT_NOTIFY_WEBHOOK_URL</code> 后，达到最小级别的通知会以
            <code>POST application/json</code> 推送到你的地址；未配置时只保留站内通知，不影响业务。
          </p>
        </div>
      </div>
      <p class="muted wiki-chain">
        链路：业务事件 → 通知中心写入站内通知 → 达到 <code>ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY</code> 的通知 → POST 到 Webhook。
      </p>
    </section>

    <section id="status" class="panel" data-testid="webhook-status">
      <div class="between">
        <h2 style="margin: 0">Webhook 状态</h2>
        <button
          class="small"
          type="button"
          data-testid="webhook-status-refresh"
          :disabled="statusLoading"
          @click="loadStatus"
        >
          {{ statusLoading ? '刷新中…' : '刷新' }}
        </button>
      </div>

      <div v-if="statusLoading && !status && !statusError" class="muted wiki-status-loading">
        正在读取 Webhook 状态…
      </div>

      <div v-if="statusError" class="wiki-status-error" data-testid="webhook-status-error">
        <span>状态读取失败：{{ statusError }}</span>
        <button class="small" type="button" data-testid="webhook-status-retry" @click="loadStatus">重试</button>
      </div>

      <template v-if="status">
        <div class="wiki-status-grid">
          <div>
            <span class="muted">状态</span>
            <b>
              <span
                class="tag"
                :class="status.enabled ? 'run' : 'gray'"
                data-testid="webhook-enabled"
              >{{ status.enabled ? '已启用' : '未启用' }}</span>
            </b>
          </div>
          <div>
            <span class="muted">最小级别</span>
            <b data-testid="webhook-min-severity">{{ status.min_severity || '—' }}</b>
            <small class="muted">{{ severityHint }}</small>
          </div>
          <div>
            <span class="muted">目标 host</span>
            <b data-testid="webhook-host">{{ status.url_host || '—' }}</b>
            <small v-if="status.transport" class="muted">{{ status.transport }}</small>
          </div>
          <div>
            <span class="muted">最近一次成功外发</span>
            <b data-testid="webhook-last-sent">{{ lastSentText }}</b>
          </div>
        </div>

        <p v-if="!status.enabled" class="wiki-config-hint" data-testid="webhook-config-hint">
          尚未启用：请在 Orbit 服务端设置环境变量
          <code>ORBIT_NOTIFY_WEBHOOK_URL</code>，可选设置
          <code>ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY</code>，然后重启服务。站内通知不受影响。
        </p>
        <p v-else class="muted wiki-status-note">
          Webhook 已启用。若接收端迟迟没有请求，请先点「发送测试通知」，再对照下方「排错」检查。
        </p>
      </template>

      <div class="wiki-test-row">
        <button
          class="primary small"
          type="button"
          data-testid="webhook-test-btn"
          :disabled="testRunning"
          @click="sendTest"
        >
          {{ testRunning ? '发送中…' : '发送测试通知' }}
        </button>
        <span
          class="wiki-test-result"
          :class="testTone"
          data-testid="webhook-test-result"
          aria-live="polite"
        >{{ testResult }}</span>
      </div>
    </section>

    <section id="webhook" class="panel">
      <h2>Webhook 接入</h2>
      <p>
        Webhook 采用最简单的 HTTP 回调：Orbit 主动向你配置的 URL 发送 JSON。适合接入飞书/钉钉机器人中转、
        企业微信应用、工单系统或自建告警平台。
      </p>

      <h3>1. 启用方式</h3>
      <p>在 Orbit 服务进程的环境变量中设置以下变量，然后重启服务：</p>
      <CodeBlock label="环境变量" :code="envExample" />
      <div class="scroll">
        <table class="wiki-table">
          <thead>
            <tr><th>变量</th><th>必填</th><th>说明</th></tr>
          </thead>
          <tbody>
            <tr>
              <td><code>ORBIT_NOTIFY_WEBHOOK_URL</code></td>
              <td>是</td>
              <td>接收端完整 URL，例如 <code>https://hooks.example.com/orbit</code>。未设置时 Webhook 关闭。</td>
            </tr>
            <tr>
              <td><code>ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY</code></td>
              <td>否</td>
              <td>最小外发级别：<code>info</code> / <code>warning</code> / <code>critical</code>，默认 <code>critical</code>。</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="muted">
        修改环境变量必须重启服务才会生效；重启后可在上方状态卡片确认「已启用」、目标 host 与最小级别。
      </p>

      <h3>2. 请求约定</h3>
      <div class="scroll">
        <table class="wiki-table">
          <tbody>
            <tr><th>方法</th><td><code>POST</code></td></tr>
            <tr><th>Content-Type</th><td><code>application/json</code></td></tr>
            <tr><th>超时</th><td>5 秒；超时按失败处理</td></tr>
            <tr><th>投递语义</th><td>至少一次（at-least-once），服务重启或重试可能重复投递</td></tr>
            <tr><th>成功判定</th><td>接收端返回 <code>2xx</code>；非 2xx 或网络错误视为失败</td></tr>
            <tr><th>鉴权</th><td>
              当前版本不发送签名头。建议把随机 token 放进 URL（路径或查询串），接收端校验后再处理；
              不要把 Webhook URL 提交到公开仓库。
            </td></tr>
          </tbody>
        </table>
      </div>

      <h3>3. 请求体</h3>
      <p>一次请求携带一条通知，字段完整示例：</p>
      <CodeBlock label="POST body" :code="payloadExample" />
      <div class="scroll">
        <table class="wiki-table">
          <thead>
            <tr><th>字段</th><th>类型</th><th>说明</th></tr>
          </thead>
          <tbody>
            <tr><td><code>id</code></td><td>number</td><td>通知 ID，全局唯一，推荐用于幂等去重。</td></tr>
            <tr><td><code>kind</code></td><td>string</td><td>事件类型，如 <code>train_failed</code>。</td></tr>
            <tr><td><code>severity</code></td><td>string</td><td><code>info</code> / <code>warning</code> / <code>critical</code>。</td></tr>
            <tr><td><code>title</code></td><td>string</td><td>一句话标题。</td></tr>
            <tr><td><code>body</code></td><td>string</td><td>详情，可能是多行日志摘要。</td></tr>
            <tr><td><code>link_path</code></td><td>string</td><td>站内相对路径，如 <code>/goals/4</code>，可拼到 Orbit 域名后跳转。</td></tr>
            <tr><td><code>created_at</code></td><td>string</td><td>通知创建时间，<code>YYYY-MM-DD HH:mm:ss</code>（东八区）。</td></tr>
            <tr><td><code>user_id</code></td><td>number</td><td>通知所属用户。</td></tr>
          </tbody>
        </table>
      </div>

      <h3>4. 事件类型</h3>
      <p>
        下表是默认分级，便于选择阈值；实际是否外发<strong>以服务端配置的阈值为准</strong>。
        同一个 <code>kind</code> 可能因结果不同落在不同级别（例如 <code>breeding_failed</code> 的
        failed / cancelled 与 partial、<code>goal_state</code> 的异常与恢复）。
      </p>
      <div class="wiki-events">
        <div class="wiki-event-group">
          <h4><span class="tag fail">critical</span> 严重</h4>
          <ul>
            <li v-for="kind in criticalEvents" :key="'c-' + kind"><code>{{ kind }}</code></li>
          </ul>
        </div>
        <div class="wiki-event-group">
          <h4><span class="tag best">warning</span> 警告</h4>
          <ul>
            <li v-for="kind in warningEvents" :key="'w-' + kind"><code>{{ kind }}</code></li>
          </ul>
        </div>
        <div class="wiki-event-group">
          <h4><span class="tag gray">info</span> 信息</h4>
          <ul>
            <li v-for="kind in infoEvents" :key="'i-' + kind"><code>{{ kind }}</code></li>
          </ul>
        </div>
      </div>
      <p class="muted">
        默认 <code>critical</code> 只会外发严重事件；联调时可临时把最小级别调到 <code>info</code>，
        确认链路后再调回。
      </p>

      <h3>5. 接收端示例</h3>
      <p>
        以下示例都可直接运行。把 <code>ORBIT_NOTIFY_WEBHOOK_URL</code> 指向对应地址即可；
        URL 中的 <code>&lt;随机串&gt;</code> 建议替换为足够长的随机 token。
      </p>

      <h4>FastAPI（Python）</h4>
      <CodeBlock label="receiver.py" :code="fastapiExample" />
      <p class="muted">
        启动：<code>uvicorn receiver:app --host 0.0.0.0 --port 9000</code>；
        配置：<code>ORBIT_NOTIFY_WEBHOOK_URL=http://&lt;orbit-host&gt;:9000/orbit/webhook/&lt;随机串&gt;</code>。
      </p>

      <h4>Node / Express</h4>
      <CodeBlock label="receiver.js" :code="nodeExample" />
      <p class="muted">
        启动：<code>node receiver.js</code>；配置：
        <code>ORBIT_NOTIFY_WEBHOOK_URL=http://&lt;orbit-host&gt;:9000/orbit/webhook</code>。
      </p>

      <h4>Shell（netcat + while read）</h4>
      <p class="muted">
        适合在没有 Python/Node 的机器上临时抓包。需要支持 <code>-e</code> 的传统 netcat
        （如 Debian/Ubuntu 的 <code>netcat-traditional</code>）。
      </p>
      <CodeBlock label="hook-handler.sh" :code="shellExample" />
      <p class="muted">
        先 <code>chmod +x hook-handler.sh</code>，再按脚本末尾的命令启动；
        收到的 JSON 会打印在终端并追加到 <code>/tmp/orbit-webhook.log</code>。
      </p>

      <h3>6. 幂等与重试建议</h3>
      <ul class="wiki-list">
        <li><b>按 <code>id</code> 去重</b>：把已处理的 id 写入 Redis Set、数据库唯一键或本地持久化集合；重复请求直接返回 200。</li>
        <li><b>快速返回</b>：接收端只做校验和入队，耗时处理放到后台，避免 5 秒超时。</li>
        <li><b>失败要明确</b>：返回非 2xx 会被视为失败并触发重试；不要用 200 掩盖处理失败。</li>
        <li><b>允许重复</b>：投递语义是至少一次，重启、超时重试都可能产生重复，业务侧必须幂等。</li>
        <li><b>保留原始请求</b>：排错时记录请求头、body 与响应码，至少保留最近若干条。</li>
      </ul>

      <h3 id="troubleshooting">7. 排错</h3>
      <p>
        上方状态卡片会显示「已启用 / 未启用」、最小级别、目标 host 和最近一次成功外发时间；
        点「发送测试通知」会立即调用 <code>POST /notify-webhook/test</code>，并显示成功条数、未配置提示或具体错误。
      </p>
      <div class="scroll">
        <table class="wiki-table">
          <thead>
            <tr><th>现象</th><th>可能原因与处理</th></tr>
          </thead>
          <tbody>
            <tr>
              <td>状态为「未启用」</td>
              <td>没有设置 <code>ORBIT_NOTIFY_WEBHOOK_URL</code>，或设置后没有重启服务。</td>
            </tr>
            <tr>
              <td>状态已启用，但收不到</td>
              <td>最小级别过高（默认 <code>critical</code>）。临时改为 <code>info</code> 后点「发送测试通知」验证。</td>
            </tr>
            <tr>
              <td>测试返回失败</td>
              <td>检查 DNS、网络连通性、HTTPS 证书、防火墙，以及接收端是否返回 5xx；错误信息会直接展示。</td>
            </tr>
            <tr>
              <td>接收端有请求但返回非 2xx</td>
              <td>Orbit 会按失败重试。先修复接收端逻辑，确认返回 200 且响应体是合法 JSON。</td>
            </tr>
            <tr>
              <td>同一通知收到多次</td>
              <td>至少一次投递的正常表现。按 <code>id</code> 去重，不要依赖「只投递一次」。</td>
            </tr>
            <tr>
              <td>URL 带 token 仍被伪造</td>
              <td>当前无签名。请使用长随机 token、HTTPS，并在网关层限制来源 IP；不要把 URL 写进前端或公开文档。</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>本地验证是否有请求发出，可以起一个临时接收端观察原始请求：</p>
      <CodeBlock label="本地抓包" :code="localCaptureExample" />

      <h3 id="status-api">状态与测试接口</h3>
      <p>页面状态卡片与测试按钮使用以下后端接口（前缀 <code>/api/v1</code>）：</p>
      <div class="scroll">
        <table class="wiki-table">
          <thead>
            <tr><th>接口</th><th>响应</th></tr>
          </thead>
          <tbody>
            <tr>
              <td><code>GET /notify-webhook/status</code></td>
              <td><code>{ enabled, min_severity, url_host, transport, last_sent_at }</code></td>
            </tr>
            <tr>
              <td><code>POST /notify-webhook/test</code></td>
              <td><code>{ ok, enabled, sent, error }</code>；发送一条测试通知并返回结果。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section id="notifications-api" class="panel">
      <h2>其他接入：站内通知 API</h2>
      <p>
        二次开发可以直接读取站内通知，不必依赖 Webhook。所有接口都需要登录态
        <code>Authorization: Bearer &lt;token&gt;</code>，前缀为 <code>/api/v1</code>。
      </p>
      <CodeBlock label="curl" :code="notificationApiExample" />
      <div class="scroll">
        <table class="wiki-table">
          <thead>
            <tr><th>接口</th><th>说明</th></tr>
          </thead>
          <tbody>
            <tr>
              <td><code>GET /notifications?limit=50</code></td>
              <td>返回 <code>{ items, unread }</code>，<code>items</code> 为当前用户通知，按时间倒序。</td>
            </tr>
            <tr>
              <td><code>POST /notifications/read</code></td>
              <td>请求体 <code>{ "ids": [123] }</code> 标记指定通知已读，或 <code>{ "all": true }</code> 全部已读；返回 <code>{ updated }</code>。</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>
        单条通知的类型为 <code>UserNotification</code>（定义在
        <code>frontend/src/api/types.ts</code>），主要字段：
        <code>id</code>、<code>kind</code>、<code>severity</code>、<code>title</code>、<code>body</code>、
        <code>target_type</code>、<code>target_id</code>、<code>link_path</code>、<code>state</code>、
        <code>created_at</code>、<code>read_at</code>。
      </p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api/client'
import type { NotifyWebhookStatus, NotifyWebhookTestResult } from '../api/types'
import { errText, fmtDateTime } from '../utils/format'
import CodeBlock from '../components/CodeBlock.vue'

const status = ref<NotifyWebhookStatus | null>(null)
const statusLoading = ref(false)
const statusError = ref('')
const testRunning = ref(false)
const testResult = ref('')
const testTone = ref<'' | 'ok' | 'error' | 'muted'>('')
let statusSeq = 0

const lastSentText = computed(() =>
  status.value?.last_sent_at ? fmtDateTime(status.value.last_sent_at) : '暂无记录',
)

const severityHint = computed(() => {
  const s = String(status.value?.min_severity || '')
  if (s === 'info') return '全部通知'
  if (s === 'warning') return '警告及以上'
  if (s === 'critical') return '仅严重'
  return ''
})

function normalizeStatus(raw: any): NotifyWebhookStatus {
  return {
    enabled: Boolean(raw?.enabled),
    min_severity: String(raw?.min_severity || 'critical'),
    url_host: String(raw?.url_host || ''),
    transport: String(raw?.transport || ''),
    last_sent_at: raw?.last_sent_at ? String(raw.last_sent_at) : null,
  }
}

async function loadStatus() {
  const seq = ++statusSeq
  statusLoading.value = true
  statusError.value = ''
  try {
    const raw = await api.get<NotifyWebhookStatus>('/notify-webhook/status')
    if (seq !== statusSeq) return
    status.value = normalizeStatus(raw)
  } catch (e: any) {
    if (seq !== statusSeq) return
    statusError.value = errText(e) || '读取状态失败'
  } finally {
    if (seq === statusSeq) statusLoading.value = false
  }
}

async function sendTest() {
  if (testRunning.value) return
  testRunning.value = true
  testResult.value = ''
  testTone.value = ''
  try {
    const res = await api.post<NotifyWebhookTestResult>('/notify-webhook/test')
    if (res?.ok) {
      const sent = Number(res.sent)
      testResult.value =
        Number.isFinite(sent) && sent > 0
          ? `已发送 ${sent} 条测试通知，请检查接收端`
          : '测试通知已提交，请检查接收端'
      testTone.value = 'ok'
    } else if (!res?.enabled) {
      testResult.value =
        'Webhook 未配置：请先在服务端设置环境变量 ORBIT_NOTIFY_WEBHOOK_URL 并重启服务'
      testTone.value = 'muted'
    } else {
      testResult.value = `发送失败：${res?.error || '未知错误'}`
      testTone.value = 'error'
    }
  } catch (e: any) {
    testResult.value = `发送失败：${errText(e) || '未知错误'}`
    testTone.value = 'error'
  } finally {
    testRunning.value = false
  }
}

onMounted(loadStatus)

const criticalEvents = [
  'train_failed',
  'contract_blocked',
  'agent_unconfigured',
  'reply_save_failed',
  'env_unreachable',
  'scheduler_stalled',
  'breeding_failed（failed / cancelled）',
]

const warningEvents = [
  'dispatch_failed',
  'goal_state（异常）',
  'strategy_failed',
  'brief_failed',
  'dialog_truncated / context_limit / tool_rounds',
  'disk_low',
  'stagnant',
  'queued_expired',
  'restart_summary',
  'breeding_failed（partial）',
  'breeding_register_failed',
]

const infoEvents = [
  'experiment_done',
  'experiment_best',
  'breeding_registered',
  'daily_digest',
  'env_recovered',
  'scheduler_recovered',
  'goal_state（恢复）',
]

const envExample = `export ORBIT_NOTIFY_WEBHOOK_URL="https://hooks.example.com/orbit"
# 可选，默认 critical；联调时可临时改为 info
export ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY="critical"

# 修改环境变量后重启 Orbit 服务，再访问 /wiki 查看状态卡片`

const payloadExample = `{
  "id": 123,
  "kind": "train_failed",
  "severity": "critical",
  "title": "实验 #12 训练失败",
  "body": "退出码 1，日志末尾：CUDA out of memory",
  "link_path": "/goals/4",
  "created_at": "2026-12-25 10:05:00",
  "user_id": 7
}`

const fastapiExample = `# receiver.py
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
# 配置：ORBIT_NOTIFY_WEBHOOK_URL=http://<orbit-host>:9000/orbit/webhook/<随机串>`

const nodeExample = `// receiver.js
// npm init -y && npm i express
const express = require("express");

const app = express();
app.use(express.json());

app.post("/orbit/webhook", (req, res) => {
  const { id, kind, severity, title } = req.body;
  console.log("收到通知", id, kind, severity, title);
  res.json({ ok: true }); // 尽快返回 2xx
});

app.listen(9000, () => console.log("webhook listening on :9000"));`

const shellExample = `#!/usr/bin/env bash
# hook-handler.sh：配合 nc -e 逐行读取请求头，按 Content-Length 读取 JSON 并回显
len=0
while IFS= read -r line; do
  line=\${line%$'\\r'}
  [ -z "$line" ] && break
  case "$line" in
    Content-Length:*) len=\${line#*: }; len=\${len// /} ;;
  esac
done
body=$(head -c "$len")
printf '%s\\n' "$body" | tee -a /tmp/orbit-webhook.log

printf 'HTTP/1.1 200 OK\\r\\nContent-Type: application/json\\r\\nConnection: close\\r\\n\\r\\n{"ok":true}\\n'

# 启动（需要支持 -e 的传统 netcat，如 netcat-traditional）：
# while true; do nc -l -p 9000 -e ./hook-handler.sh; done
#
# 本机自测：
# curl -sS -X POST http://127.0.0.1:9000/orbit/webhook \\
#   -H 'Content-Type: application/json' \\
#   -d '{"id":1,"kind":"test","severity":"info","title":"本地测试"}'`

const localCaptureExample = `# 方式一：临时 HTTP 服务，观察是否有请求打进来（POST 会得到 501，属正常）
python -m http.server 9000

# 方式二：用 nc 监听并打印原始请求（macOS / Linux）
nc -l 9000

# 然后把 ORBIT_NOTIFY_WEBHOOK_URL 指向 http://<本机IP>:9000/orbit
# 修改环境变量后重启 Orbit 服务，并在页面点「发送测试通知」`

const notificationApiExample = `# 最近 50 条通知与未读数
curl -H "Authorization: Bearer $ORBIT_TOKEN" \\
  http://127.0.0.1:8000/api/v1/notifications?limit=50

# 标记指定通知已读
curl -X POST -H "Authorization: Bearer $ORBIT_TOKEN" \\
  -H 'Content-Type: application/json' \\
  -d '{"ids":[123,124]}' \\
  http://127.0.0.1:8000/api/v1/notifications/read

# 全部已读
curl -X POST -H "Authorization: Bearer $ORBIT_TOKEN" \\
  -H 'Content-Type: application/json' -d '{"all":true}' \\
  http://127.0.0.1:8000/api/v1/notifications/read`
</script>

<style scoped>
.wiki-page {
  max-width: 1080px;
}
.wiki-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.wiki-head-text p {
  margin: 2px 0 0;
  max-width: 720px;
}
.wiki-toc {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  font-size: 12.5px;
}
.wiki-toc a {
  white-space: nowrap;
}
.wiki-cols {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr));
  gap: 12px;
  margin: 10px 0;
}
.wiki-cols > div {
  border: 1px solid #e2e9f4;
  border-radius: 12px;
  background: #fbfdff;
  padding: 10px 12px;
}
.wiki-cols h4 {
  margin: 0 0 4px;
}
.wiki-chain {
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed #e2e9f4;
  font-size: 12.5px;
}
.wiki-status-loading {
  padding: 8px 0;
}
.wiki-status-error {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 8px 0;
  padding: 7px 10px;
  border: 1px solid #f0c8c6;
  border-radius: 9px;
  background: #fff4f3;
  color: #b0322c;
  font-size: 12.5px;
}
.wiki-status-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(180px, 100%), 1fr));
  gap: 10px;
  margin: 10px 0;
}
.wiki-status-grid > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid #e4ebf5;
  border-radius: 10px;
  background: #fbfdff;
}
.wiki-status-grid b {
  font-size: 13.5px;
  overflow-wrap: anywhere;
}
.wiki-status-grid .tag {
  margin-left: 0;
}
.wiki-config-hint {
  margin: 8px 0;
  padding: 8px 11px;
  border: 1px solid #f0d49a;
  border-radius: 9px;
  background: #fff8e9;
  color: #8a5a00;
  font-size: 12.5px;
}
.wiki-status-note {
  font-size: 12.5px;
}
.wiki-test-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid #eef2f7;
}
.wiki-test-result {
  font-size: 12.5px;
  color: #52657d;
  overflow-wrap: anywhere;
}
.wiki-test-result.ok {
  color: #0b7a58;
  font-weight: 600;
}
.wiki-test-result.error {
  color: #b0322c;
  font-weight: 600;
}
.wiki-test-result.muted {
  color: #8a5a00;
}
.wiki-table {
  white-space: normal;
}
.wiki-table th {
  white-space: nowrap;
}
.wiki-table td {
  vertical-align: top;
  line-height: 1.6;
}
.wiki-events {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr));
  gap: 10px;
  margin: 10px 0;
}
.wiki-event-group {
  border: 1px solid #e3eaf4;
  border-radius: 11px;
  background: #fbfdff;
  padding: 8px 11px;
  min-width: 0;
}
.wiki-event-group h4 {
  margin: 0 0 5px;
}
.wiki-event-group ul {
  margin: 0;
  padding-left: 17px;
  font-size: 12.5px;
  line-height: 1.8;
}
.wiki-event-group code {
  overflow-wrap: anywhere;
}
.wiki-list {
  margin: 8px 0;
  padding-left: 20px;
  line-height: 1.85;
}
.wiki-list li {
  margin: 2px 0;
}
.wiki-page code {
  padding: 1px 5px;
  border-radius: 5px;
  background: #f0f4fa;
  color: #22344e;
  font: 12px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  overflow-wrap: anywhere;
}
.wiki-page pre code {
  padding: 0;
  background: none;
  color: inherit;
  font: inherit;
}
@media (max-width: 900px) {
  .wiki-head {
    align-items: flex-start;
  }
}
</style>
