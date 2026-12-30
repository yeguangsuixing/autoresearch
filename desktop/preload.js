/**
 * Electron preload：向页面注入桌面端能力与配置（contextIsolation 下唯一通道）。
 *
 * 注入到主窗口页面：
 * - window.__ORBIT_DESKTOP__ = true
 * - window.__ORBIT_API_BASE__ = 用户配置的远程服务器地址（如 http://192.168.1.10:8000）
 * - window.__ORBIT_UI_BUILD__ = 当前展示界面的构建标识（本地内置或服务器回退界面）
 * - window.__ORBIT_DESKTOP_VERSION__ = 桌面端版本
 * - window.orbitDesktop = { notify, setUnread, setRunning, syncPending, quit, checkUpdate, openExternal, useRemoteUi, ... }
 * 设置窗口（setup.html）通过 window.orbitDesktop.getConfig/saveServer 读写配置。
 */
const { contextBridge, ipcRenderer } = require('electron')

const config = ipcRenderer.sendSync('orbit:get-config') || {}
const desktopFlag = Boolean(config.isDesktop)

const listeners = new Map()
function addListener(channel, fn) {
  if (typeof fn !== 'function') return () => {}
  const wrapped = (_ev, ...args) => fn(...args)
  const arr = listeners.get(channel) || []
  arr.push({ fn, wrapped })
  listeners.set(channel, arr)
  ipcRenderer.on(channel, wrapped)
  return () => {
    const list = listeners.get(channel) || []
    const idx = list.findIndex((x) => x.fn === fn)
    if (idx >= 0) list.splice(idx, 1)
    ipcRenderer.removeListener(channel, wrapped)
  }
}

