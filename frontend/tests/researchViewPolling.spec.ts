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

function graphData(goalId = 4): any {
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
})
