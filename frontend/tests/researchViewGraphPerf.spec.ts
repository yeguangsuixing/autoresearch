import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, reactive } from 'vue'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock({
    getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  }),
)

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

// 用包装后的 vi.fn 保留真实 layoutGraph 实现，便于统计布局计算次数
vi.mock('../src/utils/graphLayout', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/utils/graphLayout')>()
  return { ...actual, layoutGraph: vi.fn(actual.layoutGraph) }
})

const route = reactive({ params: { id: '4' } })

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import { api } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'
import { layoutGraph } from '../src/utils/graphLayout'

/** 记录 GraphView 收到的 data 对象引用（每次 props 变化都会产生新记录） */
const receivedGraphRefs: any[] = []
const GraphProbe = defineComponent({
  name: 'GraphView',
  props: { data: { type: Object, default: null } },
  setup(props) {
    return () => {
      receivedGraphRefs.push(props.data)
      return h('div', {
        class: 'graph-stub',
        'data-nodes': String((props.data as any)?.nodes?.length ?? 0),
        'data-mode': String((props.data as any)?.mode ?? ''),
        'data-pv2': String((props.data as any)?.nodes?.find((n: any) => n.key === 'exp-2')?.primary_value ?? ''),
      })
    }
  },
})

const stubs = {
  GraphView: GraphProbe,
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

/** 不 stub GraphView：挂载真实 GraphView 以统计 layoutGraph 调用次数 */
const stubsRealGraph: Record<string, any> = { ...stubs }
delete stubsRealGraph.GraphView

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
    hist_count: 2,
    live_count: 1,
    ghost_count: 0,
    node_count: 3,
    hidden_count: 0,
    nodes: [
      { key: 'base', type: 'base', serial: 0, label: '基线', status: 'base', status_text: '基线', kind_name: '基线', primary_value: '91.00%', title: 'base' },
      { key: 'exp-1', type: 'exp', serial: 1, label: '1', status: 'top', status_text: '刷新最佳', kind_name: '几何增强', primary_value: '92.10%', exp_id: 11, title: 'e1' },
      { key: 'exp-2', type: 'exp', serial: 2, label: '2', status: 'live', status_text: '训练中 30%', kind_name: '通道剪枝', primary_value: '训练中 30%', exp_id: 12, title: 'e2', progress: 30 },
    ],
    edges: [
      { source: 'base', target: 'exp-1', type: 'inherit', best: true },
      { source: 'exp-1', target: 'exp-2', type: 'inherit', best: false },
    ],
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

function mountWithGraphApi(graphFor: (call: number) => any, opts: { realGraph?: boolean } = {}) {
  let graphCalls = 0
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) {
      graphCalls += 1
      // 每次返回全新对象（与真实 HTTP 响应一致），内容由回调决定
      return Promise.resolve(graphFor(graphCalls))
    }
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(ResearchView, { global: { stubs: opts.realGraph ? stubsRealGraph : stubs } })
  return { wrapper, calls: () => graphCalls }
}

