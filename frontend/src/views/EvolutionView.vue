<template>
  <div class="evolution-view" data-testid="evolution-view">
    <div class="between">
      <div>
        <h1 style="margin: 0">自进化提案</h1>
        <p class="muted" style="margin: 4px 0 0">
          根据质量信号生成候选改进：P1 提示词优化（可离线回放对比后应用）、P2 工具/工作流候选、P3 代码补丁（隔离 worktree 验证，留分支待人工合并）。仅管理员可见。
        </p>
      </div>
      <div class="row" style="gap: 8px; align-items: center">
        <button class="small primary" data-testid="evolution-generate-prompt" :disabled="busy" @click="generate('prompt')">
          生成提示词提案
        </button>
        <button class="small" data-testid="evolution-generate-tool" :disabled="busy" @click="generate('tool')">
          生成工具候选
        </button>
        <button class="small" data-testid="evolution-refresh" :disabled="busy" @click="loadProposals">刷新</button>
        <button class="small" data-testid="evolution-guide" @click="openGuide">自进化说明</button>
      </div>
    </div>

    <p v-if="error" class="failure-box" role="alert" data-testid="evolution-error" style="margin-top: 10px">{{ error }}</p>
    <p v-if="notice" class="tag run" data-testid="evolution-notice" style="margin-top: 10px; display: inline-block">{{ notice }}</p>
    <p v-if="loading && !proposals.length" class="empty" data-testid="evolution-loading">加载中…</p>
    <p v-else-if="!proposals.length && !error" class="empty" data-testid="evolution-empty" style="margin-top: 10px">
      还没有提案。先在「质量观测」看到信号后点「生成提示词提案」或「生成工具候选」。
    </p>

    <div v-else class="evolution-list" style="margin-top: 10px">
      <section v-for="p in proposals" :key="p.id" class="panel evolution-item" :data-testid="'proposal-' + p.id">
        <div class="between">
          <div class="row" style="gap: 8px; align-items: center; flex-wrap: wrap">
            <span class="tag gray" data-testid="proposal-layer">{{ p.layer_label || p.layer }}</span>
            <strong>{{ p.title }}</strong>
            <span class="tag" :class="statusClass(p.status)" data-testid="proposal-status">{{ statusLabel(p.status) }}</span>
            <span class="muted small" data-testid="proposal-source">#{{ p.id }} · {{ sourceLabel(p.source) }} · {{ p.created_at }}</span>
          </div>
          <div class="row" style="gap: 6px; flex-wrap: wrap">
            <button v-if="p.layer === 'prompt'" class="small" data-testid="proposal-replay" :disabled="busy" @click="replay(p)">
              离线回放
            </button>
            <button v-if="p.status === 'draft'" class="small primary" data-testid="proposal-accept" :disabled="busy" @click="decide(p, 'accept')">
              接受
            </button>
            <button v-if="p.status === 'draft' || p.status === 'accepted'" class="small danger" data-testid="proposal-reject" :disabled="busy" @click="decide(p, 'reject')">
              拒绝
            </button>
            <button v-if="p.layer === 'prompt' && p.status !== 'rejected' && p.status !== 'applied'" class="small primary" data-testid="proposal-apply" :disabled="busy" @click="apply(p)">
              应用到提示词
            </button>
            <button v-if="p.layer === 'code'" class="small" data-testid="proposal-self-improve" :disabled="busy" @click="selfImprove(p)">
              应用并验证
            </button>
          </div>
        </div>
        <p v-if="p.hypothesis" class="muted" style="margin: 6px 0 4px">{{ p.hypothesis }}</p>
        <pre class="evolution-patch" data-testid="proposal-patch">{{ p.patch }}</pre>
        <div v-if="p.eval && p.eval.sample_count !== undefined" class="evolution-eval" data-testid="proposal-eval">
          <strong>回放结果</strong>（样本 {{ p.eval.sample_count }} · 错误 {{ p.eval.errors }} · {{ p.eval.ran_at }}）：
          <span data-testid="eval-baseline">基线 ok {{ fmtPct(p.eval.baseline?.ok_rate) }} / 均长 {{ p.eval.baseline?.avg_chars ?? '—' }}</span>
          <span data-testid="eval-candidate">→ 候选 ok {{ fmtPct(p.eval.candidate?.ok_rate) }} / 均长 {{ p.eval.candidate?.avg_chars ?? '—' }}</span>
        </div>
      </section>
    </div>

    <section v-if="jobs.length" class="panel" style="margin-top: 12px">
      <h2 style="margin: 0 0 6px">自改进验证任务</h2>
      <table data-testid="evolution-jobs-table">
        <thead><tr><th>提案</th><th>状态</th><th>分支</th><th>提交</th><th>说明</th></tr></thead>
        <tbody>
          <tr v-for="j in jobs" :key="j.id" data-testid="evolution-job-row">
            <td>#{{ j.proposal_id }}</td>
            <td><span class="tag" :class="jobStatusClass(j.status)">{{ j.status }}</span></td>
            <td><code class="code-inline">{{ j.branch }}</code></td>
            <td><code class="code-inline">{{ j.commit_sha ? j.commit_sha.slice(0, 10) : '—' }}</code></td>
            <td class="muted small">{{ j.error || (j.test_output || '').slice(0, 120) }}</td>
          </tr>
        </tbody>
      </table>
    </section>

    <p v-if="busy" class="muted small" data-testid="evolution-busy" style="margin-top: 8px">处理中…</p>
  </div>
