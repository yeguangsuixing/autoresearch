import type {
  ChatExportResult,
  ChatSummaryInfo,
  CompactResult,
  CoordinatorSession,
  CoordinatorSessionsResult,
  DraftChatExportResult,
  ExperimentAgentCancelResult,
  ExperimentAgentCompactResult,
  GoalDetail,
  GoalHypothesis,
  GoalHypothesesResponse,
  HypothesisStatus,
  LlmRequestsResult,
  MCPServer,
  MCPServerListResult,
  MCPTestResult,
  MCPTransport,
  PendingQuestionsResult,
  Project,
  ProjectContract,
  ProjectTestsCheck,
  ReportExportResult,
  Subagent,
  SubagentEventsResult,
  SubagentListResult,
  SubagentSettingsResult,
  TrainingEnv,
  TrainingEnvInput,
  TrainingEnvOverlayInstallResult,
  TrainingEnvOverlayResult,
  TrainingEnvTestResult,
  WebToolsStatus,
} from './types'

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

export async function request<T = any>(method: string, path: string, body?: any, opts: { auth?: boolean; signal?: AbortSignal } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const token = getToken()
  if (opts.auth !== false && token) headers.Authorization = `Bearer ${token}`
  const res = await fetch('/api/v1' + path, {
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
  const res = await fetch('/api/v1' + path, { method: 'POST', headers, body: JSON.stringify(body ?? {}), signal: opts.signal })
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
  const res = await fetch('/api/v1' + path, { method: 'GET', headers, signal: opts.signal })
  if (!res.ok) await throwStreamError(res)
  await consumeSSE(res, onEvent, opts.signal)
}

/* ---------- 手动压缩 API（协调者 / 研究总监） ---------- */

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

/** 手动压缩项目研究总监对话的较早上下文（仅项目属主） */
export function compactDirector(projectId: number): Promise<CompactResult> {
  return api.post<CompactResult>(`/projects/${projectId}/director-chat/compact`, {})
}

/* ---------- 停止当前对话回合 API（草稿 / 研究总监） ---------- */

/** 停止请求体：与后端协调者 stop 的 StopBody 保持一致（均带默认值，可只传 {}） */
export interface ChatStopPayload {
  reason_code?: string
  reason_label?: string
  note?: string
}

export interface ChatStopResult {
  ok: boolean
  active?: boolean
  stopped_subagents?: number
  [key: string]: any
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
 * 停止项目研究总监对话当前回合（预留约定）。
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

/* ---------- 对话导出 Markdown API（协调者 / 研究总监） ---------- */

/** 导出目标协调者对话为 Markdown（仅目标属主 / 有权限者） */
export function exportCoordinatorChat(goalId: number, sessionId?: number | null): Promise<ChatExportResult> {
  const q = sessionQuery(sessionId)
  return api.get<ChatExportResult>(`/goals/${goalId}/coordinator/export${q ? '?' + q : ''}`)
}

/** 导出项目研究总监对话为 Markdown（仅项目属主 / 有权限者） */
export function exportDirectorChat(projectId: number): Promise<ChatExportResult> {
  return api.get<ChatExportResult>(`/projects/${projectId}/director-chat/export`)
}

/* ---------- 对话滚动摘要查询 API（协调者 / 研究总监） ---------- */

/** 获取目标协调者对话当前的滚动压缩摘要 */
export function getCoordinatorSummary(goalId: number, sessionId?: number | null): Promise<ChatSummaryInfo> {
  const q = sessionQuery(sessionId)
  return api.get<ChatSummaryInfo>(`/goals/${goalId}/coordinator/summary${q ? '?' + q : ''}`)
}

/** 获取项目研究总监对话当前的滚动压缩摘要 */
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

/* ---------- 研究总监 LLM 请求记录 API ---------- */

/**
 * 查询项目研究总监（模型训练专家）对话的 LLM 请求记录。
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

/* ---------- 实验 Agent LLM 请求记录 API ---------- */

/**
 * 查询实验 Agent 的 LLM 请求记录。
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

/** 导出实验 Agent 执行记录为 Markdown（默认 markdown 格式） */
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

/** 撤回仍在排队中的实验 Agent 补充消息（下一次模型请求前发送的消息） */
export function cancelExperimentAgentMessage(expId: number, seq: number): Promise<ExperimentAgentCancelResult> {
  return api.post<ExperimentAgentCancelResult>(`/experiments/${expId}/agent-messages/${seq}/cancel`, {})
}

/** 请求手动压缩运行中实验 Agent 的上下文（下一轮模型请求前执行） */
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

/* ---------- 网络搜索工具状态（只读，由部署环境变量配置） ---------- */

/** 获取当前账号可见的网络搜索工具状态；旧后端无此接口时调用方应静默降级 */
export function getWebTools(): Promise<WebToolsStatus> {
  return api.get<WebToolsStatus>('/me/web-tools')
}