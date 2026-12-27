<template>
  <el-dialog
    v-model="visible"
    :title="title"
    width="min(1180px, 96vw)"
    class="exp-progress-dialog-wrap"
    destroy-on-close
  >
    <div class="exp-progress-modal" data-testid="exp-progress-modal">
      <div v-if="loading && !dto" class="empty">加载实验进度详情图…</div>
      <div v-else-if="error" class="failure-box" role="alert" data-testid="epm-error">
        {{ error }}
        <button class="small" data-testid="epm-retry" @click="refreshNow">重试</button>
      </div>

      <template v-else-if="dto">
        <div class="epm-head">
          <div class="row" style="gap: 6px; align-items: center; flex-wrap: wrap">
            <span class="tag gray" data-testid="epm-alias">EXP-{{ dto.experiment.serial }}</span>
            <span class="tag gray">{{ dto.experiment.kind_name }}</span>
            <span :class="dto.experiment.mode === 'real' ? 'tag real' : 'tag gray'">
              {{ dto.experiment.mode === 'real' ? '真实训练' : '模拟模式' }}
            </span>
            <span class="tag gray" data-testid="epm-exec-mode">
              {{ dto.experiment.execution_mode === 'executor' ? '执行者 Agent 监督' : '平台托管' }}
            </span>
            <span class="muted" v-if="dto.experiment.progress?.label">进度 {{ dto.experiment.progress.label }}</span>
          </div>
          <div class="row" style="gap: 6px; flex-wrap: wrap">
            <button class="small" data-testid="epm-open-page" title="在新页面单独展示" @click="openFullPage">
              单独打开页面
            </button>
            <button class="small" data-testid="epm-refresh" :disabled="loading" @click="refreshNow">立即刷新</button>
            <button class="small" data-testid="epm-auto-toggle" @click="toggleAuto">
              {{ autoRefresh ? '暂停自动刷新' : '开启自动刷新' }}
            </button>
          </div>
        </div>

        <div class="epm-current" :class="'tone-' + dto.outcome" data-testid="epm-current" :data-stage="dto.current_stage.key">
          <div class="epm-current-main">
            <small class="muted">当前阶段</small>
            <b data-testid="epm-current-title">{{ dto.current_stage.title }}</b>
            <span class="tag" :class="currentTagClass" data-testid="epm-current-status">{{ dto.current_stage.status_label }}</span>
            <small class="epm-current-label" data-testid="epm-current-label">{{ dto.outcome_label }}</small>
          </div>
          <div class="epm-current-meta">
            <span v-if="dto.experiment.result">结果 {{ dto.experiment.result }}</span>
            <span>{{ dto.experiment.live ? '已运行' : '耗时' }} {{ dto.experiment.elapsed_label }}</span>
            <small class="muted" data-testid="epm-updated">最后更新 {{ updatedAt }}</small>
          </div>
        </div>

        <section class="epm-stages" data-testid="epm-stages">
          <div
            v-for="(s, i) in dto.stages"
            :key="s.key"
            class="epm-stage"
            :class="'status-' + s.status"
            :data-testid="'epm-stage-' + s.key"
            :data-status="s.status"
          >
            <div class="epm-stage-head">
              <span class="epm-stage-num">{{ i + 1 }}</span>
              <b>{{ s.title }}</b>
              <span class="epm-stage-status">{{ s.status_label }}</span>
            </div>
            <small class="epm-stage-summary">{{ s.summary }}</small>
          </div>
        </section>

        <section v-if="laneGroups.length" class="epm-board" data-testid="epm-board">
          <div class="epm-board-head">
            <b>各阶段角色泳道与消息 / 事件</b>
            <div class="epm-legend">
              <span class="epm-legend-item" v-for="lane in dto.lanes" :key="lane.key">
                <i class="epm-dot" :class="'lane-' + lane.key" />{{ lane.label }}
              </span>
            </div>
          </div>
          <div v-for="g in laneGroups" :key="g.key" class="epm-group" :data-testid="'epm-group-' + g.key">
            <div class="epm-group-head">
              <b>{{ g.title }}</b>
              <span class="tag" :class="stageTagClass(g.stage.status)">{{ g.stage.status_label }}</span>
              <small class="muted">{{ g.stage.summary }}</small>
            </div>
            <ol class="epm-lane-items">
              <li
                v-for="(it, idx) in g.items"
                :key="g.key + '-' + idx"
                class="epm-item"
                :class="['lane-' + it.lane, 'tone-' + it.tone]"
                :data-lane="it.lane"
                :data-tone="it.tone"
              >
                <div class="epm-item-head">
                  <span class="epm-item-lane">{{ laneLabel(it.lane) }}</span>
                  <b class="epm-item-title">{{ it.title }}</b>
                  <small v-if="it.time" class="muted">{{ it.time }}</small>
                </div>
                <div v-if="it.text" class="epm-item-text">{{ it.text }}</div>
              </li>
            </ol>
          </div>
        </section>
        <p v-else class="empty">本实验尚无角色消息 / 事件记录（等待协调者派发或执行者会话启动）。</p>
      </template>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../api/client'

