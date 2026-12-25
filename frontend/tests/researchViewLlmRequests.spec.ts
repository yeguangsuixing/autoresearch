import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, reactive } from 'vue'

vi.mock('../src/api/client', () => ({
  interveneGoal: vi.fn(),
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportSubagent: vi.fn(),
  getSubagentLlmRequests: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  compactCoordinator: vi.fn(),
  compactDirector: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getDirectorSummary: vi.fn(),
  getDirectorLlmRequests: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({ params: { id: '4' } })

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, getCoordinatorLlmRequests, streamRequest } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'
import LlmRequestDialog from '../src/components/LlmRequestDialog.vue'

function goalDetail(id = 4, overrides: Record<string, any> = {}): any {
  return {
    id,
    project_id: 7,
    project_name: '测试项目',
    name: '测试目标',
    domain: 0,
    metric_names: ['准确率 %'],
    labels: [],
    target: [90],
    desc: '',
    state: '研究中',
    n: 2,
    slots: null,
    tests: [['测试集A', '/data/a', '', '']],
    dataset: { ver: 1, rows: [] },
    dataset_version: 1,
    best: [80],
    top: 1,
    top_exp_id: null,
    serial: 1,
    guide: '',
    held: [],
    from_goal_id: null,
    brief: '',
    version: 1,
    config_version: 1,
    config_version_id: 1,
    owner_name: '测试用户',
    mine: true,
    share: false,
    live_count: 0,
    hist_count: 0,
    refresh_count: 0,
    max_concurrency: 2,
    device_usage: [],
    live: [],
    trend: [],
    log: [],
    can_revise: false,
    prompt_snapshot: '',
    metric_defs: [],
    conditions: [],
    base_metrics: [null],
    ...overrides,
  }
}

function graphData(goalId = 4): any {
  return { goal_id: goalId, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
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

const stubs = {
  GraphView: true,
  ReportDrawer: true,
  ReviewDialog: true,
  TargetDialog: true,
  GoalSlotPanel: true,
  SlotTimeline: true,
  TrendChart: true,
  GoalEditDialog: true,
  DatasetEditorDialog: true,
  ExperimentAgentDialog: true,
  DirectorChatPanel: true,
  teleport: true,
  'el-dialog': ElDialogStub,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function llmRequest(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'coordinator_turn',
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
      { key: 'system_prompt', label: '系统提示词', source: 'system_prompt', text: '你是目标协调者。', empty: false },
    ],
    response_body: { content: '协调者回答', finish_reason: 'stop', model: 'gpt-test' },
    error: '',
    duration_ms: 800,
    created_at: '2026-12-25 10:00:00',
    ...overrides,
  }
}

function defaultMessages(): any[] {
  return [
    { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-25 09:00:00' },
    { id: 2, role: 'assistant', content: '回答一', tools: [], created_at: '2026-12-25 09:01:00' },
    { id: 3, role: 'user', content: '第二问', tools: [], created_at: '2026-12-25 09:02:00' },
    { id: 4, role: 'assistant', content: '回答二', tools: [], created_at: '2026-12-25 09:03:00' },
  ]
}

function mockApi(historyHandler: () => Promise<any> = () => Promise.resolve({ messages: defaultMessages(), notices: [], agent_ready: true })) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return historyHandler()
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.resolve({})
  })
}

function mountView() {
  return mount(ResearchView, { global: { stubs } })
}

function llmDialogComponent(wrapper: any) {
  return wrapper.findComponent(LlmRequestDialog)
}

function closeLlmDialog(wrapper: any) {
  const comp = llmDialogComponent(wrapper)
  comp.findComponent({ name: 'ElDialog' }).vm.$emit('update:modelValue', false)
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

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [] } as any)
  vi.mocked(streamRequest).mockResolvedValue(undefined as any)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 消息 LLM 请求查看', () => {
  it('每条用户/助手消息下方都有查看 LLM 请求图标，时间仍保留', async () => {
    mockApi()
    const wrapper = mountView()
    await flushPromises()
    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    expect(msgs).toHaveLength(4)
    msgs.forEach((m) => {
      expect(m.find('[data-testid="goal-chat-msg-time"]').exists()).toBe(true)
      const info = m.find('[data-testid="goal-chat-llm-info"]')
      expect(info.exists()).toBe(true)
      expect(info.attributes('aria-label')).toBe('查看 LLM 请求')
      expect(info.classes()).toContain('msg-action-btn')
      expect(m.find('.msg-actions').exists()).toBe(true)
    })
    wrapper.unmount()
  })

  it('点击消息信息图标以 messageId 调用接口并打开弹窗展示请求', async () => {
    mockApi()
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [llmRequest({ message_id: 2 })] } as any)
    const wrapper = mountView()
    await flushPromises()
    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    await msgs[1].find('[data-testid="goal-chat-llm-info"]').trigger('click')
    await flushPromises()

    expect(getCoordinatorLlmRequests).toHaveBeenCalledTimes(1)
    expect(getCoordinatorLlmRequests).toHaveBeenCalledWith(4, { messageId: 2 })
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toContain('消息 LLM 请求')
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toContain('协调者')
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('协调者回答')
    // 已落库消息无实时提示、不再轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('点击用户消息的信息图标使用该用户消息 id', async () => {
    mockApi()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[0].find('[data-testid="goal-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledWith(4, { messageId: 1 })
    wrapper.unmount()
  })

  it('消息没有请求记录时展示空态', async () => {
    mockApi()
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [] } as any)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[1].find('[data-testid="goal-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无 LLM 请求记录')
    wrapper.unmount()
  })

  it('加载失败时展示错误信息', async () => {
    mockApi()
    vi.mocked(getCoordinatorLlmRequests).mockRejectedValue(new Error('接口 500'))
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[1].find('[data-testid="goal-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-error"]').text()).toContain('接口 500')
    wrapper.unmount()
  })

  it('未落库消息（id=null）非生成态时打开弹窗直接空态且不请求接口', async () => {
    mockApi(() => Promise.resolve({
      messages: [
        { id: 1, role: 'user', content: '已保存问题', tools: [], created_at: '2026-12-25 09:00:00' },
        { id: null, role: 'assistant', content: '本地临时回复', tools: [], created_at: '2026-12-25 09:01:00' },
      ],
      notices: [],
      agent_ready: true,
    }))
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[1].find('[data-testid="goal-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getCoordinatorLlmRequests).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toContain('尚未保存')
    wrapper.unmount()
  })

  it('未落库消息（id=null）生成中时用 latest=1 查询', async () => {
    mockApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))
    const stream = captureStream()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('正在发送的问题')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [llmRequest({ status: 'running', response_body: null })], active: true } as any)

    await wrapper.find('[data-testid="goal-chat-msg"] [data-testid="goal-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledWith(4, { latest: true })
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    stream.emit({ type: 'done', message: { id: 9, role: 'assistant', content: '完成', tools: [] } })
    stream.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('流式气泡信息按钮以 latest=1 打开，并轮询填充响应后停止', async () => {
    mockApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))
    const stream = captureStream()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('现在进展如何？')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()

    const running = llmRequest({ status: 'running', response_body: null, error: '' })
    const settled = llmRequest({ status: 'success', response_body: { content: '轮询得到的回答', finish_reason: 'stop' } })
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValueOnce({ requests: [running], active: true } as any)
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValueOnce({ requests: [settled], active: false } as any)
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [settled], active: false } as any)

    const streamBtn = wrapper.find('[data-testid="goal-chat-streaming-llm-info"]')
    expect(streamBtn.exists()).toBe(true)
    expect(streamBtn.text()).toContain('查看本次请求')
    await streamBtn.trigger('click')
    await flushPromises()

    expect(getCoordinatorLlmRequests).toHaveBeenNthCalledWith(1, 4, { latest: true })
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('本轮 LLM 请求')
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('请求中…')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    // 1.5s 后轮询：响应填充完成；此时仍在生成中，继续轮询
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('轮询得到的回答')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(false)

    // 轮次结束：下一次轮询拿到最终结果后停止（chatSending=false 且无 running/active）
    stream.emit({ type: 'done', message: { id: 9, role: 'assistant', content: '轮询得到的回答', tools: [] } })
    stream.stream.resolve()
    await flushPromises()
    vi.advanceTimersByTime(1500)
    await flushPromises()
    const callsAfterFinal = vi.mocked(getCoordinatorLlmRequests).mock.calls.length
    expect(callsAfterFinal).toBeGreaterThanOrEqual(3)
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(vi.mocked(getCoordinatorLlmRequests).mock.calls.length).toBe(callsAfterFinal)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('关闭弹窗后立即停止轮询', async () => {
    mockApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))
    const stream = captureStream()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('问题')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [llmRequest({ status: 'running', response_body: null })], active: true } as any)

    await wrapper.find('[data-testid="goal-chat-streaming-llm-info"]').trigger('click')
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledTimes(1)

    closeLlmDialog(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(false)

    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledTimes(1)

    stream.emit({ type: 'done', message: { id: 9, role: 'assistant', content: '完成', tools: [] } })
    stream.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('重试记录（第 1 次失败、第 2 次成功）全部展示，带重试标记与第 2 次响应', async () => {
    mockApi()
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({
      requests: [
        llmRequest({ id: 11, round_no: 1, attempt_no: 1, status: 'error', error: '上游超时', response_body: null }),
        llmRequest({ id: 12, round_no: 1, attempt_no: 2, status: 'success', response_body: { content: '重试后的回答' } }),
      ],
    } as any)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[1].find('[data-testid="goal-chat-llm-info"]').trigger('click')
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
    mockApi()
    const first = deferred<any>()
    const second = deferred<any>()
    vi.mocked(getCoordinatorLlmRequests).mockImplementation(((gid: number, params: any) => {
      if (params.messageId === 1) return first.promise
      if (params.messageId === 2) return second.promise
      return Promise.resolve({ requests: [] })
    }) as any)
    const wrapper = mountView()
    await flushPromises()

    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    await msgs[0].find('[data-testid="goal-chat-llm-info"]').trigger('click')
    await flushPromises()
    closeLlmDialog(wrapper)
    await flushPromises()

    await msgs[1].find('[data-testid="goal-chat-llm-info"]').trigger('click')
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

describe('ResearchView 首轮请求（目标简报生成）入口', () => {
  it('加载完成后显示首轮请求入口，点击以 kind=goal_brief 查询并打开弹窗', async () => {
    mockApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({
      requests: [llmRequest({ id: 21, kind: 'goal_brief', message_id: null, response_body: { content: '目标简报内容' } })],
    } as any)
    const wrapper = mountView()
    await flushPromises()

    const row = wrapper.find('[data-testid="goal-chat-first-request"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('首轮请求（目标简报生成）')
    expect(row.find('[data-testid="goal-chat-first-request-info"]').exists()).toBe(true)

    await row.find('[data-testid="goal-chat-first-request-info"]').trigger('click')
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledWith(4, { kind: 'goal_brief' })
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('首轮请求 · 目标简报')
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('目标简报内容')
    // 首轮请求不做实时提示/轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('首轮请求记录为空时展示旧目标空态文案', async () => {
    mockApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [] } as any)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-first-request-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无首轮请求记录（旧目标未记录）')
    wrapper.unmount()
  })

  it('对话加载中不显示首轮请求入口', async () => {
    const history = deferred<any>()
    mockApi(() => history.promise)
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-first-request"]').exists()).toBe(false)
    history.resolve({ messages: [], notices: [], agent_ready: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-first-request"]').exists()).toBe(true)
    wrapper.unmount()
  })
})

describe('ResearchView 最后一条用户消息编辑重发', () => {
  it('仅最后一条用户消息显示编辑铅笔，其余消息不显示', async () => {
    mockApi()
    const wrapper = mountView()
    await flushPromises()
    const pencils = wrapper.findAll('[data-testid="goal-chat-edit"]')
    expect(pencils).toHaveLength(1)
    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    expect(msgs[2].find('[data-testid="goal-chat-edit"]').exists()).toBe(true)
    expect(msgs[0].find('[data-testid="goal-chat-edit"]').exists()).toBe(false)
    expect(msgs[1].find('[data-testid="goal-chat-edit"]').exists()).toBe(false)
    expect(msgs[3].find('[data-testid="goal-chat-edit"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('生成中隐藏编辑铅笔', async () => {
    mockApi()
    captureStream()
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('[data-testid="goal-chat-edit"]')).toHaveLength(1)
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('新问题')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="goal-chat-edit"]')).toHaveLength(0)
    wrapper.unmount()
  })

  it('点击铅笔切换为内联编辑器并预填当前内容，点击取消恢复气泡', async () => {
    mockApi()
    const wrapper = mountView()
    await flushPromises()
    const target = () => wrapper.findAll('[data-testid="goal-chat-msg"]')[2]
    await target().find('[data-testid="goal-chat-edit"]').trigger('click')
    const input = target().find('[data-testid="goal-chat-edit-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLTextAreaElement).value).toBe('第二问')
    expect(target().find('[data-testid="goal-chat-edit-save"]').text()).toBe('保存并重新发送')
    expect(target().find('[data-testid="goal-chat-edit-cancel"]').text()).toBe('取消')
    expect(target().find('[data-testid="goal-chat-edit"]').exists()).toBe(false)
    // 编辑器替换了原气泡内容
    expect(target().find('.bubble').exists()).toBe(false)

    await input.setValue('不会保存的修改')
    await target().find('[data-testid="goal-chat-edit-cancel"]').trigger('click')
    expect(target().find('[data-testid="goal-chat-edit-input"]').exists()).toBe(false)
    expect(target().find('.bubble').text()).toContain('第二问')
    expect(wrapper.find('[data-testid="goal-chat-edit"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('空文本时禁用保存按钮', async () => {
    mockApi()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[2].find('[data-testid="goal-chat-edit"]').trigger('click')
    const save = () => wrapper.find('[data-testid="goal-chat-edit-save"]')
    expect(save().attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('   ')
    expect(save().attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('新的问题')
    expect(save().attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('保存调用 edit-resend SSE，乐观更新消息内容并移除旧助手回复', async () => {
    mockApi()
    const cap = captureStream()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[2].find('[data-testid="goal-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="goal-chat-edit-save"]').trigger('click')
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/goals/4/coordinator/messages/3/edit-resend')
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '修改后的问题' })

    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    expect(msgs).toHaveLength(3)
    expect(msgs[2].text()).toContain('修改后的问题')
    expect(wrapper.find('[data-testid="goal-chat-thread"]').text()).not.toContain('回答二')
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-queue-hint"]').exists()).toBe(false)
    const composerInput = wrapper.find('[data-testid="goal-chat-input"]')
    expect(composerInput.attributes('placeholder')).toContain('生成中可继续发送')
    expect(wrapper.findAll('[data-testid="goal-chat-edit"]')).toHaveLength(0)

    cap.emit({ type: 'text', text: '新的回复' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').text()).toContain('新的回复')
    cap.emit({ type: 'done', message: { id: 50, role: 'assistant', content: '新的回复', tools: [] } })
    cap.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('Done 后刷新对话历史（loadChat），展示持久化后的消息', async () => {
    let chatCalls = 0
    mockApi(() => {
      chatCalls += 1
      if (chatCalls === 1) return Promise.resolve({ messages: defaultMessages(), notices: [], agent_ready: true })
      return Promise.resolve({
        messages: [
          { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-25 09:00:00' },
          { id: 2, role: 'assistant', content: '回答一', tools: [], created_at: '2026-12-25 09:01:00' },
          { id: 3, role: 'user', content: '修改后的问题', tools: [], created_at: '2026-12-25 09:02:00' },
          { id: 5, role: 'assistant', content: '持久化的新回答', tools: [], created_at: '2026-12-25 09:05:00' },
        ],
        notices: [],
        agent_ready: true,
      })
    })
    const cap = captureStream()
    const wrapper = mountView()
    await flushPromises()
    expect(chatCalls).toBe(1)
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[2].find('[data-testid="goal-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="goal-chat-edit-save"]').trigger('click')
    await flushPromises()
    cap.emit({ type: 'done', message: { id: 5, role: 'assistant', content: '持久化的新回答', tools: [] } })
    cap.stream.resolve()
    await flushPromises()

    expect(chatCalls).toBeGreaterThanOrEqual(2)
    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    expect(msgs).toHaveLength(4)
    expect(msgs[2].text()).toContain('修改后的问题')
    expect(msgs[3].text()).toContain('持久化的新回答')
    // 刷新后仍是最后一条用户消息可编辑
    expect(msgs[2].find('[data-testid="goal-chat-edit"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('error 事件显示 goal-chat-edit-error 并刷新对话', async () => {
    let chatCalls = 0
    mockApi(() => {
      chatCalls += 1
      return Promise.resolve({ messages: defaultMessages(), notices: [], agent_ready: true })
    })
    const cap = captureStream()
    const wrapper = mountView()
    await flushPromises()
    const before = chatCalls
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[2].find('[data-testid="goal-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('会失败的问题')
    await wrapper.find('[data-testid="goal-chat-edit-save"]').trigger('click')
    await flushPromises()
    cap.emit({ type: 'error', error: '模型调用失败：500' })
    cap.stream.resolve()
    await flushPromises()

    expect(chatCalls).toBeGreaterThan(before)
    const err = wrapper.find('[data-testid="goal-chat-edit-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('模型调用失败：500')
    expect(wrapper.find('[data-testid="goal-chat-error"]').text()).toContain('模型调用失败：500')
    // 失败后恢复编辑态并保留用户输入，便于重试
    expect(wrapper.find('[data-testid="goal-chat-edit-input"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="goal-chat-edit-input"]').element as HTMLTextAreaElement).value).toBe('会失败的问题')
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('SSE 传输异常同样显示编辑错误并可重试', async () => {
    mockApi()
    vi.mocked(streamRequest).mockRejectedValue(new Error('网络中断'))
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[2].find('[data-testid="goal-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('异常问题')
    await wrapper.find('[data-testid="goal-chat-edit-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-edit-error"]').text()).toContain('网络中断')
    expect(wrapper.find('[data-testid="goal-chat-edit-save"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('双击保存只发起一次 edit-resend 请求', async () => {
    mockApi()
    captureStream()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[2].find('[data-testid="goal-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('防重复提交')
    const btn = wrapper.find('[data-testid="goal-chat-edit-save"]')
    btn.element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    btn.element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('编辑保存后仍可查看该消息的 LLM 请求', async () => {
    mockApi()
    captureStream()
    vi.mocked(getCoordinatorLlmRequests).mockResolvedValue({ requests: [llmRequest({ message_id: 3, response_body: { content: '新回答' } })] } as any)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-msg"]')[2].find('[data-testid="goal-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-edit-input"]').setValue('编辑后')
    await wrapper.find('[data-testid="goal-chat-edit-save"]').trigger('click')
    await flushPromises()
    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    const info = msgs[2].find('[data-testid="goal-chat-llm-info"]')
    expect(info.exists()).toBe(true)
    await info.trigger('click')
    await flushPromises()
    expect(getCoordinatorLlmRequests).toHaveBeenCalledWith(4, { messageId: 3 })
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('新回答')
    wrapper.unmount()
  })
})
