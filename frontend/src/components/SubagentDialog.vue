<template>
  <el-dialog
    v-model="visible"
    :title="dialogTitle"
    width="min(820px, 96vw)"
    class="subagent-dialog-wrap"
    destroy-on-close
  >
    <div class="subagent-dialog" data-testid="subagent-dialog">
      <div class="subagent-head">
        <div class="row subagent-meta">
          <b class="subagent-title" data-testid="subagent-title">{{ headTitle }}</b>
          <span v-if="modeText" class="subagent-tag subagent-mode" data-testid="subagent-mode">{{ modeText }}</span>
          <span class="subagent-tag" :class="permissionClass" data-testid="subagent-permission" :title="permissionTitle">{{ permissionText }}</span>
          <span class="subagent-tag" :class="statusClass" data-testid="subagent-status">{{ statusLabel }}</span>
          <small v-if="createdText" class="muted" data-testid="subagent-created">创建 {{ createdText }}</small>
          <small v-if="finishedText" class="muted" data-testid="subagent-finished">结束 {{ finishedText }}</small>
          <button
            type="button"
            class="small subagent-export-btn"
            data-testid="subagent-export"
            :disabled="exporting || !canExport"
            :title="exportTitle"
            @click="exportMarkdown"
          >{{ exporting ? '导出中…' : '导出 Markdown' }}</button>
          <button
            v-if="canStop"
            type="button"
            class="danger small subagent-stop-btn"
            data-testid="subagent-stop"
            :disabled="stopping"
            @click="stop"
          >{{ stopping ? '停止中…' : '停止' }}</button>
        </div>
      </div>

      <div class="subagent-body">
        <div v-if="loadError && !subagent" class="empty subagent-load-error" role="alert" data-testid="subagent-load-error">
          <span>加载失败：{{ loadError }}</span>
          <button type="button" class="small" data-testid="subagent-reload" :disabled="loading" @click="reload">
            {{ loading ? '加载中…' : '重新加载' }}
          </button>
        </div>
        <div v-else-if="loading && !subagent" class="empty" data-testid="subagent-loading">加载子 Agent 中…</div>

        <template v-else-if="subagent">
          <div v-if="loadError" class="failure-box subagent-alert" role="alert" data-testid="subagent-load-error">
            <span>刷新失败：{{ loadError }}</span>
            <button type="button" class="small" data-testid="subagent-reload" :disabled="loading" @click="reload">
              {{ loading ? '加载中…' : '重新加载' }}
            </button>
          </div>
          <div v-if="stopError" class="failure-box subagent-alert" role="alert" data-testid="subagent-stop-error">停止失败：{{ stopError }}</div>
          <div v-if="exportError" class="failure-box subagent-alert" role="alert" data-testid="subagent-export-error">{{ exportError }}</div>

          <section v-if="objectiveText" class="subagent-info" data-testid="subagent-objective">
            <small class="subagent-info-label">任务目标</small>
            <div class="subagent-objective-text">{{ objectiveText }}</div>
          </section>

          <section v-if="isActive" class="subagent-info subagent-progress" data-testid="subagent-progress">
            <small class="subagent-info-label">运行进度</small>
            <div class="subagent-progress-row">
              <span>{{ progressText }}</span>
              <button
                type="button"
                class="msg-action-btn streaming-llm-info"
                data-testid="subagent-running-llm-info"
                aria-label="查看本次请求的 LLM 请求"
                title="查看本次请求的 LLM 请求"
                @click="openLatestLlmRequests"
              >ℹ 查看本次请求</button>
            </div>
          </section>

          <section
            v-if="summaryText"
            class="subagent-info subagent-summary"
            :class="{ highlight: statusRaw === 'done' }"
            data-testid="subagent-summary"
          >
            <small class="subagent-info-label">{{ statusRaw === 'done' ? '完成摘要' : '摘要' }}</small>
            <div class="subagent-summary-text">{{ summaryText }}</div>
          </section>

          <div v-if="errorText" class="failure-box subagent-alert" role="alert" data-testid="subagent-error">错误：{{ errorText }}</div>

          <div v-if="timeline.length" class="subagent-search chat-search" data-testid="subagent-search">
            <div class="chat-search-bar">
              <input
                v-model="searchInput"
                class="chat-search-input"
                type="text"
                data-testid="subagent-search-input"
                placeholder="搜索子 Agent 执行记录"
                aria-label="搜索子 Agent 执行记录"
                @keydown.enter.prevent="applySearch(true)"
              />
              <span v-if="searchQuery" class="chat-search-count" data-testid="subagent-search-count">{{ searchCountText }}</span>
              <button v-if="searchQuery" type="button" class="small" data-testid="subagent-search-prev" :disabled="!searchMatches.length" @click="stepSearch(-1)">↑ 上一条</button>
              <button v-if="searchQuery" type="button" class="small" data-testid="subagent-search-next" :disabled="!searchMatches.length" @click="stepSearch(1)">↓ 下一条</button>
              <button v-if="searchInput || searchQuery" type="button" class="small" data-testid="subagent-search-clear" @click="clearSearch">清除</button>
            </div>
            <ul v-if="searchQuery && searchMatches.length" class="chat-search-results" data-testid="subagent-search-results">
              <li v-for="(m, mi) in searchMatches" :key="m.index" :class="{ active: mi === searchCurrentIndex }">
                <button type="button" class="chat-search-result" :data-testid="'subagent-search-result-' + mi" @click="jumpSearch(mi)">
                  <span class="chat-search-result-meta">{{ searchKindLabel(timeline[m.index]) }} · 第 {{ m.index + 1 }} 条</span>
                  <span class="chat-search-snippet"><template v-for="(part, pi) in splitHighlight(m.snippet, searchQuery)" :key="pi"><mark v-if="part.hit" class="chat-search-mark">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
                </button>
              </li>
            </ul>
          </div>

          <div class="subagent-timeline-wrap">
            <div v-if="!timeline.length" class="empty" data-testid="subagent-empty">该子 Agent 暂无事件记录</div>
            <div v-else ref="timelineRef" class="subagent-timeline" data-testid="subagent-timeline" @click="copyCodeFromClick">
              <div
                v-for="(item, i) in timeline"
                :key="item.key"
                class="subagent-event"
                :class="{
                  'subagent-search-hit': searchMatchedIndexes.has(i),
                  'subagent-search-current': searchCurrentMessageIndex === i,
                }"
                :data-subagent-index="i"
                data-testid="subagent-event"
                :data-type="item.kind"
              >
                <template v-if="item.kind === 'user'">
                  <div class="msg me">
                    <div class="who">
                      我
                      <small v-if="eventTime(item.ev)" class="subagent-time" data-testid="subagent-event-time">{{ eventTime(item.ev) }}</small>
                    </div>
                    <div class="bubble" data-testid="subagent-user-text">{{ item.text }}</div>
                    <div class="msg-actions">
                      <button
                        v-if="String(item.text || '').trim()"
                        type="button"
                        class="msg-action-btn msg-copy-btn"
                        data-testid="subagent-copy"
                        aria-label="复制"
                        title="复制"
                        @click="copyMessage(item.key, item.text)"
                      >{{ copyLabel(item.key) }}</button>
                      <button
                        type="button"
                        class="msg-action-btn"
                        data-testid="subagent-llm-info"
                        aria-label="查看 LLM 请求"
                        title="查看这条消息对应的 LLM 请求"
                        @click="openEventLlmRequests(item.ev)"
                      >ℹ</button>
                    </div>
                  </div>
                </template>

                <template v-else-if="item.kind === 'text'">
                  <div class="msg">
                    <div class="who">
                      ◉ 子 Agent
                      <small v-if="eventTime(item.ev)" class="subagent-time" data-testid="subagent-event-time">{{ eventTime(item.ev) }}</small>
                    </div>
                    <MessageBubble :html="renderMd(item.text)" data-testid="subagent-text" />
                    <div class="msg-actions">
                      <button
                        v-if="String(item.text || '').trim()"
                        type="button"
                        class="msg-action-btn msg-copy-btn"
                        data-testid="subagent-copy"
                        aria-label="复制"
                        title="复制"
                        @click="copyMessage(item.key, item.text)"
                      >{{ copyLabel(item.key) }}</button>
                      <button
                        type="button"
                        class="msg-action-btn"
                        data-testid="subagent-llm-info"
                        aria-label="查看 LLM 请求"
                        title="查看这条消息对应的 LLM 请求"
                        @click="openEventLlmRequests(item.ev)"
                      >ℹ</button>
                    </div>
                  </div>
                </template>

                <template v-else-if="item.kind === 'reasoning'">
                  <div class="subagent-reasoning" data-testid="subagent-reasoning">
                    <ReasoningBlock :text="item.text" :time="item.ev.created_at" />
                    <div class="msg-actions subagent-reasoning-actions">
                      <small v-if="eventTime(item.ev)" class="subagent-time" data-testid="subagent-event-time">{{ eventTime(item.ev) }}</small>
                      <button
                        type="button"
                        class="msg-action-btn"
                        data-testid="subagent-llm-info"
                        aria-label="查看 LLM 请求"
                        title="查看这条消息对应的 LLM 请求"
                        @click="openEventLlmRequests(item.ev)"
                      >ℹ</button>
                    </div>
                  </div>
                </template>

                <template v-else-if="item.kind === 'tool'">
                  <div class="subagent-tool" :class="{ warn: item.failed }" data-testid="subagent-tool">
                    <div class="subagent-tool-head">
                      <span class="tool-ico">⚙</span>
                      <b data-testid="subagent-tool-name">{{ toolLabel(item.name) }}</b>
                      <code v-if="toolArgsSummary(item)" class="subagent-tool-arg" data-testid="subagent-tool-args">{{ toolArgsSummary(item) }}</code>
                      <span v-if="!item.result" class="tag run">执行中…</span>
                      <span v-else-if="item.failed" class="tag fail">失败</span>
                      <span v-else class="tag best">成功</span>
                      <small v-if="eventTime(item.call || item.result)" class="subagent-time" data-testid="subagent-event-time">
                        {{ eventTime(item.call || item.result) }}
                      </small>
                      <button
                        type="button"
                        class="msg-action-btn subagent-tool-llm-info"
                        data-testid="subagent-llm-info"
                        aria-label="查看 LLM 请求"
                        title="查看这条消息对应的 LLM 请求"
                        @click="openEventLlmRequests(item.call || item.result)"
                      >ℹ</button>
                    </div>
                    <div v-if="item.result" class="subagent-tool-result">
                      <div v-if="item.output" class="subagent-tool-output-wrap">
                        <pre class="subagent-tool-pre" data-testid="subagent-tool-output">{{ outputShown(item) }}</pre>
                        <button
                          v-if="item.output.length > OUTPUT_CLIP"
                          type="button"
                          class="link small subagent-tool-toggle"
                          data-testid="subagent-tool-expand"
                          @click="toggleOutput(item)"
                        >{{ outputOpen(item) ? '收起' : '展开全部' }}</button>
                      </div>
                      <small v-else class="muted" data-testid="subagent-tool-output">（无输出）</small>
                    </div>
                  </div>
                </template>

                <template v-else-if="item.kind === 'status'">
                  <div class="subagent-line">
                    <small v-if="eventTime(item.ev)" class="subagent-time" data-testid="subagent-event-time">{{ eventTime(item.ev) }}</small>
                    <div class="subagent-status-line" data-testid="subagent-status-event">{{ item.text }}</div>
                  </div>
                </template>

                <template v-else-if="item.kind === 'error'">
                  <div class="subagent-line">
                    <small v-if="eventTime(item.ev)" class="subagent-time" data-testid="subagent-event-time">{{ eventTime(item.ev) }}</small>
                    <div class="failure-box subagent-alert" role="alert" data-testid="subagent-error-event">{{ item.text }}</div>
                    <div class="msg-actions">
                      <button
                        type="button"
                        class="msg-action-btn"
                        data-testid="subagent-llm-info"
                        aria-label="查看 LLM 请求"
                        title="查看这条消息对应的 LLM 请求"
                        @click="openEventLlmRequests(item.ev)"
                      >ℹ</button>
                    </div>
                  </div>
                </template>
              </div>
            </div>
          </div>
        </template>
      </div>
    </div>

    <LlmRequestDialog
      v-model="llmDialogOpen"
      :title="llmDialogTitle"
      :loading="llmDialogLoading"
      :error="llmDialogError"
      :requests="llmDialogRequests"
      :live="llmDialogLive"
      :empty-text="llmDialogEmptyText"
    />
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api, exportSubagent, getSubagentLlmRequests } from '../api/client'
import type { LlmRequestLog, LlmRequestsResult, Subagent, SubagentEvent, SubagentEventsResult } from '../api/types'
import { splitHighlight } from '../utils/chatSearch'
import { useChatSearch } from '../utils/useChatSearch'
import { downloadTextFile } from '../utils/download'
import { copyCodeFromClick } from '../utils/clipboard'
import { renderMarkdown } from '../utils/markdown'
import { useMessageCopy } from '../utils/useMessageCopy'
import { errText, fmtDateTime } from '../utils/format'
import { subagentModeLabel, subagentPermissionClass, subagentPermissionLabel, subagentStatusClass, subagentStatusLabel } from '../utils/subagent'
import { toolLabel } from '../utils/toolLabels'
import ReasoningBlock from './ReasoningBlock.vue'
import LlmRequestDialog from './LlmRequestDialog.vue'
import MessageBubble from './MessageBubble.vue'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    goalId: number | null
    subagentId: number | null
    /** 可选：列表/工具卡片已知的标题，详情加载前用于展示 */
    title?: string | null
  }>(),
  { title: null },
)

