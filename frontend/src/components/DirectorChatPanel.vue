<template>
  <div class="director-chat" data-testid="director-chat" :data-project-id="projectId">
    <div class="director-head">
      <b data-testid="director-chat-title">◈ 与模型训练专家对话</b>
      <small class="muted">项目级战略对话 · 可讨论研究方向、假设、停滞与下一步思路</small>
    </div>

    <div v-if="tools.length || systemPrompt.trim()" class="chat-info director-info">
      <details v-if="tools.length" data-testid="director-chat-tools">
        <summary>可用工具（{{ tools.length }}） · 工具清单</summary>
        <ul>
          <li v-for="tool in tools" :key="tool.name">
            <code>{{ tool.name }}</code> {{ tool.description }}
          </li>
        </ul>
      </details>
      <details v-if="systemPrompt.trim()" data-testid="director-chat-system-prompt">
        <summary>系统提示词</summary>
        <pre>{{ systemPrompt }}</pre>
      </details>
    </div>

    <div v-if="agentReady === false" class="agent-missing director-agent-missing" data-testid="director-chat-agent-missing">
      <span>当前账号未配置 Agent 模型，模型训练专家暂无法回复。请前往 Agent 设置配置模型。</span>
      <button class="small" type="button" data-testid="director-chat-open-settings" @click="openAgentSettings">去 Agent 设置</button>
    </div>

    <div ref="threadRef" class="thread director-thread" data-testid="director-chat-thread" @scroll="trackScroll">
      <div v-if="loading && !messages.length && !streaming" class="empty" data-testid="director-chat-loading">正在加载对话…</div>
      <div v-else-if="!messages.length && !streaming" class="empty" data-testid="director-chat-empty">
        还没有对话。可以问：这个项目为什么连续多次没有提升？下一步研究策略应该怎么调整？
      </div>

      <template v-for="(msg, i) in messages" :key="'msg-' + (msg.id ?? 'local-' + i)">
        <div class="msg" :class="{ me: msg.role === 'user' }" data-testid="director-chat-msg">
          <div class="who">
            {{ msg.role === 'user' ? '我' : '◈ 模型训练专家' }}
            <span v-if="msg.queued" class="queued-chip" data-testid="director-chat-queued">排队中</span>
            <span v-else-if="msg.pending" class="pending-chip" data-testid="director-chat-pending">保存中…</span>
            <time v-if="msg.created_at" :datetime="msg.created_at">{{ fmtDateTime(msg.created_at) }}</time>
          </div>
          <div v-for="(t, ti) in msg.tools || []" :key="ti" class="tool-row">
            <div class="tool-card" :class="{ warn: t.ok === false }" data-testid="director-chat-tool">
              <span class="tool-ico">⚙</span>
              <b>{{ toolName(t.name) }}</b>
              <span v-if="t.purpose" class="tool-purpose" data-testid="director-chat-tool-purpose">{{ t.purpose }}</span>
              <span class="tool-summary">{{ t.summary }}</span>
              <details v-if="toolArgsJson(t) || t.output" class="tool-details" data-testid="director-chat-tool-details">
                <summary>参数与输出</summary>
                <div v-if="toolArgsJson(t)" class="tool-detail-block">
                  <small>参数</small>
                  <pre>{{ toolArgsJson(t) }}</pre>
                </div>
                <div v-if="t.output" class="tool-detail-block">
                  <small>输出</small>
                  <pre>{{ t.output }}</pre>
                </div>
              </details>
            </div>
          </div>
          <div v-if="msg.content" class="bubble" data-testid="director-chat-bubble" v-html="renderMd(msg.content)" />
        </div>
      </template>

      <div v-if="streaming" class="turn-stream" data-testid="director-chat-streaming">
        <div class="who">◈ 模型训练专家 · {{ streamMode === 'reconnect' ? '重连中' : '实时生成中' }}…</div>
        <div v-for="t in streamTools" :key="t.id" class="tool-row">
          <div class="tool-card" :class="{ warn: t.status === 'warn' }" data-testid="director-chat-stream-tool">
            <span class="tool-ico">⚙</span>
            <b>{{ toolName(t.name) }}</b>
            <span v-if="t.purpose" class="tool-purpose" data-testid="director-chat-stream-tool-purpose">{{ t.purpose }}</span>
            <span class="tool-summary">{{ t.summary || t.argsText || '调用中…' }}</span>
            <details v-if="toolArgsJson(t) || t.output" class="tool-details" data-testid="director-chat-stream-tool-details">
              <summary>参数与输出</summary>
              <div v-if="toolArgsJson(t)" class="tool-detail-block">
                <small>参数</small>
                <pre>{{ toolArgsJson(t) }}</pre>
              </div>
              <div v-if="t.output" class="tool-detail-block">
                <small>输出</small>
                <pre>{{ t.output }}</pre>
              </div>
            </details>
          </div>
        </div>
        <div v-if="streamText" class="bubble streaming" data-testid="director-chat-stream-text" v-html="renderMd(streamText)" />
        <div v-else-if="!streamTools.length" class="bubble streaming thinking"><span class="dot-pulse" />正在思考…</div>
      </div>
    </div>

    <div v-if="context || compression" class="director-metrics" data-testid="director-metrics">
      <ContextMeter v-if="context" :usage="context" :show-compact="false" />
      <div v-if="compression" class="director-compression" data-testid="director-compression">
        <div class="director-compression-head">
          <b>压缩情况</b>
          <span
            class="director-compression-status"
            :class="{ compacted: compression.compacted }"
            data-testid="director-compression-status"
          >{{ compressionStatusText }}</span>
        </div>
        <details
          v-if="compression.compacted || compressionSummary"
          class="director-compression-details"
          data-testid="director-compression-summary"
        >
          <summary>查看压缩摘要</summary>
          <pre v-if="compressionSummary" data-testid="director-compression-summary-text">{{ compressionSummary }}</pre>
          <small v-else class="muted" data-testid="director-compression-summary-empty">暂无压缩摘要正文</small>
        </details>
      </div>
    </div>

    <div v-if="error" class="failure-box" role="alert" data-testid="director-chat-error">{{ error }}</div>

    <div class="composer director-composer">
      <small v-if="streaming" class="queue-hint" data-testid="director-chat-queue-hint">生成中可继续发送，消息会在下一次模型请求前带上</small>
      <small>Markdown · Enter 发送 / Shift+Enter 换行</small>
      <textarea
        v-model="input"
        data-testid="director-chat-input"
        rows="2"
        :disabled="!canSend"
        placeholder="向模型训练专家提问，例如：这个项目为什么连续多次没有提升？下一步研究策略应该怎么调整？"
        style="margin-top: 6px"
        @keydown="onKeydown"
      />
      <div class="between" style="margin-top: 6px">
        <small class="muted">每个项目共享一份总监对话记录；总监会读取项目战略、目标摘要与方向台账。</small>
        <button
          class="small"
          data-testid="director-chat-send"
          :disabled="!canSend || !input.trim() || queueBusy"
          @click="send"
        >
          {{ streaming ? '排队发送 →' : '发送 →' }}
        </button>
      </div>
    </div>
    <p v-if="!canSend" class="muted director-readonly" data-testid="director-chat-readonly">
      仅项目创建者可以与模型训练专家对话，当前为只读共享视图。
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import { api, streamGet, streamRequest } from '../api/client'
import type { ContextUsage } from '../api/types'
import ContextMeter from './ContextMeter.vue'
import { useUiStore } from '../stores/ui'
import { errText, fmtDateTime } from '../utils/format'

