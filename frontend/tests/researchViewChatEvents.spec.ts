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

import { api, steerCoordinatorMessage, streamRequest } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'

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
    mine: false,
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

function graphData(goalId = 4, overrides: Record<string, any> = {}): any {
  return {
    goal_id: goalId,
    mode: 'focus',
    hist_count: 0,
    live_count: 0,
    ghost_count: 0,
    node_count: 0,
    hidden_count: 0,
    nodes: [],
    edges: [],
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
  teleport: true,
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function mockBaseApi(historyHandler: (url: string) => Promise<any>) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return historyHandler(url)
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  vi.mocked(steerCoordinatorMessage).mockResolvedValue({ ok: true, steered: true, active: true, message_id: 21, session_id: 1, queued: true })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 协调者对话中的平台事件', () => {
  it('平台事件按时间与对话消息合并升序渲染，时间无法解析的排在末尾，空状态不显示', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [
          { id: 1, role: 'user', content: '用户问题', tools: [], created_at: '2026-12-23 10:00:00' },
          { id: 2, role: 'assistant', content: '协调者回答', tools: [], created_at: '2026-12-23 10:05:00' },
        ],
        notices: [
          { id: 101, text: '实验进入队列', state: '排队中', created_at: '2026-12-23 10:01:00' },
          { id: 102, text: '协调者已处理事件', state: '已回复', created_at: '2026-12-23 10:03:00' },
          { id: 103, text: '时间未知的记录', state: '仅记录', created_at: '不是时间' },
        ],
        agent_ready: true,
      }),
    )

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    // 空状态：有对话与平台事件时不显示
    expect(wrapper.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    // 现有对话消息 DOM/testid 保持不变
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(2)

    const thread = wrapper.find('[data-testid="goal-chat-thread"]')
    const rows = thread.findAll('[data-testid="goal-chat-msg"], [data-testid="goal-chat-event"]')
    expect(rows.map((r) => r.attributes('data-testid'))).toEqual([
      'goal-chat-msg',
      'goal-chat-event',
      'goal-chat-event',
      'goal-chat-msg',
      'goal-chat-event',
    ])
    expect(rows[1].text()).toContain('实验进入队列')
    expect(rows[2].text()).toContain('协调者已处理事件')
    expect(rows[4].text()).toContain('时间未知的记录')

    const events = wrapper.findAll('[data-testid="goal-chat-event"]')
    expect(events.length).toBe(3)

    const first = events[0]
    expect(first.text()).toContain('平台事件')
    expect(first.find('[data-testid="goal-chat-event-status"]').text()).toBe('排队中')
    expect(first.text()).toContain('2026-12-23 10:01:00')
    expect(first.text()).toContain('实验进入队列')
    expect(first.classes()).toContain('event-queued')

    const second = events[1]
    expect(second.find('[data-testid="goal-chat-event-status"]').text()).toBe('已回复')
    expect(second.text()).toContain('2026-12-23 10:03:00')
    expect(second.classes()).toContain('event-replied')

    const third = events[2]
    expect(third.find('[data-testid="goal-chat-event-status"]').text()).toBe('仅记录')
    expect(third.classes()).toContain('event-recorded')

    // agent_ready=true 时不显示缺配置提示
    expect(wrapper.find('[data-testid="goal-chat-agent-missing"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('无对话但有平台事件时不显示空状态，且无对话无事件时显示空状态', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [],
        notices: [{ id: 201, text: '仅有平台事件', state: '处理中', created_at: '2026-12-23 11:00:00' }],
      }),
    )
    const withEvent = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(withEvent)
    expect(withEvent.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(withEvent.findAll('[data-testid="goal-chat-event"]').length).toBe(1)
    withEvent.unmount()

    vi.clearAllMocks()
    mockBaseApi(() => Promise.resolve({ messages: [], notices: [] }))
    const empty = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(empty)
    expect(empty.find('[data-testid="goal-chat-empty"]').exists()).toBe(true)
    expect(empty.findAll('[data-testid="goal-chat-event"]').length).toBe(0)
    expect(empty.find('[data-testid="goal-chat-agent-missing"]').exists()).toBe(false)
    empty.unmount()
  })

  it('agent_ready=false 且 notice_pending>0 时显示排队提示，无排队事件时显示无法回复提示', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [],
        notices: [{ id: 301, text: '排队事件', state: '排队中', created_at: '2026-12-23 12:00:00' }],
        notice_pending: 3,
        notice_processing: 1,
        agent_ready: false,
      }),
    )
    const queued = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(queued)
    const hint = queued.find('[data-testid="goal-chat-agent-missing"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toBe('当前账号未配置 Agent 模型，平台事件已排队（3 条），协调者暂无法处理。')
    queued.unmount()

    vi.clearAllMocks()
    mockBaseApi(() =>
      Promise.resolve({
        messages: [{ id: 1, role: 'assistant', content: '历史回复', tools: [], created_at: '2026-12-23 10:00:00' }],
        notices: [],
        notice_pending: 0,
        agent_ready: false,
      }),
    )
    const noPending = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(noPending)
    const hint2 = noPending.find('[data-testid="goal-chat-agent-missing"]')
    expect(hint2.exists()).toBe(true)
    expect(hint2.text()).toBe('当前账号未配置 Agent 模型，协调者暂无法回复。')
    noPending.unmount()
  })

  it('agent_ready 为 true 或字段缺省时不显示缺配置提示', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [{ id: 1, role: 'assistant', content: '回复', tools: [], created_at: '2026-12-23 10:00:00' }],
        notices: [],
        notice_pending: 2,
        agent_ready: true,
      }),
    )
    const ready = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(ready)
    expect(ready.find('[data-testid="goal-chat-agent-missing"]').exists()).toBe(false)
    ready.unmount()

    vi.clearAllMocks()
    mockBaseApi(() => Promise.resolve({ messages: [] }))
    const legacy = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(legacy)
    expect(legacy.find('[data-testid="goal-chat-agent-missing"]').exists()).toBe(false)
    expect(legacy.find('[data-testid="goal-chat-empty"]').exists()).toBe(true)
    legacy.unmount()
  })

  it('周期刷新 coordinator/messages：请求未完成时不重复发起，完成后更新平台事件与提示', async () => {
    let chatCalls = 0
    const pending = deferred<any>()
    mockBaseApi(() => {
      chatCalls += 1
      if (chatCalls === 1) return Promise.resolve({ messages: [], notices: [] })
      if (chatCalls === 2) return pending.promise
      return Promise.resolve({
        messages: [],
        notices: [{ id: 401, text: '再次刷新的平台事件', state: '已回复', created_at: '2026-12-23 13:00:00' }],
        agent_ready: true,
      })
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    expect(chatCalls).toBe(1)

    // 5 秒刷新触发第二次请求并保持未完成
    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(chatCalls).toBe(2)

    // 请求在飞期间多次定时触发都不再发出新的 coordinator/messages 请求
    for (let i = 0; i < 4; i++) {
      vi.advanceTimersByTime(5000)
      await flushPromises()
    }
    expect(chatCalls).toBe(2)

    // 完成后应用返回的平台事件与 agent_ready
    pending.resolve({
      messages: [],
      notices: [{ id: 402, text: '刷新后到达的平台事件', state: '处理中', created_at: '2026-12-23 12:30:00' }],
      notice_pending: 1,
      agent_ready: false,
    })
    await flushPromises()
    expect(wrapper.findAll('[data-testid="goal-chat-event"]').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-chat-event"]').text()).toContain('刷新后到达的平台事件')
    expect(wrapper.find('[data-testid="goal-chat-event-status"]').text()).toBe('处理中')
    expect(wrapper.find('[data-testid="goal-chat-agent-missing"]').text()).toBe(
      '当前账号未配置 Agent 模型，平台事件已排队（1 条），协调者暂无法处理。',
    )

    // 下一次定时触发恢复刷新
    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(chatCalls).toBe(3)

    wrapper.unmount()
  })

  it('协调者对话显示上下文占用与压缩情况，与专家对话同款', async () => {
    const usage = {
      configured: true,
      total: 32000,
      used: 12800,
      percent: 40,
      free: 19200,
      over: false,
      budget: 30000,
      compact_ratio: 0.75,
      compact_trigger: 22500,
      parts: [
        { key: 'system', label: 'System Prompt', tokens: 800, percent: 2.5 },
        { key: 'tools', label: '工具定义', tokens: 1200, percent: 3.8 },
        { key: 'context', label: '目标上下文', tokens: 9000, percent: 28.1 },
        { key: 'summary', label: '压缩摘要', tokens: 300, percent: 0.9 },
        { key: 'messages', label: '对话消息', tokens: 1500, percent: 4.7 },
      ],
    }
    mockBaseApi(() =>
      Promise.resolve({
        messages: [],
        notices: [],
        agent_ready: true,
        context: usage,
        compression: {
          compacted: true,
          dropped_messages: 12,
          kept_messages: 8,
          summary_tokens: 300,
          total_messages: 20,
          summary: '历史对话压缩摘录：早期讨论已折叠',
        },
      }),
    )

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    expect(wrapper.find('[data-testid="goal-chat-metrics"]').exists()).toBe(true)
    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    // 上下文仪表盘
    expect(wrapper.find('[data-testid="chat-context-meter"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('40')
    expect(wrapper.find('[data-testid="chat-context-legend-context"]').text()).toContain('目标上下文')
    // 压缩情况：默认收起，点击顶部「压缩」后展示
    await wrapper.find('[data-testid="goal-chat-compression-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="goal-chat-compression-status"]').text()).toContain('精简 12 条')
    expect(wrapper.find('[data-testid="goal-chat-compression-status"]').text()).toContain('保留 8 条')
    await wrapper.find('[data-testid="goal-chat-compression-summary"] summary').trigger('click')
    expect(wrapper.find('[data-testid="goal-chat-compression-summary-text"]').text()).toContain('历史对话压缩摘录')
    wrapper.unmount()
  })

  it('思考过程：历史 assistant 消息 reasoning 展示，旧消息不显示空块', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4, { mine: true }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages') {
        return Promise.resolve({
          messages: [
            { id: 1, role: 'user', content: '进展如何', tools: [], created_at: '2026-12-23 10:00:00' },
            { id: 2, role: 'assistant', content: '当前进展良好', reasoning: '先读取目标状态。\n再汇总实验。', tools: [], created_at: '2026-12-23 10:01:00' },
            { id: 3, role: 'assistant', content: '旧回答', tools: [], created_at: '2026-12-23 10:02:00' },
          ],
          agent_ready: true,
        })
      }
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    const blocks = wrapper.findAll('[data-testid="goal-chat-msg"] [data-testid="reasoning-block"]')
    expect(blocks).toHaveLength(1)
    expect(blocks[0].find('[data-testid="reasoning-text"]').text()).toBe('先读取目标状态。\n再汇总实验。')
    expect(blocks[0].attributes('open')).toBeUndefined()
    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    expect(msgs[1].find('[data-testid="reasoning-block"]').exists()).toBe(true)
    expect(msgs[2].find('[data-testid="reasoning-block"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('思考过程：协调者流式 reasoning 实时展示，只有思考时不显示“正在思考…”，结束后清空', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4, { mine: true }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('现在进展如何？')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').text()).toContain('正在思考')

    onEvent!({ type: 'reasoning', delta: '先查询目标。' })
    onEvent!({ type: 'reasoning', delta: '再整理结果。' })
    await flushPromises()
    const block = wrapper.find('[data-testid="goal-chat-streaming"] [data-testid="reasoning-block"]')
    expect(block.exists()).toBe(true)
    expect(block.classes()).toContain('streaming')
    expect(block.find('[data-testid="reasoning-text"]').text()).toBe('先查询目标。再整理结果。')
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').text()).not.toContain('正在思考')

    onEvent!({ type: 'text', text: '进展顺利' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').text()).toContain('进展顺利')
    onEvent!({ type: 'done', message: { id: 88, role: 'assistant', content: '进展顺利', reasoning: '先查询目标。\n再整理结果。', tools: [], created_at: '2026-12-24 10:10:00' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="reasoning-block"]')).toHaveLength(1)
    wrapper.unmount()
  })

  it('每条对话消息（用户/助手/压缩/反馈）展示完整日期时间，缺失时间有非空兜底', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [
          { id: 1, role: 'user', content: '用户问题', tools: [], created_at: '2026-12-23 10:00:00' },
          { id: 2, role: 'assistant', content: '协调者回答', tools: [], created_at: '2026-12-23 10:01:05' },
          { id: 3, role: 'compaction', content: '已压缩历史', tools: [], created_at: '2026-12-23 10:02:10' },
          { id: 4, role: 'feedback', content: '实验反馈内容', tools: [], created_at: '2026-12-23 10:03:15' },
          { id: 5, role: 'assistant', content: '旧消息无时间', tools: [] },
        ],
        notices: [],
        agent_ready: true,
      }),
    )
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    expect(msgs).toHaveLength(5)
    expect(msgs[0].text()).toContain('我')
    expect(msgs[1].text()).toContain('◉ 协调者')
    expect(msgs[2].text()).toContain('上下文压缩')
    expect(msgs[3].text()).toContain('实验反馈')
    const expected = ['2026-12-23 10:00:00', '2026-12-23 10:01:05', '2026-12-23 10:02:10', '2026-12-23 10:03:15']
    expected.forEach((t, i) => {
      const el = msgs[i].find('[data-testid="goal-chat-msg-time"]')
      expect(el.exists()).toBe(true)
      expect(el.text()).toBe(t)
      expect(el.attributes('datetime')).toBe(t)
    })
    const fallback = msgs[4].find('[data-testid="goal-chat-msg-time"]')
    expect(fallback.exists()).toBe(true)
    expect(fallback.text()).toBe('时间未知')
    wrapper.unmount()
  })

  it('流式生成块显示开始日期时间，流式压缩/反馈 note 带时间，排队与保存中消息也显示完整日期时间', async () => {
    vi.useRealTimers()
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    vi.setSystemTime(new Date(2026, 11, 23, 10, 0, 0))
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    let steerHistory: any[] = []
    vi.mocked(steerCoordinatorMessage).mockImplementation((async (_gid: number, _sid: any, payload: any) => {
      // 插队成功后后端立即把新消息以 queued 状态写入历史
      steerHistory = [
        { id: 21, role: 'user', content: payload.text, tools: [], status: 'queued', created_at: '2026-12-23 10:00:00' },
      ]
      return { ok: true, steered: true, active: true, message_id: 21, session_id: 1, queued: true }
    }) as any)
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4, { mine: true }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: steerHistory, notices: [], agent_ready: true })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('第一问')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()

    // 流式生成块展示本轮开始时间（本地时间）
    const streaming = wrapper.find('[data-testid="goal-chat-streaming"]')
    expect(streaming.exists()).toBe(true)
    const streamTime = streaming.find('[data-testid="goal-chat-streaming-time"]')
    expect(streamTime.exists()).toBe(true)
    expect(streamTime.text()).toBe('2026-12-23 10:00:00')
    expect(streamTime.attributes('datetime')).toBe('2026-12-23 10:00:00')

    // 本轮用户消息展示完整日期时间
    const firstMsg = wrapper.find('[data-testid="goal-chat-msg"]')
    expect(firstMsg.find('[data-testid="goal-chat-msg-time"]').text()).toBe('2026-12-23 10:00:00')

    // 生成中发送第二条直接插队（队列区展示「已插队」），插队消息也展示完整日期时间
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('第二问')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    const queuedMsg = wrapper.findAll('[data-testid="goal-chat-msg"]').find((m) => m.text().includes('已插队'))
    expect(queuedMsg).toBeTruthy()
    expect(queuedMsg!.find('[data-testid="goal-chat-queued"]').exists()).toBe(true)
    expect(queuedMsg!.find('[data-testid="goal-chat-msg-time"]').text()).toBe('2026-12-23 10:00:00')

    // 流式压缩 / 反馈 note 带时间且保留原文本
    vi.setSystemTime(new Date(2026, 11, 23, 10, 0, 30))
    onEvent!({ type: 'compaction', text: '已压缩历史对话' })
    await flushPromises()
    vi.setSystemTime(new Date(2026, 11, 23, 10, 0, 45))
    onEvent!({ type: 'feedback', text: '实验反馈内容' })
    await flushPromises()
    const notes = wrapper.findAll('[data-testid="goal-chat-note"]')
    expect(notes).toHaveLength(2)
    expect(notes[0].find('[data-testid="goal-chat-note-time"]').text()).toBe('2026-12-23 10:00:30')
    expect(notes[0].text()).toContain('上下文压缩 · 已压缩历史对话')
    expect(notes[1].find('[data-testid="goal-chat-note-time"]').text()).toBe('2026-12-23 10:00:45')
    expect(notes[1].text()).toContain('实验反馈 · 实验反馈内容')

    // 流式结束后本地保留的保存中助手消息也展示完整日期时间
    vi.setSystemTime(new Date(2026, 11, 23, 10, 2, 0))
    onEvent!({ type: 'done', message: { id: 88, role: 'assistant', content: '最终回答', tools: [], created_at: '2026-12-23 10:02:00' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(false)
    const pendingMsg = wrapper.findAll('[data-testid="goal-chat-msg"]').find((m) => m.text().includes('保存中'))
    expect(pendingMsg).toBeTruthy()
    expect(pendingMsg!.text()).toContain('最终回答')
    expect(pendingMsg!.find('[data-testid="goal-chat-msg-time"]').text()).toBe('2026-12-23 10:02:00')
    wrapper.unmount()
  })
})

describe('ResearchView 协调者片段顺序与每段时间', () => {
  it('历史助手消息含 segments 时严格按 reasoning→text→tool→reasoning→text 顺序渲染，各段显示各自时间', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [
          { id: 1, role: 'user', content: '问题', tools: [], created_at: '2026-12-23 09:00:00' },
          {
            id: 2,
            role: 'assistant',
            content: '旧正文不应替代片段',
            reasoning: '旧思考不应显示',
            tools: [],
            created_at: '2026-12-23 09:00:01',
            segments: [
              { type: 'reasoning', text: '先看数据。', created_at: '2026-12-23 09:01:00' },
              { type: 'text', text: '第一段正文', created_at: '2026-12-23 09:02:00' },
              { type: 'tool', id: 't1', name: 'read_file', ok: true, summary: '读取完成', purpose: '读文件', args: { path: 'a.py' }, output: '内容', created_at: '2026-12-23 09:03:00' },
              { type: 'reasoning', text: '再核对结果。', created_at: '2026-12-23 09:04:00' },
              { type: 'text', text: '第二段正文', created_at: '2026-12-23 09:05:00' },
            ],
          },
        ],
        notices: [],
        agent_ready: true,
      }),
    )
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    const msg = wrapper.findAll('[data-testid="goal-chat-msg"]')[1]
    const nodes = msg.findAll('[data-testid="reasoning-block"], [data-testid="goal-chat-content-time"], [data-testid="goal-chat-tool"]')
    expect(nodes.map((n) => n.attributes('data-testid'))).toEqual([
      'reasoning-block',
      'goal-chat-content-time',
      'goal-chat-tool',
      'reasoning-block',
      'goal-chat-content-time',
    ])
    expect(msg.findAll('[data-testid="reasoning-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 09:01:00',
      '2026-12-23 09:04:00',
    ])
    expect(msg.findAll('[data-testid="goal-chat-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 09:02:00',
      '2026-12-23 09:05:00',
    ])
    expect(msg.find('[data-testid="goal-chat-tool-time"]').text()).toBe('2026-12-23 09:03:00')
    expect(msg.find('[data-testid="goal-chat-tool"]').text()).toContain('读取完成')
    expect(msg.text()).not.toContain('旧思考不应显示')
    wrapper.unmount()
  })

  it('流式 SSE 交错事件按真实顺序渲染 reasoning→text→tool→reasoning→text，每段保留事件 created_at', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4, { mine: true }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('交错事件')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()

    onEvent!({ type: 'reasoning', delta: '先思考。', created_at: '2026-12-23 11:00:01' })
    onEvent!({ type: 'text', text: '第一段正文', created_at: '2026-12-23 11:00:02' })
    onEvent!({ type: 'tool_call', id: 'c1', name: 'read_file', arguments: { path: 'a.py' }, purpose: '读文件', created_at: '2026-12-23 11:00:03' })
    onEvent!({ type: 'tool_result', id: 'c1', ok: true, summary: '完成读取', created_at: '2026-12-23 11:00:04' })
    onEvent!({ type: 'reasoning', delta: '再思考。', created_at: '2026-12-23 11:00:05' })
    onEvent!({ type: 'text', text: '第二段正文', created_at: '2026-12-23 11:00:06' })
    await flushPromises()

    const streaming = wrapper.find('[data-testid="goal-chat-streaming"]')
    const nodes = streaming.findAll('[data-testid="reasoning-block"], [data-testid="goal-chat-stream-content-time"], [data-testid="goal-chat-stream-tool"]')
    expect(nodes.map((n) => n.attributes('data-testid'))).toEqual([
      'reasoning-block',
      'goal-chat-stream-content-time',
      'goal-chat-stream-tool',
      'reasoning-block',
      'goal-chat-stream-content-time',
    ])
    expect(streaming.findAll('[data-testid="reasoning-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 11:00:01',
      '2026-12-23 11:00:05',
    ])
    expect(streaming.findAll('[data-testid="goal-chat-stream-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 11:00:02',
      '2026-12-23 11:00:06',
    ])
    const tool = streaming.find('[data-testid="goal-chat-stream-tool"]')
    expect(tool.find('[data-testid="goal-chat-stream-tool-time"]').text()).toBe('2026-12-23 11:00:03')
    expect(tool.text()).toContain('完成读取')

    onEvent!({ type: 'done', message: { id: 9, role: 'assistant', content: '结束', tools: [], created_at: '2026-12-23 11:00:07' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('旧消息无 segments 时 reasoning、工具、正文均显示消息 created_at 的完整日期时间', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [
          {
            id: 2,
            role: 'assistant',
            content: '旧布局正文',
            reasoning: '旧布局思考',
            tools: [{ name: 'read_file', ok: true, summary: '读取成功', purpose: '读文件' }],
            created_at: '2026-12-23 12:34:56',
          },
        ],
        notices: [],
        agent_ready: true,
      }),
    )
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    const msg = wrapper.find('[data-testid="goal-chat-msg"]')
    expect(msg.find('[data-testid="reasoning-time"]').text()).toBe('2026-12-23 12:34:56')
    expect(msg.find('[data-testid="goal-chat-tool-time"]').text()).toBe('2026-12-23 12:34:56')
    expect(msg.find('[data-testid="goal-chat-content-time"]').text()).toBe('2026-12-23 12:34:56')
    wrapper.unmount()
  })
})

