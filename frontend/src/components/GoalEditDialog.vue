<template>
  <el-dialog
    :model-value="modelValue"
    :title="'编辑目标 · ' + (goal?.name || '')"
    width="min(560px, 96vw)"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-if="goal" data-testid="goal-edit-dialog">
      <form @submit.prevent="save">
        <label>
          目标名称
          <input v-model="name" data-testid="goal-edit-name" required placeholder="例如：提升分类准确率" />
        </label>

        <div style="margin-top: 4px" data-testid="goal-edit-targets">
          <b>指标目标值</b>
          <small class="muted" style="display: block; margin: 2px 0 6px">
            按创建目标时设定的指标展示；留空表示不设该指标门槛。指标类型与测试集在创建目标时已锁定。
          </small>
          <div v-for="i in shownIndices" :key="i" class="edit-metric" :data-testid="`goal-edit-metric-${i}`">
            <div class="row edit-metric-row">
              <span class="edit-metric-name" :title="metricLabel(i)">{{ metricLabel(i) }}</span>
              <span class="muted edit-op">{{ opAt(i) }}</span>
              <input
                v-model="values[i]"
                type="number"
                min="0"
                :step="stepAt(i)"
                placeholder="不设门槛"
                :data-testid="`goal-edit-target-${i}`"
                class="edit-value"
              />
              <span v-if="unitAt(i)" class="muted edit-unit">{{ unitAt(i) }}</span>
            </div>
            <small class="muted">当前：{{ currentText(i) }}</small>
          </div>
          <p v-if="!shownIndices.length" class="muted" style="margin: 2px 0 6px">该目标没有设置整体指标目标值</p>
          <div v-if="addableIndices.length" class="row" style="gap: 6px; margin-top: 6px; align-items: center">
            <select v-model="addIndex" data-testid="goal-edit-add-metric">
              <option :value="null">选择要添加的指标…</option>
              <option v-for="i in addableIndices" :key="i" :value="String(i)">{{ metricLabel(i) }}</option>
            </select>
            <button
              type="button"
              class="small"
              :disabled="addIndex === null"
              data-testid="goal-edit-add-metric-btn"
              @click="addMetric"
            >
              ＋ 添加指标目标
            </button>
          </div>
        </div>

        <div v-if="conditions.length" style="margin-top: 10px" data-testid="goal-edit-conditions">
          <b>按测试集条件</b>
          <small class="muted" style="display: block; margin: 2px 0 6px">
            按测试集设定的门槛（测试集与指标类型在创建目标时已锁定，仅可修改阈值）。
          </small>
          <div v-for="(c, ci) in conditions" :key="c.id || ci" class="edit-metric" :data-testid="`goal-edit-cond-${ci}`">
            <div class="row edit-metric-row">
              <span class="edit-metric-name" :title="condLabel(c)">{{ condLabel(c) }}</span>
              <span class="muted edit-op">{{ condOp(c) }}</span>
              <input
                v-model="condValues[ci]"
                type="number"
                min="0"
                :step="condStep(c)"
                placeholder="目标值"
                :data-testid="`goal-edit-cond-value-${ci}`"
                class="edit-value"
              />
              <span v-if="condUnit(c)" class="muted edit-unit">{{ condUnit(c) }}</span>
            </div>
          </div>
        </div>

        <hr />

        <div data-testid="goal-edit-tests">
          <b>测试集</b>
          <p class="muted" style="margin: 3px 0 6px">测试集在创建目标时已锁定，不可修改</p>
          <div class="row" style="gap: 6px">
            <span v-for="(t, i) in goal.tests" :key="i" class="tag gray">{{ t[0] }}</span>
            <span v-if="!goal.tests.length" class="muted">未选择测试集</span>
          </div>
        </div>

        <p v-if="error" class="failure-box" role="alert" data-testid="goal-edit-error">{{ error }}</p>

        <div class="dialog-actions">
          <button type="button" class="small" data-testid="goal-edit-cancel" :disabled="saving" @click="emit('update:modelValue', false)">取消</button>
          <button type="submit" class="primary" data-testid="goal-edit-save" :disabled="saving">{{ saving ? '保存中…' : '保存' }}</button>
        </div>
      </form>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '../api/client'
import type { GoalDetail } from '../api/types'
import { errText } from '../utils/format'
import { conditionName, formatMetricValue, metricOp } from '../utils/metricFormat'

