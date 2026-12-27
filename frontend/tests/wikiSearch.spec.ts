import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

// 注意：不 mock vue-router，改用真实的内存路由（createMemoryHistory），
// 这样 useRoute/useRouter 与 ?q= 直达、地址栏同步都按真实行为校验。
import { ElMessage } from 'element-plus/es/components/message/index'
import { api, getWikiSections, searchWiki } from '../src/api/client'
import type { WikiSearchResult, WikiSearchResponse } from '../src/api/types'
import WikiView from '../src/views/WikiView.vue'

const mockApiGet = vi.mocked(api.get)
const mockSections = vi.mocked(getWikiSections)
const mockSearch = vi.mocked(searchWiki)
const mockInfo = vi.mocked(ElMessage.info)

function webhookStatus(): any {
  return {
    enabled: true,
    min_severity: 'critical',
    url_host: 'hooks.example.com',
    transport: 'https',
    last_sent_at: '2026-12-25 10:05:00',
  }
}

function dbInfo(): any {
  return {
    dialect: 'sqlite',
    driver: 'sqlite3',
    version: 'SQLite 3.45.1',
    database: 'orbit.db',
  }
}

function sectionsResponse() {
  return {
    sections: [
      { id: 'overview', title: '概览', summary: '通知中心概览', doc_count: 1 },
      { id: 'webhook', title: 'Webhook 接入', summary: 'Webhook 说明', doc_count: 3 },
      { id: 'database', title: '数据库（PostgreSQL）', summary: '数据库切换', doc_count: 2 },
    ],
  }
}

function hit(overrides: Partial<WikiSearchResult> = {}): WikiSearchResult {
  return {
    id: 'webhook-1',
    title: 'Webhook 接入',
    section: 'webhook',
    anchor: 'webhook',
    snippet: '在 Orbit 服务进程的环境变量中设置 Webhook 地址',
    score: 0.92,
    matched_in: ['title', 'body'],
    ...overrides,
  }
}

function searchResponse(results: WikiSearchResult[], query = 'webhook'): WikiSearchResponse {
  return { query, total: results.length, results }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function apiError(status: number, detail: string) {
  const err: any = new Error(detail)
  err.status = status
  err.detail = detail
  return err
}

const DummyRouteComponent = { render: () => null }

interface MountWikiOptions {
  /** 挂到 document.body（gotoResult 通过 document.getElementById 定位真实章节元素时需要） */
  attach?: boolean
  /** 初始进入的 URL（用于 ?q=xxx 直达测试） */
  url?: string
}

async function mountWiki(opts: MountWikiOptions = {}) {
  const router: Router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/wiki', name: 'wiki', component: DummyRouteComponent },
      { path: '/:pathMatch(.*)*', component: DummyRouteComponent },
    ],
  })
  await router.push(opts.url || '/wiki')
  await router.isReady()
  const replaceSpy = vi.spyOn(router, 'replace')
  const wrapper = mount(WikiView, {
    global: { plugins: [router] },
    ...(opts.attach ? { attachTo: document.body } : {}),
  })
  await flushPromises()
  return { wrapper, router, replaceSpy }
}

/** 在已挂载的 WikiView DOM 中按 id 查找元素（不挂到 document.body，避免不同用例间重复 id） */
function elById(wrapper: { element: Element }, id: string): HTMLElement | null {
  return wrapper.element.querySelector(`#${id}`) as HTMLElement | null
}

async function typeQuery(wrapper: ReturnType<typeof mount>, q: string) {
  const input = wrapper.find('[data-testid="wiki-search-input"]')
  await input.setValue(q)
  return input
}

