<template>
  <div>
    <div class="row">
      <button v-for="s in scopes" :key="s.key" :class="{ on: scope === s.key }" :data-testid="'scope-' + s.key" @click="setScope(s.key)">
        {{ s.label }}
      </button>
      <small class="muted" style="margin-left: 6px">实时监控所有可见项目与目标；点击图谱节点查看实验报告。</small>
    </div>

    <div class="stats">
      <div><small>运行实验</small><b data-testid="stat-live">{{ data?.stats.live_experiments ?? '—' }}</b></div>
      <div><small>研究目标</small><b data-testid="stat-goals">{{ data?.stats.goals ?? '—' }}</b></div>
      <div><small>历史实验</small><b data-testid="stat-hist">{{ data?.stats.hist_experiments ?? '—' }}</b></div>
      <div><small>已达成</small><b data-testid="stat-achieved">{{ data?.stats.achieved ?? '—' }}</b></div>
    </div>

    <div v-if="loading && !data" class="empty">加载总览中…</div>
    <div v-else-if="data && !data.goals.length" class="card empty">当前身份暂无可见项目或目标。可以进入「项目中心」新建项目。</div>

    <div v-for="g in data?.goals || []" :key="g.id" class="goal-card" :data-testid="'overview-goal-' + g.id">
      <div class="goal-head">
        <h2 style="margin: 0">
          <a @click="toggle(g.id)">{{ expanded.has(g.id) ? '▾ ' : '▸ ' }}{{ g.project_name }}</a>
          <span class="em" :class="stateClass(g.state)">{{ g.state }} · {{ g.live_count }} 并发</span>
        </h2>
        <div class="row">
          <span v-if="g.share" class="tag gray">企业共享</span>
          <span v-if="!g.mine" class="tag gray">只读</span>
          <button class="on" :data-testid="'enter-goal-' + g.id" @click="router.push(`/goals/${g.id}`)">进入研究 →</button>
        </div>
      </div>
      <small>{{ g.name }}　/　{{ g.desc }}　·　历史 {{ g.hist_count }} 个实验　·　{{ g.mine ? '我的项目' : '企业共享' }}</small>
      <div class="row" style="margin-top: 5px">
        <small v-if="hasBest(g)">当前最佳：{{ g.metric_names.map((n, i) => bestItem(g, n, i)).join(' · ') }}</small>
        <small v-else class="muted" data-testid="overview-no-best">当前最佳：尚无基线实验</small>
        <small v-if="g.held.length" class="side-warn">冻结 {{ g.held.length }} 槽</small>
      </div>
      <div v-if="g.guide" class="draft-banner" style="margin-top: 8px">约束限制：{{ g.guide }}</div>

      <template v-if="expanded.has(g.id)">
        <hr />
        <div v-if="graphMap[g.id]" data-testid="overview-graph">
          <GraphView :data="graphMap[g.id]" mini @select="(n) => onSelect(g, n)" />
          <div class="row" style="margin-top: 6px">
            <small>
              当前视图 {{ graphMap[g.id].node_count }} 个节点（含 {{ graphMap[g.id].ghost_count }} 个窗口外来源）· 历史累计 {{ graphMap[g.id].hist_count }} 个实验 ·
              实线＝直接继承，紫色虚线＝借鉴成果 · 点击节点查看报告
            </small>
          </div>
        </div>
        <div v-else class="empty"><small>加载实验关系图谱…</small></div>
      </template>
    </div>

    <ReportDrawer v-model="reportOpen" :experiment-id="reportExp" @open-review="openReview" />
    <ReviewDialog v-model="reviewOpen" :experiment-id="reviewExp" />

    <el-dialog v-model="baselineOpen" :title="'项目基线 · ' + (baselineGoal?.project_name || '')" width="min(560px, 96vw)">
      <template v-if="baselineGoal">
        <p class="report-lead">项目基线是实验关系图谱的根节点，代表尚未做任何优化时的初始方案。</p>
        <p v-if="!hasBaseline(baselineGoal)" class="muted" data-testid="overview-no-baseline">尚无基线实验</p>
        <table v-if="baselineGoal.metric_names.length">
          <thead><tr><th>项目指标</th><th>项目基线值</th><th>目标要求</th></tr></thead>
          <tbody>
            <tr v-for="(n, i) in baselineGoal.metric_names" :key="i">
              <td>{{ n }}</td>
              <td>{{ baselineValue(baselineGoal, i) }}</td>
              <td>{{ goalTargetText(baselineGoal, i) }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import type { GraphData, GraphNode, OverviewGoal } from '../api/types'
import GraphView from '../components/GraphView.vue'
import ReportDrawer from '../components/ReportDrawer.vue'
import ReviewDialog from '../components/ReviewDialog.vue'
import { useAuthStore } from '../stores/auth'
import { errText, allMetricsBlank, stateClass } from '../utils/format'
import { formatMetricText, formatMetricValue, metricOp } from '../utils/metricFormat'

/** 当前最佳是否已有实测值（全 null 表示尚无基线实验） */
function hasBest(g: any): boolean {
  return !allMetricsBlank(g?.best)
}

/** 单个指标的展示文本：有 metric_defs 按新格式，否则回退 legacy shortVal；null 显示「未测量」 */
function bestValue(g: any, i: number): string {
  const def = Array.isArray(g?.metric_defs) ? g.metric_defs[i] : undefined
  return formatMetricText(def, g?.best?.[i], { domain: g?.domain, index: i })
}

function bestItem(g: any, n: string, i: number): string {
  return `${n} ${bestValue(g, i)}`
}

/** 基线对话框只取项目基线 base_metrics；字段缺失时不回退到当前最佳（best），缺失值显示「未测量」 */
function baselineValues(g: any): Array<number | null | undefined> {
  return Array.isArray(g?.base_metrics) ? g.base_metrics : []
}

function hasBaseline(g: any): boolean {
  return !allMetricsBlank(baselineValues(g))
}

function baselineValue(g: any, i: number): string {
  const def = Array.isArray(g?.metric_defs) ? g.metric_defs[i] : undefined
  const raw = baselineValues(g)[i]
  return formatMetricText(def, raw, { domain: g?.domain, index: i })
}

function goalTargetText(g: any, i: number): string {
  const t = g?.target?.[i]
  if (t === null || t === undefined) return '—'
  const def = Array.isArray(g?.metric_defs) ? g.metric_defs[i] : undefined
  return `${metricOp(def, { domain: g?.domain, index: i })} ${formatMetricValue(def, t, { domain: g?.domain, index: i })}`
}

const router = useRouter()
const auth = useAuthStore()
const scopes = [
  { key: 'all', label: '全部可见' },
  { key: 'mine', label: '我创建的' },
  { key: 'shared', label: '企业共享' },
]
const scope = ref('all')
const data = ref<{ stats: any; goals: OverviewGoal[] } | null>(null)
const loading = ref(false)
const expanded = ref<Set<number>>(new Set())
const graphMap = reactive<Record<number, GraphData>>({})
const reportOpen = ref(false)
const reportExp = ref<number | null>(null)
const reviewOpen = ref(false)
const reviewExp = ref(0)
const baselineOpen = ref(false)
const baselineGoal = ref<OverviewGoal | null>(null)
const POLL_INTERVAL_MS = 2500
let timer: number | undefined
let firstLoaded = false
let loadSeq = 0
let activeController: AbortController | null = null
let inFlight = false
let pendingReload = false
let disposed = false

function clearTimer() {
  if (timer !== undefined) {
    window.clearTimeout(timer)
    timer = undefined
  }
}

function pollingAllowed(): boolean {
  return !document.hidden && !reportOpen.value && !reviewOpen.value
}

function scheduleNext() {
  clearTimer()
  if (disposed) return
  timer = window.setTimeout(poll, POLL_INTERVAL_MS)
}

function poll() {
  timer = undefined
  if (disposed) return
  if (!pollingAllowed()) {
    scheduleNext()
    return
  }
  if (inFlight) {
    pendingReload = true
    return
  }
  void load(false)
}

const emptyGraph = (id: number): GraphData => ({
  goal_id: id, mode: 'focus', nodes: [], edges: [], hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0,
})

async function load(initial = false, force = false) {
  if (disposed) return
  if (force) {
    // New round (scope/user change): cancel the in-flight round and invalidate its seq.
    pendingReload = false
    activeController?.abort()
    activeController = null
    inFlight = false
  } else if (inFlight) {
    pendingReload = true
    return
  }
  const seq = ++loadSeq
  const ctrl = new AbortController()
  activeController = ctrl
  inFlight = true
  clearTimer()
  try {
    const res = await api.get(`/overview?scope=${scope.value}`, { signal: ctrl.signal })
    if (seq !== loadSeq || disposed) return
    data.value = res
    if (!firstLoaded && res.goals?.length) {
      firstLoaded = true
      expanded.value = new Set([res.goals[0].id])
    }
    const visibleIds = new Set((res.goals || []).map((g: OverviewGoal) => g.id))
    Object.keys(graphMap).forEach((k) => {
      if (!visibleIds.has(Number(k))) delete graphMap[Number(k)]
    })
    for (const id of expanded.value) {
      if (!visibleIds.has(id)) continue
      if (!graphMap[id]) graphMap[id] = emptyGraph(id)
      try {
        const g = await api.get(`/goals/${id}/graph?mode=focus`, { signal: ctrl.signal })
        if (seq !== loadSeq || disposed) return
        graphMap[id] = g
      } catch {
        if (seq !== loadSeq || disposed) return
        delete graphMap[id]
      }
    }
  } catch (e) {
    if (seq !== loadSeq || disposed) return
    if (initial) {
      ElMessage.error(errText(e))
    }
  } finally {
    if (seq === loadSeq && !disposed) {
      inFlight = false
      activeController = null
      if (initial) loading.value = false
      if (pendingReload) {
        pendingReload = false
        if (pollingAllowed()) void load(false)
        else scheduleNext()
      } else {
        scheduleNext()
      }
    }
  }
}

function setScope(s: string) {
  scope.value = s
  expanded.value = new Set()
  Object.keys(graphMap).forEach((k) => delete graphMap[Number(k)])
  firstLoaded = false
  loading.value = true
  load(true, true)
}

async function toggle(id: number) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else {
    next.add(id)
    try {
      graphMap[id] = await api.get(`/goals/${id}/graph?mode=focus`)
    } catch (e) {
      ElMessage.error(errText(e))
    }
  }
  expanded.value = next
}

