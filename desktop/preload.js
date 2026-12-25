/**
 * Electron preload：向页面注入桌面端能力与配置（contextIsolation 下唯一通道）。
 *
 * 注入到主窗口页面：
 * - window.__ORBIT_DESKTOP__ = true
 * - window.__ORBIT_API_BASE__ = 用户配置的远程服务器地址（如 http://192.168.1.10:8000）
 * - window.orbitDesktop = { notify, setUnread, quit, navigate 监听, 服务器切换事件 }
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
  getConfig: () => ipcRenderer.sendSync('orbit:get-config') || {},
  testServer: (url) => ipcRenderer.invoke('orbit:test-server', url),
  saveServer: (url) => ipcRenderer.invoke('orbit:save-server', url),
  notify: (title, body, linkPath) => ipcRenderer.send('orbit:notify', { title, body, linkPath }),
  setUnread: (count) => ipcRenderer.send('orbit:set-unread', count),
  quit: () => ipcRenderer.send('orbit:quit'),
  onNavigate: (fn) => addListener('orbit:navigate', fn),
  onServerChanged: (fn) => addListener('orbit:server-changed', fn),
}

contextBridge.exposeInMainWorld('orbitDesktop', api)

if (!config.serverUrl) {
  // 未配置服务器（设置窗口或无配置时）：不注入 API 基地址
  contextBridge.exposeInMainWorld('__ORBIT_DESKTOP__', desktopFlag ? true : false)
} else {
  contextBridge.exposeInMainWorld('__ORBIT_DESKTOP__', desktopFlag)
  contextBridge.exposeInMainWorld('__ORBIT_API_BASE__', config.serverUrl)
  contextBridge.exposeInMainWorld('__ORBIT_SERVER_URL__', config.serverUrl)
}
