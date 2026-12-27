import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => {
  const { apiClientMock } = await import('./helpers/mockApiClient')
  const mock = apiClientMock()
  const api = mock.api
  // 端点函数转发到 mock.api.get/post/...，保留对 api 调用参数的断言；其余导出由公共工厂补齐
  return {
    ...mock,
    api,
    getWebTools: () => api.get('/me/web-tools'),
    getMeUsage: (q: any) => api.get('/me/usage' + (q ? '?' + new URLSearchParams(Object.entries(q).filter(([, v]) => v != null && v !== '').map(([k, v]) => [k, String(v)])).toString() : '')),
    getOpsUsage: (q: any) => api.get('/ops/usage' + (q ? '?' + new URLSearchParams(Object.entries(q).filter(([, v]) => v != null && v !== '').map(([k, v]) => [k, String(v)])).toString() : '')),
    listIntranetSites: () => api.get('/me/intranet-sites'),
    createIntranetSite: (payload: any) => api.post('/me/intranet-sites', payload),
    updateIntranetSite: (id: any, payload: any) => api.put(`/me/intranet-sites/${id}`, payload),
    deleteIntranetSite: (id: any) => api.del(`/me/intranet-sites/${id}`),
    testIntranetSite: (id: any) => api.post(`/me/intranet-sites/${id}/test`, {}),
    probeIntranetSite: (payload: any) => api.post('/me/intranet-sites/probe', payload),
  }
})
vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { api } from '../src/api/client'
import AgentSettings from '../src/components/AgentSettings.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog' }, slots.default ? slots.default() : []) : null
  },
})

function state(overrides: Record<string, any> = {}) {
  return {
    configured: true,
    base_url: 'https://api.example.invalid/v1',
    model: 'orbit-demo',
    has_api_key: true,
    api_key_masked: '****1234',
    system_prompt: '规则',
    roles: [],
    templates: ['', '', '', '', ''],
    defaults: ['', '', '', '', ''],
    shared_rule: '规则',
    context_tokens: 32000,
    context_ready: true,
    usage_ready: true,
    temperature: 0.4,
    max_output_tokens: 1600,
    timeout_seconds: 180,
    sim_timeout_seconds: 120,
    max_retries: 1,
    compact_ratio: 0.8,
    compact_keep_messages: 8,
    thinking_mode: 'default',
    max_tool_rounds: 0,
    ...overrides,
  }
}

async function mountReady(config = state()) {
  vi.mocked(api.get).mockImplementation((async (url: string) => {
    if (url === '/me/agent-presets') return { presets: [] }
    return config
  }) as any)
  const wrapper = mount(AgentSettings, {
    props: { modelValue: false },
    global: { plugins: [createPinia()], stubs: { 'el-dialog': ElDialogStub } },
  })
  await wrapper.setProps({ modelValue: true })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.put).mockResolvedValue(state({ sim_timeout_seconds: 90 }) as any)
})

describe('AgentSettings 后台调度超时', () => {
  it('回填后端返回的 sim_timeout_seconds', async () => {
    const wrapper = await mountReady()
    const input = wrapper.find('[data-testid="opt-sim-timeout"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLInputElement).value).toBe('120')
    expect(input.attributes('min')).toBe('5')
    expect(input.attributes('max')).toBe('600')
  })

  it('未配置时回填平台默认 20 秒', async () => {
    const wrapper = await mountReady(state({ sim_timeout_seconds: undefined }))
    const input = wrapper.find('[data-testid="opt-sim-timeout"]')
    expect((input.element as HTMLInputElement).value).toBe('20')
  })

  it('保存时把 sim_timeout_seconds 写入 payload', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-sim-timeout"]').setValue('90')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ sim_timeout_seconds: 90 }))
    expect(wrapper.emitted('saved')).toBeTruthy()
  })

  it('超出 5–600 时阻止保存并提示', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-sim-timeout"]').setValue('700')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('后台调度超时需在 5–600 秒之间')
  })
})

