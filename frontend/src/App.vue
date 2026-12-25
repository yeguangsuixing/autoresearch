<template>
  <div v-if="isPublic" class="public-shell">
    <router-view />
  </div>
  <div v-else class="shell" :class="{ 'nav-collapsed': navCollapsed }">
    <div v-if="updateAvailable" class="update-banner" data-testid="update-banner">
      <span>系统已更新</span>
      <button class="primary" data-testid="update-reload" @click="reloadForUpdate">点击刷新</button>
    </div>
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark">◉</span><span class="brand-name">Orbit</span>
        <button
          class="nav-toggle side-toggle"
          data-testid="nav-collapse-toggle-side"
          :aria-label="navCollapsed ? '展开菜单' : '折叠菜单'"
          :aria-expanded="!navCollapsed"
          :title="navCollapsed ? '展开菜单' : '折叠菜单'"
          @click="toggleNavCollapsed"
        >{{ navCollapsed ? '»' : '☰' }}</button>
      </div>
      <div class="brand-sub">自主研究平台</div>
      <nav>
        <button
          v-for="item in menu"
          :key="item.key"
          :class="{ on: activeMenu === item.key }"
          :data-testid="'nav-' + item.key"
          :title="item.label"
          :aria-label="item.label"
          @click="goMenu(item.key)"
        >
          <span class="nav-icon" aria-hidden="true">{{ item.icon }}</span>
          <span class="nav-label">{{ item.label }}</span>
        </button>
      </nav>
      <footer class="side-foot">
        <p>全栈原型 · FastAPI + Vue3</p>
        <p>实验与 Agent 由 Orbit 后端引擎驱动</p>
      </footer>
    </aside>
    <main class="main">
      <header ref="topbarRef" class="topbar">
        <div class="topbar-left">
          <button
            class="nav-toggle"
            data-testid="nav-collapse-toggle"
            :aria-label="navCollapsed ? '展开菜单' : '折叠菜单'"
            :aria-expanded="!navCollapsed"
            :title="navCollapsed ? '展开菜单' : '折叠菜单'"
            @click="toggleNavCollapsed"
          >{{ navCollapsed ? '»' : '☰' }}</button>
          <b class="page-title">{{ route.meta.title || '项目工作区' }}</b>
        </div>
        <div class="top-actions">
          <div v-if="dockItems.length" class="window-dock" data-testid="window-dock">
            <button
              v-for="item in dockItems"
              :key="item.id"
              class="window-dock-item"
              data-testid="window-dock-item"
              :data-window-id="item.id"
              :title="item.title"
              :aria-label="`打开 ${item.title}`"
              @click="openDockWindow(item.id)"
            >
              <span class="window-dock-icon" aria-hidden="true">{{ item.icon || '▣' }}</span>
            </button>
          </div>
          <div v-if="pendingVisible" ref="pendingWrap" class="pending-wrap">
            <button
              class="soft pending-btn"
              :class="{ 'has-pending': pendingTotal > 0, on: pendingOpen }"
              data-testid="pending-questions-btn"
              :aria-expanded="pendingOpen"
              @click="togglePending"
            >
              待回答
              <span
                class="pending-badge"
                :class="{ zero: pendingTotal <= 0 }"
                data-testid="pending-questions-count"
              >{{ pendingTotal }}</span>
            </button>
            <div v-if="pendingOpen" class="pending-panel" data-testid="pending-questions-panel">
              <div class="pending-panel-head">
                <b>待回答问题</b>
                <span class="muted">共 {{ pendingTotal }} 条</span>
                <button
                  class="link small"
                  data-testid="pending-questions-refresh"
                  :disabled="pendingLoading"
                  @click="loadPendingQuestions()"
                >刷新</button>
              </div>
              <div v-if="pendingError" class="pending-error" data-testid="pending-questions-error">
                <span>{{ pendingError }}</span>
                <button class="small" data-testid="pending-questions-reload" @click="loadPendingQuestions()">重试</button>
              </div>
              <div v-if="pendingLoading && !pendingLoaded" class="pending-hint" data-testid="pending-questions-loading">
                加载中…
              </div>
              <div v-else-if="pendingLoaded && !pendingItems.length && !pendingError" class="pending-hint" data-testid="pending-questions-empty">
                当前没有待回答的问题
              </div>
              <ul v-else-if="pendingItems.length" class="pending-list">
                <li
                  v-for="(item, idx) in pendingItems"
                  :key="item.kind + '-' + item.target_id + '-' + idx"
                  class="pending-item"
                  data-testid="pending-question-item"
                  @click="openPendingItem(item)"
                >
                  <div class="pending-item-head">
                    <span class="pending-kind" :class="'kind-' + item.kind" data-testid="pending-question-kind">
                      {{ item.kind === 'goal' ? '目标' : '草稿' }}
                    </span>
                    <b class="pending-title">{{ item.title || (item.kind === 'goal' ? '未命名目标' : '未命名草稿') }}</b>
                    <span v-if="item.status_label" class="pending-status" data-testid="pending-question-status">
                      {{ item.status_label }}
                    </span>
                  </div>
                  <div v-if="item.purpose || item.created_at" class="pending-meta">
                    <span v-if="item.purpose" class="pending-purpose" data-testid="pending-question-purpose">
                      {{ item.purpose }}
                    </span>
                    <span v-if="item.created_at" class="muted" data-testid="pending-question-time">
                      {{ fmtDateTime(item.created_at, { short: true }) }}
                    </span>
                  </div>
                  <ul v-if="pendingQuestionsOf(item).length" class="pending-qs">
                    <li
                      v-for="(q, qi) in pendingQuestionsOf(item)"
                      :key="qi"
                      class="pending-q"
                      data-testid="pending-question-text"
                    >
                      <span class="pending-q-text">{{ q.text }}</span>
                      <span v-if="q.purpose" class="muted pending-q-purpose">{{ q.purpose }}</span>
                      <span v-if="q.options?.length" class="pending-options" data-testid="pending-question-options">
                        <span v-for="(opt, oi) in q.options" :key="oi" class="pending-option">{{ opt }}</span>
                      </span>
                    </li>
                  </ul>
                </li>
              </ul>
              <div v-if="pendingTotal > pendingItems.length" class="pending-more muted" data-testid="pending-questions-more">
                共 {{ pendingTotal }} 条，仅显示前 {{ pendingItems.length }} 条
              </div>
            </div>
          </div>
          <div v-if="notifVisible" ref="notifWrap" class="notif-wrap">
            <button
              class="soft notif-btn"
              :class="{ 'has-unread': notifUnread > 0, on: notifOpen }"
              data-testid="notifications-btn"
              aria-label="通知"
              :aria-expanded="notifOpen"
              @click="toggleNotifications"
            >
              <span class="notif-icon" aria-hidden="true">🔔</span>
              <span v-if="notifBadgeText" class="notif-badge" data-testid="notifications-badge">{{ notifBadgeText }}</span>
            </button>
            <div v-if="notifOpen" class="notif-panel" data-testid="notifications-panel">
              <div class="notif-panel-head">
                <b>通知</b>
                <span class="muted">{{ notifUnread > 0 ? notifUnread + ' 条未读' : '暂无未读' }}</span>
                <button
                  class="link small"
                  data-testid="notifications-read-all"
                  :disabled="notifReadingAll || notifUnread <= 0"
                  @click="readAllNotifications"
                >全部已读</button>
              </div>
              <div v-if="notifError" class="pending-error" data-testid="notifications-error">
                <span>{{ notifError }}</span>
                <button class="small" data-testid="notifications-retry" @click="loadNotifications()">重试</button>
              </div>
              <div v-if="notifLoading && !notifLoaded" class="pending-hint" data-testid="notifications-loading">
                加载中…
              </div>
              <div
                v-else-if="notifLoaded && !notifItems.length && !notifError"
                class="pending-hint"
                data-testid="notifications-empty"
              >暂时没有通知</div>
              <ul v-else-if="notifItems.length" class="notif-list">
                <li
                  v-for="item in notifItems"
                  :key="item.id"
                  class="notif-item"
                  :class="['sev-' + item.severity, { read: item.state === 'read' }]"
                  data-testid="notification-item"
                  :data-notification-id="item.id"
                  :data-severity="item.severity"
                  @click="openNotification(item)"
                >
                  <span class="notif-severity" :class="'sev-' + item.severity" data-testid="notification-severity">
                    {{ notifSeverityLabel(item.severity) }}
                  </span>
                  <div class="notif-item-main">
                    <div class="notif-item-head">
                      <b class="notif-title">{{ item.title }}</b>
                      <span class="muted notif-time" data-testid="notification-time">{{ fmtDateTime(item.created_at) }}</span>
                    </div>
                    <p class="notif-body" data-testid="notification-body">{{ item.body }}</p>
                    <span v-if="notificationTargetPath(item)" class="notif-go" data-testid="notification-open">查看 ›</span>
                  </div>
                </li>
              </ul>
            </div>
          </div>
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
import { api, connectEvents, getApiBase } from './api/client'
import type {
  NotificationListResult,
  NotificationReadResult,
  NotificationUnreadResult,
  PendingQuestion,
  PendingQuestionItem,
  PendingQuestionsResult,
  UserNotification,
} from './api/types'
import AgentSettings from './components/AgentSettings.vue'
import ChangePasswordDialog from './components/ChangePasswordDialog.vue'
import { useAuthStore } from './stores/auth'
import { useSettingsStore } from './stores/settings'
import { useUiStore } from './stores/ui'
import { useWindowsStore } from './stores/windows'
import { identityAccounts as identityAccountsOf } from './utils/identity'
import { errText, fmtDateTime } from './utils/format'

