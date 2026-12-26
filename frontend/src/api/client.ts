import type {
  ChatAttachment,
  ChatExportResult,
  ChatSummaryInfo,
  CompactResult,
  CoordinatorSession,
  CoordinatorSessionsResult,
  CoordinatorSteerResult,
  DraftChatExportResult,
  ExperimentAgentCancelResult,
  ExperimentAgentCompactResult,
  Benchmark,
  BenchmarkInput,
  EnvGpuUsage,
  EvalSet,
  EvalSetInput,
  ExperimentAgentSteerResult,
  ExperimentDTO,
  GpuHoursResult,
  GoalDetail,
  GoalHypothesis,
  GoalHypothesesResponse,
  HypothesisStatus,
  IntranetSite,
  IntranetSiteAuthType,
  IntranetSiteKind,
  IntranetSiteListResult,
  IntranetSiteTestResult,
  LlmRequestsResult,
  MCPServer,
  MCPServerListResult,
  MCPTestResult,
  MCPTransport,
  OpsIntranetSite,
  OpsIntranetSiteListResult,
  PendingQuestionsResult,
  Project,
  ProjectContract,
  ProjectTestsCheck,
  ReportExportResult,
  Subagent,
  SubagentEventsResult,
  SubagentListResult,
  SearchConfig,
  SearchConfigTestResult,
  UsageAggregate,
  SubagentSettingsResult,
  TrainingEnv,
  TrainingEnvInput,
  TrainingEnvOverlayInstallResult,
  TrainingEnvOverlayResult,
  TrainingEnvTestResult,
  WebToolsStatus,
} from './types'
import { nextReconnectDelay } from '../utils/reconnect'

const TOKEN_KEY = 'orbit_token'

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
 */
