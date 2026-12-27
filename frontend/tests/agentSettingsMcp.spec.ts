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
    listIntranetSites: () => api.get('/me/intranet-sites'),
    createIntranetSite: (payload: any) => api.post('/me/intranet-sites', payload),
    updateIntranetSite: (id: any, payload: any) => api.put(`/me/intranet-sites/${id}`, payload),
    deleteIntranetSite: (id: any) => api.del(`/me/intranet-sites/${id}`),
    testIntranetSite: (id: any) => api.post(`/me/intranet-sites/${id}/test`, {}),
    probeIntranetSite: (payload: any) => api.post('/me/intranet-sites/probe', payload),
    listMcpServers: () => api.get('/me/mcp-servers'),
    createMcpServer: (payload: any) => api.post('/me/mcp-servers', payload),
    updateMcpServer: (id: any, payload: any) => api.put(`/me/mcp-servers/${id}`, payload),
    deleteMcpServer: (id: any) => api.del(`/me/mcp-servers/${id}`),
    testMcpServer: (id: any) => api.post(`/me/mcp-servers/${id}/test`, {}),
    probeMcpServer: (payload: any) => api.post('/me/mcp-servers/probe', payload),
  }
})
vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())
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
    command: null,
    args: null,
    enabled: true,
    timeout_seconds: 30,
    header_names: ['Authorization'],
    env_names: [],
    created_at: '2026-12-26T00:00:00Z',
    ...overrides,
  }
}