const pwdOpen = ref(false)
const topbarRef = ref<HTMLElement | null>(null)
let topbarObserver: ResizeObserver | null = null
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
// 演示账号列表由后端白名单接口返回；未开启 seed_demo 时为空数组，
// 兜底成「当前登录人」，避免下拉框退化成显示用户 id（例如 "1"）。
const identityAccounts = computed(() => identityAccountsOf(auth.accounts, auth.user))
const settings = useSettingsStore()
const ui = useUiStore()
const windows = useWindowsStore()

/* ---------- 顶栏菜单折叠 / 窗口坞 ---------- */

const NAV_COLLAPSED_KEY = 'orbit.nav.collapsed'
const NARROW_MENU_WIDTH = 1100

function readNavCollapsedPreference(): boolean | null {
  try {
    const raw = window.localStorage.getItem(NAV_COLLAPSED_KEY)
    if (raw === '1') return true
    if (raw === '0') return false
  } catch {
    /* 忽略隐私模式等存储异常 */
  }
  return null
}

// 用户手动选择优先；没有选择时窄屏默认折叠。
const navCollapsed = ref(readNavCollapsedPreference() ?? window.innerWidth < NARROW_MENU_WIDTH)

function toggleNavCollapsed() {
  navCollapsed.value = !navCollapsed.value
  try {
    window.localStorage.setItem(NAV_COLLAPSED_KEY, navCollapsed.value ? '1' : '0')
  } catch {
    /* 忽略存储异常 */
  }
}

