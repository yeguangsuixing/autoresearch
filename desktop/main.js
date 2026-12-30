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
  session,
  powerMonitor,
} = require('electron')
const path = require('node:path')
const fs = require('node:fs')
const crypto = require('node:crypto')
const { pathToFileURL } = require('node:url')
const { computeTrayPanelPosition } = require('./tray-layout.js')
const { resolveUpdateFeed, shouldAutoCheck } = require('./update-feed.js')
const { normalizePrefs: normalizeNotifyPrefs, shouldDesktopNotify } = require('./notify-prefs.js')

// 静默自动更新（electron-updater）：仅打包后的安装版启用；开发环境可用 ORBIT_AUTO_UPDATE_FORCE=1 强制测试
let autoUpdater = null
try {
  autoUpdater = require('electron-updater').autoUpdater
} catch (e) {
  console.warn('[orbit] electron-updater unavailable', e)
}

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
// 自动化冒烟可指定独立 userData 目录，避免污染真实配置与更新缓存
if (process.env.ORBIT_DESKTOP_USER_DATA) {
  try { app.setPath('userData', process.env.ORBIT_DESKTOP_USER_DATA) } catch { /* ignore */ }
}
// 支持通过环境变量指定配置文件（便于多实例/自动化冒烟测试）；默认用户数据目录
const CONFIG_FILE = process.env.ORBIT_DESKTOP_CONFIG || path.join(app.getPath('userData'), 'config.json')
const SMOKE_TEST = process.argv.includes('--smoke')
let mainSmokeDone = false
// ---------- 日志落盘（主进程 console + 渲染进程 warn/error）----------
const LOG_DIR = path.join(path.dirname(CONFIG_FILE), 'logs')
const LOG_FILE = path.join(LOG_DIR, 'orbit.log')
const RENDERER_LOG_FILE = path.join(LOG_DIR, 'renderer.log')
const __consoleOrig = { log: console.log.bind(console), warn: console.warn.bind(console), error: console.error.bind(console) }
function appendLogFile(file, level, args) {
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true })
    try {
      if (fs.existsSync(file) && fs.statSync(file).size > 2 * 1024 * 1024) fs.renameSync(file, file + '.1')
    } catch { /* ignore */ }
    const text = args.map((a) => {
      if (typeof a === 'string') return a
      if (a instanceof Error) return a.stack || a.message
      try { return JSON.stringify(a) } catch { return String(a) }
    }).join(' ')
    fs.appendFileSync(file, `${new Date().toISOString()} [${level}] ${text}\n`, 'utf8')
  } catch { /* 日志写失败不影响主流程 */ }
}
function installLogTee() {
  for (const level of ['log', 'warn', 'error']) {
    console[level] = (...args) => {
      __consoleOrig[level](...args)
      appendLogFile(LOG_FILE, level, args)
    }
  }
}
function readLogTail(file, maxBytes = 24000) {
  try {
    if (!fs.existsSync(file)) return ''
    const buf = fs.readFileSync(file)
    const slice = buf.length > maxBytes ? buf.subarray(buf.length - maxBytes) : buf
    return slice.toString('utf8')
  } catch {
    return ''
  }
}
installLogTee()
// 自动更新状态（主进程 → 渲染进程横幅 / 托盘菜单与面板 / 菜单）
const AUTO_UPDATE_CHECK_MS = 30 * 60 * 1000
const updaterState = { status: 'idle', version: '', percent: 0, message: '', checkedAt: '' }
let lastAutoUpdateCheck = 0
let updaterInitialized = false
let updateReadyNotified = false
let autoInstallTimer = null

/** @type {{ serverUrl?: string; closeToTray?: boolean; windowBounds?: {x?:number,y?:number,width?:number,height?:number}; maximized?: boolean }} */
let config = {}
// 登录令牌的持久化放在用户数据目录的独立文件（不进 config.json，不随配置导出）；
// electron.safeStorage 可用时用 DPAPI 等系统密钥加密（enc:v1:...），不可用时明文存储并标记 enc 不可用
const TOKEN_FILE = path.join(path.dirname(CONFIG_FILE), 'token.dat')
let tokenCache = null
// 当前 tokenCache 是否为“记住登录”的持久令牌（落盘 token.dat）；未勾选记住登录时为 false（仅进程内存）
let tokenPersisted = false

function readTokenFile() {
  try {
    if (!fs.existsSync(TOKEN_FILE)) return ''
    return fs.readFileSync(TOKEN_FILE, 'utf8').trim()
  } catch {
    return ''
  }
}

function loadToken() {
  const raw = readTokenFile()
  if (!raw) return ''
  if (raw.startsWith('enc:v1:')) {
    try {
      const { safeStorage } = require('electron')
      if (safeStorage && safeStorage.isEncryptionAvailable()) {
        return safeStorage.decryptString(Buffer.from(raw.slice(7), 'base64'))
      }
    } catch {
      /* 解密失败按无令牌处理，前端会重新登录 */
    }
    return ''
  }
  if (raw.startsWith('plain:v1:')) return raw.slice(9)
  return ''
}

function saveToken(token, opts = {}) {
  tokenCache = String(token || '')
  // “记住登录”：默认持久保存；不记住时只留在当前进程内存（清空本次退出前的 token.dat），
  // 退出应用后不会自动登录，符合公共设备不记住登录的预期。
  const persist = opts && opts.persist !== false
  tokenPersisted = Boolean(tokenCache) && persist
  try {
    fs.mkdirSync(path.dirname(TOKEN_FILE), { recursive: true })
    if (!tokenCache || !persist) {
      if (fs.existsSync(TOKEN_FILE)) fs.unlinkSync(TOKEN_FILE)
      if (!tokenCache) return { stored: false, encrypted: false }
      return { stored: false, encrypted: false, sessionOnly: true }
    }
    let encrypted = false
    let payload = 'plain:v1:' + tokenCache
    try {
      const { safeStorage } = require('electron')
      if (safeStorage && safeStorage.isEncryptionAvailable()) {
        payload = 'enc:v1:' + safeStorage.encryptString(tokenCache).toString('base64')
        encrypted = true
      }
    } catch {
      /* fall back to plain */
    }
    fs.writeFileSync(TOKEN_FILE, payload, 'utf8')
    return { stored: true, encrypted }
  } catch {
    tokenPersisted = false
    return { stored: false, encrypted: false }
  }
}

function tokenSecurityInfo() {
  try {
    const { safeStorage } = require('electron')
    return {
      safeStorageAvailable: Boolean(safeStorage && safeStorage.isEncryptionAvailable()),
      backend: process.platform === 'win32' ? 'dpapi' : process.platform === 'darwin' ? 'keychain' : 'basic_text',
      stored: fs.existsSync(TOKEN_FILE),
      encrypted: readTokenFile().startsWith('enc:v1:'),
    }
  } catch {
    return { safeStorageAvailable: false, backend: 'none', stored: false, encrypted: false }
  }
}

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
  const started = Date.now()
  try {
    const res = await net.fetch(target + '/healthz', { signal: controller.signal, cache: 'no-store' })
    if (!res.ok) return { ok: false, error: `服务器返回 HTTP ${res.status}` }
    let health = null
    try { health = await res.json() } catch { /* old server may not return json */ }
    return {
      ok: true,
      url: target,
      latencyMs: Date.now() - started,
      service: health?.service || '',
      apiVersion: health?.api_version || '',
      serverTime: health?.time || '',
    }
  } catch (e) {
    return { ok: false, error: '无法连接服务器：' + (e?.message || String(e)), latencyMs: Date.now() - started }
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
  // 服务器策略更新后顺带触发静默自动更新检查（有更新源时，30 分钟内不重复检查）
  if (config.autoUpdate !== false && autoUpdateFeed()) {
    void runAutoUpdateCheck({ manual: false })
  }
  if (state === 'ok' || state === 'unknown') return result
  // 同一状态（含远程 build / 目标版本）只弹一次，避免每 5 分钟骚扰
  const key = `${state}:${result.remoteBuild || ''}:${result.latest_version || ''}:${result.min_version || ''}`
  // 服务器版本高于当前：交由静默自动更新处理（下载安装后横幅/菜单显示「重启安装」），此处不弹更新对话框；
  // 仍记录 pendingUpdate 供前端横幅与菜单使用
  if (state === 'desktop-outdated' || state === 'unsupported') {
    if (config.autoUpdate !== false && autoUpdateFeed()) {
      if (config.notifiedUpdateKey !== key) saveConfig({ notifiedUpdateKey: key, pendingUpdate: result })
      return result
    }
  }
  if (config.notifiedUpdateKey === key) return result
  saveConfig({ notifiedUpdateKey: key, pendingUpdate: result })
  if (mainWindow && !mainWindow.isDestroyed() && !options.silent && !SMOKE_TEST) {
    showUpdateDialogOnce(result)
  }
  return result
}

// ---------- 静默自动更新（electron-updater generic provider） ----------
function autoUpdateEnabled() {
  if (config.autoUpdate === false) return false
  if (process.env.ORBIT_DISABLE_AUTO_UPDATE && process.env.ORBIT_DISABLE_AUTO_UPDATE !== '0') return false
  if (SMOKE_TEST && !process.env.ORBIT_AUTO_UPDATE_FORCE && !process.env.ORBIT_SMOKE_UPDATER) return false
  if (!app.isPackaged && !process.env.ORBIT_AUTO_UPDATE_FORCE && !process.env.ORBIT_SMOKE_UPDATER) return false
  if (!autoUpdater) return false
  return true
}

function autoUpdateFeed() {
  const serverPolicyForFeed = { ...serverPolicy }
  if (!serverPolicyForFeed.update_url && !serverPolicyForFeed.download_url) {
    // 服务器策略还没拉到：用配置项兜底
  }
  return resolveUpdateFeed({
    envUrl: process.env.ORBIT_DESKTOP_UPDATE_URL || '',
    configUrl: config.updateUrl || '',
    serverPolicy: serverPolicyForFeed,
    serverOrigin: serverOrigin(),
  })
}

function updaterSnapshot() {
  return {
    enabled: autoUpdateEnabled(),
    status: updaterState.status,
    version: updaterState.version || '',
    percent: updaterState.percent || 0,
    message: updaterState.message || '',
    checkedAt: updaterState.checkedAt || '',
    feed: autoUpdateFeed(),
    currentVersion: app.getVersion(),
  }
}

function setUpdaterState(patch) {
  Object.assign(updaterState, patch || {})
  pushUpdaterState()
  buildTrayMenu()
  pushTrayPanelState()
}

function pushUpdaterState() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    try { mainWindow.webContents.send('orbit:updater-state', updaterSnapshot()) } catch { /* ignore */ }
  }
}

function initAutoUpdater() {
  if (updaterInitialized || !autoUpdater) return
  updaterInitialized = true
  autoUpdater.autoDownload = true
  autoUpdater.autoInstallOnAppQuit = true
  autoUpdater.allowPrerelease = false
  autoUpdater.logger = null
  autoUpdater.on('checking-for-update', () => {
    lastAutoUpdateCheck = Date.now()
    setUpdaterState({ status: 'checking', message: '', checkedAt: new Date().toISOString() })
  })
  autoUpdater.on('update-not-available', () => {
    setUpdaterState({ status: 'idle', version: '', percent: 0, message: '已是最新版本' })
  })
  autoUpdater.on('update-available', (info) => {
    setUpdaterState({ status: 'downloading', version: String(info?.version || ''), percent: 0, message: '' })
  })
  autoUpdater.on('download-progress', (p) => {
    setUpdaterState({ status: 'downloading', percent: Math.round(Number(p?.percent) || 0) })
  })
  autoUpdater.on('update-downloaded', (info) => {
    const version = String(info?.version || '')
    setUpdaterState({ status: 'downloaded', version, percent: 100, message: '' })
    notifyUpdateDownloaded(version)
  })
  autoUpdater.on('error', (err) => {
    setUpdaterState({ status: 'error', message: String(err?.message || err).slice(0, 300) })
  })
}

/** 下载完成后：弹系统通知 + 若「静默自动安装」开启且当前空闲（无生成中对话）则自动重启安装 */
function notifyUpdateDownloadedSafe(version) {
  // 兼容旧调用名
  return notifyUpdateDownloaded(version)
}