const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const POLL_MS = 2000
const LLM_POLL_MS = 1500
const OUTPUT_CLIP = 240
const { copyMessage, copyLabel } = useMessageCopy()

const subagent = ref<Subagent | null>(null)
const events = ref<SubagentEvent[]>([])
const loading = ref(false)
const loadError = ref('')
const stopping = ref(false)
const stopError = ref('')
/** 导出 Markdown 状态：导出中禁用按钮防重复点击，失败显示错误条且不影响时间线 */
const exporting = ref(false)
const exportError = ref('')
const outputOpenMap = ref<Record<string, boolean>>({})
const timelineRef = ref<HTMLElement | null>(null)
/** LLM 请求弹窗状态（复用 LlmRequestDialog） */
const llmDialogOpen = ref(false)
const llmDialogTitle = ref('LLM 请求')
const llmDialogLoading = ref(false)
const llmDialogError = ref('')
const llmDialogRequests = ref<LlmRequestLog[]>([])
const llmDialogLive = ref(false)
const llmDialogEmptyText = ref('')

let pollTimer: number | undefined
let loadSeq = 0
let lastSeq = 0
let exportEpoch = 0
let llmPollTimer: number | undefined
let llmDialogToken = 0
/** 当前弹窗的请求函数（已绑定打开时的子 Agent 与查询参数），null 表示空态 */
let llmQuery: (() => Promise<LlmRequestsResult>) | null = null
let llmDialogGid: number | null = null
let llmDialogSid: number | null = null

