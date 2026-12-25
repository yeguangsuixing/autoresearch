import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => {
  const api = { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() }
  return {
    api,
    listMcpServers: () => api.get('/me/mcp-servers'),
    createMcpServer: (payload: any) => api.post('/me/mcp-servers', payload),
    updateMcpServer: (id: any, payload: any) => api.put(`/me/mcp-servers/${id}`, payload),
    deleteMcpServer: (id: any) => api.del(`/me/mcp-servers/${id}`),
    testMcpServer: (id: any) => api.post(`/me/mcp-servers/${id}/test`, {}),
    probeMcpServer: (payload: any) => api.post('/me/mcp-servers/probe', payload),
  }
})
vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { api } from '../src/api/client'
import AgentSettings from '../src/components/AgentSettings.vue'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog' }, slots.default ? slots.default() : []) : null
  },
})

function configState() {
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
    compact_ratio: 0.75,
    compact_keep_messages: 8,
    thinking_mode: 'default',
    max_tool_rounds: 0,
  }
}

function server(overrides: Record<string, any> = {}) {
  return {
    id: 1,
    name: '知识库',
    transport: 'http',
    url: 'https://kb.example.com/mcp',
    enabled: true,
    timeout_seconds: 30,
    header_names: ['Authorization'],
    created_at: '2026-12-26T00:00:00Z',
    ...overrides,
  }
}

let mcpList: any

function mockApi() {
  vi.mocked(api.get).mockImplementation((async (url: string) => {
    if (url === '/me/agent-presets') return { presets: [] }
    if (url === '/me/mcp-servers') return mcpList
    return configState()
  }) as any)
}

