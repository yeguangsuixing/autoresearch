import type { ContextCalc, ContextPart, ContextUsage } from './platform'

/* ---------- 对话附件（POST /api/v1/uploads） ---------- */

/** 对话附件描述（服务端返回：url 为 `/api/v1/uploads/{id}`，下载 / 预览需登录鉴权） */
export interface ChatAttachment {
  id: number
  filename: string
  mime: string
  size: number
  url: string
  /** image（图片缩略图）/ text（文本 / 代码文件名 chip） */
  kind: 'image' | 'text' | string
}

/** 单条消息最多附件数 / 单个附件上限（与后端 MAX_ATTACHMENTS_PER_MESSAGE / upload_max_bytes 一致） */
export const MAX_CHAT_ATTACHMENTS = 8
export const MAX_CHAT_ATTACHMENT_BYTES = 10 * 1024 * 1024

/* ---------- 执行者 Agent 执行过程（GET /experiments/{id}/agent-trace） ---------- */

/** 执行者 Agent 执行事件类型 */
export type ExperimentAgentEventType =
  | 'user'
  | 'assistant'
  | 'reasoning'
  | 'tool_call'
  | 'tool_result'
  | 'compaction'
  | 'error'
  | 'status'
  | string

/** 执行者 Agent 执行过程单条事件 */
export interface ExperimentAgentEvent {
  seq: number
  type: ExperimentAgentEventType
  ts?: string
  /** user / assistant / reasoning / compaction / error / status 事件的文本内容 */
  content?: string
  /** tool_call / tool_result 的调用 id，用于成对合并 */
  call_id?: string
  /** 工具名：run_bash / list_files / read_file / search_files / write_file / edit_file 等 */
  name?: string
  args?: Record<string, any>
  /** tool_result 是否成功 */
  ok?: boolean
  /** tool_result 输出（可能较长） */
  output?: string
  /** user 事件："queued"（排队中，尚未注入）、"sent"（已发送）或 "cancelled"（排队期间已撤回） */
  status?: string
  /** user 事件的附件描述列表（旧数据缺省） */
  attachments?: ChatAttachment[] | null
  /** user 事件发送者：coordinator=协调者平台纠偏消息；旧数据或普通用户消息缺省为 user */
  sender?: string
  /** assistant 事件：插队打断后保留的部分正文标记为 true（被中止的那一轮） */
  partial?: boolean
  meta?: Record<string, any>
}

/** 执行者 Agent 上下文占用信息 */
export interface ExperimentAgentContext {
  total: number
  used: number
  percent: number
  /** 最近一轮思考的 token（输出侧展示，不计入 used / percent） */
  thinking_tokens?: number
  /** 输入预算（窗口 − 协议开销 − 输出预留） */
  budget?: number
  /** 计算方式说明；配置过小时后端不给，前端隐藏 */
  calc?: ContextCalc | null
  /** 配置过小导致预算不可用时的可读提示（空串表示正常） */
  error?: string
  compact_ratio?: number
  compact_trigger?: number
  compactions?: number
  /** 上下文预警（后端提供时优先使用；旧响应缺失时前端按 percent 推断） */
  warning?: boolean
  warning_level?: 'ok' | 'warn' | 'critical'
  warning_threshold?: number
  /** 上下文字段的分段占比（system / tools / context / summary / messages）；旧会话可能缺失 */
  parts?: ContextPart[]
}

/** 执行者 Agent 可用工具（GET /experiments/{id}/agent-trace 的 tools 项） */
export interface ExperimentAgentTool {
  name: string
  description?: string
  /** 工具参数 JSON Schema；后端可能缺省 */
  parameters?: Record<string, any>
}

/** 执行者 Agent 运行参数（字段都可能缺省） */
export interface ExperimentAgentParams {
  temperature?: number
  max_output_tokens?: number
  max_tool_rounds?: number
  context_tokens?: number
  compact_ratio?: number
}

/** 执行者 Agent 运行环境与轮次统计（字段都可能缺省） */
export interface ExperimentAgentRuntime {
  mode?: 'remote' | 'unbound' | 'local' | string
  env?: string
  workspace?: string
  source?: string
  test_env?: string
  rounds?: number
  tool_calls?: number
  duration_ms?: number
}

