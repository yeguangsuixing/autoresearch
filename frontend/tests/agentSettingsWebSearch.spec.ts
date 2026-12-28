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
  }
})
vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { api } from '../src/api/client'
import AgentSettings from '../src/components/AgentSettings.vue'
import { ElMessage } from 'element-plus/es/components/message/index'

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

/** webToolsResponse 为 Error 时模拟接口失败（如旧后端返回 404） */
let webToolsResponse: any

function mockApi() {
  vi.mocked(api.get).mockImplementation((async (url: string) => {
    if (url === '/me/agent-presets') return { presets: [] }
    if (url === '/me/web-tools') {
      if (webToolsResponse instanceof Error) throw webToolsResponse
      return webToolsResponse
    }
    if (url === '/me/mcp-servers') return { servers: [] }
    return configState()
  }) as any)
}

async function mountSettings() {
  mockApi()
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
  vi.mocked(api.post).mockResolvedValue({} as any)
  vi.mocked(api.put).mockResolvedValue({} as any)
  vi.mocked(api.del).mockResolvedValue({ ok: true } as any)
})

describe('AgentSettings 网络搜索状态', () => {
  it('已启用（SearXNG）：显示状态徽标、工具与注入范围文案', async () => {
    webToolsResponse = {
      enabled: true,
      provider: 'searxng',
      tools: ['web_search', 'web_fetch'],
      message: '已启用网络搜索（SearXNG）与网页抓取',
    }
    const wrapper = await mountSettings()
    expect(api.get).toHaveBeenCalledWith('/me/web-tools')
    const card = wrapper.find('[data-testid="web-search-status"]')
    expect(card.exists()).toBe(true)
    const badge = wrapper.find('[data-testid="web-search-badge"]')
    expect(badge.text()).toContain('已启用')
    expect(badge.text()).toContain('SearXNG')
    const text = card.text()
    expect(text).toContain('`web_search`、`web_fetch`')
    expect(text).toContain('已注入项目草稿对话、协调者对话、模型训练专家对话、执行者 Agent')
    expect(text).toContain('搜索结果属于外部数据')
    expect(text).not.toContain('未配置搜索引擎')
  })

  it('已启用（Tavily / Brave）：徽标显示 provider 名称', async () => {
    webToolsResponse = { enabled: true, provider: 'tavily', tools: ['web_search', 'web_fetch'] }
    const wrapper = await mountSettings()
    expect(wrapper.find('[data-testid="web-search-badge"]').text()).toContain('Tavily')
    expect(wrapper.find('[data-testid="web-search-status"]').text()).toContain('`web_search`、`web_fetch`')

    webToolsResponse = { enabled: true, provider: 'brave', tools: ['web_search', 'web_fetch', 'web_fetch_extra'] }
    const wrapper2 = await mountSettings()
    expect(wrapper2.find('[data-testid="web-search-badge"]').text()).toContain('Brave')
    expect(wrapper2.find('[data-testid="web-search-status"]').text()).toContain('`web_fetch_extra`')
  })

  it('未启用：显示后端返回的 message 与「未启用」徽标', async () => {
    const msg = '未配置网络搜索：请在后端环境变量中设置 ORBIT_SEARCH_PROVIDER（searxng / tavily / brave）'
    webToolsResponse = { enabled: false, provider: '', tools: [], message: msg }
    const wrapper = await mountSettings()
    const card = wrapper.find('[data-testid="web-search-status"]')
    expect(card.exists()).toBe(true)
    expect(wrapper.find('[data-testid="web-search-badge"]').text()).toBe('未启用')
    expect(wrapper.find('[data-testid="web-search-desc"]').text()).toBe(msg)
    expect(card.text()).not.toContain('已注入项目草稿对话')
  })

  it('未启用且无 message：显示默认环境变量配置说明', async () => {
    webToolsResponse = { enabled: false, provider: '', tools: [] }
    const wrapper = await mountSettings()
    const desc = wrapper.find('[data-testid="web-search-desc"]').text()
    expect(wrapper.find('[data-testid="web-search-badge"]').text()).toBe('未启用')
    expect(desc).toContain('未配置搜索引擎')
    expect(desc).toContain('ORBIT_SEARCH_PROVIDER（searxng / tavily / brave）')
    expect(desc).toContain('ORBIT_SEARCH_API_KEY')
    expect(desc).toContain('ORBIT_SEARCH_BASE_URL')
    expect(desc).toContain('重启服务')
  })

  it('接口失败（旧后端无该接口）：静默降级，配置页正常渲染且不报错', async () => {
    webToolsResponse = new Error('Request failed: 404')
    const wrapper = await mountSettings()
    expect(wrapper.find('[data-testid="web-search-status"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="web-search-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="provider-preset-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="save-agent"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="settings-error"]').exists()).toBe(false)
    expect(ElMessage.error).not.toHaveBeenCalled()
  })

  it('响应缺少 enabled 布尔字段时视为不可用并隐藏区块', async () => {
    webToolsResponse = { provider: 'searxng', tools: [] }
    const wrapper = await mountSettings()
    expect(wrapper.find('[data-testid="web-search-status"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="provider-preset-0"]').exists()).toBe(true)
  })
})