function onNavViewportResize() {
  if (readNavCollapsedPreference() !== null) return
  navCollapsed.value = window.innerWidth < NARROW_MENU_WIDTH
}

const dockItems = computed(() =>
  Object.values(windows.items)
    .filter((item) => item.minimized)
    .sort((a, b) => a.z - b.z),
)

async function openDockWindow(id: string) {
  const meta = windows.items[id]
  if (!meta) return
  if (meta.path && route.path !== meta.path) await router.push(meta.path)
  windows.restore(id)
}

const isPublic = computed(() => Boolean(route.meta.public))
const opsItem = { key: 'ops', icon: '🛠', label: '运维平台' }
const wikiItem = { key: 'wiki', icon: '📖', label: '接入文档' }
const menu = computed(() => {
  const user = auth.user
  if (!user) return []
  if (user.is_platform_admin) return [opsItem, wikiItem, { key: 'admin', icon: '◎', label: '账号管理' }]
  const items = [
    { key: 'overview', icon: '▦', label: '全局总览' },
    { key: 'projects', icon: '▤', label: '项目中心' },
    { key: 'environments', icon: '⚙', label: '运行环境' },
    { key: 'research', icon: '◈', label: '研究详情' },
    { key: 'storage', icon: '◫', label: '存储管理' },
  ]
  items.push(wikiItem)
  if (user.is_admin) items.push(opsItem, { key: 'admin', icon: '◎', label: '账号管理' })
  return items
})
const activeMenu = computed(() => {
  if (route.path.startsWith('/projects') || route.path.startsWith('/chat')) return 'projects'
  if (route.path.startsWith('/goals')) return 'research'
  if (route.path === '/environments') return 'environments'
  if (route.path === '/storage') return 'storage'
  if (route.path.startsWith('/ops')) return 'ops'
  if (route.path === '/wiki') return 'wiki'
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

/* ---------- 待回答问题全局提醒 ---------- */

const PENDING_POLL_MS = 30000
const PENDING_EVENT_DEBOUNCE_MS = 500

// 未登录、公开页、平台管理员（firm_id 为 null）不显示入口；没有待回答的问题时也不显示，避免顶栏长期挂一个 0
const pendingVisible = computed(() =>
  !isPublic.value && Boolean(auth.token && auth.user && auth.user.firm_id !== null) && pendingTotal.value > 0,
)

const pendingOpen = ref(false)
const pendingItems = ref<PendingQuestionItem[]>([])
const pendingTotal = ref(0)
const pendingLoading = ref(false)
const pendingLoaded = ref(false)
const pendingError = ref('')
const pendingWrap = ref<HTMLElement | null>(null)
let pendingSeq = 0
let pendingKey = ''
let pendingTimer: number | undefined
let pendingDebounceTimer: number | undefined

/** 与 SSE 条件一致：公开页、未登录或平台管理员（firm_id 为 null）不请求 */
function pendingEligibleKey(): string {
  if (isPublic.value) return ''
  if (!auth.token || !auth.user || auth.user.firm_id === null) return ''
  return `${auth.token}|${auth.user.id}`
}

function pendingQuestionsOf(item: PendingQuestionItem): PendingQuestion[] {
  return Array.isArray(item?.questions) ? item.questions : []
}

function pendingTargetPath(item: PendingQuestionItem): string {
  return item.kind === 'goal' ? `/goals/${item.target_id}` : `/chat/${item.target_id}`
}

function stopPendingPolling() {
  if (pendingTimer) {
    window.clearInterval(pendingTimer)
    pendingTimer = undefined
  }
  if (pendingDebounceTimer) {
    window.clearTimeout(pendingDebounceTimer)
    pendingDebounceTimer = undefined
  }
}

async function loadPendingQuestions(opts: { silent?: boolean } = {}) {
  const key = pendingEligibleKey()
  if (!key || key !== pendingKey) return
  const seq = ++pendingSeq
  const silent = Boolean(opts.silent)
  if (!silent) pendingLoading.value = true
  try {
    // 后端契约：GET /pending-questions → { items, total }
    const res = await api.get<PendingQuestionsResult>('/pending-questions')
    if (seq !== pendingSeq) return
    const items = Array.isArray(res?.items) ? res.items : []
    const total = Number(res?.total)
    pendingItems.value = items
    pendingTotal.value = Number.isFinite(total) ? Math.max(0, total) : items.length
    pendingLoaded.value = true
    pendingError.value = ''
  } catch (e: any) {
    if (seq !== pendingSeq) return
    // 401 由 request 统一触发 orbit:unauthorized 登出；其余错误在已有数据时静默保留
    if (e?.status === 401) return
    if (!silent || !pendingLoaded.value) pendingError.value = errText(e) || '加载失败'
  } finally {
    if (seq === pendingSeq) pendingLoading.value = false
  }
}

function syncPending() {
  const key = pendingEligibleKey()
  if (key === pendingKey) return
  pendingKey = key
  stopPendingPolling()
  pendingSeq++
  pendingOpen.value = false
  pendingItems.value = []
  pendingTotal.value = 0
  pendingLoading.value = false
  pendingLoaded.value = false
  pendingError.value = ''
  if (!key) return
  void loadPendingQuestions()
  pendingTimer = window.setInterval(() => {
    void loadPendingQuestions({ silent: true })
  }, PENDING_POLL_MS)
}

function togglePending() {
  pendingOpen.value = !pendingOpen.value
  if (pendingOpen.value) {
    void loadPendingQuestions({ silent: pendingLoaded.value })
  }
}

function closePending() {
  pendingOpen.value = false
}

// 数量归零（已全部回答）时收起面板并隐藏入口，有新问题再出现
watch(pendingTotal, (n) => {
  if (n <= 0) pendingOpen.value = false
})

async function openPendingItem(item: PendingQuestionItem) {
  pendingOpen.value = false
  await router.push(pendingTargetPath(item))
}

function isPendingRelevant(detail: any): boolean {
  const type = String(detail?.type || detail?.event || '')
  if (!type) return false
  if (/chat|question|ask/i.test(type)) return true
  if (type === 'goal.updated' || type === 'project.updated') return true
  return /draft/i.test(type)
}

function onOrbitEvent(ev: Event) {
  if (!pendingKey) return
  const detail = (ev as CustomEvent).detail
  if (!isPendingRelevant(detail)) return
  if (pendingDebounceTimer) window.clearTimeout(pendingDebounceTimer)
  pendingDebounceTimer = window.setTimeout(() => {
    pendingDebounceTimer = undefined
    void loadPendingQuestions({ silent: true })
  }, PENDING_EVENT_DEBOUNCE_MS)
}

function onPendingDocClick(ev: Event) {
  if (!pendingOpen.value) return
  const target = ev.target as Node | null
  if (target && pendingWrap.value?.contains(target)) return
  pendingOpen.value = false
}

function onPendingDocKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape' && pendingOpen.value) pendingOpen.value = false
}

/* ---------- 顶栏通知中心 ---------- */

const NOTIF_POLL_MS = 30000
const NOTIF_EVENT_DEBOUNCE_MS = 500
const NOTIF_LIMIT = 50

// 与待回答提醒一致：未登录、公开页、平台管理员（firm_id 为 null）不显示入口
const notifVisible = computed(() => !isPublic.value && Boolean(auth.token && auth.user && auth.user.firm_id !== null))

const notifOpen = ref(false)
const notifItems = ref<UserNotification[]>([])
const notifUnread = ref(0)
const notifBadgeText = computed(() =>
  notifUnread.value <= 0 ? '' : notifUnread.value > 99 ? '99+' : String(notifUnread.value),
)
const notifLoading = ref(false)
const notifLoaded = ref(false)
const notifError = ref('')
const notifReadingAll = ref(false)
const notifWrap = ref<HTMLElement | null>(null)
let notifSeq = 0
let notifKey = ''
let notifTimer: number | undefined
let notifDebounceTimer: number | undefined

/** 与 SSE 条件一致：公开页、未登录或平台管理员（firm_id 为 null）不请求 */
function notifEligibleKey(): string {
  if (isPublic.value) return ''
  if (!auth.token || !auth.user || auth.user.firm_id === null) return ''
  return `${auth.token}|${auth.user.id}`
}

const NOTIF_SEVERITY_LABEL: Record<string, string> = { info: '提示', warning: '警告', critical: '严重' }

function notifSeverityLabel(severity: string): string {
  return NOTIF_SEVERITY_LABEL[severity] || NOTIF_SEVERITY_LABEL.info
}

/**
 * 通知点击后的站内路径：优先用后端给的 link_path。
 * 缺失时按 target_type + target_id 推导；experiment 只有最近访问的目标才能定位，
 * 定位不到时返回空串（只标记已读，不跳转）。
 */
function notificationTargetPath(item: UserNotification): string {
  const link = String(item.link_path || '').trim()
  if (link) return link
  const id = item.target_id
  if (id === null || id === undefined) return ''
  if (item.target_type === 'goal') return `/goals/${id}`
  if (item.target_type === 'project') return `/projects/${id}`
  if (item.target_type === 'chat') return `/chat/${id}`
  if (item.target_type === 'experiment' && ui.lastGoalId) return `/goals/${ui.lastGoalId}?experiment=${id}`
  return ''
}

function stopNotifPolling() {
  if (notifTimer) {
    window.clearInterval(notifTimer)
    notifTimer = undefined
  }
  if (notifDebounceTimer) {
    window.clearTimeout(notifDebounceTimer)
    notifDebounceTimer = undefined
  }
}

async function loadNotifUnread() {
  const key = notifEligibleKey()
  if (!key || key !== notifKey) return
  try {
    const res = await api.get<NotificationUnreadResult>('/notifications/unread-count')
    const unread = Number(res?.unread)
    notifUnread.value = Number.isFinite(unread) ? Math.max(0, Math.floor(unread)) : 0
  } catch (e: any) {
    // 401 由 request 统一触发 orbit:unauthorized 登出；轮询失败静默保留旧值
    if (e?.status === 401) return
  }
}

async function loadNotifications(opts: { silent?: boolean } = {}) {
  const key = notifEligibleKey()
  if (!key || key !== notifKey) return
  const seq = ++notifSeq
  const silent = Boolean(opts.silent)
  if (!silent) notifLoading.value = true
  try {
    // 后端契约：GET /notifications → { items, unread }
    const res = await api.get<NotificationListResult>(`/notifications?limit=${NOTIF_LIMIT}`)
    if (seq !== notifSeq) return
    notifItems.value = Array.isArray(res?.items) ? res.items : []
    const unread = Number(res?.unread)
    if (Number.isFinite(unread)) notifUnread.value = Math.max(0, Math.floor(unread))
    notifLoaded.value = true
    notifError.value = ''
  } catch (e: any) {
    if (seq !== notifSeq) return
    if (e?.status === 401) return
    if (!silent || !notifLoaded.value) notifError.value = errText(e) || '加载失败'
  } finally {
    if (seq === notifSeq) notifLoading.value = false
  }
}

function syncNotifications() {
  const key = notifEligibleKey()
  if (key === notifKey) return
  notifKey = key
  stopNotifPolling()
  notifSeq++
  notifOpen.value = false
  notifItems.value = []
  notifUnread.value = 0
  notifLoading.value = false
  notifLoaded.value = false
  notifError.value = ''
  notifReadingAll.value = false
  if (!key) return
  void loadNotifUnread()
  void loadNotifications()
  notifTimer = window.setInterval(() => {
    // 页面在后台时不轮询，省掉无意义请求
    if (document.hidden) return
    void loadNotifUnread()
  }, NOTIF_POLL_MS)
}

function toggleNotifications() {
  notifOpen.value = !notifOpen.value
  if (notifOpen.value) {
    void loadNotifUnread()
    void loadNotifications({ silent: notifLoaded.value })
  }
}

/** 标记若干条通知已读：先写后端，再弱化本地条目并同步未读数 */
async function markNotificationsRead(ids: number[]): Promise<boolean> {
  if (!ids.length) return true
  try {
    const res = await api.post<NotificationReadResult>('/notifications/read', { ids })
    const set = new Set(ids)
    notifItems.value = notifItems.value.map((n) =>
      set.has(n.id) && n.state === 'unread' ? { ...n, state: 'read' as const } : n,
    )
    const updated = Number(res?.updated)
    const dec = Number.isFinite(updated) ? Math.max(0, Math.floor(updated)) : ids.length
    notifUnread.value = Math.max(0, notifUnread.value - dec)
    return true
  } catch (e: any) {
    if (e?.status !== 401) notifError.value = errText(e) || '标记已读失败'
    return false
  }
}

async function openNotification(item: UserNotification) {
  if (item.state === 'unread') await markNotificationsRead([item.id])
  const path = notificationTargetPath(item)
  notifOpen.value = false
  if (path) await router.push(path)
}

async function readAllNotifications() {
  if (notifReadingAll.value) return
  notifReadingAll.value = true
  try {
    await api.post<NotificationReadResult>('/notifications/read', { all: true })
    notifItems.value = notifItems.value.map((n) => (n.state === 'unread' ? { ...n, state: 'read' as const } : n))
    notifUnread.value = 0
    await Promise.all([loadNotifUnread(), loadNotifications({ silent: true })])
  } catch (e: any) {
    if (e?.status !== 401) notifError.value = errText(e) || '标记已读失败'
  } finally {
    notifReadingAll.value = false
  }
}

function onNotifDocClick(ev: Event) {
  if (!notifOpen.value) return
  const target = ev.target as Node | null
  if (target && notifWrap.value?.contains(target)) return
  notifOpen.value = false
}

function onNotifDocKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape' && notifOpen.value) notifOpen.value = false
}

