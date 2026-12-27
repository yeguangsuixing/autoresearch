<template>
  <div class="wiki-page">
    <div class="wiki-head">
      <div class="wiki-head-text">
        <h1>接入文档</h1>
        <p class="muted">
          把 Orbit 的通知接到你的 IM、工单系统或自动化平台。站内铃铛始终可用，Webhook 是可选的外发通道。
          页面末尾还包含数据库（PostgreSQL）的切换、迁移与回退说明，以及从旧版本升级到当前 main 的环境升级指南。
          本页也说明自进化提案机制：质量信号如何变成提示词 / 工具 / 工作流 / 代码补丁提案，以及离线回放、人工审批与隔离验证。
        </p>
      </div>
      <div v-if="showSearch" class="wiki-search-toolbar" data-testid="wiki-search-bar">
        <input
          v-model="searchQuery"
          type="search"
          class="wiki-search-input"
          data-testid="wiki-search-input"
          placeholder="搜索接入文档，例如：Webhook 事件类型、PostgreSQL 迁移"
          aria-label="搜索接入文档"
          @input="onSearchInput"
          @keydown="onSearchKeydown"
        />
        <button
          v-if="searchQuery"
          type="button"
          class="small"
          data-testid="wiki-search-clear"
          @click="handleClear"
        >清除</button>
        <select
          v-if="sections.length > 0"
          v-model="searchSection"
          class="wiki-search-section"
          data-testid="wiki-search-section"
          aria-label="按章节筛选"
          @change="onSectionChange"
        >
          <option value="">全部章节</option>
          <option v-for="section in sections" :key="section.id" :value="section.id">
            {{ section.title }}
          </option>
        </select>
      </div>
      <nav class="wiki-toc" aria-label="本页目录">
        <a href="#overview">概览</a>
        <a href="#webhook">Webhook 接入</a>
        <a href="#status">状态与测试</a>
        <a href="#troubleshooting">排错</a>
        <a href="#notifications-api">站内通知 API</a>
        <a href="#evolution">自进化提案</a>
        <a href="#database">数据库（PostgreSQL）</a>
        <a href="#upgrade">环境升级</a>
      </nav>
    </div>

    <div
      v-if="searchPanelVisible"
      class="panel wiki-search-panel"
      data-testid="wiki-search-results"
    >
      <div v-if="searchLoading" class="wiki-search-loading" data-testid="wiki-search-loading">搜索中…</div>
      <div v-else-if="searchError" class="wiki-search-error" data-testid="wiki-search-error">
        <span>搜索失败：{{ searchError }}</span>
        <button class="small" type="button" data-testid="wiki-search-retry" @click="runSearch">重试</button>
      </div>
      <div v-else-if="searchExecuted && searchResults.length === 0" class="wiki-search-empty" data-testid="wiki-search-empty">
        没有找到匹配的文档，试试更短的关键词
      </div>
      <div v-else-if="searchResults.length > 0" class="wiki-search-list">
        <div
          v-for="(result, idx) in searchResults"
          :key="String(result.id) + '-' + idx"
          data-testid="wiki-search-result"
          class="wiki-search-result-item"
          :class="{ 'wiki-search-active': selectedIndex === idx }"
          @click="gotoResult(result)"
        >
          <div class="wiki-search-result-meta">
            <span class="tag wiki-search-badge">{{ sectionTitle(result.section) }}</span>
            <span class="wiki-search-title">{{ result.title }}</span>
          </div>
          <div class="wiki-search-snippet" v-html="renderSnippet(result.snippet)"></div>
        </div>
      </div>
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

    <section id="evolution" class="panel" data-testid="wiki-evolution">
      <h2>自进化提案</h2>
      <p>
        自进化提案把「质量观测」里记录的问题，变成可以评审、可以回放的改进建议。提案分四层：
        <code>prompt</code>（提示词优化）、<code>tool</code>（工具候选）、<code>workflow</code>（工作流候选）、
        <code>code</code>（代码补丁）。新提案一律先进入 <code>draft</code>（待审），由运维管理员人工接受或拒绝，
        再单独执行「应用」或「应用并验证」。系统只产出提案，不会自动改动线上行为。
      </p>

      <h4 id="这是什么">这是什么</h4>
      <p>
        每条提案是一份「假设 + 建议内容 + 证据」：<code>title</code>（标题）、<code>hypothesis</code>（假设）、
        <code>patch</code>（建议内容，提示词类为不超过 200 字的中文规则）、<code>evidence</code>（证据 JSON）、
        <code>eval</code>（回放结果）与 <code>source</code>（来源）。它回答的是「最近哪些地方反复出问题，以及可以怎么改」，
        而不是直接替你改配置。
      </p>

      <h4 id="信号从哪里来">信号从哪里来</h4>
      <p>
        默认统计最近 <b>168 小时</b>（7 天）的质量信号，可通过 <code>hours</code> 参数调整，范围 1–720 小时。共四类来源：
      </p>
      <ul>
        <li><b>对话轮次失败</b>：协调者对话轮次 <code>ChatTurn</code> 的 <code>status=error</code>。</li>
        <li><b>用户编辑重发</b>：<code>QualityEvent</code> 中 <code>kind=edit_resend</code> 的记录。</li>
        <li><b>工具调用失败</b>：<code>ChatTurnEvent</code> 的 <code>tool_call</code> / <code>tool_result</code> 事件里 <code>ok=false</code>。</li>
        <li><b>派发失败</b>：<code>QualityEvent</code> 中 <code>kind=dispatch_failed</code> 的记录。</li>
      </ul>
      <p class="muted wiki-chain">
        窗口内一条信号都没有时，生成接口返回 <code>422</code> 并提示信号不足，而不是凭空生成提案。
      </p>

      <h4 id="四层提案-提示词-工具-工作流-代码补丁">四层提案分别做什么</h4>
      <div class="wiki-cols">
        <div>
          <p><b><code>prompt</code> 提示词优化</b>：针对反复失败或被改写重发的问题，产出一条可追加到个人 Agent 系统提示词末尾的补充规则。</p>
          <p><b><code>tool</code> 工具候选</b>：按失败的工具调用统计，给出值得补充或加固的工具方向。</p>
        </div>
        <div>
          <p><b><code>workflow</code> 工作流候选</b>：按派发失败与对话轮次失败统计，给出流程编排上的改进方向。</p>
          <p><b><code>code</code> 代码补丁</b>：针对代码缺陷的补丁提案，只能在独立 worktree 里隔离验证，不会自动合并。</p>
        </div>
      </div>

      <h4 id="生成提案时会调用大模型吗">生成提案时会调用大模型吗</h4>
      <p>
        <b>只有 prompt 层会调用大模型</b>，且使用当前用户自己的 Agent 模型配置与凭据（支持回退模型）。
        system 提示要求模型输出 JSON <code>{title, hypothesis, patch}</code>，<code>patch</code> 为不超过 200 字的中文规则；
        调用参数为 <code>temperature=0.2</code>、<code>max_tokens=600</code>。
        模型未配置、调用失败或返回格式异常时，自动退回规则模板（<code>heuristic</code>），生成不会因此中断。
      </p>
      <p>
        <code>tool</code> / <code>workflow</code> 两层完全由规则统计生成，<b>不调用大模型</b>。
        <b><code>code</code> 层没有自动生成器</b>：只能通过 <code>POST /quality/proposals</code> 由人工或外部 Agent 提交。
      </p>

      <h4 id="离线回放评测怎么读">离线回放评测怎么读</h4>
      <p>
        回放只针对 <b>prompt 层</b>：取历史真实协调者请求（第一轮、第一次尝试、且 messages 含 system），
        把补丁拼到 system 末尾，以 <code>temperature=0</code> 重跑，再与原始响应比较。指标只有三个：
      </p>
      <ul>
        <li><code>ok_rate</code>：是否有非空文本或工具调用，占比越高越稳。</li>
        <li><code>avg_chars</code>：平均输出字符数，用来看规则是否把回答压得过短。</li>
        <li><code>tool_call_rate</code>：触发工具调用的比例，过高或过低都值得复核。</li>
      </ul>
      <p class="muted">
        默认取 8 条样本、上限 20 条，结果写入提案的 <code>eval</code> 字段。指标衡量的是「能否正常产出」，
        不代表业务正确率，回放结果只作为人工判断的参考。
      </p>

      <h4 id="人工审批与状态流转">人工审批与状态流转</h4>
      <ul>
        <li><code>draft</code>（待审）：新生成提案的默认状态。</li>
        <li><code>accepted</code>（已接受）/ <code>rejected</code>（已拒绝）：管理员执行 accept / reject 后的状态。</li>
        <li><code>applied</code>（已应用）：应用成功后进入该状态，已应用的提案不能再改状态。</li>
      </ul>
      <p>
        prompt 提案的「应用」会把补丁追加到<b>当前用户个人</b> Agent 的系统提示词末尾，并带 <code>【自进化补充规则 #id】</code>
        标记，重复应用是幂等的；团队共享配置不受影响。同租户、同层、同标题已存在 <code>draft</code> 时直接复用，不会重复创建。
        所有 <code>/quality/*</code> 提案接口都要求运维管理员权限，并按租户隔离。
      </p>

      <h4 id="代码补丁如何隔离验证">代码补丁如何隔离验证</h4>
      <p>
        code 层提案的「应用并验证」在<b>独立 git worktree 与分支</b> <code>rsi/proposal-&lt;id&gt;</code> 上进行：
        先 <code>git apply --check</code> 确认补丁可打，再 <code>git apply</code>；若配置了测试命令，就在该 worktree 内执行。
        全部通过后只提交一个本地 commit，<b>绝不自动 push / merge</b>，留给人工审查。
      </p>
      <p class="muted">
        未配置 <code>ORBIT_EVOLUTION_REPO_ROOT</code> 时该操作直接拒绝执行（<code>409</code>）；
        测试命令由 <code>ORBIT_EVOLUTION_TEST_COMMAND</code> 指定，未配置则只做补丁应用检查。
      </p>

      <h4 id="页面上的-source-标签">页面上的 source 标签含义</h4>
      <p>source 表示提案是怎么来的，页面上显示为「中文（英文原值）」：</p>
      <ul>
        <li><code>llm</code>：大模型生成（仅 prompt 层）。</li>
        <li><code>heuristic</code>：规则启发式生成，包括大模型不可用时的兜底。</li>
        <li><code>manual</code>：人工或外部 Agent 通过接口提交。</li>
        <li><code>signal</code>：默认信号来源标记。</li>
      </ul>

      <h4 id="典型使用步骤">典型使用步骤</h4>
      <ol>
        <li>在「质量观测」（<code>/quality</code>）看失败与重发的分布，确认问题集中在哪一类。</li>
        <li>在「自进化提案」（<code>/evolution</code>）按层生成：prompt 层直接生成，tool / workflow 按统计生成，code 层需人工提交。</li>
        <li>对 prompt 提案跑一次离线回放，比较 <code>ok_rate</code>、<code>avg_chars</code>、<code>tool_call_rate</code>。</li>
        <li>认可方向就接受（accept），不认可就拒绝（reject），避免脏提案进入应用环节。</li>
        <li>应用：prompt 提案写回个人提示词；code 提案在 worktree 中验证，通过后自行 review 那个本地 commit。</li>
      </ol>

      <h4 id="当前边界与限制">当前边界与限制</h4>
      <ul>
        <li>证据面窄：只统计对话失败、编辑重发、工具失败与派发失败四类信号，用户满意度、人工评分等尚未纳入。</li>
        <li>回放指标粗：只有 <code>ok_rate</code> / <code>avg_chars</code> / <code>tool_call_rate</code>，样本默认 8 条，衡量产出是否正常而非业务正确。</li>
        <li>应用范围小：prompt 提案只作用于当前用户个人的 Agent 提示词，不修改团队共享配置。</li>
        <li>code 层需外部提交且只做隔离验证，系统不会自动 push、merge 或回滚。</li>
      </ul>
    </section>

    <section id="database" class="panel">
      <div class="between">
        <h2 style="margin: 0">数据库（PostgreSQL）</h2>
        <button
          class="small"
          type="button"
          data-testid="db-status-refresh"
          :disabled="dbLoading"
          @click="loadDatabase"
        >
          {{ dbLoading ? '刷新中…' : '刷新' }}
        </button>
      </div>
      <p class="muted">
        默认继续使用内置 SQLite（<code>orbit.db</code>），无需任何配置。需要多实例并发、更大数据量或集中备份时，
        可切换到 PostgreSQL。切换只影响服务端存储，页面与接口保持不变。
      </p>

      <div class="wiki-db-card" data-testid="db-status">
        <div v-if="dbLoading && !db && !dbError" class="muted wiki-status-loading">
          正在读取当前数据库…
        </div>

        <div v-if="dbError" class="wiki-status-error" data-testid="db-status-error">
          <span>数据库信息读取失败：{{ dbError }}</span>
          <button class="small" type="button" data-testid="db-status-retry" @click="loadDatabase">重试</button>
        </div>

        <template v-if="db">
          <div class="wiki-status-grid">
            <div>
              <span class="muted">数据库类型</span>
              <b>
                <span
                  class="tag"
                  :class="dbDialect === 'postgresql' ? 'run' : 'gray'"
                  data-testid="db-dialect"
                >{{ dbDialectLabel }}</span>
              </b>
            </div>
            <div>
              <span class="muted">驱动</span>
              <b data-testid="db-driver">{{ db.driver || '未知' }}</b>
            </div>
            <div>
              <span class="muted">版本</span>
              <b data-testid="db-version">{{ db.version || '未知' }}</b>
            </div>
            <div>
              <span class="muted">当前库名</span>
              <b data-testid="db-name">{{ db.database || '未知' }}</b>
            </div>
          </div>

          <p v-if="dbDialect === 'sqlite'" class="wiki-config-hint" data-testid="db-sqlite-hint">
            当前为默认 SQLite 存储，数据在本地 <code>orbit.db</code>。要切换到 PostgreSQL，请先按下方步骤完成备份与
            迁移演练，再设置 <code>ORBIT_DATABASE_URL</code> 并重启服务；确认迁移成功前不要删除 SQLite 文件。
          </p>
          <p v-else-if="dbDialect === 'postgresql'" class="muted wiki-status-note">
            当前已连接 PostgreSQL。迁移或回退后点「刷新」即可确认结果；版本显示「未知」表示服务端未能读取版本信息，
            不影响连接与读写。
          </p>
          <p v-else class="muted wiki-status-note">
            未能识别数据库类型，请检查服务端 <code>ORBIT_DATABASE_URL</code> 配置与后端日志。
          </p>
        </template>
      </div>

      <h3>1. 切换到 PostgreSQL</h3>
      <p>
        <b>默认仍是 SQLite</b>：不设置 <code>ORBIT_DATABASE_URL</code> 时，Orbit 继续使用
        <code>sqlite:///./orbit.db</code>，已有部署无需改动。确认切换后，先停止 Orbit 服务并备份
        <code>orbit.db</code>，再设置环境变量并重启。
      </p>
      <CodeBlock label="环境变量" :code="dbEnvExample" />
      <p>
        仓库根目录提供了 <code>docker-compose.postgres.yml</code>（PostgreSQL 18，映射端口 <code>15433</code>）：
      </p>
      <CodeBlock label="docker compose" :code="dbComposeExample" />
      <ul class="wiki-list">
        <li>
          <b>先备份</b>：停服后复制 <code>orbit.db</code> 及同目录的 <code>orbit.db-wal</code> /
          <code>orbit.db-shm</code>，确认备份可读再继续。
        </li>
        <li>
          <b>健康检查</b>：<code>ps</code> 中数据库服务显示 <code>healthy</code>（或日志出现
          <code>database system is ready to accept connections</code>）后再启动 Orbit；首次初始化数据目录
          可能需要几十秒。
        </li>
        <li>
          <b>端口冲突</b>：<code>15433</code> 被占用时修改 compose 的端口映射，并同步修改
          <code>ORBIT_DATABASE_URL</code> 中的端口。
        </li>
      </ul>

      <h3>2. 数据迁移</h3>
      <p>
        迁移脚本按表读取 SQLite、写入 PostgreSQL，并逐表打印行数。先用 <code>--dry-run</code> 演练，
        确认表清单与行数无误，再执行正式迁移；<code>--truncate</code> 会先清空目标库同名表，
        适合首次切换或重复演练。
      </p>
      <CodeBlock label="迁移脚本" :code="dbMigrateExample" />
      <ul class="wiki-list">
        <li><b>先演练</b>：<code>--dry-run</code> 只读 SQLite 并输出逐表行数，不会写入 PostgreSQL。</li>
        <li><b>清空目标</b>：<code>--truncate</code> 在写入前清空目标表，避免主键冲突；目标库有真实数据时不要加。</li>
        <li><b>逐表行数</b>：脚本对每张表输出 <code>source</code> / <code>target</code> 行数，两者一致才算完成。</li>
        <li>
          <b>序列重置</b>：迁移后脚本按各表最大 <code>id</code> 重置 PostgreSQL 自增序列，避免新写入撞上已有主键；
          可查 <code>pg_sequences</code> 抽查 <code>last_value</code>。
        </li>
      </ul>
      <p>迁移完成后重启 Orbit（<code>ORBIT_DATABASE_URL</code> 指向同一个 PostgreSQL），再按下面步骤验证：</p>
      <CodeBlock label="迁移后验证" :code="dbVerifyExample" />

      <h3>3. 回退到 SQLite</h3>
      <p>
        回退只需把 <code>ORBIT_DATABASE_URL</code> 改回 <code>sqlite:///./orbit.db</code>
        （或直接删除该变量，默认值相同）并重启服务。切换期间 SQLite 文件不会被改写，回退后看到的是切换前的数据；
        切换后在 PostgreSQL 里新增的数据不会自动回灌，需要保留时请先导出。
      </p>
      <CodeBlock label="回退" :code="dbRollbackExample" />

      <h3>4. 注意事项</h3>
      <ul class="wiki-list">
        <li>
          <b>先备份再操作</b>：SQLite 停服后复制文件；PostgreSQL 用 <code>pg_dump</code> 定期备份，
          并在迁移前额外打一份快照。
        </li>
        <li>
          <b>停服迁移</b>：迁移期间停止 Orbit，避免切换过程中新写入只落在 SQLite 而丢失；
          迁移完成、验证行数后再用 PostgreSQL 启动。
        </li>
        <li>
          <b>连接池</b>：PostgreSQL 建议开启 <code>pool_pre_ping</code>，数据库重启或空闲连接被回收后自动重连；
          <code>pool_size</code> / <code>max_overflow</code> / <code>pool_recycle</code> 按并发与数据库连接上限调整。
        </li>
        <li>
          <b>长事务与锁</b>：<code>--truncate</code> 会对目标表加锁，迁移期间不要有其他写入；应用侧避免长事务，
          必要时设置 <code>statement_timeout</code> 与 <code>idle_in_transaction_session_timeout</code>。
        </li>
        <li>
          <b>备份策略</b>：至少每日一次全量备份并保留多份，定期做恢复演练；备份文件与数据库不要放在同一块磁盘。
        </li>
      </ul>
      <CodeBlock label="备份与恢复" :code="dbBackupExample" />

      <p class="muted">
        当前数据库信息由需登录的 <code>GET /system/database</code> 提供，返回
        <code>{ dialect, driver, version, database }</code>；<code>version</code> 获取失败时为
        <code>null</code>，页面显示「未知」。
      </p>
    </section>

    <section id="upgrade" class="panel" data-testid="wiki-upgrade">
      <h2>环境升级指南</h2>
      <p class="muted">
        适用于已在本机或服务器跑起来的 Orbit：把代码与依赖升级到当前 <code>main</code>，再按需决定继续使用 SQLite
        还是切换到 PostgreSQL。全程不需要重新构建前端——<code>frontend/dist</code> 是随仓库提交的产物，拉取代码后即更新。
      </p>

      <h3>升级前</h3>
      <ul class="wiki-list">
        <li>
          <b>备份数据库</b>：停止 Orbit 后备份 <code>backend/orbit.db</code>，连同同目录的
          <code>orbit.db-wal</code> / <code>orbit.db-shm</code> 一起复制；确认备份可读再继续。
        </li>
        <li>
          <b>记录当前版本</b>：在仓库根目录执行 <code>git rev-parse --short HEAD</code>，出问题时便于对照与回退。
        </li>
        <li>
          <b>确认没有正在运行的关键实验</b>：升级需要重启服务，运行中的实验会中断；等实验结束或先暂停调度。
        </li>
      </ul>
      <CodeBlock label="升级前备份" :code="upgradeBackupExample" />

      <h3>第 1 步：拉取代码</h3>
      <p>
        在仓库根目录执行 <code>git pull --ff-only origin main</code>。若提示本地有未提交改动，先提交、
        暂存或还原后再拉取，不要强行覆盖。拉取完成后 <code>frontend/dist</code> 已随代码更新，
        <b>无需执行 <code>npm run build</code></b>。
      </p>
      <CodeBlock label="拉取代码" :code="upgradePullExample" />

      <h3>第 2 步：更新后端依赖</h3>
      <p>
        本次新增了 PostgreSQL 驱动 <code>psycopg[binary]&gt;=3.2</code>（声明在
        <code>backend/pyproject.toml</code>）。在仓库根目录用后端虚拟环境的 Python 安装一次即可，
        之后升级不必重复。
      </p>
      <CodeBlock label="更新依赖" :code="upgradeDepsExample" />

      <h3>第 3 步 A：继续用 SQLite（最小升级）</h3>
      <p>
        不做任何数据库配置时，Orbit 仍使用 <code>sqlite:///./orbit.db</code>（位于 <code>backend</code> 目录），
        数据与升级前完全一致。直接用原来的方式重启服务，然后确认 <code>/healthz</code> 与页面正常即可。
      </p>
      <CodeBlock label="最小升级" :code="upgradeSqliteExample" />

      <h3>第 3 步 B：切换到 PostgreSQL</h3>
      <p>
        需要多实例并发、更大数据量或集中备份时再切换。切换只影响服务端存储，页面与接口保持不变；
        确认迁移成功前不要删除 SQLite 文件。
      </p>

      <h4>B-1. 启动 PostgreSQL</h4>
      <p>
        先安装 Docker（如未安装）。仓库根目录提供了 <code>docker-compose.postgres.yml</code>：项目名
        <code>orbit</code>、容器 <code>orbit-postgres</code>、数据卷 <code>orbit_pg_data</code>、
        端口 <code>15433</code>，用户 / 密码 / 库名均为 <code>orbit</code>。
      </p>
      <CodeBlock label="启动 PostgreSQL" :code="upgradePgStartExample" />

      <h4>B-2. 停止 Orbit 服务</h4>
      <p>迁移期间必须停服，避免新写入只落在 SQLite 而在切换后丢失。</p>

      <h4>B-3. 备份并复制 SQLite</h4>
      <p>
        在 <code>backend</code> 目录执行下面的 Python backup 一行命令，生成一份一致的副本供迁移使用
        （Windows / macOS / Linux 通用，无需安装 <code>sqlite3</code> 命令行工具）。
      </p>
      <CodeBlock label="复制 SQLite" :code="upgradePgCopyExample" />

      <h4>B-4. 初始化目标表结构</h4>
      <p>目标表需先建好，迁移脚本只负责写数据。在 <code>backend</code> 目录执行：</p>
      <CodeBlock label="初始化表结构" :code="upgradePgInitExample" />

      <h4>B-5. 迁移数据</h4>
      <p>
        先 <code>--dry-run</code> 演练，确认表清单与行数无误；再执行正式迁移，<code>--truncate</code>
        会先清空目标库同名表，避免主键冲突。脚本逐表输出 <code>source</code> / <code>target</code> 行数，
        完成后按各表最大 <code>id</code> 重置 PostgreSQL 自增序列。
      </p>
      <CodeBlock label="迁移数据" :code="upgradePgMigrateExample" />

      <h4>B-6. 设置环境变量并重启</h4>
      <p>
        把 <code>ORBIT_DATABASE_URL</code> 指向同一个 PostgreSQL，再用原来的方式启动服务。Windows 的计划任务 /
        启动脚本、macOS/Linux 的 systemd 或 shell 都要写到实际启动进程的那一层。
      </p>
      <CodeBlock label="环境变量" :code="upgradePgEnvExample" />

      <h4>B-7. 验证</h4>
      <p>
        登录后请求 <code>GET /api/v1/system/database</code>，返回 <code>dialect</code> 为
        <code>postgresql</code> 即切换成功；也可以直接刷新本页上方「数据库」卡片查看。最后对比迁移输出的
        逐表行数，确认与 SQLite 一致。
      </p>
      <CodeBlock label="迁移后验证" :code="upgradePgVerifyExample" />

      <h3>回退</h3>
      <p>
        回退只需删掉 <code>ORBIT_DATABASE_URL</code>（或改回 <code>sqlite:///./orbit.db</code>）并重启服务，
        SQLite 文件仍保留切换前的数据。注意：<b>切换后写入 PostgreSQL 的新数据不会自动回到 SQLite</b>，
        需要保留时先导出。
      </p>
      <CodeBlock label="回退" :code="upgradeRollbackExample" />

      <h3>升级后检查清单</h3>
      <div class="scroll">
        <table class="wiki-table">
          <thead>
            <tr><th>检查项</th><th>预期</th></tr>
          </thead>
          <tbody>
            <tr>
              <td>版本页与通知铃铛</td>
              <td>能正常打开，版本号与 <code>git rev-parse --short HEAD</code> 一致，未读徽标正常。</td>
            </tr>
            <tr>
              <td>数据库卡片</td>
              <td>本页「数据库」卡片显示 SQLite 或 PostgreSQL，与当前配置一致。</td>
            </tr>
            <tr>
              <td><code>/healthz</code></td>
              <td>返回 200 与健康状态。</td>
            </tr>
            <tr>
              <td>最近实验与对话</td>
              <td>列表、详情与历史消息均可打开，数据没有缺失。</td>
            </tr>
            <tr>
              <td>通知 Webhook</td>
              <td>原已启用的 Webhook 仍为「已启用」，可点「发送测试通知」确认外发链路。</td>
            </tr>
          </tbody>
        </table>
      </div>

      <h3>跨平台注意</h3>
      <ul class="wiki-list">
        <li>
          <b>Windows</b>：环境变量要写在计划任务实际执行的启动脚本里（<code>$env:ORBIT_DATABASE_URL = ...</code>），
          在交互式 PowerShell 里临时设置不会传递到已注册的计划任务。
        </li>
        <li>
          <b>macOS / Linux</b>：systemd 服务用 <code>Environment=ORBIT_DATABASE_URL=...</code>；
          也可以写进项目根目录的 <code>.env</code>，但<b>不要提交</b>（已被 <code>.gitignore</code> 忽略）。
        </li>
        <li>
          <b>Docker 不可用</b>：也可以连接已有的 PostgreSQL，只需把 <code>ORBIT_DATABASE_URL</code>
          指向对应实例，并同样先建表、再迁移。
        </li>
        <li>
          <b>端口冲突</b>：<code>15433</code> 被占用时修改 compose 的端口映射，并同步修改
          <code>ORBIT_DATABASE_URL</code> 中的端口。
        </li>
      </ul>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, getCurrentInstance, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { routeLocationKey, routerKey, useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api, getWikiSections, searchWiki } from '../api/client'
import type {
  NotifyWebhookStatus,
  NotifyWebhookTestResult,
  SystemDatabaseInfo,
  WikiSearchResult,
  WikiSection,
} from '../api/types'
import { errText, fmtDateTime } from '../utils/format'
import CodeBlock from '../components/CodeBlock.vue'

// 页面可能被单独 mount（未装真实 router 插件，或部分单测只 mock 了 useRoute/useRouter 而未 provide），
// 此时直接调用 useRoute/useRouter 会产生 "injection not found" 告警；先检查 provides 再调用，
// 拿不到就降级为无路由模式（不支持 ?q= 直达与地址栏同步，其余功能不受影响）。
const __inst = getCurrentInstance()
const __provides = ((__inst as any)?.provides || {}) as Record<symbol, unknown>
const route: any = __provides[routeLocationKey] ? useRoute() : null
const router: any = __provides[routerKey] ? useRouter() : null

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

const db = ref<SystemDatabaseInfo | null>(null)
const dbLoading = ref(false)
const dbError = ref('')
let dbSeq = 0

/* ---------- Wiki 本地检索状态 ---------- */
const showSearch = ref(true)
const searchPanelVisible = ref(false)
const searchQuery = ref('')
const searchResults = ref<WikiSearchResult[]>([])
const selectedIndex = ref(-1)
const searchLoading = ref(false)
const searchError = ref('')
const searchExecuted = ref(false)
const searchSection = ref('')
const sections = ref<WikiSection[]>([])