function stdioServer(overrides: Record<string, any> = {}) {
  return server({
    id: 3,
    name: '本地文件',
    transport: 'stdio',
    url: '',
    command: 'npx',
    args: ['-y', '@modelcontextprotocol/server-filesystem', '/data'],
    header_names: [],
    env_names: ['API_KEY', 'ROOT_DIR'],
    timeout_seconds: 60,
    ...overrides,
  })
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
    expect(text).toContain('MCP 工具会自动注入项目草稿对话、协调者对话、模型训练专家对话、执行者 Agent；工具输出视为外部数据；凭据只保存不显示')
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

  describe('多传输方式（http / sse / stdio）', () => {
    it('列表行展示传输类型徽标；http/SSE 显示 URL，stdio 显示 command + args 与 env 名称', async () => {
      mcpList = {
        servers: [
          server({ id: 1, name: 'HTTP 服务' }),
          server({ id: 2, name: '旧 SSE', transport: 'sse', url: 'https://sse.example.com/sse', header_names: ['X-Token'] }),
          stdioServer(),
        ],
      }
      const wrapper = await mountMcpTab()
      expect(wrapper.find('[data-testid="mcp-transport-badge-1"]').text()).toBe('HTTP')
      expect(wrapper.find('[data-testid="mcp-transport-badge-2"]').text()).toBe('SSE')
      expect(wrapper.find('[data-testid="mcp-transport-badge-3"]').text()).toBe('stdio')

      const httpRow = wrapper.find('[data-testid="mcp-row-1"]')
      expect(httpRow.text()).toContain('https://kb.example.com/mcp')
      expect(wrapper.find('[data-testid="mcp-headers-1"]').text()).toContain('Authorization')

      const sseRow = wrapper.find('[data-testid="mcp-row-2"]')
      expect(sseRow.text()).toContain('https://sse.example.com/sse')
      expect(wrapper.find('[data-testid="mcp-headers-2"]').text()).toContain('X-Token')

      const stdioRow = wrapper.find('[data-testid="mcp-row-3"]')
      expect(wrapper.find('[data-testid="mcp-command-summary-3"]').text()).toBe('npx -y @modelcontextprotocol/server-filesystem /data')
      expect(stdioRow.text()).toContain('超时 60 秒')
      const envText = wrapper.find('[data-testid="mcp-env-3"]').text()
      expect(envText).toContain('API_KEY')
      expect(envText).toContain('ROOT_DIR')
      expect(envText).toContain('环境变量')
      expect(wrapper.find('[data-testid="mcp-headers-3"]').exists()).toBe(false)
    })

    it('旧数据（无 transport/args/env_names）按 http 兼容展示，不报错', async () => {
      mcpList = {
        servers: [
          {
            id: 7,
            name: '旧数据',
            url: 'https://old.example.com/mcp',
            enabled: true,
            timeout_seconds: 30,
            header_names: ['Authorization'],
            created_at: null,
          },
        ],
      }
      const wrapper = await mountMcpTab()
      const row = wrapper.find('[data-testid="mcp-row-7"]')
      expect(row.text()).toContain('https://old.example.com/mcp')
      expect(wrapper.find('[data-testid="mcp-transport-badge-7"]').text()).toBe('HTTP')
      await wrapper.find('[data-testid="mcp-edit-7"]').trigger('click')
      const transportEl = wrapper.find('[data-testid="mcp-transport"]').element as HTMLSelectElement
      expect(transportEl.value).toBe('http')
      expect(wrapper.find('[data-testid="mcp-url"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="mcp-command"]').exists()).toBe(false)
    })

    it('新增 stdio：切换后隐藏 URL/Headers，显示安全提示；保存仅发送 transport/command/args/env', async () => {
      const wrapper = await mountMcpTab()
      await wrapper.find('[data-testid="mcp-add"]').trigger('click')
      const transport = wrapper.find('[data-testid="mcp-transport"]')
      expect((transport.element as HTMLSelectElement).value).toBe('http')
      expect(wrapper.find('[data-testid="mcp-url"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="mcp-command"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="mcp-header-add"]').exists()).toBe(true)

      await transport.setValue('stdio')
      expect(wrapper.find('[data-testid="mcp-url"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="mcp-header-add"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="mcp-command"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="mcp-stdio-warning"]').text()).toBe(
        'stdio 命令会在 Orbit 后端所在主机上作为子进程运行，请只配置可信命令',
      )
      expect(wrapper.find('[data-testid="mcp-command"]').attributes('placeholder')).toBe('npx / python / uvx')

      await wrapper.find('[data-testid="mcp-name"]').setValue('本地文件')
      await wrapper.find('[data-testid="mcp-command"]').setValue(' npx ')
      await wrapper.find('[data-testid="mcp-args"]').setValue('-y\n\n  @mcp/server-fs  \n/data\n\n')
      await wrapper.find('[data-testid="mcp-env-add"]').trigger('click')
      await wrapper.find('[data-testid="mcp-env-name-0"]').setValue('API_KEY')
      await wrapper.find('[data-testid="mcp-env-value-0"]').setValue('sk-secret')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()

      expect(api.post).toHaveBeenCalledTimes(1)
      const [url, body] = vi.mocked(api.post).mock.calls[0]
      expect(url).toBe('/me/mcp-servers')
      expect(body).toEqual({
        name: '本地文件',
        transport: 'stdio',
        command: 'npx',
        args: ['-y', '@mcp/server-fs', '/data'],
        env: [{ name: 'API_KEY', value: 'sk-secret' }],
        enabled: true,
        timeout_seconds: 30,
      })
      expect('url' in (body as any)).toBe(false)
      expect('headers' in (body as any)).toBe(false)
      expect(wrapper.find('[data-testid="mcp-form"]').exists()).toBe(false)
    })

    it('编辑 stdio：回填 command/args 与 env 名称，值留空不修改时省略 env', async () => {
      mcpList = { servers: [stdioServer()] }
      const wrapper = await mountMcpTab()
      await wrapper.find('[data-testid="mcp-edit-3"]').trigger('click')
      expect((wrapper.find('[data-testid="mcp-transport"]').element as HTMLSelectElement).value).toBe('stdio')
      expect(wrapper.find('[data-testid="mcp-url"]').exists()).toBe(false)
      expect((wrapper.find('[data-testid="mcp-command"]').element as HTMLInputElement).value).toBe('npx')
      expect((wrapper.find('[data-testid="mcp-args"]').element as HTMLTextAreaElement).value).toBe(
        '-y\n@modelcontextprotocol/server-filesystem\n/data',
      )
      const name0 = wrapper.find('[data-testid="mcp-env-name-0"]')
      const value0 = wrapper.find('[data-testid="mcp-env-value-0"]')
      const name1 = wrapper.find('[data-testid="mcp-env-name-1"]')
      expect((name0.element as HTMLInputElement).value).toBe('API_KEY')
      expect((value0.element as HTMLInputElement).value).toBe('')
      expect((name1.element as HTMLInputElement).value).toBe('ROOT_DIR')
      expect((wrapper.find('[data-testid="mcp-env-value-1"]').element as HTMLInputElement).value).toBe('')
      expect(wrapper.find('[data-testid="mcp-env-hint"]').text()).toContain('留空表示保持原值不变')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()
      expect(api.put).toHaveBeenCalledTimes(1)
      const [url, body] = vi.mocked(api.put).mock.calls[0]
      expect(url).toBe('/me/mcp-servers/3')
      expect(body).toEqual({
        name: '本地文件',
        transport: 'stdio',
        command: 'npx',
        args: ['-y', '@modelcontextprotocol/server-filesystem', '/data'],
        enabled: true,
        timeout_seconds: 60,
      })
      expect('env' in (body as any)).toBe(false)
      expect('url' in (body as any)).toBe(false)
      expect('headers' in (body as any)).toBe(false)
    })

    it('编辑 stdio 的 env：改值/新增发送完整 env（旧项空串保留），全部移除发送 []', async () => {
      mcpList = { servers: [stdioServer()] }
      const wrapper = await mountMcpTab()
      await wrapper.find('[data-testid="mcp-edit-3"]').trigger('click')
      await wrapper.find('[data-testid="mcp-env-value-0"]').setValue('sk-new')
      await wrapper.find('[data-testid="mcp-env-add"]').trigger('click')
      await wrapper.find('[data-testid="mcp-env-name-2"]').setValue('MODE')
      await wrapper.find('[data-testid="mcp-env-value-2"]').setValue('ro')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()
      expect(vi.mocked(api.put).mock.calls[0][1]).toEqual({
        name: '本地文件',
        transport: 'stdio',
        command: 'npx',
        args: ['-y', '@modelcontextprotocol/server-filesystem', '/data'],
        enabled: true,
        timeout_seconds: 60,
        env: [
          { name: 'API_KEY', value: 'sk-new' },
          { name: 'ROOT_DIR', value: '' },
          { name: 'MODE', value: 'ro' },
        ],
      })

      vi.mocked(api.put).mockClear()
      await wrapper.find('[data-testid="mcp-edit-3"]').trigger('click')
      await wrapper.find('[data-testid="mcp-env-remove-0"]').trigger('click')
      await wrapper.find('[data-testid="mcp-env-remove-0"]').trigger('click')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()
      expect(vi.mocked(api.put).mock.calls[0][1]).toMatchObject({ env: [] })
    })

    it('新增 SSE：显示 SSE 端点标签与占位，保存发送 transport=sse、url、headers', async () => {
      const wrapper = await mountMcpTab()
      await wrapper.find('[data-testid="mcp-add"]').trigger('click')
      await wrapper.find('[data-testid="mcp-transport"]').setValue('sse')
      const urlInput = wrapper.find('[data-testid="mcp-url"]')
      expect(urlInput.exists()).toBe(true)
      expect(urlInput.attributes('placeholder')).toBe('https://example.com/sse')
      expect(wrapper.find('[data-testid="mcp-command"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('旧版 SSE 端点')
      await wrapper.find('[data-testid="mcp-name"]').setValue('旧版 SSE 服务')
      await urlInput.setValue('https://sse.example.com/sse')
      await wrapper.find('[data-testid="mcp-header-add"]').trigger('click')
      await wrapper.find('[data-testid="mcp-header-name-0"]').setValue('X-Api-Key')
      await wrapper.find('[data-testid="mcp-header-value-0"]').setValue('token-1')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()
      expect(api.post).toHaveBeenCalledWith('/me/mcp-servers', {
        name: '旧版 SSE 服务',
        transport: 'sse',
        url: 'https://sse.example.com/sse',
        enabled: true,
        timeout_seconds: 30,
        headers: [{ name: 'X-Api-Key', value: 'token-1' }],
      })
      const body = vi.mocked(api.post).mock.calls[0][1] as any
      expect('command' in body).toBe(false)
      expect('args' in body).toBe(false)
      expect('env' in body).toBe(false)
    })

    it('stdio 弹窗测试连接：probe 传 command/args/env，不传 url/headers', async () => {
      vi.mocked(api.post).mockResolvedValue({ ok: true, message: '已连接', tools: [{ name: 'read_file', description: '读取' }] } as any)
      const wrapper = await mountMcpTab()
      await wrapper.find('[data-testid="mcp-add"]').trigger('click')
      await wrapper.find('[data-testid="mcp-transport"]').setValue('stdio')
      await wrapper.find('[data-testid="mcp-name"]').setValue('本地探测')
      await wrapper.find('[data-testid="mcp-command"]').setValue('python')
      await wrapper.find('[data-testid="mcp-args"]').setValue('-m\nmcp_server')
      await wrapper.find('[data-testid="mcp-env-add"]').trigger('click')
      await wrapper.find('[data-testid="mcp-env-name-0"]').setValue('TOKEN')
      await wrapper.find('[data-testid="mcp-env-value-0"]').setValue('t-1')
      await wrapper.find('[data-testid="mcp-probe"]').trigger('click')
      await flushPromises()
      expect(api.post).toHaveBeenCalledWith('/me/mcp-servers/probe', {
        name: '本地探测',
        transport: 'stdio',
        command: 'python',
        args: ['-m', 'mcp_server'],
        env: [{ name: 'TOKEN', value: 't-1' }],
        enabled: true,
        timeout_seconds: 30,
      })
      const probeBody = vi.mocked(api.post).mock.calls[0][1] as any
      expect('url' in probeBody).toBe(false)
      expect('headers' in probeBody).toBe(false)
      expect(wrapper.find('[data-testid="mcp-dialog-result"]').text()).toContain('发现 1 个工具')
      expect(wrapper.find('[data-testid="mcp-dialog-result"]').text()).toContain('read_file')
      expect(api.put).not.toHaveBeenCalled()
    })

    it('校验：stdio 缺 command 阻止保存并提示；http/sse 缺 url 阻止保存', async () => {
      const wrapper = await mountMcpTab()
      await wrapper.find('[data-testid="mcp-add"]').trigger('click')
      await wrapper.find('[data-testid="mcp-name"]').setValue('A')
      await wrapper.find('[data-testid="mcp-transport"]').setValue('stdio')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()
      expect(api.post).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="mcp-dialog-error"]').text()).toContain('stdio 命令')
      await wrapper.find('[data-testid="mcp-command"]').setValue('uvx')
      await wrapper.find('[data-testid="mcp-transport"]').setValue('http')
      await wrapper.find('[data-testid="mcp-url"]').setValue('')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()
      expect(api.post).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="mcp-dialog-error"]').text()).toContain('URL')
      await wrapper.find('[data-testid="mcp-transport"]').setValue('sse')
      await wrapper.find('[data-testid="mcp-form"]').trigger('submit')
      await flushPromises()
      expect(api.post).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="mcp-dialog-error"]').text()).toContain('URL')
    })

    it('启用/停用 stdio 服务器：PUT 使用其 transport/command/args', async () => {
      mcpList = { servers: [stdioServer()] }
      const wrapper = await mountMcpTab()
      await wrapper.find('[data-testid="mcp-toggle-3"]').setValue(false)
      await flushPromises()
      expect(api.put).toHaveBeenCalledWith('/me/mcp-servers/3', {
        name: '本地文件',
        transport: 'stdio',
        command: 'npx',
        args: ['-y', '@modelcontextprotocol/server-filesystem', '/data'],
        enabled: false,
        timeout_seconds: 60,
      })
    })
  })
})
