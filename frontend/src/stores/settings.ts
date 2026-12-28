import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '../api/client'
import type { AgentPreset, AgentTestResult } from '../api/types'

export interface AgentModelEntry {
  id: string
  model: string
  context_tokens: number | null
}
export interface AgentProviderConfig {
  id: string
  name: string
  preset_id?: string | null
  base_url: string
  has_api_key?: boolean
  api_key_masked?: string
  /** 跳过该平台 HTTPS 证书校验（信任自签名/内网证书） */
  skip_tls_verify?: boolean
  models: AgentModelEntry[]
}
export interface AgentModelPurposes {
  default_model_id?: string | null
  compact_model_id?: string | null
  fallback_model_ids?: string[]
}
export interface AgentModelRouting {
  routing_mode?: string
  routes?: Record<string, string | null>
}
export interface AgentConfigState {
  configured: boolean
  base_url: string
  model: string
  has_api_key: boolean
  api_key_masked: string
  system_prompt: string
  roles: string[]
  templates: string[]
  defaults: string[]
  shared_rule: string
  /** 模型上下文窗口（tokens），由用户在配置界面填写，未填写时为 null */
  context_tokens: number | null
  context_ready?: boolean
  usage_ready?: boolean
  compact_ratio?: number
  compact_keep_messages?: number
  temperature?: number
  max_output_tokens?: number
  timeout_seconds?: number
  sim_timeout_seconds?: number
  max_retries?: number
  /** 深度思考开关：default=模型默认，on=开启，off=关闭 */
  thinking_mode?: string
  /** 工具调用轮次上限（0 表示不限制） */
  max_tool_rounds?: number
  /** 摘要模型（可选）：用于上下文压缩与历史摘要，null 表示沿用主模型 */
  compact_model?: string | null
  /** 备用模型（可选）：逗号分隔，主模型重试耗尽后按顺序降级 */
  fallback_models?: string | null
  /** 多模型路由：single / by_role / cost_first */
  routing_mode?: string | null
  /** 按 Agent 角色配置的模型：{role: model}（旧兼容字段） */
  role_models?: Record<string, string> | null
  /** 多平台多模型：平台列表（Key 仅脱敏） */
  providers?: AgentProviderConfig[]
  /** 模型用途：默认/摘要/备用模型 ID */
  purposes?: AgentModelPurposes
  /** 多模型路由：模式 + 各场景模型 ID */
  routing?: AgentModelRouting
}

export interface AgentProviderPayload {
  id?: string
  name?: string
  preset_id?: string | null
  base_url: string
  api_key?: string
  skip_tls_verify?: boolean
  models: AgentModelEntry[]
}

export interface AgentConfigPayload {
  base_url: string
  model: string
  api_key?: string
  system_prompt: string
  context_tokens: number | null
  compact_ratio?: number
  compact_keep_messages?: number
  temperature?: number
  max_output_tokens?: number
  timeout_seconds?: number
  sim_timeout_seconds?: number
  max_retries?: number
  thinking_mode?: string
  max_tool_rounds?: number
  /** 摘要模型（可选）：null 表示沿用主模型 */
  compact_model?: string | null
  /** 备用模型（可选）：逗号分隔，空字符串表示清空 */
  fallback_models?: string | null
  /** 多模型路由：single / by_role / cost_first */
  routing_mode?: string
  /** 按 Agent 角色配置的模型：{role: model} */
  role_models?: Record<string, string>
  /** 多平台多模型 */
  providers?: AgentProviderPayload[]
  purposes?: AgentModelPurposes
  routing?: AgentModelRouting
}

export const useSettingsStore = defineStore('settings', () => {
  const data = ref<AgentConfigState | null>(null)
  const loaded = ref(false)
  const loading = ref(false)

  async function load(force = false) {
    if (loaded.value && !force) return data.value
    loading.value = true
    try {
      data.value = await api.get<AgentConfigState>('/me/agent-config')
      loaded.value = true
      return data.value
    } finally {
      loading.value = false
    }
  }

  async function saveConfig(payload: AgentConfigPayload) {
    const res = await api.put<AgentConfigState>('/me/agent-config', payload)
    data.value = res
    loaded.value = true
    return res
  }

  async function saveTemplate(role: number, content: string) {
    const res = await api.put<{ roles: string[]; templates: string[]; defaults: string[] }>('/me/prompts', { role, content })
    if (data.value) {
      data.value.templates = res.templates
      data.value.defaults = res.defaults
    }
    return res
  }

  async function resetRole(role: number) {
    const res = await api.post<{ roles: string[]; templates: string[]; defaults: string[] }>(`/me/prompts/${role}/reset`, {})
    if (data.value) {
      data.value.templates = res.templates
      data.value.defaults = res.defaults
    }
    return res
  }

  async function preview(role: number, template?: string, system_prompt?: string) {
    return api.post<{ preview: string }>('/me/prompts/preview', { role, template, system_prompt })
  }

  const presets = ref<AgentPreset[]>([])

  async function loadPresets() {
    if (presets.value.length) return presets.value
    const res = await api.get<{ presets: AgentPreset[] }>('/me/agent-presets')
    presets.value = res.presets || []
    return presets.value
  }

  async function testConfig(payload: { base_url?: string; model?: string; api_key?: string; thinking_mode?: string; provider_id?: string; skip_tls_verify?: boolean }) {
    return api.post<AgentTestResult>('/me/agent-config/test', payload)
  }

  function resetLocal() {
    data.value = null
    loaded.value = false
  }

  return { data, loaded, loading, load, saveConfig, saveTemplate, resetRole, preview, presets, loadPresets, testConfig, resetLocal }
})
