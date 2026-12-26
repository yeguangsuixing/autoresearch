/**
 * 桌面端静默自动更新的更新源解析与检查节流（纯函数，可在 Node 中单测）。
 *
 * - resolveUpdateFeed：按优先级解析 electron-updater generic provider 的更新源根地址（需以 / 结尾，
 *   其下应有 latest.yml 与安装包）。优先级：环境变量 > 本地配置 > 服务器策略 update_url >
 *   服务器策略 download_url 所在目录。
 * - shouldAutoCheck：判断当前是否应该发起自动检查（启用、有更新源、不在检查/下载中、
 *   已下载待安装时不重复检查、距离上次检查已超过间隔）。
 */

function normalizeFeedUrl(raw) {
  const text = String(raw || '').trim()
  if (!/^https?:\/\//i.test(text)) return ''
  return text.endsWith('/') ? text : text + '/'
}

function dirOfFileUrl(raw) {
  const text = String(raw || '').trim()
  if (!/^https?:\/\//i.test(text)) return ''
  try {
    const u = new URL(text)
    u.pathname = u.pathname.replace(/[^/]*$/, '')
    return normalizeFeedUrl(u.toString())
  } catch {
    return ''
  }
}

function resolveUpdateFeed(opts = {}) {
  const {
    envUrl = '',
    configUrl = '',
    serverPolicy = {},
    serverOrigin = '',
  } = opts || {}
  const policy = serverPolicy && typeof serverPolicy === 'object' ? serverPolicy : {}
  const candidates = [
    envUrl,
    configUrl,
    policy.update_url,
    policy.updateUrl,
    dirOfFileUrl(policy.download_url || policy.downloadUrl || ''),
  ]
  for (const raw of candidates) {
    const url = normalizeFeedUrl(raw)
    if (url) return url
  }
  // 服务器地址本身托管更新目录的约定路径（仅在显式开启时由 policy 提供 update_url，这里不再猜测）
  void serverOrigin
  return ''
}

function shouldAutoCheck(opts = {}) {
  const {
    enabled = false,
    feed = '',
    status = 'idle',
    now = Date.now(),
    lastCheckAt = 0,
    intervalMs = 30 * 60 * 1000,
  } = opts || {}
  if (!enabled) return false
  if (!normalizeFeedUrl(feed)) return false
  if (status === 'checking' || status === 'downloading' || status === 'downloaded') return false
  const last = Number(lastCheckAt) || 0
  const n = Number(now) || 0
  if (last > 0 && n - last < (Number(intervalMs) || 0)) return false
  return true
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { normalizeFeedUrl, dirOfFileUrl, resolveUpdateFeed, shouldAutoCheck }
}