function onNotifEvent() {
  if (!notifKey) return
  if (notifDebounceTimer) window.clearTimeout(notifDebounceTimer)
  notifDebounceTimer = window.setTimeout(() => {
    notifDebounceTimer = undefined
    void loadNotifUnread()
    // 桌面端：新通知带 severity 时弹系统通知
    void desktopNotifyNew().catch(() => {})
  }, NOTIF_EVENT_DEBOUNCE_MS)
}

/** 桌面端系统通知：轮询到新的未读通知时调用 window.orbitDesktop.notify（网页版无此对象，跳过） */
let lastNotifIdSeen = 0
async function desktopNotifyNew() {
  const desk = (window as any).orbitDesktop
  if (!desk || typeof desk.notify !== 'function') return
  const res = await api.get<NotificationListResult>(`/notifications?limit=5`)
  const items = Array.isArray(res?.items) ? res.items : []
  const fresh = items.filter((n) => n.id > lastNotifIdSeen && n.state === 'unread')
  if (lastNotifIdSeen === 0) {
    lastNotifIdSeen = items.reduce((m, n) => Math.max(m, n.id), 0)
    return
  }
  for (const n of fresh.slice(0, 3)) {
    try {
      desk.notify(n.title || 'Orbit 通知', n.body || '', n.link_path || '')
    } catch {
      /* ignore */
    }
  }
  if (items.length) lastNotifIdSeen = Math.max(lastNotifIdSeen, items.reduce((m, n) => Math.max(m, n.id), 0))
}

