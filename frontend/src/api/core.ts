import { nextReconnectDelay } from '../utils/reconnect'

const TOKEN_KEY = 'orbit_token'
const SESSION_TOKEN_KEY = 'orbit_token_session'

/**
 * API 基地址（默认空 = 同源相对路径，网页版/E2E 行为不变）。
 * - 桌面端（Electron）加载远程服务器页面时由主进程注入 `window.__ORBIT_API_BASE__`
 * - 也可在构建时用 `VITE_API_BASE` 覆盖
 */
export function getApiBase(): string {
  const injected = (window as any).__ORBIT_API_BASE__
  if (typeof injected === 'string' && injected) return injected.replace(/\/+$/, '')
  const env = (import.meta as any).env?.VITE_API_BASE
  if (typeof env === 'string' && env) return env.replace(/\/+$/, '')
  return ''
}

/**
 * 登录令牌存储：桌面端优先使用主进程安全存储（Electron safeStorage，经 orbitDesktop 同步读取），
 * 网页版或安全存储不可用时回退 localStorage。
 *
 * 「记住登录」勾选时：持久保存（桌面 safeStorage / 网页 localStorage）；
 * 未勾选时：仅当前会话（桌面进程内存 / 网页 sessionStorage，关闭浏览器即清除）。
 */
function desktopTokenBridge(): any {
  const desk = (window as any).orbitDesktop
  return desk && typeof desk.getToken === 'function' ? desk : null
}

