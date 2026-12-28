<template>
  <aside class="bypass-sidebar" data-testid="goal-chat-bypass-panel" aria-label="旁路提问">
    <header class="bypass-head">
      <div class="bypass-head-text">
        <b>旁路提问</b>
        <small data-testid="goal-chat-bypass-anchor">
          上下文截至{{ anchorRoleLabel }}第 {{ anchor.index !== undefined ? anchor.index + 1 : '?' }} 条消息（{{ fmtDateTime(anchorTime) || '时间未知' }}），不包含之后的主对话
        </small>
      </div>
      <button
        type="button"
        class="small bypass-close"
        data-testid="goal-chat-bypass-close"
        aria-label="关闭旁路提问"
        title="关闭"
        @click="emit('close')"
      >关闭</button>
    </header>

    <div class="bypass-anchor-preview" :title="anchorFullText">
      <span class="bypass-anchor-role">{{ anchorRoleLabel }}</span>
      <span class="bypass-anchor-text" data-testid="goal-chat-bypass-anchor-content">{{ anchorFullText || '（无文字内容）' }}</span>
    </div>

    <div class="bypass-context-line" data-testid="goal-chat-bypass-context">
      <span v-if="thread && !contextMeter" data-testid="goal-chat-bypass-context-summary">共 {{ contextHistoryCount }} 条主对话历史作为上下文</span>
      <span v-else-if="loading">正在加载旁路会话…</span>
      <span v-else-if="!contextMeter">将使用截至这条消息的主对话历史作为上下文（共 {{ anchor.index !== undefined ? anchor.index + 1 : '?' }} 条）</span>
      <span v-if="contextNote" class="bypass-context-note" data-testid="goal-chat-bypass-context-note">{{ contextNote }}</span>
    </div>

    <div
      v-if="contextMeter"
      class="bypass-context-meter"
      :class="'level-' + contextMeter.level"
      data-testid="goal-chat-bypass-context-meter"
      role="img"
      :aria-label="contextMeter.aria"
      :title="contextMeter.title"
    >
      <div class="bypass-context-meter-head">
        <span class="bypass-context-meter-title">上下文占用</span>
        <span class="bypass-context-meter-summary" data-testid="goal-chat-bypass-context-summary">
          <template v-if="contextMeter.limit > 0">已用 {{ contextMeter.used }} / {{ contextMeter.limit }} tokens（<b>{{ contextMeter.percentLabel }}%</b>）</template>
          <template v-else>已用 {{ contextMeter.used }} tokens</template>
          <template v-if="contextMeter.included !== null">，本次送入 {{ contextMeter.included }} 条主对话历史</template>
        </span>
        <span class="bypass-context-meter-trunc" data-testid="goal-chat-bypass-context-truncated" :class="{ active: contextMeter.truncated }">
          {{ contextMeter.truncated ? `已省略较早 ${contextMeter.dropped} 条` : '未省略上下文' }}
        </span>
      </div>
      <div
        class="bypass-context-meter-bar"
        :class="{ 'no-limit': !(contextMeter.limit > 0) }"
        role="progressbar"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-valuenow="contextMeter.percentLabel"
      >
        <span class="bypass-context-meter-fill" :style="{ width: contextMeter.barWidth + '%' }" />
      </div>
    </div>

    <div ref="listRef" class="bypass-messages" data-testid="goal-chat-bypass-messages">
      <div v-if="!messages.length && !loading" class="bypass-empty">
        基于截至这条消息的上下文单独提问；这里的问答不会写入主对话，也不会影响主对话上下文。
      </div>
      <div
        v-for="(m, i) in messages"
        :key="m.id ?? 'local-' + i"
        class="bypass-msg"
        :class="{ me: m.role === 'user', assistant: m.role === 'assistant' }"
        :data-testid="m.role === 'user' ? 'goal-chat-bypass-msg-user' : 'goal-chat-bypass-msg-assistant'"
        :data-message-id="m.id ?? undefined"
      >
        <div class="bypass-msg-head">
          <span>{{ m.role === 'user' ? '我' : '协调者' }}</span>
          <span v-if="m.status === 'running'" class="bypass-chip">生成中…</span>
          <span v-else-if="m.status === 'stopped'" class="bypass-chip stopped">已停止</span>
          <time v-if="m.created_at">{{ fmtDateTime(m.created_at) }}</time>
          <span v-if="m.role === 'assistant' && msgContextLabel(m)" class="bypass-msg-context" data-testid="goal-chat-bypass-msg-context">{{ msgContextLabel(m) }}</span>
        </div>
        <template v-if="m.role === 'assistant'">
          <ReasoningBlock v-if="m.reasoning" :text="m.reasoning" :time="m.created_at" />
          <MessageBubble v-if="m.content" :html="renderMd(m.content)" />
          <div v-if="m.status === 'running' && !m.content" class="bypass-waiting">思考中…</div>
          <div v-if="m.status === 'error'" class="failure-box" role="alert">{{ m.error || '本轮回答失败' }}</div>
          <div v-if="msgContextTruncated(m)" class="bypass-trunc-note" data-testid="goal-chat-bypass-msg-truncated">{{ msgTruncNote(m) }}</div>
          <div v-if="m.content" class="bypass-actions">
            <button type="button" class="small" @click="copy(m)">{{ copiedId === (m.id ?? i) ? '已复制' : '复制' }}</button>
          </div>
        </template>
        <template v-else>
          <div class="bubble bypass-user-bubble">{{ m.content }}</div>
          <ChatAttachmentChips
            v-if="m.attachments && m.attachments.length"
            class="bypass-msg-attachments"
            :attachments="m.attachments"
            chip-test-id="bypass-attachment-chip"
          />
        </template>
      </div>
      <div v-if="error" class="failure-box" role="alert" data-testid="goal-chat-bypass-error">{{ error }}</div>
    </div>

    <div class="bypass-composer">
      <div
        class="composer-attach-zone"
        :class="{ dragging: attachDragging }"
        data-testid="goal-chat-bypass-dropzone"
        @dragover.prevent="onAttachDragOver"
        @dragleave.prevent="onAttachDragLeave"
        @drop.prevent="onAttachDrop"
      >
        <ChatAttachmentChips
          v-if="attachUploading || pendingAttachList.length"
          class="composer-attachments"
          :attachments="pendingAttachList"
          removable
          chip-test-id="goal-chat-bypass-attachment-chip"
          @remove="removePendingAttachment"
        />
        <small v-if="attachUploading" class="attach-uploading" data-testid="goal-chat-bypass-attachment-uploading">附件上传中…</small>
      </div>
      <div class="bypass-composer-input-row">
        <label class="attach-btn" data-testid="goal-chat-bypass-attach" aria-label="添加附件" title="添加附件（图片 / 文本 / 代码，≤10MB）">
          <span aria-hidden="true">📎</span>
          <input
            ref="attachInputRef"
            type="file"
            multiple
            class="attach-input"
            data-testid="goal-chat-bypass-attach-input"
            :accept="attachAccept"
            @change="onAttachFileChange"
          />
        </label>
        <div class="bypass-composer-input-wrap">
          <textarea
            v-model="input"
            rows="2"
            data-testid="goal-chat-bypass-input"
            :disabled="sending"
            placeholder="基于这条消息之前的主对话提问…（Ctrl+Enter 发送）"
            @keydown.ctrl.enter.prevent="send"
            @keydown.meta.enter.prevent="send"
            @paste="onBypassPaste"
          />
          <div class="bypass-composer-actions">
            <button
              v-if="sending"
              type="button"
              class="small danger"
              data-testid="goal-chat-bypass-stop"
              @click="stop"
            >停止</button>
            <button
              type="button"
              class="small"
              data-testid="goal-chat-bypass-send"
              :disabled="sending || (!input.trim() && !pendingAttachList.length)"
              @click="send"
            >{{ sending ? '生成中…' : '发送' }}</button>
          </div>
        </div>
      </div>
    </div>
  </aside>
