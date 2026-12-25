/**
 * Orbit 桌面端（Electron）主进程 —— 方案 A：本地 UI + 连接远程 Orbit 后端。
 *
 * 职责：
 * - 自定义 app:// 协议托管本地 frontend/dist（界面独立于服务器部署，启动即开）；
 * - 首次启动 / 菜单「切换服务器」弹出设置窗口（setup.html），保存服务器地址到 userData/config.json；
 * - 通过 preload 注入 window.__ORBIT_API_BASE__（远程服务器地址）与 window.__ORBIT_DESKTOP__；
 * - 窗口状态记忆、托盘（最小化到托盘 / 显示 / 切换服务器 / 退出）、原生系统通知；
 * - 外部链接用系统浏览器打开；限制导航只留在 app:// 内；
 * - 通知与工具提问提醒：任务栏角标 / 托盘红点 / 窗口闪关 / 系统通知 / 全局快捷键跳转待回答；
 * - 省电与防休眠：对话生成中阻止系统睡眠，完成后恢复；
 * - 媒体快捷键（上一首/播放/下一首）可被语音输入法（如豆包）识别，用于 Ctrl+Enter 发送/提交回答。
 */
const {
  app,
  BrowserWindow,
  Tray,
  Menu,
  Notification,
  ipcMain,
  shell,
  dialog,
  nativeImage,
  protocol,
  net,
  globalShortcut,
  powerSaveBlocker,
  screen,
} = require('electron')
const path = require('node:path')
const fs = require('node:fs')
const crypto = require('node:crypto')
const { pathToFileURL } = require('node:url')
const { computeTrayPanelPosition } = require('./tray-layout.js')

const APP_NAME = 'Orbit'
const UI_DIR = path.join(__dirname, 'ui')
// 本地界面构建标识：index.html 的 sha256 前 12 位，与服务器 /api/v1/meta/build 的 build 口径一致。
// 服务器升级后 build 不同，主进程据此提示下载新版桌面端，并回退到服务器托管的最新界面。
const LOCAL_UI_BUILD = computeUiBuild()
// 主进程轮询服务器版本策略的间隔（毫秒）
const UPDATE_CHECK_MS = 5 * 60 * 1000
// 服务器返回的桌面端策略缓存（供 preload 同步读取）
let serverPolicy = {}
let updateTimer = null
let updateNoticeShown = false
// 是否已回退到服务器托管的界面（loadURL 到 serverUrl）
let usingRemoteUi = false

function computeUiBuild() {
  try {
    return crypto.createHash('sha256').update(fs.readFileSync(path.join(UI_DIR, 'index.html'))).digest('hex').slice(0, 12)
  } catch {
    return 'unknown'
  }
}
// 支持通过环境变量指定配置文件（便于多实例/自动化冒烟测试）；默认用户数据目录
const CONFIG_FILE = process.env.ORBIT_DESKTOP_CONFIG || path.join(app.getPath('userData'), 'config.json')
const SMOKE_TEST = process.argv.includes('--smoke')
let mainSmokeDone = false

/** @type {{ serverUrl?: string; closeToTray?: boolean; windowBounds?: {x?:number,y?:number,width?:number,height?:number}; maximized?: boolean }} */
let config = {}

function loadConfig() {
  try {
    if (fs.existsSync(CONFIG_FILE)) {
      // 兼容 Windows 记事本/PowerShell 写入的 UTF-8 BOM
      const raw = fs.readFileSync(CONFIG_FILE, 'utf8').replace(/^\uFEFF/, '')
      return JSON.parse(raw)
    }
  } catch {
    /* 损坏的配置按空配置处理 */
  }
  return {}
}

function saveConfig(patch) {
  config = { ...config, ...patch }
  try {
    fs.mkdirSync(path.dirname(CONFIG_FILE), { recursive: true })
    fs.writeFileSync(CONFIG_FILE, JSON.stringify(config, null, 2), 'utf8')
  } catch (e) {
    console.warn('[orbit] save config failed', e)
  }
}

function normalizeServerUrl(raw) {
  let text = String(raw || '').trim()
  if (!text) return ''
  if (!/^[a-z]+:\/\//i.test(text)) text = 'http://' + text
  try {
    const u = new URL(text)
    if (!['http:', 'https:'].includes(u.protocol)) return ''
    return u.origin + u.pathname.replace(/\/+$/, '')
  } catch {
    return ''
  }
}

async function testServer(url) {
  const target = normalizeServerUrl(url)
  if (!target) return { ok: false, error: '地址格式不正确（需 http:// 或 https:// 开头）' }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 6000)
  try {
    const res = await net.fetch(target + '/healthz', { signal: controller.signal })
    if (!res.ok) return { ok: false, error: `服务器返回 HTTP ${res.status}` }
    return { ok: true, url: target }
  } catch (e) {
    return { ok: false, error: '无法连接服务器：' + (e?.message || String(e)) }
  } finally {
    clearTimeout(timer)
  }
}

// ---------- 服务端版本握手 / 更新策略 ----------
function compareVersions(a, b) {
  // 语义化版本比较：只比较数字段，缺段按 0 处理；a>b 返回 1，a<b 返回 -1，相等 0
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

function serverOrigin() {
  return normalizeServerUrl(config.serverUrl)
}

/**
 * 拉取服务器 /api/v1/meta/build，比较本地界面构建与自身的桌面端版本，给出处理建议：
 * - state: 'ok' | 'ui-stale'（服务器界面更新，可回退远程界面）| 'desktop-outdated'（建议下载新版桌面端）
 *          | 'unsupported'（低于最低兼容版本，要求升级）
 * - 兼容旧服务器：响应里没有 desktop 字段时只比较 build，不会报错。
 */
async function checkServerUpdate() {
  const base = serverOrigin()
  if (!base) return { state: 'unknown', localBuild: LOCAL_UI_BUILD }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 8000)
  try {
    const res = await net.fetch(base + '/api/v1/meta/build', { cache: 'no-store', signal: controller.signal })
    if (!res.ok) return { state: 'ok', localBuild: LOCAL_UI_BUILD }
    const data = await res.json()
    const remoteBuild = String(data?.build || '')
    const desktopPolicy = data?.desktop && typeof data.desktop === 'object' ? data.desktop : {}
    serverPolicy = { ...desktopPolicy, remoteBuild, localBuild: LOCAL_UI_BUILD }
    const version = app.getVersion()
    const minVersion = String(desktopPolicy.min_version || '')
    const latestVersion = String(desktopPolicy.latest_version || '')
    if (minVersion && compareVersions(version, minVersion) < 0) {
      return { state: 'unsupported', localBuild: LOCAL_UI_BUILD, remoteBuild, ...desktopPolicy }
    }
    if (latestVersion && compareVersions(version, latestVersion) < 0) {
      return { state: 'desktop-outdated', localBuild: LOCAL_UI_BUILD, remoteBuild, ...desktopPolicy }
    }
    if (remoteBuild && remoteBuild !== 'unknown' && remoteBuild !== LOCAL_UI_BUILD) {
      return { state: 'ui-stale', localBuild: LOCAL_UI_BUILD, remoteBuild, ...desktopPolicy }
    }
    return { state: 'ok', localBuild: LOCAL_UI_BUILD, remoteBuild, ...desktopPolicy }
  } catch {
    // 网络抖动不打扰用户，下次轮询再试
    return { state: 'ok', localBuild: LOCAL_UI_BUILD }
  } finally {
    clearTimeout(timer)
  }
}

