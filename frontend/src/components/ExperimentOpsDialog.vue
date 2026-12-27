<template>
  <el-dialog
    v-model="visible"
    :title="title"
    width="min(880px, 96vw)"
    class="exp-ops-dialog-wrap"
    destroy-on-close
  >
    <div class="ops" data-testid="exp-ops-dialog">
      <div v-if="loading" class="empty">加载运维信息中…</div>
      <div v-else-if="error" class="failure-box" role="alert">
        {{ error }}
        <button class="small" data-testid="exp-ops-retry" @click="load">重试</button>
      </div>
      <template v-else-if="data">
        <div class="ops-head">
          <span class="tag gray">EXP-{{ data.experiment.serial }}</span>
          <button
            v-if="props.experimentId"
            class="small"
            style="margin-left: auto"
            data-testid="exp-ops-open-progress"
            @click="progressOpen = true"
          >进度详情图</button>
          <span class="tag" :class="stateClass(data.experiment.state)">{{ data.experiment.state }}</span>
          <span class="tag gray">{{ sourceLabel }}</span>
          <span class="muted">
            进度 {{ data.experiment.progress_label || (data.experiment.progress + '%') }} ·
            {{ data.experiment.devices && data.experiment.devices.length ? data.experiment.devices.join(' + ') : data.experiment.device }} ·
            槽 {{ data.experiment.slot_indices && data.experiment.slot_indices.length ? data.experiment.slot_indices.join('、') : data.experiment.slot }}
          </span>
        </div>

        <h4>阶段时间轴</h4>
        <div class="timeline" data-testid="exp-ops-timeline">
          <div
            v-for="s in data.stages"
            :key="s.key"
            class="stage"
            :class="{ unknown: s.status === 'unknown', current: data.current_stage === s.label, done: s.status === 'done' }"
            :data-testid="'exp-ops-stage-' + s.key"
          >
            <i class="dot" />
            <div class="stage-line">
              <b>{{ s.label }}</b>
              <span class="tag" :class="s.status === 'done' ? 'best' : (s.status === 'running' ? 'run' : 'gray')">{{ statusText(s.status) }}</span>
              <small class="muted">{{ fmtDateTime(s.at) || '无时间戳' }}<template v-if="s.end_at"> → {{ fmtDateTime(s.end_at) }}</template><template v-if="s.duration_ms !== null"> · {{ fmtDuration(s.duration_ms) }}</template></small>
            </div>
            <small v-if="s.note" class="muted">{{ s.note }}</small>
          </div>
        </div>

        <h4>资源占用</h4>
        <div class="cards" data-testid="exp-ops-resources">
          <div class="card">
            <span>工作目录</span>
            <b>{{ fmtBytes(data.resources.workspace_bytes) }}</b>
            <small v-if="data.resources.workspace_scope === 'upper'">仅可写层 upper/work</small>
            <small v-else>{{ data.resources.workspace_files }} 个文件{{ data.resources.workspace_truncated ? '（已截断统计）' : '' }}</small>
          </div>
          <div class="card"><span>Checkpoint</span><b>{{ fmtBytes(data.resources.checkpoints_bytes) }}</b><small>{{ data.resources.checkpoint_count }} 个</small></div>
          <div class="card"><span>训练日志</span><b>{{ fmtBytes(logBytes) }}</b><small>远端日志 {{ data.resources.remote_log_bytes ? fmtBytes(data.resources.remote_log_bytes) : '无' }}</small></div>
          <div class="card"><span>磁盘剩余</span><b>{{ data.resources.disk_free_bytes ? fmtBytes(data.resources.disk_free_bytes) : '未知' }}</b><small>工作目录所在盘</small></div>
        </div>

        <p v-if="data.resources?.workspace_scope === 'upper'" class="muted" data-testid="exp-ops-workspace-usage-note">
          overlay 模式：merged 是「只读参考工程 + 可写层」的合并视图，`du merged` 会把参考工程大小也统计进来；
          这里只统计可写层 upper/work 的真实新增占用，查剩余空间请以 `df` 为准。
        </p>
        <p v-else-if="data.workspace?.mode === 'overlay'" class="muted" data-testid="exp-ops-workspace-usage-note">
          overlay 模式：远端占用统计暂不可用；merged 视图会包含只读参考工程，直接 `du merged` 不能反映真实新增占用。
        </p>

        <h4>工作目录</h4>
        <div class="tools" data-testid="exp-ops-workspace">
          <table>
            <tr><td>实际模式</td><td>{{ workspaceModeText(data.workspace) }}</td></tr>
            <tr v-if="data.workspace?.requested"><td>配置模式</td><td>{{ data.workspace.requested }}</td></tr>
            <tr v-if="data.workspace?.path"><td>路径</td><td class="mono">{{ data.workspace.path }}</td></tr>
            <tr v-if="data.workspace?.source"><td>参考工程</td><td class="mono">{{ data.workspace.source }}</td></tr>
            <tr v-if="data.workspace?.mode === 'worktree' && data.workspace.base_commit"><td>基准 commit</td><td>{{ data.workspace.base_commit }}</td></tr>
            <tr v-if="data.workspace?.mode === 'copy'"><td>复制统计</td><td>{{ data.workspace.copied ?? 0 }} 个文件 · {{ fmtBytes(data.workspace.bytes || 0) }}</td></tr>
            <tr v-if="data.workspace?.mode === 'overlay'"><td>占用口径</td><td>仅 upper/work（不含只读下层参考工程）</td></tr>
          </table>
          <small v-if="!data.workspace?.recorded" class="muted">该实验创建较早，未记录工作目录模式。</small>
        </div>

        <h4>测试环境评估</h4>
        <div class="tools" data-testid="exp-ops-test-env">
          <template v-if="data.test_env_eval">
            <p>
              状态
              <span class="tag" :class="data.test_env_eval.status === 'ok' ? 'best' : (data.test_env_eval.status === 'missing' ? 'gray' : 'fail')">
                {{ testEvalStatusText(data.test_env_eval.status) }}
              </span>
              <template v-if="data.test_env_eval.env"> · 环境 {{ data.test_env_eval.env }}</template>
              <template v-if="data.test_env_eval.at"> · {{ fmtDateTime(data.test_env_eval.at) }}</template>
            </p>
            <p v-if="data.test_env_eval.error" class="failure-box" role="alert">{{ data.test_env_eval.error }}</p>
            <table v-if="data.test_env_eval.metrics && Object.keys(data.test_env_eval.metrics).length">
              <thead><tr><th>指标</th><th>值</th></tr></thead>
              <tbody>
                <tr v-for="(value, name) in data.test_env_eval.metrics" :key="name">
                  <td>{{ name }}</td>
                  <td>{{ Number(value).toFixed(3) }}</td>
                </tr>
              </tbody>
            </table>
          </template>
          <div v-else class="empty">项目未绑定独立的测试环境，或尚未执行测试环境评估</div>
        </div>

        <h4>Checkpoints</h4>
        <div class="tools" data-testid="exp-ops-checkpoints">
          <table v-if="data.checkpoints?.length">
            <thead><tr><th>文件</th><th>进度</th><th>Loss</th><th>指标</th><th>角色</th></tr></thead>
            <tbody>
              <tr v-for="(c, i) in data.checkpoints" :key="i">
                <td><code>{{ c.name || c.path }}</code></td>
                <td>{{ checkpointProgressText(c) }}</td>
                <td>{{ c.loss !== null && c.loss !== undefined ? Number(c.loss).toFixed(4) : '—' }}</td>
                <td class="wrap">{{ metricSummary(c.metrics) }}</td>
                <td>
                  <span v-if="c.role === 'metric_best'" class="tag best">指标最佳</span>
                  <span v-else-if="c.role === 'loss_best'" class="tag run">Loss 最低</span>
                  <span v-else class="tag gray">候选</span>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty">暂无 Checkpoint 评估记录</div>
        </div>

        <h4>工具调用</h4>
        <div class="tools" data-testid="exp-ops-tools">
          <table v-if="data.tools.length">
            <thead><tr><th>工具</th><th>目的</th><th>开始</th><th>耗时</th><th>结果</th></tr></thead>
            <tbody>
              <tr v-for="(t, i) in data.tools" :key="i">
                <td><code>{{ t.name }}</code></td>
                <td class="wrap">{{ t.purpose || '—' }}</td>
                <td>{{ fmtDateTime(t.started_at) || '—' }}</td>
                <td>{{ t.duration_ms !== null ? fmtDuration(t.duration_ms) : '—' }}</td>
                <td><span v-if="t.ok === null" class="tag gray">执行中</span><span v-else class="tag" :class="t.ok ? 'best' : 'fail'">{{ t.ok ? '成功' : '失败' }}</span></td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty">暂无工具调用</div>
        </div>

        <h4>Agent 会话</h4>
        <div class="agent" data-testid="exp-ops-agent">
          <p>模型 {{ data.agent.model || '—' }} · 状态 {{ data.agent.status || '—' }} · 事件 {{ data.agent.events }} 条</p>
          <p class="muted">开始 {{ fmtDateTime(data.agent.started_at) || '—' }} · 结束 {{ fmtDateTime(data.agent.finished_at) || '—' }}</p>
          <p v-if="data.agent.error" class="failure-box" role="alert" data-testid="exp-ops-agent-error">
            停止原因：{{ data.agent.error }}
          </p>
          <p v-if="contextText" class="muted">{{ contextText }}</p>
          <details v-if="data.agent.summary"><summary>执行摘要</summary><p style="white-space: pre-wrap">{{ data.agent.summary }}</p></details>
        </div>
      </template>
    </div>
  </el-dialog>
  <ExperimentProgressModal
    v-model="progressOpen"
    :experiment-id="props.experimentId"
    :serial="props.serial ?? null"
  />
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ExperimentProgressModal from './ExperimentProgressModal.vue'
import { fmtDateTime } from '../utils/format'
import { api } from '../api/client'
import { errText, stateClass } from '../utils/format'