beforeEach(() => {
  vi.clearAllMocks()
  receivedGraphRefs.length = 0
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 图谱刷新性能保护', () => {
  it('轮询返回完全相同的图谱数据时保留 graph 对象引用，GraphView 不收到新的 data prop', async () => {
    const { wrapper, calls } = mountWithGraphApi(() => graphData())
    await flushPromises()
    expect(calls()).toBe(1)
    expect(receivedGraphRefs.length).toBeGreaterThan(0)
    const firstData = receivedGraphRefs[receivedGraphRefs.length - 1]
    expect(firstData.nodes.length).toBe(3)

    // 多轮定时轮询：/graph 仍在请求（证明轮询确实在跑），但数据相同 → 不产生新的 GraphView 渲染
    const rendersBefore = receivedGraphRefs.length
    for (let i = 0; i < 3; i++) {
      vi.advanceTimersByTime(2200)
      await flushPromises()
    }
    expect(calls()).toBe(4)
    expect(receivedGraphRefs.length).toBe(rendersBefore)
    // 仍是同一个 data 对象引用
    expect(receivedGraphRefs[receivedGraphRefs.length - 1]).toBe(firstData)

    wrapper.unmount()
  })

  it('真实 GraphView：相同图谱轮询不重新计算 layoutGraph，数据变化后计算一次', async () => {
    const { wrapper, calls } = mountWithGraphApi((n) => {
      if (n <= 4) return graphData()
      const next = graphData()
      next.nodes[2].primary_value = '训练中 60%'
      next.nodes[2].progress = 60
      return next
    }, { realGraph: true })
    await flushPromises()
    expect(calls()).toBe(1)
    expect(vi.mocked(layoutGraph).mock.calls.length).toBe(1)
    expect(wrapper.find('[data-testid="graph-node-exp-2"]').text()).toContain('训练中 30%')

    // 数据未变：三次轮询（每次都是新对象）均跳过赋值 → layoutGraph 不重算
    for (let i = 0; i < 3; i++) {
      vi.advanceTimersByTime(2200)
      await flushPromises()
    }
    expect(calls()).toBe(4)
    expect(vi.mocked(layoutGraph).mock.calls.length).toBe(1)

    // 数据变化：替换引用 → layoutGraph 重算一次，节点文案更新
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(calls()).toBe(5)
    expect(vi.mocked(layoutGraph).mock.calls.length).toBe(2)
    expect(wrapper.find('[data-testid="graph-node-exp-2"]').text()).toContain('训练中 60%')

    wrapper.unmount()
  })

  it('图谱数据变化时正常替换并更新 GraphView', async () => {
    const { wrapper, calls } = mountWithGraphApi((n) => {
      if (n === 1) return graphData()
      const next = graphData()
      next.nodes[2].primary_value = '训练中 60%'
      next.nodes[2].progress = 60
      return next
    })
    await flushPromises()
    const firstData = receivedGraphRefs[receivedGraphRefs.length - 1]
    expect(wrapper.find('.graph-stub').attributes('data-pv2')).toBe('训练中 30%')

    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(calls()).toBe(2)
    const latest = receivedGraphRefs[receivedGraphRefs.length - 1]
    expect(latest).not.toBe(firstData)
    expect(wrapper.find('.graph-stub').attributes('data-pv2')).toBe('训练中 60%')

    wrapper.unmount()
  })

  it('orbit:event 触发的 loadGraph 返回相同数据时同样不替换 graph 引用', async () => {
    const { wrapper, calls } = mountWithGraphApi(() => graphData())
    await flushPromises()
    expect(calls()).toBe(1)
    const firstData = receivedGraphRefs[receivedGraphRefs.length - 1]
    const rendersBefore = receivedGraphRefs.length

    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { goal_id: 4, type: 'goal.updated' } }))
    await flushPromises()
    expect(calls()).toBe(2)
    expect(receivedGraphRefs.length).toBe(rendersBefore)
    expect(receivedGraphRefs[receivedGraphRefs.length - 1]).toBe(firstData)

    wrapper.unmount()
  })

  it('图谱请求在飞期间重复触发不叠加请求；同一内容返回仍不重算布局', async () => {
    const pending: ReturnType<typeof deferred<any>>[] = []
    let graphCalls = 0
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
    const firstData = receivedGraphRefs[receivedGraphRefs.length - 1]
    const rendersBefore = receivedGraphRefs.length

    // 发起一轮慢请求并保持未完成
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(graphCalls).toBe(2)

    // 在飞期间定时轮询与事件都不应叠加新请求
    for (let i = 0; i < 3; i++) {
      vi.advanceTimersByTime(2200)
      await flushPromises()
    }
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { goal_id: 4, type: 'goal.updated' } }))
    await flushPromises()
    expect(graphCalls).toBe(2)

    // 慢请求返回相同内容：释放 in-flight，且不替换引用
    pending[0].resolve(graphData())
    await flushPromises()
    expect(receivedGraphRefs.length).toBe(rendersBefore)
    expect(receivedGraphRefs[receivedGraphRefs.length - 1]).toBe(firstData)

    // 完成后下一轮轮询恢复
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(graphCalls).toBe(3)

    wrapper.unmount()
  })

  it('模式切换时旧模式在飞请求不会阻塞新模式请求，且不会被旧响应回写', async () => {
    const pending: ReturnType<typeof deferred<any>>[] = []
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail())
      if (url.startsWith('/goals/4/graph')) {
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
    // 初始 focus 图谱请求在飞
    expect(pending.length).toBe(1)
    expect(wrapper.find('.graph-stub').exists()).toBe(false)

    // 切换到 best 模式：允许立即发出新请求
    const select = wrapper.find('[data-testid="graph-mode"]')
    await select.setValue('best')
    await flushPromises()
    expect(pending.length).toBe(2)

    // best 响应先到（mode=best）
    pending[1].resolve(graphData(4, { mode: 'best' }))
    await flushPromises()
    expect(wrapper.find('.graph-stub').attributes('data-mode')).toBe('best')

    // 迟到的 focus 响应被丢弃
    pending[0].resolve(graphData(4, { mode: 'focus' }))
    await flushPromises()
    expect(wrapper.find('.graph-stub').attributes('data-mode')).toBe('best')

    wrapper.unmount()
  })
})