function notifyUpdateDownloaded(version) {
  if (updateReadyNotified) return
  updateReadyNotified = true
  const silentInstall = config.silentAutoInstall !== false
  const lines = [
    `新版本 ${version || ''} 已下载完成。`,
    silentInstall ? '窗口空闲（未聚焦且无生成中对话）时自动重启安装；点击本通知可立即重启安装。' : '退出应用时自动安装；点击本通知可立即重启安装。',
  ]
  flashAndNotify('Orbit 新版本已就绪', lines.join('\n'), '', {
    urgency: 'normal',
    onClick: () => {
      void quitAndInstallNow('点击通知')
    },
  })
  if (silentInstall) scheduleAutoInstall(version)
}

/**
 * 静默自动重启安装的保守策略：下载完成后等待 30 秒，仅在「无生成中对话、无待回答问题、主窗口未聚焦或隐藏」
 * 时才自动重启安装；用户正在使用、正在生成对话或有待回答问题时继续等待（窗口失焦/对话结束/回答问题后再次触发）。
 */
function scheduleAutoInstall(version, delayMs = 30000) {
  if (autoInstallTimer) clearTimeout(autoInstallTimer)
  saveConfig({ autoInstallPendingVersion: version || '' })
  autoInstallTimer = setTimeout(() => {
    autoInstallTimer = null
    if (updaterState.status !== 'downloaded') return
    const winBusy = Boolean(mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible() && mainWindow.isFocused())
    if (badgeState.running > 0 || badgeState.pending > 0 || winBusy) return
    saveConfig({ autoInstallPendingVersion: '' })
    void quitAndInstallNow('空闲自动安装')
  }, Math.max(1000, Number(delayMs) || 30000))
}

async function quitAndInstallNow(reason) {
  try {
    if (reason) console.log('[orbit] quitAndInstall: ' + reason)
    app.isQuitting = true
    setImmediate(() => {
      try {
        autoUpdater.quitAndInstall(false, true)
      } catch (e) {
        console.warn('[orbit] quitAndInstall failed', e)
        app.quit()
      }
    })
  } catch (e) {
    console.warn('[orbit] quitAndInstall failed', e)
    app.isQuitting = true
    app.quit()
  }
}

/** 统一退出入口：有已下载的更新时自动静默安装，否则直接退出 */
function quitApplication() {
  if (updaterState.status === 'downloaded' && autoUpdater && !SMOKE_TEST) {
    void quitAndInstallNow('退出时安装')
    return
  }
  app.isQuitting = true
  app.quit()
}

async function runAutoUpdateCheck(options = {}) {
  if (!autoUpdateEnabled()) return updaterSnapshot()
  const feed = autoUpdateFeed()
  if (!feed) return updaterSnapshot()
  if (updaterState.status === 'checking' || updaterState.status === 'downloading' || updaterState.status === 'downloaded') {
    return updaterSnapshot()
  }
  initAutoUpdater()
  if (!options.manual && !shouldAutoCheck({
    enabled: true,
    feed,
    status: updaterState.status,
    now: Date.now(),
    lastCheckAt: lastAutoUpdateCheck,
    intervalMs: AUTO_UPDATE_CHECK_MS,
  })) {
    return updaterSnapshot()
  }
  try {
    autoUpdater.setFeedURL({ provider: 'generic', url: feed })
    lastAutoUpdateCheck = Date.now()
    setUpdaterState({ status: 'checking', message: '', checkedAt: new Date().toISOString() })
    await autoUpdater.checkForUpdates()
  } catch (e) {
    setUpdaterState({ status: 'error', message: String(e?.message || e).slice(0, 300) })
  }
  return updaterSnapshot()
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
const TRAY_PANEL_HEIGHT = 720
let trayPanelWindow = null
let trayClickTimer = null
let powerBlockerId = null
// ---------- 实验监控置顶小窗 ----------
const MONITOR_WINDOW_WIDTH = 420
const MONITOR_WINDOW_HEIGHT = 560
let monitorWindow = null
let monitorData = null
let monitorUpdatedAt = ''
let monitorBoundsTimer = null
// 冒烟观测：最近一次转发给渲染进程的快捷回答 / 目标控制请求
let lastQuickAnswerPayload = null
let lastGoalActionPayload = null
// 全局快速输入条（Ctrl+Shift+Space）：给当前协调者/草稿发消息
const QUICK_INPUT_WIDTH = 560
const QUICK_INPUT_HEIGHT = 192
let quickInputWindow = null
let quickTargets = []
let quickSendPayload = null
// 冒烟观测：令牌存储（验证 safeStorage 加密落盘）
let tokenSmokeResult = null
let lockSmokeSent = false
// 系统通知偏好（分类开关 / 免打扰 / 静音目标项目 / 聚合窗口），由渲染进程同步并持久化到 config.notifyPrefs
let notifyPrefs = normalizeNotifyPrefs({})
let notifBuffer = []
let notifBufferTimer = null
// 连接状态：由渲染进程（SSE + 健康探测）同步；连续失败达阈值时发断线系统通知并保持托盘红点
let connectionState = { status: 'online', attempts: 0, since: 0 }
let connectionDownNotified = false
let lastDiagnosis = null
let lastReconnectNotifyAt = 0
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
  const mStats = monitorData && monitorData.stats ? monitorData.stats : {}
  const runningExps = Number(mStats.running_experiments) || 0
  const parts = []
  if (connectionState.status === 'offline') parts.push('服务器连接中断')
  else if (connectionState.status === 'reconnecting') parts.push('服务器重连中')
  if (pending > 0) parts.push(`${pending} 个待回答`)
  if (runningExps > 0) parts.push(`${runningExps} 个实验运行中`)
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
  setTrayAlert(pending > 0 || unread > 0 || connectionState.status === 'offline')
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
  // 待回答问题清空后，如果新版本已下载且开启静默自动安装，重新安排空闲安装
  if (badgeState.pending === 0 && updaterState.status === 'downloaded' && config.silentAutoInstall !== false) {
    scheduleAutoInstall(updaterState.version || config.autoInstallPendingVersion || '', 10000)
  }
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
  // 对话空闲后：若自动更新已下载完成且有挂起的静默安装，重新安排重启安装
  if (n === 0 && updaterState.status === 'downloaded' && config.silentAutoInstall !== false) {
    scheduleAutoInstall(updaterState.version || config.autoInstallPendingVersion || '', 10000)
  }
  return n
}

function toggleWindowVisibility() {
  if (mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible() && mainWindow.isFocused()) {
    mainWindow.hide()
  } else {
    showMainWindow()
  }
}

