<template>
  <el-dialog
    v-model="visible"
    :title="title"
    width="min(820px, 96vw)"
    class="exp-agent-dialog-wrap"
    destroy-on-close
  >
    <div class="exp-agent" data-testid="exp-agent-dialog">
      <div class="exp-agent-head">
        <div class="row exp-agent-meta">
          <span :class="statusTagClass" data-testid="exp-agent-status">{{ statusLabel }}</span>
          <span v-if="trace?.model" class="exp-agent-model" data-testid="exp-agent-model">模型 {{ trace.model }}</span>
          <small v-if="trace?.started_at" class="muted">开始 {{ trace.started_at }}</small>
          <small v-if="trace?.finished_at" class="muted">结束 {{ trace.finished_at }}</small>
          <small v-if="trace?.summary" class="muted exp-agent-summary">{{ trace.summary }}</small>
        </div>
        <div class="exp-agent-context" data-testid="exp-agent-context">
          <template v-if="contextTotal > 0">
            <span class="exp-agent-context-text">
              已用 {{ contextUsed }}/{{ contextTotal }} tokens（{{ contextPercentText }}%）· 触发阈值 {{ compactTrigger }} · 已压缩 {{ compactions }} 次
            </span>
            <div class="exp-agent-context-bar" role="img" :aria-label="contextAria">
              <span :class="{ over: contextOver }" :style="{ width: contextBarWidth + '%' }" />
            </div>
          </template>
          <template v-else>未配置上下文窗口</template>
        </div>
      </div>

      <div class="exp-agent-body">
        <div v-if="loadError" class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-load-error">{{ loadError }}</div>
        <div v-if="trace?.error" class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-trace-error">{{ trace.error }}</div>

        <div v-if="loading && !trace" class="empty">加载执行记录中…</div>
        <div v-else-if="!loadError && !timeline.length" class="empty" data-testid="exp-agent-empty">该实验暂无 Agent 执行记录</div>
        <div v-else-if="timeline.length" ref="threadRef" class="exp-agent-thread" data-testid="exp-agent-thread">
          <div
            v-for="item in timeline"
            :key="item.key"
            class="exp-agent-event"
            data-testid="exp-agent-event"
            :data-type="item.kind"
          >
            <template v-if="item.kind === 'user'">
              <div class="msg me">
                <div class="who">
                  我
                  <span v-if="item.ev.status === 'queued'" class="queued-chip" data-testid="exp-agent-queued">排队中 · 下一次模型请求前发送</span>
                </div>
                <div class="bubble" v-html="renderMd(item.ev.content || '')" />
              </div>
            </template>

            <template v-else-if="item.kind === 'assistant'">
              <div class="msg">
                <div class="who">◉ 实验 Agent</div>
                <div class="bubble" v-html="renderMd(item.ev.content || '')" />
              </div>
            </template>

            <template v-else-if="item.kind === 'tool'">
              <div class="exp-agent-tool" :class="{ warn: toolFailed(item) }" data-testid="exp-agent-tool">
                <div class="exp-agent-tool-head">
                  <span class="tool-ico">⚙</span>
                  <b>{{ toolLabel(item.name) }}</b>
                  <code v-if="toolSummary(item.name, item.args)" class="exp-agent-tool-arg">{{ toolSummary(item.name, item.args) }}</code>
                  <span v-if="!item.result" class="tag run">执行中…</span>
                  <span v-else-if="toolFailed(item)" class="tag fail">失败</span>
                  <span v-else class="tag best">成功</span>
                </div>
                <details
                  v-if="item.result"
                  class="exp-agent-tool-details"
                  :open="toolFailed(item)"
                  data-testid="exp-agent-tool-output"
                >
                  <summary>输出{{ outputSizeText(item.result) }}</summary>
                  <pre class="exp-agent-tool-pre">{{ toolOutput(item.result) || '（无输出）' }}</pre>
                </details>
              </div>
            </template>

            <template v-else-if="item.kind === 'compaction'">
              <div class="exp-agent-compaction" data-testid="exp-agent-compaction">
                <span>✂ 上下文已自动压缩：{{ item.ev.content || '较早过程已压缩为摘要' }}</span>
                <small v-if="compactionDetail(item.ev)">{{ compactionDetail(item.ev) }}</small>
              </div>
            </template>

            <template v-else-if="item.kind === 'error'">
              <div class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-error">{{ item.ev.content || '执行失败' }}</div>
            </template>

            <template v-else-if="item.kind === 'status'">
              <div class="exp-agent-status-line" data-testid="exp-agent-status-event">{{ item.ev.content }}</div>
            </template>
          </div>
        </div>
      </div>

      <div class="exp-agent-composer">
        <small class="exp-agent-hint" :class="{ off: !canSend }" data-testid="exp-agent-send-hint">{{ sendHint }}</small>
        <textarea
          v-model="inputText"
          data-testid="exp-agent-input"
          rows="2"
          :disabled="!canSend"
          :placeholder="inputPlaceholder"
          @keydown="onInputKeydown"
        />
        <div class="between exp-agent-composer-actions">
          <small class="muted">Enter 发送 / Shift+Enter 换行</small>
          <button
            class="primary"
            data-testid="exp-agent-send"
            :disabled="!canSend || sending || !inputText.trim()"
            @click="send"
          >
            {{ sending ? '发送中…' : '发送' }}
          </button>
        </div>
        <p v-if="sendError" class="exp-agent-send-error" role="alert" data-testid="exp-agent-send-error">{{ sendError }}</p>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import { api } from '../api/client'
