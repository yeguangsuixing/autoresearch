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

    <div v-else class="grid">
      <section v-for="e in envs" :key="e.id" class="card env-card" data-testid="env-card" :data-env-id="e.id">
        <div class="env-head">
          <h2>{{ e.name }}</h2>
          <div class="row env-head-actions">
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
          <div><span>激活命令</span><span>{{ e.activate_cmd || '未配置' }}</span></div>
          <div><span>并发上限</span><span>{{ e.max_parallel ?? '不限制' }}</span></div>
          <div>
            <span>已存主机指纹</span>
            <span :title="e.host_key_fp || ''" data-testid="env-fingerprint">{{ shortFp(e.host_key_fp) }}</span>
          </div>
          <div v-if="e.note"><span>备注</span><span>{{ e.note }}</span></div>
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
    <el-dialog
      :model-value="dialogOpen"
      :title="editing ? '编辑运行环境' : '新建运行环境'"
      width="min(760px, 96vw)"
      :close-on-click-modal="false"
      @update:model-value="(v: boolean) => { if (!v) closeDialog() }"
    >
      <form autocomplete="off" novalidate @submit.prevent="save">
        <div class="form-grid">
          <label>
            名称 <em class="env-req">必填</em>
            <input v-model.trim="form.name" data-testid="env-name-input" placeholder="例如 训练机 A（4090×2）" />
          </label>
          <label>
            主机 host <em class="env-req">必填</em>
            <input v-model.trim="form.host" data-testid="env-host-input" placeholder="例如 192.168.1.20 或 train.example.com" />
          </label>
          <label>
            端口
            <input v-model.number="form.port" data-testid="env-port-input" type="number" min="1" max="65535" step="1" />
          </label>
          <label>
            用户名 <em class="env-req">必填</em>
            <input v-model.trim="form.username" data-testid="env-username-input" placeholder="例如 train" />
          </label>
        </div>

        <div class="env-field">
          <span>认证方式</span>
          <div class="env-radio-row">
            <label><input v-model="form.auth_type" data-testid="env-auth-password" type="radio" value="password" /> 密码</label>
            <label><input v-model="form.auth_type" data-testid="env-auth-key" type="radio" value="key" /> 私钥</label>
          </div>
        </div>

        <template v-if="form.auth_type === 'password'">
          <label>
            SSH 密码
            <input
              v-model="form.password"
              data-testid="env-password-input"
              type="password"
              autocomplete="new-password"
              :placeholder="editing ? (editing.has_password ? '留空则保持原密码不变' : '请填写密码') : '请输入 SSH 密码'"
            />
            <small v-if="editing" class="env-hint" data-testid="env-cred-hint">留空则保持原密码不变；填写新密码将覆盖原值。</small>
          </label>
        </template>
        <template v-else>
          <label>
            私钥（PEM / OpenSSH 私钥内容）
            <textarea
              v-model="form.private_key"
              class="env-key-input"
              data-testid="env-private-key-input"
              rows="5"
              spellcheck="false"
              autocomplete="off"
              :placeholder="editing ? (editing.has_private_key ? '留空则保持原私钥不变' : '请粘贴私钥内容') : '-----BEGIN OPENSSH PRIVATE KEY-----'"
            />
            <small v-if="editing" class="env-hint" data-testid="env-cred-hint">留空则保持原私钥不变；粘贴新私钥将覆盖原值。</small>
          </label>
          <label>
            私钥口令（可选）
            <input
              v-model="form.passphrase"
              data-testid="env-passphrase-input"
              type="password"
              autocomplete="new-password"
              :placeholder="editing ? '留空则保持原口令不变' : '私钥无口令可留空'"
            />
          </label>
        </template>

        <div class="form-grid">
          <label>
            远端工作根目录 <em class="env-req">必填</em>
            <input v-model.trim="form.remote_root" data-testid="env-remote-root-input" placeholder="/tmp/orbit" />
            <small class="env-hint">平台在该目录下为每个实验创建独立工作目录。</small>
          </label>
          <label>
            参考训练工程目录 <em class="env-req">必填</em>
            <input v-model.trim="form.reference_dir" data-testid="env-reference-dir-input" placeholder="例如 /home/train/project" />
            <small class="env-hint">该机器上训练工程的固定路径，仅作只读参考。</small>
          </label>
        </div>
        <label>
          实验工作目录模式
          <select v-model="form.workspace_mode" data-testid="env-workspace-mode-select">
            <option value="auto">auto · 优先 overlay，其次 git worktree，最后复制</option>
            <option value="overlay">overlay · 零复制，参考工程只读，改动写入实验目录</option>
            <option value="worktree">git worktree · 参考工程需为 Git 仓库，每个实验独立工作树</option>
            <option value="copy">copy · 复制轻量代码（单文件 128 KB / 300 个文件 / 6 MB 上限）</option>
          </select>
          <small class="env-hint">
            auto 会按 overlay → worktree → copy 顺序自动选择；显式选择时失败会直接报错，不会静默降级。
          </small>
        </label>


        <label>
          环境激活命令（可选）
          <input
            v-model.trim="form.activate_cmd"
            class="env-mono-input"
            data-testid="env-activate-cmd-input"
            placeholder="source ~/miniconda3/etc/profile.d/conda.sh && conda activate train"
          />
          <small class="env-hint">每次远程执行训练命令前先执行，用于激活 conda / venv 等环境。</small>
        </label>

        <div class="form-grid">
          <label>
            并发上限（可选）
            <input v-model.number="form.max_parallel" data-testid="env-max-parallel-input" type="number" min="1" step="1" placeholder="留空 = 不限制" />
            <small class="env-hint">该机器同时运行的实验数上限；留空表示不限制，可由 Agent 调整。</small>
          </label>
          <label>
            备注（可选）
            <input v-model.trim="form.note" data-testid="env-note-input" placeholder="例如 仅夜间可用 / 双卡 4090" />
          </label>
        </div>

        <p v-if="formError" class="failure-box" role="alert" data-testid="env-form-error">{{ formError }}</p>

        <div class="between" style="margin-top: 12px">
          <small class="muted">平台直连远端主机（无跳板机）；凭据加密保存、不会回显。</small>
          <div class="row">
            <small v-if="!editing" class="muted" data-testid="env-test-hint">保存后可测试连接</small>
            <button
              type="button"
              class="small"
              data-testid="env-test-btn"
              :disabled="!editing || saving || testing"
              :title="!editing ? '保存后可测试连接' : '保存当前表单配置并测试连接'"
              @click="testFromDialog"
            >
              {{ testing ? '测试中…' : '测试连接' }}
            </button>
            <button type="button" class="small" data-testid="env-cancel-btn" @click="closeDialog">取消</button>
            <button type="submit" class="small" data-testid="env-save-btn" :disabled="saving || testing">
              {{ saving ? '保存中…' : editing ? '保存修改' : '创建' }}
            </button>
          </div>
        </div>
      </form>
    </el-dialog>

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

    <!-- 测试连接结果 -->
    <el-dialog
      :model-value="!!testResult"
      title="测试连接结果"
      width="min(620px, 96vw)"
      @update:model-value="(v: boolean) => { if (!v) testResult = null }"
    >
      <template v-if="testResult">
        <div data-testid="env-test-result">
          <p class="env-result-banner" :class="testResult.ok ? 'ok' : 'fail'" data-testid="env-test-result-status">
            {{ testResult.ok ? '连接成功' : '连接失败' }} · {{ testResult.envName }}
          </p>
          <p class="env-result-msg" data-testid="env-test-result-message">{{ testResult.message }}</p>
          <div v-if="testResult.probe" class="kv" data-testid="env-test-result-probe">
            <div><span>主机名</span><span>{{ probeVal(testResult.probe.hostname) }}</span></div>
            <div><span>系统</span><span>{{ probeVal(testResult.probe.os) }}</span></div>
            <div><span>Python</span><span>{{ probeVal(testResult.probe.python) }}</span></div>
            <div><span>GPU</span><span>{{ probeGpus(testResult.probe.gpus) }}</span></div>
            <div><span>磁盘可用</span><span>{{ probeVal(testResult.probe.disk_free) }}</span></div>
            <div>
              <span>远端目录可写</span>
              <span :class="boolClass(testResult.probe.remote_root_writable)" data-testid="env-probe-root-writable">{{ boolText(testResult.probe.remote_root_writable) }}</span>
            </div>
            <div>
              <span>参考目录存在</span>
              <span :class="boolClass(testResult.probe.reference_dir_exists)" data-testid="env-probe-ref-exists">{{ boolText(testResult.probe.reference_dir_exists) }}</span>
            </div>
            <div>
              <span>激活命令可用</span>
              <span :class="boolClass(testResult.probe.activate_ok)" data-testid="env-probe-activate">{{ boolText(testResult.probe.activate_ok) }}</span>
            </div>
            <div v-if="testResult.probe.activate_error">
              <span>激活错误</span><span class="env-probe-bad">{{ testResult.probe.activate_error }}</span>
            </div>
            <div>
              <span>主机指纹</span>
              <span data-testid="env-probe-fingerprint">{{ testResult.probe.fingerprint || testResult.fingerprint || '未返回' }}</span>
            </div>
          </div>
          <p v-else class="muted">未获取到远端探测详情。</p>
        </div>
        <div class="between">
          <small class="muted">测试结果已记录到该运行环境的最近状态。</small>
          <button type="button" class="small" data-testid="env-test-result-close" @click="testResult = null">关闭</button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import {
  createTrainingEnv,
  deleteTrainingEnv,
  listTrainingEnvs,
  testTrainingEnv,
  updateTrainingEnv,
} from '../api/client'
import type { TrainingEnv, TrainingEnvInput, TrainingEnvProbe, TrainingEnvWorkspaceMode } from '../api/types'
import { errText } from '../utils/format'

