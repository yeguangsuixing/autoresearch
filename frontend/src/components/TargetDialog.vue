<template>
  <el-dialog :model-value="modelValue" :title="previousGoal ? '修订目标 · ' + previousGoal.name : '新建目标 · ' + project?.name" width="min(620px, 96vw)" @update:model-value="emit('update:modelValue', $event)">
    <form v-if="project" @submit.prevent="submit">
      <label>目标名称<input v-model.trim="name" data-testid="target-name" required placeholder="例如：提升分类准确率" /></label>
      <p style="margin: 12px 0 4px"><b>选择要同时满足的目标指标</b></p>
      <div v-for="(label, i) in project.metric_names" :key="i" v-show="project.metric_keys.includes(i)" class="row" style="margin: 6px 0">
        <label style="margin: 0; flex: 0 0 140px">
          <input v-model="enabled[i]" type="checkbox" :data-testid="'target-enable-' + i" :disabled="!project.metric_keys.includes(i)" /> {{ label }}
        </label>
        <select v-model.number="op[i]" style="width: 70px">
          <option value="ge">≥</option>
          <option value="le">≤</option>
        </select>
        <input v-model.number="values[i]" type="number" step="any" min="0" :disabled="!enabled[i]" :data-testid="'target-value-' + i" style="width: 120px" />
      </div>

      <hr />
      <p><b>选择独立测试集（至少一项）</b></p>
      <div class="row">
        <label v-for="(t, i) in project.tests" :key="t[0]" style="margin: 2px 10px 2px 0">
          <input v-model="selectedTests" type="checkbox" :value="t[0]" :data-testid="'target-test-' + i" /> {{ t[0] }}
        </label>
      </div>

      <hr />
      <p><b>计算资源</b></p>
      <div class="row">
        <select v-model="mode" data-testid="resource-mode" style="width: 120px">
          <option value="CPU">CPU</option>
          <option value="GPU">GPU</option>
        </select>
        <template v-if="mode === 'CPU'">
          <span>并发实验数</span>
          <input v-model.number="concurrency" type="number" min="1" max="50" data-testid="target-concurrency" style="width: 90px" />
        </template>
      </div>
      <div v-if="mode === 'GPU'" style="margin-top: 8px">
        <div v-for="c in 4" :key="c" class="row" style="margin: 5px 0">
          <label style="margin: 0; width: 96px">
            <input v-model="gpuUse[c - 1]" type="checkbox" :data-testid="'gpu-use-' + (c - 1)" /> GPU {{ c - 1 }}
          </label>
          <span>每卡</span>
          <input v-model.number="gpuLimit[c - 1]" type="number" min="1" max="12" :disabled="!gpuUse[c - 1]" :data-testid="'gpu-limit-' + (c - 1)" style="width: 76px" />
          <span>个实验</span>
        </div>
      </div>
      <p data-testid="target-total" class="muted">
        {{ mode === 'GPU' ? `合计 ${slots.length} 个槽位（${[...new Set(slots)].map((d) => d + '×' + slots.filter((x) => x === d).length).join('，') || '未选择显卡'}）` : `合计 ${concurrency} 个并发槽位` }}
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
import type { TestItem } from '../api/types'
import { errText } from '../utils/format'

interface ProjectLite {
  id: number
  name: string
  domain: number
  metric_names: string[]
  metric_keys: number[]
  tests: TestItem[]
}
interface PreviousGoal {
  id: number
  name: string
  target: (number | null)[]
  tests: TestItem[]
  slots: string[] | null
  n: number
}
const props = defineProps<{ modelValue: boolean; project: ProjectLite | null; previousGoal?: PreviousGoal | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void; (e: 'created', goal: any): void }>()

const name = ref('')
const enabled = reactive([true, false, false])
const op = reactive(['ge', 'ge', 'le'])
const values = reactive([96, 95, 12])
const selectedTests = ref<string[]>(['基准测试集'])
const mode = ref<'CPU' | 'GPU'>('CPU')
const concurrency = ref(4)
const gpuUse = reactive([false, false, false, false])
const gpuLimit = reactive([2, 2, 2, 2])
const saving = ref(false)
const error = ref('')

const slots = computed(() => {
  const out: string[] = []
  gpuUse.forEach((use, i) => {
    if (use) for (let k = 0; k < Math.max(1, Number(gpuLimit[i]) || 1); k++) out.push(`GPU ${i}`)
  })
  return out
})

watch(
  () => [props.modelValue, props.project, props.previousGoal],
  ([open]) => {
    if (!open || !props.project) return
    error.value = ''
    const d = props.project.domain
    const defaults = d === 1 ? [3, 0.9, 0.32] : [96, 95, 12]
    const prev = props.previousGoal
    name.value = prev ? prev.name + ' · 修订' : ''
    for (let i = 0; i < 3; i++) {
      const allowed = props.project.metric_keys.includes(i)
      enabled[i] = prev ? prev.target[i] !== null && allowed : allowed && i === props.project.metric_keys[0]
      values[i] = prev && prev.target[i] !== null ? Number(prev.target[i]) : defaults[i]
      op[i] = i === 2 ? 'le' : 'ge'
    }
    selectedTests.value = prev ? props.project.tests.filter((t) => prev.tests.some((pt) => pt[0] === t[0])).map((t) => t[0]) : props.project.tests.map((t) => t[0])
    if (prev?.slots?.length) {
      mode.value = 'GPU'
      for (let i = 0; i < 4; i++) {
        const n = prev.slots.filter((s) => s === `GPU ${i}`).length
        gpuUse[i] = n > 0
        gpuLimit[i] = n || 2
      }
    } else {
      mode.value = 'CPU'
      concurrency.value = prev ? prev.n : 4
      gpuUse.fill(false)
      gpuLimit.fill(2)
    }
  },
  { immediate: true },
)

async function submit() {
  if (!props.project) return
  error.value = ''
  if (!name.value) {
    error.value = '请填写目标名称'
    return
  }
  const target: (number | null)[] = [0, 1, 2].map((i) => (enabled[i] && props.project!.metric_keys.includes(i) ? Number(values[i]) : null))
  if (target.every((t) => t === null)) {
    error.value = '请至少选择一个目标指标'
    return
  }
  const tests = props.project.tests.filter((t) => selectedTests.value.includes(t[0]))
  if (!tests.length) {
    error.value = '请至少选择一个独立测试集'
    return
  }
  if (mode.value === 'GPU' && !slots.value.length) {
    error.value = '请至少选择一张显卡并设置每卡并发'
    return
  }
  const payload: any = { name: name.value, target, tests }
  if (mode.value === 'GPU') payload.slots = slots.value
  else payload.concurrency = Math.max(1, Math.min(50, Number(concurrency.value) || 1))
  saving.value = true
  try {
    const goal = props.previousGoal
      ? await api.post(`/goals/${props.previousGoal.id}/revise`, payload)
      : await api.post('/goals', { ...payload, project_id: props.project.id })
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
.error-text { color: #b0322c; }
</style>
