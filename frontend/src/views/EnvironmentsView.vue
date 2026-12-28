<template>
  <div>
    <div class="between" style="margin-bottom: 10px">
      <div>
        <h1 style="margin: 0">运行环境</h1>
        <small class="muted">配置 SSH 远端训练机（平台直连远端，不经跳板机）。项目绑定后进入真实训练模式。</small>
      </div>
      <div class="row">
        <button class="small" data-testid="env-refresh-btn" :disabled="loading" @click="load">{{ loading ? '刷新中…' : '刷新' }}</button>
        <button class="primary" data-testid="env-new-btn" @click="openCreate">＋ 新建运行环境</button>
      </div>
    </div>

    <div v-if="loading && !envs.length" class="empty">加载运行环境中…</div>
    <div v-else-if="!envs.length" class="card empty" data-testid="env-empty">
      尚未配置运行环境。点击「新建运行环境」填写 SSH 连接与远端工作目录；测试连接通过后，可在项目档案中绑定，进入真实训练模式。
    </div>

    <div v-else class="grid env-grid">
      <section v-for="e in envs" :key="e.id" class="card env-card" data-testid="env-card" :data-env-id="e.id">
        <div class="env-head">
          <h2>{{ e.name }}</h2>
          <div class="row env-head-actions">
            <span class="tag gray" data-testid="env-kind">{{ e.kind_label || (e.kind === 'test' ? '测试环境' : e.kind === 'breeding' ? '繁衍环境' : e.kind === 'general' ? '通用环境' : '训练环境') }}</span>
            <span class="tag" :class="e.auth_type === 'key' ? 'best' : 'gray'">{{ e.auth_type === 'key' ? '私钥' : '密码' }}</span>
            <span class="tag" :class="statusTagClass(e.last_status)" data-testid="env-status">{{ statusText(e.last_status) }}</span>
            <span class="env-head-sep" aria-hidden="true" />
            <button
              class="icon-btn"
              data-testid="env-edit-btn"
              title="编辑运行环境"
              aria-label="编辑运行环境"
              @click="openEdit(e)"
            >
              <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
                <path
                  fill="currentColor"
                  d="M11.7 1.3a1 1 0 0 1 1.4 0l1.6 1.6a1 1 0 0 1 0 1.4l-8.6 8.6-3.6.9a.5.5 0 0 1-.6-.6l.9-3.6 8.9-8.3Zm-.7 2.4-7.6 7.1-.5 2 2-.5 7.1-7.6-1-1Z"
                />
              </svg>
            </button>
            <button
              class="icon-btn danger"
              data-testid="env-delete-btn"
              title="删除运行环境"
              aria-label="删除运行环境"
              @click="deleteTarget = e"
            >
              <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
                <path
                  fill="currentColor"
                  d="M6.5 2h3a1 1 0 0 1 1 1v1H13a.75.75 0 0 1 0 1.5h-.6l-.6 8.1a1.5 1.5 0 0 1-1.5 1.4H5.7a1.5 1.5 0 0 1-1.5-1.4L3.6 5.5H3a.75.75 0 0 1 0-1.5h2.5V3a1 1 0 0 1 1-1Zm.5 2h2v-.5H7V4Zm-2.2 1.5.6 8h5.2l.6-8H4.8Zm1.7 1.5h1v5h-1v-5Zm2.5 0h1v5h-1v-5Z"
                />
              </svg>
            </button>
          </div>
        </div>
        <div class="env-mono">{{ e.username }}@{{ e.host }}:{{ e.port }}</div>
        <div class="kv env-kv">
          <div><span>认证方式</span><span>{{ e.auth_type === 'key' ? 'SSH 私钥' : 'SSH 密码' }}</span></div>
          <div><span>远端工作目录</span><span>{{ e.remote_root || '—' }}</span></div>
          <div><span>参考工程目录</span><span>{{ e.reference_dir || '—' }}</span></div>
          <div><span>工作目录模式</span><span>{{ workspaceModeLabel(e.workspace_mode) }}</span></div>
          <div><span>复制白名单</span><span>{{ (e.seed_allowlist?.length || 0) ? e.seed_allowlist!.join('、') : '未配置' }}</span></div>
          <div><span>激活命令</span><span>{{ e.activate_cmd || '未配置' }}</span></div>
          <div><span>并发上限</span><span>{{ e.max_parallel ?? '不限制' }}</span></div>
          <div>
            <span>已存主机指纹</span>
            <span :title="e.host_key_fp || ''" data-testid="env-fingerprint">{{ shortFp(e.host_key_fp) }}</span>
          </div>
          <div v-if="e.note"><span>备注</span><span>{{ e.note }}</span></div>
        </div>
        <div class="env-overlay" data-testid="env-overlay">
          <div class="env-overlay-head">
            <span class="env-overlay-title">overlay 依赖</span>
            <span class="tag" :class="overlayTagClass(e)" data-testid="env-overlay-status">{{ overlayStatusText(e) }}</span>
            <span class="env-head-sep" aria-hidden="true" />
            <button
              class="small"
              data-testid="env-overlay-install"
              :disabled="overlayBusyFor(e)"
              @click="onOverlayButton(e)"
            >
              {{ overlayStatus(e) === 'ready' ? (overlayCheckingId === e.id ? '检测中…' : '重新检测') : '检测 / 安装依赖' }}
            </button>
          </div>
          <small class="muted env-overlay-desc">
            overlay 零复制，推荐使用；依赖 fuse-overlayfs，安装需要 sudo。
            <template v-if="isNonOverlayMode(e)">
              当前为 {{ e.workspace_mode === 'copy' ? 'copy' : 'worktree' }}，可安装后切换 overlay。
            </template>
          </small>
          <small v-if="e.overlay?.detail" class="muted env-overlay-detail" data-testid="env-overlay-detail">
            {{ e.overlay.detail }}
          </small>
        </div>
        <div class="env-gpu" data-testid="env-gpu">
          <div class="env-gpu-head">
            <span class="env-gpu-title">GPU 实时利用率</span>
            <button class="small" data-testid="env-gpu-toggle" @click="toggleGpu(e)">
              {{ gpuOpen[e.id] ? '收起' : '查看 GPU' }}
            </button>
            <button
              v-if="gpuOpen[e.id]"
              class="small"
              data-testid="env-gpu-refresh"
              :disabled="gpuLoading[e.id]"
              @click="loadGpu(e)"
            >
              刷新
            </button>
          </div>
          <template v-if="gpuOpen[e.id]">
            <p v-if="gpuLoading[e.id] && !gpuUsage[e.id]" class="muted" data-testid="env-gpu-loading">加载中…</p>
            <p v-else-if="gpuUsage[e.id]?.error" class="env-gpu-error" data-testid="env-gpu-error">{{ gpuUsage[e.id]?.error }}</p>
            <template v-else-if="gpuUsage[e.id]?.ok">
              <div class="env-gpu-summary" data-testid="env-gpu-summary">
                共 {{ gpuUsage[e.id].summary.count }} 张 · 平均利用率 {{ gpuUsage[e.id].summary.avg_utilization ?? '—' }}% · 显存
                {{ fmtMb(gpuUsage[e.id].summary.memory_used_mb) }} / {{ fmtMb(gpuUsage[e.id].summary.memory_total_mb) }}
              </div>
              <div v-for="g in gpuUsage[e.id].gpus" :key="g.index" class="env-gpu-row" data-testid="env-gpu-row">
                <span class="env-gpu-name">GPU {{ g.index }} · {{ g.name }}</span>
                <span class="env-gpu-bar"><i :style="{ width: `${g.utilization_gpu ?? 0}%` }" /></span>
                <span class="env-gpu-val">{{ g.utilization_gpu ?? '—' }}%</span>
                <span class="env-gpu-mem">{{ fmtMb(g.memory_used_mb) }} / {{ fmtMb(g.memory_total_mb) }}</span>
              </div>
              <small class="muted">更新于 {{ fmtTime(gpuUsage[e.id].checked_at) }}（展开时每 30 秒自动刷新）</small>
            </template>
          </template>
        </div>
        <div class="env-last">
          <small>
            最近测试：{{ e.last_check_at ? fmtTime(e.last_check_at) : '未测试' }}
            <template v-if="e.last_status === 'error' && e.last_error">
              · <span class="env-error-inline" :title="e.last_error" data-testid="env-last-error">{{ e.last_error }}</span>
            </template>
            <template v-else-if="e.last_status === 'ok' && e.last_error">
              · <span class="env-error-inline" :title="e.last_error">{{ e.last_error }}</span>
            </template>
          </small>
        </div>
      </section>
    </div>

    <!-- 新建 / 编辑运行环境 -->
    <EnvFormDialog v-model="dialogOpen" :env="editing" @saved="onEnvSaved" @updated="onEnvUpdated" />

    <!-- 删除确认 -->
    <el-dialog
      :model-value="!!deleteTarget"
      title="删除运行环境"
      width="min(440px, 96vw)"
      @update:model-value="(v: boolean) => { if (!v) deleteTarget = null }"
    >
      <p>
        确定删除运行环境「{{ deleteTarget?.name }}」（{{ deleteTarget?.username }}@{{ deleteTarget?.host }}）吗？
        删除后已绑定该环境的项目将退回模拟模式。
      </p>
      <div class="between">
        <button type="button" class="small" @click="deleteTarget = null">取消</button>
        <button type="button" class="small danger" data-testid="env-delete-confirm" :disabled="deleting" @click="removeEnv">
          {{ deleting ? '删除中…' : '确认删除' }}
        </button>
      </div>
    </el-dialog>
    <!-- overlay 依赖检测 / 安装 -->
    <el-dialog
      :model-value="!!overlayTarget"
      title="安装 overlay 依赖"
      width="min(520px, 96vw)"
      :close-on-click-modal="!overlayBusy"
      @update:model-value="(v: boolean) => { if (!v) closeOverlayDialog() }"
    >
      <p>
        overlay 以零复制方式为实验提供参考工程视图，推荐使用。需要安装
        <code>fuse-overlayfs</code>（以及 <code>fuse3</code>），安装命令通过 sudo 执行。
      </p>
      <p class="muted" style="font-size: 12px">
        root 或免密 sudo 可留空；密码仅用于本次安装，不会保存。
      </p>
      <label class="block">
        <span>sudo 密码（可留空）</span>
        <input
          v-model="overlayPassword"
          data-testid="env-overlay-sudo-password"
          type="password"
          autocomplete="new-password"
          placeholder="root 或免密 sudo 可留空"
          :disabled="overlayBusy"
        />
      </label>
      <div v-if="overlayNeedSudo" class="env-overlay-error" data-testid="env-overlay-sudo-required">
        需要 sudo 密码
      </div>
      <div v-if="overlayError" class="env-overlay-error" data-testid="env-overlay-error">{{ overlayError }}</div>
      <pre v-if="overlayOutput" class="env-overlay-output" data-testid="env-overlay-output">{{ overlayOutput }}</pre>
      <small v-if="overlayBusy" class="muted env-overlay-busy">安装可能需要几分钟…</small>
      <div class="between" style="margin-top: 12px">
        <button type="button" class="small" :disabled="overlayBusy" @click="closeOverlayDialog">取消</button>
        <button
          type="button"
          class="small primary"
          data-testid="env-overlay-install-confirm"
          :disabled="overlayBusy"
          @click="runOverlayInstall"
        >
          {{ overlayBusy ? '安装中…' : '开始安装' }}
        </button>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { checkEnvOverlay, deleteTrainingEnv, getTrainingEnvGpu, installEnvOverlay, listTrainingEnvs } from '../api/client'