</template>
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, streamRequest } from '../api/client'
import type { ChatAttachment } from '../api/types'
import MessageBubble from './MessageBubble.vue'
import ReasoningBlock from './ReasoningBlock.vue'
import ChatAttachmentChips from './ChatAttachmentChips.vue'
import { renderMarkdown } from '../utils/markdown'
import { errText, fmtDateTime } from '../utils/format'
import { usePolling } from '../utils/usePolling'
import { CHAT_ATTACHMENT_ACCEPT, useChatAttachments } from '../utils/useChatAttachments'

/** 旁路消息上下文信息（旧后端只有 context_tokens / context_truncated；新后端为 context 对象） */
interface BypassMsgContext {
  tokens?: number
  limit?: number
  percent?: number
  messages?: number
  included_messages?: number
  dropped_messages?: number
  truncated?: boolean
}

interface BypassMessage {
  id: number | null
  role: 'user' | 'assistant'
  content: string
  reasoning?: string
  segments?: { type: string; text?: string; created_at?: string }[]
  status?: string
  pending?: boolean
  error?: string
  context_tokens?: number | null
  context_truncated?: boolean
  context?: BypassMsgContext | null
  attachments?: ChatAttachment[] | null
  created_at?: string
  finished_at?: string
}

/** 上下文占用（旁路会话使用的主对话上下文窗口） */
interface BypassContextUsage {
  context_tokens?: number
  tokens?: number
  limit?: number
  context_messages?: number
  included_messages?: number
  dropped_messages?: number
  truncated?: boolean
  percent?: number
}

