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

function multiState(overrides: Record<string, any> = {}) {
  return state({
    providers: [
      {
        id: 'prv_a', name: '平台 A', preset_id: 'siliconflow', base_url: 'https://api-a.example.invalid/v1',
        has_api_key: true, api_key_masked: '****aaaa',
        models: [
          { id: 'mdl_a1', model: 'model-a-1', context_tokens: 64000 },
          { id: 'mdl_a2', model: 'model-a-2', context_tokens: 32000 },
        ],
      },
      {
        id: 'prv_b', name: '平台 B', preset_id: 'deepseek', base_url: 'https://api-b.example.invalid/v1',
        has_api_key: true, api_key_masked: '****bbbb',
        models: [{ id: 'mdl_b1', model: 'model-b-1', context_tokens: 128000 }],
      },
    ],
    purposes: { default_model_id: 'mdl_a1', compact_model_id: null, fallback_model_ids: [] },
    routing: { routing_mode: 'single', routes: {} },
    ...overrides,
  })
}

async function mountMulti(overrides: Record<string, any> = {}) {
  vi.mocked(api.get).mockImplementation((async (url: string) => {
    if (url === '/me/agent-presets') return { presets: [
      { id: 'siliconflow', name: '硅基流动 SiliconFlow（国内直连）', base_url: 'https://api.siliconflow.cn/v1', models: ['m1'], key_hint: '', note: '国内直连' },
      { id: 'deepseek', name: 'DeepSeek 官方', base_url: 'https://api.deepseek.com/v1', models: ['deepseek-chat'], key_hint: '', note: '官方接口' },
    ] }
    return multiState(overrides)
  }) as any)
  const wrapper = mount(AgentSettings, {
    props: { modelValue: false },
    global: { plugins: [createPinia()], stubs: { 'el-dialog': ElDialogStub } },
  })
  await wrapper.setProps({ modelValue: true })
  await flushPromises()
  return wrapper
}

function sentPut() {
  const calls = vi.mocked(api.put).mock.calls.filter((c) => c[0] === '/me/agent-config')
  expect(calls.length).toBeGreaterThan(0)
  return calls[calls.length - 1][1] as Record<string, any>
}