/** 回退加载服务器托管的最新界面（服务器旧版本未下发 build 时不会走这里） */
function loadRemoteUi() {
  const base = serverOrigin()
  if (!base || !mainWindow || mainWindow.isDestroyed()) return false
  usingRemoteUi = true
  mainWindow.loadURL(base + '/')
  return true
}

function showUpdateDialog(result) {
  if (!mainWindow || mainWindow.isDestroyed()) return
  const version = app.getVersion()
  if (result.state === 'unsupported') {
    const url = result.download_url || result.downloadUrl || ''
    const buttons = url ? ['前往下载', '稍后再说'] : ['知道了']
    dialog.showMessageBox(mainWindow, {
      type: 'warning',
      title: '需要升级桌面端',
      message: `当前桌面端版本 ${version} 已低于服务器要求的最低版本 ${result.min_version}，请升级后继续使用。`,
      detail: url ? `下载地址：${url}` : '请联系管理员获取新版 Orbit 桌面端安装包。',
      buttons,
      defaultId: 0,
      cancelId: buttons.length - 1,
    }).then(({ response }) => {
      if (url && response === 0) shell.openExternal(url)
    })
    return
  }
  if (result.state === 'desktop-outdated') {
    const url = result.download_url || ''
    dialog.showMessageBox(mainWindow, {
      type: 'info',
      title: '桌面端有新版本',
      message: `服务器提供新版桌面端 ${result.latest_version}，当前为 ${version}。`,
      detail: '升级桌面端可获得与新版服务器匹配的界面与功能；不升级也可继续使用。' +
        (url ? `\n下载地址：${url}` : ''),
      buttons: url ? ['前往下载', '稍后'] : ['知道了'],
      defaultId: 0,
      cancelId: url ? 1 : 0,
    }).then(({ response }) => {
      if (url && response === 0) shell.openExternal(url)
    })
    return
  }
  if (result.state === 'ui-stale') {
    dialog.showMessageBox(mainWindow, {
      type: 'info',
      title: '服务器界面已更新',
      message: '服务器已升级到新的界面版本，是否改用服务器提供的最新界面？',
      detail: `本地界面构建 ${result.localBuild}，服务器构建 ${result.remoteBuild}。\n改用后页面从服务器加载，下次升级无需更新桌面端。`,
      buttons: ['改用服务器界面', '继续使用本地界面'],
      defaultId: 0,
      cancelId: 1,
    }).then(({ response }) => {
      if (response === 0) loadRemoteUi()
    })
  }
}

/**
 * 轮询服务器版本：发现差异时通过通知/对话框告知用户，并记录到 config，避免每次启动都重复弹窗。
 */
async function pollServerUpdate(options = {}) {
  const result = await checkServerUpdate()
  if (options.onResult) options.onResult(result)
  const state = result.state
  if (state === 'ok' || state === 'unknown') return result
  // 同一状态（含远程 build / 目标版本）只弹一次，避免每 5 分钟骚扰
  const key = `${state}:${result.remoteBuild || ''}:${result.latest_version || ''}:${result.min_version || ''}`
  if (config.notifiedUpdateKey === key) return result
  saveConfig({ notifiedUpdateKey: key, pendingUpdate: result })
  if (mainWindow && !mainWindow.isDestroyed() && !options.silent && !SMOKE_TEST) {
    showUpdateDialogOnce(result)
  }
  return result
}

let showingUpdateDialog = false
async function showUpdateDialogOnce(result) {
  if (showingUpdateDialog) return
  showingUpdateDialog = true
  try {
    showUpdateDialog(result)
  } catch (e) {
    console.warn('[orbit] update dialog failed', e)
  } finally {
    setTimeout(() => { showingUpdateDialog = false }, 500)
  }
}

function startUpdateWatcher() {
  if (updateTimer) clearInterval(updateTimer)
  updateTimer = setInterval(() => { void pollServerUpdate({ silent: false }) }, UPDATE_CHECK_MS)
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.once('did-finish-load', () => {
      void pollServerUpdate({ silent: false })
    })
  }
}

let mainWindow = null
let setupWindow = null
let tray = null

// ---------- 提醒状态：未读通知 / 待回答问题 / 生成中 ----------
let badgeState = { unread: 0, pending: 0, running: 0 }
let trayTooltip = APP_NAME
// 托盘快捷面板：最近未读通知（由渲染进程同步）与最近一次服务器健康检查结果
let unreadNotificationsForTray = []
let lastServerOk = null
let trayHealthTimer = null
const TRAY_PANEL_WIDTH = 380
const TRAY_PANEL_HEIGHT = 600
let trayPanelWindow = null
let trayClickTimer = null
let powerBlockerId = null
// 上次点击待回答问题并跳转时的信号（供快捷键复用）
let pendingJumpCount = 0

function setOverlayIcon(win, hasAlert) {
  try {
    if (!win || win.isDestroyed() || win.isMinimized()) return
    const p = path.join(__dirname, 'assets', 'overlay-dot.png')
    if (hasAlert && fs.existsSync(p)) {
      win.setOverlayIcon(nativeImage.createFromPath(p), '有待回答的问题')
    } else {
      win.setOverlayIcon(null, '')
    }
  } catch {
    /* 平台不支持叠加图标时忽略 */
  }
}

function setTrayAlert(hasAlert) {
  if (trayAlertState.value === hasAlert) return
  trayAlertState.value = hasAlert
  try {
    if (!tray) return
    const p = hasAlert ? path.join(__dirname, 'assets', 'tray-alert.png') : path.join(__dirname, 'assets', 'tray.png')
    tray.setImage(fs.existsSync(p) ? nativeImage.createFromPath(p) : buildTrayIcon())
  } catch {
    /* ignore */
  }
}
const trayAlertState = { value: null }

function updateBadge() {
  const { unread, pending, running } = badgeState
  const parts = []
  if (pending > 0) parts.push(`${pending} 个待回答`)
  if (unread > 0) parts.push(`${unread} 条未读`)
  if (running > 0) parts.push(`${running} 个对话生成中`)
  const tip = parts.length ? `${APP_NAME} · ${parts.join(' · ')}` : APP_NAME
  trayTooltip = tip
  try {
    if (tray) tray.setToolTip(tip)
  } catch {
    /* ignore */
  }
  try {
    if (process.platform === 'win32') {
      // 任务栏角标：有待回答问题显示红点，否则清除
      setOverlayIcon(mainWindow, pending > 0)
    } else if (typeof app.setBadgeCount === 'function') {
      app.setBadgeCount(pending > 0 ? pending : unread)
    }
  } catch {
    /* 平台不支持角标时忽略 */
  }
  setTrayAlert(pending > 0 || unread > 0)
}