interface DirectorTool {
  name: string
  ok?: boolean
  summary?: string
  purpose?: string
  args?: any
  output?: string
}

interface DirectorMessage {
  id: number | null
  role: string
  content: string
  tools?: DirectorTool[]
  created_at?: string | null
  pending?: boolean
  queued?: boolean
  optimistic?: boolean
}

interface DirectorCompression {
  compacted: boolean
  dropped_messages: number
  kept_messages: number
  summary_tokens: number
  total_messages: number
  summary?: string | null
}

interface DirectorHistory {
  messages?: DirectorMessage[] | null
  generating?: boolean
  system_prompt?: string | null
  available_tools?: { name: string; description?: string | null }[] | null
  agent_ready?: boolean
  can_send?: boolean
  context?: ContextUsage | null
  compression?: DirectorCompression | null
}

interface StreamTool {
  id: string
  name: string
  argsText: string
  status: 'running' | 'ok' | 'warn'
  summary: string
  purpose?: string
  args?: any
  output?: string
}

const props = defineProps<{
  projectId: number
  goalId?: number
}>()

const md = MarkdownIt({ html: false, breaks: true })

const messages = ref<DirectorMessage[]>([])
const tools = ref<{ name: string; description?: string | null }[]>([])
const systemPrompt = ref('')
const context = ref<ContextUsage | null>(null)
const compression = ref<DirectorCompression | null>(null)
const agentReady = ref<boolean | null>(null)
const canSend = ref(false)
const generating = ref(false)
const loading = ref(false)
const streaming = ref(false)
const streamMode = ref<'post' | 'reconnect' | ''>('')
const streamText = ref('')
const streamTools = ref<StreamTool[]>([])
const input = ref('')
const error = ref('')
const queueBusy = ref(false)
const threadRef = ref<HTMLElement | null>(null)
const follow = ref(true)

