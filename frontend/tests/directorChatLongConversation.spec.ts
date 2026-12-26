import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  compactDirector: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getDirectorSummary: vi.fn(),
  getDirectorLlmRequests: vi.fn(),
  compactCoordinator: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

import { api, streamRequest } from '../src/api/client'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'

function messagesOf(count: number) {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    role: i % 2 === 0 ? 'user' : 'assistant',
    content: `消息 ${i + 1}`,
    tools: [],
    created_at: `2026-12-23 10:${String(i % 60).padStart(2, '0')}:00`,
  }))
}

function history(messages: any[]) {
  return {
    messages,
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

function mountPanel() {
  return mount(DirectorChatPanel, {
    props: { projectId: 7, goalId: 4 },
    global: { stubs: { teleport: true } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
})

describe('DirectorChatPanel 长对话渲染', () => {
  it('150 条消息默认只渲染最近 60 条，每次向前加载 40 条，全部加载后按钮消失', async () => {
    vi.mocked(api.get).mockResolvedValue(history(messagesOf(150)))
    const wrapper = mountPanel()
    await flushPromises()

    const count = () => wrapper.findAll('[data-testid="director-chat-msg"]').length
    const loadEarlier = () => wrapper.find('[data-testid="director-chat-load-earlier"]')

    expect(count()).toBe(60)
    expect(loadEarlier().exists()).toBe(true)
    expect(loadEarlier().text()).toContain('加载更早 40 条')
    // 渲染的是最新 60 条（第 91–150 条），更早的未渲染
    expect(wrapper.text()).toContain('消息 150')
    expect(wrapper.text()).not.toContain('消息 90')

    await loadEarlier().trigger('click')
    await flushPromises()
    expect(count()).toBe(100)
    expect(loadEarlier().text()).toContain('加载更早 40 条')

    await loadEarlier().trigger('click')
    await flushPromises()
    expect(count()).toBe(140)
    expect(loadEarlier().text()).toContain('加载更早 10 条')

    await loadEarlier().trigger('click')
    await flushPromises()
    expect(count()).toBe(150)
    expect(loadEarlier().exists()).toBe(false)

    wrapper.unmount()
  })

  it('每条消息带离屏渲染优化类 chat-cv', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history([
        { id: 1, role: 'user', content: '问题', tools: [], created_at: '2026-12-23 10:00:00' },
        { id: 2, role: 'system', content: '提示', tools: [], created_at: '2026-12-23 10:01:00' },
      ]),
    )
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-msg"]').classes()).toContain('chat-cv')
    expect(wrapper.find('[data-testid="director-chat-system-note"]').classes()).toContain('chat-cv')
    wrapper.unmount()
  })

  it('搜索时渲染全部消息并隐藏「加载更早」', async () => {
    vi.mocked(api.get).mockResolvedValue(history(messagesOf(150)))
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.findAll('[data-testid="director-chat-msg"]').length).toBe(60)

    await wrapper.find('[data-testid="director-chat-search-input"]').setValue('消息 5')
    await wrapper.find('[data-testid="director-chat-search-input"]').trigger('keydown.enter')
    await flushPromises()

    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toContain('/')
    expect(wrapper.findAll('[data-testid="director-chat-msg"]').length).toBe(150)
    expect(wrapper.find('[data-testid="director-chat-load-earlier"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('距底 < 80px 自动跟随，远离底部时显示「回到最新」并可恢复', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.get).mockResolvedValue(
      history([{ id: 1, role: 'user', content: '历史问题', tools: [], created_at: '2026-12-23 10:00:00' }]),
    )

    const wrapper = mountPanel()
    await flushPromises()

    const thread = wrapper.find('[data-testid="director-chat-thread"]')
    const el = thread.element as HTMLElement
    Object.defineProperty(el, 'scrollHeight', { configurable: true, value: 1000 })
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: 400 })

    await wrapper.find('[data-testid="director-chat-input"]').setValue('滚动测试')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    // 贴底：仍在跟随，新内容到达后滚到底部
    el.scrollTop = 1000
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="director-chat-back-latest"]').exists()).toBe(false)
    onEvent!({ type: 'text', text: '第一段增量', created_at: '2026-12-23 11:00:01' })
    await flushPromises()
    expect(el.scrollTop).toBe(1000)

    // 距底 600px：不再强制跟随，出现「回到最新」
    el.scrollTop = 0
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="director-chat-back-latest"]').exists()).toBe(true)
    onEvent!({ type: 'text', text: '第二段增量', created_at: '2026-12-23 11:00:02' })
    await flushPromises()
    expect(el.scrollTop).toBe(0)
    expect(wrapper.find('[data-testid="director-chat-stream-text"]').text()).toContain('第二段增量')

    // 上滑后收到同位置 scroll 事件（布局/锚定变化）不能重新开启跟随
    el.scrollTop = 1000
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="director-chat-back-latest"]').exists()).toBe(false)
    el.scrollTop = 550
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="director-chat-back-latest"]').exists()).toBe(true)
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="director-chat-back-latest"]').exists()).toBe(true)
    onEvent!({ type: 'text', text: '第三段增量', created_at: '2026-12-23 11:00:02.5' })
    await flushPromises()
    expect(el.scrollTop).toBe(550)

    // 点击「回到最新」恢复跟随并滚到底部
    await wrapper.find('[data-testid="director-chat-back-latest"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-back-latest"]').exists()).toBe(false)
    expect(el.scrollTop).toBe(1000)

    onEvent!({ type: 'done', message: { id: 2, role: 'assistant', content: '结束', tools: [], created_at: '2026-12-23 11:00:03' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })
})
