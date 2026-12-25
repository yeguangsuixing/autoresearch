import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { Subagent, SubagentEvent, SubagentEventsResult } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportSubagent: vi.fn(),
  getSubagentLlmRequests: vi.fn(),
}))

import { api, getSubagentLlmRequests } from '../src/api/client'
import SubagentDialog from '../src/components/SubagentDialog.vue'
import LlmRequestDialog from '../src/components/LlmRequestDialog.vue'

const GID = 4
const SID = 9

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

function makeSubagent(overrides: Partial<Subagent> = {}): Subagent {
  return {
    id: SID,
    goal_id: GID,
    title: '调研数据清洗',
    objective: '检查数据集中异常样本并给出处理建议',
    mode: 'background',
    status: 'done',
    summary: '发现 3 个异常样本',
    error: '',
    created_at: '2026-12-24 10:00:00',
    started_at: '2026-12-24 10:00:01',
    finished_at: '2026-12-24 10:05:00',
    updated_at: '2026-12-24 10:05:00',
    events_count: 0,
    last_event_at: null,
    ...overrides,
  }
}

function ev(seq: number, type: string, data: any, created_at?: string): SubagentEvent {
  return { seq, type, data, created_at: created_at ?? `2026-12-24 10:00:0${Math.min(seq, 9)}` }
}

function eventsRes(items: SubagentEvent[], status: string, summary = ''): SubagentEventsResult {
  return { items, status, summary }
}

function baseEvents(): SubagentEvent[] {
  return [
    ev(1, 'user', { text: '请检查数据集异常样本' }),
    ev(2, 'reasoning', { text: '先看看数据分布' }),
    ev(3, 'text', { text: '初步结论：存在 3 个异常样本' }),
    ev(4, 'tool_call', { id: 'call_1', name: 'run_bash', arguments: '{"command":"ls"}' }),
    ev(5, 'tool_result', { id: 'call_1', output: 'a.csv\nb.csv', ok: true }),
    ev(6, 'error', { message: '模型请求超时' }),
  ]
}

function llmRequest(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'subagent',
    message_id: 3,
    turn_id: null,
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
      { key: 'system_prompt', label: '系统提示词', source: 'system_prompt', text: '你是子 Agent。', empty: false },
    ],
    response_body: { content: '子 Agent 回答', finish_reason: 'stop', model: 'gpt-test' },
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

