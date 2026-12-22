const TOKEN_KEY = 'orbit_token'

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setToken(token: string): void {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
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

export async function request<T = any>(method: string, path: string, body?: any, opts: { auth?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const token = getToken()
  if (opts.auth !== false && token) headers.Authorization = `Bearer ${token}`
  const res = await fetch('/api/v1' + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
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
  get: <T = any>(path: string) => request<T>('GET', path),
  post: <T = any>(path: string, body?: any) => request<T>('POST', path, body ?? {}),
  put: <T = any>(path: string, body?: any) => request<T>('PUT', path, body ?? {}),
  patch: <T = any>(path: string, body?: any) => request<T>('PATCH', path, body ?? {}),
  del: <T = any>(path: string) => request<T>('DELETE', path),
}

/**
 * POST 请求并按 SSE（`data: {...}\n\n`）逐条回调事件。
 * 用于 Agent 对话的流式文本 / 工具调用 / Question Tool 事件。
 */
export async function streamRequest(path: string, body: any, onEvent: (ev: any) => void): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json', Accept: 'text/event-stream' }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch('/api/v1' + path, { method: 'POST', headers, body: JSON.stringify(body ?? {}) })
  if (!res.ok) {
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
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    const parts = buf.split(/\r?\n\r?\n/)
    buf = parts.pop() || ''
    for (const part of parts) handleBlock(part)
  }
  if (buf.trim()) handleBlock(buf)
}

export function connectEvents(token: string, onEvent: (ev: any) => void, onState?: (connected: boolean) => void): () => void {
  if (!token) return () => {}
  let es: EventSource | null = null
  let stopped = false
  let reconnectTimer: number | undefined
  const open = () => {
    if (stopped) return
    es = new EventSource(`/api/v1/events/stream?token=${encodeURIComponent(token)}`)
    es.onopen = () => onState?.(true)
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
      if (!stopped) reconnectTimer = window.setTimeout(open, 2000)
    }
  }
  open()
  return () => {
    stopped = true
    if (reconnectTimer) window.clearTimeout(reconnectTimer)
    es?.close()
  }
}
