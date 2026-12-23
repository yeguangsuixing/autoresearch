<template>
  <el-dialog :model-value="modelValue" :title="previousGoal ? '修订目标 · ' + previousGoal.name : '新建目标 · ' + project?.name" width="min(680px, 96vw)" @update:model-value="emit('update:modelValue', $event)">
    <form v-if="project" @submit.prevent="submit">
      <label>目标名称<input v-model.trim="name" data-testid="target-name" required placeholder="例如：提升分类准确率" /></label>
      <p style="margin: 12px 0 4px"><b>选择要同时满足的目标指标</b></p>
      <div v-for="(label, i) in project.metric_names" :key="i" v-show="(project.metric_keys || []).includes(i)" class="row" style="margin: 6px 0">
        <label style="margin: 0; flex: 0 0 170px">
          <input v-model="enabled[i]" type="checkbox" :data-testid="'target-enable-' + i" :disabled="!(project.metric_keys || []).includes(i)" /> {{ label }}
        </label>
        <span style="width: 24px; text-align: center">{{ opSymbol(op[i]) }}</span>
        <input v-model.number="values[i]" type="number" :step="defs[i]?.format === 'integer' ? 1 : 'any'" min="0" :disabled="!enabled[i]" :data-testid="'target-value-' + i" style="width: 120px" />
        <span v-if="defs[i]?.unit" class="muted" data-testid="'target-unit-' + i">{{ defs[i]?.unit }}</span>
      </div>

      <hr />
      <p><b>选择独立测试集（至少一项）</b></p>
      <div class="row" style="flex-wrap: wrap">
        <label v-for="(t, i) in project.tests" :key="t[0]" style="margin: 2px 10px 2px 0">
          <input v-model="selectedTests" type="checkbox" :value="t[0]" :data-testid="'target-test-' + i" />
          {{ t[0] }}
          <span v-if="testKind(t)" class="tag gray" :data-testid="'target-test-kind-' + i">{{ testKindLabel(testKind(t), project.test_kind_options) }}</span>
        </label>
      </div>
      <p v-if="project.task_type === 'wake_word' && !hasWakeTests" class="muted" data-testid="target-test-kind-hint" style="margin: 4px 0 0">
        请先在项目页把测试集标记为唤醒测试集或误唤醒测试集
      </p>

      <template v-if="showConditions">
        <hr />
        <div data-testid="target-conditions">
          <div class="row" style="justify-content: space-between; margin-bottom: 6px">
            <b>目标条件（全部满足，可添加多条）</b>
            <button type="button" class="small" data-testid="target-add-condition" @click="addCondition">＋ 添加条件</button>
          </div>
          <p v-if="!conditions.length" class="muted" style="margin: 2px 0 6px">暂未添加条件；可只按上方目标指标判定，也可添加多条测试集条件（全部满足）。</p>
          <div v-for="(c, ci) in conditions" :key="ci" :data-testid="'target-condition-' + ci" class="cond-box">
            <div class="row" style="flex-wrap: wrap; gap: 6px">
              <select v-model="c.key" :data-testid="'cond-type-' + ci" style="min-width: 220px" @change="onCondTypeChange(c)">
                <option v-for="o in condTypeOptions" :key="o.key" :value="o.key">{{ o.label }}</option>
              </select>
              <button type="button" class="small" :data-testid="'cond-remove-' + ci" @click="removeCondition(ci)">删除</button>
            </div>
            <div class="row cond-tests" style="flex-wrap: wrap; gap: 4px 10px; margin-top: 6px">
              <template v-if="condTestOptions(c).length">
                <label v-for="t in condTestOptions(c)" :key="t.name" style="margin: 0">
                  <input
                    type="checkbox"
                    :checked="c.tests.includes(t.name)"
                    :data-testid="'cond-tests-' + ci + '-' + t.name"
                    @change="toggleCondTest(c, t.name, ($event.target as HTMLInputElement).checked)"
                  />
                  {{ t.name }}
                </label>
              </template>
              <small v-else class="muted" :data-testid="'cond-tests-empty-' + ci">暂无可选测试集</small>
            </div>
            <div class="row" style="margin-top: 6px; gap: 6px">
              <span>{{ condOpSymbol(c) }}</span>
              <input
                v-model="c.value"
                type="number"
                :step="condStep(c)"
                min="0"
                placeholder="目标值"
                :data-testid="'cond-value-' + ci"
                style="width: 110px"
              />
              <span class="muted">{{ condUnit(c) }}</span>
              <small v-if="condScope(c) !== 'single' && c.tests.length === 1" class="muted" :data-testid="'cond-hint-' + ci">建议选择 2 个及以上测试集</small>
            </div>
            <small class="muted cond-preview" :data-testid="'cond-preview-' + ci">{{ condPreview(c) }}</small>
          </div>
        </div>
      </template>

      <hr />
      <p><b>计算资源</b></p>
      <p class="muted" data-testid="target-env-info" style="margin: 2px 0 6px">{{ envInfo }}</p>
      <div class="row">
        <select v-if="canUseGpu" v-model="mode" data-testid="resource-mode" style="width: 120px">
          <option value="CPU">CPU</option>
          <option value="GPU">GPU</option>
        </select>
        <template v-if="mode === 'CPU' || !canUseGpu">
          <span>并发实验数</span>
          <input v-model.number="concurrency" type="number" min="1" :max="cpuMax" data-testid="target-concurrency" style="width: 90px" />
        </template>
      </div>
      <p v-if="resourceNote" class="muted" data-testid="target-resource-note" style="margin: 4px 0 0">{{ resourceNote }}</p>
      <div v-if="canUseGpu && mode === 'GPU'" style="margin-top: 8px">
        <div v-for="g in gpuList" :key="g.index" class="row gpu-row">
          <label class="gpu-name" :title="g.label">
            <input v-model="gpuUse[g.index]" type="checkbox" :data-testid="'gpu-use-' + g.index" /> {{ g.label }}
          </label>
          <span>每卡</span>
          <input v-model.number="gpuLimit[g.index]" type="number" min="1" :max="isSsh ? slotMax : 12" :disabled="!gpuUse[g.index]" :data-testid="'gpu-limit-' + g.index" style="width: 76px" />
          <span>个实验</span>
        </div>
      </div>
      <p data-testid="target-total" class="muted">
        {{ totalText }}
      </p>
      <p v-if="error" class="error-text" role="alert" data-testid="target-error">{{ error }}</p>
      <div class="between">
        <small>创建后需手动点击「开始研究」，不会自动消耗资源。</small>
        <div class="row">
          <button type="button" @click="emit('update:modelValue', false)">取消</button>
          <button type="submit" class="primary" data-testid="target-submit" :disabled="saving">{{ saving ? '提交中…' : previousGoal ? '创建修订目标' : '创建目标' }}</button>
        </div>
      </div>
    </form>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import type { GoalCondition, MetricDef, ResourceOptions, TestItem, TestKindOption } from '../api/types'
