<template>
  <section class="panel goal-plan-panel" data-testid="goal-plan-card">
    <div class="row" style="justify-content: space-between; align-items: baseline; gap: 8px">
      <b>◈ 协调者计划</b>
      <small v-if="latestPlan" class="muted" data-testid="goal-plan-meta">{{ planMeta }}</small>
    </div>
    <template v-if="latestPlan">
      <p class="goal-plan-summary" data-testid="goal-plan-summary">{{ planSummary || '（协调者未填写计划摘要）' }}</p>
      <details v-if="planIdeas.length" class="goal-plan-ideas" data-testid="goal-plan-ideas">
        <summary>候选方向（{{ planIdeas.length }}）</summary>
        <ul>
          <li v-for="(idea, i) in planIdeas" :key="i" data-testid="goal-plan-idea">
            <b>{{ idea.title }}</b><span v-if="idea.change && idea.change !== idea.title">：{{ idea.change }}</span>
          </li>
        </ul>
      </details>
      <div v-if="planNextSteps.length" class="goal-plan-next" data-testid="goal-plan-next">
        <small class="muted">下一步</small>
        <ol><li v-for="(step, i) in planNextSteps" :key="i">{{ step }}</li></ol>
      </div>
    </template>
    <p v-else class="muted" data-testid="goal-plan-empty">协调者尚未写入计划</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { AgentPlan, AgentRun } from '../api/types'
import { fmtDateTime } from '../utils/format'

const props = defineProps<{
  /** 最新协调者计划（goal.latest_plan；write_plan 通过 goal.plan 事件触发刷新） */
  latestPlan: AgentRun | null
}>()

const planResult = computed(() => (props.latestPlan?.result || {}) as Partial<AgentPlan>)
const planSummary = computed(() => String(planResult.value.summary || ''))
const planIdeas = computed(() => (Array.isArray(planResult.value.ideas) ? planResult.value.ideas : []))
const planNextSteps = computed(() => (Array.isArray(planResult.value.next_steps) ? planResult.value.next_steps : []))
const planMeta = computed(() => {
  const p = props.latestPlan
  if (!p) return ''
  const at = p.created_at ? fmtDateTime(p.created_at) : ''
  return [at ? `更新于 ${at}` : '', p.model ? `模型 ${p.model}` : ''].filter(Boolean).join(' · ')
})
</script>

<style scoped>
.goal-plan-panel { margin-top: 10px; }
.goal-plan-summary { margin: 8px 0 6px; color: #2c4a70; white-space: pre-wrap; }
.goal-plan-ideas > summary { cursor: pointer; color: #32588c; font-size: 12.5px; }
.goal-plan-ideas ul, .goal-plan-next ol { margin: 6px 0 0; padding-left: 20px; color: #395576; }
.goal-plan-ideas li, .goal-plan-next li { margin: 3px 0; }
.goal-plan-next { margin-top: 8px; }
</style>