const props = defineProps<{ modelValue: boolean; experimentId: number | null; serial?: number | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()
const progressOpen = ref(false)

const visible = computed({ get: () => props.modelValue, set: (v) => emit('update:modelValue', v) })
const data = ref<any | null>(null)
const loading = ref(false)
const error = ref('')

const title = computed(() => (props.serial ? `实验运维 · EXP-${props.serial}` : '实验运维'))
const sourceLabel = computed(() => (data.value?.derived_from === 'real' ? '真实训练' : data.value?.derived_from === 'sim' ? '模拟执行' : '来源未知'))
const logBytes = computed(() => data.value?.resources?.log_bytes ?? 0)
const contextText = computed(() => {
  const ctx = data.value?.agent?.context || {}
  const used = ctx.used ?? ctx.tokens_used ?? null
  const total = ctx.total ?? ctx.context_tokens ?? null
  return used !== null && total ? `上下文 ${used}/${total} tokens` : ''
})

function workspaceModeText(ws: any): string {
  const mode = ws?.mode
  if (mode === 'overlay') return 'overlay（零复制）'
  if (mode === 'worktree') return 'git worktree'
  if (mode === 'copy') return 'copy（复制）'
  if (mode === 'local') return '本地模拟'
  return '未记录'
}

function testEvalStatusText(status: string | null | undefined): string {
  if (status === 'ok') return '评估完成'
  if (status === 'missing') return '缺少 checkpoint'
  if (status === 'skipped') return '已跳过'
  if (status === 'error') return '评估失败'
  return '未评估'
}

function checkpointProgressText(c: any): string {
  if (c && c.step !== null && c.step !== undefined) return `step ${c.step}`
  if (c && c.epoch !== null && c.epoch !== undefined) return `epoch ${c.epoch}`
  return '—'
}

function metricSummary(metrics: Record<string, number> | null | undefined): string {
  if (!metrics || !Object.keys(metrics).length) return '—'
  return Object.entries(metrics)
    .map(([name, value]) => `${name} ${Number(value).toFixed(3)}`)
    .join(' · ')
}

function fmtBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(2)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(2)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

function fmtDuration(ms: number): string {
  if (ms < 1000) return `${ms} ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)} s`
  const m = Math.floor(ms / 60000)
  const s = Math.round((ms % 60000) / 1000)
  return `${m}m ${String(s).padStart(2, '0')}s`
}

function statusText(s: string): string {
  return s === 'done' ? '已完成' : s === 'running' ? '进行中' : '未知'
}

async function load() {
  if (!props.experimentId) return
  loading.value = true
  error.value = ''
  try {
    data.value = await api.get(`/experiments/${props.experimentId}/ops`)
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) void load()
  },
)
</script>