import type {
  ExperimentAgentContext,
  ExperimentAgentEvent,
  ExperimentAgentMessageResult,
  ExperimentAgentTrace,
} from '../api/types'
import { errText } from '../utils/format'

const props = defineProps<{
  modelValue: boolean
  experimentId: number | null
  serial?: number | null
}>()

const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const POLL_MS = 1000
const md = MarkdownIt({ html: false, breaks: true })

const trace = ref<ExperimentAgentTrace | null>(null)
const loading = ref(false)
const loadError = ref('')
const sendError = ref('')
const inputText = ref('')
const sending = ref(false)
const threadRef = ref<HTMLElement | null>(null)

let pollTimer: number | undefined
let loadSeq = 0
let sendSeq = 0

const title = computed(() =>
  props.serial !== null && props.serial !== undefined ? `实验 Agent · EXP-${props.serial}` : '实验 Agent',
)

/* ---------- 状态 / 上下文 ---------- */

const statusLabel = computed(() => {
  const s = trace.value?.status || 'none'
  if (s === 'running') return '运行中'
  if (s === 'done') return '已完成'
  if (s === 'error') return '失败'
  if (s === 'none') return '无记录'
  return s
})

const statusTagClass = computed(() => {
  const s = trace.value?.status || 'none'
  if (s === 'running') return 'tag run'
  if (s === 'done') return 'tag best'
  if (s === 'error') return 'tag fail'
  return 'tag gray'
})

const context = computed<ExperimentAgentContext | null>(() => trace.value?.context || null)
const contextTotal = computed(() => Math.max(0, Number(context.value?.total) || 0))
const contextUsed = computed(() => Math.max(0, Number(context.value?.used) || 0))

const contextPercent = computed(() => {
  const c = context.value
  if (!c || contextTotal.value <= 0) return 0
  const p = Number(c.percent)
  if (Number.isFinite(p)) return p
  return Math.round((contextUsed.value / contextTotal.value) * 1000) / 10
})

const contextPercentText = computed(() => {
  const p = contextPercent.value
  return Number.isInteger(p) ? String(p) : String(Math.round(p * 10) / 10)
})

const compactTrigger = computed(() => {
  const c = context.value
  if (!c) return 0
  const t = Number(c.compact_trigger)
  if (Number.isFinite(t) && t > 0) return t
  const ratio = Number(c.compact_ratio)
  if (contextTotal.value > 0 && Number.isFinite(ratio) && ratio > 0) return Math.round(contextTotal.value * ratio)
  return 0
})

const compactions = computed(() => Math.max(0, Number(context.value?.compactions) || 0))
const contextBarWidth = computed(() => Math.min(100, Math.max(0, contextPercent.value)))
const contextOver = computed(() => compactTrigger.value > 0 && contextUsed.value >= compactTrigger.value)
const contextAria = computed(() => `上下文已用 ${contextUsed.value}/${contextTotal.value} tokens（${contextPercentText.value}%）`)

/* ---------- 时间线（tool_call + tool_result 按 call_id 合并） ---------- */

type TimelineItem =
  | { kind: 'user' | 'assistant' | 'compaction' | 'error' | 'status'; key: string; ev: ExperimentAgentEvent }
  | { kind: 'tool'; key: string; name: string; args: Record<string, any>; result?: ExperimentAgentEvent }