// ---------- 待回答问题列表 / 托盘动态菜单 ----------
let pendingItemsForTray = []

function truncateText(text, max) {
  const s = String(text || '').replace(/\s+/g, ' ').trim()
  return s.length > max ? s.slice(0, max - 1) + '…' : s
}

/** 渲染进程同步当前待回答问题：更新托盘/角标、对新问题弹系统通知（同一问题只提醒一次） */
function syncPendingItems(items) {
  const list = Array.isArray(items) ? items.filter((x) => x && x.key) : []
  pendingItemsForTray = list.slice(0, 20)
  badgeState.pending = list.length
  const seen = new Set(Array.isArray(config.notifiedPendingKeys) ? config.notifiedPendingKeys : [])
  const fresh = []
  for (const it of pendingItemsForTray) {
    if (!seen.has(it.key)) {
      fresh.push(it)
      seen.add(it.key)
    }
  }
  if (fresh.length) {
    saveConfig({ notifiedPendingKeys: Array.from(seen).slice(-300) })
    if (!SMOKE_TEST) {
      const first = fresh[0]
      const q = String(first.question || '').trim()
      const title = fresh.length > 1 ? `Agent 有 ${fresh.length} 个待回答的问题` : 'Agent 需要你回答问题'
      const lines = []
      if (first.title) lines.push(String(first.title))
      if (q) lines.push(`问题：${truncateText(q, 180)}`)
      const options = Array.isArray(first.options) ? first.options.slice(0, 4).map((o) => truncateText(o, 24)) : []
      if (options.length) lines.push(`可选：${options.join(' / ')}`)
      lines.push(fresh.length > 1 ? '点击本通知打开第一条问题；其余问题见托盘菜单' : '点击本通知打开回答')
      flashAndNotify(title, lines.join('\n'), first.path || '', { urgency: 'critical' })
      // 同时告知渲染进程：有新问题，可刷新待回答列表（若当前就在对应页面则立即弹窗）
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send('orbit:pending-refresh', { fresh: fresh.length })
      }
    }
  }
  updateBadge()
  buildTrayMenu()
  pushTrayPanelState()
  return { pending: badgeState.pending, fresh: fresh.length }
}

function openPendingFromMain(item) {
  showMainWindow()
  if (item && item.path && mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('orbit:navigate', item.path)
  }
}

function setRunningCount(count) {
  const n = Math.max(0, Math.floor(Number(count) || 0))
  badgeState.running = n
  try {
    if (n > 0 && powerBlockerId === null) {
      powerBlockerId = powerSaveBlocker.start('prevent-app-suspension')
    } else if (n <= 0 && powerBlockerId !== null) {
      if (powerSaveBlocker.isStarted(powerBlockerId)) powerSaveBlocker.stop(powerBlockerId)
      powerBlockerId = null
    }
  } catch {
    /* powerSaveBlocker 不可用时忽略 */
  }
  updateBadge()
  pushTrayPanelState()
  return n
}

function toggleWindowVisibility() {
  if (mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible() && mainWindow.isFocused()) {
    mainWindow.hide()
  } else {
    showMainWindow()
  }
}

function applyLoginItemSetting(enabled) {
  try {
    if (!app.isPackaged) return
    app.setLoginItemSettings({ openAtLogin: Boolean(enabled), openAsHidden: false })
  } catch (e) {
    console.warn('[orbit] setLoginItemSettings failed', e)
  }
}

/**
 * 窗口不在前台时闪关（任务栏闪烁）并弹原生系统通知；点击通知聚焦窗口并跳转到 linkPath。
 * opts.urgency: 'normal' | 'critical'（高风险通知在 Windows 上以关键级别展示）；opts.flash: 是否闪关（默认 true）。
 */
function flashAndNotify(title, body, linkPath, opts = {}) {
  try {
    const win = mainWindow && !mainWindow.isDestroyed() ? mainWindow : null
    const focused = win ? win.isFocused() && win.isVisible() : false
    if (!focused && win && opts.flash !== false) {
      try { win.flashFrame(true) } catch { /* ignore */ }
    }
    if (SMOKE_TEST || !Notification.isSupported()) return
    const n = new Notification({
      title: String(title || APP_NAME),
      body: String(body || ''),
      silent: false,
      urgency: opts.urgency || 'normal',
    })
    n.on('click', () => {
      showMainWindow()
      if (linkPath && mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send('orbit:navigate', linkPath)
      }
      try { win && win.flashFrame(false) } catch { /* ignore */ }
    })
    n.show()
  } catch (e) {
    console.warn('[orbit] notify failed', e)
  }
}

// 单实例：再次启动时聚焦已有窗口
const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    showMainWindow()
  })
}

// app:// 协议需在 ready 前注册为特权协议（standard/secure 才能有 localStorage、fetch 等能力）
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'app',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
      allowServiceWorkers: true,
    },
  },
])

function registerAppProtocol() {
  protocol.handle('app', async (request) => {
    try {
      const url = new URL(request.url)
      const relPath = decodeURIComponent(url.pathname || '/').replace(/^\/+/, '') || 'index.html'
      const target = path.resolve(UI_DIR, relPath)
      const root = path.resolve(UI_DIR)
      if (!target.startsWith(root + path.sep) && target !== root) {
        return new Response('Not found', { status: 404 })
      }
      if (fs.existsSync(target) && fs.statSync(target).isFile()) {
        return net.fetch(pathToFileURL(target).toString())
      }
      // SPA 回退到 index.html
      return net.fetch(pathToFileURL(path.join(UI_DIR, 'index.html')).toString())
    } catch (e) {
      return new Response('Not found: ' + (e?.message || e), { status: 404 })
    }
  })
}

function iconPath() {
  const p = path.join(__dirname, 'assets', 'icon.png')
  return fs.existsSync(p) ? p : undefined
}

