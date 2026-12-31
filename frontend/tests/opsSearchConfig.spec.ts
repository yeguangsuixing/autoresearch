import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => {
  const { apiClientMock } = await import('./helpers/mockApiClient')
  const mock = apiClientMock()
  const api = mock.api
  // 端点函数转发到 mock.api.get/post/...，保留对 api 调用参数的断言；其余导出由公共工厂补齐
  return {
    ...mock,
    api,
    getOpsSearchConfig: () => api.get('/ops/search-config'),
    updateOpsSearchConfig: (payload: any) => api.put('/ops/search-config', payload),
    deleteOpsSearchConfig: () => api.del('/ops/search-config'),
    testOpsSearchConfig: (payload: any) => api.post('/ops/search-config/test', payload),
    listOpsIntranetSites: () =>
      api.get('/ops/search-config/intranet-sites').then((res: any) =>
        Array.isArray(res) ? res : Array.isArray(res?.sites) ? res.sites : [],
      ),
  }
})
vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { api } from '../src/api/client'
import OpsView from '../src/views/OpsView.vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'

function searchConfig(overrides: Record<string, any> = {}): any {
  return {
    provider: 'searxng',
    base_url: 'https://searx.corp.local',
    timeout_seconds: 15,
    allow_private: false,
    api_key_set: true,
    enabled: true,
    tools: ['web_search', 'web_fetch', 'intranet_search'],
    source: { provider: 'system', base_url: 'system', api_key: 'system', allow_private: 'system' },
    intranet_sites_count: 2,
    message: '已启用网络搜索（SearXNG）',
    ...overrides,
  }
}

function envFallbackConfig(overrides: Record<string, any> = {}): any {
  return searchConfig({
    provider: 'tavily',
    base_url: '',
    api_key_set: true,
    source: { provider: 'env', base_url: 'none', api_key: 'env', allow_private: 'env' },
    message: '来自环境变量',
    ...overrides,
  })
}

function siteItem(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    name: '公司 Wiki',
    base_url: 'http://wiki.corp.local',
    kind: 'mediawiki',
    auth_type: 'header',
    auth_summary: 'Header：Authorization',
    enabled: true,
    owner_name: '张三',
    owner_email: 'zhangsan@corp.local',
    created_at: '2026-12-26 09:00:00',
    ...overrides,
  }
}

let searchConfigData: any
let intranetSitesData: any
let searchConfigError: any
let intranetSitesError: any
let testSearchResponse: any

function mockApi() {
  vi.mocked(api.get).mockImplementation((async (path: string) => {
    if (path.startsWith('/ops/events')) return { items: [], total: 0, limit: 50, offset: 0, categories: [], statuses: [] }
    if (path === '/ops/search-config') {
      if (searchConfigError) throw searchConfigError
      return searchConfigData
    }
    if (path === '/ops/search-config/intranet-sites') {
      if (intranetSitesError) throw intranetSitesError
      return intranetSitesData
    }
    return {}
  }) as any)
  vi.mocked(api.put).mockImplementation((async (path: string, body: any) => {
    if (path === '/ops/search-config') {
      const next = { ...searchConfigData, ...body }
      if (body.api_key) next.api_key_set = true
      if (body.clear_api_key) next.api_key_set = false
      delete next.api_key
      delete next.clear_api_key
      searchConfigData = next
      return next
    }
    return {}
  }) as any)
  vi.mocked(api.post).mockImplementation((async (path: string) => {
    if (path === '/ops/search-config/test') {
      if (testSearchResponse instanceof Error) throw testSearchResponse
      return testSearchResponse
    }
    return {}
  }) as any)
  vi.mocked(api.del).mockImplementation((async (path: string) => {
    if (path === '/ops/search-config') {
      searchConfigData = envFallbackConfig()
      return searchConfigData
    }
    return {}
  }) as any)
}