/**
 * 编辑目标名称、整体指标目标值（PATCH /goals/{id}），以及按测试集条件的阈值。
 * 指标行只展示目标创建时选用的指标（goal_metric_keys），未设置的可在弹窗内按需添加。
 * 测试集在创建目标时锁定，这里只读展示，请求体不包含 tests 字段。
 */
const props = defineProps<{ modelValue: boolean; goal: GoalDetail | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void; (e: 'saved', goal: GoalDetail): void }>()

const name = ref('')
const values = ref<string[]>([])
const shownIndices = ref<number[]>([])
const addIndex = ref<string | null>(null)
const condValues = ref<string[]>([])
const error = ref('')
const saving = ref(false)

const metricNames = computed<string[]>(() => {
  const list: any = (props.goal as any)?.metric_names
  return Array.isArray(list) ? list.map((n: any) => String(n)) : []
})

const defs = computed<any[]>(() => {
  const list: any = (props.goal as any)?.metric_defs
  return Array.isArray(list) ? list : []
})

const conditions = computed<any[]>(() => {
  const list: any = (props.goal as any)?.conditions
  return Array.isArray(list) ? list : []
})

/**
 * 目标可编辑的整体指标下标：按目标创建时配置版本启用的指标（goal_metric_keys，缺省回退 project_metric_keys）过滤，
 * 避免把项目里存在但新建目标时未选用的指标展示/提交上来。
 */
const editableIndices = computed<number[]>(() => {
  const n = rowCount.value
  const raw: any = (props.goal as any)?.goal_metric_keys ?? (props.goal as any)?.project_metric_keys
  if (Array.isArray(raw)) {
    const keys = raw.map((k: any) => Number(k)).filter((k: number) => Number.isInteger(k) && k >= 0 && k < n)
    if (keys.length) return [...new Set(keys)].sort((a, b) => a - b)
  }
  return Array.from({ length: n }, (_, i) => i)
})

/** 行数取指标名与既有目标值长度的较大值，兼容旧响应缺少 metric_names 的情况 */
const rowCount = computed(() => {
  const targets: any = (props.goal as any)?.target
  const n = Array.isArray(targets) ? targets.length : 0
  return Math.max(metricNames.value.length, n)
})

const addableIndices = computed<number[]>(() => editableIndices.value.filter((i) => !shownIndices.value.includes(i)))

watch(
  () => props.modelValue,
  (open) => {
    if (!open || !props.goal) return
    name.value = props.goal.name || ''
    const targets: any[] = Array.isArray(props.goal.target) ? props.goal.target : []
    values.value = Array.from({ length: rowCount.value }, (_, i) => {
      const v = targets[i]
      return v === null || v === undefined ? '' : String(v)
    })
    // 只展示创建目标时真正设定了门槛的指标；有测试集条件且无整体目标值时其余指标按需添加
    const withTarget = editableIndices.value.filter((i) => targets[i] !== null && targets[i] !== undefined)
    shownIndices.value = withTarget.length
      ? withTarget
      : (conditions.value.length ? [] : [...editableIndices.value])
    addIndex.value = null
    condValues.value = conditions.value.map((c) => (c.value === null || c.value === undefined ? '' : String(c.value)))
    error.value = ''
    saving.value = false
  },
  { immediate: true },
)

function defAt(i: number): any | undefined {
  return defs.value[i]
}

function metricLabel(i: number): string {
  return metricNames.value[i] || defAt(i)?.name || defAt(i)?.label || `指标 ${i + 1}`
}

function opAt(i: number): string {
  return metricOp(defAt(i), { domain: props.goal?.domain, index: i })
}

function unitAt(i: number): string {
  const u = defAt(i)?.unit
  return u === null || u === undefined ? '' : String(u)
}

function stepAt(i: number): string {
  return defAt(i)?.format === 'integer' ? '1' : 'any'
}

function currentText(i: number): string {
  const t = props.goal?.target?.[i]
  if (t === null || t === undefined) return '不设门槛'
  return `${opAt(i)} ${formatMetricValue(defAt(i), t, { domain: props.goal?.domain, index: i })}`
}

function addMetric() {
  if (addIndex.value === null || addIndex.value === undefined) return
  const i = Number(addIndex.value)
  if (!Number.isInteger(i) || !editableIndices.value.includes(i) || shownIndices.value.includes(i)) return
  shownIndices.value = [...shownIndices.value, i].sort((a, b) => a - b)
  addIndex.value = null
}

function condDef(c: any): any | undefined {
  return defs.value.find((d) => d && (d.key === c?.metric || d.test_metric === c?.metric))
}