function createSetupWindow() {
  if (setupWindow && !setupWindow.isDestroyed()) {
    setupWindow.show()
    setupWindow.focus()
    return
  }
  setupWindow = new BrowserWindow({
    width: 560,
    height: 420,
    resizable: false,
    title: `${APP_NAME} · 连接服务器`,
    autoHideMenuBar: true,
    icon: iconPath(),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  })
  setupWindow.loadFile(path.join(__dirname, 'setup.html'))
  if (SMOKE_TEST) {
    setupWindow.webContents.once('did-finish-load', async () => {
      try {
        const info = await setupWindow.webContents.executeJavaScript(
          `({ title: document.title, hasInput: Boolean(document.getElementById('server-url')), hasApi: Boolean(window.orbitDesktop) })`,
        )
        console.log('SMOKE_SETUP_RESULT ' + JSON.stringify(info))
        const saveUrl = process.env.ORBIT_SMOKE_SAVE
        if (saveUrl) {
          // 自动化冒烟：在设置窗口调用 saveServer，随后由主窗口的 smoke 输出并退出
          const saved = await setupWindow.webContents.executeJavaScript(
            `window.orbitDesktop.saveServer(${JSON.stringify(saveUrl)})`,
          )
          console.log('SMOKE_SETUP_SAVED ' + JSON.stringify(saved))
          return
        }
      } catch (e) {
        console.error('SMOKE_SETUP_ERROR ' + (e?.message || e))
      }
      setTimeout(() => { app.isQuitting = true; app.exit(0) }, 300)
    })
  }
  setupWindow.on('closed', () => {
    setupWindow = null
  })
}

function applyWindowBounds(win) {
  const bounds = config.windowBounds
  if (bounds && Number.isFinite(bounds.width) && bounds.width >= 800) {
    win.setBounds({
      x: Number.isFinite(bounds.x) ? bounds.x : undefined,
      y: Number.isFinite(bounds.y) ? bounds.y : undefined,
      width: Math.min(Math.max(bounds.width, 1000), 4000),
      height: Math.min(Math.max(bounds.height, 640), 3000),
    })
  }
}

function saveWindowBounds(win) {
  if (!win || win.isDestroyed() || win.isMinimized()) return
  const maximized = win.isMaximized()
  const b = maximized ? win.getNormalBounds() : win.getBounds()
  let zoomFactor = config.zoomFactor
  try {
    if (win.webContents && !win.webContents.isDestroyed()) {
      const z = win.webContents.getZoomFactor()
      if (Number.isFinite(z) && z >= 0.6 && z <= 2.2) zoomFactor = Math.round(z * 100) / 100
    }
  } catch {
    /* ignore */
  }
  saveConfig({ windowBounds: { x: b.x, y: b.y, width: b.width, height: b.height }, maximized, zoomFactor })
}

function createMainWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1000,
    minHeight: 640,
    title: APP_NAME,
    icon: iconPath(),
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      spellcheck: false,
      // 最小化/隐藏到托盘后仍保持 SSE 连接与提醒轮询（否则 Chromium 会节流定时器）
      backgroundThrottling: false,
    },
  })
  mainWindow = win
  applyWindowBounds(win)
  if (config.maximized) win.maximize()
  try {
    const z = Number(config.zoomFactor)
    if (Number.isFinite(z) && z >= 0.6 && z <= 2.2) win.webContents.setZoomFactor(z)
  } catch {
    /* ignore */
  }

  win.once('ready-to-show', () => {
    win.show()
    updateBadge()
  })
  win.on('show', () => {
    // 窗口显示时刷新角标（Windows 任务栏叠加图标需要在窗口可见后设置）
    setTimeout(updateBadge, 50)
  })
  win.on('focus', () => {
    try { win.flashFrame(false) } catch { /* ignore */ }
  })
  win.on('close', (ev) => {
    saveWindowBounds(win)
    // 关闭窗口时最小化到托盘（可在菜单里关闭）；托盘点「退出」才真正退出
    if (!SMOKE_TEST && config.closeToTray !== false && tray && !app.isQuitting) {
      ev.preventDefault()
      win.hide()
      // 首次隐藏到托盘时给一次提示，避免用户以为应用退出了
      if (!config.trayHintShown && Notification.isSupported()) {
        saveConfig({ trayHintShown: true })
        try {
          const n = new Notification({
            title: `${APP_NAME} 仍在后台运行`,
            body: '点击右下角托盘图标可重新打开；如有待回答的问题或新通知会在这里提醒你。',
            silent: true,
          })
          n.on('click', () => showMainWindow())
          n.show()
        } catch {
          /* ignore */
        }
      }
    }
  })
  win.on('closed', () => {
    mainWindow = null
  })
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url)
      return { action: 'deny' }
    }
    return { action: 'deny' }
  })
  // 允许留在 app:// 内；回退远程界面时允许停留在配置的服务器源内；其余外部链接交给系统浏览器
  win.webContents.on('will-navigate', (ev, url) => {
    let allowed = url.startsWith('app://')
    if (!allowed && usingRemoteUi) {
      try {
        allowed = new URL(url).origin === new URL(serverOrigin()).origin
      } catch {
        allowed = false
      }
    }
    if (!allowed) {
      ev.preventDefault()
      if (/^https?:\/\//i.test(url)) shell.openExternal(url)
    }
  })
  win.loadURL('app://bundle/index.html')
  if (process.env.ORBIT_DESKTOP_DEBUG) {
    win.webContents.on('console-message', (_e, level, message) => {
      console.log(`[orbit][renderer:${level}] ${message}`)
    })
    win.webContents.on('render-process-gone', (_e, details) => {
      console.error('[orbit] renderer gone: ' + JSON.stringify(details))
    })
    win.webContents.on('did-fail-load', (_e, code, desc, url) => {
      console.error(`[orbit] did-fail-load ${code} ${desc} ${url}`)
    })
  }
  if (SMOKE_TEST) {
    win.webContents.once('did-finish-load', async () => {
      try {
        const info = await win.webContents.executeJavaScript(
          `(async () => {
            let apiStatus = 0
            try {
              const r = await fetch((window.__ORBIT_API_BASE__ || '') + '/api/v1/meta/build', { cache: 'no-store' })
              apiStatus = r.status
            } catch (e) { apiStatus = -1 }
            let update = null
            try {
              if (window.orbitDesktop && typeof window.orbitDesktop.checkUpdate === 'function') {
                update = await window.orbitDesktop.checkUpdate()
              }
            } catch (e) { update = { state: 'error', error: String(e && e.message || e) } }
            // 等待前端 checkBuild 完成并渲染更新横幅（最多 2.5 秒）
            for (let i = 0; i < 25; i += 1) {
              if (document.querySelector('[data-testid="update-banner"]')) break
              await new Promise((r) => setTimeout(r, 100))
            }
            const banner = document.querySelector('[data-testid="update-banner"]')
            return {
              href: location.href,
              title: document.title,
              hasDesktop: Boolean(window.__ORBIT_DESKTOP__),
              apiBase: window.__ORBIT_API_BASE__ || '',
              bodyLen: document.body ? document.body.innerText.length : 0,
              hasOrbit: Boolean(window.orbitDesktop),
              apiStatus,
              localUiBuild: window.orbitDesktop && typeof window.orbitDesktop.getConfig === 'function'
                ? (window.orbitDesktop.getConfig().uiBuild || '') : '',
              updateState: update ? update.state : '',
              updateRemoteBuild: update ? (update.remoteBuild || '') : '',
              hasUpdateBanner: Boolean(banner),
              updateBannerText: banner ? banner.innerText.replace(/\\s+/g, ' ').trim() : '',
              hasBadgeApi: Boolean(window.orbitDesktop && typeof window.orbitDesktop.syncPending === 'function'
                && typeof window.orbitDesktop.setUnread === 'function' && typeof window.orbitDesktop.setRunning === 'function'),
            }
          })()`,
        )
        console.log('SMOKE_RESULT ' + JSON.stringify(info))
        if (process.env.ORBIT_SMOKE_BADGE) {
          // 自动化冒烟：验证角标 / 待回答同步 / 生成中防休眠 / 托盘菜单状态
          try {
            await win.webContents.executeJavaScript(
              `(async () => {
                window.orbitDesktop.setUnread(2)
                window.orbitDesktop.syncPending([
                  { key: 'smoke-q1', title: '烟测目标', question: '选 A 还是 B？', options: ['A', 'B'], path: '/goals/1' },
                  { key: 'smoke-q2', title: '烟测草稿', question: '确认创建项目吗？', options: ['确认', '取消'], path: '/chat/2' },
                ])
                window.orbitDesktop.setRunning(1)
                await new Promise((r) => setTimeout(r, 100))
              })()`,
            )
            await new Promise((r) => setTimeout(r, 150))
            console.log('SMOKE_BADGE_RESULT ' + JSON.stringify({
              badge: badgeState,
              pendingItems: pendingItemsForTray.length,
              trayTooltip,
              powerBlocker: powerBlockerId !== null && powerSaveBlocker.isStarted(powerBlockerId),
              trayAlert: trayAlertState.value,
            }))
            await win.webContents.executeJavaScript(
              `(async () => {
                window.orbitDesktop.syncPending([])
                window.orbitDesktop.setRunning(0)
                await new Promise((r) => setTimeout(r, 80))
              })()`,
            )
            console.log('SMOKE_BADGE_CLEAR ' + JSON.stringify({
              badge: badgeState,
              pendingItems: pendingItemsForTray.length,
              powerBlocker: powerBlockerId !== null,
              trayAlert: trayAlertState.value,
            }))
          } catch (e) {
            console.error('SMOKE_BADGE_ERROR ' + (e?.message || e))
          }
        }
        if (process.env.ORBIT_SMOKE_TRAY_PANEL) {
          // 由托盘面板冒烟输出并退出；先标记主窗口冒烟完成，避免面板提前退出导致渲染帧被销毁
          mainSmokeDone = true
          return
        }
        if (process.env.ORBIT_SMOKE_REMOTE && info.hasUpdateBanner) {
          // 自动化冒烟：点击横幅「改用服务器界面」，等待导航到服务器托管页面后再退出
          win.webContents.once('did-finish-load', async () => {
            try {
              const href = await win.webContents.executeJavaScript('location.href')
              const title = await win.webContents.executeJavaScript('document.title')
              console.log('SMOKE_REMOTE_RESULT ' + JSON.stringify({ href, title }))
            } catch (e) {
              console.error('SMOKE_REMOTE_ERROR ' + (e?.message || e))
            }
            app.isQuitting = true
            app.exit(0)
          })
          await win.webContents.executeJavaScript(
            `(() => { const b = document.querySelector('[data-testid="update-reload"]'); if (b) b.click(); return Boolean(b) })()`,
          )
          return
        }
        setTimeout(() => {
          app.isQuitting = true
          app.exit(0)
        }, 300)
      } catch (e) {
        console.error('SMOKE_ERROR ' + (e?.message || e))
        app.isQuitting = true
        app.exit(1)
      }
    })
    win.webContents.once('did-fail-load', (_e, code, desc) => {
      console.error(`SMOKE_FAIL_LOAD ${code} ${desc}`)
      app.isQuitting = true
      app.exit(1)
    })
  }
  return win
}

