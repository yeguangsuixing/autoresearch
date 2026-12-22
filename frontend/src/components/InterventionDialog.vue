<template>
  <el-dialog :model-value="modelValue" :title="'人工干预 · ' + (goal?.name || '')" width="min(620px, 96vw)" @update:model-value="emit('update:modelValue', $event)">
    <p class="muted">
      选择当前正在执行的实验。停止后保留记录并冻结对应槽位，其他实验继续运行；冻结槽位不会被自动补位，需在修改配置后点击「恢复派发」。
    </p>
    <div style="max-height: 32vh; overflow: auto; border: 1px solid #e6edf5; border-radius: 9px; padding: 8px 10px">
      <div v-for="x in snapshot" :key="x.id" style="margin: 5px 0">
        <label style="margin: 0; display: flex; align-items: center; gap: 6px">
          <input v-model="selectedIds" type="checkbox" :value="x.id" :data-testid="'halt-exp-' + x.id" />
          <span><b>EXP-{{ x.serial }}</b> · {{ x.device }} / 槽 {{ x.slot }} · {{ x.kind_name }} · {{ x.progress }}%<span v-if="x.mode === 'real'" class="tag real report-mode-badge" data-testid="halt-real-badge">真实训练{{ remoteStatusSuffix(x.remote_status, x.remote_exit) }}</span></span>
        </label>
      </div>
      <div v-if="!snapshot.length" class="empty"><small>当前没有正在执行的实验</small></div>
    </div>
    <hr />
    <label>
      给协调者的方向指导（仅影响后续派发）
      <textarea v-model="guide" rows="3" data-testid="intervention-guide" placeholder="例如：先停止扩大模型，优先验证新增数据" />
    </label>
    <p v-if="error" class="failure-box" role="alert" data-testid="intervention-error">{{ error }}</p>
    <div class="row" style="justify-content: flex-end">
      <button type="button" @click="emit('update:modelValue', false)">取消</button>
      <button type="button" data-testid="intervention-guidance" :disabled="busy" @click="run('guidance')">仅更新指导</button>
      <button type="button" class="danger" data-testid="intervention-halt-selected" :disabled="busy || !selectedIds.length" @click="run('halt_selected')">
        停止选中（{{ selectedIds.length }}）
      </button>
      <button type="button" class="danger" data-testid="intervention-halt-all" :disabled="busy || !snapshot.length" @click="run('halt_all')">全部停止并锁定</button>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import type { GoalDetail } from '../api/types'
import { errText, remoteStatusLabel } from '../utils/format'

function remoteStatusSuffix(status?: string | null, exitCode?: number | null) {
  const label = remoteStatusLabel(status, exitCode)
  return label ? ` · ${label}` : ''
}

const props = defineProps<{ modelValue: boolean; goal: GoalDetail | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void; (e: 'done', goal: GoalDetail): void }>()

const snapshot = ref<any[]>([])
const selectedIds = ref<number[]>([])
const guide = ref('')
const error = ref('')
const busy = ref(false)

watch(
  () => props.modelValue,
  (open) => {
    if (!open || !props.goal) return
    snapshot.value = props.goal.live.map((x) => ({ ...x }))
    selectedIds.value = []
    guide.value = props.goal.guide || ''
    error.value = ''
  },
)

async function run(action: 'guidance' | 'halt_selected' | 'halt_all') {
  if (!props.goal) return
  error.value = ''
  if (action === 'guidance' && !guide.value.trim()) {
    error.value = '请填写方向指导'
    return
  }
  const payload: any = { action, guide: guide.value.trim() }
  if (action === 'halt_selected') {
    if (!selectedIds.value.length) {
      error.value = '请选择要停止的实验'
      return
    }
    payload.experiment_ids = [...selectedIds.value]
  }
  busy.value = true
  try {
    const res = await api.post<GoalDetail>(`/goals/${props.goal.id}/interventions`, payload)
    ElMessage.success(action === 'guidance' ? '指导已更新' : action === 'halt_selected' ? '已停止选中实验并冻结对应槽位' : '已全部停止并锁定')
    emit('done', res)
    emit('update:modelValue', false)
  } catch (e) {
    error.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>
