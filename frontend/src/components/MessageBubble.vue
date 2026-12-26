<template>
  <div class="md-msg" :class="{ 'is-foldable': canFold, 'is-folded': collapsed }">
    <div
      ref="bubbleRef"
      class="bubble"
      :class="{ 'is-collapsed': collapsed }"
      v-bind="$attrs"
      v-html="html"
    />
    <div v-if="canFold" class="msg-fold-bar" :class="{ collapsed }">
      <button
        type="button"
        class="msg-fold-toggle"
        data-testid="msg-fold-toggle"
        :aria-expanded="expanded ? 'true' : 'false'"
        @click="expanded = !expanded"
      >{{ expanded ? '收起 ▴' : '展开全文 ▾' }}</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { isLongMessageHtml, LONG_MESSAGE_HEIGHT } from '../utils/messageFold'
import { renderMermaidIn } from '../utils/mermaidRender'

defineOptions({ inheritAttrs: false })

const props = withDefaults(
  defineProps<{
    /** 已渲染的 Markdown HTML */
    html: string
    /** 流式生成中：不折叠，结束后再按长度/高度判定 */
    streaming?: boolean
    /** 是否允许折叠（用户消息传 false） */
    allowFold?: boolean
  }>(),
  { streaming: false, allowFold: true },
)

const bubbleRef = ref<HTMLElement | null>(null)
const expanded = ref(false)
const measuredLong = ref(false)

const lengthLong = computed(() => isLongMessageHtml(props.html || ''))
const canFold = computed(() => props.allowFold && !props.streaming && (lengthLong.value || measuredLong.value))
const collapsed = computed(() => canFold.value && !expanded.value)

/**
 * nextTick 后只测量一次完整高度：max-height 仅在 .is-collapsed 时生效（600px），
 * 未折叠时 scrollHeight > 600 等价于折叠后 scrollHeight > clientHeight；
 * 同时兼容 overflow 场景（scrollHeight > clientHeight）。jsdom 无布局时两者均为 0，依赖文本长度判定。
 */
function measureHeight() {
  if (!props.allowFold || props.streaming || measuredLong.value) return
  const el = bubbleRef.value
  if (!el) return
  const full = Number(el.scrollHeight) || 0
  const visible = Number(el.clientHeight) || 0
  if (full > LONG_MESSAGE_HEIGHT + 1 || (full > 0 && full > visible)) measuredLong.value = true
}

function scheduleMeasure() {
  nextTick(() => {
    measureHeight()
    renderMermaidIn(bubbleRef.value)
  })
}

watch(
  () => props.html,
  () => {
    expanded.value = false
    measuredLong.value = false
    scheduleMeasure()
  },
)

watch(
  () => props.streaming,
  (isStreaming) => {
    if (isStreaming) expanded.value = false
  },
)

onMounted(scheduleMeasure)
</script>
