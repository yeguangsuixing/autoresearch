<template>
  <div v-if="data">
    <h1>存储管理 <span v-if="!data.can_manage" class="tag gray">只读</span></h1>
    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">
          企业磁盘
          <small class="muted" style="font-weight: 400; font-size: 12px">全部运行环境合计</small>
          <span v-if="data.simulated === true" class="tag gray" data-testid="storage-simulated">模拟容量</span>
        </h2>
        <span class="tag gray">{{ data.can_manage ? '企业管理员可操作' : '仅企业管理员可操作' }}</span>
      </div>
      <div class="row" style="margin: 10px 0">
        <span class="bar" style="width: 100%; max-width: 720px; height: 10px">
          <span :style="{ width: usagePercent + '%' }" />
        </span>
        <b data-testid="storage-used">{{ usageText }}</b>
      </div>
      <p v-if="!hasCapacity && data.note" class="muted" data-testid="storage-note" style="margin: 2px 0 6px">{{ data.note }}</p>
      <p>保护基准、最佳、运行恢复点及被引用的模型。只回收未锁定的过期中间文件。</p>
      <div class="row">
        <span v-if="data.locked" class="tag fail">中间文件已锁定</span>
        <span v-if="data.auto" class="tag run">自动清理已开启</span>
        <span v-if="highWater" class="em warn">存储水位达到 85% 预警阈值</span>
      </div>
      <div v-if="data.can_manage" class="storage-actions" style="margin-top: 10px">
        <div class="row">
          <button class="small" data-testid="storage-grow" :disabled="!growSupported" @click="act('grow')">{{ growLabel }}</button>
          <button class="small danger" data-testid="storage-cleanup" :disabled="!cleanupSupported" @click="cleanupOpen = true">执行手动清理</button>
        </div>
        <details class="more-actions">
          <summary title="更多存储操作">更多 ⋯</summary>
          <div class="row">
            <button class="small" data-testid="storage-lock" @click="act('toggle_lock')">{{ data.locked ? '解除锁定' : '锁定中间文件' }}</button>
            <button class="small" data-testid="storage-auto" @click="act('toggle_auto')">{{ data.auto ? '关闭自动清理' : '启用自动清理' }}</button>
          </div>
        </details>
      </div>
      <p v-if="data.can_manage && growNote" class="muted" data-testid="storage-grow-note" style="margin: 4px 0 0">{{ growNote }}</p>
      <p v-if="data.can_manage && cleanupNote" class="muted" data-testid="storage-cleanup-note" style="margin: 4px 0 0">{{ cleanupNote }}</p>
      <p style="font-size: 12px" class="muted">达到 85% 自动回收到 70%；中间文件锁定时停止回收，受保护的 Checkpoint 不会被删除。</p>
      <h3 style="margin: 12px 0 6px; font-size: 14px">按运行环境统计</h3>
      <div class="scroll">
        <table data-testid="storage-envs">
          <thead>
            <tr>
              <th>运行环境</th><th>状态</th><th>容量 GB</th><th>已用 GB</th>
              <th>Orbit 占用</th><th>受保护</th><th>可回收</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="env in environments" :key="'env-' + env.id" :data-testid="'storage-env-' + env.id">
              <td>
                {{ env.name }}
                <br /><small class="muted">{{ env.host }}<template v-if="env.root"> · {{ env.root }}</template></small>
              </td>
              <td>
                <span class="tag" :class="env.status === 'ok' ? 'best' : 'gray'">
                  {{ env.status === 'ok' ? '在线' : (env.status === 'unknown' ? '未知' : '不可达') }}
                </span>
              </td>
              <td>{{ gbText(env.capacity_gb) }}</td>
              <td>{{ gbText(env.used_gb) }}</td>
              <td>{{ gbText(env.orbit_used_gb) }}</td>
              <td>{{ gbText(env.protected_gb) }}</td>
              <td>{{ env.reclaimable_gb === null || env.reclaimable_gb === undefined ? '需在远端执行' : gbText(env.reclaimable_gb) }}</td>
            </tr>
            <tr v-if="!environments.length"><td colspan="7">尚未配置运行环境</td></tr>
          </tbody>
        </table>
      </div>
      <h3 style="margin: 12px 0 6px; font-size: 14px">存储趋势</h3>
      <div class="row" style="gap: 8px; align-items: center; margin-bottom: 6px">
        <select v-model.number="historyEnv" data-testid="storage-history-env" @change="loadHistory">
          <option v-for="env in environments" :key="'opt-' + env.id" :value="env.id">{{ env.name }}</option>
        </select>
        <select v-model.number="historyHours" data-testid="storage-history-range" @change="loadHistory">
          <option :value="24">近 24 小时</option>
          <option :value="168">近 7 天</option>
          <option :value="720">近 30 天</option>
        </select>
        <small v-if="historyLoading" class="muted">加载中…</small>
        <small v-else-if="!historyPoints.length" class="muted" data-testid="storage-history-empty">
          暂无采样数据（每 15 分钟记录一次，服务启动后先采一次基线）
        </small>
      </div>
      <div ref="chartEl" class="storage-history-chart" data-testid="storage-history-chart" />

      <h3 style="margin: 12px 0 6px; font-size: 14px">本机工作目录资产组</h3>
      <div class="scroll">
        <table data-testid="storage-assets">
          <thead><tr><th>资产组</th><th>占用 GB</th><th>策略</th></tr></thead>
          <tbody>
            <tr><td>数据及受保护成果（含 {{ data.protected_checkpoints }} 个 Checkpoint）</td><td>{{ gbText(data.protected_gb) }}</td><td><span class="tag best">禁止删除</span></td></tr>
            <tr><td>过期中间 Checkpoint</td><td>{{ gbText(data.reclaimable_gb) }}</td><td><span class="tag" :class="data.locked ? 'fail' : 'gray'">{{ data.locked ? '已锁定' : '可回收' }}</span></td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>Checkpoint 引用保护</h2>
      <p>共保护 {{ data.protected_sources }} 份来源权重，已被后续实验复用 {{ data.reuse_count }} 次。</p>
      <div class="scroll">
        <table>
          <thead><tr><th>项目</th><th>目标</th><th>受保护来源权重</th><th>复用次数</th></tr></thead>
          <tbody>
            <tr v-for="p in data.protection" :key="p.goal_id">
              <td>{{ p.project_name }}</td>
              <td>{{ p.goal_name }}</td>
              <td>{{ p.protected_sources }} 份</td>
              <td>{{ p.reuse_count }} 次</td>
            </tr>
            <tr v-if="!data.protection.length"><td colspan="4" class="empty">暂无受保护的复用权重</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>清理记录</h2>
      <div v-if="data.events.length" data-testid="storage-events">
        <p v-for="(e, i) in data.events" :key="i" style="margin: 4px 0">{{ e }}</p>
      </div>
      <p v-else class="muted">暂无清理记录</p>
    </section>

    <el-dialog
      :model-value="cleanupOpen"
      title="执行手动清理"
      width="min(440px, 96vw)"
      @update:model-value="(v: boolean) => { if (!v) cleanupOpen = false }"
    >
      <p>将回收未锁定的过期中间文件；受保护的 Checkpoint 不会被删除。确定继续吗？</p>
      <div class="between">
        <button type="button" class="small" @click="cleanupOpen = false">取消</button>
        <button type="button" class="small danger" data-testid="storage-cleanup-confirm" @click="confirmCleanup">确认清理</button>
      </div>
    </el-dialog>
  </div>
  <div v-else class="empty">加载存储信息中…</div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])
