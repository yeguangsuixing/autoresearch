<template>
  <el-dialog
    v-model="visible"
    :title="title"
    width="min(920px, 96vw)"
    class="llm-request-dialog-wrap"
    append-to-body
    destroy-on-close
  >
    <div v-if="modelValue" class="llm-request-dialog" data-testid="llm-request-dialog">
      <div v-if="live" class="llm-live-hint" data-testid="llm-request-live-hint">
        <span class="llm-pulse" aria-hidden="true" />
        <span>实时更新中，响应完成后会自动补充完整</span>
      </div>

      <div v-if="error" class="failure-box llm-error-box" role="alert" data-testid="llm-request-error">
        加载失败：{{ error }}
      </div>

      <div v-if="loading && !list.length" class="empty" data-testid="llm-request-loading">加载请求记录中…</div>
      <div v-else-if="!loading && !error && !list.length" class="empty" data-testid="llm-request-empty">
        {{ emptyText || '暂无 LLM 请求记录' }}
      </div>

      <div v-else class="llm-request-list">
        <article
          v-for="(req, i) in list"
          :key="req.id ?? i"
          class="llm-card"
          :data-testid="`llm-request-card-${i}`"
        >
          <header class="llm-card-head">
            <b class="llm-card-title">第 {{ req.round_no ?? i + 1 }} 轮 · 第 {{ req.attempt_no ?? 1 }} 次请求</b>
            <span
              class="llm-chip llm-status-chip"
              :class="'llm-status-' + statusKey(req.status)"
              :data-testid="`llm-request-status-${i}`"
            >{{ statusLabel(req.status) }}</span>
            <span
              v-if="Number(req.attempt_no) > 1"
              class="llm-chip llm-chip-retry"
              :data-testid="`llm-request-retry-${i}`"
            >重试</span>
            <small v-if="req.kind" class="llm-card-kind muted">{{ req.kind }}</small>
          </header>

          <div class="llm-card-meta">
            <span class="llm-meta-item">
              模型 <b :data-testid="`llm-request-model-${i}`">{{ req.model || '—' }}</b>
            </span>
            <span v-if="req.provider" class="llm-meta-item">提供方 {{ req.provider }}</span>
            <span class="llm-meta-item">
              耗时 <b :data-testid="`llm-request-duration-${i}`">{{ durationText(req.duration_ms) }}</b>
            </span>
            <span v-if="req.created_at" class="llm-meta-item">时间 {{ req.created_at }}</span>
            <span v-if="req.request_url" class="llm-meta-item llm-meta-url" :title="req.request_url">{{ req.request_url }}</span>
          </div>

          <div
            v-if="req.error"
            class="failure-box llm-error-box"
            role="alert"
            :data-testid="`llm-request-error-text-${i}`"
          >错误：{{ req.error }}</div>

          <details class="llm-section">
            <summary>请求头</summary>
            <pre class="llm-pre" :data-testid="`llm-request-headers-${i}`">{{ formatJson(req.request_headers || {}) }}</pre>
          </details>

          <details class="llm-section" :data-testid="`llm-request-segments-${i}`">
            <summary>Prompt 分段（{{ segmentsOf(req).length }}）</summary>
            <div class="llm-section-body">
              <div v-if="!segmentsOf(req).length" class="muted llm-segments-empty">无 Prompt 分段记录</div>
              <div
                v-for="(seg, j) in segmentsOf(req)"
                :key="(seg.key || 'seg') + '-' + j"
                class="llm-segment"
                :class="{ 'is-empty': !!seg.empty }"
                :data-testid="`llm-request-segment-${i}-${j}`"
              >
                <div class="llm-segment-head">
                  <b class="llm-segment-label">{{ seg.label || seg.key || '分段 ' + (j + 1) }}</b>
                  <span v-if="segmentSource(seg)" class="llm-chip llm-chip-source">{{ segmentSource(seg) }}</span>
                  <span
                    v-if="seg.empty"
                    class="llm-chip llm-chip-empty"
                    :data-testid="`llm-request-segment-empty-${i}-${j}`"
                  >空</span>
                  <small v-if="seg.message_index !== null && seg.message_index !== undefined" class="muted">
                    消息 #{{ seg.message_index }}
                  </small>
                </div>
                <small v-if="seg.note" class="llm-segment-note muted">{{ seg.note }}</small>
                <pre v-if="!seg.empty && seg.text" class="llm-pre">{{ seg.text }}</pre>
                <div v-else class="llm-segment-empty-text">（空）</div>
              </div>
            </div>
          </details>

          <details class="llm-section">
            <summary>请求体</summary>
            <pre class="llm-pre" :data-testid="`llm-request-body-${i}`">{{ formatJson(req.request_body ?? null) }}</pre>
          </details>

          <details
            class="llm-section"
            :open="i === 0 && hasResponse(req)"
            :data-testid="`llm-request-response-${i}`"
          >
            <summary>响应</summary>
            <div class="llm-section-body">
              <div v-if="isRunning(req)" class="llm-running-hint" :data-testid="`llm-request-running-${i}`">
                <span class="llm-pulse" aria-hidden="true" />
                <span>请求进行中，完成后自动更新…</span>
              </div>

              <template v-if="responseParts(req).content">
                <small class="llm-sub-label">响应内容</small>
                <pre class="llm-pre" :data-testid="`llm-request-response-content-${i}`">{{ formatContent(responseParts(req).content) }}</pre>
              </template>

              <details
                v-if="responseParts(req).reasoning"
                class="llm-subdetails"
                :data-testid="`llm-request-response-reasoning-${i}`"
              >
                <summary>思考过程</summary>
                <pre class="llm-pre">{{ formatContent(responseParts(req).reasoning) }}</pre>
              </details>

              <div v-if="responseParts(req).toolCalls" class="llm-subblock" :data-testid="`llm-request-response-tool-calls-${i}`">
                <small class="llm-sub-label">工具调用</small>
                <pre class="llm-pre">{{ formatJson(responseParts(req).toolCalls) }}</pre>
              </div>

              <div v-if="responseParts(req).finishReason || responseParts(req).model" class="llm-response-meta muted">
                <span v-if="responseParts(req).finishReason">finish_reason：{{ responseParts(req).finishReason }}</span>
                <span v-if="responseParts(req).model">model：{{ responseParts(req).model }}</span>
              </div>

              <details v-if="responseParts(req).hasRaw" class="llm-subdetails" :data-testid="`llm-request-response-raw-${i}`">
                <summary>响应原始 JSON</summary>
                <pre class="llm-pre">{{ formatJson(responseParts(req).raw) }}</pre>
              </details>

              <div
                v-if="!isRunning(req) && !hasResponse(req) && !req.error"
                class="muted llm-response-none"
              >暂无响应内容</div>
            </div>
          </details>
        </article>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { LlmPromptSegment, LlmRequestLog } from '../api/types'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    title: string
    loading?: boolean
    error?: string
    requests: LlmRequestLog[]
    live?: boolean
    emptyText?: string
  }>(),
  {
    loading: false,
    error: '',
    requests: () => [],
    live: false,
    emptyText: '',
  },
)