interface ProgressItem {
  lane: string
  title: string
  text: string
  time: string
  tone: string
  badge: string
}
interface ProgressStage {
  key: string
  title: string
  actor: string
  status: string
  status_label: string
  summary: string
  time: string
  items: ProgressItem[]
  note: string
}
interface ProgressDto {
  experiment: {
    id: number
    serial: number
    goal_id: number
    kind_name: string
    mode: 'real' | 'sim'
    execution_mode: 'platform' | 'executor'
    live: boolean
    result: string
    progress: { label?: string; percent?: number }
    elapsed_label: string
  }
  lanes: { key: string; label: string }[]
  stages: ProgressStage[]
  current_stage: { key: string; index: number; title: string; status: string; status_label: string; summary: string; label: string }
  outcome: 'running' | 'success' | 'failed' | 'interrupted'
  outcome_label: string
  server_time: string
  poll_hint_ms: number
}

const props = defineProps<{ modelValue: boolean; experimentId: number | null; serial?: number | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})
const title = computed(() =>
  props.serial !== null && props.serial !== undefined ? `实验进度详情图 · EXP-${props.serial}` : '实验进度详情图',
)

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

const laneGroups = computed(() => {
  const d = dto.value
  if (!d) return []
  return d.stages
    .map((stage) => ({ key: stage.key, title: stage.title, stage, items: stage.items || [] }))
    .filter((g) => g.items.length > 0)
})

function stageTagClass(status: string): string {
  if (status === 'done') return 'best'
  if (status === 'failed') return 'fail'
  if (status === 'current') return 'run'
  return 'gray'
}

function laneLabel(key: string): string {
  return dto.value?.lanes.find((l) => l.key === key)?.label || key
}

async function refreshNow() {
  const id = props.experimentId
  if (!id || inFlight) return
  inFlight = true
  loading.value = true
  try {
    const res = await api.get<ProgressDto>(`/experiments/${id}/progress-diagram`)
    if (props.experimentId !== id) return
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
  if (!props.modelValue || !autoRefresh.value || !props.experimentId) return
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

function openFullPage() {
  if (!props.experimentId) return
  emit('update:modelValue', false)
  if (typeof window === 'undefined') return
  // 桌面端 / hash 路由与网页 history 路由都兼容：单独打开一个页面标签展示
  const path = `/experiments/${props.experimentId}/progress`
  const target = window.location.hash.startsWith('#/') ? `#${path}` : path
  window.open(target, '_blank', 'noopener')
}

function onPlatformEvent(ev: Event) {
  if (!props.modelValue || !dto.value) return
  const detail = (ev as CustomEvent).detail
  if (!detail) return
  if (detail.goal_id !== undefined && Number(detail.goal_id) !== Number(dto.value.experiment.goal_id)) return
  if (detail.type === 'goal.updated' || detail.type === 'goal.chat') void refreshNow()
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      void refreshNow()
      window.addEventListener('orbit:event', onPlatformEvent)
    } else {
      window.removeEventListener('orbit:event', onPlatformEvent)
    }
    restartTimer()
  },
  { immediate: true },
)

watch(
  () => props.experimentId,
  () => {
    if (!props.modelValue) return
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
})
</script>

