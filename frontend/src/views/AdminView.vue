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
          <thead><tr><th>姓名</th><th>邮箱</th><th>企业</th><th>角色</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="u in users" :key="u.id">
              <td>{{ u.name }}</td>
              <td>{{ u.email }}</td>
              <td>{{ u.firm_name }}</td>
              <td>{{ u.role === 'platform_admin' ? '平台管理员' : u.role === 'firm_admin' ? '企业管理员' : '成员' }}</td>
              <td>{{ u.is_active ? '正常' : '停用' }}</td>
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
</style>