async function mountMcpTab() {
  mockApi()
  const wrapper = mount(AgentSettings, {
    props: { modelValue: false },
    global: { plugins: [createPinia()], stubs: { 'el-dialog': ElDialogStub } },
  })
  await wrapper.setProps({ modelValue: true })
  await flushPromises()
  await wrapper.find('[data-testid="settings-tab-mcp"]').trigger('click')
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  mcpList = { servers: [server(), server({ id: 2, name: '检索', url: 'https://s.example.com/mcp', enabled: false, header_names: [], timeout_seconds: 45 })] }
  vi.mocked(api.post).mockResolvedValue({} as any)
  vi.mocked(api.put).mockResolvedValue({} as any)
  vi.mocked(api.del).mockResolvedValue({ ok: true } as any)
  vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
})
describe('AgentSettings MCP 接入', () => {
  it('切换到 MCP tab 渲染服务器列表与说明文案', async () => {
    const wrapper = await mountMcpTab()
    expect(api.get).toHaveBeenCalledWith('/me/mcp-servers')
    const text = wrapper.text()
    expect(text).toContain('MCP 工具会自动注入项目草稿对话、协调者对话、研究总监对话、实验工作区 Agent；工具输出视为外部数据；凭据只保存不显示')
    const row = wrapper.find('[data-testid="mcp-row-1"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('知识库')
    expect(row.text()).toContain('https://kb.example.com/mcp')
    expect(row.text()).toContain('Authorization')
    expect(row.text()).toContain('超时 30 秒')
    expect(row.text()).toContain('启用')
    expect(row.text()).not.toContain('Bearer')
    expect(wrapper.find('[data-testid="mcp-row-2"]').text()).toContain('停用')
    expect(wrapper.find('[data-testid="mcp-test-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mcp-edit-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mcp-delete-1"]').exists()).toBe(true)
  })

  it('兼容 {servers} 与直接数组两种返回，空列表显示空状态提示', async () => {
    mcpList = { servers: [] }
    const wrapper = await mountMcpTab()
    expect(wrapper.find('[data-testid="mcp-empty"]').text()).toContain('尚未配置 MCP 服务器')

    mcpList = [server({ id: 9, name: '数组形式' })]
    const wrapper2 = await mountMcpTab()
    expect(wrapper2.find('[data-testid="mcp-empty"]').exists()).toBe(false)
    const row = wrapper2.find('[data-testid="mcp-row-9"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('数组形式')
    expect(row.text()).toContain('https://kb.example.com/mcp')
  })
  it('添加服务器：填写 name/url/headers 后 POST /me/mcp-servers 并刷新', async () => {
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-add"]').trigger('click')
    expect((wrapper.find('[data-testid="mcp-timeout"]').element as HTMLInputElement).value).toBe('30')
    expect(wrapper.find('[data-testid="mcp-url"]').attributes('placeholder')).toBe('https://example.com/mcp')
    await wrapper.find('[data-testid="mcp-name"]').setValue('搜索服务')
    await wrapper.find('[data-testid="mcp-url"]').setValue(' https://search.example.com/mcp ')
    await wrapper.find('[data-testid="mcp-header-add"]').trigger('click')
    await wrapper.find('[data-testid="mcp-header-name-0"]').setValue('Authorization')
    await wrapper.find('[data-testid="mcp-header-value-0"]').setValue('Bearer secret')
    await wrapper.find('[data-testid="mcp-header-add"]').trigger('click')
    await wrapper.find('[data-testid="mcp-header-name-1"]').setValue('X-Team')
    await wrapper.find('[data-testid="mcp-header-value-1"]').setValue('alpha')
    await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/mcp-servers', {
      name: '搜索服务',
      url: 'https://search.example.com/mcp',
      transport: 'http',
      enabled: true,
      timeout_seconds: 30,
      headers: [
        { name: 'Authorization', value: 'Bearer secret' },
        { name: 'X-Team', value: 'alpha' },
      ],
    })
    const mcpGets = vi.mocked(api.get).mock.calls.filter((c) => c[0] === '/me/mcp-servers')
    expect(mcpGets.length).toBe(2)
    expect(wrapper.find('[data-testid="mcp-form"]').exists()).toBe(false)
  })

  it('URL 非法或超时超出 5–120 时阻止保存并提示', async () => {
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-add"]').trigger('click')
    await wrapper.find('[data-testid="mcp-name"]').setValue('A')
    await wrapper.find('[data-testid="mcp-url"]').setValue('ftp://x')
    await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="mcp-dialog-error"]').text()).toContain('http:// 或 https://')
    await wrapper.find('[data-testid="mcp-url"]').setValue('https://a.example.com/mcp')
    await wrapper.find('[data-testid="mcp-timeout"]').setValue('200')
    await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="mcp-dialog-error"]').text()).toContain('5–120')
  })

  it('编辑时已有 header 只显示名称、值留空不覆盖（PUT 不含 headers）', async () => {
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-edit-1"]').trigger('click')
    const nameInput = wrapper.find('[data-testid="mcp-header-name-0"]')
    expect((nameInput.element as HTMLInputElement).value).toBe('Authorization')
    const valueInput = wrapper.find('[data-testid="mcp-header-value-0"]')
    expect((valueInput.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="mcp-header-hint"]').text()).toContain('留空表示保持原值不变')
    await wrapper.find('[data-testid="mcp-name"]').setValue('知识库2')
    await wrapper.find('[data-testid="mcp-timeout"]').setValue('60')
    await wrapper.find('[data-testid="mcp-enabled"]').setValue(false)
    await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledTimes(1)
    const [url, body] = vi.mocked(api.put).mock.calls[0]
    expect(url).toBe('/me/mcp-servers/1')
    expect(body).toEqual({
      name: '知识库2',
      url: 'https://kb.example.com/mcp',
      transport: 'http',
      enabled: false,
      timeout_seconds: 60,
    })
    expect('headers' in (body as any)).toBe(false)
  })

  it('编辑时填写新值/新增 header 会发送 headers，全部移除发送空数组', async () => {
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-edit-1"]').trigger('click')
    await wrapper.find('[data-testid="mcp-header-value-0"]').setValue('Bearer new')
    await wrapper.find('[data-testid="mcp-header-add"]').trigger('click')
    await wrapper.find('[data-testid="mcp-header-name-1"]').setValue('X-Extra')
    await wrapper.find('[data-testid="mcp-header-value-1"]').setValue('1')
    await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
    await flushPromises()
    expect(vi.mocked(api.put).mock.calls[0][1]).toMatchObject({
      headers: [
        { name: 'Authorization', value: 'Bearer new' },
        { name: 'X-Extra', value: '1' },
      ],
    })
    vi.mocked(api.put).mockClear()
    await wrapper.find('[data-testid="mcp-edit-1"]').trigger('click')
    await wrapper.find('[data-testid="mcp-header-remove-0"]').trigger('click')
    await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
    await flushPromises()
    expect(vi.mocked(api.put).mock.calls[0][1]).toMatchObject({ headers: [] })
  })

  it('弹窗「测试连接」调用 probe 并展示工具名与截断描述（最多 20 个）', async () => {
    const tools = Array.from({ length: 25 }, (_, i) => ({
      name: `tool_${i}`,
      description: i === 0 ? 'D'.repeat(200) : `desc ${i}`,
    }))
    vi.mocked(api.post).mockResolvedValue({ ok: true, message: '已连接', tools } as any)
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-add"]').trigger('click')
    await wrapper.find('[data-testid="mcp-name"]').setValue('探测')
    await wrapper.find('[data-testid="mcp-url"]').setValue('https://p.example.com/mcp')
    await wrapper.find('[data-testid="mcp-probe"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/mcp-servers/probe', {
      name: '探测',
      url: 'https://p.example.com/mcp',
      transport: 'http',
      enabled: true,
      timeout_seconds: 30,
      headers: [],
    })
    const result = wrapper.find('[data-testid="mcp-dialog-result"]')
    expect(result.text()).toContain('发现 25 个工具')
    expect(result.text()).toContain('已连接')
    expect(result.text()).toContain('tool_0')
    const items = wrapper.findAll('[data-testid="mcp-dialog-tools"] li')
    expect(items.length).toBe(20)
    expect(items[0].text()).toContain('…')
    expect(items[0].text()).not.toContain('D'.repeat(100))
    expect(result.text()).toContain('仅展示前 20 个工具')
    expect(vi.mocked(api.post).mock.calls.some((c: any[]) => String(c[0]).endsWith('/test'))).toBe(false)
  })

  it('弹窗测试失败展示 message', async () => {
    vi.mocked(api.post).mockResolvedValue({ ok: false, message: '连接超时', tools: [] } as any)
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-add"]').trigger('click')
    await wrapper.find('[data-testid="mcp-name"]').setValue('探测')
    await wrapper.find('[data-testid="mcp-url"]').setValue('https://p.example.com/mcp')
    await wrapper.find('[data-testid="mcp-probe"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="mcp-dialog-result"]').text()).toContain('连接失败：连接超时')
  })

  it('行内测试连接调用 /me/mcp-servers/{id}/test 并展示工具/失败信息', async () => {
    vi.mocked(api.post).mockResolvedValueOnce({ ok: true, message: '', tools: [{ name: 'search', description: '搜索' }] } as any)
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-test-1"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/mcp-servers/1/test', {})
    const res = wrapper.find('[data-testid="mcp-result-1"]')
    expect(res.text()).toContain('发现 1 个工具')
    expect(res.text()).toContain('search')

    vi.mocked(api.post).mockResolvedValueOnce({ ok: false, message: '401 Unauthorized', tools: [] } as any)
    await wrapper.find('[data-testid="mcp-test-2"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/mcp-servers/2/test', {})
    expect(wrapper.find('[data-testid="mcp-result-2"]').text()).toContain('连接失败：401 Unauthorized')
  })

  it('删除前需确认：取消不调用 DELETE，确认后调用 DELETE 并刷新列表', async () => {
    const wrapper = await mountMcpTab()
    vi.mocked(ElMessageBox.confirm).mockRejectedValueOnce('cancel')
    await wrapper.find('[data-testid="mcp-delete-1"]').trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(api.del).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="mcp-delete-1"]').trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/me/mcp-servers/1')
    const mcpGets = vi.mocked(api.get).mock.calls.filter((c) => c[0] === '/me/mcp-servers')
    expect(mcpGets.length).toBe(2)
  })

  it('启用/停用切换调用 PUT enabled', async () => {
    const wrapper = await mountMcpTab()
    await wrapper.find('[data-testid="mcp-toggle-1"]').setValue(false)
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/mcp-servers/1', {
      name: '知识库',
      url: 'https://kb.example.com/mcp',
      transport: 'http',
      enabled: false,
      timeout_seconds: 30,
    })
    await wrapper.find('[data-testid="mcp-toggle-2"]').setValue(true)
    await flushPromises()
    expect(vi.mocked(api.put).mock.calls[1][0]).toBe('/me/mcp-servers/2')
    expect(vi.mocked(api.put).mock.calls[1][1]).toMatchObject({ enabled: true, timeout_seconds: 45 })
  })
})