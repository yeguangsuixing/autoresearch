<template>
  <div v-if="project">
    <div class="between">
      <button @click="router.push('/projects')">← 项目中心</button>
      <div class="row">
        <span v-if="!project.mine" class="tag gray">共享只读</span>
        <template v-if="project.mine">
          <button data-testid="project-edit-chat" @click="editProject">与 Agent 对话修改</button>
          <button class="primary" data-testid="project-new-goal" @click="targetOpen = true">新建目标</button>
        </template>
      </div>
    </div>
    <h1 style="margin-top: 12px" data-testid="project-title">{{ project.name }} · v{{ project.version }}</h1>
    <small class="muted">{{ project.owner_name }} · {{ project.share ? '企业共享' : '私有项目' }} · 配置版本 v{{ project.version }} · 当前数据 D{{ project.dataset_version }}</small>

    <section class="panel" style="margin-top: 14px">
      <div class="between">
        <h2 style="margin: 0">训练数据 · D{{ project.dataset.ver }}</h2>
        <button v-if="project.mine" data-testid="add-dataset-btn" @click="datasetOpen = true">通过对话增补数据</button>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table>
          <thead><tr><th>名称 / 类别</th><th>来源</th><th>目录</th><th>权重</th><th>采样占比</th></tr></thead>
          <tbody>
            <tr v-for="(r, i) in project.dataset.rows" :key="i">
              <td>{{ r[0] }} / {{ r[1] }}</td>
              <td>{{ ['本地', 'Agent 生成', '公网'][Number(r[4])] }}</td>
              <td><span class="code-inline">{{ r[2] }}</span></td>
              <td>{{ r[3] }}</td>
              <td>{{ ratioOf(project.dataset.rows, r) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <small>按目录相对权重采样，验证与测试集不参与。追加数据会生成新的 D 版本，仅影响之后派发的实验；已派发实验保留启动时的数据快照。</small>
    </section>

    <section class="panel">
      <div class="row" style="justify-content: space-between">
        <h2 style="margin: 0">独立测试集</h2>
        <small>只追加，不覆盖既有集合、指标或历史实验。</small>
      </div>
      <div class="row" style="margin-top: 8px">
        <span v-for="(t, i) in project.tests" :key="t[0]" class="tag gray">T{{ i + 1 }} · {{ t[0] }}（{{ t[1] }}）</span>
      </div>
      <div v-if="project.mine" class="row" style="margin-top: 10px">
        <input v-model.trim="newTestName" data-testid="add-test-name" placeholder="测试集名称，例如 噪声场景" style="width: 200px" />
        <input v-model.trim="newTestPath" data-testid="add-test-path" placeholder="独立目录，例如 /data/test_noise" style="width: 240px" />
        <button data-testid="append-test-btn" :disabled="testBusy" @click="appendTest">追加测试集</button>
        <small v-if="testError" style="color: #b0322c" data-testid="test-error">{{ testError }}</small>
      </div>
    </section>

    <section class="panel">
      <h2>项目档案</h2>
      <div class="info-grid">
        <p v-for="(f, i) in fields" :key="f"><b>{{ f }}　</b>{{ project.info[i] }}</p>
      </div>
      <details v-if="project.brief && project.mine" style="margin-top: 6px">
        <summary>项目初始注入 Prompt 快照</summary>
        <pre class="plain">{{ project.brief }}</pre>
      </details>
    </section>

    <section class="panel" data-testid="project-env-section">
      <div class="between">
        <h2 style="margin: 0">训练环境</h2>
        <span class="tag" :class="boundEnvId === null ? 'gray' : 'run'" data-testid="project-env-current">{{ boundLabel }}</span>
      </div>
      <template v-if="project.mine">
        <small class="muted">绑定 SSH 远端训练环境后，本项目进入真实训练模式；解绑后退回模拟模式。训练环境在「训练环境」页面维护。</small>
        <div class="row" style="margin-top: 8px">
          <select v-model="selectedEnvId" class="project-env-select" data-testid="project-env-select">
            <option value="">未绑定（模拟模式）</option>
            <option v-for="e in envs" :key="e.id" :value="String(e.id)">
              {{ e.name }} · {{ e.username }}@{{ e.host }}:{{ e.port }}
            </option>
          </select>
          <button class="primary" data-testid="project-env-save" :disabled="envSaving" @click="saveEnv">{{ envSaving ? '保存中…' : '保存绑定' }}</button>
          <button data-testid="project-env-unbind" :disabled="envSaving || boundEnvId === null" @click="unbindEnv">解绑</button>
          <button data-testid="project-env-manage" @click="router.push('/environments')">管理训练环境</button>
        </div>
        <small v-if="envLoadError" style="color: #b0322c; display: block; margin-top: 6px" data-testid="project-env-error">{{ envLoadError }}</small>
        <div v-if="boundEnv" class="kv" style="margin-top: 8px">
          <div><span>SSH</span><span>{{ boundEnv.username }}@{{ boundEnv.host }}:{{ boundEnv.port }}</span></div>
          <div><span>远端工作目录</span><span>{{ boundEnv.remote_root }}</span></div>
          <div><span>参考工程目录</span><span>{{ boundEnv.reference_dir }}</span></div>
        </div>
      </template>
      <template v-else>
        <p style="margin: 6px 0 0">
          {{ boundEnv ? `当前绑定：${boundEnv.name}（${boundEnv.username}@${boundEnv.host}）` : '当前未绑定训练环境（模拟模式）。' }}
        </p>
      </template>
    </section>

    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">目标列表</h2>
        <button v-if="project.mine" class="primary" @click="targetOpen = true">新建目标</button>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table>
          <thead><tr><th>目标</th><th>要求</th><th>配置</th><th>状态</th><th>运行</th><th>历史</th><th>实验图谱</th></tr></thead>
          <tbody>
            <tr v-for="g in project.goals || []" :key="g.id" class="clickable" :data-testid="'project-goal-row-' + g.id">
              <td>{{ g.name }}</td>
              <td>{{ g.desc }}</td>
              <td>v{{ g.version }} · D{{ g.tests.length }} 测试集</td>
              <td><span class="em" :class="stateClass(g.state)">{{ g.state }}</span></td>
              <td>{{ g.live_count }}/{{ g.n }}</td>
              <td>{{ g.hist_count }}</td>
              <td><button class="small" :data-testid="'project-goal-graph-' + g.id" @click="router.push(`/goals/${g.id}`)">查看实验图谱 →</button></td>
            </tr>
            <tr v-if="!(project.goals || []).length"><td colspan="7" class="empty">尚无研究目标，点击「新建目标」开始。</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <DatasetEditorDialog
      v-model="datasetOpen"
      :rows="project.dataset.rows"
      mode="project"
      :target-id="project.id"
      @saved="load"
    />
    <TargetDialog v-model="targetOpen" :project="targetForDialog" @created="(g) => router.push(`/goals/${g.id}`)" />
  </div>
  <div v-else class="empty">{{ loading ? '加载项目档案中…' : '项目不存在或不可见' }}</div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api, bindProjectEnv, listTrainingEnvs } from '../api/client'
import type { Project, TrainingEnv, TrainingEnvRef } from '../api/types'
import DatasetEditorDialog from '../components/DatasetEditorDialog.vue'
import TargetDialog from '../components/TargetDialog.vue'
import { errText, ratioOf, stateClass } from '../utils/format'

const route = useRoute()
const router = useRouter()
const project = ref<Project | null>(null)
const loading = ref(true)
const datasetOpen = ref(false)
const targetOpen = ref(false)
const newTestName = ref('')
const newTestPath = ref('')
const testBusy = ref(false)
const testError = ref('')
const envs = ref<TrainingEnv[]>([])
const selectedEnvId = ref('')
const envSaving = ref(false)
const envLoadError = ref('')
const fields = ['项目名称', '研究任务', '运行环境', '数据与划分', '指标', '执行与约束']

const boundEnvId = computed<number | null>(() => {
  const p = project.value
  if (!p) return null
  if (p.env_id !== undefined && p.env_id !== null) return p.env_id
  if (p.env && p.env.id !== undefined && p.env.id !== null) return p.env.id
  return null
})

const boundEnv = computed<TrainingEnvRef | null>(() => {
  const p = project.value
  if (!p) return null
  const id = boundEnvId.value
  if (id !== null) {
    const found = envs.value.find((e) => e.id === id)
    if (found) return found
  }
  if (p.env && (id === null || p.env.id === id)) return p.env
  return null
})

const boundLabel = computed(() => {
  if (boundEnv.value) return `已绑定 · ${boundEnv.value.name}`
  if (boundEnvId.value !== null) return `已绑定 · 环境 #${boundEnvId.value}`
  return '未绑定（模拟模式）'
})

function syncSelectedEnv() {
  selectedEnvId.value = boundEnvId.value !== null ? String(boundEnvId.value) : ''
}

function toEnvRef(e: TrainingEnv | undefined): TrainingEnvRef | null {
  if (!e) return null
  return { id: e.id, name: e.name, host: e.host, port: e.port, username: e.username, remote_root: e.remote_root, reference_dir: e.reference_dir }
}

async function loadEnvs() {
  envLoadError.value = ''
  try {
    const res = await listTrainingEnvs()
    envs.value = Array.isArray(res?.items) ? res.items : []
  } catch (e) {
    envLoadError.value = `加载训练环境列表失败：${errText(e)}`
  }
  syncSelectedEnv()
}

const targetForDialog = computed(() => {
  if (!project.value) return null
  const p = project.value
  return { id: p.id, name: p.name, domain: p.domain, metric_names: p.metric_names, metric_keys: p.metric_keys, tests: p.tests }
})

async function load() {
  loading.value = true
  try {
    project.value = await api.get<Project>(`/projects/${route.params.id}`)
    syncSelectedEnv()
    if (project.value?.mine) await loadEnvs()
  } catch (e) {
    project.value = null
    ElMessage.error(errText(e))
  } finally {
    loading.value = false
  }
}

async function saveEnv() {
  if (!project.value || envSaving.value) return
  const envId = selectedEnvId.value ? Number(selectedEnvId.value) : null
  if (envId !== null && (!Number.isInteger(envId) || envId <= 0)) {
    envLoadError.value = '请选择有效的训练环境'
    return
  }
  envSaving.value = true
  envLoadError.value = ''
  try {
    const res = await bindProjectEnv(project.value.id, envId)
    const newId = res && res.env_id !== undefined ? res.env_id : envId
    project.value.env_id = newId
    project.value.env = newId === null ? null : toEnvRef(envs.value.find((e) => e.id === newId))
    syncSelectedEnv()
    ElMessage.success(newId === null ? '已解绑训练环境，项目回到模拟模式' : '训练环境已绑定，项目进入真实训练模式')
  } catch (e) {
    envLoadError.value = errText(e)
  } finally {
    envSaving.value = false
  }
}

async function unbindEnv() {
  if (!project.value || envSaving.value) return
  envSaving.value = true
  envLoadError.value = ''
  try {
    const res = await bindProjectEnv(project.value.id, null)
    project.value.env_id = res && res.env_id !== undefined ? res.env_id : null
    project.value.env = null
    syncSelectedEnv()
    ElMessage.success('已解绑训练环境，项目回到模拟模式')
  } catch (e) {
    envLoadError.value = errText(e)
  } finally {
    envSaving.value = false
  }
}

async function editProject() {
  if (!project.value) return
  try {
    const d = await api.post(`/projects/${project.value.id}/modify-drafts`, {})
    await router.push(`/chat/${d.id}`)
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function appendTest() {
  testError.value = ''
  if (!project.value) return
  if (!newTestName.value || !newTestPath.value) {
    testError.value = '请填写测试集名称与独立目录'
    return
  }
  testBusy.value = true
  try {
    project.value = await api.post(`/projects/${project.value.id}/tests`, { name: newTestName.value, path: newTestPath.value })
    newTestName.value = ''
    newTestPath.value = ''
    ElMessage.success('已追加独立测试集；旧目标与旧实验不受影响')
  } catch (e) {
    testError.value = errText(e)
  } finally {
    testBusy.value = false
  }
}

onMounted(load)
watch(
  () => route.params.id,
  () => load(),
)
</script>
