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
import { api } from '../api/client'
import type { Project } from '../api/types'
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
const fields = ['项目名称', '研究任务', '运行环境', '数据与划分', '指标', '执行与约束']

const targetForDialog = computed(() => {
  if (!project.value) return null
  const p = project.value
  return { id: p.id, name: p.name, domain: p.domain, metric_names: p.metric_names, metric_keys: p.metric_keys, tests: p.tests }
})

async function load() {
  loading.value = true
  try {
    project.value = await api.get<Project>(`/projects/${route.params.id}`)
  } catch (e) {
    project.value = null
    ElMessage.error(errText(e))
  } finally {
    loading.value = false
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