interface BypassAnchor {
  id: number
  role: string
  content: string
  created_at?: string
  index?: number
}

interface BypassThread {
  id: number
  anchor_message_id: number
  context_message_count?: number
  context_usage?: BypassContextUsage | null
  anchor_message?: { id?: number; role?: string; content?: string; created_at?: string } | null
  generating?: boolean
  message_count?: number
}

interface BypassSnapshot {
  thread?: BypassThread | null
  messages?: BypassMessage[]
  session_id?: number | null
}

type ContextMeterInfo = {
  used: number
  limit: number
  percent: number
  percentLabel: number
  barWidth: number
  level: 'ok' | 'warn' | 'critical'
  truncated: boolean
  dropped: number
  included: number | null
  aria: string
  title: string
}

const props = defineProps<{
  goalId: number
  sessionId?: number | null
  anchor: BypassAnchor
}>()
const emit = defineEmits<{ (e: 'close'): void }>()

const messages = ref<BypassMessage[]>([])
const thread = ref<BypassThread | null>(null)
const loading = ref(false)
const sending = ref(false)
const error = ref('')
const input = ref('')
const contextNote = ref('')
/** 最近一次上下文占用（来自 thread.context_usage，或 SSE done/stopped 的 usage / message.context 兜底） */
const latestUsage = ref<BypassContextUsage | null>(null)
const copiedId = ref<number | string | null>(null)
const listRef = ref<HTMLElement | null>(null)
const attachInputRef = ref<HTMLInputElement | null>(null)

/* ---------- 附件：与主协调者对话（CoordinatorChatPanel）一致的选文件 / 粘贴 / 拖拽 → 上传 → chips ---------- */

const attachAccept = CHAT_ATTACHMENT_ACCEPT
const {
  pending: pendingAttachments,
  uploading: attachUploading,
  dragging: attachDragging,
  attachmentIds: pendingAttachmentIds,
  removeAttachment: removePendingAttachment,
  clear: clearPendingAttachments,
  onFileChange: onAttachFileChange,
  onPaste: onAttachPaste,
  onDragOver: onAttachDragOver,
  onDragLeave: onAttachDragLeave,
  onDrop: onAttachDrop,
} = useChatAttachments()
const pendingAttachList = computed<ChatAttachment[]>(() => pendingAttachments.value)

function onBypassPaste(e: ClipboardEvent) {
  if (onAttachPaste(e)) e.preventDefault()
}

let abort: AbortController | null = null
let unmounted = false
/** 答复生成中每 1.5s 拉一次会话；拿到非生成状态后自动停止 */
const poll = usePolling(
  async () => {
    if (unmounted) return
    await reloadThread()
    if (!(thread.value?.generating && !sending.value)) poll.stop()
  },
  { interval: 1500, immediate: false },
)

const anchorRoleLabel = computed(() => (props.anchor.role === 'user' ? '用户' : '协调者'))
const anchorTime = computed(() => thread.value?.anchor_message?.created_at || props.anchor.created_at || '')
const anchorFullText = computed(() => {
  const fromThread = thread.value?.anchor_message?.content
  return String(typeof fromThread === 'string' && fromThread.trim() ? fromThread : props.anchor.content || '')
})
const contextHistoryCount = computed(() => {
  const n = Number(thread.value?.context_message_count)
  if (Number.isFinite(n) && n >= 0) return n
  const msgCount = Number(thread.value?.message_count)
  return Number.isFinite(msgCount) ? msgCount : 0
})

function renderMd(text: string) {
  return renderMarkdown(String(text || ''))
}

function sessionQuery(): string {
  const n = Number(props.sessionId)
  return props.sessionId !== undefined && props.sessionId !== null && Number.isFinite(n) && n > 0
    ? `&session_id=${encodeURIComponent(String(Math.trunc(n)))}`
    : ''
}

function threadUrl(path = ''): string {
  return `/goals/${props.goalId}/coordinator/bypass-threads/${thread.value?.id}${path}`
}

