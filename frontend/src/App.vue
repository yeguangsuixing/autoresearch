<template>
  <!-- 更新提示放在最外层：登录页等公开页面同样可见（网页版 / 桌面端均适用） -->
  <div v-if="showUpdateBanner" class="update-banner" data-testid="update-banner">
    <span>{{ updateBannerText }}</span>
    <button
      v-if="!isDesktopUpdate || desktopUpdate?.state === 'ui-stale'"
      class="primary"
      data-testid="update-reload"
      @click="reloadForUpdate"
    >{{ updateReloadLabel }}</button>
    <button
      v-if="updaterDownloaded"
      class="primary"
      data-testid="update-install"
      @click="installUpdateNow"
    >立即重启安装</button>
    <button
      v-if="isDesktopUpdate && !updaterDownloaded && updaterState.status !== 'downloading' && updateDownloadUrl"
      class="primary"
      data-testid="update-download"
      @click="openUpdateDownload"
    >下载新版桌面端</button>
    <button
      v-if="showDismissUpdate"
      data-testid="update-dismiss"
      @click="dismissUpdate"
    >稍后</button>
  </div>
  <div
    v-if="connectionStatus === 'offline' || connectionStatus === 'reconnecting'"
    class="conn-banner"
    data-testid="connection-banner"
  >
    <span>{{ connectionBannerText }}</span>
    <button
      class="small"
      data-testid="connection-retry"
      :disabled="connectionChecking"
      @click="retryConnection"
    >{{ connectionChecking ? '检测中…' : '立即重试' }}</button>
  </div>
  <!-- 锁屏遮罩：隐藏页面内容，输入登录密码解锁 -->
  <div v-if="locked" class="lock-screen" data-testid="lock-screen">
    <div class="lock-card">
      <div class="lock-brand"><span class="brand-mark">◉</span> Orbit 已锁定</div>
      <p class="lock-hint">输入当前账号（{{ lockAccountHint }}）的登录密码解锁</p>
      <form class="lock-form" @submit.prevent="unlockScreen">
        <input
          ref="lockInputRef"
          v-model="lockPassword"
          type="password"
          autocomplete="off"
          placeholder="登录密码"
          data-testid="lock-password"
          :disabled="lockChecking"
        />
        <button type="submit" class="primary" data-testid="lock-unlock" :disabled="lockChecking || !lockPassword">
          {{ lockChecking ? '验证中…' : '解锁' }}
        </button>
      </form>
      <p v-if="lockError" class="lock-error" data-testid="lock-error">{{ lockError }}</p>
      <button type="button" class="link small" data-testid="lock-logout" @click="logout">退出登录</button>
    </div>
  </div>
  <div v-if="isPublic" class="public-shell">
    <router-view />
  </div>
  <div v-else class="shell" :class="{ 'nav-collapsed': navCollapsed }">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark">◉</span><span class="brand-name">Orbit</span>
      </div>
      <div class="brand-sub">auto research platform</div>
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
        <button
          class="nav-toggle side-toggle"
          data-testid="nav-collapse-toggle"
          :aria-label="navCollapsed ? '展开菜单' : '折叠菜单'"
          :aria-expanded="!navCollapsed"
          :title="navCollapsed ? '展开菜单' : '折叠菜单'"
          @click="toggleNavCollapsed"
        >
          <span class="side-toggle-icon" aria-hidden="true">{{ navCollapsed ? '»' : '«' }}</span>
          <span v-if="!navCollapsed" class="side-toggle-label">折叠菜单</span>
        </button>
      </footer>
    </aside>
    <main class="main">
      <header ref="topbarRef" class="topbar">
        <div class="topbar-left">
          <b
            v-if="stickyTopbarTitle"
            class="page-title topbar-sticky-title"
            data-testid="topbar-sticky-title"
            :title="stickyTopbarTitle"
          >{{ stickyTopbarTitle }}</b>
          <b v-else class="page-title">{{ route.meta?.title || '项目工作区' }}</b>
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
                  data-testid="notifications-prefs-toggle"
                  @click="notifPrefsOpen = !notifPrefsOpen"
                >{{ notifPrefsOpen ? '收起设置' : '通知设置' }}</button>
                <button
                  class="link small"
                  data-testid="notifications-read-all"
                  :disabled="notifReadingAll || notifUnread <= 0"
                  @click="readAllNotifications"
                >全部已读</button>
              </div>
              <div v-if="notifPrefsOpen" class="notif-prefs" data-testid="notifications-prefs">
                <label class="pref-row">
                  <input type="checkbox" v-model="notifyPrefs.enabled" data-testid="notif-pref-enabled" @change="saveNotifyPrefs" />
                  <span>启用桌面端系统通知</span>
                </label>
                <div class="pref-row pref-wrap">
                  <span class="pref-label">提醒级别</span>
                  <label><input type="checkbox" v-model="notifyPrefs.kinds.info" @change="saveNotifyPrefs" /> 提示</label>
                  <label><input type="checkbox" v-model="notifyPrefs.kinds.warning" @change="saveNotifyPrefs" /> 警告</label>
                  <label><input type="checkbox" v-model="notifyPrefs.kinds.critical" @change="saveNotifyPrefs" /> 严重</label>
                </div>
                <div class="pref-row pref-wrap">
                  <label class="pref-dnd">
                    <input type="checkbox" v-model="notifyPrefs.dndEnabled" data-testid="notif-dnd-enabled" @change="saveNotifyPrefs" />
                    <span>免打扰时段</span>
                  </label>
                  <input
                    type="time"
                    v-model="notifyPrefs.dndStart"
                    :disabled="!notifyPrefs.dndEnabled"
                    data-testid="notif-dnd-start"
                    @change="saveNotifyPrefs"
                  />
                  <span>至</span>
                  <input
                    type="time"
                    v-model="notifyPrefs.dndEnd"
                    :disabled="!notifyPrefs.dndEnabled"
                    data-testid="notif-dnd-end"
                    @change="saveNotifyPrefs"
                  />
                </div>
                <p class="pref-hint">
                  免打扰时段内不弹提示/警告通知，严重通知仍会提醒（可在上方关闭严重级别）；1.5 秒内的多条通知合并为一条；可点击通知条目右侧「静音」屏蔽该目标/项目。
                </p>
                <div v-if="mutedTargets.length" class="pref-row pref-wrap">
                  <span class="pref-label">已静音</span>
                  <span v-for="t in mutedTargets" :key="t.key" class="muted-chip">{{ t.label }}</span>
                  <button class="link small" data-testid="notif-clear-mutes" @click="clearMutedTargets">全部恢复</button>
                </div>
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
                      <button
                        v-if="notificationMuteInfo(item)"
                        class="notif-mute"
                        type="button"
                        :title="notificationMuteInfo(item)?.label"
                        data-testid="notification-mute"
                        @click.stop="muteNotificationTarget(item)"
                      >静音</button>
                      <span class="muted notif-time" data-testid="notification-time">{{ fmtDateTime(item.created_at) }}</span>
                    </div>
                    <p class="notif-body" data-testid="notification-body">{{ item.body }}</p>
                    <span v-if="notificationTargetPath(item)" class="notif-go" data-testid="notification-open">查看 ›</span>
                  </div>
                </li>
              </ul>
            </div>
          </div>
          <a
            v-if="desktopDownloadUrl && !isDesktopClient"
            class="soft desktop-download"
            :href="desktopDownloadUrl"
            :download="desktopDownloadName"
            data-testid="desktop-download-link"
            :title="desktopDownloadTitle"
          >
            <span aria-hidden="true">⬇</span>
            <span>桌面端</span>
            <small v-if="desktopLatestVersion" class="desktop-download-ver">v{{ desktopLatestVersion }}</small>
          </a>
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
  <ChangePasswordDialog v-model="forcedPwdOpen" :forced="true" />
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
import { activeMenuForPath, buildNavMenu } from './utils/navMenu'
import { useSettingsStore } from './stores/settings'
import { useUiStore } from './stores/ui'
import { useWindowsStore } from './stores/windows'
import { identityAccounts as identityAccountsOf } from './utils/identity'
import { errText, fmtDateTime } from './utils/format'
import {
  normalizeNotifyPrefs,
  shouldDesktopNotify,
  notifyTargetOf,
  type NotificationPrefs,
} from './utils/notifyPrefs'
import { usePolling } from './utils/usePolling'
import { setPageTitle } from './utils/pageTitle'
import { clearTopbarStickyTitle, useTopbarTitle } from './composables/useTopbarTitle'