function onSelect(g: OverviewGoal, n: GraphNode) {
  if (n.type === 'base') {
    baselineGoal.value = g
    baselineOpen.value = true
    return
  }
  if (n.exp_id) {
    reportExp.value = n.exp_id
    reportOpen.value = true
  }
}

function openReview(expId: number) {
  reviewExp.value = expId
  reviewOpen.value = true
}

function onEvent(ev: Event) {
  const detail = (ev as CustomEvent).detail
  if (detail?.type === 'goal.updated' || detail?.type === 'project.updated') {
    if (inFlight) pendingReload = true
    else void load(false)
  }
}

watch(
  () => auth.user?.id,
  () => {
    if (!auth.user) return
    scope.value = 'all'
    expanded.value = new Set()
    Object.keys(graphMap).forEach((k) => delete graphMap[Number(k)])
    firstLoaded = false
    data.value = null
    loading.value = true
    load(true, true)
  },
)

onMounted(() => {
  disposed = false
  loading.value = true
  load(true)
  window.addEventListener('orbit:event', onEvent)
})

onBeforeUnmount(() => {
  disposed = true
  clearTimer()
  activeController?.abort()
  activeController = null
  inFlight = false
  pendingReload = false
  window.removeEventListener('orbit:event', onEvent)
})
</script>
