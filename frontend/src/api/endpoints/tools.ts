import type { IntranetSite, IntranetSiteAuthType, IntranetSiteKind, IntranetSiteListResult, IntranetSiteTestResult, MCPServer, MCPServerListResult, MCPTestResult, MCPTransport, SearchConfig, SearchConfigTestResult, WebToolsStatus } from '../types'
import { api } from '../core'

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
