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

        <div style="margin-top: 4px">
          <b>指标目标值</b>
          <small class="muted" style="display: block; margin: 2px 0 6px">
            按创建目标时的指标顺序展示；留空表示不设该指标门槛。指标类型与测试集在创建目标时已锁定。
          </small>
          <div v-for="i in rowCount" :key="i - 1" class="edit-metric">
            <div class="row edit-metric-row">
              <span class="edit-metric-name" :title="metricLabel(i - 1)">{{ metricLabel(i - 1) }}</span>
              <span class="muted edit-op">{{ opAt(i - 1) }}</span>
              <input
                v-model="values[i - 1]"
                type="number"
                min="0"
                :step="stepAt(i - 1)"
                placeholder="不设门槛"
                :data-testid="`goal-edit-target-${i - 1}`"
                class="edit-value"
              />
              <span v-if="unitAt(i - 1)" class="muted edit-unit">{{ unitAt(i - 1) }}</span>
            </div>
            <small class="muted">当前：{{ currentText(i - 1) }}</small>
          </div>
          <p v-if="!rowCount" class="muted" style="margin: 2px 0 6px">该目标没有可编辑的整体指标目标值</p>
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
import { formatMetricValue, metricOp } from '../utils/metricFormat'

/**
 * 编辑目标名称与整体指标目标值（PATCH /goals/{id}）。
 * 测试集在创建目标时锁定，这里只读展示，请求体不包含 tests 字段。
 */
const props = defineProps<{ modelValue: boolean; goal: GoalDetail | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void; (e: 'saved', goal: GoalDetail): void }>()

const name = ref('')
const values = ref<string[]>([])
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

/** 行数取指标名与既有目标值长度的较大值，兼容旧响应缺少 metric_names 的情况 */
const rowCount = computed(() => {
  const targets: any = (props.goal as any)?.target
  const n = Array.isArray(targets) ? targets.length : 0
  return Math.max(metricNames.value.length, n)
})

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

  const target: (number | null)[] = []
  for (let i = 0; i < rowCount.value; i++) {
    const raw = String(values.value[i] ?? '').trim()
    const label = metricLabel(i)
    if (raw === '') {
      target.push(null)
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
    target.push(num)
  }

  saving.value = true
  try {
    // 只提交可修改字段：测试集已锁定，绝不发送 tests
    const res = await api.patch<GoalDetail>(`/goals/${g.id}`, { name: nextName, target })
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
