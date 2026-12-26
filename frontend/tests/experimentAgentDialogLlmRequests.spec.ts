import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { ExperimentAgentEvent, ExperimentAgentTrace } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  getExperimentAgentLlmRequests: vi.fn(),
}))

import { api, getExperimentAgentLlmRequests } from '../src/api/client'
import ExperimentAgentDialog from '../src/components/ExperimentAgentDialog.vue'
import LlmRequestDialog from '../src/components/LlmRequestDialog.vue'

const EXP_ID = 123

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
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

function makeTrace(overrides: Partial<ExperimentAgentTrace> = {}): ExperimentAgentTrace {
  return {
    experiment_id: EXP_ID,
    serial: 5,
    status: 'done',
    active: false,
    model: 'gpt-test',
    started_at: '2026-12-23T07:00:00',
    finished_at: '2026-12-23T07:05:00',
    summary: '',
    error: '',
    context: { total: 32000, used: 12000, percent: 37.5, compact_ratio: 0.75, compact_trigger: 22000, compactions: 1 },
    events: [],
    ...overrides,
  }
}

function baseEvents(): ExperimentAgentEvent[] {
  return [
    { seq: 1, type: 'user', content: '第一条用户消息', status: 'sent' },
    { seq: 2, type: 'assistant', content: '第一条助手回复' },
    { seq: 3, type: 'user', content: '最后一条用户消息', status: 'sent' },
    { seq: 4, type: 'assistant', content: '最后一条助手回复' },
  ]
}

function llmRequest(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'experiment_agent',
    message_id: 3,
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
      { key: 'system_prompt', label: '系统提示词', source: 'system_prompt', text: '你是执行者 Agent。', empty: false },
    ],
    response_body: { content: '执行者 Agent 回答', finish_reason: 'stop', model: 'gpt-test' },
    error: '',
    duration_ms: 500,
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

let wrappers: any[] = []

function mountDialog(trace: ExperimentAgentTrace, props: Record<string, any> = {}) {
  vi.mocked(api.get).mockResolvedValue(trace)
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: trace.experiment_id, serial: trace.serial, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function mountDialogReady(trace: ExperimentAgentTrace, props: Record<string, any> = {}) {
  const wrapper = mountDialog(trace, props)
  await flushPromises()
  return wrapper
}

function llmDialogComponent(wrapper: any) {
  return wrapper.findComponent(LlmRequestDialog)
}

function closeLlmDialog(wrapper: any) {
  const comp = llmDialogComponent(wrapper)
  comp.findComponent({ name: 'ElDialog' }).vm.$emit('update:modelValue', false)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  vi.mocked(getExperimentAgentLlmRequests).mockResolvedValue({ requests: [], message_id: null, active: false } as any)
  vi.mocked(api.post).mockResolvedValue({ ok: true, queued: false, seq: 3 } as any)
})

afterEach(() => {
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers = []
  vi.useRealTimers()
})

