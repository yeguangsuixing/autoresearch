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
      </form>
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
import { useAuthStore } from '../stores/auth'
import type { DemoAccount } from '../api/types'
import { errText } from '../utils/format'

const router = useRouter()
const auth = useAuthStore()
const email = ref('')
const password = ref('')
const rememberMe = ref(false)
const error = ref('')
const busy = ref(false)

onMounted(async () => {
  await auth.loadAccounts()
})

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
