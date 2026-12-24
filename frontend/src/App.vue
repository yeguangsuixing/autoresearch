<template>
  <div v-if="isPublic" class="public-shell">
    <router-view />
  </div>
  <div v-else class="shell">
    <div v-if="updateAvailable" class="update-banner" data-testid="update-banner">
      <span>系统已更新</span>
      <button class="primary" data-testid="update-reload" @click="reloadForUpdate">点击刷新</button>
    </div>
    <aside class="sidebar">
      <div class="brand">◉ Orbit</div>
      <div class="brand-sub">自主研究平台</div>
      <nav>
        <button
          v-for="item in menu"
          :key="item.key"
          :class="{ on: activeMenu === item.key }"
          :data-testid="'nav-' + item.key"
          @click="goMenu(item.key)"
        >
          {{ item.icon }}　{{ item.label }}
        </button>
      </nav>
      <footer class="side-foot">
        <p>全栈原型 · FastAPI + Vue3</p>
        <p>实验与 Agent 由 Orbit 后端引擎驱动</p>
      </footer>
    </aside>
    <main class="main">
      <header class="topbar">
        <b class="page-title">{{ route.meta.title || '项目工作区' }}</b>
        <div class="top-actions">
          <small class="muted">演示身份</small>
          <el-select
            :model-value="auth.user?.id"
            style="width: 190px"
            size="small"
            data-testid="identity-select"
            @change="switchIdentity"
          >
            <el-option
              v-for="a in identityAccounts"
              :key="a.id"
              :label="`${a.firm_name} / ${a.name}`"
              :value="a.id"
            />
          </el-select>
          <button class="soft" data-testid="open-settings" @click="ui.openSettings('config')">
            Agent 设置 · {{ settings.data?.model || '未配置' }}
          </button>
          <button v-if="!auth.user?.is_platform_admin" class="primary" data-testid="new-project" @click="startNewProject">
            ＋ 新建项目
          </button>
          <button class="soft" data-testid="change-password" @click="pwdOpen = true">修改密码</button>
          <button class="soft" data-testid="logout" @click="logout">退出</button>
        </div>
      </header>
      <div class="page">
        <router-view />
      </div>
    </main>
  </div>
  <AgentSettings v-model="ui.settingsOpen" />
  <ChangePasswordDialog v-model="pwdOpen" />
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api, connectEvents } from './api/client'
import AgentSettings from './components/AgentSettings.vue'
import ChangePasswordDialog from './components/ChangePasswordDialog.vue'
import { useAuthStore } from './stores/auth'
import { useSettingsStore } from './stores/settings'
import { useUiStore } from './stores/ui'
import { identityAccounts as identityAccountsOf } from './utils/identity'
import { errText } from './utils/format'

const pwdOpen = ref(false)
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
// 演示账号列表由后端白名单接口返回；未开启 seed_demo 时为空数组，
// 兜底成「当前登录人」，避免下拉框退化成显示用户 id（例如 "1"）。
const identityAccounts = computed(() => identityAccountsOf(auth.accounts, auth.user))
const settings = useSettingsStore()
const ui = useUiStore()

const isPublic = computed(() => Boolean(route.meta.public))
const opsItem = { key: 'ops', icon: '🛠', label: '运维平台' }
const menu = computed(() => {
  const user = auth.user
  if (!user) return []
  if (user.is_platform_admin) return [opsItem, { key: 'admin', icon: '◎', label: '账号管理' }]
  const items = [
    { key: 'overview', icon: '▦', label: '全局总览' },
    { key: 'projects', icon: '▤', label: '项目中心' },
    { key: 'environments', icon: '⚙', label: '运行环境' },
    { key: 'research', icon: '◈', label: '研究详情' },
    { key: 'storage', icon: '◫', label: '存储管理' },
  ]
  if (user.is_admin) items.push(opsItem, { key: 'admin', icon: '◎', label: '账号管理' })
  return items
})
const activeMenu = computed(() => {
  if (route.path.startsWith('/projects') || route.path.startsWith('/chat')) return 'projects'
  if (route.path.startsWith('/goals')) return 'research'
  if (route.path === '/environments') return 'environments'
  if (route.path === '/storage') return 'storage'
  if (route.path.startsWith('/ops')) return 'ops'
  if (route.path === '/admin') return 'admin'
  if (route.path === '/') return 'overview'
  return ''
})