<style scoped>
.exp-progress-modal { display: flex; flex-direction: column; gap: 10px; }
.epm-head { display: flex; align-items: center; justify-content: space-between; gap: 8px 12px; flex-wrap: wrap; }
.epm-current {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid #d7e3f5;
  background: #f6f9ff;
}
.epm-current.tone-running { border-color: #f0d49a; background: #fff8ea; }
.epm-current.tone-success { border-color: #bfe3d3; background: #f2fbf7; }
.epm-current.tone-failed,
.epm-current.tone-interrupted { border-color: #f2c4bf; background: #fff5f4; }
.epm-current-main { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.epm-current-label { color: #42546c; font-size: 12px; }
.epm-current-meta { display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap; font-size: 12px; color: #42546c; }
.epm-stages {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 6px;
}
@media (max-width: 900px) {
  .epm-stages { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.epm-stage {
  border: 1px solid #e2e9f3;
  border-radius: 8px;
  padding: 6px 8px;
  background: #fff;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.epm-stage.status-done { border-color: #9fc2f7; background: #f3f8ff; }
.epm-stage.status-current { border-color: #e08a1e; background: #fff8ea; box-shadow: 0 0 0 2px rgba(224, 138, 30, .18); }
.epm-stage.status-failed { border-color: #d9534f; background: #fff4f3; }
.epm-stage.status-skipped,
.epm-stage.status-pending { opacity: .72; border-style: dashed; }
.epm-stage-head { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; font-size: 12px; }
.epm-stage-num {
  display: inline-flex; align-items: center; justify-content: center;
  width: 17px; height: 17px; border-radius: 50%;
  background: #e8effa; color: #2f5adb; font-size: 11px; font-weight: 700;
}
.epm-stage.status-current .epm-stage-num { background: #e08a1e; color: #fff; }
.epm-stage.status-failed .epm-stage-num { background: #c0392b; color: #fff; }
.epm-stage-status { margin-left: auto; font-size: 11px; color: #667890; }
.epm-stage.status-current .epm-stage-status { color: #9a5b00; font-weight: 700; }
.epm-stage.status-failed .epm-stage-status { color: #b0322c; font-weight: 700; }
.epm-stage-summary { color: #52657d; font-size: 11px; line-height: 1.3; word-break: break-word; }
.epm-board { border: 1px solid #e2e9f3; border-radius: 10px; padding: 10px 12px; background: #fbfdff; max-height: 48vh; overflow-y: auto; }
.epm-board-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-bottom: 6px; }
.epm-legend { display: flex; align-items: center; gap: 4px 10px; flex-wrap: wrap; }
.epm-legend-item { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; color: #667890; white-space: nowrap; }
.epm-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #9fb3cc; }
.epm-dot.lane-user { background: #2f8f6b; }
.epm-dot.lane-coordinator { background: #7b5cd6; }
.epm-dot.lane-platform { background: #2f5adb; }
.epm-dot.lane-executor { background: #d98a1c; }
.epm-dot.lane-remote { background: #0e8a9c; }
.epm-dot.lane-test { background: #c0563b; }
.epm-group { padding: 8px 0; border-top: 1px dashed #e2e9f3; }
.epm-group:first-of-type { border-top: 0; padding-top: 0; }
.epm-group-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; font-size: 12px; }
.epm-lane-items { list-style: none; margin: 0; padding: 0 0 0 8px; display: flex; flex-direction: column; gap: 5px; }
.epm-item {
  border-left: 3px solid #9fb3cc;
  padding: 5px 8px;
  border-radius: 0 6px 6px 0;
  background: #fff;
  border-top: 1px solid #eef3fa;
  border-right: 1px solid #eef3fa;
  border-bottom: 1px solid #eef3fa;
}
.epm-item.lane-user { border-left-color: #2f8f6b; }
.epm-item.lane-coordinator { border-left-color: #7b5cd6; }
.epm-item.lane-platform { border-left-color: #2f5adb; }
.epm-item.lane-executor { border-left-color: #d98a1c; }
.epm-item.lane-remote { border-left-color: #0e8a9c; }
.epm-item.lane-test { border-left-color: #c0563b; }
.epm-item.tone-failed { background: #fff6f5; }
.epm-item-head { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; font-size: 12px; }
.epm-item-lane { font-size: 11px; color: #667890; white-space: nowrap; }
.epm-item-title { color: #1c2b44; }
.epm-item-text { margin-top: 2px; font-size: 12px; color: #42546c; white-space: pre-wrap; word-break: break-word; }
</style>