import { errText } from '../utils/format'

const data = ref<any | null>(null)
const cleanupOpen = ref(false)

/** 容量数值：null/undefined/非数字显示「—」，不直接渲染 null */
function gbText(v: any): string {
  if (v === null || v === undefined || v === '') return '—'
  const n = Number(v)
  return Number.isFinite(n) ? String(n) : '—'
}

/** 是否具备真实容量数据（used_gb 与 capacity_gb 都有效且容量 > 0）；缺失时不做任何计算/比较 */
const chartEl = ref<HTMLElement | null>(null)
const historyEnv = ref(0)
const historyHours = ref(24)
const historyPoints = ref<any[]>([])
const historyLoading = ref(false)
let historyChart: echarts.ECharts | null = null

function canRenderChart(): boolean {
  try {
    const probe = document.createElement('canvas')
    return !!probe.getContext('2d')
  } catch {
    return false
  }
}

function renderHistory() {
  if (!chartEl.value || !canRenderChart()) return
  if (!historyChart) {
    try {
      historyChart = echarts.init(chartEl.value)
    } catch {
      // 无 canvas 上下文（jsdom / 老旧浏览器）时降级为不渲染图表，不影响数据展示
      historyChart = null
      return
    }
  }
  const points = historyPoints.value
  const labels = points.map((p) => (p.at || '').replace('T', ' ').slice(5, 16))
  const series = (name: string, key: string, color: string) => ({
    name,
    type: 'line',
    showSymbol: false,
    smooth: true,
    lineStyle: { width: 2, color },
    itemStyle: { color },
    data: points.map((p) => (typeof p[key] === 'number' ? p[key] : null)),
  })
  if (!historyChart) return
  historyChart.setOption(
    {
      animation: false,
      grid: { left: 52, right: 16, top: 28, bottom: 28 },
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { fontSize: 11 } },
      xAxis: { type: 'category', data: labels, axisLabel: { fontSize: 10 }, boundaryGap: false },
      yAxis: {
        type: 'value',
        name: 'GB',
        nameTextStyle: { fontSize: 10 },
        axisLabel: { fontSize: 10 },
        splitLine: { lineStyle: { color: '#eef2f8' } },
      },
      series: [
        series('已用', 'used_gb', '#315ee7'),
        series('Orbit 占用', 'orbit_used_gb', '#19a974'),
        series('可回收', 'reclaimable_gb', '#e0a21c'),
      ],
    },
    true,
  )
  historyChart.resize()
}

