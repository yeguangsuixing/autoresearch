<template>
  <div class="context-meter" data-testid="chat-context-meter">
    <div class="context-meter-head">
      <span class="context-meter-title">上下文</span>
      <span class="context-meter-summary" data-testid="chat-context-summary">{{ summaryText }}</span>
      <button
        v-if="showCompact"
        type="button"
        class="small context-meter-btn"
        data-testid="chat-compact-btn"
        :disabled="compactDisabled"
        :title="configured ? '把较早的消息压缩为摘要，保留最近若干条原文' : '请先在个人 Agent 设置中配置模型与上下文窗口'"
        @click="onCompact"
      >
        {{ compacting ? '压缩中…' : '手动压缩' }}
      </button>
    </div>
    <div class="context-meter-bar" data-testid="chat-context-bar" role="img" :aria-label="summaryText">
      <span
        v-for="seg in segments"
        :key="seg.key"
        class="context-meter-seg"
        :data-testid="'chat-context-seg-' + seg.key"
        :style="{ width: seg.width + '%', background: seg.color }"
        :title="seg.title"
      />
      <span
        v-if="freeWidth > 0"
        class="context-meter-seg"
        data-testid="chat-context-seg-free"
        :style="{ width: freeWidth + '%', background: FREE_COLOR }"
        :title="freeTitle"
      />
    </div>
    <div class="context-meter-legend">
      <span
        v-for="seg in segments"
        :key="seg.key"
        class="context-meter-legend-item"
        :data-testid="'chat-context-legend-' + seg.key"
      >
        <i :style="{ background: seg.color }" />{{ seg.label }} {{ seg.percent }}%
      </span>
      <span v-if="configured" class="context-meter-legend-item" data-testid="chat-context-legend-free">
        <i :style="{ background: FREE_COLOR }" />剩余 {{ freePercent }}%
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  usage?: any
  compacting?: boolean
  disabled?: boolean
  /** 是否显示「手动压缩」按钮；模型训练专家等只读展示场景可关闭（默认显示，保持 ChatView 行为不变） */
  showCompact?: boolean
}>(), { showCompact: true })

const emit = defineEmits<{ (e: 'compact'): void }>()

const PART_COLORS: Record<string, string> = {
  system: '#6c5ce7',
  tools: '#f59e0b',
  context: '#10b981',
  summary: '#e17055',
  messages: '#0984e3',
}
const FREE_COLOR = '#e5e7eb'

function colorOf(key: string): string {
  return PART_COLORS[key] || '#94a3b8'
}

const configured = computed(() => !!props.usage?.configured)
const total = computed(() => {
  const n = Number(props.usage?.total || 0)
  return Number.isFinite(n) && n > 0 ? n : 0
})
const used = computed(() => {
  const n = Number(props.usage?.used || 0)
  return Number.isFinite(n) && n > 0 ? n : 0
})
const percent = computed(() => {
  const raw = Number(props.usage?.percent)
  if (Number.isFinite(raw)) return raw
  return total.value > 0 ? Math.round((used.value / total.value) * 1000) / 10 : 0
})
const summaryText = computed(() =>
  configured.value
    ? `已用 ${used.value} / ${total.value} tokens（${percent.value}%）`
    : '未配置上下文窗口',
)
const compactDisabled = computed(() => !!props.compacting || !!props.disabled || !configured.value)

const segments = computed(() => {
  const rawParts = Array.isArray(props.usage?.parts) ? props.usage.parts : []
  const denom = total.value > 0 ? Math.max(total.value, used.value) : 0
  return rawParts.map((p: any) => {
    const key = String(p?.key ?? '')
    const label = String(p?.label ?? key)
    const tokens = Number(p?.tokens || 0)
    const pct = Number(p?.percent)
    const partPercent = Number.isFinite(pct)
      ? pct
      : total.value > 0
        ? Math.round((tokens / total.value) * 1000) / 10
        : 0
    const width = denom > 0 ? Math.min(100, Math.max(0, (tokens / denom) * 100)) : 0
    return {
      key,
      label,
      tokens,
      percent: partPercent,
      color: colorOf(key),
      width: Math.round(width * 1000) / 1000,
      title: `${label}: ${tokens} tokens (${partPercent}%)`,
    }
  })
})

const freeWidth = computed(() => {
  if (total.value <= 0) return 100
  if (used.value >= total.value) return 0
  return Math.round(((total.value - used.value) / total.value) * 100000) / 1000
})
const freePercent = computed(() => {
  if (total.value <= 0) return 0
  return Math.round(Math.max(0, 100 - percent.value) * 10) / 10
})
const freeTitle = computed(() => {
  if (total.value <= 0) return '未配置上下文窗口'
  return `剩余: ${Math.max(0, total.value - used.value)} tokens (${freePercent.value}%)`
})

function onCompact() {
  if (compactDisabled.value) return
  emit('compact')
}
</script>

<style scoped>
.context-meter {
  border: 1px solid #e2e9f4;
  border-radius: 10px;
  background: #fbfdff;
  padding: 7px 9px;
  margin: 6px 0 2px;
  min-width: 0;
}
.context-meter-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.context-meter-title {
  font-size: 12px;
  font-weight: 600;
  color: #1c2f4a;
  flex: 0 0 auto;
}
.context-meter-summary {
  flex: 1 1 180px;
  min-width: 0;
  font-size: 12px;
  color: #42546c;
  overflow-wrap: anywhere;
}
.context-meter-btn {
  flex: 0 0 auto;
  white-space: nowrap;
  padding: 2px 9px;
  font-size: 12px;
}
.context-meter-bar {
  display: flex;
  align-items: stretch;
  height: 9px;
  margin-top: 6px;
  border-radius: 999px;
  overflow: hidden;
  background: #e5e7eb;
}
.context-meter-seg {
  display: block;
  height: 100%;
  flex: 0 0 auto;
  transition: width 0.25s ease;
}
.context-meter-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 10px;
  margin-top: 5px;
  font-size: 11.5px;
  color: #52657d;
  min-width: 0;
}
.context-meter-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.context-meter-legend-item i {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 3px;
  flex: 0 0 9px;
}
@media (max-width: 520px) {
  .context-meter-legend-item {
    white-space: normal;
  }
}
</style>