function numOrNull(v: any): number | null {
  if (v === null || v === undefined || v === '') return null
  const n = Number(v)
  return Number.isFinite(n) ? n : null
}

/** 把 usage / context 对象规整成统一的上下文占用结构（兼容旧字段 context_tokens / context_truncated） */
function normalizeUsage(raw: any, fallback?: BypassMessage | null): BypassContextUsage | null {
  const src = raw && typeof raw === 'object' ? raw : null
  const msgTokens = numOrNull(fallback?.context_tokens)
  const msgTruncated = !!fallback?.context_truncated
  if (!src && msgTokens === null && !msgTruncated) return null
  const contextTokens = numOrNull(src?.context_tokens ?? src?.tokens)
  const tokens = contextTokens !== null ? contextTokens : msgTokens
  const limit = numOrNull(src?.limit)
  const contextMessages = numOrNull(src?.context_messages)
  const included = numOrNull(src?.included_messages)
  const dropped = numOrNull(src?.dropped_messages)
  const truncated = typeof src?.truncated === 'boolean'
    ? src.truncated
    : typeof src?.context_truncated === 'boolean'
      ? src.context_truncated
      : msgTruncated
  const percent = numOrNull(src?.percent)
  if (tokens === null && limit === null && contextMessages === null && !truncated && percent === null) return null
  const out: BypassContextUsage = {}
  if (tokens !== null) out.tokens = tokens
  if (limit !== null) out.limit = limit
  if (contextMessages !== null) out.context_messages = contextMessages
  if (included !== null) out.included_messages = included
  if (dropped !== null) out.dropped_messages = dropped
  out.truncated = truncated
  if (percent !== null) out.percent = percent
  return out
}

function usageFromMessages(): BypassContextUsage | null {
  const list = messages.value
  for (let i = list.length - 1; i >= 0; i--) {
    const m = list[i]
    if (!m || m.role !== 'assistant') continue
    const merged = normalizeUsage(m.context, m)
    if (merged) return merged
  }
  return null
}

/** 当前展示用上下文占用：thread.context_usage → SSE usage → 消息 context / 旧字段 */
const currentUsage = computed<BypassContextUsage | null>(() => {
  const fromThread = normalizeUsage(thread.value?.context_usage)
  // 会话快照里的 context_usage 通常比 SSE 广播的 usage 更完整（带 limit），
  // 两者都是「最近一次请求」的值，因此优先 thread.context_usage，缺失时用 SSE 兜底。
  return fromThread || latestUsage.value || usageFromMessages()
})

/** 已省略条数（用于文案） */
function effectiveDropped(u: BypassContextUsage): number {
  const d = numOrNull(u.dropped_messages)
  if (d !== null) return Math.max(0, d)
  const total = numOrNull(u.context_messages)
  const inc = numOrNull(u.included_messages)
  if (total !== null && inc !== null) return Math.max(0, total - inc)
  return 0
}

const contextMeter = computed<ContextMeterInfo | null>(() => {
  const u = currentUsage.value
  if (!u) return null
  const used = Math.max(0, Math.round(numOrNull(u.tokens) ?? numOrNull(u.context_tokens) ?? 0))
  const limit = Math.max(0, Math.round(numOrNull(u.limit) ?? 0))
  let pct = numOrNull(u.percent)
  if (pct === null) pct = limit > 0 ? Math.round((used / limit) * 1000) / 10 : 0
  pct = Math.max(0, Math.round(pct * 10) / 10)
  const percentLabel = Math.round(pct)
  const barWidth = limit > 0 ? Math.min(100, Math.max(0, pct)) : used > 0 ? 100 : 0
  const level: ContextMeterInfo['level'] = pct >= 90 ? 'critical' : pct >= 70 ? 'warn' : 'ok'
  const truncated = !!u.truncated
  const dropped = effectiveDropped(u)
  const included = numOrNull(u.included_messages)
  const summary = limit > 0
    ? `上下文 ${percentLabel}%（已用 ${used} / ${limit} tokens）`
    : `上下文 ${percentLabel}%（已用 ${used} tokens）`
  const hist = included !== null ? `，本次送入 ${included} 条主对话历史` : ''
  const drop = truncated ? `，省略较早 ${dropped} 条` : ''
  return {
    used,
    limit,
    percent: pct,
    percentLabel,
    barWidth,
    level,
    truncated,
    dropped,
    included,
    aria: `${summary}${hist}${drop}`,
    title: `${summary}${hist}${drop}`,
  }
})