import { conditionText, errText, opSymbol, testKind, testKindLabel } from '../utils/format'

interface ProjectLite {
  id: number
  name: string
  domain: number
  metric_names: string[]
  metric_keys: number[]
  tests: TestItem[]
  task_type?: string
  task_type_label?: string
  metric_defs?: MetricDef[]
  test_kind_options?: TestKindOption[]
  resource_options?: ResourceOptions | null
}
interface PreviousGoal {
  id: number
  name: string
  target: (number | null)[]
  tests: TestItem[]
  slots: string[] | null
  n: number
  concurrency?: number | null
  conditions?: GoalCondition[]
}
interface CondDraft {
  /** `${metric}|${scope}` */
  key: string
  tests: string[]
  value: number | string | null
}
interface GpuRow {
  index: number
  label: string
}

const props = defineProps<{ modelValue: boolean; project: ProjectLite | null; previousGoal?: PreviousGoal | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void; (e: 'created', goal: any): void }>()

const name = ref('')
const enabled = reactive<boolean[]>([])
const op = reactive<string[]>([])
const values = reactive<any[]>([])
const selectedTests = ref<string[]>([])
const conditions = ref<CondDraft[]>([])
const mode = ref<'CPU' | 'GPU'>('CPU')
const concurrency = ref(4)
const gpuUse = reactive<Record<number, boolean>>({})
const gpuLimit = reactive<Record<number, number>>({})
const saving = ref(false)
const error = ref('')