function showMainWindow() {
  hideTrayPanel()
  if (!mainWindow || mainWindow.isDestroyed()) {
    if (!config.serverUrl) {
      createSetupWindow()
      return
    }
    createMainWindow()
    return
  }
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.show()
  mainWindow.focus()
}

function buildTrayIcon() {
  const p = path.join(__dirname, 'assets', 'tray.png')
  if (fs.existsSync(p)) return nativeImage.createFromPath(p)
  const icon = path.join(__dirname, 'assets', 'icon.png')
  if (fs.existsSync(icon)) return nativeImage.createFromPath(icon).resize({ width: 16, height: 16 })
  return nativeImage.createEmpty()
}

// ---------- 托盘快捷面板（左键单击托盘图标弹出） ----------
function serverHostOf(url) {
  try {
    return new URL(url).host
  } catch {
    return ''
  }
}

async function refreshTrayServerHealth() {
  const base = serverOrigin()
  if (!base) {
    lastServerOk = null
    return lastServerOk
  }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 3000)
  try {
    const res = await net.fetch(base + '/healthz', { cache: 'no-store', signal: controller.signal })
    lastServerOk = Boolean(res.ok)
  } catch {
    lastServerOk = false
  } finally {
    clearTimeout(timer)
  }
  return lastServerOk
}

function trayPanelState() {
  return {
    serverUrl: config.serverUrl || '',
    serverHost: serverHostOf(config.serverUrl || ''),
    serverOk: lastServerOk,
    badge: { ...badgeState },
    pending: pendingItemsForTray.map((it) => ({
      key: it.key,
      kind: it.kind || '',
      targetId: it.targetId,
      title: it.title || '',
      question: it.question || '',
      options: Array.isArray(it.options) ? it.options : [],
      path: it.path || '',
    })),
    notifications: unreadNotificationsForTray.slice(0, 6),
  }
}

function pushTrayPanelState() {
  if (trayPanelWindow && !trayPanelWindow.isDestroyed()) {
    try {
      trayPanelWindow.webContents.send('orbit:tray-state', trayPanelState())
    } catch {
      /* ignore */
    }
  }
}

function positionTrayPanel() {
  if (!trayPanelWindow || trayPanelWindow.isDestroyed()) return
  let trayBounds = null
  let workArea = null
  try {
    trayBounds = tray && !tray.isDestroyed() ? tray.getBounds() : null
  } catch {
    trayBounds = null
  }
  try {
    if (trayBounds && (trayBounds.width > 0 || trayBounds.x !== 0 || trayBounds.y !== 0)) {
      const display = screen.getDisplayNearestPoint({ x: trayBounds.x, y: trayBounds.y })
      workArea = display.workArea
    } else {
      workArea = screen.getPrimaryDisplay().workArea
    }
  } catch {
    workArea = null
  }
  // 面板高度按当前待回答/通知列表估算内容高度（上限 600）
  const extra = Math.min(6, pendingItemsForTray.length) * 62 + Math.min(6, unreadNotificationsForTray.length) * 62
  const height = Math.min(TRAY_PANEL_HEIGHT, 380 + extra)
  const pos = computeTrayPanelPosition(trayBounds, { width: TRAY_PANEL_WIDTH, height }, workArea)
  trayPanelWindow.setBounds({ x: pos.x, y: pos.y, width: TRAY_PANEL_WIDTH, height })
}

