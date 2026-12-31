<template>
  <div class="page" data-testid="compare-view">
    <div class="between compare-head">
      <div>
        <button class="link" data-testid="compare-back" @click="goBack">← 返回研究详情</button>
        <h1>
          实验并排对比
          <small v-if="goal" class="muted" data-testid="compare-goal-name">{{ goal.name }}</small>
        </h1>
      </div>
      <button class="small" data-testid="compare-refresh" :disabled="loading" @click="loadCompare">刷新</button>
    </div>

    <p v-if="error" class="failure-box" role="alert" data-testid="compare-error">{{ error }}</p>

    <section class="panel compare-picker" data-testid="compare-picker">
      <div class="between">
        <h2 style="margin: 0">选择实验（最多 8 个）</h2>
        <small class="muted">已选 {{ selectedIds.length }} 个 · 列出最近 100 个已结束实验与运行中实验</small>
      </div>
      <p v-if="pickerLoading" class="muted" data-testid="compare-picker-loading">加载实验列表…</p>
      <div v-else class="compare-picker-list">
        <label v-for="ex in pickerOptions" :key="ex.id" class="compare-pick" :data-testid="`compare-pick-${ex.id}`">
          <input
            type="checkbox"
            :checked="selectedIds.includes(ex.id)"
            :disabled="!selectedIds.includes(ex.id) && selectedIds.length >= 8"
            @change="togglePick(ex.id)"
          />
          <b>EXP-{{ ex.serial }}</b>
          <span class="compare-pick-name">{{ ex.kind_name }}</span>
          <span v-if="ex.state === 'running'" class="tag run">运行中</span>
          <span v-else-if="ex.result" class="tag" :class="resultTagClass(ex.result)">{{ ex.result }}</span>
          <small class="muted">{{ ex.device }}</small>
        </label>
        <p v-if="!pickerOptions.length" class="muted" data-testid="compare-picker-empty">该目标暂无实验</p>
      </div>
    </section>

    <p v-if="loading && !items.length" class="empty" data-testid="compare-loading">加载对比数据…</p>
    <p v-else-if="!selectedIds.length" class="empty" data-testid="compare-empty">请选择至少一个实验开始对比</p>
    <div v-else-if="items.length" class="scroll compare-scroll">
      <table class="compare-table" data-testid="compare-table">
        <thead>
          <tr>
            <th class="compare-field">字段</th>
            <th v-for="ex in items" :key="ex.id" :data-testid="`compare-col-${ex.id}`">
              <b>EXP-{{ ex.serial }}</b>
              <div class="muted compare-col-sub">{{ ex.kind_name }}</div>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.key" :data-testid="`compare-row-${row.key}`">
            <td class="compare-field">{{ row.label }}</td>
            <td
              v-for="(cell, i) in row.cells"
              :key="i"
              :class="{ best: row.best === i, muted: cell === '—' }"
            >
              {{ cell }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, compareExperiments } from '../api/client'
import type { ExperimentDTO, GoalDetail, MetricDef } from '../api/types'
import { errText, testKind, testKindLabel } from '../utils/format'

const route = useRoute()
const router = useRouter()

const goalId = computed(() => Number(route.params.id))
const goal = ref<GoalDetail | null>(null)
const pickerOptions = ref<ExperimentDTO[]>([])
const pickerLoading = ref(false)
const items = ref<ExperimentDTO[]>([])
const loading = ref(false)
const error = ref('')

const selectedIds = computed<number[]>(() => {
  const raw = route.query.ids
  const text = Array.isArray(raw) ? raw.join(',') : String(raw ?? '')
  const out: number[] = []
  for (const part of text.split(',')) {
    const n = Number(part.trim())
    if (Number.isInteger(n) && n > 0 && !out.includes(n)) out.push(n)
  }
  return out
})

function resultTagClass(result: string | null | undefined): string {
  if (result === '刷新最佳') return 'best'
  if (result === '失败') return 'fail'
  if (result === '未超越' || result === '持平') return 'gray'
  return 'gray'
}

const metricDefs = computed<MetricDef[]>(() => {
  const g: any = goal.value
  if (!g) return []
  if (Array.isArray(g.metric_defs) && g.metric_defs.length) return g.metric_defs
  const names: string[] = Array.isArray(g.metric_names) ? g.metric_names : []
  return names.map((name, i) => ({
    key: String(i), name, label: name, unit: '', direction: 'ge', decimals: 2, format: 'number',
  }))
})

function fmtNumber(v: number | null | undefined, decimals = 2): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return n.toFixed(Math.max(0, Math.min(6, decimals)))
}

