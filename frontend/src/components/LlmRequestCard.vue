<template>
  <article
    class="llm-card"
    :class="{ 'is-fullscreen': fullscreen }"
    :data-testid="`llm-request-card-${index}`"
  >
    <header class="llm-card-head">
      <b class="llm-card-title">{{ requestTitle(req, index) }}</b>
      <span
        class="llm-chip llm-status-chip"
        :class="'llm-status-' + statusKey(req.status)"
        :data-testid="`llm-request-status-${index}`"
      >{{ statusLabel(req.status) }}</span>
      <span
        v-if="Number(req.attempt_no) > 1"
        class="llm-chip llm-chip-retry"
        :data-testid="`llm-request-retry-${index}`"
      >重试</span>
      <small v-if="req.kind" class="llm-card-kind muted">{{ req.kind }}</small>
      <span class="llm-card-actions">
        <button
          type="button"
          class="small llm-btn"
          :data-testid="`llm-copy-card-${index}`"
          title="复制整张卡片内容"
          @click="copyCard"
        >{{ copyLabel('card') }}</button>
        <button
          v-if="!fullscreen"
          type="button"
          class="small llm-btn"
          :data-testid="`llm-expand-card-${index}`"
          title="全屏查看"
          @click="emit('expand-card')"
        >全屏</button>
      </span>
    </header>

    <div class="llm-card-meta">
      <span class="llm-meta-item">
        模型 <b :data-testid="`llm-request-model-${index}`">{{ req.model || '—' }}</b>
      </span>
      <span v-if="req.provider" class="llm-meta-item">提供方 {{ req.provider }}</span>
      <span class="llm-meta-item">
        耗时 <b :data-testid="`llm-request-duration-${index}`">{{ durationText(req.duration_ms) }}</b>
      </span>
      <span v-if="req.created_at" class="llm-meta-item">时间 {{ req.created_at }}</span>
      <span
        v-if="req.request_url"
        class="llm-meta-item llm-meta-url"
        :title="req.request_url"
      >{{ req.request_url }}</span>
    </div>

    <div
      v-if="req.error"
      class="failure-box llm-error-box"
      role="alert"
      :data-testid="`llm-request-error-text-${index}`"
    >错误：{{ req.error }}</div>

    <details class="llm-section" :open="fullscreen">
      <summary>
        <span class="llm-summary-text">请求头</span>
        <span class="llm-summary-actions">
          <button
            type="button"
            class="small llm-btn"
            :data-testid="`llm-copy-headers-${index}`"
            title="复制请求头"
            @click.stop.prevent="copy('headers', () => formatLlmJson(req.request_headers || {}))"
          >{{ copyLabel('headers') }}</button>
          <button
            v-if="!fullscreen"
            type="button"
            class="small llm-btn"
            :data-testid="`llm-expand-headers-${index}`"
            title="全屏查看"
            @click.stop.prevent="expandText('headers', '请求头')"
          >全屏</button>
        </span>
      </summary>
      <pre class="llm-pre" :data-testid="`llm-request-headers-${index}`">{{ formatLlmJson(req.request_headers || {}) }}</pre>
    </details>

    <details class="llm-section" :data-testid="`llm-request-segments-${index}`" :open="fullscreen">
      <summary>
        <span class="llm-summary-text">Prompt 分段（{{ segs.length }}）</span>
      </summary>
      <div class="llm-section-body">
        <div v-if="!segs.length" class="muted llm-segments-empty">无 Prompt 分段记录</div>
        <div
          v-for="(seg, j) in segs"
          :key="(seg.key || 'seg') + '-' + j"
          class="llm-segment"
          :class="{ 'is-empty': !!seg.empty }"
          :data-testid="`llm-request-segment-${index}-${j}`"
        >
          <div class="llm-segment-head">
            <b class="llm-segment-label">{{ seg.label || seg.key || '分段 ' + (j + 1) }}</b>
            <span v-if="segmentSource(seg)" class="llm-chip llm-chip-source">{{ segmentSource(seg) }}</span>
            <span
              v-if="seg.empty"
              class="llm-chip llm-chip-empty"
              :data-testid="`llm-request-segment-empty-${index}-${j}`"
            >空</span>
            <small v-if="seg.message_index !== null && seg.message_index !== undefined" class="muted">
              消息 #{{ seg.message_index }}
            </small>
            <span v-if="!seg.empty && seg.text" class="llm-segment-actions">
              <button
                type="button"
                class="small llm-btn"
                :data-testid="`llm-copy-segment-${index}-${j}`"
                title="复制分段内容"
                @click="copy(`segment-${j}`, () => String(seg.text ?? ''))"
              >{{ copyLabel(`segment-${j}`) }}</button>
              <button
                v-if="!fullscreen"
                type="button"
                class="small llm-btn"
                :data-testid="`llm-expand-segment-${index}-${j}`"
                title="全屏查看"
                @click="expandText('segment', seg.label || seg.key || `分段 ${j + 1}`, j)"
              >全屏</button>
            </span>
          </div>
          <small v-if="seg.note" class="llm-segment-note muted">{{ seg.note }}</small>
          <pre v-if="!seg.empty && seg.text" class="llm-pre">{{ seg.text }}</pre>
          <div v-else class="llm-segment-empty-text">（空）</div>
        </div>
      </div>
    </details>

    <details class="llm-section" :open="fullscreen">
      <summary>
        <span class="llm-summary-text">请求体</span>
        <span class="llm-summary-actions">
          <button
            type="button"
            class="small llm-btn"
            :data-testid="`llm-copy-request-body-${index}`"
            title="复制请求体"
            @click.stop.prevent="copy('request-body', () => formatLlmJson(req.request_body ?? null))"
          >{{ copyLabel('request-body') }}</button>
          <button
            v-if="!fullscreen"
            type="button"
            class="small llm-btn"
            :data-testid="`llm-expand-request-body-${index}`"
            title="全屏查看"
            @click.stop.prevent="expandText('request-body', '请求体')"
          >全屏</button>
        </span>
      </summary>
      <pre class="llm-pre" :data-testid="`llm-request-body-${index}`">{{ formatLlmJson(req.request_body ?? null) }}</pre>
    </details>
    <details
      class="llm-section"
      :open="fullscreen || (index === 0 && hasResponse(req))"
      :data-testid="`llm-request-response-${index}`"
    >
      <summary>
        <span class="llm-summary-text">响应</span>
      </summary>
      <div class="llm-section-body">
        <div v-if="isRunning(req)" class="llm-running-hint" :data-testid="`llm-request-running-${index}`">
          <span class="llm-pulse" aria-hidden="true" />
          <span>请求进行中，完成后自动更新…</span>
        </div>

        <template v-if="parts.content">
          <div class="llm-subhead">
            <small class="llm-sub-label">响应内容</small>
            <span class="llm-summary-actions">
              <button
                type="button"
                class="small llm-btn"
                :data-testid="`llm-copy-response-content-${index}`"
                title="复制响应内容"
                @click="copy('response-content', () => formatLlmContent(parts.content))"
              >{{ copyLabel('response-content') }}</button>
              <button
                v-if="!fullscreen"
                type="button"
                class="small llm-btn"
                :data-testid="`llm-expand-response-content-${index}`"
                title="全屏查看"
                @click="expandText('response-content', '响应内容')"
              >全屏</button>
            </span>
          </div>
          <pre class="llm-pre" :data-testid="`llm-request-response-content-${index}`">{{ formatLlmContent(parts.content) }}</pre>
        </template>

        <details
          v-if="parts.reasoning"
          class="llm-subdetails"
          :data-testid="`llm-request-response-reasoning-${index}`"
          :open="fullscreen"
        >
          <summary>
            <span class="llm-summary-text">思考过程</span>
            <span class="llm-summary-actions">
              <button
                type="button"
                class="small llm-btn"
                :data-testid="`llm-copy-reasoning-${index}`"
                title="复制思考过程"
                @click.stop.prevent="copy('reasoning', () => formatLlmContent(parts.reasoning))"
              >{{ copyLabel('reasoning') }}</button>
              <button
                v-if="!fullscreen"
                type="button"
                class="small llm-btn"
                :data-testid="`llm-expand-reasoning-${index}`"
                title="全屏查看"
                @click.stop.prevent="expandText('reasoning', '思考过程')"
              >全屏</button>
            </span>
          </summary>
          <pre class="llm-pre">{{ formatLlmContent(parts.reasoning) }}</pre>
        </details>

        <div
          v-if="parts.toolCalls"
          class="llm-subblock"
          :data-testid="`llm-request-response-tool-calls-${index}`"
        >
          <div class="llm-subhead">
            <small class="llm-sub-label">工具调用</small>
            <span class="llm-summary-actions">
              <button
                type="button"
                class="small llm-btn"
                :data-testid="`llm-copy-tool-calls-${index}`"
                title="复制工具调用"
                @click="copy('tool-calls', () => formatLlmJson(parts.toolCalls))"
              >{{ copyLabel('tool-calls') }}</button>
              <button
                v-if="!fullscreen"
                type="button"
                class="small llm-btn"
                :data-testid="`llm-expand-tool-calls-${index}`"
                title="全屏查看"
                @click="expandText('tool-calls', '工具调用')"
              >全屏</button>
            </span>
          </div>
          <pre class="llm-pre">{{ formatLlmJson(parts.toolCalls) }}</pre>
        </div>

        <div
          v-if="parts.finishReason || parts.model"
          class="llm-response-meta muted"
        >
          <span v-if="parts.finishReason">finish_reason：{{ parts.finishReason }}</span>
          <span v-if="parts.model">model：{{ parts.model }}</span>
        </div>

        <details
          v-if="parts.hasRaw"
          class="llm-subdetails"
          :data-testid="`llm-request-response-raw-${index}`"
          :open="fullscreen"
        >
          <summary>
            <span class="llm-summary-text">响应原始 JSON</span>
            <span class="llm-summary-actions">
              <button
                type="button"
                class="small llm-btn"
                :data-testid="`llm-copy-response-raw-${index}`"
                title="复制响应原始 JSON"
                @click.stop.prevent="copy('response-raw', () => formatLlmJson(parts.raw))"
              >{{ copyLabel('response-raw') }}</button>
              <button
                v-if="!fullscreen"
                type="button"
                class="small llm-btn"
                :data-testid="`llm-expand-response-raw-${index}`"
                title="全屏查看"
                @click.stop.prevent="expandText('response-raw', '响应原始 JSON')"
              >全屏</button>
            </span>
          </summary>
          <pre class="llm-pre">{{ formatLlmJson(parts.raw) }}</pre>
        </details>

        <div
          v-if="!isRunning(req) && !hasResponse(req) && !req.error"
          class="muted llm-response-none"
        >暂无响应内容</div>
      </div>
    </details>
  </article>