function createTrayPanelWindow() {
  if (trayPanelWindow && !trayPanelWindow.isDestroyed()) return trayPanelWindow
  trayPanelWindow = new BrowserWindow({
    width: TRAY_PANEL_WIDTH,
    height: TRAY_PANEL_HEIGHT,
    frame: false,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    show: false,
    movable: false,
    hasShadow: true,
    title: `${APP_NAME} · 快捷面板`,
    backgroundColor: '#f7f9fd',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      backgroundThrottling: false,
    },
  })
  trayPanelWindow.setAlwaysOnTop(true, 'pop-up-menu')
  trayPanelWindow.loadFile(path.join(__dirname, 'tray-panel.html'))
  trayPanelWindow.on('blur', () => {
    if (trayPanelWindow && !trayPanelWindow.isDestroyed() && !SMOKE_TEST) hideTrayPanel()
  })
  trayPanelWindow.on('close', (ev) => {
    // 关闭只隐藏，保持窗口实例复用
    if (!app.isQuitting) {
      ev.preventDefault()
      hideTrayPanel()
    }
  })
  trayPanelWindow.on('closed', () => {
    trayPanelWindow = null
  })
  if (SMOKE_TEST) {
    trayPanelWindow.webContents.once('did-finish-load', async () => {
      if (!process.env.ORBIT_SMOKE_TRAY_PANEL) return
      try {
        await win_trayPanelSmoke()
      } catch (e) {
        console.error('SMOKE_TRAY_PANEL_ERROR ' + (e?.message || e))
      }
    })
  }
  return trayPanelWindow
}

async function win_trayPanelSmoke() {
  const w = trayPanelWindow
  if (!w || w.isDestroyed()) return
  // 等待面板渲染完成（state 已渲染）
  for (let i = 0; i < 20; i += 1) {
    const ready = await w.webContents.executeJavaScript(
      `Boolean(document.querySelector('[data-testid="tray-pending-item"]') || document.getElementById('pending-empty'))`,
    )
    if (ready) break
    await new Promise((r) => setTimeout(r, 100))
  }
  const info = await w.webContents.executeJavaScript(
    `({
      title: document.title,
      hasApi: Boolean(window.orbitDesktop),
      hasTrayAction: Boolean(window.orbitDesktop && typeof window.orbitDesktop.trayAction === 'function'),
      pendingCount: document.querySelectorAll('[data-testid="tray-pending-item"]').length,
      notifCount: document.querySelectorAll('[data-testid="tray-notification-item"]').length,
      numPending: (document.getElementById('num-pending') || {}).textContent || '',
      numUnread: (document.getElementById('num-unread') || {}).textContent || '',
      hasQuit: Boolean(document.getElementById('btn-quit')),
      viewport: { width: window.innerWidth, height: window.innerHeight },
      mainScroll: { scrollHeight: (document.querySelector('main') || {}).scrollHeight || 0, clientHeight: (document.querySelector('main') || {}).clientHeight || 0 },
      footerBottom: Math.round((document.querySelector('footer') || { getBoundingClientRect: () => ({ bottom: 0 }) }).getBoundingClientRect().bottom),
      navCount: document.querySelectorAll('.nav button').length,
    })`,
  )
  console.log('SMOKE_TRAY_PANEL_RESULT ' + JSON.stringify(info))
  // 截图留档：便于人工检查面板渲染效果（设置 ORBIT_SMOKE_TRAY_SHOT 为输出 PNG 路径）
  if (process.env.ORBIT_SMOKE_TRAY_SHOT) {
    try {
      await new Promise((r) => setTimeout(r, 300))
      const img = await w.webContents.capturePage()
      const size = img.getSize()
      const out = process.env.ORBIT_SMOKE_TRAY_SHOT
      fs.writeFileSync(out, img.toPNG())
      console.log('SMOKE_TRAY_SHOT ' + JSON.stringify({ path: out, width: size.width, height: size.height }))
    } catch (e) {
      console.error('SMOKE_TRAY_SHOT_ERROR ' + (e?.message || e))
    }
  }
  // 点击第一条待回答问题：应隐藏面板并显示主窗口
  await w.webContents.executeJavaScript(
    `(() => { const it = document.querySelector('[data-testid="tray-pending-item"]'); if (it) it.click(); return Boolean(it) })()`,
  )
  await new Promise((r) => setTimeout(r, 350))
  console.log('SMOKE_TRAY_ACTION_RESULT ' + JSON.stringify({
    panelVisible: Boolean(trayPanelWindow && !trayPanelWindow.isDestroyed() && trayPanelWindow.isVisible()),
    mainVisible: Boolean(mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible()),
  }))
  for (let i = 0; i < 30 && !mainSmokeDone; i += 1) {
    await new Promise((r) => setTimeout(r, 100))
  }
  app.isQuitting = true
  app.exit(0)
}

function hideTrayPanel() {
  if (trayPanelWindow && !trayPanelWindow.isDestroyed() && trayPanelWindow.isVisible()) {
    trayPanelWindow.hide()
  }
}

function showTrayPanel() {
  const w = createTrayPanelWindow()
  if (!w || w.isDestroyed()) return
  positionTrayPanel()
  void refreshTrayServerHealth().then(() => pushTrayPanelState())
  pushTrayPanelState()
  w.show()
  w.focus()
}

function toggleTrayPanel() {
  if (trayPanelWindow && !trayPanelWindow.isDestroyed() && trayPanelWindow.isVisible()) {
    hideTrayPanel()
  } else {
    showTrayPanel()
  }
}

function startTrayHealthWatcher() {
  if (trayHealthTimer) clearInterval(trayHealthTimer)
  trayHealthTimer = setInterval(() => {
    if (!serverOrigin()) return
    void refreshTrayServerHealth().then(() => pushTrayPanelState())
  }, 30000)
}

function createTray() {
  try {
    tray = new Tray(buildTrayIcon())
    tray.setToolTip(APP_NAME)
    tray.setContextMenu(buildTrayMenu())
    // 左键单击（Windows 区分单击/双击）：单击弹出快捷面板，双击显示主窗口
    tray.on('click', () => {
      if (trayClickTimer) clearTimeout(trayClickTimer)
      trayClickTimer = setTimeout(() => {
        trayClickTimer = null
        toggleTrayPanel()
      }, 220)
    })
    tray.on('double-click', () => {
      if (trayClickTimer) {
        clearTimeout(trayClickTimer)
        trayClickTimer = null
      }
      hideTrayPanel()
      showMainWindow()
    })
    tray.on('right-click', () => {
      hideTrayPanel()
      try { tray.popUpContextMenu(buildTrayMenu()) } catch { /* ignore */ }
    })
  } catch (e) {
    console.warn('[orbit] tray unavailable', e)
  }
}

