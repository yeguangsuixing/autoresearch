<template>
  <el-dialog :model-value="modelValue" :title="dialogTitle" width="min(1080px, 97vw)" @update:model-value="emit('update:modelValue', $event)">
    <small class="muted">
      可重复添加训练目录；权重 0 表示停用；仅训练数据参与采样，验证/测试集不参与。Agent 生成数据需填写生成规则与种子，公网数据需填写 HTTPS 来源地址与授权说明。
    </small>
    <div style="margin-top: 10px">
      <div v-for="(r, i) in local" :key="i" class="dataset-row">
        <input v-model.trim="r.name" :data-testid="'ds-name-' + i" placeholder="名称" />
        <input v-model.trim="r.category" :data-testid="'ds-category-' + i" placeholder="类别" />
        <input v-model.trim="r.path" :data-testid="'ds-path-' + i" placeholder="训练目录" />
        <input v-model.number="r.weight" type="number" min="0" step="any" :data-testid="'ds-weight-' + i" placeholder="权重" />
        <select v-model.number="r.source" :data-testid="'ds-source-' + i">
          <option :value="0">本地目录</option>
          <option :value="1">Agent 生成</option>
          <option :value="2">公网下载</option>
        </select>
        <input
          v-model.trim="r.note"
          :data-testid="'ds-note-' + i"
          :placeholder="r.source === 1 ? '生成规则、种子' : r.source === 2 ? 'HTTPS 地址及授权说明（空格分隔）' : '备注（可选）'"
        />
        <button type="button" class="small danger" :data-testid="'ds-remove-' + i" @click="local.splice(i, 1)">移除</button>
        <div style="grid-column: 1 / -1; font-size: 11px; color: #7e8ea3; margin: -2px 0 4px">
          采样占比：<b>{{ ratioOf(local, r) }}</b>
        </div>
      </div>
      <div v-if="!local.length" class="empty"><small>尚无训练数据目录，请点击「添加目录」。</small></div>
    </div>
    <div v-if="error" class="failure-box" role="alert" data-testid="dataset-error" style="margin-top: 8px">{{ error }}</div>
    <div class="between" style="margin-top: 12px">
      <button type="button" data-testid="dataset-add" @click="addRow">＋ 添加目录</button>
      <div class="row">
        <button type="button" @click="emit('update:modelValue', false)">取消</button>
        <button type="button" class="primary" data-testid="dataset-save" :disabled="saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import { errText, ratioOf } from '../utils/format'

interface Row {
  name: string
  category: string
  path: string
  weight: number
  source: number
  note: string
}

const props = defineProps<{
  modelValue: boolean
  rows: any[][]
  mode: 'draft' | 'project'
  targetId: number
  title?: string
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void; (e: 'saved', res: any): void }>()

const local = ref<Row[]>([])
const saving = ref(false)
const error = ref('')
const dialogTitle = computed(() => props.title || (props.mode === 'draft' ? '训练数据源' : '修改训练数据配方（生成新 D 版本）'))

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    error.value = ''
    local.value = (props.rows || []).map((r) => ({
      name: String(r[0] ?? ''),
      category: String(r[1] ?? ''),
      path: String(r[2] ?? ''),
      weight: Number(r[3] ?? 1),
      source: Number(r[4] ?? 0),
      note: String(r[5] ?? ''),
    }))
  },
  { immediate: true },
)

function addRow() {
  local.value.push({ name: '', category: '', path: '', weight: 1, source: 0, note: '' })
}

async function save() {
  error.value = ''
  if (!local.value.length) {
    error.value = '需登记至少一个训练数据目录'
    return
  }
  const payload = local.value.map((r) => [r.name, r.category, r.path, Number(r.weight), Number(r.source), r.note || ''])
  saving.value = true
  try {
    const url = props.mode === 'draft' ? `/projects/chat-drafts/${props.targetId}/rows` : `/projects/${props.targetId}/datasets`
    const res = await api.put(url, { rows: payload })
    ElMessage.success(props.mode === 'draft' ? '训练配方已写入草稿' : '已生成新的数据版本')
    emit('saved', res)
    emit('update:modelValue', false)
  } catch (e) {
    error.value = errText(e)
  } finally {
    saving.value = false
  }
}
</script>
