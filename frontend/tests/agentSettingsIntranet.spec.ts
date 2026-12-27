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
    listMcpServers: () => api.get('/me/mcp-servers'),
    createMcpServer: (payload: any) => api.post('/me/mcp-servers', payload),
    updateMcpServer: (id: any, payload: any) => api.put(`/me/mcp-servers/${id}`, payload),
    deleteMcpServer: (id: any) => api.del(`/me/mcp-servers/${id}`),
    testMcpServer: (id: any) => api.post(`/me/mcp-servers/${id}/test`, {}),
    probeMcpServer: (payload: any) => api.post('/me/mcp-servers/probe', payload),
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
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog', 'data-title': props.title }, slots.default ? slots.default() : []) : null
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

function site(overrides: Record<string, any> = {}) {
  return {
    id: 1,
    name: '公司 Wiki',
    base_url: 'http://wiki.corp.local',
    kind: 'mediawiki',
    auth_type: 'header',
    header_names: ['Authorization'],
    enabled: true,
    created_at: '2026-12-26T00:00:00Z',
    ...overrides,
  }
}

let siteList: any
let webToolsResponse: any
let sitesError: any = null

function mockApi() {
  vi.mocked(api.get).mockImplementation((async (url: string) => {
    if (url === '/me/agent-presets') return { presets: [] }
    if (url === '/me/mcp-servers') return { servers: [] }
    if (url === '/me/web-tools') return webToolsResponse
    if (url === '/me/intranet-sites') {
      if (sitesError) throw sitesError
      return siteList
    }
    return configState()
  }) as any)
}

async function mountIntranetTab() {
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
  siteList = {
    sites: [
      site(),
      site({ id: 2, name: '内网搜索', base_url: 'http://search.corp.local', kind: 'web', auth_type: 'cookie', header_names: ['Cookie'] }),
      site({ id: 3, name: '开放站点', base_url: 'http://open.corp.local', kind: 'web', auth_type: 'none', header_names: [] }),
      site({ id: 4, name: 'Basic 站点', base_url: 'http://basic.corp.local', kind: 'mediawiki', auth_type: 'basic', header_names: ['user', 'password'] }),
    ],
  }
  webToolsResponse = { enabled: true, provider: 'searxng', tools: ['web_search', 'web_fetch'], intranet_sites: [] }
  vi.mocked(api.post).mockResolvedValue({} as any)
  vi.mocked(api.put).mockResolvedValue({} as any)
  vi.mocked(api.del).mockResolvedValue({ ok: true } as any)
  vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
  sitesError = null
})

