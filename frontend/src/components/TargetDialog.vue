<template>
  <el-dialog :model-value="modelValue" :title="previousGoal ? '修订目标 · ' + previousGoal.name : '新建目标 · ' + project?.name" width="min(920px, 96vw)" @update:model-value="emit('update:modelValue', $event)">
    <form v-if="project" @submit.prevent="submit">
      <label>目标名称<input v-model.trim="name" data-testid="target-name" required placeholder="例如：提升分类准确率" /></label>

      <div data-testid="target-requirements" style="margin-top: 12px">
        <div class="row" style="justify-content: space-between; margin-bottom: 6px">
          <b>目标要求（全部满足，可添加多条）</b>
          <button type="button" class="small" data-testid="target-add-req" @click="addRequirement">＋ 添加要求</button>
        </div>
        <p v-if="!requirements.length" class="muted" data-testid="target-requirements-empty" style="margin: 2px 0 6px">暂未添加目标要求</p>
        <div v-for="(r, ri) in requirements" :key="ri" :data-testid="'req-' + ri" class="req-box">
          <div class="row" style="flex-wrap: wrap; gap: 6px">
            <select v-model="r.key" :data-testid="'req-type-' + ri" style="min-width: 260px" @change="onReqTypeChange(r)">
              <option v-for="o in reqTypeOptions" :key="o.key" :value="o.key">{{ o.label }}</option>
            </select>
            <button type="button" class="small danger" :data-testid="'req-remove-' + ri" title="删除这条目标要求" aria-label="删除这条目标要求" @click="removeRequirement(ri)">删除</button>
          </div>

          <div v-if="isCondReq(r)" class="row req-tests" style="flex-wrap: wrap; gap: 4px 10px; margin-top: 6px; align-items: center">
            <span class="muted">测试集：</span>
            <select
              v-if="reqScope(r) === 'single'"
              :value="r.tests[0] || ''"
              :data-testid="'req-test-' + ri"
              style="min-width: 200px"
              @change="onReqSingleTestChange(r, ($event.target as HTMLSelectElement).value)"
            >
              <option value="">请选择测试集</option>
              <option v-for="t in reqTestOptions(r)" :key="t.name" :value="t.name">
                {{ t.name }}（{{ testKindLabel(t.kind, project.test_kind_options) }}）
              </option>
            </select>
            <template v-else-if="reqTestOptions(r).length">
              <label v-for="t in reqTestOptions(r)" :key="t.name" style="margin: 0">
                <input
                  type="checkbox"
                  :checked="r.tests.includes(t.name)"
                  :data-testid="'req-tests-' + ri + '-' + t.name"
                  @change="toggleReqTest(r, t.name, ($event.target as HTMLInputElement).checked)"
                />
                {{ t.name }}
              </label>
            </template>
            <small v-if="!reqTestOptions(r).length" class="muted" :data-testid="'req-tests-empty-' + ri">{{ emptyTestsHint(reqDef(r)) }}</small>
            <small v-if="reqScope(r) !== 'single' && r.tests.length === 1" class="muted" :data-testid="'req-hint-' + ri">建议选择 2 个及以上测试集</small>
          </div>

          <div class="row" style="margin-top: 6px; gap: 6px">
            <span>{{ reqOpSymbol(r) }}</span>
            <input
              v-model="r.value"
              type="number"
              :step="reqStep(r)"
              min="0"
              placeholder="目标值"
              :data-testid="'req-value-' + ri"
              style="width: 110px"
            />
            <span class="muted">{{ reqUnit(r) }}</span>
          </div>
          <small class="muted req-preview" :data-testid="'req-preview-' + ri">{{ reqPreview(r) }}</small>
        </div>
      </div>
      <p v-if="project.task_type === 'wake_word'" class="muted" data-testid="wake-priority-hint" style="margin: 4px 0 0">
        误唤醒优先：先保证误唤醒达标，再尽量提高唤醒率
      </p>

      <hr />
      <div class="res-card" data-testid="target-resources">
        <div class="res-head">
          <span class="res-badge" aria-hidden="true">
            <svg viewBox="0 0 16 16" width="15" height="15">
              <path
                fill="currentColor"
                d="M6 1h4v2h3a1 1 0 0 1 1 1v3h2v4h-2v3a1 1 0 0 1-1 1h-3v2H6v-2H3a1 1 0 0 1-1-1v-3H0V7h2V4a1 1 0 0 1 1-1h3V1Zm1 5v4h2V6H7Z"
              />
            </svg>
          </span>
          <div class="res-title">
            <b>计算资源</b>
            <small class="muted res-env" data-testid="target-env-info">{{ envInfo }}</small>
          </div>
        </div>

        <div class="res-fields">
          <label class="res-field">
            <span class="res-label">{{ canUseGpu ? 'CPU 槽位数' : '并发实验数' }}</span>
            <span class="res-control">
              <input
                v-model.number="cpuSlots"
                class="res-input"
                type="number"
                :min="canUseGpu ? 0 : 1"
                :max="cpuMax"
                data-testid="target-concurrency"
              />
              <small class="muted">上限 {{ cpuMax }}<template v-if="canUseGpu">；可设 0 表示只用 GPU</template></small>
            </span>
          </label>
          <label v-if="canUseGpu" class="res-field">
            <span class="res-label">每实验 GPU 数</span>
            <span class="res-control" title="一个实验同时占用几张不同 GPU；1 表示单卡实验">
              <input
                v-model.number="gpusPerExperiment"
                class="res-input"
                type="number"
                min="1"
                max="16"
                data-testid="target-gpus-per-experiment"
              />
              <small class="muted">多卡按组占用槽位</small>
            </span>
          </label>
          <label class="res-field">
            <span class="res-label">每方向重复次数</span>
            <span class="res-control" title="同一改动连续跑 N 次，结论按组内中位数判定；1 表示与旧行为一致">
              <select v-model.number="repeats" class="res-input" data-testid="target-repeats">
                <option v-for="n in 5" :key="'rep-' + n" :value="n">{{ n }} 次</option>
              </select>
              <small class="muted">按组内中位数判定</small>
            </span>
          </label>
        </div>

        <div v-if="canUseGpu" class="res-gpus" data-testid="target-gpu-list">
          <div v-for="g in gpuList" :key="g.index" class="gpu-card" :class="{ on: gpuUse[g.index] }">
            <label class="gpu-toggle">
              <input v-model="gpuUse[g.index]" type="checkbox" :data-testid="'gpu-use-' + g.index" />
              <span class="gpu-name" :title="g.label">{{ g.label }}</span>
            </label>
            <label class="gpu-limit" :title="gpuUse[g.index] ? '该 GPU 的槽位数，设为 0 表示不使用' : '勾选后可为该 GPU 分配多个槽位'">
              <span class="muted">每卡</span>
              <input
                v-model.number="gpuLimit[g.index]"
                class="res-input sm"
                type="number"
                min="0"
                :max="slotMax"
                :disabled="!gpuUse[g.index]"
                :data-testid="'gpu-limit-' + g.index"
              />
              <span class="muted">槽</span>
            </label>
          </div>
        </div>

        <p v-if="resourceNote" class="res-note" data-testid="target-resource-note">{{ resourceNote }}</p>
        <p class="res-total" :class="{ warn: overLimit }" data-testid="target-total">
          <span class="res-total-dot" aria-hidden="true"></span>
          <span>{{ totalText }}</span>
        </p>
      </div>
      <div class="res-card" data-testid="target-execution-mode-card">
        <div class="res-head">
          <span class="res-badge" aria-hidden="true">
            <svg viewBox="0 0 16 16" width="15" height="15">
              <path
                fill="currentColor"
                d="M8 1a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm.75 3.5v3.19l2.28 1.36-.75 1.25-3.03-1.82V4.5h1.5Z"
              />
            </svg>
          </span>
          <div class="res-title">
            <b>执行方式</b>
            <small class="muted res-env">与计算资源分开设置：决定训练结束后由谁监督评估并收口</small>
          </div>
        </div>

        <div class="res-fields exec-fields">
          <label class="res-field" title="执行者 Agent 监督：训练期间执行者会话保持，训练结束后由执行者 Agent 检查状态、评估 checkpoint 并收口；平台保留轮询与兜底收口">
            <span class="res-label">执行方式</span>
            <span class="res-control">
              <select v-model="executionMode" class="res-input exec-select" data-testid="target-execution-mode">
                <option value="platform">平台托管（默认）</option>
                <option value="executor">执行者 Agent 监督训练/评估</option>
              </select>
              <ExecutionModeGuide
                :mode="executionMode"
                trigger-test-id="target-execution-mode-guide"
                trigger-label="对比图"
              />
              <small class="muted">{{ executionMode === 'executor' ? '执行者接管训练/评估阶段' : '训练结束后平台自动评估收口' }}</small>
            </span>
          </label>
          <label class="res-field" title="勾选后，目标处于「研究中」时即使达到目标指标与目标条件也不结束研究，继续派发实验追求更好的结果，直到手动终止或关闭该选项">
            <span class="res-label">目标持续优化</span>
            <span class="res-control">
              <label class="res-check">
                <input v-model="continueOptimizing" type="checkbox" data-testid="target-continue-optimizing" />
                <span>达到预设指标后继续优化</span>
              </label>
              <small class="muted">仅目标处于「研究中」时生效；不勾选：达到目标后自动收尾为「已达成」</small>
            </span>
          </label>
        </div>
      </div>
      <p v-if="error" class="error-text" role="alert" data-testid="target-error">{{ error }}</p>
      <div class="between dialog-foot">
        <small>创建后需手动点击「开始研究」，不会自动消耗资源。</small>
        <div class="dialog-actions">
          <button type="button" class="small" @click="emit('update:modelValue', false)">取消</button>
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
import ExecutionModeGuide from './ExecutionModeGuide.vue'
import { conditionText, conditionValueText, errText, testKind, testKindLabel } from '../utils/format'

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
  execution_mode?: string | null
  continue_optimizing?: boolean
}
/** 一条目标要求：`overall:{metricIndex}` 或 `${metricKey}|${scope}` */
interface ReqDraft {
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
const requirements = ref<ReqDraft[]>([])
const cpuSlots = ref(0)
const repeats = ref(1)
const gpusPerExperiment = ref(1)
const executionMode = ref<'platform' | 'executor'>('platform')
const continueOptimizing = ref(false)
const gpuUse = reactive<Record<number, boolean>>({})
const gpuLimit = reactive<Record<number, number>>({})
const saving = ref(false)
const error = ref('')

const defs = computed<MetricDef[]>(() => (Array.isArray(props.project?.metric_defs) ? props.project!.metric_defs! : []))
/** 指标数量按真实 metric_names 长度；缺失时用 metric_defs 长度，绝不缺省为 3 */
const metricCount = computed(() => {
  const p = props.project
  if (!p) return 0
  const n = Array.isArray(p.metric_names) ? p.metric_names.length : 0
  return n || defs.value.length
})
/** 当前项目可用的指标下标（metric_keys 为空时回退到全部指标） */
const metricIndices = computed<number[]>(() => {
  const p = props.project
  if (!p) return []
  const n = metricCount.value
  const keys = (p.metric_keys || []).filter((i) => Number.isInteger(i) && i >= 0 && i < n)
  if (keys.length) return [...new Set(keys)].sort((a, b) => a - b)
  return Array.from({ length: n }, (_, i) => i)
})
/** 语音唤醒项目：整体唤醒率 / 整体误唤醒次数已由多个唤醒 / 误唤醒测试集的条件覆盖 */
const isWakeTask = computed(() => String(props.project?.task_type || '') === 'wake_word')

const ro = computed<ResourceOptions | null>(() => props.project?.resource_options || null)
const isSsh = computed(() => ro.value?.mode === 'ssh')
const sshGpus = computed(() => (isSsh.value && Array.isArray(ro.value?.gpus) ? ro.value!.gpus! : []))
/** 仅明确绑定 SSH 运行环境时才提供 GPU；模拟/未知状态不生成虚构 GPU */
const canUseGpu = computed(() => isSsh.value && !!(ro.value?.probed && sshGpus.value.length > 0))
const cpuMax = computed(() => (isSsh.value ? Math.max(1, Number(ro.value?.cpu_max) || 50) : 50))
const slotMax = computed(() => (isSsh.value ? Math.max(1, Number(ro.value?.slot_max) || 50) : 0))
const gpuList = computed<GpuRow[]>(() => {
  if (!isSsh.value) return []
  return sshGpus.value
    .map((g) => ({
      index: Number(g.index),
      label: String(g.label || (g.name ? `${g.name}` : `GPU ${g.index}`)),
    }))
    .sort((a, b) => a.index - b.index)
})

const envInfo = computed(() => {
  const r = ro.value
  if (!r) return '计算资源：未获取到运行环境信息'
  if (!isSsh.value) {
    return r.mode === 'sim' ? '未绑定运行环境（模拟模式）' : '计算资源：运行环境信息未知'
  }
  const envName = r.env_name || (r.env_id ? `环境 #${r.env_id}` : '运行环境')
  if (!r.probed) return `运行环境：${envName}（尚未探测，请先在运行环境页测试连接）`
  const parts = [`运行环境：${envName}`]
  if (sshGpus.value.length) parts.push(`GPU 槽位上限 ${slotMax.value}`)
  parts.push(`CPU 并发上限 ${cpuMax.value}`)
  return parts.join(' · ')
})
const resourceNote = computed(() => {
  const r = ro.value
  if (!r || !isSsh.value) return ''
  if (!r.probed) return '运行环境尚未探测，请在运行环境页测试连接获取 GPU 信息；当前仅可使用 CPU 并发'
  if (!sshGpus.value.length) return '该运行环境未探测到 GPU，仅可使用 CPU 并发'
  return ''
})

/** 当前资源规划：CPU 槽位数 + 各 GPU 槽位数（混合槽位，每张 GPU 可多槽） */
const slotPlan = computed(() => {
  const cpu = Math.max(0, Math.floor(Number(cpuSlots.value) || 0))
  const gpus: { index: number; count: number }[] = []
  let gpuTotal = 0
  for (const g of gpuList.value) {
    const count = gpuUse[g.index] ? Math.max(0, Math.floor(Number(gpuLimit[g.index]) || 0)) : 0
    if (count > 0) {
      gpus.push({ index: g.index, count })
      gpuTotal += count
    }
  }
  return { cpu, gpus, gpuTotal, total: cpu + gpuTotal }
})

const effectiveGpuCap = computed(() => isSsh.value
  ? Math.min(50, slotMax.value * Math.max(1, Math.floor(Number(gpusPerExperiment.value) || 1)))
  : 0)
const overCpu = computed(() => isSsh.value && slotPlan.value.cpu > cpuMax.value)
const overGpu = computed(() => isSsh.value && slotPlan.value.gpuTotal > effectiveGpuCap.value)

const totalText = computed(() => {
  const { cpu, gpus, total } = slotPlan.value
  const parts: string[] = []
  if (cpu > 0) parts.push(`CPU×${cpu}`)
  for (const g of gpus) parts.push(`GPU ${g.index}×${g.count}`)
  const detail = parts.length ? parts.join('，') : '未选择设备'
  let s = `合计 ${total} 个槽位（${detail}）`
  const gp = Math.max(1, Math.floor(Number(gpusPerExperiment.value) || 1))
  if (gp > 1) {
    const groups = Math.floor(slotPlan.value.gpuTotal / gp)
    s += ` · 每实验 ${gp} GPU，最多 ${groups} 组并发`
  }
  if (overCpu.value) s += ` · 超过运行环境上限 ${cpuMax.value}`
  if (overGpu.value) s += ` · 超过运行环境上限 ${effectiveGpuCap.value}`
  return s
})

/** 是否超出运行环境上限：用于合计条高亮告警 */
const overLimit = computed(() => overCpu.value || overGpu.value)

/* ---------- 目标要求构建 ---------- */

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
function metricLabel(i: number): string {
  return String(defs.value[i]?.name || defs.value[i]?.label || props.project?.metric_names?.[i] || `目标指标 ${i + 1}`)
}
/** 指标方向优先取后端 metric_defs；缺失时返回中性（不再按 legacy 下标硬猜 le/ge） */
function metricDir(i: number): 'ge' | 'le' | '' {
  const d = defs.value[i]
  if (!d) return ''
  if (d.direction === 'le') return 'le'
  if (d.direction === 'ge') return 'ge'
  return ''
}
function dirSymbol(dir: 'ge' | 'le' | ''): string {
  return dir === 'le' ? '≤' : dir === 'ge' ? '≥' : '—'
}
/** 统一要求类型选项：先整体指标（语音唤醒新建时不再提供），再按指标追加 single/avg/sum */
const reqTypeOptions = computed(() => {
  const out: { key: string; label: string }[] = []
  const prevTarget = Array.isArray(props.previousGoal?.target) ? props.previousGoal!.target : []
  for (const i of metricIndices.value) {
    // 语音唤醒：多个唤醒 / 误唤醒测试集的条件已覆盖整体指标，新建目标不再提供「整体」选项；
    // 修订旧目标时仅在旧目标确有该整体目标值时保留回填项，避免修订时丢失已有目标值。
    if (isWakeTask.value && (prevTarget[i] === null || prevTarget[i] === undefined)) continue
    out.push({ key: `overall:${i}`, label: `整体 · ${metricLabel(i)}` })
  }
  for (const i of metricIndices.value) {
    const d = defs.value[i]
    if (!d || !d.test_metric) continue
    const metric = String(d.key)
    out.push({ key: `${metric}|single`, label: condTypeLabel(d, 'single') })
    if (d.aggregate === 'avg' || !d.summable) out.push({ key: `${metric}|avg`, label: condTypeLabel(d, 'avg') })
    if (d.summable) out.push({ key: `${metric}|sum`, label: condTypeLabel(d, 'sum') })
  }
  return out
})
function isCondReq(r: ReqDraft): boolean {
  return !String(r.key || '').startsWith('overall:')
}
function overallIndex(r: ReqDraft): number {
  const raw = String(r.key || '')
  if (!raw.startsWith('overall:')) return -1
  const idx = Number(raw.slice('overall:'.length))
  return Number.isInteger(idx) ? idx : -1
}
function condParts(r: ReqDraft): { metric: string; scope: 'single' | 'avg' | 'sum' } {
  const raw = String(r.key || '')
  const idx = raw.indexOf('|')
  const metric = idx >= 0 ? raw.slice(0, idx) : raw
  const sc = idx >= 0 ? raw.slice(idx + 1) : 'single'
  const scope: 'single' | 'avg' | 'sum' = sc === 'avg' || sc === 'sum' ? sc : 'single'
  return { metric, scope }
}
function reqScope(r: ReqDraft): 'single' | 'avg' | 'sum' {
  return condParts(r).scope
}
function reqDef(r: ReqDraft): MetricDef | undefined {
  const { metric } = condParts(r)
  return defs.value.find((d) => d.key === metric && !!d.test_metric)
}
function reqTestOptions(r: ReqDraft): { name: string; kind: string }[] {
  const d = reqDef(r)
  const tests = props.project?.tests || []
  const tk = String(d?.test_kind ?? '')
  if (tk === 'wake') return tests.filter((t) => testKind(t) === 'wake').map((t) => ({ name: t[0], kind: 'wake' }))
  if (tk === 'false_wake') return tests.filter((t) => testKind(t) === 'false_wake').map((t) => ({ name: t[0], kind: 'false_wake' }))
  return tests.map((t) => ({ name: t[0], kind: testKind(t) }))
}
function emptyTestsHint(d?: MetricDef): string {
  const tk = String(d?.test_kind ?? '')
  if (tk === 'wake' || tk === 'false_wake') {
    const label = testKindLabel(tk, props.project?.test_kind_options)
    return `暂无可选的${kindNoun(tk)}：请先在项目页把测试集类型设为「${label}」`
  }
  return '暂无可选的测试集'
}
function reqOpSymbol(r: ReqDraft): string {
  if (isCondReq(r)) {
    const d = reqDef(r)
    return dirSymbol(d?.direction === 'le' ? 'le' : d?.direction === 'ge' ? 'ge' : '')
  }
  return dirSymbol(metricDir(overallIndex(r)))
}
function reqUnit(r: ReqDraft): string {
  if (isCondReq(r)) return String(reqDef(r)?.unit ?? '')
  return String(defs.value[overallIndex(r)]?.unit ?? '')
}
function reqStep(r: ReqDraft): number | 'any' {
  const d = isCondReq(r) ? reqDef(r) : defs.value[overallIndex(r)]
  return d?.format === 'integer' ? 1 : 'any'
}
function overallPreview(r: ReqDraft): string {
  const idx = overallIndex(r)
  if (idx < 0) return ''
  const def = defs.value[idx]
  const label = metricLabel(idx)
  const raw = r.value
  const val = raw === '' || raw === null || raw === undefined ? null : Number(raw)
  let valText = conditionValueText(val as any, def)
  const unit = String(def?.unit ?? '')
  if (valText !== '—' && unit && unit !== '%' && unit !== '次' && !valText.endsWith(unit)) valText = `${valText} ${unit}`
  else if (valText !== '—' && unit === '%' && !valText.endsWith('%')) valText = `${valText}%`
  return `整体 ${label} ${dirSymbol(metricDir(idx))} ${valText}`
}
function condPreview(r: ReqDraft): string {
  const d = reqDef(r)
  if (!d) return ''
  const { scope } = condParts(r)
  const raw = r.value
  const val = raw === '' || raw === null || raw === undefined ? null : Number(raw)
  return conditionText(
    {
      metric: d.key,
      metric_label: d.name,
      scope,
      tests: r.tests,
      op: d.direction === 'le' ? 'le' : 'ge',
      value: val as any,
      unit: d.unit,
    },
    defs.value,
  )
}
function reqPreview(r: ReqDraft): string {
  return isCondReq(r) ? condPreview(r) : overallPreview(r)
}
function addRequirement() {
  const opts = reqTypeOptions.value
  if (!opts.length) return
  const used = new Set(requirements.value.map((r) => r.key))
  const preferred =
    opts.find((o) => o.key.includes('|') && !used.has(o.key)) ||
    opts.find((o) => o.key.includes('|')) ||
    opts.find((o) => !used.has(o.key)) ||
    opts[0]
  requirements.value.push({ key: preferred.key, tests: [], value: '' })
}
function removeRequirement(ri: number) {
  requirements.value.splice(ri, 1)
}
function onReqTypeChange(r: ReqDraft) {
  r.tests = []
}
function onReqSingleTestChange(r: ReqDraft, testName: string) {
  if (!testName) {
    r.tests = []
    return
  }
  r.tests = [testName]
}
function toggleReqTest(r: ReqDraft, testName: string, checked: boolean) {
  if (checked) {
    if (reqScope(r) === 'single') r.tests = [testName]
    else if (!r.tests.includes(testName)) r.tests = [...r.tests, testName]
  } else {
    r.tests = r.tests.filter((x) => x !== testName)
  }
}

/* ---------- 表单初始化 ---------- */

function initRequirements(prev: PreviousGoal | null | undefined) {
  requirements.value = []
  const opts = reqTypeOptions.value
  if (!prev) {
    // 新建目标：不预填任何写死的“典型目标值”
    if (isWakeTask.value) {
      // 语音唤醒：默认添加一条按测试集条件「多个唤醒测试集的平均唤醒率」，并勾选全部唤醒测试集
      const cond = opts.find((o) => o.key === 'wake_rate|avg') || opts.find((o) => o.key.includes('|')) || opts[0]
      if (cond) {
        const tests = cond.key.startsWith('wake_rate|')
          ? (props.project?.tests || []).filter((t) => testKind(t) === 'wake').map((t) => String(t[0]))
          : []
        requirements.value.push({ key: cond.key, tests, value: '' })
      }
      return
    }
    const first = metricIndices.value[0]
    if (first !== undefined && opts.some((o) => o.key === `overall:${first}`)) {
      requirements.value.push({ key: `overall:${first}`, tests: [], value: '' })
    }
    return
  }
  // 修订回填：非 null 的 target 指标按顺序转为整体要求
  const targetArr = Array.isArray(prev.target) ? prev.target : []
  const seen = new Set<number>()
  for (let i = 0; i < targetArr.length; i++) {
    const pv = targetArr[i]
    if (pv === null || pv === undefined) continue
    if (!metricIndices.value.includes(i) || seen.has(i)) continue
    const key = `overall:${i}`
    if (!opts.some((o) => o.key === key)) continue
    seen.add(i)
    requirements.value.push({ key, tests: [], value: Number(pv) })
  }
  // 已有 conditions 转为按测试集要求
  const raw = prev.conditions
  if (Array.isArray(raw)) {
    for (const c of raw) {
      if (!c) continue
      const metric = String(c.metric || '')
      const scope: 'single' | 'avg' | 'sum' = c.scope === 'avg' || c.scope === 'sum' ? c.scope : 'single'
      const key = `${metric}|${scope}`
      if (!opts.some((o) => o.key === key)) continue
      const tests = Array.isArray(c.tests) ? c.tests.map((x) => String(x)) : []
      requirements.value.push({ key, tests, value: c.value === null || c.value === undefined ? '' : c.value })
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
  repeats.value = prev ? Math.max(1, Math.min(5, Number((prev as any).repeats ?? 1))) : 1
  gpusPerExperiment.value = prev ? Math.max(1, Math.min(16, Math.floor(Number((prev as any).gpus_per_experiment ?? 1) || 1))) : 1
  executionMode.value = prev && (prev as any).execution_mode === 'executor' ? 'executor' : 'platform'
  continueOptimizing.value = prev ? (prev as any).continue_optimizing === true : false
  const prevSlots = prev && Array.isArray(prev.slots) && prev.slots.length ? prev.slots : null
  if (prevSlots) {
    // 混合槽位回填：CPU 槽位数 = "CPU" 出现次数；每张 GPU 槽位数 = "GPU <n>" 出现次数
    const cpuCount = prevSlots.filter((x) => x === 'CPU').length
    for (const g of gpuList.value) {
      const n = prevSlots.filter((x) => x === `GPU ${g.index}`).length
      gpuUse[g.index] = n > 0
      gpuLimit[g.index] = n > 0 ? n : defLimit
    }
    let cpu = Math.max(0, Math.min(cpuMax.value, cpuCount))
    if (!canUseGpu.value && cpu < 1) {
      // 当前环境不可用 GPU 但旧目标全是 GPU 槽位：退回旧并发字段兜底
      const rawConc = Number(prev!.concurrency ?? prev!.n ?? 1)
      const wanted = Number.isFinite(rawConc) && rawConc >= 1 ? Math.floor(rawConc) : 1
      cpu = Math.max(1, Math.min(cpuMax.value, wanted))
    }
    cpuSlots.value = cpu
  } else if (prev) {
    // 旧数据 slots=null：concurrency / n 作为 CPU 槽位数
    const rawConc = Number(prev.concurrency ?? prev.n ?? 4)
    const wanted = Number.isFinite(rawConc) && rawConc >= 1 ? Math.floor(rawConc) : 4
    cpuSlots.value = ssh ? Math.max(1, Math.min(cpuMax.value, wanted)) : wanted
  } else if (canUseGpu.value) {
    // 新建且环境可用 GPU：默认不占用 CPU，用户按需勾选 GPU / 设置 CPU 槽位
    cpuSlots.value = 0
  } else {
    cpuSlots.value = ssh ? Math.min(4, cpuMax.value) : 4
  }
}

watch(  () => [props.modelValue, props.project, props.previousGoal],
  ([open]) => {
    if (!open || !props.project) return
    error.value = ''
    const p = props.project
    const prev = props.previousGoal
    name.value = prev ? prev.name + ' · 修订' : ''
    initRequirements(prev)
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
  if (!requirements.value.length) {
    error.value = '请至少添加一条目标要求'
    return
  }
  const n = metricCount.value
  const target: (number | null)[] = Array.from({ length: n }, () => null)
  const seenOverall = new Set<number>()
  const condPayload: { metric: string; scope: string; tests: string[]; op: 'ge' | 'le'; value: number }[] = []
  const condTestNames = new Set<string>()

  for (let ri = 0; ri < requirements.value.length; ri++) {
    const r = requirements.value[ri]
    const prefix = `第 ${ri + 1} 条要求`
    if (!isCondReq(r)) {
      const idx = overallIndex(r)
      if (idx < 0 || idx >= n || !metricIndices.value.includes(idx)) {
        error.value = `${prefix}：整体指标不可用`
        return
      }
      if (seenOverall.has(idx)) {
        error.value = `${prefix}：同一整体指标只能添加一条要求`
        return
      }
      seenOverall.add(idx)
      const label = metricLabel(idx)
      const raw = r.value
      const num = Number(raw)
      if (raw === '' || raw === null || raw === undefined || !Number.isFinite(num)) {
        error.value = `${prefix}：请填写「${label}」的目标值`
        return
      }
      if (num < 0) {
        error.value = `${prefix}：「${label}」的目标值不能小于 0`
        return
      }
      if (defs.value[idx]?.format === 'integer' && !Number.isInteger(num)) {
        error.value = `${prefix}：「${label}」的目标值必须为整数`
        return
      }
      target[idx] = num
      continue
    }

    const d = reqDef(r)
    const scope = reqScope(r)
    if (!d) {
      error.value = `${prefix}：指标不可用`
      return
    }
    const allowed = reqTestOptions(r).map((x) => x.name)
    const picked = (r.tests || []).filter((t) => allowed.includes(t))
    if (picked.length !== (r.tests || []).length) {
      error.value = `${prefix}：所选测试集类型与要求指标不匹配`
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
    const raw = r.value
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
  if (target.every((t) => t === null) && !condPayload.length) {
    error.value = '请至少添加一条目标要求'
    return
  }

  // 参与评测的独立测试集不再单独勾选：新建目标默认使用项目全部独立测试集；
  // 修订目标沿用原目标的测试集；按测试集条件引用的测试集始终并入。
  const selectedSet = new Set<string>(condTestNames)
  if (props.previousGoal) {
    for (const pt of props.previousGoal.tests || []) {
      if (Array.isArray(pt) && pt[0]) selectedSet.add(String(pt[0]))
    }
  } else {
    for (const t of p.tests || []) selectedSet.add(t[0])
  }
  const tests = (p.tests || []).filter((t) => selectedSet.has(t[0]))
  if (!tests.length) {
    error.value = '请至少选择一个独立测试集'
    return
  }

  const ssh = isSsh.value
  const payload: any = { name: name.value, target, tests, repeats: Math.max(1, Math.min(5, Number(repeats.value) || 1)) }
  payload.execution_mode = executionMode.value === 'executor' ? 'executor' : 'platform'
  payload.continue_optimizing = !!continueOptimizing.value
  if (condPayload.length) payload.conditions = condPayload
  let gpusPer = 1
  if (canUseGpu.value) {
    const rawGp = Number(gpusPerExperiment.value)
    if (!Number.isFinite(rawGp) || !Number.isInteger(rawGp) || rawGp < 1 || rawGp > 16) {
      error.value = '每实验 GPU 数必须是 1–16 的整数'
      return
    }
    gpusPer = rawGp
  }

  // 统一提交混合槽位数组（元素为 "CPU" 或 "GPU <n>"，可重复）
  let cpuCount = 0
  if (ssh) {
    const rawCpu = Number(cpuSlots.value)
    const minCpu = canUseGpu.value ? 0 : 1
    if (!Number.isFinite(rawCpu) || !Number.isInteger(rawCpu) || rawCpu < minCpu) {
      error.value = minCpu === 0 ? 'CPU 槽位数必须为不小于 0 的整数' : '并发实验数必须为不小于 1 的整数'
      return
    }
    if (rawCpu > cpuMax.value) {
      error.value = `并发数不能超过运行环境上限 ${cpuMax.value}`
      return
    }
    cpuCount = rawCpu
  } else {
    const rawCpu = Number(cpuSlots.value)
    cpuCount = Math.max(1, Math.min(50, Math.floor(rawCpu) || 1))
  }

  const gpuCounts: { index: number; count: number }[] = []
  let gpuTotal = 0
  for (const g of gpuList.value) {
    if (!gpuUse[g.index]) continue
    const raw = Number(gpuLimit[g.index])
    if (!Number.isFinite(raw) || !Number.isInteger(raw) || raw < 0) {
      error.value = `GPU ${g.index} 的槽位数必须为不小于 0 的整数`
      return
    }
    if (raw > 0) {
      gpuCounts.push({ index: g.index, count: raw })
      gpuTotal += raw
    }
  }
  if (ssh && gpuTotal > effectiveGpuCap.value) {
    error.value = `GPU 并发槽位不能超过运行环境上限 ${effectiveGpuCap.value}`
    return
  }
  const totalSlots = cpuCount + gpuTotal
  if (totalSlots < 1) {
    error.value = '请至少设置 1 个 CPU 槽位或 1 个 GPU 槽位'
    return
  }
  if (gpusPer > 1) {
    if (cpuCount > 0) {
      error.value = `每实验使用 ${gpusPer} 张 GPU 时不能设置 CPU 槽位`
      return
    }
    if (gpuTotal < gpusPer) {
      error.value = `每实验需要 ${gpusPer} 张 GPU，请至少配置 ${gpusPer} 个 GPU 槽位`
      return
    }
  }
  payload.gpus_per_experiment = gpusPer
  gpuCounts.sort((a, b) => a.index - b.index)
  payload.slots = [
    ...Array.from({ length: cpuCount }, () => 'CPU'),
    ...gpuCounts.flatMap((g) => Array.from({ length: g.count }, () => `GPU ${g.index}`)),
  ]

  saving.value = true
  try {
    const goal = props.previousGoal
      ? await api.post(`/goals/${props.previousGoal.id}/revise`, payload)
      : await api.post('/goals', { ...payload, project_id: p.id })
    ElMessage.success('目标已创建')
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
.dialog-foot { margin-top: 12px; }
.dialog-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; }
.error-text { color: #b0322c; }
.req-box { border: 1px solid #e3eaf4; border-radius: 8px; padding: 8px 10px; margin: 6px 0; background: #fafcff; }
.req-preview { display: block; margin-top: 4px; }

/* ---------- 计算资源卡片 ---------- */
.res-card {
  margin-top: 8px;
  padding: 12px 14px 10px;
  border: 1px solid #e3eaf4;
  border-radius: 12px;
  background: linear-gradient(180deg, #fbfdff 0%, #f6f9fe 100%);
  box-shadow: inset 0 1px 0 #fff;
}
.res-head { display: flex; align-items: flex-start; gap: 10px; }
.res-badge {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: #1d6ff2;
  background: #e8f1ff;
  border: 1px solid #d6e6ff;
}
.res-title { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.res-title b { font-size: 14px; }
.res-env { font-size: 12px; line-height: 1.45; overflow-wrap: anywhere; }
.res-mode,
.res-input {
  height: 32px;
  padding: 0 10px;
  border: 1px solid #d8e2f0;
  border-radius: 8px;
  background: #fff;
  color: #1c2f4a;
  font-size: 13px;
  transition: border-color .15s, box-shadow .15s;
}
.res-mode { flex: 0 0 auto; width: 118px; }
.res-mode:focus,
.res-input:focus {
  outline: none;
  border-color: #5b9bff;
  box-shadow: 0 0 0 3px rgba(45, 120, 255, .14);
}
.res-input.sm { height: 28px; width: 64px; padding: 0 8px; }
.res-input:disabled { background: #f2f5fa; color: #9aa8bd; }

.res-fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(190px, 100%), 1fr));
  gap: 10px;
  margin-top: 12px;
}
.res-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px 11px;
  border: 1px solid #e6edf7;
  border-radius: 10px;
  background: #fff;
}
.res-label { font-size: 12px; color: #5c6f8a; letter-spacing: .01em; }
.res-control { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.res-control .res-input { width: 92px; }
.exec-fields { grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr)); }
.exec-fields .res-control .res-input { width: auto; min-width: 240px; flex: 1 1 240px; }
.res-control small { font-size: 11.5px; }
.res-check { display: inline-flex; align-items: center; gap: 6px; margin: 0; cursor: pointer; font-size: 13px; }
.res-check input { flex: 0 0 auto; width: 15px; height: 15px; accent-color: #1d6ff2; }

.res-gpus { display: grid; gap: 8px; margin-top: 10px; }
.gpu-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 11px;
  border: 1px solid #e6edf7;
  border-radius: 10px;
  background: #fff;
  transition: border-color .15s, box-shadow .15s, background .15s;
}
.gpu-card.on { border-color: #bcd6ff; background: #f7fbff; box-shadow: 0 2px 10px -6px rgba(29, 111, 242, .5); }
.gpu-toggle { display: flex; align-items: center; gap: 8px; margin: 0; min-width: 0; cursor: pointer; }
.gpu-toggle input { flex: 0 0 auto; width: 15px; height: 15px; accent-color: #1d6ff2; }
.gpu-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; }
.gpu-limit { display: flex; align-items: center; gap: 6px; margin: 0; flex: 0 0 auto; font-size: 12px; }

.res-note {
  margin: 10px 0 0;
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px solid #f3e2bd;
  background: #fffaf0;
  color: #8a6415;
  font-size: 12px;
  line-height: 1.5;
}
.res-total {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 10px 0 0;
  padding: 8px 11px;
  border-radius: 9px;
  background: #eef4ff;
  color: #1d4f9e;
  font-size: 12.5px;
}
.res-total-dot { flex: 0 0 auto; width: 7px; height: 7px; border-radius: 50%; background: #1d6ff2; }
.res-total.warn { background: #fff1f0; color: #b0322c; }
.res-total.warn .res-total-dot { background: #d64541; }
</style>
