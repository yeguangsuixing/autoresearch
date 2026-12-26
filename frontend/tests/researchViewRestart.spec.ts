import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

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

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '4' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, streamRequest } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'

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
    tests: [],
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
  return { goal_id: 4, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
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

function mockBaseApi(historyHandler: () => Promise<any>) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return historyHandler()
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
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

async function startChat(wrapper: any) {
  await wrapper.find('[data-testid="goal-chat-input"]').setValue('现在进展如何？')
  await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 协调者对话重启续跑与中断提示', () => {
  it('收到 resumed 后插入带日期的提示，生成态保持并可继续追加文本', async () => {
    const { stream, emit } = captureStream()
    mockBaseApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await startChat(wrapper)

    emit({ type: 'resumed', text: '服务重启后已自动继续上一轮', created_at: '2026-12-24 20:10:00' })
    await flushPromises()

    const note = wrapper.find('[data-testid="goal-chat-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('服务重启后已自动继续上一轮')
    expect(note.find('[data-testid="goal-chat-note-time"]').text()).toBe('2026-12-24 20:10:00')
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)

    emit({ type: 'text', text: '继续生成的正文', created_at: '2026-12-24 20:10:01' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-stream-text"]').text()).toContain('继续生成的正文')

    emit({ type: 'done', message: { id: 9, role: 'assistant', content: '继续生成的正文', tools: [], created_at: '2026-12-24 20:10:02' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('收到 interrupted 后显示提示、刷新历史并结束生成态，已落库内容可见', async () => {
    const { emit } = captureStream()
    let chatCalls = 0
    mockBaseApi(() => {
      chatCalls += 1
      if (chatCalls === 1) return Promise.resolve({ messages: [], notices: [], agent_ready: true })
      return Promise.resolve({
        messages: [{ id: 5, role: 'assistant', content: '中断前已落库的部分回复', tools: [], created_at: '2026-12-24 20:11:00' }],
        notices: [],
        agent_ready: true,
      })
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await startChat(wrapper)

    emit({ type: 'interrupted', text: '服务重启，本轮已中断', created_at: '2026-12-24 20:11:30' })
    await flushPromises()

    const note = wrapper.find('[data-testid="goal-chat-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('服务重启，本轮已中断')
    expect(note.find('[data-testid="goal-chat-note-time"]').text()).toBe('2026-12-24 20:11:30')
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(false)
    expect(chatCalls).toBeGreaterThanOrEqual(2)
    expect(wrapper.text()).toContain('中断前已落库的部分回复')
    wrapper.unmount()
  })

  it('历史重放的 reasoning / text / tool_call / tool_result 按事件顺序渲染', async () => {
    const { stream, emit } = captureStream()
    mockBaseApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await startChat(wrapper)

    emit({ type: 'resumed', text: '服务重启后已自动继续上一轮', created_at: '2026-12-24 20:12:00' })
    emit({ type: 'reasoning', delta: '先看历史。', created_at: '2026-12-24 20:12:01' })
    emit({ type: 'text', text: '第一段正文', created_at: '2026-12-24 20:12:02' })
    emit({ type: 'tool_call', id: 'c1', name: 'read_file', arguments: { path: 'a.py' }, created_at: '2026-12-24 20:12:03' })
    emit({ type: 'tool_result', id: 'c1', ok: true, summary: '读取完成', created_at: '2026-12-24 20:12:04' })
    emit({ type: 'reasoning', delta: '再核对。', created_at: '2026-12-24 20:12:05' })
    emit({ type: 'text', text: '第二段正文', created_at: '2026-12-24 20:12:06' })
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
    expect(streaming.findAll('[data-testid="goal-chat-stream-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-24 20:12:02',
      '2026-12-24 20:12:06',
    ])
    expect(nodes[0].text()).toContain('先看历史。')
    expect(nodes[2].text()).toContain('读取完成')

    emit({ type: 'done', message: { id: 10, role: 'assistant', content: '结束', tools: [], created_at: '2026-12-24 20:12:07' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })
})