const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const list = computed<LlmRequestLog[]>(() => (Array.isArray(props.requests) ? props.requests : []))

const SEGMENT_SOURCE_LABELS: Record<string, string> = {
  system_prompt: '系统提示词',
  system: '系统提示词',
  context: '上下文',
  tools: '工具',
  tool: '工具',
  history: '历史',
  user: '用户',
  compaction: '压缩摘要',
  summary: '压缩摘要',
}

function statusKey(status?: string | null): string {
  const s = String(status || '')
  if (s === 'success') return 'success'
  if (s === 'error' || s === 'failed') return 'error'
  if (s === 'running' || s === 'pending') return 'running'
  return 'unknown'
}

function statusLabel(status?: string | null): string {
  const s = String(status || '')
  if (s === 'success') return '成功'
  if (s === 'error' || s === 'failed') return '失败'
  if (s === 'running' || s === 'pending') return '请求中…'
  return s || '未知'
}

function isRunning(req: LlmRequestLog): boolean {
  return statusKey(req?.status) === 'running'
}

function durationText(ms: any): string {
  if (ms === null || ms === undefined || ms === '') return '—'
  const n = Number(ms)
  if (Number.isNaN(n)) return String(ms)
  return `${n} ms`
}

function formatJson(value: any): string {
  if (value === undefined) return ''
  if (value === null) return 'null'
  if (typeof value === 'string') return value
  try {
    const seen = new WeakSet<object>()
    return JSON.stringify(
      value,
      (_key, v) => {
        if (v && typeof v === 'object') {
          if (seen.has(v)) return '[循环引用]'
          seen.add(v)
        }
        return v
      },
      2,
    )
  } catch {
    try {
      return String(value)
    } catch {
      return '[无法序列化]'
    }
  }
}

function formatContent(value: any): string {
  return typeof value === 'string' ? value : formatJson(value)
}

function asRecord(value: any): Record<string, any> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

function pickFirst(...values: any[]): any {
  for (const v of values) {
    if (v !== undefined && v !== null && v !== '') return v
  }
  return undefined
}

function responseParts(req: LlmRequestLog) {
  const body = asRecord(req?.response_body)
  const message = asRecord(body.message)
  const choice0 = Array.isArray(body.choices) ? asRecord(body.choices[0]) : {}
  const choiceMsg = asRecord(choice0.message)
  const content = pickFirst(body.content, message.content, choiceMsg.content, body.text)
  const reasoning = pickFirst(
    body.reasoning_content,
    body.reasoning,
    message.reasoning_content,
    message.reasoning,
    choiceMsg.reasoning_content,
    choiceMsg.reasoning,
  )
  const toolCalls = pickFirst(body.tool_calls, message.tool_calls, choiceMsg.tool_calls)
  const hasToolCalls = Array.isArray(toolCalls) ? toolCalls.length > 0 : !!toolCalls
  const finishReason = pickFirst(body.finish_reason, choice0.finish_reason)
  const model = pickFirst(body.model, req?.model)
  const raw = req?.response_body
  const hasRaw =
    raw !== null &&
    raw !== undefined &&
    !(typeof raw === 'object' && !Array.isArray(raw) && Object.keys(raw).length === 0) &&
    raw !== ''
  return {
    content,
    reasoning,
    toolCalls: hasToolCalls ? toolCalls : null,
    finishReason,
    model,
    raw,
    hasRaw,
  }
}

