import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs, streamRequest } from '../src/api/client'
import { STREAM_MARKDOWN_INTERVAL_MS } from '../src/utils/markdown'
import ChatView from '../src/views/ChatView.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [slots.default ? slots.default() : []]) : null)
  },
})

function draftDto(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'new',
    project_id: null,
    env_id: 1,
    env: { id: 1, name: '训练机A', host: '10.0.0.1', port: 22, username: 'trainer', remote_root: '/tmp/a', reference_dir: '/data/ref' },
    test_env_id: null,
    test_env: null,
    breed_env_ids: [],
    breed_envs: [],
    values: ['声学项目', '语音降噪', '运行环境', '数据', '指标', '约束'],
    rows: [],
    tests: [],
    messages: [],
    index: -1,
    ready: false,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    contract: null,
    status: 'draft',
    ...overrides,
  }
}

/** 120 条历史消息：偶数下标为 user，奇数下标为 assistant（下标即真实下标） */
function messagesOf(count: number): any[] {
  return Array.from({ length: count }, (_, i) => ({
    role: i % 2 === 0 ? 'user' : 'assistant',
    content: `历史消息 ${i + 1}`,
    created_at: `2026-12-23 10:${String(i % 60).padStart(2, '0')}:00`,
  }))
}

function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

async function mountChat(draft: any) {
  vi.mocked(api.get).mockResolvedValue(JSON.parse(JSON.stringify(draft)))
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ChatView, {
    global: {
      stubs: {
        ContextMeter: true,
        DatasetEditorDialog: true,
        AskDetail: true,
        'el-dialog': ElDialogStub,
      },
    },
  })
  await flushPromises()
  return wrapper
}