/** 自签名证书开关：只影响本应用会话的证书校验（默认使用系统校验） */
function applyInsecureTlsSetting() {
  try {
    session.defaultSession.setCertificateVerifyProc((request, callback) => {
      if (config.allowInsecureTls) callback(0)
      else callback(-3) // 使用 Chromium 默认校验
    })
  } catch {
    /* ignore */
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
      try { if (typeof opts.onClick === 'function') opts.onClick() } catch { /* ignore */ }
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
  app.on('second-instance', (_event, argv) => {
    const args = Array.isArray(argv) ? argv : []
    if (args.includes('--monitor')) showMonitorWindow()
    else if (args.includes('--quick')) showQuickInputWindow()
    else showMainWindow()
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
  const setupHeight = process.env.ORBIT_SMOKE_SETUP_DIAG ? 680 : 600
  setupWindow = new BrowserWindow({
    width: 620,
    height: setupHeight,
    minWidth: 560,
    minHeight: 420,
    resizable: true,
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
        if (process.env.ORBIT_SMOKE_SETUP_DIAG) {
          // 设置窗口诊断面板冒烟：填入地址、点击运行诊断、读取诊断条目并截图
          try {
            await setupWindow.webContents.executeJavaScript(
              `(async () => {
                const inp = document.getElementById('server-url')
                inp.value = ${JSON.stringify(process.env.ORBIT_SMOKE_SETUP_DIAG)}
                document.getElementById('btn-diag').click()
                for (let i = 0; i < 40; i += 1) {
                  const ul = document.getElementById('diag-list')
                  if (ul && ul.children.length > 0 && !document.getElementById('btn-diag').disabled) break
                  await new Promise((r) => setTimeout(r, 150))
                }
                return true
              })()`,
            )
            await new Promise((r) => setTimeout(r, 250))
            const diagInfo = await setupWindow.webContents.executeJavaScript(
              `(() => ({
                title: document.getElementById('diag-title').textContent,
                meta: document.getElementById('diag-meta').textContent,
                items: Array.from(document.querySelectorAll('#diag-list li')).map((li) => li.innerText.replace(/\\s+/g, ' ').trim()),
                status: document.getElementById('status').textContent,
                viewport: { width: window.innerWidth, height: window.innerHeight },
                bodyScroll: { scrollHeight: document.documentElement.scrollHeight, clientHeight: document.documentElement.clientHeight },
              }))()`,
            )
            console.log('SMOKE_SETUP_DIAG_RESULT ' + JSON.stringify(diagInfo))
            if (process.env.ORBIT_SMOKE_SETUP_DIAG_SHOT) {
              const img = await setupWindow.webContents.capturePage()
              fs.writeFileSync(process.env.ORBIT_SMOKE_SETUP_DIAG_SHOT, img.toPNG())
            }
          } catch (e) {
            console.error('SMOKE_SETUP_DIAG_ERROR ' + (e?.message || e))
          }
          setTimeout(() => { app.isQuitting = true; app.exit(0) }, 300)
          return
        }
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

/** 把窗口矩形夹回可见显示器工作区：位置在已拔掉/移走的显示器上时居中回主屏 */
function clampBoundsToWorkAreas(bounds) {
  try {
    const displays = screen.getAllDisplays().map((d) => d.workArea)
    const b = {
      x: Number(bounds.x) || 0,
      y: Number(bounds.y) || 0,
      width: Math.max(200, Number(bounds.width) || 1000),
      height: Math.max(150, Number(bounds.height) || 640),
    }
    const visible = displays.some((wa) => (
      b.x < wa.x + wa.width - 60 && b.x + b.width > wa.x + 60 &&
      b.y < wa.y + wa.height - 40 && b.y + b.height > wa.y + 40
    ))
    if (visible) return b
    const wa = screen.getPrimaryDisplay().workArea
    const width = Math.min(b.width, wa.width)
    const height = Math.min(b.height, wa.height)
    return {
      x: Math.round(wa.x + (wa.width - width) / 2),
      y: Math.round(wa.y + (wa.height - height) / 2),
      width,
      height,
    }
  } catch {
    return bounds
  }
}

function repairOffscreenWindows() {
  try {
    for (const w of [mainWindow, monitorWindow, setupWindow]) {
      if (!w || w.isDestroyed() || w.isMinimized() || w.isMaximized()) continue
      const b = w.getBounds()
      const next = clampBoundsToWorkAreas(b)
      if (next.x !== b.x || next.y !== b.y || next.width !== b.width || next.height !== b.height) w.setBounds(next)
    }
    hideTrayPanel()
  } catch {
    /* ignore */
  }
}

function applyWindowBounds(win) {
  const bounds = config.windowBounds
  if (bounds && Number.isFinite(bounds.width) && bounds.width >= 800) {
    const clamped = clampBoundsToWorkAreas({
      x: Number.isFinite(bounds.x) ? bounds.x : undefined,
      y: Number.isFinite(bounds.y) ? bounds.y : undefined,
      width: Math.min(Math.max(bounds.width, 1000), 4000),
      height: Math.min(Math.max(bounds.height, 640), 3000),
    })
    win.setBounds(clamped)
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
  // 窗口失焦且新版本已下载等待空闲安装：重新安排一次空闲安装检查
  win.on('blur', () => {
    if (updaterState.status === 'downloaded' && config.silentAutoInstall !== false) {
      scheduleAutoInstall(updaterState.version || config.autoInstallPendingVersion || '', 8000)
    }
  })
  // 渲染进程崩溃：记录日志并显示提示，主窗口重载恢复页面
  let rendererCrashNotifiedAt = 0
  win.webContents.on('render-process-gone', (_e, details) => {
    console.error('[orbit] renderer gone: ' + JSON.stringify(details))
    if (SMOKE_TEST || details?.reason === 'clean-exit') return
    if (Date.now() - rendererCrashNotifiedAt < 60000) return
    rendererCrashNotifiedAt = Date.now()
    flashAndNotify('Orbit 界面进程异常退出', '正在自动恢复页面。如反复出现，请在菜单「文件 → 导出诊断包」后反馈。', '', { flash: false })
    setTimeout(() => {
      if (win && !win.isDestroyed()) {
        try { win.webContents.reload() } catch { /* ignore */ }
      }
    }, 800)
  })
  win.webContents.on('did-fail-load', (_e, code, desc, url) => {
    if (code === -3) return // 中断的导航（重定向/取消）
    console.warn(`[orbit] did-fail-load ${code} ${desc} ${url}`)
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
  // 渲染进程日志落盘（warn/error 级别 + 调试输出），便于导出诊断包
  win.webContents.on('console-message', (event, level, message) => {
    const lvl = typeof event?.level === 'number' ? event.level : level
    const msg = typeof event?.message === 'string' ? event.message : message
    const text = String(msg || '')
    const isWarnOrError = lvl >= 2 || text.includes('[orbit-error]')
    if (isWarnOrError || process.env.ORBIT_DESKTOP_DEBUG) {
      appendLogFile(RENDERER_LOG_FILE, lvl >= 3 ? 'error' : lvl === 2 ? 'warn' : 'debug', [text])
    }
    if (process.env.ORBIT_DESKTOP_DEBUG) __consoleOrig.log(`[orbit][renderer:${lvl}] ${text}`)
  })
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
        if (process.env.ORBIT_SMOKE_LOCK) {
          // 锁屏冒烟：主进程发送 orbit:lock，检查遮罩是否出现；ORBIT_SMOKE_LOCK_SHOT 保存截图
          try {
            if (process.env.ORBIT_SMOKE_LOCK_SHOT) {
              await new Promise((r) => setTimeout(r, 300))
              const img = await mainWindow.webContents.capturePage()
              fs.writeFileSync(process.env.ORBIT_SMOKE_LOCK_SHOT, img.toPNG())
            }
            mainWindow.webContents.send('orbit:lock')
            lockSmokeSent = true
            for (let i = 0; i < 20; i += 1) {
              const ok = await mainWindow.webContents.executeJavaScript(
                `Boolean(document.querySelector('[data-testid="lock-screen"]'))`,
              )
              if (ok) break
              await new Promise((r) => setTimeout(r, 100))
            }
            const lockInfo = await mainWindow.webContents.executeJavaScript(
              `(() => { const el = document.querySelector('[data-testid="lock-screen"]'); return {
                hasLock: Boolean(el),
                hasPassword: Boolean(document.querySelector('[data-testid="lock-password"]')),
                text: el ? el.innerText.replace(/\\s+/g, ' ').trim().slice(0, 120) : '',
              } })()`,
            )
            console.log('SMOKE_LOCK_RESULT ' + JSON.stringify(lockInfo))
            if (process.env.ORBIT_SMOKE_LOCK_SHOT) {
              await new Promise((r) => setTimeout(r, 300))
              const img = await mainWindow.webContents.capturePage()
              fs.writeFileSync(process.env.ORBIT_SMOKE_LOCK_SHOT, img.toPNG())
            }
          } catch (e) {
            console.error('SMOKE_LOCK_ERROR ' + (e?.message || e))
          }
          setTimeout(() => {
            app.isQuitting = true
            app.exit(0)
          }, 200)
          mainSmokeDone = true
          return
        }
        if (process.env.ORBIT_SMOKE_TRAY_PANEL || process.env.ORBIT_SMOKE_UPDATER || process.env.ORBIT_SMOKE_MONITOR || process.env.ORBIT_SMOKE_DIAGNOSE || process.env.ORBIT_SMOKE_QUICK_INPUT || process.env.ORBIT_SMOKE_DIAGNOSTICS || process.env.ORBIT_SMOKE_LOCK) {
          // 由托盘面板 / 自动更新 / 监控小窗冒烟输出并退出；先标记主窗口冒烟完成，避免提前退出导致渲染帧被销毁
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
  hideQuickInputWindow()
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

// ---------- 连接状态 / 诊断 ----------
function connectionBannerText() {
  if (connectionState.status !== 'offline') {
    return connectionState.status === 'reconnecting' ? '与服务器的连接不稳定，正在重连…' : ''
  }
  return connectionState.attempts > 1
    ? `与服务器的连接已断开，正在自动重连（第 ${connectionState.attempts} 次）…`
    : '与服务器的连接已断开，正在自动重连…'
}

function pushConnectionState() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    try {
      mainWindow.webContents.send('orbit:connection-changed', {
        status: connectionState.status,
        attempts: connectionState.attempts,
        since: connectionState.since,
        text: connectionBannerText(),
      })
    } catch {
      /* ignore */
    }
  }
  updateBadge()
  buildTrayMenu()
  pushTrayPanelState()
}

function setConnectionState(next) {
  const prev = connectionState.status
  const status = ['online', 'reconnecting', 'offline'].includes(next?.status) ? next.status : 'online'
  connectionState = {
    status,
    attempts: Math.max(0, Math.floor(Number(next?.attempts) || 0)),
    since: Math.max(0, Math.floor(Number(next?.since) || 0)),
  }
  const offlineSince = connectionState.since ? Date.now() - connectionState.since : 0
  if (status === 'offline') {
    if (!connectionDownNotified && offlineSince >= 8000) {
      connectionDownNotified = true
      lastReconnectNotifyAt = Date.now()
      flashAndNotify('与 Orbit 服务器的连接已断开', `${serverHostOf(config.serverUrl || '') || '服务器'} 暂时不可达，正在自动重连。`, '', {
        flash: false,
        onClick: () => { void diagnoseServer() },
      })
    }
  } else if (prev === 'offline' && status === 'online') {
    connectionDownNotified = false
    if (lastReconnectNotifyAt) {
      flashAndNotify('已重新连接 Orbit 服务器', serverHostOf(config.serverUrl || '') || '连接已恢复', '', { flash: false })
      lastReconnectNotifyAt = 0
    }
  } else if (status === 'online') {
    connectionDownNotified = false
  }
  pushConnectionState()
  return { ...connectionState }
}

/** 连接诊断：依次检查 健康接口 / 登录鉴权 / API 版本 / SSE / 更新源 / CORS 响应头 */
async function diagnoseServer(urlOverride) {
  const override = urlOverride ? normalizeServerUrl(urlOverride) : ''
  const base = override || serverOrigin()
  const started = Date.now()
  const checks = []
  const push = (key, label, ok, detail) => checks.push({ key, label, ok, detail: String(detail || '').slice(0, 200) })
  if (!base) {
    lastDiagnosis = { ok: false, at: new Date().toISOString(), detail: '尚未配置服务器地址', checks: [] }
    return lastDiagnosis
  }
  const fetchJson = async (url, opts = {}) => {
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), opts.timeout || 5000)
    try {
      const res = await net.fetch(url, { cache: 'no-store', signal: ctrl.signal, headers: opts.headers || {} })
      let body = null
      try { body = await res.json() } catch { body = null }
      return { ok: res.ok, status: res.status, body, headers: res.headers, error: '' }
    } catch (e) {
      return { ok: false, status: 0, body: null, headers: null, error: String(e?.message || e) }
    } finally {
      clearTimeout(timer)
    }
  }
  // 1. 可达性 + 根 /healthz（带上桌面端来源 Origin，同时验证服务端 CORS 是否放行 app://bundle）
  const health = await fetchJson(base + '/healthz', { headers: { Origin: 'app://bundle' } })
  push('reachable', '服务器可达', health.status > 0, health.status > 0 ? `${health.status} · ${Date.now() - started}ms` : health.error)
  const healthOk = health.ok && health.body && health.body.ok === true
  push('health', '健康接口 /healthz', healthOk, healthOk
    ? `${health.body.service || 'orbit'} · API v${health.body.api_version || '?'}${health.body.time ? ' · ' + health.body.time : ''}`
    : `HTTP ${health.status || '失败'}${health.error ? ' ' + health.error : ''}`)
  // 2. CORS 预检头（桌面端来源 app://bundle）
  const cors = health.headers ? health.headers.get('access-control-allow-origin') : null
  push('cors', '跨域访问（CORS）', Boolean(cors), cors ? `Access-Control-Allow-Origin: ${cors}` : '未返回 CORS 响应头，桌面端请求可能被拦截')
  // 3. 登录鉴权：未带令牌访问需登录接口应返回 401
  const authProbe = await fetchJson(base + '/api/v1/notifications/unread-count')
  push('auth', '登录鉴权接口', authProbe.status === 401 || authProbe.status === 200,
    authProbe.status === 401 ? '未登录返回 401（正常）' : `HTTP ${authProbe.status || authProbe.error}`)
  // 4. 版本策略 + API 版本
  const meta = await fetchJson(base + '/api/v1/meta/build')
  const apiVersion = meta.body && meta.body.api_version
  push('meta', '版本握手 /meta/build', meta.ok && Boolean(meta.body),
    meta.ok ? `UI ${meta.body?.build || '?'} · API v${apiVersion || '?'}` : `HTTP ${meta.status || meta.error}`)
  push('api-version', 'API 版本兼容', meta.ok && (!apiVersion || String(apiVersion) === '1'),
    apiVersion ? `服务端 v${apiVersion}，桌面端要求 v1` : (meta.ok ? '服务端未声明 api_version（旧版本）' : '无法获取版本策略'))
  // 5. SSE 事件流：能否建立连接（读到 connected 事件）
  let sseOk = false
  let sseDetail = ''
  try {
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), 4000)
    const res = await net.fetch(base + '/api/v1/events/stream?token=probe', { cache: 'no-store', signal: ctrl.signal })
    sseDetail = res.status === 401 ? '需有效令牌（连接正常）' : `HTTP ${res.status}`
    sseOk = res.status === 401 || res.status === 200
    try { await res.body?.cancel() } catch { /* ignore */ }
    clearTimeout(timer)
  } catch (e) {
    sseDetail = String(e?.message || e)
  }
  push('sse', '实时事件流（SSE）', sseOk, sseDetail)
  // 6. 更新源（静默自动更新）
  if (!meta.ok) {
    push('update-feed', '自动更新源', false, '无法获取版本策略')
  } else if (meta.body && (meta.body.desktop?.update_url || meta.body.desktop?.download_url)) {
    const updateUrl = meta.body.desktop.update_url || ''
    if (updateUrl) {
      const latest = await fetchJson(updateUrl + 'latest.yml')
      push('update-feed', '自动更新源 latest.yml', latest.ok, latest.ok ? `HTTP 200 · ${updateUrl}` : `HTTP ${latest.status || latest.error} · ${updateUrl}`)
    } else {
      push('update-feed', '自动更新源', false, '服务端未提供 update_url，无法静默自动更新')
    }
  } else {
    push('update-feed', '自动更新源', true, '服务端未配置更新源（仅手动下载）')
  }
  const hardFail = checks.some((c) => ['reachable', 'health', 'auth'].includes(c.key) && !c.ok)
  const softFail = checks.some((c) => ['cors', 'sse', 'update-feed', 'api-version'].includes(c.key) && !c.ok)
  lastDiagnosis = {
    ok: !hardFail && !softFail,
    at: new Date().toISOString(),
    serverUrl: base,
    elapsedMs: Date.now() - started,
    checks,
  }
  return lastDiagnosis
}

async function showDiagnosisDialog() {
  const result = await diagnoseServer()
  const lines = result.checks.map((c) => `${c.ok ? '✓' : '✗'} ${c.label}：${c.detail}`).join('\n')
  const detail = (`服务器：${result.serverUrl || '未配置'}\n耗时：${result.elapsedMs || 0}ms\n\n${lines || result.detail || ''}`).slice(0, 2000)
  dialog.showMessageBox(mainWindow || undefined, {
    type: result.ok ? 'info' : 'warning',
    title: '连接诊断',
    message: result.ok ? '连接诊断通过' : '连接诊断发现问题',
    detail,
    buttons: ['知道了'],
  })
  return result
}

function trayPanelState() {
  const mon = monitorPayload()
  return {
    serverUrl: config.serverUrl || '',
    serverHost: serverHostOf(config.serverUrl || ''),
    serverOk: connectionState.status === 'offline' ? false : lastServerOk,
    connection: { ...connectionState, text: connectionBannerText() },
    badge: { ...badgeState },
    updater: updaterSnapshot(),
    monitor: {
      stats: mon.stats,
      goals: mon.goals.slice(0, 3).map((g) => ({
        id: g.id,
        name: g.name || '',
        state: g.state || '',
        live_count: Number(g.live_count) || 0,
        slots_used: Number(g.slots_used) || 0,
        slots_total: Number(g.slots_total) || 0,
        pending_question: Boolean(g.pending_question),
        experiments: (Array.isArray(g.experiments) ? g.experiments : []).slice(0, 3).map((e) => ({
          serial: e.serial, device: e.device || '', stage: e.stage || '', progress: Number(e.progress) || 0, mode: e.mode || '',
        })),
      })),
    },
    pending: pendingItemsForTray.map((it) => ({
      key: it.key,
      kind: it.kind || '',
      targetId: it.targetId,
      title: it.title || '',
      question: it.question || '',
      questionText: it.questionText || it.question || '',
      questionCount: Number(it.questionCount) || 1,
      questionId: it.questionId || '',
      options: Array.isArray(it.options) ? it.options : [],
      quickAnswer: Boolean(it.quickAnswer),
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
  // 面板高度按当前待回答/通知列表估算内容高度（上限 600）；更新横幅显示时再增加 46px
  // 待回答条目有可快捷点击的选项行时各多约 28px
  let quickExtra = 0
  for (const it of pendingItemsForTray.slice(0, 6)) {
    if (it.quickAnswer && Array.isArray(it.options) && it.options.length) quickExtra += 28
  }
  const extra = Math.min(6, pendingItemsForTray.length) * 62 + Math.min(6, unreadNotificationsForTray.length) * 62 + quickExtra
  const updaterExtra = (updaterState.status === 'downloaded' || updaterState.status === 'downloading' || updaterState.status === 'checking') ? 46 : 0
  const connExtra = connectionState.status !== 'online' ? 46 : 0
  let monitorExtra = 0
  if (monitorData && monitorData.stats && (Number(monitorData.stats.running_experiments) || 0) > 0) {
    const goals = Array.isArray(monitorData.goals) ? monitorData.goals.slice(0, 3) : []
    let exps = 0
    for (const g of goals) exps += Math.min(3, Array.isArray(g.experiments) ? g.experiments.length : 0)
    monitorExtra = 44 + goals.length * 30 + exps * 22
  }
  const height = Math.min(TRAY_PANEL_HEIGHT, 380 + extra + updaterExtra + monitorExtra + connExtra)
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
      updaterBanner: Boolean((document.getElementById('upd-banner') || {}).style && document.getElementById('upd-banner').style.display !== 'none'),
      updaterText: (document.getElementById('upd-text') || {}).textContent || '',
      hasInstallUpdate: Boolean(document.getElementById('btn-install') && document.getElementById('btn-install').style.display !== 'none'),
      viewport: { width: window.innerWidth, height: window.innerHeight },
      mainScroll: { scrollHeight: (document.querySelector('main') || {}).scrollHeight || 0, clientHeight: (document.querySelector('main') || {}).clientHeight || 0 },
      footerBottom: Math.round((document.querySelector('footer') || { getBoundingClientRect: () => ({ bottom: 0 }) }).getBoundingClientRect().bottom),
      navCount: document.querySelectorAll('.nav button').length,
      quickOptions: document.querySelectorAll('[data-testid="tray-quick-option"]').length,
      monitorGoals: document.querySelectorAll('[data-testid="tray-monitor-goal"]').length,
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
  // 快捷回答：点击第一个选项按钮，应直接把答案转发给渲染进程（面板保持打开）
  if (info.quickOptions > 0) {
    lastQuickAnswerPayload = null
    await w.webContents.executeJavaScript(
      `(() => { const b = document.querySelector('[data-testid="tray-quick-option"]'); if (b) b.click(); return Boolean(b) })()`,
    )
    await new Promise((r) => setTimeout(r, 300))
    console.log('SMOKE_TRAY_QUICK_ANSWER ' + JSON.stringify({
      forwarded: lastQuickAnswerPayload,
      panelVisible: Boolean(trayPanelWindow && !trayPanelWindow.isDestroyed() && trayPanelWindow.isVisible()),
    }))
  }
  // 点击第一条待回答问题：应隐藏面板并显示主窗口
  await w.webContents.executeJavaScript(
    `(() => { const it = document.querySelector('[data-testid="tray-pending-item"] .item-title') || document.querySelector('[data-testid="tray-pending-item"]'); if (it) it.click(); return Boolean(it) })()`,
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

// ---------- 实验监控置顶小窗 ----------
/** 把桌面端快捷操作转发给渲染进程执行（渲染进程持有登录令牌与 API 客户端） */
function forwardToRenderer(channel, payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    try {
      mainWindow.webContents.send(channel, payload)
      return true
    } catch {
      /* ignore */
    }
  }
  return false
}

function monitorPayload() {
  const base = monitorData && typeof monitorData === 'object' ? monitorData : {}
  const stats = base.stats && typeof base.stats === 'object' ? base.stats : {}
  return {
    generated_at: String(base.generated_at || monitorUpdatedAt || ''),
    updatedAt: monitorUpdatedAt || '',
    serverUrl: config.serverUrl || '',
    serverHost: serverHostOf(config.serverUrl || ''),
    serverOk: connectionState.status === 'offline' ? false : lastServerOk,
    connection: { ...connectionState, text: connectionBannerText() },
    stats: {
      running_experiments: Number(stats.running_experiments) || 0,
      active_goals: Number(stats.active_goals) || 0,
      slots_total: Number(stats.slots_total) || 0,
      slots_used: Number(stats.slots_used) || 0,
      pending_questions: Number(stats.pending_questions) || 0,
      failed_recent: Number(stats.failed_recent) || 0,
    },
    goals: Array.isArray(base.goals) ? base.goals : [],
    recent_failures: Array.isArray(base.recent_failures) ? base.recent_failures : [],
  }
}

function pushMonitorState() {
  if (monitorWindow && !monitorWindow.isDestroyed()) {
    try {
      monitorWindow.webContents.send('orbit:monitor-state', monitorPayload())
    } catch {
      /* ignore */
    }
  }
}

/** 渲染进程同步实验监控数据（/api/v1/monitor/active 的结果）；null/空对象表示登出或清空 */
function syncMonitorData(data) {
  if (!data || typeof data !== 'object') {
    monitorData = null
    monitorUpdatedAt = ''
  } else {
    monitorData = data
    monitorUpdatedAt = new Date().toISOString()
  }
  pushMonitorState()
  updateBadge()
  buildTrayMenu()
  pushTrayPanelState()
}

function saveMonitorBounds() {
  if (!monitorWindow || monitorWindow.isDestroyed() || monitorWindow.isMinimized()) return
  try {
    const b = monitorWindow.getBounds()
    saveConfig({ monitorBounds: { x: b.x, y: b.y, width: b.width, height: b.height } })
  } catch {
    /* ignore */
  }
}

function scheduleSaveMonitorBounds() {
  if (monitorBoundsTimer) clearTimeout(monitorBoundsTimer)
  monitorBoundsTimer = setTimeout(() => {
    monitorBoundsTimer = null
    saveMonitorBounds()
  }, 400)
}

function clampMonitorToWorkArea(w) {
  try {
    const b = w.getBounds()
    const display = screen.getDisplayMatching(b)
    const wa = display.workArea
    const width = Math.min(Math.max(b.width, 360), Math.max(360, wa.width))
    const height = Math.min(Math.max(b.height, 320), Math.max(320, wa.height))
    const x = Math.min(Math.max(b.x, wa.x), wa.x + wa.width - width)
    const y = Math.min(Math.max(b.y, wa.y), wa.y + wa.height - height)
    w.setBounds({ x, y, width, height })
  } catch {
    /* ignore */
  }
}

function positionMonitorDefault(w) {
  try {
    const wa = screen.getPrimaryDisplay().workArea
    const [width, height] = w.getSize()
    w.setPosition(Math.round(wa.x + wa.width - width - 20), Math.round(wa.y + wa.height - height - 20))
  } catch {
    /* ignore */
  }
}

function createMonitorWindow() {
  if (monitorWindow && !monitorWindow.isDestroyed()) return monitorWindow
  const saved = config.monitorBounds && typeof config.monitorBounds === 'object' ? config.monitorBounds : {}
  const width = Math.max(360, Math.min(1000, Number(saved.width) || MONITOR_WINDOW_WIDTH))
  const height = Math.max(320, Math.min(1000, Number(saved.height) || MONITOR_WINDOW_HEIGHT))
  monitorWindow = new BrowserWindow({
    width,
    height,
    x: Number.isFinite(saved.x) ? saved.x : undefined,
    y: Number.isFinite(saved.y) ? saved.y : undefined,
    minWidth: 360,
    minHeight: 320,
    frame: false,
    resizable: true,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: false,
    alwaysOnTop: true,
    show: false,
    backgroundColor: '#f7f9fd',
    title: `${APP_NAME} · 实验监控`,
    icon: iconPath(),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      backgroundThrottling: false,
    },
  })
  try {
    monitorWindow.setAlwaysOnTop(true, 'floating')
    monitorWindow.setMenuBarVisibility(false)
  } catch {
    /* ignore */
  }
  monitorWindow.loadFile(path.join(__dirname, 'monitor.html'))
  monitorWindow.on('move', scheduleSaveMonitorBounds)
  monitorWindow.on('resize', scheduleSaveMonitorBounds)
  monitorWindow.on('close', (ev) => {
    // 关闭只隐藏，保持置顶小窗实例复用
    if (!app.isQuitting) {
      ev.preventDefault()
      saveMonitorBounds()
      hideMonitorWindow()
    }
  })
  monitorWindow.on('closed', () => {
    monitorWindow = null
  })
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_MONITOR) {
    monitorWindow.webContents.once('did-finish-load', async () => {
      try {
        await win_monitorSmoke()
      } catch (e) {
        console.error('SMOKE_MONITOR_ERROR ' + (e?.message || e))
      }
    })
  }
  return monitorWindow
}

function showMonitorWindow(opts = {}) {
  const w = createMonitorWindow()
  if (!w || w.isDestroyed()) return false
  if (config.monitorBounds) clampMonitorToWorkArea(w)
  else positionMonitorDefault(w)
  pushMonitorState()
  if (opts.focus === false) w.showInactive()
  else {
    w.show()
    w.focus()
  }
  saveConfig({ monitorOpen: true })
  if (mainWindow && !mainWindow.isDestroyed()) {
    try { mainWindow.webContents.send('orbit:monitor-refresh') } catch { /* ignore */ }
  }
  return true
}

function hideMonitorWindow() {
  if (monitorWindow && !monitorWindow.isDestroyed() && monitorWindow.isVisible()) {
    monitorWindow.hide()
  }
  if (config.monitorOpen) saveConfig({ monitorOpen: false })
}

function toggleMonitorWindow() {
  if (monitorWindow && !monitorWindow.isDestroyed() && monitorWindow.isVisible()) {
    hideMonitorWindow()
  } else {
    showMonitorWindow()
  }
}

// ---------- 锁屏：隐藏敏感内容，需重新输入登录密码解锁 ----------
function lockMainWindow() {
  hideMonitorWindow()
  hideTrayPanel()
  hideQuickInputWindow()
  if (mainWindow && !mainWindow.isDestroyed()) {
    try { mainWindow.webContents.send('orbit:lock') } catch { /* ignore */ }
  }
  showMainWindow()
}

// ---------- 全局快速输入条（Ctrl+Shift+Space） ----------
function createQuickInputWindow() {
  if (quickInputWindow && !quickInputWindow.isDestroyed()) return quickInputWindow
  quickInputWindow = new BrowserWindow({
    width: QUICK_INPUT_WIDTH,
    height: QUICK_INPUT_HEIGHT,
    frame: false,
    resizable: false,
    movable: true,
    skipTaskbar: true,
    alwaysOnTop: true,
    show: false,
    title: `${APP_NAME} · 快速发送`,
    backgroundColor: '#f7f9fd',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      backgroundThrottling: false,
    },
  })
  try { quickInputWindow.setAlwaysOnTop(true, 'pop-up-menu') } catch { /* ignore */ }
  quickInputWindow.loadFile(path.join(__dirname, 'quick-input.html'))
  quickInputWindow.on('blur', () => {
    if (quickInputWindow && !quickInputWindow.isDestroyed() && !SMOKE_TEST) {
      if (process.env.ORBIT_DESKTOP_DEBUG) console.log('[orbit] quick input blur hide')
      hideQuickInputWindow()
    }
  })
  quickInputWindow.on('close', (ev) => {
    if (!app.isQuitting) {
      ev.preventDefault()
      hideQuickInputWindow()
    }
  })
  quickInputWindow.on('closed', () => { quickInputWindow = null })
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_QUICK_INPUT) {
    quickInputWindow.webContents.once('did-finish-load', async () => {
      try { await win_quickInputSmoke() } catch (e) { console.error('SMOKE_QUICK_INPUT_ERROR ' + (e?.message || e)) }
    })
  }
  return quickInputWindow
}

function pushQuickInputState() {
  if (quickInputWindow && !quickInputWindow.isDestroyed()) {
    try { quickInputWindow.webContents.send('orbit:quick-state', { targets: quickTargets }) } catch { /* ignore */ }
  }
}

function positionQuickInput(w) {
  try {
    const display = screen.getPrimaryDisplay()
    const wa = display.workArea
    const [width, height] = w.getSize()
    w.setPosition(Math.round(wa.x + (wa.width - width) / 2), Math.round(wa.y + Math.max(40, wa.height * 0.18)))
  } catch {
    /* ignore */
  }
}

function showQuickInputWindow() {
  const w = createQuickInputWindow()
  if (!w || w.isDestroyed()) return false
  positionQuickInput(w)
  pushQuickInputState()
  w.show()
  w.focus()
  if (mainWindow && !mainWindow.isDestroyed()) {
    try { mainWindow.webContents.send('orbit:quick-targets-refresh') } catch { /* ignore */ }
  }
  return true
}

function hideQuickInputWindow() {
  if (quickInputWindow && !quickInputWindow.isDestroyed() && quickInputWindow.isVisible()) quickInputWindow.hide()
}

function toggleQuickInputWindow() {
  if (quickInputWindow && !quickInputWindow.isDestroyed() && quickInputWindow.isVisible()) hideQuickInputWindow()
  else showQuickInputWindow()
}

async function win_quickInputSmoke() {
  const w = quickInputWindow
  if (!w || w.isDestroyed()) return
  quickTargets = [
    { key: 'goal:7', kind: 'goal', id: 7, title: '烟测目标 · 唤醒词识别', pending: true },
    { key: 'draft:3', kind: 'draft', id: 3, title: '草稿甲', pending: false },
  ]
  pushQuickInputState()
  for (let i = 0; i < 20; i += 1) {
    const ready = await w.webContents.executeJavaScript(`document.querySelectorAll('#target option').length >= 2`)
    if (ready) break
    await new Promise((r) => setTimeout(r, 100))
  }
  const info = await w.webContents.executeJavaScript(
    `({
      title: document.title,
      hasApi: Boolean(window.orbitDesktop && typeof window.orbitDesktop.quickAction === 'function'),
      targets: Array.from(document.querySelectorAll('#target option')).map((o) => o.textContent),
      viewport: { width: window.innerWidth, height: window.innerHeight },
      bodyScroll: { scrollHeight: document.documentElement.scrollHeight, clientHeight: document.documentElement.clientHeight },
    })`,
  )
  console.log('SMOKE_QUICK_INPUT_RESULT ' + JSON.stringify(info))
  if (process.env.ORBIT_SMOKE_QUICK_INPUT_SHOT) {
    try {
      await new Promise((r) => setTimeout(r, 250))
      const img = await w.webContents.capturePage()
      fs.writeFileSync(process.env.ORBIT_SMOKE_QUICK_INPUT_SHOT, img.toPNG())
    } catch (e) {
      console.error('SMOKE_QUICK_INPUT_SHOT_ERROR ' + (e?.message || e))
    }
  }
  // 选择第一个目标、输入文字、点击发送：应把消息转发给渲染进程
  quickSendPayload = null
  await w.webContents.executeJavaScript(
    `(() => { const t = document.getElementById('text'); t.value = '先跑基准测试集'; document.getElementById('btn-send').click(); return true })()`,
  )
  await new Promise((r) => setTimeout(r, 400))
  const status = await w.webContents.executeJavaScript(`document.getElementById('status').textContent`)
  console.log('SMOKE_QUICK_SEND_RESULT ' + JSON.stringify({ forwarded: quickSendPayload, status }))
  for (let i = 0; i < 30 && !mainSmokeDone; i += 1) {
    await new Promise((r) => setTimeout(r, 100))
  }
  app.isQuitting = true
  app.exit(0)
}

async function win_monitorSmoke() {
  const w = monitorWindow
  if (!w || w.isDestroyed()) return
  for (let i = 0; i < 25; i += 1) {
    const ready = await w.webContents.executeJavaScript(
      `Boolean(document.querySelector('[data-testid="monitor-goal"]') || document.getElementById('empty-hint'))`,
    )
    if (ready) break
    await new Promise((r) => setTimeout(r, 100))
  }
  const info = await w.webContents.executeJavaScript(
    `({
      title: document.title,
      hasApi: Boolean(window.orbitDesktop),
      hasMonitorAction: Boolean(window.orbitDesktop && typeof window.orbitDesktop.monitorAction === 'function'),
      running: (document.getElementById('s-running') || {}).textContent || '',
      goals: document.querySelectorAll('[data-testid="monitor-goal"]').length,
      exps: document.querySelectorAll('[data-testid="monitor-exp"]').length,
      failures: document.querySelectorAll('[data-testid="monitor-failure"]').length,
      slots: (document.getElementById('s-slots') || {}).textContent || '',
      pending: (document.getElementById('s-pending') || {}).textContent || '',
      emptyVisible: (document.getElementById('empty-hint') || {}).style.display !== 'none',
      goalActions: document.querySelectorAll('[data-testid="monitor-goal-action"]').length,
      viewport: { width: window.innerWidth, height: window.innerHeight },
      mainScroll: { scrollHeight: (document.querySelector('main') || {}).scrollHeight || 0, clientHeight: (document.querySelector('main') || {}).clientHeight || 0 },
    })`,
  )
  console.log('SMOKE_MONITOR_RESULT ' + JSON.stringify(info))
  if (process.env.ORBIT_SMOKE_MONITOR_SHOT) {
    try {
      await new Promise((r) => setTimeout(r, 300))
      const img = await w.webContents.capturePage()
      fs.writeFileSync(process.env.ORBIT_SMOKE_MONITOR_SHOT, img.toPNG())
      console.log('SMOKE_MONITOR_SHOT ' + img.getSize().width + 'x' + img.getSize().height)
    } catch (e) {
      console.error('SMOKE_MONITOR_SHOT_ERROR ' + (e?.message || e))
    }
  }
  // 目标操作：点击「暂停」按钮，应把控制操作转发给渲染进程并乐观显示「暂停中…」
  if (info.goalActions > 0) {
    lastGoalActionPayload = null
    await w.webContents.executeJavaScript(
      `(() => { const b = document.querySelector('[data-testid="monitor-goal-action"]'); if (b) b.click(); return Boolean(b) })()`,
    )
    await new Promise((r) => setTimeout(r, 300))
    const afterAction = await w.webContents.executeJavaScript(
      `(() => { const b = document.querySelector('[data-testid="monitor-goal-action"]'); return { text: b ? b.textContent : '', disabled: b ? b.disabled : false } })()`,
    )
    console.log('SMOKE_MONITOR_GOAL_ACTION ' + JSON.stringify({ forwarded: lastGoalActionPayload, ...afterAction }))
  }
  // 点击第二个目标卡片头部（避开暂停按钮）：应打开主窗口并跳转目标页
  await w.webContents.executeJavaScript(
    `(() => { const el = document.querySelector('.goal-head .goal-name'); if (el) el.click(); return Boolean(el) })()`,
  )
  await new Promise((r) => setTimeout(r, 350))
  const action = await w.webContents.executeJavaScript(
    `(() => ({ mainVisible: true }))()`,
  )
  console.log('SMOKE_MONITOR_ACTION_RESULT ' + JSON.stringify({
    mainVisible: Boolean(mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible()),
    ...action,
  }))
  for (let i = 0; i < 30 && !mainSmokeDone; i += 1) {
    await new Promise((r) => setTimeout(r, 100))
  }
  app.isQuitting = true
  app.exit(0)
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

/** 托盘/菜单共用的「检查更新」项：已下载待安装、下载中、检查中显示不同文案 */
function updateMenuEntry() {
  if (updaterState.status === 'downloaded') {
    return {
      label: `重启并安装 ${updaterState.version || '新版本'}`.replace(/\s+/g, ' '),
      click: () => { void quitAndInstallNow('菜单') },
    }
  }
  if (updaterState.status === 'downloading') {
    return { label: `正在下载更新 ${updaterState.percent || 0}%…`, enabled: false }
  }
  if (updaterState.status === 'checking') {
    return { label: '正在检查更新…', enabled: false }
  }
  return { label: '检查更新', click: () => { void manualCheckUpdates() } }
}

/** 手动检查更新：拉取服务器版本策略 + 静默自动更新源检查，并给出结果反馈 */
async function manualCheckUpdates() {
  await pollServerUpdate({ silent: false, manual: true })
  const snap = await runAutoUpdateCheck({ manual: true })
  if (snap.status === 'downloaded') {
    if (mainWindow && !mainWindow.isDestroyed()) {
      dialog.showMessageBox(mainWindow, {
        type: 'info', title: '更新已就绪', message: `新版本 ${snap.version} 已下载完成。`,
        detail: '重启应用即可完成安装；若开启了静默自动安装，对话空闲时会自动重启。',
        buttons: ['立即重启安装', '稍后'], defaultId: 0, cancelId: 1,
      }).then(({ response }) => { if (response === 0) void quitAndInstallNow('对话框') })
    }
    return
  }
  if (snap.status === 'idle' && snap.message === '已是最新版本' && mainWindow && !mainWindow.isDestroyed()) {
    flashAndNotify('Orbit 已是最新版本', `当前版本 ${app.getVersion()}`, '', { flash: false })
  } else if (snap.status === 'error' && snap.feed) {
    console.warn('[orbit] manual update check failed: ' + snap.message)
  }
}

/** 服务器切换子菜单：已保存服务器列表 + 管理入口 */
function serverMenuTemplate() {
  const current = normalizeServerUrl(config.serverUrl || '')
  const list = serverProfiles()
  const items = list.map((s) => ({
    label: `${s.name}（${s.url}）${s.url === current ? ' ✓' : ''}`,
    type: 'radio',
    checked: s.url === current,
    click: () => switchServerUrl(s.url),
  }))
  if (!items.length) items.push({ label: '（暂无已保存服务器）', enabled: false })
  items.push({ type: 'separator' }, { label: '管理服务器…', click: () => createSetupWindow() })
  return items
}

/** 托盘右键菜单：显示待回答的问题（点击直达目标/草稿）与未读/生成中状态 */
function buildTrayMenu() {
  const mStats = monitorData && monitorData.stats ? monitorData.stats : {}
  const runningExps = Number(mStats.running_experiments) || 0
  const monitorLabel = runningExps > 0 ? `实验监控小窗（${runningExps} 个实验运行中）` : '实验监控小窗'
  const template = [
    { label: '快速发送消息（Ctrl+Shift+Space）', click: () => showQuickInputWindow() },
    { label: '打开快捷面板', click: () => showTrayPanel() },
    { label: monitorLabel, click: () => showMonitorWindow() },
    { label: '显示主窗口', click: () => showMainWindow() },
    { label: '重新加载', click: () => mainWindow && mainWindow.webContents.reload() },
    updateMenuEntry(),
    { label: '连接诊断…', click: () => { void showDiagnosisDialog() } },
    { label: '切换服务器', submenu: serverMenuTemplate() },
    { label: '锁定界面（Ctrl+Shift+L）', click: () => lockMainWindow() },
    { type: 'separator' },
  ]
  if (connectionState.status !== 'online') {
    template.unshift({
      label: connectionState.status === 'offline' ? '服务器连接中断，正在自动重连…' : '正在重连服务器…',
      enabled: false,
    })
    template.splice(1, 0, { type: 'separator' })
  }
  if (badgeState.pending > 0 && pendingItemsForTray.length) {
    template.push({ label: `待回答的问题（${badgeState.pending}）`, enabled: false })
    for (const item of pendingItemsForTray.slice(0, 8)) {
      const label = `${item.title ? truncateText(item.title, 18) + '：' : ''}${truncateText(item.question || '待回答问题', 28)}`
      template.push({ label, click: () => openPendingFromMain(item) })
    }
    template.push({ type: 'separator' })
  }
  const stats = []
  if (runningExps > 0) stats.push(`${runningExps} 个实验运行中`)
  if (badgeState.running > 0) stats.push(`${badgeState.running} 个对话生成中`)
  if (badgeState.unread > 0) stats.push(`${badgeState.unread} 条未读通知`)
  if (stats.length) {
    template.push({ label: stats.join(' · '), enabled: false })
    template.push({ type: 'separator' })
  }
  template.push({
    label: updaterState.status === 'downloaded' ? `退出并安装 ${updaterState.version || '新版本'}` : '退出',
    click: () => quitApplication(),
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
        { label: '快速发送…', accelerator: 'CmdOrCtrl+Shift+Space', registerAccelerator: false, click: () => showQuickInputWindow() },
        { label: '检查更新', click: () => { void manualCheckUpdates() } },
        { label: '连接诊断…', click: () => { void showDiagnosisDialog() } },
        { label: '锁定界面', accelerator: 'CmdOrCtrl+Shift+L', registerAccelerator: false, click: () => lockMainWindow() },
        { label: '切换服务器', submenu: serverMenuTemplate() },
        { type: 'separator' },
        { label: '退出', accelerator: 'CmdOrCtrl+Q', click: () => quitApplication() },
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
        {
          label: '实验监控置顶小窗',
          accelerator: 'CmdOrCtrl+Shift+M',
          registerAccelerator: false,
          click: () => toggleMonitorWindow(),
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
        { type: 'separator' },
        {
          label: '自动检查并下载桌面端更新',
          type: 'checkbox',
          checked: config.autoUpdate !== false,
          click: (item) => {
            saveConfig({ autoUpdate: item.checked })
            buildAppMenu()
            if (item.checked) void runAutoUpdateCheck({ manual: true })
          },
        },
        {
          label: '新版本下载后自动重启安装',
          type: 'checkbox',
          checked: config.silentAutoInstall !== false,
          click: (item) => {
            saveConfig({ silentAutoInstall: item.checked })
            buildAppMenu()
          },
        },
      ],
    },
    {
      label: '帮助',
      submenu: [
        { label: '检查桌面端更新', click: () => { void manualCheckUpdates() } },
        { label: '导出诊断包…', click: () => { void exportDiagnosticsInteractive() } },
        {
          label: '关于 Orbit', click: () => {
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
    servers: serverProfiles(),
    allowInsecureTls: Boolean(config.allowInsecureTls),
    proxyUrl: String(config.proxyUrl || ''),
    updater: updaterSnapshot(),
    badge: { ...badgeState },
    pendingCount: pendingItemsForTray.length,
  }
})

ipcMain.handle('orbit:check-update', async () => checkServerUpdate())
ipcMain.handle('orbit:poll-update', async (_event, silent) => pollServerUpdate({ silent: Boolean(silent) }))
ipcMain.handle('orbit:updater-state', async () => updaterSnapshot())
ipcMain.handle('orbit:check-updates', async () => { await manualCheckUpdates(); return updaterSnapshot() })
ipcMain.handle('orbit:install-update', async () => { await quitAndInstallNow('渲染进程按钮'); return true })
ipcMain.on('orbit:get-updater-state-sync', (event) => { event.returnValue = updaterSnapshot() })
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

// 应用内重启（切换服务器、更新设置后可用；不依赖 AutoUpdater）
ipcMain.handle('orbit:relaunch', async () => {
  app.isQuitting = true
  app.relaunch()
  app.exit(0)
  return true
})

// ---------- 多服务器：服务器档案（名称 + 地址）+ 快速切换 ----------
function serverProfiles() {
  const list = Array.isArray(config.servers) ? config.servers : []
  const out = list.filter((s) => s && s.url && normalizeServerUrl(s.url)).map((s) => ({
    name: String(s.name || serverHostOf(s.url) || s.url),
    url: normalizeServerUrl(s.url),
  }))
  const current = normalizeServerUrl(config.serverUrl || '')
  if (current && !out.some((s) => s.url === current)) {
    out.unshift({ name: '当前服务器', url: current })
  }
  return out
}

function rememberServer(url, name) {
  const list = serverProfiles().filter((s) => s.url !== url)
  list.push({ name: String(name || serverHostOf(url) || url), url })
  saveConfig({ servers: list.slice(-12) })
}

function switchServerUrl(url) {
  const normalized = normalizeServerUrl(url)
  if (!normalized) return { ok: false, error: '地址格式不正确' }
  const isSame = normalized === normalizeServerUrl(config.serverUrl || '')
  // 切换服务器后清空更新提示状态，重新轮询；令牌按服务器隔离存到 config.serverTokens（不跨服务器复用）
  saveConfig({ serverUrl: normalized, notifiedUpdateKey: '', pendingUpdate: null })
  serverPolicy = {}
  usingRemoteUi = false
  connectionState = { status: 'online', attempts: 0, since: 0 }
  if (!isSame) {
    // 令牌不跨服务器复用：切换后清空登录令牌，重新登录新服务器
    saveToken('')
    tokenCache = ''
  }
  if (setupWindow && !setupWindow.isDestroyed()) setupWindow.close()
  if (mainWindow && !mainWindow.isDestroyed()) {
    usingRemoteUi = false
    mainWindow.loadURL('app://bundle/index.html')
    showMainWindow()
    void pollServerUpdate({ silent: false })
    void refreshTrayServerHealth().then(() => pushTrayPanelState())
  } else {
    createMainWindow()
    startUpdateWatcher()
  }
  return { ok: true, url: normalized }
}

ipcMain.handle('orbit:save-server', async (_event, url, name) => {
  const normalized = normalizeServerUrl(url)
  if (!normalized) return { ok: false, error: '地址格式不正确' }
  rememberServer(normalized, name)
  return switchServerUrl(normalized)
})

ipcMain.handle('orbit:switch-server', async (_event, url) => {
  const normalized = normalizeServerUrl(url)
  if (!normalized) return { ok: false, error: '地址格式不正确' }
  return switchServerUrl(normalized)
})

ipcMain.handle('orbit:list-servers', async () => {
  const current = normalizeServerUrl(config.serverUrl || '')
  return {
    current,
    servers: serverProfiles().map((s) => ({ ...s, current: s.url === current })),
  }
})



function flushNotifBuffer() {
  notifBufferTimer = null
  const items = notifBuffer.splice(0)
  if (!items.length || SMOKE_TEST || !Notification.isSupported()) return
  try {
    const focused = mainWindow && !mainWindow.isDestroyed() && mainWindow.isFocused() && mainWindow.isVisible()
    if (items.length === 1) {
      const it = items[0]
      const target = it.notificationId > 0 ? { path: it.linkPath, notificationId: it.notificationId } : it.linkPath
      const n = new Notification({
        title: it.title,
        body: it.body,
        silent: false,
        urgency: it.severity === 'critical' ? 'critical' : 'normal',
      })
      n.on('click', () => {
        showMainWindow()
        if (mainWindow && !mainWindow.isDestroyed()) {
          if (it.linkPath || it.notificationId) mainWindow.webContents.send('orbit:navigate', target)
          try { mainWindow.flashFrame(false) } catch { /* ignore */ }
        }
      })
      if (!focused) {
        try { mainWindow && mainWindow.flashFrame(true) } catch { /* ignore */ }
      }
      n.show()
      return
    }
    // 窗口内多条通知聚合为一条系统通知，点击打开通知中心
    const critical = items.some((it) => it.severity === 'critical')
    const title = `${APP_NAME} 有 ${items.length} 条新通知`
    const body = items.slice(0, 3).map((it) => `· ${it.title}`).join('\n') +
      (items.length > 3 ? `\n…另有 ${items.length - 3} 条` : '')
    const n = new Notification({
      title,
      body,
      silent: false,
      urgency: critical ? 'critical' : 'normal',
    })
    n.on('click', () => {
      showMainWindow()
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send('orbit:open-notifications')
        try { mainWindow.flashFrame(false) } catch { /* ignore */ }
      }
    })
    if (!focused) {
      try { mainWindow && mainWindow.flashFrame(true) } catch { /* ignore */ }
    }
    n.show()
  } catch (e) {
    console.warn('[orbit] notify failed', e)
  }
}

ipcMain.on('orbit:notify', (_event, payload) => {
  if (SMOKE_TEST) return
  try {
    const item = {
      title: String(payload?.title || APP_NAME),
      body: String(payload?.body || ''),
      linkPath: String(payload?.linkPath || ''),
      link_path: String(payload?.linkPath || ''),
      notificationId: payload?.notificationId ? Number(payload.notificationId) : 0,
      severity: String(payload?.severity || 'info'),
      kind: String(payload?.kind || ''),
      target_type: String(payload?.targetType || ''),
      target_id: Number(payload?.targetId) || 0,
    }
    const decision = shouldDesktopNotify(notifyPrefs, item, new Date())
    if (!decision.notify) {
      if (process.env.ORBIT_DESKTOP_DEBUG) console.log('[orbit] notification suppressed: ' + decision.reason)
      return
    }
    notifBuffer.push(item)
    if (!notifBufferTimer) {
      const windowMs = Math.max(0, Math.min(10000, Number(notifyPrefs.groupWindowMs) || 0))
      notifBufferTimer = setTimeout(flushNotifBuffer, windowMs)
    }
  } catch (e) {
    console.warn('[orbit] notify failed', e)
  }
})

// 登录令牌安全存储（safeStorage 加密落盘到 token.dat；getToken 供 preload 同步读取）
ipcMain.on('orbit:get-token-sync', (event) => { event.returnValue = tokenCache || '' })
ipcMain.on('orbit:is-token-persisted-sync', (event) => { event.returnValue = Boolean(tokenPersisted) })
ipcMain.on('orbit:set-token-sync', (event, token, opts) => { event.returnValue = saveToken(token, opts || {}) })
if (SMOKE_TEST && process.env.ORBIT_SMOKE_TOKEN) {
  // 令牌存储冒烟：写入测试令牌 -> 检查落盘格式 -> 重新读取 -> 清除
  setTimeout(() => {
    const saved = saveToken('smoke-token-123')
    const raw = readTokenFile()
    const readBack = loadToken()
    const info = tokenSecurityInfo()
    saveToken('')
    tokenSmokeResult = {
      ...saved,
      rawPrefix: raw.slice(0, 8),
      rawLooksEncrypted: raw.startsWith('enc:v1:'),
      rawContainsPlain: raw.includes('smoke-token-123'),
      readBackMatches: readBack === 'smoke-token-123' && Boolean(raw),
      afterClear: readTokenFile() === '',
      info,
    }
    console.log('SMOKE_TOKEN_RESULT ' + JSON.stringify(tokenSmokeResult))
  }, 120)
}
ipcMain.handle('orbit:set-token', async (_event, token, opts) => saveToken(token, opts || {}))
ipcMain.handle('orbit:token-info', async () => tokenSecurityInfo())

ipcMain.handle('orbit:set-connection', async (_event, state) => setConnectionState(state))
ipcMain.handle('orbit:diagnose-server', async (_event, url) => diagnoseServer(url))
ipcMain.handle('orbit:connection-state', async () => ({ ...connectionState, text: connectionBannerText() }))

ipcMain.handle('orbit:set-notify-prefs', async (_event, prefs) => {
  notifyPrefs = normalizeNotifyPrefs(prefs)
  saveConfig({ notifyPrefs })
  return notifyPrefs
})

ipcMain.on('orbit:get-notify-prefs-sync', (event) => {
  event.returnValue = notifyPrefs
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
  if (act === 'open-monitor') {
    hideTrayPanel()
    showMonitorWindow()
    return true
  }
  if (act === 'quick-answer') {
    lastQuickAnswerPayload = payload || {}
    const sent = forwardToRenderer('orbit:quick-answer', payload || {})
    return { ok: sent, error: sent ? '' : '主窗口尚未就绪' }
  }
  if (act === 'quick-action') {
    const p = payload || {}
    const sent = forwardToRenderer('orbit:quick-action', { goalId: Number(p.goalId) || 0, action: String(p.action || '') })
    return { ok: sent, error: sent ? '' : '主窗口尚未就绪' }
  }
  if (act === 'check-update') {
    hideTrayPanel()
    void manualCheckUpdates()
    return true
  }
  if (act === 'install-update') {
    hideTrayPanel()
    void quitAndInstallNow('托盘面板')
    return true
  }
  if (act === 'hide') {
    hideTrayPanel()
    return true
  }
  if (act === 'quit') {
    hideTrayPanel()
    quitApplication()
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

ipcMain.handle('orbit:sync-monitor', async (_event, data) => {
  syncMonitorData(data)
  return true
})

ipcMain.handle('orbit:sync-quick-targets', async (_event, items) => {
  quickTargets = Array.isArray(items) ? items.filter((x) => x && x.kind && x.id).slice(0, 30) : []
  pushQuickInputState()
  return { count: quickTargets.length }
})

ipcMain.handle('orbit:quick-state', async () => ({ targets: quickTargets }))

// 诊断/导出信息：版本、配置摘要（不含令牌）、连接状态、更新状态
ipcMain.handle('orbit:diagnostics-info', async () => ({
  appVersion: app.getVersion(),
  platform: process.platform,
  arch: process.arch,
  electron: process.versions.electron,
  node: process.versions.node,
  serverUrl: config.serverUrl || '',
  servers: serverProfiles(),
  uiBuild: LOCAL_UI_BUILD,
  remoteUi: usingRemoteUi,
  connection: { ...connectionState },
  updater: updaterSnapshot(),
  tokenSecurity: tokenSecurityInfo(),
  proxy: String(config.proxyUrl || ''),
  autoUpdate: config.autoUpdate !== false,
  closeToTray: config.closeToTray !== false,
  notifyPrefs,
}))

ipcMain.handle('orbit:quick-action', async (_event, action, payload) => {
  const act = String(action || '')
  if (act === 'send') {
    const key = String(payload?.key || '')
    const text = String(payload?.text || '').trim()
    const target = quickTargets.find((t) => String(t.key) === key) || quickTargets[0] || null
    if (!target) return { ok: false, error: '暂无发送对象' }
    if (!text) return { ok: false, error: '消息不能为空' }
    quickSendPayload = { target, text }
    const sent = forwardToRenderer('orbit:quick-send', { target, text })
    if (!sent) return { ok: false, error: '主窗口尚未就绪' }
    hideQuickInputWindow()
    return { ok: true, target: target.title || target.key }
  }
  if (act === 'refresh') {
    if (mainWindow && !mainWindow.isDestroyed()) {
      try { mainWindow.webContents.send('orbit:quick-targets-refresh') } catch { /* ignore */ }
    }
    return { targets: quickTargets }
  }
  if (act === 'hide') {
    hideQuickInputWindow()
    return true
  }
  if (act === 'show-main') {
    hideQuickInputWindow()
    showMainWindow()
    return true
  }
  if (act === 'show-monitor') {
    hideQuickInputWindow()
    showMonitorWindow()
    return true
  }
  if (act === 'open-path') {
    hideQuickInputWindow()
    showMainWindow()
    if (mainWindow && !mainWindow.isDestroyed() && payload) {
      mainWindow.webContents.send('orbit:navigate', String(payload))
    }
    return true
  }
  return false
})

ipcMain.handle('orbit:monitor-state', async () => monitorPayload())
ipcMain.on('orbit:get-monitor-state-sync', (event) => { event.returnValue = monitorPayload() })

ipcMain.handle('orbit:monitor-action', async (_event, action, payload) => {
  const act = String(action || '')
  if (act === 'open-path') {
    showMainWindow()
    if (mainWindow && !mainWindow.isDestroyed() && payload) {
      mainWindow.webContents.send('orbit:navigate', String(payload))
    }
    return true
  }
  if (act === 'show-main') {
    showMainWindow()
    return true
  }
  if (act === 'hide') {
    hideMonitorWindow()
    return true
  }
  if (act === 'refresh') {
    if (mainWindow && !mainWindow.isDestroyed()) {
      try { mainWindow.webContents.send('orbit:monitor-refresh') } catch { /* ignore */ }
    }
    setTimeout(() => pushMonitorState(), 400)
    return monitorPayload()
  }
  if (act === 'toggle') {
    toggleMonitorWindow()
    return true
  }
  if (act === 'diagnose') {
    return diagnoseServer()
  }
  if (act === 'goal-action') {
    const p = payload || {}
    const goalId = Number(p.goalId) || 0
    const op = String(p.action || '')
    if (!goalId || !['pause', 'resume'].includes(op)) return { ok: false, error: '无效操作' }
    lastGoalActionPayload = { goalId, action: op }
    const sent = forwardToRenderer('orbit:quick-action', { goalId, action: op })
    if (sent && monitorData && Array.isArray(monitorData.goals)) {
      // 乐观更新目标状态，等待渲染进程执行后由 SSE 同步真实状态
      monitorData.goals = monitorData.goals.map((g) => (
        Number(g.id) === goalId ? { ...g, state: op === 'pause' ? '暂停中' : '恢复中' } : g
      ))
      pushMonitorState()
      pushTrayPanelState()
      updateBadge()
    }
    return { ok: sent, error: sent ? '' : '主窗口尚未就绪' }
  }
  return false
})

ipcMain.handle('orbit:set-running', async (_event, count) => setRunningCount(count))

ipcMain.handle('orbit:jump-next-pending', async () => {
  const first = pendingItemsForTray[0]
  if (!first) return false
  openPendingFromMain(first)
  return true
})

ipcMain.on('orbit:quit', () => {
  quitApplication()
})

ipcMain.on('orbit:lock', () => {
  lockMainWindow()
})

// 自签名 HTTPS 证书开关（仅内网自建场景使用）：写入配置并即时应用到默认会话
ipcMain.handle('orbit:set-insecure-tls', async (_event, enabled) => {
  saveConfig({ allowInsecureTls: Boolean(enabled) })
  applyInsecureTlsSetting()
  return { ok: true, allowInsecureTls: Boolean(config.allowInsecureTls) }
})

// ---------- 诊断包导出 ----------
function redactConfig(value) {
  const out = {}
  for (const [k, v] of Object.entries(value && typeof value === 'object' ? value : {})) {
    if (/token|secret|password|passwd|api[_-]?key|license/i.test(k)) {
      out[k] = v ? '***' : ''
    } else if (v && typeof v === 'object' && !Array.isArray(v)) {
      out[k] = redactConfig(v)
    } else {
      out[k] = v
    }
  }
  return out
}

async function buildDiagnosticsBundle() {
  let diagnosis = null
  try { diagnosis = await diagnoseServer() } catch (e) { diagnosis = { ok: false, error: String(e?.message || e) } }
  return {
    generatedAt: new Date().toISOString(),
    app: {
      name: APP_NAME,
      version: app.getVersion(),
      platform: process.platform,
      arch: process.arch,
      electron: process.versions.electron,
      node: process.versions.node,
      packaged: app.isPackaged,
    },
    environment: {
      serverUrl: config.serverUrl || '',
      servers: serverProfiles(),
      uiBuild: LOCAL_UI_BUILD,
      remoteUi: usingRemoteUi,
      connection: { ...connectionState },
      updater: updaterSnapshot(),
      tokenSecurity: tokenSecurityInfo(),
      proxy: String(config.proxyUrl || ''),
      autoUpdate: config.autoUpdate !== false,
      silentAutoInstall: config.silentAutoInstall !== false,
      allowInsecureTls: Boolean(config.allowInsecureTls),
      notifyPrefs,
    },
    config: redactConfig(config),
    diagnosis,
    logs: {
      main: readLogTail(LOG_FILE),
      renderer: readLogTail(RENDERER_LOG_FILE),
    },
  }
}

ipcMain.handle('orbit:diagnostics-bundle', async () => buildDiagnosticsBundle())

async function exportDiagnosticsInteractive() {
  const bundle = await buildDiagnosticsBundle()
  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 13)
  let target = process.env.ORBIT_DIAGNOSTICS_OUT || ''
  if (!target) {
    const res = await dialog.showSaveDialog(mainWindow || undefined, {
      title: '导出诊断包',
      defaultPath: path.join(app.getPath('documents'), `orbit-diagnostics-${stamp}.json`),
      filters: [{ name: 'JSON', extensions: ['json'] }],
    })
    if (res.canceled || !res.filePath) return { ok: false, canceled: true }
    target = res.filePath
  }
  try {
    fs.writeFileSync(target, JSON.stringify(bundle, null, 2), 'utf8')
    if (!process.env.ORBIT_DIAGNOSTICS_OUT) {
      shell.showItemInFolder(target)
      void dialog.showMessageBox(mainWindow || undefined, {
        type: 'info', title: '诊断包已导出', message: '已导出诊断包', detail: target, buttons: ['知道了'],
      })
    }
    return { ok: true, path: target }
  } catch (e) {
    return { ok: false, error: String(e?.message || e) }
  }
}

ipcMain.handle('orbit:export-diagnostics', async () => exportDiagnosticsInteractive())

ipcMain.handle('orbit:pick-directory', async () => {
  const res = await dialog.showOpenDialog(mainWindow || undefined, { properties: ['openDirectory'] })
  return res.canceled ? '' : res.filePaths[0] || ''
})

// ---------- 生命周期 ----------
app.whenReady().then(async () => {
  config = loadConfig()
  tokenCache = loadToken()
  tokenPersisted = Boolean(tokenCache)
  notifyPrefs = normalizeNotifyPrefs(config.notifyPrefs || {})
  applyInsecureTlsSetting()
  // 代理设置：显式配置的 HTTP/HTTPS 代理（config.proxyUrl 或 ORBIT_DESKTOP_PROXY）应用到默认会话
  const proxyUrl = String(process.env.ORBIT_DESKTOP_PROXY || config.proxyUrl || '').trim()
  if (proxyUrl) {
    try {
      session.defaultSession.setProxy({ proxyRules: proxyUrl, proxyBypassRules: '<local>' }).catch(() => {})
    } catch { /* ignore */ }
  }
  // 显示器变化（拔插扩展屏、DPI 变化）后把越界窗口拉回可见区域
  try {
    screen.on('display-removed', () => setTimeout(repairOffscreenWindows, 200))
    screen.on('display-added', () => setTimeout(repairOffscreenWindows, 200))
    screen.on('display-metrics-changed', () => setTimeout(repairOffscreenWindows, 200))
  } catch { /* ignore */ }
  // 系统休眠唤醒/解锁后主动刷新一次连接与监控
  try {
    powerMonitor.on('resume', () => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        try { mainWindow.webContents.send('orbit:monitor-refresh') } catch { /* ignore */ }
      }
      void refreshTrayServerHealth().then(() => pushTrayPanelState())
    })
  } catch { /* ignore */ }
  app.setAppUserModelId('com.orbit.desktop')
  registerAppProtocol()
  applyLoginItemSetting(config.openAtLogin)
  buildAppMenu()
  createTray()
  // 全局快捷键：任何应用中按 Ctrl+Shift+O 呼出/隐藏 Orbit
  try {
    globalShortcut.register('CommandOrControl+Shift+O', () => toggleWindowVisibility())
    globalShortcut.register('CommandOrControl+Shift+M', () => toggleMonitorWindow())
    globalShortcut.register('CommandOrControl+Shift+Space', () => toggleQuickInputWindow())
    globalShortcut.register('CommandOrControl+Shift+L', () => lockMainWindow())
  } catch (e) {
    console.warn('[orbit] register global shortcut failed', e)
  }
  if (process.env.ORBIT_DESKTOP_DEBUG) {
    console.log('[orbit] ready, config=' + JSON.stringify(config) + ' uiDir=' + UI_DIR)
  }
  // 系统锁屏/休眠时自动锁定 Orbit 界面（可在配置里关闭）
  try {
    const autoLock = () => {
      if (config.autoLockOnSystemLock === false) return
      if (mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible()) lockMainWindow()
    }
    powerMonitor.on('lock-screen', autoLock)
    powerMonitor.on('suspend', autoLock)
  } catch { /* ignore */ }
  // 托盘/开始菜单快捷入口：Jump List（Windows）
  try {
    if (process.platform === 'win32') {
      const baseArgs = app.isPackaged ? [] : [app.getAppPath()]
      app.setJumpList([
        {
          type: 'custom',
          name: 'Orbit 快捷操作',
          items: [
            { type: 'task', title: '显示主窗口', program: process.execPath, args: [...baseArgs, '--show'] },
            { type: 'task', title: '实验监控', program: process.execPath, args: [...baseArgs, '--monitor'] },
            { type: 'task', title: '快速发送', program: process.execPath, args: [...baseArgs, '--quick'] },
          ],
        },
      ])
    }
  } catch { /* ignore */ }
  // 静默自动更新：初始化 updater 并在启动后延迟检查（不阻塞首屏）
  if (autoUpdateEnabled()) {
    initAutoUpdater()
    if (!process.env.ORBIT_SMOKE_UPDATER) {
      const delay = Number(process.env.ORBIT_AUTO_UPDATE_DELAY_MS)
      setTimeout(() => { void runAutoUpdateCheck({ manual: false }) }, Number.isFinite(delay) && delay >= 0 ? delay : 15000)
    }
  }
  if (config.serverUrl) {
    createMainWindow()
    startUpdateWatcher()
    // 通过 Jump List 启动：直接打开对应窗口
    if (process.argv.includes('--monitor')) setTimeout(() => showMonitorWindow(), 500)
    else if (process.argv.includes('--quick')) setTimeout(() => showQuickInputWindow(), 500)
  } else {
    createSetupWindow()
  }
  // 托盘快捷面板冒烟：注入示例状态，便于验证面板渲染
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_TRAY_PANEL) {
    badgeState = { unread: 2, pending: 1, running: 1 }
    pendingItemsForTray = [{
      key: 'smoke-tray-q1', kind: 'goal', title: '烟测目标', question: '选 A 还是 B？',
      questionText: '选 A 还是 B？', questionCount: 1, questionId: '',
      options: ['A', 'B'], quickAnswer: true, path: '/goals/1',
    }]
    unreadNotificationsForTray = [{
      id: 101, title: '烟测通知', body: '实验已完成', severity: 'warning',
      created_at: '2026-12-26 04:50:00', link_path: '/goals/1',
    }]
    lastServerOk = true
    if (process.env.ORBIT_SMOKE_TRAY_UPDATER === 'downloaded') {
      updaterState.status = 'downloaded'
      updaterState.version = '0.4.1'
      updaterState.percent = 100
    }
    // 托盘面板冒烟同时展示实验监控摘要
    if (!monitorData) {
      monitorData = {
        generated_at: '2026-12-26 09:00:00',
        stats: { running_experiments: 2, active_goals: 1, slots_total: 2, slots_used: 2, pending_questions: 1, failed_recent: 0 },
        goals: [{
          id: 7, name: '烟测目标', state: '研究中', project_id: 3, project_name: '项目甲',
          slots_total: 2, slots_used: 2, live_count: 2, pending_question: true,
          experiments: [
            { serial: 12, slot: 0, device: 'GPU 0', stage: '训练中', progress: 64, mode: 'real' },
            { serial: 13, slot: 1, device: 'GPU 1', stage: '评估中', progress: 93, mode: 'sim' },
          ],
        }],
        recent_failures: [],
      }
      monitorUpdatedAt = new Date().toISOString()
    }
  }
  // 实验监控冒烟：注入示例监控数据，验证置顶小窗渲染与点击跳转
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_MONITOR) {
    lastServerOk = true
    monitorData = {
      generated_at: '2026-12-26 09:00:00',
      stats: { running_experiments: 2, active_goals: 1, slots_total: 2, slots_used: 2, pending_questions: 1, failed_recent: 1 },
      goals: [{
        id: 7, name: '烟测目标 · 唤醒词识别', state: '研究中', project_id: 3, project_name: '项目甲',
        metric_names: ['准确率', '误唤醒', '参数'],
        best: { name: '准确率', value: 92.4 }, target: [95, 0.1, 30],
        slots_total: 2, slots_used: 2, live_count: 2, pending_question: true, mine: true, held_slots: 0,
        experiments: [
          { id: 51, goal_id: 7, serial: 12, slot: 0, device: 'GPU 0', state: 'running', result: '', mode: 'real', env_id: 1, env_name: '训练机 A', stage: '训练中', progress: 64, metrics: { '准确率': 91.8, '误唤醒': 0.12 }, elapsed_seconds: 3720, note: '' },
          { id: 52, goal_id: 7, serial: 13, slot: 1, device: 'GPU 1', state: 'running', result: '', mode: 'sim', env_id: null, env_name: '', stage: '评估中', progress: 93, metrics: { '准确率': 92.4, '误唤醒': 0.11 }, elapsed_seconds: 5400, note: '' },
        ],
      }],
      recent_failures: [
        { id: 49, goal_id: 7, goal_name: '烟测目标', serial: 11, slot: 0, device: 'GPU 0', state: 'completed', result: '失败', mode: 'real', env_name: '训练机 A', finished_at: '2026-12-26 08:40:00', note: 'CUDA out of memory' },
      ],
    }
    monitorUpdatedAt = new Date().toISOString()
  }
  // 托盘快捷面板：预创建（隐藏）并启动服务器健康轮询
  createTrayPanelWindow()
  startTrayHealthWatcher()
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_TRAY_PANEL) showTrayPanel()
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_QUICK_INPUT) {
    createQuickInputWindow()
    showQuickInputWindow()
  }
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_MONITOR) {
    createMonitorWindow()
    showMonitorWindow()
  } else if (config.monitorOpen) {
    // 上次关闭时监控小窗处于打开状态：启动后恢复置顶小窗
    setTimeout(() => showMonitorWindow({ focus: false }), 800)
  }
  if (config.serverUrl) void refreshTrayServerHealth().then(() => pushTrayPanelState())
  // 静默自动更新冒烟：等待 updater 状态到达期望值后输出结果并退出
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_UPDATER) {
    const want = process.env.ORBIT_SMOKE_UPDATER
    if (autoUpdateEnabled()) {
      initAutoUpdater()
      setTimeout(() => { void runAutoUpdateCheck({ manual: true }) }, 300)
    }
    let waited = 0
    const poll = () => {
      const snap = updaterSnapshot()
      const hit = (want === 'any' && ['idle', 'error', 'downloaded'].includes(snap.status)) ||
        snap.status === want || (want === 'error' && snap.status === 'error')
      if (!hit && waited < 25000) {
        waited += 250
        setTimeout(poll, 250)
        return
      }
      console.log('SMOKE_UPDATER_RESULT ' + JSON.stringify({
        ...snap,
        bannerText: mainWindow ? undefined : undefined,
      }))
      if (want === 'downloaded') {
        // 等待前端横幅渲染（最多 2.5 秒）再截图/输出
        ;(async () => {
          try {
            for (let i = 0; i < 25; i += 1) {
              if (mainWindow && !mainWindow.isDestroyed()) {
                const ok = await mainWindow.webContents.executeJavaScript(
                  `Boolean(document.querySelector('[data-testid="update-banner"]'))`,
                )
                if (ok) break
              }
              await new Promise((r) => setTimeout(r, 100))
            }
            const info = await mainWindow.webContents.executeJavaScript(
              `(() => { const b = document.querySelector('[data-testid="update-banner"]'); return {
                hasBanner: Boolean(b),
                text: b ? b.innerText.replace(/\\s+/g, ' ').trim() : '',
                hasInstall: Boolean(document.querySelector('[data-testid="update-install"]')),
              } })()`,
            )
            console.log('SMOKE_UPDATER_BANNER ' + JSON.stringify(info))
            if (process.env.ORBIT_SMOKE_UPDATER_SHOT) {
              try {
                await new Promise((r) => setTimeout(r, 400))
                const img = await mainWindow.webContents.capturePage()
                fs.writeFileSync(process.env.ORBIT_SMOKE_UPDATER_SHOT, img.toPNG())
                console.log('SMOKE_UPDATER_SHOT ' + img.getSize().width + 'x' + img.getSize().height)
              } catch (e) {
                console.error('SMOKE_UPDATER_SHOT_ERROR ' + (e?.message || e))
              }
            }
          } catch (e) {
            console.error('SMOKE_UPDATER_BANNER_ERROR ' + (e?.message || e))
          }
          app.isQuitting = true
          app.exit(0)
        })()
        return
      }
      app.isQuitting = true
      app.exit(0)
    }
    setTimeout(poll, 250)
  }
  // 诊断包冒烟：生成诊断包（可选写入 ORBIT_DIAGNOSTICS_OUT）并输出摘要
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_DIAGNOSTICS) {
    setTimeout(async () => {
      try {
        const bundle = await buildDiagnosticsBundle()
        const out = process.env.ORBIT_DIAGNOSTICS_OUT
        if (out) fs.writeFileSync(out, JSON.stringify(bundle, null, 2), 'utf8')
        console.log('SMOKE_DIAGNOSTICS_RESULT ' + JSON.stringify({
          ok: Boolean(bundle.diagnosis && bundle.diagnosis.ok),
          checks: (bundle.diagnosis && bundle.diagnosis.checks || []).length,
          hasConfig: Boolean(bundle.config),
          configHasSecretFields: Object.keys(bundle.config || {}).filter((k) => /token|secret|password|key/i.test(k)),
          mainLogBytes: bundle.logs.main.length,
          rendererLogBytes: bundle.logs.renderer.length,
          out: out || '',
        }))
      } catch (e) {
        console.error('SMOKE_DIAGNOSTICS_ERROR ' + (e?.message || e))
      }
      for (let i = 0; i < 30 && !mainSmokeDone; i += 1) await new Promise((r) => setTimeout(r, 100))
      app.isQuitting = true
      app.exit(0)
    }, 500)
  }
  // 连接诊断冒烟：对当前配置服务器执行完整诊断并输出结果
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_DIAGNOSE) {
    setTimeout(async () => {
      try {
        const res = await diagnoseServer()
        console.log('SMOKE_DIAGNOSE_RESULT ' + JSON.stringify(res))
      } catch (e) {
        console.error('SMOKE_DIAGNOSE_ERROR ' + (e?.message || e))
      }
      for (let i = 0; i < 30 && !mainSmokeDone; i += 1) {
        await new Promise((r) => setTimeout(r, 100))
      }
      app.isQuitting = true
      app.exit(0)
    }, 500)
  }
  // 通知偏好冒烟：验证过滤规则（分类开关 / 免打扰 / 静音目标 / 聚合窗口）
  if (SMOKE_TEST && process.env.ORBIT_SMOKE_NOTIFY_PREFS) {
    const now = new Date()
    const mk = (sev, path) => ({ severity: sev, title: sev + ' ' + path, link_path: path, target_type: '', target_id: 0, kind: '', body: '' })
    const at = (h) => new Date(now.getFullYear(), now.getMonth(), now.getDate(), h, 0, 0)
    const p = normalizeNotifyPrefs({ kinds: { info: false }, dndEnabled: true, dndStart: '22:00', dndEnd: '08:00', mutedGoals: [5] })
    console.log('SMOKE_NOTIFY_PREFS_RESULT ' + JSON.stringify({
      infoDisabled: shouldDesktopNotify(p, mk('info', '/goals/1'), at(12)).reason,
      mutedGoal: shouldDesktopNotify(p, mk('warning', '/goals/5'), at(12)).reason,
      dndQuiet: shouldDesktopNotify(p, mk('warning', '/goals/1'), at(23)).reason,
      dndDay: shouldDesktopNotify(p, mk('warning', '/goals/1'), at(12)).notify,
      criticalAtNight: shouldDesktopNotify(p, mk('critical', '/goals/5'), at(23)).notify,
      groupWindowMs: p.groupWindowMs,
    }))
  }
  app.on('activate', () => showMainWindow())
})

app.on('window-all-closed', () => {
  // 托盘常驻：只有显式退出（或未启用托盘）才退出；托盘面板窗口不参与“全部窗口关闭”判断
  if (process.platform !== 'darwin' && (!tray || app.isQuitting)) app.quit()
})

app.on('will-quit', () => {
  if (trayHealthTimer) clearInterval(trayHealthTimer)
  trayHealthTimer = null
  if (autoInstallTimer) clearTimeout(autoInstallTimer)
  autoInstallTimer = null
  if (trayPanelWindow && !trayPanelWindow.isDestroyed()) {
    try { trayPanelWindow.destroy() } catch { /* ignore */ }
  }
  if (monitorWindow && !monitorWindow.isDestroyed()) {
    try { monitorWindow.destroy() } catch { /* ignore */ }
  }
  if (quickInputWindow && !quickInputWindow.isDestroyed()) {
    try { quickInputWindow.destroy() } catch { /* ignore */ }
  }
  if (monitorBoundsTimer) clearTimeout(monitorBoundsTimer)
  monitorBoundsTimer = null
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