const pwdOpen = ref(false)
// 首次登录强制改密：管理员创建账号/重置密码后 must_change_password=true，登录后必须改密
const forcedPwdOpen = ref(false)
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

const isPublic = computed(() => Boolean(route.meta?.public))
const menu = computed(() => buildNavMenu(auth.user))
const activeMenu = computed(() => activeMenuForPath(route.path))

/* ---------- 浏览器标签页标题 / 顶栏滚动置顶标题 ---------- */

const { stickyTitle: stickyTopbarTitle } = useTopbarTitle()

// 路由切换时重置顶栏置顶标题并设置默认标签页标题；数据页面加载完成后可再覆盖为更具体的名称
watch(
  () => [route.fullPath ?? route.path, route.meta?.title] as const,
  () => {
    clearTopbarStickyTitle()
    setPageTitle(String(route.meta?.title || '项目工作区'))
  },
  { immediate: true },
)

let stopSse: (() => void) | null = null

/* ---------- 锁屏：隐藏界面内容，重新验证登录密码后解锁 ---------- */

const locked = ref(false)
const lockPassword = ref('')
const lockError = ref('')
const lockChecking = ref(false)
const lockInputRef = ref<HTMLInputElement | null>(null)
const lockAccountHint = computed(() => auth.user?.email || auth.user?.name || '当前账号')

async function unlockScreen() {
  const email = auth.user?.email || ''
  const password = lockPassword.value
  if (!email || !password || lockChecking.value) return
  lockChecking.value = true
  lockError.value = ''
  try {
    // 用登录接口重新校验密码：成功即解锁，不更换当前令牌
    await api.post('/auth/login', { email, password })
    locked.value = false
    lockPassword.value = ''
  } catch (e: any) {
    lockError.value = e?.status === 401 || e?.status === 403 ? '密码不正确' : errText(e) || '验证失败'
    lockPassword.value = ''
  } finally {
    lockChecking.value = false
    nextTick(() => lockInputRef.value?.focus())
  }
}

watch(locked, (v) => {
  if (v) nextTick(() => lockInputRef.value?.focus())
})

/* ---------- 连接状态：SSE 断线退避重连 + 健康探测 + 断线横幅 ---------- */

const connectionStatus = ref<'unknown' | 'online' | 'reconnecting' | 'offline'>('unknown')
const connectionAttempts = ref(0)
const connectionSince = ref(0)
const connectionChecking = ref(false)
let connectionPingSeq = 0
let connectionLostTimer: number | undefined
/** 断线时每 5 秒探活一次（首次触发在 5 秒后，与旧 setInterval 一致） */
const connectionWatchPoll = usePolling(
  () => {
    void checkConnection('watch')
  },
  { interval: 5000, immediate: false },
)

const connectionBannerText = computed(() => {
  if (connectionStatus.value === 'offline') {
    return connectionAttempts.value > 1
      ? `与服务器的连接已断开，正在自动重连（第 ${connectionAttempts.value} 次）…`
      : '与服务器的连接已断开，正在自动重连…'
  }
  if (connectionStatus.value === 'reconnecting') return '与服务器的连接不稳定，正在重连…'
  return ''
})

function pushConnectionToDesktop() {
  const desk = (window as any).orbitDesktop
  const status = connectionStatus.value === 'unknown' ? 'online' : connectionStatus.value
  if (desk && typeof desk.setConnectionState === 'function') {
    try {
      void Promise.resolve(desk.setConnectionState({
        status,
        attempts: connectionAttempts.value,
        since: connectionSince.value,
      })).catch(() => {})
    } catch {
      /* ignore */
    }
  }
}

async function pingServerHealth(): Promise<boolean> {
  const ctrl = new AbortController()
  const timer = window.setTimeout(() => ctrl.abort(), 5000)
  try {
    const res = await fetch(getApiBase() + '/api/v1/monitor/health', { cache: 'no-store', signal: ctrl.signal })
    return res.ok
  } catch {
    return false
  } finally {
    window.clearTimeout(timer)
  }
}

function startConnectionWatch() {
  if (connectionWatchPoll.isRunning()) return
  connectionWatchPoll.start()
}

function stopConnectionWatch() {
  connectionWatchPoll.stop()
}

async function checkConnection(_reason = 'manual') {
  if (connectionChecking.value) return
  connectionChecking.value = true
  const seq = ++connectionPingSeq
  const ok = await pingServerHealth()
  if (seq !== connectionPingSeq) return
  connectionChecking.value = false
  if (ok) {
    const wasDown = connectionStatus.value === 'offline' || connectionStatus.value === 'reconnecting'
    connectionStatus.value = 'online'
    connectionAttempts.value = 0
    connectionSince.value = 0
    stopConnectionWatch()
    pushConnectionToDesktop()
    if (wasDown && auth.token) ElMessage.success('已重新连接服务器')
  } else {
    connectionStatus.value = 'offline'
    if (!connectionSince.value) connectionSince.value = Date.now()
    pushConnectionToDesktop()
    startConnectionWatch()
  }
}