/** 托盘右键菜单：显示待回答的问题（点击直达目标/草稿）与未读/生成中状态 */
function buildTrayMenu() {
  const template = [
    { label: '打开快捷面板', click: () => showTrayPanel() },
    { label: '显示主窗口', click: () => showMainWindow() },
    { label: '重新加载', click: () => mainWindow && mainWindow.webContents.reload() },
    { label: '检查更新', click: () => { void pollServerUpdate({ silent: false }) } },
    { label: '切换服务器…', click: () => createSetupWindow() },
    { type: 'separator' },
  ]
  if (badgeState.pending > 0 && pendingItemsForTray.length) {
    template.push({ label: `待回答的问题（${badgeState.pending}）`, enabled: false })
    for (const item of pendingItemsForTray.slice(0, 8)) {
      const label = `${item.title ? truncateText(item.title, 18) + '：' : ''}${truncateText(item.question || '待回答问题', 28)}`
      template.push({ label, click: () => openPendingFromMain(item) })
    }
    template.push({ type: 'separator' })
  }
  const stats = []
  if (badgeState.running > 0) stats.push(`${badgeState.running} 个对话生成中`)
  if (badgeState.unread > 0) stats.push(`${badgeState.unread} 条未读通知`)
  if (stats.length) {
    template.push({ label: stats.join(' · '), enabled: false })
    template.push({ type: 'separator' })
  }
  template.push({
    label: '退出',
    click: () => {
      app.isQuitting = true
      app.quit()
    },
  })
  if (!tray || tray.isDestroyed()) return Menu.buildFromTemplate(template)
  const menu = Menu.buildFromTemplate(template)
  try { tray.setContextMenu(menu) } catch { /* ignore */ }
  return menu
}

