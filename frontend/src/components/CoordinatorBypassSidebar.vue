<template>
  <aside class="bypass-sidebar" data-testid="goal-chat-bypass-panel" aria-label="旁路提问">
    <header class="bypass-head">
      <div class="bypass-head-text">
        <b>旁路提问</b>
        <small data-testid="goal-chat-bypass-anchor">
          上下文截至{{ anchorRoleLabel }}第 {{ anchor.index !== undefined ? anchor.index + 1 : '?' }} 条消息（{{ fmtDateTime(anchor.created_at) || '时间未知' }}），不包含之后的主对话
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

    <div class="bypass-anchor-preview" :title="anchor.content">
      <span class="bypass-anchor-role">{{ anchorRoleLabel }}</span>
      <span class="bypass-anchor-text">{{ previewText }}</span>
    </div>

    <div class="bypass-context-line" data-testid="goal-chat-bypass-context">
      <span v-if="thread">共 {{ thread.context_message_count }} 条主对话历史作为上下文</span>
      <span v-else-if="loading">正在加载旁路会话…</span>
      <span v-else>将使用截至这条消息的主对话历史作为上下文（共 {{ anchor.index !== undefined ? anchor.index + 1 : '?' }} 条）</span>
      <span v-if="contextNote" class="bypass-context-note">{{ contextNote }}</span>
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
        </div>
        <template v-if="m.role === 'assistant'">
          <ReasoningBlock v-if="m.reasoning" :text="m.reasoning" :time="m.created_at" />
          <MessageBubble v-if="m.content" :html="renderMd(m.content)" />
          <div v-if="m.status === 'running' && !m.content" class="bypass-waiting">思考中…</div>
          <div v-if="m.status === 'error'" class="failure-box" role="alert">{{ m.error || '本轮回答失败' }}</div>
          <div v-if="m.context_truncated" class="bypass-trunc-note">较早的上下文因超出预算已省略</div>
          <div v-if="m.content" class="bypass-actions">
            <button type="button" class="small" @click="copy(m)">{{ copiedId === (m.id ?? i) ? '已复制' : '复制' }}</button>
          </div>
        </template>
        <div v-else class="bubble bypass-user-bubble">{{ m.content }}</div>
      </div>
      <div v-if="error" class="failure-box" role="alert" data-testid="goal-chat-bypass-error">{{ error }}</div>
    </div>

    <div class="bypass-composer">
      <textarea
        v-model="input"
        rows="2"
        data-testid="goal-chat-bypass-input"
        :disabled="sending"
        placeholder="基于这条消息之前的主对话提问…（Ctrl+Enter 发送）"
        @keydown.ctrl.enter.prevent="send"
        @keydown.meta.enter.prevent="send"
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
          :disabled="sending || !input.trim()"
          @click="send"
        >{{ sending ? '生成中…' : '发送' }}</button>
      </div>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, streamRequest } from '../api/client'
import MessageBubble from './MessageBubble.vue'
import ReasoningBlock from './ReasoningBlock.vue'
import { renderMarkdown } from '../utils/markdown'
import { errText, fmtDateTime } from '../utils/format'
import { usePolling } from '../utils/usePolling'

interface BypassAnchor {
  id: number
  role: string
  content: string
  created_at?: string
  index?: number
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
  created_at?: string
  finished_at?: string
}

