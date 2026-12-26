<template>
  <Teleport to="body">
    <div
      v-if="modelValue"
      class="llm-fs-mask"
      data-testid="llm-fullscreen-layer"
      :data-variant="variant"
      @wheel="onMaskWheel"
    >
      <section
        class="llm-fs-panel"
        role="dialog"
        aria-modal="true"
        :aria-label="title"
        data-testid="llm-fullscreen-panel"
      >
        <header class="llm-fs-bar">
          <b class="llm-fs-title" data-testid="llm-fullscreen-title">{{ title }}</b>
          <span class="llm-fs-actions">
            <button
              v-if="copyTextValue !== null"
              type="button"
              class="small llm-fs-btn"
              data-testid="llm-fullscreen-copy"
              title="复制"
              @click="copyFullscreen"
            >{{ copyLabel }}</button>
            <button
              type="button"
              class="small llm-fs-btn"
              data-testid="llm-expand-close"
              title="退出全屏（Esc）"
              @click="close"
            >退出全屏</button>
          </span>
        </header>
        <div
          class="llm-fs-body"
          tabindex="-1"
          :class="{ 'is-raw': copyTextValue !== null }"
          @wheel.stop="onBodyWheel"
        >
          <pre
            v-if="copyTextValue !== null"
            class="llm-fs-pre"
            data-testid="llm-fullscreen-text"
>{{ copyTextValue }}</pre>
          <slot v-else />
        </div>
      </section>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
/**
 * LLM 请求全屏查看层：
 * - variant="text"：显示单段文本（请求体 / 响应原始 JSON / 响应内容 / 分段等），保留复制按钮；
 * - variant="card"：通过默认插槽显示整张卡片内容。
 * Teleport 到 body 下、fixed inset:0，z-index 高于 el-dialog 的 z-index（2000 起）。
 * 打开时 Esc 关闭，滚轮事件不冒泡到下层弹窗，避免下层滚动位置被带乱。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { copyText } from '../utils/clipboard'
import { LLM_COPY_FEEDBACK_MS } from '../utils/llmRequest'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    title: string
    variant?: 'text' | 'card'
    /** 文本模式下的内容；传 null 表示卡片模式（走默认插槽） */
    text?: string | null
  }>(),
  { variant: 'card', text: null },
)

const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const copyTextValue = computed<string | null>(() => {
  if (props.variant !== 'text') return null
  return props.text === null || props.text === undefined ? '' : String(props.text)
})

const copied = ref<'ok' | 'fail' | null>(null)
let resetTimer: number | undefined

const copyLabel = computed(() => {
  if (copied.value === 'ok') return '已复制'
  if (copied.value === 'fail') return '复制失败'
  return '复制'
})

async function copyFullscreen() {
  if (copyTextValue.value === null) return
  let ok = false
  try {
    ok = await copyText(copyTextValue.value)
  } catch {
    ok = false
  }
  copied.value = ok ? 'ok' : 'fail'
  if (resetTimer !== undefined) window.clearTimeout(resetTimer)
  resetTimer = window.setTimeout(() => {
    copied.value = null
    resetTimer = undefined
  }, LLM_COPY_FEEDBACK_MS)
}

function close() {
  emit('update:modelValue', false)
}

function onMaskWheel(event: Event) {
  // 遮罩层本身不滚动：阻止默认滚轮滚动，避免穿透到下层弹窗
  if (typeof event.preventDefault === 'function') event.preventDefault()
}

function onBodyWheel(event: Event) {
  // 内容区滚到头后不再把滚动链传给下层弹窗（overscroll-behavior: contain 之外的双保险）
  if (typeof event.stopPropagation === 'function') event.stopPropagation()
}

function onKeydown(event: KeyboardEvent) {
  if (!props.modelValue) return
  if (event.key === 'Escape' || event.key === 'Esc') {
    if (typeof event.stopPropagation === 'function') event.stopPropagation()
    if (typeof event.preventDefault === 'function') event.preventDefault()
    close()
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (typeof window === 'undefined') return
    if (open) window.addEventListener('keydown', onKeydown, true)
    else window.removeEventListener('keydown', onKeydown, true)
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') window.removeEventListener('keydown', onKeydown, true)
  if (resetTimer !== undefined) window.clearTimeout(resetTimer)
})
</script>

<style scoped>
.llm-fs-mask {
  position: fixed;
  inset: 0;
  z-index: 10000;
  display: flex;
  background: rgba(12, 22, 38, 0.66);
  overscroll-behavior: contain;
}
.llm-fs-panel {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  margin: 16px;
  display: flex;
  flex-direction: column;
  border-radius: 14px;
  background: #fbfdff;
  box-shadow: 0 18px 60px rgba(0, 0, 0, 0.35);
  overflow: hidden;
  color: #33475f;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.llm-fs-bar {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-bottom: 1px solid #e2e9f4;
  background: #fff;
}
.llm-fs-title {
  min-width: 0;
  color: #1c2f4a;
  font-size: 14px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.llm-fs-actions {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.llm-fs-btn {
  padding: 3px 10px;
  font-size: 12px;
  line-height: 1.5;
  border-radius: 8px;
  color: #32588c;
  background: #f7faff;
  border-color: #d9e4f5;
  white-space: nowrap;
}
.llm-fs-btn:hover {
  color: #2455cc;
  background: #eef3ff;
  border-color: #c5d6f7;
}
.llm-fs-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  padding: 14px 16px;
  outline: none;
}
.llm-fs-body.is-raw {
  padding: 0;
  background: #f7faff;
}
.llm-fs-body :deep(.llm-pre) {
  max-height: none;
  overflow: visible;
}
.llm-fs-pre {
  margin: 0;
  min-height: 100%;
  padding: 14px 16px;
  font: 13px/1.65 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: #1c2f4a;
  white-space: pre-wrap;
  word-break: break-word;
  tab-size: 2;
}
</style>