describe('ExperimentAgentDialog 消息 LLM 请求入口', () => {
  it('每条用户与助手消息下方都有查看 LLM 请求图标，时间仍保留', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    const events = wrapper.findAll('[data-testid="exp-agent-event"]')
    expect(events).toHaveLength(4)
    events.forEach((ev) => {
      expect(ev.find('[data-testid="exp-agent-event-time"]').exists()).toBe(true)
      expect(ev.find('.msg-actions').exists()).toBe(true)
      const info = ev.find('[data-testid="exp-agent-llm-info"]')
      expect(info.exists()).toBe(true)
      expect(info.attributes('aria-label')).toBe('查看 LLM 请求')
      expect(info.classes()).toContain('msg-action-btn')
    })
  })

  it('错误气泡有 seq 时也显示查看 LLM 请求图标', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({ events: [{ seq: 5, type: 'error', content: '模型请求超时' }] }),
    )
    const errEvent = wrapper.find('[data-testid="exp-agent-event"][data-type="error"]')
    expect(errEvent.find('[data-testid="exp-agent-llm-info"]').exists()).toBe(true)
  })

  it('点击用户消息信息图标以 messageId 调用接口并打开弹窗展示请求内容', async () => {
    vi.mocked(getExperimentAgentLlmRequests).mockResolvedValue({ requests: [llmRequest({ message_id: 1 })], message_id: 1, active: false } as any)
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    await userEvents[0].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()

    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(1)
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledWith(EXP_ID, { messageId: 1 })
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)
    expect(llmDialogComponent(wrapper).find('[data-testid="dialog-title"]').text()).toContain('第 1 条消息')
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('执行者 Agent 回答')
    expect(wrapper.find('[data-testid="llm-request-headers-0"]').text()).toContain('Bearer ***')
    // 已结束且无运行中请求：不显示实时提示、不再轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(1)
  })

  it('点击助手消息信息图标使用助手事件自身的 seq', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    const assistantEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="assistant"]')
    await assistantEvents[0].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledWith(EXP_ID, { messageId: 2 })
  })

  it('消息没有请求记录时展示空态', async () => {
    vi.mocked(getExperimentAgentLlmRequests).mockResolvedValue({ requests: [], message_id: 2, active: false } as any)
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.findAll('[data-testid="exp-agent-event"][data-type="assistant"]')[0].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无 LLM 请求记录')
  })

  it('加载失败时展示错误信息', async () => {
    vi.mocked(getExperimentAgentLlmRequests).mockRejectedValue(new Error('接口 500'))
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')[0].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-error"]').text()).toContain('接口 500')
  })

  it('重试记录（失败 + 重试成功）全部展示并带重试标记', async () => {
    vi.mocked(getExperimentAgentLlmRequests).mockResolvedValue({
      requests: [
        llmRequest({ id: 11, round_no: 1, attempt_no: 1, status: 'error', error: '上游超时', response_body: null }),
        llmRequest({ id: 12, round_no: 1, attempt_no: 2, status: 'success', response_body: { content: '重试后的回答' } }),
      ],
      message_id: 3,
      active: false,
    } as any)
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')[1].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-card-1"]').text()).toContain('第 1 轮 · 第 2 次请求')
    expect(wrapper.find('[data-testid="llm-request-retry-1"]').text()).toBe('重试')
    expect(wrapper.find('[data-testid="llm-request-error-text-0"]').text()).toContain('上游超时')
    expect(wrapper.find('[data-testid="llm-request-response-content-1"]').text()).toBe('重试后的回答')
  })

  it('没有 seq 的消息在非运行态打开直接空态且不请求接口', async () => {
    const events: any[] = [{ type: 'user', content: '尚未保存的消息' }]
    const wrapper = await mountDialogReady(makeTrace({ events }))
    await wrapper.find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(getExperimentAgentLlmRequests).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toContain('尚未保存')
  })
})

describe('ExperimentAgentDialog LLM 请求弹窗实时轮询', () => {
  it('首个响应为运行中请求时轮询，后续返回成功后展示响应并停止轮询', async () => {
    const running = llmRequest({ status: 'running', response_body: null, error: '' })
    const settled = llmRequest({ status: 'success', response_body: { content: '轮询得到的回答', finish_reason: 'stop' } })
    vi.mocked(getExperimentAgentLlmRequests)
      .mockResolvedValueOnce({ requests: [running], message_id: 3, active: true } as any)
      .mockResolvedValueOnce({ requests: [settled], message_id: 3, active: false } as any)
      .mockResolvedValue({ requests: [settled], message_id: 3, active: false } as any)

    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')[1].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()

    expect(getExperimentAgentLlmRequests).toHaveBeenCalledWith(EXP_ID, { messageId: 3 })
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('请求中…')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('轮询得到的回答')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)

    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(2)
  })

  it('关闭弹窗后立即停止轮询', async () => {
    vi.mocked(getExperimentAgentLlmRequests).mockResolvedValue({
      requests: [llmRequest({ status: 'running', response_body: null })],
      message_id: 3,
      active: true,
    } as any)
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')[1].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(1)

    closeLlmDialog(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(false)

    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(1)
  })

  it('Agent 运行中弹窗保持实时轮询，运行结束后下一次轮询停止', async () => {
    const runningTrace = makeTrace({ status: 'running', active: true, events: baseEvents() })
    const doneTrace = makeTrace({ status: 'done', active: false, events: baseEvents() })
    let isRunning = true
    const settled = llmRequest({ status: 'success', response_body: { content: '最终回答' } })
    vi.mocked(getExperimentAgentLlmRequests).mockResolvedValue({ requests: [settled], message_id: 3, active: false } as any)

    const wrapper = mountDialog(runningTrace)
    vi.mocked(api.get).mockImplementation((() => Promise.resolve(isRunning ? runningTrace : doneTrace)) as any)
    await flushPromises()
    await wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')[1].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(1)
    // Agent 仍在运行：即使请求已成功也显示实时提示并继续轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(2)

    isRunning = false
    vi.advanceTimersByTime(1000)
    await flushPromises()
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)

    const calls = vi.mocked(getExperimentAgentLlmRequests).mock.calls.length
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(vi.mocked(getExperimentAgentLlmRequests).mock.calls.length).toBe(calls)
  })

  it('运行中提示条上的“查看本次请求”以 latest=1 打开并实时轮询', async () => {
    const runningTrace = makeTrace({ status: 'running', active: true, events: baseEvents() })
    vi.mocked(api.get).mockResolvedValue(runningTrace)
    const running = llmRequest({ status: 'running', response_body: null })
    const settled = llmRequest({ status: 'success', response_body: { content: '完成后填充' } })
    vi.mocked(getExperimentAgentLlmRequests)
      .mockResolvedValueOnce({ requests: [running], message_id: 3, active: true } as any)
      .mockResolvedValue({ requests: [settled], message_id: 3, active: false } as any)

    const wrapper = mountDialog(runningTrace)
    await flushPromises()
    const runningArea = wrapper.find('[data-testid="exp-agent-running"]')
    expect(runningArea.exists()).toBe(true)
    const btn = wrapper.find('[data-testid="exp-agent-running-llm-info"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toContain('查看本次请求')

    await btn.trigger('click')
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenNthCalledWith(1, EXP_ID, { latest: true })
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getExperimentAgentLlmRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('完成后填充')
  })

  it('运行中即使时间线为空也显示运行中提示与查看本次请求按钮', async () => {
    const runningTrace = makeTrace({ status: 'running', active: true, events: [] })
    vi.mocked(api.get).mockResolvedValue(runningTrace)
    const wrapper = mountDialog(runningTrace)
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-running"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-running-llm-info"]').exists()).toBe(true)
  })

  it('旧请求响应晚到时不会覆盖新打开消息的数据（令牌防串台）', async () => {
    const first = deferred<any>()
    const second = deferred<any>()
    vi.mocked(getExperimentAgentLlmRequests).mockImplementation(((id: number, params: any) => {
      if (params.messageId === 1) return first.promise
      if (params.messageId === 3) return second.promise
      return Promise.resolve({ requests: [] })
    }) as any)
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    const users = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')

    await users[0].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    closeLlmDialog(wrapper)
    await flushPromises()

    await users[1].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    second.resolve({ requests: [llmRequest({ id: 2, response_body: { content: '第二条消息的数据' } })] })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('第二条消息的数据')

    first.resolve({ requests: [llmRequest({ id: 1, response_body: { content: '过期数据' } })] })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('第二条消息的数据')
  })
})