let stopSse: (() => void) | null = null

function startSse() {
  stopSse?.()
  stopSse = null
  if (!auth.token || !auth.user || auth.user.firm_id === null) return
  stopSse = connectEvents(
    auth.token,
    (ev) => window.dispatchEvent(new CustomEvent('orbit:event', { detail: ev })),
    (connected) => (ui.sseConnected = connected),
  )
}

async function onUnauthorized() {
  stopSse?.()
  stopSse = null
  auth.logout()
  settings.resetLocal()
  if (route.path !== '/login') await router.push('/login')
}

const updateAvailable = ref(false)
let currentBuild = ''
let buildTimer: number | undefined

async function checkBuild() {
  try {
    const res = await fetch('/api/v1/meta/build', { cache: 'no-store' })
    if (!res.ok) return
    const data = await res.json()
    const id = String(data.build || '')
    if (!id || id === 'unknown') return
    if (!currentBuild) {
      currentBuild = id
      return
    }
    if (id !== currentBuild) updateAvailable.value = true
  } catch {
    /* 网络抖动不打扰用户 */
  }
}

function reloadForUpdate() {
  window.location.reload()
}

function onVisibilityChange() {
  if (!document.hidden) void checkBuild()
}

onMounted(async () => {
  window.addEventListener('orbit:unauthorized', onUnauthorized)
  void checkBuild()
  buildTimer = window.setInterval(checkBuild, 30000)
  document.addEventListener('visibilitychange', onVisibilityChange)
  await auth.restore()
  if (auth.token) {
    await auth.loadAccounts()
    await settings.load()
    startSse()
  }
})

watch(
  () => auth.token,
  async (token) => {
    if (token) {
      await auth.loadAccounts()
      await settings.load(true)
      startSse()
    } else {
      stopSse?.()
      stopSse = null
      settings.resetLocal()
    }
  },
)

onBeforeUnmount(() => {
  if (buildTimer) window.clearInterval(buildTimer)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  stopSse?.()
  window.removeEventListener('orbit:unauthorized', onUnauthorized)
})

async function switchIdentity(id: number) {
  const acc = auth.accounts.find((a) => a.id === id)
  if (!acc || acc.id === auth.user?.id) return
  try {
    await auth.loginDemo(acc)
    await settings.load(true)
    ui.lastGoalId = null
    ElMessage.success(`已切换为 ${acc.firm_name} / ${acc.name}`)
    if (route.path !== '/') await router.push('/')
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function goMenu(key: string) {
  if (key === 'overview') await router.push('/')
  else if (key === 'projects') await router.push('/projects')
  else if (key === 'research') {
    if (ui.lastGoalId) await router.push(`/goals/${ui.lastGoalId}`)
    else {
      try {
        const ov = await api.get('/overview')
        const first = ov.goals?.[0]
        if (first) await router.push(`/goals/${first.id}`)
        else ElMessage.info('暂无可查看的目标')
      } catch (e) {
        ElMessage.error(errText(e))
      }
    }
  } else if (key === 'environments') await router.push('/environments')
  else if (key === 'storage') await router.push('/storage')
  else if (key === 'ops') await router.push('/ops')
  else if (key === 'admin') await router.push('/admin')
}

async function startNewProject() {
  try {
    const draft = await api.post('/projects/chat-drafts', { kind: 'new' })
    await router.push(`/chat/${draft.id}`)
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function logout() {
  auth.logout()
  await router.push('/login')
}
</script>