const api = {
  isDesktop: true,
  version: config.version || '',
  serverUrl: config.serverUrl || '',
  uiBuild: config.uiBuild || config.localUiBuild || '',
  localUiBuild: config.localUiBuild || '',
  remoteUi: Boolean(config.remoteUi),
  getConfig: () => ipcRenderer.sendSync('orbit:get-config') || {},
  testServer: (url) => ipcRenderer.invoke('orbit:test-server', url),
  saveServer: (url) => ipcRenderer.invoke('orbit:save-server', url),
  notify: (title, body, linkPath, opts) => ipcRenderer.send('orbit:notify', {
    title,
    body,
    linkPath,
    notificationId: opts && opts.notificationId ? opts.notificationId : 0,
    severity: (opts && opts.severity) || 'info',
    kind: (opts && opts.kind) || '',
    targetType: (opts && opts.targetType) || '',
    targetId: (opts && opts.targetId) || 0,
  }),
  // 通知偏好（分类开关 / 免打扰 / 静音目标项目 / 聚合窗口）
  setNotifyPrefs: (prefs) => ipcRenderer.invoke('orbit:set-notify-prefs', prefs),
  getNotifyPrefs: () => {
    try {
      return ipcRenderer.sendSync('orbit:get-notify-prefs-sync') || {}
    } catch {
      return {}
    }
  },
  onOpenNotifications: (fn) => addListener('orbit:open-notifications', fn),
  // 全局快速发送条
  syncQuickTargets: (items) => ipcRenderer.invoke('orbit:sync-quick-targets', items),
  quickAction: (action, payload) => ipcRenderer.invoke('orbit:quick-action', action, payload),
  onQuickState: (fn) => addListener('orbit:quick-state', fn),
  onQuickSend: (fn) => addListener('orbit:quick-send', fn),
  onQuickTargetsRefresh: (fn) => addListener('orbit:quick-targets-refresh', fn),
  // 多服务器与连接配置
  listServers: () => ipcRenderer.invoke('orbit:list-servers'),
  switchServer: (url) => ipcRenderer.invoke('orbit:switch-server', url),
  relaunch: () => ipcRenderer.invoke('orbit:relaunch'),
  setInsecureTls: (enabled) => ipcRenderer.invoke('orbit:set-insecure-tls', enabled),
  diagnosticsInfo: () => ipcRenderer.invoke('orbit:diagnostics-info'),
  // 锁屏
  lock: () => ipcRenderer.send('orbit:lock'),
  onLock: (fn) => addListener('orbit:lock', fn),
  // 登录令牌安全存储（主进程 safeStorage 加密落盘，不写 localStorage）
  getToken: () => {
    try {
      return ipcRenderer.sendSync('orbit:get-token-sync') || ''
    } catch {
      return ''
    }
  },
  setToken: (token, opts) => {
    // 同步写（sendSync）确保同一调用栈里后续 isTokenStored 能拿到一致结果
    // opts.persist=false 表示“未勾选记住登录”：令牌只留主进程内存，不落盘
    try {
      ipcRenderer.sendSync('orbit:set-token-sync', token || '', { persist: !(opts && opts.persist === false) })
    } catch {
      /* ignore */
    }
  },
  isTokenStored: () => {
    try {
      return Boolean(ipcRenderer.sendSync('orbit:get-token-sync'))
    } catch {
      return false
    }
  },
  isTokenPersisted: () => {
    try {
      return Boolean(ipcRenderer.sendSync('orbit:is-token-persisted-sync'))
    } catch {
      return false
    }
  },
  tokenInfo: () => ipcRenderer.invoke('orbit:token-info'),
  // 连接状态（SSE 断线重连/健康探测结果）
  setConnectionState: (state) => ipcRenderer.invoke('orbit:set-connection', state),
  diagnoseServer: (url) => ipcRenderer.invoke('orbit:diagnose-server', url),
  onConnectionChanged: (fn) => addListener('orbit:connection-changed', fn),
  setUnread: (count, items) => ipcRenderer.send('orbit:set-unread', count, items),
  setRunning: (count) => ipcRenderer.invoke('orbit:set-running', count),
  syncPending: (items) => ipcRenderer.invoke('orbit:sync-pending', items),
  jumpNextPending: () => ipcRenderer.invoke('orbit:jump-next-pending'),
  // 实验监控小窗数据（活动目标/运行中实验/槽位）
  syncMonitor: (data) => ipcRenderer.invoke('orbit:sync-monitor', data),
  onMonitorRefresh: (fn) => addListener('orbit:monitor-refresh', fn),
  getMonitorState: () => {
    try {
      return ipcRenderer.sendSync('orbit:get-monitor-state-sync') || {}
    } catch {
      return {}
    }
  },
  onMonitorState: (fn) => addListener('orbit:monitor-state', fn),
  monitorAction: (action, payload) => ipcRenderer.invoke('orbit:monitor-action', action, payload),
  // 托盘快捷面板
  trayAction: (action, payload) => ipcRenderer.invoke('orbit:tray-action', action, payload),
  getTrayState: () => ipcRenderer.invoke('orbit:tray-state'),
  onTrayState: (fn) => addListener('orbit:tray-state', fn),
  // 静默自动更新
  getUpdaterState: () => {
    try {
      return ipcRenderer.sendSync('orbit:get-updater-state-sync') || {}
    } catch {
      return {}
    }
  },
  checkUpdates: () => ipcRenderer.invoke('orbit:check-updates'),
  installUpdate: () => ipcRenderer.invoke('orbit:install-update'),
  onUpdaterState: (fn) => addListener('orbit:updater-state', fn),
  quit: () => ipcRenderer.send('orbit:quit'),
  checkUpdate: () => ipcRenderer.invoke('orbit:check-update'),
  pollUpdate: (silent) => ipcRenderer.invoke('orbit:poll-update', Boolean(silent)),
  openExternal: (url) => ipcRenderer.invoke('orbit:open-external', url),
  useRemoteUi: () => ipcRenderer.invoke('orbit:use-remote-ui'),
  useLocalUi: () => ipcRenderer.invoke('orbit:use-local-ui'),
  onNavigate: (fn) => addListener('orbit:navigate', fn),
  onServerChanged: (fn) => addListener('orbit:server-changed', fn),
  onPendingRefresh: (fn) => addListener('orbit:pending-refresh', fn),
  // 桌面端快捷处理：托盘面板快捷回答 / 监控小窗暂停恢复
  onQuickAnswer: (fn) => addListener('orbit:quick-answer', fn),
  onQuickAction: (fn) => addListener('orbit:quick-action', fn),
}

contextBridge.exposeInMainWorld('orbitDesktop', api)

if (!config.serverUrl) {
  // 未配置服务器（设置窗口或无配置时）：不注入 API 基地址
  contextBridge.exposeInMainWorld('__ORBIT_DESKTOP__', desktopFlag ? true : false)
} else {
  contextBridge.exposeInMainWorld('__ORBIT_DESKTOP__', desktopFlag)
  contextBridge.exposeInMainWorld('__ORBIT_API_BASE__', config.serverUrl)
  contextBridge.exposeInMainWorld('__ORBIT_SERVER_URL__', config.serverUrl)
  contextBridge.exposeInMainWorld('__ORBIT_UI_BUILD__', api.uiBuild)
  contextBridge.exposeInMainWorld('__ORBIT_DESKTOP_VERSION__', api.version)
}