beforeEach(() => {
  mockApiGet.mockReset()
  mockApiGet.mockImplementation(((path: string) => {
    if (path === '/notify-webhook/status') return Promise.resolve(webhookStatus())
    if (path === '/system/database') return Promise.resolve(dbInfo())
    return Promise.resolve(null)
  }) as any)
  mockSections.mockReset()
  mockSections.mockResolvedValue(sectionsResponse())
  mockSearch.mockReset()
  mockInfo.mockReset()
  document.body.innerHTML = ''
  // setup.ts 只在缺失时兜底 scrollIntoView；这里恢复为无害的 vi.fn() 实现，
  // 避免 vi.restoreAllMocks() 撤销某个用例的 spy 后原型上残留空函数标记
  ;(Element.prototype as any).scrollIntoView = vi.fn()
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('WikiView 本地检索：初始加载', () => {
  it('加载 sections 后显示搜索框与章节下拉（默认「全部章节」）', async () => {
    const { wrapper } = await mountWiki()

    expect(mockSections).toHaveBeenCalledTimes(1)
    const input = wrapper.find('[data-testid="wiki-search-input"]')
    expect(input.exists()).toBe(true)
    expect(wrapper.find('[data-testid="wiki-search-bar"]').exists()).toBe(true)

    const select = wrapper.find('[data-testid="wiki-search-section"]')
    expect(select.exists()).toBe(true)
    const options = select.findAll('option')
    expect(options).toHaveLength(4)
    expect(options[0].text()).toBe('全部章节')
    expect(options[1].text()).toBe('概览')
    expect(options[2].text()).toBe('Webhook 接入')
    expect(options[3].text()).toBe('数据库（PostgreSQL）')
    // 未搜索前不显示结果面板
    expect(wrapper.find('[data-testid="wiki-search-results"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('旧后端 404（/sections 不存在）时隐藏搜索框且不报错，文档正文仍可见', async () => {
    mockSections.mockRejectedValue(apiError(404, 'Not Found'))
    const consoleError = vi.spyOn(console, 'error')

    const { wrapper } = await mountWiki()

    expect(wrapper.find('[data-testid="wiki-search-bar"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="wiki-search-input"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="wiki-search-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('ORBIT_NOTIFY_WEBHOOK_URL')
    expect(consoleError).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('WikiView 本地检索：搜索与结果', () => {
  it('回车触发 searchWiki（带 limit=10），渲染结果数量、标题、章节与 <mark> 高亮片段', async () => {
    mockSearch.mockResolvedValue(
      searchResponse([
        hit({ id: 1, title: 'Webhook 接入', section: 'webhook', anchor: 'webhook' }),
        hit({
          id: 2,
          title: '状态与测试',
          section: 'status',
          anchor: 'status',
          snippet: '点击「发送测试通知」调用 POST /notify-webhook/test',
        }),
      ]),
    )

    const { wrapper, replaceSpy } = await mountWiki()
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(mockSearch).toHaveBeenCalledTimes(1)
    expect(mockSearch).toHaveBeenCalledWith('webhook', { limit: 10, section: undefined })

    const results = wrapper.findAll('[data-testid="wiki-search-result"]')
    expect(results).toHaveLength(2)
    expect(results[0].find('.wiki-search-title').text()).toBe('Webhook 接入')
    // 章节 id 映射为章节标题
    expect(results[0].find('.wiki-search-badge').text()).toBe('Webhook 接入')
    // 未知章节回退显示章节 id
    expect(results[1].find('.wiki-search-badge').text()).toBe('status')
    expect(results[1].find('.wiki-search-title').text()).toBe('状态与测试')
    expect(results[1].find('.wiki-search-snippet mark').text()).toBe('webhook')

    // 地址栏 query 同步写回
    expect(replaceSpy).toHaveBeenCalledWith({
      path: '/wiki',
      query: { q: 'webhook' },
    })
    wrapper.unmount()
  })

  it('snippet 中的 HTML 被转义，不会作为标签渲染；高亮只产生 <mark>', async () => {
    mockSearch.mockResolvedValue(
      searchResponse([
        hit({
          snippet: '<img src=x onerror=alert(1)> webhook <script>alert("x")</script> & A&B',
        }),
      ]),
    )

    const { wrapper } = await mountWiki()
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    const snippet = wrapper.find('.wiki-search-snippet')
    expect(snippet.find('img').exists()).toBe(false)
    expect(snippet.find('script').exists()).toBe(false)
    expect(snippet.html()).toContain('&lt;img src=x onerror=alert(1)&gt;')
    expect(snippet.html()).toContain('&lt;script&gt;')
    expect(snippet.html()).toContain('&amp;')
    const marks = snippet.findAll('mark')
    expect(marks.length).toBeGreaterThanOrEqual(1)
    expect(marks.every((m) => m.text().toLowerCase() === 'webhook')).toBe(true)
    // 仅关键字被 <mark> 包裹，其它文本保持纯文本
    expect(snippet.text()).toContain('<img src=x onerror=alert(1)> webhook')
    wrapper.unmount()
  })

  it('请求进行中显示 loading，返回后显示结果', async () => {
    const pending = deferred<WikiSearchResponse>()
    mockSearch.mockReturnValue(pending.promise)

    const { wrapper } = await mountWiki()
    const input = await typeQuery(wrapper, 'PostgreSQL')
    await input.trigger('keydown', { key: 'Enter' })
    await nextTick()

    const panel = wrapper.find('[data-testid="wiki-search-results"]')
    expect(panel.exists()).toBe(true)
    expect(wrapper.find('[data-testid="wiki-search-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="wiki-search-loading"]').text()).toContain('搜索中')
    expect(wrapper.findAll('[data-testid="wiki-search-result"]')).toHaveLength(0)

    pending.resolve(
      searchResponse(
        [hit({ title: '数据库（PostgreSQL）', section: 'database', anchor: 'database' })],
        'PostgreSQL',
      ),
    )
    await flushPromises()

    expect(wrapper.find('[data-testid="wiki-search-loading"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="wiki-search-result"]')).toHaveLength(1)
    expect(wrapper.find('.wiki-search-title').text()).toBe('数据库（PostgreSQL）')
    wrapper.unmount()
  })

  it('无结果时显示空状态', async () => {
    mockSearch.mockResolvedValue(searchResponse([], 'zzz-no-match'))

    const { wrapper } = await mountWiki()
    const input = await typeQuery(wrapper, 'zzz-no-match')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(wrapper.find('[data-testid="wiki-search-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="wiki-search-empty"]').text()).toContain('没有找到')
    expect(wrapper.findAll('[data-testid="wiki-search-result"]')).toHaveLength(0)
    expect(wrapper.find('[data-testid="wiki-search-error"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('搜索接口 500 时显示错误信息与重试按钮，重试可恢复', async () => {
    mockSearch.mockRejectedValueOnce(apiError(500, 'search backend exploded'))

    const { wrapper } = await mountWiki()
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    const error = wrapper.find('[data-testid="wiki-search-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('search backend exploded')
    // 500 不隐藏搜索框
    expect(wrapper.find('[data-testid="wiki-search-input"]').exists()).toBe(true)

    mockSearch.mockResolvedValueOnce(searchResponse([hit()]))
    await wrapper.find('[data-testid="wiki-search-retry"]').trigger('click')
    await flushPromises()

    expect(mockSearch).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="wiki-search-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="wiki-search-result"]')).toHaveLength(1)
    wrapper.unmount()
  })
})

describe('WikiView 本地检索：章节筛选与清除', () => {
  it('选择章节后带上 section 参数重新搜索', async () => {
    mockSearch.mockResolvedValue(searchResponse([hit()]))

    const { wrapper, replaceSpy } = await mountWiki()
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(mockSearch).toHaveBeenLastCalledWith('webhook', { limit: 10, section: undefined })

    const select = wrapper.find('[data-testid="wiki-search-section"]')
    await select.setValue('webhook')
    await flushPromises()

    expect(mockSearch).toHaveBeenCalledTimes(2)
    expect(mockSearch).toHaveBeenLastCalledWith('webhook', { limit: 10, section: 'webhook' })
    // URL 同步带上 section
    expect(replaceSpy).toHaveBeenLastCalledWith({
      path: '/wiki',
      query: { q: 'webhook', section: 'webhook' },
    })
    wrapper.unmount()
  })

  it('清除按钮清空输入与结果并隐藏结果面板', async () => {
    mockSearch.mockResolvedValue(searchResponse([hit()]))

    const { wrapper, replaceSpy } = await mountWiki()
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.findAll('[data-testid="wiki-search-result"]')).toHaveLength(1)

    const clearBtn = wrapper.find('[data-testid="wiki-search-clear"]')
    expect(clearBtn.exists()).toBe(true)
    await clearBtn.trigger('click')
    await flushPromises()

    expect((wrapper.find('[data-testid="wiki-search-input"]').element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="wiki-search-clear"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="wiki-search-results"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="wiki-search-result"]')).toHaveLength(0)
    // 清空后不触发新的搜索
    expect(mockSearch).toHaveBeenCalledTimes(1)
    // URL query 也被清空
    expect(replaceSpy).toHaveBeenLastCalledWith({ path: '/wiki', query: {} })
    wrapper.unmount()
  })
})

describe('WikiView 本地检索：键盘与点击跳转', () => {
  function results() {
    return searchResponse([
      hit({ id: 'r1', title: '概览', section: 'overview', anchor: 'overview' }),
      hit({ id: 'r2', title: 'Webhook 接入', section: 'webhook', anchor: 'webhook' }),
      hit({ id: 'r3', title: '数据库', section: 'database', anchor: 'database' }),
    ])
  }

  it('ArrowDown / ArrowUp 移动选中项，Enter 跳转到选中项', async () => {
    mockSearch.mockResolvedValue(results())
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView')

    const { wrapper } = await mountWiki({ attach: true })
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    const items = () => wrapper.findAll('[data-testid="wiki-search-result"]')
    expect(items().some((i) => i.classes().includes('wiki-search-active'))).toBe(false)

    // 第一次 ArrowDown：选中 idx 0；第二次：idx 1
    await input.trigger('keydown', { key: 'ArrowDown' })
    expect(items()[0].classes()).toContain('wiki-search-active')
    await input.trigger('keydown', { key: 'ArrowDown' })
    expect(items()[1].classes()).toContain('wiki-search-active')
    expect(items()[0].classes()).not.toContain('wiki-search-active')
    // 再按 ArrowDown 停在最后一项
    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'ArrowDown' })
    expect(items()[2].classes()).toContain('wiki-search-active')
    // ArrowUp 回到 idx 1
    await input.trigger('keydown', { key: 'ArrowUp' })
    expect(items()[1].classes()).toContain('wiki-search-active')

    // Enter 跳转选中项（webhook 章节），不重新搜索
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(mockSearch).toHaveBeenCalledTimes(1)
    const target = document.getElementById('webhook') as HTMLElement
    expect(target).toBeTruthy()
    expect(target).toBe(elById(wrapper, 'webhook'))
    expect(scrollSpy).toHaveBeenCalledTimes(1)
    expect(scrollSpy.mock.contexts[0]).toBe(target)
    expect(target.classList.contains('wiki-search-hit')).toBe(true)
    expect(mockInfo).not.toHaveBeenCalled()
    // 跳转后收起面板
    expect(wrapper.find('[data-testid="wiki-search-results"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('点击结果滚动到 anchor 并短暂高亮 wiki-search-hit，2 秒后移除', async () => {
    mockSearch.mockResolvedValue(results())
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView')

    const { wrapper } = await mountWiki({ attach: true })
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    const second = wrapper.findAll('[data-testid="wiki-search-result"]')[1]
    await second.trigger('click')
    await flushPromises()

    const target = document.getElementById('webhook') as HTMLElement
    expect(scrollSpy).toHaveBeenCalledTimes(1)
    expect(scrollSpy.mock.contexts[0]).toBe(target)
    expect(scrollSpy).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
    expect(target.classList.contains('wiki-search-hit')).toBe(true)
    expect(mockInfo).not.toHaveBeenCalled()

    // 2 秒内保持高亮，到期后移除（使用真实计时器，避免与 flushPromises 内部定时器互相影响）
    await new Promise((r) => setTimeout(r, 1900))
    expect(target.classList.contains('wiki-search-hit')).toBe(true)
    await new Promise((r) => setTimeout(r, 250))
    expect(target.classList.contains('wiki-search-hit')).toBe(false)
    wrapper.unmount()
  })

  it('anchor 找不到时退化到章节并 ElMessage.info 提示；章节也找不到时提示未能定位', async () => {
    mockSearch.mockResolvedValue(
      searchResponse([
        hit({ id: 'x1', title: '已移动的小节', section: 'webhook', anchor: 'moved-heading-slug' }),
        hit({ id: 'x2', title: '已删除的章节', section: 'no-such-section', anchor: 'no-such-anchor' }),
      ]),
    )
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView')

    const { wrapper } = await mountWiki({ attach: true })
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    // 1) anchor 不存在：落到 section#webhook 并提示
    await wrapper.findAll('[data-testid="wiki-search-result"]')[0].trigger('click')
    await flushPromises()

    const sectionEl = document.getElementById('webhook') as HTMLElement
    expect(scrollSpy).toHaveBeenCalledTimes(1)
    expect(scrollSpy.mock.contexts[0]).toBe(sectionEl)
    expect(sectionEl.classList.contains('wiki-search-hit')).toBe(true)
    expect(mockInfo).toHaveBeenCalledTimes(1)
    expect(mockInfo).toHaveBeenCalledWith('该章节位置已变化，已定位到章节顶部')

    // 2) anchor 与 section 都不存在：不滚动，仍提示用户
    mockSearch.mockResolvedValue(
      searchResponse([
        hit({ id: 'x2', title: '已删除的章节', section: 'no-such-section', anchor: 'no-such-anchor' }),
      ]),
    )
    const input2 = wrapper.find('[data-testid="wiki-search-input"]')
    await input2.setValue('missing')
    await input2.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await wrapper.findAll('[data-testid="wiki-search-result"]')[0].trigger('click')
    await flushPromises()

    expect(scrollSpy).toHaveBeenCalledTimes(1)
    expect(mockInfo).toHaveBeenCalledTimes(2)
    expect(String(mockInfo.mock.calls[1][0])).toContain('未能')
    wrapper.unmount()
  })

  it('anchor 带 # 前缀时也能正确定位（前端统一剥离前导 #）', async () => {
    mockSearch.mockResolvedValue(
      searchResponse([hit({ id: 'h1', title: '概览', section: 'overview', anchor: '#overview' })]),
    )
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView')

    const { wrapper } = await mountWiki({ attach: true })
    const input = await typeQuery(wrapper, 'overview')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await wrapper.findAll('[data-testid="wiki-search-result"]')[0].trigger('click')
    await flushPromises()

    const target = document.getElementById('overview') as HTMLElement
    expect(scrollSpy).toHaveBeenCalledTimes(1)
    expect(scrollSpy.mock.contexts[0]).toBe(target)
    expect(mockInfo).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('WikiView 本地检索：URL query 直达', () => {
  it('进入页面时 URL 带 ?q=xxx 自动搜索并回填输入框', async () => {
    mockSearch.mockResolvedValue(
      searchResponse(
        [
          hit({
            id: 'd1',
            title: '数据库（PostgreSQL）',
            section: 'database',
            anchor: 'database',
            snippet: '切换到 PostgreSQL',
          }),
        ],
        'PostgreSQL',
      ),
    )

    const { wrapper } = await mountWiki({ url: '/wiki?q=PostgreSQL' })
    await flushPromises()

    expect(mockSearch).toHaveBeenCalledTimes(1)
    expect(mockSearch).toHaveBeenCalledWith('PostgreSQL', { limit: 10, section: undefined })
    expect((wrapper.find('[data-testid="wiki-search-input"]').element as HTMLInputElement).value).toBe(
      'PostgreSQL',
    )
    const items = wrapper.findAll('[data-testid="wiki-search-result"]')
    expect(items).toHaveLength(1)
    expect(items[0].find('.wiki-search-snippet mark').text()).toBe('PostgreSQL')
    wrapper.unmount()
  })

  it('没有 ?q= 时不自动搜索，也不显示结果面板', async () => {
    const { wrapper } = await mountWiki()
    await flushPromises()

    expect(mockSearch).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="wiki-search-results"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('搜索成功后地址栏写回 ?q=，清除后移除', async () => {
    mockSearch.mockResolvedValue(searchResponse([hit()]))

    const { wrapper, router } = await mountWiki()
    const input = await typeQuery(wrapper, 'webhook')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(router.currentRoute.value.query.q).toBe('webhook')

    await wrapper.find('[data-testid="wiki-search-clear"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.q).toBeUndefined()
    wrapper.unmount()
  })
})