interface BypassThread {
  id: number
  anchor_message_id: number
  context_message_count: number
  generating?: boolean
  message_count?: number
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
const copiedId = ref<number | string | null>(null)
const listRef = ref<HTMLElement | null>(null)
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
const previewText = computed(() => {
  const clean = String(props.anchor.content || '').replace(/\s+/g, ' ').trim()
  return clean.length > 140 ? clean.slice(0, 140) + '…' : clean || '（无文字内容）'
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

function applySnapshot(res: { thread?: BypassThread | null; messages?: BypassMessage[] }) {
  thread.value = res.thread || null
  messages.value = Array.isArray(res.messages) ? res.messages : []
  const lastAssistant = [...messages.value].reverse().find((m) => m.role === 'assistant')
  if (lastAssistant?.context_truncated) {
    contextNote.value = '较早的上下文因超出预算已省略'
  }
}

async function loadAnchorThread(silent = false) {
  if (!silent) loading.value = true
  try {
    const res = await api.get<{ thread: BypassThread | null; messages: BypassMessage[] }>(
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
    const res = await api.get<{ thread: BypassThread; messages: BypassMessage[] }>(threadUrl())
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
    const usage = ev.usage
    if (usage && typeof usage === 'object') {
      contextNote.value = usage.truncated
        ? `本次省略较早 ${usage.dropped_messages || 0} 条上下文（送入 ${usage.included_messages || 0} 条）`
        : ''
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
  if (!text || sending.value) return
  abort?.abort()
  abort = new AbortController()
  clearPoll()
  sending.value = true
  error.value = ''
  contextNote.value = ''
  input.value = ''
  messages.value = [
    ...messages.value,
    { id: null, role: 'user', content: text, status: 'sent', created_at: '' },
    { id: null, role: 'assistant', content: '', reasoning: '', status: 'running', pending: true, created_at: '', segments: [] },
  ]
  scrollToBottom()
  try {
    if (thread.value?.id) {
      await streamRequest(
        `/goals/${props.goalId}/coordinator/bypass-threads/${thread.value.id}/messages/stream`,
        { text },
        handleEvent,
        { signal: abort.signal },
      )
    } else {
      await streamRequest(
        `/goals/${props.goalId}/coordinator/bypass-threads`,
        { anchor_message_id: props.anchor.id, text, session_id: props.sessionId ?? null },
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
      const res = await api.get<{ thread: BypassThread | null }>(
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
    messages.value = []
    thread.value = null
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
.bypass-anchor-preview { display: flex; gap: 6px; align-items: baseline; padding: 7px 12px; background: #fbfdff; border-bottom: 1px solid #edf2f9; font-size: 12px; color: #4b5f78; }
.bypass-anchor-role { flex: none; padding: 1px 6px; border-radius: 999px; background: #eaf1fc; color: #2e5b9a; font-size: 11px; }
.bypass-anchor-text { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bypass-context-line { display: flex; flex-wrap: wrap; gap: 4px 8px; padding: 5px 12px; font-size: 11.5px; color: #6a7c92; border-bottom: 1px solid #edf2f9; }
.bypass-context-note { color: #a15c00; }
.bypass-messages { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.bypass-empty { color: #6a7c92; font-size: 12.5px; line-height: 1.6; padding: 8px 2px; }
.bypass-msg { display: flex; flex-direction: column; gap: 4px; }
.bypass-msg.me { align-items: flex-end; }
.bypass-msg-head { display: flex; align-items: center; gap: 6px; font-size: 11.5px; color: #6a7c92; }
.bypass-msg-head time { color: #8a9bb0; font-size: 11px; }
.bypass-chip { padding: 0 6px; border-radius: 999px; background: #eaf1fc; color: #2e5b9a; font-size: 10.5px; }
.bypass-chip.stopped { background: #fff4dc; color: #a15c00; }
.bypass-user-bubble { max-width: 92%; white-space: pre-wrap; overflow-wrap: anywhere; }
.bypass-msg.assistant :deep(.bubble), .bypass-msg.assistant :deep(.msg-bubble) { max-width: 100%; }
.bypass-waiting { color: #6a7c92; font-size: 12.5px; }
.bypass-trunc-note { color: #8a6a2c; font-size: 11px; }
.bypass-actions { display: flex; gap: 6px; }
.bypass-composer { flex: none; border-top: 1px solid #e6edf7; padding: 8px 10px 10px; background: #fbfdff; display: flex; flex-direction: column; gap: 6px; }
.bypass-composer textarea { width: 100%; box-sizing: border-box; resize: vertical; min-height: 52px; max-height: 160px; padding: 7px 9px; border: 1px solid #d9e2ee; border-radius: 9px; font: inherit; font-size: 13px; }
.bypass-composer textarea:focus { outline: none; border-color: #8fb0e6; box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12); }
.bypass-composer-actions { display: flex; justify-content: flex-end; gap: 6px; }
@media (max-width: 767px) {
  .bypass-sidebar { width: calc(100% - 12px); top: 6px; right: 6px; bottom: 6px; }
}
</style>