/* ---------- 状态 / 展示 ---------- */

const statusRaw = computed(() => String(subagent.value?.status || '').trim())
const isActive = computed(() => statusRaw.value === 'running' || statusRaw.value === 'interrupted')
const canStop = computed(() => !!subagent.value && isActive.value)
const canExport = computed(() => !!subagent.value && !!props.goalId && !!props.subagentId)
const exportTitle = computed(() =>
  exporting.value ? '正在导出子 Agent 记录…' : '导出子 Agent 记录为 Markdown',
)

const statusLabel = computed(() => subagentStatusLabel(statusRaw.value))

const statusClass = computed(() => subagentStatusClass(statusRaw.value))

const modeText = computed(() => subagentModeLabel(subagent.value?.mode))
// 权限标签：默认只读，协调者 spawn_subagent 传 writable=true 授权后才显示可写
const permissionText = computed(() => subagentPermissionLabel(subagent.value?.writable))
const permissionClass = computed(() => subagentPermissionClass(subagent.value?.writable))
const permissionTitle = computed(() =>
  subagent.value?.writable === true
    ? '协调者已授权写权限：可在训练环境允许范围内使用 write_file / edit_file / run_bash'
    : '只读研究助手：仅可调用只读工具，不能修改文件或调用 run_bash',
)

const headTitle = computed(() => {
  const t = String(subagent.value?.title || props.title || '').trim()
  if (t) return t
  const id = subagent.value?.id ?? props.subagentId
  return id ? `#${id}` : ''
})

const dialogTitle = computed(() => (headTitle.value ? `子 Agent · ${headTitle.value}` : '子 Agent'))

const objectiveText = computed(() => String(subagent.value?.objective || '').trim())
const summaryText = computed(() => String(subagent.value?.summary || '').trim())

const errorText = computed(() => {
  const e = String(subagent.value?.error || '').trim()
  if (e) return e
  if (statusRaw.value !== 'failed') return ''
  for (let i = events.value.length - 1; i >= 0; i--) {
    const ev = events.value[i]
    if (ev.type === 'error') {
      const t = evBody(ev).trim()
      if (t) return t
    }
  }
  return ''
})

const createdText = computed(() => fmtDateTime(subagent.value?.created_at))
const finishedText = computed(() => fmtDateTime(subagent.value?.finished_at))

function eventTime(ev?: SubagentEvent | null): string {
  if (!ev) return ''
  return fmtDateTime(ev.created_at || null)
}

/* ---------- 事件数据解析（兼容常见键名） ---------- */

function parseData(raw: any): Record<string, any> {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) return raw as Record<string, any>
  if (Array.isArray(raw)) return { items: raw }
  if (typeof raw === 'string') {
    const text = raw.trim()
    if (text) {
      try {
        const parsed = JSON.parse(text)
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return parsed as Record<string, any>
      } catch {
        /* 非 JSON 文本：原样放入 text */
      }
      return { text: raw }
    }
  }
  return {}
}

function valueText(v: any): string {
  if (v === null || v === undefined) return ''
  if (typeof v === 'string') return v
  if (typeof v === 'number' || typeof v === 'boolean') return String(v)
  try {
    return JSON.stringify(v, null, 2)
  } catch {
    return String(v)
  }
}

function pickString(...vals: any[]): string {
  for (const v of vals) {
    if (v === null || v === undefined) continue
    if (typeof v === 'string') {
      if (v.trim()) return v
    } else if (typeof v === 'number' || typeof v === 'boolean') {
      return String(v)
    } else {
      const t = valueText(v)
      if (t && t !== 'null') return t
    }
  }
  return ''
}