/** 执行者 Agent 任务书快照分段（后端 parse_prompt_snapshot 输出） */
export interface ExperimentAgentPromptSection {
  /** system / role / context；无法分段时为 raw */
  key: string
  label: string
  note: string
  text: string
  /** 仅 context 段：JSON 解析成功时后端附带的冻结上下文 */
  context?: Record<string, any> | null
}

/** 执行者 Agent 执行过程 trace */
export interface ExperimentAgentTrace {
  experiment_id: number
  serial: number
  status: 'none' | 'running' | 'done' | 'error' | string
  /** true 表示 Agent 正在运行、可接收消息 */
  active: boolean
  model?: string
  started_at?: string | null
  finished_at?: string | null
  summary?: string
  error?: string
  /** 完整 system prompt 原文（后端新增，可能缺省） */
  system_prompt?: string
  /** 首轮 user 消息原文（后端新增，可能缺省） */
  user_prompt?: string
  /** 派发时固化的任务书 Prompt 快照原文（旧实验为空串） */
  prompt_snapshot?: string
  /** 任务书按结构分段后的内容（旧实验为空数组） */
  prompt_sections?: ExperimentAgentPromptSection[]
  /** 可用工具清单（后端新增，可能缺省） */
  tools?: ExperimentAgentTool[]
  /** 工具清单来源：session=该实验会话记录；current=会话未记录时回退到当前可用工具 */
  tools_source?: 'session' | 'current' | string
  /** 运行参数（后端新增，可能为 null） */
  params?: ExperimentAgentParams | null
  /** 运行环境与轮次统计（后端新增，可能为 null） */
  runtime?: ExperimentAgentRuntime | null
  context?: ExperimentAgentContext | null
  events: ExperimentAgentEvent[]
}

/** POST /experiments/{id}/agent-messages 响应 */
export interface ExperimentAgentMessageResult {
  ok: boolean
  queued?: boolean
  seq?: number
}

/** POST /experiments/{id}/agent-messages/steer 响应（运行中插队：中止当前生成并立即开始新一轮） */
export interface ExperimentAgentSteerResult {
  ok: boolean
  steered: boolean
  seq: number
  queued?: boolean
}

/** POST /experiments/{id}/agent-messages/{seq}/cancel 响应 */
export interface ExperimentAgentCancelResult {
  ok: boolean
  seq: number
  status: string
}

/** POST /experiments/{id}/agent-compact 响应 */
export interface ExperimentAgentCompactResult {
  ok: boolean
  queued: boolean
  seq: number
}

/* ---------- 目标协调者对话（GET /goals/{id}/coordinator/messages） ---------- */

/** 协调者对话中的单条平台事件（该目标最近的平台事件记录） */
export interface CoordinatorNotice {
  id: number
  text: string
  /** 排队中 / 处理中 / 已回复 / 已合并 / 仅记录 / 未完成 */
  state: string
  created_at: string
}

/** 助手消息按真实发生顺序排列的片段（思考 / 正文 / 工具调用） */
export interface ChatSegment {
  type: 'reasoning' | 'text' | 'tool'
  text?: string
  created_at?: string | null
  /** type === 'tool' 时： */
  id?: string
  name?: string
  ok?: boolean
  summary?: string
  purpose?: string
  args?: any
  output?: string
}

export interface ChatMessage {
  created_at?: string | null
  id: number | null
  role: string
  content: string
  reasoning?: string
  tools: { name: string; ok: boolean; summary: string; purpose?: string; args?: any; output?: string; created_at?: string | null }[]
  /** 历史助手消息的有序片段；有值时按片段顺序渲染 */
  segments?: ChatSegment[] | null
  pending?: boolean
  queued?: boolean
  /** 后端落库状态：queued / running / sent（缺省时沿用 queued/pending） */
  status?: string | null
  /** 用户消息的附件描述列表（图片缩略图 / 文本文件名 chip） */
  attachments?: ChatAttachment[] | null
  /** 助手消息被插队打断（后续轮次的 assistant 消息标记，旧数据缺省） */
  steered?: boolean
  /** 助手消息未输出完整即结束（被插队打断：partial 正文保留） */
  partial?: boolean
  /** 后端附加元信息（如 meta.steered = true 标记被插队打断的轮次） */
  meta?: Record<string, any> | null
}

/** POST /goals/{id}/coordinator/messages/steer 响应（运行中插队：中止当前生成并立即开始新一轮） */
export interface CoordinatorSteerResult {
  ok: boolean
  steered: boolean
  active: boolean
  /** 新写入（queued 状态）的用户消息 id */
  message_id: number
  session_id: number
  queued?: boolean
}