describe('AgentSettings 多平台多模型（模型管理 / 模型用途 / 多模型路由）', () => {
  it('配置页签拆分：模型管理、模型用途、多模型路由三个独立页签；旧表单字段不再出现在模型管理页', async () => {
    const wrapper = await mountMulti()
    expect(wrapper.find('[data-testid="settings-tab-config"]').text()).toContain('模型与系统提示词')
    expect(wrapper.find('[data-testid="settings-tab-purposes"]').text()).toBe('模型用途')
    expect(wrapper.find('[data-testid="settings-tab-routing"]').text()).toBe('多模型路由')
    expect(wrapper.find('[data-testid="provider-list"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="provider-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="provider-card-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="provider-name-0"]').element).toBeTruthy()
    expect((wrapper.find('[data-testid="provider-base-url-0"]').element as HTMLInputElement).value).toBe('https://api-a.example.invalid/v1')
    expect(wrapper.find('[data-testid="preset-note-0"]').exists()).toBe(true)
    // 模型管理页不再包含旧的“摘要模型 / 备用模型 / 多模型路由”输入
    expect(wrapper.find('[data-testid="opt-compact-model"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="opt-fallback-models"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="opt-role-model-director"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="provider-api-key-0"]').attributes('placeholder')).toContain('留空表示保持现有密钥')
    expect(wrapper.find('[data-testid="provider-key-saved-0"]').text()).toContain('****aaaa')
    // 默认不跳过 HTTPS 证书校验
    expect(wrapper.find('[data-testid="provider-skip-tls-0"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="provider-skip-tls-0"]').element as HTMLInputElement).checked).toBe(false)
  })

  it('一个平台可添加多个模型，可添加/移除多个平台并保存完整 providers/purposes/routing 载荷', async () => {
    const wrapper = await mountMulti()
    // 添加第三个平台（新平台 1 个模型）并选择预设
    await wrapper.find('[data-testid="provider-add"]').trigger('click')
    expect(wrapper.find('[data-testid="provider-card-2"]').exists()).toBe(true)
    await wrapper.find('[data-testid="provider-preset-2"]').setValue('deepseek')
    await wrapper.find('[data-testid="provider-name-2"]').setValue('平台 C')
    await wrapper.find('[data-testid="provider-api-key-2"]').setValue('sk-c-123')
    await wrapper.find('[data-testid="model-name-2-0"]').setValue('model-c-1')
    await wrapper.find('[data-testid="model-context-2-0"]').setValue('16000')
    // 平台 A 再添加一个模型
    await wrapper.find('[data-testid="provider-add-model-0"]').trigger('click')
    expect(wrapper.findAll('[data-testid^="model-row-0-"]')).toHaveLength(3)
    await wrapper.find('[data-testid="model-name-0-2"]').setValue('model-a-3')
    await wrapper.find('[data-testid="model-context-0-2"]').setValue('128000')
    // 移除平台 B（保留平台 A/C）
    await wrapper.find('[data-testid="provider-remove-1"]').trigger('click')
    expect(wrapper.findAll('[data-testid^="provider-card-"]')).toHaveLength(2)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    const body = sentPut()
    expect(body.providers).toHaveLength(2)
    expect(body.providers[0]).toMatchObject({
      id: 'prv_a', name: '平台 A', base_url: 'https://api-a.example.invalid/v1',
    })
    expect(body.providers[0].api_key).toBeUndefined()  // 留空沿用已保存密钥
    expect(body.providers[0].models.map((m: any) => [m.model, m.context_tokens])).toEqual([
      ['model-a-1', 64000], ['model-a-2', 32000], ['model-a-3', 128000],
    ])
    expect(body.providers[1]).toMatchObject({
      name: '平台 C', preset_id: 'deepseek', base_url: 'https://api.deepseek.com/v1', api_key: 'sk-c-123',
    })
    expect(body.providers[1].models).toEqual([
      expect.objectContaining({ model: 'model-c-1', context_tokens: 16000 }),
    ])
    expect(body.model).toBe('model-a-1')
    expect(body.purposes).toEqual({ default_model_id: 'mdl_a1', compact_model_id: null, fallback_model_ids: [] })
    expect(body.routing).toEqual({ routing_mode: 'single', routes: {} })
    expect(body.system_prompt).toBeTruthy()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ providers: expect.any(Array) }))
  })

  it('平台必填校验：缺少 API Key、缺少模型、模型缺上下文窗口或重复时阻止保存并提示', async () => {
    const wrapper = await mountMulti()
    // 新平台缺 Key
    await wrapper.find('[data-testid="provider-add"]').trigger('click')
    await wrapper.find('[data-testid="provider-base-url-2"]').setValue('https://api-x.example.invalid/v1')
    await wrapper.find('[data-testid="model-name-2-0"]').setValue('x-model')
    await wrapper.find('[data-testid="model-context-2-0"]').setValue('8000')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('API Key')
    await wrapper.find('[data-testid="provider-api-key-2"]').setValue('sk-x')
    // 平台 A 的模型缺上下文窗口
    await wrapper.find('[data-testid="model-context-0-1"]').setValue('')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('上下文窗口')
    await wrapper.find('[data-testid="model-context-0-1"]').setValue('32000')
    // 同一平台模型重复
    await wrapper.find('[data-testid="model-name-0-1"]').setValue('model-a-1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('模型重复')
    // 移除空模型后正常保存
    await wrapper.find('[data-testid="model-name-0-1"]').setValue('model-a-2')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ providers: expect.any(Array) }))
  })

  it('模型用途页签：默认模型、摘要模型、备用模型（按顺序、可跨平台、最多 5 个）分别设置并保存', async () => {
    const wrapper = await mountMulti()
    await wrapper.find('[data-testid="settings-tab-purposes"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="purposes-panel"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="purpose-default-model"]').element as HTMLSelectElement).value).toBe('mdl_a1')
    const compactSel = wrapper.find('[data-testid="purpose-compact-model"]')
    expect((compactSel.element as HTMLSelectElement).selectedOptions[0].text).toContain('沿用默认模型')
    await compactSel.setValue('mdl_a2')
    // 添加备用模型：跨平台选择平台 B 的模型
    await wrapper.find('[data-testid="purpose-fallback-pick"]').setValue('mdl_b1')
    await wrapper.find('[data-testid="purpose-fallback-add"]').trigger('click')
    expect(wrapper.find('[data-testid="purpose-fallback-chip-0"]').text()).toContain('平台 B · model-b-1')
    await wrapper.find('[data-testid="purpose-fallback-pick"]').setValue('mdl_a2')
    // 摘要模型已被占用，不在备用可选列表
    expect(wrapper.find('[data-testid="purpose-fallback-pick"]').findAll('option').map((o) => o.element.value)).not.toContain('mdl_a2')
    await wrapper.find('[data-testid="purpose-fallback-pick"]').setValue('mdl_a1')
    expect(wrapper.find('[data-testid="purpose-fallback-add"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="purposes-form"]').trigger('submit')
    await flushPromises()
    const body = sentPut()
    expect(body.purposes).toEqual({
      default_model_id: 'mdl_a1', compact_model_id: 'mdl_a2', fallback_model_ids: ['mdl_b1'],
    })
    expect(body.compact_model).toBe('model-a-2')
    expect(body.fallback_models).toBe('model-b-1')
    expect(wrapper.find('[data-testid="purposes-notice"]').text()).toContain('模型用途已保存')
  })

  it('默认模型切到另一平台的模型后，保存载荷的 model/base_url/context_tokens 同步更新', async () => {
    const wrapper = await mountMulti()
    await wrapper.find('[data-testid="settings-tab-purposes"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="purpose-default-model"]').setValue('mdl_b1')
    await wrapper.find('[data-testid="purposes-form"]').trigger('submit')
    await flushPromises()
    const body = sentPut()
    expect(body.model).toBe('model-b-1')
    expect(body.base_url).toBe('https://api-b.example.invalid/v1')
    expect(body.context_tokens).toBe(128000)
    expect(body.purposes.default_model_id).toBe('mdl_b1')
  })

  it('多模型路由页签：按场景为每个场景选择平台模型（7 个场景），保存为 routing.routes 与旧 role_models 兼容字段', async () => {
    const wrapper = await mountMulti()
    await wrapper.find('[data-testid="settings-tab-routing"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="routing-panel"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="opt-routing-mode"]').element as HTMLSelectElement).value).toBe('single')
    expect(wrapper.find('[data-testid="routing-routes-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="routing-roles"]').exists()).toBe(false)
    await wrapper.find('[data-testid="opt-routing-mode"]').setValue('by_role')
    const roles = wrapper.find('[data-testid="routing-roles"]')
    expect(roles.exists()).toBe(true)
    expect(roles.findAll('select')).toHaveLength(7)
    await wrapper.find('[data-testid="opt-role-model-coordinator"]').setValue('mdl_b1')
    await wrapper.find('[data-testid="opt-role-model-director"]').setValue('mdl_a2')
    await wrapper.find('[data-testid="routing-form"]').trigger('submit')
    await flushPromises()
    const body = sentPut()
    expect(body.routing_mode).toBe('by_role')
    expect(body.routing).toEqual({
      routing_mode: 'by_role', routes: { coordinator: 'mdl_b1', director: 'mdl_a2' },
    })
    expect(body.role_models).toEqual({ coordinator: 'model-b-1', director: 'model-a-2' })
    expect(wrapper.find('[data-testid="routing-notice"]').text()).toContain('多模型路由已保存')
  })

  it('多模型路由加载时回填各场景选择；成本最优模式不显示场景下拉', async () => {
    const wrapper = await mountMulti({
      routing: { routing_mode: 'cost_first', routes: { director: 'mdl_a2' } },
    })
    await wrapper.find('[data-testid="settings-tab-routing"]').trigger('click')
    await flushPromises()
    expect((wrapper.find('[data-testid="opt-routing-mode"]').element as HTMLSelectElement).value).toBe('cost_first')
    expect(wrapper.find('[data-testid="routing-roles"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="routing-routes-summary"]').text()).toContain('自动选择综合单价最低')
    await wrapper.find('[data-testid="opt-routing-mode"]').setValue('by_role')
    expect((wrapper.find('[data-testid="opt-role-model-director"]').element as HTMLSelectElement).value).toBe('mdl_a2')
    expect((wrapper.find('[data-testid="opt-role-model-coordinator"]').element as HTMLSelectElement).value).toBe('')
  })

  it('「沿用默认模型」选项补充显示当前默认模型的平台与模型名，并在默认模型变更时同步', async () => {
    const wrapper = await mountMulti()
    await wrapper.find('[data-testid="settings-tab-purposes"]').trigger('click')
    await flushPromises()
    const compactKeep = wrapper.find('[data-testid="purpose-compact-keep-default"]')
    expect(compactKeep.text()).toBe('沿用默认模型（默认：平台 A · model-a-1）')
    // 切换默认模型后，文案同步更新
    await wrapper.find('[data-testid="purpose-default-model"]').setValue('mdl_b1')
    expect(compactKeep.text()).toBe('沿用默认模型（默认：平台 B · model-b-1）')
    // 路由页签的 7 个场景下拉框都带默认模型提示
    await wrapper.find('[data-testid="settings-tab-routing"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="opt-routing-mode"]').setValue('by_role')
    const roleSelects = wrapper.find('[data-testid="routing-roles"]').findAll('select')
    expect(roleSelects).toHaveLength(7)
    for (const sel of roleSelects) {
      expect(sel.findAll('option')[0].text()).toBe('沿用默认模型（默认：平台 B · model-b-1）')
    }
  })

  it('未配置任何默认模型时，「沿用默认模型」选项明确提示默认未配置', async () => {
    const wrapper = await mountReady(state({ configured: false, base_url: '', model: '', has_api_key: false, providers: undefined, purposes: undefined }))
    await wrapper.find('[data-testid="settings-tab-routing"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="opt-routing-mode"]').setValue('by_role')
    const firstRole = wrapper.find('[data-testid="opt-role-model-coordinator"]')
    expect(firstRole.findAll('option')[0].text()).toBe('沿用默认模型（默认未配置）')
  })

  it('按平台模型测试连接：使用已保存平台 ID / 自定义新平台参数分别发起 POST /me/agent-config/test', async () => {
    const wrapper = await mountMulti()
    vi.mocked(api.post).mockResolvedValueOnce({ ok: true, latency_ms: 23, model: 'model-b-1', reply: 'OK', error: '' } as any)
    await wrapper.find('[data-testid="model-test-1-0"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/agent-config/test', {
      base_url: 'https://api-b.example.invalid/v1', model: 'model-b-1', api_key: undefined,
      provider_id: 'prv_b', skip_tls_verify: false, thinking_mode: 'default',
    })
    expect(wrapper.find('[data-testid="model-test-result-1-0"]').text()).toContain('连接成功 · model-b-1 · 23 ms')
    vi.mocked(api.post).mockResolvedValueOnce({ ok: false, latency_ms: 10, model: 'bad', reply: '', error: 'HTTP 401：unauthorized' } as any)
    await wrapper.find('[data-testid="model-test-0-0"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="model-test-result-0-0"]').text()).toContain('连接失败：HTTP 401')
  })

  it('平台可勾选「跳过 HTTPS 证书校验」：回显、连接测试与保存载荷均携带', async () => {
    const wrapper = await mountMulti({
      providers: [
        {
          id: 'prv_a', name: '平台 A', preset_id: null, base_url: 'https://self-signed.example.invalid/v1',
          has_api_key: true, api_key_masked: '****aaaa', skip_tls_verify: true,
          models: [{ id: 'mdl_a1', model: 'model-a-1', context_tokens: 64000 }],
        },
      ],
      purposes: { default_model_id: 'mdl_a1', compact_model_id: null, fallback_model_ids: [] },
      routing: { routing_mode: 'single', routes: {} },
    })
    const checkbox = wrapper.find('[data-testid="provider-skip-tls-0"]')
    expect((checkbox.element as HTMLInputElement).checked).toBe(true)
    expect(wrapper.find('[data-testid="provider-skip-tls-hint-0"]').text()).toContain('中间人风险')
    // 当前勾选状态随测试连接请求一起发送
    vi.mocked(api.post).mockResolvedValueOnce({ ok: true, latency_ms: 12, model: 'model-a-1', reply: 'OK', error: '' } as any)
    await wrapper.find('[data-testid="model-test-0-0"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/agent-config/test', expect.objectContaining({
      provider_id: 'prv_a', model: 'model-a-1', skip_tls_verify: true,
    }))
    // 关闭后保存：载荷带 skip_tls_verify: false
    await checkbox.setValue(false)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(sentPut().providers[0].skip_tls_verify).toBe(false)
  })

  it('旧配置只返回 base_url/model/compact_model/fallback_models/role_models 时，合成单平台多模型并保留用途与路由', async () => {
    const wrapper = await mountReady(state({
      base_url: 'https://api.example.invalid/v1', model: 'primary', compact_model: 'compact-m',
      fallback_models: 'backup-a, backup-b', routing_mode: 'by_role', role_models: { director: 'dir-m' },
      purposes: undefined, routing: undefined, providers: undefined,
    }))
    expect(wrapper.find('[data-testid="provider-card-0"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid^="model-name-0-"]').map((i) => (i.element as HTMLInputElement).value)).toEqual([
      'primary', 'compact-m', 'backup-a', 'backup-b', 'dir-m',
    ])
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    const body = sentPut()
    expect(body.model).toBe('primary')
    expect(body.purposes).toEqual({
      default_model_id: 'legacy-model-primary', compact_model_id: 'legacy-model-2',
      fallback_model_ids: ['legacy-model-3', 'legacy-model-4'],
    })
    expect(body.routing).toEqual({ routing_mode: 'by_role', routes: { director: 'legacy-model-5' } })
    expect(body.providers[0]).toMatchObject({ id: 'legacy-primary', base_url: 'https://api.example.invalid/v1' })
  })

  it('没有可用模型时，模型用途页签提示先去添加模型并隐藏表单', async () => {
    const wrapper = await mountReady(state({ configured: false, base_url: '', model: '', has_api_key: false }))
    await wrapper.find('[data-testid="settings-tab-purposes"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="purposes-empty"]').text()).toContain('请先在「模型与系统提示词」中添加模型平台与模型')
    expect(wrapper.find('[data-testid="purposes-form"]').exists()).toBe(false)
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
    const token = wrapper.find('[data-testid="provider-api-key-0"]')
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