function buildAppMenu() {
  const template = [
    {
      label: '文件',
      submenu: [
        { label: '重新加载', accelerator: 'CmdOrCtrl+R', click: () => mainWindow && mainWindow.webContents.reload() },
        { label: '检查更新', click: () => { void pollServerUpdate({ silent: false }) } },
        { label: '切换服务器…', click: () => createSetupWindow() },
        { type: 'separator' },
        { label: '退出', accelerator: 'CmdOrCtrl+Q', click: () => { app.isQuitting = true; app.quit() } },
      ],
    },
    {
      label: '编辑',
      submenu: [
        { role: 'undo' }, { role: 'redo' }, { type: 'separator' },
        { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' },
      ],
    },
    {
      label: '视图',
      submenu: [
        { role: 'toggleDevTools' },
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' },
        { type: 'separator' }, { role: 'togglefullscreen' },
      ],
    },
    {
      label: '窗口',
      submenu: [
        {
          label: '显示 / 隐藏主窗口',
          accelerator: 'CmdOrCtrl+Shift+O',
          registerAccelerator: false,
          click: () => toggleWindowVisibility(),
        },
        { type: 'separator' },
        {
          label: '关闭窗口时最小化到托盘',
          type: 'checkbox',
          checked: config.closeToTray !== false,
          click: (item) => {
            saveConfig({ closeToTray: item.checked })
            buildAppMenu()
          },
        },
        {
          label: '开机自动启动',
          type: 'checkbox',
          checked: Boolean(config.openAtLogin),
          click: (item) => {
            saveConfig({ openAtLogin: item.checked })
            applyLoginItemSetting(item.checked)
            buildAppMenu()
          },
        },
      ],
    },
    {
      label: '帮助',
      submenu: [
        { label: '关于 Orbit', click: () => {
          dialog.showMessageBox(mainWindow || undefined, {
            type: 'info', title: '关于 Orbit',
            message: `${APP_NAME} 桌面端`,
            detail: `版本 ${app.getVersion()}\n本地界面构建：${LOCAL_UI_BUILD}\n当前界面来源：${usingRemoteUi ? '服务器提供' : '本地内置'}\n连接服务器：${config.serverUrl || '未配置'}`,
          })
        } },
      ],
    },
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

// ---------- IPC ----------
ipcMain.on('orbit:get-config', (event) => {
  event.returnValue = {
    serverUrl: config.serverUrl || '',
    isDesktop: true,
    version: app.getVersion(),
    // 当前展示界面的构建标识（与服务器 /api/v1/meta/build 的 build 口径一致），供前端 banner 判断
    uiBuild: usingRemoteUi ? (serverPolicy.remoteBuild || LOCAL_UI_BUILD) : LOCAL_UI_BUILD,
    localUiBuild: LOCAL_UI_BUILD,
    remoteUi: usingRemoteUi,
    serverPolicy,
    badge: { ...badgeState },
    pendingCount: pendingItemsForTray.length,
  }
})

ipcMain.handle('orbit:check-update', async () => checkServerUpdate())
ipcMain.handle('orbit:poll-update', async (_event, silent) => pollServerUpdate({ silent: Boolean(silent) }))
ipcMain.handle('orbit:open-external', async (_event, url) => {
  if (/^https?:\/\//i.test(String(url || ''))) {
    await shell.openExternal(String(url))
    return true
  }
  return false
})
ipcMain.handle('orbit:use-remote-ui', async () => loadRemoteUi())
ipcMain.handle('orbit:use-local-ui', async () => {
  usingRemoteUi = false
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.loadURL('app://bundle/index.html')
    return true
  }
  return false
})

ipcMain.handle('orbit:test-server', async (_event, url) => testServer(url))

ipcMain.handle('orbit:save-server', async (_event, url) => {
  const normalized = normalizeServerUrl(url)
  if (!normalized) return { ok: false, error: '地址格式不正确' }
  // 切换服务器后清空更新提示状态，重新轮询
  saveConfig({ serverUrl: normalized, notifiedUpdateKey: '', pendingUpdate: null })
  serverPolicy = {}
  usingRemoteUi = false
  if (setupWindow && !setupWindow.isDestroyed()) setupWindow.close()
  if (mainWindow && !mainWindow.isDestroyed()) {
    // 重新加载让 preload 注入新地址
    usingRemoteUi = false
    mainWindow.loadURL('app://bundle/index.html')
    showMainWindow()
    void pollServerUpdate({ silent: false })
  } else {
    createMainWindow()
    startUpdateWatcher()
  }
  return { ok: true, url: normalized }
})

ipcMain.on('orbit:notify', (_event, payload) => {
  try {
    if (!Notification.isSupported()) return
    const title = String(payload?.title || APP_NAME)
    const body = String(payload?.body || '')
    const linkPath = String(payload?.linkPath || '')
    const notificationId = payload?.notificationId ? Number(payload.notificationId) : 0
    const severity = String(payload?.severity || 'info')
    const target = notificationId > 0 ? { path: linkPath, notificationId } : linkPath
    if (SMOKE_TEST) return
    const n = new Notification({
      title,
      body,
      silent: false,
      urgency: severity === 'critical' ? 'critical' : 'normal',
    })
    n.on('click', () => {
      showMainWindow()
      if (mainWindow && !mainWindow.isDestroyed()) {
        if (linkPath || notificationId) mainWindow.webContents.send('orbit:navigate', target)
        try { mainWindow.flashFrame(false) } catch { /* ignore */ }
      }
    })
    if (!mainWindow || mainWindow.isDestroyed() || !mainWindow.isFocused()) {
      try { mainWindow && mainWindow.flashFrame(true) } catch { /* ignore */ }
    }
    n.show()
  } catch (e) {
    console.warn('[orbit] notify failed', e)
  }
})

ipcMain.on('orbit:set-unread', (_event, count, items) => {
  const n = Math.max(0, Math.floor(Number(count) || 0))
  badgeState.unread = n
  if (Array.isArray(items)) {
    unreadNotificationsForTray = items.slice(0, 6).map((it) => ({
      id: Number(it && it.id) || 0,
      title: String((it && it.title) || ''),
      body: String((it && it.body) || ''),
      severity: String((it && it.severity) || 'info'),
      created_at: String((it && it.created_at) || ''),
      link_path: String((it && (it.link_path || it.path)) || ''),
    }))
  } else if (n === 0) {
    unreadNotificationsForTray = []
  }
  updateBadge()
  buildTrayMenu()
  pushTrayPanelState()
})

ipcMain.handle('orbit:tray-state', async () => trayPanelState())

ipcMain.handle('orbit:tray-action', async (_event, action, payload) => {
  const act = String(action || '')
  if (act === 'open-pending') {
    hideTrayPanel()
    openPendingFromMain(payload || {})
    return true
  }
  if (act === 'open-notification') {
    hideTrayPanel()
    const p = payload || {}
    const target = { path: String(p.link_path || ''), notificationId: Number(p.id) || 0 }
    showMainWindow()
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('orbit:navigate', target)
      try { mainWindow.flashFrame(false) } catch { /* ignore */ }
    }
    // 面板里的未读列表立即移除该条
    if (target.notificationId > 0) {
      unreadNotificationsForTray = unreadNotificationsForTray.filter((x) => x.id !== target.notificationId)
      badgeState.unread = Math.max(0, badgeState.unread - 1)
      updateBadge()
      pushTrayPanelState()
    }
    return true
  }
  if (act === 'open-path') {
    hideTrayPanel()
    showMainWindow()
    if (mainWindow && !mainWindow.isDestroyed() && payload) {
      mainWindow.webContents.send('orbit:navigate', String(payload))
    }
    return true
  }
  if (act === 'show-main') {
    hideTrayPanel()
    showMainWindow()
    return true
  }
  if (act === 'check-update') {
    hideTrayPanel()
    void pollServerUpdate({ silent: false })
    return true
  }
  if (act === 'hide') {
    hideTrayPanel()
    return true
  }
  if (act === 'quit') {
    hideTrayPanel()
    app.isQuitting = true
    app.quit()
    return true
  }
  if (act === 'refresh') {
    await refreshTrayServerHealth()
    pushTrayPanelState()
    return trayPanelState()
  }
  return false
})

ipcMain.handle('orbit:sync-pending', async (_event, items) => syncPendingItems(items))

ipcMain.handle('orbit:set-running', async (_event, count) => setRunningCount(count))

ipcMain.handle('orbit:jump-next-pending', async () => {
  const first = pendingItemsForTray[0]
  if (!first) return false
  openPendingFromMain(first)
  return true
})

ipcMain.on('orbit:quit', () => {
  app.isQuitting = true
  app.quit()
})

ipcMain.handle('orbit:pick-directory', async () => {
  const res = await dialog.showOpenDialog(mainWindow || undefined, { properties: ['openDirectory'] })
  return res.canceled ? '' : res.filePaths[0] || ''
})

// ---------- 生命周期 ----------
app.whenReady().then(async () => {
  config = loadConfig()
  app.setAppUserModelId('com.orbit.desktop')
  registerAppProtocol()
  applyLoginItemSetting(config.openAtLogin)
  buildAppMenu()
  createTray()
  // 全局快捷键：任何应用中按 Ctrl+Shift+O 呼出/隐藏 Orbit
  try {
    globalShortcut.register('CommandOrControl+Shift+O', () => toggleWindowVisibility())
  } catch (e) {
    console.warn('[orbit] register global shortcut failed', e)
  }
  if (process.env.ORBIT_DESKTOP_DEBUG) {
    console.log('[orbit] ready, config=' + JSON.stringify(config) + ' uiDir=' + UI_DIR)
  }
  if (config.serverUrl) {
    createMainWindow()
    startUpdateWatcher()
  } else {
    createSetupWindow()
  }
  // 托盘快捷面板冒烟：注入示例状态，便于验证面板渲染
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_TRAY_PANEL) {
    badgeState = { unread: 2, pending: 1, running: 1 }
    pendingItemsForTray = [{
      key: 'smoke-tray-q1', kind: 'goal', title: '烟测目标', question: '选 A 还是 B？',
      options: ['A', 'B'], path: '/goals/1',
    }]
    unreadNotificationsForTray = [{
      id: 101, title: '烟测通知', body: '实验已完成', severity: 'warning',
      created_at: '2026-12-26 04:50:00', link_path: '/goals/1',
    }]
    lastServerOk = true
  }
  // 托盘快捷面板：预创建（隐藏）并启动服务器健康轮询
  createTrayPanelWindow()
  startTrayHealthWatcher()
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_TRAY_PANEL) showTrayPanel()
  if (config.serverUrl) void refreshTrayServerHealth().then(() => pushTrayPanelState())
  app.on('activate', () => showMainWindow())
})

app.on('window-all-closed', () => {
  // 托盘常驻：只有显式退出（或未启用托盘）才退出；托盘面板窗口不参与“全部窗口关闭”判断
  if (process.platform !== 'darwin' && (!tray || app.isQuitting)) app.quit()
})

app.on('will-quit', () => {
  if (trayHealthTimer) clearInterval(trayHealthTimer)
  trayHealthTimer = null
  if (trayPanelWindow && !trayPanelWindow.isDestroyed()) {
    try { trayPanelWindow.destroy() } catch { /* ignore */ }
  }
  try { globalShortcut.unregisterAll() } catch { /* ignore */ }
  try {
    if (powerBlockerId !== null && powerSaveBlocker.isStarted(powerBlockerId)) {
      powerSaveBlocker.stop(powerBlockerId)
    }
  } catch { /* ignore */ }
  powerBlockerId = null
})

app.on('before-quit', () => {
  app.isQuitting = true
})