const metricCount = computed(() => {
  const p = props.project
  if (!p) return 0
  const n = Array.isArray(p.metric_names) ? p.metric_names.length : 0
  return n || 3
})
const defs = computed<MetricDef[]>(() => (Array.isArray(props.project?.metric_defs) ? props.project!.metric_defs! : []))
const condMetrics = computed(() => defs.value.filter((d) => !!d && !!d.test_metric))
const showConditions = computed(() => condMetrics.value.length > 0)
const hasWakeTests = computed(() => (props.project?.tests || []).some((t) => testKind(t) === 'wake' || testKind(t) === 'false_wake'))

const ro = computed<ResourceOptions | null>(() => props.project?.resource_options || null)
const isSsh = computed(() => ro.value?.mode === 'ssh')
const sshGpus = computed(() => (isSsh.value && Array.isArray(ro.value?.gpus) ? ro.value!.gpus! : []))
const canUseGpu = computed(() => (isSsh.value ? !!(ro.value?.probed && sshGpus.value.length > 0) : true))
const cpuMax = computed(() => (isSsh.value ? Math.max(1, Number(ro.value?.cpu_max) || 50) : 50))
const slotMax = computed(() => (isSsh.value ? Math.max(1, Number(ro.value?.slot_max) || 50) : 0))
const simGpuCount = computed(() => {
  if (isSsh.value) return 0
  const n = Number(ro.value?.legacy_gpu_count)
  return Number.isFinite(n) && n > 0 ? Math.min(8, Math.floor(n)) : 4
})
const gpuList = computed<GpuRow[]>(() => {
  if (isSsh.value) {
    return sshGpus.value.map((g) => ({
      index: Number(g.index),
      label: String(g.label || (g.name ? `${g.name}` : `GPU ${g.index}`)),
    }))
  }
  return Array.from({ length: simGpuCount.value }, (_, i) => ({ index: i, label: `GPU ${i}` }))
})

const envInfo = computed(() => {
  const r = ro.value
  if (!isSsh.value || !r) return '模拟模式（未绑定运行环境）'
  const envName = r.env_name || (r.env_id ? `环境 #${r.env_id}` : '运行环境')
  if (!r.probed) return `运行环境：${envName}（尚未探测，请先在运行环境页测试连接）`
  const parts = [`运行环境：${envName}`]
  if (sshGpus.value.length) parts.push(`GPU 槽位上限 ${slotMax.value}`)
  parts.push(`CPU 并发上限 ${cpuMax.value}`)
  return parts.join(' · ')
})
const resourceNote = computed(() => {
  const r = ro.value
  if (!isSsh.value || !r) return ''
  if (!r.probed) return '运行环境尚未探测，请在运行环境页测试连接获取 GPU 信息；当前仅可使用 CPU 并发'
  if (!sshGpus.value.length) return '该运行环境未探测到 GPU，仅可使用 CPU 并发'
  return ''
})

const slots = computed(() => {
  const out: string[] = []
  if (mode.value !== 'GPU') return out
  for (const g of gpuList.value) {
    if (!gpuUse[g.index]) continue
    const lim = Math.max(1, Math.floor(Number(gpuLimit[g.index]) || 1))
    for (let k = 0; k < lim; k++) out.push(`GPU ${g.index}`)
  }
  return out
})
const totalText = computed(() => {
  if (mode.value === 'GPU') {
    const names = [...new Set(slots.value)]
    const detail = names.map((d) => d + '×' + slots.value.filter((x) => x === d).length).join('，') || '未选择显卡'
    let s = `合计 ${slots.value.length} 个槽位（${detail}）`
    if (isSsh.value && slots.value.length > slotMax.value) s += ` · 超过运行环境上限 ${slotMax.value}`
    return s
  }
  let s = `合计 ${concurrency.value} 个并发槽位`
  if (isSsh.value && Number(concurrency.value) > cpuMax.value) s += ` · 超过运行环境上限 ${cpuMax.value}`
  return s
})

/* ---------- 目标条件构建 ---------- */

