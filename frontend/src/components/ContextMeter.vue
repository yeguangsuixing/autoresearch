<template>
  <div
    class="context-meter"
    :class="['context-meter-' + warningInfo.level, { 'context-meter-is-collapsed': collapsed }]"
    :data-testid="collapsed ? 'chat-context-collapsed' : 'context-meter'"
    :data-warning-level="warningInfo.level"
    :role="collapsed ? 'button' : undefined"
    :tabindex="collapsed ? 0 : undefined"
    :aria-expanded="collapsed ? 'false' : undefined"
    :aria-label="collapsed ? collapsedLabel : undefined"
    :title="collapsed ? '点击展开上下文详情' : undefined"
    @click="collapsed ? emit('toggle') : undefined"
    @keydown.enter.prevent="collapsed ? emit('toggle') : undefined"
    @keydown.space.prevent="collapsed ? emit('toggle') : undefined"
  >
    <div v-if="collapsed" class="context-meter-collapsed">
      <span class="context-meter-collapsed-text"><template v-if="configured">上下文 {{ percentLabel }}%</template><template v-else>上下文未配置</template></span>
      <span class="context-meter-collapsed-hint">展开</span>
    </div>
    <div v-else class="context-meter-body" data-testid="chat-context-meter">
      <div class="context-meter-head">
        <span class="context-meter-title">上下文</span>
        <span class="context-meter-summary" data-testid="chat-context-summary"><template v-if="configured">已用 {{ used }} / {{ total }} tokens（<span
            class="context-meter-percent"
            :class="'level-' + warningInfo.level"
            data-testid="context-percent"
          >{{ percent }}%</span>）</template><template v-else>未配置上下文窗口</template></span>
        <button
          v-if="showCompact"
          type="button"
          class="small context-meter-btn"
          :data-testid="compactTestId"
          :disabled="compactDisabled"
          :title="configured ? '把较早的消息压缩为摘要，保留最近若干条原文' : '请先在个人 Agent 设置中配置模型与上下文窗口'"
          @click="onCompact"
        >
          {{ compacting ? '压缩中…' : confirmCompact ? '立即压缩' : '手动压缩' }}
        </button>
      </div>
      <div
        v-if="warningInfo.warning"
        class="context-meter-warning"
        :class="warningInfo.level"
        data-testid="context-warning"
        :data-level="warningInfo.level"
        role="status"
      >
        {{ warningInfo.text }}
      </div>
      <div v-if="thinkingTokens > 0" class="context-meter-thinking" data-testid="chat-context-thinking">
        上次思考 {{ thinkingTokens }} tokens（输出，不计入输入）
      </div>
      <details v-if="calc" class="context-meter-calc" data-testid="chat-context-calc">
        <summary>计算方式</summary>
        <span class="context-meter-calc-text">{{ calcText }}</span>
      </details>
    </div>
    <div
      class="context-meter-bar"
      :class="'level-' + warningInfo.level"
      data-testid="chat-context-bar"
      role="img"
      :aria-label="summaryText"
      :title="collapsed ? undefined : '点击收起上下文详情'"
      @click.stop="emit('toggle')"
    >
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
      <span
        v-if="showMarks && warningInfo.threshold <= 100"
        class="context-meter-mark mark-warn"
        data-testid="context-mark-warn"
        :style="{ left: warningInfo.threshold + '%' }"
        :title="'预警阈值 ' + warningInfo.threshold + '%'"
      />
      <span
        v-if="showMarks && compactPercent != null && compactPercent <= 100"
        class="context-meter-mark mark-compact"
        data-testid="context-mark-compact"
        :style="{ left: compactPercent + '%' }"
        :title="'压缩触发 ' + compactPercent + '%'"
      />
    </div>
    <div v-if="!collapsed" class="context-meter-legend">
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
import { resolveContextWarning } from '../utils/contextWarning'

const props = withDefaults(defineProps<{
  usage?: any
  compacting?: boolean
  disabled?: boolean
  /** 是否显示压缩按钮；只读或不可操作场景可关闭（默认显示，保持 ChatView 行为不变） */
  showCompact?: boolean
  /** 点击后先弹出确认框（文案「立即压缩」）；默认 false 保持 ChatView 直接触发 compact 事件 */
  confirmCompact?: boolean
  /** 压缩按钮 data-testid，协调者 / 模型训练专家可传入独立标识；默认沿用 chat-compact-btn */
  compactTestId?: string
  /** 收起时只保留一行极简用量与颜色条，点击后由父组件切换展开 */
  collapsed?: boolean
}>(), { showCompact: true, confirmCompact: false, compactTestId: 'chat-compact-btn', collapsed: false })

const emit = defineEmits<{ (e: 'compact'): void; (e: 'toggle'): void }>()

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
const percentLabel = computed(() => Math.round(percent.value))
const collapsedLabel = computed(() =>
  configured.value
    ? `上下文已用 ${percentLabel.value}%，点击展开详情`
    : '上下文未配置，点击展开详情',
)
const compactDisabled = computed(() => !!props.compacting || !!props.disabled || !configured.value)

