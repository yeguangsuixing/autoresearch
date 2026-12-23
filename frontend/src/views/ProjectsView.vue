<template>
  <div>
    <div class="between" style="margin-bottom: 10px">
      <div class="row">
        <button v-for="s in scopes" :key="s.key" class="small" :class="{ on: scope === s.key }" :data-testid="'pv-scope-' + s.key" @click="scope = s.key; load()">
          {{ s.label }}
        </button>
      </div>
      <button class="small" data-testid="projects-new" @click="newProject">＋ 对话创建项目</button>
    </div>

    <div v-if="drafts.length" class="draft-banner">
      <b>未完成的草稿：</b>
      <span v-for="d in drafts" :key="d.id" class="draft-item">
        <button class="small" :data-testid="'resume-draft-' + d.id" @click="router.push(`/chat/${d.id}`)">
          {{ d.kind === 'modify' ? '继续修改草稿' : '继续筹备草稿' }} #{{ d.id }} {{ d.values?.[0] || '（未命名）' }}
        </button>
        <button class="small danger" :data-testid="'delete-draft-' + d.id" @click="deleteTarget = d">删除</button>
      </span>
    </div>

    <div v-if="loading" class="empty">加载项目中…</div>
    <div v-else-if="!projects.length" class="card empty">暂无可见项目。点击「新建项目」与 Agent 对话创建第一个项目。</div>

    <div class="grid">
      <section v-for="p in projects" :key="p.id" class="card project-card" :data-testid="'project-card-' + p.id">
        <div class="between">
          <h2 style="margin: 0">{{ p.name }}</h2>
          <span class="tag" :class="p.share ? 'best' : 'gray'">{{ p.share ? '企业共享' : '私有' }}</span>
        </div>
        <small>
          {{ p.owner_name }} · v{{ p.version }} · 数据 D{{ p.dataset_version }} · {{ projTypeLabel(p) }}
          <template v-if="projEnvLabel(p)"> · {{ projEnvLabel(p) }}</template>
          <span v-if="projIsSim(p)" class="tag gray" data-testid="project-sim-tag" style="margin-left: 4px">模拟模式</span>
        </small>
        <p style="margin: 4px 0">
          {{ (p.metric_keys || []).map((k, i) => metricSummaryItem(p, k, i)).join('　') }}
        </p>
        <div>
          <button class="link card-open-link" :data-testid="'project-open-' + p.id" @click="router.push(`/projects/${p.id}`)">项目档案与目标列表 →</button>
        </div>
        <div v-if="p.goals?.length" style="margin-top: 4px">
          <div v-for="g in p.goals" :key="g.id" style="margin: 5px 0">
            <button class="link goal-link" :data-testid="'goal-link-' + g.id" @click="router.push(`/goals/${g.id}`)">
              {{ g.name }} · {{ g.state }} · 历史 {{ g.hist_count }} · 并发 {{ g.live_count }}
            </button>
          </div>
        </div>
        <div class="actions">
          <template v-if="p.mine">
            <button class="small" :data-testid="'edit-project-' + p.id" @click="editProject(p.id)">修改项目</button>
            <button class="small" :data-testid="'new-goal-' + p.id" @click="openTarget(p)">新建目标</button>
            <button class="small" :data-testid="'share-project-' + p.id" @click="toggleShare(p)">{{ p.share ? '取消共享' : '共享到企业' }}</button>
          </template>
          <span v-else class="tag gray">共享只读</span>
        </div>
      </section>
    </div>

    <TargetDialog v-model="targetOpen" :project="targetProject" @created="(g) => router.push(`/goals/${g.id}`)" />

    <el-dialog :model-value="!!deleteTarget" title="删除草稿" width="min(420px, 96vw)" @update:model-value="(v: boolean) => { if (!v) deleteTarget = null }">
      <p>确定删除草稿 #{{ deleteTarget?.id }}（{{ deleteTarget?.values?.[0] || '未命名' }}）吗？删除后无法恢复。</p>
      <div class="between">
        <button type="button" class="small" @click="deleteTarget = null">取消</button>
        <button type="button" class="small danger" :data-testid="'delete-draft-confirm-' + deleteTarget?.id" :disabled="deletingDraft" @click="removeDraft">{{ deletingDraft ? '删除中…' : '确认删除' }}</button>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import type { Project } from '../api/types'
import TargetDialog from '../components/TargetDialog.vue'
import { errText } from '../utils/format'
import { formatMetricText } from '../utils/metricFormat'