describe('AgentSettings 内网站点 / 内网 Wiki', () => {
  it('MCP 页签下方渲染内网站点列表：名称、地址、类型徽标、鉴权摘要与操作按钮', async () => {
    const wrapper = await mountIntranetTab()
    expect(api.get).toHaveBeenCalledWith('/me/intranet-sites')
    const intro = wrapper.find('[data-testid="intranet-intro"]').text()
    expect(intro).toContain('`web_fetch`')
    expect(intro).toContain('凭据只保存不显示')

    const row1 = wrapper.find('[data-testid="intranet-row-1"]')
    expect(row1.exists()).toBe(true)
    expect(row1.text()).toContain('公司 Wiki')
    expect(row1.text()).toContain('http://wiki.corp.local')
    expect(wrapper.find('[data-testid="intranet-kind-badge-1"]').text()).toBe('MediaWiki')
    expect(wrapper.find('[data-testid="intranet-auth-badge-1"]').text()).toBe('Header')
    expect(wrapper.find('[data-testid="intranet-auth-summary-1"]').text()).toContain('Authorization')
    expect(row1.text()).not.toContain('Bearer')

    expect(wrapper.find('[data-testid="intranet-kind-badge-2"]').text()).toBe('网页')
    expect(wrapper.find('[data-testid="intranet-auth-badge-2"]').text()).toBe('Cookie')
    expect(wrapper.find('[data-testid="intranet-auth-summary-2"]').text()).toContain('Cookie')

    expect(wrapper.find('[data-testid="intranet-auth-badge-3"]').text()).toBe('无需鉴权')
    expect(wrapper.find('[data-testid="intranet-auth-summary-3"]').text()).toBe('无需鉴权')

    expect(wrapper.find('[data-testid="intranet-auth-badge-4"]').text()).toBe('账号密码')
    expect(wrapper.find('[data-testid="intranet-auth-summary-4"]').text()).toContain('user')

    for (const id of [1, 2, 3, 4]) {
      expect(wrapper.find(`[data-testid="intranet-test-${id}"]`).exists()).toBe(true)
      expect(wrapper.find(`[data-testid="intranet-edit-${id}"]`).exists()).toBe(true)
      expect(wrapper.find(`[data-testid="intranet-delete-${id}"]`).exists()).toBe(true)
    }
    expect(wrapper.find('[data-testid="intranet-add"]').exists()).toBe(true)
  })

  it('兼容 {sites} 与直接数组两种返回，空列表显示空状态提示', async () => {
    siteList = { sites: [] }
    let wrapper = await mountIntranetTab()
    expect(wrapper.find('[data-testid="intranet-empty"]').text()).toContain('尚未配置内网站点')

    siteList = [site({ id: 9, name: '数组形式' })]
    wrapper = await mountIntranetTab()
    expect(wrapper.find('[data-testid="intranet-empty"]').exists()).toBe(false)
    const row = wrapper.find('[data-testid="intranet-row-9"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('数组形式')
    expect(row.text()).toContain('http://wiki.corp.local')
  })

  it('接口失败时显示错误提示且不影响 MCP 服务器区块', async () => {
    sitesError = new Error('服务暂不可用')
    const wrapper = await mountIntranetTab()
    expect(wrapper.find('[data-testid="intranet-load-error"]').text()).toContain('加载内网站点失败')
    expect(wrapper.find('[data-testid="mcp-add"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="settings-error"]').exists()).toBe(false)
  })

  it('旧后端无 /me/intranet-sites（404）：静默降级为空列表且不报错', async () => {
    sitesError = Object.assign(new Error('Not Found'), { status: 404 })
    const wrapper = await mountIntranetTab()
    expect(wrapper.find('[data-testid="intranet-empty"]').text()).toContain('尚未配置内网站点')
    expect(wrapper.find('[data-testid="intranet-load-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mcp-add"]').exists()).toBe(true)
  })

  it('添加 mediawiki + header 站点：POST /me/intranet-sites 请求体正确并刷新列表', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-add"]').trigger('click')
    expect(wrapper.find('[data-testid="intranet-base-url"]').attributes('placeholder')).toBe('http://wiki.corp.local')
    expect(wrapper.find('[data-testid="intranet-header-name-0"]').exists()).toBe(false)
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('内网资料库')
    await wrapper.find('[data-testid="intranet-base-url"]').setValue(' http://wiki.corp.local ')
    await wrapper.find('[data-testid="intranet-kind"]').setValue('mediawiki')
    await wrapper.find('[data-testid="intranet-auth-type"]').setValue('header')
    expect((wrapper.find('[data-testid="intranet-header-name-0"]').element as HTMLInputElement).value).toBe('Authorization')
    expect(wrapper.find('[data-testid="intranet-header-value-0"]').attributes('type')).toBe('password')
    await wrapper.find('[data-testid="intranet-header-value-0"]').setValue('Bearer wiki-token')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/intranet-sites', {
      name: '内网资料库',
      base_url: 'http://wiki.corp.local',
      kind: 'mediawiki',
      auth_type: 'header',
      headers: [{ name: 'Authorization', value: 'Bearer wiki-token' }],
    })
    expect(vi.mocked(api.get).mock.calls.filter((c) => c[0] === '/me/intranet-sites').length).toBe(2)
    expect(wrapper.find('[data-testid="intranet-form"]').exists()).toBe(false)
  })

  it('添加 header 站点：缺少 Header 值或地址非法时阻止保存并提示', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-add"]').trigger('click')
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('缺少凭据')
    await wrapper.find('[data-testid="intranet-base-url"]').setValue('ftp://wiki.corp.local')
    await wrapper.find('[data-testid="intranet-auth-type"]').setValue('header')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="intranet-dialog-error"]').text()).toContain('http:// 或 https://')

    await wrapper.find('[data-testid="intranet-base-url"]').setValue('http://wiki.corp.local')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="intranet-dialog-error"]').text()).toContain('缺少值')
  })

  it('编辑 header 站点：已有 Header 只显示名称，值留空不覆盖（PUT 省略 headers）', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-edit-1"]').trigger('click')
    expect((wrapper.find('[data-testid="intranet-form-name"]').element as HTMLInputElement).value).toBe('公司 Wiki')
    expect((wrapper.find('[data-testid="intranet-base-url"]').element as HTMLInputElement).value).toBe('http://wiki.corp.local')
    expect((wrapper.find('[data-testid="intranet-kind"]').element as HTMLSelectElement).value).toBe('mediawiki')
    expect((wrapper.find('[data-testid="intranet-auth-type"]').element as HTMLSelectElement).value).toBe('header')
    expect((wrapper.find('[data-testid="intranet-header-name-0"]').element as HTMLInputElement).value).toBe('Authorization')
    expect((wrapper.find('[data-testid="intranet-header-value-0"]').element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="intranet-header-hint"]').text()).toContain('留空表示保持原值不变')
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('公司 Wiki 2')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledTimes(1)
    const [url, body] = vi.mocked(api.put).mock.calls[0]
    expect(url).toBe('/me/intranet-sites/1')
    expect(body).toEqual({ name: '公司 Wiki 2', base_url: 'http://wiki.corp.local', kind: 'mediawiki', auth_type: 'header' })
    expect('headers' in (body as any)).toBe(false)
  })

  it('编辑 header 站点：填写新值/新增发送完整 headers（旧项空串保留），全部移除发送 [] 清空', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-edit-1"]').trigger('click')
    await wrapper.find('[data-testid="intranet-header-value-0"]').setValue('Bearer new-token')
    await wrapper.find('[data-testid="intranet-header-add"]').trigger('click')
    await wrapper.find('[data-testid="intranet-header-name-1"]').setValue('X-Team')
    await wrapper.find('[data-testid="intranet-header-value-1"]').setValue('alpha')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(vi.mocked(api.put).mock.calls[0][1]).toMatchObject({
      auth_type: 'header',
      headers: [
        { name: 'Authorization', value: 'Bearer new-token' },
        { name: 'X-Team', value: 'alpha' },
      ],
    })

    vi.mocked(api.put).mockClear()
    await wrapper.find('[data-testid="intranet-edit-1"]').trigger('click')
    await wrapper.find('[data-testid="intranet-header-remove-0"]').trigger('click')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(vi.mocked(api.put).mock.calls[0][1]).toMatchObject({ headers: [] })
  })

  it('添加 basic 站点：提交 user / password 两项 headers', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-add"]').trigger('click')
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('文档中心')
    await wrapper.find('[data-testid="intranet-base-url"]').setValue('https://docs.corp.local')
    await wrapper.find('[data-testid="intranet-kind"]').setValue('web')
    await wrapper.find('[data-testid="intranet-auth-type"]').setValue('basic')
    await wrapper.find('[data-testid="intranet-basic-user"]').setValue(' alice ')
    await wrapper.find('[data-testid="intranet-basic-password"]').setValue('s3cret')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/intranet-sites', {
      name: '文档中心',
      base_url: 'https://docs.corp.local',
      kind: 'web',
      auth_type: 'basic',
      headers: [
        { name: 'user', value: 'alice' },
        { name: 'password', value: 's3cret' },
      ],
    })
  })

  it('basic 站点：缺少用户名或密码时阻止保存', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-add"]').trigger('click')
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('文档中心')
    await wrapper.find('[data-testid="intranet-base-url"]').setValue('https://docs.corp.local')
    await wrapper.find('[data-testid="intranet-auth-type"]').setValue('basic')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="intranet-dialog-error"]').text()).toContain('用户名')
    await wrapper.find('[data-testid="intranet-basic-user"]').setValue('alice')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="intranet-dialog-error"]').text()).toContain('密码')
  })

  it('编辑 basic 站点：用户名/密码留空不覆盖，只改一项时另一项发送空串保留', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-edit-4"]').trigger('click')
    expect((wrapper.find('[data-testid="intranet-basic-user"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('[data-testid="intranet-basic-password"]').element as HTMLInputElement).value).toBe('')
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('Basic 站点 2')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    const [url, body] = vi.mocked(api.put).mock.calls[0]
    expect(url).toBe('/me/intranet-sites/4')
    expect(body).toEqual({ name: 'Basic 站点 2', base_url: 'http://basic.corp.local', kind: 'mediawiki', auth_type: 'basic' })
    expect('headers' in (body as any)).toBe(false)

    vi.mocked(api.put).mockClear()
    await wrapper.find('[data-testid="intranet-edit-4"]').trigger('click')
    await wrapper.find('[data-testid="intranet-basic-password"]').setValue('new-pass')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(vi.mocked(api.put).mock.calls[0][1]).toMatchObject({
      headers: [
        { name: 'user', value: '' },
        { name: 'password', value: 'new-pass' },
      ],
    })
  })

  it('添加 cookie 站点：默认 Cookie 名称并提交 headers', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-add"]').trigger('click')
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('门户')
    await wrapper.find('[data-testid="intranet-base-url"]').setValue('http://portal.corp.local')
    await wrapper.find('[data-testid="intranet-auth-type"]').setValue('cookie')
    expect((wrapper.find('[data-testid="intranet-cookie-name-0"]').element as HTMLInputElement).value).toBe('Cookie')
    await wrapper.find('[data-testid="intranet-cookie-value-0"]').setValue('sid=abc; theme=dark')
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/intranet-sites', {
      name: '门户',
      base_url: 'http://portal.corp.local',
      kind: 'mediawiki',
      auth_type: 'cookie',
      headers: [{ name: 'Cookie', value: 'sid=abc; theme=dark' }],
    })
  })

  it('弹窗测试连接：调用 probe 并展示结果，不保存', async () => {
    vi.mocked(api.post).mockResolvedValue({ ok: true, message: '已连接 MediaWiki：主页面可访问' } as any)
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-add"]').trigger('click')
    await wrapper.find('[data-testid="intranet-form-name"]').setValue('探测站点')
    await wrapper.find('[data-testid="intranet-base-url"]').setValue('http://wiki.corp.local')
    await wrapper.find('[data-testid="intranet-auth-type"]').setValue('header')
    await wrapper.find('[data-testid="intranet-header-value-0"]').setValue('Bearer t-1')
    await wrapper.find('[data-testid="intranet-probe"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/intranet-sites/probe', {
      name: '探测站点',
      base_url: 'http://wiki.corp.local',
      kind: 'mediawiki',
      auth_type: 'header',
      headers: [{ name: 'Authorization', value: 'Bearer t-1' }],
    })
    const result = wrapper.find('[data-testid="intranet-dialog-result"]')
    expect(result.text()).toContain('连接成功')
    expect(result.text()).toContain('已连接 MediaWiki：主页面可访问')
    expect(api.put).not.toHaveBeenCalledWith('/me/intranet-sites', expect.anything())
    expect(api.put).not.toHaveBeenCalled()
  })

  it('列表行测试连接：POST /me/intranet-sites/{id}/test 并展示结果', async () => {
    vi.mocked(api.post).mockResolvedValue({ ok: false, message: '鉴权失败（401）' } as any)
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-test-1"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/intranet-sites/1/test', {})
    const res = wrapper.find('[data-testid="intranet-result-1"]')
    expect(res.text()).toContain('连接失败')
    expect(res.text()).toContain('鉴权失败（401）')
  })

  it('删除站点：确认后调用 DELETE 并刷新列表', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-delete-2"]').trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(api.del).toHaveBeenCalledWith('/me/intranet-sites/2')
    expect(vi.mocked(api.get).mock.calls.filter((c) => c[0] === '/me/intranet-sites').length).toBe(2)
    expect(ElMessage.success).toHaveBeenCalled()

    vi.mocked(ElMessageBox.confirm).mockRejectedValueOnce('cancel')
    await wrapper.find('[data-testid="intranet-delete-3"]').trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledTimes(1)
  })

  it('编辑站点改为无需鉴权：发送 headers: [] 清空旧凭据', async () => {
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="intranet-edit-1"]').trigger('click')
    await wrapper.find('[data-testid="intranet-auth-type"]').setValue('none')
    expect(wrapper.find('[data-testid="intranet-header-name-0"]').exists()).toBe(false)
    await wrapper.find('[data-testid="intranet-form"]').trigger('submit')
    await flushPromises()
    expect(vi.mocked(api.put).mock.calls[0][0]).toBe('/me/intranet-sites/1')
    expect(vi.mocked(api.put).mock.calls[0][1]).toEqual({
      name: '公司 Wiki',
      base_url: 'http://wiki.corp.local',
      kind: 'mediawiki',
      auth_type: 'none',
      headers: [],
    })
  })

  it('网络搜索卡片补充描述：配置了内网站点时 intranet_search 会注入 Agent', async () => {
    webToolsResponse = {
      enabled: true,
      provider: 'searxng',
      tools: ['web_search', 'web_fetch', 'intranet_search'],
      intranet_sites: [{ id: 1, name: '公司 Wiki', base_url: 'http://wiki.corp.local', kind: 'mediawiki', auth_type: 'header' }],
    }
    const wrapper = await mountIntranetTab()
    await wrapper.find('[data-testid="settings-tab-config"]').trigger('click')
    await flushPromises()
    const card = wrapper.find('[data-testid="web-search-status"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('`intranet_search`')
    expect(card.text()).toContain('已注入项目草稿对话、协调者对话、模型训练专家对话、执行者 Agent')
    expect(card.text()).toContain('当前已配置 1 个内网站点')
    expect(wrapper.find('[data-testid="web-search-source-note"]').text()).toBe(
      '搜索引擎由运维平台 → 网络搜索统一配置；内网站点与您的账号凭据在本页下方维护。',
    )
  })
})