function fmtMetricValue(def: MetricDef, v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  return fmtNumber(v, def.decimals ?? 2)
}

function fmtTime(s: string | null | undefined): string {
  if (!s) return '—'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  return d.toLocaleString('zh-CN', { hour12: false })
}

function fmtDevice(ex: ExperimentDTO): string {
  const devs = Array.isArray(ex.devices) && ex.devices.length ? ex.devices : [ex.device]
  const text = devs.filter(Boolean).join(' + ')
  return text || '—'
}

interface CompareRow {
  key: string
  label: string
  cells: string[]
  best?: number
  numeric?: (number | null)[]
  direction?: 'ge' | 'le'
}

function bestIndex(values: (number | null)[], direction: 'ge' | 'le'): number | undefined {
  const nums = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
  if (nums.length < 2) return undefined
  const target = direction === 'le' ? Math.min(...nums) : Math.max(...nums)
  const hits = values.map((v, i) => (v === target ? i : -1)).filter((i) => i >= 0)
  return hits.length === 1 ? hits[0] : undefined
}

const rows = computed<CompareRow[]>(() => {
  const exps = items.value
  if (!exps.length) return []
  const out: CompareRow[] = []

  out.push({
    key: 'kind', label: '方向 / 改动',
    cells: exps.map((e) => e.kind_name || '—'),
  })
  out.push({
    key: 'state', label: '状态',
    cells: exps.map((e) => (e.state === 'running' ? `运行中 · ${e.progress}%` : e.state === 'completed' ? '已完成' : e.state || '—')),
  })
  out.push({
    key: 'result', label: '结果',
    cells: exps.map((e) => e.result || '—'),
  })
  out.push({
    key: 'device', label: '设备',
    cells: exps.map((e) => `${fmtDevice(e)}${e.gpu_count && e.gpu_count > 1 ? `（${e.gpu_count} 卡）` : ''}`),
  })
  out.push({
    key: 'parent', label: '父实验',
    cells: exps.map((e) => (e.parent ? `EXP-${e.parent}` : '基线')),
  })

  metricDefs.value.forEach((def, i) => {
    const values = exps.map((e) => {
      const v = Array.isArray(e.metrics) ? e.metrics[i] : null
      return typeof v === 'number' && Number.isFinite(v) ? v : null
    })
    const direction: 'ge' | 'le' = def.direction === 'le' ? 'le' : 'ge'
    out.push({
      key: `metric-${i}`,
      label: `${def.label || def.name}${def.unit ? `（${def.unit}）` : ''}`,
      cells: values.map((v) => fmtMetricValue(def, v)),
      numeric: values,
      direction,
      best: bestIndex(values, direction),
    })
  })

  // 测试集指标：取各实验 test_metrics 的并集
  const goalTests = Array.isArray((goal.value as any)?.tests) ? (goal.value as any).tests : []
  const kindByName = new Map<string, string>()
  for (const t of goalTests) {
    if (Array.isArray(t) && t[0]) kindByName.set(String(t[0]), testKind(t))
  }
  const testNames: string[] = []
  for (const e of exps) {
    const tm = e.test_metrics as Record<string, Record<string, number>> | null | undefined
    for (const name of Object.keys(tm || {})) {
      if (!testNames.includes(name)) testNames.push(name)
    }
  }
  const metricLabel = (key: string): string => {
    const def = metricDefs.value.find((d) => d.key === key || d.test_metric === key)
    const name = def?.label || def?.name || ''
    if (name) return name
    return key
  }
  for (const testName of testNames) {
    const kind = kindByName.get(testName) || ''
    const kindText = kind ? `（${testKindLabel(kind)}）` : ''
    const keys: string[] = []
    for (const e of exps) {
      const entry = (e.test_metrics as any)?.[testName]
      if (entry && typeof entry === 'object') {
        for (const k of Object.keys(entry)) {
          if (!keys.includes(k)) keys.push(k)
        }
      }
    }
    for (const key of keys) {
      const values = exps.map((e) => {
        const raw = (e.test_metrics as any)?.[testName]?.[key]
        return typeof raw === 'number' && Number.isFinite(raw) ? raw : null
      })
      const def = metricDefs.value.find((d) => d.key === key || d.test_metric === key)
      const direction: 'ge' | 'le' = def?.direction === 'le' ? 'le' : 'ge'
      const unit = def?.unit || ''
      const unitText = unit && unit !== '%' && unit !== '次' ? `（${unit}）` : ''
      out.push({
        key: `test-${testName}-${key}`,
        label: `${testName}${kindText} · ${metricLabel(key)}${unitText}`,
        cells: values.map((v) => (v === null ? '—' : fmtNumber(v, def?.decimals ?? 2))),
        numeric: values,
        direction,
        best: bestIndex(values, direction),
      })
    }
  }

  // 条件核对：按条件序号对齐（同一目标的实验条件一致）
  const maxConds = Math.max(0, ...exps.map((e) => (Array.isArray(e.condition_results) ? e.condition_results.length : 0)))
  for (let i = 0; i < maxConds; i += 1) {
    const first = exps.map((e) => (e.condition_results || [])[i]).find(Boolean)
    out.push({
      key: `condition-${i}`,
      label: `条件 · ${first?.text || `条件 ${i + 1}`}`,
      cells: exps.map((e) => {
        const c = (e.condition_results || [])[i]
        if (!c) return '—'
        if (c.missing || c.actual === null || c.actual === undefined) return '✗ 缺数据'
        const actual = typeof c.actual === 'number' ? fmtNumber(c.actual, 2) : String(c.actual)
        return `${c.satisfied ? '✓' : '✗'} ${actual}`
      }),
    })
  }

  out.push({
    key: 'created', label: '开始时间',
    cells: exps.map((e) => fmtTime(e.created_at)),
  })
  out.push({
    key: 'finished', label: '完成时间',
    cells: exps.map((e) => fmtTime(e.finished_at)),
  })
  out.push({
    key: 'workspace_note', label: '改动说明',
    cells: exps.map((e) => e.workspace_note || '—'),
  })
  out.push({
    key: 'note', label: '备注',
    cells: exps.map((e) => e.note || '—'),
  })
  return out
})

