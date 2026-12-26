<template>
  <div class="page" data-testid="evals-view">
    <div class="between evals-head">
      <div>
        <h1>评测集与基准</h1>
        <p class="muted" style="margin: 4px 0 0">管理可复用的评测用例集，并为每个评测集设置指标基线与目标值。</p>
      </div>
      <div class="row evals-toolbar">
        <input
          v-model.trim="keyword"
          class="evals-search"
          placeholder="搜索名称 / 描述 / 标签"
          data-testid="evals-search"
          @keyup.enter="load"
        />
        <button class="small" data-testid="evals-search-btn" :disabled="loading" @click="load">搜索</button>
        <button class="primary" data-testid="evals-new-btn" @click="openCreate">＋ 新建评测集</button>
      </div>
    </div>

    <p v-if="error" class="failure-box" role="alert" data-testid="evals-error">{{ error }}</p>
    <p v-if="loading && !sets.length" class="empty" data-testid="evals-loading">加载中…</p>
    <p v-else-if="!sets.length" class="empty" data-testid="evals-empty">暂无评测集，点击「新建评测集」创建。</p>
    <div v-else class="evals-list">
      <section v-for="s in sets" :key="s.id" class="card eval-card" :data-testid="`eval-card-${s.id}`">
        <div class="between eval-card-head">
          <div>
            <h2 class="eval-title">
              {{ s.name }}
              <span class="tag gray" data-testid="eval-kind">{{ s.kind_label || kindLabel(s.kind) }}</span>
            </h2>
            <p v-if="s.description" class="muted eval-desc">{{ s.description }}</p>
            <div v-if="s.tags?.length" class="evals-tags">
              <span v-for="t in s.tags" :key="t" class="tag gray">{{ t }}</span>
            </div>
          </div>
          <div class="row eval-actions">
            <span class="tag" data-testid="eval-item-count">{{ s.item_count }} 条用例</span>
            <button class="small" :data-testid="`eval-edit-${s.id}`" @click="openEdit(s)">编辑</button>
            <button class="small danger" :data-testid="`eval-delete-${s.id}`" @click="removeSet(s)">删除</button>
          </div>
        </div>

        <div class="eval-bench">
          <div class="between">
            <b>基准（{{ benchmarks[s.id]?.length || 0 }}）</b>
            <button class="small" :data-testid="`eval-add-bench-${s.id}`" @click="openBenchCreate(s)">＋ 添加基准</button>
          </div>
          <p v-if="!benchmarks[s.id]?.length" class="muted" data-testid="eval-bench-empty">暂无基准</p>
          <table v-else class="eval-bench-table" data-testid="eval-bench-table">
            <thead>
              <tr>
                <th>名称</th>
                <th>指标</th>
                <th>基线</th>
                <th>目标</th>
                <th>方向</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="b in benchmarks[s.id]" :key="b.id" :data-testid="`eval-bench-row-${b.id}`">
                <td>
                  {{ b.name }}
                  <div v-if="b.notes" class="muted">{{ b.notes }}</div>
                </td>
                <td>{{ b.metric }}</td>
                <td>{{ fmtNum(b.baseline_value) }}</td>
                <td>{{ fmtNum(b.target_value) }}</td>
                <td>{{ b.higher_is_better ? '越高越好' : '越低越好' }}</td>
                <td class="eval-bench-ops">
                  <button class="link" :data-testid="`eval-bench-edit-${b.id}`" @click="openBenchEdit(s, b)">编辑</button>
                  <button class="link danger" :data-testid="`eval-bench-delete-${b.id}`" @click="removeBench(b)">删除</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <!-- 评测集编辑弹窗 -->
    <el-dialog v-model="dialogOpen" :title="editing ? '编辑评测集' : '新建评测集'" width="640px">
      <form class="eval-form" @submit.prevent="saveSet">
        <label>
          名称
          <input v-model.trim="form.name" data-testid="eval-name" maxlength="200" required />
        </label>
        <label>
          描述
          <textarea v-model="form.description" data-testid="eval-description" rows="2" />
        </label>
        <label>
          类型
          <select v-model="form.kind" data-testid="eval-kind-select">
            <option value="custom">自定义</option>
            <option value="qa">问答</option>
            <option value="classification">分类</option>
            <option value="generation">生成</option>
            <option value="regression">回归</option>
          </select>
        </label>
        <label>
          标签（逗号分隔）
          <input v-model.trim="form.tags" data-testid="eval-tags" placeholder="如 客服, 中文" />
        </label>
        <label>
          评测用例（每行一条：输入 | 期望输出；也支持 JSON 列表）
          <textarea
            v-model="form.items"
            data-testid="eval-items"
            rows="8"
            placeholder="你好 | 您好&#10;退货怎么处理 | 联系客服"
          />
        </label>
        <small class="muted" data-testid="eval-items-count">共 {{ parsedItemCount }} 条用例</small>
        <p v-if="dialogError" class="error-text" data-testid="eval-dialog-error">{{ dialogError }}</p>
        <div class="row dialog-actions">
          <button type="button" class="small" @click="dialogOpen = false">取消</button>
          <button type="submit" class="primary" data-testid="eval-save" :disabled="saving">
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </form>
    </el-dialog>

    <!-- 基准编辑弹窗 -->
    <el-dialog v-model="benchDialogOpen" :title="benchEditing ? '编辑基准' : '添加基准'" width="520px">
      <form class="eval-form" @submit.prevent="saveBench">
        <label>
          名称
          <input v-model.trim="benchForm.name" data-testid="bench-name" maxlength="200" required />
        </label>
        <label>
          指标
          <input v-model.trim="benchForm.metric" data-testid="bench-metric" placeholder="accuracy" />
        </label>
        <label>
          基线值
          <input v-model="benchForm.baseline_value" data-testid="bench-baseline" type="number" step="any" placeholder="可选" />
        </label>
        <label>
          目标值
          <input v-model="benchForm.target_value" data-testid="bench-target" type="number" step="any" placeholder="可选" />
        </label>
        <label class="bench-check">
          <input v-model="benchForm.higher_is_better" data-testid="bench-higher" type="checkbox" />
          越高越好（取消勾选表示越低越好）
        </label>
        <label>
          备注
          <textarea v-model="benchForm.notes" data-testid="bench-notes" rows="2" />
        </label>
        <p v-if="benchError" class="error-text" data-testid="bench-error">{{ benchError }}</p>
        <div class="row dialog-actions">
          <button type="button" class="small" @click="benchDialogOpen = false">取消</button>
          <button type="submit" class="primary" data-testid="bench-save" :disabled="benchSaving">
            {{ benchSaving ? '保存中…' : '保存' }}
          </button>
        </div>
      </form>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import {
  createBenchmark,
  createEvalSet,
  deleteBenchmark,
  deleteEvalSet,
  getEvalSet,
  listBenchmarks,
  listEvalSets,
  updateBenchmark,
  updateEvalSet,
} from '../api/client'
import type { Benchmark, EvalSet } from '../api/types'
import { errText } from '../utils/format'