interface EnvForm {
  name: string
  host: string
  port: number | string
  username: string
  auth_type: TrainingEnv['auth_type']
  password: string
  private_key: string
  passphrase: string
  remote_root: string
  reference_dir: string
  activate_cmd: string
  max_parallel: number | string
  workspace_mode: TrainingEnvWorkspaceMode
  note: string
}

interface TestResultView {
  envName: string
  ok: boolean
  message: string
  fingerprint?: string
  probe?: TrainingEnvProbe
}

function workspaceModeLabel(mode?: string | null): string {
  const key = (mode || 'auto').toLowerCase()
  if (key === 'overlay') return 'overlay（零复制）'
  if (key === 'worktree') return 'git worktree'
  if (key === 'copy') return '复制代码'
  return 'auto（自动选择）'
}

function emptyForm(): EnvForm {
  return {
    name: '',
    host: '',
    port: 22,
    username: '',
    auth_type: 'password',
    password: '',
    private_key: '',
    passphrase: '',
    remote_root: '/tmp/orbit',
    reference_dir: '',
    activate_cmd: '',
    max_parallel: '',
    workspace_mode: 'auto',
    note: '',
  }
}

const envs = ref<TrainingEnv[]>([])
const loading = ref(false)
const dialogOpen = ref(false)
const editing = ref<TrainingEnv | null>(null)
const saving = ref(false)
const formError = ref('')
const form = ref<EnvForm>(emptyForm())
const testing = ref(false)
const deleteTarget = ref<TrainingEnv | null>(null)
const deleting = ref(false)
const testResult = ref<TestResultView | null>(null)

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