function condLabel(c: any): string {
  return conditionName(c, defs.value) || String(c?.metric_label || c?.metric || '')
}

function condOp(c: any): string {
  return c?.op === 'le' ? '≤' : '≥'
}

function condUnit(c: any): string {
  const u = c?.unit ?? condDef(c)?.unit
  return u === null || u === undefined ? '' : String(u)
}

function condStep(c: any): string {
  return condDef(c)?.format === 'integer' ? '1' : 'any'
}

/** 后端 detail 可能是中文说明字符串，也可能是校验错误数组；优先展示原文 */
function detailText(e: any): string {
  const d = e?.detail
  if (typeof d === 'string' && d.trim()) return d
  if (Array.isArray(d)) {
    const msgs = d
      .map((x: any) => (typeof x === 'string' ? x : x?.msg || x?.message || ''))
      .filter((s: any) => typeof s === 'string' && s.trim())
    if (msgs.length) return msgs.join('；')
  }
  return errText(e)
}

async function save() {
  const g = props.goal
  if (!g || saving.value) return
  error.value = ''
  const nextName = name.value.trim()
  if (!nextName) {
    error.value = '请填写目标名称'
    return
  }

  // 按项目指标下标还原完整目标值数组（未展示 / 未启用的指标保持空值）
  const target: (number | null)[] = Array.from({ length: rowCount.value }, () => null)
  for (const i of shownIndices.value) {
    const raw = String(values.value[i] ?? '').trim()
    const label = metricLabel(i)
    if (raw === '') {
      continue
    }
    const num = Number(raw)
    if (!Number.isFinite(num)) {
      error.value = `「${label}」的目标值必须为数字`
      return
    }
    if (num < 0) {
      error.value = `「${label}」的目标值不能小于 0`
      return
    }
    if (defAt(i)?.format === 'integer' && !Number.isInteger(num)) {
      error.value = `「${label}」的目标值必须为整数`
      return
    }
    target[i] = num
  }

  // 按测试集条件：保留原有指标 / 范围 / 测试集，只提交阈值
  const nextConditions: { metric: string; scope: string; tests: string[]; op: 'ge' | 'le'; value: number }[] = []
  for (let ci = 0; ci < conditions.value.length; ci++) {
    const c = conditions.value[ci]
    const label = condLabel(c)
    const raw = String(condValues.value[ci] ?? '').trim()
    const num = Number(raw)
    if (raw === '' || !Number.isFinite(num)) {
      error.value = `「${label}」的条件目标值必须为数字`
      return
    }
    if (num < 0) {
      error.value = `「${label}」的条件目标值不能小于 0`
      return
    }
    if (condDef(c)?.format === 'integer' && !Number.isInteger(num)) {
      error.value = `「${label}」的条件目标值必须为整数`
      return
    }
    nextConditions.push({
      metric: String(c.metric || ''),
      scope: c.scope === 'avg' || c.scope === 'sum' ? c.scope : 'single',
      tests: Array.isArray(c.tests) ? c.tests.map((t: any) => String(t)) : [],
      op: c.op === 'le' ? 'le' : 'ge',
      value: num,
    })
  }
  if (target.every((t) => t === null) && !nextConditions.length) {
    error.value = '请至少选择一个目标指标或添加目标条件'
    return
  }

  saving.value = true
  try {
    // 只提交可修改字段：测试集已锁定，绝不发送 tests
    const payload: any = { name: nextName, target }
    if (conditions.value.length) payload.conditions = nextConditions
    const res = await api.patch<GoalDetail>(`/goals/${g.id}`, payload)
    emit('saved', res)
    emit('update:modelValue', false)
  } catch (e) {
    error.value = detailText(e)
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.dialog-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; margin-top: 12px; }
.edit-metric {
  margin: 6px 0;
  padding: 6px 9px;
  border: 1px solid #e3eaf4;
  border-radius: 8px;
  background: #fafcff;
}
.edit-metric-row {
  gap: 6px;
  flex-wrap: nowrap;
}
.edit-metric-name {
  flex: 1 1 120px;
  min-width: 0;
  font-weight: 600;
  color: #1c2b44;
  overflow-wrap: anywhere;
}
.edit-op,
.edit-unit {
  flex: 0 0 auto;
  white-space: nowrap;
}
.edit-value {
  flex: 0 0 auto;
  width: 120px;
}
@media (max-width: 430px) {
  .edit-metric-row {
    flex-wrap: wrap;
  }
}
</style>
