import type {
  DbCleanupResult,
  DbGrowth,
  DbStats,
  DbVacuumResult,
  EnvGpuUsage,
  GpuHoursResult,
  OpsIntranetSite,
  OpsIntranetSiteListResult,
  UsageAggregate,
} from '../types'
import { api } from '../core'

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

/* ---------- 数据库运维（/ops/database/*） ---------- */

/** 数据库空间组成：总体大小、每表行数/占用、业务域聚合（饼图/柱状图数据源） */
export function getDbStats(): Promise<DbStats> {
  return api.get<DbStats>('/ops/database/stats')
}

/** 核心大表按天的行数增长趋势（近 N 天） */
export function getDbGrowth(days = 14): Promise<DbGrowth> {
  return api.get<DbGrowth>(`/ops/database/growth?days=${days}`)
}

/** 按保留策略清理历史数据；dry_run=true 仅统计将删除数量 */
export function cleanupDatabase(days: number, dryRun = false): Promise<DbCleanupResult> {
  return api.post<DbCleanupResult>('/ops/database/cleanup', { days, dry_run: dryRun })
}

/** SQLite VACUUM 回收空闲页（执行前后文件大小对比） */
export function vacuumDatabase(): Promise<DbVacuumResult> {
  return api.post<DbVacuumResult>('/ops/database/vacuum', {})
}