// 70% 预警 / 压缩阈值 critical：优先使用后端 warning_level，旧响应按 percent 与 compact_ratio 推断
const warningInfo = computed(() => resolveContextWarning(props.usage))
const compactPercent = computed(() => warningInfo.value.compactPercent)
// 配置了上下文窗口且知道压缩触发比例时，在占用条上标出 70% 与压缩触发刻度
const showMarks = computed(() => configured.value && compactPercent.value != null)

// 最近一次思考的 token：属于输出侧，单独一行展示，不进入占用条 / 百分比
const thinkingTokens = computed(() => {
  const n = Number(props.usage?.thinking_tokens)
  return Number.isFinite(n) && n > 0 ? Math.round(n) : 0
})

// 计算方式：窗口 − 协议开销 − 输出预留 = 输入预算；后端未给出 calc 时隐藏
const calc = computed(() => {
  const raw = props.usage?.calc
  if (!raw || typeof raw !== 'object') return null
  const window = Number(raw.window)
  const budget = Number(raw.input_budget)
  if (!Number.isFinite(window) || window <= 0) return null
  if (!Number.isFinite(budget) || budget <= 0) return null
  return {
    window,
    protocol: Number(raw.protocol) || 0,
    maxOutput: Number(raw.max_output) || 0,
    thinking: Number(raw.thinking) || 0,
    inputBudget: budget,
    ratio: Number(raw.compact_ratio) || 0,
  }
})
const calcText = computed(() => {
  const c = calc.value
  if (!c) return ''
  return `窗口 ${c.window} − 协议 ${c.protocol} − 输出预留 max(${c.maxOutput}, ${c.thinking}) = 输入预算 ${c.inputBudget}；压缩触发 = 输入预算 × ${c.ratio}`
})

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

async function onCompact() {
  if (compactDisabled.value) return
  if (!props.confirmCompact) {
    emit('compact')
    return
  }
  try {
    const { ElMessageBox } = await import('element-plus/es/components/message-box/index')
    await ElMessageBox.confirm(
      '将把较早对话压缩为摘要，原文仍保留在历史记录中。',
      '立即压缩',
      { confirmButtonText: '立即压缩', cancelButtonText: '取消', type: 'info' },
    )
  } catch {
    // 用户取消确认
    return
  }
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
.context-meter.context-meter-warn {
  border-color: #f5d78e;
  background: #fffdf6;
}
.context-meter.context-meter-critical {
  border-color: #f3b4b4;
  background: #fffafa;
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
.context-meter-percent {
  font-weight: 600;
}
.context-meter-percent.level-warn {
  color: #b45309;
}
.context-meter-percent.level-critical {
  color: #b91c1c;
}
.context-meter-warning {
  margin-top: 5px;
  padding: 4px 8px;
  border-radius: 7px;
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.context-meter-warning.warn {
  color: #92400e;
  background: #fffbeb;
  border: 1px solid #fde68a;
}
.context-meter-warning.critical {
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
}
.context-meter-btn {
  flex: 0 0 auto;
  white-space: nowrap;
  padding: 2px 9px;
  font-size: 12px;
}
.context-meter-thinking {
  margin-top: 3px;
  font-size: 11.5px;
  color: #6b7a90;
}
.context-meter-calc {
  margin-top: 3px;
  font-size: 11.5px;
  color: #6b7a90;
  min-width: 0;
}
.context-meter-calc summary {
  cursor: pointer;
  color: #7a8aa0;
}
.context-meter-calc-text {
  display: block;
  margin-top: 2px;
  overflow-wrap: anywhere;
}
.context-meter-is-collapsed {
  cursor: pointer;
}
.context-meter-is-collapsed .context-meter-bar {
  margin-top: 4px;
}
.context-meter-collapsed {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.context-meter-collapsed-text {
  font-size: 12px;
  color: #42546c;
}
.context-meter-collapsed-hint {
  font-size: 11px;
  color: #7a8aa0;
}
.context-meter-bar {
  position: relative;
  display: flex;
  align-items: stretch;
  height: 9px;
  margin-top: 6px;
  cursor: pointer;
  border-radius: 999px;
  overflow: hidden;
  background: #e5e7eb;
}
.context-meter-bar.level-warn {
  box-shadow: 0 0 0 1px rgba(245, 158, 11, 0.55);
}
.context-meter-bar.level-critical {
  box-shadow: 0 0 0 1px rgba(239, 68, 68, 0.6);
}
.context-meter-seg {
  display: block;
  height: 100%;
  flex: 0 0 auto;
  transition: width 0.25s ease;
}
.context-meter-mark {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  pointer-events: auto;
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.7);
}
.context-meter-mark.mark-warn {
  background: #d97706;
}
.context-meter-mark.mark-compact {
  background: #dc2626;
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