/** 助手消息的上下文小注：上下文 45%（57k/128k） */
function msgContextLabel(m: BypassMessage): string {
  const u = normalizeUsage(m.context, m)
  if (!u) return ''
  const tokens = numOrNull(u.tokens ?? u.context_tokens)
  const limit = numOrNull(u.limit)
  let pct = numOrNull(u.percent)
  if (pct === null && limit && limit > 0 && tokens !== null) pct = Math.round((tokens / limit) * 1000) / 10
  if (pct === null && tokens === null) return ''
  const head = pct !== null ? `上下文 ${Math.round(pct)}%` : '上下文'
  if (tokens !== null && limit && limit > 0) return `${head}（${tokens}/${limit}）`
  if (tokens !== null) return `${head}（${tokens} tokens）`
  return head
}

function msgContextTruncated(m: BypassMessage): boolean {
  const u = normalizeUsage(m.context, m)
  return !!(u?.truncated || m.context_truncated)
}

function msgTruncNote(m: BypassMessage): string {
  const u = normalizeUsage(m.context, m)
  const dropped = u ? effectiveDropped(u) : 0
  const inc = u ? numOrNull(u.included_messages) : null
  if (dropped > 0 || inc !== null) {
    const parts: string[] = []
    if (dropped > 0) parts.push(`省略较早 ${dropped} 条`)
    if (inc !== null) parts.push(`送入 ${inc} 条`)
    return `本次上下文：${parts.join('，')}`
  }
  return '较早的上下文因超出预算已省略'
}
function applySnapshot(res: BypassSnapshot) {
  thread.value = res.thread || null
  const list = Array.isArray(res.messages) ? res.messages : []
  messages.value = list
  // 会话快照：thread.context_usage 为空时，退回最近一条助手消息的 context / 旧字段
  if (res.thread?.context_usage) {
    const fromThread = normalizeUsage(res.thread.context_usage)
    if (fromThread) latestUsage.value = fromThread
  }
  const lastAssistant = [...list].reverse().find((m) => m.role === 'assistant')
  const msgCtx = lastAssistant ? normalizeUsage(lastAssistant.context, lastAssistant) : null
  if (msgCtx) {
    if (!res.thread?.context_usage) latestUsage.value = msgCtx
    if (msgCtx.truncated) {
      const dropped = effectiveDropped(msgCtx)
      const inc = numOrNull(msgCtx.included_messages)
      contextNote.value = dropped > 0 || inc !== null
        ? `本次上下文：${[dropped > 0 ? `省略较早 ${dropped} 条` : '', inc !== null ? `送入 ${inc} 条` : ''].filter(Boolean).join('，')}`
        : '较早的上下文因超出预算已省略'
    }
  } else if (lastAssistant?.context_truncated) {
    if (!latestUsage.value) latestUsage.value = normalizeUsage(null, lastAssistant)
    contextNote.value = '较早的上下文因超出预算已省略'
  }
}

async function loadAnchorThread(silent = false) {
  if (!silent) loading.value = true
  try {
    const res = await api.get<BypassSnapshot>(
      `/goals/${props.goalId}/coordinator/bypass-threads?anchor_message_id=${encodeURIComponent(String(props.anchor.id))}${sessionQuery()}`,
    )
    applySnapshot(res)
    error.value = ''
    if (thread.value?.generating && !sending.value) schedulePoll()
  } catch (e) {
    if (!silent) error.value = errText(e)
  } finally {
    if (!silent) loading.value = false
  }
}

async function reloadThread() {
  if (!thread.value?.id) {
    await loadAnchorThread(true)
    return
  }
  try {
    const res = await api.get<BypassSnapshot>(threadUrl())
    applySnapshot(res)
  } catch {
    await loadAnchorThread(true)
  }
}

function schedulePoll() {
  clearPoll()
  poll.start()
}

function clearPoll() {
  poll.stop()
}