const compressionSummary = computed(() => String(compression.value?.summary || '').trim())
const compressionStatusText = computed(() => {
  const c = compression.value
  if (!c) return ''
  const kept = Number(c.kept_messages || 0)
  const total = Number(c.total_messages || 0)
  if (c.compacted) {
    const dropped = Number(c.dropped_messages || 0)
    const summaryTokens = Number(c.summary_tokens || 0)
    return `已压缩：精简 ${dropped} 条，保留 ${kept} 条，摘要 ${summaryTokens} tokens（共 ${total} 条）`
  }
  return `未压缩：保留全部 ${kept} 条消息（共 ${total} 条）`
})
let loadSeq = 0
let runSeq = 0
let activeRun = 0
let postAbort: AbortController | null = null
let reconnectAbort: AbortController | null = null
let pendingQueued = ''

function renderMd(text: string) {
  return md.render(text || '')
}

function toolArgsJson(t: { args?: any; argsText?: string }): string {
  if (t.args && typeof t.args === 'object' && Object.keys(t.args).length) {
    try {
      return JSON.stringify(t.args, null, 2).slice(0, 4000)
    } catch {
      return ''
    }
  }
  return String(t.argsText || '').slice(0, 4000)
}

function toolName(name: string) {
  if (name === 'read_strategy') return '读取研究战略'
  if (name === 'read_plan') return '读取本目标计划'
  if (name === 'write_plan') return '更新研究计划'
  if (name === 'get_experiments') return '查询实验'
  if (name === 'list_files') return '列出文件'
  if (name === 'read_file') return '读取文件'
  if (name === 'search_files') return '搜索文件'
  if (name === 'run_bash') return '执行命令'
  if (name === 'get_agent_messages') return '查看 Agent 消息'
  if (name === 'write_guidance') return '更新方向指导'
  if (name === 'write_strategy') return '写入研究战略'
  if (name === 'list_goals') return '列出研究目标'
  if (name === 'get_goal_experiments') return '查询目标实验'
  return name
}

function describeToolArgs(ev: any): string {
  const args = ev?.arguments || {}
  if (ev?.name === 'list_files') return args.path || '.'
  if (ev?.name === 'read_file') return args.path || ''
  if (ev?.name === 'search_files') return `「${args.query || ''}」${args.path ? ' · ' + args.path : ''}`
  if (ev?.name === 'run_bash') {
    const cmd = String(args.command || '')
    return cmd.length > 120 ? cmd.slice(0, 120) + '…' : cmd
  }
  if (args && typeof args === 'object') {
    const keys = Object.keys(args)
    if (keys.length) {
      try {
        const s = JSON.stringify(args)
        return s.length > 160 ? s.slice(0, 160) + '…' : s
      } catch {
        return ''
      }
    }
  }
  return ''
}

function localTime() {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
}

function trackScroll() {
  const el = threadRef.value
  if (el) follow.value = el.scrollHeight - el.scrollTop - el.clientHeight < 40
}

function scrollToBottom() {
  if (!follow.value) return
  nextTick(() => {
    if (threadRef.value) threadRef.value.scrollTop = threadRef.value.scrollHeight
  })
}

function openAgentSettings() {
  // 延迟读取 store：组件在未安装 Pinia 的环境（如部分视图单测）中也能安全挂载
  try {
    useUiStore().openSettings('config')
  } catch {
    /* 忽略无 Pinia 的场景 */
  }
}

function clearQueuedFlags() {
  messages.value = messages.value.map((m) => (m.queued || m.pending ? { ...m, pending: false, queued: false } : m))
}