/** 项目筹备草稿中的单条对话消息（GET /projects/chat-drafts/{id}） */
export interface ChatDraftMessage {
  role: string
  content?: string
  reasoning?: string
  created_at?: string | null
  tool_calls?: any[]
  segments?: ChatSegment[] | null
  ui?: any
  name?: string
  /** 后端落库状态：queued / running / sent（缺省时沿用 queued/pending） */
  status?: string | null
  /** 用户消息的附件描述列表（图片缩略图 / 文本文件名 chip） */
  attachments?: ChatAttachment[] | null
  [key: string]: any
}

/** GET /goals/{id}/coordinator/messages 响应 */
/** 协调者对话的压缩情况（与模型实际收到的历史同口径） */
export interface ChatCompression {
  compacted: boolean
  dropped_messages: number
  kept_messages: number
  summary_tokens: number
  total_messages: number
  summary?: string | null
  /** 后端补充的压缩模式与摘要来源（旧响应可能缺省） */
  mode?: string | null
  summary_source?: string | null
  [key: string]: any
}

/** POST /goals/{id}/coordinator/compact 与 /projects/{id}/director-chat/compact 响应 */
export interface CompactResult {
  compression: ChatCompression
}

/** GET /goals/{id}/coordinator/export 与 /projects/{id}/director-chat/export 响应 */
export interface ChatExportResult {
  filename: string
  content: string
  format?: string
  message_count?: number
}

/** GET /experiments/{exp_id}/report/export 响应 */
export interface ReportExportResult {
  filename: string
  content: string
  format: string
  section_count: number
}

/** GET /projects/chat-drafts/{draft_id}/export 响应 */
export interface DraftChatExportResult {
  filename: string
  content: string
  format: string
  message_count: number
}

/** GET /goals/{id}/coordinator/summary 与 /projects/{id}/director-chat/summary 响应（当前滚动压缩摘要） */
export interface ChatSummaryInfo {
  has_summary: boolean
  summary: string
  covered_id: number | null
  model: string
  updated_at: string | null
  summary_tokens: number
}

export interface CoordinatorHistory {
  messages?: ChatMessage[] | null
  generating?: boolean
  system_prompt?: string | null
  available_tools?: { name: string; description?: string | null }[] | null
  /** 该目标最近平台事件（旧响应可能缺省） */
  notices?: CoordinatorNotice[] | null
  /** 排队中的平台事件数 */
  notice_pending?: number
  /** 处理中的平台事件数 */
  notice_processing?: number
  /** 目标所有者是否配置了可用 Agent 模型（缺省视为未知，不显示缺配置提示） */
  agent_ready?: boolean
  /** 上下文占用（仅属主且 Agent 可用时返回） */
  context?: ContextUsage | null
  /** 压缩情况（仅属主且 Agent 可用时返回） */
  compression?: ChatCompression | null
  /** 协调者调用 ask_user 后的待回答问题（{id, questions, purpose, created_at, status}）；刷新后据此恢复弹窗 */
  pending_question?: CoordinatorPendingQuestion | null
  /** 提问状态（新后端）：pending 为当前待答，last_expired 为最近一次过期（pending 为空时才用于提示） */
  question_state?: CoordinatorQuestionState | null
}

/** 协调者提问中单个问题 */
export interface CoordinatorQuestionItem {
  id?: string
  question: string
  options?: { label: string; description?: string }[]
}

/** 待回答问题（pending_question / question_state.pending，SSE question 事件与 done.pending_question 同构） */
export interface CoordinatorPendingQuestion {
  id?: string
  questions: CoordinatorQuestionItem[]
  purpose?: string
  created_at?: string
  status?: string
}

/** 已过期提问（question_state.last_expired）：reason 为 answered/new_event/user_message/replaced/terminal/timeout */
export interface CoordinatorExpiredQuestion {
  id?: string
  questions: CoordinatorQuestionItem[]
  purpose?: string
  expired_at?: string
  reason?: string
  status?: string
}

/** GET /goals/{id}/coordinator/messages 的 question_state */
export interface CoordinatorQuestionState {
  pending?: CoordinatorPendingQuestion | null
  last_expired?: CoordinatorExpiredQuestion | null
  answered?: boolean
}