/** SSE 连接状态变化：断开时进入重连提示并由健康探测确认是否离线；恢复后回到在线 */
function onSseState(connected: boolean) {
  ui.sseConnected = connected
  if (connected) {
    const wasDown = connectionStatus.value === 'offline' || connectionStatus.value === 'reconnecting'
    connectionStatus.value = 'online'
    connectionAttempts.value = 0
    connectionSince.value = 0
    stopConnectionWatch()
    pushConnectionToDesktop()
    if (wasDown) ElMessage.success('已重新连接服务器')
    return
  }
  if (!auth.token || isPublic.value) return
  connectionAttempts.value += 1
  if (connectionStatus.value === 'online' || connectionStatus.value === 'unknown') {
    connectionStatus.value = 'reconnecting'
  }
  if (!connectionSince.value) connectionSince.value = Date.now()
  pushConnectionToDesktop()
  startConnectionWatch()
  if (connectionLostTimer) window.clearTimeout(connectionLostTimer)
  connectionLostTimer = window.setTimeout(() => {
    connectionLostTimer = undefined
    void checkConnection('sse-lost')
  }, 1500)
}

function retryConnection() {
  if (auth.token && auth.user && auth.user.firm_id !== null) startSse()
  void checkConnection('manual')
}

function startSse() {
  stopSse?.()
  stopSse = null
  if (!auth.token || !auth.user || auth.user.firm_id === null) return
  stopSse = connectEvents(
    auth.token,
    (ev) => window.dispatchEvent(new CustomEvent('orbit:event', { detail: ev })),
    (connected) => onSseState(connected),
    (attempt) => {
      connectionAttempts.value = Math.max(connectionAttempts.value, attempt)
      pushConnectionToDesktop()
    },
  )
}

async function onUnauthorized() {
  stopSse?.()
  stopSse = null
  auth.logout()
  settings.resetLocal()
  if (route.path !== '/login') await router.push('/login')
}

/** 后端响应头 X-Access-Token 下发滑动续期令牌：同步到 auth store（触发 SSE 重连等） */
function onTokenRenewed(ev: Event) {
  const detail = (ev as CustomEvent<string>).detail
  if (typeof detail === 'string' && detail) auth.replaceToken(detail)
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
let pendingDebounceTimer: number | undefined
/** 待回答问题每 30 秒静默轮询（首次在 30 秒后；syncPending 会先立即加载一次） */
const pendingPoll = usePolling(
  () => {
    void loadPendingQuestions({ silent: true })
  },
  { interval: PENDING_POLL_MS, immediate: false },
)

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
  pendingPoll.stop()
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
    syncPendingToDesktop()
  } catch (e: any) {
    if (seq !== pendingSeq) return
    // 401 由 request 统一触发 orbit:unauthorized 登出；其余错误在已有数据时静默保留
    if (e?.status === 401) return
    if (!silent || !pendingLoaded.value) pendingError.value = errText(e) || '加载失败'
  } finally {
    if (seq === pendingSeq) pendingLoading.value = false
  }
}

/**
 * 桌面端：把当前待回答问题同步给主进程（托盘菜单、任务栏角标、新问题系统通知）。
 * 网页版无 orbitDesktop.syncPending，直接跳过。
 */
function syncPendingToDesktop() {
  const desk = (window as any).orbitDesktop
  if (!desk || typeof desk.syncPending !== 'function') return
  const items = pendingItems.value.map((item) => {
    const qs = pendingQuestionsOf(item)
    const first = qs[0] || { text: '' }
    const key = `${item.kind}:${item.target_id}:${item.created_at || ''}:${qs.map((q) => q.text).join('|').slice(0, 120)}`
    const opts = Array.isArray(first.options) ? first.options.map((o: any) => (typeof o === 'string' ? o : o?.label || o?.text || '')).filter(Boolean) : []
    const optsText = qs.length
      ? qs.map((q, i) => `${qs.length > 1 ? `${i + 1}. ` : ''}${q.text}`).join('\n')
      : first.text
    return {
      key,
      kind: item.kind,
      targetId: item.target_id,
      title: item.title || '',
      question: first.text || '',
      // 全部问题原文（多问题时用于拼接回答）+ 问题数/可选项数，供桌面端决定是否可「快捷回答」
      questionText: optsText,
      questionCount: qs.length,
      questionId: String(item.question_id || ''),
      options: opts,
      // 第一题有可选项才提供快捷按钮；无选项的问题需用户自行输入，只能打开主窗口回答
      quickAnswer: qs.length === 1 && opts.length > 0,
      path: pendingTargetPath(item),
    }
  })
  void desk.syncPending(items).catch(() => {})
  syncQuickTargetsToDesktop()
}

// 待回答问题数量变化时同步桌面端角标/托盘/系统通知
watch(pendingTotal, () => syncPendingToDesktop())

watch(pendingItems, () => syncPendingToDesktop())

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
  pendingPoll.start()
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

/* ---------- 桌面端实验监控同步（置顶监控小窗 / 托盘） ---------- */

const MONITOR_POLL_MS = 10000
const MONITOR_EVENT_DEBOUNCE_MS = 600
let monitorKey = ''
let monitorEventTimer: number | undefined
/** 桌面端实验监控每 10 秒同步（首次在 10 秒后；syncMonitor 会先立即加载一次） */
const monitorPoll = usePolling(
  () => {
    void loadMonitor()
  },
  { interval: MONITOR_POLL_MS, immediate: false },
)

function monitorEligibleKey(): string {
  if (isPublic.value) return ''
  if (!auth.token || !auth.user || auth.user.firm_id === null) return ''
  return `${auth.token}|${auth.user.id}`
}

async function loadMonitor() {
  const desk = (window as any).orbitDesktop
  if (!desk || typeof desk.syncMonitor !== 'function') return
  if (!monitorKey || monitorEligibleKey() !== monitorKey) return
  try {
    const data = await api.get('/monitor/active')
    if (!monitorKey || monitorEligibleKey() !== monitorKey) return
    monitorSnapshot = data || null
    await desk.syncMonitor(data || {})
    syncQuickTargetsToDesktop()
  } catch {
    /* 网络抖动不打扰；轮询会自动重试 */
  }
}

function stopMonitorPolling() {
  monitorPoll.stop()
  if (monitorEventTimer) {
    window.clearTimeout(monitorEventTimer)
    monitorEventTimer = undefined
  }
}