import type { EnvGpuUsage, TrainingEnv, TrainingEnvOverlay, TrainingEnvOverlayStatus } from '../api/types'
import EnvFormDialog from '../components/EnvFormDialog.vue'
import { errText } from '../utils/format'
import { usePolling, type PollingController } from '../utils/usePolling'

function workspaceModeLabel(mode?: string | null): string {
  const key = (mode || 'auto').toLowerCase()
  if (key === 'overlay') return 'overlay（零复制）'
  if (key === 'worktree') return 'git worktree'
  if (key === 'copy') return '复制代码'
  return 'auto（优先 overlay，否则复制）'
}

const envs = ref<TrainingEnv[]>([])
const loading = ref(false)
const dialogOpen = ref(false)
const editing = ref<TrainingEnv | null>(null)
const deleteTarget = ref<TrainingEnv | null>(null)
const deleting = ref(false)
const overlayTarget = ref<TrainingEnv | null>(null)
const overlayPassword = ref('')
const overlayBusy = ref(false)
const overlayCheckingId = ref<number | null>(null)
const overlayNeedSudo = ref(false)
const overlayError = ref('')
const overlayOutput = ref('')

watch(dialogOpen, (open) => {
  if (!open) editing.value = null
})

function statusTagClass(s: TrainingEnv['last_status']): string {
  if (s === 'ok') return 'run'
  if (s === 'error') return 'fail'
  return 'gray'
}

