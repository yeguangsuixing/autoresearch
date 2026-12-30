import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api, setToken, getToken, isPersistentToken } from '../api/client'
import type { DemoAccount, User } from '../api/types'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(getToken())
  const user = ref<User | null>(null)
  const accounts = ref<DemoAccount[]>([])
  const ready = ref(false)

  /** 登录：rememberMe 未指定时沿用当前存储方式；勾选记住登录则签发长效令牌并持久保存 */
  async function login(email: string, password: string, rememberMe?: boolean) {
    const remember = rememberMe === undefined ? isPersistentToken() : rememberMe
    const res = await api.post<{ token: string; user: User }>('/auth/login', {
      email, password, remember_me: remember,
    })
    setToken(res.token, { remember })
    token.value = res.token
    user.value = res.user
    return res.user
  }

  async function loginDemo(account: DemoAccount, rememberMe?: boolean) {
    return login(account.email, account.demo_password, rememberMe)
  }

  async function loadAccounts() {
    try {
      accounts.value = await api.get<DemoAccount[]>('/auth/demo-accounts')
    } catch {
      accounts.value = []
    }
  }

  async function restore() {
    if (!token.value) {
      ready.value = true
      return null
    }
    try {
      user.value = await api.get<User>('/auth/me')
    } catch {
      logout()
    }
    ready.value = true
    return user.value
  }

  function logout() {
    setToken('')
    token.value = ''
    user.value = null
  }

  /** 替换令牌（滑动续期 / 修改密码后换发新令牌）：只更新本地存储与响应式 token，不改变登录用户，
   *  也沿用原来的“记住登录 / 仅当前会话”存储方式。 */
  function replaceToken(next: string) {
    const val = String(next || '')
    if (!val) return
    setToken(val, { remember: isPersistentToken() })
    token.value = val
  }

  return { token, user, accounts, ready, login, loginDemo, loadAccounts, restore, logout, replaceToken }
})