const dbDialect = computed(() => String(db.value?.dialect || '').toLowerCase())

const dbDialectLabel = computed(() => {
  if (dbDialect.value === 'postgresql' || dbDialect.value === 'postgres') return 'PostgreSQL'
  if (dbDialect.value === 'sqlite') return 'SQLite'
  return db.value?.dialect ? String(db.value.dialect) : '未知'
})

function normalizeDatabase(raw: any): SystemDatabaseInfo {
  return {
    dialect: String(raw?.dialect || ''),
    driver: String(raw?.driver || ''),
    version: raw?.version ? String(raw.version) : null,
    database: String(raw?.database || ''),
  }
}

async function loadDatabase() {
  const seq = ++dbSeq
  dbLoading.value = true
  dbError.value = ''
  try {
    const raw = await api.get<SystemDatabaseInfo>('/system/database')
    if (seq !== dbSeq) return
    db.value = normalizeDatabase(raw)
  } catch (e: any) {
    if (seq !== dbSeq) return
    dbError.value = errText(e) || '读取数据库信息失败'
  } finally {
    if (seq === dbSeq) dbLoading.value = false
  }
}

onMounted(() => {
  loadStatus()
  loadDatabase()
  void loadSections()
  // 支持 /wiki?q=xxx（可选 &section=yyy）直达：进入页面后自动执行一次搜索
  const q = routeQueryQ()
  if (q) {
    searchQuery.value = q
    const section = routeQueryParam('section')
    if (section) searchSection.value = section
    void runSearch()
  }
  // 支持 /wiki#evolution 等锚点直达：等页面渲染完再滚动；route 可能为 null（无路由模式）
  const hash = String(route?.hash || '').replace(/^#/, '')
  if (hash) {
    void nextTick(() => {
      const target = document.getElementById(hash)
      if (target && typeof target.scrollIntoView === 'function') {
        target.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }
    })
  }
})

// 同一页面内通过链接 / 前进后退切换 ?q= 时同步搜索
watch(routeQueryQ, (q) => {
  if (!q || q === searchQuery.value.trim()) return
  cancelSearchDebounce()
  searchQuery.value = q
  void runSearch()
})

onBeforeUnmount(() => {
  cancelSearchDebounce()
  clearHitTimer()
})

/* ---------- Wiki 本地检索 ---------- */

let searchDebounceTimer: number | null = null
let searchSeq = 0
let hitTimer: number | null = null

function cancelSearchDebounce(): void {
  if (searchDebounceTimer !== null) {
    window.clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
}

function clearHitTimer(): void {
  if (hitTimer !== null) {
    window.clearTimeout(hitTimer)
    hitTimer = null
  }
}

function onSearchInput(e: Event): void {
  const target = e.target as HTMLInputElement
  searchQuery.value = target.value
  cancelSearchDebounce()
  if (!searchQuery.value.trim()) {
    clearSearchPanel()
    return
  }
  searchDebounceTimer = window.setTimeout(() => {
    searchDebounceTimer = null
    void runSearch()
  }, 250)
}

function onSearchKeydown(e: KeyboardEvent): void {
  if (e.key === 'Enter') {
    e.preventDefault()
    cancelSearchDebounce()
    if (selectedIndex.value >= 0 && searchResults.value[selectedIndex.value]) {
      void gotoResult(searchResults.value[selectedIndex.value])
    } else {
      void runSearch()
    }
  } else if (e.key === 'Escape') {
    handleClear()
  } else if (e.key === 'ArrowDown') {
    e.preventDefault()
    if (searchResults.value.length > 0) {
      selectedIndex.value = Math.min(selectedIndex.value + 1, searchResults.value.length - 1)
    }
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    if (searchResults.value.length > 0) {
      selectedIndex.value = Math.max(selectedIndex.value - 1, 0)
    }
  }
}

function clearSearchPanel(): void {
  cancelSearchDebounce()
  // 使进行中的请求结果作废
  searchSeq += 1
  searchQuery.value = ''
  searchResults.value = []
  searchLoading.value = false
  searchError.value = ''
  searchExecuted.value = false
  searchPanelVisible.value = false
  selectedIndex.value = -1
  replaceQuery({})
}

function handleClear(): void {
  clearSearchPanel()
  const input = document.querySelector<HTMLInputElement>('[data-testid="wiki-search-input"]')
  if (input) input.focus()
}

async function loadSections(): Promise<void> {
  try {
    const res = await getWikiSections()
    sections.value = Array.isArray(res?.sections) ? res.sections : []
    showSearch.value = true
  } catch (e: any) {
    // 旧后端无接口（404/405）时保留页面正文，但隐藏检索条，不向用户报错
    if (e?.status === 404 || e?.status === 405) showSearch.value = false
  }
}

async function runSearch(): Promise<void> {
  const q = searchQuery.value.trim()
  if (!q) return
  const seq = ++searchSeq
  searchPanelVisible.value = true
  searchLoading.value = true
  searchError.value = ''
  searchExecuted.value = true
  searchResults.value = []
  selectedIndex.value = -1
  try {
    const res = await searchWiki(q, {
      limit: 10,
      section: searchSection.value || undefined,
    })
    if (seq !== searchSeq) return
    searchResults.value = Array.isArray(res?.results) ? res.results : []
    searchLoading.value = false
    replaceQuery({ q, ...(searchSection.value ? { section: searchSection.value } : {}) })
  } catch (e: any) {
    if (seq !== searchSeq) return
    searchLoading.value = false
    const status = e?.status
    if (status === 404 || status === 405) {
      // 旧后端不支持 Wiki 检索接口：隐藏搜索条与面板，页面其余内容不受影响
      showSearch.value = false
      searchPanelVisible.value = false
      searchExecuted.value = false
      searchError.value = ''
      return
    }
    searchError.value = errText(e) || '搜索失败'
  }
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * 片段高亮：先把纯文本整体转义，再在转义后的文本上按关键词插入 <mark>。
 * 关键词同样先转义（例如 `&` 在转义文本里是 `&amp;`），避免误匹配实体内部。
 */
function renderSnippet(snippet: string): string {
  const escaped = escapeHtml(snippet || '')
  const q = searchQuery.value.trim()
  if (!q) return escaped
  const words = Array.from(new Set(q.split(/\s+/).filter(Boolean)))
    .map((w) => escapeHtml(w))
    .filter(Boolean)
    .sort((a, b) => b.length - a.length)
  let out = escaped
  for (const word of words) {
    const re = new RegExp(`(${escapeRegExp(word)})`, 'gi')
    out = out.replace(re, '<mark>$1</mark>')
  }
  return out
}

function sectionTitle(sectionId: string): string {
  const sec = sections.value.find((s) => s.id === sectionId)
  return sec ? sec.title : sectionId
}

function onSectionChange(e?: Event): void {
  // 原生 select 上 v-model 的 change 监听晚于 @change 触发，这里直接从事件目标读取新值
  const el = (e?.target as HTMLSelectElement | null) || null
  if (el && typeof el.value === 'string') searchSection.value = el.value
  if (searchQuery.value.trim()) {
    cancelSearchDebounce()
    void runSearch()
  }
}

/** 读取路由 query 里的 q（字符串或字符串数组；其它情况视为空） */
function routeQueryParam(key: 'q' | 'section'): string {
  const raw = route?.query?.[key]
  const value = Array.isArray(raw) ? raw[0] : raw
  return typeof value === 'string' ? value.trim() : ''
}

function routeQueryQ(): string {
  return routeQueryParam('q')
}

/** 写回 URL 的 ?q=（只更新地址栏 query，不触发路由跳转/重复搜索） */
function replaceQuery(query: Record<string, string>): void {
  const r = router
  if (typeof r?.replace !== 'function') return
  // 已一致时跳过，避免无意义的导航（以及重复触发路由 watch）
  const current = r.currentRoute?.value?.query
  if (current && typeof current === 'object') {
    const same =
      Object.keys(query).length === Object.keys(current).length &&
      Object.entries(query).every(([k, v]) => String(current[k] ?? '') === v)
    if (same) return
  }
  try {
    const ret = r.replace({ path: '/wiki', query })
    if (ret && typeof ret.catch === 'function') ret.catch(() => {})
  } catch {
    /* 路由不可用时忽略：仅影响地址栏同步 */
  }
}

/**
 * 跳转到结果对应的页面位置：
 * - 先按 anchor 定位（后端约定 anchor 不带 `#` 前缀；若带了前导 `#` 会被剥离后再定位）；
 * - 找不到 anchor 时退化到章节 section，并提示用户位置已变化；
 * - 两者都不存在时不滚动，同样提示用户未能定位。
 * 目标元素短暂加上 `wiki-search-hit` 高亮（2 秒后移除）。
 */
async function gotoResult(result: WikiSearchResult): Promise<void> {
  await nextTick()
  const rawAnchor = String(result.anchor || '').replace(/^#/, '')
  const anchorEl = rawAnchor ? document.getElementById(rawAnchor) : null
  const sectionEl = result.section ? document.getElementById(result.section) : null
  const target = anchorEl || sectionEl
  if (target) {
    target.scrollIntoView({ behavior: 'smooth', block: 'start' })
    clearHitTimer()
    target.classList.add('wiki-search-hit')
    hitTimer = window.setTimeout(() => {
      hitTimer = null
      target.classList.remove('wiki-search-hit')
    }, 2000)
  }
  if (!anchorEl) {
    ElMessage.info(
      sectionEl
        ? '该章节位置已变化，已定位到章节顶部'
        : '该章节位置已变化，未能在当前页面找到对应位置',
    )
  }
  // 跳转后收起结果面板
  cancelSearchDebounce()
  searchSeq += 1
  searchQuery.value = ''
  searchPanelVisible.value = false
  searchLoading.value = false
  searchError.value = ''
  searchResults.value = []
  searchExecuted.value = false
  selectedIndex.value = -1
  if (routeQueryQ()) replaceQuery({})
}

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

const dbEnvExample = `# 切换到 PostgreSQL（示例：本机 docker compose，端口 15433）
export ORBIT_DATABASE_URL="postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit"

# 修改环境变量后重启 Orbit 服务
# 回退时改回默认 SQLite：
# export ORBIT_DATABASE_URL="sqlite:///./orbit.db"`

const dbComposeExample = `# 在仓库根目录启动 PostgreSQL（端口 15433）
docker compose -f docker-compose.postgres.yml up -d

# 查看服务与健康状态（数据库显示 healthy 后再启动 Orbit）
docker compose -f docker-compose.postgres.yml ps

# 容器内探测数据库是否可连接（<service> 为 compose 中的服务名）
docker compose -f docker-compose.postgres.yml exec <service> pg_isready -U orbit -d orbit

# 查看日志；stop 不会删除数据卷
docker compose -f docker-compose.postgres.yml logs -f
docker compose -f docker-compose.postgres.yml stop`

const dbMigrateExample = `# 1) 演练：只读 SQLite，逐表打印行数，不写 PostgreSQL
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --dry-run

# 2) 正式迁移：--truncate 先清空目标表，适合首次切换或重复演练
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --truncate

# 3) 迁移完成后重启 Orbit，环境变量指向同一个 PostgreSQL`

const dbVerifyExample = `# 表清单：SQLite 与 PostgreSQL 应一致
sqlite3 ./orbit.db "select name from sqlite_master where type='table' order by name;"
psql "postgresql://orbit:orbit@127.0.0.1:15433/orbit" -c "\\dt"

# 逐表对比行数（<表名> 换成实际表名）
sqlite3 ./orbit.db "select count(*) from <表名>;"
psql "postgresql://orbit:orbit@127.0.0.1:15433/orbit" -c "select count(*) from <表名>;"

# 抽查自增序列是否已按最大 id 重置
psql "postgresql://orbit:orbit@127.0.0.1:15433/orbit" \\
  -c "select sequencename, last_value from pg_sequences order by sequencename;"`

const dbRollbackExample = `# 回退：改回默认 SQLite 并重启 Orbit
export ORBIT_DATABASE_URL="sqlite:///./orbit.db"

# 或者直接移除该变量（默认值就是 sqlite:///./orbit.db）
unset ORBIT_DATABASE_URL

# SQLite 文件仍保留切换前的数据；需要 PostgreSQL 中的新数据时先导出再回退`

const dbBackupExample = `# 停服后备份 SQLite（含 WAL / SHM）
cp -a orbit.db "orbit.db.bak-$(date +%Y%m%d%H%M%S)"

# PostgreSQL 全量备份（custom 格式，便于 pg_restore）
pg_dump -h 127.0.0.1 -p 15433 -U orbit -d orbit \\
  -Fc -f "orbit-$(date +%Y%m%d).dump"

# 恢复示例
pg_restore -h 127.0.0.1 -p 15433 -U orbit -d orbit \\
  --clean --if-exists "orbit-20261225.dump"`

const upgradeBackupExample = `# backend 目录、停止服务后执行：用 sqlite3 backup API 生成一致备份（含 WAL 中已提交的数据）
python -c "import sqlite3, datetime; s = sqlite3.connect('orbit.db'); d = sqlite3.connect('orbit.db.bak-' + datetime.datetime.now().strftime('%Y%m%d%H%M%S')); s.backup(d); d.close(); s.close()"

# 记录当前提交，便于对照与回退
git rev-parse --short HEAD`

const upgradePullExample = `# 仓库根目录：先确认本地没有未提交改动
git status --short

# 快进拉取 main；若因本地改动失败，先提交、暂存或还原
git pull --ff-only origin main

# 确认前端构建产物与提交一致（dist 随仓库提交，无输出即正常）
git status --short frontend/dist`

const upgradeDepsExample = `# 仓库根目录，Windows：
backend\\.venv\\Scripts\\python.exe -m pip install -e backend

# 仓库根目录，macOS / Linux：
backend/.venv/bin/python -m pip install -e backend

# 也可以只补装本次新增的 PostgreSQL 驱动（在 backend 目录执行）
python -m pip install "psycopg[binary]>=3.2"`

const upgradeSqliteExample = `# 继续使用默认 SQLite：不要设置 ORBIT_DATABASE_URL，按原来的方式重启服务
# 数据库仍是 backend/orbit.db，升级不会改动其中数据

# 重启后确认健康检查（端口按实际部署调整）
curl -s http://127.0.0.1:8000/healthz`

const upgradePgStartExample = `# 仓库根目录：后台启动 PostgreSQL
docker compose -f docker-compose.postgres.yml up -d

# 确认容器就绪，STATUS 应显示 orbit-postgres ... (healthy)
docker ps --filter name=orbit-postgres

# 首次启动初始化数据目录可能需要几十秒；异常时查看日志
docker compose -f docker-compose.postgres.yml logs -f`

const upgradePgCopyExample = `# backend 目录：生成一份一致的 SQLite 副本供迁移使用（Windows / macOS / Linux 通用）
python -c "import sqlite3; s = sqlite3.connect('orbit.db'); d = sqlite3.connect('orbit.db.pgcopy'); s.backup(d); d.close(); s.close()"`

const upgradePgInitExample = `# backend 目录：先按模型建好目标表（可重复执行）
python -c "from app.db.session import make_engine, init_schema; init_schema(make_engine('postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit'))"`

const upgradePgMigrateExample = `# backend 目录：先演练，只读 SQLite 并逐表打印行数
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db.pgcopy \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --dry-run

# 再正式迁移：--truncate 先清空目标同名表，适合首次切换或重复演练
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db.pgcopy \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --truncate

# 直接迁移 ./orbit.db 也可以；使用副本可避免迁移期间的文件锁冲突`

const upgradePgEnvExample = `# Windows：写进计划任务实际执行的启动脚本
$env:ORBIT_DATABASE_URL = 'postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit'

# macOS / Linux：systemd 用 Environment=，或在启动前 export
export ORBIT_DATABASE_URL="postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit"`

const upgradePgVerifyExample = `# 登录后查询当前数据库（<token> 换成自己的 Bearer Token）
curl -s -H "Authorization: Bearer <token>" \\
  http://127.0.0.1:8000/api/v1/system/database

# 期望 dialect 为 postgresql，例如：
# {"dialect":"postgresql","driver":"psycopg","version":"PostgreSQL 18.x","database":"orbit"}

# 再对照迁移输出的逐表 source / target 行数，确认一致`

const upgradeRollbackExample = `# Windows：删除环境变量后重启服务
Remove-Item Env:ORBIT_DATABASE_URL

# macOS / Linux：unset，或从 systemd 配置里删掉 Environment=
unset ORBIT_DATABASE_URL

# 回退前如需保留 PostgreSQL 中的新数据，先导出
pg_dump -h 127.0.0.1 -p 15433 -U orbit -d orbit \\
  -Fc -f "orbit-before-rollback.dump"`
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
.wiki-search-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 10px 12px;
  border: 1px dashed #d8e2f0;
  border-radius: 12px;
  background: #fbfdff;
}
.wiki-search-input {
  flex: 1;
  min-width: 180px;
  height: 34px;
  padding: 0 10px;
  border: 1px solid #ced9e8;
  border-radius: 8px;
  color: #22344e;
  background: #fff;
}
.wiki-search-input:focus {
  outline: 2px solid rgba(64, 129, 221, .2);
  border-color: #70a2e5;
}
.wiki-search-section {
  height: 34px;
  min-width: 130px;
  padding: 0 8px;
  border: 1px solid #ced9e8;
  border-radius: 8px;
  color: #22344e;
  background: #fff;
}
.wiki-search-panel {
  margin: 0 0 14px;
  padding: 12px 14px;
  border: 1px dashed #d8e2f0;
  background: #fbfdff;
}
.wiki-search-list {
  display: grid;
  gap: 8px;
}
.wiki-search-result-item {
  padding: 10px 12px;
  border: 1px solid #e1e9f4;
  border-radius: 9px;
  background: #fff;
  cursor: pointer;
}
.wiki-search-result-item:hover,
.wiki-search-result-item.wiki-search-active {
  border-color: #8bb4e8;
  background: #f4f8ff;
}
.wiki-search-result-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.wiki-search-badge {
  flex: 0 0 auto;
  margin-left: 0;
}
.wiki-search-title {
  font-weight: 600;
  overflow-wrap: anywhere;
}
.wiki-search-snippet {
  margin-top: 5px;
  color: #52657d;
  font-size: 12.5px;
  line-height: 1.65;
}
.wiki-search-snippet mark {
  padding: 0 2px;
  border-radius: 3px;
  background: #fff0a8;
  color: inherit;
}
.wiki-search-loading,
.wiki-search-empty,
.wiki-search-error {
  padding: 8px 0;
  font-size: 12.5px;
}
.wiki-search-error {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #b0322c;
}
.wiki-search-hit {
  animation: wiki-search-hit-flash 2s ease;
}
@keyframes wiki-search-hit-flash {
  0%, 100% { box-shadow: none; }
  15%, 55% { box-shadow: 0 0 0 4px rgba(255, 218, 92, .5); background-color: #fffdf0; }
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
.wiki-db-card {
  margin: 8px 0 4px;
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
@media (max-width: 767px) {
  .wiki-search-toolbar {
    flex-wrap: wrap;
  }
  .wiki-search-input {
    flex-basis: 100%;
  }
  .wiki-search-section {
    flex: 1;
  }
  .wiki-search-panel {
    width: 100%;
  }
}
</style>