function readSessionToken(): string {
  try {
    return sessionStorage.getItem(SESSION_TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

export function getToken(): string {
  const desk = desktopTokenBridge()
  if (desk) {
    try {
      const secure = desk.getToken()
      if (typeof secure === 'string' && secure) return secure
    } catch {
      /* ignore */
    }
  }
  return localStorage.getItem(TOKEN_KEY) || readSessionToken()
}

/** 当前令牌是否“记住登录”的持久令牌（网页：localStorage；桌面：安全存储已落盘） */
export function isPersistentToken(): boolean {
  const desk = desktopTokenBridge()
  if (desk && typeof desk.isTokenPersisted === 'function') {
    try {
      return Boolean(desk.isTokenPersisted())
    } catch {
      /* ignore */
    }
  }
  try {
    const current = getToken()
    return !!current && localStorage.getItem(TOKEN_KEY) === current
  } catch {
    return false
  }
}

/**
 * 保存登录令牌。
 * opts.remember === false：仅当前会话（桌面进程内存 / 网页 sessionStorage），关闭浏览器或应用即失效；
 * opts.remember 为 true 或未指定：持久保存（桌面 safeStorage 落盘 / 网页 localStorage）。
 */
export function setToken(token: string, opts: { remember?: boolean } = {}): void {
  const remember = opts.remember !== false
  const desk = desktopTokenBridge()
  if (desk) {
    try {
      desk.setToken(token || '', { persist: remember })
    } catch {
      /* ignore */
    }
  }
  // 桌面端安全存储可用时不再把令牌落盘到 localStorage；否则（网页版/回退）照旧
  const storedInDesktop = Boolean(token && desk && typeof desk.isTokenStored === 'function' && desk.isTokenStored())
  try {
    if (!token) {
      localStorage.removeItem(TOKEN_KEY)
      sessionStorage.removeItem(SESSION_TOKEN_KEY)
      return
    }
    if (storedInDesktop) {
      localStorage.removeItem(TOKEN_KEY)
      sessionStorage.removeItem(SESSION_TOKEN_KEY)
      return
    }
    if (!remember) {
      // 仅当前会话：关闭浏览器即清除，不落盘到 localStorage
      sessionStorage.setItem(SESSION_TOKEN_KEY, token)
      localStorage.removeItem(TOKEN_KEY)
    } else {
      localStorage.setItem(TOKEN_KEY, token)
      sessionStorage.removeItem(SESSION_TOKEN_KEY)
    }
  } catch {
    /* storage 不可用时忽略 */
  }
}

const JWT_RE = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/

/**
 * 响应头 X-Access-Token 携带后端滑动续期的新令牌时：替换本地令牌并广播 orbit:token-renewed，
 * 由 App 更新 auth store（触发 SSE 重连等）。非 JWT 形态或与当前令牌相同则忽略。
 * 续期不改变存储位置：原“记住登录”令牌仍持久保存，原会话令牌仍只存当前会话。
 */
export function captureRenewedToken(res: Response): void {
  try {
    const renewed = res.headers?.get?.('x-access-token') || ''
    if (!renewed || !JWT_RE.test(renewed)) return
    if (renewed === getToken()) return
    // 先判断原令牌是否持久，再替换；续期不改变“记住登录/仅当前会话”的存储方式
    const persistent = isPersistentToken()
    setToken(renewed, { remember: persistent })
    window.dispatchEvent(new CustomEvent('orbit:token-renewed', { detail: renewed }))
  } catch {
    /* ignore */
  }
}

export class ApiError extends Error {
  status: number
  detail: any
  constructor(status: number, detail: any) {
    const text = typeof detail === 'string' ? detail : JSON.stringify(detail)
    super(text)
    this.status = status
    this.detail = detail
  }
}

export async function request<T = any>(method: string, path: string, body?: any, opts: { auth?: boolean; signal?: AbortSignal } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const token = getToken()
  if (opts.auth !== false && token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(getApiBase() + '/api/v1' + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: opts.signal,
  })
  captureRenewedToken(res)
  let data: any = null
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) {
    data = await res.json().catch(() => null)
  } else {
    data = await res.text().catch(() => '')
  }
  if (!res.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data
    if (res.status === 401 && path !== '/auth/login') {
      setToken('')
      window.dispatchEvent(new CustomEvent('orbit:unauthorized'))
    }
    throw new ApiError(res.status, detail || res.statusText)
  }
  return data as T
}

export const api = {
  get: <T = any>(path: string, opts?: { signal?: AbortSignal }) => request<T>('GET', path, undefined, opts),
  post: <T = any>(path: string, body?: any) => request<T>('POST', path, body ?? {}),
  put: <T = any>(path: string, body?: any) => request<T>('PUT', path, body ?? {}),
  patch: <T = any>(path: string, body?: any) => request<T>('PATCH', path, body ?? {}),
  del: <T = any>(path: string) => request<T>('DELETE', path),
}

async function throwStreamError(res: Response): Promise<never> {
  captureRenewedToken(res)
  let detail: any = res.statusText
  const ct = res.headers.get('content-type') || ''
  try {
    if (ct.includes('application/json')) {
      const data = await res.json()
      detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data
    } else {
      detail = (await res.text()) || res.statusText
    }
  } catch {
    /* keep statusText */
  }
  if (res.status === 401) {
    setToken('')
    window.dispatchEvent(new CustomEvent('orbit:unauthorized'))
  }
  throw new ApiError(res.status, detail || res.statusText)
}

async function consumeSSE(res: Response, onEvent: (ev: any) => void, signal?: AbortSignal): Promise<void> {
  if (!res.body) return
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  const handleBlock = (block: string) => {
    for (const line of block.split('\n')) {
      const trimmed = line.trim()
      if (!trimmed.startsWith('data:')) continue
      const raw = trimmed.slice(5).trim()
      if (!raw || raw === '[DONE]') continue
      try {
        onEvent(JSON.parse(raw))
      } catch {
        /* ignore malformed event */
      }
    }
  }
  try {
    for (;;) {
      if (signal?.aborted) {
        try {
          await reader.cancel()
        } catch {
          /* ignore */
        }
        return
      }
      const { value, done } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const parts = buf.split(/\r?\n\r?\n/)
      buf = parts.pop() || ''
      for (const part of parts) handleBlock(part)
    }
    if (buf.trim()) handleBlock(buf)
  } catch (e) {
    if (signal?.aborted) return
    throw e
  } finally {
    try {
      reader.releaseLock()
    } catch {
      /* ignore */
    }
  }
}

/**
 * POST 请求并按 SSE（`data: {...}\n\n`）逐条回调事件。
 * 用于 Agent 对话的流式文本 / 工具调用 / Question Tool 事件。
 */
export async function streamRequest(path: string, body: any, onEvent: (ev: any) => void, opts: { signal?: AbortSignal } = {}): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json', Accept: 'text/event-stream' }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(getApiBase() + '/api/v1' + path, { method: 'POST', headers, body: JSON.stringify(body ?? {}), signal: opts.signal })
  if (!res.ok) await throwStreamError(res)
  captureRenewedToken(res)
  await consumeSSE(res, onEvent, opts.signal)
}

/**
 * GET 请求并按 SSE 逐条回调事件。
 * 用于页面刷新后重新接入后台正在进行的 Agent 生成（重放已有事件并继续实时接收）。
 */
export async function streamGet(path: string, onEvent: (ev: any) => void, opts: { signal?: AbortSignal } = {}): Promise<void> {
  const headers: Record<string, string> = { Accept: 'text/event-stream' }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(getApiBase() + '/api/v1' + path, { method: 'GET', headers, signal: opts.signal })
  if (!res.ok) await throwStreamError(res)
  captureRenewedToken(res)
  await consumeSSE(res, onEvent, opts.signal)
}

/* ---------- 对话附件上传 / 鉴权取图 API ---------- */

/** 附件上传失败时从 ApiError 等错误里取出可读文案（后端 detail 优先） */
export function apiErrorDetail(e: any, fallback = '操作失败'): string {
  if (!e) return fallback
  const detail = e.detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (detail && typeof detail === 'object') {
    try {
      return JSON.stringify(detail)
    } catch {
      /* fallthrough */
    }
  }
  if (typeof e === 'string' && e.trim()) return e
  if (e instanceof Error && e.message) return e.message
  return fallback
}

export function connectEvents(
  token: string,
  onEvent: (ev: any) => void,
  onState?: (connected: boolean) => void,
  onReconnect?: (attempt: number, delayMs: number) => void,
): () => void {
  if (!token) return () => {}
  let es: EventSource | null = null
  let stopped = false
  let reconnectTimer: number | undefined
  let attempt = 0
  const open = () => {
    if (stopped) return
    es = new EventSource(`${getApiBase()}/api/v1/events/stream?token=${encodeURIComponent(token)}`)
    es.onopen = () => {
      attempt = 0
      onState?.(true)
    }
    es.onmessage = (e) => {
      try {
        onEvent(JSON.parse(e.data))
      } catch {
        /* ignore malformed */
      }
    }
    es.onerror = () => {
      onState?.(false)
      es?.close()
      if (!stopped) {
        // 断线重连退避：1s → 2s → 4s → 8s → 16s → 30s 封顶，恢复后重置
        const delay = nextReconnectDelay(attempt)
        attempt += 1
        onReconnect?.(attempt, delay)
        reconnectTimer = window.setTimeout(open, delay)
      }
    }
  }
  open()
  return () => {
    stopped = true
    if (reconnectTimer) window.clearTimeout(reconnectTimer)
    es?.close()
  }
}