function markUserDelivered(content: string, createdAt?: string) {
  const idx = messages.value.findIndex(
    (m) => m.role === 'user' && m.content === content && (m.queued || m.optimistic),
  )
  if (idx >= 0) {
    const item = messages.value[idx]
    messages.value.splice(idx, 1, {
      ...item,
      pending: false,
      queued: false,
      optimistic: false,
      created_at: createdAt || item.created_at,
    })
    return
  }
  if (content) {
    messages.value = [...messages.value, { id: null, created_at: createdAt || localTime(), role: 'user', content, tools: [], pending: false }]
  }
}

function handleStreamEvent(ev: any, pid: number, skipDoneUser = false): { done?: boolean; doneMsg?: any; doneContext?: any; doneCompression?: any; error?: string; idle?: boolean } {
  if (props.projectId !== pid || !ev || typeof ev !== 'object') return {}
  if (ev.type === 'text') {
    streamText.value += String(ev.text || '')
    scrollToBottom()
  } else if (ev.type === 'tool_call') {
    const id = String(ev.id ?? `tool-${streamTools.value.length}`)
    streamTools.value.push({
      id,
      name: String(ev.name || 'tool'),
      argsText: describeToolArgs(ev),
      status: 'running',
      summary: '',
      purpose: String(ev.purpose || ev.arguments?.purpose || '').trim(),
      args: ev.arguments && typeof ev.arguments === 'object' ? ev.arguments : undefined,
    })
    scrollToBottom()
  } else if (ev.type === 'tool_result') {
    const id = String(ev.id ?? '')
    let t = streamTools.value.find((x) => x.id === id)
    if (!t) {
      t = {
        id: id || `tool-${streamTools.value.length}`,
        name: String(ev.name || 'tool'),
        argsText: '',
        status: 'running',
        summary: '',
        args: ev.args && typeof ev.args === 'object' ? ev.args : undefined,
      }
      streamTools.value.push(t)
    }
    t.status = ev.ok === false ? 'warn' : 'ok'
    t.summary = String(ev.summary || '')
    if (ev.name) t.name = String(ev.name)
    if (ev.args && typeof ev.args === 'object') {
      t.args = ev.args
      if (!t.argsText) t.argsText = describeToolArgs({ name: t.name, arguments: ev.args })
    }
    if (typeof ev.output === 'string') t.output = ev.output
    if (!t.purpose) t.purpose = String(ev.purpose || '').trim()
    scrollToBottom()
  } else if (ev.type === 'user_message') {
    markUserDelivered(String(ev.content || ''), typeof ev.created_at === 'string' ? ev.created_at : undefined)
    scrollToBottom()
  } else if (ev.type === 'done') {
    if (ev.user_message && !skipDoneUser) {
      markUserDelivered(String(ev.user_message.content || ''), typeof ev.user_message.created_at === 'string' ? ev.user_message.created_at : undefined)
    }
    const doneContext = ev.context && typeof ev.context === 'object' ? ev.context : null
    const doneCompression = ev.compression && typeof ev.compression === 'object' ? ev.compression : null
    if (doneContext) context.value = doneContext
    if (doneCompression) compression.value = doneCompression
    clearQueuedFlags()
    return { done: true, doneMsg: ev.message, doneContext, doneCompression }
  } else if (ev.type === 'error') {
    const raw = ev.message ?? ev.detail ?? ev.error ?? '对话失败'
    return { error: typeof raw === 'string' ? raw : JSON.stringify(raw) }
  } else if (ev.type === 'idle') {
    return { idle: true }
  }
  return {}
}

function currentGoalId(): number | null {
  const id = props.goalId
  return typeof id === 'number' && Number.isFinite(id) && id > 0 ? id : null
}