function kindNoun(kind?: string): string {
  if (kind === 'wake') return '唤醒测试集'
  if (kind === 'false_wake') return '误唤醒测试集'
  return '测试集'
}
function condTypeLabel(d: MetricDef, scope: 'single' | 'avg' | 'sum'): string {
  const noun = kindNoun(d.test_kind)
  const name = String(d.name || d.label || d.key || '')
  const sp = /^[A-Za-z]/.test(name) ? ' ' : ''
  if (scope === 'single') return `单个${noun}的${sp}${name}`
  if (scope === 'avg') return `多个${noun}的平均${sp}${name}`
  const totalName = name.endsWith('次数') ? name.slice(0, -2) + '总次数' : '总' + name
  return `多个${noun}的${totalName}`
}
const condTypeOptions = computed(() => {
  const out: { key: string; label: string }[] = []
  for (const d of condMetrics.value) {
    const metric = String(d.key)
    out.push({ key: `${metric}|single`, label: condTypeLabel(d, 'single') })
    if (d.aggregate === 'avg' || !d.summable) out.push({ key: `${metric}|avg`, label: condTypeLabel(d, 'avg') })
    if (d.summable) out.push({ key: `${metric}|sum`, label: condTypeLabel(d, 'sum') })
  }
  return out
})
function condParts(c: CondDraft): { metric: string; scope: 'single' | 'avg' | 'sum' } {
  const raw = String(c.key || '')
  const idx = raw.indexOf('|')
  const metric = idx >= 0 ? raw.slice(0, idx) : raw
  const sc = idx >= 0 ? raw.slice(idx + 1) : 'single'
  const scope: 'single' | 'avg' | 'sum' = sc === 'avg' || sc === 'sum' ? sc : 'single'
  return { metric, scope }
}
function condScope(c: CondDraft): 'single' | 'avg' | 'sum' {
  return condParts(c).scope
}
function condDef(c: CondDraft): MetricDef | undefined {
  const { metric } = condParts(c)
  return defs.value.find((d) => d.key === metric && !!d.test_metric)
}
function condTestOptions(c: CondDraft): { name: string; kind: string }[] {
  const d = condDef(c)
  const tests = props.project?.tests || []
  const tk = String(d?.test_kind ?? '')
  if (tk === 'wake') return tests.filter((t) => testKind(t) === 'wake').map((t) => ({ name: t[0], kind: 'wake' }))
  if (tk === 'false_wake') return tests.filter((t) => testKind(t) === 'false_wake').map((t) => ({ name: t[0], kind: 'false_wake' }))
  return tests.map((t) => ({ name: t[0], kind: testKind(t) }))
}
function condOpSymbol(c: CondDraft): string {
  return opSymbol(condDef(c)?.direction)
}
function condUnit(c: CondDraft): string {
  return String(condDef(c)?.unit ?? '')
}
function condStep(c: CondDraft): number | 'any' {
  return condDef(c)?.format === 'integer' ? 1 : 'any'
}
function condPreview(c: CondDraft): string {
  const d = condDef(c)
  if (!d) return ''
  const { scope } = condParts(c)
  const raw = c.value
  const val = raw === '' || raw === null || raw === undefined ? null : Number(raw)
  return conditionText(
    {
      metric: d.key,
      metric_label: d.name,
      scope,
      tests: c.tests,
      op: d.direction === 'le' ? 'le' : 'ge',
      value: val as any,
      unit: d.unit,
    },
    defs.value,
  )
}
function addCondition() {
  if (!condTypeOptions.value.length) return
  conditions.value.push({ key: condTypeOptions.value[0].key, tests: [], value: '' })
}
function removeCondition(ci: number) {
  conditions.value.splice(ci, 1)
}
function onCondTypeChange(c: CondDraft) {
  c.tests = []
}
function toggleCondTest(c: CondDraft, testName: string, checked: boolean) {
  if (checked) {
    if (condScope(c) === 'single') c.tests = [testName]
    else if (!c.tests.includes(testName)) c.tests = [...c.tests, testName]
    if (!selectedTests.value.includes(testName)) selectedTests.value = [...selectedTests.value, testName]
  } else {
    c.tests = c.tests.filter((x) => x !== testName)
  }
}

/* ---------- 表单初始化 ---------- */

function resetArrays(n: number, defsList: MetricDef[], task: string, prev: PreviousGoal | null | undefined) {
  enabled.splice(0, enabled.length)
  op.splice(0, op.length)
  values.splice(0, values.length)
  const p = props.project!
  let defaults: number[]
  if (task === 'wake_word') defaults = [95, 5]
  else if (task === 'asr') defaults = [12, 5]
  else if (p.domain === 1) defaults = [3, 0.9, 0.32]
  else defaults = [96, 95, 12]
  const keys = p.metric_keys || []
  const firstKey = keys.length ? keys[0] : 0
  for (let i = 0; i < n; i++) {
    const allowed = keys.includes(i)
    const pv = prev && Array.isArray(prev.target) ? prev.target[i] : null
    const hasPrev = pv !== null && pv !== undefined
    enabled.push(prev ? hasPrev && allowed : allowed && i === firstKey)
    const d = defsList[i]
    op.push(d?.direction === 'le' ? 'le' : d ? 'ge' : i === 2 ? 'le' : 'ge')
    values.push(prev && hasPrev ? Number(pv) : Number(defaults[i] ?? 0))
  }
}