function syncMonitor() {
  const desk = (window as any).orbitDesktop
  if (!desk || typeof desk.syncMonitor !== 'function') return
  const key = monitorEligibleKey()
  if (key === monitorKey) return
  monitorKey = key
  stopMonitorPolling()
  if (!key) {
    monitorSnapshot = null
    try {
      void Promise.resolve(desk.syncMonitor(null)).catch(() => {})
    } catch {
      /* ignore */
    }
    syncQuickTargetsToDesktop()
    return
  }
  void loadMonitor()
  monitorPoll.start()
}

function scheduleMonitorRefresh() {
  if (!monitorKey) return
  if (monitorEventTimer) window.clearTimeout(monitorEventTimer)
  monitorEventTimer = window.setTimeout(() => {
    monitorEventTimer = undefined
    void loadMonitor()
  }, MONITOR_EVENT_DEBOUNCE_MS)
}

function onOrbitEvent(ev: Event) {
  // SSE 事件无论是否登录/待回答都先安排实验监控刷新（无需等 10 秒轮询）
  const detail0 = (ev as CustomEvent).detail
  const type0 = String(detail0?.type || detail0?.event || '')
  if (/goal\.|experiment|project\.|chat|question/i.test(type0)) scheduleMonitorRefresh()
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
// 桌面端系统通知偏好：分类开关 / 免打扰时段 / 静音目标项目 / 聚合窗口（持久化到桌面端配置）
const notifPrefsOpen = ref(false)
const notifyPrefs = ref<NotificationPrefs>(normalizeNotifyPrefs({}))
const mutedTargets = computed(() => {
  const p = notifyPrefs.value
  const goByName = new Map<number, string>()
  const projByName = new Map<number, string>()
  for (const it of notifItems.value) {
    const { goalId, projectId } = notifyTargetOf(it)
    if (goalId && !goByName.has(goalId)) goByName.set(goalId, `目标 #${goalId}${it.target_type === 'goal' ? '：' + (it.title || '') : ''}`)
    if (projectId && !projByName.has(projectId)) projByName.set(projectId, `项目 #${projectId}：${it.title || ''}`)
  }
  const out: { key: string; label: string }[] = []
  for (const id of p.mutedGoals) out.push({ key: `g${id}`, label: goByName.get(id) || `目标 #${id}` })
  for (const id of p.mutedProjects) out.push({ key: `p${id}`, label: projByName.get(id) || `项目 #${id}` })
  return out
})

function loadNotifyPrefs() {
  const desk = (window as any).orbitDesktop
  if (!desk || typeof desk.getNotifyPrefs !== 'function') return
  try {
    notifyPrefs.value = normalizeNotifyPrefs(desk.getNotifyPrefs() || {})
  } catch {
    /* ignore */
  }
}

function saveNotifyPrefs() {
  const desk = (window as any).orbitDesktop
  notifyPrefs.value = normalizeNotifyPrefs(notifyPrefs.value)
  if (!desk || typeof desk.setNotifyPrefs !== 'function') return
  void Promise.resolve(desk.setNotifyPrefs(notifyPrefs.value)).catch(() => {})
}

function notificationMuteInfo(item: UserNotification): { kind: 'goal' | 'project'; id: number; label: string } | null {
  const { goalId, projectId } = notifyTargetOf(item)
  if (goalId) return { kind: 'goal', id: goalId, label: `静音目标 #${goalId} 的桌面通知` }
  if (projectId) return { kind: 'project', id: projectId, label: `静音项目 #${projectId} 的桌面通知` }
  return null
}

function muteNotificationTarget(item: UserNotification) {
  const info = notificationMuteInfo(item)
  if (!info) return
  const next = normalizeNotifyPrefs(notifyPrefs.value)
  if (info.kind === 'goal') {
    if (!next.mutedGoals.includes(info.id)) next.mutedGoals.push(info.id)
  } else if (!next.mutedProjects.includes(info.id)) next.mutedProjects.push(info.id)
  notifyPrefs.value = next
  saveNotifyPrefs()
  notifPrefsOpen.value = true
  ElMessage.success(`已静音${info.kind === 'goal' ? '目标' : '项目'} #${info.id} 的桌面通知`)
}

function clearMutedTargets() {
  const next = normalizeNotifyPrefs(notifyPrefs.value)
  next.mutedGoals = []
  next.mutedProjects = []
  notifyPrefs.value = next
  saveNotifyPrefs()
}
const notifWrap = ref<HTMLElement | null>(null)
let notifSeq = 0
let notifKey = ''
let notifDebounceTimer: number | undefined
/** 未读数每 30 秒静默轮询；页面在后台时跳过本次（首次在 30 秒后；syncNotifications 会先立即加载一次） */
const notifPoll = usePolling(
  () => {
    if (document.hidden) return
    void loadNotifUnread()
  },
  { interval: NOTIF_POLL_MS, immediate: false },
)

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
  notifPoll.stop()
  if (notifDebounceTimer) {
    window.clearTimeout(notifDebounceTimer)
    notifDebounceTimer = undefined
  }
}

/* ---------- 桌面端快捷处理：托盘面板一键回答 ask_user / 监控小窗暂停恢复 ---------- */

/** 读取 SSE 流到结束（只关心是否收到 done / error，不渲染界面）；用于后台提交答案或控制操作 */
async function consumeStreamQuiet(path: string, body: any): Promise<{ ok: boolean; error: string }> {
  const token = auth.token
  if (!token) return { ok: false, error: '未登录' }
  let done = false
  let error = ''
  try {
    const res = await fetch(getApiBase() + '/api/v1' + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', Authorization: `Bearer ${token}` },
      body: JSON.stringify(body ?? {}),
    })
    if (!res.ok) {
      let detail = `HTTP ${res.status}`
      try {
        const data = await res.json()
        detail = String(data?.detail || detail)
      } catch {
        /* ignore */
      }
      return { ok: false, error: detail }
    }
    const reader = res.body?.getReader()
    if (!reader) return { ok: true, error: '' }
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { value, done: finished } = await reader.read()
      if (finished) break
      buf += decoder.decode(value, { stream: true })
      const parts = buf.split(/\n\n/)
      buf = parts.pop() || ''
      for (const part of parts) {
        const lines = part.split('\n').filter((l) => l.startsWith('data:'))
        for (const line of lines) {
          try {
            const ev = JSON.parse(line.slice(5).trim())
            if (ev?.type === 'done') done = true
            if (ev?.type === 'error') error = String(ev?.error || '对话失败')
          } catch {
            /* ignore malformed */
          }
        }
      }
    }
    return { ok: !error && done, error }
  } catch (e: any) {
    return { ok: false, error: errText(e) }
  }
}

