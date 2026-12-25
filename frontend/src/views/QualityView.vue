<template>
  <div class="quality-view" data-testid="quality-view">
    <div class="between">
      <div>
        <h1 style="margin: 0">质量观测</h1>
        <p class="muted" style="margin: 4px 0 0">
          平台质量信号与健康度指标（对话失败、用户纠偏、停止、实验派发失败等），是自进化闭环的体测成绩单。仅管理员可见。
        </p>
      </div>
      <div class="row" style="gap: 8px; align-items: center">
        <select v-model.number="hours" data-testid="quality-window" @change="loadOverview">
          <option :value="1">近 1 小时</option>
          <option :value="24">近 24 小时</option>
          <option :value="72">近 3 天</option>
          <option :value="168">近 7 天</option>
          <option :value="720">近 30 天</option>
        </select>
        <button class="small" data-testid="quality-refresh" :disabled="loading" @click="loadOverview">
          刷新
        </button>
      </div>
    </div>

    <p v-if="error" class="failure-box" role="alert" data-testid="quality-error" style="margin-top: 10px">{{ error }}</p>
    <p v-if="loading && !overview" class="empty" data-testid="quality-loading">加载中…</p>

    <template v-if="overview">
      <!-- 指标卡 -->
      <div class="grid-3 quality-cards" data-testid="quality-cards">
        <div v-for="m in overview.metrics" :key="m.key" class="panel quality-card" :data-testid="'quality-metric-' + m.key">
          <div class="muted small">{{ m.label }}</div>
          <div class="quality-value">
            <template v-if="m.value === null || m.value === undefined">—</template>
            <template v-else>{{ m.value }}<small class="quality-unit">{{ m.unit }}</small></template>
          </div>
          <div class="small muted">
            {{ m.numerator }} / {{ m.denominator }}
            <span v-if="m.basis" class="quality-basis">· {{ m.basis }}</span>
          </div>
        </div>
      </div>

      <!-- 计数摘要 -->
      <section class="panel" style="margin-top: 10px">
        <div class="between">
          <h2 style="margin: 0">窗口汇总</h2>
          <span class="tag gray">窗口 {{ overview.window_hours }} 小时 · 生成于 {{ overview.generated_at }}</span>
        </div>
        <div class="quality-counts" data-testid="quality-counts">
          <span v-for="(label, key) in COUNT_LABELS" :key="key" class="quality-count-item">
            <span class="muted small">{{ label }}</span>
            <strong :data-testid="'quality-count-' + key">{{ overview.counts[key] ?? 0 }}</strong>
          </span>
          <span v-if="overview.llm_avg_ms !== null" class="quality-count-item">
            <span class="muted small">LLM 平均耗时</span>
            <strong data-testid="quality-llm-avg">{{ fmtMs(overview.llm_avg_ms) }}</strong>
          </span>
        </div>
      </section>

      <div class="quality-cols">
        <section class="panel">
          <h2 style="margin: 0 0 6px">质量信号分布</h2>
          <div class="scroll">
            <table data-testid="quality-event-kinds">
              <thead><tr><th>信号</th><th style="text-align: right">数量</th></tr></thead>
              <tbody>
                <tr v-for="k in overview.event_kinds" :key="k.key">
                  <td><code class="code-inline">{{ k.key }}</code> <span class="muted small">{{ k.label }}</span></td>
                  <td style="text-align: right"><strong>{{ k.count }}</strong></td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="panel">
          <h2 style="margin: 0 0 6px">问题最多的目标</h2>
          <div class="scroll" style="max-height: 260px">
            <table data-testid="quality-top-issues">
              <thead>
                <tr><th>目标</th><th>对话失败</th><th>纠偏</th><th>实验失败</th></tr>
              </thead>
              <tbody>
                <tr v-for="item in overview.top_issues" :key="item.goal_id" data-testid="quality-top-issue-row">
                  <td>
                    <a :href="'/goals/' + item.goal_id" @click.prevent="goGoal(item.goal_id)">
                      {{ item.goal_name || '目标 #' + item.goal_id }}
                    </a>
                  </td>
                  <td>{{ item.turn_errors }}</td>
                  <td>{{ item.edit_resend }}</td>
                  <td>{{ item.experiment_failed }}</td>
                </tr>
                <tr v-if="!overview.top_issues.length">
                  <td colspan="4" class="muted">窗口内没有问题记录</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <!-- 趋势 -->
      <section class="panel" style="margin-top: 10px">
        <h2 style="margin: 0 0 6px">趋势（按时间桶）</h2>
        <div class="quality-trend" data-testid="quality-trend">
          <div
            v-for="(t, i) in overview.trend"
            :key="i"
            class="quality-trend-col"
            :title="t.start + ' · 对话失败 ' + t.turn_error + ' · 编辑重发 ' + t.edit_resend"
          >
            <div class="quality-trend-bars">
              <span class="q-bar error" :style="{ height: barHeight(t.turn_error) + '%' }" />
              <span class="q-bar edit" :style="{ height: barHeight(t.edit_resend) + '%' }" />
            </div>
          </div>
        </div>
        <div class="row" style="gap: 14px; margin-top: 4px">
          <small class="muted">■ <span class="quality-legend-dot error" /> 对话轮次失败</small>
          <small class="muted">■ <span class="quality-legend-dot edit" /> 编辑重发（纠偏）</small>
        </div>
      </section>

      <!-- 最近信号明细 -->
      <section class="panel" style="margin-top: 10px">
        <div class="between">
          <h2 style="margin: 0">最近质量信号</h2>
          <select v-model="kindFilter" data-testid="quality-kind-filter" @change="loadEvents">
            <option value="">全部信号</option>
            <option v-for="k in overview.event_kinds" :key="k.key" :value="k.key">{{ k.label }}</option>
          </select>
        </div>
        <p v-if="!recentEvents.length" class="empty" data-testid="quality-events-empty" style="margin-top: 8px">
          暂无质量信号记录
        </p>
        <div v-else class="scroll" style="margin-top: 8px">
          <table data-testid="quality-events-table">
            <thead>
              <tr><th>时间</th><th>信号</th><th>目标</th><th>详情</th></tr>
            </thead>
            <tbody>
              <tr v-for="ev in recentEvents" :key="ev.id" data-testid="quality-event-row">
                <td class="ops-nowrap">{{ ev.created_at }}</td>
                <td><span class="tag gray">{{ ev.kind_label || ev.kind }}</span></td>
                <td>
                  <a v-if="ev.goal_id" href="javascript:void(0)" @click.prevent="goGoal(ev.goal_id)">
                    #{{ ev.goal_id }}
                  </a>
                  <span v-else class="muted">—</span>
                </td>
                <td class="muted small">{{ detailText(ev.detail) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'

interface QualityMetric {
  key: string
  label: string
  value: number | null
  unit: string
  numerator: number
  denominator: number
  basis?: string
}
interface QualityOverview {
  window_hours: number
  generated_at: string
  metrics: QualityMetric[]
  counts: Record<string, number>
  llm_avg_ms: number | null
  turn_kinds: { kind: string; total: number; errors: number }[]
  event_kinds: { key: string; label: string; count: number }[]
  trend: { start: string; turn_error: number; edit_resend: number }[]
  top_issues: { goal_id: number; goal_name: string; turn_errors: number; edit_resend: number; experiment_failed: number }[]
  recent_events: QualityEventItem[]
}
interface QualityEventItem {
  id: number
  kind: string
  kind_label: string
  user_id: number | null
  goal_id: number | null
  project_id: number | null
  target_type: string
  target_id: number | null
  detail: Record<string, any>
  created_at: string
}

const COUNT_LABELS: Record<string, string> = {
  turns: '对话轮次',
  turn_error: '对话失败',
  turn_stopped: '用户停止',
  turn_interrupted: '中断',
  edit_resend: '编辑重发',
  quality_events: '质量信号',
  experiments: '实验派发',
  experiments_done: '实验完成',
  experiments_failed: '实验失败',
  experiments_interrupted: '实验中断',
  experiments_best: '刷新最佳',
  llm_requests: 'LLM 请求',
  llm_errors: 'LLM 错误',
}

const router = useRouter()
const hours = ref(24)
const loading = ref(false)
const error = ref('')
const overview = ref<QualityOverview | null>(null)
const kindFilter = ref('')
const recentEvents = ref<QualityEventItem[]>([])
let seq = 0

function friendlyError(e: any): string {
  const detail = e?.detail ?? e?.message
  if (typeof detail === 'string') return detail
  return '加载失败'
}

async function loadOverview() {
  const s = ++seq
  loading.value = true
  error.value = ''
  try {
    const res = await api.get<QualityOverview>(`/quality/overview?hours=${hours.value}`)
    if (s !== seq) return
    overview.value = res
    recentEvents.value = res.recent_events || []
  } catch (e) {
    if (s !== seq) return
    error.value = friendlyError(e)
  } finally {
    if (s === seq) loading.value = false
  }
}

async function loadEvents() {
  const s = ++seq
  try {
    const params = new URLSearchParams()
    if (kindFilter.value) params.set('kind', kindFilter.value)
    params.set('limit', '30')
    const res = await api.get<{ items: QualityEventItem[] }>(`/quality/events?${params.toString()}`)
    if (s !== seq) return
    recentEvents.value = res.items || []
  } catch (e) {
    if (s !== seq) return
    error.value = friendlyError(e)
  }
}

const maxBar = computed(() => {
  const list = overview.value?.trend || []
  return Math.max(1, ...list.map((t) => Math.max(t.turn_error || 0, t.edit_resend || 0)))
})

function barHeight(v: number): number {
  if (!v) return 0
  return Math.max(8, Math.round((v / maxBar.value) * 100))
}

function detailText(detail: Record<string, any> | null | undefined): string {
  if (!detail || !Object.keys(detail).length) return '—'
  return Object.entries(detail)
    .map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : v}`)
    .join(' · ')
    .slice(0, 120)
}

function fmtMs(v: number | null | undefined): string {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return n >= 1000 ? `${(n / 1000).toFixed(1)}s` : `${Math.round(n)}ms`
}

function goGoal(id: number) {
  void router.push(`/goals/${id}`)
}

onMounted(() => {
  void loadOverview()
})
</script>

<style scoped>
.quality-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-top: 10px; }
.quality-card { padding: 12px 14px; }
.quality-value { font-size: 26px; font-weight: 700; line-height: 1.2; margin: 2px 0; }
.quality-unit { font-size: 13px; font-weight: 500; margin-left: 2px; color: #6b7a90; }
.quality-basis { opacity: 0.75; }
.quality-counts { display: flex; flex-wrap: wrap; gap: 6px 22px; margin-top: 8px; }
.quality-count-item { display: inline-flex; flex-direction: column; min-width: 64px; }
.quality-count-item strong { font-size: 18px; }
.quality-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 10px; }
@media (max-width: 900px) { .quality-cols { grid-template-columns: 1fr; } }
.quality-trend { display: flex; align-items: flex-end; gap: 3px; height: 90px; margin-top: 6px; padding: 4px 0; border-bottom: 1px solid #e6ecf5; }
.quality-trend-col { flex: 1; height: 100%; display: flex; align-items: flex-end; }
.quality-trend-bars { width: 100%; height: 100%; display: flex; align-items: flex-end; gap: 1px; }
.q-bar { flex: 1; border-radius: 2px 2px 0 0; min-height: 0; }
.q-bar.error { background: #d9534f; }
.q-bar.edit { background: #3d6bea; }
.quality-legend-dot { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 3px; }
.quality-legend-dot.error { background: #d9534f; }
.quality-legend-dot.edit { background: #3d6bea; }
</style>
