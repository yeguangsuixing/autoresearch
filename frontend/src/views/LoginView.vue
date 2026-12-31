<template>
  <div class="login-wrap">
    <div class="login-hero">
      <div class="logo">◉ Orbit</div>
      <h1 style="color: #fff; font-size: 30px; margin: 18px 0 10px; font-weight: 700">企业级 Agent 自主实验平台</h1>
      <p>
        用户负责定义研究目标，协调者 Agent 负责组织实验、沉淀经验与汇报实际指标。项目、目标、实验、知识库、存储与多租户权限均由后端持久化。
      </p>
      <p style="margin-top: 26px; color: #9fb6d4; font-size: 13px">
        FastAPI · SQLAlchemy · JWT · SSE　|　Vue 3 · Pinia · Element Plus · ECharts
      </p>
    </div>
    <div class="login-box">
      <h2 style="font-size: 22px">登录</h2>
      <small v-if="auth.accounts.length" class="muted">演示账号密码均为 orbit123，可直接点击下方身份快捷登录。</small>
      <form @submit.prevent="submit">
        <label>
          邮箱
          <input v-model.trim="email" data-testid="login-email" type="email" required placeholder="name@example.com" autocomplete="username" />
        </label>
        <label>
          密码
          <input v-model="password" data-testid="login-password" type="password" required placeholder="orbit123" autocomplete="current-password" />
        </label>
        <label class="remember-row">
          <input v-model="rememberMe" type="checkbox" data-testid="login-remember" />
          <span>记住登录（30 天内无需重新登录；公共设备请勿勾选）</span>
        </label>
        <p v-if="error" class="failure-box" role="alert" data-testid="login-error">{{ error }}</p>
        <button type="submit" class="primary" style="width: 100%; margin-top: 6px" data-testid="login-submit" :disabled="busy">
          {{ busy ? '登录中…' : '登录' }}
        </button>
        <button type="button" class="link small" style="margin-top: 8px" data-testid="forgot-password-open" @click="openForgot">
          忘记密码？使用重置码设置新密码
        </button>
      </form>

      <div v-if="forgotOpen" class="forgot-panel" data-testid="forgot-password-panel" style="margin-top: 12px; padding-top: 10px; border-top: 1px solid #e6edf5">
        <div class="muted" style="font-size: 12px; margin-bottom: 6px">
          请向企业管理员索取一次性重置码（30 分钟内有效），然后设置新密码：
        </div>
        <form @submit.prevent="submitForgot">
          <label>
            邮箱
            <input v-model.trim="forgotEmail" data-testid="forgot-email" type="email" required placeholder="name@example.com" autocomplete="username" />
          </label>
          <label>
            重置码
            <input v-model.trim="forgotCode" data-testid="forgot-code" required placeholder="管理员提供的 8 位重置码" autocomplete="one-time-code" />
          </label>
          <label>
            新密码
            <input v-model="forgotNext" data-testid="forgot-new" type="password" required placeholder="至少 8 位，含字母和数字" autocomplete="new-password" />
          </label>
          <p v-if="forgotError" class="failure-box" role="alert" data-testid="forgot-error">{{ forgotError }}</p>
          <p v-if="forgotSuccess" class="ok-text" data-testid="forgot-success">{{ forgotSuccess }}</p>
          <div class="row" style="gap: 8px; margin-top: 6px">
            <button type="button" class="small" data-testid="forgot-cancel" @click="forgotOpen = false">取消</button>
            <button type="submit" class="primary small" data-testid="forgot-submit" :disabled="forgotBusy">
              {{ forgotBusy ? '提交中…' : '设置新密码' }}
            </button>
          </div>
        </form>
      </div>
      <template v-if="auth.accounts.length">
        <hr />
        <div class="muted" style="font-size: 12px">演示身份快捷登录</div>
        <div class="demo-list">
          <button
            v-for="a in auth.accounts"
            :key="a.id"
            type="button"
            :data-testid="'demo-account-' + a.id"
            :disabled="busy"
            @click="quickLogin(a)"
          >
            <span>{{ a.firm_name }} / {{ a.name }}</span>
            <span class="tag gray">{{ a.role_name }}</span>
          </button>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import { useAuthStore } from '../stores/auth'
import type { DemoAccount } from '../api/types'
import { errText } from '../utils/format'

const router = useRouter()
const auth = useAuthStore()
const email = ref('')
const password = ref('')
const rememberMe = ref(true)
const error = ref('')
const busy = ref(false)

// 忘记密码：凭管理员发放的一次性重置码设置新密码
const forgotOpen = ref(false)
const forgotEmail = ref('')
const forgotCode = ref('')
const forgotNext = ref('')
const forgotError = ref('')
const forgotSuccess = ref('')
const forgotBusy = ref(false)

onMounted(async () => {
  await auth.loadAccounts()
})

function openForgot() {
  forgotOpen.value = true
  forgotError.value = ''
  forgotSuccess.value = ''
  if (!forgotEmail.value && email.value) forgotEmail.value = email.value
}

async function submitForgot() {
  forgotError.value = ''
  forgotSuccess.value = ''
  if (!forgotEmail.value || !forgotCode.value || !forgotNext.value) {
    forgotError.value = '请填写邮箱、重置码和新密码'
    return
  }
  if (forgotNext.value.length < 8 || !/[A-Za-z]/.test(forgotNext.value) || !/[0-9]/.test(forgotNext.value)) {
    forgotError.value = '新密码至少 8 位，需同时包含字母和数字'
    return
  }
  forgotBusy.value = true
  try {
    await api.post('/auth/forgot-password', {
      email: forgotEmail.value, code: forgotCode.value, new_password: forgotNext.value,
    })
    forgotSuccess.value = '新密码已设置，请使用新密码登录'
    ElMessage.success('新密码已设置，请使用新密码登录')
    // 回填登录表单方便直接登录
    email.value = forgotEmail.value
    password.value = ''
    forgotOpen.value = false
  } catch (e) {
    forgotError.value = errText(e)
  } finally {
    forgotBusy.value = false
  }
}

async function submit() {
  error.value = ''
  busy.value = true
  try {
    await auth.login(email.value, password.value, rememberMe.value)
    await router.push('/')
  } catch (e) {
    error.value = errText(e)
  } finally {
    busy.value = false
  }
}

async function quickLogin(a: DemoAccount) {
  error.value = ''
  busy.value = true
  try {
    await auth.loginDemo(a, rememberMe.value)
    await router.push('/')
  } catch (e) {
    error.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>