async function loadHistory() {
  historyLoading.value = true
  try {
    const res = await api.get<{ points: any[] }>(
      `/storage/history?env_id=${historyEnv.value}&hours=${historyHours.value}`,
    )
    historyPoints.value = res?.points || []
  } catch {
    historyPoints.value = []
  } finally {
    historyLoading.value = false
    renderHistory()
  }
}

function onResize() {
  historyChart?.resize()
}

const environments = computed(() => {
  const list = (data.value as any)?.environments
  return Array.isArray(list) ? list : []
})

const hasCapacity = computed(() => {
  const d: any = data.value
  if (!d) return false
  const used = d.used_gb
  const cap = d.capacity_gb
  if (used === null || used === undefined || cap === null || cap === undefined) return false
  const u = Number(used)
  const c = Number(cap)
  return Number.isFinite(u) && Number.isFinite(c) && c > 0
})
const usagePercent = computed(() => {
  const d: any = data.value
  if (!hasCapacity.value || !d) return 0
  return Math.max(0, Math.min(100, (Number(d.used_gb) / Number(d.capacity_gb)) * 100))
})
const highWater = computed(() => {
  const d: any = data.value
  if (!hasCapacity.value || !d) return false
  return Number(d.used_gb) >= Number(d.capacity_gb) * 0.85
})
const usageText = computed(() => {
  const d: any = data.value
  if (!d) return ''
  if (!hasCapacity.value) return '未接入真实磁盘采集'
  return `${d.used_gb} / ${d.capacity_gb} GB`
})

/** 后端可选返回的可用操作列表 */
const actionList = computed<string[] | null>(() => {
  const d: any = data.value
  if (!d) return null
  if (Array.isArray(d.available_actions)) return d.available_actions.map(String)
  if (Array.isArray(d.actions)) return d.actions.map(String)
  return null
})

/** lock/auto 保持可用；grow/cleanup 必须由后端 available_actions 明确声明支持才启用 */
function actionSupported(action: string): boolean {
  const d: any = data.value
  if (!d) return false
  if (action === 'toggle_lock' || action === 'toggle_auto') return true
  const list = actionList.value
  return !!list && list.includes(action)
}

const growSupported = computed(() => actionSupported('grow'))
const cleanupSupported = computed(() => actionSupported('cleanup'))
const growLabel = computed(() => {
  const d: any = data.value
  if (!d) return '新增容量'
  const gb = Number(d.grow_gb)
  if (Number.isFinite(gb) && gb > 0) return `扩容 ${gb} GB`
  return d.simulated === true ? '模拟新增容量（示意）' : '新增容量'
})
const growNote = computed(() => {
  const d: any = data.value
  if (!d || growSupported.value) return ''
  return '本机磁盘不支持在线扩容：请扩容宿主机磁盘，或迁移 WORKSPACE_DIR 到更大分区'
})
const cleanupNote = computed(() => {
  const d: any = data.value
  if (!d || cleanupSupported.value) return ''
  return '当前没有可回收的过期中间文件'
})

async function load() {
  try {
    data.value = await api.get('/storage')
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function act(action: string) {
  if (!actionSupported(action)) return
  try {
    const res: any = await api.post('/storage/actions', { action })
    if (res && typeof res === 'object') {
      if (res.storage && typeof res.storage === 'object') data.value = { ...(data.value || {}), ...res.storage }
      else if (res.capacity_gb !== undefined || res.used_gb !== undefined) data.value = { ...(data.value || {}), ...res }
    }
    if (res && res.ok === false) {
      ElMessage.error(String(res.error || res.message || '存储操作失败'))
      return
    }
    // 仅按接口返回的文案提示；没有返回消息时不虚构“已生效”成功文案
    if (res && typeof res.message === 'string' && res.message) {
      ElMessage.success(res.message)
      return
    }
    if (res && res.simulated === true) {
      ElMessage.success('模拟操作已执行（未变更真实磁盘）')
    }
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function confirmCleanup() {
  cleanupOpen.value = false
  await act('cleanup')
}

onMounted(async () => {
  await load()
  await loadHistory()
  window.addEventListener('resize', onResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  historyChart?.dispose()
  historyChart = null
})
</script>

<style scoped>
.storage-history-chart {
  width: 100%;
  height: 220px;
}
.storage-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.storage-actions .row {
  gap: 8px;
}
.more-actions {
  position: relative;
}
.more-actions summary {
  cursor: pointer;
  color: #295ac9;
  font-size: 12px;
  padding: 3px 6px;
  border-radius: 7px;
  list-style: none;
}
.more-actions summary::-webkit-details-marker {
  display: none;
}
.more-actions summary:hover {
  background: #eef3ff;
  color: #2455cc;
}
.more-actions[open] summary {
  background: #eaf0ff;
}
.more-actions .row {
  gap: 8px;
  margin-top: 6px;
}
</style>