function fmtTime(s: string | null): string {
  if (!s) return '—'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  return d.toLocaleString('zh-CN', { hour12: false })
}

function shortFp(fp: string | null): string {
  if (!fp) return '未记录'
  if (fp.length <= 26) return fp
  return `${fp.slice(0, 12)}…${fp.slice(-10)}`
}

function probeVal(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  return String(v)
}

function probeGpus(gpus: string[] | undefined): string {
  if (!gpus || !gpus.length) return '未检测到'
  return gpus.join('；')
}

function boolText(v: boolean | undefined): string {
  if (v === true) return '是'
  if (v === false) return '否'
  return '—'
}

function boolClass(v: boolean | undefined): string {
  if (v === true) return 'env-probe-ok'
  if (v === false) return 'env-probe-bad'
  return ''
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
  formError.value = ''
  form.value = emptyForm()
  dialogOpen.value = true
}

function openEdit(e: TrainingEnv) {
  editing.value = e
  formError.value = ''
  form.value = {
    name: e.name || '',
    host: e.host || '',
    port: e.port ?? 22,
    username: e.username || '',
    auth_type: e.auth_type === 'key' ? 'key' : 'password',
    password: '',
    private_key: '',
    passphrase: '',
    remote_root: e.remote_root || '/tmp/orbit',
    reference_dir: e.reference_dir || '',
    activate_cmd: e.activate_cmd || '',
    max_parallel: e.max_parallel ?? '',
    workspace_mode: (e.workspace_mode || 'auto') as TrainingEnvWorkspaceMode,
    note: e.note || '',
  }
  dialogOpen.value = true
}