function scrollToBottom() {
  nextTick(() => {
    const el = listRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

function ensureDraft(): BypassMessage {
  let draft = messages.value[messages.value.length - 1]
  if (!draft || draft.role !== 'assistant' || draft.status !== 'running' || draft.id !== null) {
    draft = {
      id: null, role: 'assistant', content: '', reasoning: '', status: 'running', pending: true,
      created_at: '', segments: [],
    }
    messages.value = [...messages.value, draft]
  }
  return messages.value[messages.value.length - 1]
}

function appendDelta(channel: 'text' | 'reasoning', delta: string) {
  const draft = ensureDraft()
  const segType = channel === 'reasoning' ? 'reasoning' : 'text'
  if (!Array.isArray(draft.segments)) draft.segments = []
  const last = draft.segments[draft.segments.length - 1]
  if (last && last.type === segType) last.text = String(last.text || '') + delta
  else draft.segments.push({ type: segType, text: delta })
  if (channel === 'reasoning') draft.reasoning = String(draft.reasoning || '') + delta
  else draft.content = String(draft.content || '') + delta
  scrollToBottom()
}

function noteFromUsage(usage: BypassContextUsage | null) {
  if (!usage) return
  if (usage.truncated) {
    const dropped = effectiveDropped(usage)
    const inc = numOrNull(usage.included_messages)
    const parts: string[] = []
    if (dropped > 0) parts.push(`省略较早 ${dropped} 条`)
    if (inc !== null) parts.push(`送入 ${inc} 条`)
    contextNote.value = parts.length ? `本次上下文：${parts.join('，')}` : '较早的上下文因超出预算已省略'
  } else {
    contextNote.value = ''
  }
}

/** 合并 SSE done/stopped 的 usage（含 limit）与 message.context，得到最新一轮的上下文占用 */
function usageFromDoneEvent(ev: any): BypassContextUsage | null {
  const a = ev?.usage && typeof ev.usage === 'object' ? ev.usage : null
  const b = ev?.message?.context && typeof ev.message.context === 'object' ? ev.message.context : null
  if (!a && !b) return null
  const merged: BypassContextUsage = {}
  const tokens = numOrNull(a?.context_tokens ?? b?.tokens ?? a?.tokens)
  if (tokens !== null) merged.tokens = tokens
  const limit = numOrNull(a?.limit ?? b?.limit)
  if (limit !== null) merged.limit = limit
  const percent = numOrNull(a?.percent ?? b?.percent)
  if (percent !== null) merged.percent = percent
  const included = numOrNull(a?.included_messages ?? b?.included_messages)
  if (included !== null) merged.included_messages = included
  const dropped = numOrNull(a?.dropped_messages ?? b?.dropped_messages)
  if (dropped !== null) merged.dropped_messages = dropped
  const cm = numOrNull(a?.context_messages ?? b?.messages)
  if (cm !== null) merged.context_messages = cm
  merged.truncated = !!(a?.truncated ?? b?.truncated)
  return merged
}

function handleEvent(ev: any) {
  if (!ev || typeof ev !== 'object') return
  const type = String(ev.type || '')
  if (type === 'user_message' && ev.message) {
    const idx = messages.value.findIndex((m) => m.role === 'user' && m.id === null)
    if (idx >= 0) messages.value[idx] = { ...messages.value[idx], ...ev.message, role: 'user' }
    return
  }
  if (type === 'reasoning') {
    appendDelta('reasoning', String(ev.text || ''))
    return
  }
  if (type === 'text') {
    appendDelta('text', String(ev.text || ''))
    return
  }
  if (type === 'done' || type === 'stopped') {
    const draft = ensureDraft()
    if (ev.message) Object.assign(draft, ev.message)
    else draft.status = type === 'done' ? 'done' : 'stopped'
    draft.pending = false
    const merged = usageFromDoneEvent(ev)
    if (merged) {
      latestUsage.value = merged
      // thread.context_usage 与消息同属「最近一轮」，实时更新顶部的上下文占用条
      if (thread.value) thread.value = { ...thread.value, context_usage: merged }
      noteFromUsage(merged)
    } else if (draft.context_truncated) {
      contextNote.value = '较早的上下文因超出预算已省略'
    } else {
      contextNote.value = ''
    }
    scrollToBottom()
    return
  }
  if (type === 'error') {
    const draft = ensureDraft()
    if (ev.message) Object.assign(draft, ev.message)
    else {
      draft.status = 'error'
      draft.error = String(ev.error || '本轮回答失败')
    }
    draft.pending = false
    error.value = String(ev.error || ev.message?.error || '本轮回答失败')
    return
  }
}

async function send() {
  const text = input.value.trim()
  const attachments = pendingAttachmentIds.value.slice()
  const echoAttachments = pendingAttachments.value.slice()
  if ((!text && !attachments.length) || sending.value) return
  if (attachUploading.value) return
  abort?.abort()
  abort = new AbortController()
  clearPoll()
  sending.value = true
  error.value = ''
  contextNote.value = ''
  input.value = ''
  if (attachments.length) clearPendingAttachments()
  messages.value = [
    ...messages.value,
    {
      id: null, role: 'user', content: text, status: 'sent', created_at: '',
      attachments: echoAttachments.length ? echoAttachments : undefined,
    },
    { id: null, role: 'assistant', content: '', reasoning: '', status: 'running', pending: true, created_at: '', segments: [] },
  ]
  scrollToBottom()
  try {
    const body: { text: string; attachments?: number[] } = { text }
    if (attachments.length) body.attachments = attachments
    if (thread.value?.id) {
      await streamRequest(
        `/goals/${props.goalId}/coordinator/bypass-threads/${thread.value.id}/messages/stream`,
        body,
        handleEvent,
        { signal: abort.signal },
      )
    } else {
      await streamRequest(
        `/goals/${props.goalId}/coordinator/bypass-threads`,
        { anchor_message_id: props.anchor.id, text, session_id: props.sessionId ?? null, ...(attachments.length ? { attachments } : {}) },
        handleEvent,
        { signal: abort.signal },
      )
    }
  } catch (e) {
    if (!unmounted && !abort.signal.aborted) {
      error.value = errText(e)
    }
  } finally {
    if (!unmounted) {
      sending.value = false
      await reloadThread()
    }
    abort = null
  }
}

async function stop() {
  if (!sending.value) return
  try {
    let tid = thread.value?.id
    if (!tid) {
      const res = await api.get<BypassSnapshot>(
        `/goals/${props.goalId}/coordinator/bypass-threads?anchor_message_id=${encodeURIComponent(String(props.anchor.id))}${sessionQuery()}`,
      )
      tid = res.thread?.id
      if (res.thread) thread.value = res.thread
    }
    if (!tid) return
    await api.post(`/goals/${props.goalId}/coordinator/bypass-threads/${tid}/stop`, { reason: 'user' })
  } catch (e) {
    error.value = errText(e)
  }
}

async function copy(m: BypassMessage) {
  try {
    await navigator.clipboard.writeText(String(m.content || ''))
    const key = m.id ?? 0
    copiedId.value = key
    window.setTimeout(() => { if (copiedId.value === key) copiedId.value = null }, 1500)
  } catch {
    /* ignore */
  }
}

onMounted(() => { void loadAnchorThread() })

onBeforeUnmount(() => {
  unmounted = true
  clearPoll()
  abort?.abort()
})

watch(
  () => [props.anchor.id, props.goalId, props.sessionId],
  () => {
    abort?.abort()
    clearPoll()
    sending.value = false
    error.value = ''
    contextNote.value = ''
    latestUsage.value = null
    messages.value = []
    thread.value = null
    clearPendingAttachments()
    void loadAnchorThread()
  },
)
</script>
<style scoped>
.bypass-sidebar {
  position: absolute;
  top: 8px;
  right: 8px;
  bottom: 8px;
  z-index: 45;
  width: min(440px, calc(100% - 16px));
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: #fff;
  border: 1px solid #d7e2f1;
  border-radius: 12px;
  box-shadow: -8px 8px 28px rgba(15, 35, 60, 0.16);
  overflow: hidden;
}
.bypass-head { display: flex; align-items: flex-start; gap: 8px; padding: 10px 12px 8px; border-bottom: 1px solid #e6edf7; background: #f8fbff; }
.bypass-head-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1 1 auto; }
.bypass-head-text b { color: #1c2f4a; font-size: 14px; }
.bypass-head-text small { color: #60738c; font-size: 11.5px; line-height: 1.45; }
.bypass-close { flex: none; }
.bypass-anchor-preview { display: flex; gap: 6px; align-items: flex-start; padding: 7px 12px; background: #fbfdff; border-bottom: 1px solid #edf2f9; font-size: 12px; color: #4b5f78; }
.bypass-anchor-role { flex: none; padding: 1px 6px; border-radius: 999px; background: #eaf1fc; color: #2e5b9a; font-size: 11px; }
.bypass-anchor-text { min-width: 0; flex: 1 1 auto; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 4.6em; overflow-y: auto; line-height: 1.45; }
.bypass-context-line { display: flex; flex-wrap: wrap; gap: 4px 8px; padding: 5px 12px; font-size: 11.5px; color: #6a7c92; border-bottom: 1px solid #edf2f9; }
.bypass-context-note { color: #a15c00; }
.bypass-context-meter { flex: none; padding: 6px 12px 8px; border-bottom: 1px solid #edf2f9; background: #fbfdff; font-size: 11.5px; color: #42546c; }
.bypass-context-meter.level-warn { background: #fffdf6; }
.bypass-context-meter.level-critical { background: #fffafa; }
.bypass-context-meter-head { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; min-width: 0; }
.bypass-context-meter-title { font-weight: 600; color: #1c2f4a; font-size: 12px; }
.bypass-context-meter-summary { flex: 1 1 160px; min-width: 0; overflow-wrap: anywhere; }
.bypass-context-meter-summary b { font-weight: 600; color: #1c2f4a; }
.bypass-context-meter.level-warn .bypass-context-meter-summary b { color: #b45309; }
.bypass-context-meter.level-critical .bypass-context-meter-summary b { color: #b91c1c; }
.bypass-context-meter-trunc { color: #6a7c92; white-space: nowrap; }
.bypass-context-meter-trunc.active { color: #a15c00; font-weight: 600; }
.bypass-context-meter-bar { position: relative; height: 7px; margin-top: 5px; border-radius: 999px; overflow: hidden; background: #e5e7eb; }
.bypass-context-meter-bar.no-limit { background: #f1f4f9; }
.bypass-context-meter-fill { display: block; height: 100%; background: #2e5b9a; border-radius: 999px; transition: width 0.25s ease; }
.bypass-context-meter.level-warn .bypass-context-meter-fill { background: #d97706; }
.bypass-context-meter.level-critical .bypass-context-meter-fill { background: #dc2626; }
.bypass-messages { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.bypass-empty { color: #6a7c92; font-size: 12.5px; line-height: 1.6; padding: 8px 2px; }
.bypass-msg { display: flex; flex-direction: column; gap: 4px; }
.bypass-msg.me { align-items: flex-end; }
.bypass-msg-head { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 11.5px; color: #6a7c92; }
.bypass-msg-head time { color: #8a9bb0; font-size: 11px; }
.bypass-msg-context { padding: 0 6px; border-radius: 999px; background: #eef3fa; color: #52657d; font-size: 10.5px; white-space: nowrap; }
.bypass-chip { padding: 0 6px; border-radius: 999px; background: #eaf1fc; color: #2e5b9a; font-size: 10.5px; }
.bypass-chip.stopped { background: #fff4dc; color: #a15c00; }
.bypass-user-bubble { max-width: 92%; white-space: pre-wrap; overflow-wrap: anywhere; }
.bypass-msg-attachments { align-self: flex-end; }
.bypass-msg.assistant :deep(.bubble), .bypass-msg.assistant :deep(.msg-bubble) { max-width: 100%; }
.bypass-waiting { color: #6a7c92; font-size: 12.5px; }
.bypass-trunc-note { color: #8a6a2c; font-size: 11px; }
.bypass-actions { display: flex; gap: 6px; }
.bypass-composer { flex: none; border-top: 1px solid #e6edf7; padding: 8px 10px 10px; background: #fbfdff; display: flex; flex-direction: column; gap: 6px; border-radius: 0 0 12px 12px; }
.bypass-composer .composer-attach-zone { border-radius: 10px; transition: background .15s, outline-color .15s; }
.bypass-composer .composer-attach-zone.dragging { background: #eef4ff; outline: 2px dashed #8fb0e6; outline-offset: 2px; }
.bypass-composer .composer-attachments { margin: 0 0 4px; }
.bypass-composer .attach-uploading { display: inline-block; margin: 2px 0 4px; color: #52657d; font-size: 12px; }
.bypass-composer-input-row { display: flex; align-items: flex-start; gap: 6px; }
.bypass-composer-input-wrap { flex: 1 1 auto; min-width: 0; position: relative; }
.bypass-composer textarea { display: block; width: 100%; box-sizing: border-box; resize: vertical; min-height: 52px; max-height: 160px; padding: 7px 9px 34px; border: 1px solid #d9e2ee; border-radius: 9px; font: inherit; font-size: 13px; }
.bypass-composer textarea:focus { outline: none; border-color: #8fb0e6; box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12); }
.bypass-composer-actions { position: absolute; right: 6px; bottom: 6px; display: flex; justify-content: flex-end; gap: 6px; }
.bypass-composer .attach-btn { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 30px; height: 30px; border: 1px solid #d9e2ee; border-radius: 8px; background: #fff; color: #32588c; font-size: 16px; cursor: pointer; position: relative; margin-top: 0; }
.bypass-composer .attach-btn:hover { background: #eef4ff; border-color: #b9cdf0; }
.bypass-composer .attach-btn:focus-within { outline: 2px solid #8fb0e6; outline-offset: 1px; }
.bypass-composer .attach-input { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); border: 0; opacity: 0; }
@media (max-width: 767px) {
  .bypass-sidebar { width: calc(100% - 12px); top: 6px; right: 6px; bottom: 6px; }
}
</style>