const timeline = computed<TimelineItem[]>(() => {
  const events = trace.value?.events || []
  const resultByCall = new Map<string, ExperimentAgentEvent>()
  const callIds = new Set<string>()
  for (const ev of events) {
    if (ev.type === 'tool_call' && ev.call_id) callIds.add(ev.call_id)
    if (ev.type === 'tool_result' && ev.call_id && !resultByCall.has(ev.call_id)) resultByCall.set(ev.call_id, ev)
  }
  const out: TimelineItem[] = []
  events.forEach((ev, i) => {
    const baseKey = `${ev.seq ?? i}-${i}`
    if (ev.type === 'tool_call') {
      out.push({
        kind: 'tool',
        key: `tool-${ev.call_id || baseKey}-${i}`,
        name: ev.name || '',
        args: ev.args && typeof ev.args === 'object' ? ev.args : {},
        result: ev.call_id ? resultByCall.get(ev.call_id) : undefined,
      })
    } else if (ev.type === 'tool_result') {
      // 已合并到对应 tool_call 卡片；没有对应调用时单独渲染一张结果卡
      if (ev.call_id && callIds.has(ev.call_id)) return
      out.push({
        kind: 'tool',
        key: `tool-result-${ev.call_id || baseKey}-${i}`,
        name: ev.name || '',
        args: {},
        result: ev,
      })
    } else if (
      ev.type === 'user' ||
      ev.type === 'assistant' ||
      ev.type === 'compaction' ||
      ev.type === 'error' ||
      ev.type === 'status'
    ) {
      out.push({ kind: ev.type, key: `ev-${baseKey}`, ev })
    }
  })
  return out
})

const TOOL_LABELS: Record<string, string> = {
  run_bash: '执行命令',
  list_files: '列出文件',
  read_file: '读取文件',
  search_files: '搜索文件',
  write_file: '写入文件',
  edit_file: '编辑文件',
}

function toolLabel(name: string): string {
  return TOOL_LABELS[name] || name || '工具调用'
}

function clip(text: any, max = 160): string {
  const s = String(text ?? '')
  return s.length > max ? s.slice(0, max) + '…' : s
}

function toolSummary(name: string, args: Record<string, any> | undefined): string {
  const a = args || {}
  if (name === 'run_bash') return clip(a.command ?? a.cmd ?? '')
  if (name === 'list_files') return clip(a.path || '.')
  if (name === 'read_file' || name === 'write_file' || name === 'edit_file') return clip(a.path ?? a.file ?? '')
  if (name === 'search_files') {
    const q = clip(a.query ?? a.pattern ?? '')
    return a.path ? `${q} · ${clip(a.path, 80)}` : q
  }
  if (a.path) return clip(a.path)
  if (a.command) return clip(a.command)
  const keys = Object.keys(a)
  if (!keys.length) return ''
  try {
    return clip(JSON.stringify(a))
  } catch {
    return ''
  }
}

function toolFailed(item: { result?: ExperimentAgentEvent }): boolean {
  return !!item.result && item.result.ok === false
}

function toolOutput(ev: ExperimentAgentEvent | undefined): string {
  if (!ev) return ''
  const out: any = ev.output
  if (out === null || out === undefined) return ''
  if (typeof out === 'string') return out
  try {
    return JSON.stringify(out, null, 2)
  } catch {
    return String(out)
  }
}

function outputSizeText(ev: ExperimentAgentEvent): string {
  const text = toolOutput(ev)
  if (!text) return ''
  const lines = text.split(/\r?\n/).length
  return `（${lines} 行 · ${text.length} 字符）`
}

function compactionDetail(ev: ExperimentAgentEvent): string {
  const m = ev.meta || {}
  const parts: string[] = []
  if (m.before_tokens !== undefined && m.before_tokens !== null && m.after_tokens !== undefined && m.after_tokens !== null) {
    parts.push(`${m.before_tokens} → ${m.after_tokens} tokens`)
  }
  if (m.kept !== undefined && m.kept !== null) parts.push(`保留 ${m.kept} 条`)
  if (m.folded !== undefined && m.folded !== null) parts.push(`折叠 ${m.folded} 条`)
  return parts.join(' · ')
}

function renderMd(text: string): string {
  return md.render(text || '')
}

/* ---------- 输入区 ---------- */

const canSend = computed(() => !!trace.value?.active)
const sendHint = computed(() =>
  canSend.value ? 'Agent 运行中可发送消息，消息会在下一次模型请求前带上' : 'Agent 未在运行，无法发送消息',
)
const inputPlaceholder = computed(() =>
  canSend.value ? '输入要发送给实验 Agent 的消息，例如：先检查一下当前训练日志' : 'Agent 未在运行，无法发送消息',
)

function onInputKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    void send()
  }
}

async function send() {
  const id = props.experimentId
  const text = inputText.value.trim()
  if (!id || !canSend.value || sending.value || !text) return
  const token = ++sendSeq
  sending.value = true
  sendError.value = ''
  try {
    await api.post<ExperimentAgentMessageResult>(`/experiments/${id}/agent-messages`, { text })
    if (token !== sendSeq) return
    if (!props.modelValue || props.experimentId !== id) return
    inputText.value = ''
    // 立即刷新 trace，新消息会以 queued 状态出现在时间线末尾
    await load()
  } catch (e) {
    if (token !== sendSeq) return
    if (!props.modelValue || props.experimentId !== id) return
    sendError.value = errText(e)
  } finally {
    if (token === sendSeq) sending.value = false
  }
}

/* ---------- 加载 / 轮询 / 竞态保护 ---------- */

function normalizeTrace(raw: any, id: number): ExperimentAgentTrace {
  const r = raw || {}
  const events: ExperimentAgentEvent[] = Array.isArray(r.events)
    ? r.events
        .slice()
        .sort((a: ExperimentAgentEvent, b: ExperimentAgentEvent) => Number(a?.seq ?? 0) - Number(b?.seq ?? 0))
    : []
  return {
    experiment_id: Number(r.experiment_id ?? id),
    serial: Number(r.serial ?? props.serial ?? 0),
    status: r.status || 'none',
    active: !!r.active,
    model: r.model || '',
    started_at: r.started_at ?? null,
    finished_at: r.finished_at ?? null,
    summary: r.summary || '',
    error: r.error || '',
    context: r.context && typeof r.context === 'object' ? r.context : null,
    events,
  }
}

function stopPolling() {
  if (pollTimer !== undefined) {
    window.clearTimeout(pollTimer)
    pollTimer = undefined
  }
}

function schedulePoll() {
  stopPolling()
  const t = trace.value
  if (!props.modelValue || !t) return
  if (!(t.active || t.status === 'running')) return
  const id = props.experimentId
  pollTimer = window.setTimeout(() => {
    pollTimer = undefined
    if (props.modelValue && props.experimentId === id) void load()
  }, POLL_MS)
}

function resetState() {
  stopPolling()
  loadSeq += 1
  sendSeq += 1
  trace.value = null
  loading.value = false
  loadError.value = ''
  sendError.value = ''
  inputText.value = ''
  sending.value = false
}