async function handleQuickAnswer(payload: any) {
  const kind = String(payload?.kind || '')
  const targetId = Number(payload?.targetId || 0)
  const answer = String(payload?.answer || '').trim()
  if (!targetId || !answer) return { ok: false, error: '参数不完整' }
  if (auth.user && auth.user.firm_id === null) return { ok: false, error: '平台管理员不支持此操作' }
  const path = kind === 'goal'
    ? `/goals/${targetId}/coordinator/messages/stream`
    : `/projects/chat-drafts/${targetId}/messages/stream`
  // 协调者快捷回答：/pending-questions 填了 question_id（pending.id）时带上，供后端精确匹配提问（过期返回 409）
  const questionId = String(payload?.questionId || '').trim()
  const body = kind === 'goal'
    ? (questionId ? { text: answer, question_id: questionId } : { text: answer })
    : { text: answer, answer, question_id: payload?.questionId || undefined }
  const res = await consumeStreamQuiet(path, body)
  if (res.ok) {
    ElMessage.success(kind === 'goal' ? '已回复协调者' : '已提交回答，Agent 已继续')
    void loadPendingQuestions({ silent: true })
    scheduleMonitorRefresh()
  } else {
    ElMessage.error(res.error || '提交失败，请打开页面回答')
  }
  return res
}

async function handleQuickAction(payload: any) {
  const goalId = Number(payload?.goalId || 0)
  const action = String(payload?.action || '')
  if (!goalId || !['pause', 'resume'].includes(action)) return { ok: false, error: '无效操作' }
  try {
    await api.post(`/goals/${goalId}/${action}`, {})
    ElMessage.success(action === 'pause' ? '已请求暂停派发' : '已请求恢复研究')
    scheduleMonitorRefresh()
    return { ok: true, error: '' }
  } catch (e: any) {
    ElMessage.error(errText(e) || '操作失败')
    return { ok: false, error: errText(e) }
  }
}

/* ---------- 全局快速输入：同步发送对象 + 处理快速发送 ---------- */

let monitorSnapshot: any = null

function syncQuickTargetsToDesktop() {
  const desk = (window as any).orbitDesktop
  if (!desk || typeof desk.syncQuickTargets !== 'function') return
  const out: any[] = []
  const seen = new Set<string>()
  for (const item of pendingItems.value) {
    const key = `pending:${item.kind}:${item.target_id}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push({
      key,
      kind: item.kind,
      id: item.target_id,
      title: item.title || '',
      pending: true,
      questionId: item.question_id || '',
    })
  }
  const goals = Array.isArray(monitorSnapshot?.goals) ? monitorSnapshot.goals : []
  for (const g of goals) {
    const key = `goal:${g.id}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push({ key, kind: 'goal', id: g.id, title: g.name || `目标 #${g.id}`, pending: false })
  }
  void Promise.resolve(desk.syncQuickTargets(out.slice(0, 30))).catch(() => {})
}

async function handleQuickSend(payload: any) {
  const desk = (window as any).orbitDesktop
  const target = payload?.target || {}
  const text = String(payload?.text || '').trim()
  const kind = String(target.kind || '')
  const id = Number(target.id || 0)
  if (!id || !text) return
  let path = ''
  let body: any = { text }
  if (kind === 'draft') {
    path = `/projects/chat-drafts/${id}/messages/stream`
    if (target.pending && target.questionId) body = { text, answer: text, question_id: target.questionId }
  } else if (kind === 'goal') {
    path = `/goals/${id}/coordinator/messages/stream`
    // 目标正处于待回答提问：快捷发送视为对当前提问的回答，带上 question_id 精确匹配（过期返回 409）
    if (target.pending && target.questionId) body = { text, question_id: String(target.questionId) }
  } else {
    return
  }
  const res = await consumeStreamQuiet(path, body)
  if (res.ok) {
    ElMessage.success(`已发送给 ${target.title || ('#' + id)}`)
    void loadPendingQuestions({ silent: true })
    scheduleMonitorRefresh()
  } else {
    ElMessage.error(res.error || '快速发送失败')
    desk?.notify?.('快速发送失败', res.error || '请打开主窗口检查', target.kind === 'goal' ? `/goals/${id}` : `/chat/${id}`)
  }
}

/** 桌面端：把未读通知数 + 最近未读通知（托盘快捷面板展示）同步给主进程 */
function syncNotifUnreadToDesktop() {
  const desk = (window as any).orbitDesktop
  if (!desk || typeof desk.setUnread !== 'function') return
  const items = notifItems.value
    .filter((n) => n.state === 'unread')
    .slice(0, 6)
    .map((n) => ({
      id: n.id,
      title: n.title,
      body: n.body,
      severity: n.severity,
      created_at: n.created_at,
      link_path: n.link_path || notificationTargetPath(n),
    }))
  try {
    desk.setUnread(notifUnread.value, items)
  } catch {
    /* ignore */
  }
}