function desktopTokenBridge(): any {
  const desk = (window as any).orbitDesktop
  return desk && typeof desk.getToken === 'function' ? desk : null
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
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setToken(token: string): void {
  const desk = desktopTokenBridge()
  if (desk) {
    try {
      desk.setToken(token || '')
    } catch {
      /* ignore */
    }
  }
  // 桌面端安全存储可用时不再把令牌落盘到 localStorage；否则（网页版/回退）照旧
  const storedInDesktop = Boolean(token && desk && typeof desk.isTokenStored === 'function' && desk.isTokenStored())
  if (token) {
    if (!storedInDesktop) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } else {
    localStorage.removeItem(TOKEN_KEY)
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

/* ---------- SSH 远端训练环境 API ---------- */

export function listTrainingEnvs(): Promise<{ items: TrainingEnv[] }> {
  return api.get<{ items: TrainingEnv[] }>('/training-envs')
}

/* ---------- 评测集与基准 ---------- */

export function listEvalSets(query: { q?: string } = {}): Promise<{ items: EvalSet[] }> {
  const qs = new URLSearchParams()
  if (query.q) qs.set('q', query.q)
  const q = qs.toString()
  return api.get<{ items: EvalSet[] }>(`/eval-sets${q ? '?' + q : ''}`)
}

export function getEvalSet(id: number): Promise<EvalSet> {
  return api.get<EvalSet>(`/eval-sets/${id}`)
}

export function createEvalSet(payload: EvalSetInput): Promise<EvalSet> {
  return api.post<EvalSet>('/eval-sets', payload)
}

export function updateEvalSet(id: number, payload: Partial<EvalSetInput>): Promise<EvalSet> {
  return api.put<EvalSet>(`/eval-sets/${id}`, payload)
}

export function deleteEvalSet(id: number): Promise<{ ok: boolean; id: number }> {
  return api.del<{ ok: boolean; id: number }>(`/eval-sets/${id}`)
}

export function listBenchmarks(evalSetId?: number): Promise<{ items: Benchmark[] }> {
  const qs = new URLSearchParams()
  if (evalSetId !== undefined) qs.set('eval_set_id', String(evalSetId))
  const q = qs.toString()
  return api.get<{ items: Benchmark[] }>(`/benchmarks${q ? '?' + q : ''}`)
}

export function createBenchmark(payload: BenchmarkInput): Promise<Benchmark> {
  return api.post<Benchmark>('/benchmarks', payload)
}

export function updateBenchmark(id: number, payload: Partial<BenchmarkInput>): Promise<Benchmark> {
  return api.put<Benchmark>(`/benchmarks/${id}`, payload)
}

export function deleteBenchmark(id: number): Promise<{ ok: boolean; id: number }> {
  return api.del<{ ok: boolean; id: number }>(`/benchmarks/${id}`)
}

/** 并排对比多个实验（顺序与 ids 一致，最多 8 个） */
export function compareExperiments(ids: number[]): Promise<{ items: ExperimentDTO[] }> {
  const q = new URLSearchParams()
  q.set('ids', ids.join(','))
  return api.get<{ items: ExperimentDTO[] }>(`/experiments/compare?${q.toString()}`)
}

/** 实时 GPU 利用率与显存占用（单个训练环境，后端缓存 10 秒） */
export function getTrainingEnvGpu(envId: number): Promise<EnvGpuUsage> {
  return api.get<EnvGpuUsage>(`/training-envs/${envId}/gpu`)
}

export function createTrainingEnv(payload: TrainingEnvInput): Promise<TrainingEnv> {
  return api.post<TrainingEnv>('/training-envs', payload)
}

export function updateTrainingEnv(id: number, payload: TrainingEnvInput): Promise<TrainingEnv> {
  return api.put<TrainingEnv>(`/training-envs/${id}`, payload)
}

export function deleteTrainingEnv(id: number): Promise<{ ok: boolean }> {
  return api.del<{ ok: boolean }>(`/training-envs/${id}`)
}

export function testTrainingEnv(id: number): Promise<TrainingEnvTestResult> {
  return api.post<TrainingEnvTestResult>(`/training-envs/${id}/test`, {})
}

export function checkEnvOverlay(id: number): Promise<TrainingEnvOverlayResult> {
  return api.post<TrainingEnvOverlayResult>(`/training-envs/${id}/overlay/check`, {})
}

/** sudo 密码只在本次请求内使用，后端不保存；root / 免密 sudo 时可省略 */
export function installEnvOverlay(id: number, password?: string): Promise<TrainingEnvOverlayInstallResult> {
  return api.post<TrainingEnvOverlayInstallResult>(`/training-envs/${id}/overlay/install`, {
    sudo_password: password || null,
  })
}

export function bindProjectEnv(projectId: number, envId: number | null): Promise<{ ok: boolean; env_id: number | null }> {
  return api.put<{ ok: boolean; env_id: number | null }>(`/projects/${projectId}/training-env`, { env_id: envId })
}

/** 绑定 / 解除项目独立测试环境；envId 为 null 表示与训练环境相同 */
export function bindProjectTestEnv(projectId: number, envId: number | null): Promise<{ ok: boolean; test_env_id: number | null }> {
  return api.put<{ ok: boolean; test_env_id: number | null }>(`/projects/${projectId}/test-env`, { env_id: envId })
}

/** 绑定 / 解绑项目繁衍环境（可多选；envIds 为空表示解绑全部） */
export function bindProjectBreedEnvs(projectId: number, envIds: number[]): Promise<{ ok: boolean; breed_env_ids: number[] }> {
  return api.put<{ ok: boolean; breed_env_ids: number[] }>(`/projects/${projectId}/breeding-envs`, { env_ids: envIds })
}

/** 草稿阶段绑定 / 解绑繁衍环境（可多选）；返回与 GET 草稿一致的完整 DTO */
export function bindDraftBreedEnvs(draftId: number, envIds: number[]): Promise<Record<string, any>> {
  return api.put<Record<string, any>>(`/projects/chat-drafts/${draftId}/breeding-envs`, { env_ids: envIds })
}

/** 校验项目当前配置版本的独立测试集路径在测试环境（或回退的训练环境）中是否存在 */
export function checkProjectTests(projectId: number): Promise<ProjectTestsCheck> {
  return api.post<ProjectTestsCheck>(`/projects/${projectId}/tests/check`, {})
}

/** 校验项目训练契约（参考工程脚本与逐 epoch checkpoint），返回逐项结果并落库（仅项目属主） */
export function validateProjectContract(projectId: number): Promise<ProjectContract> {
  return api.post<ProjectContract>(`/projects/${projectId}/contract/validate`, {})
}

/** 校验草稿（项目创建 / 编辑页）训练契约，返回逐项结果并落库到草稿 */
export function validateDraftContract(draftId: number): Promise<ProjectContract> {
  return api.post<ProjectContract>(`/projects/chat-drafts/${draftId}/contract/validate`, {})
}

/**
 * 删除项目的独立测试集（按名称匹配）。
 * 成功返回更新后的项目 DTO；目标仍引用该测试集时后端返回 409（detail 为中文说明），不存在返回 404。
 */
export function deleteProjectTest(projectId: number, name: string): Promise<Project> {
  return request<Project>('DELETE', `/projects/${projectId}/tests`, { name })
}

async function throwStreamError(res: Response): Promise<never> {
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
  await consumeSSE(res, onEvent, opts.signal)
}

/* ---------- 手动压缩 API（协调者 / 模型训练专家） ---------- */

/** 协调者对话接口的可选 session_id 查询串（默认会话可不带） */
function sessionQuery(sessionId?: number | null): string {
  const n = Number(sessionId)
  return sessionId !== undefined && sessionId !== null && Number.isFinite(n) && n > 0
    ? `session_id=${encodeURIComponent(String(Math.trunc(n)))}`
    : ''
}

/** 手动压缩目标协调者对话的较早上下文（仅目标属主） */
export function compactCoordinator(goalId: number, sessionId?: number | null): Promise<CompactResult> {
  const q = sessionQuery(sessionId)
  return api.post<CompactResult>(`/goals/${goalId}/coordinator/compact${q ? '?' + q : ''}`, {})
}

/** 手动压缩项目模型训练专家对话的较早上下文（仅项目属主） */
export function compactDirector(projectId: number): Promise<CompactResult> {
  return api.post<CompactResult>(`/projects/${projectId}/director-chat/compact`, {})
}

/* ---------- 停止当前对话回合 API（草稿 / 模型训练专家） ---------- */

/** 停止请求体：与后端协调者 stop 的 StopBody 保持一致（均带默认值，可只传 {}） */
export interface ChatStopPayload {
  reason_code?: string
  reason_label?: string
  note?: string
}

export interface ChatStopResult {
  ok: boolean
  active?: boolean
  /** 已接受停止请求、正在等待当前步骤结束（草稿 / 模型训练专家 / 执行者 Agent 返回） */
  stopping?: boolean
  stopped_subagents?: number
  reason_code?: string
  reason_label?: string
  note?: string
  [key: string]: any
}

/** 撤回排队消息的结果（草稿 / 协调者 / 模型训练专家统一返回同构字段） */
export interface QueueCancelResult {
  ok: boolean
  cancelled?: boolean
  /** 草稿为 draft.messages 下标；协调者 / 模型训练专家为消息 id */
  id?: number
  status?: string
}

/**
 * 停止项目草稿对话当前回合（预留约定）。
 * 后端尚未实现时返回 404 / 405，调用方应优雅降级（保持生成态并提示暂不支持停止）。
 */
export function stopDraftChat(draftId: number, payload: ChatStopPayload = {}): Promise<ChatStopResult> {
  return api.post<ChatStopResult>(`/projects/chat-drafts/${draftId}/stop`, {
    reason_code: 'other',
    reason_label: '用户主动停止',
    note: '',
    ...payload,
  })
}

/**
 * 停止项目模型训练专家对话当前回合（预留约定）。
 * 后端尚未实现时返回 404 / 405，调用方应优雅降级（保持生成态并提示暂不支持停止）。
 */
export function stopDirectorChat(projectId: number, payload: ChatStopPayload = {}): Promise<ChatStopResult> {
  return api.post<ChatStopResult>(`/projects/${projectId}/director-chat/stop`, {
    reason_code: 'other',
    reason_label: '用户主动停止',
    note: '',
    ...payload,
  })
}

/**
 * 停止运行中的执行者 Agent（协作式取消：在当前流式片段 / 工具轮次之间生效）。
 * 幂等：未运行时返回 200 + active=false；after stop, trace.status=stopped、不再继续下一工具 / 轮次。
 */
export function stopExperimentAgent(expId: number, payload: ChatStopPayload = {}): Promise<ChatStopResult> {
  return api.post<ChatStopResult>(`/experiments/${expId}/agent-stop`, {
    reason_code: 'other',
    reason_label: '用户主动停止',
    note: '',
    ...payload,
  })
}

/* ---------- 排队消息撤回 API（草稿 / 模型训练专家 / 协调者） ---------- */

/**
 * 撤回草稿对话仍在排队中的用户消息。
 * messageId 为 draft.messages 的 0 基下标；已被消费返回 409，不存在返回 404。
 */
export function cancelDraftQueuedMessage(draftId: number, messageId: number): Promise<QueueCancelResult> {
  return api.del<QueueCancelResult>(`/projects/chat-drafts/${draftId}/messages/${messageId}/queue`)
}

/** 撤回模型训练专家对话仍在排队中的用户消息（messageId 为消息 id；已被消费返回 409） */
export function cancelDirectorQueuedMessage(projectId: number, messageId: number): Promise<QueueCancelResult> {
  return api.del<QueueCancelResult>(`/projects/${projectId}/director/messages/${messageId}/queue`)
}

/** 撤回协调者对话仍在排队中的用户消息（messageId 为消息 id；按会话隔离，已消费返回 409） */
export function cancelCoordinatorQueuedMessage(
  goalId: number,
  messageId: number,
  sessionId?: number | null,
): Promise<QueueCancelResult> {
  const q = sessionQuery(sessionId)
  return api.del<QueueCancelResult>(`/goals/${goalId}/coordinator/messages/${messageId}/queue${q ? '?' + q : ''}`)
}

/**
 * 协调者运行中插队发送：中止协调者当前生成/剩余工具调用，立即带上这条消息开始新一轮。
 * 消息立刻以 queued 状态写入（随后由 SSE user_message 或历史刷新带到），被中止轮已生成的正文保留。
 * 409：协调者当前未在运行，无法插队发送；422：空消息。sessionId 缺省/0 时不带 session_id（后端按默认会话处理）。
 * question_id：回答协调者提问时回传；与当前 pending 匹配视为回答，不匹配/已过期返回 409。
 */
export function steerCoordinatorMessage(
  goalId: number,
  sessionId: number | null | undefined,
  payload: { text: string; attachments?: number[]; question_id?: string },
): Promise<CoordinatorSteerResult> {
  const q = sessionQuery(sessionId)
  return api.post<CoordinatorSteerResult>(
    `/goals/${goalId}/coordinator/messages/steer${q ? '?' + q : ''}`,
    payload,
  )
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

/**
 * 上传对话附件（POST /api/v1/uploads，multipart 字段名 file）。
 * multipart 由浏览器自动设置 Content-Type（含 boundary），不能走 JSON 的 request()；
 * 其余（baseURL / Authorization / 401 处理 / 错误解析）与 request() 保持一致。
 */
export async function uploadChatFile(file: File): Promise<ChatAttachment> {
  const form = new FormData()
  form.append('file', file, file.name || 'upload')
  const headers: Record<string, string> = { Accept: 'application/json' }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch('/api/v1/uploads', { method: 'POST', headers, body: form })
  let data: any = null
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) {
    data = await res.json().catch(() => null)
  } else {
    data = await res.text().catch(() => '')
  }
  if (!res.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data
    if (res.status === 401) {
      setToken('')
      window.dispatchEvent(new CustomEvent('orbit:unauthorized'))
    }
    throw new ApiError(res.status, detail || res.statusText)
  }
  return data as ChatAttachment
}

/** 一个共享的 object URL：blob 图缓存 + 引用计数，多个面板同时展示时只取一次图 */
interface SharedBlobEntry {
  promise: Promise<string>
  /** 已创建（异步完成后）的 object URL，用于释放 */
  objectUrl: string
}

const blobCache = new Map<string, SharedBlobEntry>()
const blobRefs = new Map<string, number>()

/** 把附件 url 归一化为绝对可比对的 key（相对路径 + 当前 location.origin） */
function blobKey(path: string): string {
  try {
    return new URL(path, typeof location !== 'undefined' ? location.href : 'http://localhost/').href
  } catch {
    return path
  }
}

function fetchUploadObjectUrl(path: string): Promise<string> {
  const key = blobKey(path)
  const hit = blobCache.get(key)
  if (hit) return hit.promise
  const headers: Record<string, string> = {}
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const entry: SharedBlobEntry = { promise: Promise.resolve(''), objectUrl: '' }
  entry.promise = fetch(path, { headers })
    .then(async (res) => {
      if (!res.ok) {
        if (res.status === 401) {
          setToken('')
          window.dispatchEvent(new CustomEvent('orbit:unauthorized'))
        }
        throw new ApiError(res.status, res.statusText || '附件加载失败')
      }
      const blob = await res.blob()
      const objectUrl = typeof URL.createObjectURL === 'function' ? URL.createObjectURL(blob) : ''
      entry.objectUrl = objectUrl
      return objectUrl
    })
    .catch((e) => {
      // 失败不长期缓存，允许下次重试
      if (blobCache.get(key) === entry) blobCache.delete(key)
      throw e
    })
  blobCache.set(key, entry)
  return entry.promise
}

function releaseUploadObjectUrl(path: string): void {
  const key = blobKey(path)
  const left = (blobRefs.get(key) || 0) - 1
  if (left > 0) {
    blobRefs.set(key, left)
    return
  }
  blobRefs.delete(key)
  const entry = blobCache.get(key)
  if (!entry) return
  blobCache.delete(key)
  void entry.promise.then(
    (u) => {
      if (!u) return
      try {
        if (typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(u)
      } catch {
        /* ignore */
      }
    },
    () => {
      /* ignore */
    },
  )
}

/**
 * 带鉴权把附件 `url`（`/api/v1/uploads/{id}`）取成 blob（`<img>` 不会带 Authorization 头，
 * 而后端 get_current_user 只认 Bearer 头，不支持 ?token=）。
 *
 * 返回值按 url 在模块级缓存（多个面板同时展示同一附件只取一次图）；
 * 调用方需与 releaseUploadBlobUrl 成对使用（组件卸载时释放），确保 object URL 可回收。
 */
export function resolveUploadBlobUrl(attOrId: ChatAttachment | number | null | undefined): Promise<string> {
  if (attOrId === null || attOrId === undefined) return Promise.reject(new Error('附件为空'))
  let url = ''
  if (typeof attOrId === 'number') url = `/api/v1/uploads/${attOrId}`
  else url = String(attOrId.url || '').trim() || (attOrId.id ? `/api/v1/uploads/${attOrId.id}` : '')
  if (!url) return Promise.reject(new Error('附件地址为空'))
  const key = blobKey(url)
  blobRefs.set(key, (blobRefs.get(key) || 0) + 1)
  return fetchUploadObjectUrl(url).catch((e) => {
    // 取图失败：本次引用立即回收，不占引用计数
    const left = (blobRefs.get(key) || 1) - 1
    if (left > 0) blobRefs.set(key, left)
    else blobRefs.delete(key)
    throw e
  })
}

/** 释放一次 resolveUploadBlobUrl 的引用（组件卸载时调用；归零时 URL.revokeObjectURL） */
export function releaseUploadBlobUrl(attOrId: ChatAttachment | number | null | undefined): void {
  if (attOrId === null || attOrId === undefined) return
  let url = ''
  if (typeof attOrId === 'number') url = `/api/v1/uploads/${attOrId}`
  else url = String(attOrId.url || '').trim() || (attOrId.id ? `/api/v1/uploads/${attOrId.id}` : '')
  if (url) releaseUploadObjectUrl(url)
}

/** 释放本模块全部缓存的 object URL（测试 / 登出时使用） */
export function releaseUploadBlobUrls(): void {
  for (const key of Array.from(blobCache.keys())) {
    const entry = blobCache.get(key)
    blobCache.delete(key)
    if (!entry) continue
    void entry.promise.then(
      (u) => {
        if (u && typeof URL.revokeObjectURL === 'function') {
          try {
            URL.revokeObjectURL(u)
          } catch {
            /* ignore */
          }
        }
      },
      () => {},
    )
  }
  blobRefs.clear()
}

/** 人工干预目标：当前用于用户在目标详情页编辑人工指导（guidance），返回最新目标详情 */
export function interveneGoal(
  goalId: number,
  payload: { action: string; guide?: string; experiment_ids?: number[]; reason?: string; freeze?: boolean },
): Promise<GoalDetail> {
  return api.post<GoalDetail>(`/goals/${goalId}/interventions`, payload)
}

/* ---------- 研究假设账本 API ---------- */

/** 列出目标的研究假设与按状态计数（可选按状态筛选） */
export function getGoalHypotheses(goalId: number, status?: HypothesisStatus | ''): Promise<GoalHypothesesResponse> {
  const qs = new URLSearchParams()
  if (status) qs.set('status', status)
  const q = qs.toString()
  return api.get<GoalHypothesesResponse>(`/goals/${goalId}/hypotheses${q ? '?' + q : ''}`)
}

/** 人工裁断假设（仅目标 owner）：提交结论状态与依据，返回更新后的假设 DTO */
export function concludeGoalHypothesis(
  goalId: number,
  hypothesisId: number,
  payload: { status: HypothesisStatus; conclusion: string },
): Promise<GoalHypothesis> {
  return api.post<GoalHypothesis>(`/goals/${goalId}/hypotheses/${hypothesisId}/conclude`, {
    status: payload.status,
    conclusion: String(payload.conclusion ?? '').trim(),
  })
}

/* ---------- 协调者对话多会话 API ---------- */

/** 列出目标协调者对话的全部会话（含默认会话） */
export function listCoordinatorSessions(goalId: number): Promise<CoordinatorSessionsResult> {
  return api.get<CoordinatorSessionsResult>(`/goals/${goalId}/coordinator/sessions`)
}

/** 新建协调者对话会话（不传标题时由服务端自动命名） */
export function createCoordinatorSession(goalId: number, title?: string): Promise<{ session: CoordinatorSession }> {
  const body: { title?: string } = {}
  if (title !== undefined && title !== null && String(title).trim()) body.title = String(title).trim().slice(0, 120)
  return api.post<{ session: CoordinatorSession }>(`/goals/${goalId}/coordinator/sessions`, body)
}

/** 重命名协调者对话会话（标题最多 120 字） */
export function renameCoordinatorSession(goalId: number, sessionId: number, title: string): Promise<{ session: CoordinatorSession }> {
  return api.patch<{ session: CoordinatorSession }>(`/goals/${goalId}/coordinator/sessions/${sessionId}`, {
    title: String(title || '').trim().slice(0, 120),
  })
}

/** 删除协调者对话会话（默认会话 / 运行中会话后端返回 409） */
export function deleteCoordinatorSession(goalId: number, sessionId: number): Promise<{ ok: boolean }> {
  return api.del<{ ok: boolean }>(`/goals/${goalId}/coordinator/sessions/${sessionId}`)
}

/* ---------- 对话导出 Markdown API（协调者 / 模型训练专家） ---------- */

/** 导出目标协调者对话为 Markdown（仅目标属主 / 有权限者） */
export function exportCoordinatorChat(goalId: number, sessionId?: number | null): Promise<ChatExportResult> {
  const q = sessionQuery(sessionId)
  return api.get<ChatExportResult>(`/goals/${goalId}/coordinator/export${q ? '?' + q : ''}`)
}

/** 导出项目模型训练专家对话为 Markdown（仅项目属主 / 有权限者） */
export function exportDirectorChat(projectId: number): Promise<ChatExportResult> {
  return api.get<ChatExportResult>(`/projects/${projectId}/director-chat/export`)
}

/* ---------- 对话滚动摘要查询 API（协调者 / 模型训练专家） ---------- */

/** 获取目标协调者对话当前的滚动压缩摘要 */
export function getCoordinatorSummary(goalId: number, sessionId?: number | null): Promise<ChatSummaryInfo> {
  const q = sessionQuery(sessionId)
  return api.get<ChatSummaryInfo>(`/goals/${goalId}/coordinator/summary${q ? '?' + q : ''}`)
}

/** 获取项目模型训练专家对话当前的滚动压缩摘要 */
export function getDirectorSummary(projectId: number): Promise<ChatSummaryInfo> {
  return api.get<ChatSummaryInfo>(`/projects/${projectId}/director-chat/summary`)
}

/* ---------- 协调者 LLM 请求记录 API ---------- */

/**
 * 查询目标协调者的 LLM 请求记录。
 * - messageId：某条消息对应的全部请求（含多轮/重试）
 * - latest：最近一轮/进行中的请求（用于流式气泡）
 * - kind：按请求类型筛选
 */
export function getCoordinatorLlmRequests(
  goalId: number,
  params: { messageId?: number; latest?: boolean; kind?: string } = {},
  sessionId?: number | null,
): Promise<LlmRequestsResult> {
  const qs = new URLSearchParams()
  if (params.messageId !== undefined && params.messageId !== null) qs.set('message_id', String(params.messageId))
  if (params.latest) qs.set('latest', '1')
  if (params.kind) qs.set('kind', params.kind)
  if (sessionId !== undefined && sessionId !== null && Number.isFinite(Number(sessionId)) && Number(sessionId) > 0) {
    qs.set('session_id', String(Math.trunc(Number(sessionId))))
  }
  const query = qs.toString()
  return api.get<LlmRequestsResult>(`/goals/${goalId}/coordinator/llm-requests${query ? '?' + query : ''}`)
}

/* ---------- 模型训练专家 LLM 请求记录 API ---------- */

/**
 * 查询项目模型训练专家对话的 LLM 请求记录。
 * - messageId：某条消息对应的全部请求（用户消息按该轮；助手消息按 turn_id）
 * - latest：最近一轮/进行中的请求（用于流式气泡）
 * - kind：按请求类型筛选（如 chat / compaction）
 */
export function getDirectorLlmRequests(
  projectId: number,
  params: { messageId?: number; latest?: boolean; kind?: string } = {},
): Promise<LlmRequestsResult> {
  const qs = new URLSearchParams()
  if (params.messageId !== undefined && params.messageId !== null) qs.set('message_id', String(params.messageId))
  if (params.latest) qs.set('latest', '1')
  if (params.kind) qs.set('kind', params.kind)
  const query = qs.toString()
  return api.get<LlmRequestsResult>(`/projects/${projectId}/director/llm-requests${query ? '?' + query : ''}`)
}

/* ---------- 执行者 Agent LLM 请求记录 API ---------- */

/**
 * 查询执行者 Agent 的 LLM 请求记录。
 * - messageId：某条事件对应的请求（用户事件 seq 取该轮；助手/工具事件取之前最近一条用户事件的轮次）
 * - latest：最近一轮 / 运行中的请求
 */
export function getExperimentAgentLlmRequests(
  experimentId: number,
  params: { messageId?: number; latest?: boolean } = {},
): Promise<LlmRequestsResult> {
  const qs = new URLSearchParams()
  if (params.messageId !== undefined && params.messageId !== null) qs.set('message_id', String(params.messageId))
  if (params.latest) qs.set('latest', '1')
  const query = qs.toString()
  return api.get<LlmRequestsResult>(`/experiments/${experimentId}/agent-llm-requests${query ? '?' + query : ''}`)
}

/* ---------- 项目草稿对话 LLM 请求记录 API ---------- */

/**
 * 查询项目草稿对话的 LLM 请求记录。
 * - messageId：draft.messages 的 0 基下标（用户消息取该轮；助手/其他消息取之前最近一条用户输入所属轮次）
 * - latest：最近一轮 / 进行中的请求（用于流式气泡）
 * - kind：按请求类型筛选（如 compaction）
 */
export function getDraftLlmRequests(
  draftId: number,
  params: { messageId?: number; latest?: boolean; kind?: string } = {},
): Promise<LlmRequestsResult> {
  const qs = new URLSearchParams()
  if (params.messageId !== undefined && params.messageId !== null) qs.set('message_id', String(params.messageId))
  if (params.latest) qs.set('latest', '1')
  if (params.kind) qs.set('kind', params.kind)
  const query = qs.toString()
  return api.get<LlmRequestsResult>(`/projects/chat-drafts/${draftId}/llm-requests${query ? '?' + query : ''}`)
}

/** 导出执行者 Agent 执行记录为 Markdown（默认 markdown 格式） */
export function exportExperimentAgent(expId: number, format = 'markdown'): Promise<ChatExportResult> {
  return api.get<ChatExportResult>(`/experiments/${expId}/agent-export?format=${encodeURIComponent(format)}`)
}

/** 导出实验报告为 Markdown（默认 markdown 格式） */
export function exportExperimentReport(expId: number, format = 'markdown'): Promise<ReportExportResult> {
  return api.get<ReportExportResult>(`/experiments/${expId}/report/export?format=${encodeURIComponent(format)}`)
}

/** 导出项目草稿对话为 Markdown（默认 markdown 格式） */
export function exportDraftChat(draftId: number, format = 'markdown'): Promise<DraftChatExportResult> {
  return api.get<DraftChatExportResult>(`/projects/chat-drafts/${draftId}/export?format=${encodeURIComponent(format)}`)
}

/**
 * 运行中插队发送：中断执行者 Agent 当前生成/剩余工具调用，立即带上这条消息开始新一轮。
 * 消息会立刻以 user 事件写入（短暂 queued → sent），被中止那一轮的部分正文保留。
 * 409：Agent 当前未在运行，无法插队发送；422：空消息。
 */
export function steerExperimentAgentMessage(
  expId: number,
  payload: { text: string; attachments?: number[] },
): Promise<ExperimentAgentSteerResult> {
  return api.post<ExperimentAgentSteerResult>(`/experiments/${expId}/agent-messages/steer`, payload)
}

/** 撤回仍在排队中的执行者 Agent 补充消息（下一次模型请求前发送的消息） */
export function cancelExperimentAgentMessage(expId: number, seq: number): Promise<ExperimentAgentCancelResult> {
  return api.post<ExperimentAgentCancelResult>(`/experiments/${expId}/agent-messages/${seq}/cancel`, {})
}

/** 请求手动压缩运行中执行者 Agent 的上下文（下一轮模型请求前执行） */
export function requestExperimentAgentCompact(expId: number): Promise<ExperimentAgentCompactResult> {
  return api.post<ExperimentAgentCompactResult>(`/experiments/${expId}/agent-compact`, {})
}

/* ---------- 待回答问题全局提醒 API ---------- */

/** 列出当前登录用户权限内等待回答的问题（草稿与目标；需登录） */
export function listPendingQuestions(): Promise<PendingQuestionsResult> {
  return api.get<PendingQuestionsResult>('/pending-questions')
}

/* ---------- 协调者子 Agent API ---------- */

/** 列出目标的子 Agent（按创建倒序） */
export function listSubagents(goalId: number, limit = 50): Promise<SubagentListResult> {
  return api.get<SubagentListResult>(`/goals/${goalId}/subagents?limit=${encodeURIComponent(String(limit))}`)
}

/** 子 Agent 详情 */
export function getSubagent(goalId: number, subagentId: number): Promise<Subagent> {
  return api.get<Subagent>(`/goals/${goalId}/subagents/${subagentId}`)
}

/** 增量拉取子 Agent 事件（after_seq 之后的事件），同时返回最新状态与摘要 */
export function getSubagentEvents(goalId: number, subagentId: number, afterSeq = 0): Promise<SubagentEventsResult> {
  return api.get<SubagentEventsResult>(
    `/goals/${goalId}/subagents/${subagentId}/events?after_seq=${encodeURIComponent(String(afterSeq))}`,
  )
}

/** 停止子 Agent */
export function stopSubagent(goalId: number, subagentId: number): Promise<Subagent> {
  return api.post<Subagent>(`/goals/${goalId}/subagents/${subagentId}/stop`, {})
}

/** 导出子 Agent 执行记录为 Markdown（默认 markdown 格式） */
export function exportSubagent(goalId: number, subagentId: number, format = 'markdown'): Promise<ChatExportResult> {
  return api.get<ChatExportResult>(
    `/goals/${goalId}/subagents/${subagentId}/export?format=${encodeURIComponent(format)}`,
  )
}

/**
 * 查询子 Agent 的 LLM 请求记录。
 * - messageId：子 Agent 事件 seq（该轮首个输出事件取该轮；其他 seq 回退到最近一轮）
 * - latest：最近一轮 / 运行中的请求
 * - kind：按请求类型筛选（如 compaction）
 */
export function getSubagentLlmRequests(
  goalId: number,
  subagentId: number,
  params: { messageId?: number; latest?: boolean; kind?: string } = {},
): Promise<LlmRequestsResult> {
  const qs = new URLSearchParams()
  if (params.messageId !== undefined && params.messageId !== null) qs.set('message_id', String(params.messageId))
  if (params.latest) qs.set('latest', '1')
  if (params.kind) qs.set('kind', params.kind)
  const query = qs.toString()
  return api.get<LlmRequestsResult>(
    `/goals/${goalId}/subagents/${subagentId}/llm-requests${query ? '?' + query : ''}`,
  )
}

/** 更新目标子 Agent 并发上限（max_parallel 为 null 表示恢复默认） */
export function updateSubagentSettings(goalId: number, maxParallel: number | null): Promise<SubagentSettingsResult> {
  return api.put<SubagentSettingsResult>(`/goals/${goalId}/subagent-settings`, { max_parallel: maxParallel })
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

/* ---------- 个人 MCP 服务器管理 API（Streamable HTTP / 旧版 SSE / stdio） ---------- */

/** 新增 / 修改 MCP 服务器的请求体（也用于 POST /me/mcp-servers/probe） */
export interface MCPServerPayload {
  name: string
  /** http / sse 时必填（http/https）；stdio 时不发送 */
  url?: string
  transport?: MCPTransport
  /** stdio 可执行文件名或路径；http / sse 时不发送 */
  command?: string
  /** stdio 启动参数；省略表示保留原值，数组表示整体替换 */
  args?: string[]
  /** http / sse 请求头；编辑时省略表示保留原值，[] 清空，旧项 value 留空串表示保留旧值 */
  headers?: { name: string; value: string }[]
  /** stdio 环境变量（值加密保存）；编辑规则同 headers */
  env?: { name: string; value: string }[]
  enabled?: boolean
  timeout_seconds?: number
}

export function listMcpServers(): Promise<MCPServerListResult> {
  return api.get<MCPServerListResult>('/me/mcp-servers')
}

export function createMcpServer(payload: MCPServerPayload): Promise<MCPServer> {
  return api.post<MCPServer>('/me/mcp-servers', payload)
}

export function updateMcpServer(id: number | string, payload: MCPServerPayload): Promise<MCPServer> {
  return api.put<MCPServer>(`/me/mcp-servers/${encodeURIComponent(String(id))}`, payload)
}

export function deleteMcpServer(id: number | string): Promise<{ ok?: boolean }> {
  return api.del<{ ok?: boolean }>(`/me/mcp-servers/${encodeURIComponent(String(id))}`)
}

export function testMcpServer(id: number | string): Promise<MCPTestResult> {
  return api.post<MCPTestResult>(`/me/mcp-servers/${encodeURIComponent(String(id))}/test`, {})
}

export function probeMcpServer(payload: MCPServerPayload): Promise<MCPTestResult> {
  return api.post<MCPTestResult>('/me/mcp-servers/probe', payload)
}

/* ---------- 个人内网站点管理 API（内网 Wiki / 网页搜索源） ---------- */

/** 新增 / 修改内网站点的请求体（也用于 POST /me/intranet-sites/probe） */
export interface IntranetSitePayload {
  name: string
  /** 站点根地址（http/https），如 http://wiki.corp.local */
  base_url: string
  kind: IntranetSiteKind
  auth_type: IntranetSiteAuthType
  /**
   * 凭据名值对，按 auth_type 约定：
   * header -> [{ name: 'Authorization', value }]；cookie -> [{ name: 'Cookie', value }]；
   * basic -> [{ name: 'user', value }, { name: 'password', value }]；none -> 不发送。
   * 编辑时省略表示保留原值，[] 清空，旧项 value 留空串表示保留旧值（与 MCP headers 契约一致）。
   */
  headers?: { name: string; value: string }[]
  enabled?: boolean
}

export async function listIntranetSites(): Promise<IntranetSite[]> {
  const res = await api.get<IntranetSiteListResult>('/me/intranet-sites')
  if (Array.isArray(res)) return res
  return Array.isArray(res?.sites) ? res.sites : []
}

export function createIntranetSite(payload: IntranetSitePayload): Promise<IntranetSite> {
  return api.post<IntranetSite>('/me/intranet-sites', payload)
}

export function updateIntranetSite(id: number | string, payload: IntranetSitePayload): Promise<IntranetSite> {
  return api.put<IntranetSite>(`/me/intranet-sites/${encodeURIComponent(String(id))}`, payload)
}

export function deleteIntranetSite(id: number | string): Promise<{ ok?: boolean }> {
  return api.del<{ ok?: boolean }>(`/me/intranet-sites/${encodeURIComponent(String(id))}`)
}

/** 测试已保存的内网站点（使用后端已保存的凭据） */
export function testIntranetSite(id: number | string): Promise<IntranetSiteTestResult> {
  return api.post<IntranetSiteTestResult>(`/me/intranet-sites/${encodeURIComponent(String(id))}/test`, {})
}

/** 保存前探测：使用表单中的地址、类型与凭据（未保存） */
export function probeIntranetSite(payload: IntranetSitePayload): Promise<IntranetSiteTestResult> {
  return api.post<IntranetSiteTestResult>('/me/intranet-sites/probe', payload)
}

/* ---------- 网络搜索工具状态（只读，由部署环境变量配置） ---------- */

/** 获取当前账号可见的网络搜索工具状态；旧后端无此接口时调用方应静默降级 */
export function getWebTools(): Promise<WebToolsStatus> {
  return api.get<WebToolsStatus>('/me/web-tools')
}

/* ---------- 运维平台：网络搜索系统配置（管理员，优先于环境变量） ---------- */

/** PUT /ops/search-config 请求体；省略字段表示不修改，api_key 留空表示保留已保存的 Key */
export interface SearchConfigPayload {
  provider?: '' | 'searxng' | 'tavily' | 'brave' | string
  base_url?: string
  /** 新 API Key 明文（只写不读）；留空且未勾选 clear_api_key 时保留旧值 */
  api_key?: string
  /** 清除已保存的系统级 API Key */
  clear_api_key?: boolean
  timeout_seconds?: number
  allow_private?: boolean
}

/** POST /ops/search-config/test 请求体（均可省略，省略的项使用当前已保存配置） */
export interface SearchConfigTestPayload {
  provider?: string
  base_url?: string
  api_key?: string
  query?: string
}

/** 获取系统级网络搜索配置状态（不含 api_key 明文） */
export function getOpsSearchConfig(): Promise<SearchConfig> {
  return api.get<SearchConfig>('/ops/search-config')
}

/** 保存系统级网络搜索配置（立即生效、优先于环境变量） */
export function updateOpsSearchConfig(payload: SearchConfigPayload): Promise<SearchConfig> {
  return api.put<SearchConfig>('/ops/search-config', payload)
}

/** 清除系统级覆盖，回退到环境变量配置 */
export function deleteOpsSearchConfig(): Promise<SearchConfig> {
  return api.del<SearchConfig>('/ops/search-config')
}

/** 使用当前表单值（未保存）或已保存配置测试搜索 */
export function testOpsSearchConfig(payload: SearchConfigTestPayload = {}): Promise<SearchConfigTestResult> {
  return api.post<SearchConfigTestResult>('/ops/search-config/test', payload)
}

export interface UsageQuery {
  since?: string
  until?: string
  group_by?: string
  time_bucket?: string
  scope_type?: string
  kind?: string
  model?: string
  goal_id?: number | null
  project_id?: number | null
  tool_name?: string
  status?: string
  user_id?: number | null
}

function _usageQueryString(q: UsageQuery): string {
  const parts: string[] = []
  for (const [k, v] of Object.entries(q || {})) {
    if (v === undefined || v === null || v === '') continue
    parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
  }
  return parts.length ? `?${parts.join('&')}` : ''
}

/** 平台维度 LLM token 用量与成本统计（管理员；企业管理员仅本企业） */
export function getOpsUsage(query: UsageQuery = {}): Promise<UsageAggregate> {
  return api.get<UsageAggregate>(`/ops/usage${_usageQueryString(query)}`)
}

/** 运维：所有（或本企业）训练环境的实时 GPU 利用率 */
export function getOpsGpuLive(): Promise<{ envs: EnvGpuUsage[] }> {
  return api.get<{ envs: EnvGpuUsage[] }>('/ops/gpu/live')
}

export interface GpuHoursQuery {
  since?: string
  until?: string
  group_by?: string
  project_id?: number
  goal_id?: number
  env_id?: number
}

/** 运维：GPU·小时统计（按天 / 项目 / 目标 / 环境分组） */
export function getOpsGpuHours(query: GpuHoursQuery = {}): Promise<GpuHoursResult> {
  const q = new URLSearchParams()
  if (query.since) q.set('since', query.since)
  if (query.until) q.set('until', query.until)
  if (query.group_by) q.set('group_by', query.group_by)
  if (query.project_id !== undefined) q.set('project_id', String(query.project_id))
  if (query.goal_id !== undefined) q.set('goal_id', String(query.goal_id))
  if (query.env_id !== undefined) q.set('env_id', String(query.env_id))
  const qs = q.toString()
  return api.get<GpuHoursResult>(`/ops/gpu/hours${qs ? '?' + qs : ''}`)
}

/** 当前用户自己的 LLM token 用量与成本统计 */
export function getMeUsage(query: UsageQuery = {}): Promise<UsageAggregate> {
  return api.get<UsageAggregate>(`/me/usage${_usageQueryString(query)}`)
}

/** 列出各用户在个人 Agent 设置中配置的内网站点（只读，无凭据） */
export async function listOpsIntranetSites(): Promise<OpsIntranetSite[]> {
  const res = await api.get<OpsIntranetSiteListResult>('/ops/search-config/intranet-sites')
  if (Array.isArray(res)) return res as unknown as OpsIntranetSite[]
  return Array.isArray(res?.sites) ? res.sites : []
}