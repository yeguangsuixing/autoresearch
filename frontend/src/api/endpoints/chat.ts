import type { ChatAttachment, ChatExportResult, ChatSummaryInfo, CompactResult, CoordinatorSession, CoordinatorSessionsResult, CoordinatorSteerResult, DraftChatExportResult, ExperimentAgentCancelResult, ExperimentAgentCompactResult, ExperimentAgentSteerResult, GoalDetail, GoalHypothesesResponse, GoalHypothesis, HypothesisStatus, LlmRequestsResult, PendingQuestionsResult, ReportExportResult, Subagent, SubagentEventsResult, SubagentListResult, SubagentSettingsResult } from '../types'
import { ApiError, api, getToken, request, setToken } from '../core'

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