describe('ExperimentAgentDialog 最后一条用户消息编辑重发', () => {
  it('只有最后一条用户消息显示编辑按钮', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvents[0].find('[data-testid="exp-agent-edit"]').exists()).toBe(false)
    expect(userEvents[1].find('[data-testid="exp-agent-edit"]').exists()).toBe(true)
    // 助手消息不显示编辑按钮
    wrapper.findAll('[data-testid="exp-agent-event"][data-type="assistant"]').forEach((ev) => {
      expect(ev.find('[data-testid="exp-agent-edit"]').exists()).toBe(false)
    })
  })

  it('Agent 运行中不显示编辑按钮', async () => {
    const wrapper = await mountDialogReady(makeTrace({ status: 'running', active: true, events: baseEvents() }))
    expect(wrapper.find('[data-testid="exp-agent-edit"]').exists()).toBe(false)
  })

  it('存在排队中的用户消息时不显示编辑按钮', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'user', content: '已发送', status: 'sent' },
      { seq: 2, type: 'assistant', content: '回复' },
      { seq: 3, type: 'user', content: '排队中', status: 'queued' },
    ]
    const wrapper = await mountDialogReady(makeTrace({ status: 'running', active: true, events }))
    expect(wrapper.find('[data-testid="exp-agent-edit"]').exists()).toBe(false)
  })

  it('点击编辑按钮显示预填原文的内联编辑器', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    const input = wrapper.find('[data-testid="exp-agent-edit-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLTextAreaElement).value).toBe('最后一条用户消息')
    expect(wrapper.find('[data-testid="exp-agent-edit-save"]').text()).toBe('保存并重新发送')
    expect(wrapper.find('[data-testid="exp-agent-edit-cancel"]').exists()).toBe(true)
    // 编辑态下该消息气泡被编辑器替换
    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvents[1].find('.bubble').exists()).toBe(false)
  })

  it('取消编辑关闭编辑器并恢复气泡', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('修改了一半')
    await wrapper.find('[data-testid="exp-agent-edit-cancel"]').trigger('click')
    expect(wrapper.find('[data-testid="exp-agent-edit-input"]').exists()).toBe(false)
    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvents[1].find('.bubble').text()).toContain('最后一条用户消息')
    expect(userEvents[1].find('[data-testid="exp-agent-edit"]').exists()).toBe(true)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('内容为空时禁用保存按钮', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('   ')
    expect(wrapper.find('[data-testid="exp-agent-edit-save"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('有内容')
    expect(wrapper.find('[data-testid="exp-agent-edit-save"]').attributes('disabled')).toBeUndefined()
  })

  it('保存调用 edit-resend 接口，乐观更新消息正文并移除其后事件', async () => {
    const reload = deferred<ExperimentAgentTrace>()
    let traceCalls = 0
    vi.mocked(api.get).mockImplementation((() => {
      traceCalls += 1
      if (traceCalls === 1) return Promise.resolve(makeTrace({ events: baseEvents() }))
      return reload.promise
    }) as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, queued: false, seq: 3 } as any)

    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: EXP_ID, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await flushPromises()

    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('  修改后的用户消息  ')
    await wrapper.find('[data-testid="exp-agent-edit-save"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/experiments/123/agent-messages/3/edit-resend', { text: '修改后的用户消息' })

    // 退出编辑态；正文已替换；seq 3 之后的事件被移除
    expect(wrapper.find('[data-testid="exp-agent-edit-input"]').exists()).toBe(false)
    const events = wrapper.findAll('[data-testid="exp-agent-event"]')
    expect(events).toHaveLength(3)
    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvents[1].find('.bubble').text()).toContain('修改后的用户消息')
    expect(wrapper.text()).not.toContain('最后一条助手回复')
    // 标记为运行中并显示运行中提示
    expect(wrapper.find('[data-testid="exp-agent-running"]').exists()).toBe(true)

    reload.resolve(makeTrace({ status: 'running', active: true, events: baseEvents() }))
    await flushPromises()
    const traceCallsAfterReload = traceCalls
    // 保存成功后立即恢复 trace 轮询
    vi.advanceTimersByTime(1000)
    await flushPromises()
    expect(traceCalls).toBeGreaterThan(traceCallsAfterReload)
  })

  it('保存失败时在编辑器内显示错误并保持编辑态', async () => {
    vi.mocked(api.post).mockRejectedValue({ detail: '仅支持编辑最后一条用户消息' })
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('新内容')
    await wrapper.find('[data-testid="exp-agent-edit-save"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="exp-agent-edit-error"]')
    expect(err.exists()).toBe(true)
    expect(err.attributes('role')).toBe('alert')
    expect(err.text()).toBe('仅支持编辑最后一条用户消息')
    expect(wrapper.find('[data-testid="exp-agent-edit-input"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="exp-agent-edit-input"]').element as HTMLTextAreaElement).value).toBe('新内容')
  })

  it('保存失败（Error 实例）时显示错误信息', async () => {
    vi.mocked(api.post).mockRejectedValue(new Error('执行者 Agent 正在运行中，无法编辑'))
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-edit-error"]').text()).toBe('执行者 Agent 正在运行中，无法编辑')
  })

  it('保存中重复点击只提交一次（防重复提交）', async () => {
    const pending = deferred<any>()
    vi.mocked(api.post).mockReturnValue(pending.promise as any)
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('新内容')
    const saveBtn = wrapper.find('[data-testid="exp-agent-edit-save"]')
    await saveBtn.trigger('click')
    await saveBtn.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(saveBtn.attributes('disabled')).toBeDefined()

    pending.resolve({ ok: true, queued: false, seq: 3 })
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('保存进行中不显示其他消息的编辑按钮', async () => {
    const pending = deferred<any>()
    vi.mocked(api.post).mockReturnValue(pending.promise as any)
    const wrapper = await mountDialogReady(makeTrace({ events: baseEvents() }))
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('新内容')
    await wrapper.find('[data-testid="exp-agent-edit-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-edit-cancel"]').attributes('disabled')).toBeDefined()
    pending.resolve({ ok: true, queued: false, seq: 3 })
    await flushPromises()
  })

  it('编辑重发时已打开的 LLM 弹窗在运行期间继续轮询并补充响应', async () => {
    const runningTrace = makeTrace({ status: 'running', active: true, events: baseEvents() })
    const doneTrace = makeTrace({ status: 'done', active: false, events: baseEvents() })
    let current = makeTrace({ events: baseEvents() })
    const running = llmRequest({ status: 'running', response_body: null })
    const settled = llmRequest({ status: 'success', response_body: { content: '重发后的回答' } })
    vi.mocked(getExperimentAgentLlmRequests)
      .mockResolvedValueOnce({ requests: [llmRequest({ status: 'success' })], message_id: 3, active: false } as any)
      .mockResolvedValueOnce({ requests: [running], message_id: 3, active: true } as any)
      .mockResolvedValue({ requests: [settled], message_id: 3, active: false } as any)

    const wrapper = await mountDialogReady(current)
    vi.mocked(api.get).mockImplementation((() => Promise.resolve(current)) as any)
    current = runningTrace
    await wrapper.find('[data-testid="exp-agent-edit"]').trigger('click')
    await wrapper.find('[data-testid="exp-agent-edit-input"]').setValue('重新发送的问题')
    await wrapper.find('[data-testid="exp-agent-edit-save"]').trigger('click')
    await flushPromises()

    // 打开该消息的 LLM 请求弹窗（此时请求已成功，但 Agent 正在运行）
    await wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')[1].find('[data-testid="exp-agent-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)

    current = doneTrace
    vi.advanceTimersByTime(1000)
    await flushPromises()
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('重发后的回答')
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
  })
})
