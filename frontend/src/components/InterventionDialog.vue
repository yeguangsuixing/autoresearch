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
    <div class="dialog-actions">
      <details class="more-menu" data-testid="intervention-more-actions">
        <summary class="more-trigger" title="停止类操作" aria-label="停止类操作">更多 ⋯</summary>
        <div class="more-list">
          <button
            type="button"
            class="danger small"
            data-testid="intervention-halt-selected"
            :disabled="busy || !selectedIds.length"
            @click="confirmHalt('halt_selected')"
          >
            停止选中（{{ selectedIds.length }}）
          </button>
          <button
            type="button"
            class="danger small"
            data-testid="intervention-halt-all"
            :disabled="busy || !snapshot.length"
            @click="confirmHalt('halt_all')"
          >
            全部停止并锁定
          </button>
        </div>
      </details>
      <div class="actions-right">
        <button type="button" class="small" @click="emit('update:modelValue', false)">取消</button>
        <button type="button" class="primary" data-testid="intervention-guidance" :disabled="busy" @click="run('guidance')">仅更新指导</button>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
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

async function confirmHalt(action: 'halt_selected' | 'halt_all') {
  if (busy.value) return
  if (action === 'halt_selected' && !selectedIds.value.length) return
  if (action === 'halt_all' && !snapshot.value.length) return
  const message =
    action === 'halt_selected'
      ? `将停止选中的 ${selectedIds.value.length} 个实验并冻结对应槽位，其他实验继续运行。确定停止？`
      : '将停止全部正在执行的实验并锁定目标，需手动恢复派发。确定全部停止？'
  try {
    await ElMessageBox.confirm(message, '停止实验', {
      type: 'warning',
      confirmButtonText: '停止',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await run(action)
}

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

<style scoped>
.dialog-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
.actions-right { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.more-menu { position: relative; }
.more-trigger { display: inline-flex; align-items: center; gap: 4px; list-style: none; cursor: pointer; padding: 3px 8px; border: 1px solid #d7e0ec; border-radius: 9px; font-size: 12px; color: #667890; background: #fff; user-select: none; }
.more-trigger::-webkit-details-marker { display: none; }
.more-trigger:hover { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-menu[open] .more-trigger { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-list { position: absolute; right: 0; bottom: calc(100% + 4px); z-index: 5; display: flex; flex-direction: column; align-items: stretch; gap: 4px; min-width: 180px; padding: 6px; background: #fff; border: 1px solid #dde6f2; border-radius: 10px; box-shadow: 0 8px 24px -10px rgba(23, 43, 77, .35); }
.more-list button { text-align: left; white-space: nowrap; }
</style>
