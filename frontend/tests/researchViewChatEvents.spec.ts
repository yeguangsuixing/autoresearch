import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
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

import { api, streamRequest } from '../src/api/client'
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
    expect(withEvent.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(withEvent.findAll('[data-testid="goal-chat-event"]').length).toBe(1)
    withEvent.unmount()

    vi.clearAllMocks()
    mockBaseApi(() => Promise.resolve({ messages: [], notices: [] }))
    const empty = mount(ResearchView, { global: { stubs } })
    await flushPromises()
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
    expect(ready.find('[data-testid="goal-chat-agent-missing"]').exists()).toBe(false)
    ready.unmount()

    vi.clearAllMocks()
    mockBaseApi(() => Promise.resolve({ messages: [] }))
    const legacy = mount(ResearchView, { global: { stubs } })
    await flushPromises()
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

    expect(wrapper.find('[data-testid="goal-chat-metrics"]').exists()).toBe(true)
    // 上下文仪表盘
    expect(wrapper.find('[data-testid="chat-context-meter"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('40')
    expect(wrapper.find('[data-testid="chat-context-legend-context"]').text()).toContain('目标上下文')
    // 压缩情况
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
})