async function load() {
  const id = props.experimentId
  if (!props.modelValue || !id) return
  const seq = ++loadSeq
  const el = threadRef.value
  const stick = !el || el.scrollHeight - el.scrollTop - el.clientHeight < 120
  if (!trace.value || trace.value.experiment_id !== id) loading.value = true
  try {
    const res = await api.get<ExperimentAgentTrace>(`/experiments/${id}/agent-trace`)
    if (seq !== loadSeq) return
    if (!props.modelValue || props.experimentId !== id) return
    trace.value = normalizeTrace(res, id)
    loadError.value = ''
    if (stick) {
      nextTick(() => {
        const box = threadRef.value
        if (box) box.scrollTop = box.scrollHeight
      })
    }
    schedulePoll()
  } catch (e) {
    if (seq !== loadSeq) return
    if (!props.modelValue || props.experimentId !== id) return
    loadError.value = errText(e)
    stopPolling()
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch(
  () => [props.modelValue, props.experimentId] as const,
  ([open, id]) => {
    if (!open || !id) {
      resetState()
      return
    }
    resetState()
    void load()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  stopPolling()
  loadSeq += 1
  sendSeq += 1
})
</script>

<style scoped>
/*
 * 弹窗整体固定为窗口高度的 90%，并用 flex 纵向分配内部空间，
 * 保证只有消息区滚动，页面与 el-dialog__body 都不产生滚动条。
 * el-dialog 会把 class 落在 .el-dialog 根节点上，内部结构需用 :global 穿透。
 */
:global(.exp-agent-dialog-wrap) {
  height: 90vh;
  max-height: 90vh;
  margin-top: 5vh !important;
  margin-bottom: 0 !important;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
:global(.exp-agent-dialog-wrap .el-dialog__header) {
  flex: 0 0 auto;
}
:global(.exp-agent-dialog-wrap .el-dialog__body) {
  flex: 1 1 auto;
  min-height: 0;
  padding: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}
.exp-agent {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  height: 100%;
  min-height: 0;
}
.exp-agent-head {
  flex: 0 0 auto;
  margin-bottom: 8px;
}
.exp-agent-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.exp-agent-meta {
  gap: 6px 10px;
}
.exp-agent-model {
  font-size: 12px;
  color: #33475f;
  background: #f1f5fb;
  border: 1px solid #e2e9f4;
  border-radius: 999px;
  padding: 1px 8px;
  overflow-wrap: anywhere;
}
.exp-agent-summary {
  overflow-wrap: anywhere;
}
.exp-agent-context {
  margin-top: 6px;
  padding: 6px 9px;
  border: 1px solid #e2e9f4;
  border-radius: 9px;
  background: #fbfdff;
  font-size: 12px;
  color: #42546c;
  min-width: 0;
}
.exp-agent-context-text {
  display: block;
  overflow-wrap: anywhere;
}
.exp-agent-context-bar {
  height: 7px;
  margin-top: 5px;
  border-radius: 999px;
  background: #e5e7eb;
  overflow: hidden;
}
.exp-agent-context-bar > span {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: #3d6bea;
  transition: width 0.25s ease;
}
.exp-agent-context-bar > span.over {
  background: #d9822b;
}
.exp-agent-alert {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-thread {
  flex: 1 1 auto;
  min-height: 0;
  height: auto;
  max-height: none;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 12px 12px 4px;
  border: 1px solid #e2e9f4;
  border-radius: 12px;
  background: linear-gradient(180deg, #f8faff, #f5f8fd);
  box-sizing: border-box;
}
.exp-agent-tool {
  border: 1px solid #d8e4fb;
  background: #f3f7ff;
  border-radius: 10px;
  padding: 8px 11px;
  margin: 2px 0 12px;
  font-size: 12px;
  color: #2c4670;
  max-width: 100%;
  box-sizing: border-box;
}
.exp-agent-tool.warn {
  background: #fff7e8;
  border-color: #f3dcb4;
  color: #8a5a00;
}
.exp-agent-tool-head {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.exp-agent-tool-head .tool-ico {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: #dbe7ff;
  color: #2455cc;
  font-size: 11px;
  flex: 0 0 20px;
}
.exp-agent-tool.warn .tool-ico {
  background: #ffe9c2;
  color: #a06400;
}
.exp-agent-tool-arg {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  background: rgba(255, 255, 255, 0.72);
  border: 1px solid #d8e4fb;
  border-radius: 6px;
  padding: 1px 6px;
  max-width: 100%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-tool-details {
  margin-top: 6px;
}
.exp-agent-tool-details summary {
  cursor: pointer;
  font-size: 12px;
  color: #4b6384;
  user-select: none;
}
.exp-agent-tool.warn .exp-agent-tool-details summary {
  color: #8a5a00;
}
.exp-agent-tool-pre {
  margin: 6px 0 0;
  padding: 8px 10px;
  max-height: 240px;
  overflow: auto;
  background: #fff;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-compaction {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  margin: 10px 0 14px;
  padding: 5px 10px;
  border-top: 1px solid #e6edf5;
  border-bottom: 1px solid #e6edf5;
  color: #7e8ea3;
  font-size: 12px;
  text-align: center;
  overflow-wrap: anywhere;
}
.exp-agent-compaction small {
  color: #93a3b8;
  font-size: 11.5px;
}
.exp-agent-status-line {
  margin: 8px 0 14px;
  padding: 6px 10px;
  text-align: center;
  color: #52657d;
  font-size: 12.5px;
  background: #f4f7fb;
  border-radius: 8px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.exp-agent-composer {
  flex: 0 0 auto;
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e9f4;
  border-radius: 12px;
  background: #fff;
}
.exp-agent-hint {
  display: block;
  font-size: 12px;
  color: #2f5adb;
}
.exp-agent-hint.off {
  color: #8a5a00;
}
.exp-agent-composer textarea {
  width: 100%;
  box-sizing: border-box;
  margin-top: 6px;
  border: 1px solid #cfdaea;
  border-radius: 10px;
  padding: 8px 10px;
  resize: vertical;
  min-height: 60px;
  background: #fbfdff;
}
.exp-agent-composer textarea:disabled {
  background: #f3f5f9;
  color: #8a99ad;
}
.exp-agent-composer-actions {
  margin-top: 6px;
}
.exp-agent-send-error {
  margin: 6px 0 0;
  color: #b0322c;
  font-size: 12px;
  overflow-wrap: anywhere;
}
</style>
