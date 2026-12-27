<template>
  <div class="exp-progress-page" data-testid="exp-progress-page">
    <div class="ep-head">
      <div class="ep-head-main">
        <div class="row" style="gap: 8px; align-items: center; flex-wrap: wrap">
          <h2 style="margin: 0">实验进度详情图</h2>
          <span v-if="dto" class="tag gray" data-testid="ep-title">EXP-{{ dto.experiment.serial }}</span>
          <span v-if="dto" class="tag gray">{{ dto.experiment.kind_name }}</span>
          <span v-if="dto" :class="dto.experiment.mode === 'real' ? 'tag real' : 'tag gray'">
            {{ dto.experiment.mode === 'real' ? '真实训练' : '模拟模式' }}
          </span>
          <span v-if="dto" class="tag gray" data-testid="ep-exec-mode">
            {{ dto.experiment.execution_mode === 'executor' ? '执行者 Agent 监督' : '平台托管' }}
          </span>
        </div>
        <small v-if="dto" class="muted">
          {{ dto.experiment.project_name }} / {{ dto.experiment.goal_name }} · 槽位 {{ dto.experiment.device_text }} ·
          创建 {{ dto.experiment.created_at || '—' }}
          <template v-if="dto.experiment.remote_started_at"> · 训练开始 {{ dto.experiment.remote_started_at }}</template>
          <template v-if="dto.experiment.finished_at"> · 结束 {{ dto.experiment.finished_at }}</template>
        </small>
      </div>
      <div class="row" style="gap: 6px; flex-wrap: wrap">
        <button v-if="dto" class="small" data-testid="ep-back-goal" @click="router.push(`/goals/${dto.experiment.goal_id}`)">
          ← 返回目标
        </button>
        <button class="small" data-testid="ep-refresh" :disabled="loading" @click="refreshNow">立即刷新</button>
        <button class="small" data-testid="ep-auto-toggle" @click="toggleAuto">{{ autoRefresh ? '暂停自动刷新' : '开启自动刷新' }}</button>
      </div>
    </div>

    <div v-if="dto" class="ep-current" :class="'tone-' + dto.outcome" data-testid="ep-current-stage" :data-stage="dto.current_stage.key">
      <div class="ep-current-main">
        <small class="muted">当前阶段</small>
        <b data-testid="ep-current-title">{{ dto.current_stage.title }}</b>
        <span class="tag" :class="currentTagClass" data-testid="ep-current-status">{{ dto.current_stage.status_label }}</span>
        <small class="ep-current-label" data-testid="ep-current-label">{{ dto.outcome_label }}</small>
      </div>
      <div class="ep-current-meta">
        <span v-if="dto.experiment.progress?.label">进度 {{ dto.experiment.progress.label }}</span>
        <span v-if="dto.experiment.result">结果 {{ dto.experiment.result }}</span>
        <span>{{ dto.experiment.live ? '已运行' : '耗时' }} {{ dto.experiment.elapsed_label }}</span>
        <small class="muted" data-testid="ep-updated">最后更新 {{ updatedAt }}</small>
      </div>
    </div>

    <div v-if="loading && !dto" class="empty">加载实验进度详情图…</div>
    <div v-else-if="error" class="failure-box" role="alert" data-testid="ep-error">{{ error }}</div>

    <template v-else-if="dto">
      <ExperimentSequenceDiagram :data="dto" />
      <section class="ep-stages" data-testid="ep-stages">
        <div
          v-for="(s, i) in dto.stages"
          :key="s.key"
          class="ep-stage"
          :class="['status-' + s.status, { 'is-current': i === dto.current_stage.index }]"
          :data-testid="'ep-stage-' + s.key"
          :data-status="s.status"
        >
          <div class="ep-stage-head">
            <span class="ep-stage-num">{{ i + 1 }}</span>
            <b>{{ s.title }}</b>
            <span class="ep-stage-status">{{ s.status_label }}</span>
          </div>
          <small class="ep-stage-summary">{{ s.summary }}</small>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api/client'
import ExperimentSequenceDiagram from '../components/ExperimentSequenceDiagram.vue'

interface ProgressStage {
  key: string
  title: string
  actor: string
  status: string
  status_label: string
  summary: string
  time: string
  note: string
}
interface ProgressDto {
  experiment: {
    id: number
    serial: number
    goal_id: number
    goal_name: string
    project_name: string
    title: string
    kind_name: string
    state: string
    result: string
    mode: 'real' | 'sim'
    execution_mode: 'platform' | 'executor'
    launch_state: string
    remote_status: string
    device_text: string
    created_at: string
    finished_at: string
    remote_started_at: string
    live: boolean
    unstarted: boolean
    progress: { label?: string; percent?: number }
    elapsed_label: string
  }
  stages: ProgressStage[]
  current_stage: { key: string; index: number; title: string; status: string; status_label: string; summary: string; label: string }
  sequence?: {
    actors: { key: string; label: string; full: string }[]
    events: { id: string; from: string; to: string; msg: string; ts: string; kind: string; stage?: string; live?: boolean }[]
    count: number
    live_count: number
  }
  outcome: 'running' | 'success' | 'failed' | 'interrupted'
  outcome_label: string
  server_time: string
  poll_hint_ms: number
}