const KIND_LABELS: Record<string, string> = {
  custom: '自定义',
  qa: '问答',
  classification: '分类',
  generation: '生成',
  regression: '回归',
}

const sets = ref<EvalSet[]>([])
const benchmarks = ref<Record<number, Benchmark[]>>({})
const loading = ref(false)
const error = ref('')
const keyword = ref('')

const dialogOpen = ref(false)
const editing = ref<EvalSet | null>(null)
const saving = ref(false)
const dialogError = ref('')
const form = reactive({
  name: '',
  description: '',
  kind: 'custom',
  tags: '',
  items: '',
})

const benchDialogOpen = ref(false)
const benchEditing = ref<Benchmark | null>(null)
const benchSet = ref<EvalSet | null>(null)
const benchSaving = ref(false)
const benchError = ref('')
const benchForm = reactive({
  name: '',
  metric: 'accuracy',
  baseline_value: '' as string | number,
  target_value: '' as string | number,
  higher_is_better: true,
  notes: '',
})

function kindLabel(kind: string | null | undefined): string {
  return KIND_LABELS[String(kind || 'custom')] || '自定义'
}

function fmtNum(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  return String(v)
}

function itemsToText(items: any[]): string {
  if (!items?.length) return ''
  const hasNote = items.some((it) => it && it.note)
  if (hasNote) return JSON.stringify(items, null, 2)
  return items.map((it) => (it.expected ? `${it.input} | ${it.expected}` : `${it.input}`)).join('\n')
}

