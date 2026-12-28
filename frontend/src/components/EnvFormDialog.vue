<template>
  <el-dialog
    :model-value="modelValue"
    :title="editEnv ? '编辑运行环境' : '新建运行环境'"
    width="min(760px, 96vw)"
    :close-on-click-modal="false"
    @update:model-value="onVisible"
  >
    <form autocomplete="off" novalidate @submit.prevent="save">
      <div class="form-grid">
        <label>
          名称 <em class="env-req">必填</em>
          <input v-model.trim="form.name" data-testid="env-name-input" placeholder="例如 训练机 A（4090×2）" />
        </label>
        <label>
          <span>环境类型</span>
          <select v-model="form.kind" data-testid="env-kind-select">
            <option value="training">训练环境（跑训练）</option>
            <option value="test">测试环境（跑评估 / 测试集）</option>
            <option value="breeding">繁衍环境（跑数据繁衍）</option>
            <option value="general">通用环境（项目可多选绑定，协调者可通过它读写文件 / 执行命令）</option>
          </select>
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
            :placeholder="editEnv ? (editEnv.has_password ? '留空则保持原密码不变' : '请填写密码') : '请输入 SSH 密码'"
          />
          <small v-if="editEnv" class="env-hint" data-testid="env-cred-hint">留空则保持原密码不变；填写新密码将覆盖原值。</small>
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
            :placeholder="editEnv ? (editEnv.has_private_key ? '留空则保持原私钥不变' : '请粘贴私钥内容') : '-----BEGIN OPENSSH PRIVATE KEY-----'"
          />
          <small v-if="editEnv" class="env-hint" data-testid="env-cred-hint">留空则保持原私钥不变；粘贴新私钥将覆盖原值。</small>
        </label>
        <label>
          私钥口令（可选）
          <input
            v-model="form.passphrase"
            data-testid="env-passphrase-input"
            type="password"
            autocomplete="new-password"
            :placeholder="editEnv ? '留空则保持原口令不变' : '私钥无口令可留空'"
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
          <option value="auto">auto · 优先 overlay，不可用时复制（copy）</option>
          <option value="overlay">overlay · 零复制，参考工程只读，改动写入实验目录</option>
          <option value="worktree">git worktree · 参考工程需为 Git 仓库，每个实验独立工作树</option>
          <option value="copy">copy · 复制轻量代码（单文件 128 KB / 300 个文件 / 6 MB 上限）</option>
        </select>
        <small class="env-hint">
          auto 会按 overlay → copy 顺序自动选择（overlay 不可用时复制参考工程当前工作树文件，包含未提交改动）；仅显式选择 git worktree 时才使用 git worktree。显式选择时失败会直接报错，不会静默降级。
        </small>
      </label>
      <label>
        复制白名单（可选，每行一个）
        <textarea
          v-model="form.seed_allowlist"
          rows="3"
          data-testid="env-seed-allowlist-input"
          placeholder="例如：data/dict.bin&#10;assets/*.json"
        />
        <small class="env-hint">
          copy 模式专用：匹配的文件即使超过单文件大小/总量限制、或属于被跳过的类型，也会强制复制；
          白名单只影响 copy，overlay / worktree 本身包含完整工程；auto 回退到 copy 时也按白名单强制复制。请只列出脚本运行必需的大文件。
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
        <label>
          数据目录校验超时（秒/目录，可选）
          <input
            v-model.number="form.manifest_timeout_seconds"
            data-testid="env-manifest-timeout-input"
            type="number"
            min="1"
            max="120"
            step="1"
            placeholder="留空 = 默认 3 秒"
          />
          <small class="env-hint">训练数据目录指纹校验时每个目录的时间预算；目录大或机器/网络慢可调大，默认 3 秒。</small>
        </label>
      </div>

      <p v-if="formError" class="failure-box" role="alert" data-testid="env-form-error">{{ formError }}</p>

      <div class="between" style="margin-top: 12px">
        <small class="muted">平台直连远端主机（无跳板机）；凭据加密保存、不会回显。</small>
        <div class="row">
          <small v-if="!editEnv" class="muted" data-testid="env-test-hint">保存后可测试连接</small>
          <button
            type="button"
            class="small"
            data-testid="env-test-btn"
            :disabled="!editEnv || saving || testing"
            :title="!editEnv ? '保存后可测试连接' : '保存当前表单配置并测试连接'"
            @click="testFromDialog"
          >
            {{ testing ? '测试中…' : '测试连接' }}
          </button>
          <button type="button" class="small" data-testid="env-cancel-btn" @click="closeDialog">取消</button>
          <button type="submit" class="small" data-testid="env-save-btn" :disabled="saving || testing">
            {{ saving ? '保存中…' : editEnv ? '保存修改' : '创建' }}
          </button>
        </div>
      </div>
    </form>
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
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { createTrainingEnv, testTrainingEnv, updateTrainingEnv } from '../api/client'
import type { EnvKind, TrainingEnv, TrainingEnvInput, TrainingEnvProbe, TrainingEnvWorkspaceMode } from '../api/types'
import { errText } from '../utils/format'

