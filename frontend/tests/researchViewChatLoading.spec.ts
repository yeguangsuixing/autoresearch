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

import { api } from '../src/api/client'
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

describe('ResearchView 协调者对话加载态与失败重试', () => {
  it('初始加载未返回前显示加载中，不显示空态', async () => {
    const pending = deferred<any>()
    mockBaseApi(() => pending.promise)

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const loading = wrapper.find('[data-testid="goal-chat-loading"]')
    expect(loading.exists()).toBe(true)
    expect(loading.text()).toContain('加载中')
    expect(wrapper.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(false)

    pending.resolve({
      messages: [{ id: 1, role: 'assistant', content: '已有对话', tools: [], created_at: '2026-12-23 10:00:00' }],
      notices: [],
      agent_ready: true,
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(1)
    wrapper.unmount()
  })

  it('加载失败显示错误与重新加载按钮，点击后重新请求成功显示消息，空态不出现', async () => {
    let calls = 0
    const retry = deferred<any>()
    mockBaseApi(() => {
      calls += 1
      if (calls === 1) return Promise.reject(new Error('网络错误'))
      return retry.promise
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const box = wrapper.find('[data-testid="goal-chat-load-error"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('加载失败')
    expect(box.text()).toContain('网络错误')
    expect(wrapper.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-loading"]').exists()).toBe(false)

    const reload = wrapper.find('[data-testid="goal-chat-reload"]')
    expect(reload.exists()).toBe(true)
    expect(reload.text()).toContain('重新加载')
    await reload.trigger('click')
    await flushPromises()
    expect(calls).toBe(2)
    // 重试请求在飞时进入加载态并隐藏错误块
    expect(wrapper.find('[data-testid="goal-chat-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(false)

    retry.resolve({
      messages: [{ id: 2, role: 'assistant', content: '重试后的消息', tools: [], created_at: '2026-12-23 10:05:00' }],
      notices: [],
      agent_ready: true,
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-chat-msg"]').text()).toContain('重试后的消息')
    wrapper.unmount()
  })

  it('加载成功但返回空列表时显示原有空态文案', async () => {
    mockBaseApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true }))

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    expect(wrapper.find('[data-testid="goal-chat-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(false)
    const empty = wrapper.find('[data-testid="goal-chat-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有对话')
    wrapper.unmount()
  })

  it('有消息时正常显示消息，不显示空态与加载/错误提示', async () => {
    mockBaseApi(() =>
      Promise.resolve({
        messages: [
          { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-23 10:00:00' },
          { id: 2, role: 'assistant', content: '进展顺利', tools: [], created_at: '2026-12-23 10:01:00' },
        ],
        notices: [],
        agent_ready: true,
      }),
    )

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    expect(wrapper.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(2)
    wrapper.unmount()
  })

  it('已有消息时刷新失败保留旧消息并显示非阻塞失败提示，重试成功清除提示', async () => {
    let calls = 0
    mockBaseApi(() => {
      calls += 1
      if (calls === 1) {
        return Promise.resolve({
          messages: [{ id: 1, role: 'assistant', content: '旧消息', tools: [], created_at: '2026-12-23 10:00:00' }],
          notices: [],
          agent_ready: true,
        })
      }
      if (calls === 2) return Promise.reject(new Error('刷新失败'))
      return Promise.resolve({
        messages: [
          { id: 1, role: 'assistant', content: '旧消息', tools: [], created_at: '2026-12-23 10:00:00' },
          { id: 2, role: 'assistant', content: '新消息', tools: [], created_at: '2026-12-23 10:05:00' },
        ],
        notices: [],
        agent_ready: true,
      })
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(1)

    // 5 秒周期静默刷新失败
    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(calls).toBe(2)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(false)
    const bar = wrapper.find('[data-testid="goal-chat-refresh-error"]')
    expect(bar.exists()).toBe(true)
    expect(bar.text()).toContain('刷新失败')

    await wrapper.find('[data-testid="goal-chat-refresh-reload"]').trigger('click')
    await flushPromises()
    expect(calls).toBe(3)
    expect(wrapper.find('[data-testid="goal-chat-refresh-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(2)
    wrapper.unmount()
  })

  it('周期刷新成功时清除之前的加载错误', async () => {
    let calls = 0
    mockBaseApi(() => {
      calls += 1
      if (calls === 1) return Promise.reject(new Error('首次失败'))
      return Promise.resolve({
        messages: [{ id: 1, role: 'assistant', content: '恢复后的消息', tools: [], created_at: '2026-12-23 10:00:00' }],
        notices: [],
        agent_ready: true,
      })
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(true)

    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(calls).toBe(2)
    expect(wrapper.find('[data-testid="goal-chat-load-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-empty"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(1)
    wrapper.unmount()
  })
})