const route = useRoute()
const router = useRouter()
// 支持 /experiments/:id/progress 与 /goals/:goalId/experiments/:expId/progress 两种路径
const expId = computed(() => {
  const raw = route.params.id ?? route.params.expId ?? route.query.exp_id ?? (route.query.expId as string | undefined)
  const n = Number(Array.isArray(raw) ? raw[0] : raw)
  return Number.isFinite(n) && n > 0 ? n : 0
})

const dto = ref<ProgressDto | null>(null)
const loading = ref(false)
const error = ref('')
const updatedAt = ref('')
const autoRefresh = ref(true)
let timer: number | undefined
let inFlight = false

const currentTagClass = computed(() => {
  const st = dto.value?.current_stage.status || ''
  if (st === 'done') return 'best'
  if (st === 'failed') return 'fail'
  if (st === 'current') return 'run'
  return 'gray'
})

async function refreshNow() {
  const id = expId.value
  if (!id || inFlight) return
  inFlight = true
  loading.value = true
  try {
    const res = await api.get<ProgressDto>(`/experiments/${id}/progress-diagram`)
    if (expId.value !== id) return
    dto.value = res
    error.value = ''
    updatedAt.value = res.server_time || ''
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '加载实验进度详情图失败'
  } finally {
    inFlight = false
    loading.value = false
  }
}

function restartTimer() {
  if (timer) window.clearInterval(timer)
  timer = undefined
  if (!autoRefresh.value || !expId.value) return
  // 运行中的实验短周期轮询（实时更新）；已结束的实验低频兜底刷新（人工重派 / 人工干预后状态变化）
  const live = dto.value?.experiment.live
  const interval = live ? Math.max(1000, dto.value?.poll_hint_ms || 2000) : 15000
  timer = window.setInterval(() => {
    if (!document.hidden) void refreshNow()
  }, interval)
}

function toggleAuto() {
  autoRefresh.value = !autoRefresh.value
  restartTimer()
}

function onPlatformEvent(ev: Event) {
  const detail = (ev as CustomEvent).detail
  if (!detail || !dto.value) return
  if (detail.goal_id !== undefined && Number(detail.goal_id) !== Number(dto.value.experiment.goal_id)) return
  if (detail.type === 'goal.updated' || detail.type === 'goal.chat') void refreshNow()
}

function onVisible() {
  if (!document.hidden && autoRefresh.value) void refreshNow()
}

onMounted(() => {
  void refreshNow()
  restartTimer()
  window.addEventListener('orbit:event', onPlatformEvent)
  document.addEventListener('visibilitychange', onVisible)
})

watch(
  () => route.params.id ?? route.params.expId,
  () => {
    dto.value = null
    error.value = ''
    void refreshNow()
    restartTimer()
  },
)

watch(
  () => dto.value?.experiment.live,
  () => restartTimer(),
)

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
  window.removeEventListener('orbit:event', onPlatformEvent)
  document.removeEventListener('visibilitychange', onVisible)
})
</script>

<style scoped>
.exp-progress-page {
  max-width: 1280px;
  margin: 0 auto;
  padding: 18px 20px 40px;
}
.ep-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px 16px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.ep-head-main { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.ep-current {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  flex-wrap: wrap;
  padding: 12px 16px;
  border-radius: 12px;
  border: 1px solid #d7e3f5;
  background: #f6f9ff;
  margin-bottom: 14px;
}
.ep-current.tone-running { border-color: #f0d49a; background: #fff8ea; }
.ep-current.tone-success { border-color: #bfe3d3; background: #f2fbf7; }
.ep-current.tone-failed,
.ep-current.tone-interrupted { border-color: #f2c4bf; background: #fff5f4; }
.ep-current-main { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ep-current-label { color: #42546c; font-size: 12px; }
.ep-current-meta { display: flex; align-items: center; gap: 6px 14px; flex-wrap: wrap; font-size: 12px; color: #42546c; }
.ep-stages {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 8px;
  margin-top: 14px;
}
@media (max-width: 900px) {
  .ep-stages { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.ep-stage {
  border: 1px solid #e2e9f3;
  border-radius: 10px;
  padding: 8px 10px;
  background: #fff;
  min-height: 74px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ep-stage.status-done { border-color: #9fc2f7; background: #f3f8ff; }
.ep-stage.status-current { border-color: #e08a1e; background: #fff8ea; box-shadow: 0 0 0 2px rgba(224, 138, 30, .18); }
.ep-stage.status-failed { border-color: #d9534f; background: #fff4f3; }
.ep-stage.status-skipped,
.ep-stage.status-pending { opacity: .72; border-style: dashed; }
.ep-stage-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; }
.ep-stage-num {
  display: inline-flex; align-items: center; justify-content: center;
  width: 18px; height: 18px; border-radius: 50%;
  background: #e8effa; color: #2f5adb; font-size: 11px; font-weight: 700;
}
.ep-stage.status-current .ep-stage-num { background: #e08a1e; color: #fff; }
.ep-stage.status-failed .ep-stage-num { background: #c0392b; color: #fff; }
.ep-stage-status { margin-left: auto; font-size: 11px; color: #667890; }
.ep-stage.status-current .ep-stage-status { color: #9a5b00; font-weight: 700; }
.ep-stage.status-failed .ep-stage-status { color: #b0322c; font-weight: 700; }
.ep-stage-summary { color: #52657d; font-size: 11px; line-height: 1.35; word-break: break-word; }
</style>