async function loadMessages(opts: { force?: boolean; skipReattach?: boolean; silent?: boolean; preserveError?: boolean } = {}) {
  const pid = props.projectId
  if (!pid) return
  if (streaming.value && !opts.force) return
  const seq = ++loadSeq
  if (!opts.silent) loading.value = true
  const goalId = currentGoalId()
  const url = `/projects/${pid}/director/messages${goalId != null ? `?goal_id=${goalId}` : ''}`
  try {
    const res = await api.get<DirectorHistory>(url)
    if (seq !== loadSeq || props.projectId !== pid) return
    if (streaming.value && !opts.force) return
    messages.value = Array.isArray(res?.messages) ? res.messages : []
    tools.value = Array.isArray(res?.available_tools) ? res.available_tools.filter((t) => t && t.name) : []
    systemPrompt.value = res?.system_prompt ?? ''
    context.value = res?.context && typeof res.context === 'object' ? res.context : null
    compression.value = res?.compression && typeof res.compression === 'object' ? res.compression : null
    agentReady.value = typeof res?.agent_ready === 'boolean' ? res.agent_ready : null
    canSend.value = res?.can_send === true
    generating.value = !!res?.generating
    if (!opts.preserveError) error.value = ''
    scrollToBottom()
    if (res?.generating && !opts.skipReattach && !streaming.value) {
      void attachStream(pid)
    }
  } catch (e) {
    if (seq !== loadSeq || props.projectId !== pid) return
    if (!opts.silent) error.value = errText(e)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function resetState() {
  loadSeq += 1
  runSeq += 1
  activeRun = 0
  postAbort?.abort()
  postAbort = null
  reconnectAbort?.abort()
  reconnectAbort = null
  messages.value = []
  tools.value = []
  systemPrompt.value = ''
  context.value = null
  compression.value = null
  agentReady.value = null
  canSend.value = false
  generating.value = false
  loading.value = false
  streaming.value = false
  streamMode.value = ''
  streamText.value = ''
  streamTools.value = []
  input.value = ''
  error.value = ''
  queueBusy.value = false
  pendingQueued = ''
  follow.value = true
}

watch(
  () => props.projectId,
  (pid, old) => {
    if (pid === old) return
    resetState()
    if (pid) void loadMessages({ force: true })
  },
  { immediate: true },
)

watch(
  () => props.goalId,
  (id, old) => {
    if (id === old) return
    if (props.projectId && !streaming.value) void loadMessages({ force: true })
  },
)

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    void send()
  }
}

async function send() {
  const text = input.value.trim()
  const pid = props.projectId
  if (!pid || !text || !canSend.value) return
  if (streaming.value) {
    await queueMessage(text)
    return
  }
  if (queueBusy.value) return
  await submitStream(text)
}

async function queueMessage(text: string) {
  const pid = props.projectId
  if (!pid || queueBusy.value) return
  queueBusy.value = true
  error.value = ''
  const goalId = currentGoalId()
  try {
    const res = await api.post<{ ok?: boolean; active?: boolean; queued?: number }>(
      `/projects/${pid}/director/messages/queue`,
      goalId != null ? { text, goal_id: goalId } : { text },
    )
    if (props.projectId !== pid) return
    if (res?.active) {
      input.value = ''
      messages.value = [
        ...messages.value,
        { id: null, created_at: localTime(), role: 'user', content: text, tools: [], pending: true, queued: true, optimistic: true },
      ]
      scrollToBottom()
      return
    }
    if (streaming.value) {
      // 后端已完成当前回合但本地流仍在收尾：等流结束后再自动发送
      pendingQueued = text
      input.value = ''
      return
    }
    input.value = ''
    await submitStream(text)
  } catch (e) {
    if (props.projectId === pid) error.value = errText(e)
  } finally {
    queueBusy.value = false
  }
}

function preserveAssistantReply(failed: string, doneMsg: any, fallbackText: string) {
  if (failed) return
  const fromDone = doneMsg && String(doneMsg.content || '').trim() ? String(doneMsg.content) : ''
  const content = fromDone || String(fallbackText || '')
  if (!content.trim()) return
  const exists = messages.value.some((m) => m.role === 'assistant' && m.content === content)
  if (exists) return
  messages.value = [
    ...messages.value,
    {
      id: doneMsg?.id ?? null,
      created_at: doneMsg?.created_at || localTime(),
      role: 'assistant',
      content,
      tools: Array.isArray(doneMsg?.tools) ? doneMsg.tools : [],
      pending: doneMsg?.id == null,
    },
  ]
}