async function loadNotifUnread() {
  const key = notifEligibleKey()
  if (!key || key !== notifKey) return
  try {
    const res = await api.get<NotificationUnreadResult>('/notifications/unread-count')
    const unread = Number(res?.unread)
    notifUnread.value = Number.isFinite(unread) ? Math.max(0, Math.floor(unread)) : 0
    syncNotifUnreadToDesktop()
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
    if (Number.isFinite(unread)) {
      notifUnread.value = Math.max(0, Math.floor(unread))
      syncNotifUnreadToDesktop()
    }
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
  syncNotifUnreadToDesktop()
  notifLoading.value = false
  notifLoaded.value = false
  notifError.value = ''
  notifReadingAll.value = false
  lastNotifIdSeen = 0
  if (!key) return
  void loadNotifUnread()
  void loadNotifications()
  notifPoll.start()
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
    syncNotifUnreadToDesktop()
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
    syncNotifUnreadToDesktop()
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

/**
 * 桌面端系统通知：收到新通知事件 / 轮询发现新的未读通知时调用 window.orbitDesktop.notify。
 * 网页版无 orbitDesktop，直接跳过。传入 notificationId 与 severity：点击通知后主进程回传
 * { path, notificationId }，前端把该条标记已读并跳转；critical 级别由主进程按高优先级展示。
 */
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
  for (const n of fresh.slice(0, 10)) {
    const decision = shouldDesktopNotify(notifyPrefs.value, n, new Date())
    if (!decision.notify) continue
    try {
      desk.notify(n.title || 'Orbit 通知', n.body || '', n.link_path || notificationTargetPath(n), {
        notificationId: n.id,
        severity: n.severity || 'info',
        kind: n.kind || '',
        targetType: n.target_type || '',
        targetId: n.target_id || 0,
      })
    } catch {
      /* ignore */
    }
  }
  if (items.length) lastNotifIdSeen = Math.max(lastNotifIdSeen, items.reduce((m, n) => Math.max(m, n.id), 0))
}

/** 桌面端：点击系统通知后主进程回传路径（或 { path, notificationId }），跳转并标记该通知已读 */
async function onDesktopNavigate(payload: any) {
  const path = typeof payload === 'string' ? payload : String(payload?.path || '')
  const nid = payload && typeof payload === 'object' ? Number(payload.notificationId || 0) : 0
  if (nid > 0) {
    const local = notifItems.value.find((n) => n.id === nid)
    if (!local || local.state === 'unread') await markNotificationsRead([nid])
  }
  if (path && route.path !== path) await router.push(path)
}

// 桌面端：未读通知列表变化时同步给主进程（托盘快捷面板展示最近未读）
watch(
  () => notifItems.value.filter((n) => n.state === 'unread').map((n) => n.id).join(','),
  () => syncNotifUnreadToDesktop(),
)

const updateAvailable = ref(false)
/** 桌面端专用：服务器界面 / 桌面端版本提示的状态（非桌面端始终为 null） */
const desktopUpdate = ref<{
  state: string
  localBuild?: string
  remoteBuild?: string
  latestVersion?: string
  minVersion?: string
  downloadUrl?: string
  currentVersion?: string
} | null>(null)
let currentBuild = ''
/** 版本/构建检查每 30 秒一次（首次在 30 秒后；onMounted 会先立即检查一次） */
const buildPoll = usePolling(
  () => {
    void checkBuild()
  },
  { interval: 30000, immediate: false },
)
/** 静默自动更新状态（由主进程 electron-updater 推送）：status: checking / downloading / downloaded / idle / error */
const updaterState = ref<{
  enabled?: boolean
  status?: string
  version?: string
  percent?: number
  message?: string
  feed?: string
  currentVersion?: string
}>({})

/** 运行模式：桌面端内置界面（app://）显示桌面端更新横幅；服务器托管页面（网页版 / 远程回退界面）显示刷新横幅 */
const isDesktopBundle = computed(
  () => Boolean((window as any).__ORBIT_DESKTOP__) && window.location.protocol === 'app:',
)
const updaterDownloaded = computed(
  () => isDesktopBundle.value && updaterState.value?.status === 'downloaded',
)
const updaterDownloading = computed(
  () => isDesktopBundle.value && updaterState.value?.status === 'downloading',
)
const updaterBanner = computed(() => updaterDownloaded.value || updaterDownloading.value)
const isDesktopUpdate = computed(
  () =>
    isDesktopBundle.value &&
    ((Boolean(desktopUpdate.value) && updateAvailable.value) || updaterBanner.value),
)
/** 是否显示更新横幅：桌面端有自动更新进度/已下载时优先显示；否则沿用服务器版本策略提示 */
const showUpdateBanner = computed(() => {
  if (!isDesktopBundle.value) return updateAvailable.value
  const u = updaterState.value || {}
  if (u.status === 'downloaded') return updateDismissedKey !== `updater:${u.version || ''}`
  if (u.status === 'downloading') return true
  return Boolean(updateAvailable.value && desktopUpdate.value)
})
const showDismissUpdate = computed(
  () => updaterDownloaded.value || (isDesktopUpdate.value && Boolean(desktopUpdate.value)),
)
const updateBannerText = computed(() => {
  const u = updaterState.value || {}
  if (isDesktopBundle.value && u.status === 'downloaded') {
    return `桌面端新版本 ${u.version || ''} 已下载完成（当前 ${u.currentVersion || ''}），退出时自动静默安装`
  }
  if (isDesktopBundle.value && u.status === 'downloading') {
    return `正在后台静默下载桌面端新版本 ${u.version || ''}（${Math.round(Number(u.percent) || 0)}%）`
  }
  const d = desktopUpdate.value
  if (!isDesktopBundle.value || !d) return '系统已更新'
  if (d.state === 'unsupported') {
    return `服务器要求升级桌面端（当前 ${d.currentVersion || ''} → 最低 ${d.minVersion || ''}）`
  }
  if (d.state === 'desktop-outdated') {
    return `桌面端有新版本 ${d.latestVersion || ''}（当前 ${d.currentVersion || ''}）`
  }
  return `服务器界面已更新（本地 ${d.localBuild || ''} → 服务器 ${d.remoteBuild || ''}）`
})
const updateReloadLabel = computed(() => {
  const d = desktopUpdate.value
  if (d && d.state === 'ui-stale') return '改用服务器界面'
  return '点击刷新'
})
const updateDownloadUrl = computed(() => desktopUpdate.value?.downloadUrl || '')

/** 桌面端版本握手：拿到服务器 /api/v1/meta/build 响应后比较本地界面构建与桌面端版本 */
function applyDesktopPolicy(data: any) {
  if (!isDesktopBundle.value) return
  const deskApi = (window as any).orbitDesktop
  const cfg = deskApi && typeof deskApi.getConfig === 'function' ? deskApi.getConfig() || {} : {}
  if (cfg && cfg.updater) updaterState.value = cfg.updater
  const localBuild = String(cfg.localUiBuild || cfg.uiBuild || (window as any).__ORBIT_UI_BUILD__ || '')
  const remoteBuild = String(data?.build || '')
  const policy = data?.desktop && typeof data.desktop === 'object' ? data.desktop : {}
  const currentVersion = String(deskApi?.version || cfg.version || (window as any).__ORBIT_DESKTOP_VERSION__ || '')
  const latestVersion = String(policy.latest_version || '')
  const minVersion = String(policy.min_version || '')
  const downloadUrl = String(policy.download_url || '')
  let next: NonNullable<typeof desktopUpdate.value> | null = null
  if (minVersion && compareSemver(currentVersion, minVersion) < 0) {
    next = { state: 'unsupported', minVersion, latestVersion, downloadUrl, currentVersion, remoteBuild, localBuild }
  } else if (latestVersion && compareSemver(currentVersion, latestVersion) < 0) {
    next = { state: 'desktop-outdated', latestVersion, minVersion, downloadUrl, currentVersion, remoteBuild, localBuild }
  } else if (remoteBuild && remoteBuild !== 'unknown' && localBuild && remoteBuild !== localBuild) {
    next = { state: 'ui-stale', remoteBuild, localBuild, downloadUrl, currentVersion, latestVersion, minVersion }
  }
  desktopUpdate.value = next
  updateAvailable.value = next !== null && updateDismissedKey !== updateKeyOf(next)
}

let updateDismissedKey = ''
function updateKeyOf(d: { state: string; remoteBuild?: string; latestVersion?: string; minVersion?: string }): string {
  return `${d.state}:${d.remoteBuild || ''}:${d.latestVersion || ''}:${d.minVersion || ''}`
}

function compareSemver(a: string, b: string): number {
  const pa = String(a || '').replace(/^v/i, '').split('.').map((x) => parseInt(x, 10) || 0)
  const pb = String(b || '').replace(/^v/i, '').split('.').map((x) => parseInt(x, 10) || 0)
  const len = Math.max(pa.length, pb.length)
  for (let i = 0; i < len; i += 1) {
    const x = pa[i] || 0
    const y = pb[i] || 0
    if (x !== y) return x > y ? 1 : -1
  }
  return 0
}

/** 桌面端安装包下载信息（服务端 /api/v1/meta/build 的 desktop 策略），供网页版右上角下载入口使用 */
const desktopDownloadUrl = ref('')
const desktopLatestVersion = ref('')
const isDesktopClient = computed(() => Boolean((window as any).__ORBIT_DESKTOP__))
const desktopDownloadName = computed(() => {
  const url = desktopDownloadUrl.value
  if (!url) return 'Orbit-Setup.exe'
  try {
    const last = new URL(url, window.location.origin).pathname.split('/').pop() || ''
    return decodeURIComponent(last) || 'Orbit-Setup.exe'
  } catch {
    return 'Orbit-Setup.exe'
  }
})
const desktopDownloadTitle = computed(() =>
  desktopLatestVersion.value ? `下载 Orbit 桌面端 v${desktopLatestVersion.value} 安装包` : '下载 Orbit 桌面端安装包',
)

async function checkBuild() {
  try {
    const res = await fetch(getApiBase() + '/api/v1/meta/build', { cache: 'no-store' })
    if (!res.ok) return
    const data = await res.json()
    const policy = data?.desktop && typeof data.desktop === 'object' ? data.desktop : null
    if (policy) {
      desktopDownloadUrl.value = String(policy.download_url || '')
      desktopLatestVersion.value = String(policy.latest_version || '')
    }
    const id = String(data.build || '')
    if (!id || id === 'unknown') return
    applyDesktopPolicy(data)
    if (!isDesktopBundle.value) {
      if (!currentBuild) {
        currentBuild = id
      } else if (id !== currentBuild) {
        updateAvailable.value = true
      }
    }
  } catch {
    /* 网络抖动不打扰用户 */
  }
}

function reloadForUpdate() {
  const d = desktopUpdate.value
  if (isDesktopBundle.value && d && d.state === 'ui-stale') {
    // 桌面端：回退加载服务器托管的最新界面
    const deskApi = (window as any).orbitDesktop
    if (deskApi && typeof deskApi.useRemoteUi === 'function') {
      void deskApi.useRemoteUi()
      return
    }
  }
  window.location.reload()
}

function openUpdateDownload() {
  const url = updateDownloadUrl.value
  if (!url) return
  const deskApi = (window as any).orbitDesktop
  if (deskApi && typeof deskApi.openExternal === 'function') void deskApi.openExternal(url)
  else window.open(url, '_blank', 'noopener')
}

/** 桌面端：立即重启并静默安装已下载的新版本 */
function installUpdateNow() {
  const deskApi = (window as any).orbitDesktop
  if (deskApi && typeof deskApi.installUpdate === 'function') {
    void deskApi.installUpdate()
    return
  }
  openUpdateDownload()
}

function dismissUpdate() {
  // 「稍后」：本轮提示不再出现；服务器构建 / 版本要求变化后会重新提示
  if (updaterDownloaded.value) {
    updateDismissedKey = `updater:${updaterState.value?.version || ''}`
    updateAvailable.value = false
    return
  }
  updateDismissedKey = desktopUpdate.value ? updateKeyOf(desktopUpdate.value) : ''
  updateAvailable.value = false
}

// 桌面端运行状态：生成中的对话数量同步给主进程（阻止系统睡眠 / 托盘提示）
watch(
  () => (auth.token && !isPublic.value ? ui.runningTotal : 0),
  (n) => {
    const desk = (window as any).orbitDesktop
    if (desk && typeof desk.setRunning === 'function') {
      try { desk.setRunning(n) } catch { /* ignore */ }
    }
  },
  { immediate: true },
)

function onVisibilityChange() {
  if (document.hidden) {
    // 切到后台/最小化时，桌面端主动刷新一次未读、待回答与实验监控，避免依赖后台轮询
    if (isDesktopBundle.value) {
      void loadNotifUnread()
      void loadPendingQuestions({ silent: true })
      void loadMonitor()
      void desktopNotifyNew().catch(() => {})
    }
    return
  }
  void checkBuild()
  void loadNotifUnread()
  if (notifOpen.value) void loadNotifications({ silent: true })
  if (isDesktopBundle.value) {
    void loadPendingQuestions({ silent: true })
    void loadMonitor()
  }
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
  window.addEventListener('orbit:token-renewed', onTokenRenewed)
  window.addEventListener('orbit:event', onOrbitEvent)
  document.addEventListener('mousedown', onPendingDocClick)
  window.addEventListener('keydown', onPendingDocKeydown)
  window.addEventListener('orbit:event', onNotifEvent)
  document.addEventListener('mousedown', onNotifDocClick)
  window.addEventListener('keydown', onNotifDocKeydown)
  void checkBuild()
  buildPoll.start()
  document.addEventListener('visibilitychange', onVisibilityChange)
  // 桌面端：点击系统通知后主进程通知页面跳转
  const deskNav = (window as any).orbitDesktop
  if (deskNav && typeof deskNav.onNavigate === 'function') {
    deskNav.onNavigate((payload: any) => {
      void onDesktopNavigate(payload)
    })
  }
  // 桌面端发现新的工具提问时通知页面立刻刷新待回答列表
  if (deskNav && typeof deskNav.onPendingRefresh === 'function') {
    deskNav.onPendingRefresh(() => {
      void loadPendingQuestions({ silent: true })
    })
  }
  // 桌面端实验监控小窗点击刷新：立刻拉取最新监控数据
  if (deskNav && typeof deskNav.onMonitorRefresh === 'function') {
    deskNav.onMonitorRefresh(() => {
      void loadMonitor()
    })
  }
  // 桌面端托盘面板快捷回答 / 监控小窗暂停恢复：主进程转发，渲染进程带令牌执行
  if (deskNav && typeof deskNav.onQuickAnswer === 'function') {
    deskNav.onQuickAnswer((payload: any) => {
      void handleQuickAnswer(payload)
    })
  }
  if (deskNav && typeof deskNav.onQuickAction === 'function') {
    deskNav.onQuickAction((payload: any) => {
      void handleQuickAction(payload)
    })
  }
  // 桌面端多条通知聚合后点击：打开顶栏通知中心
  if (deskNav && typeof deskNav.onOpenNotifications === 'function') {
    deskNav.onOpenNotifications(() => {
      notifOpen.value = true
      void loadNotifUnread()
      void loadNotifications({ silent: notifLoaded.value })
    })
  }
  // 全局快速发送条：发送请求与目标刷新
  if (deskNav && typeof deskNav.onQuickSend === 'function') {
    deskNav.onQuickSend((payload: any) => {
      void handleQuickSend(payload)
    })
  }
  if (deskNav && typeof deskNav.onQuickTargetsRefresh === 'function') {
    deskNav.onQuickTargetsRefresh(() => {
      void loadMonitor()
      void loadPendingQuestions({ silent: true })
      syncQuickTargetsToDesktop()
    })
  }
  // 桌面端锁屏：隐藏界面并要求重新输入登录密码
  if (deskNav && typeof deskNav.onLock === 'function') {
    deskNav.onLock(() => {
      locked.value = true
      lockPassword.value = ''
      lockError.value = ''
    })
  }
  // 桌面端连接状态变化（如主进程健康探测判定离线/恢复）：同步断线横幅
  if (deskNav && typeof deskNav.onConnectionChanged === 'function') {
    deskNav.onConnectionChanged((st: any) => {
      if (!st || !st.status) return
      connectionStatus.value = st.status
      if (st.status === 'online') {
        connectionAttempts.value = 0
        connectionSince.value = 0
      } else {
        if (Number(st.attempts) > connectionAttempts.value) connectionAttempts.value = Number(st.attempts)
        connectionSince.value = Number(st.since) || connectionSince.value || Date.now()
      }
    })
  }
  // 恢复桌面端通知偏好并同步一次（以主进程 config.notifyPrefs 为准）
  loadNotifyPrefs()
  if (deskNav && typeof deskNav.setNotifyPrefs === 'function') {
    try {
      void Promise.resolve(deskNav.setNotifyPrefs(notifyPrefs.value)).catch(() => {})
    } catch {
      /* ignore */
    }
  }
  // 桌面端静默自动更新状态：下载进度 / 下载完成待重启安装
  if (deskNav && typeof deskNav.onUpdaterState === 'function') {
    deskNav.onUpdaterState((s: any) => {
      updaterState.value = s || {}
    })
  }
  if (deskNav && typeof deskNav.getUpdaterState === 'function') {
    try {
      updaterState.value = deskNav.getUpdaterState() || {}
    } catch {
      /* ignore */
    }
  }
  await auth.restore()
  if (auth.token) {
    await auth.loadAccounts()
    await settings.load()
    startSse()
  }
  syncPending()
  syncNotifications()
  syncMonitor()
  // 启动时做一次健康检查（离线时显示断线横幅）；恢复上次停留页面（仅登录态、当前在首页时）
  void checkConnection('boot')
  if (auth.token && route.path === '/' && !isPublic.value) {
    try {
      const saved = localStorage.getItem('orbit.lastRoute') || ''
      if (saved && saved !== '/' && saved !== '/login' && saved.startsWith('/')) await router.replace(saved)
    } catch {
      /* ignore */
    }
  }
})

