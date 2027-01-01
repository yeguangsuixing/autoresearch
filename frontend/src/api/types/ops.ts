/* ---------- 运维平台（后台活动审计 / 运维概览 / 操作审计） ---------- */

export interface OpsCategory {
  key: string
  label: string
}

export interface OpsStatus {
  key: string
  label: string
}

export interface OpsEventItem {
  id: number
  firm_id: number
  project_id: number | null
  goal_id: number | null
  project_name: string
  goal_name: string
  category: string
  category_label: string
  action: string
  actor: string
  actor_label: string
  status: string
  status_label: string
  summary: string
  detail: Record<string, any> | any
  created_at: string
}

export interface OpsEventList {
  items: OpsEventItem[]
  total: number
  limit: number
  offset: number
  categories: OpsCategory[]
  statuses: OpsStatus[]
}

export interface OpsCategoryCount extends OpsCategory {
  count_24h: number
  error_count_24h: number
}

export interface OpsBackgroundJob {
  kind: string
  project_id?: number | null
  goal_id?: number | null
  running?: boolean
  elapsed_seconds?: number
  [key: string]: any
}

export interface OpsServerInfo {
  started_at: string
  uptime_seconds: number
  generated_at: string
  tick_seconds: number
  sim_autostart: boolean
}

export interface OpsOverviewCounts {
  running_experiments: number
  active_goals: number
  running_breeding: number
  events_24h: number
  errors_24h: number
  ok_24h: number
  info_24h: number
}

export interface OpsOverview {
  counts: OpsOverviewCounts
  categories: OpsCategoryCount[]
  recent_errors: OpsEventItem[]
  recent_events: OpsEventItem[]
  server: OpsServerInfo
  background_jobs: OpsBackgroundJob[]
  statuses: OpsStatus[]
  actors: Record<string, string>
}

export interface AdminAuditLog {
  id: number
  action: string
  detail: any
  created_at: string
}

/* ---------- 运维平台：网络搜索系统配置（/ops/search-config，管理员） ---------- */

/** 配置来源：system = 运维平台系统设置；env = 环境变量；none = 未配置 */
export type SearchConfigSource = 'system' | 'env' | 'none'

/** 各配置项的实际来源（系统设置优先于环境变量） */
export interface SearchConfigSourceMap {
  provider: SearchConfigSource | string
  base_url: SearchConfigSource | string
  api_key: SearchConfigSource | string
  allow_private: SearchConfigSource | string
}

/** GET / PUT / DELETE /ops/search-config 响应（不含 api_key 明文） */
export interface SearchConfig {
  /** 搜索引擎：''（不启用）/ searxng / tavily / brave */
  provider: '' | 'searxng' | 'tavily' | 'brave' | string
  base_url: string
  timeout_seconds: number
  allow_private: boolean
  /** 系统设置（或环境变量）中是否已保存 API Key；明文永不返回 */
  api_key_set: boolean
  enabled: boolean
  /** 当前生效并会注入 Agent 的工具名，如 web_search / web_fetch / intranet_search */
  tools: string[]
  source: SearchConfigSourceMap
  /** 各用户已配置的内网站点数量 */
  intranet_sites_count: number
  message?: string
}

/** 测试搜索返回的样例条目（最多展示前 3 条） */
export interface SearchConfigTestSample {
  title: string
  url: string
}

/** POST /ops/search-config/test 响应 */
export interface SearchConfigTestResult {
  ok: boolean
  message: string
  sample?: SearchConfigTestSample[]
}

/** GET /ops/search-config/intranet-sites 条目（只读，运维查看，不含任何凭据） */
export interface OpsIntranetSite {
  id: number | string
  name: string
  base_url: string
  kind: 'mediawiki' | 'web' | string
  auth_type: 'none' | 'header' | 'cookie' | 'basic' | string
  /** 后端给出的鉴权摘要（只含类型与凭据名称，不含值） */
  auth_summary: string
  enabled: boolean
  owner_name: string
  owner_email: string
  created_at?: string | null
}

/** GET /ops/search-config/intranet-sites 响应 */
export interface OpsIntranetSiteListResult {
  sites: OpsIntranetSite[]
}