/** 协调者对话的单个会话（GET /goals/{id}/coordinator/sessions） */
export interface CoordinatorSession {
  id: number
  title: string
  is_default: boolean
  created_at: string
  updated_at: string
  message_count: number
  last_message_at: string | null
  last_message_preview: string
  generating: boolean
}

/** GET /goals/{id}/coordinator/sessions 响应 */
export interface CoordinatorSessionsResult {
  sessions: CoordinatorSession[]
  /** 各会话是否有正在进行的生成（键为会话 id 字符串） */
  active?: Record<string, boolean>
}

/* ---------- 模型训练专家战略（按目标，GET /projects/{project_id}/strategy?goal_id=） ---------- */

export interface StrategyIdea {
  title: string
  direction: string
  kind?: number | null
  change: string
  hypothesis?: string
  rationale?: string
  risk?: string
}

export interface StrategyGoal {
  goal_id: number
  assessment: string
  focus: string
  ideas: StrategyIdea[]
  avoid: string[]
  next_steps: string[]
}

export interface ProjectStrategy {
  id: number
  project_id: number
  goal_id?: number | null
  version: number
  status: string
  provider: string
  model: string
  summary: string
  diagnosis: string
  /** @deprecated 历史兼容：旧版本战略可能仍带 hypotheses 自由文本；新版本不再写入，假设以假设账本为准 */
  hypotheses?: string[]
  goals: StrategyGoal[]
  next_steps: string[]
  error: string
  latency_ms: number
  created_at: string
}

export interface StrategyJobStatus {
  running: boolean
  already?: boolean
  started_at?: number | null
  elapsed_seconds: number
  error: string
  finished?: boolean
}

export interface StrategyStagnation {
  streak: number
  threshold: number
  stagnant: boolean
}

export interface ProjectStrategyOverview {
  goal_id?: number | null
  latest: ProjectStrategy | null
  last_run: ProjectStrategy | null
  history: ProjectStrategy[]
  job: StrategyJobStatus
  stagnation?: Record<string, StrategyStagnation>
}

/* ---------- 协调者子 Agent（GET /goals/{goal_id}/subagents） ---------- */

/** 子 Agent 运行模式：wait=等待结果返回；background=后台运行 */
export type SubagentMode = 'wait' | 'background'

/** 子 Agent 状态：运行中 / 已中断 / 已完成 / 失败 / 已停止 */
export type SubagentStatus = 'running' | 'interrupted' | 'done' | 'failed' | 'stopped'

export interface Subagent {
  id: number
  goal_id: number
  title: string
  objective: string
  mode: SubagentMode | string
  /** 是否由协调者授权写权限（true=可写，false=只读研究助手） */
  writable?: boolean
  status: SubagentStatus | string
  summary: string
  error: string
  created_at: string
  started_at?: string | null
  finished_at?: string | null
  updated_at?: string | null
  events_count?: number
  last_event_at?: string | null
  /** 可用工具清单（后端新契约；旧后端缺省时隐藏工具区块） */
  tools?: SubagentToolInfo[] | null
  /** 上下文结构（后端新契约；旧后端缺省时隐藏上下文结构区块） */
  context?: SubagentContextStructure | null
}

/** 子 Agent 可用工具条目 */
export interface SubagentToolInfo {
  name: string
  description?: string | null
}

/** 子 Agent 上下文结构 */
export interface SubagentContextStructure {
  tokens?: number
  system_tokens?: number
  tools_tokens?: number
  context_tokens?: number
  history_tokens?: number
  limit?: number
  percent?: number
  messages?: number | SubagentContextMessage[]
  included_messages?: number
  dropped_messages?: number
  truncated?: boolean
  parts?: { key?: string; label?: string; tokens?: number; percent?: number }[]
  message_list?: SubagentContextMessage[]
  [key: string]: any
}

export interface SubagentContextMessage {
  role?: string
  kind?: string
  label?: string
  tokens?: number
  preview?: string
}

/** 子 Agent 事件类型（data 为对应 JSON，解析时兼容常见键名） */
export type SubagentEventType = 'user' | 'reasoning' | 'text' | 'tool_call' | 'tool_result' | 'status' | 'error'

export interface SubagentEvent {
  seq: number
  type: SubagentEventType | string
  data: Record<string, any> | any
  created_at?: string | null
}

/** GET /goals/{goal_id}/subagents 响应（按创建倒序） */
export interface SubagentListResult {
  items: Subagent[]
}