function domainLabel(domain: number) {
  return domain === 1 ? '声学' : domain === 2 ? '通用' : '视觉'
}

/** 项目类型标签：新 DTO 提供 task_type_label（如「语音唤醒」），缺省回退领域名 */
function projTypeLabel(p: any): string {
  return p?.task_type_label || domainLabel(p?.domain ?? 0)
}

/** 项目运行环境与计算资源：仅展示真实绑定/探测结果，不再写死「CPU 基线」 */
function projEnvLabel(p: any): string {
  const ro: any = p?.resource_options || null
  const name = p?.env?.name || ro?.env_name || (p?.env_id !== undefined && p?.env_id !== null ? `环境 #${p.env_id}` : '')
  if (!name) return ''
  if (ro?.mode === 'ssh' && ro.probed) {
    return `运行环境 ${name} · ${ro.has_gpu ? 'GPU' : 'CPU'}`
  }
  return `运行环境 ${name}`
}

/** 仅在资源信息明确返回 mode=sim 时标注模拟模式；缺失时不断言 */
function projIsSim(p: any): boolean {
  return p?.resource_options?.mode === 'sim'
}

/** 项目卡片上的指标摘要：有 metric_defs 时按新格式（含方向/单位/小数位），否则保持 legacy 显示；基线为 null 显示「未测量」 */
function metricSummaryItem(p: any, k: number, i: number): string {
  const defs: any[] = Array.isArray(p?.metric_defs) ? p.metric_defs : []
  const raw = Array.isArray(p.base_metrics) ? p.base_metrics[i] : undefined
  if (defs.length) {
    const def = defs[i] || defs[k] || defs.find((d: any) => d && d.key === p.metric_names?.[i])
    const name = p.metric_names?.[i] ?? def?.label ?? def?.name ?? ''
    return `${name} ${formatMetricText(def, raw, { domain: p.domain, index: i })}`
  }
  return `${p.metric_names?.[k] ?? ''} ${formatMetricText(undefined, raw, { domain: p.domain, index: k })}`
}

const router = useRouter()
const scopes = [
  { key: 'all', label: '全部可见项目' },
  { key: 'mine', label: '我创建的' },
  { key: 'shared', label: '企业共享' },
]
const scope = ref('all')
const loading = ref(false)
const projects = ref<Project[]>([])
const drafts = ref<any[]>([])
const targetOpen = ref(false)
const targetProject = ref<Project | null>(null)
const deleteTarget = ref<any>(null)
const deletingDraft = ref(false)

async function load() {
  loading.value = true
  try {
    const res = await api.get(`/projects?scope=${scope.value}`)
    projects.value = res.projects
    drafts.value = res.drafts || []
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    loading.value = false
  }
}

async function newProject() {
  try {
    const d = await api.post('/projects/chat-drafts', { kind: 'new' })
    await router.push(`/chat/${d.id}`)
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function editProject(id: number) {
  try {
    const d = await api.post(`/projects/${id}/modify-drafts`, {})
    await router.push(`/chat/${d.id}`)
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function openTarget(p: Project) {
  // 列表项可能不含 resource_options，打开前取完整项目详情，避免目标弹窗误判环境/资源
  try {
    const detail = await api.get<Project>(`/projects/${p.id}`)
    targetProject.value = detail ? { ...p, ...detail } : p
  } catch {
    targetProject.value = p
  }
  targetOpen.value = true
}

async function removeDraft() {
  if (!deleteTarget.value || deletingDraft.value) return
  deletingDraft.value = true
  try {
    await api.del(`/projects/chat-drafts/${deleteTarget.value.id}`)
    ElMessage.success('草稿已删除')
    deleteTarget.value = null
    await load()
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    deletingDraft.value = false
  }
}

async function toggleShare(p: Project) {
  try {
    await api.patch(`/projects/${p.id}/share`, { share: !p.share })
    ElMessage.success(p.share ? '已取消共享' : '已共享到企业')
    await load()
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

onMounted(load)
</script>

<style scoped>
.project-card .actions {
  gap: 8px;
}
.card-open-link {
  padding: 0;
  font-weight: 600;
}
.goal-link {
  padding: 1px 0;
  font-size: 12px;
  text-align: left;
}
.draft-banner .draft-item {
  display: inline-flex;
  gap: 8px;
  margin-right: 8px;
}
</style>