/* ---------- LLM token 用量与成本（GET /ops/usage、GET /me/usage） ---------- */

export interface UsageTotals {
  requests: number
  prompt_tokens: number
  completion_tokens: number
  reasoning_tokens: number
  total_tokens: number
  input_cost: number
  output_cost: number
  total_cost: number
  estimated_requests: number
}

export interface UsageGroup extends UsageTotals {
  time_bucket?: string
  model?: string
  provider?: string
  user_id?: number | null
  scope_type?: string | null
  scope_id?: number | null
  kind?: string | null
  tool_name?: string | null
  goal_id?: number | null
  project_id?: number | null
  status?: string | null
  [key: string]: any
}

export interface UsageAggregate {
  pricing_version: string
  totals: UsageTotals
  groups: UsageGroup[]
}

/* ---------- 顶栏通知中心（GET /notifications） ---------- */

/** 通知严重度：info 蓝 / warning 橙 / critical 红 */
export type NotificationSeverity = 'info' | 'warning' | 'critical'

/** 通知目标类型；link_path 缺失时用于推导站内跳转路径 */
export type NotificationTargetType = 'project' | 'goal' | 'experiment' | 'chat' | 'system'

export type NotificationState = 'unread' | 'read' | 'dismissed'

/** 当前用户的一条站内通知 */
export interface UserNotification {
  id: number
  /** dispatch_failed / experiment_failed / question / restart_resumed ... */
  kind: string
  severity: NotificationSeverity
  title: string
  body: string
  target_type: NotificationTargetType
  target_id: number | null
  /** 站内路径，可直接 router.push */
  link_path: string
  state: NotificationState
  /** 'YYYY-MM-DD HH:mm:ss' */
  created_at: string
  read_at?: string | null
}

/** GET /notifications 响应；unread 为当前用户未读总数 */
export interface NotificationListResult {
  items: UserNotification[]
  unread: number
}

/** GET /notifications/unread-count 响应 */
export interface NotificationUnreadResult {
  unread: number
}

/** POST /notifications/read 响应 */
export interface NotificationReadResult {
  updated: number
}

/** POST /notifications/{id}/dismiss 响应 */
export interface NotificationDismissResult {
  ok: boolean
}

/* ---------- Webhook status & test (GET/POST /notify-webhook/*) ---------- */

/** GET /notify-webhook/status */
export interface NotifyWebhookStatus {
  enabled: boolean
  /** info / warning / critical */
  min_severity: NotificationSeverity | string
  /** host of the configured URL (no path or query) */
  url_host: string
  /** http / https */
  transport: string
  /** 'YYYY-MM-DD HH:mm:ss'; null when nothing has been sent successfully */
  last_sent_at: string | null
}

/** POST /notify-webhook/test */
export interface NotifyWebhookTestResult {
  ok: boolean
  enabled: boolean
  sent: number
  error: string
}

/* ---------- Database status (GET /system/database) ---------- */

/** GET /system/database；需登录 */
export interface SystemDatabaseInfo {
  /** postgresql / sqlite */
  dialect: string
  /** SQLAlchemy 驱动名，如 psycopg、sqlite3 */
  driver: string
  /** 如 'PostgreSQL 18.0'；服务端读取失败时为 null */
  version: string | null
  /** 当前连接的库名，如 orbit */
  database: string
}

/* ---------- 数据库运维（/ops/database/*） ---------- */

export interface DbTableStat {
  table: string
  rows: number
  bytes: number
  pages: number
  group: string
}

export interface DbTableGroup {
  group: string
  bytes: number
  rows: number
  tables: number
}

export interface DbStats {
  dialect: string
  database: string | null
  file_size: number | null
  file_size_mb: number | null
  table_count: number
  index_bytes: number
  tables: DbTableStat[]
  groups: DbTableGroup[]
  total_table_bytes: number
}

export interface DbGrowth {
  days: number
  series: Record<string, Record<string, number>>
}

export interface DbCleanupResult {
  dry_run: boolean
  days: number
  results: Record<string, number>
  note: string
}

export interface DbVacuumResult {
  ok: boolean
  before_mb: number | null
  after_mb: number | null
  freed_mb: number | null
}