function closeDialog() {
  if (saving.value || testing.value) return
  dialogOpen.value = false
  editing.value = null
  formError.value = ''
}

function buildPayload(): TrainingEnvInput | null {
  formError.value = ''
  const f = form.value
  const edit = editing.value
  if (!f.name.trim()) {
    formError.value = '请填写环境名称'
    return null
  }
  if (!f.host.trim()) {
    formError.value = '请填写 SSH 主机地址'
    return null
  }
  const port = Number(f.port)
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    formError.value = '端口需为 1–65535 之间的整数'
    return null
  }
  if (!f.username.trim()) {
    formError.value = '请填写 SSH 用户名'
    return null
  }
  if (f.auth_type === 'password') {
    if (!f.password && !(edit && edit.has_password)) {
      formError.value = '请填写 SSH 密码'
      return null
    }
  } else if (!f.private_key && !(edit && edit.has_private_key)) {
    formError.value = '请粘贴 SSH 私钥'
    return null
  }
  if (!f.remote_root.trim()) {
    formError.value = '请填写远端工作根目录'
    return null
  }
  if (!f.reference_dir.trim()) {
    formError.value = '请填写参考训练工程目录'
    return null
  }
  let maxParallel: number | null = null
  if (f.max_parallel !== '' && f.max_parallel !== null && f.max_parallel !== undefined) {
    const n = Number(f.max_parallel)
    if (!Number.isInteger(n) || n < 1) {
      formError.value = '并发上限需为正整数，或留空表示不限制'
      return null
    }
    maxParallel = n
  }

  const payload: TrainingEnvInput = {
    name: f.name.trim(),
    host: f.host.trim(),
    port,
    username: f.username.trim(),
    auth_type: f.auth_type,
    remote_root: f.remote_root.trim(),
    reference_dir: f.reference_dir.trim(),
    activate_cmd: f.activate_cmd.trim() || null,
    max_parallel: maxParallel,
    workspace_mode: f.workspace_mode || 'auto',
    note: f.note.trim() || null,
  }
  if (f.auth_type === 'password') {
    if (f.password) payload.password = f.password
  } else {
    if (f.private_key) payload.private_key = f.private_key
    if (f.passphrase) payload.passphrase = f.passphrase
  }
  return payload
}

async function save() {
  if (saving.value || testing.value) return
  const payload = buildPayload()
  if (!payload) return
  const edit = editing.value
  saving.value = true
  try {
    if (edit) await updateTrainingEnv(edit.id, payload)
    else await createTrainingEnv(payload)
    ElMessage.success(edit ? '运行环境已更新' : '运行环境已创建')
    dialogOpen.value = false
    editing.value = null
    await load()
  } catch (e) {
    formError.value = errText(e)
  } finally {
    saving.value = false
  }
}

async function testFromDialog() {
  const edit = editing.value
  if (!edit || testing.value || saving.value) return
  const payload = buildPayload()
  if (!payload) return
  testing.value = true
  try {
    // 先保存当前表单配置，确保测试的是用户在表单中看到的配置
    try {
      const saved = await updateTrainingEnv(edit.id, payload)
      if (saved) {
        editing.value = saved
        const idx = envs.value.findIndex((x) => x.id === edit.id)
        if (idx >= 0) envs.value[idx] = saved
      }
    } catch (e) {
      formError.value = errText(e)
      return
    }
    try {
      const res = await testTrainingEnv(edit.id)
      const idx = envs.value.findIndex((x) => x.id === edit.id)
      if (res?.env) {
        if (idx >= 0) envs.value[idx] = res.env
        editing.value = res.env
      } else if (idx >= 0) {
        envs.value[idx] = {
          ...envs.value[idx],
          last_status: res?.ok ? 'ok' : 'error',
          last_error: res?.ok ? null : res?.message || '连接测试失败',
          last_check_at: new Date().toISOString(),
        }
      }
      testResult.value = {
        envName: res?.env?.name || editing.value?.name || edit.name,
        ok: !!res?.ok,
        message: res?.message || (res?.ok ? '连接成功' : '连接失败'),
        fingerprint: res?.fingerprint,
        probe: res?.probe,
      }
    } catch (err) {
      testResult.value = { envName: edit.name, ok: false, message: errText(err) }
    }
  } finally {
    testing.value = false
  }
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
</style>