function hasResponse(req: LlmRequestLog): boolean {
  const p = responseParts(req)
  return !!(p.content || p.reasoning || p.toolCalls || p.hasRaw)
}

function segmentsOf(req: LlmRequestLog): LlmPromptSegment[] {
  return Array.isArray(req?.prompt_segments) ? req.prompt_segments.filter((s) => !!s) : []
}

function segmentSource(seg: LlmPromptSegment): string {
  const raw = String(seg?.source || seg?.key || '').trim()
  if (!raw) return ''
  return SEGMENT_SOURCE_LABELS[raw] || raw
}
</script>

<style scoped>
.llm-request-dialog {
  max-height: 72vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 12.5px;
  color: #33475f;
  overflow-wrap: anywhere;
}
.llm-live-hint {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border: 1px solid #c9dcff;
  border-radius: 9px;
  background: #f3f7ff;
  color: #2455cc;
  font-size: 12px;
}
.llm-pulse {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #3d6bea;
  flex: none;
  animation: llm-pulse 1.2s ease-in-out infinite;
}
@keyframes llm-pulse {
  0%, 100% { opacity: .25; transform: scale(.8); }
  50% { opacity: 1; transform: scale(1.1); }
}
.llm-error-box {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.llm-request-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.llm-card {
  border: 1px solid #dbe6f6;
  border-radius: 12px;
  background: #fbfdff;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.llm-card-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}
.llm-card-title {
  color: #1c2f4a;
  font-size: 13.5px;
}
.llm-card-kind {
  margin-left: auto;
  font-size: 11.5px;
}
.llm-chip {
  display: inline-flex;
  align-items: center;
  padding: 0 8px;
  border-radius: 999px;
  border: 1px solid #d9e2ee;
  background: #eef2f8;
  color: #52657d;
  font-size: 11px;
  line-height: 1.75;
  white-space: nowrap;
}
.llm-status-success {
  border-color: #bfe8d8;
  background: #e3f6ec;
  color: #0b7a58;
}
.llm-status-error {
  border-color: #f3c9c4;
  background: #ffe9e7;
  color: #b0322c;
}
.llm-status-running {
  border-color: #c9dcff;
  background: #e3edff;
  color: #2455cc;
}
.llm-chip-retry {
  border-color: #f0d49a;
  background: #fff3d6;
  color: #8a5a00;
}
.llm-chip-source {
  border-color: #d6c9fb;
  background: #f1ecff;
  color: #5738b8;
}
.llm-chip-empty {
  border-color: #d9e2ee;
  background: #f1f4f9;
  color: #7a8aa0;
}
.llm-card-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
  font-size: 12px;
  color: #52657d;
}
.llm-meta-item b {
  color: #1c2f4a;
  font-weight: 600;
}
.llm-meta-url {
  flex-basis: 100%;
  min-width: 0;
  color: #7e8ea3;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  word-break: break-all;
}
.llm-section {
  border: 1px solid #e2e9f4;
  border-radius: 9px;
  background: #fff;
  padding: 5px 9px;
  min-width: 0;
}
.llm-section > summary {
  cursor: pointer;
  color: #32588c;
  font-size: 12px;
  padding: 3px 0;
}
.llm-section-body {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 4px;
}
.llm-subdetails {
  border-top: 1px dashed #e2e9f4;
  padding-top: 5px;
}
.llm-subdetails > summary {
  cursor: pointer;
  color: #32588c;
  font-size: 12px;
}
.llm-sub-label {
  display: block;
  color: #6b7c93;
  margin-bottom: 2px;
}
.llm-pre {
  margin: 4px 0 0;
  max-height: 260px;
  overflow: auto;
  background: #f7faff;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  padding: 8px;
  font-size: 11.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  color: #1c2f4a;
}
.llm-segments-empty {
  font-size: 12px;
}
.llm-segment {
  border: 1px solid #e6edf7;
  border-radius: 8px;
  padding: 6px 8px;
  background: #fbfdff;
  min-width: 0;
}
.llm-segment.is-empty {
  background: #f7f8fb;
  border-style: dashed;
}
.llm-segment-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 7px;
}
.llm-segment-label {
  color: #1c2f4a;
  font-size: 12.5px;
}
.llm-segment-note {
  display: block;
  margin-top: 3px;
  font-size: 11.5px;
}
.llm-segment-empty-text {
  margin-top: 4px;
  color: #8a97a8;
  font-size: 11.5px;
  font-style: italic;
}
.llm-running-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #2455cc;
  font-size: 12px;
}
.llm-subblock {
  display: flex;
  flex-direction: column;
}
.llm-response-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  font-size: 11.5px;
}
.llm-response-none {
  font-size: 12px;
}
</style>
