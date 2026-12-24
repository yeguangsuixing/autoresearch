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
          <thead><tr><th>企业名称</th><th>成员数</th><th>项目数</th><th>企业管理员</th><th>存储占用</th></tr></thead>
          <tbody>
            <tr v-for="f in firms" :key="f.id" :data-testid="'firm-row-' + f.id">
              <td>{{ f.name }}</td>
              <td>{{ f.member_count }}</td>
              <td>{{ f.project_count }}</td>
              <td>{{ f.admin_name }} <small>{{ f.admin_email }}</small></td>
              <td>{{ f.used_gb }} GB</td>
            </tr>
          </tbody>
        </table>
      </div>
      <hr />
      <h3>新建企业与管理员</h3>
      <div class="form-grid">
        <label>企业名称<input v-model.trim="firmForm.name" data-testid="firm-name" placeholder="例如 未来声学" /></label>
        <label>管理员姓名<input v-model.trim="firmForm.admin_name" data-testid="firm-admin-name" placeholder="例如 王五" /></label>
        <label>管理员邮箱<input v-model.trim="firmForm.admin_email" data-testid="firm-admin-email" placeholder="admin@example.com" /></label>
        <label>初始密码<input v-model.trim="firmForm.password" placeholder="默认 orbit123" /></label>
      </div>
      <button class="small" data-testid="create-firm" @click="createFirm">创建企业和管理员</button>
    </section>

    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">用户与成员</h2>
        <span class="tag gray">{{ users.length }} 个账号</span>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table>
          <thead><tr><th>姓名</th><th>邮箱</th><th>企业</th><th>角色</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="u in users" :key="u.id" :data-testid="'user-row-' + u.id">
              <td>{{ u.name }}</td>
              <td>{{ u.email }}</td>
              <td>{{ u.firm_name }}</td>
              <td>
                <select
                  v-if="canChangeRole(u)"
                  :value="u.role"
                  class="small"
                  :data-testid="'user-role-' + u.id"
                  @change="changeRole(u, $event)"
                >
                  <option value="member">成员</option>
                  <option value="firm_admin">企业管理员</option>
                </select>
                <template v-else>{{ roleText(u.role) }}</template>
              </td>
              <td><span class="tag" :class="u.is_active ? 'run' : 'gray'">{{ u.is_active ? '正常' : '停用' }}</span></td>
              <td>
                <div class="row" style="gap: 6px; flex-wrap: wrap">
                  <template v-if="canManage(u)">
                    <button class="small" :data-testid="'reset-pwd-' + u.id" @click="openReset(u)">重置密码</button>
                    <button
                      class="small"
                      :class="{ danger: u.is_active }"
                      :data-testid="'toggle-user-' + u.id"
                      @click="openToggle(u)"
                    >{{ u.is_active ? '停用' : '启用' }}</button>
                  </template>
                  <small v-else-if="u.id === auth.user?.id" class="muted">当前账号</small>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <hr />
      <h3>{{ auth.user?.is_platform_admin ? '新建用户' : '邀请企业成员' }}</h3>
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
      <button class="small" data-testid="create-user" @click="createUser">{{ auth.user?.is_platform_admin ? '创建用户' : '新增成员' }}</button>
    </section>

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

    <section v-if="audit.length" class="panel">
      <h2>最近操作审计</h2>
      <div class="scroll">
        <table>
          <thead><tr><th>时间</th><th>动作</th><th>详情</th></tr></thead>
          <tbody>
            <tr v-for="a in audit.slice(0, 20)" :key="a.id">
              <td>{{ a.created_at }}</td>
              <td>{{ a.action }}</td>
              <td style="white-space: normal">{{ JSON.stringify(a.detail) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'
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

async function changeRole(u: any, event: Event) {
  const el = event.target as HTMLSelectElement
  const role = el.value
  error.value = ''
  try {
    await api.patch(`/admin/users/${u.id}`, { role })
    ElMessage.success('角色已更新')
    await load()
  } catch (e) {
    error.value = errText(e)
    await load()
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
    try {
      const a = await api.get('/admin/audit')
      audit.value = a.logs
    } catch {
      audit.value = []
    }
  } catch (e) {
    error.value = errText(e)
  }
}

async function createFirm() {
  error.value = ''
  if (!firmForm.name || !firmForm.admin_name || !firmForm.admin_email) {
    error.value = '请填写企业名称、管理员姓名和邮箱'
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
    await load()
  } catch (e) {
    error.value = errText(e)
  }
}

async function createUser() {
  error.value = ''
  if (!userForm.name || !userForm.email) {
    error.value = '请填写姓名和邮箱'
    return
  }
  try {
    const payload: any = { name: userForm.name, email: userForm.email }
    if (userForm.password) payload.password = userForm.password
    if (auth.user?.is_platform_admin) {
      if (!userForm.firm_id) {
        error.value = '请选择所属企业'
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
    await load()
  } catch (e) {
    error.value = errText(e)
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
