import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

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
  steerCoordinatorMessage: vi.fn(),
  compactCoordinator: vi.fn(),
  compactDirector: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getDirectorSummary: vi.fn(),
  getDirectorLlmRequests: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
  getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  concludeGoalHypothesis: vi.fn(),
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

import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { api, compactCoordinator, compactDirector, streamRequest } from '../src/api/client'
import ContextMeter from '../src/components/ContextMeter.vue'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'
import ResearchView from '../src/views/ResearchView.vue'

function usage(overrides: Record<string, any> = {}) {
  return {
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
      { key: 'messages', label: '对话消息', tokens: 300, percent: 30 },
    ],
    ...overrides,
  }
}

function compression(overrides: Record<string, any> = {}) {
  return {
    compacted: true,
    dropped_messages: 6,
    kept_messages: 4,
    summary_tokens: 80,
    total_messages: 10,
    summary: '较早对话摘要',
    mode: 'manual',
    summary_source: 'llm',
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

function goalDetail(overrides: Record<string, any> = {}): any {
  return {
    id: 4,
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

function graphData(): any {
  return {
    goal_id: 4,
    mode: 'focus',
    hist_count: 0,
    live_count: 0,
    ghost_count: 0,
    node_count: 0,
    hidden_count: 0,
    nodes: [],
    edges: [],
  }
}

const viewStubs = {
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
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function mockCoordinatorApi(historyHandler: () => Promise<any>) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return historyHandler()
    if (url.startsWith('/goals/4/audit')) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function history(overrides: Record<string, any> = {}): any {
  return {
    messages: [
      { id: 1, role: 'user', content: '项目为什么连续停滞？', tools: [], created_at: '2026-12-23 10:00:00' },
      { id: 2, role: 'assistant', content: '我查看了最近十次实验与当前战略。', tools: [], created_at: '2026-12-23 10:01:00' },
    ],
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
    ...overrides,
  }
}

function mountPanel(projectId = 7, extra: Record<string, any> = {}) {
  return mount(DirectorChatPanel, {
    props: { projectId, ...extra },
    global: { stubs: { teleport: true } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  ;(Element.prototype as any).scrollIntoView = vi.fn()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ContextMeter 手动压缩按钮', () => {
  it('show-compact 关闭时隐藏按钮，默认保持 ChatView 旧行为（直接触发 compact 事件）', async () => {
    const hidden = mount(ContextMeter, { props: { usage: usage(), showCompact: false } })
    expect(hidden.find('[data-testid="chat-compact-btn"]').exists()).toBe(false)
    expect(hidden.find('[data-testid="context-compact-btn"]').exists()).toBe(false)
    hidden.unmount()

    const legacy = mount(ContextMeter, { props: { usage: usage() } })
    const btn = legacy.find('[data-testid="chat-compact-btn"]')
    expect(btn.text()).toBe('手动压缩')
    await btn.trigger('click')
    expect(legacy.emitted('compact')).toHaveLength(1)
    expect(ElMessageBox.confirm).not.toHaveBeenCalled()
    legacy.unmount()
  })

  it('confirm-compact 显示「立即压缩」与确认框，取消不触发事件，确认后触发', async () => {
    const w = mount(ContextMeter, {
      props: { usage: usage(), confirmCompact: true, compactTestId: 'context-compact-btn' },
    })
    const btn = w.find('[data-testid="context-compact-btn"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('立即压缩')

    vi.mocked(ElMessageBox.confirm).mockRejectedValueOnce('cancel')
    await btn.trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(String(vi.mocked(ElMessageBox.confirm).mock.calls[0][0])).toContain('将把较早对话压缩为摘要，原文仍保留在历史记录中')
    expect(w.emitted('compact')).toBeUndefined()

    vi.mocked(ElMessageBox.confirm).mockResolvedValueOnce('confirm' as any)
    await btn.trigger('click')
    await flushPromises()
    expect(w.emitted('compact')).toHaveLength(1)
    w.unmount()
  })

  it('压缩中显示「压缩中…」并禁用按钮', async () => {
    const w = mount(ContextMeter, {
      props: { usage: usage(), confirmCompact: true, compactTestId: 'context-compact-btn', compacting: true },
    })
    const btn = w.find('[data-testid="context-compact-btn"]')
    expect(btn.text()).toBe('压缩中…')
    expect(btn.attributes('disabled')).toBeDefined()
    await btn.trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).not.toHaveBeenCalled()
    expect(w.emitted('compact')).toBeUndefined()
    w.unmount()
  })
})

function mockCompactStream(events: any[]) {
  vi.mocked(streamRequest).mockImplementation(((_path: string, _body: any, cb: (ev: any) => void) => {
    for (const ev of events) cb(ev)
    return Promise.resolve()
  }) as any)
}

describe('ResearchView 协调者手动压缩', () => {
  it('点击立即压缩→确认→走流式接口→打字机呈现摘要→刷新上下文并提示成功', async () => {
    let msgCalls = 0
    const usageBefore = usage({ used: 500, percent: 50 })
    const usageAfter = usage({ used: 250, percent: 25 })
    mockCoordinatorApi(() => {
      msgCalls += 1
      return Promise.resolve({
        messages: history().messages,
        notices: [],
        agent_ready: true,
        context: msgCalls === 1 ? usageBefore : usageAfter,
        compression: msgCalls === 1 ? compression({ compacted: false, dropped_messages: 0, kept_messages: 10, summary_tokens: 0, total_messages: 10, summary: '' }) : compression(),
      })
    })
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 500 / 1000')
    expect(msgCalls).toBe(1)

    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(String(vi.mocked(ElMessageBox.confirm).mock.calls[0][0])).toContain('原文仍保留在历史记录中')
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/goals/4/coordinator/compact/stream')
    expect(compactCoordinator).not.toHaveBeenCalled()

    // 流式摘要逐段打字机输出到对话框
    onEvent!({ type: 'compaction_delta', delta: '较早' })
    onEvent!({ type: 'compaction_delta', delta: '对话摘要' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-compact-stream"]').text()).toContain('较早对话摘要')

    onEvent!({ type: 'compaction', manual: true, compacted: true, summary: '较早对话摘要', compression: compression() })
    onEvent!({ type: 'compaction_done', compacted: true, continuing: false })
    onEvent!({ type: 'done', compacted: true })
    stream.resolve()
    await flushPromises()
    await flushPromises()

    expect(msgCalls).toBe(2)
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 250 / 1000')
    expect(vi.mocked(ElMessage.success)).toHaveBeenCalledWith('已压缩较早的上下文')
    expect(wrapper.find('[data-testid="goal-compact-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-compact-stream"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('compaction 事件的最终摘要覆盖打字机草稿（模板重试/平台状态块）', async () => {
    mockCoordinatorApi(() =>
      Promise.resolve({ messages: history().messages, notices: [], agent_ready: true, context: usage(), compression: compression({ compacted: false }) }),
    )
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()

    onEvent!({ type: 'compaction_delta', delta: '缺小节的草稿' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-compact-stream"]').text()).toContain('缺小节的草稿')

    onEvent!({
      type: 'compaction', manual: true, compacted: true,
      summary: '1. 未解决的用户请求：无\n3. 已完成工作：最终摘要\n【待回答的问题（平台实时状态）】',
      compression: compression(),
    })
    await flushPromises()
    const text = wrapper.find('[data-testid="goal-compact-stream"]').text()
    expect(text).toContain('最终摘要')
    expect(text).toContain('【待回答的问题（平台实时状态）】')
    expect(text).not.toContain('缺小节的草稿')

    onEvent!({ type: 'compaction_done', compacted: true, continuing: false })
    onEvent!({ type: 'done', compacted: true })
    stream.resolve()
    await flushPromises()
    await flushPromises()
    wrapper.unmount()
  })

  it('取消确认时不调用压缩接口', async () => {
    mockCoordinatorApi(() =>
      Promise.resolve({ messages: history().messages, notices: [], agent_ready: true, context: usage(), compression: compression({ compacted: false }) }),
    )
    vi.mocked(ElMessageBox.confirm).mockRejectedValue('cancel')

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(streamRequest).not.toHaveBeenCalled()
    expect(compactCoordinator).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="goal-compact-error"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('压缩中禁用按钮并显示「压缩中…」，完成后恢复', async () => {
    mockCoordinatorApi(() =>
      Promise.resolve({ messages: history().messages, notices: [], agent_ready: true, context: usage(), compression: compression({ compacted: false }) }),
    )
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()

    const btn = wrapper.find('[data-testid="context-compact-btn"]')
    expect(btn.text()).toBe('压缩中…')
    expect(btn.attributes('disabled')).toBeDefined()
    await btn.trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)

    onEvent!({ type: 'compaction_delta', delta: '摘要' })
    onEvent!({ type: 'compaction', manual: true, compacted: true, summary: '摘要' })
    onEvent!({ type: 'compaction_done', compacted: true, continuing: false })
    onEvent!({ type: 'done', compacted: true })
    stream.resolve()
    await flushPromises()
    await flushPromises()
    expect(wrapper.find('[data-testid="context-compact-btn"]').text()).toBe('立即压缩')
    expect(wrapper.find('[data-testid="context-compact-btn"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('压缩期间发送消息进入排队，不改发普通流式请求', async () => {
    mockCoordinatorApi(() =>
      Promise.resolve({ messages: history().messages, notices: [], agent_ready: true, context: usage(), compression: compression({ compacted: false }) }),
    )
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 } as any)
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    onEvent!({ type: 'compaction_delta', delta: '摘要' })
    await flushPromises()

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('压缩期间的新消息')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/goals/4/coordinator/messages/queue', { text: '压缩期间的新消息' })
    expect(streamRequest).toHaveBeenCalledTimes(1)

    onEvent!({ type: 'compaction', manual: true, compacted: true, summary: '摘要' })
    onEvent!({ type: 'compaction_done', compacted: true, continuing: false })
    onEvent!({ type: 'done', compacted: true })
    stream.resolve()
    await flushPromises()
    await flushPromises()
    wrapper.unmount()
  })

  it('502 LLM 失败与 409 对话忙碌时展示后端 detail 错误', async () => {
    mockCoordinatorApi(() =>
      Promise.resolve({ messages: history().messages, notices: [], agent_ready: true, context: usage(), compression: compression({ compacted: false }) }),
    )
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(streamRequest).mockRejectedValueOnce(new Error('压缩模型调用失败：上游 502'))

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    let err = wrapper.find('[data-testid="goal-compact-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('压缩模型调用失败：上游 502')
    expect(vi.mocked(ElMessage.success)).not.toHaveBeenCalled()

    // 409：对话正在生成，后端的 detail 需展示在同一错误条
    vi.mocked(streamRequest).mockRejectedValueOnce(new Error('协调者对话正在生成中，请稍后再试'))
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    err = wrapper.find('[data-testid="goal-compact-error"]')
    expect(err.text()).toContain('协调者对话正在生成中，请稍后再试')
    wrapper.unmount()
  })

  it('流内 error 事件（压缩阶段）展示错误条且不提示成功', async () => {
    mockCoordinatorApi(() =>
      Promise.resolve({ messages: history().messages, notices: [], agent_ready: true, context: usage(), compression: compression({ compacted: false }) }),
    )
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    mockCompactStream([{ type: 'compaction_delta', delta: '部分' }, { type: 'error', error: '对话压缩失败：上游超时' }])

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-compact-error"]').text()).toContain('对话压缩失败：上游超时')
    expect(vi.mocked(ElMessage.success)).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('无可压缩内容（compacted=false）提示且不报错', async () => {
    mockCoordinatorApi(() =>
      Promise.resolve({ messages: history().messages, notices: [], agent_ready: true, context: usage(), compression: compression({ compacted: false }) }),
    )
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    mockCompactStream([
      { type: 'compaction', manual: true, compacted: false, message: '没有可压缩的较早对话' },
      { type: 'compaction_done', compacted: false, continuing: false },
      { type: 'done', compacted: false },
    ])

    const wrapper = mount(ResearchView, { global: { stubs: viewStubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    expect(vi.mocked(ElMessage.info)).toHaveBeenCalledWith('没有可压缩的较早对话')
    expect(wrapper.find('[data-testid="goal-compact-error"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('DirectorChatPanel 模型训练专家手动压缩', () => {
  it('点击立即压缩→确认→调用 compactDirector(projectId)→刷新上下文且保留消息', async () => {
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/projects/7/director/messages') {
        getCalls += 1
        return Promise.resolve(
          history({
            context: getCalls === 1 ? usage({ used: 500, percent: 50 }) : usage({ used: 300, percent: 30 }),
            compression: compression({ compacted: getCalls > 1 }),
          }),
        )
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(compactDirector).mockResolvedValue({ compression: compression() } as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    expect(wrapper.findAll('[data-testid="director-chat-msg"]').length).toBe(2)
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 500 / 1000')

    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(String(vi.mocked(ElMessageBox.confirm).mock.calls[0][0])).toContain('将把较早对话压缩为摘要，原文仍保留在历史记录中')
    expect(compactDirector).toHaveBeenCalledTimes(1)
    expect(compactDirector).toHaveBeenCalledWith(7)
    expect(getCalls).toBe(2)
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 300 / 1000')
    expect(wrapper.findAll('[data-testid="director-chat-msg"]').length).toBe(2)
    expect(wrapper.text()).toContain('我查看了最近十次实验与当前战略。')
    expect(vi.mocked(ElMessage.success)).toHaveBeenCalledWith('已压缩较早的上下文')
    expect(wrapper.find('[data-testid="director-compact-error"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('取消确认不调用 compactDirector', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ context: usage(), compression: compression({ compacted: false }) }))
    vi.mocked(ElMessageBox.confirm).mockRejectedValue('cancel')

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    expect(compactDirector).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('压缩中按钮禁用并显示「压缩中…」', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ context: usage(), compression: compression({ compacted: false }) }))
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    const pending = deferred<any>()
    vi.mocked(compactDirector).mockReturnValue(pending.promise)

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    const btn = wrapper.find('[data-testid="context-compact-btn"]')
    expect(btn.text()).toBe('压缩中…')
    expect(btn.attributes('disabled')).toBeDefined()
    await btn.trigger('click')
    await flushPromises()
    expect(compactDirector).toHaveBeenCalledTimes(1)

    pending.resolve({ compression: compression() })
    await flushPromises()
    await flushPromises()
    expect(wrapper.find('[data-testid="context-compact-btn"]').text()).toBe('立即压缩')
    wrapper.unmount()
  })

  it('compacted=false 时提示「没有可压缩的较早对话」', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ context: usage(), compression: compression({ compacted: false }) }))
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(compactDirector).mockResolvedValue({ compression: compression({ compacted: false, dropped_messages: 0, kept_messages: 4, summary_tokens: 0 }) } as any)

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    expect(vi.mocked(ElMessage.info)).toHaveBeenCalledWith('没有可压缩的较早对话')
    expect(vi.mocked(ElMessage.success)).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="director-compact-error"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('502 与 409 失败展示后端 detail 错误', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ context: usage(), compression: compression({ compacted: false }) }))
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(compactDirector).mockRejectedValueOnce(new Error('压缩模型调用失败：上游 502'))

    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-compact-error"]').text()).toContain('压缩模型调用失败：上游 502')

    vi.mocked(compactDirector).mockRejectedValueOnce(new Error('模型训练专家对话正在生成中，请稍后再试'))
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-compact-error"]').text()).toContain('模型训练专家对话正在生成中，请稍后再试')
    wrapper.unmount()
  })

  it('非项目属主（can_send=false）或无项目时隐藏压缩按钮', async () => {
    vi.mocked(api.get).mockResolvedValue(history({ context: usage(), can_send: false, compression: compression({ compacted: false }) }))
    const readonly = mountPanel(7)
    await flushPromises()
    expect(readonly.find('[data-testid="chat-context-meter"]').exists()).toBe(true)
    expect(readonly.find('[data-testid="context-compact-btn"]').exists()).toBe(false)
    readonly.unmount()

    vi.mocked(api.get).mockClear()
    const empty = mountPanel(0)
    await flushPromises()
    expect(api.get).not.toHaveBeenCalled()
    expect(empty.find('[data-testid="context-compact-btn"]').exists()).toBe(false)
    empty.unmount()
  })
})
