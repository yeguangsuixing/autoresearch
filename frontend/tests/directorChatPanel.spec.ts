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

import { api, streamGet, streamRequest } from '../src/api/client'
import { useUiStore } from '../src/stores/ui'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'

function history(overrides: Record<string, any> = {}): any {
  return {
    messages: [
      { id: 1, role: 'user', content: '项目为什么连续停滞？', tools: [], created_at: '2026-12-23 10:00:00' },
      {
        id: 2,
        role: 'assistant',
        content: '我查看了最近十次实验与当前战略。',
        tools: [
          {
            name: 'read_strategy',
            ok: true,
            summary: '已读取项目战略 v3',
            purpose: '了解当前研究方向',
            args: { goal_id: 4 },
            output: '战略正文',
          },
        ],
        created_at: '2026-12-23 10:01:00',
      },
    ],
    generating: false,
    available_tools: [
      { name: 'read_strategy', description: '读取项目研究战略与目标方向台账' },
      { name: 'get_experiments', description: '查询项目实验记录' },
    ],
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

function mountPanel(projectId = 7, extra: Record<string, any> = {}) {
  return mount(DirectorChatPanel, {
    props: { projectId, ...extra },
    global: { stubs: { teleport: true } },
  })
}

function userMsgs(wrapper: ReturnType<typeof mountPanel>) {
  return wrapper.findAll('[data-testid="director-chat-msg"]').filter((m) => m.classes().includes('me'))
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
})

describe('DirectorChatPanel 模型训练专家对话', () => {
  it('加载并渲染 GET messages：用户/助手消息、时间与工具卡片', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    const wrapper = mountPanel(7)
    await flushPromises()

    expect(api.get).toHaveBeenCalledWith('/projects/7/director/messages')
    expect(wrapper.find('[data-testid="director-chat-title"]').text()).toContain('与模型训练专家对话')
    expect(wrapper.find('[data-testid="director-chat-empty"]').exists()).toBe(false)

    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(2)
    expect(msgs[0].classes()).toContain('me')
    expect(msgs[0].text()).toContain('项目为什么连续停滞？')
    expect(msgs[0].text()).toContain('2026-12-23 10:00:00')
    expect(msgs[1].text()).toContain('我查看了最近十次实验与当前战略。')
    expect(msgs[1].text()).toContain('模型训练专家')

    const tool = msgs[1].find('[data-testid="director-chat-tool"]')
    expect(tool.exists()).toBe(true)
    expect(tool.text()).toContain('读取研究战略')
    expect(tool.find('[data-testid="director-chat-tool-purpose"]').text()).toBe('了解当前研究方向')
    expect(tool.text()).toContain('已读取项目战略 v3')
    const details = tool.find('[data-testid="director-chat-tool-details"]')
    expect(details.exists()).toBe(true)
    expect(details.text()).toContain('战略正文')
    expect(details.text()).toContain('"goal_id": 4')
    wrapper.unmount()
  })

  it('工具卡片将 write_strategy / list_goals / get_goal_experiments 映射为中文标签', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          {
            id: 3,
            role: 'assistant',
            content: '已更新研究战略。',
            tools: [
              { name: 'write_strategy', ok: true, summary: '已写入研究战略 v2', purpose: '更新战略' },
              { name: 'list_goals', ok: true, summary: '共 3 个目标' },
              { name: 'get_goal_experiments', ok: true, summary: '返回 10 条实验' },
            ],
            created_at: '2026-12-23 10:02:00',
          },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()

    const cards = wrapper.findAll('[data-testid="director-chat-tool"]')
    expect(cards).toHaveLength(3)
    expect(cards[0].text()).toContain('写入研究战略')
    expect(cards[0].text()).not.toContain('write_strategy')
    expect(cards[0].find('[data-testid="director-chat-tool-purpose"]').text()).toBe('更新战略')
    expect(cards[0].text()).toContain('已写入研究战略 v2')
    expect(cards[1].text()).toContain('列出研究目标')
    expect(cards[2].text()).toContain('查询目标实验')
    wrapper.unmount()
  })

  it('渲染可用工具列表（含 read_strategy）与系统提示词', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    const wrapper = mountPanel(7)
    await flushPromises()

    const tools = wrapper.find('[data-testid="director-chat-tools"]')
    expect(tools.exists()).toBe(true)
    expect(tools.text()).toContain('可用工具（2）')
    expect(tools.text()).toContain('read_strategy')
    expect(tools.find('.tool-title').text()).toBe('读取研究战略')
    expect(tools.text()).toContain('读取项目研究战略与目标方向台账')
    expect(tools.text()).toContain('get_experiments')

    const prompt = wrapper.find('[data-testid="director-chat-system-prompt"]')
    expect(prompt.exists()).toBe(true)
    expect(prompt.text()).toContain('你是项目模型训练专家。')
    wrapper.unmount()
  })

  it('无消息时显示空状态引导文案', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    const wrapper = mountPanel(7)
    await flushPromises()

    const empty = wrapper.find('[data-testid="director-chat-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('这个项目为什么连续多次没有提升')
    wrapper.unmount()
  })

  it('发送消息调用 stream 接口，流式渲染文本并在 done 后显示最终消息', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(history({ messages: [] }))
      return Promise.resolve(
        history({
          messages: [{ id: 11, role: 'user', content: '下一步策略怎么调整？', tools: [], created_at: '2026-12-23 10:10:00' }],
        }),
      )
    })
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mountPanel(7)
    await flushPromises()

    await wrapper.find('[data-testid="director-chat-input"]').setValue('下一步策略怎么调整？')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/projects/7/director/messages/stream')
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '下一步策略怎么调整？' })

    // 生成中可继续看到流式文本与实时区域
    onEvent!({ type: 'text', text: '先检查' })
    onEvent!({ type: 'text', text: '数据分布。' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="director-chat-stream-text"]').text()).toContain('先检查数据分布。')

    // 生成中再次触发发送不会重复发起 stream
    await wrapper.find('[data-testid="director-chat-input"]').setValue('补一句')
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 })
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/projects/7/director/messages/queue', { text: '补一句' })

    onEvent!({
      type: 'done',
      message: { id: 12, role: 'assistant', content: '最终建议：先排查数据泄漏。', tools: [], created_at: '2026-12-23 10:11:00' },
    })
    stream.resolve()
    await flushPromises()

    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('最终建议：先排查数据泄漏。')
    expect(wrapper.find('[data-testid="director-chat-msg"]').text()).toBeTruthy()
    wrapper.unmount()
  })

  it('流式结束后历史 GET 挂起时保留助手回复，旧快照不会产生重复用户气泡', async () => {
    const stream = deferred<void>()
    const finalGet = deferred<any>()
    let onEvent: ((ev: any) => void) | null = null
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(history({ messages: [] }))
      return finalGet.promise
    })
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('你好')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    onEvent!({ type: 'text', text: '你好，我是模型训练专家。' })
    onEvent!({
      type: 'done',
      user_message: { id: null, role: 'user', content: '你好', tools: [], created_at: '2026-12-24 10:00:00' },
      message: { id: null, role: 'assistant', content: '你好，我是模型训练专家。', tools: [], created_at: '2026-12-24 10:00:01' },
    })
    stream.resolve()
    await flushPromises()

    // 最终 GET 尚未返回：只有 1 条用户气泡，助手回复已被本地保留
    expect(userMsgs(wrapper)).toHaveLength(1)
    let msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(2)
    expect(msgs[1].text()).toContain('你好，我是模型训练专家。')

    // GET 返回只含用户消息的旧快照：仍为 1 条用户气泡 + 1 条助手回复
    finalGet.resolve(
      history({
        messages: [{ id: 71, role: 'user', content: '你好', tools: [], created_at: '2026-12-24 10:00:00' }],
      }),
    )
    await flushPromises()
    expect(userMsgs(wrapper)).toHaveLength(1)
    msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(2)
    expect(msgs[1].text()).toContain('你好，我是模型训练专家。')
    wrapper.unmount()
  })

  it('流式结束后历史 GET 失败时仍保留助手回复且不重复用户气泡', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(history({ messages: [] }))
      return Promise.reject(new Error('网络异常'))
    })
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('你好')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    onEvent!({ type: 'text', text: '你好，我是模型训练专家。' })
    onEvent!({
      type: 'done',
      user_message: { id: null, role: 'user', content: '你好', tools: [], created_at: '2026-12-24 10:00:00' },
      message: { id: null, role: 'assistant', content: '你好，我是模型训练专家。', tools: [], created_at: '2026-12-24 10:00:01' },
    })
    stream.resolve()
    await flushPromises()

    expect(userMsgs(wrapper)).toHaveLength(1)
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(2)
    expect(msgs[1].text()).toContain('你好，我是模型训练专家。')
    wrapper.unmount()
  })

  it('重连场景 GET 已含尾部用户消息时，回放 done.user_message 不重复追加用户气泡', async () => {
    const reconnect = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    let getCalls = 0
    const userMessage = { id: 81, role: 'user', content: '你好', tools: [], created_at: '2026-12-24 10:00:00' }
    const assistantMessage = {
      id: 82,
      role: 'assistant',
      content: '你好，我是模型训练专家。',
      tools: [],
      created_at: '2026-12-24 10:00:01',
    }
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(history({ generating: true, messages: [userMessage] }))
      return Promise.resolve(history({ generating: false, messages: [userMessage, assistantMessage] }))
    })
    vi.mocked(streamGet).mockImplementation(((path: string, cb: (ev: any) => void) => {
      onEvent = cb
      return reconnect.promise
    }) as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    expect(streamGet).toHaveBeenCalledTimes(1)
    expect(userMsgs(wrapper)).toHaveLength(1)

    onEvent!({ type: 'text', text: '你好，我是模型训练专家。' })
    onEvent!({ type: 'user_message', content: '你好', created_at: '2026-12-24 10:00:00' })
    onEvent!({
      type: 'done',
      user_message: { id: null, role: 'user', content: '你好', tools: [], created_at: '2026-12-24 10:00:00' },
      message: { id: 82, role: 'assistant', content: '你好，我是模型训练专家。', tools: [], created_at: '2026-12-24 10:00:01' },
    })
    await flushPromises()
    expect(userMsgs(wrapper)).toHaveLength(1)

    reconnect.resolve()
    await flushPromises()
    expect(userMsgs(wrapper)).toHaveLength(1)
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(2)
    expect(msgs[1].text()).toContain('你好，我是模型训练专家。')
    wrapper.unmount()
  })

  it('渲染流式 tool_call / tool_result 工具卡片与展开输出', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('分析停滞原因')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    onEvent!({
      type: 'tool_call',
      id: 'call-1',
      name: 'read_strategy',
      arguments: { project_id: 7 },
      purpose: '读取当前战略',
    })
    await flushPromises()
    let card = wrapper.find('[data-testid="director-chat-stream-tool"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('读取研究战略')
    expect(card.text()).toContain('读取当前战略')
    expect(card.text()).toContain('"project_id":7')

    onEvent!({
      type: 'tool_result',
      id: 'call-1',
      name: 'read_strategy',
      ok: true,
      summary: '读取战略 v3 成功',
      purpose: '读取当前战略',
      args: { project_id: 7 },
      output: '{"summary":"提升数据质量"}',
    })
    await flushPromises()
    card = wrapper.find('[data-testid="director-chat-stream-tool"]')
    expect(card.text()).toContain('读取战略 v3 成功')
    const details = card.find('[data-testid="director-chat-stream-tool-details"]')
    expect(details.exists()).toBe(true)
    expect(details.text()).toContain('提升数据质量')
    expect(details.text()).toContain('"project_id": 7')

    onEvent!({ type: 'done', message: { id: 21, role: 'assistant', content: '完成分析', tools: [], created_at: '2026-12-23 10:20:00' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('生成中发送走 queue 接口并显示排队消息', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 })

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('第一问')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="director-chat-queue-hint"]').exists()).toBe(true)
    await wrapper.find('[data-testid="director-chat-input"]').setValue('第二问（排队）')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/7/director/messages/queue', { text: '第二问（排队）' })
    expect(streamRequest).toHaveBeenCalledTimes(1)
    const queued = wrapper.find('[data-testid="director-chat-queued"]')
    expect(queued.exists()).toBe(true)
    expect(queued.text()).toBe('排队中')
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs[msgs.length - 1].text()).toContain('第二问（排队）')

    // user_message 事件到达后排队标记消失
    onEvent!({ type: 'user_message', content: '第二问（排队）', created_at: '2026-12-23 10:30:00' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-queued"]').exists()).toBe(false)

    onEvent!({ type: 'done', message: { id: 31, role: 'assistant', content: '已处理', tools: [], created_at: '2026-12-23 10:31:00' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('agent_ready=false 显示配置提示，can_send=false 禁用输入并显示只读提示', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ messages: [], agent_ready: false, can_send: true }))
    const notReady = mountPanel(7)
    await flushPromises()
    const hint = notReady.find('[data-testid="director-chat-agent-missing"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('未配置 Agent 模型')
    expect(hint.text()).toContain('Agent 设置')
    expect(notReady.find('[data-testid="director-chat-input"]').attributes('disabled')).toBeUndefined()
    const ui = useUiStore()
    expect(ui.settingsOpen).toBe(false)
    await hint.find('[data-testid="director-chat-open-settings"]').trigger('click')
    expect(ui.settingsOpen).toBe(true)
    expect(ui.settingsTab).toBe('config')
    notReady.unmount()

    vi.clearAllMocks()
    vi.mocked(api.get).mockResolvedValue(history({ messages: [], agent_ready: true, can_send: false }))
    const readonly = mountPanel(7)
    await flushPromises()
    expect(readonly.find('[data-testid="director-chat-input"]').attributes('disabled')).toBeDefined()
    expect(readonly.find('[data-testid="director-chat-send"]').attributes('disabled')).toBeDefined()
    expect(readonly.find('[data-testid="director-chat-readonly"]').exists()).toBe(true)
    await readonly.find('[data-testid="director-chat-input"]').setValue('只读不能发')
    await readonly.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
    readonly.unmount()
  })

  it('GET 加载失败与流式 error 事件均在面板内显示错误信息', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('网络异常'))
    const failedLoad = mountPanel(7)
    await flushPromises()
    expect(failedLoad.find('[data-testid="director-chat-error"]').text()).toContain('网络异常')
    failedLoad.unmount()

    vi.clearAllMocks()
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('触发错误')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    onEvent!({ type: 'error', message: '模型调用失败' })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-error"]').text()).toContain('模型调用失败')
    wrapper.unmount()
  })

  it('GET 返回 generating=true 时接入 GET 重连流并渲染回放事件', async () => {
    const reconnect = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      return Promise.resolve(history({ generating: getCalls === 1, messages: [] }))
    })
    vi.mocked(streamGet).mockImplementation(((path: string, cb: (ev: any) => void) => {
      onEvent = cb
      return reconnect.promise
    }) as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    expect(streamGet).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamGet).mock.calls[0][0]).toBe('/projects/7/director/stream')
    expect(wrapper.find('[data-testid="director-chat-streaming"]').text()).toContain('重连中')

    onEvent!({ type: 'text', text: '重连后的回复' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-stream-text"]').text()).toContain('重连后的回复')

    onEvent!({ type: 'done', message: { id: 41, role: 'assistant', content: '重连完成', tools: [], created_at: '2026-12-23 10:40:00' } })
    reconnect.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('重连完成')
    wrapper.unmount()
  })

  it('带 goalId 时 GET 追加 goal_id 查询参数，流式与排队请求体携带 goal_id', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 })

    const wrapper = mountPanel(7, { goalId: 4 })
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/projects/7/director/messages?goal_id=4')

    await wrapper.find('[data-testid="director-chat-input"]').setValue('这个目标为什么停滞？')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/projects/7/director/messages/stream')
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '这个目标为什么停滞？', goal_id: 4 })

    await wrapper.find('[data-testid="director-chat-input"]').setValue('补充问题')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/projects/7/director/messages/queue', { text: '补充问题', goal_id: 4 })

    onEvent!({ type: 'done', message: { id: 61, role: 'assistant', content: '完成', tools: [], created_at: '2026-12-24 10:00:00' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('goalId 变化时按新目标重新加载；goalId 为 0/缺省时不传 goal_id', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))

    const zero = mountPanel(7, { goalId: 0 })
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/projects/7/director/messages')
    expect(api.get).not.toHaveBeenCalledWith('/projects/7/director/messages?goal_id=0')

    await zero.setProps({ goalId: 5 })
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/projects/7/director/messages?goal_id=5')

    await zero.setProps({ goalId: 6 })
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/projects/7/director/messages?goal_id=6')

    // 移除 goalId 后 GET 与流式请求体均不带 goal_id
    await zero.setProps({ goalId: undefined })
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/projects/7/director/messages')

    const stream = deferred<void>()
    vi.mocked(streamRequest).mockReturnValue(stream.promise as any)
    await zero.find('[data-testid="director-chat-input"]').setValue('普通提问')
    await zero.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '普通提问' })
    stream.resolve()
    await flushPromises()
    zero.unmount()
  })

  it('切换 projectId 时清空旧对话并重新加载', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/projects/7/director/messages') return Promise.resolve(history())
      if (url === '/projects/8/director/messages') {
        return Promise.resolve(
          history({
            messages: [{ id: 1, role: 'assistant', content: '项目八的回答', tools: [], created_at: '2026-12-23 11:00:00' }],
            available_tools: [{ name: 'read_strategy', description: '读取战略' }],
          }),
        )
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountPanel(7)
    await flushPromises()
    expect(wrapper.text()).toContain('我查看了最近十次实验与当前战略。')

    await wrapper.setProps({ projectId: 8 })
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/projects/8/director/messages')
    expect(wrapper.text()).toContain('项目八的回答')
    expect(wrapper.text()).not.toContain('我查看了最近十次实验与当前战略。')
    wrapper.unmount()
  })
})

