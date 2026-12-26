import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  compactDirector: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getDirectorLlmRequests: vi.fn(),
  getDirectorSummary: vi.fn(),
  compactCoordinator: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

import { api, getDirectorLlmRequests, streamRequest } from '../src/api/client'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'
import LlmRequestDialog from '../src/components/LlmRequestDialog.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: { type: Boolean, default: false }, title: { type: String, default: '' } },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [
            h('h3', { 'data-testid': 'dialog-title' }, props.title || ''),
            slots.default ? slots.default() : null,
          ])
        : null
  },
})

function defaultMessages(): any[] {
  return [
    { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-25 09:00:00' },
    { id: 2, role: 'assistant', content: '回答一', tools: [], created_at: '2026-12-25 09:01:00' },
    { id: 3, role: 'user', content: '第二问', tools: [], created_at: '2026-12-25 09:02:00' },
    { id: 4, role: 'assistant', content: '回答二', tools: [], created_at: '2026-12-25 09:03:00' },
  ]
}

function history(overrides: Record<string, any> = {}): any {
  return {
    messages: defaultMessages(),
    generating: false,
    available_tools: [{ name: 'read_strategy', description: '读取项目研究战略与目标方向台账' }],
    system_prompt: '你是项目模型训练专家。',
    agent_ready: true,
    can_send: true,
    ...overrides,
  }
}

function llmRequest(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'chat',
    message_id: 2,
    turn_id: 1,
    round_no: 1,
    attempt_no: 1,
    status: 'success',
    model: 'gpt-test',
    provider: 'openai',
    base_url: 'https://api.example.com/v1',
    request_url: 'https://api.example.com/v1/chat/completions',
    request_headers: { Authorization: 'Bearer ***' },
    request_body: { model: 'gpt-test', messages: [] },
    prompt_segments: [
      { key: 'system_prompt', label: '系统提示词', source: 'system_prompt', text: '你是项目模型训练专家。', empty: false },
    ],
    response_body: { content: '模型训练专家回答', finish_reason: 'stop', model: 'gpt-test' },
    error: '',
    duration_ms: 600,
    created_at: '2026-12-25 10:00:00',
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
    global: { stubs: { teleport: true, 'el-dialog': ElDialogStub } },
  })
}

function captureStream() {
  const stream = deferred<void>()
  let onEvent: ((ev: any) => void) | null = null
  let lastPath = ''
  let lastBody: any = null
  vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
    lastPath = path
    lastBody = body
    onEvent = cb
    return stream.promise
  }) as any)
  return {
    stream,
    emit: (ev: any) => onEvent?.(ev),
    path: () => lastPath,
    body: () => lastBody,
  }
}

function llmDialogComponent(wrapper: any) {
  return wrapper.findComponent(LlmRequestDialog)
}

function closeLlmDialog(wrapper: any) {
  const comp = llmDialogComponent(wrapper)
  comp.findComponent({ name: 'ElDialog' }).vm.$emit('update:modelValue', false)
}