describe('ResearchView 排队消息固定显示在对话框最底部', () => {
  it('历史里的排队消息排在助手回复与平台事件之后，多条按创建时间排列并保留时间与排队徽标', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [
          { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-23 10:00:00' },
          { id: 2, role: 'assistant', content: '协调者回答', tools: [], created_at: '2026-12-23 10:05:00' },
          { id: 4, role: 'user', content: '晚到的排队乙', tools: [], status: 'queued', created_at: '2026-12-23 10:04:30' },
          { id: 3, role: 'user', content: '早到的排队甲', tools: [], status: 'queued', created_at: '2026-12-23 10:04:00' },
        ],
        notices: [{ id: 101, text: '平台事件', state: '处理中', created_at: '2026-12-23 10:02:00' }],
        agent_ready: true,
      }),
    )

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const msgs = wrapper.findAll('[data-testid="goal-chat-msg"]')
    expect(msgs.map((m) => m.text())).toHaveLength(4)
    expect(msgs[0].text()).toContain('第一问')
    expect(msgs[1].text()).toContain('协调者回答')

    // 排队区在所有历史消息与平台事件之后（列表容器先于其子项出现）
    const thread = wrapper.find('[data-testid="goal-chat-thread"]')
    const order = Array.from(
      thread.element.querySelectorAll(
        '[data-testid="goal-chat-msg"], [data-testid="goal-chat-event"], [data-testid="goal-chat-queued-list"]',
      ),
    ).map((el) => el.getAttribute('data-testid'))
    expect(order).toEqual([
      'goal-chat-msg',
      'goal-chat-event',
      'goal-chat-msg',
      'goal-chat-queued-list',
      'goal-chat-msg',
      'goal-chat-msg',
    ])

    const queuedList = wrapper.find('[data-testid="goal-chat-queued-list"]')
    expect(queuedList.exists()).toBe(true)
    const queued = queuedList.findAll('[data-testid="goal-chat-msg"]')
    expect(queued).toHaveLength(2)
    expect(queued[0].text()).toContain('早到的排队甲')
    expect(queued[1].text()).toContain('晚到的排队乙')
    expect(queued[0].find('.who').text()).toContain('我 · 已插队')
    expect(queued[0].find('[data-testid="goal-chat-queued"]').text()).toBe('已插队 · 即将发送')
    expect(queued[0].find('[data-testid="goal-chat-msg-time"]').text()).toBe('2026-12-23 10:04:00')
    expect(queued[1].find('[data-testid="goal-chat-msg-time"]').text()).toBe('2026-12-23 10:04:30')
    wrapper.unmount()
  })

  it('生成中排队的消息显示在流式生成块之后，而不是夹在历史消息中间', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, steered: true, active: true, message_id: 31, session_id: 1, queued: true })
    let steerHistory: any[] = []
    vi.mocked(steerCoordinatorMessage).mockImplementation((async (_gid: number, _sid: any, payload: any) => {
      // 插队接口成功：后端把新消息以 queued 状态写入历史，随后的历史刷新会带回
      steerHistory = [
        { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-23 10:00:00' },
        { id: 2, role: 'assistant', content: '协调者回答', tools: [], created_at: '2026-12-23 10:05:00' },
        { id: 30, role: 'user', content: '第三问', tools: [], created_at: '2026-12-23 10:06:00' },
        { id: 31, role: 'user', content: payload.text, tools: [], status: 'queued', created_at: '2026-12-23 10:06:00' },
      ]
      return { ok: true, steered: true, active: true, message_id: 31, session_id: 1, queued: true }
    }) as any)
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4, { mine: true }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages')
        return Promise.resolve({
          messages: steerHistory.length
            ? steerHistory
            : [
                { id: 1, role: 'user', content: '第一问', tools: [], created_at: '2026-12-23 10:00:00' },
                { id: 2, role: 'assistant', content: '协调者回答', tools: [], created_at: '2026-12-23 10:05:00' },
              ],
          notices: [],
          agent_ready: true,
        })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('第三问')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('插队问')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()

    const thread = wrapper.find('[data-testid="goal-chat-thread"]')
    const order = Array.from(
      thread.element.querySelectorAll(
        '[data-testid="goal-chat-msg"], [data-testid="goal-chat-streaming"], [data-testid="goal-chat-queued-list"]',
      ),
    ).map((el) => el.getAttribute('data-testid'))
    expect(order).toEqual([
      'goal-chat-msg',
      'goal-chat-msg',
      'goal-chat-msg',
      'goal-chat-streaming',
      'goal-chat-queued-list',
      'goal-chat-msg',
    ])
    const queuedList = wrapper.find('[data-testid="goal-chat-queued-list"]')
    expect(queuedList.text()).toContain('插队问')
    expect(queuedList.find('[data-testid="goal-chat-queued"]').exists()).toBe(true)

    onEvent!({ type: 'done', message: { id: 9, role: 'assistant', content: '结束', tools: [], created_at: '2026-12-23 11:00:07' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })
})