interface EnvForm {
  name: string
  kind: 'training' | 'test' | 'breeding' | 'general'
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
  manifest_timeout_seconds: number | string
  workspace_mode: TrainingEnvWorkspaceMode
  seed_allowlist: string
  note: string
}

interface TestResultView {
  envName: string
  ok: boolean
  message: string
  fingerprint?: string
  probe?: TrainingEnvProbe
}

const props = defineProps<{
  modelValue: boolean
  /** 传入运行的运行环境表示编辑；为空表示新建 */
  env?: TrainingEnv | null
  /** 新建时预选的环境类型，由父组件按入口（训练 / 测试 / 繁衍 / 通用）传入 */
  defaultKind?: EnvKind
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  /** 新建或保存成功；created 为 true 表示新建。弹窗已自行关闭，成功提示由父组件负责 */
  (e: 'saved', env: TrainingEnv, created: boolean): void
  /** 编辑态下「测试连接」前保存配置后，返回更新后的环境 */
  (e: 'updated', env: TrainingEnv): void
}>()

function emptyForm(kind: EnvKind = 'training'): EnvForm {
  return {
    name: '',
    kind,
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
    manifest_timeout_seconds: '',
    workspace_mode: 'auto',
    seed_allowlist: '',
    note: '',
  }
}

function formFromEnv(e: TrainingEnv): EnvForm {
  return {
    name: e.name || '',
    kind: (e.kind || 'training') as 'training' | 'test' | 'breeding' | 'general',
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
    manifest_timeout_seconds: e.manifest_timeout_seconds ?? '',
    workspace_mode: (e.workspace_mode || 'auto') as TrainingEnvWorkspaceMode,
    seed_allowlist: (e.seed_allowlist || []).join('\n'),
    note: e.note || '',
  }
}

const editEnv = ref<TrainingEnv | null>(null)
const saving = ref(false)
const formError = ref('')
const form = ref<EnvForm>(emptyForm())
const testing = ref(false)
const testResult = ref<TestResultView | null>(null)

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    formError.value = ''
    testResult.value = null
    editEnv.value = props.env || null
    form.value = props.env ? formFromEnv(props.env) : emptyForm(props.defaultKind || 'training')
  },
  { immediate: true },
)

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

function onVisible(v: boolean) {
  if (!v) closeDialog()
}

function closeDialog() {
  if (saving.value || testing.value) return
  formError.value = ''
  emit('update:modelValue', false)
}

function buildPayload(): TrainingEnvInput | null {
  formError.value = ''
  const f = form.value
  const edit = editEnv.value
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
  let manifestTimeout: number | null = null
  if (
    f.manifest_timeout_seconds !== '' &&
    f.manifest_timeout_seconds !== null &&
    f.manifest_timeout_seconds !== undefined
  ) {
    const t = Number(f.manifest_timeout_seconds)
    if (!Number.isFinite(t) || t < 1 || t > 120) {
      formError.value = '数据目录校验超时需在 1–120 秒之间'
      return null
    }
    manifestTimeout = t
  }

  const payload: TrainingEnvInput = {
    name: f.name.trim(),
    kind: f.kind,
    host: f.host.trim(),
    port,
    username: f.username.trim(),
    auth_type: f.auth_type,
    remote_root: f.remote_root.trim(),
    reference_dir: f.reference_dir.trim(),
    activate_cmd: f.activate_cmd.trim() || null,
    max_parallel: maxParallel,
    manifest_timeout_seconds: manifestTimeout,
    workspace_mode: f.workspace_mode || 'auto',
    seed_allowlist: f.seed_allowlist
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean),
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
  const edit = editEnv.value
  saving.value = true
  try {
    const saved = edit ? await updateTrainingEnv(edit.id, payload) : await createTrainingEnv(payload)
    formError.value = ''
    emit('saved', saved, !edit)
    emit('update:modelValue', false)
  } catch (e) {
    formError.value = errText(e)
  } finally {
    saving.value = false
  }
}

async function testFromDialog() {
  const edit = editEnv.value
  if (!edit || testing.value || saving.value) return
  const payload = buildPayload()
  if (!payload) return
  testing.value = true
  try {
    // 先保存当前表单配置，确保测试的是用户在表单中看到的配置
    try {
      const saved = await updateTrainingEnv(edit.id, payload)
      if (saved) {
        editEnv.value = saved
        emit('updated', saved)
      }
    } catch (e) {
      formError.value = errText(e)
      return
    }
    try {
      const res = await testTrainingEnv(edit.id)
      if (res?.env) {
        editEnv.value = res.env
        emit('updated', res.env)
      } else if (editEnv.value) {
        editEnv.value = {
          ...editEnv.value,
          last_status: res?.ok ? 'ok' : 'error',
          last_error: res?.ok ? null : res?.message || '连接测试失败',
          last_check_at: new Date().toISOString(),
        }
        emit('updated', editEnv.value)
      }
      testResult.value = {
        envName: res?.env?.name || editEnv.value?.name || edit.name,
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
</script>
