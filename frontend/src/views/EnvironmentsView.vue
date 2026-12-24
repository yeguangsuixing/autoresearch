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
            <span class="tag gray" data-testid="env-kind">{{ e.kind_label || (e.kind === 'test' ? '测试环境' : e.kind === 'breeding' ? '繁衍环境' : '训练环境') }}</span>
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
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { deleteTrainingEnv, listTrainingEnvs } from '../api/client'
import type { TrainingEnv } from '../api/types'
import EnvFormDialog from '../components/EnvFormDialog.vue'
import { errText } from '../utils/format'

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