function evBody(ev: SubagentEvent): string {
  const d = ev.data && typeof ev.data === 'object' ? ev.data : {}
  if (ev.type === 'reasoning') return pickString(d.text, d.content, d.reasoning, d.thinking, d.delta)
  if (ev.type === 'error') return pickString(d.error, d.message, d.text, d.content, d.detail)
  if (ev.type === 'status') return pickString(d.text, d.content, d.message, d.status, d.state)
  if (ev.type === 'user') return pickString(d.text, d.content, d.message, d.prompt)
  return pickString(d.text, d.content, d.message, d.delta, d.output)
}

interface ToolCallInfo {
  id: string
  name: string
  args: Record<string, any>
}

interface ToolResultInfo {
  id: string
  name: string
  output: string
  failed: boolean
}

function toolCallInfo(ev: SubagentEvent): ToolCallInfo {
  const d = ev.data || {}
  const fn = d.function && typeof d.function === 'object' ? d.function : {}
  const name = pickString(d.name, d.tool, d.tool_name, fn.name) || '工具调用'
  const rawArgs = d.arguments ?? d.args ?? d.input ?? d.params ?? d.parameters ?? fn.arguments
  let args: Record<string, any> = {}
  if (typeof rawArgs === 'string') {
    try {
      const p = JSON.parse(rawArgs)
      if (p && typeof p === 'object' && !Array.isArray(p)) args = p as Record<string, any>
    } catch {
      /* 非 JSON 参数忽略 */
    }
  } else if (rawArgs && typeof rawArgs === 'object' && !Array.isArray(rawArgs)) {
    args = rawArgs as Record<string, any>
  }
  const id = pickString(d.id, d.call_id, d.tool_call_id, d.callId)
  return { id, name, args }
}

function toolResultInfo(ev: SubagentEvent): ToolResultInfo {
  const d = ev.data || {}
  const id = pickString(d.id, d.call_id, d.tool_call_id, d.callId)
  const name = pickString(d.name, d.tool, d.tool_name) || ''
  const output = valueText(d.output ?? d.result ?? d.content ?? d.text ?? d.message ?? d.error)
  const hasError = d.error !== undefined && d.error !== null && d.error !== '' && d.ok !== true
  const failed =
    d.ok === false ||
    d.success === false ||
    hasError ||
    String(d.status || '').toLowerCase() === 'error'
  return { id, name, output, failed }
}

function normalizeEvents(raw: any): SubagentEvent[] {
  if (!Array.isArray(raw)) return []
  return raw
    .map((e: any, i: number) => {
      const r = e || {}
      const seqNum = Number(r.seq)
      return {
        seq: Number.isFinite(seqNum) ? seqNum : i + 1,
        type: String(r.type || ''),
        data: parseData(r.data),
        created_at: r.created_at ?? null,
      } as SubagentEvent
    })
    .sort((a, b) => a.seq - b.seq)
}

function normalizeSubagent(raw: any, gid: number, sid: number): Subagent {
  const r = raw || {}
  const countRaw = Number(r.events_count)
  return {
    id: Number.isFinite(Number(r.id)) ? Number(r.id) : sid,
    goal_id: Number.isFinite(Number(r.goal_id)) ? Number(r.goal_id) : gid,
    title: String(r.title ?? ''),
    objective: String(r.objective ?? ''),
    mode: String(r.mode ?? ''),
    writable: r.writable === true,
    status: String(r.status ?? ''),
    summary: String(r.summary ?? ''),
    error: String(r.error ?? ''),
    created_at: String(r.created_at ?? ''),
    started_at: r.started_at ?? null,
    finished_at: r.finished_at ?? null,
    updated_at: r.updated_at ?? null,
    events_count: Number.isFinite(countRaw) ? countRaw : undefined,
    last_event_at: r.last_event_at ?? null,
  }
}

/* ---------- 时间线（tool_call + tool_result 按 id 合并） ---------- */

type TimelineItem =
  | { kind: 'user' | 'text' | 'reasoning' | 'status' | 'error'; key: string; ev: SubagentEvent; text: string }
  | {
      kind: 'tool'
      key: string
      name: string
      args: Record<string, any>
      call?: SubagentEvent
      result?: SubagentEvent
      output: string
      failed: boolean
    }

const timeline = computed<TimelineItem[]>(() => {
  const list = events.value
  const resultByCall = new Map<string, SubagentEvent>()
  const callIds = new Set<string>()
  for (const ev of list) {
    if (ev.type === 'tool_call') {
      const id = toolCallInfo(ev).id
      if (id) callIds.add(id)
    } else if (ev.type === 'tool_result') {
      const id = toolResultInfo(ev).id
      if (id && !resultByCall.has(id)) resultByCall.set(id, ev)
    }
  }
  const out: TimelineItem[] = []
  list.forEach((ev, i) => {
    const baseKey = `${ev.seq}-${i}`
    if (ev.type === 'tool_call') {
      const info = toolCallInfo(ev)
      const res = info.id ? resultByCall.get(info.id) : undefined
      const rinfo = res ? toolResultInfo(res) : null
      out.push({
        kind: 'tool',
        key: `tool-${info.id || baseKey}-${i}`,
        name: info.name,
        args: info.args,
        call: ev,
        result: res,
        output: rinfo?.output || '',
        failed: !!rinfo?.failed,
      })
    } else if (ev.type === 'tool_result') {
      const rinfo = toolResultInfo(ev)
      if (rinfo.id && callIds.has(rinfo.id)) return
      out.push({
        kind: 'tool',
        key: `tool-result-${rinfo.id || baseKey}-${i}`,
        name: rinfo.name || '工具调用',
        args: {},
        call: undefined,
        result: ev,
        output: rinfo.output,
        failed: rinfo.failed,
      })
    } else if (ev.type === 'reasoning') {
      const text = evBody(ev)
      if (!text.trim()) return
      out.push({ kind: 'reasoning', key: `ev-${baseKey}`, ev, text })
    } else if (ev.type === 'user' || ev.type === 'text') {
      const text = evBody(ev)
      if (!text.trim()) return
      out.push({ kind: ev.type, key: `ev-${baseKey}`, ev, text })
    } else if (ev.type === 'status') {
      out.push({ kind: 'status', key: `ev-${baseKey}`, ev, text: evBody(ev) })
    } else if (ev.type === 'error') {
      out.push({ kind: 'error', key: `ev-${baseKey}`, ev, text: evBody(ev) || '执行失败' })
    }
  })
  return out
})

