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

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 轮询请求保护', () => {
  it('前一个 /goals 请求未结束时定时轮询跳过，请求结束后恢复轮询', async () => {
    let goalCalls = 0
    const pending: ReturnType<typeof deferred<any>>[] = []
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') {
        goalCalls += 1
        if (goalCalls === 1) return Promise.resolve(goalDetail())
        const d = deferred<any>()
        pending.push(d)
        return d.promise
      }
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(goalCalls).toBe(1)

    // 第一次定时触发：发起慢请求（保持未完成）
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(goalCalls).toBe(2)

    // 慢请求未结束时，后续多次定时触发都不再发 /goals 请求
    for (let i = 0; i < 4; i++) {
      vi.advanceTimersByTime(2200)
      await flushPromises()
    }
    expect(goalCalls).toBe(2)
    const goalUrls = vi.mocked(api.get).mock.calls.filter(([u]) => u === '/goals/4')
    expect(goalUrls.length).toBe(2)

    // 慢请求完成后，下一次定时触发恢复轮询
    pending[0].resolve(goalDetail(4, { name: '刷新后的目标' }))
    await flushPromises()
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(goalCalls).toBe(3)

    wrapper.unmount()
  })

  it('loadGoal 失败后在 finally 中释放在飞状态，下一次定时触发仍会重试', async () => {
    let goalCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') {
        goalCalls += 1
        if (goalCalls === 1) return Promise.resolve(goalDetail())
        if (goalCalls === 2) return Promise.reject(new Error('网络抖动'))
        return Promise.resolve(goalDetail())
      }
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(goalCalls).toBe(1)

    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(goalCalls).toBe(2)

    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(goalCalls).toBe(3)

    wrapper.unmount()
  })

  it('切换目标时强制刷新不被旧目标在飞请求阻塞，旧响应不会覆盖新目标', async () => {
    const oldGoalDeferred = deferred<any>()
    let goal4Calls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') {
        goal4Calls += 1
        if (goal4Calls === 1) return Promise.resolve(goalDetail(4))
        return oldGoalDeferred.promise
      }
      if (url === '/goals/5') return Promise.resolve(goalDetail(5, { name: '新目标' }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData(4))
      if (url.startsWith('/goals/5/graph')) return Promise.resolve(graphData(5))
      if (url.endsWith('/coordinator/messages')) return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-title"]').text()).toContain('测试目标')

    // 旧目标开始一次慢轮询请求
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(goal4Calls).toBe(2)

    // 切换到新目标：init 调用 loadGoal(true) 必须立即发出 /goals/5，不被 /goals/4 在飞请求阻塞
    route.params.id = '5'
    await flushPromises()
    expect(vi.mocked(api.get).mock.calls.some(([u]) => u === '/goals/5')).toBe(true)
    expect(wrapper.find('[data-testid="goal-title"]').text()).toContain('新目标')

    // 旧目标的迟到响应不得覆盖新目标
    oldGoalDeferred.resolve(goalDetail(4, { name: '旧目标迟到响应' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-title"]').text()).toContain('新目标')
    expect(wrapper.find('[data-testid="goal-title"]').text()).not.toContain('旧目标迟到响应')

    wrapper.unmount()
  })

  it('图谱请求未结束时定时轮询跳过 /graph，完成后恢复轮询', async () => {
    let graphCalls = 0
    const pending: ReturnType<typeof deferred<any>>[] = []
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail())
      if (url.startsWith('/goals/4/graph')) {
        graphCalls += 1
        if (graphCalls === 1) return Promise.resolve(graphData())
        const d = deferred<any>()
        pending.push(d)
        return d.promise
      }
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(graphCalls).toBe(1)

    // 第一次定时触发：图谱慢请求保持未完成
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(graphCalls).toBe(2)

    // 未完成期间多次定时触发都不再发出新的 /graph 请求
    for (let i = 0; i < 4; i++) {
      vi.advanceTimersByTime(2200)
      await flushPromises()
    }
    expect(graphCalls).toBe(2)

    // 完成后下一轮定时触发恢复轮询
    pending[0].resolve(graphData(4, { hist_count: 7 }))
    await flushPromises()
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(graphCalls).toBe(3)

    wrapper.unmount()
  })

  it('图谱请求失败后在 finally 释放在飞状态，下一次定时触发仍会重试', async () => {
    let graphCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail())
      if (url.startsWith('/goals/4/graph')) {
        graphCalls += 1
        if (graphCalls === 1) return Promise.resolve(graphData())
        if (graphCalls === 2) return Promise.reject(new Error('图谱接口抖动'))
        return Promise.resolve(graphData())
      }
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(graphCalls).toBe(1)

    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(graphCalls).toBe(2)

    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(graphCalls).toBe(3)

    wrapper.unmount()
  })

  it('已有 goal/graph 请求在飞时 onEvent 不造成并发重叠，完成后恢复', async () => {
    let goalCalls = 0
    let graphCalls = 0
    const pendingGoal: ReturnType<typeof deferred<any>>[] = []
    const pendingGraph: ReturnType<typeof deferred<any>>[] = []
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') {
        goalCalls += 1
        if (goalCalls === 1) return Promise.resolve(goalDetail())
        const d = deferred<any>()
        pendingGoal.push(d)
        return d.promise
      }
      if (url.startsWith('/goals/4/graph')) {
        graphCalls += 1
        if (graphCalls === 1) return Promise.resolve(graphData())
        const d = deferred<any>()
        pendingGraph.push(d)
        return d.promise
      }
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(goalCalls).toBe(1)
    expect(graphCalls).toBe(1)

    // 发起一轮慢请求，保持 goal 与 graph 都在飞
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(goalCalls).toBe(2)
    expect(graphCalls).toBe(2)

    // 在飞期间派发事件：不应产生新的并发请求
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { goal_id: 4, type: 'goal.updated' } }))
    await flushPromises()
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { goal_id: 4, type: 'goal.updated' } }))
    await flushPromises()
    expect(goalCalls).toBe(2)
    expect(graphCalls).toBe(2)

    // 请求完成后事件再次触发，各恢复一次刷新
    pendingGoal[0].resolve(goalDetail(4))
    pendingGraph[0].resolve(graphData())
    await flushPromises()
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { goal_id: 4, type: 'goal.updated' } }))
    await flushPromises()
    expect(goalCalls).toBe(3)
    expect(graphCalls).toBe(3)

    wrapper.unmount()
  })

  it('document.hidden=true 时定时器不轮询，恢复可见后重新轮询', async () => {
    let goalCalls = 0
    let graphCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') {
        goalCalls += 1
        return Promise.resolve(goalDetail())
      }
      if (url.startsWith('/goals/4/graph')) {
        graphCalls += 1
        return Promise.resolve(graphData())
      }
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    let hidden = false
    const hadOwnHidden = Object.prototype.hasOwnProperty.call(document, 'hidden')
    const ownHiddenDesc = Object.getOwnPropertyDescriptor(document, 'hidden')
    const setHidden = (v: boolean) => {
      hidden = v
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
    }
    setHidden(false)

    const wrapper = mount(ResearchView, { global: { stubs } })
    try {
      await flushPromises()
      expect(goalCalls).toBe(1)
      expect(graphCalls).toBe(1)

      setHidden(true)
      for (let i = 0; i < 4; i++) {
        vi.advanceTimersByTime(2200)
        await flushPromises()
      }
      expect(goalCalls).toBe(1)
      expect(graphCalls).toBe(1)

      setHidden(false)
      vi.advanceTimersByTime(2200)
      await flushPromises()
      expect(goalCalls).toBe(2)
      expect(graphCalls).toBe(2)
    } finally {
      wrapper.unmount()
      if (hadOwnHidden && ownHiddenDesc) Object.defineProperty(document, 'hidden', ownHiddenDesc)
      else delete (document as any).hidden
    }
  })

  it('切换目标后旧图谱迟到响应不覆盖新目标图谱', async () => {
    const oldGraphDeferred = deferred<any>()
    let graph4Calls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4))
      if (url === '/goals/5') return Promise.resolve(goalDetail(5, { name: '新目标' }))
      if (url.startsWith('/goals/4/graph')) {
        graph4Calls += 1
        if (graph4Calls === 1) return Promise.resolve(graphData(4))
        return oldGraphDeferred.promise
      }
      if (url.startsWith('/goals/5/graph')) return Promise.resolve(graphData(5, { hist_count: 5 }))
      if (url.endsWith('/coordinator/messages')) return Promise.resolve({ messages: [] })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const GraphStub = defineComponent({
      name: 'GraphView',
      props: { data: { type: Object, default: null } },
      setup(props) {
        return () => h('div', { class: 'graph-stub', 'data-goal': String((props.data as any)?.goal_id ?? '') })
      },
    })

    const wrapper = mount(ResearchView, { global: { stubs: { ...stubs, GraphView: GraphStub } } })
    await flushPromises()
    expect(wrapper.find('.graph-stub').attributes('data-goal')).toBe('4')

    // 旧目标发起一次未完成的图谱请求
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(graph4Calls).toBe(2)

    // 切换到新目标，新图谱请求完成
    route.params.id = '5'
    await flushPromises()
    expect(wrapper.find('.graph-stub').attributes('data-goal')).toBe('5')

    // 旧目标图谱迟到响应不得覆盖新目标图谱
    oldGraphDeferred.resolve(graphData(4, { hist_count: 999 }))
    await flushPromises()
    expect(wrapper.find('.graph-stub').attributes('data-goal')).toBe('5')

    wrapper.unmount()
  })
})