/** GET /goals/{goal_id}/subagents/{subagent_id}/events 响应 */
export interface SubagentEventsResult {
  items: SubagentEvent[]
  status: SubagentStatus | string
  summary: string
}

/** PUT /goals/{goal_id}/subagent-settings 请求 / 响应 */
export interface SubagentSettings {
  max_parallel: number | null
}

export interface SubagentSettingsResult {
  max_parallel: number
}

/* ---------- 待回答问题全局提醒（GET /pending-questions） ---------- */

/** 待回答的单个问题（来自 Question Tool 等） */
export interface PendingQuestion {
  text: string
  options?: string[]
  purpose?: string | null
}

/** 待回答问题条目：草稿或目标 */
export interface PendingQuestionItem {
  kind: 'draft' | 'goal'
  target_id: number
  title: string
  questions: PendingQuestion[]
  /** 草稿 ask_user 的 question_id（回答时回传，目标协调者为空串） */
  question_id?: string
  purpose?: string | null
  created_at: string | null
  status_label?: string
}

/** GET /pending-questions 响应（items 可能被截断，total 为真实总数） */
export interface PendingQuestionsResult {
  items: PendingQuestionItem[]
  total: number
}

/* ---------- 协调者 LLM 请求记录（GET /goals/{id}/coordinator/llm-requests） ---------- */

/** Prompt 分段来源：system_prompt / context / tools / history / user / compaction */
export interface LlmPromptSegment {
  key: string
  label: string
  source?: string
  message_index?: number | null
  text: string
  empty: boolean
  note?: string
}

/** 单次 LLM 请求记录（含请求头/请求体/Prompt 分段/响应/错误与重试序号） */
export interface LlmRequestLog {
  id: number
  kind: string
  message_id: number | null
  turn_id: number | null
  round_no: number
  attempt_no: number
  status: 'running' | 'success' | 'error' | string
  model: string
  provider: string
  base_url: string
  request_url: string
  request_headers: Record<string, string> | null
  request_body: any
  prompt_segments: LlmPromptSegment[] | null
  response_body: any
  error: string
  duration_ms: number
  created_at: string
}

/** GET /goals/{id}/coordinator/llm-requests 响应 */
export interface LlmRequestsResult {
  requests: LlmRequestLog[]
  turn_id?: number | null
  message_id?: number | null
  active?: boolean
}

/** MCP 传输方式：http = Streamable HTTP，sse = 旧版 SSE，stdio = 本地命令子进程 */
export type MCPTransport = 'http' | 'sse' | 'stdio'

/**
 * 个人 MCP 服务器（凭据只保存不返回）。
 * http / sse 使用 url + header_names；stdio 使用 command + args + env_names。
 * 旧数据可能缺少 args / env_names / command，均为可空。
 */
export interface MCPServer {
  id: number | string
  name: string
  transport: MCPTransport
  /** http / sse 端点；stdio 为空串 */
  url: string
  /** stdio 可执行文件名或路径；http / sse 为空 */
  command?: string | null
  /** stdio 启动参数；http / sse 为空或 null */
  args?: string[] | null
  enabled: boolean
  timeout_seconds: number
  /** 已保存的请求头名称（不含值），仅 http / sse */
  header_names: string[]
  /** 已保存的环境变量名称（不含值），仅 stdio；旧数据可能缺失 */
  env_names?: string[]
  created_at?: string | null
}

/** MCP 工具预览（测试连接返回） */
export interface MCPToolPreview {
  name: string
  description?: string | null
}

/** MCP 测试连接 / 保存前探测结果 */
export interface MCPTestResult {
  ok: boolean
  message: string
  tools: MCPToolPreview[]
}

/** GET /me/mcp-servers 响应（兼容直接返回数组） */
export type MCPServerListResult = { servers?: MCPServer[] } | MCPServer[]

/** 内网站点类型：mediawiki = MediaWiki API；web = 普通网页搜索页 */
export type IntranetSiteKind = 'mediawiki' | 'web'

/** 内网站点鉴权类型：none = 无需鉴权 / header = Header Token / cookie = Cookie / basic = 账号密码 */
export type IntranetSiteAuthType = 'none' | 'header' | 'cookie' | 'basic'

/**
 * 个人内网站点（内网 Wiki / 网页搜索源；凭据只保存不返回）。
 * header_names 仅包含已保存的凭据名称（不含值），具体名称由 auth_type 决定：
 * header -> Authorization；cookie -> Cookie；basic -> user / password；none -> 空数组。
 */