const updateAvailable = ref(false)
let currentBuild = ''
let buildTimer: number | undefined

async function checkBuild() {
  try {
    const res = await fetch(getApiBase() + '/api/v1/meta/build', { cache: 'no-store' })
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
  if (document.hidden) return
  void checkBuild()
  void loadNotifUnread()
  if (notifOpen.value) void loadNotifications({ silent: true })
}

function syncTopbarHeight() {
  const el = topbarRef.value
  if (!el) return
  const h = Math.ceil(el.getBoundingClientRect().height)
  document.documentElement.style.setProperty('--topbar-h', `${h}px`)
}

onMounted(async () => {
  syncTopbarHeight()
  if (typeof ResizeObserver !== 'undefined' && topbarRef.value) {
    topbarObserver = new ResizeObserver(syncTopbarHeight)
    topbarObserver.observe(topbarRef.value)
  }
  window.addEventListener('resize', syncTopbarHeight)
  window.addEventListener('resize', onNavViewportResize)
  window.addEventListener('orbit:unauthorized', onUnauthorized)
  window.addEventListener('orbit:event', onOrbitEvent)
  document.addEventListener('mousedown', onPendingDocClick)
  window.addEventListener('keydown', onPendingDocKeydown)
  window.addEventListener('orbit:event', onNotifEvent)
  document.addEventListener('mousedown', onNotifDocClick)
  window.addEventListener('keydown', onNotifDocKeydown)
  void checkBuild()
  buildTimer = window.setInterval(checkBuild, 30000)
  document.addEventListener('visibilitychange', onVisibilityChange)
  // 桌面端：点击系统通知后主进程通知页面跳转
  const deskNav = (window as any).orbitDesktop
  if (deskNav && typeof deskNav.onNavigate === 'function') {
    deskNav.onNavigate((path: string) => {
      if (path && route.path !== path) void router.push(path)
    })
  }
  await auth.restore()
  if (auth.token) {
    await auth.loadAccounts()
    await settings.load()
    startSse()
  }
  syncPending()
  syncNotifications()
})

// 登录 / 退出 / 恢复会话 / 切换身份 / 进入或离开公开页时重新同步提醒状态
watch(
  () => [auth.token, auth.user?.id ?? null, auth.user?.firm_id ?? null, isPublic.value] as const,
  () => {
    syncPending()
    syncNotifications()
  },
)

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
  topbarObserver?.disconnect()
  topbarObserver = null
  window.removeEventListener('resize', syncTopbarHeight)
  window.removeEventListener('resize', onNavViewportResize)
  if (buildTimer) window.clearInterval(buildTimer)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  stopSse?.()
  window.removeEventListener('orbit:unauthorized', onUnauthorized)
  window.removeEventListener('orbit:event', onOrbitEvent)
  document.removeEventListener('mousedown', onPendingDocClick)
  window.removeEventListener('keydown', onPendingDocKeydown)
  stopPendingPolling()
  pendingKey = ''
  pendingSeq++
  stopNotifPolling()
  notifKey = ''
  notifSeq++
})