</template>
<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import type { LlmRequestLog } from '../api/types'
import { copyText } from '../utils/clipboard'
import {
  LLM_COPY_FEEDBACK_MS,
  durationText,
  formatLlmContent,
  formatLlmJson,
  hasResponse,
  isRunning,
  llmCardCopyText,
  requestTitle,
  responseParts,
  segmentSource,
  segmentsOf,
  statusKey,
  statusLabel,
  type LlmTextSection,
} from '../utils/llmRequest'

const props = withDefaults(
  defineProps<{
    req: LlmRequestLog
    index: number
    fullscreen?: boolean
  }>(),
  { fullscreen: false },
)

const emit = defineEmits<{
  (e: 'expand-card'): void
  (
    e: 'expand-text',
    payload: { section: LlmTextSection; title: string; segmentIndex?: number },
  ): void
}>()

const parts = computed(() => responseParts(props.req))
const segs = computed(() => segmentsOf(props.req))

type CopyState = 'ok' | 'fail'
const feedback = ref<Record<string, CopyState>>({})
const timers = new Map<string, number>()

function copyLabel(key: string): string {
  const state = feedback.value[key]
  if (state === 'ok') return '已复制'
  if (state === 'fail') return '复制失败'
  return '复制'
}

async function copy(key: string, getText: () => string) {
  let ok = false
  try {
    ok = await copyText(getText())
  } catch {
    ok = false
  }
  feedback.value = { ...feedback.value, [key]: ok ? 'ok' : 'fail' }
  const prev = timers.get(key)
  if (prev !== undefined) window.clearTimeout(prev)
  const timer = window.setTimeout(() => {
    const next = { ...feedback.value }
    delete next[key]
    feedback.value = next
    timers.delete(key)
  }, LLM_COPY_FEEDBACK_MS)
  timers.set(key, timer)
}