function statusText(s: TrainingEnv['last_status']): string {
  if (s === 'ok') return '成功'
  if (s === 'error') return '失败'
  return '未测试'
}

const OVERLAY_STATUS_LABELS: Record<TrainingEnvOverlayStatus, string> = {
  unknown: '未检测',
  ready: '已就绪',
  missing: '未安装',
  need_sudo: '需要 sudo',
  unsupported: '不支持',
  error: '异常',
}

function overlayStatus(e: TrainingEnv): TrainingEnvOverlayStatus {
  return e.overlay?.status || 'unknown'
}

function overlayStatusText(e: TrainingEnv): string {
  return OVERLAY_STATUS_LABELS[overlayStatus(e)]
}

function overlayTagClass(e: TrainingEnv): string {
  const s = overlayStatus(e)
  if (s === 'ready') return 'run'
  if (s === 'missing' || s === 'need_sudo') return 'best'
  if (s === 'error') return 'fail'
  return 'gray'
}

function isNonOverlayMode(e: TrainingEnv): boolean {
  return e.workspace_mode === 'copy' || e.workspace_mode === 'worktree'
}

function overlayBusyFor(e: TrainingEnv): boolean {
  return overlayCheckingId.value === e.id || (overlayBusy.value && overlayTarget.value?.id === e.id)
}

