<template>
  <div class="ops-view">
    <h1>运维平台</h1>
    <p class="muted ops-subtitle">审计平台后台自动执行的操作：战略生成、实验调度、评估与数据繁衍等，仅管理员可见。</p>

    <div class="row tabs ops-tabs">
      <button
        v-for="t in tabs"
        :key="t.key"
        :class="{ on: tab === t.key }"
        :data-testid="'ops-tab-' + t.key"
        @click="switchTab(t.key)"
      >
        {{ t.label }}
      </button>
    </div>
    <hr />

    <!-- 后台活动审计 -->
    <template v-if="tab === 'background'">
      <section class="panel">
        <div class="between">
          <h2 style="margin: 0">后台活动审计</h2>
          <span class="tag gray">每页 {{ PAGE_SIZE }} 条</span>
        </div>

        <div class="form-grid ops-filters">
          <label>
            类别
            <select v-model="filters.category" data-testid="ops-filter-category" @change="applyFilters">
              <option value="">全部类别</option>
              <option v-for="c in categories" :key="c.key" :value="c.key">{{ c.label }}</option>
            </select>
          </label>
          <label>
            状态
            <select v-model="filters.status" data-testid="ops-filter-status" @change="applyFilters">
              <option value="">全部状态</option>
              <option v-for="s in statuses" :key="s.key" :value="s.key">{{ s.label }}</option>
            </select>
          </label>
          <label>
            项目 ID
            <input v-model="filters.projectId" type="number" min="1" placeholder="如 2" data-testid="ops-filter-project" @keyup.enter="applyFilters" />
          </label>
          <label>
            目标 ID
            <input v-model="filters.goalId" type="number" min="1" placeholder="如 3" data-testid="ops-filter-goal" @keyup.enter="applyFilters" />
          </label>
          <label>
            关键词
            <input v-model="filters.q" type="text" placeholder="搜索摘要或动作" data-testid="ops-filter-q" @keyup.enter="applyFilters" />
          </label>
        </div>

        <div class="row ops-actions">
          <button class="primary" data-testid="ops-search" :disabled="loading" @click="applyFilters">查询</button>
          <button data-testid="ops-reset" :disabled="loading" @click="resetFilters">重置</button>
          <button data-testid="ops-refresh" :disabled="loading" @click="loadEvents">刷新</button>
          <label class="ops-check">
            <input v-model="autoRefresh" type="checkbox" data-testid="ops-auto-refresh" />
            自动刷新（15 秒）
          </label>
        </div>

        <p v-if="error" class="failure-box" role="alert" data-testid="ops-error">{{ error }}</p>

        <div class="between ops-pager">
          <span class="muted" data-testid="ops-total">{{ totalText }}</span>
          <div class="row">
            <button class="small" data-testid="ops-prev" :disabled="offset <= 0 || loading" @click="prevPage">上一页</button>
            <span class="small muted" data-testid="ops-page">{{ pageText }}</span>
            <button class="small" data-testid="ops-next" :disabled="!hasNext || loading" @click="nextPage">下一页</button>
          </div>
        </div>

        <p v-if="loading && !events.length" class="empty" data-testid="ops-loading">加载中…</p>
        <p v-else-if="!events.length && !error" class="empty" data-testid="ops-empty">暂无符合条件的后台活动记录</p>
        <div v-else class="scroll" style="margin-top: 8px">
          <table data-testid="ops-events-table">
            <thead>
              <tr>
                <th>时间</th><th>类别</th><th>动作</th><th>摘要</th><th>状态</th><th>来源</th><th>关联</th><th>详情</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="ev in events" :key="ev.id">
                <tr class="ops-event-row" data-testid="ops-event-row">
                  <td class="ops-nowrap">{{ ev.created_at }}</td>
                  <td><span class="tag gray">{{ categoryLabel(ev) }}</span></td>
                  <td><code class="code-inline">{{ ev.action || '—' }}</code></td>
                  <td class="ops-summary">{{ ev.summary || '—' }}</td>
                  <td>
                    <span class="tag" :class="statusTagClass(ev.status)" :data-testid="'ops-event-status-' + ev.id">{{ ev.status_label || statusLabel(ev.status) }}</span>
                  </td>
                  <td>{{ ev.actor_label || ev.actor || '—' }}</td>
                  <td class="ops-related">{{ relatedText(ev) }}</td>
                  <td>
                    <button
                      v-if="hasDetail(ev.detail)"
                      class="small"
                      :data-testid="'ops-event-toggle-' + ev.id"
                      @click="toggleDetail(ev.id)"
                    >
                      {{ expanded.has(ev.id) ? '收起' : '展开' }}
                    </button>
                    <span v-else class="muted">—</span>
                  </td>
                </tr>
                <tr v-if="hasDetail(ev.detail) && expanded.has(ev.id)" class="ops-detail-row">
                  <td colspan="8">
                    <pre class="plain" data-testid="ops-event-detail">{{ prettyDetail(ev.detail) }}</pre>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- 运维概览 -->
    <template v-if="tab === 'overview'">
      <div class="between">
        <p class="muted" style="margin: 0">平台运行状态与最近 24 小时后台活动汇总。</p>
        <button class="small" data-testid="ops-overview-refresh" :disabled="overviewLoading" @click="loadOverview">刷新</button>
      </div>
      <p v-if="overviewError" class="failure-box" role="alert" data-testid="ops-overview-error">{{ overviewError }}</p>
      <p v-if="overviewLoading && !overview" class="empty" data-testid="ops-overview-loading">加载中…</p>

      <template v-if="overview">
        <div class="stats ops-stats">
          <div>
            <small class="muted">运行中实验</small>
            <b data-testid="ops-count-running-experiments">{{ overview.counts.running_experiments }}</b>
          </div>
          <div>
            <small class="muted">活跃目标</small>
            <b data-testid="ops-count-active-goals">{{ overview.counts.active_goals }}</b>
          </div>
          <div>
            <small class="muted">运行中繁衍任务</small>
            <b data-testid="ops-count-running-breeding">{{ overview.counts.running_breeding }}</b>
          </div>
          <div>
            <small class="muted">24 小时事件</small>
            <b data-testid="ops-count-events-24h">{{ overview.counts.events_24h }}</b>
          </div>
          <div>
            <small class="muted">24 小时失败</small>
            <b data-testid="ops-count-errors-24h" :class="{ 'ops-count-bad': overview.counts.errors_24h > 0 }">{{ overview.counts.errors_24h }}</b>
          </div>
        </div>

        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">服务信息</h2>
            <span class="tag" :class="overview.server.sim_autostart ? 'run' : 'gray'">
              模拟自动启动：{{ overview.server.sim_autostart ? '开启' : '关闭' }}
            </span>
          </div>
          <div class="kv" data-testid="ops-server-info" style="margin-top: 8px">
            <div><span>启动时间</span><span>{{ overview.server.started_at || '—' }}</span></div>
            <div><span>已运行</span><span data-testid="ops-server-uptime">{{ fmtUptime(overview.server.uptime_seconds) }}</span></div>
            <div><span>生成时间</span><span>{{ overview.server.generated_at || '—' }}</span></div>
            <div><span>调度间隔</span><span>{{ overview.server.tick_seconds }} 秒</span></div>
            <div><span>自动启动</span><span>{{ overview.server.sim_autostart ? '开启' : '关闭' }}</span></div>
          </div>
        </section>

        <section class="panel">
          <h2 style="margin-top: 0">类别分布 <small class="muted ops-h2-sub">最近 24 小时</small></h2>
          <div class="scroll">
            <table data-testid="ops-category-counts">
              <thead><tr><th>类别</th><th>事件数</th><th>失败数</th></tr></thead>
              <tbody>
                <tr v-for="c in overview.categories" :key="c.key" :data-testid="'ops-category-row-' + c.key">
                  <td>{{ c.label || c.key }}</td>
                  <td>{{ c.count_24h }}</td>
                  <td><span class="tag" :class="c.error_count_24h > 0 ? 'fail' : 'gray'">{{ c.error_count_24h }}</span></td>
                </tr>
                <tr v-if="!overview.categories.length"><td colspan="3" class="muted">暂无类别统计</td></tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="panel" data-testid="ops-background-jobs">
          <div class="between">
            <h2 style="margin: 0">正在运行的后台任务</h2>
            <span class="tag gray">{{ overview.background_jobs.length }} 个</span>
          </div>
          <div v-if="overview.background_jobs.length" class="scroll" style="margin-top: 8px">
            <table data-testid="ops-background-jobs-table">
              <thead><tr><th>类型</th><th>项目</th><th>目标</th><th>状态</th><th>已运行</th></tr></thead>
              <tbody>
                <tr v-for="(j, idx) in overview.background_jobs" :key="j.kind + '-' + (j.project_id ?? '') + '-' + (j.goal_id ?? '') + '-' + idx">
                  <td>{{ jobKindLabel(j.kind) }}</td>
                  <td>{{ j.project_id ?? '—' }}</td>
                  <td>{{ j.goal_id ?? '—' }}</td>
                  <td><span class="tag" :class="j.running === false ? 'gray' : 'run'">{{ j.running === false ? '等待中' : '运行中' }}</span></td>
                  <td>{{ fmtUptime(j.elapsed_seconds || 0) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="empty" style="padding: 12px">当前没有正在运行的后台任务</p>
        </section>

        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">最近失败</h2>
            <span class="tag gray">{{ overview.recent_errors.length }} 条</span>
          </div>
          <div class="scroll" data-testid="ops-recent-errors" style="margin-top: 8px">
            <table v-if="overview.recent_errors.length">
              <thead><tr><th>时间</th><th>类别</th><th>动作</th><th>摘要</th><th>状态</th><th>来源</th><th>关联</th></tr></thead>
              <tbody>
                <tr v-for="ev in overview.recent_errors" :key="'err-' + ev.id" data-testid="ops-recent-error-row">
                  <td class="ops-nowrap">{{ ev.created_at }}</td>
                  <td><span class="tag gray">{{ categoryLabel(ev) }}</span></td>
                  <td><code class="code-inline">{{ ev.action || '—' }}</code></td>
                  <td class="ops-summary">{{ ev.summary || '—' }}</td>
                  <td><span class="tag" :class="statusTagClass(ev.status)">{{ ev.status_label || statusLabel(ev.status) }}</span></td>
                  <td>{{ ev.actor_label || ev.actor || '—' }}</td>
                  <td class="ops-related">{{ relatedText(ev) }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="empty" style="padding: 12px">最近 24 小时没有失败记录</p>
          </div>
        </section>

        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">最近后台活动</h2>
            <span class="tag gray">{{ overview.recent_events.length }} 条</span>
          </div>
          <div class="scroll" data-testid="ops-recent-events" style="margin-top: 8px">
            <table v-if="overview.recent_events.length">
              <thead><tr><th>时间</th><th>类别</th><th>动作</th><th>摘要</th><th>状态</th><th>来源</th></tr></thead>
              <tbody>
                <tr v-for="ev in overview.recent_events" :key="'ev-' + ev.id">
                  <td class="ops-nowrap">{{ ev.created_at }}</td>
                  <td><span class="tag gray">{{ categoryLabel(ev) }}</span></td>
                  <td><code class="code-inline">{{ ev.action || '—' }}</code></td>
                  <td class="ops-summary">{{ ev.summary || '—' }}</td>
                  <td><span class="tag" :class="statusTagClass(ev.status)">{{ ev.status_label || statusLabel(ev.status) }}</span></td>
                  <td>{{ ev.actor_label || ev.actor || '—' }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="empty" style="padding: 12px">暂无最近活动</p>
          </div>
        </section>
      </template>
    </template>

    <!-- 操作审计 -->
    <template v-if="tab === 'audit'">
      <section class="panel">
        <div class="between">
          <h2 style="margin: 0">操作审计</h2>
          <span class="tag gray" data-testid="ops-audit-count">共 {{ filteredAudit.length }} 条 · 最近 100 条</span>
        </div>
        <div class="row" style="margin-top: 10px">
          <input
            v-model="auditQuery"
            type="text"
            placeholder="搜索动作、详情或时间"
            data-testid="ops-audit-search"
            style="flex: 1; min-width: 220px"
          />
          <button data-testid="ops-audit-refresh" :disabled="auditLoading" @click="loadAudit">刷新</button>
        </div>
        <p v-if="auditError" class="failure-box" role="alert" data-testid="ops-audit-error">{{ auditError }}</p>
        <p v-if="auditLoading && !auditLogs.length" class="empty" data-testid="ops-audit-loading">加载中…</p>
        <p v-else-if="!filteredAudit.length" class="empty" data-testid="ops-audit-empty">
          {{ auditQuery.trim() ? '没有匹配的操作记录' : '暂无操作审计记录' }}
        </p>
        <div v-else class="scroll" style="margin-top: 8px">
          <table data-testid="ops-audit-table">
            <thead><tr><th>时间</th><th>动作</th><th>详情</th></tr></thead>
            <tbody>
              <tr v-for="a in filteredAudit" :key="a.id" data-testid="ops-audit-row">
                <td class="ops-nowrap">{{ a.created_at }}</td>
                <td>{{ a.action }}</td>
                <td class="ops-detail">{{ auditDetailText(a.detail) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api/client'
import type {
  AdminAuditLog,
  OpsCategory,
  OpsEventItem,
  OpsEventList,
  OpsOverview,
  OpsStatus,
} from '../api/types'
import { errText } from '../utils/format'

type OpsTab = 'background' | 'overview' | 'audit'

const PAGE_SIZE = 50
const AUTO_REFRESH_MS = 15000

const tabs: Array<{ key: OpsTab; label: string }> = [
  { key: 'background', label: '后台活动审计' },
  { key: 'overview', label: '运维概览' },
  { key: 'audit', label: '操作审计' },
]

const tab = ref<OpsTab>('background')

function switchTab(key: OpsTab) {
  if (tab.value === key) {
    reloadActive()
    return
  }
  tab.value = key
}

function reloadActive() {
  if (tab.value === 'background') void loadEvents()
  else if (tab.value === 'overview') void loadOverview()
  else void loadAudit()
}

watch(tab, reloadActive)

function friendlyError(e: any): string {
  const msg = errText(e)
  if (e?.status === 403 || msg.includes('需要管理员权限') || msg.includes('403')) {
    return '需要管理员权限：仅企业管理员或平台管理员可访问运维平台'
  }
  return msg || '加载失败'
}

/* ---------- 后台活动审计 ---------- */

const DEFAULT_STATUSES: OpsStatus[] = [
  { key: 'ok', label: '成功' },
  { key: 'error', label: '失败' },
  { key: 'info', label: '信息' },
]

const filters = reactive<{
  category: string
  status: string
  projectId: number | ''
  goalId: number | ''
  q: string
}>({
  category: '',
  status: '',
  projectId: '',
  goalId: '',
  q: '',
})

const events = ref<OpsEventItem[]>([])
const categories = ref<OpsCategory[]>([])
const statuses = ref<OpsStatus[]>(DEFAULT_STATUSES)
const total = ref(0)
const offset = ref(0)
const loading = ref(false)
const error = ref('')
const expanded = ref<Set<number>>(new Set())
const autoRefresh = ref(false)

let eventsSeq = 0
let autoTimer: number | undefined

function idText(v: number | string | '' | null | undefined): string {
  const s = String(v ?? '').trim()
  if (!/^\d+$/.test(s)) return ''
  const n = Number(s)
  return Number.isInteger(n) && n > 0 ? String(n) : ''
}

function buildEventsPath(): string {
  const params = new URLSearchParams()
  if (filters.category) params.set('category', filters.category)
  if (filters.status) params.set('status', filters.status)
  const pid = idText(filters.projectId)
  if (pid) params.set('project_id', pid)
  const gid = idText(filters.goalId)
  if (gid) params.set('goal_id', gid)
  const q = filters.q.trim()
  if (q) params.set('q', q)
  params.set('limit', String(PAGE_SIZE))
  params.set('offset', String(offset.value))
  return `/ops/events?${params.toString()}`
}

async function loadEvents() {
  const seq = ++eventsSeq
  loading.value = true
  error.value = ''
  try {
    const res = await api.get<OpsEventList>(buildEventsPath())
    if (seq !== eventsSeq) return
    events.value = Array.isArray(res?.items) ? res.items : []
    total.value = Number(res?.total) || 0
    if (Array.isArray(res?.categories) && res.categories.length) categories.value = res.categories
    if (Array.isArray(res?.statuses) && res.statuses.length) statuses.value = res.statuses
  } catch (e) {
    if (seq !== eventsSeq) return
    error.value = friendlyError(e)
  } finally {
    if (seq === eventsSeq) loading.value = false
  }
}

function applyFilters() {
  offset.value = 0
  expanded.value = new Set()
  void loadEvents()
}

function resetFilters() {
  filters.category = ''
  filters.status = ''
  filters.projectId = ''
  filters.goalId = ''
  filters.q = ''
  offset.value = 0
  expanded.value = new Set()
  void loadEvents()
}

const hasNext = computed(() => offset.value + PAGE_SIZE < total.value)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const currentPage = computed(() => Math.floor(offset.value / PAGE_SIZE) + 1)
const totalText = computed(() => {
  const t = total.value
  const from = t > 0 ? Math.min(offset.value + 1, t) : 0
  const to = t > 0 ? Math.min(offset.value + PAGE_SIZE, t) : 0
  return `共 ${t} 条 · 第 ${from}-${to} 条`
})
const pageText = computed(() => `第 ${currentPage.value} / ${totalPages.value} 页`)

function prevPage() {
  if (offset.value <= 0) return
  offset.value = Math.max(0, offset.value - PAGE_SIZE)
  expanded.value = new Set()
  void loadEvents()
}

function nextPage() {
  if (!hasNext.value) return
  offset.value += PAGE_SIZE
  expanded.value = new Set()
  void loadEvents()
}

function toggleDetail(id: number) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function hasDetail(detail: any): boolean {
  if (detail === null || detail === undefined) return false
  if (typeof detail === 'string') return detail.trim() !== ''
  if (typeof detail === 'object') return Object.keys(detail).length > 0
  return true
}

function prettyDetail(detail: any): string {
  if (typeof detail === 'string') return detail
  try {
    return JSON.stringify(detail, null, 2)
  } catch {
    return String(detail)
  }
}

function categoryLabel(ev: OpsEventItem): string {
  if (ev.category_label) return ev.category_label
  return categories.value.find((c) => c.key === ev.category)?.label || ev.category || '—'
}

function statusLabel(key: string): string {
  return statuses.value.find((s) => s.key === key)?.label || key || '—'
}

function statusTagClass(status: string): string {
  if (status === 'ok') return 'run'
  if (status === 'error') return 'fail'
  return 'gray'
}

function relatedText(ev: OpsEventItem): string {
  const parts: string[] = []
  if (ev.project_name || ev.project_id) parts.push(`项目：${ev.project_name || '#' + ev.project_id}`)
  if (ev.goal_name || ev.goal_id) parts.push(`目标：${ev.goal_name || '#' + ev.goal_id}`)
  return parts.length ? parts.join(' / ') : '—'
}

function syncAutoTimer() {
  if (autoTimer !== undefined) {
    window.clearInterval(autoTimer)
    autoTimer = undefined
  }
  if (!autoRefresh.value || tab.value !== 'background') return
  autoTimer = window.setInterval(() => {
    void loadEvents()
  }, AUTO_REFRESH_MS)
}

watch([autoRefresh, tab], syncAutoTimer)

/* ---------- 运维概览 ---------- */

const overview = ref<OpsOverview | null>(null)
const overviewLoading = ref(false)
const overviewError = ref('')
let overviewSeq = 0

async function loadOverview() {
  const seq = ++overviewSeq
  overviewLoading.value = true
  overviewError.value = ''
  try {
    const res = await api.get<OpsOverview>('/ops/overview')
    if (seq !== overviewSeq) return
    overview.value = res
  } catch (e) {
    if (seq !== overviewSeq) return
    overviewError.value = friendlyError(e)
  } finally {
    if (seq === overviewSeq) overviewLoading.value = false
  }
}

function fmtUptime(seconds: number | null | undefined): string {
  const raw = Number(seconds)
  if (!Number.isFinite(raw) || raw < 0) return '—'
  const s = Math.floor(raw)
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  if (d > 0) return `${d} 天 ${h} 小时 ${m} 分`
  if (h > 0) return `${h} 小时 ${m} 分`
  if (m > 0) return `${m} 分 ${sec} 秒`
  return `${sec} 秒`
}

const JOB_KIND_LABELS: Record<string, string> = {
  strategy: '战略生成',
  dispatch: '实验调度',
  experiment: '实验执行',
  evaluation: '评估',
  breeding: '数据繁衍',
  chat: '对话',
  system: '系统任务',
}

function jobKindLabel(kind: string): string {
  return JOB_KIND_LABELS[kind] || kind || '—'
}

/* ---------- 操作审计 ---------- */

const auditLogs = ref<AdminAuditLog[]>([])
const auditQuery = ref('')
const auditLoading = ref(false)
const auditError = ref('')
let auditSeq = 0

function auditDetailText(detail: any): string {
  if (detail === null || detail === undefined || detail === '') return '—'
  if (typeof detail === 'string') return detail
  try {
    return JSON.stringify(detail)
  } catch {
    return String(detail)
  }
}

const filteredAudit = computed(() => {
  const q = auditQuery.value.trim().toLowerCase()
  if (!q) return auditLogs.value
  return auditLogs.value.filter((a) => {
    const hay = `${a.action ?? ''}\n${auditDetailText(a.detail)}\n${a.created_at ?? ''}`.toLowerCase()
    return hay.includes(q)
  })
})

async function loadAudit() {
  const seq = ++auditSeq
  auditLoading.value = true
  auditError.value = ''
  try {
    const res = await api.get<{ logs: AdminAuditLog[] }>('/admin/audit')
    if (seq !== auditSeq) return
    auditLogs.value = Array.isArray(res?.logs) ? res.logs : []
  } catch (e) {
    if (seq !== auditSeq) return
    auditError.value = friendlyError(e)
  } finally {
    if (seq === auditSeq) auditLoading.value = false
  }
}

onMounted(() => {
  void loadEvents()
})

onBeforeUnmount(() => {
  if (autoTimer !== undefined) {
    window.clearInterval(autoTimer)
    autoTimer = undefined
  }
})
</script>

<style scoped>
.ops-subtitle {
  margin: 2px 0 12px;
}
.ops-tabs {
  margin-bottom: 4px;
}
.ops-filters {
  margin-top: 10px;
}
.ops-actions {
  margin-top: 10px;
}
.ops-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin: 0;
  cursor: pointer;
}
.ops-pager {
  margin-top: 12px;
}
.ops-nowrap {
  white-space: nowrap;
}
.ops-summary,
.ops-related,
.ops-detail {
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
  line-height: 1.6;
}
.ops-summary {
  min-width: 220px;
  max-width: 460px;
}
.ops-related {
  min-width: 140px;
  max-width: 280px;
}
.ops-detail {
  min-width: 220px;
  max-width: 560px;
}
.ops-event-row td {
  vertical-align: top;
}
.ops-detail-row > td {
  background: #f7faff;
}
.ops-detail-row pre.plain {
  margin: 0;
  max-height: 420px;
  white-space: pre-wrap;
  word-break: break-word;
}
.ops-stats {
  grid-template-columns: repeat(auto-fit, minmax(min(170px, 100%), 1fr));
}
.ops-h2-sub {
  font-weight: 400;
  font-size: 12px;
}
.ops-count-bad {
  color: #b0322c;
}
</style>