function initConditions(prev: PreviousGoal | null | undefined) {
  conditions.value = []
  if (!showConditions.value) return
  const raw = prev?.conditions
  if (!Array.isArray(raw)) return
  for (const c of raw) {
    if (!c) continue
    const metric = String(c.metric || '')
    const scope: 'single' | 'avg' | 'sum' = c.scope === 'avg' || c.scope === 'sum' ? c.scope : 'single'
    const key = `${metric}|${scope}`
    if (!condTypeOptions.value.some((o) => o.key === key)) continue
    const tests = Array.isArray(c.tests) ? c.tests.map((x) => String(x)) : []
    conditions.value.push({ key, tests, value: c.value === null || c.value === undefined ? '' : c.value })
    for (const t of tests) {
      if (!selectedTests.value.includes(t)) selectedTests.value = [...selectedTests.value, t]
    }
  }
}

function initResource(prev: PreviousGoal | null | undefined) {
  for (const k of Object.keys(gpuUse)) delete gpuUse[Number(k)]
  for (const k of Object.keys(gpuLimit)) delete gpuLimit[Number(k)]
  const ssh = isSsh.value
  const defLimit = ssh ? 1 : 2
  for (const g of gpuList.value) {
    gpuUse[g.index] = false
    gpuLimit[g.index] = defLimit
  }
  const prevSlots = prev?.slots && prev.slots.length ? prev.slots : null
  if (prevSlots && canUseGpu.value) {
    mode.value = 'GPU'
    for (const g of gpuList.value) {
      const n = prevSlots.filter((s) => s === `GPU ${g.index}`).length
      gpuUse[g.index] = n > 0
      gpuLimit[g.index] = n > 0 ? n : defLimit
    }
  } else {
    mode.value = 'CPU'
    const rawConc = prev ? Number(prev.concurrency ?? prev.n ?? 4) : 4
    const wanted = Number.isFinite(rawConc) && rawConc >= 1 ? Math.floor(rawConc) : 4
    const base = ssh && prev ? Math.min(wanted, cpuMax.value) : ssh ? Math.min(4, cpuMax.value) : wanted
    concurrency.value = Math.max(1, Math.min(cpuMax.value, base))
  }
  if (!canUseGpu.value) mode.value = 'CPU'
}

watch(
  () => [props.modelValue, props.project, props.previousGoal],
  ([open]) => {
    if (!open || !props.project) return
    error.value = ''
    const p = props.project
    const prev = props.previousGoal
    name.value = prev ? prev.name + ' · 修订' : ''
    resetArrays(metricCount.value, defs.value, p.task_type || '', prev)
    selectedTests.value = prev
      ? (p.tests || []).filter((t) => (prev.tests || []).some((pt) => pt[0] === t[0])).map((t) => t[0])
      : (p.tests || []).map((t) => t[0])
    initConditions(prev)
    initResource(prev)
  },
  { immediate: true },
)