function applyOverlay(env: TrainingEnv, overlay: TrainingEnvOverlay): void {
  const idx = envs.value.findIndex((x) => x.id === env.id)
  if (idx >= 0) envs.value[idx] = { ...envs.value[idx], overlay }
  if (overlayTarget.value?.id === env.id) overlayTarget.value = { ...overlayTarget.value, overlay }
}

function fmtTime(s: string | null): string {
  if (!s) return '—'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  return d.toLocaleString('zh-CN', { hour12: false })
}

const gpuOpen = ref<Record<number, boolean>>({})
const gpuUsage = ref<Record<number, EnvGpuUsage>>({})
const gpuLoading = ref<Record<number, boolean>>({})
const gpuPolls = new Map<number, PollingController>()
const GPU_REFRESH_MS = 30000

function fmtMb(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  if (v >= 1024) return `${(v / 1024).toFixed(1)} GB`
  return `${Math.round(v)} MB`
}

async function loadGpu(e: TrainingEnv) {
  if (gpuLoading.value[e.id]) return
  gpuLoading.value = { ...gpuLoading.value, [e.id]: true }
  try {
    const res = await getTrainingEnvGpu(e.id)
    gpuUsage.value = { ...gpuUsage.value, [e.id]: res }
  } catch (err) {
    gpuUsage.value = {
      ...gpuUsage.value,
      [e.id]: {
        env_id: e.id, env_name: e.name, ok: false, error: errText(err),
        checked_at: new Date().toISOString(), gpus: [],
        summary: { count: 0, avg_utilization: null, max_utilization: null, memory_used_mb: null, memory_total_mb: null, memory_used_pct: null },
      },
    }
  } finally {
    gpuLoading.value = { ...gpuLoading.value, [e.id]: false }
  }
}

function stopGpuTimer(id: number) {
  const p = gpuPolls.get(id)
  if (p) {
    p.stop()
    gpuPolls.delete(id)
  }
}

function toggleGpu(e: TrainingEnv) {
  const id = e.id
  if (gpuOpen.value[id]) {
    gpuOpen.value = { ...gpuOpen.value, [id]: false }
    stopGpuTimer(id)
    return
  }
  gpuOpen.value = { ...gpuOpen.value, [id]: true }
  void loadGpu(e)
  stopGpuTimer(id)
  const p = usePolling(
    () => {
      if (gpuOpen.value[id]) void loadGpu(e)
    },
    { interval: GPU_REFRESH_MS, immediate: false },
  )
  gpuPolls.set(id, p)
  p.start()
}

onBeforeUnmount(() => {
  Array.from(gpuPolls.keys()).forEach((k) => stopGpuTimer(k))
})

function shortFp(fp: string | null): string {
  if (!fp) return '未记录'
  if (fp.length <= 26) return fp
  return `${fp.slice(0, 12)}…${fp.slice(-10)}`
}

