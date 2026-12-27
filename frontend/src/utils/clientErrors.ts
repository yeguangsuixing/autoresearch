import { getApiBase, getToken } from '../api/client'

/**
 * 前端运行时错误上报：把未捕获错误 / 未处理 Promise 拒绝上报到后端运维事件（category=system, action=client.error），
 * 供运营平台聚合「错误热点」。按错误消息 60 秒内去重、单页最多 200 条，未登录时不发送。
 */
const seen = new Map<string, number>()
const DEDUPE_MS = 60000

function reportClientError(message: string, source: string, stack = '') {
  try {
    const token = getToken()
    if (!token) return
    const text = String(message || '').slice(0, 300)
    if (!text) return
    const key = `${source}:${text}`
    const now = Date.now()
    const last = seen.get(key) || 0
    if (now - last < DEDUPE_MS) return
    if (seen.size > 200) seen.clear()
    seen.set(key, now)
    const base = getApiBase()
    if (typeof fetch !== 'function') return
    void fetch(`${base}/api/v1/client-errors`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({
        message: text,
        source,
        path: typeof location !== 'undefined' ? location.pathname : '',
        url: typeof location !== 'undefined' ? location.href : '',
        stack: String(stack || '').slice(0, 1000),
      }),
      keepalive: true,
    }).catch(() => {})
  } catch {
    /* 错误上报自身失败不抛出 */
  }
}

export function installClientErrorReporting() {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') return
  window.addEventListener('error', (ev: any) => {
    const message = String(ev?.message || (ev?.error && ev.error.message) || '')
    if (!message) return
    reportClientError(message, 'error', String((ev?.error && ev.error.stack) || ''))
  })
  window.addEventListener('unhandledrejection', (ev: any) => {
    const reason = ev?.reason
    const message = reason instanceof Error ? `${reason.name}: ${reason.message}` : String(reason ?? 'Unhandled rejection')
    reportClientError(message, 'unhandledrejection', reason instanceof Error ? String(reason.stack || '') : '')
  })
}

/** 测试用：清空去重缓存 */
export function resetClientErrorDedupe() {
  seen.clear()
}