async function switchIdentity(id: number) {
  const acc = auth.accounts.find((a) => a.id === id)
  if (!acc || acc.id === auth.user?.id) return
  try {
    await auth.loginDemo(acc)
    await settings.load(true)
    syncPending()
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
  else if (key === 'wiki') await router.push('/wiki')
  else if (key === 'admin') await router.push('/admin')
}

async function logout() {
  auth.logout()
  await router.push('/login')
}
</script>

<style scoped>
.brand {
  display: flex;
  align-items: center;
  gap: 8px;
}
.side-toggle {
  margin-left: auto;
  width: 26px;
  height: 24px;
  font-size: 13px;
}
.shell.nav-collapsed .side-toggle {
  margin: 0 auto;
}
.topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1 1 auto;
  min-width: 0;
}
.topbar-left .page-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nav-toggle {
  flex: 0 0 auto;
  width: 30px;
  height: 28px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid #d7e0ec;
  border-radius: 7px;
  background: #fff;
  color: #42546c;
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}
.nav-toggle:hover {
  background: #eef3ff;
  color: #2455cc;
  border-color: #c5d6f7;
}
.sidebar,
.main {
  transition: width 0.18s ease, margin-left 0.18s ease, padding 0.18s ease;
}
.shell.nav-collapsed .sidebar {
  width: 64px;
  padding: 24px 8px;
}
.shell.nav-collapsed .brand-name,
.shell.nav-collapsed .brand-sub,
.shell.nav-collapsed .nav-label,
.shell.nav-collapsed .side-foot {
  display: none;
}
.shell.nav-collapsed .brand {
  font-size: 20px;
  text-align: center;
}
.shell.nav-collapsed .sidebar nav {
  width: 100%;
}
.shell.nav-collapsed .sidebar nav button {
  padding: 10px 0;
  text-align: center;
  box-shadow: none;
}
.shell.nav-collapsed .main {
  margin-left: 64px;
}
.window-dock {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-right: 2px;
  padding-right: 8px;
  border-right: 1px solid #e3eaf4;
}
.window-dock-item {
  width: 30px;
  height: 28px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid #d7e0ec;
  border-radius: 7px;
  background: #fff;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}
.window-dock-item:hover {
  background: #eef3ff;
  border-color: #c5d6f7;
}
</style>