async function submit() {
  const p = props.project
  if (!p) return
  error.value = ''
  if (!name.value) {
    error.value = '请填写目标名称'
    return
  }
  const n = metricCount.value
  const keys = p.metric_keys || []
  const target: (number | null)[] = []
  for (let i = 0; i < n; i++) {
    const on = !!enabled[i] && keys.includes(i)
    const label = p.metric_names?.[i] || `目标指标 ${i + 1}`
    if (!on) {
      target.push(null)
      continue
    }
    const raw = values[i]
    const num = Number(raw)
    if (raw === '' || raw === null || raw === undefined || !Number.isFinite(num)) {
      error.value = `请填写「${label}」的目标值`
      return
    }
    if (num < 0) {
      error.value = `「${label}」的目标值不能小于 0`
      return
    }
    if (defs.value[i]?.format === 'integer' && !Number.isInteger(num)) {
      error.value = `「${label}」的目标值必须为整数`
      return
    }
    target.push(num)
  }

  const condPayload: { metric: string; scope: string; tests: string[]; op: 'ge' | 'le'; value: number }[] = []
  const condTestNames = new Set<string>()
  if (showConditions.value) {
    for (let ci = 0; ci < conditions.value.length; ci++) {
      const c = conditions.value[ci]
      const d = condDef(c)
      const scope = condScope(c)
      const prefix = `第 ${ci + 1} 条条件`
      if (!d) {
        error.value = `${prefix}：指标不可用`
        return
      }
      const allowed = condTestOptions(c).map((x) => x.name)
      const picked = (c.tests || []).filter((t) => allowed.includes(t))
      if (picked.length !== (c.tests || []).length) {
        error.value = `${prefix}：所选测试集类型与条件指标不匹配`
        return
      }
      if (scope === 'single' && picked.length !== 1) {
        error.value = `${prefix}：请选择 1 个测试集`
        return
      }
      if (scope !== 'single' && picked.length < 1) {
        error.value = `${prefix}：请至少选择 1 个测试集`
        return
      }
      const raw = c.value
      const num = Number(raw)
      if (raw === '' || raw === null || raw === undefined || !Number.isFinite(num)) {
        error.value = `${prefix}：请填写目标值`
        return
      }
      if (num < 0) {
        error.value = `${prefix}：目标值不能小于 0`
        return
      }
      if (d.format === 'integer' && !Number.isInteger(num)) {
        error.value = `${prefix}：目标值必须为整数`
        return
      }
      condPayload.push({ metric: d.key, scope, tests: picked, op: d.direction === 'le' ? 'le' : 'ge', value: num })
      picked.forEach((t) => condTestNames.add(t))
    }
  }
  if (target.every((t) => t === null) && !condPayload.length) {
    error.value = '请至少选择一个目标指标或添加一条目标条件'
    return
  }

  const selectedSet = new Set<string>([...selectedTests.value, ...condTestNames])
  const tests = (p.tests || []).filter((t) => selectedSet.has(t[0]))
  if (!tests.length) {
    error.value = '请至少选择一个独立测试集'
    return
  }

  const ssh = isSsh.value
  const payload: any = { name: name.value, target, tests }
  if (condPayload.length) payload.conditions = condPayload

  if (mode.value === 'GPU') {
    if (!canUseGpu.value) {
      error.value = '当前运行环境不可使用 GPU，请改用 CPU 并发'
      return
    }
    if (!slots.value.length) {
      error.value = '请至少选择一张显卡并设置每卡并发'
      return
    }
    if (ssh && slots.value.length > slotMax.value) {
      error.value = `GPU 并发槽位不能超过运行环境上限 ${slotMax.value}`
      return
    }
    payload.slots = slots.value
  } else {
    const conc = Number(concurrency.value)
    if (ssh) {
      if (!Number.isFinite(conc) || !Number.isInteger(conc) || conc < 1) {
        error.value = '并发实验数必须为不小于 1 的整数'
        return
      }
      if (conc > cpuMax.value) {
        error.value = `并发数不能超过运行环境上限 ${cpuMax.value}`
        return
      }
      payload.concurrency = conc
    } else {
      payload.concurrency = Math.max(1, Math.min(50, Math.floor(conc) || 1))
    }
  }

  saving.value = true
  try {
    const goal = props.previousGoal
      ? await api.post(`/goals/${props.previousGoal.id}/revise`, payload)
      : await api.post('/goals', { ...payload, project_id: p.id })
    // 简报在后台生成时不阻塞：立即按原逻辑进入目标详情页，状态由详情页轮询展示
    const generating = !!(goal && goal.brief_generating)
    ElMessage.success(generating ? '目标已创建，目标简报生成中…' : '目标已创建')
    emit('created', goal)
    emit('update:modelValue', false)
  } catch (e) {
    error.value = errText(e)
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.error-text { color: #b0322c; }
.cond-box { border: 1px solid #e3eaf4; border-radius: 8px; padding: 8px 10px; margin: 6px 0; background: #fafcff; }
.cond-preview { display: block; margin-top: 4px; }
/* GPU rows: keep name on one line, let it shrink with ellipsis, never wrap the row */
.gpu-row { flex-wrap: nowrap; margin: 5px 0; }
.gpu-row > span { flex: 0 0 auto; white-space: nowrap; }
.gpu-row > input { flex: 0 0 auto; }
.gpu-row > label {
  margin: 0;
  flex: 0 1 auto;
  min-width: 140px;
  max-width: 100%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