function clip(text: string, max = 160): string {
  const s = String(text ?? '')
  return s.length > max ? s.slice(0, max) + '…' : s
}

function toolArgsSummary(item: { name: string; args: Record<string, any> }): string {
  const a = item.args || {}
  const name = item.name
  if (name === 'spawn_subagent') return clip(pickString(a.title, a.objective, a.prompt, a.task))
  if (name === 'get_subagent' || name === 'stop_subagent') {
    const id = pickString(a.subagent_id, a.id)
    return id ? `#${id}` : ''
  }
  if (name === 'run_bash') return clip(pickString(a.command, a.cmd))
  if (name === 'read_file' || name === 'write_file' || name === 'edit_file' || name === 'list_files') {
    return clip(pickString(a.path, a.file))
  }
  const keys = Object.keys(a)
  if (!keys.length) return ''
  const preferred = pickString(a.subagent_id, a.goal_id, a.command, a.path, a.query, a.id)
  if (preferred) return clip(preferred)
  try {
    return clip(JSON.stringify(a))
  } catch {
    return ''
  }
}

function outputOpen(item: { key: string; result?: SubagentEvent; failed: boolean }): boolean {
  const explicit = outputOpenMap.value[item.key]
  if (typeof explicit === 'boolean') return explicit
  return item.failed
}

function outputShown(item: { key: string; output: string; result?: SubagentEvent; failed: boolean }): string {
  if (outputOpen(item) || item.output.length <= OUTPUT_CLIP) return item.output
  return item.output.slice(0, OUTPUT_CLIP) + '…'
}

function toggleOutput(item: { key: string; failed: boolean; output: string }) {
  const current = outputOpen({ key: item.key, failed: item.failed })
  outputOpenMap.value = { ...outputOpenMap.value, [item.key]: !current }
}

function renderMd(text: string): string {
  return renderMarkdown(text || '')
}

function lastEventLabel(type: string): string {
  if (type === 'user') return '接收任务'
  if (type === 'text') return '输出文本'
  if (type === 'reasoning') return '思考中'
  if (type === 'tool') return '调用工具'
  if (type === 'status') return '状态更新'
  if (type === 'error') return '出错'
  return '处理中'
}

const currentStep = computed(() => {
  const items = timeline.value
  for (let i = items.length - 1; i >= 0; i--) {
    const it = items[i]
    if (it.kind === 'tool' && !it.result) return `调用工具「${toolLabel(it.name)}」`
  }
  const last = items[items.length - 1]
  if (!last) return '等待开始'
  if (last.kind === 'tool') return `调用工具「${toolLabel(last.name)}」`
  return lastEventLabel(last.kind)
})

const progressText = computed(() => `已产生 ${events.value.length} 条事件 · 当前步骤：${currentStep.value}`)

/* ---------- 时间线内搜索 ---------- */

type TimelineSearchMessage = { content?: string; title?: string; tools?: any[] }

function safeToolLabel(name: string): string {
  if (!name) return ''
  try {
    return toolLabel(name) || name
  } catch {
    return name
  }
}

/** 每个时间线条目转成一条可搜索的合成“消息”，保证匹配下标等于时间线下标 */
function timelineSearchItem(item: TimelineItem): TimelineSearchMessage {
  if (!item || typeof item !== 'object') return { content: '' }
  if (item.kind === 'tool') {
    let output: any = item.output ?? ''
    if (output !== null && output !== undefined && typeof output === 'object') {
      try {
        output = JSON.stringify(output, null, 2)
      } catch {
        output = String(output)
      }
    }
    const failed = !!item.failed
    return {
      content: failed ? '执行失败 失败' : '',
      title: item.name || '',
      tools: [
        {
          name: item.name || '',
          label: safeToolLabel(item.name || ''),
          args: item.args && typeof item.args === 'object' ? item.args : {},
          output,
        },
      ],
    }
  }
  const text = typeof (item as any).text === 'string' ? (item as any).text : ''
  // 兼容可能携带压缩摘要的时间线条目
  const extra = typeof (item as any).summary === 'string' ? (item as any).summary : ''
  return { content: [text, extra].filter(Boolean).join('\n') }
}

const searchItems = computed<TimelineSearchMessage[]>(() => timeline.value.map(timelineSearchItem))

/** 滚动到当前匹配条目；若条目内有折叠的 <details>，顺带展开 */
function scrollToSearchMatch(index: number) {
  const root = timelineRef.value
  if (!root) return
  let el: Element | null = null
  try {
    el = root.querySelector(`[data-subagent-index="${Number(index)}"]`)
  } catch {
    el = null
  }
  if (!el) return
  const target = el as HTMLElement
  if (typeof target.scrollIntoView === 'function') {
    try {
      target.scrollIntoView({ block: 'center', behavior: 'smooth' })
    } catch {
      /* 忽略滚动异常 */
    }
  }
  try {
    const detailsList = target.querySelectorAll('details')
    detailsList.forEach((d) => {
      const details = d as HTMLDetailsElement
      if (!details.open) details.open = true
    })
  } catch {
    /* 忽略展开异常 */
  }
}

const {
  input: searchInput,
  query: searchQuery,
  matches: searchMatches,
  currentIndex: searchCurrentIndex,
  currentMessageIndex: searchCurrentMessageIndex,
  matchedIndexes: searchMatchedIndexes,
  countText: searchCountText,
  apply: applySearch,
  step: stepSearch,
  jump: jumpSearch,
  clear: clearSearch,
} = useChatSearch(searchItems, scrollToSearchMatch)

function searchKindLabel(item: TimelineItem | undefined): string {
  if (!item) return ''
  switch (item.kind) {
    case 'user':
      return '我'
    case 'text':
      return '子 Agent'
    case 'reasoning':
      return '思考'
    case 'tool':
      return `工具·${item.name || '未命名工具'}`
    case 'error':
      return '错误'
    case 'status':
      return '状态'
    default:
      return ''
  }
}

/* ---------- 加载 / 轮询 / 竞态保护 ---------- */

function stopPolling() {
  if (pollTimer !== undefined) {
    window.clearTimeout(pollTimer)
    pollTimer = undefined
  }
}