// 记录最后停留的非公开页面路径，断线重连/重启后回到原页面
watch(
  () => route.fullPath,
  (path) => {
    if (!path || isPublic.value || path.startsWith('/login')) return
    try {
      localStorage.setItem('orbit.lastRoute', path)
    } catch {
      /* ignore */
    }
  },
)

// 登录 / 退出 / 恢复会话 / 切换身份 / 进入或离开公开页时重新同步提醒状态
watch(
  () => [auth.token, auth.user?.id ?? null, auth.user?.firm_id ?? null, isPublic.value] as const,
  () => {
    syncPending()
    syncNotifications()
    syncMonitor()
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

// 首次登录强制改密：登录/恢复会话后若用户带 must_change_password 标记，强制弹改密对话框（不可关闭）
watch(
  () => auth.user?.must_change_password,
  (must) => {
    if (must && auth.token) forcedPwdOpen.value = true
    if (!must) forcedPwdOpen.value = false
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  topbarObserver?.disconnect()
  topbarObserver = null
  window.removeEventListener('resize', syncTopbarHeight)
  window.removeEventListener('resize', onNavViewportResize)
  buildPoll.stop()
  document.removeEventListener('visibilitychange', onVisibilityChange)
  stopSse?.()
  window.removeEventListener('orbit:unauthorized', onUnauthorized)
  window.removeEventListener('orbit:token-renewed', onTokenRenewed)
  window.removeEventListener('orbit:event', onOrbitEvent)
  document.removeEventListener('mousedown', onPendingDocClick)
  window.removeEventListener('keydown', onPendingDocKeydown)
  stopPendingPolling()
  pendingKey = ''
  pendingSeq++
  stopNotifPolling()
  notifKey = ''
  notifSeq++
  stopMonitorPolling()
  monitorKey = ''
  stopConnectionWatch()
  if (connectionLostTimer) {
    window.clearTimeout(connectionLostTimer)
    connectionLostTimer = undefined
  }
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
  else if (key === 'evals') await router.push('/evals')
  else if (key === 'storage') await router.push('/storage')
  else if (key === 'ops') await router.push('/ops')
  else if (key === 'quality') await router.push('/quality')
  else if (key === 'evolution') await router.push('/evolution')
  else if (key === 'wiki') await router.push('/wiki')
  else if (key === 'admin') await router.push('/admin')
}

async function logout() {
  locked.value = false
  lockPassword.value = ''
  lockError.value = ''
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
.side-foot {
  margin-top: auto;
  padding-top: 12px;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
}
.side-toggle {
  width: 100%;
  height: 32px;
  padding: 0 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 12px;
  color: #dbe6f5;
  background: rgba(255, 255, 255, 0.08);
  border-color: rgba(255, 255, 255, 0.16);
}
.side-toggle:hover {
  background: rgba(255, 255, 255, 0.16);
  border-color: rgba(255, 255, 255, 0.3);
  color: #fff;
}
.side-toggle-icon {
  font-size: 15px;
  line-height: 1;
}
.shell.nav-collapsed .side-foot {
  padding-top: 8px;
}
.shell.nav-collapsed .side-toggle {
  width: 100%;
  padding: 0;
  gap: 0;
}
.shell.nav-collapsed .side-toggle-label {
  display: none;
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
.topbar-sticky-title {
  animation: topbar-title-in 0.16s ease-out;
}
@keyframes topbar-title-in {
  from { opacity: 0; transform: translateY(-3px); }
  to { opacity: 1; transform: translateY(0); }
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
.shell.nav-collapsed .nav-label {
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
@media (max-width: 900px) {
  .side-foot .side-toggle {
    width: auto;
  }
}
</style>