describe('DirectorChatPanel 上下文与压缩指标', () => {
  const ctxUsage = (overrides: Record<string, any> = {}) => ({
    configured: true,
    total: 1000,
    used: 500,
    percent: 50,
    free: 500,
    over: false,
    budget: 800,
    compact_ratio: 0.75,
    compact_trigger: 600,
    parts: [
      { key: 'system', label: 'System Prompt', tokens: 200, percent: 20 },
      { key: 'tools', label: '工具定义', tokens: 100, percent: 10 },
      { key: 'context', label: '项目上下文', tokens: 100, percent: 10 },
      { key: 'summary', label: '压缩摘要', tokens: 0, percent: 0 },
      { key: 'messages', label: '对话消息', tokens: 100, percent: 10 },
    ],
    ...overrides,
  })
  const uncompressed = {
    compacted: false,
    dropped_messages: 0,
    kept_messages: 5,
    summary_tokens: 0,
    total_messages: 5,
    summary: '',
  }

  it('渲染上下文用量条、分项、剩余百分比与未压缩提示，属主且可发送时显示立即压缩按钮', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ context: ctxUsage(), compression: uncompressed }))
    const wrapper = mountPanel(7)
    await flushPromises()

    expect(wrapper.find('[data-testid="director-metrics"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-meter"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toBe('已用 500 / 1000 tokens（50%）')
    expect(wrapper.find('[data-testid="chat-context-legend-system"]').text()).toContain('System Prompt 20%')
    expect(wrapper.find('[data-testid="chat-context-legend-messages"]').text()).toContain('对话消息 10%')
    expect(wrapper.find('[data-testid="chat-context-legend-free"]').text()).toContain('剩余 50%')
    const compactBtn = wrapper.find('[data-testid="context-compact-btn"]')
    expect(compactBtn.exists()).toBe(true)
    expect(compactBtn.text()).toBe('立即压缩')
    expect(wrapper.find('[data-testid="chat-compact-btn"]').exists()).toBe(false)

    const status = wrapper.find('[data-testid="director-compression-status"]')
    expect(status.text()).toContain('未压缩')
    expect(status.text()).toContain('保留全部 5 条消息')
    expect(status.text()).toContain('共 5 条')
    expect(wrapper.find('[data-testid="director-compression-summary"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('已压缩时展示精简/保留/摘要 token 数，并可展开查看压缩摘要正文', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        context: ctxUsage({
          used: 700,
          percent: 70,
          free: 300,
          parts: [
            { key: 'system', label: 'System Prompt', tokens: 200, percent: 20 },
            { key: 'tools', label: '工具定义', tokens: 100, percent: 10 },
            { key: 'context', label: '项目上下文', tokens: 100, percent: 10 },
            { key: 'summary', label: '压缩摘要', tokens: 120, percent: 12 },
            { key: 'messages', label: '对话消息', tokens: 180, percent: 18 },
          ],
        }),
        compression: {
          compacted: true,
          dropped_messages: 8,
          kept_messages: 4,
          summary_tokens: 120,
          total_messages: 12,
          summary: '历史对话压缩摘录：第1-8轮讨论内容',
        },
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()

    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toBe('已用 700 / 1000 tokens（70%）')
    expect(wrapper.find('[data-testid="chat-context-legend-summary"]').text()).toContain('压缩摘要 12%')
    expect(wrapper.find('[data-testid="chat-context-legend-free"]').text()).toContain('剩余 30%')

    const status = wrapper.find('[data-testid="director-compression-status"]')
    expect(status.text()).toBe('已压缩：精简 8 条，保留 4 条，摘要 120 tokens（共 12 条）')
    expect(status.classes()).toContain('compacted')

    const details = wrapper.find('[data-testid="director-compression-summary"]')
    expect(details.exists()).toBe(true)
    expect(details.find('summary').text()).toBe('查看压缩摘要')
    expect(details.find('[data-testid="director-compression-summary-text"]').text()).toBe('历史对话压缩摘录：第1-8轮讨论内容')
    expect(details.element.textContent).toContain('历史对话压缩摘录')
    wrapper.unmount()
  })

  it('已压缩但无摘要正文时显示空提示', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        context: ctxUsage(),
        compression: {
          compacted: true,
          dropped_messages: 3,
          kept_messages: 2,
          summary_tokens: 60,
          total_messages: 5,
          summary: '   ',
        },
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()

    const details = wrapper.find('[data-testid="director-compression-summary"]')
    expect(details.exists()).toBe(true)
    expect(details.find('[data-testid="director-compression-summary-empty"]').text()).toContain('暂无压缩摘要')
    expect(wrapper.find('[data-testid="director-compression-summary-text"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('done 事件携带 context/compression 时立即刷新界面，且不被旧 GET 快照覆盖', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(api.get).mockResolvedValue(history({ messages: [], context: ctxUsage(), compression: uncompressed }))
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 500 / 1000')
    expect(wrapper.find('[data-testid="director-compression-status"]').text()).toContain('未压缩')

    await wrapper.find('[data-testid="director-chat-input"]').setValue('继续分析')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    const nextCtx = ctxUsage({
      used: 900,
      percent: 90,
      free: 100,
      parts: [
        { key: 'system', label: 'System Prompt', tokens: 200, percent: 20 },
        { key: 'tools', label: '工具定义', tokens: 100, percent: 10 },
        { key: 'context', label: '项目上下文', tokens: 100, percent: 10 },
        { key: 'summary', label: '压缩摘要', tokens: 120, percent: 12 },
        { key: 'messages', label: '对话消息', tokens: 380, percent: 38 },
      ],
    })
    const nextComp = {
      compacted: true,
      dropped_messages: 8,
      kept_messages: 4,
      summary_tokens: 120,
      total_messages: 12,
      summary: 'Done 事件摘要正文',
    }
    onEvent!({
      type: 'done',
      message: { id: 51, role: 'assistant', content: '更新后的回答', tools: [], created_at: '2026-12-24 10:00:00' },
      context: nextCtx,
      compression: nextComp,
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toBe('已用 900 / 1000 tokens（90%）')
    expect(wrapper.find('[data-testid="chat-context-legend-summary"]').text()).toContain('压缩摘要 12%')
    expect(wrapper.find('[data-testid="director-compression-status"]').text()).toBe(
      '已压缩：精简 8 条，保留 4 条，摘要 120 tokens（共 12 条）',
    )
    expect(wrapper.find('[data-testid="director-compression-summary-text"]').text()).toBe('Done 事件摘要正文')

    stream.resolve()
    await flushPromises()
    // 完成后 GET 仍返回旧快照时，保留 done 事件带来的新快照
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toBe('已用 900 / 1000 tokens（90%）')
    expect(wrapper.find('[data-testid="director-compression-status"]').text()).toContain('已压缩')
    expect(wrapper.find('[data-testid="director-compression-summary-text"]').text()).toBe('Done 事件摘要正文')
    wrapper.unmount()
  })

  it('思考过程：历史消息 reasoning 折叠展示，旧消息不显示空块', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          { id: 21, role: 'assistant', content: '结论正文', reasoning: '先对比最近实验。\n再检查指标口径。', tools: [], created_at: '2026-12-24 10:00:00' },
          { id: 22, role: 'assistant', content: '旧消息', tools: [], created_at: '2026-12-24 10:01:00' },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    const blocks = wrapper.findAll('[data-testid="reasoning-block"]')
    expect(blocks).toHaveLength(1)
    expect(blocks[0].find('[data-testid="reasoning-text"]').text()).toContain('先对比最近实验。')
    expect(blocks[0].attributes('open')).toBeUndefined()
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs[0].find('[data-testid="reasoning-block"]').exists()).toBe(true)
    expect(msgs[1].find('[data-testid="reasoning-block"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('思考过程：流式 reasoning 事件显示思考中，只有思考时不显示“正在思考…”，结束后清空流式区', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(history({ messages: [] }))
      return Promise.resolve(
        history({
          messages: [
            { id: 31, role: 'assistant', content: '最终回答', reasoning: '先看数据分布。', tools: [], created_at: '2026-12-24 10:05:00' },
          ],
        }),
      )
    })
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('分析一下')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="director-chat-streaming"]').text()).toContain('正在思考')
    onEvent!({ type: 'reasoning', delta: '先看数据' })
    onEvent!({ type: 'reasoning', delta: '分布。' })
    await flushPromises()
    const block = wrapper.find('[data-testid="director-chat-streaming"] [data-testid="reasoning-block"]')
    expect(block.exists()).toBe(true)
    expect(block.find('[data-testid="reasoning-text"]').text()).toBe('先看数据分布。')
    expect(wrapper.find('[data-testid="director-chat-streaming"]').text()).not.toContain('正在思考')

    onEvent!({ type: 'text', text: '最终' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-stream-text"]').text()).toContain('最终')
    onEvent!({ type: 'done', message: { id: 31, role: 'assistant', content: '最终回答', reasoning: '先看数据分布。', tools: [], created_at: '2026-12-24 10:05:00' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="director-chat-msg"] [data-testid="reasoning-block"]')).toHaveLength(1)
    wrapper.unmount()
  })
})

describe('DirectorChatPanel 片段顺序与每段时间', () => {
  it('历史助手消息含 segments 时严格按 reasoning→text→tool→reasoning→text 顺序渲染，各段显示各自时间', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          { id: 1, role: 'user', content: '问题', tools: [], created_at: '2026-12-23 09:00:00' },
          {
            id: 2,
            role: 'assistant',
            content: '旧正文',
            reasoning: '旧思考',
            tools: [],
            created_at: '2026-12-23 09:00:01',
            segments: [
              { type: 'reasoning', text: '先看战略。', created_at: '2026-12-23 09:01:00' },
              { type: 'text', text: '第一段正文', created_at: '2026-12-23 09:02:00' },
              { type: 'tool', id: 't1', name: 'read_strategy', ok: true, summary: '读取战略成功', purpose: '读战略', args: { project_id: 7 }, output: '战略正文', created_at: '2026-12-23 09:03:00' },
              { type: 'reasoning', text: '再核对指标。', created_at: '2026-12-23 09:04:00' },
              { type: 'text', text: '第二段正文', created_at: '2026-12-23 09:05:00' },
            ],
          },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    const msg = wrapper.findAll('[data-testid="director-chat-msg"]')[1]
    const nodes = msg.findAll('[data-testid="reasoning-block"], [data-testid="director-chat-content-time"], [data-testid="director-chat-tool"]')
    expect(nodes.map((n) => n.attributes('data-testid'))).toEqual([
      'reasoning-block',
      'director-chat-content-time',
      'director-chat-tool',
      'reasoning-block',
      'director-chat-content-time',
    ])
    expect(msg.findAll('[data-testid="reasoning-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 09:01:00',
      '2026-12-23 09:04:00',
    ])
    expect(msg.findAll('[data-testid="director-chat-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 09:02:00',
      '2026-12-23 09:05:00',
    ])
    expect(msg.find('[data-testid="director-chat-tool-time"]').text()).toBe('2026-12-23 09:03:00')
    expect(msg.find('[data-testid="director-chat-tool"]').text()).toContain('读取战略成功')
    expect(msg.text()).not.toContain('旧思考')
    wrapper.unmount()
  })

  it('流式 SSE 交错事件按真实顺序渲染 reasoning→text→tool→reasoning→text，每段保留事件 created_at', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('交错事件')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    onEvent!({ type: 'reasoning', delta: '先思考。', created_at: '2026-12-23 11:00:01' })
    onEvent!({ type: 'text', text: '第一段正文', created_at: '2026-12-23 11:00:02' })
    onEvent!({ type: 'tool_call', id: 'c1', name: 'read_strategy', arguments: { project_id: 7 }, purpose: '读战略', created_at: '2026-12-23 11:00:03' })
    onEvent!({ type: 'tool_result', id: 'c1', ok: true, summary: '读取成功', created_at: '2026-12-23 11:00:04' })
    onEvent!({ type: 'reasoning', delta: '再思考。', created_at: '2026-12-23 11:00:05' })
    onEvent!({ type: 'text', text: '第二段正文', created_at: '2026-12-23 11:00:06' })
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
    expect(streaming.findAll('[data-testid="reasoning-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 11:00:01',
      '2026-12-23 11:00:05',
    ])
    expect(streaming.findAll('[data-testid="director-chat-stream-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 11:00:02',
      '2026-12-23 11:00:06',
    ])
    const tool = streaming.find('[data-testid="director-chat-stream-tool"]')
    expect(tool.find('[data-testid="director-chat-stream-tool-time"]').text()).toBe('2026-12-23 11:00:03')
    expect(tool.text()).toContain('读取成功')

    onEvent!({ type: 'done', message: { id: 9, role: 'assistant', content: '结束', tools: [], created_at: '2026-12-23 11:00:07' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('旧消息无 segments 时 reasoning、工具、正文均显示消息 created_at 的完整日期时间', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          {
            id: 2,
            role: 'assistant',
            content: '旧布局正文',
            reasoning: '旧布局思考',
            tools: [{ name: 'read_strategy', ok: true, summary: '读取成功', purpose: '读战略' }],
            created_at: '2026-12-23 12:34:56',
          },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    const msg = wrapper.find('[data-testid="director-chat-msg"]')
    expect(msg.find('[data-testid="reasoning-time"]').text()).toBe('2026-12-23 12:34:56')
    expect(msg.find('[data-testid="director-chat-tool-time"]').text()).toBe('2026-12-23 12:34:56')
    expect(msg.find('[data-testid="director-chat-content-time"]').text()).toBe('2026-12-23 12:34:56')
    wrapper.unmount()
  })

  it('历史里的排队消息显示在助手回复之后、流式块之后，且按创建时间排列', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-23 10:00:00' },
          { id: 2, role: 'assistant', content: '专家回复', tools: [], created_at: '2026-12-23 10:05:00' },
          { id: 4, role: 'user', content: '晚到的排队乙', tools: [], status: 'queued', created_at: '2026-12-23 10:04:30' },
          { id: 3, role: 'user', content: '早到的排队甲', tools: [], status: 'queued', created_at: '2026-12-23 10:04:00' },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()

    const thread = wrapper.find('[data-testid="director-chat-thread"]')
    const order = Array.from(
      thread.element.querySelectorAll('[data-testid="director-chat-msg"], [data-testid="director-chat-queued-list"]'),
    ).map((el) => el.getAttribute('data-testid'))
    expect(order).toEqual([
      'director-chat-msg',
      'director-chat-msg',
      'director-chat-queued-list',
      'director-chat-msg',
      'director-chat-msg',
    ])

    const queuedList = wrapper.find('[data-testid="director-chat-queued-list"]')
    expect(queuedList.exists()).toBe(true)
    const queued = queuedList.findAll('[data-testid="director-chat-msg"]')
    expect(queued).toHaveLength(2)
    expect(queued[0].text()).toContain('早到的排队甲')
    expect(queued[1].text()).toContain('晚到的排队乙')
    expect(queued[0].find('[data-testid="director-chat-queued"]').text()).toBe('排队中')
    expect(queued[0].find('[data-testid="director-chat-msg-time"]').text()).toBe('2026-12-23 10:04:00')

    // 时间线里只保留非排队消息，顺序不变
    const plain = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(plain[0].text()).toContain('第一问')
    expect(plain[1].text()).toContain('专家回复')
    wrapper.unmount()
  })

  it('生成中排队的消息显示在流式生成块之后', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 })

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('第一问')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-input"]').setValue('第二问（排队）')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()

    const thread = wrapper.find('[data-testid="director-chat-thread"]')
    const order = Array.from(
      thread.element.querySelectorAll(
        '[data-testid="director-chat-msg"], [data-testid="director-chat-streaming"], [data-testid="director-chat-queued-list"]',
      ),
    ).map((el) => el.getAttribute('data-testid'))
    expect(order).toEqual([
      'director-chat-msg',
      'director-chat-streaming',
      'director-chat-queued-list',
      'director-chat-msg',
    ])
    expect(wrapper.find('[data-testid="director-chat-queued-list"]').text()).toContain('第二问（排队）')

    onEvent!({ type: 'done', message: { id: 31, role: 'assistant', content: '已处理', tools: [], created_at: '2026-12-23 10:31:00' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })
})