const parsedItemCount = computed(() => {
  const text = String(form.items || '').trim()
  if (!text) return 0
  if (text.startsWith('[')) {
    try {
      const arr = JSON.parse(text)
      if (Array.isArray(arr)) return arr.filter((x) => x && String(x.input ?? x.question ?? x.prompt ?? '').trim()).length
    } catch {
      /* 按逐行文本统计 */
    }
  }
  return text.split('\n').filter((ln) => ln.trim()).length
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await listEvalSets(keyword.value ? { q: keyword.value } : {})
    sets.value = Array.isArray(res?.items) ? res.items : []
    const pairs = await Promise.all(
      sets.value.map(async (s) => {
        try {
          const b = await listBenchmarks(s.id)
          return [s.id, Array.isArray(b?.items) ? b.items : []] as [number, Benchmark[]]
        } catch {
          return [s.id, []] as [number, Benchmark[]]
        }
      }),
    )
    const map: Record<number, Benchmark[]> = {}
    for (const [id, list] of pairs) map[id] = list
    benchmarks.value = map
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}

function resetForm() {
  form.name = ''
  form.description = ''
  form.kind = 'custom'
  form.tags = ''
  form.items = ''
  dialogError.value = ''
}

function openCreate() {
  editing.value = null
  resetForm()
  dialogOpen.value = true
}

async function openEdit(s: EvalSet) {
  editing.value = s
  resetForm()
  dialogOpen.value = true
  try {
    const detail = await getEvalSet(s.id)
    form.name = detail.name || ''
    form.description = detail.description || ''
    form.kind = detail.kind || 'custom'
    form.tags = (detail.tags || []).join(', ')
    form.items = itemsToText(detail.items || [])
  } catch (e) {
    dialogError.value = errText(e)
  }
}

async function saveSet() {
  dialogError.value = ''
  if (!form.name.trim()) {
    dialogError.value = '评测集名称不能为空'
    return
  }
  saving.value = true
  try {
    const payload = {
      name: form.name.trim(),
      description: form.description || '',
      kind: form.kind,
      tags: form.tags,
      items: form.items,
    }
    if (editing.value) {
      await updateEvalSet(editing.value.id, payload)
      ElMessage.success('评测集已更新')
    } else {
      await createEvalSet(payload)
      ElMessage.success('评测集已创建')
    }
    dialogOpen.value = false
    await load()
  } catch (e) {
    dialogError.value = errText(e)
  } finally {
    saving.value = false
  }
}

async function removeSet(s: EvalSet) {
  try {
    await ElMessageBox.confirm(`确定删除评测集「${s.name}」及其全部基准吗？`, '删除评测集', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    await deleteEvalSet(s.id)
    ElMessage.success('评测集已删除')
    await load()
  } catch (e) {
    error.value = errText(e)
  }
}

function openBenchCreate(s: EvalSet) {
  benchSet.value = s
  benchEditing.value = null
  benchForm.name = ''
  benchForm.metric = 'accuracy'
  benchForm.baseline_value = ''
  benchForm.target_value = ''
  benchForm.higher_is_better = true
  benchForm.notes = ''
  benchError.value = ''
  benchDialogOpen.value = true
}

function openBenchEdit(s: EvalSet, b: Benchmark) {
  benchSet.value = s
  benchEditing.value = b
  benchForm.name = b.name || ''
  benchForm.metric = b.metric || 'accuracy'
  benchForm.baseline_value = b.baseline_value ?? ''
  benchForm.target_value = b.target_value ?? ''
  benchForm.higher_is_better = Boolean(b.higher_is_better)
  benchForm.notes = b.notes || ''
  benchError.value = ''
  benchDialogOpen.value = true
}

function numOrNull(v: string | number): number | null {
  const text = String(v ?? '').trim()
  if (!text) return null
  const n = Number(text)
  return Number.isFinite(n) ? n : null
}

async function saveBench() {
  benchError.value = ''
  if (!benchForm.name.trim()) {
    benchError.value = '基准名称不能为空'
    return
  }
  const baseRaw = String(benchForm.baseline_value ?? '').trim()
  if (baseRaw && !Number.isFinite(Number(baseRaw))) {
    benchError.value = '基线值必须是数字'
    return
  }
  const targetRaw = String(benchForm.target_value ?? '').trim()
  if (targetRaw && !Number.isFinite(Number(targetRaw))) {
    benchError.value = '目标值必须是数字'
    return
  }
  benchSaving.value = true
  try {
    const payload = {
      name: benchForm.name.trim(),
      metric: benchForm.metric.trim() || 'accuracy',
      baseline_value: numOrNull(benchForm.baseline_value),
      target_value: numOrNull(benchForm.target_value),
      higher_is_better: Boolean(benchForm.higher_is_better),
      notes: benchForm.notes || '',
    }
    if (benchEditing.value) {
      await updateBenchmark(benchEditing.value.id, payload)
      ElMessage.success('基准已更新')
    } else if (benchSet.value) {
      await createBenchmark({ eval_set_id: benchSet.value.id, ...payload })
      ElMessage.success('基准已添加')
    }
    benchDialogOpen.value = false
    await load()
  } catch (e) {
    benchError.value = errText(e)
  } finally {
    benchSaving.value = false
  }
}

async function removeBench(b: Benchmark) {
  try {
    await ElMessageBox.confirm(`确定删除基准「${b.name}」吗？`, '删除基准', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    await deleteBenchmark(b.id)
    ElMessage.success('基准已删除')
    await load()
  } catch (e) {
    error.value = errText(e)
  }
}

onMounted(() => {
  void load()
})
</script>

<style scoped>
.evals-head {
  align-items: flex-start;
  margin-bottom: 10px;
}
.evals-head h1 {
  margin: 0;
  font-size: 18px;
}
.evals-toolbar {
  gap: 8px;
  align-items: center;
}
.evals-search {
  width: 200px;
  padding: 4px 8px;
  border: 1px solid #dbe4f0;
  border-radius: 6px;
  font-size: 12px;
}
.evals-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.eval-card-head {
  align-items: flex-start;
  gap: 12px;
}
.eval-title {
  margin: 0;
  font-size: 15px;
  display: flex;
  align-items: center;
  gap: 6px;
}
.eval-desc {
  margin: 4px 0 0;
}
.evals-tags {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
  margin-top: 4px;
}
.eval-actions {
  gap: 6px;
  align-items: center;
  flex-shrink: 0;
}
.eval-bench {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #e4ebf5;
}
.eval-bench-table {
  width: 100%;
  border-collapse: collapse;
  margin-top: 6px;
  font-size: 12px;
}
.eval-bench-table th,
.eval-bench-table td {
  border: 1px solid #e4ebf5;
  padding: 5px 8px;
  text-align: left;
  vertical-align: top;
}
.eval-bench-table th {
  background: #f6f8fc;
}
.eval-bench-ops {
  white-space: nowrap;
}
.eval-bench-ops .link {
  margin-right: 8px;
}
.eval-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.eval-form label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #36465d;
}
.eval-form input[type='text'],
.eval-form input:not([type]),
.eval-form select,
.eval-form textarea {
  padding: 5px 8px;
  border: 1px solid #dbe4f0;
  border-radius: 6px;
  font-size: 12px;
  font-family: inherit;
}
.eval-form .bench-check {
  flex-direction: row;
  align-items: center;
  gap: 6px;
}
.dialog-actions {
  justify-content: flex-end;
  gap: 8px;
  margin-top: 6px;
}
.error-text {
  color: #b0322c;
  font-size: 12px;
  margin: 0;
}
</style>
