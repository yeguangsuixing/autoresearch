/**
 * Orbit 桌面端（Electron）主进程 —— 方案 A：本地 UI + 连接远程 Orbit 后端。
 *
 * 职责：
 * - 自定义 app:// 协议托管本地 frontend/dist（界面独立于服务器部署，启动即开）；
 * - 首次启动 / 菜单「切换服务器」弹出设置窗口（setup.html），保存服务器地址到 userData/config.json；
 * - 通过 preload 注入 window.__ORBIT_API_BASE__（远程服务器地址）与 window.__ORBIT_DESKTOP__；
 * - 窗口状态记忆、托盘（最小化到托盘 / 显示 / 切换服务器 / 退出）、原生系统通知；
 * - 外部链接用系统浏览器打开；限制导航只留在 app:// 内。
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
} = require('electron')
const path = require('node:path')
const fs = require('node:fs')
const crypto = require('node:crypto')
const { pathToFileURL } = require('node:url')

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
  saveConfig({ windowBounds: { x: b.x, y: b.y, width: b.width, height: b.height }, maximized })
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
    },
  })
  mainWindow = win
  applyWindowBounds(win)
  if (config.maximized) win.maximize()

  win.once('ready-to-show', () => {
    win.show()
  })
  win.on('close', (ev) => {
    saveWindowBounds(win)
    // 关闭窗口时最小化到托盘（可在设置里关闭）；托盘点「退出」才真正退出
    if (!SMOKE_TEST && config.closeToTray !== false && tray && !app.isQuitting) {
      ev.preventDefault()
      win.hide()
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
              updateBannerText: banner ? banner.innerText.replace(/\s+/g, ' ').trim() : '',
            }
          })()`,
        )
        console.log('SMOKE_RESULT ' + JSON.stringify(info))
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

function createTray() {
  try {
    tray = new Tray(buildTrayIcon())
    tray.setToolTip(APP_NAME)
    const menu = Menu.buildFromTemplate([
      { label: '显示主窗口', click: () => showMainWindow() },
      { label: '重新加载', click: () => mainWindow && mainWindow.webContents.reload() },
      { label: '检查更新', click: () => { void pollServerUpdate({ silent: false }) } },
      { label: '切换服务器…', click: () => createSetupWindow() },
      { type: 'separator' },
      {
        label: '退出',
        click: () => {
          app.isQuitting = true
          app.quit()
        },
      },
    ])
    tray.setContextMenu(menu)
    tray.on('click', () => showMainWindow())
    tray.on('double-click', () => showMainWindow())
  } catch (e) {
    console.warn('[orbit] tray unavailable', e)
  }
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
    const n = new Notification({ title, body, silent: false })
    n.on('click', () => {
      showMainWindow()
      if (linkPath && mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send('orbit:navigate', linkPath)
      }
    })
    n.show()
  } catch (e) {
    console.warn('[orbit] notify failed', e)
  }
})

ipcMain.on('orbit:set-unread', (_event, count) => {
  try {
    if (tray) tray.setToolTip(count > 0 ? `${APP_NAME} · ${count} 条未读` : APP_NAME)
  } catch {
    /* ignore */
  }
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
  buildAppMenu()
  createTray()
  if (process.env.ORBIT_DESKTOP_DEBUG) {
    console.log('[orbit] ready, config=' + JSON.stringify(config) + ' uiDir=' + UI_DIR)
  }
  if (config.serverUrl) {
    createMainWindow()
    startUpdateWatcher()
  } else {
    createSetupWindow()
  }
  app.on('activate', () => showMainWindow())
})

app.on('window-all-closed', () => {
  // 托盘常驻：只有显式退出（或未启用托盘）才退出
  if (process.platform !== 'darwin' && (!tray || app.isQuitting)) app.quit()
})

app.on('before-quit', () => {
  app.isQuitting = true
})