function isCurrent(gid: number, sid: number): boolean {
  return props.modelValue && props.goalId === gid && props.subagentId === sid
}

function schedulePoll() {
  stopPolling()
  const gid = props.goalId
  const sid = props.subagentId
  if (!props.modelValue || !gid || !sid || !isActive.value) return
  pollTimer = window.setTimeout(() => {
    pollTimer = undefined
    if (isCurrent(gid, sid)) void pollOnce(gid, sid)
  }, POLL_MS)
}

function applyEventsResult(res: any) {
  const cur = subagent.value
  if (!cur) return
  const next: Subagent = { ...cur }
  const st = typeof res?.status === 'string' ? res.status.trim() : ''
  if (st) next.status = st
  if (typeof res?.summary === 'string') next.summary = res.summary
  if (typeof res?.error === 'string' && res.error.trim()) next.error = res.error
  next.events_count = Math.max(Number(next.events_count) || 0, events.value.length)
  subagent.value = next
}

function resetState() {
  stopPolling()
  loadSeq += 1
  subagent.value = null
  events.value = []
  loading.value = false
  loadError.value = ''
  stopping.value = false
  stopError.value = ''
  exportEpoch += 1
  exporting.value = false
  exportError.value = ''
  outputOpenMap.value = {}
  // 关闭 / 切换子 Agent 时关闭 LLM 请求弹窗并清除其轮询
  clearLlmPollTimer()
  llmDialogToken += 1
  llmDialogOpen.value = false
  llmDialogLive.value = false
  llmDialogLoading.value = false
  llmDialogRequests.value = []
  llmDialogError.value = ''
  llmQuery = null
  llmDialogGid = null
  llmDialogSid = null
  // 关闭 / 切换子 Agent 时清空搜索，避免旧查询带到新子 Agent
  clearSearch()
  lastSeq = 0
}

