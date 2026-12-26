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
        <LlmRequestCard
          v-for="(req, i) in list"
          :key="req.id ?? i"
          :req="req"
          :index="i"
          @expand-card="openCardFullscreen(i)"
          @expand-text="(payload) => openTextFullscreen(i, payload)"
        />
      </div>

      <LlmFullscreenOverlay
        v-model="fullscreenOpen"
        :title="fullscreenTitle"
        :variant="fullscreen?.kind === 'text' ? 'text' : 'card'"
        :text="fullscreen?.kind === 'text' ? fullscreenText : null"
      >
        <LlmRequestCard
          v-if="fullscreen?.kind === 'card' && fullscreenReq"
          :req="fullscreenReq"
          :index="fullscreen.index"
          fullscreen
        />
        <div v-else class="muted llm-fs-empty">该请求记录已不存在</div>
      </LlmFullscreenOverlay>
    </div>
  </el-dialog>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { LlmRequestLog } from '../api/types'
import LlmFullscreenOverlay from './LlmFullscreenOverlay.vue'
import LlmRequestCard from './LlmRequestCard.vue'
import { requestTitle, textSectionContent, type LlmTextSection } from '../utils/llmRequest'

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

interface FullscreenTextPayload {
  section: LlmTextSection
  title: string
  segmentIndex?: number
}

type FullscreenState =
  | { kind: 'card'; index: number; requestId: any; title: string }
  | {
      kind: 'text'
      index: number
      requestId: any
      section: LlmTextSection
      segmentIndex?: number
      title: string
    }

const fullscreen = ref<FullscreenState | null>(null)

const fullscreenOpen = computed({
  get: () => !!fullscreen.value,
  set: (value: boolean) => {
    if (!value) fullscreen.value = null
  },
})

function resolveRequest(index: number, requestId: any): LlmRequestLog | null {
  const arr = list.value
  if (requestId !== null && requestId !== undefined) {
    const found = arr.find((r) => r && r.id === requestId)
    if (found) return found
  }
  return arr[index] ?? null
}

const fullscreenReq = computed<LlmRequestLog | null>(() => {
  const fs = fullscreen.value
  if (!fs) return null
  return resolveRequest(fs.index, fs.requestId)
})

const fullscreenTitle = computed(() => {
  const fs = fullscreen.value
  if (!fs) return ''
  const req = fullscreenReq.value
  const base = req ? requestTitle(req, fs.index) : fs.title
  if (fs.kind === 'card') return `${base} · 全屏查看`
  return `${base} · ${fs.title}`
})

const fullscreenText = computed(() => {
  const fs = fullscreen.value
  const req = fullscreenReq.value
  if (!fs || fs.kind !== 'text' || !req) return ''
  return textSectionContent(req, fs.section, fs.segmentIndex)
})

function openCardFullscreen(index: number) {
  const req = list.value[index]
  if (!req) return
  fullscreen.value = {
    kind: 'card',
    index,
    requestId: req.id !== undefined ? req.id : null,
    title: requestTitle(req, index),
  }
}

function openTextFullscreen(index: number, payload: FullscreenTextPayload) {
  const req = list.value[index]
  if (!req) return
  fullscreen.value = {
    kind: 'text',
    index,
    requestId: req.id !== undefined ? req.id : null,
    section: payload.section,
    segmentIndex: payload.segmentIndex,
    title: payload.title,
  }
}

watch(
  () => props.modelValue,
  (value) => {
    if (!value) fullscreen.value = null
  },
)

watch(fullscreenReq, (req) => {
  if (fullscreen.value && !req) fullscreen.value = null
})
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
.llm-fs-empty {
  padding: 24px;
  text-align: center;
}
</style>