function copyCard() {
  void copy('card', () => llmCardCopyText(props.req, props.index))
}

function expandText(section: LlmTextSection, title: string, segmentIndex?: number) {
  emit('expand-text', { section, title, segmentIndex })
}

onBeforeUnmount(() => {
  timers.forEach((timer) => window.clearTimeout(timer))
  timers.clear()
})
</script>
<style scoped>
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
.llm-card.is-fullscreen {
  border-radius: 14px;
  padding: 14px 16px;
  gap: 10px;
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
.llm-card-actions {
  display: inline-flex;
  align-items: center;
  gap: 5px;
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
.llm-error-box {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.llm-btn {
  padding: 2px 8px;
  font-size: 11.5px;
  line-height: 1.5;
  border-radius: 7px;
  color: #32588c;
  background: #f7faff;
  border-color: #d9e4f5;
  white-space: nowrap;
}
.llm-btn:hover {
  color: #2455cc;
  background: #eef3ff;
  border-color: #c5d6f7;
}
.llm-section {
  border: 1px solid #e2e9f4;
  border-radius: 9px;
  background: #fff;
  padding: 5px 9px;
  min-width: 0;
}
.llm-section > summary,
.llm-subdetails > summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
  color: #32588c;
  font-size: 12px;
  list-style: none;
}
.llm-section > summary {
  padding: 3px 0;
}
.llm-section > summary::-webkit-details-marker,
.llm-subdetails > summary::-webkit-details-marker {
  display: none;
}
.llm-section > summary::before,
.llm-subdetails > summary::before {
  content: '▸';
  flex: none;
  color: #6b8bb5;
  font-size: 10px;
  line-height: 1;
}
.llm-section[open] > summary::before,
.llm-subdetails[open] > summary::before {
  content: '▾';
}
.llm-summary-text {
  flex: 1;
  min-width: 0;
}
.llm-summary-actions {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 5px;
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
.llm-subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.llm-sub-label {
  display: block;
  color: #6b7c93;
  margin-bottom: 2px;
}.llm-pre {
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
.llm-segment-actions {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-left: auto;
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