async function loadInitial() {
  const gid = props.goalId
  const sid = props.subagentId
  if (!props.modelValue || !gid || !sid) return
  const seq = ++loadSeq
  loadError.value = ''
  exportError.value = ''
  loading.value = true
  stopPolling()
  try {
    const [detail, evRes] = await Promise.all([
      api.get<Subagent>(`/goals/${gid}/subagents/${sid}`),
      api.get<SubagentEventsResult>(`/goals/${gid}/subagents/${sid}/events?after_seq=0`),
    ])
    if (seq !== loadSeq) return
    if (!isCurrent(gid, sid)) return
    const list = normalizeEvents((evRes as any)?.items)
    subagent.value = normalizeSubagent(detail, gid, sid)
    events.value = list
    lastSeq = list.length ? Math.max(...list.map((e) => e.seq)) : 0
    applyEventsResult(evRes)
    loadError.value = ''
    schedulePoll()
  } catch (e) {
    if (seq !== loadSeq) return
    if (!isCurrent(gid, sid)) return
    loadError.value = errText(e)
    stopPolling()
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function pollOnce(gid: number, sid: number) {
  const seq = loadSeq
  try {
    const res = await api.get<SubagentEventsResult>(
      `/goals/${gid}/subagents/${sid}/events?after_seq=${lastSeq}`,
    )
    if (seq !== loadSeq) return
    if (!isCurrent(gid, sid)) return
    const incoming = normalizeEvents((res as any)?.items).filter((e) => e.seq > lastSeq)
    if (incoming.length) {
      events.value = [...events.value, ...incoming].sort((a, b) => a.seq - b.seq)
      lastSeq = Math.max(lastSeq, ...incoming.map((e) => e.seq))
    }
    loadError.value = ''
    applyEventsResult(res)
    if (isActive.value) schedulePoll()
    else stopPolling()
  } catch (e) {
    if (seq !== loadSeq) return
    if (!isCurrent(gid, sid)) return
    loadError.value = errText(e)
    stopPolling()
  }
}

function reload() {
  if (!props.modelValue || !props.goalId || !props.subagentId) return
  void loadInitial()
}

async function stop() {
  const gid = props.goalId
  const sid = props.subagentId
  if (!gid || !sid || stopping.value || !isActive.value) return
  stopping.value = true
  stopError.value = ''
  try {
    const res = await api.post<Subagent>(`/goals/${gid}/subagents/${sid}/stop`, {})
    if (props.goalId !== gid || props.subagentId !== sid) return
    if (res && typeof res === 'object') {
      const cur = subagent.value
      subagent.value = normalizeSubagent({ ...(cur || {}), ...res }, gid, sid)
    } else if (subagent.value) {
      subagent.value = { ...subagent.value, status: 'stopped' }
    }
    stopPolling()
    if (isActive.value) schedulePoll()
  } catch (e) {
    if (props.goalId !== gid || props.subagentId !== sid) return
    stopError.value = errText(e)
  } finally {
    stopping.value = false
  }
}

/* ---------- 消息对应的 LLM 请求弹窗（实时轮询） ---------- */

function clearLlmPollTimer() {
  if (llmPollTimer !== undefined) {
    window.clearTimeout(llmPollTimer)
    llmPollTimer = undefined
  }
}

function llmRequestsRunning(list: LlmRequestLog[]): boolean {
  return list.some((r) => !!r && String(r.status || '') === 'running')
}

/** 打开弹窗并加载指定查询的请求记录；query 为 null 时直接显示空态 */
function openLlmDialog(
  title: string,
  query: { messageId?: number; latest?: boolean } | null,
  emptyText = '',
) {
  clearLlmPollTimer()
  llmDialogToken += 1
  const token = llmDialogToken
  const gid = props.goalId
  const sid = props.subagentId
  llmDialogOpen.value = true
  llmDialogTitle.value = title
  llmDialogError.value = ''
  llmDialogRequests.value = []
  llmDialogEmptyText.value = emptyText
  if (!gid || !sid || !query) {
    llmQuery = null
    llmDialogGid = null
    llmDialogSid = null
    llmDialogLoading.value = false
    llmDialogLive.value = false
    return
  }
  llmDialogGid = gid
  llmDialogSid = sid
  llmQuery = () => getSubagentLlmRequests(gid, sid, query)
  llmDialogLoading.value = true
  llmDialogLive.value = isActive.value
  void fetchLlmRequests(token, false)
}

function llmContextCurrent(token: number): boolean {
  if (token !== llmDialogToken || !llmDialogOpen.value) return false
  return props.goalId === llmDialogGid && props.subagentId === llmDialogSid
}

/** 仍在运行 / 有请求进行中时安排下一次轮询；返回后不再刷新时停止并熄灭实时提示 */
function scheduleLlmPoll(token: number, resActive: boolean, running: boolean) {
  clearLlmPollTimer()
  if (!llmContextCurrent(token) || !llmQuery) return
  if (!(resActive || running || isActive.value)) {
    llmDialogLive.value = false
    return
  }
  llmPollTimer = window.setTimeout(() => {
    llmPollTimer = undefined
    if (!llmContextCurrent(token)) return
    void fetchLlmRequests(token, true)
  }, LLM_POLL_MS)
}

async function fetchLlmRequests(token: number, isPoll: boolean) {
  const query = llmQuery
  if (!query) return
  if (!isPoll) {
    llmDialogLoading.value = true
    llmDialogError.value = ''
  }
  try {
    const res = await query()
    if (!llmContextCurrent(token)) return
    const list = Array.isArray(res?.requests) ? res.requests : []
    llmDialogRequests.value = list
    llmDialogError.value = ''
    llmDialogLoading.value = false
    const running = llmRequestsRunning(list)
    const resActive = !!res?.active
    llmDialogLive.value = resActive || running || isActive.value
    scheduleLlmPoll(token, resActive, running)
  } catch (e) {
    if (!llmContextCurrent(token)) return
    if (!isPoll) {
      llmDialogError.value = errText(e)
      llmDialogLoading.value = false
      llmDialogLive.value = false
      return
    }
    // 轮询失败：保留已有记录；仍在运行中则继续重试，否则停止
    if (llmDialogLive.value && (isActive.value || llmRequestsRunning(llmDialogRequests.value))) {
      scheduleLlmPoll(token, false, true)
    } else {
      llmDialogLive.value = false
    }
  }
}

function hasEventSeq(ev?: SubagentEvent | null): boolean {
  if (!ev) return false
  const seq = Number(ev.seq)
  return Number.isFinite(seq) && seq > 0
}

/** 打开某条事件对应的 LLM 请求：有 seq 按 seq 查询；无 seq 时运行中查最近一轮，否则空态 */
function openEventLlmRequests(ev?: SubagentEvent | null) {
  if (!props.goalId || !props.subagentId) return
  if (!hasEventSeq(ev)) {
    const title = '子 Agent · 当前请求的 LLM 请求'
    if (isActive.value) openLlmDialog(title, { latest: true })
    else openLlmDialog(title, null, '这条消息尚未保存，暂无对应的 LLM 请求记录')
    return
  }
  const seq = Number(ev!.seq)
  openLlmDialog(`子 Agent · 第 ${seq} 步的 LLM 请求`, { messageId: seq })
}

/** 运行中提示条上的“查看本次请求”：查询最近一轮 / 运行中的请求 */
function openLatestLlmRequests() {
  if (!props.goalId || !props.subagentId) return
  openLlmDialog('子 Agent · 本轮 LLM 请求', { latest: true })
}

// 关闭弹窗：清除轮询与在飞响应令牌，停止实时更新
watch(llmDialogOpen, (open) => {
  if (open) return
  clearLlmPollTimer()
  llmDialogToken += 1
  llmDialogLive.value = false
  llmDialogLoading.value = false
  llmQuery = null
  llmDialogGid = null
  llmDialogSid = null
})

/* ---------- 导出 Markdown ---------- */

/** 导出子 Agent 执行记录为 Markdown：下载文件并提示，不修改时间线/轮询状态 */
async function exportMarkdown() {
  const gid = props.goalId
  const sid = props.subagentId
  if (!gid || !sid || exporting.value || !canExport.value) return
  const epoch = exportEpoch
  exporting.value = true
  exportError.value = ''
  const stale = () => epoch !== exportEpoch || props.goalId !== gid || props.subagentId !== sid
  try {
    const res = await exportSubagent(gid, sid)
    if (stale()) return
    if (!res || typeof res.content !== 'string' || !res.content.trim()) throw new Error('导出结果为空')
    downloadTextFile(res.filename || 'subagent-export.md', res.content)
    const { ElMessage } = await import('element-plus/es/components/message/index')
    if (stale()) return
    ElMessage.success('已导出对话')
  } catch (e) {
    if (stale()) return
    exportError.value = errText(e) || '导出失败，请稍后重试'
  } finally {
    if (epoch === exportEpoch) exporting.value = false
  }
}

watch(
  () => [props.modelValue, props.goalId, props.subagentId] as const,
  ([open, gid, sid]) => {
    if (!open || !gid || !sid) {
      resetState()
      return
    }
    resetState()
    void loadInitial()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  stopPolling()
  clearLlmPollTimer()
  llmDialogToken += 1
  loadSeq += 1
  exportEpoch += 1
})
</script>

<style scoped>
:global(.subagent-dialog-wrap) {
  height: 90vh;
  max-height: 90vh;
  margin-top: 5vh !important;
  margin-bottom: 0 !important;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
:global(.subagent-dialog-wrap .el-dialog__header) {
  flex: 0 0 auto;
}
:global(.subagent-dialog-wrap .el-dialog__body) {
  flex: 1 1 auto;
  min-height: 0;
  padding: 0 16px 12px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}
.subagent-dialog {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  height: 100%;
  min-height: 0;
}
.subagent-head {
  flex: 0 0 auto;
  margin-bottom: 8px;
}
.subagent-meta {
  gap: 6px 10px;
  flex-wrap: wrap;
  align-items: center;
}
.subagent-title {
  font-size: 15px;
  color: #1c2f4a;
  overflow-wrap: anywhere;
}
.subagent-tag {
  display: inline-flex;
  align-items: center;
  padding: 0 8px;
  border-radius: 999px;
  border: 1px solid #d9e2ee;
  background: #eef2f8;
  color: #52657d;
  font-size: 11.5px;
  line-height: 1.75;
  white-space: nowrap;
}
.subagent-mode {
  border-color: #d6c9fb;
  background: #f1ecff;
  color: #5738b8;
}
.subagent-perm-readonly {
  border-color: #d9e2ee;
  background: #eef2f8;
  color: #52657d;
}
.subagent-perm-writable {
  border-color: #f0c98a;
  background: #fff3d6;
  color: #8a5a00;
}
.subagent-status-running {
  border-color: #c9dcff;
  background: #e3edff;
  color: #2455cc;
}
.subagent-status-interrupted {
  border-color: #f0d49a;
  background: #fff3d6;
  color: #8a5a00;
}
.subagent-status-done {
  border-color: #bfe8d8;
  background: #e3f6ec;
  color: #0b7a58;
}
.subagent-status-failed {
  border-color: #f3c9c4;
  background: #ffe9e7;
  color: #b0322c;
}
.subagent-status-stopped {
  border-color: #d9e2ee;
  background: #eef2f8;
  color: #52657d;
}
.subagent-export-btn {
  margin-inline-start: auto;
}
.subagent-export-btn + .subagent-stop-btn {
  margin-inline-start: 0;
}
.subagent-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
}
.subagent-info {
  flex: 0 0 auto;
  padding: 7px 10px;
  border: 1px solid #e2e9f4;
  border-radius: 10px;
  background: #fbfdff;
  font-size: 12.5px;
  color: #33475f;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.subagent-info-label {
  display: block;
  color: #6b7c93;
  font-size: 11.5px;
  margin-bottom: 2px;
}
.subagent-objective-text {
  white-space: pre-wrap;
}
.subagent-summary {
  border-color: #c9dcff;
  background: #f4f8ff;
}
.subagent-summary.highlight {
  border-color: #bfe8d8;
  background: #f1fbf6;
}
.subagent-summary.highlight .subagent-info-label {
  color: #0b7a58;
  font-weight: 600;
}
.subagent-summary-text {
  white-space: pre-wrap;
}
.subagent-alert {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.subagent-load-error {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.subagent-timeline-wrap {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.subagent-timeline {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 12px 12px 4px;
  border: 1px solid #e2e9f4;
  border-radius: 12px;
  background: linear-gradient(180deg, #f8faff, #f5f8fd);
  box-sizing: border-box;
}
.subagent-event {
  margin-bottom: 8px;
}
.subagent-time {
  font-size: 11.5px;
  color: #7e8ea3;
  white-space: nowrap;
}
.subagent-reasoning {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.subagent-tool {
  border: 1px solid #d8e4fb;
  background: #f3f7ff;
  border-radius: 10px;
  padding: 8px 11px;
  font-size: 12px;
  color: #2c4670;
  box-sizing: border-box;
}
.subagent-tool.warn {
  background: #fff7e8;
  border-color: #f3dcb4;
  color: #8a5a00;
}
.subagent-tool-head {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.subagent-tool-head .tool-ico {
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
.subagent-tool.warn .tool-ico {
  background: #ffe9c2;
  color: #a06400;
}
.subagent-tool-arg {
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
.subagent-tool-result {
  margin-top: 6px;
}
.subagent-tool-output-wrap {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}
.subagent-tool-pre {
  margin: 0;
  width: 100%;
  box-sizing: border-box;
  max-height: 260px;
  overflow: auto;
  background: #ffffff;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  padding: 7px 9px;
  font-size: 11.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
  color: #33475f;
}
.subagent-tool-toggle {
  font-size: 11.5px;
}
.subagent-line {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.subagent-status-line {
  font-size: 12px;
  color: #52657d;
  padding: 4px 9px;
  border-left: 3px solid #b9c8dc;
  background: #f4f7fb;
  border-radius: 6px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.subagent-event .msg :deep(.bubble) {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
/* ---------- 时间线内搜索 ---------- */
.subagent-search {
  flex: 0 0 auto;
  margin-bottom: 6px;
}
.chat-search-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.chat-search-input {
  flex: 1 1 180px;
  min-width: 0;
  max-width: 320px;
  padding: 4px 9px;
  border: 1px solid #d9e2ee;
  border-radius: 8px;
  font: inherit;
  font-size: 12.5px;
  background: #fff;
}
.chat-search-input:focus {
  outline: none;
  border-color: #8fb0e6;
  box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12);
}
.chat-search-count {
  font-size: 12px;
  color: #52657d;
  white-space: nowrap;
}
.chat-search-results {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  max-height: 150px;
  overflow-y: auto;
  border: 1px solid #e2e9f4;
  border-radius: 10px;
  background: #fbfdff;
}
.chat-search-results li + li {
  border-top: 1px solid #eef3f9;
}
.chat-search-results li.active {
  background: #f1f6ff;
}
.chat-search-result {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
  width: 100%;
  padding: 5px 9px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  color: #33475f;
}
.chat-search-result-meta {
  flex: none;
  color: #6b7c93;
  font-size: 11.5px;
}
.chat-search-snippet {
  min-width: 0;
  overflow-wrap: anywhere;
}
.chat-search-mark {
  background: #ffe58f;
  color: inherit;
  padding: 0 1px;
  border-radius: 2px;
}
.subagent-event.subagent-search-hit {
  box-shadow: inset 3px 0 0 #f0c040;
  border-radius: 8px;
  outline: 1px solid rgba(240, 192, 64, 0.35);
  outline-offset: 2px;
}
.subagent-event.subagent-search-current {
  box-shadow: inset 3px 0 0 #3d6bea;
  outline: 1px solid rgba(61, 107, 234, 0.45);
  outline-offset: 2px;
  background: #f5f9ff;
  border-radius: 8px;
}
/* ---------- 消息操作（查看该轮 LLM 请求） ---------- */
.msg-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 3px;
  min-height: 20px;
}
.msg.me .msg-actions {
  justify-content: flex-end;
}
.msg-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  padding: 1px 5px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #9aa7b8;
  font-size: 12px;
  line-height: 1.6;
  cursor: pointer;
  transition: color .15s, background .15s;
}
.msg-action-btn:hover:not(:disabled) {
  color: #2455cc;
  background: #eef4ff;
}
.msg-action-btn:disabled {
  opacity: .5;
  cursor: default;
}
.subagent-reasoning-actions {
  margin-top: 0;
  min-height: 0;
}
.subagent-tool-llm-info {
  margin-inline-start: auto;
}
.streaming-llm-info {
  margin-inline-start: 8px;
  font-size: 11.5px;
  color: #32588c;
  background: #f3f7ff;
}
.subagent-progress-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
}
</style>