<style scoped>
.ops { max-height: calc(90vh - 120px); overflow-y: auto; padding-right: 4px; }
.ops-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
h4 { margin: 16px 0 8px; font-size: 13px; color: #2c4670; }
.timeline { position: relative; margin: 4px 0 0 6px; padding-left: 18px; }
.timeline::before { content: ''; position: absolute; left: 5px; top: 4px; bottom: 6px; width: 2px; background: #dfe7f1; }
.stage { position: relative; padding: 0 0 14px; }
.stage .dot { position: absolute; left: -18px; top: 4px; width: 10px; height: 10px; border-radius: 50%; background: #3d6bea; box-shadow: 0 0 0 3px #e8efff; }
.stage.unknown .dot { background: #c6d0de; box-shadow: 0 0 0 3px #f2f5fa; }
.stage.current .dot { background: #0b7a58; box-shadow: 0 0 0 3px #e2f4ee; animation: ops-pulse 1.6s ease-in-out infinite; }
.stage-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.stage-line b { font-size: 13px; }
@keyframes ops-pulse { 0%, 100% { transform: scale(1); opacity: 1 } 50% { transform: scale(1.35); opacity: .7 } }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 8px; }
.card { border: 1px solid #e6edf7; border-radius: 10px; padding: 8px 10px; background: #f8fbff; display: flex; flex-direction: column; gap: 2px; }
.card span { font-size: 12px; color: #6b7d99; }
.card b { font-size: 15px; color: #16243a; }
.card small { color: #8a99b0; }
.tools { max-height: 30vh; overflow: auto; border: 1px solid #e6edf7; border-radius: 10px; }
.tools table { width: 100%; margin: 0; }
.tools td.wrap { white-space: normal; word-break: break-word; }
.agent p { margin: 4px 0; }
@media (max-width: 480px) {
  .stage-line { align-items: flex-start; flex-direction: column; gap: 2px; }
}
</style>