function mockSubagent(detail: Subagent, events: SubagentEventsResult) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/goals/${GID}/subagents/${SID}`) return Promise.resolve(detail as any)
    if (url === `/goals/${GID}/subagents/${SID}/events?after_seq=0`) return Promise.resolve(events as any)
    if (url.startsWith(`/goals/${GID}/subagents/${SID}/events?after_seq=`)) {
      return Promise.resolve({ items: [], status: detail.status, summary: detail.summary } as any)
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function mountDialog(props: Record<string, any> = {}) {
  const wrapper = mount(SubagentDialog, {
    props: { modelValue: true, goalId: GID, subagentId: SID, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function mountDialogReady(
  detail: Subagent = makeSubagent(),
  events: SubagentEventsResult = eventsRes(baseEvents(), detail.status),
  props: Record<string, any> = {},
) {
  mockSubagent(detail, events)
  const wrapper = mountDialog(props)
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
  vi.mocked(getSubagentLlmRequests).mockResolvedValue({ requests: [], message_id: null, active: false } as any)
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

describe('SubagentDialog 事件 LLM 请求入口', () => {
  it('助手文本气泡下方有查看 LLM 请求图标，时间仍保留', async () => {
    const wrapper = await mountDialogReady()
    const textEvents = wrapper.findAll('[data-testid="subagent-event"][data-type="text"]')
    expect(textEvents).toHaveLength(1)
    expect(textEvents[0].find('[data-testid="subagent-event-time"]').exists()).toBe(true)
    expect(textEvents[0].find('.msg-actions').exists()).toBe(true)
    const info = textEvents[0].find('[data-testid="subagent-llm-info"]')
    expect(info.exists()).toBe(true)
    expect(info.attributes('aria-label')).toBe('查看 LLM 请求')
    expect(info.classes()).toContain('msg-action-btn')
  })

  it('用户、思考、工具、错误条目都有查看 LLM 请求图标', async () => {
    const wrapper = await mountDialogReady()
    for (const type of ['user', 'reasoning', 'tool', 'error']) {
      const item = wrapper.find(`[data-testid="subagent-event"][data-type="${type}"]`)
      expect(item.exists()).toBe(true)
      expect(item.find('[data-testid="subagent-llm-info"]').exists()).toBe(true)
      expect(item.find('[data-testid="subagent-event-time"]').exists()).toBe(true)
    }
  })

  it('不提供编辑重发（无铅笔按钮）', async () => {
    const wrapper = await mountDialogReady()
    expect(wrapper.find('.msg-edit-btn').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-edit"]').exists()).toBe(false)
    const text = wrapper.find('[data-testid="subagent-event"][data-type="text"]').text()
    expect(text).not.toContain('✎')
  })

  it('点击助手文本图标按事件 seq 调用接口并打开弹窗展示请求', async () => {
    vi.mocked(getSubagentLlmRequests).mockResolvedValue({
      requests: [llmRequest({ message_id: 3 })],
      message_id: 3,
      active: false,
    } as any)
    const wrapper = await mountDialogReady()
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()

    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)
    expect(getSubagentLlmRequests).toHaveBeenCalledWith(GID, SID, { messageId: 3 })
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)
    expect(llmDialogComponent(wrapper).find('[data-testid="dialog-title"]').text()).toContain('第 3 步')
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('子 Agent 回答')
    expect(wrapper.find('[data-testid="llm-request-headers-0"]').text()).toContain('Bearer ***')
    expect(wrapper.find('[data-testid="llm-request-body-0"]').text()).toContain('gpt-test')
    // 已结束且无运行中请求：不显示实时提示、不再轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)
  })

  it('点击工具条目图标使用 tool_call 事件的 seq', async () => {
    const wrapper = await mountDialogReady()
    await wrapper
      .find('[data-testid="subagent-event"][data-type="tool"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledWith(GID, SID, { messageId: 4 })
  })

  it('点击错误条目图标使用 error 事件的 seq', async () => {
    const wrapper = await mountDialogReady()
    await wrapper
      .find('[data-testid="subagent-event"][data-type="error"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledWith(GID, SID, { messageId: 6 })
  })

  it('没有请求记录时展示空态', async () => {
    vi.mocked(getSubagentLlmRequests).mockResolvedValue({ requests: [], message_id: 3, active: false } as any)
    const wrapper = await mountDialogReady()
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无 LLM 请求记录')
  })

  it('加载失败时展示错误信息', async () => {
    vi.mocked(getSubagentLlmRequests).mockRejectedValue(new Error('接口 500'))
    const wrapper = await mountDialogReady()
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-error"]').text()).toContain('接口 500')
    expect(wrapper.find('[data-testid="llm-request-loading"]').exists()).toBe(false)
  })

  it('重试记录（第 1 次失败 + 第 2 次成功）全部展示并带重试标记', async () => {
    vi.mocked(getSubagentLlmRequests).mockResolvedValue({
      requests: [
        llmRequest({ id: 11, round_no: 1, attempt_no: 1, status: 'error', error: '上游超时', response_body: null }),
        llmRequest({ id: 12, round_no: 1, attempt_no: 2, status: 'success', response_body: { content: '重试后的回答' } }),
      ],
      message_id: 3,
      active: false,
    } as any)
    const wrapper = await mountDialogReady()
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[data-testid^="llm-request-card-"]')).toHaveLength(2)
    expect(wrapper.find('[data-testid="llm-request-error-text-0"]').text()).toContain('上游超时')
    expect(wrapper.find('[data-testid="llm-request-retry-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-request-retry-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('失败')
    expect(wrapper.find('[data-testid="llm-request-status-1"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-response-content-1"]').text()).toBe('重试后的回答')
  })

  it('运行中显示“查看本次请求”按钮，点击以 latest=1 打开并实时轮询', async () => {
    vi.mocked(getSubagentLlmRequests).mockResolvedValue({
      requests: [llmRequest({ message_id: 3 })],
      message_id: 3,
      active: false,
    } as any)
    const wrapper = await mountDialogReady(makeSubagent({ status: 'running', finished_at: null }), eventsRes(baseEvents(), 'running'))
    const runningBtn = wrapper.find('[data-testid="subagent-running-llm-info"]')
    expect(runningBtn.exists()).toBe(true)
    expect(runningBtn.text()).toContain('查看本次请求')
    await runningBtn.trigger('click')
    await flushPromises()

    expect(getSubagentLlmRequests).toHaveBeenCalledWith(GID, SID, { latest: true })
    expect(llmDialogComponent(wrapper).find('[data-testid="dialog-title"]').text()).toContain('本轮 LLM 请求')
    // 子 Agent 仍在运行：显示实时提示，并按 1.5s 继续轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(2)
  })

  it('子 Agent 已结束时不显示运行中提示按钮', async () => {
    const wrapper = await mountDialogReady()
    expect(wrapper.find('[data-testid="subagent-running-llm-info"]').exists()).toBe(false)
  })

  it('运行中轮询：首次请求中、第二次成功 → 展示响应且停止轮询', async () => {
    vi.mocked(getSubagentLlmRequests)
      .mockResolvedValueOnce({
        requests: [llmRequest({ id: 21, status: 'running', response_body: null })],
        message_id: 3,
        active: true,
      } as any)
      .mockResolvedValueOnce({
        requests: [llmRequest({ id: 21, status: 'success', response_body: { content: '完成后补充的响应' } })],
        message_id: 3,
        active: false,
      } as any)
    const wrapper = await mountDialogReady(makeSubagent({ status: 'running', finished_at: null }), eventsRes(baseEvents(), 'running'))
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()

    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('完成后补充的响应')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(false)
    // 关闭弹窗后彻底停止
    closeLlmDialog(wrapper)
    await flushPromises()
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(2)
  })

  it('子 Agent 结束后轮询停止并熄灭实时提示', async () => {
    vi.mocked(getSubagentLlmRequests).mockResolvedValue({
      requests: [llmRequest({ id: 31, status: 'success', response_body: { content: '最终响应' } })],
      message_id: 3,
      active: false,
    } as any)
    const wrapper = await mountDialogReady(makeSubagent({ status: 'running', finished_at: null }), eventsRes(baseEvents(), 'running'))
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    // 子 Agent 的事件轮询返回 done 后，状态与运行提示同步结束
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === `/goals/${GID}/subagents/${SID}/events?after_seq=6`) {
        return Promise.resolve({ items: [], status: 'done', summary: '完成' } as any)
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    vi.advanceTimersByTime(2000)
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('已完成')
    expect(wrapper.find('[data-testid="subagent-running-llm-info"]').exists()).toBe(false)

    // 下一次 LLM 请求轮询（1.5s）发现已结束：熄灭实时提示并停止轮询
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(3)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('最终响应')
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)

    vi.advanceTimersByTime(9000)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(3)
  })

  it('关闭 LLM 请求弹窗后停止轮询', async () => {
    vi.mocked(getSubagentLlmRequests).mockResolvedValue({
      requests: [llmRequest({ id: 41, status: 'running', response_body: null })],
      message_id: 3,
      active: true,
    } as any)
    const wrapper = await mountDialogReady(makeSubagent({ status: 'running', finished_at: null }), eventsRes(baseEvents(), 'running'))
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)

    closeLlmDialog(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(false)
    vi.advanceTimersByTime(9000)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)
  })

  it('令牌保护：打开另一条事件后，先前在飞的过期响应被忽略', async () => {
    const first = deferred<any>()
    vi.mocked(getSubagentLlmRequests)
      .mockReturnValueOnce(first.promise)
      .mockResolvedValueOnce({ requests: [llmRequest({ id: 52, message_id: 6, response_body: { content: '新事件的响应' } })], message_id: 6, active: false } as any)
    const wrapper = await mountDialogReady()
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)

    await wrapper
      .find('[data-testid="subagent-event"][data-type="error"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('新事件的响应')

    first.resolve({ requests: [llmRequest({ id: 51, message_id: 3, response_body: { content: '过期事件的响应' } })], message_id: 3, active: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('新事件的响应')
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(2)
  })

  it('事件无 seq 且子 Agent 已结束：不调用接口，直接显示空态', async () => {
    const events = eventsRes([ev(0, 'text', { text: '没有序号的事件' })], 'done')
    const wrapper = await mountDialogReady(makeSubagent(), events)
    const info = wrapper.find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
    expect(info.exists()).toBe(true)
    await info.trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toContain('尚未保存')
  })

  it('事件无 seq 且子 Agent 运行中：以 latest=1 查询', async () => {
    const events = eventsRes([ev(0, 'text', { text: '没有序号的事件' })], 'running')
    const wrapper = await mountDialogReady(makeSubagent({ status: 'running', finished_at: null }), events)
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledWith(GID, SID, { latest: true })
  })

  it('关闭或切换子 Agent 时关闭 LLM 请求弹窗并停止轮询', async () => {
    vi.mocked(getSubagentLlmRequests).mockResolvedValue({
      requests: [llmRequest({ id: 61, status: 'running', response_body: null })],
      message_id: 3,
      active: true,
    } as any)
    const wrapper = await mountDialogReady(makeSubagent({ status: 'running', finished_at: null }), eventsRes(baseEvents(), 'running'))
    await wrapper
      .find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-llm-info"]')
      .trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(false)
    vi.advanceTimersByTime(9000)
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledTimes(1)
  })

  it('独立工具结果（无对应 tool_call）条目也显示信息图标并使用其结果事件 seq', async () => {
    const events = eventsRes(
      [ev(1, 'user', { text: '任务' }), ev(2, 'tool_result', { id: 'orphan', name: 'read_file', output: 'ok', ok: true })],
      'done',
    )
    const wrapper = await mountDialogReady(makeSubagent(), events)
    const tool = wrapper.find('[data-testid="subagent-event"][data-type="tool"]')
    expect(tool.find('[data-testid="subagent-llm-info"]').exists()).toBe(true)
    await tool.find('[data-testid="subagent-llm-info"]').trigger('click')
    await flushPromises()
    expect(getSubagentLlmRequests).toHaveBeenCalledWith(GID, SID, { messageId: 2 })
  })
})