async function load() {
  loading.value = true
  try {
    const res = await listTrainingEnvs()
    envs.value = Array.isArray(res?.items) ? res.items : []
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editing.value = null
  dialogOpen.value = true
}

function openEdit(e: TrainingEnv) {
  editing.value = e
  dialogOpen.value = true
}

function onEnvSaved(saved: TrainingEnv, created: boolean) {
  ElMessage.success(created ? '运行环境已创建' : '运行环境已更新')
  dialogOpen.value = false
  editing.value = null
  void load()
}

function onEnvUpdated(updated: TrainingEnv) {
  const idx = envs.value.findIndex((x) => x.id === updated.id)
  if (idx >= 0) envs.value[idx] = updated
}

async function removeEnv() {
  const target = deleteTarget.value
  if (!target || deleting.value) return
  deleting.value = true
  try {
    await deleteTrainingEnv(target.id)
    ElMessage.success('运行环境已删除')
    deleteTarget.value = null
    await load()
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    deleting.value = false
  }
}


async function onOverlayButton(e: TrainingEnv) {
  if (overlayStatus(e) === 'ready') {
    overlayCheckingId.value = e.id
    try {
      const res = await checkEnvOverlay(e.id)
      applyOverlay(e, res.overlay)
      ElMessage.success(res.overlay.status === 'ready' ? 'overlay 依赖已就绪' : '已重新检测 overlay 依赖')
    } catch (err) {
      ElMessage.error(errText(err))
    } finally {
      overlayCheckingId.value = null
    }
    return
  }
  overlayTarget.value = e
  overlayPassword.value = ''
  overlayNeedSudo.value = overlayStatus(e) === 'need_sudo'
  overlayError.value = ''
  overlayOutput.value = ''
}

function closeOverlayDialog(): void {
  if (overlayBusy.value) return
  overlayTarget.value = null
  overlayPassword.value = ''
  overlayNeedSudo.value = false
  overlayError.value = ''
  overlayOutput.value = ''
}

async function runOverlayInstall() {
  const target = overlayTarget.value
  if (!target || overlayBusy.value) return
  overlayBusy.value = true
  overlayError.value = ''
  overlayOutput.value = ''
  try {
    const res = await installEnvOverlay(target.id, overlayPassword.value.trim() || undefined)
    applyOverlay(target, res.overlay)
    if (res.need_sudo_password) {
      overlayNeedSudo.value = true
      overlayError.value = res.message || '需要 sudo 密码'
      return
    }
    overlayNeedSudo.value = false
    if (res.ok) {
      ElMessage.success(res.message || 'overlay 依赖已就绪')
      overlayPassword.value = ''
      overlayTarget.value = null
      await load()
    } else {
      overlayError.value = res.message || '安装失败'
      overlayOutput.value = res.output_tail || ''
    }
  } catch (err) {
    overlayError.value = errText(err)
  } finally {
    overlayBusy.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.env-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.env-head .row,
.env-head-actions {
  gap: 8px;
  align-items: center;
}
.env-head-actions {
  justify-content: flex-end;
  flex-wrap: wrap;
}
.env-head-sep {
  width: 1px;
  height: 16px;
  background: #dbe4f0;
  margin: 0 2px;
}
.icon-btn {
  padding: 2px 4px;
  border: none;
  background: transparent;
  color: #9aa7b8;
  line-height: 0;
  border-radius: 4px;
  cursor: pointer;
}
.icon-btn:hover {
  color: #2455cc;
  background: #eef4ff;
}
.icon-btn.danger {
  color: #b0322c;
}
.icon-btn.danger:hover {
  color: #c0392b;
  background: #fdeeee;
}
.env-gpu {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #e4ebf5;
}
.env-gpu-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.env-gpu-title {
  font-size: 12px;
  font-weight: 600;
  color: #36465d;
  margin-right: 2px;
}
.env-gpu-summary {
  margin-top: 6px;
  font-size: 12px;
  color: #36465d;
}
.env-gpu-error {
  margin: 6px 0 0;
  color: #b0322c;
  font-size: 12px;
}
.env-gpu-row {
  display: grid;
  grid-template-columns: 1fr 90px 46px auto;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
  font-size: 12px;
}
.env-gpu-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.env-gpu-bar {
  display: block;
  height: 6px;
  border-radius: 3px;
  background: #e8eef7;
  overflow: hidden;
}
.env-gpu-bar i {
  display: block;
  height: 100%;
  background: #3b82f6;
}
.env-gpu-val {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.env-gpu-mem {
  color: #6b7a90;
  font-variant-numeric: tabular-nums;
}
.env-overlay {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #e4ebf5;
}
.env-overlay-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.env-overlay-title {
  font-size: 12px;
  font-weight: 600;
  color: #36465d;
  margin-right: 2px;
}
.env-overlay-desc,
.env-overlay-detail {
  display: block;
  margin-top: 4px;
  line-height: 1.5;
}
.env-overlay-error {
  margin-top: 8px;
  color: #b0322c;
  font-size: 12px;
}
.env-overlay-output {
  margin: 8px 0 0;
  max-height: 140px;
  overflow: auto;
  padding: 8px;
  background: #f6f8fc;
  border-radius: 6px;
  font-size: 11px;
  white-space: pre-wrap;
  word-break: break-all;
}
.env-overlay-busy {
  display: block;
  margin-top: 8px;
}
</style>
