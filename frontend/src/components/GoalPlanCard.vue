<template>
  <section class="panel goal-plan-panel" data-testid="goal-plan-card">
    <div class="row goal-plan-head" style="justify-content: space-between; align-items: baseline; gap: 8px">
      <span class="goal-plan-title">
        <b>◈ 协调者计划</b>
        <span v-if="viewing?.plan_version" class="tag goal-plan-version" data-testid="goal-plan-version">v{{ viewing.plan_version }}</span>
        <span v-if="viewingHistory" class="tag warn" data-testid="goal-plan-viewing-old">历史版本</span>
      </span>
      <span class="goal-plan-head-right">
        <small v-if="viewing" class="muted" data-testid="goal-plan-meta">{{ planMeta }}</small>
        <button
          v-if="goalId && latestPlan"
          type="button"
          class="small goal-plan-history-btn"
          data-testid="goal-plan-history-btn"
          :aria-expanded="historyOpen"
          @click="toggleHistory"
        >{{ historyOpen ? '收起历史' : historyLabel }}</button>
      </span>
    </div>
    <p v-if="historyError" class="error-text" data-testid="goal-plan-history-error">{{ historyError }}</p>
    <div v-if="historyOpen" class="goal-plan-history" data-testid="goal-plan-history">
      <p v-if="historyLoading" class="muted" data-testid="goal-plan-history-loading">加载历史版本…</p>
      <p v-else-if="!historyItems.length" class="muted" data-testid="goal-plan-history-empty">暂无历史版本</p>
      <div v-else class="goal-plan-history-list">
        <button
          v-for="item in historyItems"
          :key="item.id"
          type="button"
          class="goal-plan-history-item"
          :class="{ on: viewingId === item.id }"
          :data-testid="`goal-plan-history-item-${item.plan_version}`"
          @click="selectVersion(item)"
        >
          <b>v{{ item.plan_version }}</b>
          <span class="goal-plan-history-summary">{{ itemSummary(item) || '（未填写摘要）' }}</span>
          <small class="muted">{{ item.created_at ? fmtDateTime(item.created_at) : '' }}</small>
        </button>
      </div>
      <button
        v-if="viewingHistory"
        type="button"
        class="small goal-plan-back-latest"
        data-testid="goal-plan-back-latest"
        @click="backToLatest"
      >回到最新版本</button>
    </div>
    <template v-if="viewing">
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
import { computed, ref, watch } from 'vue'
import { listGoalPlans } from '../api/client'
import type { AgentPlan, AgentRun } from '../api/types'
import { fmtDateTime } from '../utils/format'

const props = defineProps<{
  /** 最新协调者计划（goal.latest_plan；write_plan 通过 goal.plan 事件触发刷新） */
  latestPlan: AgentRun | null
  /** 目标 id：提供后可查看计划版本历史 */
  goalId?: number | null
}>()

const historyOpen = ref(false)
const historyLoading = ref(false)
const historyError = ref('')
const historyItems = ref<AgentRun[]>([])
const historyTotal = ref(0)
const historyLoaded = ref(false)
/** 当前选中的历史版本 id；为空表示查看最新版 */
const selectedId = ref<number | null>(null)

const viewing = computed<AgentRun | null>(() => {
  if (selectedId.value != null) {
    const hit = historyItems.value.find((it) => it.id === selectedId.value)
    if (hit) return hit
  }
  return props.latestPlan
})
const viewingId = computed(() => viewing.value?.id ?? null)
const viewingHistory = computed(() => !!viewing.value && !!props.latestPlan && viewing.value.id !== props.latestPlan.id)

const planResult = computed(() => (viewing.value?.result || {}) as Partial<AgentPlan>)
const planSummary = computed(() => String(planResult.value.summary || ''))
const planIdeas = computed(() => (Array.isArray(planResult.value.ideas) ? planResult.value.ideas : []))
const planNextSteps = computed(() => (Array.isArray(planResult.value.next_steps) ? planResult.value.next_steps : []))
const planMeta = computed(() => {
  const p = viewing.value
  if (!p) return ''
  const at = p.created_at ? fmtDateTime(p.created_at) : ''
  const prefix = viewingHistory.value ? '更新于' : '更新于'
  return [at ? `${prefix} ${at}` : '', p.model ? `模型 ${p.model}` : ''].filter(Boolean).join(' · ')
})
const historyLabel = computed(() => {
  const n = historyLoaded.value ? historyTotal.value : 0
  return n ? `历史版本（${n}）` : '历史版本'
})

function itemSummary(run: AgentRun): string {
  return String((run.result as Partial<AgentPlan> | undefined)?.summary || '').trim()
}

async function loadHistory() {
  if (!props.goalId) return
  historyLoading.value = true
  historyError.value = ''
  try {
    const res = await listGoalPlans(props.goalId, 50)
    historyItems.value = Array.isArray(res?.items) ? res.items : []
    historyTotal.value = Number(res?.total ?? historyItems.value.length) || 0
    historyLoaded.value = true
  } catch (e: any) {
    historyError.value = e?.message || '加载历史版本失败'
  } finally {
    historyLoading.value = false
  }
}

async function toggleHistory() {
  historyOpen.value = !historyOpen.value
  if (historyOpen.value && !historyLoaded.value) await loadHistory()
}

function selectVersion(item: AgentRun) {
  if (props.latestPlan && item.id === props.latestPlan.id) selectedId.value = null
  else selectedId.value = item.id
}

function backToLatest() {
  selectedId.value = null
}

// 新版本写入（goal.plan 事件刷新 latestPlan）后：回到最新版并让历史在下次展开时重新加载
watch(
  () => props.latestPlan?.id,
  () => {
    selectedId.value = null
    historyLoaded.value = false
    historyItems.value = []
    if (historyOpen.value) void loadHistory()
  },
)

watch(
  () => props.goalId,
  () => {
    selectedId.value = null
    historyLoaded.value = false
    historyItems.value = []
    historyOpen.value = false
  },
)
</script>

<style scoped>
.goal-plan-panel { margin-top: 10px; }
.goal-plan-head { flex-wrap: wrap; }
.goal-plan-title { display: inline-flex; align-items: center; gap: 6px; }
.goal-plan-head-right { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.goal-plan-version { font-weight: 600; }
.goal-plan-history { margin: 8px 0 4px; padding: 8px; border: 1px solid #dfe7f1; border-radius: 6px; background: #f8fbff; }
.goal-plan-history-list { display: flex; flex-direction: column; gap: 4px; }
.goal-plan-history-item { display: flex; align-items: baseline; gap: 8px; width: 100%; text-align: left; padding: 5px 8px; border: 1px solid transparent; border-radius: 4px; background: transparent; cursor: pointer; color: #395576; }
.goal-plan-history-item:hover { background: #eef4fb; }
.goal-plan-history-item.on { border-color: #9dbbe0; background: #e6f0fb; }
.goal-plan-history-summary { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.goal-plan-back-latest { margin-top: 6px; }
.goal-plan-summary { margin: 8px 0 6px; color: #2c4a70; white-space: pre-wrap; }
.goal-plan-ideas > summary { cursor: pointer; color: #32588c; font-size: 12.5px; }
.goal-plan-ideas ul, .goal-plan-next ol { margin: 6px 0 0; padding-left: 20px; color: #395576; }
.goal-plan-ideas li, .goal-plan-next li { margin: 3px 0; }
.goal-plan-next { margin-top: 8px; }
</style>