describe('AgentSettings 摘要模型', () => {
  it('输入框带说明、placeholder 与 200 字符上限', async () => {
    const wrapper = await mountReady()
    const input = wrapper.find('[data-testid="opt-compact-model"]')
    expect(input.exists()).toBe(true)
    expect(input.attributes('placeholder')).toBe('留空沿用主模型')
    expect(input.attributes('maxlength')).toBe('200')
    expect(wrapper.text()).toContain('用于上下文压缩与历史摘要，留空则沿用主模型')
  })

  it('加载时回填后端返回的 compact_model', async () => {
    const wrapper = await mountReady(state({ compact_model: 'qwen-plus-lite' }))
    const input = wrapper.find('[data-testid="opt-compact-model"]')
    expect((input.element as HTMLInputElement).value).toBe('qwen-plus-lite')
  })

  it('compact_model 为 null 时回填空串', async () => {
    const wrapper = await mountReady(state({ compact_model: null }))
    const input = wrapper.find('[data-testid="opt-compact-model"]')
    expect((input.element as HTMLInputElement).value).toBe('')
  })

  it('compact_model 缺失时回填空串', async () => {
    const cfg = state()
    delete (cfg as any).compact_model
    const wrapper = await mountReady(cfg)
    const input = wrapper.find('[data-testid="opt-compact-model"]')
    expect((input.element as HTMLInputElement).value).toBe('')
  })

  it('保存空值（含纯空白）时发送 null', async () => {
    const wrapper = await mountReady(state({ compact_model: null }))
    await wrapper.find('[data-testid="opt-compact-model"]').setValue('   ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ compact_model: null }))
    expect(wrapper.emitted('saved')).toBeTruthy()
  })

  it('保存非空值时发送 trim 后的字符串', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-compact-model"]').setValue('  deepseek-chat-lite  ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ compact_model: 'deepseek-chat-lite' }))
    expect(wrapper.emitted('saved')).toBeTruthy()
  })

  it('去空白后超过 200 字符时阻止保存并提示', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-compact-model"]').setValue('  ' + 'm'.repeat(201) + '  ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('摘要模型名称不能超过 200 个字符')
  })

  it('恰好 200 字符允许保存', async () => {
    const wrapper = await mountReady()
    const name = 'm'.repeat(200)
    await wrapper.find('[data-testid="opt-compact-model"]').setValue(name)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ compact_model: name }))
  })
})

describe('AgentSettings 备用模型', () => {
  it('输入框带说明、placeholder 与 600 字符上限', async () => {
    const wrapper = await mountReady()
    const input = wrapper.find('[data-testid="opt-fallback-models"]')
    expect(input.exists()).toBe(true)
    expect(input.attributes('placeholder')).toBe('逗号分隔，例如 qwen-plus, deepseek-chat')
    expect(input.attributes('maxlength')).toBe('600')
    expect(wrapper.text()).toContain('主模型遇到 429 / 5xx 等失败并重试耗尽后')
  })

  it('加载时回填后端返回的 fallback_models', async () => {
    const wrapper = await mountReady(state({ fallback_models: 'qwen-plus, deepseek-chat' }))
    const input = wrapper.find('[data-testid="opt-fallback-models"]')
    expect((input.element as HTMLInputElement).value).toBe('qwen-plus, deepseek-chat')
  })

  it('fallback_models 缺失时回填空串', async () => {
    const cfg = state()
    delete (cfg as any).fallback_models
    const wrapper = await mountReady(cfg)
    const input = wrapper.find('[data-testid="opt-fallback-models"]')
    expect((input.element as HTMLInputElement).value).toBe('')
  })

  it('保存空值（含纯空白）时发送 null', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-fallback-models"]').setValue('  ,  ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ fallback_models: null }))
  })

  it('多个模型按中英文逗号拆分、去空白并规范化保存', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-fallback-models"]').setValue(' qwen-plus ，deepseek-chat; qwen-plus ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith(
      '/me/agent-config',
      expect.objectContaining({ fallback_models: 'qwen-plus, deepseek-chat' }),
    )
  })

  it('单个模型名超过 160 字符时阻止保存并提示', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-fallback-models"]').setValue('m'.repeat(161))
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('备用模型名称不能超过 160 个字符')
  })
})

describe('AgentSettings 多模型路由', () => {
  it('默认统一使用主模型，不显示角色输入框', async () => {
    const wrapper = await mountReady()
    const select = wrapper.find('[data-testid="opt-routing-mode"]')
    expect(select.exists()).toBe(true)
    expect((select.element as HTMLSelectElement).value).toBe('single')
    expect(wrapper.find('[data-testid="routing-roles"]').exists()).toBe(false)
  })

  it('选择按角色配置时显示 7 个角色输入框并保存非空角色模型', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-routing-mode"]').setValue('by_role')
    const roles = wrapper.find('[data-testid="routing-roles"]')
    expect(roles.exists()).toBe(true)
    expect(roles.findAll('input')).toHaveLength(7)
    await wrapper.find('[data-testid="opt-role-model-director"]').setValue('  deepseek-chat  ')
    await wrapper.find('[data-testid="opt-role-model-coordinator"]').setValue('qwen-plus')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith(
      '/me/agent-config',
      expect.objectContaining({
        routing_mode: 'by_role',
        role_models: { director: 'deepseek-chat', coordinator: 'qwen-plus' },
      }),
    )
  })

  it('成本最优模式保存空角色模型对象', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-routing-mode"]').setValue('cost_first')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith(
      '/me/agent-config',
      expect.objectContaining({ routing_mode: 'cost_first', role_models: {} }),
    )
  })

  it('加载时回填 routing_mode 与 role_models', async () => {
    const wrapper = await mountReady(state({ routing_mode: 'by_role', role_models: { director: 'deepseek-chat' } }))
    expect((wrapper.find('[data-testid="opt-routing-mode"]').element as HTMLSelectElement).value).toBe('by_role')
    expect((wrapper.find('[data-testid="opt-role-model-director"]').element as HTMLInputElement).value).toBe('deepseek-chat')
    expect((wrapper.find('[data-testid="opt-role-model-draft"]').element as HTMLInputElement).value).toBe('')
  })

  it('角色模型名超过 160 字符时阻止保存并提示', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-routing-mode"]').setValue('by_role')
    await wrapper.find('[data-testid="opt-role-model-draft"]').setValue('m'.repeat(161))
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('角色模型名称不能超过 160 个字符')
  })
})

