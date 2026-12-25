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

function history(overrides: Record<string, any> = {}): any {
  return {
    messages: [],
    generating: false,
    available_tools: [{ name: 'read_strategy', description: '读取项目研究战略与目标方向台账' }],
    system_prompt: '你是项目模型训练专家。',
    agent_ready: true,
    can_send: true,
    ...overrides,
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function mountPanel() {
  return mount(DirectorChatPanel, {
    props: { projectId: 7 },
    global: { stubs: { teleport: true } },
  })
}

function captureStream() {
  const stream = deferred<void>()
  let onEvent: ((ev: any) => void) | null = null
  vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
    onEvent = cb
    return stream.promise
  }) as any)
  return { stream, emit: (ev: any) => onEvent!(ev) }
}

async function startTurn(wrapper: any) {
  await wrapper.find('[data-testid="director-chat-input"]').setValue('下一步策略怎么调整？')
  await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
})

describe('DirectorChatPanel 专家对话重启续跑与中断提示', () => {
  it('收到 resumed 后插入带日期的系统提示，生成态保持并可继续追加文本', async () => {
    const { stream, emit } = captureStream()
    vi.mocked(api.get).mockResolvedValue(history())
    const wrapper = mountPanel()
    await flushPromises()
    await startTurn(wrapper)

    emit({ type: 'resumed', text: '服务重启后已自动继续上一轮', created_at: '2026-12-24 20:20:00' })
    await flushPromises()

    const note = wrapper.find('[data-testid="director-chat-system-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('服务重启后已自动继续上一轮')
    expect(note.find('[data-testid="director-chat-system-note-time"]').text()).toBe('2026-12-24 20:20:00')
    expect(note.classes()).toContain('pending')
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(true)

    emit({ type: 'text', text: '继续生成的正文', created_at: '2026-12-24 20:20:01' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-stream-text"]').text()).toContain('继续生成的正文')

    emit({ type: 'done', message: { id: 11, role: 'assistant', content: '继续生成的正文', tools: [], created_at: '2026-12-24 20:20:02' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('收到 interrupted 后显示提示、刷新历史并结束生成态，已落库内容可见', async () => {
    const { emit } = captureStream()
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(history())
      return Promise.resolve(
        history({
          messages: [{ id: 5, role: 'assistant', content: '中断前已落库的部分回复', tools: [], created_at: '2026-12-24 20:21:00' }],
        }),
      )
    })
    const wrapper = mountPanel()
    await flushPromises()
    await startTurn(wrapper)

    emit({ type: 'interrupted', text: '服务重启，本轮已中断', created_at: '2026-12-24 20:21:30' })
    await flushPromises()

    const note = wrapper.find('[data-testid="director-chat-system-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('服务重启，本轮已中断')
    expect(note.find('[data-testid="director-chat-system-note-time"]').text()).toBe('2026-12-24 20:21:30')
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(false)
    expect(getCalls).toBeGreaterThanOrEqual(2)
    expect(wrapper.text()).toContain('中断前已落库的部分回复')
    wrapper.unmount()
  })

  it('历史重放的 reasoning / text / tool_call / tool_result 按事件顺序渲染', async () => {
    const { stream, emit } = captureStream()
    vi.mocked(api.get).mockResolvedValue(history())
    const wrapper = mountPanel()
    await flushPromises()
    await startTurn(wrapper)

    emit({ type: 'resumed', text: '服务重启后已自动继续上一轮', created_at: '2026-12-24 20:22:00' })
    emit({ type: 'reasoning', delta: '先看历史。', created_at: '2026-12-24 20:22:01' })
    emit({ type: 'text', text: '第一段正文', created_at: '2026-12-24 20:22:02' })
    emit({ type: 'tool_call', id: 'c1', name: 'read_strategy', arguments: { project_id: 7 }, created_at: '2026-12-24 20:22:03' })
    emit({ type: 'tool_result', id: 'c1', ok: true, summary: '读取完成', created_at: '2026-12-24 20:22:04' })
    emit({ type: 'reasoning', delta: '再核对。', created_at: '2026-12-24 20:22:05' })
    emit({ type: 'text', text: '第二段正文', created_at: '2026-12-24 20:22:06' })
    await flushPromises()

    const streaming = wrapper.find('[data-testid="director-chat-streaming"]')
    const nodes = streaming.findAll('[data-testid="reasoning-block"], [data-testid="director-chat-stream-content-time"], [data-testid="director-chat-stream-tool"]')
    expect(nodes.map((n) => n.attributes('data-testid'))).toEqual([
      'reasoning-block',
      'director-chat-stream-content-time',
      'director-chat-stream-tool',
      'reasoning-block',
      'director-chat-stream-content-time',
    ])
    expect(streaming.findAll('[data-testid="director-chat-stream-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-24 20:22:02',
      '2026-12-24 20:22:06',
    ])
    expect(nodes[0].text()).toContain('先看历史。')
    expect(nodes[2].text()).toContain('读取完成')

    emit({ type: 'done', message: { id: 12, role: 'assistant', content: '结束', tools: [], created_at: '2026-12-24 20:22:07' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })
})