async function finishTurn(pid: number, failed: string, doneMsg: any, doneContext: any = null, doneCompression: any = null, fallbackText = '') {
  // 拉取历史前先本地保留本轮助手回复，避免流结束到 GET 返回之间界面空白
  preserveAssistantReply(failed, doneMsg, fallbackText)
  await loadMessages({ force: true, skipReattach: true, silent: !!failed, preserveError: !!failed })
  if (props.projectId !== pid) return
  if (!failed) {
    // 以 done 事件携带的快照为准，避免后台保存尚未落库时被 GET 的旧快照覆盖
    if (doneContext) context.value = doneContext
    if (doneCompression) compression.value = doneCompression
  }
  // GET 可能返回旧快照、缺少本轮助手消息或失败，再次本地补回
  preserveAssistantReply(failed, doneMsg, fallbackText)
  scrollToBottom()
  if (failed) {
    pendingQueued = ''
  } else if (pendingQueued && canSend.value && props.projectId === pid && !streaming.value) {
    const next = pendingQueued
    pendingQueued = ''
    void submitStream(next)
  }
}

async function submitStream(text: string) {
  const pid = props.projectId
  if (!pid || streaming.value) return
  const run = ++runSeq
  activeRun = run
  reconnectAbort?.abort()
  reconnectAbort = null
  const ctrl = new AbortController()
  postAbort = ctrl
  streaming.value = true
  streamMode.value = 'post'
  generating.value = true
  error.value = ''
  streamText.value = ''
  streamTools.value = []
  input.value = ''
  messages.value = [
    ...messages.value,
    { id: null, created_at: localTime(), role: 'user', content: text, tools: [], optimistic: true },
  ]
  scrollToBottom()
  let failed = ''
  let doneMsg: any = null
  let doneContext: any = null
  let doneCompression: any = null
  const goalId = currentGoalId()
  try {
    await streamRequest(
      `/projects/${pid}/director/messages/stream`,
      goalId != null ? { text, goal_id: goalId } : { text },
      (ev: any) => {
        if (activeRun !== run || props.projectId !== pid) return
        const r = handleStreamEvent(ev, pid)
        if (r.done) {
          doneMsg = r.doneMsg
          doneContext = r.doneContext
          doneCompression = r.doneCompression
        }
        if (r.error) failed = r.error
      },
      { signal: ctrl.signal },
    )
  } catch (e) {
    if (activeRun === run && !ctrl.signal.aborted) {
      failed = errText(e)
      input.value = text
    }
  }
  if (postAbort === ctrl) postAbort = null
  if (activeRun !== run) return
  activeRun = 0
  streaming.value = false
  streamMode.value = ''
  generating.value = false
  if (props.projectId !== pid) return
  const fallbackText = streamText.value
  streamText.value = ''
  streamTools.value = []
  if (ctrl.signal.aborted) return
  if (failed) {
    error.value = failed
    clearQueuedFlags()
  }
  await finishTurn(pid, failed, doneMsg, doneContext, doneCompression, fallbackText)
}

function tailUserIndex(base: DirectorMessage[], content: string, claimed?: Set<number>) {
  if (!content) return -1
  let lastAssistant = -1
  for (let i = base.length - 1; i >= 0; i--) {
    if (base[i]?.role === 'assistant') {
      lastAssistant = i
      break
    }
  }
  for (let i = base.length - 1; i > lastAssistant; i--) {
    const m = base[i]
    if ((!claimed || !claimed.has(i)) && m?.role === 'user' && String(m.content || '') === content) {
      return i
    }
  }
  return -1
}

function existingTailUser(base: DirectorMessage[], claimed: Set<number>, content: string) {
  const idx = tailUserIndex(base, content, claimed)
  if (idx < 0) return false
  claimed.add(idx)
  return true
}

function tailHasUser(base: DirectorMessage[], content: string) {
  return tailUserIndex(base, content) >= 0
}