export interface IntranetSite {
  id: number | string
  name: string
  base_url: string
  kind: IntranetSiteKind
  auth_type: IntranetSiteAuthType
  /** 已保存的凭据名称（不含值） */
  header_names: string[]
  enabled?: boolean
  created_at?: string | null
}

/** GET /me/web-tools 返回的内网站点摘要 */
export interface IntranetSiteSummary {
  id: number | string
  name: string
  base_url: string
  kind?: IntranetSiteKind | string
  auth_type?: IntranetSiteAuthType | string
}

/** GET /me/intranet-sites 响应（兼容直接返回数组） */
export type IntranetSiteListResult = { sites?: IntranetSite[] } | IntranetSite[]

/** 内网站点测试连接 / 保存前探测结果 */
export interface IntranetSiteTestResult {
  ok: boolean
  message: string
}

/** 网络搜索工具状态（GET /me/web-tools，由部署环境变量配置，前端只读） */
export interface WebToolsStatus {
  enabled: boolean
  /** 搜索引擎：searxng / tavily / brave；未配置时为空串 */
  provider: string
  /** 已注入 Agent 的工具名，如 web_search / web_fetch（配置内网站点后可能出现 intranet_search） */
  tools: string[]
  /** 未启用时的说明文案 */
  message?: string
  /** 当前账号已配置的内网站点摘要（旧后端无此字段） */
  intranet_sites?: IntranetSiteSummary[]
}

/** 研究假设状态：待验证 / 验证中 / 已证实 / 已证伪 / 暂不确定 / 已放弃 */
export type HypothesisStatus = 'open' | 'testing' | 'supported' | 'refuted' | 'inconclusive' | 'dropped'

/** 假设的预测条件：指标 op 阈值 @ 测试集 */
export interface HypothesisPrediction {
  metric: string
  op: string
  target: number | string
  test_set: string
}

/** 实验自动判定结果：达标（符合预测）/ 未达预测 / 无法判定 */
export type HypothesisVerdict = 'predicted_met' | 'predicted_not_met' | 'inconclusive'

/** 实验自动判定的指标明细（二期字段，旧数据可能缺失） */
export interface HypothesisVerdictMetrics {
  predicted_metric?: string | null
  predicted_op?: string | null
  predicted_target?: number | string | null
  test_set?: string | null
  actual?: number | null
  control_actual?: number | null
  delta?: number | null
  repeats?: number | null
  verdict?: HypothesisVerdict | null
}

/** 假设关联实验的引用（serial 为实验序号，relation 为关联方式） */
export interface HypothesisExperimentRef {
  serial: number
  relation: 'tests' | 'control' | 'ablation'
  /** 二期：该实验的自动判定结果；旧数据可能缺失或为 null */
  verdict?: HypothesisVerdict | null
  /** 二期：自动判定依据说明 */
  verdict_note?: string
  /** 二期：自动判定指标明细 */
  verdict_metrics?: HypothesisVerdictMetrics | null
}

/** 自动证据推荐的结论枚举 */
export type HypothesisEvidenceRecommendation = 'supported' | 'refuted' | 'inconclusive' | 'needs_more_data'

/** 假设自动证据汇总（二期字段，旧数据可能缺失） */
export interface HypothesisEvidence {
  repeats: number
  has_control: boolean
  met_count: number
  not_met_count: number
  recommended: HypothesisEvidenceRecommendation
}

/** 研究假设账本条目 DTO */
export interface GoalHypothesis {
  id: number
  code: string
  statement: string
  rationale: string
  predicted: HypothesisPrediction | null
  status: HypothesisStatus
  conclusion: string
  concluded_by: string
  concluded_at: string
  experiments: HypothesisExperimentRef[]
  /** 二期：自动证据汇总；旧数据/一期后端可能缺失 */
  evidence?: HypothesisEvidence
  /** 二期：人工裁断证据不足时的提示（可能为空） */
  evidence_warning?: string
  created_at: string
  updated_at: string
}

/** GET /goals/{goal_id}/hypotheses 的按状态计数汇总 */
export interface HypothesisCounts {
  total: number
  open: number
  testing: number
  supported: number
  refuted: number
  inconclusive: number
  dropped: number
}

/** GET /goals/{goal_id}/hypotheses 响应 */
export interface GoalHypothesesResponse {
  hypotheses: GoalHypothesis[]
  counts: HypothesisCounts
}