</template>

<script setup lang="ts">
import { getCurrentInstance, onMounted, ref } from 'vue'
import { routerKey, useRouter } from 'vue-router'
import { api } from '../api/client'

interface Proposal {
  id: number
  layer: string
  layer_label?: string
  target: string
  title: string
  hypothesis: string
  patch: string
  evidence: Record<string, any>
  eval: Record<string, any>
  status: string
  source: string
  created_at: string
  updated_at: string
}
interface SelfImproveJob {
  id: number
  proposal_id: number
  status: string
  branch: string
  commit_sha: string
  test_output: string
  error: string
}

const proposals = ref<Proposal[]>([])
const jobs = ref<SelfImproveJob[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')

// 组件可能在不带 router 插件的单测中被 mount：
// 先看 provides 里有没有 routerKey，拿不到就不改路由。
const __inst = getCurrentInstance()
const __provides = ((__inst as any)?.provides || {}) as Record<symbol, unknown>
const router: any = __provides[routerKey] ? useRouter() : null

function openGuide() {
  if (!router) return
  void router.push('/wiki#evolution')
}

let seq = 0

function friendlyError(e: any): string {
  const detail = e?.detail ?? e?.message
  if (typeof detail === 'string') return detail
  return '操作失败'
}

const SOURCE_LABELS: Record<string, string> = {
  llm: '大模型生成',
  heuristic: '规则启发式',
  manual: '人工提交',
  signal: '质量信号',
}
function sourceLabel(s: string): string {
  if (!s) return s || ''
  const label = SOURCE_LABELS[s]
  return label ? `${label}（${s}）` : s
}

const STATUS_LABELS: Record<string, string> = {
  draft: '待审', accepted: '已接受', rejected: '已拒绝', applied: '已应用',
}
function statusLabel(s: string): string {
  return STATUS_LABELS[s] || s
}
function statusClass(s: string): string {
  if (s === 'applied' || s === 'accepted') return 'run'
  if (s === 'rejected') return 'fail'
  return 'gray'
}
function jobStatusClass(s: string): string {
  if (s === 'passed') return 'run'
  if (s === 'failed' || s === 'error') return 'fail'
  return 'gray'
}
function fmtPct(v: any): string {
  if (v === null || v === undefined) return '—'
  return `${v}%`
}

async function loadProposals() {
  const s = ++seq
  loading.value = true
  error.value = ''
  try {
    const res = await api.get<{ items: Proposal[] }>('/quality/proposals?limit=100')
    if (s !== seq) return
    proposals.value = res?.items || []
  } catch (e) {
    if (s !== seq) return
    error.value = friendlyError(e)
  } finally {
    if (s === seq) loading.value = false
  }
}

async function loadJobs() {
  try {
    const res = await api.get<{ items: SelfImproveJob[] }>('/quality/self-improve/jobs?limit=20')
    jobs.value = res?.items || []
  } catch {
    jobs.value = []
  }
}

async function runAction(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await fn()
  } catch (e) {
    error.value = friendlyError(e)
  } finally {
    busy.value = false
  }
}

function generate(layer: 'prompt' | 'tool') {
  void runAction(async () => {
    const res = await api.post<{ created?: number }>(`/quality/proposals/generate?layer=${layer}`)
    notice.value = res?.created ? `新生成 ${res.created} 条提案` : '已有相同草案，未重复生成'
    await loadProposals()
    await loadJobs()
  })
}

function replay(p: Proposal) {
  void runAction(async () => {
    const res = await api.post<any>(`/quality/proposals/${p.id}/replay`)
    notice.value = `回放完成：样本 ${res?.eval?.sample_count ?? 0}，错误 ${res?.eval?.errors ?? 0}`
    await loadProposals()
  })
}

function decide(p: Proposal, action: 'accept' | 'reject') {
  void runAction(async () => {
    await api.post(`/quality/proposals/${p.id}/decide`, { action })
    notice.value = action === 'accept' ? '已接受' : '已拒绝'
    await loadProposals()
  })
}

function apply(p: Proposal) {
  void runAction(async () => {
    await api.post(`/quality/proposals/${p.id}/apply`)
    notice.value = '已追加到个人 Agent 系统提示词'
    await loadProposals()
  })
}

function selfImprove(p: Proposal) {
  void runAction(async () => {
    const res = await api.post<any>(`/quality/proposals/${p.id}/self-improve`)
    notice.value = res?.status === 'passed' ? `验证通过：分支 ${res.branch}` : `验证${res?.status || '失败'}：${res?.error || ''}`
    await loadProposals()
    await loadJobs()
  })
}

onMounted(() => {
  void loadProposals()
  void loadJobs()
})
</script>

<style scoped>
.evolution-list { display: flex; flex-direction: column; gap: 10px; }
.evolution-item { padding: 12px 14px; }
.evolution-patch {
  margin: 6px 0 0; padding: 8px 10px; background: #f4f7fb; border-radius: 6px;
  font-size: 12px; white-space: pre-wrap; word-break: break-word; max-height: 180px; overflow: auto;
}
.evolution-eval { margin-top: 6px; font-size: 12px; color: #315ee7; }
</style>