async function startTurn(wrapper: any, text = '新问题') {
  await wrapper.find('[data-testid="director-chat-input"]').setValue(text)
  await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  vi.mocked(api.get).mockResolvedValue(history())
  vi.mocked(getDirectorLlmRequests).mockResolvedValue({ requests: [], turn_id: null, message_id: null, active: false } as any)
  vi.mocked(streamRequest).mockResolvedValue(undefined as any)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('DirectorChatPanel 消息 LLM 请求查看', () => {
  it('每条用户/助手消息下方都有查看 LLM 请求图标，时间仍保留；系统提示无图标', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-25 09:00:00' },
          { id: 9, role: 'system', content: '平台提示', created_at: '2026-12-25 09:00:30' },
          { id: 2, role: 'assistant', content: '回答一', tools: [], created_at: '2026-12-25 09:01:00' },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(2)
    msgs.forEach((m) => {
      expect(m.find('[data-testid="director-chat-msg-time"]').exists()).toBe(true)
      expect(m.find('.msg-actions').exists()).toBe(true)
      const info = m.find('[data-testid="director-chat-llm-info"]')
      expect(info.exists()).toBe(true)
      expect(info.attributes('aria-label')).toBe('查看 LLM 请求')
      expect(info.classes()).toContain('msg-action-btn')
    })
    const note = wrapper.find('[data-testid="director-chat-system-note"]')
    expect(note.exists()).toBe(true)
    expect(note.find('[data-testid="director-chat-llm-info"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('点击助手消息信息图标以 messageId 调用接口并打开弹窗展示请求', async () => {
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({
      requests: [llmRequest({ message_id: 2, response_body: { content: '模型训练专家回答' } })],
      turn_id: 1,
      message_id: 2,
      active: false,
    } as any)
    const wrapper = mountPanel(7)
    await flushPromises()
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    await msgs[1].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()

    expect(getDirectorLlmRequests).toHaveBeenCalledTimes(1)
    expect(getDirectorLlmRequests).toHaveBeenCalledWith(7, { messageId: 2 })
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toContain('模型训练专家 · 查看 LLM 请求')
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-headers-0"]').text()).toContain('Bearer ***')
    expect(wrapper.find('[data-testid="llm-request-body-0"]').text()).toContain('gpt-test')
    expect(wrapper.find('[data-testid="llm-request-segment-0-0"]').text()).toContain('系统提示词')
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('模型训练专家回答')
    // 已落库消息无实时提示、不再轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('点击用户消息的信息图标使用用户消息自身 id', async () => {
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[0].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledWith(7, { messageId: 1 })
    wrapper.unmount()
  })

  it('消息没有请求记录时展示空态', async () => {
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({ requests: [], turn_id: null, message_id: 2, active: false } as any)
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[1].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无 LLM 请求记录')
    wrapper.unmount()
  })

  it('加载失败时展示错误信息', async () => {
    vi.mocked(getDirectorLlmRequests).mockRejectedValue(new Error('接口 500'))
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[1].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-error"]').text()).toContain('接口 500')
    wrapper.unmount()
  })

  it('未落库消息（id=null）非生成态时打开弹窗直接空态且不请求接口', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          { id: 1, role: 'user', content: '已保存问题', tools: [], created_at: '2026-12-25 09:00:00' },
          { id: null, role: 'assistant', content: '本地临时回复', tools: [], created_at: '2026-12-25 09:01:00' },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[1].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDirectorLlmRequests).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toContain('尚未保存')
    wrapper.unmount()
  })

  it('未落库消息（id=null）生成中时用 latest=1 查询', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    const cap = captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    await startTurn(wrapper, '正在发送的问题')
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({
      requests: [llmRequest({ status: 'running', response_body: null })],
      active: true,
    } as any)

    await wrapper.find('[data-testid="director-chat-msg"] [data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledWith(7, { latest: true })
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    cap.emit({ type: 'done', message: { id: 9, role: 'assistant', content: '完成', tools: [] } })
    cap.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('流式气泡信息按钮以 latest=1 打开，并轮询填充响应后停止', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    const cap = captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    await startTurn(wrapper, '现在进展如何？')

    const running = llmRequest({ status: 'running', response_body: null, error: '' })
    const settled = llmRequest({ status: 'success', response_body: { content: '轮询得到的回答', finish_reason: 'stop' } })
    vi.mocked(getDirectorLlmRequests).mockResolvedValueOnce({ requests: [running], active: true } as any)
    vi.mocked(getDirectorLlmRequests).mockResolvedValueOnce({ requests: [settled], active: false } as any)
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({ requests: [settled], active: false } as any)

    const streamBtn = wrapper.find('[data-testid="director-chat-streaming-llm-info"]')
    expect(streamBtn.exists()).toBe(true)
    expect(streamBtn.text()).toContain('查看本次请求')
    await streamBtn.trigger('click')
    await flushPromises()

    expect(getDirectorLlmRequests).toHaveBeenNthCalledWith(1, 7, { latest: true })
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('本轮 LLM 请求')
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('请求中…')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    // 1.5s 后轮询：响应填充完成；此时仍在生成中，继续轮询
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('轮询得到的回答')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(false)

    // 轮次结束：下一次轮询拿到最终结果后停止
    cap.emit({ type: 'done', message: { id: 9, role: 'assistant', content: '轮询得到的回答', tools: [] } })
    cap.stream.resolve()
    await flushPromises()
    vi.advanceTimersByTime(1500)
    await flushPromises()
    const callsAfterFinal = vi.mocked(getDirectorLlmRequests).mock.calls.length
    expect(callsAfterFinal).toBeGreaterThanOrEqual(3)
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(vi.mocked(getDirectorLlmRequests).mock.calls.length).toBe(callsAfterFinal)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('关闭弹窗后立即停止轮询', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    const cap = captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    await startTurn(wrapper, '问题')
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({
      requests: [llmRequest({ status: 'running', response_body: null })],
      active: true,
    } as any)

    await wrapper.find('[data-testid="director-chat-streaming-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledTimes(1)

    closeLlmDialog(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(false)

    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledTimes(1)

    cap.emit({ type: 'done', message: { id: 9, role: 'assistant', content: '完成', tools: [] } })
    cap.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('卸载面板后停止轮询', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ messages: [] }))
    captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    await startTurn(wrapper, '问题')
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({
      requests: [llmRequest({ status: 'running', response_body: null })],
      active: true,
    } as any)
    await wrapper.find('[data-testid="director-chat-streaming-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledTimes(1)
    wrapper.unmount()
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledTimes(1)
  })

  it('重试记录（第 1 次失败、第 2 次成功）全部展示，带重试标记与第 2 次响应', async () => {
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({
      requests: [
        llmRequest({ id: 11, round_no: 1, attempt_no: 1, status: 'error', error: '上游超时', response_body: null }),
        llmRequest({ id: 12, round_no: 1, attempt_no: 2, status: 'success', response_body: { content: '重试后的回答' } }),
      ],
    } as any)
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[1].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-card-0"]').text()).toContain('第 1 轮 · 第 1 次请求')
    expect(wrapper.find('[data-testid="llm-request-card-1"]').text()).toContain('第 1 轮 · 第 2 次请求')
    expect(wrapper.find('[data-testid="llm-request-retry-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-request-retry-1"]').text()).toBe('重试')
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('失败')
    expect(wrapper.find('[data-testid="llm-request-status-1"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-error-text-0"]').text()).toContain('上游超时')
    expect(wrapper.find('[data-testid="llm-request-response-content-1"]').text()).toBe('重试后的回答')
    wrapper.unmount()
  })

  it('旧请求响应晚到时不会覆盖新打开消息的数据（令牌防串台）', async () => {
    const first = deferred<any>()
    const second = deferred<any>()
    vi.mocked(getDirectorLlmRequests).mockImplementation(((pid: number, params: any) => {
      if (params.messageId === 1) return first.promise
      if (params.messageId === 2) return second.promise
      return Promise.resolve({ requests: [] })
    }) as any)
    const wrapper = mountPanel(7)
    await flushPromises()

    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    await msgs[0].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    closeLlmDialog(wrapper)
    await flushPromises()

    await msgs[1].find('[data-testid="director-chat-llm-info"]').trigger('click')
    await flushPromises()
    second.resolve({ requests: [llmRequest({ id: 2, response_body: { content: '第二条消息的数据' } })] })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('第二条消息的数据')

    first.resolve({ requests: [llmRequest({ id: 1, response_body: { content: '过期数据' } })] })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('第二条消息的数据')
    expect(wrapper.find('[data-testid="llm-request-dialog"]').text()).not.toContain('过期数据')
    wrapper.unmount()
  })
})

describe('DirectorChatPanel 最后一条用户消息编辑重发', () => {
  it('仅最后一条用户消息显示编辑铅笔，其余消息不显示', async () => {
    const wrapper = mountPanel(7)
    await flushPromises()
    const pencils = wrapper.findAll('[data-testid="director-chat-edit"]')
    expect(pencils).toHaveLength(1)
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs[2].find('[data-testid="director-chat-edit"]').exists()).toBe(true)
    expect(msgs[0].find('[data-testid="director-chat-edit"]').exists()).toBe(false)
    expect(msgs[1].find('[data-testid="director-chat-edit"]').exists()).toBe(false)
    expect(msgs[3].find('[data-testid="director-chat-edit"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('生成中隐藏编辑铅笔', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    expect(wrapper.findAll('[data-testid="director-chat-edit"]')).toHaveLength(1)
    await startTurn(wrapper, '新问题')
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="director-chat-edit"]')).toHaveLength(0)
    wrapper.unmount()
  })

  it('存在排队中用户消息时隐藏编辑铅笔', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history({
        messages: [
          { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-25 09:00:00' },
          { id: 2, role: 'assistant', content: '回答一', tools: [], created_at: '2026-12-25 09:01:00' },
          { id: 3, role: 'user', content: '排队中的问题', status: 'queued', tools: [], created_at: '2026-12-25 09:02:00' },
        ],
      }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    expect(wrapper.findAll('[data-testid="director-chat-edit"]')).toHaveLength(0)
    wrapper.unmount()
  })

  it('点击铅笔切换为内联编辑器并预填当前内容，点击取消恢复气泡', async () => {
    const wrapper = mountPanel(7)
    await flushPromises()
    const target = () => wrapper.findAll('[data-testid="director-chat-msg"]')[2]
    await target().find('[data-testid="director-chat-edit"]').trigger('click')
    const input = target().find('[data-testid="director-chat-edit-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLTextAreaElement).value).toBe('第二问')
    expect(target().find('[data-testid="director-chat-edit-save"]').text()).toBe('保存并重新发送')
    expect(target().find('[data-testid="director-chat-edit-cancel"]').text()).toBe('取消')
    expect(target().find('[data-testid="director-chat-edit"]').exists()).toBe(false)
    // 编辑器替换了原气泡内容
    expect(target().find('.bubble').exists()).toBe(false)

    await input.setValue('不会保存的修改')
    await target().find('[data-testid="director-chat-edit-cancel"]').trigger('click')
    expect(target().find('[data-testid="director-chat-edit-input"]').exists()).toBe(false)
    expect(target().find('.bubble').text()).toContain('第二问')
    expect(wrapper.find('[data-testid="director-chat-edit"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('空文本时禁用保存按钮', async () => {
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    const save = () => wrapper.find('[data-testid="director-chat-edit-save"]')
    expect(save().attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('   ')
    expect(save().attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('新的问题')
    expect(save().attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('保存调用 edit-resend SSE，携带 text 与 goal_id，乐观更新并移除旧助手回复', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    const cap = captureStream()
    const wrapper = mountPanel(7, { goalId: 4 })
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="director-chat-edit-save"]').trigger('click')
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/projects/7/director/messages/3/edit-resend')
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '修改后的问题', goal_id: 4 })

    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(3)
    expect(msgs[2].text()).toContain('修改后的问题')
    expect(wrapper.find('[data-testid="director-chat-thread"]').text()).not.toContain('回答二')
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="director-chat-queue-hint"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="director-chat-edit"]')).toHaveLength(0)

    cap.emit({ type: 'text', text: '新的回复' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-streaming"]').text()).toContain('新的回复')
    cap.emit({ type: 'done', message: { id: 50, role: 'assistant', content: '新的回复', tools: [] } })
    cap.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('未传 goalId 时 edit-resend 请求体只包含 text', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="director-chat-edit-save"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '修改后的问题' })
    wrapper.unmount()
  })

  it('双击保存只发起一次 edit-resend 请求', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('防重复提交')
    const btn = wrapper.find('[data-testid="director-chat-edit-save"]')
    btn.element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    btn.element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('done 后刷新对话历史，展示持久化后的消息', async () => {
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(history())
      return Promise.resolve(
        history({
          messages: [
            { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-25 09:00:00' },
            { id: 2, role: 'assistant', content: '回答一', tools: [], created_at: '2026-12-25 09:01:00' },
            { id: 3, role: 'user', content: '修改后的问题', tools: [], created_at: '2026-12-25 09:02:00' },
            { id: 5, role: 'assistant', content: '持久化的新回答', tools: [], created_at: '2026-12-25 09:05:00' },
          ],
        }),
      )
    })
    const cap = captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    expect(getCalls).toBe(1)
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="director-chat-edit-save"]').trigger('click')
    await flushPromises()
    cap.emit({ type: 'done', message: { id: 5, role: 'assistant', content: '持久化的新回答', tools: [] } })
    cap.stream.resolve()
    await flushPromises()

    expect(getCalls).toBeGreaterThanOrEqual(2)
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(4)
    expect(msgs[2].text()).toContain('修改后的问题')
    expect(msgs[3].text()).toContain('持久化的新回答')
    // 刷新后仍是最后一条用户消息可编辑
    expect(msgs[2].find('[data-testid="director-chat-edit"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('error 事件显示 director-chat-edit-error 并刷新对话、恢复编辑态', async () => {
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/7/director/messages') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      return Promise.resolve(history())
    })
    const cap = captureStream()
    const wrapper = mountPanel(7)
    await flushPromises()
    const before = getCalls
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('会失败的问题')
    await wrapper.find('[data-testid="director-chat-edit-save"]').trigger('click')
    await flushPromises()
    cap.emit({ type: 'error', message: '模型调用失败：500' })
    cap.stream.resolve()
    await flushPromises()

    expect(getCalls).toBeGreaterThan(before)
    const err = wrapper.find('[data-testid="director-chat-edit-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('模型调用失败：500')
    expect(wrapper.find('[data-testid="director-chat-error"]').text()).toContain('模型调用失败：500')
    // 失败后恢复编辑态并保留用户输入，便于重试
    expect(wrapper.find('[data-testid="director-chat-edit-input"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="director-chat-edit-input"]').element as HTMLTextAreaElement).value).toBe('会失败的问题')
    expect(wrapper.find('[data-testid="director-chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('SSE 传输异常同样显示编辑错误并可重试', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    vi.mocked(streamRequest).mockRejectedValue(new Error('服务端 409：正在生成中，无法编辑'))
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('异常问题')
    await wrapper.find('[data-testid="director-chat-edit-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-edit-error"]').text()).toContain('正在生成中，无法编辑')
    expect((wrapper.find('[data-testid="director-chat-edit-input"]').element as HTMLTextAreaElement).value).toBe('异常问题')
    expect(wrapper.find('[data-testid="director-chat-edit-save"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('编辑保存后仍可查看该消息的 LLM 请求', async () => {
    vi.mocked(api.get).mockResolvedValue(history())
    captureStream()
    vi.mocked(getDirectorLlmRequests).mockResolvedValue({
      requests: [llmRequest({ message_id: 3, response_body: { content: '新回答' } })],
    } as any)
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.findAll('[data-testid="director-chat-msg"]')[2].find('[data-testid="director-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="director-chat-edit-input"]').setValue('编辑后')
    await wrapper.find('[data-testid="director-chat-edit-save"]').trigger('click')
    await flushPromises()
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    const info = msgs[2].find('[data-testid="director-chat-llm-info"]')
    expect(info.exists()).toBe(true)
    await info.trigger('click')
    await flushPromises()
    expect(getDirectorLlmRequests).toHaveBeenCalledWith(7, { messageId: 3 })
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('新回答')
    wrapper.unmount()
  })
})