describe('AgentSettings 压缩默认值', () => {
  it('默认自动压缩触发比例为 0.80（与后端 DEFAULT_OPTIONS 一致）', async () => {
    const cfg = state()
    delete (cfg as any).compact_ratio
    const wrapper = await mountReady(cfg)
    const input = wrapper.find('[data-testid="opt-compact-ratio"]')
    expect((input.element as HTMLInputElement).value).toBe('0.8')
  })
})
describe('AgentSettings 操作区不再有「更多」折叠菜单', () => {
  it('配置页没有「更多」入口，也没有「使用演示配置」按钮', async () => {
    const wrapper = await mountReady()
    expect(wrapper.text()).not.toContain('更多 ⋯')
    expect(wrapper.text()).not.toContain('使用演示配置')
    expect(wrapper.find('[data-testid="settings-more-actions"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="demo-config"]').exists()).toBe(false)
    // 底部只留取消与保存
    const actions = wrapper.find('.dialog-actions')
    expect(actions.text()).toContain('取消')
    expect(actions.text()).toContain('保存配置')
    // 进入场景 Prompt 用顶部页签
    expect(wrapper.find('[data-testid="settings-tab-prompts"]').text()).toContain('场景 Prompt')
  })

  it('场景 Prompt 页的恢复默认与预览拼装改为直接按钮', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="settings-tab-prompts"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('更多 ⋯')
    expect(wrapper.find('[data-testid="prompt-more-actions"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reset-role"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="preview-role"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="reset-role"]').text()).toContain('恢复当前默认')
    expect(wrapper.find('[data-testid="preview-role"]').text()).toContain('预览拼装')
  })

  it('API Key 占位提示不再指向已移除的演示配置', async () => {
    const wrapper = await mountReady(state({ has_api_key: false }))
    const token = wrapper.find('#token')
    expect(token.attributes('placeholder')).toContain('首次配置必填')
    expect(token.attributes('placeholder')).not.toContain('演示配置')
    expect(token.attributes('placeholder')).not.toContain('更多')
  })
})


describe('AgentSettings 我的用量', () => {
  it('切换到我的用量页签请求 /me/usage 并渲染汇总与按模型明细', async () => {
    vi.mocked(api.get).mockImplementation((async (url: string) => {
      if (url === '/me/agent-presets') return { presets: [] }
      if (String(url).startsWith('/me/usage')) {
        return {
          pricing_version: '2026-12-25a',
          totals: { requests: 5, prompt_tokens: 500, completion_tokens: 200, reasoning_tokens: 0, total_tokens: 700, input_cost: 0.001, output_cost: 0.002, total_cost: 0.003, estimated_requests: 0 },
          groups: [{ model: 'deepseek-chat', requests: 5, prompt_tokens: 500, completion_tokens: 200, reasoning_tokens: 0, total_tokens: 700, input_cost: 0.001, output_cost: 0.002, total_cost: 0.003, estimated_requests: 0 }],
        }
      }
      return state()
    }) as any)
    const wrapper = mount(AgentSettings, {
      props: { modelValue: false },
      global: { plugins: [createPinia()], stubs: { 'el-dialog': ElDialogStub } },
    })
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    await wrapper.find('[data-testid="settings-tab-usage"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="usage-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="usage-requests"]').text()).toBe('5')
    expect(wrapper.find('[data-testid="usage-tokens"]').text()).toBe('700')
    expect(wrapper.find('[data-testid="usage-cost"]').text()).toBe('0.0030')
    const rows = wrapper.findAll('[data-testid="usage-row"]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('deepseek-chat')
    const calls = vi.mocked(api.get).mock.calls.map((c) => String(c[0]))
    expect(calls.some((u) => u.startsWith('/me/usage') && u.includes('group_by=model'))).toBe(true)
    expect(calls.some((u) => u.startsWith('/me/usage') && u.includes('since='))).toBe(true)
  })
})