const msgCount = (wrapper: any) => wrapper.findAll('.msg').length
const loadEarlier = (wrapper: any) => wrapper.find('[data-testid="draft-chat-load-earlier"]')

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ChatView 长对话渲染窗口（默认只渲染最近 60 条 + 加载更早）', () => {
  it('120 条历史消息默认只渲染最近 60 条，每次向前补 40 条，全部加载后按钮消失', async () => {
    const wrapper = await mountChat(draftDto({ messages: messagesOf(120) }))

    expect(msgCount(wrapper)).toBe(60)
    expect(loadEarlier(wrapper).exists()).toBe(true)
    expect(loadEarlier(wrapper).text()).toContain('加载更早 40 条')
    // 渲染的是最后 60 条（下标 60–119），更早的未渲染
    expect(wrapper.text()).toContain('历史消息 120')
    expect(wrapper.text()).not.toContain('历史消息 60')
    const first = wrapper.find('[data-chat-index]')
    expect(first.attributes('data-chat-index')).toBe('60')

    await loadEarlier(wrapper).trigger('click')
    await nextTick()
    expect(msgCount(wrapper)).toBe(100)
    expect(loadEarlier(wrapper).text()).toContain('加载更早 20 条')
    expect(wrapper.find('[data-chat-index]').attributes('data-chat-index')).toBe('20')

    await loadEarlier(wrapper).trigger('click')
    await nextTick()
    expect(msgCount(wrapper)).toBe(120)
    expect(loadEarlier(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-chat-index]').attributes('data-chat-index')).toBe('0')
    wrapper.unmount()
  })

  it('消息不足 60 条时全部渲染且没有加载更早按钮；消息 key 用真实下标', async () => {
    const wrapper = await mountChat(draftDto({ messages: messagesOf(10) }))
    expect(msgCount(wrapper)).toBe(10)
    expect(loadEarlier(wrapper).exists()).toBe(false)
    expect(wrapper.findAll('[data-chat-index]').map((el: any) => el.attributes('data-chat-index'))).toEqual(
      ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9'],
    )
    wrapper.unmount()
  })

  it('搜索时渲染全部消息并隐藏加载更早，命中的是窗口外的历史消息', async () => {
    const wrapper = await mountChat(draftDto({ messages: messagesOf(120) }))
    expect(msgCount(wrapper)).toBe(60)

    await wrapper.find('[data-testid="chat-search-toggle"]').trigger('click')
    await wrapper.find('[data-testid="chat-search-input"]').setValue('历史消息 3')
    await wrapper.find('[data-testid="chat-search-input"]').trigger('keydown.enter')
    await flushPromises()

    expect(msgCount(wrapper)).toBe(120)
    expect(loadEarlier(wrapper).exists()).toBe(false)
    // 「历史消息 3 / 30 / 31 / 32…」：第 1 条命中真实下标 2，而不是窗口内下标
    const hits = wrapper.findAll('.chat-search-hit')
    expect(hits.length).toBeGreaterThan(0)
    expect(hits[0].attributes('data-chat-index')).toBe('2')
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toContain('/')
    wrapper.unmount()
  })

  it('「回到最新」单独放在滚动区域下方的独立行为容器内，不在滚动容器里、不侵占滚动条', async () => {
    const wrapper = await mountChat(draftDto({ messages: messagesOf(10) }))
    const thread = wrapper.find('[data-testid="chat-thread"]')
    const el = thread.element as HTMLElement
    Object.defineProperty(el, 'scrollHeight', { configurable: true, value: 1000 })
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: 400 })
    expect(wrapper.find('[data-testid="chat-back-latest"]').exists()).toBe(false)

    el.scrollTop = 0
    await thread.trigger('scroll')
    await nextTick()
    const backBtn = wrapper.find('[data-testid="chat-back-latest"]')
    const backRow = wrapper.find('[data-testid="chat-back-latest-row"]')
    expect(backBtn.exists()).toBe(true)
    expect(backRow.exists()).toBe(true)
    expect(el.contains(backBtn.element)).toBe(false)
    expect(backBtn.element.parentElement).toBe(backRow.element)
    expect(thread.element.nextElementSibling).toBe(backRow.element)

    await backBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-back-latest"]').exists()).toBe(false)
    expect(el.scrollTop).toBe(1000)
    wrapper.unmount()
  })

  it('流式输出节流渲染：高频 delta 合并，最终文本完整', async () => {
    vi.useFakeTimers()
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    vi.mocked(api.get).mockResolvedValue(JSON.parse(JSON.stringify(draftDto())))
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ChatView, {
      global: { stubs: { ContextMeter: true, DatasetEditorDialog: true, AskDetail: true, 'el-dialog': ElDialogStub } },
    })
    await flushPromises()

    await wrapper.find('[data-testid="chat-input"]').setValue('开始流式')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    const bubble = () => wrapper.find('[data-testid="chat-streaming"] .bubble.streaming')
    onEvent!({ type: 'text', delta: '甲', created_at: '2026-12-23 11:00:01' })
    await nextTick()
    expect(bubble().text()).toContain('甲')

    // 零星 delta（窗口内前 2 次更新）立即渲染
    onEvent!({ type: 'text', delta: '乙', created_at: '2026-12-23 11:00:01' })
    await nextTick()
    expect(bubble().text()).toContain('甲乙')

    // 同一窗口内的突发 delta 合并：不立即重渲染
    onEvent!({ type: 'text', delta: '丙', created_at: '2026-12-23 11:00:01' })
    onEvent!({ type: 'text', delta: '丁', created_at: '2026-12-23 11:00:01' })
    await nextTick()
    expect(bubble().text()).not.toContain('甲乙丙')

    // 窗口尾定时器触发后输出最新完整文本（最终内容不丢）
    vi.advanceTimersByTime(STREAM_MARKDOWN_INTERVAL_MS)
    await nextTick()
    expect(bubble().text()).toContain('甲乙丙丁')

    // 再来突发 delta 后流结束：流式气泡消失，最终消息完整落库渲染
    // 新窗口：首个 delta 立即渲染，之后的突发 delta 被合并
    onEvent!({ type: 'text', delta: '戊', created_at: '2026-12-23 11:00:01' })
    await nextTick()
    expect(bubble().text()).toContain('甲乙丙丁戊')
    onEvent!({ type: 'text', delta: '己', created_at: '2026-12-23 11:00:01' })
    await nextTick()
    onEvent!({ type: 'text', delta: '庚', created_at: '2026-12-23 11:00:01' })
    await nextTick()
    expect(bubble().text()).not.toContain('己')
    onEvent!({
      type: 'done',
      draft: draftDto({
        messages: [
          { role: 'user', content: '开始流式' },
          { role: 'assistant', content: '甲乙丙丁戊己庚', created_at: '2026-12-23 11:00:02' },
        ],
      }),
    })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(false)
    // 历史消息走缓存的 renderMarkdown：最终文本完整
    expect(wrapper.text()).toContain('甲乙丙丁戊己庚')
    wrapper.unmount()
  })
})