async function loadGoal() {
  try {
    goal.value = await api.get<GoalDetail>(`/goals/${goalId.value}`)
  } catch (e) {
    error.value = errText(e)
  }
}

async function loadPicker() {
  pickerLoading.value = true
  try {
    const res = await api.get<any>(`/goals/${goalId.value}/experiments?page=1&page_size=100`)
    const merged: ExperimentDTO[] = []
    for (const ex of [...(res?.live || []), ...(res?.items || [])]) {
      if (ex && ex.id && !merged.some((x) => x.id === ex.id)) merged.push(ex)
    }
    merged.sort((a, b) => a.serial - b.serial)
    pickerOptions.value = merged
  } catch (e) {
    error.value = errText(e)
  } finally {
    pickerLoading.value = false
  }
}

async function loadCompare() {
  if (!selectedIds.value.length) {
    items.value = []
    return
  }
  loading.value = true
  error.value = ''
  try {
    const res = await compareExperiments(selectedIds.value)
    items.value = Array.isArray(res?.items) ? res.items : []
  } catch (e) {
    error.value = errText(e)
    items.value = []
  } finally {
    loading.value = false
  }
}

function togglePick(id: number) {
  const current = selectedIds.value
  const next = current.includes(id) ? current.filter((x) => x !== id) : [...current, id]
  void router.replace({ path: route.path, query: next.length ? { ids: next.join(',') } : {} })
}

function goBack() {
  void router.push(`/goals/${goalId.value}`)
}

watch(() => route.query.ids, () => {
  void loadCompare()
})

onMounted(async () => {
  await loadGoal()
  void loadPicker()
  await loadCompare()
})
</script>

<style scoped>
.compare-head {
  align-items: flex-start;
  margin-bottom: 8px;
}
.compare-head h1 {
  margin: 4px 0 0;
  font-size: 18px;
}
.compare-head h1 small {
  font-size: 12px;
  font-weight: normal;
  margin-left: 6px;
}
.compare-picker {
  margin-bottom: 12px;
}
.compare-picker-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin-top: 8px;
  max-height: 180px;
  overflow: auto;
}
.compare-pick {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border: 1px solid #e4ebf5;
  border-radius: 6px;
  cursor: pointer;
  font-size: 12px;
}
.compare-pick-name {
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.compare-scroll {
  overflow: auto;
}
.compare-table {
  border-collapse: collapse;
  width: 100%;
  font-size: 12px;
}
.compare-table th,
.compare-table td {
  border: 1px solid #e4ebf5;
  padding: 6px 10px;
  text-align: left;
  vertical-align: top;
  white-space: pre-wrap;
  word-break: break-word;
  min-width: 140px;
}
.compare-table th {
  background: #f6f8fc;
}
.compare-field {
  position: sticky;
  left: 0;
  background: #f6f8fc;
  min-width: 130px !important;
  color: #36465d;
  font-weight: 600;
  z-index: 1;
}
.compare-table td.best {
  background: #e8f6ee;
  color: #0b7a58;
  font-weight: 600;
}
.compare-col-sub {
  font-size: 11px;
  font-weight: normal;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