async function attachStream(pid: number) {
  if (!pid || props.projectId !== pid || streaming.value) return
  const run = ++runSeq
  activeRun = run
  streaming.value = true
  streamMode.value = 'reconnect'
  generating.value = true
  error.value = ''
  streamText.value = ''
  streamTools.value = []
  const ctrl = new AbortController()
  reconnectAbort = ctrl
  const base = messages.value.slice()
  const claimed = new Set<number>()
  let failed = ''
  let doneMsg: any = null
  let doneContext: any = null
  let doneCompression: any = null
  try {
    await streamGet(
      `/projects/${pid}/director/stream`,
      (ev: any) => {
        if (activeRun !== run || props.projectId !== pid) return
        if (ev?.type === 'user_message' && existingTailUser(base, claimed, String(ev.content || ''))) {
          scrollToBottom()
          return
        }
        const skipDoneUser =
          ev?.type === 'done' &&
          !!ev.user_message &&
          tailHasUser(base, String(ev.user_message.content || ''))
        const r = handleStreamEvent(ev, pid, skipDoneUser)
        if (r.done) {
          doneMsg = r.doneMsg
          doneContext = r.doneContext
          doneCompression = r.doneCompression
        }
        if (r.error) failed = r.error
      },
      { signal: ctrl.signal },
    )
  } catch (e) {
    if (activeRun === run && !ctrl.signal.aborted) failed = errText(e)
  }
  if (reconnectAbort === ctrl) reconnectAbort = null
  if (activeRun !== run) return
  activeRun = 0
  streaming.value = false
  streamMode.value = ''
  generating.value = false
  if (props.projectId !== pid) return
  const fallbackText = streamText.value
  streamText.value = ''
  streamTools.value = []
  if (ctrl.signal.aborted) return
  if (failed) {
    error.value = failed
    clearQueuedFlags()
  }
  await finishTurn(pid, failed, doneMsg, doneContext, doneCompression, fallbackText)
}

onBeforeUnmount(() => {
  loadSeq += 1
  runSeq += 1
  activeRun = 0
  postAbort?.abort()
  postAbort = null
  reconnectAbort?.abort()
  reconnectAbort = null
})
</script>

<style scoped>
.director-chat { min-width: 0; }
.director-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.chat-info { margin-top: 10px; padding: 6px 12px; background: #f5f8fd; border-radius: 10px; font-size: 13px; overflow-wrap: anywhere; }
.chat-info summary { cursor: pointer; color: #32588c; padding: 5px 0; }
.chat-info ul, .chat-info pre { max-height: 30vh; overflow: auto; margin: 6px 0; line-height: 1.65; }
.chat-info ul { padding-left: 18px; }
.chat-info pre { white-space: pre-wrap; font: inherit; }
.director-thread { margin-top: 10px; height: clamp(260px, 42vh, 520px); overflow-y: auto; border: 1px solid #e2e9f4; border-radius: 12px; overscroll-behavior: contain; }
.agent-missing { margin: 8px 2px 4px; padding: 8px 12px; border: 1px solid #f0d49a; border-radius: 10px; background: #fff8e8; color: #8a5a00; font-size: 12.5px; line-height: 1.6; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.pending-chip { display: inline-flex; align-items: center; background: #eef2f8; border: 1px solid #d9e2ee; color: #52657d; border-radius: 999px; padding: 1px 8px; font-size: 10.5px; line-height: 1.6; white-space: nowrap; }
.who { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.who time { font-weight: 400; font-size: 12px; white-space: nowrap; }
.tool-card .tool-details { flex-basis: 100%; width: 100%; border-top: 1px dashed #d8e4fb; padding-top: 6px; margin-top: 2px; }
.tool-card .tool-details summary { cursor: pointer; color: #32588c; font-size: 11px; }
.tool-detail-block { margin-top: 6px; }
.tool-detail-block small { display: block; color: #6b7c93; margin-bottom: 2px; }
.tool-detail-block pre { margin: 0; max-height: 220px; overflow: auto; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
.director-composer { margin-top: 10px; border: 1px solid #e2e9f4; border-radius: 12px; }
.director-composer textarea:disabled { background: #f1f4f9; color: #8a97a8; cursor: not-allowed; }
.director-composer button:disabled { opacity: .55; cursor: not-allowed; }
.director-readonly { margin: 8px 2px 0; }
.director-metrics { margin-top: 10px; min-width: 0; }
.director-compression { margin-top: 6px; padding: 7px 10px; border: 1px solid #e2e9f4; border-radius: 10px; background: #fbfdff; font-size: 12px; color: #42546c; }
.director-compression-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
.director-compression-head b { font-size: 12px; color: #1c2f4a; }
.director-compression-status { color: #52657d; overflow-wrap: anywhere; }
.director-compression-status.compacted { color: #8a5a00; background: #fff6e0; border: 1px solid #f0d49a; border-radius: 999px; padding: 1px 8px; font-size: 11.5px; line-height: 1.6; }
.director-compression-details { margin-top: 5px; }
.director-compression-details summary { cursor: pointer; color: #32588c; font-size: 12px; }
.director-compression-details pre { margin: 5px 0 0; max-height: 200px; overflow: auto; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11.5px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
</style>
