import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({
  path: '/wiki',
  params: {} as Record<string, string>,
  meta: { title: '接入文档' } as Record<string, any>,
})
const pushMock = vi.fn()

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return {
    ...actual,
    useRoute: () => route,
    useRouter: () => ({ push: pushMock }),
  }
})

import { api } from '../src/api/client'
import { routeLocationKey } from 'vue-router'
import router from '../src/router'
import App from '../src/App.vue'
import WikiView from '../src/views/WikiView.vue'
import { useAuthStore } from '../src/stores/auth'

const mockGet = vi.mocked(api.get)
const mockPost = vi.mocked(api.post)

function status(overrides: Record<string, any> = {}): any {
  return {
    enabled: true,
    min_severity: 'critical',
    url_host: 'hooks.example.com',
    transport: 'https',
    last_sent_at: '2026-12-25 10:05:00',
    ...overrides,
  }
}

function mountWiki() {
  return mount(WikiView)
}

function memberUser(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    name: '测试成员',
    email: 'member@example.com',
    role: 'member',
    firm_id: 1,
    firm_name: '测试企业',
    is_admin: false,
    is_platform_admin: false,
    ...overrides,
  }
}

function mountApp(user: any) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = user
  return mount(App, {
    global: {
      plugins: [pinia],
      stubs: {
        'router-view': true,
        AgentSettings: true,
        'el-select': true,
        'el-option': true,
      },
    },
  })
}

