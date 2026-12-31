<template>
  <div>
    <h1>账号管理 <span class="tag gray">{{ auth.user?.is_platform_admin ? '平台管理员' : '企业管理员' }}</span></h1>
    <p v-if="error" class="failure-box" role="alert" data-testid="admin-error">{{ error }}</p>

    <section v-if="auth.user?.is_platform_admin" class="panel">
      <div class="between">
        <h2 style="margin: 0">企业账号</h2>
        <span class="tag gray">共 {{ firms.length }} 家企业</span>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table>
          <thead><tr><th>企业名称</th><th>成员数</th><th>项目数</th><th>企业管理员</th><th>存储占用</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="f in firms" :key="f.id" :data-testid="'firm-row-' + f.id">
              <td>{{ f.name }}</td>
              <td>{{ f.member_count }}</td>
              <td>{{ f.project_count }}</td>
              <td>{{ f.admin_name }} <small>{{ f.admin_email }}</small></td>
              <td>{{ f.used_gb }} GB</td>
              <td>
                <button class="small" :data-testid="'firm-rename-' + f.id" @click="openFirmRename(f)">改名</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="row" style="margin-top: 12px">
        <button class="small primary" data-testid="open-create-firm" @click="openFirmDialog">＋ 新建企业与管理员</button>
      </div>
    </section>

    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">用户与成员</h2>
        <span class="tag gray">{{ users.length }} 个账号</span>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table>
          <thead><tr><th>姓名</th><th>邮箱</th><th>企业</th><th>角色</th><th>状态</th><th>最近登录</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="u in users" :key="u.id" :data-testid="'user-row-' + u.id">
              <td>{{ u.name }}</td>
              <td>{{ u.email }}</td>
              <td>{{ u.firm_name }}</td>
              <td>
                <span :data-testid="'user-role-text-' + u.id">{{ roleText(u.role) }}</span>
                <button
                  v-if="canChangeRole(u)"
                  type="button"
                  class="link small"
                  style="margin-left: 6px"
                  :data-testid="'user-role-edit-' + u.id"
                  @click="openRoleDialog(u)"
                >改角色</button>
              </td>
              <td>
                <span class="tag" :class="u.is_active ? 'run' : 'gray'">{{ u.is_active ? '正常' : '停用' }}</span>
                <span v-if="u.locked" class="tag fail" :data-testid="'user-locked-' + u.id" :title="'锁定至 ' + u.locked_until">已锁定</span>
                <span v-if="u.must_change_password" class="tag gray" :data-testid="'user-must-change-' + u.id">待改密</span>
              </td>
              <td><span class="muted small" :data-testid="'user-last-login-' + u.id">{{ u.last_login_at || '—' }}</span></td>
              <td>
                <div class="row" style="gap: 6px; flex-wrap: wrap">
                  <template v-if="canManage(u)">
                    <button class="small" :data-testid="'reset-pwd-' + u.id" @click="openReset(u)">重置密码</button>
                    <button class="small" :data-testid="'reset-code-' + u.id" @click="openResetCode(u)">生成重置码</button>
                    <button
                      class="small"
                      :class="{ danger: u.is_active }"
                      :data-testid="'toggle-user-' + u.id"
                      @click="openToggle(u)"
                    >{{ u.is_active ? '停用' : '启用' }}</button>
                    <button
                      class="small danger"
                      :data-testid="'delete-user-' + u.id"
                      @click="openDelete(u)"
                    >删除</button>
                    <button
                      class="small"
                      :data-testid="'revoke-sessions-' + u.id"
                      @click="openRevoke(u)"
                    >吊销会话</button>
                  </template>
                  <small v-else-if="u.id === auth.user?.id" class="muted">当前账号</small>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="row" style="margin-top: 12px">
        <button class="small primary" data-testid="open-create-user" @click="openUserDialog">{{ auth.user?.is_platform_admin ? '＋ 新建用户' : '＋ 邀请企业成员' }}</button>
      </div>
    </section>

    <el-dialog v-model="firmOpen" title="新建企业与管理员" width="min(520px, 96vw)" data-testid="firm-create-dialog">
      <form @submit.prevent="createFirm">
        <div class="form-grid">
          <label>企业名称<input v-model.trim="firmForm.name" data-testid="firm-name" placeholder="例如 未来声学" /></label>
          <label>管理员姓名<input v-model.trim="firmForm.admin_name" data-testid="firm-admin-name" placeholder="例如 王五" /></label>
          <label>管理员邮箱<input v-model.trim="firmForm.admin_email" data-testid="firm-admin-email" placeholder="admin@example.com" /></label>
          <label>初始密码<input v-model.trim="firmForm.password" placeholder="默认 orbit123" /></label>
        </div>
        <p v-if="firmError" class="failure-box" role="alert" data-testid="firm-create-error">{{ firmError }}</p>
        <div class="row" style="justify-content: flex-end; margin-top: 12px">
          <button type="button" class="small" data-testid="firm-create-cancel" @click="firmOpen = false">取消</button>
          <button type="submit" class="small primary" data-testid="create-firm">创建企业和管理员</button>
        </div>
      </form>
    </el-dialog>

    <el-dialog v-model="userOpen" :title="auth.user?.is_platform_admin ? '新建用户' : '邀请企业成员'" width="min(520px, 96vw)" data-testid="user-create-dialog">
      <form @submit.prevent="createUser">
        <div class="form-grid">
          <label>姓名<input v-model.trim="userForm.name" data-testid="user-name" placeholder="例如 新成员" /></label>
          <label>邮箱<input v-model.trim="userForm.email" data-testid="user-email" placeholder="member@example.com" /></label>
          <label v-if="auth.user?.is_platform_admin">
            所属企业
            <select v-model.number="userForm.firm_id" data-testid="user-firm">
              <option :value="undefined">请选择</option>
              <option v-for="f in firms" :key="f.id" :value="f.id">{{ f.name }}</option>
            </select>
          </label>
          <label v-if="auth.user?.is_platform_admin">
            角色
            <select v-model="userForm.role" data-testid="user-role">
              <option value="member">成员</option>
              <option value="firm_admin">企业管理员</option>
            </select>
          </label>
          <label>初始密码<input v-model.trim="userForm.password" placeholder="默认 orbit123" /></label>
        </div>
        <p v-if="userError" class="failure-box" role="alert" data-testid="user-create-error">{{ userError }}</p>
        <div class="row" style="justify-content: flex-end; margin-top: 12px">
          <button type="button" class="small" data-testid="user-create-cancel" @click="userOpen = false">取消</button>
          <button type="submit" class="small primary" data-testid="create-user">{{ auth.user?.is_platform_admin ? '创建用户' : '新增成员' }}</button>
        </div>
      </form>
    </el-dialog>

    <el-dialog v-model="roleOpen" title="修改角色" width="min(420px, 96vw)" data-testid="role-edit-dialog">
      <p style="margin-top: 0">为「<b>{{ roleTarget?.name }}</b>」<small class="muted">{{ roleTarget?.email }}</small> 设置角色。</p>
      <label style="display: block">
        角色
        <select v-model="roleDraft" data-testid="role-edit-select" style="margin-top: 6px; width: 100%">
          <option value="member">成员</option>
          <option value="firm_admin">企业管理员</option>
        </select>
      </label>
      <p v-if="roleError" class="failure-box" role="alert" data-testid="role-edit-error" style="margin-top: 8px">{{ roleError }}</p>
      <div class="row" style="justify-content: flex-end; margin-top: 12px">
        <button type="button" class="small" data-testid="role-edit-cancel" :disabled="roleSaving" @click="roleOpen = false">取消</button>
        <button type="button" class="small primary" data-testid="role-edit-save" :disabled="roleSaving" @click="submitRole">{{ roleSaving ? '保存中…' : '保存' }}</button>
      </div>
    </el-dialog>

    <el-dialog v-model="resetOpen" title="重置密码" width="min(480px, 94vw)">
      <p style="margin-top: 0">为「<b>{{ resetTarget?.name }}</b>」设置密码。留空将生成一次性临时密码。</p>
      <label>
        新密码（可选）
        <input v-model.trim="resetInput" data-testid="reset-password-input" placeholder="留空自动生成" autocomplete="new-password" />
      </label>
      <p v-if="resetResult" class="reset-result" data-testid="reset-password-result">
        临时密码：<code>{{ resetResult }}</code>
        <button type="button" class="small" data-testid="reset-password-copy" @click="copyReset">复制</button>
      </p>
      <p v-if="resetError" class="failure-box" role="alert" data-testid="reset-password-error">{{ resetError }}</p>
      <div class="between" style="margin-top: 12px">
        <small class="muted">重置后请把新密码安全地告知对方；对方下次登录即可使用。</small>
        <div class="row" style="gap: 8px">
          <button class="small" data-testid="reset-password-cancel" :disabled="resetSaving" @click="resetOpen = false">关闭</button>
          <button class="primary small" data-testid="reset-password-confirm" :disabled="resetSaving" @click="submitReset">
            {{ resetSaving ? '重置中…' : '确认重置' }}
          </button>
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="resetCodeOpen" title="生成一次性重置码" width="min(480px, 94vw)" data-testid="reset-code-dialog">
      <p style="margin-top: 0">为「<b>{{ resetCodeTarget?.name }}</b>」<small class="muted">{{ resetCodeTarget?.email }}</small> 生成一次性重置码：</p>
      <p v-if="resetCodeResult" class="reset-result" data-testid="reset-code-result">
        重置码：<code>{{ resetCodeResult }}</code>
        <button type="button" class="small" data-testid="reset-code-copy" @click="copyResetCode">复制</button>
      </p>
      <p v-if="resetCodeError" class="failure-box" role="alert" data-testid="reset-code-error">{{ resetCodeError }}</p>
      <div class="between" style="margin-top: 12px">
        <small class="muted">30 分钟内有效、仅可使用一次；用户打开登录页「忘记密码」输码即可自助设置新密码。</small>
        <div class="row" style="gap: 8px">
          <button class="small" data-testid="reset-code-close" @click="resetCodeOpen = false">关闭</button>
          <button class="primary small" data-testid="reset-code-confirm" :disabled="resetCodeSaving" @click="submitResetCode">
            {{ resetCodeSaving ? '生成中…' : '生成重置码' }}
          </button>
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="firmRenameOpen" title="修改企业名称" width="min(420px, 94vw)" data-testid="firm-rename-dialog">
      <label style="display: block">
        企业名称
        <input v-model.trim="firmRenameDraft" data-testid="firm-rename-input" style="width: 100%; margin-top: 6px" />
      </label>
      <p v-if="firmRenameError" class="failure-box" role="alert" data-testid="firm-rename-error" style="margin-top: 8px">{{ firmRenameError }}</p>
      <div class="row" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
        <button class="small" data-testid="firm-rename-cancel" :disabled="firmRenameSaving" @click="firmRenameOpen = false">取消</button>
        <button class="small primary" data-testid="firm-rename-save" :disabled="firmRenameSaving" @click="submitFirmRename">
          {{ firmRenameSaving ? '保存中…' : '保存' }}
        </button>
      </div>
    </el-dialog>

    <el-dialog v-model="revokeOpen" title="吊销全部会话" width="min(420px, 94vw)" data-testid="revoke-sessions-dialog">
      <p style="margin-top: 0">将强制「<b>{{ revokeTarget?.name }}</b>」<small class="muted">{{ revokeTarget?.email }}</small> 的所有登录会话下线：旧令牌立即失效，需重新登录。</p>
      <p v-if="revokeError" class="failure-box" role="alert" data-testid="revoke-sessions-error">{{ revokeError }}</p>
      <div class="row" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
        <button class="small" data-testid="revoke-sessions-cancel" :disabled="revokeSaving" @click="revokeOpen = false">取消</button>
        <button class="small danger" data-testid="revoke-sessions-confirm" :disabled="revokeSaving" @click="submitRevoke">
          {{ revokeSaving ? '处理中…' : '确认吊销' }}
        </button>
      </div>
    </el-dialog>

    <el-dialog v-model="toggleOpen" :title="toggleTarget?.is_active ? '停用账号' : '启用账号'" width="min(420px, 94vw)">
      <p style="margin-top: 0">
        {{ toggleTarget?.is_active ? '停用后该账号将无法登录，但历史数据保留。' : '启用后该账号可以重新登录。' }}
      </p>
      <p data-testid="toggle-user-name"><b>{{ toggleTarget?.name }}</b> <small class="muted">{{ toggleTarget?.email }}</small></p>
      <div class="between" style="margin-top: 12px">
        <small></small>
        <div class="row" style="gap: 8px">
          <button class="small" data-testid="toggle-user-cancel" :disabled="toggleSaving" @click="toggleOpen = false">取消</button>
          <button
            class="small"
            :class="{ danger: toggleTarget?.is_active, primary: !toggleTarget?.is_active }"
            data-testid="toggle-user-confirm"
            :disabled="toggleSaving"
            @click="submitToggle"
          >{{ toggleSaving ? '处理中…' : toggleTarget?.is_active ? '停用' : '启用' }}</button>
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="deleteOpen" title="删除账号" width="min(460px, 94vw)" data-testid="delete-user-dialog">
      <p style="margin-top: 0">删除后该账号无法登录；其名下项目、运行环境等业务数据将转移给下方指定的接收人，私人数据（Agent 配置、模板、通知、草稿）一并删除。</p>
      <p data-testid="delete-user-name"><b>{{ deleteTarget?.name }}</b> <small class="muted">{{ deleteTarget?.email }}</small></p>
      <label style="display: block; margin-top: 10px">
        数据接收人
        <select v-model.number="deleteReceiver" data-testid="delete-receiver" style="width: 100%; margin-top: 6px">
          <option :value="0">（无业务数据时可不选）</option>
          <option v-for="r in deleteReceiverOptions" :key="r.id" :value="r.id">{{ r.name }} · {{ r.email }}</option>
        </select>
      </label>
      <p v-if="deleteError" class="failure-box" role="alert" data-testid="delete-user-error" style="margin-top: 8px">{{ deleteError }}</p>
      <div class="row" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
        <button class="small" data-testid="delete-user-cancel" :disabled="deleteSaving" @click="deleteOpen = false">取消</button>
        <button class="danger small" data-testid="delete-user-confirm" :disabled="deleteSaving" @click="submitDelete">
          {{ deleteSaving ? '删除中…' : '确认删除' }}
        </button>
      </div>
    </el-dialog>

    <section v-if="audit.length" class="panel">
      <div class="between">
        <h2 style="margin: 0">最近操作审计</h2>
        <div class="row" style="gap: 8px; flex-wrap: wrap; align-items: center">
          <input v-model.trim="auditFilter.action" data-testid="audit-action" placeholder="动作前缀（如 user.）" style="width: 150px" @keyup.enter="loadAudit(1)" />
          <button class="small" data-testid="audit-filter" @click="loadAudit(1)">筛选</button>
          <button class="small" data-testid="audit-reset" @click="resetAuditFilter">重置</button>
        </div>
      </div>
      <div class="scroll">
        <table>
          <thead><tr><th>时间</th><th>动作</th><th>详情</th></tr></thead>
          <tbody>
            <tr v-for="a in audit" :key="a.id">
              <td>{{ a.created_at }}</td>
              <td>{{ a.action }}</td>
              <td style="white-space: normal">{{ JSON.stringify(a.detail) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="between" style="margin-top: 8px">
        <small class="muted" data-testid="audit-total">共 {{ auditTotal }} 条 · 第 {{ auditPage }} 页</small>
        <div class="row" style="gap: 6px">
          <button class="small" :disabled="auditPage <= 1" data-testid="audit-prev" @click="loadAudit(auditPage - 1)">上一页</button>
          <button class="small" :disabled="auditPage * auditPageSize >= auditTotal" data-testid="audit-next" @click="loadAudit(auditPage + 1)">下一页</button>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import { useAuthStore } from '../stores/auth'
import { errText } from '../utils/format'

const auth = useAuthStore()
const firms = ref<any[]>([])
const users = ref<any[]>([])
const audit = ref<any[]>([])
const error = ref('')
const firmForm = reactive({ name: '', admin_name: '', admin_email: '', password: '' })
const userForm = reactive<{ name: string; email: string; password: string; firm_id?: number; role: string }>({ name: '', email: '', password: '', firm_id: undefined, role: 'member' })
const resetOpen = ref(false)
const resetTarget = ref<any>(null)
const resetInput = ref('')
const resetResult = ref('')
const resetError = ref('')
const resetSaving = ref(false)
const toggleOpen = ref(false)
const toggleTarget = ref<any>(null)
const toggleSaving = ref(false)
const firmOpen = ref(false)
const firmError = ref('')
const userOpen = ref(false)
const userError = ref('')
const roleOpen = ref(false)
const roleTarget = ref<any>(null)
const roleDraft = ref('member')
const roleError = ref('')
const roleSaving = ref(false)
// 删除账号（带数据接收人）
const deleteOpen = ref(false)
const deleteTarget = ref<any>(null)
const deleteReceiver = ref(0)
const deleteError = ref('')
const deleteSaving = ref(false)
// 审计分页 / 过滤
const auditFilter = reactive({ action: '' })
const auditPage = ref(1)
const auditPageSize = ref(50)
const auditTotal = ref(0)
// 一次性重置码
const resetCodeOpen = ref(false)
const resetCodeTarget = ref<any>(null)
const resetCodeResult = ref('')
const resetCodeError = ref('')
const resetCodeSaving = ref(false)
// 企业改名
const firmRenameOpen = ref(false)
const firmRenameTarget = ref<any>(null)
const firmRenameDraft = ref('')
const firmRenameError = ref('')
const firmRenameSaving = ref(false)
// 吊销会话
const revokeOpen = ref(false)
const revokeTarget = ref<any>(null)
const revokeError = ref('')
const revokeSaving = ref(false)

/** 删除账号时可选的数据接收人：本企业内、启用中、且不是被删者本人。 */
const deleteReceiverOptions = computed(() => {
  const target = deleteTarget.value
  if (!target) return []
  return users.value.filter((u: any) => u.id !== target.id && u.is_active && u.firm_id === target.firm_id)
})

function openFirmDialog() {
  firmError.value = ''
  firmOpen.value = true
}
function openUserDialog() {
  userError.value = ''
  userOpen.value = true
}
function openRoleDialog(u: any) {
  roleTarget.value = u
  roleDraft.value = String(u?.role || 'member')
  roleError.value = ''
  roleOpen.value = true
}

function roleText(role: string) {
  return role === 'platform_admin' ? '平台管理员' : role === 'firm_admin' ? '企业管理员' : '成员'
}

/** 当前管理员能否重置密码 / 停用启用：平台管理员管所有人，企业管理员只管本企业成员；不能操作自己。 */
function canManage(u: any) {
  const me = auth.user
  if (!me || u.id === me.id) return false
  if (me.is_platform_admin) return true
  return !!me.is_admin && u.firm_id === me.firm_id && u.role === 'member'
}

/** 角色调整仅平台管理员可用，且不能调整自己或平台管理员。 */
function canChangeRole(u: any) {
  const me = auth.user
  return !!me?.is_platform_admin && u.id !== me.id && u.role !== 'platform_admin'
}

function openReset(u: any) {
  resetTarget.value = u
  resetInput.value = ''
  resetResult.value = ''
  resetError.value = ''
  resetOpen.value = true
}

async function submitReset() {
  if (!resetTarget.value) return
  resetError.value = ''
  resetSaving.value = true
  try {
    const payload: any = {}
    if (resetInput.value) payload.password = resetInput.value
    const res = await api.post(`/admin/users/${resetTarget.value.id}/reset-password`, payload)
    resetResult.value = String(res?.password || '')
    if (res?.generated) {
      ElMessage.success('已生成临时密码，请复制并安全告知对方')
    } else {
      ElMessage.success('密码已重置')
      resetOpen.value = false
    }
    await load()
  } catch (e) {
    resetError.value = errText(e)
  } finally {
    resetSaving.value = false
  }
}

async function copyReset() {
  try {
    await navigator.clipboard.writeText(resetResult.value)
    ElMessage.success('临时密码已复制')
  } catch {
    ElMessage.warning('复制失败，请手动选择复制')
  }
}

function openToggle(u: any) {
  toggleTarget.value = u
  toggleOpen.value = true
}

function openResetCode(u: any) {
  resetCodeTarget.value = u
  resetCodeResult.value = ''
  resetCodeError.value = ''
  resetCodeOpen.value = true
}

async function submitResetCode() {
  if (!resetCodeTarget.value || resetCodeSaving.value) return
  resetCodeError.value = ''
  resetCodeSaving.value = true
  try {
    const res = await api.post(`/admin/users/${resetCodeTarget.value.id}/reset-code`, {})
    resetCodeResult.value = String(res?.code || '')
    ElMessage.success('已生成一次性重置码，请安全告知对方')
    await load()
  } catch (e) {
    resetCodeError.value = errText(e)
  } finally {
    resetCodeSaving.value = false
  }
}

async function copyResetCode() {
  try {
    await navigator.clipboard.writeText(resetCodeResult.value)
    ElMessage.success('重置码已复制')
  } catch {
    ElMessage.warning('复制失败，请手动选择复制')
  }
}

function openFirmRename(f: any) {
  firmRenameTarget.value = f
  firmRenameDraft.value = String(f?.name || '')
  firmRenameError.value = ''
  firmRenameOpen.value = true
}

async function submitFirmRename() {
  const target = firmRenameTarget.value
  if (!target || firmRenameSaving.value) return
  if (!firmRenameDraft.value) {
    firmRenameError.value = '企业名称不能为空'
    return
  }
  firmRenameError.value = ''
  firmRenameSaving.value = true
  try {
    await api.patch(`/admin/firms/${target.id}`, { name: firmRenameDraft.value })
    ElMessage.success('企业名称已更新')
    firmRenameOpen.value = false
    await load()
  } catch (e) {
    firmRenameError.value = errText(e)
  } finally {
    firmRenameSaving.value = false
  }
}

function openRevoke(u: any) {
  revokeTarget.value = u
  revokeError.value = ''
  revokeOpen.value = true
}

async function submitRevoke() {
  if (!revokeTarget.value || revokeSaving.value) return
  revokeError.value = ''
  revokeSaving.value = true
  try {
    await api.post(`/admin/users/${revokeTarget.value.id}/revoke-sessions`, {})
    ElMessage.success('已吊销该账号的全部会话，需重新登录')
    revokeOpen.value = false
    await load()
  } catch (e) {
    revokeError.value = errText(e)
  } finally {
    revokeSaving.value = false
  }
}

async function submitToggle() {
  if (!toggleTarget.value) return
  toggleSaving.value = true
  try {
    await api.patch(`/admin/users/${toggleTarget.value.id}`, { is_active: !toggleTarget.value.is_active })
    ElMessage.success(toggleTarget.value.is_active ? '账号已停用' : '账号已启用')
    toggleOpen.value = false
    await load()
  } catch (e) {
    error.value = errText(e)
  } finally {
    toggleSaving.value = false
  }
}

async function submitRole() {
  const u = roleTarget.value
  if (!u || roleSaving.value) return
  roleError.value = ''
  roleSaving.value = true
  try {
    await api.patch(`/admin/users/${u.id}`, { role: roleDraft.value })
    ElMessage.success('角色已更新')
    roleOpen.value = false
    await load()
  } catch (e) {
    roleError.value = errText(e)
  } finally {
    roleSaving.value = false
  }
}

async function load() {
  error.value = ''
  try {
    if (auth.user?.is_platform_admin) {
      const res = await api.get('/admin/firms')
      firms.value = res.firms
    }
    const res = await api.get('/admin/users')
    users.value = res.users
    await loadAudit(1)
  } catch (e) {
    error.value = errText(e)
  }
}

async function loadAudit(page = auditPage.value) {
  try {
    const params = new URLSearchParams()
    if (auditFilter.action) params.set('action', auditFilter.action)
    params.set('page', String(page))
    params.set('page_size', String(auditPageSize.value))
    const a = await api.get(`/admin/audit?${params.toString()}`)
    audit.value = a.logs || []
    auditTotal.value = a.total || 0
    auditPage.value = a.page || page
  } catch {
    audit.value = []
    auditTotal.value = 0
  }
}

function resetAuditFilter() {
  auditFilter.action = ''
  void loadAudit(1)
}

function openDelete(u: any) {
  deleteTarget.value = u
  deleteReceiver.value = 0
  deleteError.value = ''
  deleteOpen.value = true
}

async function submitDelete() {
  const target = deleteTarget.value
  if (!target || deleteSaving.value) return
  deleteError.value = ''
  deleteSaving.value = true
  try {
    const query = deleteReceiver.value ? `?receiver_id=${deleteReceiver.value}` : ''
    const res = await api.del(`/admin/users/${target.id}${query}`)
    const reassigned = res?.reassigned && Object.keys(res.reassigned).length
      ? `，已转移：${Object.entries(res.reassigned).map(([k, v]) => `${k} ${v} 项`).join('、')}` : ''
    ElMessage.success(`账号已删除${reassigned}`)
    deleteOpen.value = false
    await load()
  } catch (e) {
    deleteError.value = errText(e)
  } finally {
    deleteSaving.value = false
  }
}

async function createFirm() {
  firmError.value = ''
  if (!firmForm.name || !firmForm.admin_name || !firmForm.admin_email) {
    firmError.value = '请填写企业名称、管理员姓名和邮箱'
    return
  }
  try {
    const payload: any = { name: firmForm.name, admin_name: firmForm.admin_name, admin_email: firmForm.admin_email }
    if (firmForm.password) payload.password = firmForm.password
    await api.post('/admin/firms', payload)
    ElMessage.success('企业和管理员已创建')
    firmForm.name = ''
    firmForm.admin_name = ''
    firmForm.admin_email = ''
    firmForm.password = ''
    firmOpen.value = false
    await load()
  } catch (e) {
    firmError.value = errText(e)
  }
}

async function createUser() {
  userError.value = ''
  if (!userForm.name || !userForm.email) {
    userError.value = '请填写姓名和邮箱'
    return
  }
  try {
    const payload: any = { name: userForm.name, email: userForm.email }
    if (userForm.password) payload.password = userForm.password
    if (auth.user?.is_platform_admin) {
      if (!userForm.firm_id) {
        userError.value = '请选择所属企业'
        return
      }
      payload.firm_id = userForm.firm_id
      payload.role = userForm.role
    }
    await api.post('/admin/users', payload)
    ElMessage.success('用户已创建')
    userForm.name = ''
    userForm.email = ''
    userForm.password = ''
    userOpen.value = false
    await load()
  } catch (e) {
    userError.value = errText(e)
  }
}

onMounted(load)
watch(
  () => auth.user?.id,
  (id) => {
    if (id) load()
  },
)
</script>

<style scoped>
.panel > h3 {
  margin: 10px 0 8px;
}
.panel > .small {
  margin-top: 8px;
}
.reset-result {
  margin: 8px 0 0;
  padding: 8px 10px;
  border: 1px solid #f0d49a;
  background: #fff8e8;
  border-radius: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.reset-result code {
  font-size: 13px;
  padding: 1px 6px;
  background: #fff;
  border-radius: 5px;
  border: 1px solid #eee0bd;
}
</style>
