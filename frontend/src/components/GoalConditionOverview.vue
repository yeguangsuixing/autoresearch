<template>
  <div id="goal-overview" class="cond-overview goal-cond-overview" data-testid="goal-cond-overview">
    <div class="row cond-overview-head">
      <b>◈ 目标条件达成概览</b>
      <small class="muted" data-testid="goal-cond-overview-summary">{{ condOverviewSummary }}</small>
    </div>
    <div v-if="conditionRows.length" class="cond-overview-list">
      <div
        v-for="(r, i) in conditionRows"
        :key="r.id || i"
        class="cond-chip"
        :class="conditionChipClass(r)"
        :data-testid="`goal-cond-chip-${i}`"
        :title="condText(r)"
      >
        <b>{{ condText(r) }}</b>
        <span class="cond-actual">当前最佳 {{ formatConditionActualValue(r, metricDefs) }}</span>
        <span v-if="r.best_serial" class="muted">EXP-{{ r.best_serial }}</span>
        <span class="cond-state" :class="conditionStateClass(r)">{{ conditionIcon(r) }}</span>
      </div>
    </div>
    <small v-else class="muted" data-testid="goal-cond-overview-empty">本目标未设置按测试集条件</small>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { GoalDetail } from '../api/types'
import {
  conditionChipClass,
  conditionIcon,
  conditionStateClass,
  conditionSummary,
  formatConditionActualValue,
  metricDefByKey,
} from '../utils/metricFormat'

const props = defineProps<{
  /** 当前目标详情（取 best / top / condition_results / conditions / best_test_metrics） */
  goal: GoalDetail
  /** 逐条条件核对结果（父页面按后端 condition_results 或本地推导） */
  conditionRows: any[]
  /** 当前最佳是否已有实测值（全 null 表示尚无基线实验） */
  hasBest: boolean
  /** 指标定义 */
  metricDefs: any[]
}>()

function condText(c: any): string {
  if (!c) return ''
  if (c.text) return String(c.text)
  const def = metricDefByKey(props.metricDefs, c.metric)
  return conditionSummary({ ...c, metric_label: c.metric_label || def?.label || def?.name || c.metric })
}

/** 已满足条件数 */
const satisfiedConditionCount = computed(
  () => props.conditionRows.filter((r: any) => conditionStateClass(r) === 'cond-ok').length,
)

/** 顶部「目标条件达成概览」右侧汇总：已满足条件数 + 基线实验 */
const condOverviewSummary = computed(() => {
  const rows = props.conditionRows
  const baseline = props.hasBest ? `当前最佳实验 EXP-${props.goal?.top}` : '尚无基线实验'
  // 目标持续优化仅在「研究中」生效：当前最佳已达标（target_met）时提示仍在继续优化
  const continuing = props.goal?.continue_optimizing === true && props.goal?.state === '研究中'
  const suffix = continuing && props.goal?.target_met ? ' · 已达标 · 持续优化中' : ''
  if (!rows.length) return baseline + suffix
  return `已满足 ${satisfiedConditionCount.value}/${rows.length} 条件 · ${baseline}` + suffix
})
</script>

<style scoped>
.cond-overview {
  margin: 6px 0 8px;
  padding: 8px 10px;
  border: 1px solid #d9e5f4;
  background: #fafcff;
  border-radius: 10px;
}
.cond-overview-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}
.cond-chip {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  padding: 4px 9px;
  border-radius: 9px;
  border: 1px solid #d9e5f4;
  background: #fff;
  max-width: 100%;
}
.cond-chip b {
  font-weight: 600;
  color: #1c2b44;
}
.cond-chip .cond-actual {
  color: #42546c;
}
.cond-chip-ok {
  border-color: #bfe8d8;
  background: #f0fbf6;
}
.cond-chip-fail {
  border-color: #f3c9c4;
  background: #fff4f3;
}
.cond-chip-missing {
  border-color: #dde5ef;
  background: #f6f8fb;
  color: #7a8aa0;
}
.cond-state {
  font-weight: 700;
}
.cond-ok {
  color: #0b7a58;
}
.cond-fail {
  color: #b0322c;
}
.cond-missing {
  color: #7a8aa0;
}
/* 目标详情页顶部区块：比图谱侧栏需要更大留白、全宽展示，chips 允许换行不产生横向溢出 */
.goal-cond-overview {
  margin: 10px 0 12px;
  padding: 10px 12px;
  min-width: 0;
  max-width: 100%;
}
.goal-cond-overview .cond-overview-head {
  justify-content: space-between;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 2px 10px;
}
.goal-cond-overview .cond-overview-head small {
  min-width: 0;
  overflow-wrap: anywhere;
}
.goal-cond-overview .cond-overview-list {
  gap: 8px;
}
.goal-cond-overview .cond-chip {
  max-width: 100%;
  overflow-wrap: anywhere;
}
@media (max-width: 720px) {
  .goal-cond-overview .cond-chip {
    width: 100%;
  }
}
</style>