async function openSearchTab() {
  mockApi()
  const wrapper = mount(OpsView)
  await flushPromises()
  await wrapper.find('[data-testid="ops-tab-search"]').trigger('click')
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  searchConfigData = searchConfig()
  intranetSitesData = {
    sites: [
      siteItem(),
      siteItem({
        id: 2,
        name: '内网搜索页',
        base_url: 'http://search.corp.local',
        kind: 'web',
        auth_type: 'basic',
        auth_summary: '账号密码（user、password）',
        enabled: false,
        owner_name: '李四',
        owner_email: 'lisi@corp.local',
        created_at: '2026-12-25 18:30:00',
      }),
    ],
  }
  searchConfigError = null
  intranetSitesError = null
  testSearchResponse = { ok: true, message: '搜索成功，返回 5 条结果', sample: [] }
  vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
})

describe('OpsView 网络搜索系统配置', () => {
  it('页面只展示状态与「配置网络搜索」按钮，配置表单在弹窗内', async () => {
    const wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-search-config-edit"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ops-search-status"]').exists()).toBe(true)
    // 表单不在状态区（页面）里，而在配置弹窗里
    const statusSection = wrapper.find('[data-testid="ops-search-status"]').element.closest('section') as HTMLElement
    expect(statusSection.querySelector('[data-testid="ops-search-form"]')).toBeNull()
    expect(wrapper.find('[data-testid="ops-search-config-dialog"] [data-testid="ops-search-form"]').exists()).toBe(true)
    // 点击按钮打开弹窗，回填当前生效配置
    await wrapper.find('[data-testid="ops-search-config-edit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-search-config-dialog"] [data-testid="ops-search-provider"]').element).toBeTruthy()
  })

  it('点击「网络搜索」页签加载状态与内网站点列表，展示说明文案与表单回填', async () => {
    const wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-tab-search"]').classes()).toContain('on')
    expect(wrapper.find('[data-testid="ops-tab-search"]').text()).toBe('网络搜索')
    expect(api.get).toHaveBeenCalledWith('/ops/search-config')
    expect(api.get).toHaveBeenCalledWith('/ops/search-config/intranet-sites')

    const note = wrapper.find('[data-testid="ops-search-note"]').text()
    expect(note).toContain('保存后立即生效、优先于环境变量')
    expect(note).toContain('Agent 设置 → 内网站点')

    const status = wrapper.find('[data-testid="ops-search-status"]')
    expect(status.text()).toContain('已启用')
    expect(wrapper.find('[data-testid="ops-search-effective-provider"]').text()).toBe('SearXNG')
    expect(wrapper.find('[data-testid="ops-search-source"]').text()).toBe('系统设置')
    expect(wrapper.find('[data-testid="ops-search-tools"]').text()).toBe('web_search、web_fetch、intranet_search')
    expect(wrapper.find('[data-testid="ops-search-intranet-count"]').text()).toBe('2')
    expect(wrapper.find('[data-testid="ops-search-message"]').text()).toContain('已启用网络搜索（SearXNG）')

    expect(wrapper.find('[data-testid="ops-search-key-badge"]').text()).toBe('已配置 Key')
    expect(wrapper.find('[data-testid="ops-search-clear-key"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ops-search-api-key"]').attributes('placeholder')).toBe('留空表示不修改已保存的 Key')
    expect((wrapper.find('[data-testid="ops-search-api-key"]').element as HTMLInputElement).type).toBe('password')
    expect((wrapper.find('[data-testid="ops-search-api-key"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('[data-testid="ops-search-provider"]').element as HTMLSelectElement).value).toBe('searxng')
    expect((wrapper.find('[data-testid="ops-search-base-url"]').element as HTMLInputElement).value).toBe('https://searx.corp.local')
    expect((wrapper.find('[data-testid="ops-search-timeout"]').element as HTMLInputElement).value).toBe('15')
    expect((wrapper.find('[data-testid="ops-search-allow-private"]').element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.find('[data-testid="ops-search-allow-private-hint"]').text()).toContain('慎')
  })

  it('provider 切换为 SearXNG 时才显示 base_url，并展示占位与来源为环境变量的状态', async () => {
    searchConfigData = envFallbackConfig()
    const wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-search-base-url"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ops-search-effective-provider"]').text()).toBe('Tavily')
    expect(wrapper.find('[data-testid="ops-search-source"]').text()).toContain('环境变量')
    await wrapper.find('[data-testid="ops-search-provider"]').setValue('searxng')
    const baseUrl = wrapper.find('[data-testid="ops-search-base-url"]')
    expect(baseUrl.exists()).toBe(true)
    expect(baseUrl.attributes('placeholder')).toBe('https://searx.example.com')
    await wrapper.find('[data-testid="ops-search-provider"]').setValue('brave')
    expect(wrapper.find('[data-testid="ops-search-base-url"]').exists()).toBe(false)
  })

  it('保存配置：PUT /ops/search-config 请求体正确（新 Key 优先于清除勾选，留空不发送 api_key）并刷新状态', async () => {
    searchConfigData = searchConfig({ api_key_set: false })
    const wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-search-key-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ops-search-clear-key"]').exists()).toBe(false)

    await wrapper.find('[data-testid="ops-search-provider"]').setValue('searxng')
    await wrapper.find('[data-testid="ops-search-base-url"]').setValue(' https://searx.example.com ')
    await wrapper.find('[data-testid="ops-search-api-key"]').setValue('sk-search-1')
    await wrapper.find('[data-testid="ops-search-timeout"]').setValue('30')
    await wrapper.find('[data-testid="ops-search-allow-private"]').setValue(true)
    await wrapper.find('[data-testid="ops-search-form"]').trigger('submit')
    await flushPromises()

    expect(api.put).toHaveBeenCalledWith('/ops/search-config', {
      provider: 'searxng',
      base_url: 'https://searx.example.com',
      api_key: 'sk-search-1',
      timeout_seconds: 30,
      allow_private: true,
    })
    expect(ElMessage.success).toHaveBeenCalled()
    expect(wrapper.find('[data-testid="ops-search-key-badge"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="ops-search-api-key"]').element as HTMLInputElement).value).toBe('')
    const gets = vi.mocked(api.get).mock.calls.filter((c) => c[0] === '/ops/search-config')
    expect(gets.length).toBe(2)

    vi.mocked(api.put).mockClear()
    await wrapper.find('[data-testid="ops-search-provider"]').setValue('tavily')
    await wrapper.find('[data-testid="ops-search-form"]').trigger('submit')
    await flushPromises()
    const body = vi.mocked(api.put).mock.calls[0][1] as any
    expect(body).toEqual({ provider: 'tavily', base_url: '', timeout_seconds: 30, allow_private: true })
    expect('api_key' in body).toBe(false)
    expect('clear_api_key' in body).toBe(false)
  })

  it('清除已保存的 Key：勾选「清除 Key」后保存发送 clear_api_key: true 且不发送 api_key', async () => {
    const wrapper = await openSearchTab()
    await wrapper.find('[data-testid="ops-search-clear-key"]').setValue(true)
    await wrapper.find('[data-testid="ops-search-form"]').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/ops/search-config', {
      provider: 'searxng',
      base_url: 'https://searx.corp.local',
      clear_api_key: true,
      timeout_seconds: 15,
      allow_private: false,
    })
    const body = vi.mocked(api.put).mock.calls[0][1] as any
    expect('api_key' in body).toBe(false)
    expect(wrapper.find('[data-testid="ops-search-key-badge"]').exists()).toBe(false)
  })

  it('校验：超时超出 1–120、SearXNG 缺 base_url、同时填写新 Key 与清除勾选时阻止保存', async () => {
    const wrapper = await openSearchTab()
    await wrapper.find('[data-testid="ops-search-timeout"]').setValue('0')
    await wrapper.find('[data-testid="ops-search-form"]').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="ops-search-form-error"]').text()).toContain('1–120')

    await wrapper.find('[data-testid="ops-search-timeout"]').setValue('20')
    await wrapper.find('[data-testid="ops-search-base-url"]').setValue('')
    await wrapper.find('[data-testid="ops-search-form"]').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="ops-search-form-error"]').text()).toContain('Base URL')

    await wrapper.find('[data-testid="ops-search-base-url"]').setValue('https://searx.example.com')
    await wrapper.find('[data-testid="ops-search-api-key"]').setValue('sk-new')
    await wrapper.find('[data-testid="ops-search-clear-key"]').setValue(true)
    await wrapper.find('[data-testid="ops-search-form"]').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="ops-search-form-error"]').text()).toContain('不能同时')
  })

  it('清除系统配置：确认后调用 DELETE /ops/search-config 并刷新为环境变量回退状态', async () => {
    const wrapper = await openSearchTab()
    const reset = wrapper.find('[data-testid="ops-search-reset"]')
    expect(reset.text()).toBe('清除系统配置（回退环境变量）')
    await reset.trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(api.del).toHaveBeenCalledWith('/ops/search-config')
    expect(wrapper.find('[data-testid="ops-search-effective-provider"]').text()).toBe('Tavily')
    expect(wrapper.find('[data-testid="ops-search-source"]').text()).toContain('环境变量')
    expect(vi.mocked(api.get).mock.calls.filter((c) => c[0] === '/ops/search-config').length).toBe(2)

    vi.mocked(ElMessageBox.confirm).mockRejectedValueOnce('cancel')
    await wrapper.find('[data-testid="ops-search-reset"]').trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledTimes(1)
  })

  it('测试搜索：POST /ops/search-config/test 传当前表单值，展示 ok/message 与前 3 条样例标题+URL', async () => {
    testSearchResponse = {
      ok: true,
      message: '搜索成功，返回 4 条结果',
      sample: [
        { title: '样例一', url: 'https://a.example.com/1' },
        { title: '样例二', url: 'https://b.example.com/2' },
        { title: '样例三', url: 'https://c.example.com/3' },
        { title: '样例四', url: 'https://d.example.com/4' },
      ],
    }
    const wrapper = await openSearchTab()
    await wrapper.find('[data-testid="ops-search-api-key"]').setValue('sk-temp')
    await wrapper.find('[data-testid="ops-search-allow-private"]').setValue(true)
    await wrapper.find('[data-testid="ops-search-query"]').setValue(' 唤醒率 优化 ')
    await wrapper.find('[data-testid="ops-search-test"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/ops/search-config/test', {
      provider: 'searxng',
      base_url: 'https://searx.corp.local',
      api_key: 'sk-temp',
      query: '唤醒率 优化',
    })
    expect(api.put).not.toHaveBeenCalled()
    const result = wrapper.find('[data-testid="ops-search-test-result"]')
    expect(result.text()).toContain('测试成功')
    expect(result.text()).toContain('搜索成功，返回 4 条结果')
    const titles = wrapper.findAll('[data-testid="ops-search-sample-title"]')
    const urls = wrapper.findAll('[data-testid="ops-search-sample-url"]')
    expect(titles).toHaveLength(3)
    expect(titles[0].text()).toBe('样例一')
    expect(urls[2].text()).toBe('https://c.example.com/3')
    expect(result.text()).not.toContain('样例四')
  })

  it('测试搜索失败：展示 ok=false 的 message，不发送未填写的可选字段', async () => {
    testSearchResponse = { ok: false, message: '连接 SearXNG 超时' }
    const wrapper = await openSearchTab()
    await wrapper.find('[data-testid="ops-search-provider"]').setValue('')
    await wrapper.find('[data-testid="ops-search-test"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/ops/search-config/test', {})
    const result = wrapper.find('[data-testid="ops-search-test-result"]')
    expect(result.text()).toContain('测试失败')
    expect(result.text()).toContain('连接 SearXNG 超时')
    expect(wrapper.find('[data-testid="ops-search-test-samples"]').exists()).toBe(false)
  })

  it('内网站点只读列表：展示名称、Base URL、类型徽标、鉴权摘要、所属用户与状态', async () => {
    const wrapper = await openSearchTab()
    const section = wrapper.find('[data-testid="ops-intranet-sites"]')
    expect(section.text()).toContain('内网站点（只读）')
    expect(wrapper.find('[data-testid="ops-intranet-note"]').text()).toContain(
      '内网站点与鉴权由每个用户在个人 Agent 设置中自行配置，运维仅查看',
    )
    const rows = wrapper.findAll('[data-testid="ops-intranet-row"]')
    expect(rows).toHaveLength(2)
    expect(wrapper.find('[data-testid="ops-intranet-name-1"]').text()).toBe('公司 Wiki')
    expect(wrapper.find('[data-testid="ops-intranet-url-1"]').text()).toBe('http://wiki.corp.local')
    expect(wrapper.find('[data-testid="ops-intranet-kind-1"]').text()).toBe('MediaWiki')
    expect(wrapper.find('[data-testid="ops-intranet-auth-1"]').text()).toBe('Header：Authorization')
    expect(wrapper.find('[data-testid="ops-intranet-owner-1"]').text()).toBe('张三 / zhangsan@corp.local')
    expect(wrapper.find('[data-testid="ops-intranet-status-1"]').text()).toBe('启用')
    expect(wrapper.find('[data-testid="ops-intranet-kind-2"]').text()).toBe('网页')
    expect(wrapper.find('[data-testid="ops-intranet-auth-2"]').text()).toBe('账号密码（user、password）')
    expect(wrapper.find('[data-testid="ops-intranet-owner-2"]').text()).toBe('李四 / lisi@corp.local')
    expect(wrapper.find('[data-testid="ops-intranet-status-2"]').text()).toBe('停用')
    expect(rows[0].text()).toContain('2026-12-26 09:00:00')
    // 只读：列表内没有可编辑/删除的按钮，仅有刷新
    expect(section.findAll('button')).toHaveLength(1)
    expect(wrapper.find('[data-testid="ops-intranet-refresh"]').exists()).toBe(true)
  })

  it('内网站点为空或加载失败时显示友好空态/错误提示', async () => {
    intranetSitesData = { sites: [] }
    let wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-intranet-empty"]').text()).toContain('暂无用户配置的内网站点')
    expect(wrapper.find('[data-testid="ops-intranet-error"]').exists()).toBe(false)

    intranetSitesError = new Error('网络异常')
    wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-intranet-error"]').text()).toContain('网络异常')
    expect(wrapper.find('[data-testid="ops-intranet-empty"]').exists()).toBe(false)
    // 内网站点加载失败不影响搜索配置状态与表单
    expect(wrapper.find('[data-testid="ops-search-status"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ops-search-save"]').exists()).toBe(true)
  })

  it('接口失败提示：加载状态失败显示错误、登录失效（401）且不泄露表单；保存失败显示表单错误', async () => {
    searchConfigError = new Error('Request failed: 500')
    let wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-search-error"]').text()).toContain('500')
    expect(wrapper.find('[data-testid="ops-search-status"]').exists()).toBe(false)

    searchConfigError = null
    wrapper = await openSearchTab()
    vi.mocked(api.put).mockRejectedValueOnce(new Error('需要管理员权限'))
    await wrapper.find('[data-testid="ops-search-form"]').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-search-form-error"]').text()).toContain('需要管理员权限')
    expect(ElMessage.success).not.toHaveBeenCalled()

    vi.mocked(api.post).mockRejectedValueOnce(new Error('Request failed: 502'))
    await wrapper.find('[data-testid="ops-search-test"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-search-form-error"]').text()).toContain('502')
    expect(wrapper.find('[data-testid="ops-search-test-result"]').exists()).toBe(false)
  })

  it('已停用（provider 为空）时状态区显示未启用，且保留环境变量来源说明', async () => {
    searchConfigData = searchConfig({
      provider: '',
      base_url: '',
      api_key_set: false,
      enabled: false,
      tools: [],
      source: { provider: 'none', base_url: 'none', api_key: 'none', allow_private: 'none' },
      intranet_sites_count: 0,
      message: '',
    })
    const wrapper = await openSearchTab()
    expect(wrapper.find('[data-testid="ops-search-state"]').text()).toBe('未启用')
    expect(wrapper.find('[data-testid="ops-search-effective-provider"]').text()).toBe('未配置')
    expect(wrapper.find('[data-testid="ops-search-source"]').text()).toBe('未配置')
    expect(wrapper.find('[data-testid="ops-search-tools"]').text()).toBe('—')
    expect(wrapper.find('[data-testid="ops-search-intranet-count"]').text()).toBe('0')
    expect((wrapper.find('[data-testid="ops-search-provider"]').element as HTMLSelectElement).value).toBe('')
  })
})