beforeEach(() => {
  route.path = '/wiki'
  route.meta = { title: '接入文档' }
  pushMock.mockReset()
  mockGet.mockReset()
  mockPost.mockReset()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('接入文档路由与导航', () => {
  it('注册 /wiki 路由，meta.title 为接入文档', () => {
    const wikiRoute = router.getRoutes().find((r) => r.path === '/wiki')
    expect(wikiRoute).toBeTruthy()
    expect(wikiRoute?.name).toBe('wiki')
    expect(wikiRoute?.meta.title).toBe('接入文档')
  })

  it('顶栏/侧栏出现接入文档入口，点击跳转 /wiki 并高亮', async () => {
    const wrapper = mountApp(memberUser())
    await flushPromises()

    const nav = wrapper.find('[data-testid="nav-wiki"]')
    expect(nav.exists()).toBe(true)
    expect(nav.text()).toContain('接入文档')
    expect(nav.classes()).toContain('on')

    await nav.trigger('click')
    await flushPromises()
    expect(pushMock).toHaveBeenCalledWith('/wiki')
    wrapper.unmount()
  })
})

describe('WikiView Webhook 状态卡片', () => {
  it('已启用时展示状态、最小级别、host 与最近成功时间', async () => {
    mockGet.mockResolvedValue(status())

    const wrapper = mountWiki()
    await flushPromises()

    expect(mockGet).toHaveBeenCalledWith('/notify-webhook/status')
    expect(wrapper.find('[data-testid="webhook-status"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="webhook-enabled"]').text()).toBe('已启用')
    expect(wrapper.find('[data-testid="webhook-min-severity"]').text()).toBe('critical')
    expect(wrapper.find('[data-testid="webhook-host"]').text()).toBe('hooks.example.com')
    expect(wrapper.find('[data-testid="webhook-last-sent"]').text()).toBe('2026-12-25 10:05:00')
    expect(wrapper.find('[data-testid="webhook-config-hint"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('未启用时展示未启用与配置指引，而不是空白', async () => {
    mockGet.mockResolvedValue(
      status({ enabled: false, url_host: '', transport: '', last_sent_at: null }),
    )

    const wrapper = mountWiki()
    await flushPromises()

    expect(wrapper.find('[data-testid="webhook-enabled"]').text()).toBe('未启用')
    expect(wrapper.find('[data-testid="webhook-min-severity"]').text()).toBe('critical')
    expect(wrapper.find('[data-testid="webhook-last-sent"]').text()).toBe('暂无记录')
    const hint = wrapper.find('[data-testid="webhook-config-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('ORBIT_NOTIFY_WEBHOOK_URL')
    expect(hint.text()).toContain('ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY')
    wrapper.unmount()
  })

  it('状态接口失败时展示错误与重试，文档正文仍然可见', async () => {
    mockGet.mockRejectedValueOnce(new Error('状态服务 503'))

    const wrapper = mountWiki()
    await flushPromises()

    const error = wrapper.find('[data-testid="webhook-status-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('状态服务 503')
    expect(wrapper.find('[data-testid="webhook-status-retry"]').exists()).toBe(true)

    const text = wrapper.text()
    expect(text).toContain('ORBIT_NOTIFY_WEBHOOK_URL')
    expect(text).toContain('"kind": "train_failed"')
    expect(text).toContain('train_failed')

    mockGet.mockResolvedValueOnce(status({ url_host: 'hooks.retry.test' }))
    await wrapper.find('[data-testid="webhook-status-retry"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="webhook-status-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="webhook-host"]').text()).toBe('hooks.retry.test')
    expect(
      mockGet.mock.calls.filter((call) => call[0] === '/notify-webhook/status'),
    ).toHaveLength(2)
    wrapper.unmount()
  })
})

describe('WikiView 发送测试通知', () => {
  beforeEach(() => {
    mockGet.mockResolvedValue(status())
  })

  it('成功时展示发送条数', async () => {
    mockPost.mockResolvedValue({ ok: true, enabled: true, sent: 1, error: '' })

    const wrapper = mountWiki()
    await flushPromises()
    await wrapper.find('[data-testid="webhook-test-btn"]').trigger('click')
    await flushPromises()

    expect(mockPost).toHaveBeenCalledWith('/notify-webhook/test')
    expect(wrapper.find('[data-testid="webhook-test-result"]').text()).toContain(
      '已发送 1 条测试通知，请检查接收端',
    )
    wrapper.unmount()
  })

  it('未配置时提示先配置环境变量', async () => {
    mockPost.mockResolvedValue({ ok: false, enabled: false, sent: 0, error: 'not configured' })

    const wrapper = mountWiki()
    await flushPromises()
    await wrapper.find('[data-testid="webhook-test-btn"]').trigger('click')
    await flushPromises()

    const result = wrapper.find('[data-testid="webhook-test-result"]').text()
    expect(result).toContain('未配置')
    expect(result).toContain('ORBIT_NOTIFY_WEBHOOK_URL')
    wrapper.unmount()
  })

  it('接收端失败时展示 error 原因', async () => {
    mockPost.mockResolvedValue({
      ok: false,
      enabled: true,
      sent: 0,
      error: 'connect ECONNREFUSED 127.0.0.1:9000',
    })

    const wrapper = mountWiki()
    await flushPromises()
    await wrapper.find('[data-testid="webhook-test-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="webhook-test-result"]').text()).toContain(
      'connect ECONNREFUSED 127.0.0.1:9000',
    )
    wrapper.unmount()
  })

  it('请求进行中禁用按钮并显示发送中', async () => {
    let resolvePost: ((value: any) => void) | undefined
    mockPost.mockReturnValue(
      new Promise((resolve) => {
        resolvePost = resolve
      }),
    )

    const wrapper = mountWiki()
    await flushPromises()
    const btn = wrapper.find('[data-testid="webhook-test-btn"]')
    await btn.trigger('click')

    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toContain('发送中')

    resolvePost?.({ ok: true, enabled: true, sent: 1, error: '' })
    await flushPromises()
    expect(btn.attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
})

describe('WikiView 文档内容', () => {
  it('包含环境变量、请求体字段、事件类型与接收端示例', async () => {
    mockGet.mockResolvedValue(status())

    const wrapper = mountWiki()
    await flushPromises()
    const text = wrapper.text()

    expect(text).toContain('ORBIT_NOTIFY_WEBHOOK_URL')
    expect(text).toContain('ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY')
    expect(text).toContain('application/json')
    expect(text).toContain('5 秒')
    expect(text).toContain('至少一次')

    expect(text).toContain('"id": 123')
    expect(text).toContain('"kind": "train_failed"')
    expect(text).toContain('"severity": "critical"')
    expect(text).toContain('"link_path": "/goals/4"')
    expect(text).toContain('"user_id": 7')

    expect(text).toContain('train_failed')
    expect(text).toContain('dispatch_failed')
    expect(text).toContain('experiment_done')
    expect(text).toContain('breeding_registered')

    expect(text).toContain('FastAPI')
    expect(text).toContain('Express')
    expect(text).toContain('uvicorn')
    expect(text).toContain('python -m http.server')
    expect(text).toContain('nc -l')
    expect(text).toContain('/notifications/read')
    expect(text).toContain('UserNotification')
    wrapper.unmount()
  })

  it('文档中的代码块可一键复制', async () => {
    mockGet.mockResolvedValue(status())
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    const wrapper = mountWiki()
    await flushPromises()
    const copyBtn = wrapper.find('[data-testid="doc-copy"]')
    expect(copyBtn.exists()).toBe(true)
    await copyBtn.trigger('click')
    await flushPromises()

    expect(writeText).toHaveBeenCalledTimes(1)
    expect(String(writeText.mock.calls[0][0])).toContain('ORBIT_NOTIFY_WEBHOOK_URL')
    expect(copyBtn.text()).toContain('已复制')
    wrapper.unmount()
  })
})

describe('WikiView 自进化提案章节', () => {
  it('目录含 #evolution 锚点，页面存在自进化提案章节且位置在通知 API 与数据库之间', async () => {
    mockGet.mockResolvedValue(status())

    const wrapper = mountWiki()
    await flushPromises()

    const toc = wrapper.find('nav.wiki-toc a[href="#evolution"]')
    expect(toc.exists()).toBe(true)
    expect(toc.text()).toContain('自进化提案')

    const section = wrapper.find('[data-testid="wiki-evolution"]')
    expect(section.exists()).toBe(true)
    expect(section.element.tagName).toBe('SECTION')
    expect(section.attributes('id')).toBe('evolution')
    expect(section.find('h2').text()).toContain('自进化提案')

    const html = wrapper.html()
    expect(html.indexOf('id="notifications-api"')).toBeLessThan(html.indexOf('id="evolution"'))
    expect(html.indexOf('id="evolution"')).toBeLessThan(html.indexOf('id="database"'))

    const text = section.text()
    expect(text).toContain('heuristic')
    expect(text).toContain('rsi/proposal-')
    expect(text).toContain('ORBIT_EVOLUTION_REPO_ROOT')
    wrapper.unmount()
  })

  it('通过 /wiki#evolution 直达时滚动到自进化章节', async () => {
    mockGet.mockResolvedValue(status())
    ;(route as any).hash = '#evolution'
    // 需挂到 document 上，document.getElementById 才能命中章节元素
    const host = document.createElement('div')
    document.body.appendChild(host)
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView')

    const wrapper = mount(WikiView, {
      attachTo: host,
      // WikiView 只在 provides 里有 routeLocationKey 时才调用 useRoute()，这里显式提供
      global: { provide: { [routeLocationKey as any]: route } as any },
    })
    await flushPromises()

    expect(scrollSpy).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
    expect(scrollSpy.mock.instances).toContain(wrapper.find('section#evolution').element)
    scrollSpy.mockRestore()
    delete (route as any).hash
    wrapper.unmount()
    host.remove()
  })
})
