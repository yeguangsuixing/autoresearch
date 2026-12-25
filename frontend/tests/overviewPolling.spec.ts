import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentReport: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: {} }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api } from '../src/api/client'
import OverviewView from '../src/views/OverviewView.vue'

function overviewPayload(goalIds: number[] = [1]): any {
  return {
    stats: { live_experiments: 0, goals: goalIds.length, hist_experiments: 0, achieved: 0 },
    goals: goalIds.map((id) => ({
      id,
      name: '目标' + id,
      state: '进行中',
      project_id: 7,
      project_name: '测试项目',
      domain: 0,
      metric_names: ['准确率 %'],
      target: [90],
      desc: '',
      conditions: [],
      task_type: 'vision',
      task_type_label: '视觉',
      best: [null],
      top: 0,
      version: 1,
      n: 1,
      slots: null,
      tests: [],
      guide: '',
      held: [],
      from_goal_id: null,
      owner_id: 1,
      owner_name: '测试用户',
      mine: true,
      share: false,
      firm_id: 1,
      hist_count: 0,
      live_count: 0,
      refresh_count: 0,
      live: [],
      trend: [],
    })),
  }
}

function graphData(goalId = 1): any {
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

async function flush() {
  for (let i = 0; i < 12; i++) await Promise.resolve()
}

const stubs = {
  GraphView: true,
  ReportDrawer: true,
  ReviewDialog: true,
  teleport: true,
  'el-dialog': true,
}

function overviewCalls() {
  return vi.mocked(api.get).mock.calls.filter(([u]) => String(u).startsWith('/overview')).length
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('OverviewView 串行轮询', () => {
  it('/overview 未完成时推进多个 2.5s 定时器不会并发发起第二次请求', async () => {
    const first = deferred<any>()
    let overviewCallsN = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/overview')) {
        overviewCallsN += 1
        if (overviewCallsN === 1) return first.promise
        return Promise.resolve(overviewPayload())
      }
      if (url.includes('/graph')) return Promise.resolve(graphData())
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(OverviewView, { global: { stubs } })
    await flush()
    expect(overviewCalls()).toBe(1)

    for (let i = 0; i < 5; i++) {
      vi.advanceTimersByTime(2500)
      await flush()
    }
    expect(overviewCalls()).toBe(1)

    first.resolve(overviewPayload())
    await flush()
    expect(wrapper.find('[data-testid="stat-goals"]').text()).toBe('1')

    // 第一轮完成后才安排下一轮，2.5s 后发出第二次请求
    vi.advanceTimersByTime(2499)
    await flush()
    expect(overviewCalls()).toBe(1)
    vi.advanceTimersByTime(1)
    await flush()
    expect(overviewCalls()).toBe(2)
    wrapper.unmount()
  })

  it('在途期间收到 orbit:event 不并发叠加，本轮结束后补跑一次', async () => {
    const pending: ReturnType<typeof deferred<any>>[] = []
    let inFlightNow = 0
    let maxInFlight = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/overview')) {
        inFlightNow += 1
        maxInFlight = Math.max(maxInFlight, inFlightNow)
        const d = deferred<any>()
        const wrapped = d.promise.finally(() => {
          inFlightNow -= 1
        })
        pending.push(d)
        return wrapped
      }
      if (url.includes('/graph')) return Promise.resolve(graphData())
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(OverviewView, { global: { stubs } })
    await flush()
    expect(overviewCalls()).toBe(1)

    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.updated' } }))
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'project.updated' } }))
    vi.advanceTimersByTime(2500)
    await flush()
    expect(overviewCalls()).toBe(1)
    expect(maxInFlight).toBe(1)

    pending[0].resolve(overviewPayload())
    await flush()
    // 本轮结束后立即补跑一次（不重复叠加，多次事件只补跑一次）
    expect(overviewCalls()).toBe(2)
    expect(maxInFlight).toBe(1)

    pending[1].resolve(overviewPayload())
    await flush()
    vi.advanceTimersByTime(2500)
    await flush()
    expect(overviewCalls()).toBe(3)
    expect(maxInFlight).toBe(1)
    wrapper.unmount()
  })

  it('组件卸载后清除定时器并 abort 在途请求，不再发请求', async () => {
    const pending: ReturnType<typeof deferred<any>>[] = []
    const signals: Array<AbortSignal | undefined> = []
    vi.mocked(api.get).mockImplementation((url: string, opts?: any) => {
      if (url.startsWith('/overview')) {
        signals.push(opts?.signal)
        if (signals.length === 1) return Promise.resolve(overviewPayload())
        const d = deferred<any>()
        pending.push(d)
        return d.promise
      }
      if (url.includes('/graph')) return Promise.resolve(graphData())
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(OverviewView, { global: { stubs } })
    await flush()
    expect(overviewCalls()).toBe(1)

    vi.advanceTimersByTime(2500)
    await flush()
    expect(overviewCalls()).toBe(2)
    expect(signals[1]?.aborted).toBe(false)

    wrapper.unmount()
    expect(signals[1]?.aborted).toBe(true)

    pending[0].resolve(overviewPayload())
    await flush()
    vi.advanceTimersByTime(25000)
    await flush()
    expect(overviewCalls()).toBe(2)
  })
})
